"""作业发布预检、确认式发布与草稿修订（专题 02 / 07 的后端部分）。

设计要点
========

* **不新增共享模型列**：草稿修订号是由作业、题目、范围关系、评分版本与
  Rubric 的完整状态计算出的内容摘要（sha256 十六进制）。任何会影响发布
  结果的写入都会改变摘要；状态/首次发布时间不参与计算，因此重复确认已
  发布作业且修订一致时可以幂等返回。
* **预检只读**：``build_publish_preflight`` 不写库、不调用外部 AI，仅返回
  阻塞项、提示、规则状态、范围人数、权威截止时间与计分去向。
* **确认在单事务内复核**：``confirm_publish`` 在锁定作业行后重新读取题目、
  评分版本、范围与环境，校验 ``expected_revision`` / ``expected_digest``；
  过期或出现阻塞项均不发布。发布状态、首次发布时间与成绩册绑定
  （``sync_binding``）在同一事务提交，任一步失败整体回滚。通知由读取时
  从已提交状态派生，不存在单独提前写入的通知任务。
"""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import api_error
from app.models import (
    Assignment,
    AssignmentAudienceClass,
    AssignmentAudienceStudent,
    Course,
    EnvironmentProfile,
    EnvironmentVersion,
    JudgeGradingVersion,
    JudgeQuestion,
    QuestionRubric,
    TeachingClass,
)
from app.models.gradebook import Gradebook, GradebookCategory, GradebookColumn
from app.models.teaching import CourseOffering
from app.schemas.gradebook import MAX_COLUMNS_PER_CATEGORY
from app.services import grading_version_service as versions
from app.services.gradebook_service import book_config_for
from app.services.time_utils import as_utc, utc_now

DEFAULT_CATEGORY_KEY = "regular"
REVISION_SCHEMA = 1


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      default=str)


