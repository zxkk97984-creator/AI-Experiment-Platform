"""Frozen submissions, quotas and learner-safe projections."""
from __future__ import annotations

import base64
import copy
import json
from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer, load_only

from app.errors import api_error
from app.models import (ExperimentRecord, ExperimentSubmission, LabArtifact,
                        LabAssessment, LabFile, LabGradeRevision, LabRecord, LabRegradeBatch,
                        LabRun, LabSubmission, StorageObject)
from app.services import lab_assessment_service as assessments
from app.services import lab_data_service as data
from app.services.lab_grading import grade_read, refresh_selected
from app.storage import StorageArea, StorageService


def artifact_snapshot(db, artifact, settings, report_cells=None):
    result = copy.deepcopy(artifact.code_snapshot or {})
    result['source'] = artifact.source
    result['source_files'] = {}
    actual_cells = []
    storage = StorageService.from_settings(settings)
    total = 0
    for file in db.scalars(select(LabFile).where(LabFile.artifact_id == artifact.id).order_by(LabFile.path)):
        if not file.path.lower().endswith(('.py', '.ipynb')):
            continue
        obj = db.get(StorageObject, file.object_id)
        # Do not silently truncate code and then let AI publish a score.
        total += obj.size_bytes or 0
        if total > 2 * 1024 * 1024:
            result['evidence_too_large'] = True
            break
        raw = storage.read(StorageArea.ARTIFACTS, obj.object_key).decode('utf-8')
        if file.path.lower().endswith('.ipynb'):
            notebook = json.loads(raw)
            for i, cell in enumerate(notebook.get('cells', [])):
                source = cell.get('source', '')
                actual_cells.append({'id': f'upload-{file.id}-{i}',
                    'type': cell.get('cell_type', 'code'),
                    'source': ''.join(source) if isinstance(source, list) else str(source)})
        else:
            result['source_files'][file.path] = raw
    if artifact.source in ('external', 'reference'):
        result['cells'] = actual_cells
    if report_cells:
        # The current written analysis is a separate frozen part of the submission.
        result['cells'] = [c for c in result.get('cells', []) if c.get('type') != 'markdown'] + copy.deepcopy(report_cells)
    return result


def ensure_revision(record, expected):
    if expected is None or record.record_revision != expected:
        raise api_error(409, 'RECORD_REVISION_CONFLICT', '作答已变化，请保存并刷新后重试')


def enqueue_cell_check(db, record, cell_id, user, payload):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, user)
    assessment = assessments.record_assessment(db, record.id)
    if not assessment:
        raise api_error(409, 'LAB_CELL_CHECK_UNAVAILABLE', '此实验尚未配置单元格检查')
    rules = [r for r in assessment.config.get('cell_checks', []) if r['cell_id'] == cell_id]
    if not rules:
        raise api_error(404, 'LAB_CELL_CHECK_NOT_FOUND', '此单元格没有评分检查')
    # Serialize requests on the existing record before locking a potentially
    # missing request key. InnoDB gap locks can otherwise deadlock with insert.
    record = db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record.id)
                       .with_for_update().execution_options(populate_existing=True))
    if not record:
        raise api_error(404, 'RECORD_NOT_FOUND', '实验记录不存在')
    request_key = 'cell:' + str(payload.client_request_id)
    existing = db.scalar(select(LabRun).where(LabRun.owner_id == user.id, LabRun.request_key == request_key).with_for_update())
    if existing:
        if (existing.record_id != record.id or existing.snapshot.get('cell_id') != cell_id
                or existing.snapshot.get('record_revision') != payload.expected_record_revision
                or bool(existing.snapshot.get('check_all')) != payload.all_cells):
            raise api_error(409, 'LAB_REQUEST_CONFLICT', '请求标识已用于其他检查')
        return existing
    ensure_revision(record, payload.expected_record_revision)
    if db.scalar(select(LabRun.id).where(LabRun.active_student_id == user.id).with_for_update()):
        existing = db.scalar(select(LabRun).where(LabRun.owner_id == user.id,
                                                  LabRun.request_key == request_key).with_for_update())
        if existing:
            if (existing.record_id != record.id or existing.snapshot.get('cell_id') != cell_id
                    or existing.snapshot.get('record_revision') != payload.expected_record_revision
                    or bool(existing.snapshot.get('check_all')) != payload.all_cells):
                raise api_error(409, 'LAB_REQUEST_CONFLICT', '请求标识已用于其他检查')
            return existing
        raise api_error(409, 'LAB_CHECK_ACTIVE', '已有后台训练或单元格检查，请等待完成')
    snapshot = assessments.record_snapshot(db, record)
    cells = sorted(snapshot['cells'], key=lambda c: c.get('order', 0))
    index = next((i for i, c in enumerate(cells) if c['id'] == cell_id and not c.get('source_hidden')), None)
    if index is None:
        raise api_error(404, 'CELL_NOT_FOUND', '评分单元格不存在')
    snapshot.update(cells=cells if payload.all_cells else cells[:index + 1], cell_id=cell_id, check_all=payload.all_cells)
    user_id = user.id
    try:
        run = assessments.create_run(db, owner_id=user_id, kind='cell_check', assessment=assessment,
            record=record, snapshot=snapshot, request_key=request_key)
        run.active_student_id = user_id
        db.flush()
        return run
    except IntegrityError:
        # SQLite 不执行 FOR UPDATE：唯一约束兜底后，幂等请求返回已有 run。
        db.rollback()
        existing = db.scalar(select(LabRun).where(LabRun.owner_id == user_id,
            LabRun.request_key == request_key))
        if existing:
            return existing
        if db.scalar(select(LabRun.id).where(LabRun.active_student_id == user_id)):
            raise api_error(409, 'LAB_CHECK_ACTIVE', '已有后台训练或单元格检查，请等待完成') from None
        raise


