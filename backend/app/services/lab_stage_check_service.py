"""分关自动检查：可恢复扫描、判定调度、进度原子更新与教师决定（§3.3/§5.1/§6.2）。

数据流（DB 是唯一事实源，不依赖 kernel_worker 内联回调）：

    execute_cell 入队 KernelExecution（冻结观察声明与关卡输入摘要）
      → kernel worker 执行并把 evidence 与终态同事务落库
      → execute_cell 预先挂一条 queued 的 stage_check LabRun（claim 时等执行终态）
      → lab_worker 扫描兜底：为成功触发执行补齐 attempt + stage_check 任务
      → lab_processing 独立检查器判定（python 规则走隔离沙箱）
      → 本模块原子更新 LabStageProgress / LabStageAttempt 并解锁下一关

去重与幂等（§6.2）：

- 自动检查按 ``(execution_id, stage_id, input_digest)`` 唯一；同一执行重复投递返回旧行。
- 手工重试/教师决定按 ``(actor_id, client_request_id)`` 幂等。
- 旧结果晚到：输入摘要或内核代次与当前不符时只写历史（``superseded``），
  绝不覆盖当前有效通过状态。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, load_only

from app.errors import api_error
from app.models import ExperimentRecord, NotebookTemplateVersion
from app.models.kernel_exec import ACTIVE_EXECUTION_STATUSES, KernelExecution
from app.models.lab import (
    LAB_RUN_STAGE_CHECK,
    LabAssessment,
    LabRun,
    LabStageAttempt,
    LabStageFeedback,
    LabStageProgress,
)
from app.services import lab_cell_checks
from app.services import lab_progression_service as progression
from app.services.lab_progression_service import (
    ProgressionContext,
    canonical_digest,
)

ACTIVE_LAB_RUN_STATUSES = progression.ACTIVE_LAB_RUN_STATUSES
STAGE_CHECK_SOURCE_AUTO = "auto"
STAGE_CHECK_SOURCE_MANUAL = "manual"
STAGE_CHECK_SOURCE_TEACHER = "teacher"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class StageCheckScanState:
    """Worker 本地 keyset 游标；进程重启后从 0 重扫，靠数据库去重保证幂等。"""

    after_id: int = 0
    high_water: int | None = None
    resume_after: int = 0

    def reset(self) -> None:
        self.after_id = 0
        self.high_water = None
        self.resume_after = 0

    def bounds(self, db: Session):
        # 多学生可以倒序完成。冻结本轮上界，持续入队也不妨碍下一轮回看低 ID。
        if self.high_water is None:
            self.high_water = db.scalar(select(func.max(KernelExecution.id))) or 0
            self.resume_after = self.high_water
            if self.high_water > self.after_id:
                pending = db.scalar(select(KernelExecution.id).where(
                    KernelExecution.id > self.after_id,
                    KernelExecution.id <= self.high_water,
                    KernelExecution.stage_id.is_not(None),
                    KernelExecution.status.in_(ACTIVE_EXECUTION_STATUSES),
                ).order_by(KernelExecution.id).limit(1))
                if pending is not None:
                    self.resume_after = pending - 1
        return (KernelExecution.id > self.after_id) & (KernelExecution.id <= self.high_water)

    def advance(self, rows) -> None:
        if len(rows) < 20 or rows[-1].id >= self.high_water:
            # 仅回看扫描时尚未完成的区间，不在每个空闲轮次重扫全表。
            self.after_id = self.resume_after
            self.high_water = None
        else:
            self.after_id = rows[-1].id


# ── 读取与去重辅助 ─────────────────────────────────────────────────────────


def _attempt_for_execution(db: Session, execution_id: int) -> LabStageAttempt | None:
    return db.scalar(select(LabStageAttempt).where(
        LabStageAttempt.execution_id == execution_id,
        LabStageAttempt.source == STAGE_CHECK_SOURCE_AUTO,
    ).order_by(LabStageAttempt.id.desc()))


def _run_for_execution(db: Session, record_id: int, execution_id: int) -> LabRun | None:
    """按 request_key / snapshot.execution_id 查既有 stage_check 任务（不设固定近 20 条上限）。"""
    direct = db.scalar(select(LabRun).where(
        LabRun.record_id == record_id,
        LabRun.kind == LAB_RUN_STAGE_CHECK,
        LabRun.request_key == _run_request_key(execution_id),
    ).order_by(LabRun.id.desc()))
    if direct is not None:
        return direct
    for row in db.scalars(select(LabRun).where(
        LabRun.record_id == record_id,
        LabRun.kind == LAB_RUN_STAGE_CHECK,
    ).order_by(LabRun.id.desc()).execution_options(yield_per=100)):
        if int((row.snapshot or {}).get("execution_id") or 0) == int(execution_id):
            return row
    return None


def _run_request_key(execution_id: int) -> str:
    return f"stage_check:{int(execution_id)}"


def _evidence_for_execution(execution: KernelExecution) -> dict | None:
    evidence = getattr(execution, "evidence", None)
    if not isinstance(evidence, dict) or not evidence:
        return None
    return copy.deepcopy(evidence)


def _mirror_kernel_generation(db: Session, record: ExperimentRecord,
                              execution: KernelExecution) -> int:
    """把证据里的内核代次镜像到 LabRecord（代次只增不减，用于旧证据判定）。"""
    from app.models.lab import LabRecord

    binding = db.get(LabRecord, record.id)
    current = int(getattr(binding, "kernel_generation", 0) or 0)
    evidence = _evidence_for_execution(execution) or {}
    generation = evidence.get("kernel_generation")
    if isinstance(generation, bool) or not isinstance(generation, int):
        return current
    if binding is not None and generation > current:
        binding.kernel_generation = generation
        return generation
    return current


def _input_digest_for_execution(ctx: ProgressionContext,
                                execution: KernelExecution) -> str:
    frozen = (execution.context or {}).get("stage_input_digest")
    stage_id = execution.stage_id or ctx.stage_for_cell.get(execution.cell_id)
    current = ctx.digests.get(stage_id or "")
    return str(frozen or current or "")


def _build_check_run(db: Session, record: ExperimentRecord,
                     ctx: ProgressionContext,
                     execution: KernelExecution, attempt: LabStageAttempt,
                     *, source: str, request_key: str | None = None,
                     owner_id: int | None = None) -> LabRun:
    """创建 queued 的 stage_check 任务；claim 时会等触发执行进入终态。"""
    config = copy.deepcopy(ctx.assessment.config or {})
    snapshot = {
        "stage_id": execution.stage_id or ctx.stage_for_cell.get(execution.cell_id),
        "execution_id": execution.id,
        "attempt_id": attempt.id,
        "trigger_cell_id": execution.cell_id,
        "input_digest": attempt.input_digest,
        "evidence_digest": getattr(execution, "evidence_digest", None),
        "kernel_generation": attempt.kernel_generation,
        "source": source,
        "assessment_hash": ctx.assessment.config_hash,
        "assessment_config": config,
        "template_version_id": ctx.assessment.template_version_id,
        "environment_version_id": ctx.assessment.config.get("environment_version_id"),
        "cells": copy.deepcopy(ctx.cells),
    }
    image_ref = None
    environment_id = (ctx.config.get("environment_version_id")
                      or getattr(record, "environment_version_id", None))
    if environment_id is not None:
        from app.services.environment_service import resolve_run_image_ref

        try:
            image_ref = resolve_run_image_ref(db, environment_id)
        except Exception:  # 环境暂不可用：普通检查仍可判定，python 检查按证据不足处理
            image_ref = None
    if image_ref is not None:
        snapshot["image_ref"] = image_ref
    resources = copy.deepcopy(
        config.get("evaluation_resources") or config.get("resources") or {})
    run = LabRun(
        owner_id=owner_id or record.student_id,
        kind=LAB_RUN_STAGE_CHECK,
        status="queued",
        record_id=record.id,
        assessment_id=ctx.assessment.id,
        snapshot=snapshot,
        resources=resources,
        request_key=request_key,
    )
    db.add(run)
    db.flush()
    return run


# ── 自动检查：执行完成 → attempt + stage_check 任务 ─────────────────────────


def _stage_effective_passed(db: Session, record: ExperimentRecord,
                            stage_id: str, digest: str) -> bool:
    row = db.scalar(select(LabStageProgress).where(
        LabStageProgress.record_id == record.id,
        LabStageProgress.stage_id == stage_id))
    return bool(row is not None and row.status in progression.STAGE_EFFECTIVE_PASSED
                and row.input_digest == digest)


def enqueue_for_execution(db: Session, record: ExperimentRecord,
                          ctx: ProgressionContext, execution: KernelExecution,
                          settings=None, *, at_admission: bool = False) -> LabRun | None:
    """为一次「成功完成且带关卡上下文」的触发执行挂自动检查（幂等）。

    返回新建/已存在的 stage_check 任务；执行不属于触发格、证据与当前内容摘要
    不符或本关已按同一摘要通过时返回 ``None``（重复扫描不会重复创建）。

    ``at_admission=True`` 用于 ``execute_cell`` 刚入队时：此时还没有证据，创建
    ``pending`` 尝试与 queued 任务，由 claim 侧等待执行终态；扫描补齐路径
    （``at_admission=False``）遇到无证据的已终态执行才记为「证据不足」。
    """
    stage_id = execution.stage_id or ctx.stage_for_cell.get(execution.cell_id)
    if not stage_id or stage_id not in ctx.stage_by_id:
        return None
    trigger = ctx.trigger_by_stage.get(stage_id)
    if trigger != execution.cell_id:
        return None
    if not at_admission and execution.status != "succeeded":
        return None
    existing_attempt = _attempt_for_execution(db, execution.id)
    if existing_attempt is not None:
        existing_run = _run_for_execution(db, record.id, execution.id)
        if existing_run is not None:
            return existing_run
        return _build_check_run(db, record, ctx, execution, existing_attempt,
                                source=existing_attempt.source,
                                request_key=_run_request_key(execution.id))
    digest = _input_digest_for_execution(ctx, execution)
    current_digest = ctx.digests.get(stage_id) or ""
    frozen = (execution.context or {}).get("stage_input_digest")
    evidence = _evidence_for_execution(execution)
    kernel_generation = _mirror_kernel_generation(db, record, execution)

    def _make_attempt(status: str, *, result: dict | None = None) -> LabStageAttempt:
        attempt = LabStageAttempt(
            record_id=record.id,
            assessment_id=ctx.assessment.id,
            stage_id=stage_id,
            execution_id=execution.id,
            kernel_generation=kernel_generation,
            source=STAGE_CHECK_SOURCE_AUTO,
            status=status,
            input_digest=digest,
            evidence_digest=getattr(execution, "evidence_digest", None),
            evidence_ref={"execution_id": execution.id,
                          "kernel_generation": kernel_generation,
                          "evidence_digest": getattr(execution, "evidence_digest", None),
                          "trigger_cell_id": execution.cell_id},
            result=result or {},
            started_at=_utcnow(),
        )
        try:
            with db.begin_nested():
                db.add(attempt)
                db.flush()
        except IntegrityError:
            existing = _attempt_for_execution(db, execution.id)
            if existing is not None:
                return existing
            raise
        return attempt

    if not evidence and at_admission:
        attempt = _make_attempt("pending")
        run = _build_check_run(db, record, ctx, execution, attempt,
                               source=STAGE_CHECK_SOURCE_AUTO,
                               request_key=_run_request_key(execution.id))
        db.commit()
        return run
    if not at_admission:
        states = progression.computed_states(db, record, ctx)
        stage_state = states.get(stage_id)
        if stage_state is None or not stage_state.unlocked or stage_state.status == "locked":
            # 前置必做关未通过：只留历史 superseded 尝试，不创建检查任务也不改变进度（§6.5）。
            attempt = _make_attempt("superseded", result={
                "checks": [], "summary": {},
                "stage_status": "superseded",
                "unavailable_reason": "stage locked",
            })
            attempt.finished_at = _utcnow()
            db.commit()
            return None
    if not evidence:
        # 无结构化证据：记录一次不可用尝试供教师/学生看到「检查证据不足」，不阻塞扫描。
        attempt = _make_attempt("error", result={
            "checks": [], "summary": {},
            "stage_status": lab_cell_checks.CHECK_UNAVAILABLE,
            "unavailable_reason": "missing evidence",
        })
        attempt.finished_at = _utcnow()
        db.commit()
        return None
    if frozen and current_digest and frozen != current_digest:
        # 执行时的内容与当前作答不一致：旧结果只写历史（§3.4 / A09）。
        attempt = _make_attempt("superseded", result={
            "checks": [], "summary": {},
            "stage_status": "superseded",
            "unavailable_reason": "input digest changed",
        })
        attempt.finished_at = _utcnow()
        db.commit()
        return None
    if _stage_effective_passed(db, record, stage_id, current_digest or digest):
        # 同一内容摘要已经通过：重复调试不需要再生成检查尝试（历史通过依据仍有效）。
        db.commit()
        return None
    attempt = _make_attempt("pending")
    run = _build_check_run(db, record, ctx, execution, attempt,
                           source=STAGE_CHECK_SOURCE_AUTO,
                           request_key=_run_request_key(execution.id))
    db.commit()
    if settings is not None:
        from app.services import kernel_queue

        kernel_queue.publish_wakeup(settings, None)
    return run


def scan_stage_checks(db: Session, settings=None,
                      scan: StageCheckScanState | None = None) -> int:
    """可恢复扫描：为已成功完成、尚未挂检查的触发执行补建任务。

    - keyset 游标 ``after_id`` 保证每轮有界；进程重启重新扫描，数据库去重兜底；
    - release/后续执行只按 `succeeded` 处理；失败/超时执行不产生过关检查。
    """
    state = scan if scan is not None else StageCheckScanState()
    attempted = select(LabStageAttempt.id).where(
        LabStageAttempt.execution_id == KernelExecution.id,
        LabStageAttempt.source == STAGE_CHECK_SOURCE_AUTO,
    ).exists()
    candidates = list(db.scalars(select(KernelExecution).options(load_only(
        KernelExecution.record_id, KernelExecution.cell_id, KernelExecution.stage_id,
        KernelExecution.context, KernelExecution.evidence, KernelExecution.evidence_digest,
    )).where(
        KernelExecution.status == "succeeded",
        KernelExecution.stage_id.is_not(None),
        state.bounds(db),
        ~attempted,
    ).order_by(KernelExecution.id).limit(20)))
    state.advance(candidates)
    handled = 0
    for execution in candidates:
        record = db.get(ExperimentRecord, execution.record_id)
        if record is None:
            continue
        try:
            ctx = progression.load_context(db, record)
        except Exception:
            db.rollback()
            continue
        if ctx is None:
            continue
        try:
            run = enqueue_for_execution(db, record, ctx, execution, settings)
        except Exception:
            db.rollback()
            continue
        if run is not None:
            handled += 1
    return handled


def _succeeded_later(record_id, execution_id):
    later = aliased(KernelExecution)
    return select(later.id).where(
        later.record_id == record_id, later.id > execution_id,
        later.stage_id.is_not(None), later.status == "succeeded",
    ).exists()


def scan_runtime_state(db: Session, settings=None,
                       scan: StageCheckScanState | None = None) -> int:
    """仅应用尚未被同一记录后续成功执行取代的内核丢失事件。"""
    from app.models.lab import LabRecord

    state = scan if scan is not None else StageCheckScanState()
    rows = db.execute(select(
        KernelExecution.id, KernelExecution.record_id, KernelExecution.evidence,
        LabRecord.kernel_generation, LabRecord.runtime_state,
    ).join(LabRecord, LabRecord.record_id == KernelExecution.record_id).where(
        KernelExecution.stage_id.is_not(None),
        KernelExecution.status.in_(("failed", "timeout", "cancelled")),
        KernelExecution.state_lost.is_(True),
        state.bounds(db),
        ~_succeeded_later(KernelExecution.record_id, KernelExecution.id),
    ).order_by(KernelExecution.id).limit(20)).all()
    changed = 0
    for execution_id, record_id, evidence, current, runtime_state in reversed(rows):
        generation = evidence.get("kernel_generation") if isinstance(evidence, dict) else None
        if not isinstance(generation, int) or isinstance(generation, bool):
            generation = current
        if (generation < current or runtime_state == "unavailable"
                or (generation == current and runtime_state == "restore_required")):
            continue
        # 恢复计划的每一步也是一条分关执行。按 ID 复核，不依赖秒级时间，
        # 并在写入时检查状态和代次，避免旧轮询结果覆盖并发完成的恢复。
        changed += db.execute(update(LabRecord).where(
            LabRecord.record_id == record_id,
            LabRecord.kernel_generation == current,
            LabRecord.runtime_state == runtime_state,
            ~_succeeded_later(record_id, execution_id),
        ).values(runtime_state="restore_required", kernel_generation=generation)
            .execution_options(synchronize_session=False)).rowcount
    if changed:
        db.commit()
    else:
        db.rollback()
    # 轮询有界且必须回绕：旧 ID 的在途执行也可能晚于新任务结束。
    state.advance(rows)
    return changed


# ── 学生手工重试检查 ───────────────────────────────────────────────────────


def latest_valid_execution(db: Session, record: ExperimentRecord,
                           ctx: ProgressionContext,
                           stage_id: str) -> KernelExecution | None:
    """本关触发格的最近一次「内容摘要仍有效」的成功执行（重试检查用）。"""
    trigger = ctx.trigger_by_stage.get(stage_id)
    if trigger is None:
        return None
    digest = ctx.digests.get(stage_id)
    executions = db.scalars(select(KernelExecution).where(
        KernelExecution.record_id == record.id,
        KernelExecution.cell_id == trigger,
        KernelExecution.status == "succeeded",
        KernelExecution.evidence.is_not(None),
    ).order_by(KernelExecution.id.desc()).execution_options(yield_per=50))
    from app.models.lab import LabRecord

    binding = db.get(LabRecord, record.id)
    current_generation = int(getattr(binding, "kernel_generation", 0) or 0)
    for execution in executions:
        evidence = _evidence_for_execution(execution) or {}
        if not evidence:
            continue
        frozen = (execution.context or {}).get("stage_input_digest")
        effective_digest = str(frozen or digest or "")
        if frozen and digest and frozen != digest:
            continue
        generation = evidence.get("kernel_generation")
        has_valid_generation = isinstance(generation, int) and not isinstance(generation, bool)
        if current_generation > 0:
            if not has_valid_generation or generation < current_generation:
                continue
        elif has_valid_generation and generation < current_generation:
            continue
        _ = effective_digest
        return execution
    return None


def retry_stage_check(db: Session, record: ExperimentRecord, user,
                      stage_id: str, payload) -> dict:
    """使用当前有效证据重试检查（幂等；操作锁由调用方在写路径上校验）。"""
    ctx = progression.load_context(db, record)
    if ctx is None:
        raise api_error(409, "LAB_NOT_ENABLED", "此实验未启用分关学习")
    if stage_id not in ctx.stage_by_id:
        raise api_error(404, "STAGE_NOT_FOUND", "关卡不存在")
    states = progression.computed_states(db, record, ctx, current=True)
    if not states[stage_id].unlocked or states[stage_id].status == "locked":
        raise api_error(403, "STAGE_LOCKED", "请先完成前置关卡，本关尚未解锁")
    client_request_id = str(getattr(payload, "client_request_id", "") or "")
    existing = db.scalar(select(LabStageAttempt).where(
        LabStageAttempt.actor_id == user.id,
        LabStageAttempt.client_request_id == client_request_id))
    if existing is not None:
        run = _run_for_attempt(db, existing.id, record_id=existing.record_id)
        return {
            "id": existing.id,
            "attempt_id": existing.id,
            "run_id": run.id if run else None,
            "stage_id": existing.stage_id,
            "status": existing.status,
            "created": False,
        }
    progression.check_request_versions(db, record, payload)
    if progression.has_active_operation(db, record.id):
        raise api_error(409, "NOTEBOOK_OPERATION_ACTIVE",
                        "有执行、检查或恢复任务正在进行，请稍候")
    execution = latest_valid_execution(db, record, ctx, stage_id)
    if execution is None:
        raise api_error(409, "STAGE_EVIDENCE_STALE",
                        "当前没有有效的运行证据，请重新运行本关后再试")
    digest = ctx.digests.get(stage_id) or ""
    evidence = _evidence_for_execution(execution) or {}
    generation = evidence.get("kernel_generation")
    attempt = LabStageAttempt(
        record_id=record.id,
        assessment_id=ctx.assessment.id,
        stage_id=stage_id,
        execution_id=None,
        kernel_generation=generation if isinstance(generation, int) else None,
        source=STAGE_CHECK_SOURCE_MANUAL,
        status="pending",
        input_digest=digest,
        evidence_digest=getattr(execution, "evidence_digest", None),
        evidence_ref={"execution_id": execution.id,
                      "kernel_generation": generation,
                      "evidence_digest": getattr(execution, "evidence_digest", None)},
        result={},
        actor_id=user.id,
        client_request_id=client_request_id,
        started_at=_utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(attempt)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(LabStageAttempt).where(
            LabStageAttempt.actor_id == user.id,
            LabStageAttempt.client_request_id == client_request_id))
        if existing is None:
            raise
        run = _run_for_attempt(db, existing.id, record_id=existing.record_id)
        return {"id": existing.id, "attempt_id": existing.id,
                "run_id": run.id if run else None, "stage_id": stage_id,
                "status": existing.status, "created": False}
    run = _build_check_run(db, record, ctx, execution, attempt,
                           source=STAGE_CHECK_SOURCE_MANUAL,
                           request_key=f"stage_retry:{attempt.id}")
    db.commit()
    return {"id": attempt.id, "attempt_id": attempt.id, "run_id": run.id,
            "stage_id": stage_id, "status": "queued", "created": True}


def _run_for_attempt(db: Session, attempt_id: int, *, record_id: int | None = None) -> LabRun | None:
    retry_key = f"stage_retry:{int(attempt_id)}"
    direct_q = select(LabRun).where(
        LabRun.kind == LAB_RUN_STAGE_CHECK,
        LabRun.request_key == retry_key,
    )
    if record_id is not None:
        direct_q = direct_q.where(LabRun.record_id == record_id)
    direct = db.scalar(direct_q.order_by(LabRun.id.desc()))
    if direct is not None:
        return direct
    scan_q = select(LabRun).where(LabRun.kind == LAB_RUN_STAGE_CHECK)
    if record_id is not None:
        scan_q = scan_q.where(LabRun.record_id == record_id)
    for row in db.scalars(scan_q.order_by(LabRun.id.desc()).execution_options(yield_per=100)):
        if int((row.snapshot or {}).get("attempt_id") or 0) == int(attempt_id):
            return row
    return None


# ── 教师人工放行 / 撤销 ────────────────────────────────────────────────────


def _assert_teacher_authority(db: Session, record: ExperimentRecord, user) -> None:
    """教师决定权限：任课教师、入口所有者或管理员，且授课班/学期必须可写（§6.5）。"""
    from app.services.offering_service import require_offering
    from app.services.teaching_query_policy import lock_current_actor

    user = lock_current_actor(db, user)
    if user.role not in ("teacher", "admin"):
        raise api_error(403, "FORBIDDEN", "只有任课教师可以人工放行关卡")
    if record.offering_id:
        require_offering(db, record.offering_id, user, write=True)
        return
    if user.role == "admin":
        return
    from app.services import lab_assessment_service as authoring

    kind, ident = (("lesson", record.lesson_id) if record.lesson_id
                   else ("module", record.module_id))
    try:
        authoring.managed_entry(db, kind, ident, user)
    except Exception as exc:  # noqa: BLE001 - 统一转成 403
        raise api_error(403, "FORBIDDEN", "无权管理此实验") from exc


def teacher_decision(db: Session, record: ExperimentRecord, user,
                     stage_id: str, payload) -> dict:
    """教师确认/撤销确认（加锁 CAS + 追加独立记录，A21）。"""
    from app.models.lab import LabRecord

    _assert_teacher_authority(db, record, user)
    record = db.scalar(
        select(ExperimentRecord).where(ExperimentRecord.id == record.id)
        .with_for_update().execution_options(populate_existing=True)
    ) or record
    binding = db.scalar(
        select(LabRecord).where(LabRecord.record_id == record.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    ctx = progression.load_context(db, record)
    if ctx is None:
        raise api_error(409, "LAB_NOT_ENABLED", "此实验未启用分关学习")
    if stage_id not in ctx.stage_by_id:
        raise api_error(404, "STAGE_NOT_FOUND", "关卡不存在")
    action = str(getattr(payload, "action", "") or "")
    if action not in ("confirm", "revoke"):
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "不支持的决定类型")
    reason = str(getattr(payload, "reason", "") or "").strip()
    if not reason:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "教师决定必须填写原因")
    client_request_id = str(getattr(payload, "client_request_id", "") or "")
    existing = db.scalar(select(LabStageAttempt).where(
        LabStageAttempt.actor_id == user.id,
        LabStageAttempt.client_request_id == client_request_id))
    if existing is not None:
        return {"id": existing.id, "attempt_id": existing.id,
                "stage_id": existing.stage_id, "status": existing.status,
                "decision": existing.decision, "created": False}
    states = progression.computed_states(db, record, ctx, current=True)
    if not states[stage_id].unlocked or states[stage_id].status == "locked":
        raise api_error(403, "STAGE_LOCKED", "关卡尚未解锁，不能放行")
    progression.check_request_versions(db, record, payload)
    digest = str(getattr(payload, "input_digest", "") or "")
    current_digest = ctx.digests.get(stage_id) or ""
    if digest and digest != current_digest:
        raise api_error(409, "STAGE_EVIDENCE_STALE",
                        "确认的输入摘要与当前作答不一致，请刷新后重试")
    attempt = LabStageAttempt(
        record_id=record.id,
        assessment_id=ctx.assessment.id,
        stage_id=stage_id,
        execution_id=None,
        kernel_generation=int(getattr(binding, "kernel_generation", 0) or 0),
        source=STAGE_CHECK_SOURCE_TEACHER,
        status="pending",
        input_digest=current_digest,
        evidence_digest=None,
        evidence_ref={"input_digest": current_digest},
        result={},
        decision=action,
        decision_reason=reason,
        actor_id=user.id,
        client_request_id=client_request_id,
        started_at=_utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(attempt)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(LabStageAttempt).where(
            LabStageAttempt.actor_id == user.id,
            LabStageAttempt.client_request_id == client_request_id))
        if existing is None:
            raise
        return {"id": existing.id, "attempt_id": existing.id,
                "stage_id": existing.stage_id, "status": existing.status,
                "decision": existing.decision, "created": False}
    result = progression.apply_teacher_decision(
        db, record, ctx, stage_id, attempt, action, input_digest=current_digest)
    db.commit()
    return {"id": attempt.id, "attempt_id": attempt.id, "stage_id": stage_id,
            "status": result["attempt"].status, "decision": action,
            "progress_status": result["progress_status"], "created": True}


# ── LabRun 处理：判定 + 原子落库 ───────────────────────────────────────────


def load_work(db: Session, run_id: int) -> dict | None:
    """为处理线程准备一份脱离会话的检查工作副本。"""
    run = db.get(LabRun, run_id)
    if run is None or run.kind != LAB_RUN_STAGE_CHECK:
        return None
    snapshot = copy.deepcopy(run.snapshot or {})
    attempt = db.get(LabStageAttempt, int(snapshot.get("attempt_id") or 0))
    record = db.get(ExperimentRecord, run.record_id)
    if attempt is None or record is None:
        return None
    try:
        ctx = progression.load_context(db, record)
    except Exception as exc:  # 配置失效：按证据不足处理，不让学生卡死
        return {"error": str(exc), "run_id": run.id, "record_id": record.id}
    if ctx is None:
        return {"error": "progression disabled", "run_id": run.id,
                "record_id": record.id}
    stage_id = snapshot.get("stage_id") or attempt.stage_id
    execution = db.get(KernelExecution, int(snapshot.get("execution_id") or 0))
    evidence = _evidence_for_execution(execution) if execution is not None else None
    rules = ctx.rules_for_stage(stage_id)
    return {
        "run_id": run.id,
        "lease_token": run.lease_token,
        "record_id": record.id,
        "assessment_id": ctx.assessment.id,
        "stage_id": stage_id,
        "attempt_id": attempt.id,
        "execution_id": execution.id if execution is not None else (int(snapshot.get("execution_id") or 0) or None),
        "input_digest": snapshot.get("input_digest") or ctx.digests.get(stage_id),
        "kernel_generation": snapshot.get("kernel_generation"),
        "evidence": evidence,
        "rules": rules,
        "image_ref": (snapshot or {}).get("image_ref"),
        "config": copy.deepcopy(snapshot.get("assessment_config") or ctx.config),
        "cells": copy.deepcopy(snapshot.get("cells") or ctx.cells),
        "trigger_cell_id": snapshot.get("trigger_cell_id") or ctx.trigger_by_stage.get(stage_id),
        "source": snapshot.get("source") or attempt.source,
        "rule_ids": [rule.id for rule in rules],
    }


def judge_work(work: dict, python_results: dict | None = None) -> dict:
    """纯判定：不访问数据库（便于单测与教师证据预览）。"""
    return lab_cell_checks.judge_stage_checks(
        work["rules"], work.get("evidence"), python_results=python_results)


def _mark_superseded(db: Session, attempt: LabStageAttempt, *,
                     reason: str, judgement: dict | None = None) -> None:
    attempt.status = "superseded"
    attempt.finished_at = _utcnow()
    attempt.result = {
        "checks": (judgement or {}).get("checks") or [],
        "summary": (judgement or {}).get("summary") or {},
        "stage_status": "superseded",
        "unavailable_reason": reason,
    }


def complete_work(db: Session, work: dict, judgement: dict, *,
                  settings=None) -> dict:
    """把判定结果原子写入尝试、进度与 LabRun 终态（调用方负责 commit）。

    校验顺序（§6.5）：租约 → 当前授权 → 输入摘要/内核代次 → 进度写入。
    """
    from app.services.lab_queue import LeaseLost, finish_run

    run = db.get(LabRun, work["run_id"])
    if (run is None or run.status != "running"
            or run.lease_token != work.get("lease_token")):
        raise LeaseLost("The stage check run changed before publication")
    def _finish_or_raise(status: str, **kwargs) -> None:
        if not finish_run(db, run.id, run.lease_token, status, **kwargs):
            db.rollback()
            raise LeaseLost("The stage check run lost its lease before publication")

    attempt = db.get(LabStageAttempt, work["attempt_id"])
    record = db.get(ExperimentRecord, work["record_id"])
    if attempt is None or record is None:
        _finish_or_raise("failed",
                         error_code="STAGE_CHECK_MISSING",
                         error_message="检查记录已丢失，请重新运行本关")
        db.commit()
        return {"stage_status": "error"}
    # 0) 触发执行终态复核（§3.3 第 5 步）：失败/超时/取消执行不产生过关检查，不污染进度。
    execution_id = int((run.snapshot or {}).get("execution_id") or work.get("execution_id") or 0)
    if execution_id:
        trigger_exec = db.get(KernelExecution, execution_id, populate_existing=True)
        if trigger_exec is None or trigger_exec.status != "succeeded":
            _mark_superseded(db, attempt, reason="execution not succeeded")
            _finish_or_raise(
                "cancelled",
                error_code="TRIGGER_EXECUTION_NOT_SUCCEEDED",
                error_message="触发执行未成功完成，已跳过自动检查",
            )
            db.commit()
            return {"stage_status": "superseded", "reason": "execution_not_succeeded"}
    stage_id = work["stage_id"]
    # 1) 当前授权复核（A22：教师换任/退课/归档后完成回调不得写通过）
    try:
        user = db.get(__import__("app.models", fromlist=["User"]).User, record.student_id)
        from app.services import lab_assessment_service as authoring

        # write=True 会复核授课实例/学期/班级的当前可写状态（归档 → 拒绝，A22）。
        authoring.require_record(db, record.id, user, current_access=True, write=True)
    except Exception:
        _mark_superseded(db, attempt, reason="authorization changed",
                         judgement=judgement)
        _finish_or_raise("failed",
                         error_code="AUTHORIZATION_CHANGED",
                         error_message="授课或选课关系已变化，本次检查结果未计入进度")
        db.commit()
        return {"stage_status": "superseded", "reason": "authorization"}
    # 按全局锁顺序（授权 → ExperimentRecord → LabRecord）读最新提交态，防止并发撤销/保存穿透。
    from app.models.lab import LabRecord

    record = db.scalar(
        select(ExperimentRecord).where(ExperimentRecord.id == record.id)
        .with_for_update().execution_options(populate_existing=True)
    ) or record
    binding = db.scalar(
        select(LabRecord).where(LabRecord.record_id == record.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    try:
        ctx = progression.load_context(db, record)
    except Exception:
        ctx = None
    if ctx is None or stage_id not in ctx.stage_by_id:
        _mark_superseded(db, attempt, reason="configuration changed")
        _finish_or_raise("succeeded",
                         result={"stage_id": stage_id, "attempt_id": attempt.id,
                                 "stage_status": "superseded"})
        db.commit()
        return {"stage_status": "superseded"}
    # 2) 输入摘要与内核代次（旧结果晚到只写历史）
    current_digest = ctx.digests.get(stage_id) or ""
    attempt_digest = attempt.input_digest
    if current_digest and attempt_digest and attempt_digest != current_digest:
        _mark_superseded(db, attempt, reason="input digest changed",
                         judgement=judgement)
        _finish_or_raise("succeeded",
                         result={"stage_id": stage_id, "attempt_id": attempt.id,
                                 "stage_status": "superseded"})
        db.commit()
        return {"stage_status": "superseded", "reason": "input_digest"}
    evidence_generation = (work.get("evidence") or {}).get("kernel_generation")
    record_generation = int(getattr(binding, "kernel_generation", 0) or 0)
    if (binding is not None and isinstance(evidence_generation, int)
            and not isinstance(evidence_generation, bool)
            and evidence_generation > record_generation):
        # 证据来自更新的内核会话：镜像代次（旧代次证据随后才可能被判 stale）。
        binding.kernel_generation = evidence_generation
        record_generation = evidence_generation
    if (isinstance(evidence_generation, int) and not isinstance(evidence_generation, bool)
            and evidence_generation < record_generation):
        _mark_superseded(db, attempt, reason="kernel generation changed",
                         judgement=judgement)
        _finish_or_raise("succeeded",
                         result={"stage_id": stage_id, "attempt_id": attempt.id,
                                 "stage_status": "superseded"})
        db.commit()
        return {"stage_status": "superseded", "reason": "kernel_generation"}
    # 2.5) 前置状态复核（§6.5）：前置必做关未通过或已被撤销时，不得把下游写为通过/更新进度。
    states = progression.computed_states(db, record, ctx, current=True)
    stage_state = states.get(stage_id)
    if stage_state is None or not stage_state.unlocked or stage_state.status == "locked":
        _mark_superseded(db, attempt, reason="stage locked", judgement=judgement)
        _finish_or_raise("succeeded",
                         result={"stage_id": stage_id, "attempt_id": attempt.id,
                                 "stage_status": "superseded"})
        db.commit()
        return {"stage_status": "superseded", "reason": "stage_locked"}
    # 3) 写入进度（同一事务，以 finish_run CAS 为提交栅栏）
    outcome = progression.apply_stage_attempt(
        db, record, ctx, stage_id, attempt, judgement,
        input_digest=current_digest or attempt_digest,
        kernel_generation=(evidence_generation if isinstance(evidence_generation, int)
                           else None))
    _finish_or_raise("succeeded", result={
        "stage_id": stage_id,
        "attempt_id": attempt.id,
        "attempt_status": attempt.status,
        "stage_status": outcome["stage_status"],
        "checks": judgement.get("checks") or [],
        "summary": judgement.get("summary") or {},
    })
    if outcome["stage_status"] == "passed":
        _maybe_enqueue_feedback(db, record, ctx, stage_id, attempt, settings)
    db.commit()
    return outcome


def _maybe_enqueue_feedback(db: Session, record: ExperimentRecord,
                            ctx: ProgressionContext, stage_id: str,
                            attempt: LabStageAttempt, settings) -> None:
    """程序通过后异步生成 AI 学习反馈（§4.4）：失败不影响过关（A13）。"""
    feedback_config = ctx.progression.feedback
    if not feedback_config.enabled:
        return
    ai_ready = bool(getattr(settings, "ai_ready", False)) if settings is not None else False
    digest = attempt.input_digest or ctx.digests.get(stage_id) or ""
    if not digest:
        return
    existing = db.scalar(select(LabStageFeedback).where(
        LabStageFeedback.record_id == record.id,
        LabStageFeedback.stage_id == stage_id,
        LabStageFeedback.input_digest == digest))
    feedback = existing
    if feedback is None:
        feedback = LabStageFeedback(
            record_id=record.id,
            assessment_id=ctx.assessment.id,
            stage_id=stage_id,
            status="queued",
            input_digest=digest,
            is_current=True,
        )
        try:
            with db.begin_nested():
                db.add(feedback)
                db.flush()
        except IntegrityError:
            feedback = db.scalar(select(LabStageFeedback).where(
                LabStageFeedback.record_id == record.id,
                LabStageFeedback.stage_id == stage_id,
                LabStageFeedback.input_digest == digest))
            if feedback is None:
                return
    db.execute(select(LabStageFeedback.id).where(
        LabStageFeedback.record_id == record.id,
        LabStageFeedback.stage_id == stage_id,
        LabStageFeedback.id != feedback.id,
    ).with_for_update())
    for other in db.scalars(select(LabStageFeedback).where(
            LabStageFeedback.record_id == record.id,
            LabStageFeedback.stage_id == stage_id,
            LabStageFeedback.id != feedback.id,
            LabStageFeedback.is_current.is_(True))):
        other.is_current = False
    feedback.is_current = True
    if not ai_ready:
        feedback.status = "failed"
        feedback.error_code = "AI_NOT_READY"
        feedback.finished_at = _utcnow()
        return
    base_key = f"stage_feedback:{stage_id}:{digest[:16]}:{feedback.id}"
    existing_run = db.scalar(select(LabRun).where(
        LabRun.owner_id == record.student_id,
        LabRun.request_key == base_key,
    ))
    if existing_run is not None:
        if existing_run.status in ("queued", "running", "recovering", "succeeded"):
            feedback.run_id = existing_run.id
            return
        request_key = f"{base_key}:{attempt.id}"
    else:
        request_key = base_key
    run = LabRun(
        owner_id=record.student_id,
        kind="stage_feedback",
        status="queued",
        record_id=record.id,
        assessment_id=ctx.assessment.id,
        request_key=request_key,
        snapshot={"stage_id": stage_id, "attempt_id": attempt.id,
                  "feedback_id": feedback.id, "input_digest": digest,
                  "assessment_config": copy.deepcopy(ctx.assessment.config or {})},
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:
        existing_run = db.scalar(select(LabRun).where(
            LabRun.owner_id == record.student_id,
            LabRun.request_key == request_key,
        ))
        if existing_run is not None:
            feedback.run_id = existing_run.id
        return
    feedback.run_id = run.id


def complete_unavailable(db: Session, run_id: int, token: str, *,
                         reason: str, settings=None) -> None:
    """检查执行失败（沙箱异常等）：记录一次不可用尝试，不改变通过状态。"""
    from app.services.lab_queue import finish_run

    run = db.get(LabRun, run_id)
    if run is None or run.status != "running" or run.lease_token != token:
        return
    snapshot = run.snapshot or {}
    attempt = db.get(LabStageAttempt, int(snapshot.get("attempt_id") or 0))
    record = db.get(ExperimentRecord, run.record_id)
    execution_id = int(snapshot.get("execution_id") or 0)
    if execution_id:
        trigger_exec = db.get(KernelExecution, execution_id, populate_existing=True)
        if trigger_exec is None or trigger_exec.status != "succeeded":
            if attempt is not None:
                _mark_superseded(db, attempt, reason="execution not succeeded")
            if not finish_run(
                db, run.id, token, "cancelled",
                error_code="TRIGGER_EXECUTION_NOT_SUCCEEDED",
                error_message="触发执行未成功完成，已跳过自动检查",
            ):
                db.rollback()
                return
            db.commit()
            return
    if attempt is not None:
        attempt.status = "error"
        attempt.finished_at = _utcnow()
        attempt.result = {"checks": [], "summary": {},
                          "stage_status": lab_cell_checks.CHECK_UNAVAILABLE,
                          "unavailable_reason": reason}
        if record is not None:
            try:
                from app.models.lab import LabRecord

                record = db.scalar(
                    select(ExperimentRecord).where(ExperimentRecord.id == record.id)
                    .with_for_update()
                    .execution_options(populate_existing=(record not in db.dirty))
                ) or record
                binding_dirty = any(
                    isinstance(obj, LabRecord) and obj.record_id == record.id
                    for obj in db.dirty
                )
                db.scalar(
                    select(LabRecord).where(LabRecord.record_id == record.id)
                    .with_for_update()
                    .execution_options(populate_existing=not binding_dirty)
                )
                ctx = progression.load_context(db, record)
                if ctx is not None:
                    stage_id = snapshot.get("stage_id") or attempt.stage_id
                    stage_state = progression.computed_states(db, record, ctx, current=True).get(stage_id)
                    if stage_state is None or not stage_state.unlocked or stage_state.status == "locked":
                        _mark_superseded(db, attempt, reason="stage locked")
                    else:
                        progression.apply_stage_attempt(
                            db, record, ctx, stage_id,
                            attempt, {"checks": [], "summary": {},
                                      "stage_status": lab_cell_checks.CHECK_UNAVAILABLE},
                            input_digest=attempt.input_digest)
            except Exception:
                db.rollback()
                return
    if not finish_run(db, run.id, token, "failed", error_code="STAGE_CHECK_UNAVAILABLE",
                      error_message="检查服务暂不可用，请稍后重试"):
        db.rollback()
        return
    db.commit()


__all__ = [
    "STAGE_CHECK_SOURCE_AUTO",
    "STAGE_CHECK_SOURCE_MANUAL",
    "STAGE_CHECK_SOURCE_TEACHER",
    "StageCheckScanState",
    "complete_unavailable",
    "complete_work",
    "enqueue_for_execution",
    "judge_work",
    "latest_valid_execution",
    "load_work",
    "retry_stage_check",
    "scan_runtime_state",
    "scan_stage_checks",
    "teacher_decision",
]
