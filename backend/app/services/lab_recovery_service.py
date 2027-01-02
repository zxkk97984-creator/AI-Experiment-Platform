"""前置状态恢复批次：计划、入队、游标推进与取消（规格 §5.5 / §3.2）。

内核丢失或需要重建后，学生点击「一键恢复前置状态」：

1. 服务端从**首个未就绪格到当前关边界**生成恢复计划（只读学生已保存的作答）；
2. 计划通过现有 Kernel 执行队列逐格推进（``KernelExecution.context`` 冻结
   ``recovery_id`` 与关卡摘要），页面刷新后按 ``cursor`` 接续；
3. 失败停在具体单元格并保留已完成进度，学生可重试或取消；
4. 成功后在关卡边界重新采集证据，后续自动检查按常规路径复验当前关。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import ExperimentRecord
from app.models.kernel_exec import KernelExecution
from app.models.lab import LabRecovery, LabRecord, LabRun
from app.services import lab_progression_service as progression
from app.services.lab_progression_service import ProgressionContext

RECOVERY_ACTIVE_STATUSES = progression.ACTIVE_RECOVERY_STATUSES


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def recovery_read(recovery: LabRecovery) -> dict:
    plan = recovery.plan or []
    return {
        "id": recovery.id,
        "record_id": recovery.record_id,
        "status": recovery.status,
        "target_stage_id": recovery.target_stage_id,
        "cursor": recovery.cursor or {},
        "total_cell_ids": len(plan),
        "cancel_requested": bool(recovery.cancel_requested),
        "error_code": recovery.error_code,
        "error_message": recovery.error_message,
        "started_at": recovery.started_at,
        "finished_at": recovery.finished_at,
    }


def plan_recovery(ctx: ProgressionContext, states: dict,
                  target_stage_id: str | None = None) -> tuple[str | None, list[dict]]:
    """恢复计划：从首个未就绪格到目标关边界（只包含已解锁范围内的可见代码格）。"""
    target: str | None = target_stage_id
    if target is not None and target not in ctx.stage_by_id:
        raise api_error(404, "STAGE_NOT_FOUND", "恢复目标关卡不存在")
    if target is None:
        for stage in ctx.progression.stages:
            state = states.get(stage.id)
            if state is None:
                continue
            if not state.passed:
                target = stage.id
                break
    if target is None:
        # 全部必做与选做关已通过（例如仅因内核回收需要恢复运行环境）：恢复到最后一关边界。
        target = ctx.stage_order[-1] if ctx.stage_order else None
    if target is None:
        return None, []
    target_state = states.get(target)
    if target_state is None or not target_state.unlocked or target_state.status == "locked":
        raise api_error(403, "STAGE_LOCKED", "请先完成前置关卡，目标关卡尚未解锁")
    target_stage = ctx.stage_by_id[target]
    if target_stage.required:
        boundary = ctx.index_of(target)
        wanted_stages = set(ctx.stage_order[:boundary + 1])
    else:
        # 选做关仅依赖全部必做关，不重跑其他无关选做关（规格 §3.1 / §7.3）。
        wanted_stages = {s.id for s in ctx.progression.stages if s.required} | {target}
    plan: list[dict] = []
    for cell in ctx.cells:
        stage_id = ctx.stage_for_cell.get(cell["id"])
        if stage_id not in wanted_stages:
            continue
        if cell.get("type") != "code":
            continue
        plan.append({"stage_id": stage_id, "cell_id": cell["id"]})
    return target, plan


def _execution_code(record: ExperimentRecord, ctx: ProgressionContext,
                    cell_id: str) -> str:
    source = (record.cells_sources or {}).get(cell_id)
    if isinstance(source, str):
        return source
    cell = ctx.cell_by_id.get(cell_id)
    return str((cell or {}).get("source") or "")


def _enqueue_step(db: Session, record: ExperimentRecord, ctx: ProgressionContext,
                  recovery: LabRecovery, step_index: int, settings) -> KernelExecution:
    plan = recovery.plan or []
    if step_index >= len(plan):
        raise api_error(409, "LAB_RECOVERY_INVALID", "恢复计划已越过边界")
    step = plan[step_index]
    cell_id = step["cell_id"]
    stage_id = step.get("stage_id")
    code = _execution_code(record, ctx, cell_id)
    timeout_seconds = int(ctx.progression.runtime.timeout_seconds or 7200)
    context = {
        "offline_recovery": True,
        "recovery_id": recovery.id,
        "recovery_step": step_index,
        # 恢复执行与正常点击执行使用同一 worker 的终态归属/版本复核。
        "record_revision": record.record_revision,
        "student_id": record.student_id,
        "offering_id": record.offering_id,
        "template_version_id": record.template_version_id,
        "environment_version_id": record.environment_version_id,
        "stage_id": stage_id,
        "stage_input_digest": (ctx.digests.get(stage_id) if
                               ctx.trigger_by_stage.get(stage_id or "") == cell_id else None),
    }
    from app.services import kernel_queue

    execution, _created = kernel_queue.enqueue_execution(
        db,
        record_id=record.id,
        cell_id=cell_id,
        code=code,
        timeout_seconds=timeout_seconds,
        client_request_id=f"recovery:{recovery.id}:{step_index}",
        context=context,
        observations=progression.observations_for_execution(ctx, cell_id),
        stage_id=stage_id,
        commit=False,
    )
    recovery.current_execution_id = execution.id
    recovery.cursor = {"step_index": step_index, "stage_id": stage_id,
                       "cell_id": cell_id}
    recovery.status = "running"
    if recovery.started_at is None:
        recovery.started_at = _utcnow()
    return execution


def _set_lab_record_recovery(db: Session, record_id: int, recovery_id: int | None,
                             runtime_state: str | None = None) -> None:
    """将当前恢复批次与运行状态持久化到 LabRecord（active_recovery_id 定义在 LabRecord 上）。"""
    binding = db.get(LabRecord, record_id)
    if binding is not None:
        binding.active_recovery_id = recovery_id
    if runtime_state is not None:
        progression.set_runtime_state(binding, runtime_state)


def _finish_succeeded(db: Session, record: ExperimentRecord,
                      recovery: LabRecovery) -> None:
    recovery.status = "succeeded"
    recovery.finished_at = _utcnow()
    recovery.active_record_id = None
    recovery.current_execution_id = None
    _set_lab_record_recovery(db, record.id, None, "ready")


def _finish_failed(db: Session, record: ExperimentRecord, recovery: LabRecovery,
                   *, error_code: str, error_message: str,
                   execution: KernelExecution | None = None) -> None:
    recovery.status = "failed"
    recovery.finished_at = _utcnow()
    recovery.active_record_id = None
    recovery.error_code = error_code
    recovery.error_message = error_message[:1000]
    if execution is not None:
        recovery.cursor = {**(recovery.cursor or {}),
                           "cell_id": execution.cell_id,
                           "step_index": int((recovery.cursor or {}).get("step_index") or 0)}
    _set_lab_record_recovery(db, record.id, None, "restore_required")


def create_recovery(db: Session, record: ExperimentRecord, user,
                    payload, settings) -> dict:
    """创建前置状态恢复批次（幂等键 client_request_id）。"""
    ctx = progression.load_context(db, record)
    if ctx is None:
        raise api_error(409, "LAB_NOT_ENABLED", "此实验未启用分关学习")
    client_request_id = str(getattr(payload, "client_request_id", "") or "")
    existing = db.scalar(select(LabRecovery).where(
        LabRecovery.record_id == record.id,
        LabRecovery.client_request_id == client_request_id))
    if existing is not None:
        return recovery_read(existing)
    if progression.has_active_operation(db, record.id):
        raise api_error(409, "NOTEBOOK_OPERATION_ACTIVE",
                        "有执行、检查或恢复任务正在进行，请稍后重试")
    progression.check_request_versions(db, record, payload)
    states = progression.computed_states(db, record, ctx, current=True)
    target_stage_id = getattr(payload, "target_stage_id", None)
    target, plan = plan_recovery(ctx, states, target_stage_id)
    if not plan:
        raise api_error(409, "LAB_RECOVERY_NOT_REQUIRED", "当前没有需要恢复的前置代码")
    if progression.kernel_state(db.get(LabRecord, record.id)) not in ("needs_recovery", "not_created"):
        # 运行环境仍就绪时允许学生显式重建（如怀疑变量状态被改乱），但必须明确确认。
        if not bool(getattr(payload, "force", False)):
            raise api_error(409, "LAB_RECOVERY_NOT_REQUIRED",
                            "运行环境仍可用；如需重跑前置代码请确认强制恢复")
    recovery = LabRecovery(
        record_id=record.id,
        assessment_id=ctx.assessment.id,
        status="queued",
        target_stage_id=target,
        plan=copy.deepcopy(plan),
        cursor={},
        client_request_id=client_request_id,
        active_record_id=record.id,
    )
    try:
        with db.begin_nested():
            db.add(recovery)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(LabRecovery).where(
            LabRecovery.record_id == record.id,
            LabRecovery.client_request_id == client_request_id))
        if existing is not None:
            return recovery_read(existing)
        raise
    _set_lab_record_recovery(db, record.id, recovery.id, "restore_required")
    _enqueue_step(db, record, ctx, recovery, 0, settings)
    db.commit()
    if settings is not None:
        from app.services import kernel_queue

        kernel_queue.publish_wakeup(settings, recovery.current_execution_id)
    return recovery_read(recovery)


def cancel_recovery(db: Session, record: ExperimentRecord, user,
                    recovery_id: int, settings=None) -> dict:
    """取消恢复批次：排队任务原子结束；运行中先请求中断，确认停止后置终态。"""
    recovery = db.get(LabRecovery, recovery_id)
    if recovery is None or recovery.record_id != record.id:
        raise api_error(404, "RECOVERY_NOT_FOUND", "恢复任务不存在")
    if recovery.status in ("succeeded", "failed", "cancelled"):
        return recovery_read(recovery)
    recovery.cancel_requested = True
    execution = (db.get(KernelExecution, recovery.current_execution_id)
                 if recovery.current_execution_id else None)
    from app.services import kernel_queue

    if execution is None or execution.status in kernel_queue.TERMINAL_STATUSES:
        recovery.status = "cancelled"
        recovery.finished_at = _utcnow()
        recovery.active_record_id = None
        _set_lab_record_recovery(db, record.id, None, "restore_required")
        db.commit()
        return recovery_read(recovery)
    # 无论当前观察到 queued 还是 running，都通过 request_cancel 原子尝试取消并检查最新终态；
    # 若 queued 在并发窗口已被 worker 认领转为 running，不得提前清空 active_record_id/active_recovery_id。
    updated_execution = kernel_queue.request_cancel(db, execution.id)
    if updated_execution is None or updated_execution.status in kernel_queue.TERMINAL_STATUSES:
        recovery.status = "cancelled"
        recovery.finished_at = _utcnow()
        recovery.active_record_id = None
        _set_lab_record_recovery(db, record.id, None, "restore_required")
    db.commit()
    return recovery_read(recovery)


def advance_recovery(db: Session, recovery: LabRecovery,
                     settings=None) -> bool:
    """推进一步恢复批次；返回是否发生状态变化。"""
    record = db.get(ExperimentRecord, recovery.record_id)
    if record is None:
        recovery.status = "failed"
        recovery.error_code = "RECORD_MISSING"
        recovery.active_record_id = None
        recovery.finished_at = _utcnow()
        return True
    execution = (db.get(KernelExecution, recovery.current_execution_id)
                 if recovery.current_execution_id else None)
    if execution is None:
        _finish_failed(db, record, recovery, error_code="RECOVERY_EXECUTION_MISSING",
                       error_message="恢复任务缺少执行记录，请重新发起恢复")
        return True
    if execution.status in ("queued", "running", "recovering"):
        if recovery.cancel_requested and execution.status != "recovering":
            from app.services import kernel_queue

            kernel_queue.request_cancel(db, execution.id)
        return False
    ctx = None
    try:
        ctx = progression.load_context(db, record)
    except Exception:
        ctx = None
    if execution.status != "succeeded":
        from app.services import kernel_queue

        cancelled = bool(recovery.cancel_requested) or execution.status == "cancelled"
        if cancelled:
            recovery.status = "cancelled"
            recovery.finished_at = _utcnow()
            recovery.active_record_id = None
            _set_lab_record_recovery(db, record.id, None, "restore_required")
            kernel_queue.cancel_record_executions(db, record.id)
        else:
            _finish_failed(db, record, recovery,
                           error_code=execution.error_code or "RECOVERY_STEP_FAILED",
                           error_message=(execution.error_message
                                          or "前置代码恢复失败，请检查出错单元格后重试"),
                           execution=execution)
        return True
    if recovery.cancel_requested:
        from app.services import kernel_queue

        recovery.status = "cancelled"
        recovery.finished_at = _utcnow()
        recovery.active_record_id = None
        _set_lab_record_recovery(db, record.id, None, "restore_required")
        kernel_queue.cancel_record_executions(db, record.id)
        return True
    step_index = int((recovery.cursor or {}).get("step_index") or 0)
    next_index = step_index + 1
    plan = recovery.plan or []
    if next_index >= len(plan):
        _finish_succeeded(db, record, recovery)
        return True
    if ctx is None:
        _finish_failed(db, record, recovery, error_code="STAGE_CONFIGURATION_INVALID",
                       error_message="分关配置已变化，请刷新后重新发起恢复")
        return True
    next_stage_id = plan[next_index].get("stage_id")
    if next_stage_id and next_stage_id in ctx.stage_by_id:
        states = progression.computed_states(db, record, ctx, current=True)
        next_state = states.get(next_stage_id)
        if next_state is None or not next_state.unlocked or next_state.status == "locked":
            _finish_failed(
                db, record, recovery,
                error_code="STAGE_LOCKED",
                error_message="前置关卡状态已变化，目标关卡尚未解锁，恢复已停止",
                execution=execution,
            )
            return True
    _enqueue_step(db, record, ctx, recovery, next_index, settings)
    return True


def scan_recoveries(db: Session, settings=None) -> int:
    """可恢复扫描：推进所有活动恢复批次（页面关闭/刷新后仍继续）。"""
    from app.services import kernel_queue

    # 先过滤仍在执行且无需干预的步骤，再限制单轮工作量。否则前 20 名
    # 学生都在等待内核时，后续已完成的恢复也无法更新状态。
    candidate_ids = list(db.scalars(select(LabRecovery.id).outerjoin(
        KernelExecution, KernelExecution.id == LabRecovery.current_execution_id,
    ).where(
        LabRecovery.status.in_(RECOVERY_ACTIVE_STATUSES),
        KernelExecution.id.is_(None)
        | KernelExecution.status.in_(kernel_queue.TERMINAL_STATUSES)
        | (LabRecovery.cancel_requested.is_(True)
           & KernelExecution.cancel_requested.is_(False)
           & KernelExecution.status.in_(("queued", "running"))),
    ).order_by(LabRecovery.id).limit(20)))
    advanced = 0
    for recovery_id in candidate_ids:
        try:
            recovery = db.scalar(
                select(LabRecovery)
                .where(
                    LabRecovery.id == recovery_id,
                    LabRecovery.status.in_(RECOVERY_ACTIVE_STATUSES),
                )
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
            if recovery is None:
                db.rollback()
                continue
            progressed = advance_recovery(db, recovery, settings)
            wakeup = recovery.current_execution_id if progressed and recovery.status == "running" else None
            db.commit()
            if progressed:
                advanced += 1
            if settings is not None and wakeup is not None:
                kernel_queue.publish_wakeup(settings, wakeup)
        except Exception:
            db.rollback()
    return advanced


__all__ = [
    "advance_recovery",
    "cancel_recovery",
    "create_recovery",
    "plan_recovery",
    "recovery_read",
    "scan_recoveries",
]