def enqueue_training(db, record, user, payload, settings):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, user)
    assessment = assessments.record_assessment(db, record.id)
    if not assessment:
        raise api_error(409, 'LAB_NOT_ENABLED', '此实验尚未启用训练功能')
    # Serialize requests on the existing record before locking a potentially
    # missing request key. InnoDB gap locks can otherwise deadlock with insert.
    record = db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record.id)
                       .with_for_update().execution_options(populate_existing=True))
    if not record:
        raise api_error(404, 'RECORD_NOT_FOUND', '实验记录不存在')
    request_key = 'train:' + str(payload.client_request_id)
    existing = db.scalar(select(LabRun).where(LabRun.owner_id == user.id, LabRun.request_key == request_key).with_for_update())
    if existing:
        if existing.record_id != record.id:
            raise api_error(409, 'LAB_REQUEST_CONFLICT', '请求标识已用于其他实验')
        return existing
    ensure_revision(record, payload.expected_record_revision)
    if db.scalar(select(LabRun.id).where(LabRun.active_student_id == user.id).with_for_update()):
        # A retry can pass the first lookup just before the winning request
        # commits, then see its active run here. Re-check the request key so
        # the retry stays idempotent instead of reporting an active task.
        existing = db.scalar(select(LabRun).where(LabRun.owner_id == user.id,
                                                  LabRun.request_key == request_key).with_for_update())
        if existing:
            if existing.record_id != record.id:
                raise api_error(409, 'LAB_REQUEST_CONFLICT', '请求标识已用于其他实验')
            return existing
        raise api_error(409, 'LAB_TRAINING_ACTIVE', '已有训练任务，请等待完成或先取消')
    if payload.device == 'gpu' and not settings.lab_gpu_enabled:
        raise api_error(422, 'LAB_GPU_UNAVAILABLE', '当前未启用 GPU 训练')
    snapshot = assessments.record_snapshot(db, record)
    user_id = user.id
    try:
        return assessments.create_run(db, owner_id=user_id, kind='train', assessment=assessment,
            record=record, snapshot=snapshot, request_key=request_key, device=payload.device)
    except IntegrityError:
        # SQLite 不执行 FOR UPDATE：唯一约束兜底后，幂等请求返回已有 run。
        db.rollback()
        existing = db.scalar(select(LabRun).where(LabRun.owner_id == user_id,
            LabRun.request_key == request_key))
        if existing:
            return existing
        if db.scalar(select(LabRun.id).where(LabRun.active_student_id == user_id)):
            raise api_error(409, 'LAB_TRAINING_ACTIVE', '已有训练任务，请等待完成或先取消') from None
        raise