def _sha256(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _iso(value: datetime | None) -> str | None:
    value = as_utc(value)
    return value.isoformat() if value is not None else None


def _http_detail(exc: HTTPException) -> tuple[str, str, dict]:
    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
    return (
        str(detail.get("code") or "REQUEST_FAILED"),
        str(detail.get("message") or detail.get("code") or "请求失败"),
        dict(detail.get("fields") or {}),
    )


def load_publish_questions(db: Session, assignment_id: int, *, lock: bool = False) -> list[JudgeQuestion]:
    query = (
        select(JudgeQuestion).where(JudgeQuestion.assignment_id == assignment_id)
        .order_by(JudgeQuestion.id)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return list(db.scalars(query).all())


def _load_audience_links(db: Session, assignment_id: int, *, lock: bool = False):
    class_query = (
        select(AssignmentAudienceClass)
        .where(AssignmentAudienceClass.assignment_id == assignment_id)
        .order_by(AssignmentAudienceClass.teaching_class_id)
    )
    student_query = (
        select(AssignmentAudienceStudent)
        .where(AssignmentAudienceStudent.assignment_id == assignment_id)
        .order_by(AssignmentAudienceStudent.student_id, AssignmentAudienceStudent.kind)
    )
    if lock:
        class_query = class_query.with_for_update(read=True).execution_options(populate_existing=True)
        student_query = student_query.with_for_update(read=True).execution_options(populate_existing=True)
    return list(db.scalars(class_query).all()), list(db.scalars(student_query).all())


def _question_snapshot(question: JudgeQuestion) -> dict:
    return {
        "id": question.id,
        "title": question.title,
        "description": question.description,
        "function_name": question.function_name,
        "signature": question.signature,
        "starter_code": question.starter_code,
        "public_cases": question.public_cases,
        "hidden_tests": question.hidden_tests,
        "time_limit_ms": question.time_limit_ms,
        "memory_limit_mb": question.memory_limit_mb,
        "max_attempts": question.max_attempts,
        "grading_mode": question.grading_mode,
        "teacher_constraints": question.teacher_constraints,
        "reference_solution": question.reference_solution,
        "test_groups": question.test_groups,
        "score_cap_rules": question.score_cap_rules,
        "environment_version_id": question.environment_version_id,
        "import_policy_mode": question.import_policy_mode,
        "allowed_imports": list(question.allowed_imports or []),
        "current_grading_version_id": question.current_grading_version_id,
    }


def _version_snapshot(version: JudgeGradingVersion) -> dict:
    return {
        "id": version.id,
        "judge_question_id": version.judge_question_id,
        "version": version.version,
        "status": version.status,
        "execution_mode": version.execution_mode,
        "grading_mode_snapshot": version.grading_mode_snapshot,
        "entry_function": version.entry_function,
        "source_kind": version.source_kind,
        "source_digest": version.source_digest,
        "spec_digest": version.spec_digest,
        "rubric_id": version.rubric_id,
        "payload_digest": _sha256(version.payload),
        "compare_rules_digest": _sha256(version.compare_rules),
        "context_digest": _sha256(version.context_snapshot),
        "score_cap_rules_digest": _sha256(version.score_cap_rules),
    }


def _rubric_snapshot(rubric: QuestionRubric) -> dict:
    return {
        "id": rubric.id,
        "judge_question_id": rubric.judge_question_id,
        "version": rubric.version,
        "status": rubric.status,
        "source_hash": rubric.source_hash,
        "document_digest": _sha256(rubric.rubric_json),
    }


def collect_publish_state(db: Session, assignment: Assignment, *, lock: bool = False) -> dict:
    """Gather everything a publish decision depends on, in one consistent pass.

    ``lock=True`` takes current locking reads: questions are locked exclusively
    (serializes with grading-version activation, which locks the question row
    first), dependent rows are read with shared locks.  Callers must already
    hold the assignment row lock (``ensure_assignment_manager`` on POST does).
    """
    questions = load_publish_questions(db, assignment.id, lock=lock)
    class_links, student_links = _load_audience_links(db, assignment.id, lock=lock)
    qids = [question.id for question in questions]
    versions_rows: list[JudgeGradingVersion] = []
    rubric_rows: list[QuestionRubric] = []
    if qids:
        version_query = (
            select(JudgeGradingVersion)
            .where(JudgeGradingVersion.judge_question_id.in_(qids))
            .order_by(JudgeGradingVersion.id)
        )
        rubric_query = (
            select(QuestionRubric)
            .where(QuestionRubric.judge_question_id.in_(qids))
            .order_by(QuestionRubric.id)
        )
        if lock:
            version_query = version_query.with_for_update(read=True).execution_options(populate_existing=True)
            rubric_query = rubric_query.with_for_update(read=True).execution_options(populate_existing=True)
        versions_rows = list(db.scalars(version_query).all())
        rubric_rows = list(db.scalars(rubric_query).all())
    # An all-enrolled audience can change without any edit to the task or
    # its overrides. Bind the preview to identities, not just a headcount.
    audience_state = _evaluate_audience(
        db, assignment, lock=lock, class_links=class_links, student_links=student_links,
    )
    snapshot = {
        "schema": REVISION_SCHEMA,
        "assignment": {
            "id": assignment.id,
            "course_id": assignment.course_id,
            "offering_id": assignment.offering_id,
            "source_task_id": assignment.source_task_id,
            "title": assignment.title,
            "description": assignment.description,
            "due_at": _iso(assignment.due_at),
            "environment_version_id": assignment.environment_version_id,
            "import_policy_mode": assignment.import_policy_mode,
            "allowed_imports": list(assignment.allowed_imports or []),
            "audience_mode": assignment.audience_mode,
            "created_by_id": assignment.created_by_id,
        },
        "audience": {
            "target_student_ids": audience_state[0]["target_student_ids"],
            "class_ids": sorted(link.teaching_class_id for link in class_links),
            "includes": sorted(link.student_id for link in student_links if link.kind == "include"),
            "excludes": sorted(link.student_id for link in student_links if link.kind == "exclude"),
        },
        "questions": [_question_snapshot(question) for question in questions],
        "grading_versions": [_version_snapshot(version) for version in versions_rows],
        "rubrics": [_rubric_snapshot(rubric) for rubric in rubric_rows],
    }
    digest = _sha256(snapshot)
    return {
        "questions": questions,
        "class_links": class_links,
        "student_links": student_links,
        "versions": versions_rows,
        "rubrics": rubric_rows,
        "snapshot": snapshot,
        "audience_state": audience_state,
        "revision": digest,
        "digest": digest,
    }


def compute_assignment_revision(db: Session, assignment: Assignment, *,
                                lock: bool = False, state: dict | None = None) -> tuple[str, str]:
    """Return ``(revision, digest)`` for the draft's full publish-relevant state."""
    if state is None:
        state = collect_publish_state(db, assignment, lock=lock)
    return state["revision"], state["digest"]


# ── preflight pieces ───────────────────────────────────────────────────────


def _assignment_environment(db: Session, env_id: int | None) -> tuple[dict, dict | None]:
    if env_id is None:
        return {
            "environment_version_id": None, "profile_slug": None, "version_number": None,
            "python_version": None, "status": None, "minimum_memory_mb": None, "ready": True,
        }, None
    version = db.get(EnvironmentVersion, env_id)
    if version is None:
        return {
            "environment_version_id": env_id, "profile_slug": None, "version_number": None,
            "python_version": None, "status": None, "minimum_memory_mb": None, "ready": False,
        }, {
            "code": "VERSION_NOT_AVAILABLE", "message": "环境版本不存在或不可用，暂不可发布",
            "fields": {"environment_version_id": env_id},
        }
    profile = db.get(EnvironmentProfile, version.profile_id)
    summary = {
        "environment_version_id": version.id,
        "profile_slug": profile.slug if profile else None,
        "version_number": version.version_number,
        "python_version": version.python_version,
        "status": version.status,
        "minimum_memory_mb": version.minimum_memory_mb,
        "ready": True,
    }
    return summary, None


def _evaluate_environment(db: Session, assignment: Assignment,
                          questions: list[JudgeQuestion]) -> tuple[dict, list[dict]]:
    from app.services.environment_service import require_publishable_version

    blockers: list[dict] = []
    checked: dict[int, tuple[EnvironmentVersion | None, dict | None]] = {}

    def check(env_id: int) -> tuple[EnvironmentVersion | None, dict | None]:
        if env_id in checked:
            return checked[env_id]
        try:
            version = require_publishable_version(db, env_id)
            checked[env_id] = (version, None)
        except HTTPException as exc:
            code, message, fields = _http_detail(exc)
            profile = db.get(EnvironmentVersion, env_id)
            checked[env_id] = (None, {
                "code": code, "message": message,
                "status": profile.status if profile else None,
                "profile_id": profile.profile_id if profile else None,
                "version_number": profile.version_number if profile else None,
                "python_version": profile.python_version if profile else None,
                "minimum_memory_mb": profile.minimum_memory_mb if profile else None,
            })
        return checked[env_id]

    env_id = assignment.environment_version_id
    summary, initial_problem = _assignment_environment(db, env_id)
    assignment_version: EnvironmentVersion | None = None
    if env_id is not None:
        version, problem = check(env_id)
        if problem is None and version is None:
            problem = initial_problem or {
                "code": "VERSION_NOT_AVAILABLE", "message": "环境版本不存在或不可用，暂不可发布",
            }
        if problem is not None:
            summary["ready"] = False
            summary["status"] = problem.get("status")
            blockers.append({
                "code": problem["code"], "step": "environment",
                "field": "environment_version_id",
                "message": f"作业默认环境不可用：{problem['message']}",
                "reason": problem["message"], "reason_code": problem["code"],
                "fields": {"environment_version_id": env_id},
            })
        else:
            assignment_version = version
    # Assignment env exists but not available → summary from DB; if env None skip.
    for index, question in enumerate(questions, 1):
        effective_id = (question.environment_version_id
                        if question.environment_version_id is not None
                        else assignment.environment_version_id)
        if effective_id is None:
            continue
        is_override = question.environment_version_id is not None \
            and question.environment_version_id != assignment.environment_version_id
        if is_override:
            version, problem = check(effective_id)
            if problem is not None:
                blockers.append({
                    "code": problem["code"], "step": "environment",
                    "field": "environment_version_id",
                    "question_id": question.id, "question_index": index,
                    "question_title": question.title,
                    "message": f"第 {index} 题（{question.title}）使用的环境不可用：{problem['message']}",
                    "reason": problem["message"], "reason_code": problem["code"],
                    "fields": {"environment_version_id": effective_id},
                })
                continue
        else:
            version = assignment_version
            if version is None and assignment.environment_version_id is not None:
                # default env failed; per-question memory cannot be validated
                continue
        minimum = getattr(version, "minimum_memory_mb", None)
        memory = question.memory_limit_mb
        if version is not None and memory is not None and minimum is not None and memory < minimum:
            blockers.append({
                "code": "MEMORY_BELOW_ENV_MIN", "step": "environment",
                "field": "memory_limit_mb",
                "question_id": question.id, "question_index": index,
                "question_title": question.title,
                "message": (
                    f"题目「{question.title}」内存上限 {memory} MB 低于环境最低内存 {minimum} MB，"
                    "请调高或更换环境"
                ),
                "reason": "memory_below_environment_minimum",
                "reason_code": "MEMORY_BELOW_ENV_MIN",
                "fields": {"memory_limit_mb": memory, "minimum_memory_mb": minimum,
                           "environment_version_id": effective_id},
            })
    return summary, blockers


def _evaluate_audience(db: Session, assignment: Assignment, *, lock: bool,
                       class_links, student_links) -> tuple[dict, list[dict], set[int]]:
    from app.services.audience_service import (
        effective_student_ids, validate_audience,
    )

    blockers: list[dict] = []
    class_ids = sorted({link.teaching_class_id for link in class_links})
    include_ids = sorted({link.student_id for link in student_links if link.kind == "include"})
    exclude_ids = sorted({link.student_id for link in student_links if link.kind == "exclude"})
    mode = assignment.audience_mode or "all_enrolled"
    course = db.get(Course, assignment.course_id)

    if course is not None:
        try:
            validate_audience(
                db, course, audience_mode=mode, audience_class_ids=class_ids,
                whitelist_student_ids=include_ids, excluded_student_ids=exclude_ids,
            )
        except HTTPException as exc:
            code, message, fields = _http_detail(exc)
            field = {
                "INVALID_AUDIENCE_MODE": "audience_mode",
                "INVALID_AUDIENCE_CLASSES": "audience_class_ids",
                "CLASS_NOT_IN_COURSE": "audience_class_ids",
                "INVALID_AUDIENCE_STUDENTS": "whitelist_student_ids",
                "AUDIENCE_STUDENT_CONFLICT": "excluded_student_ids",
                "AUDIENCE_SCOPE_INVALID": "audience",
            }.get(code, "audience")
            blockers.append({
                "code": code, "step": "audience", "field": field,
                "message": message, "reason": message, "reason_code": code,
                "fields": fields,
            })
    if assignment.offering_id is not None:
        offering = db.get(CourseOffering, assignment.offering_id)
        if offering is None or offering.course_id != assignment.course_id:
            blockers.append({
                "code": "AUDIENCE_SCOPE_INVALID", "step": "audience", "field": "offering_id",
                "message": "作业归属的授课范围无效", "reason": "offering_scope_invalid",
                "reason_code": "AUDIENCE_SCOPE_INVALID", "fields": {},
            })

    effective: set[int] = set()
    if course is not None:
        try:
            effective = set(effective_student_ids(
                db, task_type="assignment", task_id=assignment.id, course=course,
                current=lock, shared=lock,
            ))
        except HTTPException as exc:
            if not blockers:
                code, message, fields = _http_detail(exc)
                blockers.append({
                    "code": code, "step": "audience", "field": "audience",
                    "message": message, "reason": message, "reason_code": code,
                    "fields": fields,
                })
    had_audience_blocker = bool(blockers)
    if mode == "selected_classes" and not class_ids:
        blockers.append({
            "code": "AUDIENCE_CLASS_REQUIRED", "step": "audience",
            "field": "audience_class_ids",
            "message": "指定班级发布时必须至少选择一个教学班",
            "reason": "selected_classes_without_class", "reason_code": "AUDIENCE_CLASS_REQUIRED",
            "fields": {},
        })
    elif mode == "whitelist_only" and not include_ids:
        blockers.append({
            "code": "AUDIENCE_WHITELIST_REQUIRED", "step": "audience",
            "field": "whitelist_student_ids",
            "message": "仅白名单发布时必须至少选择一名学生",
            "reason": "whitelist_without_student", "reason_code": "AUDIENCE_WHITELIST_REQUIRED",
            "fields": {},
        })
    elif not had_audience_blocker and not effective:
        blockers.append({
            "code": "AUDIENCE_EMPTY", "step": "audience", "field": "audience",
            "message": "发布范围为空，请设置考生/学生范围",
            "reason": "effective_audience_empty", "reason_code": "AUDIENCE_EMPTY", "fields": {},
        })
    classes = []
    if class_ids:
        for row in db.scalars(
            select(TeachingClass).where(TeachingClass.id.in_(class_ids)).order_by(TeachingClass.id)
        ).all():
            classes.append({"id": row.id, "code": getattr(row, "code", None),
                            "name": getattr(row, "name", None)})
    audience = {
        "mode": mode,
        "class_ids": class_ids,
        "classes": classes,
        "whitelist_student_ids": include_ids,
        "excluded_student_ids": exclude_ids,
        "excluded_count": len(exclude_ids),
        "target_count": len(effective),
        "target_student_ids": sorted(effective),
    }
    return audience, blockers, effective


def _rubric_state(db: Session, question: JudgeQuestion, ai_ready: bool) -> dict:
    from app.services.rubric_service import build_question_snapshot, get_latest_locked_rubric

    required = (question.grading_mode or "legacy") != "legacy"
    if not required:
        return {"required": False, "ready": True, "locked_rubric_id": None,
                "locked_version": None, "will_generate": False}
    existing = get_latest_locked_rubric(db, kind="assignment", question_id=question.id)
    snapshot = build_question_snapshot(
        title=question.title, description=question.description,
        function_name=question.function_name, teacher_constraints=question.teacher_constraints,
        test_groups=question.test_groups, reference_solution=question.reference_solution,
    )
    hash_snapshot = {k: v for k, v in snapshot.items() if k != "reference_solution"}
    matches = existing is not None and _sha256(hash_snapshot) == existing.source_hash
    return {
        "required": True,
        "ready": matches,
        "locked_rubric_id": existing.id if existing is not None else None,
        "locked_version": existing.version if existing is not None else None,
        "will_generate": bool(ai_ready and not matches),
    }


def _gradebook_structure(db: Session, offering_id: int):
    book = db.scalar(select(Gradebook).where(Gradebook.offering_id == offering_id))
    if book is not None:
        categories = list(db.scalars(
            select(GradebookCategory).where(GradebookCategory.gradebook_id == book.id)
            .order_by(GradebookCategory.id)
        ).all())
        return book, [(c.id, c.key, c.title) for c in categories]
    template = book_config_for(db, offering_id)
    return None, [(None, item["key"], item["title"]) for item in template]


def preview_gradebook_destination(db: Session, assignment: Assignment, *,
                                  enabled: bool = True,
                                  category_key: str | None = None) -> tuple[dict, list[dict]]:
    """Read-only preview of the gradebook destination (no writes to gradebook)."""
    blockers: list[dict] = []
    offering_id = assignment.offering_id
    if offering_id is None:
        return {
            "applicable": False, "offering_id": None, "will_bind": False,
            "action": "unassigned", "category_key": None, "category_title": None,
            "category_id": None, "already_bound": False, "column_id": None,
            "column_inactive": None, "requires_confirmation": False,
            "message": "课程模板未安排教学班，不进入班级成绩册",
        }, blockers
    key = category_key or DEFAULT_CATEGORY_KEY
    offering = db.get(CourseOffering, offering_id)
    if offering is None or offering.course_id != assignment.course_id:
        blockers.append({
            "code": "GRADEBOOK_SCOPE_INVALID", "step": "gradebook",
            "field": "offering_id", "message": "作业归属的教学班无效，无法写入成绩册",
            "reason": "offering_scope_invalid", "reason_code": "GRADEBOOK_SCOPE_INVALID",
        })
        return {
            "applicable": True, "offering_id": offering_id, "will_bind": False,
            "action": "blocked", "category_key": key, "category_title": None,
            "category_id": None, "already_bound": False, "column_id": None,
            "column_inactive": None, "requires_confirmation": False,
            "message": "作业归属的教学班无效",
        }, blockers
    book, categories = _gradebook_structure(db, offering_id)
    category = next((row for row in categories if row[1] == key), None)
    column = db.scalar(
        select(GradebookColumn).join(Gradebook, Gradebook.id == GradebookColumn.gradebook_id)
        .where(Gradebook.offering_id == offering_id,
               GradebookColumn.source_kind == "assignment",
               GradebookColumn.source_id == assignment.id)
    )
    destination: dict = {
        "applicable": True, "offering_id": offering_id, "will_bind": False,
        "action": "none", "category_key": None, "category_title": None,
        "category_id": None, "already_bound": column is not None,
        "column_id": column.id if column is not None else None,
        "column_inactive": bool(column.inactive) if column is not None else None,
        "requires_confirmation": False, "message": "",
    }
    if column is not None:
        existing_category = next((row for row in categories if row[0] == column.category_id), None)
        if existing_category is not None:
            destination.update(category_key=existing_category[1],
                               category_title=existing_category[2],
                               category_id=existing_category[0])
    if not enabled:
        if column is None:
            destination.update(action="none", will_bind=False,
                               message="本次发布不计入课程总评，不创建成绩册分项")
            return destination, blockers
        if column.inactive:
            destination.update(action="noop", will_bind=False,
                               message=f"该作业已取消计入「{destination['category_title'] or '成绩册'}」，保持不变")
            return destination, blockers
        destination.update(action="deactivate", will_bind=False, requires_confirmation=True,
                           message=f"将取消计入「{destination['category_title'] or '成绩册'}」；"
                                   "若已有成绩或已发布快照，确认时会要求二次确认影响范围")
        return destination, blockers
    # enabled
    if category is None:
        message = f"成绩册没有分类「{key}」，请先补充分类或选择其他计分去向"
        blockers.append({
            "code": "GRADEBOOK_CATEGORY_NOT_FOUND", "step": "gradebook",
            "field": "gradebook_binding.category_key", "message": message,
            "reason": "gradebook_category_missing", "reason_code": "GRADEBOOK_CATEGORY_NOT_FOUND",
            "fields": {"category_key": key, "available_categories": [row[1] for row in categories]},
        })
        destination.update(action="blocked", will_bind=False, category_key=key,
                           message=message)
        return destination, blockers
    category_id, _, category_title = category
    if book is None:
        template_columns = next(
            (item.get("columns", []) for item in book_config_for(db, offering_id)
             if item.get("key") == key), [],
        )
        if len(template_columns) >= MAX_COLUMNS_PER_CATEGORY:
            message = f"该成绩分类最多计入 {MAX_COLUMNS_PER_CATEGORY} 个分项，请改选其他分类或取消计入总评"
            blockers.append({
                "code": "GRADEBOOK_CATEGORY_FULL", "step": "gradebook",
                "field": "gradebook_binding.category_key", "message": message,
                "reason": "gradebook_category_full", "reason_code": "GRADEBOOK_CATEGORY_FULL",
                "fields": {"category_key": key},
            })
            destination.update(action="blocked", category_key=key, category_title=category_title,
                               message=message)
            return destination, blockers
        destination.update(action="bind", will_bind=True, category_key=key,
                           category_title=category_title, category_id=None,
                           message=f"发布后计入「{category_title}」分类（将创建成绩册分项）")
        return destination, blockers
    same_category = column is not None and column.category_id == category_id
    if column is not None and not column.inactive and same_category:
        destination.update(action="noop", will_bind=True, category_key=key,
                           category_title=category_title, category_id=category_id,
                           message=f"该作业已计入「{category_title}」，本次不改变计分去向")
        return destination, blockers
    active_columns = db.scalar(
        select(func.count()).select_from(GradebookColumn).where(
            GradebookColumn.gradebook_id == book.id,
            GradebookColumn.category_id == category_id,
            GradebookColumn.inactive.is_(False),
        )
    ) or 0
    if active_columns >= MAX_COLUMNS_PER_CATEGORY:
        message = f"该成绩分类最多计入 {MAX_COLUMNS_PER_CATEGORY} 个分项，请改选其他分类或取消计入总评"
        blockers.append({
            "code": "GRADEBOOK_CATEGORY_FULL", "step": "gradebook",
            "field": "gradebook_binding.category_key", "message": message,
            "reason": "gradebook_category_full", "reason_code": "GRADEBOOK_CATEGORY_FULL",
            "fields": {"category_key": key, "category_id": category_id},
        })
        destination.update(action="blocked", will_bind=False, category_key=key,
                           category_title=category_title, category_id=category_id,
                           message=message)
        return destination, blockers
    if column is None:
        destination.update(action="bind", will_bind=True, category_key=key,
                           category_title=category_title, category_id=category_id,
                           message=f"发布后计入「{category_title}」分类")
        return destination, blockers
    action = "reactivate" if (column.inactive and same_category) else "rebind"
    destination.update(action=action, will_bind=True, category_key=key,
                       category_title=category_title, category_id=category_id,
                       requires_confirmation=True,
                       message=f"将调整计分去向为「{category_title}」；若已有成绩或已发布快照，"
                               "确认时会要求二次确认影响范围")
    return destination, blockers


def _add_step(blockers_accum: list[dict], warnings_accum: list[dict], step_summary: list[dict],
              key: str, label: str) -> None:
    b = sum(1 for item in blockers_accum if item.get("step") == key)
    w = sum(1 for item in warnings_accum if item.get("step") == key)
    status = "blocked" if b else ("warning" if w else "ok")
    step_summary.append({"key": key, "label": label, "status": status,
                         "blocker_count": b, "warning_count": w})


def _build_preflight_from_state(db: Session, assignment: Assignment, state: dict, *,
                                settings: Settings, now: datetime,
                                binding_enabled: bool, binding_category_key: str | None,
                                lock: bool = False) -> dict:
    now = as_utc(now)
    questions: list[JudgeQuestion] = state["questions"]
    blockers: list[dict] = []
    warnings: list[dict] = []

    # ── questions ──
    if not questions:
        blockers.append({
            "code": "ASSIGNMENT_HAS_NO_QUESTIONS", "step": "questions",
            "field": "questions", "message": "作业必须至少包含一道题才能发布",
            "reason": "no_questions", "reason_code": "ASSIGNMENT_HAS_NO_QUESTIONS",
        })

    # ── schedule ──
    due_at = as_utc(assignment.due_at)
    is_past = due_at is not None and due_at <= now
    schedule = {"due_at": due_at, "has_deadline": due_at is not None,
                "is_past": is_past, "server_now": now, "timezone": "UTC"}
    if is_past:
        warnings.append({
            "code": "DUE_AT_PAST", "step": "schedule", "field": "due_at",
            "message": f"截止时间 {due_at.isoformat()} 已过，发布后学生将无法提交；如需开放提交请先调整截止时间",
            "reason": "deadline_in_the_past", "reason_code": "DUE_AT_PAST",
        })

    # ── audience ──
    audience, audience_blockers, effective_ids = state["audience_state"]
    blockers.extend(audience_blockers)

    # ── environment ──
    environment, env_blockers = _evaluate_environment(db, assignment, questions)
    blockers.extend(env_blockers)

    # ── grading rules ──
    ai_ready = bool(getattr(settings, "ai_ready", False))
    grading_rules: list[dict] = []
    grading_blockers: list[dict] = []
    for index, question in enumerate(questions, 1):
        diagnosis = versions.diagnose_question_baseline(
            db, question_kind="assignment", question=question, lock=lock,
        )
        rule_issues: list[dict] = []
        for issue in diagnosis["issues"]:
            rule_issues.append({
                "code": issue["code"], "message": issue["message"], "step": "grading_version",
                "substep": issue.get("step"),
                "reason": issue.get("reason"), "reason_code": issue.get("reason_code") or issue["code"],
                "question_id": question.id, "question_index": index,
                "question_title": question.title,
                "version_id": issue.get("version_id"),
                "version_number": issue.get("version_number"),
                "case_count": issue.get("case_count"),
                "spec_digest": issue.get("spec_digest"),
                "source_digest": issue.get("source_digest"),
                "fields": {"version_status": issue.get("version_status"),
                           "legacy_code": "GRADING_VERSION_REQUIRED"},
            })
            if assignment.status != "published":
                grading_blockers.append({
                    "code": "GRADING_VERSION_REQUIRED",
                    "message": (
                        f"第 {index} 题（题 ID {question.id}，{question.title}）缺少已启用的可信逐例隔离评分版本："
                        f"{issue['message']}"
                    ),
                    "step": "grading_version", "substep": issue.get("step"),
                    "reason": issue.get("reason") or issue["message"],
                    "reason_code": issue.get("reason_code") or issue["code"],
                    "question_id": question.id, "question_index": index,
                    "question_title": question.title,
                    "version_id": issue.get("version_id"),
                    "version_number": issue.get("version_number"),
                    "case_count": issue.get("case_count"),
                    "spec_digest": issue.get("spec_digest"),
                    "source_digest": issue.get("source_digest"),
                    "fields": {"legacy_code": "GRADING_VERSION_REQUIRED",
                               "version_status": issue.get("version_status")},
                })
        rubric = _rubric_state(db, question, ai_ready)
        if rubric["required"]:
            if not ai_ready:
                message = "发布含 AI 评分的题目需要配置 DAI_AI_API_KEY"
                blockers.append({
                    "code": "AI_NOT_READY", "step": "ai_rubric", "field": "ai",
                    "message": f"第 {index} 题（{question.title}）：{message}",
                    "reason": message, "reason_code": "AI_NOT_READY",
                    "question_id": question.id, "question_index": index,
                    "question_title": question.title,
                })
            elif rubric["will_generate"]:
                warnings.append({
                    "code": "RUBRIC_WILL_BE_GENERATED", "step": "ai_rubric",
                    "field": "rubric", "question_id": question.id,
                    "question_index": index, "question_title": question.title,
                    "message": f"第 {index} 题（{question.title}）缺少与当前题面一致的已锁定 Rubric，发布时将调用 AI 生成",
                    "reason": "rubric_missing_or_stale", "reason_code": "RUBRIC_WILL_BE_GENERATED",
                })
        grading_rules.append({
            "question_id": question.id,
            "question_index": index,
            "title": question.title,
            "grading_mode": question.grading_mode,
            "ready": diagnosis["ready"],
            "current_grading_version_id": diagnosis["current_grading_version_id"],
            "active_version": diagnosis["active_version"],
            "executable_version": diagnosis["executable_version"],
            "latest_version": diagnosis["latest_version"],
            "issues": rule_issues,
            "rubric": rubric,
        })
    blockers.extend(grading_blockers)
    rules_ready = all(rule["ready"] for rule in grading_rules) if grading_rules else True

    # ── gradebook destination ──
    gradebook, gradebook_blockers = preview_gradebook_destination(
        db, assignment, enabled=binding_enabled, category_key=binding_category_key,
    )
    blockers.extend(gradebook_blockers)

    steps: list[dict] = []
    _add_step(blockers, warnings, steps, "questions", "至少一道题")
    _add_step(blockers, warnings, steps, "schedule", "截止时间")
    _add_step(blockers, warnings, steps, "audience", "发布范围")
    _add_step(blockers, warnings, steps, "environment", "运行环境")
    _add_step(blockers, warnings, steps, "grading_version", "逐题评分规则")
    _add_step(blockers, warnings, steps, "ai_rubric", "AI Rubric")
    _add_step(blockers, warnings, steps, "gradebook", "计分去向")

    environment_ready = not any(item.get("step") == "environment" for item in blockers)
    return {
        "assignment_id": assignment.id,
        "title": assignment.title,
        "status": assignment.status,
        "course_id": assignment.course_id,
        "offering_id": assignment.offering_id,
        "already_published": assignment.status == "published",
        "ready": not blockers,
        "revision": state["revision"],
        "digest": state["digest"],
        "server_now": now,
        "question_count": len(questions),
        "effective_due_at": due_at,
        "schedule": schedule,
        "audience": audience,
        "target_count": len(effective_ids),
        "excluded_count": len(audience["excluded_student_ids"]),
        "environment": environment,
        "environment_ready": environment_ready,
        "grading_rules": grading_rules,
        "rules_ready": rules_ready,
        "gradebook": gradebook,
        "blockers": blockers,
        "warnings": warnings,
        "steps": steps,
    }


def build_publish_preflight(db: Session, assignment: Assignment, *,
                            settings: Settings, now: datetime | None = None,
                            binding_enabled: bool = True,
                            binding_category_key: str | None = None) -> dict:
    """Read-only preflight; never mutates or calls external services."""
    now = utc_now() if now is None else now
    state = collect_publish_state(db, assignment, lock=False)
    return _build_preflight_from_state(
        db, assignment, state, settings=settings, now=now,
        binding_enabled=binding_enabled, binding_category_key=binding_category_key,
    )


# ── confirm publish (single transaction) ───────────────────────────────────


def confirm_publish(db: Session, assignment: Assignment, *, actor, expected_revision: str,
                    expected_digest: str | None, gradebook_binding,
                    settings: Settings, now: datetime | None = None) -> dict:
    """Confirm-publish inside one transaction; stale or blocked requests never publish.

    The caller has already verified write permission via
    ``ensure_assignment_manager`` (POST), which takes the course/offering lock
    and locks the assignment row.  This function additionally re-reads the
    assignment with ``FOR UPDATE`` and gathers the publish state from current
    reads under that lock.
    """
    now = as_utc(now) if now is not None else utc_now()
    current = db.scalar(
        select(Assignment).where(Assignment.id == assignment.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if current is None:
        raise api_error(404, "ASSIGNMENT_NOT_FOUND", "作业不存在")
    assignment = current
    state = collect_publish_state(db, assignment, lock=True)
    revision, digest = state["revision"], state["digest"]
    stale_revision = expected_revision != revision
    stale_digest = expected_digest is not None and expected_digest != digest
    if stale_revision or stale_digest:
        raise api_error(
            409, "ASSIGNMENT_PUBLISH_STALE", "作业草稿已变化，请重新预检后再发布",
            fields={
                "reason": "STALE_DIGEST" if not stale_revision else "STALE_REVISION",
                "expected_revision": expected_revision,
                "expected_digest": expected_digest,
                "revision": revision,
                "digest": digest,
                "current_revision": revision,
                "current_digest": digest,
            },
        )
    binding = gradebook_binding
    enabled = True if binding is None else bool(binding.enabled)
    category_key = binding.category_key if binding is not None else None
    preflight = _build_preflight_from_state(
        db, assignment, state, settings=settings, now=now,
        binding_enabled=enabled, binding_category_key=category_key,
        lock=True,
    )
    blockers = preflight["blockers"]
    if blockers:
        raise api_error(
            409, "ASSIGNMENT_PUBLISH_BLOCKED",
            "作业尚未满足发布条件：" + "；".join(item["message"] for item in blockers[:3]),
            fields={"revision": revision, "digest": digest, "blockers": blockers},
        )
    already_published = assignment.status == "published"
    if already_published:
        # Idempotent replay of the same revision: no writes, no duplicate binding.
        return {
            "assignment": assignment, "revision": revision, "digest": digest,
            "already_published": True, "gradebook_destination": preflight["gradebook"],
        }
    from app.services.ai_client import DeepSeekClient, AIServiceError
    from app.services.op_metrics import ai_metrics_sink
    from app.services.rubric_service import (
        ensure_locked_rubrics_for_publish,
        get_latest_locked_rubric,
    )

    non_legacy = [q for q in state["questions"] if (q.grading_mode or "legacy") != "legacy"]
    missing_rubric_snapshots: list[dict] = []
    if non_legacy:
        if not getattr(settings, "ai_ready", False):
            raise api_error(503, "AI_NOT_READY", "发布含 AI 评分的题目需要配置 DAI_AI_API_KEY")
        for q in non_legacy:
            if get_latest_locked_rubric(db, kind="assignment", question_id=q.id) is None:
                missing_rubric_snapshots.append({
                    "id": q.id,
                    "grading_mode": q.grading_mode,
                    "title": q.title,
                    "description": q.description,
                    "function_name": q.function_name,
                    "teacher_constraints": dict(q.teacher_constraints or {}),
                    "test_groups": list(q.test_groups or []),
                    "reference_solution": q.reference_solution,
                })

    if missing_rubric_snapshots:
        # Release all assignment/offering row locks before calling external AI.
        assignment_id = assignment.id
        db.rollback()
        from app.services.ai_accounting_service import bind_accounting_engine
        bind_accounting_engine(db.get_bind())
        try:
            with closing(DeepSeekClient(settings, metrics_sink=ai_metrics_sink())) as client:
                ensure_locked_rubrics_for_publish(db, client, missing_rubric_snapshots)
            db.commit()
        except AIServiceError as exc:
            db.rollback()
            raise api_error(503, "AI_RUBRIC_UNAVAILABLE", f"Rubric 生成失败: {exc}")
        except Exception:
            db.rollback()
            raise
        # Re-acquire authority + row locks in a fresh short transaction and re-verify readiness.
        from app.services.offering_service import task_content_manager

        assignment = db.scalar(
            select(Assignment).where(Assignment.id == assignment_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        if assignment is None:
            raise api_error(404, "ASSIGNMENT_NOT_FOUND", "作业不存在")
        task_content_manager(db, assignment, actor, write=True)
        state = collect_publish_state(db, assignment, lock=True)
        preflight = _build_preflight_from_state(
            db, assignment, state, settings=settings, now=now,
            binding_enabled=enabled, binding_category_key=category_key,
            lock=True,
        )
        if preflight["blockers"]:
            raise api_error(
                409, "ASSIGNMENT_PUBLISH_BLOCKED",
                "作业尚未满足发布条件：" + "；".join(item["message"] for item in preflight["blockers"][:3]),
                fields={"revision": state["revision"], "digest": state["digest"], "blockers": preflight["blockers"]},
            )
        if assignment.status == "published":
            return {
                "assignment": assignment, "revision": state["revision"], "digest": state["digest"],
                "already_published": True, "gradebook_destination": preflight["gradebook"],
            }

    try:
        assignment.status = "published"
        if assignment.published_at is None:
            assignment.published_at = now
        if assignment.offering_id:
            from app.services import gradebook_service as grades
            grades.sync_binding(
                db, assignment.offering_id, actor.id, "assignment", assignment.id,
                assignment.title, binding, DEFAULT_CATEGORY_KEY,
            )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(assignment)
    # 发布过程可能生成/更新 Rubric 或绑定分项；响应返回发布后真实修订，
    # 使同一页面紧接着的幂等重放仍能匹配。
    final_revision, final_digest = compute_assignment_revision(db, assignment)
    return {
        "assignment": assignment, "revision": final_revision, "digest": final_digest,
        "already_published": False, "gradebook_destination": preflight["gradebook"],
    }
