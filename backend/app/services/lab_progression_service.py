"""分关学习进度、权限与失效（规格 §3、§5.1、§6.3、§6.5）。

本模块是分关学习的**读模型与状态机**，不执行代码、不调用容器：

- 从实验评测版本的 ``progression`` 配置与 Notebook 模板版本推导
  ``cell → stage``、每关检查触发格（最后一个可执行代码格）与内容摘要；
- 公开进度读数（``GET /labs/records/{id}/progression``）：关卡状态、操作权限、
  活动任务、内核状态、公开数据；
- 失效规则（§3.4）：保存作答后按内容摘要精确失效通过结果，并递增
  ``LabRecord.progression_revision``；相同内容保存保留有效结果；
- 写入侧辅助：``ensure_progress_row``、``apply_stage_attempt``、
  ``bump_progression_revision``、提交闸门与提交快照。

设计约定：

- 数据库是唯一事实源；本模块只读写 ``lab_stage_progress``、
  ``lab_stage_attempts``、``lab_stage_feedback``、``lab_runs``、
  ``lab_recoveries`` 与 ``kernel_executions`` 的既有行。
- **公开状态词汇**同时返回两套：``status``（数据库词汇：locked/available/
  in_progress/failed/passed/teacher_confirmed/stale，供验收与教师端）与
  ``state``（学生端 UI 词汇：locked/available/not_passed/program_passed/
  teacher_confirmed/needs_reverify，前端契约字段）。
- 检查规则的私有判据（最小/最大值、脚本、期望值）绝不进入学生投影。
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import ExperimentRecord, NotebookTemplateVersion
from app.models.kernel_exec import ACTIVE_EXECUTION_STATUSES, KernelExecution
from app.models.lab import (
    LAB_RUN_STAGE_CHECK,
    LabAssessment,
    LabRecord,
    LabRecovery,
    LabRun,
    LabStageAttempt,
    LabStageFeedback,
    LabStageProgress,
)
from app.schemas.lab_progression import (
    LabProgression,
    LabStage,
    LabStageCheckRule,
    resolve_trigger_cell_id,
)

# ── 状态词汇与映射（规格 §3.2 / 前端契约） ─────────────────────────────────
# 学生端「学习进度」：未解锁、可开始、未通过、程序通过、教师确认、待重新验证
STAGE_STATE_BY_STATUS = {
    "locked": "locked",
    "available": "available",
    "in_progress": "available",
    "failed": "not_passed",
    "passed": "program_passed",
    "teacher_confirmed": "teacher_confirmed",
    "stale": "needs_reverify",
}
# 有效通过（当前能解锁后续关卡）的状态集合
STAGE_EFFECTIVE_PASSED = ("passed", "teacher_confirmed")
# 运行环境状态 → 学生端内核状态（§3.2）
KERNEL_STATE_BY_RUNTIME = {
    "none": "not_created",
    "ready": "ready",
    "restore_required": "needs_recovery",
    "unavailable": "unavailable",
}
# 活动任务状态（后端专用；LabRun.kind=stage_check 只有真正处理中才锁作答）
ACTIVE_LAB_RUN_STATUSES = ("queued", "running", "recovering")
ACTIVE_RECOVERY_STATUSES = ("queued", "running")

# 检查规则 kind → 结构化观察类型（runner 契约 §5.1 / kernel_runner.OBSERVATION_KINDS）
OBSERVATION_KIND_BY_RULE = {
    "numeric_range": "numeric",
    "numeric_close": "numeric",
    "shape": "shape",
    "stdout": "stdout",
    "table": "table",
    "array": "array",
    "plot": "plot",
}

# 前端公开数据读取提示（规格 §4.5：只读 /course，学生写 /work）
PUBLIC_DATA_HINT = "Notebook 数据通过只读 /course 路径提供；学生生成的模型与文件请写入 /work。"

CHECK_STATUS_PENDING = "pending"
CHECK_STATUS_PASSED = "passed"
CHECK_STATUS_FAILED = "failed"
CHECK_STATUS_UNAVAILABLE = "unavailable"


# ── 摘要工具 ───────────────────────────────────────────────────────────────


def canonical_digest(value) -> str:
    """规范化 JSON（sort_keys + 紧凑分隔符）的 sha256；与迁移/证据摘要同法。"""
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── 上下文：cell → stage、触发格、内容摘要 ─────────────────────────────────


@dataclass
class ProgressionContext:
    """一份实验记录的冻结分关映射（构造后只读）。"""

    record_id: int
    assessment: LabAssessment
    progression: LabProgression
    config: dict
    cells: list[dict] = field(default_factory=list)
    cell_by_id: dict[str, dict] = field(default_factory=dict)
    stage_by_id: dict[str, LabStage] = field(default_factory=dict)
    stage_order: tuple[str, ...] = ()
    stage_index: dict[str, int] = field(default_factory=dict)
    stage_for_cell: dict[str, str] = field(default_factory=dict)
    trigger_by_stage: dict[str, str | None] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    dataset_id: int | None = None
    binding: LabRecord | None = None

    # ── 查询辅助 ───────────────────────────────────────────────
    def stage(self, stage_id: str | None) -> LabStage | None:
        return self.stage_by_id.get(stage_id or "")

    def index_of(self, stage_id: str) -> int:
        return self.stage_index.get(stage_id, -1)

    def rules_for_stage(self, stage_id: str) -> list[LabStageCheckRule]:
        return self.progression.checks_for_stage(stage_id)

    def rules_for_cell(self, cell_id: str) -> list[LabStageCheckRule]:
        stage_id = self.stage_for_cell.get(cell_id)
        if stage_id is None:
            return []
        return [rule for rule in self.rules_for_stage(stage_id) if rule.cell_id == cell_id]

    def trigger_cell(self, stage_id: str) -> str | None:
        return self.trigger_by_stage.get(stage_id)

    def code_cell_ids(self) -> list[str]:
        return [cell["id"] for cell in self.cells
                if cell.get("type") == "code" and not cell.get("source_hidden")]

    def prefix_cells(self, stage_id: str) -> list[str]:
        """该关触发格之前的全部可见单元格 ID（含触发格，按 Notebook 顺序）。"""
        trigger = self.trigger_by_stage.get(stage_id)
        result: list[str] = []
        for cell in self.cells:
            result.append(cell["id"])
            if trigger and cell["id"] == trigger:
                return result
        return result


def _ordered_cells(version_cells, sources: dict | None) -> list[dict]:
    """按 Notebook 顺序复制可见单元格，并用学生作答覆盖 source。"""
    indexed = list(enumerate(version_cells or []))
    indexed.sort(key=lambda item: (item[1].get("order", 0), item[0]))
    cells: list[dict] = []
    for _, raw in indexed:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        cell = copy.deepcopy(raw)
        if cell.get("source_hidden"):
            continue
        cell_id = cell["id"]
        if sources is not None:
            cell["source"] = sources.get(cell_id, cell.get("source", ""))
        if not isinstance(cell.get("source"), str):
            cell["source"] = str(cell.get("source") or "")
        cells.append(cell)
    return cells


def _stage_digest(identity: dict, cells: list[dict], stage: LabStage,
                  trigger_cell_id: str | None) -> str:
    """关卡输入摘要：本关触发格（含）之前的可执行代码 + 配置身份。

    摘要仅覆盖 ``type == "code"`` 单元格与冻结配置，因此修改第 N 关代码会同时
    改变 N 与后续各关的摘要，而修改 Markdown 分析/报告单元格不会使程序通过失效
    （规格 §3.4：分析变化仅使 AI 反馈过期）。
    """
    prefix: list[list] = []
    if trigger_cell_id is not None:
        for cell in cells:
            if cell.get("type") == "code":
                prefix.append([cell["id"], cell.get("type"), cell.get("source", "")])
            if cell["id"] == trigger_cell_id:
                break
    else:
        # 无效/未发布映射：退化为覆盖本关声明的可执行单元格，保证摘要确定且可比较。
        wanted = set(stage.cell_ids)
        for cell in cells:
            if cell["id"] in wanted and cell.get("type") == "code":
                prefix.append([cell["id"], cell.get("type"), cell.get("source", "")])
    return canonical_digest({**identity, "stage_id": stage.id, "cells": prefix})


def _build_context(record: ExperimentRecord, assessment: LabAssessment,
                   progression: LabProgression, cells: list[dict],
                   config: dict, binding: LabRecord | None = None) -> ProgressionContext:
    cell_by_id = {cell["id"]: cell for cell in cells}
    stage_by_id = {stage.id: stage for stage in progression.stages}
    stage_order = tuple(stage.id for stage in progression.stages)
    stage_index = {stage_id: index for index, stage_id in enumerate(stage_order)}
    stage_for_cell: dict[str, str] = {}
    for stage in progression.stages:
        for cell_id in stage.cell_ids:
            stage_for_cell[cell_id] = stage.id
    code_cell_ids = [cell["id"] for cell in cells if cell.get("type") == "code"]
    trigger_by_stage = {
        stage.id: resolve_trigger_cell_id(stage, code_cell_ids)
        for stage in progression.stages
    }
    identity = {
        "schema": 1,
        "assessment_id": assessment.id,
        "assessment_hash": assessment.config_hash,
        "template_version_id": record.template_version_id,
        "environment_version_id": getattr(record, "environment_version_id", None),
        "dataset_id": config.get("dataset_id"),
        "runtime": progression.runtime.model_dump(mode="json"),
    }
    digests = {
        stage.id: _stage_digest(identity, cells, stage, trigger_by_stage.get(stage.id))
        for stage in progression.stages
    }
    return ProgressionContext(
        record_id=record.id,
        assessment=assessment,
        progression=progression,
        binding=binding,
        config=config,
        cells=cells,
        cell_by_id=cell_by_id,
        stage_by_id=stage_by_id,
        stage_order=stage_order,
        stage_index=stage_index,
        stage_for_cell=stage_for_cell,
        trigger_by_stage=trigger_by_stage,
        digests=digests,
        dataset_id=config.get("dataset_id"),
    )


def assessment_for_record(db: Session, record: ExperimentRecord) -> LabAssessment | None:
    binding = db.get(LabRecord, record.id)
    if binding is None:
        return None
    return db.get(LabAssessment, binding.assessment_id)


def load_context(db: Session, record: ExperimentRecord,
                 *, sources: dict | None = None,
                 assessment: LabAssessment | None = None) -> ProgressionContext | None:
    """读取记录绑定的分关配置并推导映射；未启用返回 ``None``。

    ``sources`` 允许保存作答路径用「合并后的内容」构造上下文（失效判定不需要
    先落库）。配置存在但结构非法时抛 ``422 STAGE_CONFIGURATION_INVALID``。
    """
    binding = db.get(LabRecord, record.id)
    if binding is None:
        return None
    assessment = assessment or db.get(LabAssessment, binding.assessment_id)
    if assessment is None:
        return None
    raw = (assessment.config or {}).get("progression")
    if not raw:
        return None
    try:
        progression = LabProgression.model_validate(raw)
    except Exception as exc:  # pydantic.ValidationError 等
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        "分关配置无效，请教师重新保存并发布实验配置") from exc
    version = db.get(NotebookTemplateVersion, record.template_version_id)
    if version is None:
        raise api_error(500, "VERSION_MISSING", "模板版本丢失")
    if sources is None:
        sources = dict(record.cells_sources or {})
    cells = _ordered_cells(version.cells or [], sources)
    return _build_context(record, assessment, progression, cells,
                          dict(assessment.config or {}), binding=binding)


# ── 进度行读取与状态推导 ───────────────────────────────────────────────────


def _expire_clean_progress(db: Session, record_id: int,
                           stage_id: str | None = None) -> None:
    """只失效干净缓存行，避免加锁当前读覆盖 Session(autoflush=False) 内尚未 flush 的修改。"""
    from sqlalchemy import inspect as sa_inspect

    dirty = set(db.dirty)
    for obj in list(db.identity_map.values()):
        if not isinstance(obj, LabStageProgress) or obj in dirty:
            continue
        state = sa_inspect(obj)
        if state.expired or "record_id" in state.unloaded:
            continue
        if obj.record_id != record_id:
            continue
        if stage_id is not None and ("stage_id" in state.unloaded or obj.stage_id != stage_id):
            continue
        db.expire(obj)


def progress_rows(db: Session, record_id: int, *, current=False) -> dict[str, LabStageProgress]:
    query = select(LabStageProgress).where(LabStageProgress.record_id == record_id)
    if current:
        # Loading work may have opened an older InnoDB snapshot. Re-read
        # prerequisites under the record lock before publishing the result,
        # without clobbering any unflushed dirty rows in this session.
        _expire_clean_progress(db, record_id)
        query = query.order_by(LabStageProgress.id).with_for_update()
    rows = db.scalars(query).all()
    by_stage = {row.stage_id: row for row in rows}
    for obj in db.new:
        if isinstance(obj, LabStageProgress) and obj.record_id == record_id and obj.stage_id:
            by_stage.setdefault(obj.stage_id, obj)
    return by_stage


def ensure_progress_row(db: Session, record: ExperimentRecord,
                        ctx: ProgressionContext, stage_id: str,
                        *, status: str = "locked") -> LabStageProgress:
    """按 ``(record_id, stage_id)`` 幂等取得进度行（并发安全）。"""
    for obj in db.new:
        if (isinstance(obj, LabStageProgress)
                and obj.record_id == record.id
                and obj.stage_id == stage_id):
            return obj
    _expire_clean_progress(db, record.id, stage_id)
    row = db.scalar(select(LabStageProgress).where(
        LabStageProgress.record_id == record.id,
        LabStageProgress.stage_id == stage_id,
    ).with_for_update())
    if row is not None:
        return row
    row = LabStageProgress(
        record_id=record.id,
        assessment_id=ctx.assessment.id,
        stage_id=stage_id,
        status=status,
        attempt_count=0,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
        return row
    except IntegrityError:
        _expire_clean_progress(db, record.id, stage_id)
        existing = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == record.id,
            LabStageProgress.stage_id == stage_id,
        ).with_for_update())
        if existing is None:  # pragma: no cover - 约束竞争失败后仍不存在属异常
            raise
        return existing


def bump_progression_revision(db: Session, record: ExperimentRecord) -> int:
    """进度版本 +1（同一事务内）。返回最新值。"""
    db.execute(
        select(LabRecord.record_id).where(LabRecord.record_id == record.id).with_for_update()
    )
    db.execute(
        _progress_revision_update(record.id, 1)
    )
    current = db.scalar(select(LabRecord.progression_revision).where(
        LabRecord.record_id == record.id))
    record.progression_revision = int(current or 0)
    return record.progression_revision


def _progress_revision_update(record_id: int, amount: int):
    from sqlalchemy import update

    return (
        update(LabRecord)
        .where(LabRecord.record_id == record_id)
        .values(progression_revision=LabRecord.progression_revision + amount)
    )


@dataclass
class StageState:
    """一关的对外状态投影（内部使用，由 ``progression_read`` 序列化）。"""

    stage: LabStage
    index: int
    status: str
    state: str
    unlocked: bool
    attempt_count: int
    checks: list[dict]
    feedback: dict
    row: LabStageProgress | None = None

    @property
    def passed(self) -> bool:
        return self.status in STAGE_EFFECTIVE_PASSED


def _normalize_attempt_checks(attempt: LabStageAttempt | None) -> dict[str, dict]:
    """最近一次尝试的每项检查结果（兼容历史 ``passed`` 布尔格式）。"""
    if attempt is None or not isinstance(attempt.result, dict):
        return {}
    result: dict[str, dict] = {}
    checks = attempt.result.get("checks")
    if isinstance(checks, list):
        for item in checks:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            status = item.get("status")
            if status is None:
                status = CHECK_STATUS_PASSED if item.get("passed") else CHECK_STATUS_FAILED
            if status not in (CHECK_STATUS_PASSED, CHECK_STATUS_FAILED,
                              CHECK_STATUS_UNAVAILABLE, CHECK_STATUS_PENDING):
                status = CHECK_STATUS_UNAVAILABLE
            result[str(item["id"])] = {
                "status": status,
                "message": str(item.get("message") or ""),
            }
    return result


def _current_feedback(db: Session, record_id: int) -> dict[str, LabStageFeedback]:
    rows = db.scalars(select(LabStageFeedback).where(
        LabStageFeedback.record_id == record_id,
        LabStageFeedback.is_current.is_(True))).all()
    return {row.stage_id: row for row in rows}


def computed_states(db: Session, record: ExperimentRecord,
                    ctx: ProgressionContext | None = None, *, current=False) -> dict[str, StageState]:
    """按「必做顺序解锁 + 内容摘要」推导每关的当前有效状态。"""
    ctx = ctx or load_context(db, record)
    if ctx is None:
        return {}
    rows = progress_rows(db, record.id, current=current)
    latest_attempts: dict[int, LabStageAttempt] = {}
    latest_ids = {row.latest_attempt_id for row in rows.values() if row.latest_attempt_id}
    if latest_ids:
        for attempt in db.scalars(select(LabStageAttempt).where(
                LabStageAttempt.id.in_(latest_ids))):
            latest_attempts[attempt.id] = attempt
    feedback_rows = _current_feedback(db, record.id)
    states: dict[str, StageState] = {}
    prior_required_ok = True
    for index, stage in enumerate(ctx.progression.stages):
        row = rows.get(stage.id)
        status = row.status if row is not None else "locked"
        unlocked = prior_required_ok
        # 内容摘要变化 → 通过依据失效（§3.4）；读取时再兜底一次，避免遗漏写路径。
        if (row is not None and status in STAGE_EFFECTIVE_PASSED
                and row.input_digest and row.input_digest != ctx.digests.get(stage.id)):
            status = "stale"
        # 前置必做关未通过时，下游不得呈现为有效通过（兜底保护）。
        if not unlocked and status in STAGE_EFFECTIVE_PASSED:
            status = "stale"
        if status in ("locked", "available", "in_progress", "failed"):
            if not unlocked:
                status = "locked"
            elif status == "locked":
                status = "available"
        attempt = latest_attempts.get(row.latest_attempt_id) if row and row.latest_attempt_id else None
        attempt_status = _normalize_attempt_checks(attempt)
        checks: list[dict] = []
        for rule in ctx.rules_for_stage(stage.id):
            entry = attempt_status.get(rule.id)
            if status in STAGE_EFFECTIVE_PASSED and entry is None:
                check_status = CHECK_STATUS_PENDING
            elif entry is None:
                check_status = CHECK_STATUS_PENDING
            else:
                check_status = entry["status"]
            if check_status == CHECK_STATUS_PASSED:
                message = entry["message"] if entry and entry.get("message") else rule.message_pass
            elif check_status == CHECK_STATUS_FAILED:
                message = entry["message"] if entry and entry.get("message") else rule.message_fail
            elif check_status == CHECK_STATUS_UNAVAILABLE:
                message = "检查证据不足，请重新运行本关后再试"
            else:
                message = "等待运行本关"
            checks.append({
                "id": rule.id,
                "status": check_status,
                "message": message,
                "message_fail": rule.message_fail,
            })
        feedback_row = feedback_rows.get(stage.id)
        feedback = {"status": None, "message": "", "stale": False, "result": {}, "error_code": None}
        if feedback_row is not None:
            stale = (feedback_row.status == "stale"
                     or (feedback_row.input_digest
                         and feedback_row.input_digest != ctx.digests.get(stage.id)))
            feedback = {
                "status": feedback_row.status,
                "message": str(feedback_row.content or ""),
                "stale": bool(stale),
                "result": copy.deepcopy(feedback_row.result or {}),
                "error_code": feedback_row.error_code,
            }
        states[stage.id] = StageState(
            stage=stage,
            index=index,
            status=status,
            state=STAGE_STATE_BY_STATUS.get(status, "locked"),
            unlocked=unlocked,
            attempt_count=int(row.attempt_count or 0) if row else 0,
            checks=checks,
            feedback=feedback,
            row=row,
        )
        if stage.required:
            prior_required_ok = prior_required_ok and status in STAGE_EFFECTIVE_PASSED
    return states


def stage_states(db: Session, record: ExperimentRecord,
                 ctx: ProgressionContext | None = None) -> dict[str, StageState]:
    return computed_states(db, record, ctx)


def _runtime_binding(target):
    """运行环境状态保存在 LabRecord（实验记录绑定），接受上下文/绑定行。"""
    if isinstance(target, ProgressionContext):
        return target.binding
    return target


def kernel_state(target) -> str:
    binding = _runtime_binding(target)
    runtime = getattr(binding, "runtime_state", None) or "none"
    return KERNEL_STATE_BY_RUNTIME.get(runtime, "unavailable")


def set_runtime_state(target, state: str) -> None:
    """更新运行环境状态（不 commit；调用方与业务写入同事务）。"""
    if state not in KERNEL_STATE_BY_RUNTIME:
        raise ValueError(f"unknown runtime state: {state}")
    binding = _runtime_binding(target)
    if binding is not None:
        binding.runtime_state = state


# ── 活动任务（执行 / 检查 / 恢复） ─────────────────────────────────────────


def active_execution(db: Session, record_id: int) -> KernelExecution | None:
    return db.scalar(select(KernelExecution).where(
        KernelExecution.record_id == record_id,
        KernelExecution.status.in_(ACTIVE_EXECUTION_STATUSES),
    ).order_by(KernelExecution.created_at.desc(), KernelExecution.id.desc()))


def active_stage_check(db: Session, record_id: int) -> LabRun | None:
    rows = db.scalars(select(LabRun).where(
        LabRun.record_id == record_id,
        LabRun.kind == LAB_RUN_STAGE_CHECK,
        LabRun.status.in_(ACTIVE_LAB_RUN_STATUSES),
    ).order_by(LabRun.id.desc())).all()
    for row in rows:
        if row.status in ("running", "recovering"):
            return row
        # Pre-enqueued auto stage_check runs stay queued until their trigger
        # KernelExecution finishes; if that execution was cancelled or failed,
        # the dormant run must not lock the student out of editing/rerunning.
        exec_id = (row.snapshot or {}).get("execution_id")
        if not exec_id:
            return row
        execution = db.get(KernelExecution, int(exec_id))
        if execution is not None and execution.status in ("queued", "running", "recovering", "succeeded"):
            return row
    return None


def active_recovery(db: Session, record_id: int) -> LabRecovery | None:
    return db.scalar(select(LabRecovery).where(
        LabRecovery.record_id == record_id,
        LabRecovery.status.in_(ACTIVE_RECOVERY_STATUSES),
    ).order_by(LabRecovery.id.desc()))


def active_operation(db: Session, record_id: int) -> dict | None:
    """当前占用整份作答的互斥任务（§5.6）。"""
    recovery = active_recovery(db, record_id)
    if recovery is not None:
        return {"kind": "recovery", "id": recovery.id, "status": recovery.status,
                "stage_id": recovery.target_stage_id,
                "cell_id": (recovery.cursor or {}).get("cell_id")}
    execution = active_execution(db, record_id)
    if execution is not None:
        return {"kind": "execution", "id": execution.id, "status": execution.status,
                "cell_id": execution.cell_id,
                "stage_id": getattr(execution, "stage_id", None)}
    check = active_stage_check(db, record_id)
    if check is not None:
        return {"kind": "stage_check", "id": check.id, "status": check.status,
                "stage_id": (check.snapshot or {}).get("stage_id"),
                "cell_id": (check.snapshot or {}).get("trigger_cell_id")}
    return None


def has_active_operation(db: Session, record_id: int) -> bool:
    return active_operation(db, record_id) is not None


# ── 公开进度读模型（§6.3 前端契约） ────────────────────────────────────────


def _active_task_projection(db: Session, record: ExperimentRecord,
                            ctx: ProgressionContext,
                            states: dict[str, StageState]) -> dict | None:
    recovery = active_recovery(db, record.id)
    if recovery is not None:
        plan = recovery.plan or []
        cursor = recovery.cursor or {}
        step_index = int(cursor.get("step_index") or 0)
        return {
            "kind": "recovery",
            "id": recovery.id,
            "status": recovery.status,
            "stage_id": cursor.get("stage_id") or recovery.target_stage_id,
            "cell_id": cursor.get("cell_id"),
            "progress": {"index": min(step_index + 1, max(len(plan), 1)),
                         "total": max(len(plan), 1)},
        }
    execution = active_execution(db, record.id)
    if execution is not None:
        stage_id = getattr(execution, "stage_id", None) or ctx.stage_for_cell.get(
            execution.cell_id)
        queued = int(db.scalar(select(func.count()).select_from(KernelExecution).where(
            KernelExecution.record_id == record.id,
            KernelExecution.status.in_(ACTIVE_EXECUTION_STATUSES),
        )) or 0)
        index = 1
        if execution.status == "queued":
            ahead = db.scalar(select(func.count()).select_from(KernelExecution).where(
                KernelExecution.record_id == record.id,
                KernelExecution.status == "queued",
                KernelExecution.id < execution.id,
            ))
            index = int(ahead or 0) + 1
        return {
            "kind": "execution",
            "id": execution.id,
            "status": execution.status,
            "stage_id": stage_id,
            "cell_id": execution.cell_id,
            "progress": {"index": index, "total": max(queued, 1)},
        }
    check = active_stage_check(db, record.id)
    if check is not None:
        snapshot = check.snapshot or {}
        return {
            "kind": "stage_check",
            "id": check.id,
            "status": check.status if check.status != "queued" else "pending",
            "stage_id": snapshot.get("stage_id"),
            "cell_id": snapshot.get("trigger_cell_id"),
            "progress": {"index": 1 if check.status == "running" else 0, "total": 1},
        }
    return None


def _recovery_projection(db: Session, record: ExperimentRecord) -> dict | None:
    recovery = db.scalar(select(LabRecovery).where(
        LabRecovery.record_id == record.id).order_by(LabRecovery.id.desc()))
    if recovery is None or recovery.status in ("succeeded", "cancelled"):
        return None
    plan = recovery.plan or []
    return {
        "id": recovery.id,
        "status": recovery.status,
        "cursor": recovery.cursor or {},
        "total_cell_ids": len(plan),
        "target_stage_id": recovery.target_stage_id,
        "cancel_requested": bool(recovery.cancel_requested),
        "error_code": recovery.error_code,
        "error_message": recovery.error_message,
    }


def _public_datasets(db: Session, ctx: ProgressionContext) -> list[dict]:
    if not ctx.dataset_id:
        return []
    from app.models import LabDatasetVersion
    from app.services import lab_data_service

    dataset = db.get(LabDatasetVersion, ctx.dataset_id)
    if dataset is None or dataset.status != "ready":
        return []
    try:
        files = lab_data_service.notebook_course_manifest(db, dataset.id)
    except Exception:  # 数据集尚未校验/文件缺失时不阻塞进度读取
        files = []
    return [{
        "id": dataset.id,
        "name": dataset.name,
        "task_type": dataset.task_type,
        "status": dataset.status,
        "sha256": dataset.sha256,
        "files": files,
    }]


def _record_is_read_only(db: Session, record: ExperimentRecord) -> bool:
    """判断记录当前是否受只读教学班/关闭学期、未开放/已截止窗口或截止时间限制。"""
    from app.models import AcademicTerm, CourseOffering, OfferingExperiment, TeachingClass
    from app.services import offering_service as offering_scope

    delivery = None
    if record.offering_id and (record.lesson_id or record.module_id):
        delivery = db.scalar(select(OfferingExperiment).where(
            OfferingExperiment.offering_id == record.offering_id,
            OfferingExperiment.entry_kind == ("lesson" if record.lesson_id else "module"),
            OfferingExperiment.entry_id == (record.lesson_id or record.module_id),
        ))
    offering_obj = db.get(CourseOffering, record.offering_id) if record.offering_id else None
    term_obj = (db.get(AcademicTerm, offering_obj.academic_term_id)
                if offering_obj and offering_obj.academic_term_id else None)
    klass_obj = (db.get(TeachingClass, offering_obj.teaching_class_id)
                 if offering_obj and offering_obj.teaching_class_id else None)
    if offering_obj is not None and offering_scope.offering_read_only(offering_obj, term_obj, klass_obj):
        return True
    if delivery is not None and delivery.status != "published":
        return True
    window = offering_scope.experiment_window_info(delivery)
    if not window["is_open"]:
        return True
    deadline, _ = offering_scope.submission_deadline(db, record, delivery)
    if deadline and offering_scope.utc_now() >= deadline:
        return True
    return False


def progression_read(db: Session, record: ExperimentRecord) -> dict:
    """学生公开进度响应（前端契约；不含任何私有判据）。"""
    ctx = load_context(db, record)
    if ctx is None:
        binding = db.get(LabRecord, record.id)
        return {
            "enabled": False,
            "record_revision": record.record_revision,
            "progression_revision": int(getattr(binding, "progression_revision", 0) or 0),
        }
    states = computed_states(db, record, ctx)
    operation = active_operation(db, record.id)
    all_required_passed = all(
        stage_state.passed
        for stage_state in states.values() if stage_state.stage.required
    )
    stages = []
    for stage_id in ctx.stage_order:
        stage_state = states[stage_id]
        stages.append({
            "id": stage_state.stage.id,
            "title": stage_state.stage.title,
            "required": bool(stage_state.stage.required),
            "order": stage_state.index,
            "cell_ids": list(stage_state.stage.cell_ids),
            "report_cell_ids": list(stage_state.stage.report_cell_ids),
            "check_trigger_cell_id": ctx.trigger_by_stage.get(stage_id),
            "timeout_seconds": stage_state.stage.timeout_seconds,
            "state": stage_state.state,
            "status": stage_state.status,
            "attempt_count": stage_state.attempt_count,
            "feedback": stage_state.feedback,
            "checks": stage_state.checks,
        })
    kernel = kernel_state(ctx)
    read_only = _record_is_read_only(db, record)
    can_edit = (not read_only) and operation is None
    can_execute = (not read_only) and operation is None and kernel not in ("needs_recovery", "unavailable")
    can_submit = (not read_only) and operation is None and all_required_passed and kernel != "unavailable"
    return {
        "enabled": True,
        "mode": ctx.progression.mode,
        "schema_version": ctx.progression.schema_version,
        "assessment_version": ctx.assessment.version,
        "assessment_id": ctx.assessment.id,
        "record_revision": record.record_revision,
        "progression_revision": int(getattr(ctx.binding, "progression_revision", 0) or 0),
        "can_edit": bool(can_edit),
        "can_execute": bool(can_execute),
        "can_submit": bool(can_submit),
        "kernel_state": kernel,
        "stages": stages,
        "active_task": _active_task_projection(db, record, ctx, states),
        "recovery": _recovery_projection(db, record),
        "datasets": _public_datasets(db, ctx),
        "public_data_hint": PUBLIC_DATA_HINT,
    }


def attempts_read(db: Session, record: ExperimentRecord, stage_id: str, *,
                  page: int = 1, page_size: int = 20) -> dict:
    """分页读取本关尝试历史（新→旧，编号从 1 递增）。"""
    ctx = load_context(db, record)
    if ctx is None:
        raise api_error(404, "STAGE_NOT_FOUND", "此实验未启用分关学习")
    if stage_id not in ctx.stage_by_id:
        raise api_error(404, "STAGE_NOT_FOUND", "关卡不存在")
    page = max(1, int(page or 1))
    page_size = min(max(1, int(page_size or 20)), 100)
    total = int(db.scalar(select(func.count()).select_from(LabStageAttempt).where(
        LabStageAttempt.record_id == record.id,
        LabStageAttempt.stage_id == stage_id)) or 0)
    rows = db.scalars(select(LabStageAttempt).where(
        LabStageAttempt.record_id == record.id,
        LabStageAttempt.stage_id == stage_id,
    ).order_by(LabStageAttempt.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for offset, attempt in enumerate(rows):
        attempt_number = total - ((page - 1) * page_size + offset)
        checks = []
        for item in (attempt.result or {}).get("checks", []) if isinstance(attempt.result, dict) else []:
            if not isinstance(item, dict):
                continue
            status = item.get("status")
            if status is None:
                status = CHECK_STATUS_PASSED if item.get("passed") else CHECK_STATUS_FAILED
            checks.append({"id": item.get("id"), "status": status,
                           "message": str(item.get("message") or "")})
        items.append({
            "id": attempt.id,
            "attempt_number": attempt_number,
            "status": attempt.status,
            "source": attempt.source,
            "created_at": attempt.created_at,
            "finished_at": attempt.finished_at,
            "checks": checks,
            "input_digest": attempt.input_digest,
            "teacher_decision": (
                {"action": attempt.decision, "reason": attempt.decision_reason}
                if attempt.decision else None
            ),
            "summary": (attempt.result or {}).get("summary", {})
            if isinstance(attempt.result, dict) else {},
        })
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# ── 执行 / 保存准入 ────────────────────────────────────────────────────────


def check_request_versions(db: Session, record: ExperimentRecord, payload) -> None:
    expected_record = payload.expected_record_revision
    if expected_record is not None and expected_record != record.record_revision:
        raise api_error(409, "RECORD_REVISION_CONFLICT",
                        "作答已在其他页面更新，请刷新页面后重试")
    expected_progression = payload.expected_progression_revision
    if expected_progression is not None:
        binding = db.get(LabRecord, record.id)
        revision = binding.progression_revision if binding is not None else 0
        if expected_progression != revision:
            raise api_error(409, "PROGRESSION_REVISION_CONFLICT",
                            "关卡进度已在其他页面更新，请刷新页面后重试")


def _upstream_triggers_executed(db: Session, record: ExperimentRecord,
                               ctx: ProgressionContext, stage_id: str) -> bool:
    """目标关之前的所有必做关触发格是否都已在当前记录上成功执行过。

    用于「运行下一关」前的预览/调试：过关仍必须由程序检查决定，但允许学生在
    上游代码确实运行过之后提前运行后续单元格（D05 预览 + §3.5 调试）。
    """
    index = ctx.index_of(stage_id)
    if index <= 0:
        return False
    for stage in ctx.progression.stages[:index]:
        if not stage.required:
            continue
        trigger = ctx.trigger_by_stage.get(stage.id)
        if trigger is None:
            return False
        executed = db.scalar(select(KernelExecution.id).where(
            KernelExecution.record_id == record.id,
            KernelExecution.cell_id == trigger,
            KernelExecution.status == "succeeded",
        ).limit(1))
        if executed is None:
            return False
    return True


def assert_cell_executable(db: Session, record: ExperimentRecord,
                           ctx: ProgressionContext, cell_id: str) -> str | None:
    """校验单元格执行权限；返回所属关卡 ID（关外单元格返回 None）。

    规则（§3.5 / §6.5）：任何入口都使用同一关卡权限；
    - 可见代码格必须归属唯一关卡（配置失效 → 422）；
    - 锁定关卡中的代码格拒绝执行（403 STAGE_LOCKED）；
    - 执行/检查/恢复期间拒绝新的执行（409 NOTEBOOK_OPERATION_ACTIVE）；
    - 内核需要恢复时先走恢复流程（409 KERNEL_RECOVERY_REQUIRED）。
    """
    stage_id = ctx.stage_for_cell.get(cell_id)
    if stage_id is None:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        "该单元格未归属任何关卡，请教师修复关卡映射")
    states = computed_states(db, record, ctx, current=True)
    stage_state = states.get(stage_id)
    if stage_state is None or not stage_state.unlocked or stage_state.status == "locked":
        raise api_error(403, "STAGE_LOCKED", "请先完成前置关卡，本关尚未解锁")
    operation = active_operation(db, record.id)
    if operation is not None:
        raise api_error(409, "NOTEBOOK_OPERATION_ACTIVE",
                        "有执行、检查或恢复任务正在进行，请稍候")
    kernel = kernel_state(ctx)
    if kernel == "unavailable":
        raise api_error(503, "RUNTIME_UNAVAILABLE", "运行环境暂不可用，请稍后重试或联系教师")
    if kernel == "needs_recovery":
        raise api_error(409, "KERNEL_RECOVERY_REQUIRED",
                        "运行环境需要恢复，请先点击「一键恢复前置状态」")
    return stage_id


def observations_for_execution(ctx: ProgressionContext, cell_id: str) -> list[dict]:
    """本次执行声明的结构化观察（仅关卡触发格采集整关证据）。"""
    stage_id = ctx.stage_for_cell.get(cell_id)
    if stage_id is None or ctx.trigger_by_stage.get(stage_id) != cell_id:
        return []
    declarations: list[dict] = []
    for rule in ctx.rules_for_stage(stage_id):
        observation_kind = OBSERVATION_KIND_BY_RULE.get(rule.kind)
        if observation_kind is None:
            continue  # python 规则消费其他规则的证据，不单独声明观察
        declarations.append({"id": rule.id, "variable": rule.variable or None,
                             "kind": observation_kind})
    return declarations


def validate_observations(declarations: list[dict]) -> list[dict]:
    """把观察声明限制在 runner 支持范围内（§5.2）；非法抛 422。"""
    from app.services.kernel_queue import normalize_observations

    try:
        return normalize_observations(declarations)
    except ValueError as exc:
        raise api_error(422, "STAGE_EVIDENCE_LIMIT", f"观察数据超过支持范围：{exc}") from exc


# ── 失效规则（§3.4） ───────────────────────────────────────────────────────


def _stale_stage_rows(db: Session, record: ExperimentRecord,
                      ctx: ProgressionContext, stage_ids: set[str],
                      reason: str) -> list[str]:
    if not stage_ids:
        return []
    rows = db.scalars(select(LabStageProgress).where(
        LabStageProgress.record_id == record.id,
        LabStageProgress.stage_id.in_(stage_ids),
        LabStageProgress.status.in_(STAGE_EFFECTIVE_PASSED),
    ).with_for_update().execution_options(populate_existing=True)).all()
    invalidated: list[str] = []
    for row in rows:
        row.status = "stale"
        row.stale_reason = reason
        invalidated.append(row.stage_id)
    return invalidated


def _invalidate_feedback_for_cells(db: Session, record: ExperimentRecord,
                                   ctx: ProgressionContext,
                                   changed_cell_ids: set[str]) -> list[str]:
    stage_ids = {
        stage_id for cell_id in changed_cell_ids
        for stage_id in [ctx.stage_for_cell.get(cell_id)]
        if stage_id
    }
    report_stage_ids = {
        stage_id for stage_id in stage_ids
        for cell_id in changed_cell_ids
        if cell_id in ctx.stage_by_id[stage_id].report_cell_ids
    }
    if not report_stage_ids:
        return []
    rows = db.scalars(select(LabStageFeedback).where(
        LabStageFeedback.record_id == record.id,
        LabStageFeedback.stage_id.in_(report_stage_ids),
        LabStageFeedback.is_current.is_(True),
    ).with_for_update().execution_options(populate_existing=True)).all()
    invalidated = []
    for row in rows:
        row.status = "stale"
        row.is_current = False
        invalidated.append(f"{row.stage_id}:{row.id}")
    return invalidated


def invalidate_for_sources(db: Session, record: ExperimentRecord,
                           ctx: ProgressionContext, merged_sources: dict,
                           changed_cell_ids: set[str]) -> dict:
    """保存作答后按新内容摘要失效下游通过结果（§3.4）。

    - 相同内容保存（``changed_cell_ids`` 为空）不做任何失效、不递增进度版本；
    - 代码/内容变化时，任何前缀摘要变化的已通过关卡（本关及后续）转 ``stale``；
    - 分析回答变化只让对应关卡 AI 学习反馈过期，不影响程序通过；
    - 有实际失效时 ``progress_revision`` 由调用方在同一事务中 +1。
    """
    changed_cell_ids = set(changed_cell_ids or ())
    information: dict = {"invalidated": [], "feedback_invalidated": [],
                         "needs_revision_bump": False}
    if not changed_cell_ids:
        return information
    information["feedback_invalidated"] = _invalidate_feedback_for_cells(
        db, record, ctx, changed_cell_ids)
    new_ctx = load_context(db, record, sources=merged_sources,
                           assessment=ctx.assessment)
    stale_ids: set[str] = set()
    reasons: dict[str, str] = {}
    changed_stage_ids = {ctx.stage_for_cell.get(cell_id) for cell_id in changed_cell_ids}
    for stage in ctx.progression.stages:
        row = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == record.id,
            LabStageProgress.stage_id == stage.id))
        if row is None or row.status not in STAGE_EFFECTIVE_PASSED:
            continue
        old_digest = row.input_digest
        new_digest = new_ctx.digests.get(stage.id)
        if old_digest and new_digest and old_digest != new_digest:
            stale_ids.add(stage.id)
            reasons[stage.id] = (
                "code_changed" if stage.id in changed_stage_ids else "upstream_changed")
    invalidated = _stale_stage_rows(db, record, ctx, stale_ids, "code_changed")
    for stage_id, reason in reasons.items():
        row = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == record.id,
            LabStageProgress.stage_id == stage_id))
        if row is not None and row.stale_reason != reason:
            row.stale_reason = reason
    information["invalidated"] = invalidated
    information["needs_revision_bump"] = bool(invalidated)
    return information


def save_executed_cell(db: Session, record: ExperimentRecord,
                       ctx: ProgressionContext, cell_id: str,
                       source: str) -> dict:
    """执行前的隐式保存：学生点击运行但编辑器内容尚未落库时，先按保存规则落库。

    返回 ``{"changed", "record_revision", "progression_revision", "invalidated"}``。
    与 ``save_cells`` 使用同一内容摘要、失效与版本规则（§3.3 正常过关流程第 1 步），
    避免「执行的是未保存代码 → 自动检查证据与当前作答不一致 → 永久不通过」。
    """
    current = dict(record.cells_sources or {})
    if current.get(cell_id) == source:
        binding = db.get(LabRecord, record.id)
        return {"changed": False, "record_revision": int(record.record_revision),
                "progression_revision": int(getattr(binding, "progression_revision", 0) or 0),
                "invalidated": []}
    merged = {**current, cell_id: source}
    info = invalidate_for_sources(db, record, ctx, merged, {cell_id})
    bump = 1 if info["needs_revision_bump"] else 0
    from sqlalchemy import update

    changed = db.execute(update(ExperimentRecord).where(
        ExperimentRecord.id == record.id,
        ExperimentRecord.record_revision == record.record_revision,
    ).values(cells_sources=merged,
             record_revision=ExperimentRecord.record_revision + 1)).rowcount
    if changed != 1:  # pragma: no cover - 执行准入已在写锁内校验版本
        raise api_error(409, "RECORD_REVISION_CONFLICT",
                        "作答已在其他页面更新，请刷新页面后重试")
    if bump:
        db.execute(update(LabRecord).where(LabRecord.record_id == record.id)
                   .values(progression_revision=LabRecord.progression_revision + bump))
    record.cells_sources = merged
    record.record_revision = int(record.record_revision) + 1
    binding = db.get(LabRecord, record.id, populate_existing=True)
    db.flush()
    return {
        "changed": True,
        "record_revision": int(record.record_revision),
        "progression_revision": int(getattr(binding, "progression_revision", 0) or 0),
        "invalidated": info["invalidated"],
    }


def invalidate_before_execution(db: Session, record: ExperimentRecord,
                                ctx: ProgressionContext, stage_id: str,
                                cell_id: str) -> list[str]:
    """执行前的失效：重新执行前置代码使下游运行状态证据失效（§3.4 / §3.5）。

    - 触发格重跑：后续关卡通过结果失效，本关由自动检查重新验证；
    - 非触发格重跑：本关与后续关卡的通过结果都失效（本次运行未经过触发格复验）。
    """
    index = ctx.index_of(stage_id)
    stale_ids: set[str] = {sid for sid in ctx.stage_order[index + 1:]}
    if ctx.trigger_by_stage.get(stage_id) != cell_id:
        stale_ids.add(stage_id)
    invalidated = _stale_stage_rows(db, record, ctx, stale_ids, "rerun")
    if invalidated:
        bump_progression_revision(db, record)
    return invalidated


# ── 进度写入（自动检查 / 人工放行共用） ────────────────────────────────────


def _unlock_following_stages(db: Session, record: ExperimentRecord,
                             ctx: ProgressionContext,
                             states: dict[str, StageState] | None = None) -> list[str]:
    """按最新通过结果把可开始的关卡从 locked 提升为 available（返回被提升的关卡）。"""
    states = states or computed_states(db, record, ctx, current=True)
    reopened: list[str] = []
    for index, stage in enumerate(ctx.progression.stages):
        stage_state = states.get(stage.id)
        if stage_state is None:
            continue
        unlocked = True
        for previous in ctx.progression.stages[:index]:
            if not previous.required:
                continue
            previous_state = states.get(previous.id)
            if previous_state is None or previous_state.status not in STAGE_EFFECTIVE_PASSED:
                unlocked = False
                break
        if not unlocked:
            continue
        row = stage_state.row
        if row is None:
            row = ensure_progress_row(db, record, ctx, stage.id, status="available")
            reopened.append(stage.id)
        elif row.status == "locked":
            row.status = "available"
            row.stale_reason = None
            reopened.append(stage.id)
    return reopened


def _relock_following_stages(db: Session, record: ExperimentRecord,
                              ctx: ProgressionContext, after_index: int) -> list[str]:
    """撤销放行/失败后重新计算：后续未通过的关卡回到 locked。"""
    relocked: list[str] = []
    for stage in ctx.progression.stages[after_index + 1:]:
        row = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == record.id,
            LabStageProgress.stage_id == stage.id).with_for_update()
            .execution_options(populate_existing=True))
        if row is None:
            continue
        if row.status in ("available", "in_progress"):
            row.status = "locked"
            relocked.append(stage.id)
        elif row.status in STAGE_EFFECTIVE_PASSED:
            row.status = "stale"
            row.stale_reason = "upstream_revoked"
            relocked.append(stage.id)
    return relocked


def apply_stage_attempt(db: Session, record: ExperimentRecord,
                        ctx: ProgressionContext, stage_id: str,
                        attempt: LabStageAttempt, judgement: dict,
                        *, input_digest: str | None = None,
                        kernel_generation: int | None = None) -> dict:
    """把一次完成的检查尝试原子写入进度与尝试行（调用方持事务）。

    ``judgement["stage_status"]`` ∈ passed / failed / unavailable：
    - passed：本关通过并解锁后续关卡；
    - failed：本关未通过，已通过的下游关卡失效；
    - unavailable：证据不足，保持原状态（不解锁，也不把学生判成未通过）。
    """
    row = ensure_progress_row(db, record, ctx, stage_id)
    stage = ctx.stage(stage_id)
    if stage is None:
        raise api_error(404, "STAGE_NOT_FOUND", "关卡不存在")
    attempt_status = attempt.status
    if judgement.get("stage_status") == "passed":
        attempt_status = "passed"
    elif judgement.get("stage_status") == "failed":
        attempt_status = "failed"
    elif judgement.get("stage_status") == "unavailable":
        attempt_status = "error"
    attempt.status = attempt_status
    attempt.result = {
        "checks": judgement.get("checks") or [],
        "summary": judgement.get("summary") or {},
        "stage_status": judgement.get("stage_status"),
    }
    attempt.finished_at = _utcnow()
    if input_digest:
        attempt.input_digest = input_digest
    if kernel_generation is not None:
        attempt.kernel_generation = kernel_generation
    row.latest_attempt_id = attempt.id
    row.attempt_count = int(row.attempt_count or 0) + 1
    db.flush()
    stage_status = judgement.get("stage_status")
    invalidated: list[str] = []
    if stage_status == "passed":
        digest = input_digest or ctx.digests.get(stage_id)
        keep_confirmed = (
            row.status == "teacher_confirmed"
            and bool(row.input_digest)
            and row.input_digest == digest
        )
        row.input_digest = digest
        row.passed_attempt_id = attempt.id
        row.status = "teacher_confirmed" if keep_confirmed else "passed"
        row.stale_reason = None
        db.flush()
        states = computed_states(db, record, ctx, current=True)
        # 本关刚变成 passed：解锁后续关卡
        for index, later in enumerate(ctx.progression.stages):
            if later.id == stage_id:
                continue
            later_state = states.get(later.id)
            if later_state is not None and later_state.status == "locked" and index > ctx.index_of(stage_id):
                can_open = True
                for previous in ctx.progression.stages[:index]:
                    if not previous.required:
                        continue
                    previous_state = states.get(previous.id)
                    if previous_state is None or previous_state.status not in STAGE_EFFECTIVE_PASSED:
                        can_open = False
                        break
                if can_open:
                    later_row = later_state.row
                    if later_row is None:
                        ensure_progress_row(db, record, ctx, later.id, status="available")
                    elif later_row.status == "locked":
                        later_row.status = "available"
                        later_row.stale_reason = None
        bump_progression_revision(db, record)
    elif stage_status == "failed":
        row.passed_attempt_id = None
        if row.status in STAGE_EFFECTIVE_PASSED or row.status == "stale":
            row.status = "failed"
        else:
            row.status = "failed"
        row.stale_reason = None
        db.flush()
        stale_ids = {sid for sid in ctx.stage_order[ctx.index_of(stage_id) + 1:]}
        invalidated = _stale_stage_rows(db, record, ctx, stale_ids, "upstream_failed")
        bump_progression_revision(db, record)
    else:
        # 证据不足：不改变通过状态，但记录尝试与最新结果供重试/教师查看。
        if row.status == "locked":
            stage_state = computed_states(db, record, ctx, current=True).get(stage_id)
            if stage_state is not None and stage_state.unlocked:
                row.status = "available"
        bump_progression_revision(db, record)
    db.flush()
    return {"attempt": attempt, "stage_status": stage_status,
            "invalidated": invalidated, "progress_status": row.status}


def apply_teacher_decision(db: Session, record: ExperimentRecord,
                           ctx: ProgressionContext, stage_id: str,
                           attempt: LabStageAttempt, action: str,
                           *, input_digest: str) -> dict:
    """教师确认/撤销确认（§5.5 / A21）：追加独立尝试行并重算进度与下游。"""
    stage = ctx.stage(stage_id)
    if stage is None:
        raise api_error(404, "STAGE_NOT_FOUND", "关卡不存在")
    row = ensure_progress_row(db, record, ctx, stage_id)
    invalidated: list[str] = []
    relocked: list[str] = []
    if action == "confirm":
        row.status = "teacher_confirmed"
        row.input_digest = input_digest
        row.passed_attempt_id = attempt.id
        row.latest_attempt_id = attempt.id
        row.attempt_count = int(row.attempt_count or 0) + 1
        row.stale_reason = None
        attempt.status = "passed"
        attempt.decision = "confirm"
        db.flush()
        _unlock_following_stages(db, record, ctx)
    elif action == "revoke":
        attempt.status = "superseded"
        attempt.decision = "revoke"
        row.passed_attempt_id = None
        row.latest_attempt_id = attempt.id
        row.attempt_count = int(row.attempt_count or 0) + 1
        # 撤销后重新计算本关：若仍有当前摘要下的程序通过尝试则保留 passed，否则 available。
        valid_pass = db.scalar(select(LabStageAttempt).where(
            LabStageAttempt.record_id == record.id,
            LabStageAttempt.stage_id == stage_id,
            LabStageAttempt.id != attempt.id,
            LabStageAttempt.status == "passed",
            LabStageAttempt.source.in_(("auto", "manual")),
            LabStageAttempt.input_digest == input_digest,
        ).order_by(LabStageAttempt.id.desc()))
        if valid_pass is not None:
            row.status = "passed"
            row.passed_attempt_id = valid_pass.id
            row.input_digest = input_digest
        else:
            row.status = "available"
            row.input_digest = None
        row.stale_reason = None
        db.flush()
        if row.status not in STAGE_EFFECTIVE_PASSED:
            relocked = _relock_following_stages(db, record, ctx, ctx.index_of(stage_id))
            invalidated = relocked
    else:  # pragma: no cover - schema 已限制
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "不支持的决定类型")
    db.flush()
    bump_progression_revision(db, record)
    return {"attempt": attempt, "progress_status": row.status,
            "invalidated": invalidated, "relocked": relocked}


# ── 提交闸门与快照（§7.1 / §7.3） ─────────────────────────────────────────


def assert_submit_allowed(db: Session, record: ExperimentRecord,
                          ctx: ProgressionContext | None = None) -> dict:
    """正式提交前置：必做关全部当前有效通过、无执行/检查/恢复操作。"""
    ctx = ctx or load_context(db, record)
    if ctx is None:
        return {"enabled": False}
    operation = active_operation(db, record.id)
    if operation is not None:
        raise api_error(409, "NOTEBOOK_OPERATION_ACTIVE",
                        "有执行、检查或恢复任务正在进行，请等待完成后再提交")
    if kernel_state(ctx) == "unavailable":
        raise api_error(503, "RUNTIME_UNAVAILABLE", "运行环境暂不可用，请稍后重试")
    states = computed_states(db, record, ctx)
    incomplete = [
        stage.id for stage in ctx.progression.stages
        if stage.required and not states[stage.id].passed
    ]
    if incomplete:
        raise api_error(409, "REQUIRED_STAGES_INCOMPLETE",
                        "必做关尚未全部通过，暂时不能提交")
    return {
        "enabled": True,
        "required_stage_ids": [stage.id for stage in ctx.progression.stages if stage.required],
        "optional_stage_ids": [stage.id for stage in ctx.progression.stages if not stage.required],
        "passed_optional_stage_ids": [
            stage.id for stage in ctx.progression.stages
            if not stage.required and states[stage.id].passed
        ],
    }


def progression_snapshot(db: Session, record: ExperimentRecord,
                         *, optional_stage_ids: list[str] | None = None) -> dict:
    """正式提交时冻结的分关状态（§7.1 / §7.3；选做清单默认取有效通过项）。"""
    ctx = load_context(db, record)
    if ctx is None:
        return {}
    states = computed_states(db, record, ctx)
    passed_optional = [stage.id for stage in ctx.progression.stages
                       if not stage.required and states[stage.id].passed]
    selected = passed_optional if optional_stage_ids is None else [
        stage_id for stage_id in optional_stage_ids if stage_id in ctx.stage_by_id]
    return {
        "schema_version": ctx.progression.schema_version,
        "mode": ctx.progression.mode,
        "assessment_id": ctx.assessment.id,
        "assessment_version": ctx.assessment.version,
        "progression_revision": int(getattr(ctx.binding, "progression_revision", 0) or 0),
        "record_revision": record.record_revision,
        "stages": [{
            "id": stage.id,
            "required": bool(stage.required),
            "status": states[stage.id].status,
            "attempt_id": (states[stage.id].row.passed_attempt_id
                           if states[stage.id].row else None),
            "digest": ctx.digests.get(stage.id),
        } for stage in ctx.progression.stages],
        "optional_stage_ids": selected,
        "bonus_criteria": [criterion.model_dump(mode="json")
                           for criterion in ctx.progression.bonus_criteria],
    }


# ── 参考 Notebook 配对 / 检查草稿（教师备课，§4.2 / §4.3） ─────────────────


def match_reference_cells(progression: LabProgression,
                          reference_cells: list[dict]) -> dict:
    """按稳定 cell_id 自动配对参考 Notebook，未匹配项给出候选（§4.2）。"""
    reference_ids = [cell.get("id") for cell in reference_cells if cell.get("id")]
    reference_set = set(reference_ids)
    mappings = []
    matched_cells: set[str] = set()
    candidates = []
    for stage in progression.stages:
        matched = [cell_id for cell_id in stage.cell_ids if cell_id in reference_set]
        if matched:
            mappings.append({"stage_id": stage.id, "reference_cell_ids": matched})
            matched_cells.update(matched)
    for cell_id in reference_ids:
        if cell_id in matched_cells:
            continue
        candidates.append({"cell_id": cell_id, "title": "", "similarity": 0})
    status = "matched" if len(mappings) == len(progression.stages) and not candidates else "needs_review"
    return {
        "reference": {
            "status": status,
            "cell_map": mappings,
            "candidates": candidates,
        },
        "matched_stage_count": len(mappings),
        "matched_cell_count": len(matched_cells),
        "unmatched_cell_count": len(candidates),
    }


def class_progression_summary(
    db: Session,
    *,
    offering_id: int,
    entry_kind: str,
    entry_id: int,
) -> dict:
    """教师端班级分关进度矩阵与汇总统计（单次批量查询，无 N+1）。"""
    from app.models import (
        ExperimentSubmission,
        LabGradeRevision,
        LabSubmission,
        OfferingEnrollment,
        OfferingExperiment,
        User,
    )
    from app.services import lab_assessment_service as authoring

    delivery = db.scalar(
        select(OfferingExperiment).where(
            OfferingExperiment.offering_id == offering_id,
            OfferingExperiment.entry_kind == entry_kind,
            OfferingExperiment.entry_id == entry_id,
        )
    )
    assessment = (
        db.get(LabAssessment, delivery.assessment_id)
        if delivery is not None and delivery.assessment_id
        else None
    )
    if assessment is None:
        _, assessment = authoring.get_assessments(db, entry_kind, entry_id)
    raw_prog = (assessment.config or {}).get("progression") if assessment is not None else None
    if assessment is None or not isinstance(raw_prog, dict):
        return {
            "enabled": False,
            "offering_id": offering_id,
            "entry_kind": entry_kind,
            "entry_id": entry_id,
            "assessment_id": assessment.id if assessment is not None else None,
            "stages": [],
            "stage_stats": [],
            "students": [],
        }

    progression = LabProgression.model_validate(raw_prog)
    required_stages = [s for s in progression.stages if s.required]
    required_total = len(required_stages)

    # 1. 班级有效花名册（不按 User.role 过滤，与 F05 保持一致）
    roster_rows = db.execute(
        select(User.id, User.student_no, User.real_name, User.username)
        .join(OfferingEnrollment, OfferingEnrollment.student_id == User.id)
        .where(
            OfferingEnrollment.offering_id == offering_id,
            OfferingEnrollment.status == "active",
        )
        .order_by(User.student_no.asc(), User.id.asc())
    ).all()
    student_ids = [row[0] for row in roster_rows]

    # 2. 批量加载实验记录、LabRecord、分关进度、最近尝试与最近提交/分数
    records_by_student: dict[int, ExperimentRecord] = {}
    if student_ids:
        entry_col = ExperimentRecord.lesson_id if entry_kind == "lesson" else ExperimentRecord.module_id
        rec_rows = db.scalars(
            select(ExperimentRecord).where(
                ExperimentRecord.offering_id == offering_id,
                entry_col == entry_id,
                ExperimentRecord.student_id.in_(student_ids),
            )
        ).all()
        for rec in rec_rows:
            records_by_student[rec.student_id] = rec

    record_ids = [rec.id for rec in records_by_student.values()]
    lab_records: dict[int, LabRecord] = {}
    progress_by_record: dict[int, dict[str, LabStageProgress]] = {}
    latest_attempt_ids: set[int] = set()
    latest_sub_by_record: dict[int, tuple[ExperimentSubmission, LabSubmission | None, LabGradeRevision | None]] = {}

    if record_ids:
        for lr in db.scalars(select(LabRecord).where(LabRecord.record_id.in_(record_ids))).all():
            lab_records[lr.record_id] = lr
        for row in db.scalars(
            select(LabStageProgress).where(LabStageProgress.record_id.in_(record_ids))
        ).all():
            progress_by_record.setdefault(row.record_id, {})[row.stage_id] = row
            if row.latest_attempt_id:
                latest_attempt_ids.add(row.latest_attempt_id)

        sub_rows = db.execute(
            select(ExperimentSubmission, LabSubmission, LabGradeRevision)
            .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
            .outerjoin(LabGradeRevision, LabGradeRevision.id == LabSubmission.published_grade_id)
            .where(ExperimentSubmission.record_id.in_(record_ids))
            .order_by(ExperimentSubmission.record_id.asc(), ExperimentSubmission.attempt_number.desc())
        ).all()
        for sub, lab_sub, grade in sub_rows:
            latest_sub_by_record.setdefault(sub.record_id, (sub, lab_sub, grade))

    attempts_by_id: dict[int, LabStageAttempt] = {}
    if latest_attempt_ids:
        for att in db.scalars(
            select(LabStageAttempt).where(LabStageAttempt.id.in_(latest_attempt_ids))
        ).all():
            attempts_by_id[att.id] = att

    # 3. 聚合每关统计与逐生矩阵
    stats_map = {
        stage.id: {
            "stage_id": stage.id,
            "title": stage.title,
            "required": stage.required,
            "passed_count": 0,
            "teacher_confirmed_count": 0,
            "failed_count": 0,
            "in_progress_count": 0,
            "locked_count": 0,
            "stale_count": 0,
            "not_started_count": 0,
        }
        for stage in progression.stages
    }

    students_out: list[dict] = []
    for stu_id, student_no, real_name, username in roster_rows:
        rec = records_by_student.get(stu_id)
        binding = lab_records.get(rec.id) if rec is not None else None
        rec_progress = progress_by_record.get(rec.id, {}) if rec is not None else {}

        stage_cells: list[dict] = []
        passed_required = 0
        prior_required_ok = True
        for stage in progression.stages:
            stat = stats_map[stage.id]
            if rec is None:
                status = "not_started"
                state = "locked" if not prior_required_ok else "available"
                attempt_count = 0
                failed_msg = ""
                stat["not_started_count"] += 1
            else:
                row = rec_progress.get(stage.id)
                status = row.status if row is not None else ("available" if prior_required_ok else "locked")
                if status in ("locked", "available", "in_progress", "failed"):
                    if not prior_required_ok:
                        status = "locked"
                    elif status == "locked":
                        status = "available"
                state = STAGE_STATE_BY_STATUS.get(status, "locked")
                attempt_count = int(row.attempt_count or 0) if row is not None else 0
                failed_msg = ""
                if row is not None and row.latest_attempt_id and status in ("failed", "stale"):
                    att = attempts_by_id.get(row.latest_attempt_id)
                    if att is not None and isinstance(att.result, dict):
                        for chk in att.result.get("checks") or []:
                            if isinstance(chk, dict) and chk.get("status") in ("failed", "unavailable"):
                                failed_msg = str(chk.get("message") or chk.get("message_fail") or "")
                                break
                if status == "passed":
                    stat["passed_count"] += 1
                elif status == "teacher_confirmed":
                    stat["teacher_confirmed_count"] += 1
                elif status == "failed":
                    stat["failed_count"] += 1
                elif status == "stale":
                    stat["stale_count"] += 1
                elif status == "locked":
                    stat["locked_count"] += 1
                else:
                    stat["in_progress_count"] += 1

            is_effective = status in STAGE_EFFECTIVE_PASSED
            if stage.required:
                if is_effective:
                    passed_required += 1
                prior_required_ok = prior_required_ok and is_effective

            stage_cells.append({
                "id": stage.id,
                "status": status,
                "state": state,
                "attempt_count": attempt_count,
                "latest_failed_message": failed_msg,
            })

        latest_sub_id = None
        latest_sub_status = None
        latest_score = None
        if rec is not None and rec.id in latest_sub_by_record:
            sub, lab_sub, grade = latest_sub_by_record[rec.id]
            latest_sub_id = sub.id
            if grade is not None:
                latest_score = grade.total
                latest_sub_status = "graded"
            elif lab_sub is not None and lab_sub.review_requested:
                latest_sub_status = "needs_review"
            elif sub.score is not None:
                latest_score = sub.score
                latest_sub_status = "graded"
            else:
                latest_sub_status = "submitted"

        students_out.append({
            "student_id": stu_id,
            "student_no": student_no or "",
            "real_name": real_name or username,
            "record_id": rec.id if rec is not None else None,
            "record_revision": int(rec.record_revision or 0) if rec is not None else None,
            "progression_revision": int(binding.progression_revision or 0) if binding is not None else 0,
            "passed_required_count": passed_required,
            "required_total": required_total,
            "stages": stage_cells,
            "latest_submission_id": latest_sub_id,
            "latest_submission_status": latest_sub_status,
            "latest_score": latest_score,
        })

    return {
        "enabled": True,
        "offering_id": offering_id,
        "entry_kind": entry_kind,
        "entry_id": entry_id,
        "assessment_id": assessment.id,
        "stages": [
            {"id": s.id, "title": s.title, "required": s.required, "order": idx}
            for idx, s in enumerate(progression.stages)
        ],
        "stage_stats": [stats_map[s.id] for s in progression.stages],
        "students": students_out,
    }


__all__ = [
    "ACTIVE_LAB_RUN_STATUSES",
    "ACTIVE_RECOVERY_STATUSES",
    "CHECK_STATUS_FAILED",
    "CHECK_STATUS_PASSED",
    "CHECK_STATUS_PENDING",
    "CHECK_STATUS_UNAVAILABLE",
    "KERNEL_STATE_BY_RUNTIME",
    "OBSERVATION_KIND_BY_RULE",
    "PUBLIC_DATA_HINT",
    "ProgressionContext",
    "STAGE_EFFECTIVE_PASSED",
    "STAGE_STATE_BY_STATUS",
    "StageState",
    "active_execution",
    "active_operation",
    "active_recovery",
    "active_stage_check",
    "apply_stage_attempt",
    "apply_teacher_decision",
    "assert_cell_executable",
    "assert_submit_allowed",
    "assessment_for_record",
    "attempts_read",
    "bump_progression_revision",
    "canonical_digest",
    "class_progression_summary",
    "computed_states",
    "ensure_progress_row",
    "has_active_operation",
    "invalidate_before_execution",
    "invalidate_for_sources",
    "save_executed_cell",
    "kernel_state",
    "load_context",
    "match_reference_cells",
    "observations_for_execution",
    "progression_read",
    "progression_snapshot",
    "progress_rows",
    "set_runtime_state",
    "stage_states",
    "validate_observations",
]