def require_artifact(db, ident, record, assessment, user):
    artifact = db.scalar(select(LabArtifact).where(LabArtifact.id == ident)
        .with_for_update().execution_options(populate_existing=True)) if ident else None
    if not artifact or artifact.owner_id != user.id or artifact.record_id != record.id:
        raise api_error(403, 'LAB_ARTIFACT_FORBIDDEN', '无权使用此实验成果')
    if artifact.status != 'ready' or artifact.assessment_id != assessment.id:
        raise api_error(409, 'LAB_ARTIFACT_NOT_READY', '请选择当前实验版本已完成校验的成果')
    if assessment.config.get('require_platform_training') and artifact.source != 'platform':
        raise api_error(422, 'LAB_PLATFORM_TRAINING_REQUIRED', '该实验要求使用平台训练成果')
    return artifact


_NOTEBOOK_HASH_PREFIX = "nb2:"


def _notebook_digest(snapshot, assessment_hash, *, legacy_revision=None):
    # record_revision changes on submit itself. Keep it in the frozen evidence,
    # not in the identity of the work. All grading inputs remain significant.
    content = dict(snapshot)
    if "progression" in content:
        content["progression"] = dict(content["progression"])
    for part in (content, content.get("progression")):
        if part is not None:
            if legacy_revision is None:
                part.pop("record_revision", None)
            else:
                part["record_revision"] = legacy_revision
    value = assessments.digest({"snapshot": content, "artifact": None, "assessment": assessment_hash})
    if legacy_revision is not None:
        return value
    # Version the full SHA-256 within the existing 64-character column so new
    # submissions never require a legacy run lookup on a new record.
    return _NOTEBOOK_HASH_PREFIX + base64.b64encode(bytes.fromhex(value)).decode("ascii")


def _matches_legacy_notebook(db, charged, snapshot, assessment_hash):
    legacy = {key: value for key, value in charged.items() if not value.startswith(_NOTEBOOK_HASH_PREFIX)}
    if not legacy:
        return False
    # Only original evaluations carry the submitted revision. A regrade may
    # replace current_run_id, and a teacher review may clear it entirely.
    revisions = db.execute(select(LabRun.submission_id, LabRun.snapshot["record_revision"].as_integer())
        .where(LabRun.submission_id.in_(legacy.keys()), LabRun.kind == "evaluate",
               LabRun.request_key.is_(None)))
    return any(
        revision is not None
        and legacy[key] == _notebook_digest(snapshot, assessment_hash, legacy_revision=revision)
        for key, revision in revisions
    )


def submit_lab(db, record, user, payload, settings):
    from app.services.offering_service import require_delivery, require_offering
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, user)
    # Resolve the teaching context before locking the record, matching the
    # global order actor -> offering -> term -> class -> course -> record.
    offering_id = db.scalar(select(ExperimentRecord.offering_id).where(ExperimentRecord.id == record.id))
    if offering_id is None and db.scalar(select(ExperimentRecord.id).where(ExperimentRecord.id == record.id)) is None:
        raise api_error(404, 'RECORD_NOT_FOUND', '实验记录不存在')
    # F10：校验本人归属后，先返回匹配的既有幂等提交回执，不因截止后重试而误报失败。
    if record.student_id != user.id:
        raise api_error(403, 'FORBIDDEN', '无权提交他人实验记录')
    existing = db.scalar(select(ExperimentSubmission).where(
        ExperimentSubmission.record_id == record.id,
        ExperimentSubmission.client_request_id == str(payload.client_request_id)))
    if existing:
        return existing
    if offering_id is not None:
        require_offering(db, offering_id, user, write=True)
    record = db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record.id).with_for_update().execution_options(populate_existing=True))
    if not record:
        raise api_error(404, 'RECORD_NOT_FOUND', '实验记录不存在')
    if record.offering_id != offering_id:
        raise api_error(409, 'RECORD_SCOPE_CHANGED', '实验记录归属已变化，请刷新后重试')
    delivery = None
    if record.offering_id:
        # Keep the same record -> delivery lock order as class regrading. Once
        # a replacement is pending no new old-version formal score may appear,
        # including after this student's staged regrade run has finished.
        _, delivery = require_delivery(db, record.offering_id,
            'lesson' if record.lesson_id else 'module', record.lesson_id or record.module_id,
            user, lock=True)
        if delivery.pending_assessment_id:
            raise api_error(409, 'ASSESSMENT_SWITCH_PENDING', '本班评测版本正在整批核对，请稍后正式提交')
    existing = db.scalar(select(ExperimentSubmission).where(
        ExperimentSubmission.record_id == record.id,
        ExperimentSubmission.client_request_id == str(payload.client_request_id)))
    if existing:
        return existing
    # An UPDATE locks SQLite as well as MySQL before quota and attempt allocation.
    db.execute(update(LabRecord).where(LabRecord.record_id == record.id)
               .values(generation=LabRecord.generation + 1))
    ensure_revision(record, payload.expected_record_revision)
    # LabRecord 行已在上面以 UPDATE 串行化同一记录的并发提交；这里再对
    # 可能不存在的提交行加 FOR UPDATE 会产生间隙锁，反而阻塞其他学生的记录。
    binding = db.scalar(select(LabRecord).where(LabRecord.record_id == record.id).with_for_update().execution_options(populate_existing=True))
    assessment = db.get(LabAssessment, binding.assessment_id)
    cfg = assessment.config
    from app.services.offering_service import check_submission_deadline
    check_submission_deadline(db, record, delivery)
    now = datetime.now(timezone.utc)
    # Freeze a record while its entire comparable score history is being migrated.
    if db.scalar(select(LabRun.id).where(LabRun.record_id == record.id,
        LabRun.kind == 'evaluate', LabRun.status.in_(['queued','running','recovering']))):
        raise api_error(409, 'LAB_EVALUATION_ACTIVE', '上一份提交正在评测，请等待完成后再提交')
    # LabRecord 行锁已串行化同一记录的尝试分配；这里的计数不能再取
    # FOR UPDATE——空结果会锁住索引间隙，跨记录阻塞其他学生。
    charged = dict(db.execute(select(LabSubmission.submission_id, LabSubmission.submission_hash)
        .join(ExperimentSubmission, ExperimentSubmission.id == LabSubmission.submission_id)
        .where(ExperimentSubmission.record_id == record.id, LabSubmission.quota_charged.is_(True))
        ).all())
    if len(charged) >= cfg['max_submissions']:
        raise api_error(409, 'LAB_ATTEMPTS_EXHAUSTED', '已达到正式提交次数上限')
    current_snapshot = assessments.record_snapshot(db, record)
    # ── 分关必做闸门与冻结快照（§7.1 / §7.3） ─────────────────────────────
    from app.services import lab_progression_service as progression_service

    progression_gate = progression_service.assert_submit_allowed(db, record)
    if progression_gate.get("enabled"):
        requested_optional = getattr(payload, "optional_stage_ids", None)
        if requested_optional is not None:
            unknown = set(requested_optional) - set(progression_gate["optional_stage_ids"])
            if unknown:
                raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                                f"提交的选做关不存在或不是选做内容：{sorted(unknown)}")
        selected_optional = (list(requested_optional)
                             if requested_optional is not None
                             else progression_gate["passed_optional_stage_ids"])
        stage_snapshot = progression_service.progression_snapshot(
            db, record, optional_stage_ids=selected_optional)
        status_by_stage = {item["id"]: item["status"] for item in stage_snapshot["stages"]}
        selected_set = set(stage_snapshot["optional_stage_ids"])
        bonus_results = {}
        for criterion in stage_snapshot["bonus_criteria"]:
            stage_id = criterion.get("stage_id")
            if stage_id not in selected_set:
                bonus_results[criterion["id"]] = {
                    "status": "skipped", "message": "未勾选提交该选做关，不计加分"}
            elif status_by_stage.get(stage_id) in ("passed", "teacher_confirmed"):
                bonus_results[criterion["id"]] = {
                    "passed": True, "message": "选做关卡已通过"}
            else:
                bonus_results[criterion["id"]] = {
                    "status": "skipped", "message": "选做关未通过，不计加分"}
        current_snapshot = {**current_snapshot,
                            "progression": stage_snapshot,
                            "optional_stage_ids": stage_snapshot["optional_stage_ids"],
                            "bonus_results": bonus_results}
    snapshot, artifact = current_snapshot, None
    if cfg['task_type'] != 'notebook':
        artifact = require_artifact(db, payload.artifact_id, record, assessment, user)
        reports = [c for c in current_snapshot['cells'] if c.get('type') == 'markdown'
                   and c.get('student_editable') and not c.get('source_hidden')]
        snapshot = artifact_snapshot(db, artifact, settings, reports)
    snapshot['assessment_config'] = copy.deepcopy(cfg)
    if artifact is None:
        digest = _notebook_digest(snapshot, assessment.config_hash)
    else:
        digest = assessments.digest({"snapshot": snapshot, "artifact": artifact.manifest_hash,
                                     "assessment": assessment.config_hash})
    if digest in charged.values() or (
        artifact is None and _matches_legacy_notebook(db, charged, snapshot, assessment.config_hash)
    ):
        raise api_error(409, 'LAB_IDENTICAL_SUBMISSION', '相同成果已提交，可查看原结果或请求教师复核')
    attempt = (db.scalar(select(ExperimentSubmission.attempt_number).where(
        ExperimentSubmission.record_id == record.id).order_by(ExperimentSubmission.attempt_number.desc()).limit(1)) or 0) + 1
    submission = ExperimentSubmission(record_id=record.id, attempt_number=attempt,
        client_request_id=str(payload.client_request_id),
        cells_snapshot={c['id']: c.get('source','') for c in snapshot.get('cells', []) if not c.get('source_hidden')},
        outputs_snapshot={}, submitted_at=now)
    db.add(submission)
    db.flush()
    state = LabSubmission(submission_id=submission.id, assessment_id=assessment.id,
        artifact_id=artifact.id if artifact else None, submission_hash=digest, quota_charged=True)
    db.add(state)
    run = assessments.create_run(db, owner_id=user.id, kind='evaluate', assessment=assessment,
        record=record, snapshot=snapshot, artifact_id=state.artifact_id, submission_id=submission.id)
    state.current_run_id = run.id
    record.status, record.submitted_at = 'submitted', now
    record.record_revision += 1
    db.flush()
    return submission


def submission_lab_read(db, submission, *, teacher=False):
    state = db.get(LabSubmission, submission.id)
    if not state:
        return {'enabled': False}
    assessment = db.get(LabAssessment, state.assessment_id)
    grade = db.get(LabGradeRevision, state.published_grade_id) if state.published_grade_id else None
    history = db.scalars(select(LabGradeRevision).where(
        LabGradeRevision.submission_id == submission.id, LabGradeRevision.published_at.is_not(None))
        .order_by(LabGradeRevision.id.desc())).all()
    run = db.get(LabRun, state.current_run_id) if state.current_run_id else None
    return _submission_details(submission, state, assessment, run, grade, history, teacher=teacher)


def _submission_details(submission, state, assessment, run, grade, history, *, teacher):
    return {'enabled': True, 'record_id': submission.record_id, 'assessment': assessments.assessment_read(assessment, teacher=teacher),
        'run': assessments.run_read(run, teacher=teacher),
        'grade': grade_read(grade), 'history': [grade_read(g) for g in history],
        'review_requested': state.review_requested, 'review_reason': state.review_reason}


def _overview_attempts(db, binding, assessment, *, teacher):
    """Fetch the record's attempts, current runs and published grades in bulk."""
    query = (
        select(ExperimentSubmission, LabSubmission, LabRun)
        .outerjoin_from(ExperimentSubmission, LabSubmission,
                        LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .where(ExperimentSubmission.record_id == binding.record_id)
        .options(load_only(ExperimentSubmission.record_id, ExperimentSubmission.attempt_number,
                           ExperimentSubmission.submitted_at, ExperimentSubmission.score),
                 defer(LabRun.snapshot))
        .order_by(ExperimentSubmission.id.desc())
    )
    if not teacher:
        query = query.options(defer(LabRun.logs))
    rows = db.execute(query).all()
    versions = {assessment.id: assessment}
    other_ids = {state.assessment_id for _, state, _ in rows if state} - versions.keys()
    if other_ids:
        versions.update((a.id, a) for a in db.scalars(
            select(LabAssessment).where(LabAssessment.id.in_(other_ids))))

    history = defaultdict(list)
    published = {}
    if rows:
        revisions = db.scalars(
            select(LabGradeRevision)
            .join(ExperimentSubmission, ExperimentSubmission.id == LabGradeRevision.submission_id)
            .where(ExperimentSubmission.record_id == binding.record_id,
                   LabGradeRevision.published_at.is_not(None))
            .order_by(LabGradeRevision.id.desc())
        )
        for grade in revisions:
            history[grade.submission_id].append(grade)
            published[grade.submission_id, grade.id] = grade

    attempts, score, submissions = 0, None, []
    for sub, state, run in rows:
        if sub.id == binding.selected_submission_id:
            score = sub.score
        details = {"enabled": False}
        if state:
            attempts += int(state.quota_charged)
            details = _submission_details(
                sub, state, versions.get(state.assessment_id), run,
                published.get((sub.id, state.published_grade_id)), history[sub.id], teacher=teacher,
            )
        submissions.append({"id": sub.id, "attempt_number": sub.attempt_number,
                            "submitted_at": sub.submitted_at, **details})
    return submissions, attempts, score


def record_overview(db, record, *, teacher=False):
    binding = db.get(LabRecord, record.id)
    assessment = db.get(LabAssessment, binding.assessment_id) if binding else None
    if not assessment:
        return {'enabled': False}
    artifacts = db.scalars(select(LabArtifact).options(defer(LabArtifact.code_snapshot))
                          .where(LabArtifact.record_id == record.id, LabArtifact.status != 'deleted')
                          .order_by(LabArtifact.id.desc()).limit(20)).all()
    run_rows = db.execute(select(LabRun.id, LabRun.kind, LabRun.status, LabRun.device,
        LabRun.created_at, LabRun.started_at, LabRun.finished_at, LabRun.error_code, LabRun.error_message,
        LabRun.result['metrics'].label('metrics'), LabRun.result['artifact_id'].label('artifact_id'),
        LabRun.result['elapsed_seconds'].label('elapsed_seconds'))
        .where(LabRun.record_id == record.id).order_by(LabRun.id.desc()).limit(20)).mappings().all()
    run_summaries = []
    for row in run_rows:
        summary = {k: row[k] for k in ('id','kind','status','device','created_at','started_at','finished_at','error_code','error_message')}
        public_result = {k: row[k] for k in ('metrics','artifact_id','elapsed_seconds') if row[k] is not None}
        summary.update(logs='', result=public_result if teacher or row['kind'] not in ('evaluate','baseline') else {})
        run_summaries.append(summary)
    submissions, attempts, score = _overview_attempts(db, binding, assessment, teacher=teacher)
    dataset = None
    if assessment.config.get('dataset_id'):
        from app.models import LabDatasetVersion
        obj = db.get(LabDatasetVersion,assessment.config['dataset_id'])
        dataset = data.dataset_projection(obj,teacher=False)
        dataset['files'] = []
        public_paths = ['train/samples.csv', 'train/labels.csv', 'validation/samples.csv', 'validation/labels.csv',
                        'downloads/train.zip', 'downloads/validation.zip']
        for file, stored in db.execute(select(LabFile, StorageObject).join(StorageObject, StorageObject.id == LabFile.object_id)
                .where(LabFile.dataset_version_id == obj.id, LabFile.path.in_(public_paths))):
            dataset['files'].append({'id':file.id,'path':file.path,'role':file.role,'size_bytes':stored.size_bytes})
    return {'enabled': True, 'assessment': assessments.assessment_read(assessment,teacher=teacher),
        'attempts_used': attempts, 'max_submissions':assessment.config['max_submissions'],
        'selected_submission_id': binding.selected_submission_id, 'score': score,
        'runs': run_summaries,
        'artifacts': [{**item, 'compatible': item['assessment_id'] == assessment.id}
                      for item in data.artifact_summaries(db, artifacts)],
        'dataset': dataset, 'submissions': submissions}


def enqueue_regrade(db, submission, user, *, reason, assessment=None, batch_id=None):
    from app.services.lab_grading import lock_lab_records
    lock_lab_records(db, [submission.record_id])
    state = db.scalar(select(LabSubmission).where(LabSubmission.submission_id == submission.id)
        .with_for_update().execution_options(populate_existing=True))
    if not state:
        raise api_error(409,'LAB_NOT_ENABLED','旧人工实验无需自动重评')
    assessment = assessment or db.get(LabAssessment,state.assessment_id)
    old = db.get(LabRun,state.current_run_id) if state.current_run_id else db.scalar(
        select(LabRun).where(LabRun.submission_id == submission.id).order_by(LabRun.id.desc()))
    if not old:
        raise api_error(409,'LAB_EVIDENCE_MISSING','找不到冻结评测证据')
    snapshot = copy.deepcopy(old.snapshot)
    snapshot.pop('batch_id',None)
    snapshot['reason'] = reason
    if batch_id:
        snapshot['batch_id'] = batch_id
    run = assessments.create_run(db,owner_id=user.id,kind='evaluate',assessment=assessment,
        record=db.get(ExperimentRecord,submission.record_id),snapshot=snapshot,
        artifact_id=state.artifact_id,submission_id=submission.id,request_key='regrade:'+str(uuid4()))
    state.current_run_id = run.id
    return run
