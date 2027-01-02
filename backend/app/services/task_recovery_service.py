"""Classified recovery for interrupted tasks (plan 02.4).

Business tables remain authoritative.  This service classifies suspicious
tasks into explicit categories, previews the impact of an action, and executes
recovery with version/ownership checks, idempotency keys and an append-only
audit trail.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import (
    AdminBatch, AdminBatchItem, AuditEvent, CodeGrade, EnvironmentBuildJob, EnvironmentDraft,
    EnvironmentProfile, EnvironmentVersion, ExamAnswer, ExamSubmission, KernelExecution,
    LabResourceLease, LabRun, OpsTaskExecution, OpsTaskRecoveryAudit, PracticeSubmission,
    Submission, User,
)
from app.models.credential_delivery import CredentialDelivery
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.task_recovery")

TASK_TYPES = (
    "judge_assignment", "judge_exam", "ai_grade_formal", "ai_grade_practice",
    "lab_run", "kernel_exec", "account_batch", "environment_build",
)
CATEGORY_LABELS = {
    "unclaimed": "已入库未认领",
    "interrupted": "执行中断",
    "result_written_receipt_missing": "结果已写、回执缺失",
    "manual_finalized": "人工已定分",
    "ownership_conflict_or_external_unknown": "归属冲突或外部结果未知",
    "healthy": "状态正常",
}
ACTION_LABELS = {
    "requeue": "重新入队/补发唤醒",
    "rebuild_receipt": "重建回执/汇总",
    "to_review": "转人工复核",
    "freeze": "冻结自动重试",
    "preserve": "保留人工最终分",
}
ALLOWED_ACTIONS = {
    "unclaimed": ["requeue", "freeze"],
    "interrupted": ["requeue", "to_review", "freeze"],
    "result_written_receipt_missing": ["rebuild_receipt", "to_review"],
    "manual_finalized": ["preserve"],
    "ownership_conflict_or_external_unknown": ["freeze", "to_review", "preserve"],
    "healthy": [],
}
_AI_UNKNOWN_MARKERS = ("timeout", "timed out", "超时", "unknown", "未知", "连接中断", "connection")
_STRING_ID_TASK_TYPES = frozenset({"account_batch"})
# Submission.status 合法终态展示值：涵盖 data_v1(graded)、legacy/shadow pytest
# (accepted/wrong_answer/time_limit_exceeded/runtime_error)、历史状态与人工复核。
_SUBMISSION_TERMINAL_DISPLAY_STATUSES = frozenset({
    "graded", "accepted", "wrong_answer", "time_limit_exceeded",
    "runtime_error", "passed", "failed", "partial", "review_required",
})
_MANUAL_TRIAGE_ERROR_CODES = frozenset({"MANUAL_REVIEW", "MANUAL_FREEZE"})


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    normalized = as_utc(value)
    return normalized.isoformat() if normalized else None


def _age_seconds(value: datetime | None, now: datetime) -> int | None:
    if value is None:
        return None
    normalized = as_utc(value)
    if normalized is None:
        return None
    return max(0, int((now - normalized).total_seconds()))


def _model_for(task_type: str):
    if task_type == "judge_assignment":
        return Submission
    if task_type == "judge_exam":
        return ExamAnswer
    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        return CodeGrade
    if task_type == "lab_run":
        return LabRun
    if task_type == "kernel_exec":
        return KernelExecution
    if task_type == "account_batch":
        return AdminBatch
    if task_type == "environment_build":
        return EnvironmentBuildJob
    raise api_error(422, "TASK_TYPE_INVALID", f"不支持的任务类型: {task_type}")


def _normalize_task_id(task_type: str, task_id: int | str) -> int | str:
    """Validate and coerce task_id according to the backing table's primary key type."""
    _model_for(task_type)
    if isinstance(task_id, bool) or task_id is None:
        raise api_error(422, "TASK_ID_INVALID", "任务 ID 无效")
    if task_type in _STRING_ID_TASK_TYPES:
        value = str(task_id).strip()
        if not value or len(value) > 36:
            raise api_error(422, "TASK_ID_INVALID", "账号批处理任务 ID 无效")
        return value
    if isinstance(task_id, int):
        if not 1 <= task_id <= 2**63 - 1:
            raise api_error(422, "TASK_ID_INVALID", "任务 ID 必须为正整数")
        return task_id
    if isinstance(task_id, str):
        raw = task_id.strip()
        if len(raw) <= 19 and raw.isascii() and raw.isdecimal():
            parsed = int(raw)
            if 1 <= parsed <= 2**63 - 1:
                return parsed
    raise api_error(422, "TASK_ID_INVALID", "该任务类型要求正整数任务 ID")


def _public_task_id(task_type: str, raw_id) -> int | str:
    if task_type in _STRING_ID_TASK_TYPES:
        return str(raw_id)
    return int(raw_id)


def _lab_run_resource_leases(db: Session, run_id: int, *, current=False) -> list[LabResourceLease]:
    key = f"run:{run_id}"
    query = select(LabResourceLease).where(
        (LabResourceLease.key == key)
        | ((LabResourceLease.key.like("benchmark:%")) & LabResourceLease.key.endswith(f":{key}"))
    )
    if current:
        query = query.with_for_update(read=True).execution_options(populate_existing=True)
    return list(db.scalars(query))


def _lab_worker_recovery_details(obj: LabRun, leases: list[LabResourceLease]) -> dict | None:
    """Running/recovering runs or any run holding a resource lease require lab-worker Docker recovery."""
    if obj.status not in ("running", "recovering") and not leases:
        return None
    benchmark_node = (obj.snapshot or {}).get("benchmark_node_id")
    worker_target = (
        f"benchmark lab-worker（节点 {benchmark_node}）" if benchmark_node else "general lab-worker"
    )
    lease_keys = [lease.key for lease in leases]
    lease_desc = f"资源租约 {', '.join(lease_keys)}" if lease_keys else "容器租约状态待核验"
    if not obj.lease_token:
        guidance = (
            f"API 无 Docker 容器权限，不能假定容器已停或剥离 {lease_desc}。"
            f"该任务缺少 lease_token（{worker_target} 的 recover_runs 不会自动认领空令牌记录），"
            "请先在执行节点确认对应容器已彻底停止，再由具备宿主机权限的运维流程释放租约并人工复核。"
        )
        steps = [
            f"在 {worker_target} 对应执行节点检查 Docker 容器列表，确认 run:{obj.id} 关联容器已停止",
            "容器未确认停止前严禁手工删除 lab_resource_leases 记录，避免资源超卖或独占 GPU 冲突",
            "确认无残留容器后，再按宿主机运维流程回收租约并标记人工复核",
        ]
    else:
        guidance = (
            f"API 无 Docker 容器权限，不能假定容器已停或剥离 {lease_desc}；"
            f"已保留原状态与 lease_token 交由 {worker_target} 的 recover_runs 确认停止容器并回收租约。"
            "请检查对应 worker 心跳与执行节点 Docker 服务，等待 worker 自动回收完成。"
        )
        steps = [
            f"检查 {worker_target} 在线心跳与运行日志，确认其可正常执行 recover_runs",
            "检查执行节点 Docker daemon 状态及对应容器是否可正常停止",
            "待 worker 停止容器并释放 LabResourceLease 后刷新任务恢复列表核对终态",
        ]
    return {
        "code": "LAB_WORKER_RECOVERY_REQUIRED",
        "worker_target": worker_target,
        "has_resource_lease": bool(leases),
        "resource_lease_keys": lease_keys,
        "guidance": guidance,
        "recommended_steps": steps,
    }


def _kernel_worker_recovery_details(obj: KernelExecution) -> dict | None:
    if obj.status not in ("running", "recovering"):
        return None
    node = obj.node_id or "默认执行节点"
    guidance = (
        f"API 无内核容器权限，且内核执行禁止未确认停止即重放学生代码；"
        f"已保留原状态与 lease_token 交由 kernel-worker（{node}）的 recover_executions 中断残留执行并安全终止。"
        "请检查对应 kernel-worker 心跳与执行节点 Docker 服务，等待自动回收完成。"
    )
    steps = [
        f"检查 kernel-worker（{node}）在线心跳与宿主机 Docker daemon 状态",
        "等待 recover_executions 确认中断或重建关联内核容器后再放行同记录后续单元格",
        "回收完成后由学生在页面核对变量状态并手动决定是否重跑",
    ]
    return {
        "code": "KERNEL_WORKER_RECOVERY_REQUIRED",
        "worker_target": f"kernel-worker（{node}）",
        "has_resource_lease": False,
        "resource_lease_keys": [],
        "guidance": guidance,
        "recommended_steps": steps,
    }


def _env_draft_matches_version(draft: EnvironmentDraft, version: EnvironmentVersion) -> bool:
    if (
        draft.candidate_version_id != version.id
        or draft.python_version != version.python_version
        or draft.minimum_memory_mb != version.minimum_memory_mb
    ):
        return False
    from app.services.environment_spec import canonical_requested_spec

    try:
        return canonical_requested_spec(draft.requested_spec) == canonical_requested_spec(
            version.requested_spec
        )
    except ValueError:
        return False


def _load_env_build_context(
    db: Session,
    obj: EnvironmentBuildJob,
    *,
    lock: bool = False,
) -> tuple[EnvironmentVersion | None, EnvironmentProfile | None, EnvironmentDraft | None, bool]:
    """Load version/profile/draft/newer-job state for an EnvironmentBuildJob.

    When lock=True (execute_recovery, with obj already locked FOR UPDATE),
    locks Profile -> Version -> Draft in the same acyclic order as editor and
    worker writers so InnoDB RR snapshots cannot hide concurrent archives,
    draft edits/abandons, or newer retry attempts.
    """
    if lock:
        # Lock any newer job rows in ascending id order BEFORE Profile so every
        # Job lock strictly precedes Profile -> Version -> Draft, matching
        # environment_editor_service.retry_draft_build (Job -> Profile -> Draft)
        # and environment_builder_worker (Job -> Version -> Draft).
        newer_by_id = db.scalar(
            select(EnvironmentBuildJob.id)
            .where(
                EnvironmentBuildJob.environment_version_id == obj.environment_version_id,
                EnvironmentBuildJob.id > obj.id,
            )
            .order_by(EnvironmentBuildJob.id)
            .limit(1)
            .with_for_update(read=True)
        )
        profile_id = db.scalar(
            select(EnvironmentVersion.profile_id).where(
                EnvironmentVersion.id == obj.environment_version_id
            )
        )
        profile = (
            db.scalar(
                select(EnvironmentProfile)
                .where(EnvironmentProfile.id == profile_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if profile_id is not None
            else None
        )
        version = db.scalar(
            select(EnvironmentVersion)
            .where(EnvironmentVersion.id == obj.environment_version_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        draft = (
            db.scalar(
                select(EnvironmentDraft)
                .where(EnvironmentDraft.profile_id == version.profile_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if version is not None
            else None
        )
        has_newer = newer_by_id is not None or (
            db.scalar(
                select(EnvironmentBuildJob.id)
                .where(
                    EnvironmentBuildJob.environment_version_id == obj.environment_version_id,
                    EnvironmentBuildJob.attempt_number > obj.attempt_number,
                )
                .limit(1)
            )
            is not None
        )
        return version, profile, draft, has_newer
    version = db.get(EnvironmentVersion, obj.environment_version_id)
    profile = db.get(EnvironmentProfile, version.profile_id) if version is not None else None
    draft = db.get(EnvironmentDraft, version.profile_id) if version is not None else None
    newer_stmt = (
        select(EnvironmentBuildJob.id)
        .where(
            EnvironmentBuildJob.environment_version_id == obj.environment_version_id,
            (EnvironmentBuildJob.attempt_number > obj.attempt_number)
            | (EnvironmentBuildJob.id > obj.id),
        )
        .limit(1)
    )
    has_newer = db.scalar(newer_stmt) is not None
    return version, profile, draft, has_newer


def _env_build_state_info(
    db: Session,
    obj: EnvironmentBuildJob,
    *,
    ctx: tuple[EnvironmentVersion | None, EnvironmentProfile | None, EnvironmentDraft | None, bool] | None = None,
) -> tuple[bool, str | None]:
    """Validate whether an EnvironmentBuildJob is still an active, un-superseded target."""
    version, profile, draft, has_newer = ctx if ctx is not None else _load_env_build_context(db, obj)
    if version is None or version.status in ("available", "inactive"):
        return False, "关联环境版本已可用或已停用，构建任务已失效"
    if profile is None or profile.status != "active":
        return False, "所属环境已归档，构建任务已失效"
    if has_newer:
        return False, "该环境版本已有更新的构建尝试，旧任务已失效"
    if obj.build_mode == "v2":
        if draft is None:
            return False, "关联环境草稿已弃用，构建任务已失效"
        if not _env_draft_matches_version(draft, version):
            return False, "环境草稿已修改或切换至其他候选版本，旧构建任务已失效"
        if obj.status in ("queued", "building"):
            if draft.state != "building" or draft.active_build_job_id != obj.id:
                return False, "环境草稿当前未绑定该在途构建任务，旧构建任务已失效"
        else:
            if draft.state not in ("failed", "building"):
                return False, "环境草稿已离开失败候选状态，旧构建任务已失效"
            if draft.active_build_job_id is not None and draft.active_build_job_id != obj.id:
                return False, "环境草稿已有其他活动构建任务，旧构建任务已失效"
    return True, None


def _is_student_import_forbidden(obj: Submission) -> bool:
    diag = (obj.result_details or {}).get("diagnostic")
    return (
        obj.status == "runtime_error"
        and obj.score is not None
        and isinstance(diag, dict) and diag.get("code") == "IMPORT_NOT_ALLOWED"
    )


def _code_grade_type(grade: CodeGrade) -> str:
    return "ai_grade_practice" if grade.practice_submission_id else "ai_grade_formal"


def _submission_manual_final(sub: Submission) -> bool:
    details = sub.result_details or {}
    manual = details.get("manual_review")
    return isinstance(manual, dict) and manual.get("score") is not None and sub.score is not None


def _exam_answer_manual_final(answer: ExamAnswer) -> bool:
    return answer.manual_score_at is not None or answer.manual_score_reason is not None


def _manual_final_state(db: Session, task_type: str, obj) -> bool:
    if task_type == "judge_assignment":
        return _submission_manual_final(obj)
    if task_type == "judge_exam":
        return _exam_answer_manual_final(obj)
    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        if obj.submission_id:
            target = db.get(Submission, obj.submission_id)
            return bool(target is not None and _submission_manual_final(target))
        if obj.exam_answer_id:
            target = db.get(ExamAnswer, obj.exam_answer_id)
            return bool(target is not None and _exam_answer_manual_final(target))
    return False


def _state_version(task_type: str, obj) -> str:
    fields = {}
    if isinstance(obj, Submission) or isinstance(obj, ExamAnswer):
        fields = {"g": obj.grading_status, "a": obj.attempt_count, "r": obj.result_revision,
                  "c": obj.claim_token or "", "s": obj.status if isinstance(obj, Submission) else obj.manual_score_at}
    elif isinstance(obj, CodeGrade):
        fields = {"s": obj.status, "a": obj.attempt_count, "c": obj.claim_token or "",
                  "m": obj.mode, "r": obj.result_revision}
    elif isinstance(obj, LabRun):
        fields = {"s": obj.status, "a": obj.attempts, "t": obj.lease_token or "", "re": obj.error_code}
    elif isinstance(obj, KernelExecution):
        fields = {"s": obj.status, "a": obj.attempts, "t": obj.lease_token or ""}
    elif isinstance(obj, AdminBatch):
        fields = {"s": obj.status, "a": obj.attempts, "t": obj.lease_token or ""}
    elif isinstance(obj, EnvironmentBuildJob):
        fields = {"s": obj.status, "a": obj.attempt_number, "t": obj.lease_token or ""}
    payload = json.dumps(fields, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _snapshot(task_type: str, obj) -> dict:
    if task_type == "judge_assignment":
        return {"grading_status": obj.grading_status, "status": obj.status,
                "attempts": obj.attempt_count, "score": obj.score,
                "has_claim": bool(obj.claim_token), "result_revision": obj.result_revision,
                "queued_at": _iso(obj.queued_at), "started_at": _iso(obj.started_at),
                "finished_at": _iso(obj.finished_at), "heartbeat_at": _iso(obj.heartbeat_at)}
    if task_type == "judge_exam":
        return {"grading_status": obj.grading_status, "attempts": obj.attempt_count,
                "score": obj.score, "has_claim": bool(obj.claim_token),
                "result_revision": obj.result_revision,
                "manual_score_at": _iso(obj.manual_score_at),
                "queued_at": _iso(obj.queued_at), "started_at": _iso(obj.started_at),
                "finished_at": _iso(obj.finished_at)}
    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        return {"status": obj.status, "attempts": obj.attempt_count,
                "has_claim": bool(obj.claim_token), "mode": obj.mode,
                "needs_teacher_review": bool(obj.needs_teacher_review),
                "final_score_100": obj.final_score_100,
                "result_revision": obj.result_revision,
                "last_error_summary": (obj.last_error or "")[:120] or None,
                "queued_at": _iso(obj.queued_at), "started_at": _iso(obj.started_at),
                "finished_at": _iso(obj.finished_at)}
    if task_type == "lab_run":
        return {"status": obj.status, "attempts": obj.attempts,
                "error_code": obj.error_code, "has_lease": bool(obj.lease_token),
                "active_student_id": obj.active_student_id,
                "lease_until": _iso(obj.lease_until), "started_at": _iso(obj.started_at),
                "finished_at": _iso(obj.finished_at)}
    if task_type == "kernel_exec":
        return {"status": obj.status, "attempts": obj.attempts,
                "error_code": obj.error_code, "has_lease": bool(obj.lease_token),
                "lease_until": _iso(obj.lease_until), "started_at": _iso(obj.started_at),
                "finished_at": _iso(obj.finished_at)}
    if task_type == "account_batch":
        return {"status": obj.status, "attempts": obj.attempts,
                "has_lease": bool(obj.lease_token), "lease_until": _iso(obj.lease_until),
                "error_code": obj.error_code}
    if task_type == "environment_build":
        return {"status": obj.status, "attempt_number": obj.attempt_number,
                "has_lease": bool(obj.lease_token), "lease_until": _iso(obj.lease_until),
                "error_code": obj.error_code}
    return {}


def classify_task(db: Session, task_type: str, obj, *, now: datetime | None = None,
                  settings=None, lab_leases=None, cleared_batches=None,
                  env_build_ctx=None) -> dict:
    """Classify one task object into a recovery category with allowed actions."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    current = as_utc(now) or utc_now()
    manual_final = _manual_final_state(db, task_type, obj)
    category = "healthy"
    reason = ""
    allowed = []
    last_activity = None
    worker_recovery: dict | None = None
    env_build_check: tuple[bool, str | None] | None = None

    if task_type == "judge_assignment":
        last_activity = obj.heartbeat_at or obj.started_at or obj.queued_at or obj.created_at
        age = _age_seconds(last_activity, current) or 0
        stale_running = int(getattr(settings, "judge_stale_running_seconds", 1800) or 1800)
        if manual_final:
            category, reason = "manual_finalized", "存在教师人工最终分"
        elif obj.grading_status == "running" and age > stale_running:
            category, reason = "interrupted", f"运行中任务已 {age} 秒无心跳（阈值 {stale_running} 秒）"
        elif obj.grading_status in ("pending", "queued") and age > 120:
            category, reason = "unclaimed", f"已入库 {age} 秒仍未被认领"
        elif (obj.grading_status == "completed" and obj.score is not None
              and obj.status not in _SUBMISSION_TERMINAL_DISPLAY_STATUSES):
            category, reason = "result_written_receipt_missing", "判题结果已写入但展示状态/回执未同步"
        elif obj.grading_status == "system_error" and not _is_student_import_forbidden(obj):
            category, reason = "interrupted", "任务处于终态系统错误，结果未知，需人工决定重试或复核"
    elif task_type == "judge_exam":
        last_activity = obj.heartbeat_at or obj.started_at or obj.queued_at or obj.created_at
        age = _age_seconds(last_activity, current) or 0
        stale_running = int(getattr(settings, "judge_stale_running_seconds", 1800) or 1800)
        parent = db.get(ExamSubmission, obj.submission_id)
        if manual_final:
            category, reason = "manual_finalized", "存在教师人工最终分"
        elif parent is not None and parent.status == "grading":
            if obj.grading_status == "running" and age > stale_running:
                category, reason = "interrupted", f"运行中任务已 {age} 秒无心跳"
            elif obj.grading_status in ("pending", "queued") and age > 120:
                category, reason = "unclaimed", f"已入库 {age} 秒仍未被认领"
            elif obj.grading_status == "completed" and parent.status in ("submitted", "grading") and not obj.system_error:
                category, reason = "result_written_receipt_missing", "答案已完成但考试提交尚未汇总"
            elif obj.grading_status == "system_error":
                category, reason = "interrupted", "答案处于系统错误终态，结果未知"
        elif parent is not None and parent.status == "submitted":
            category, reason = "result_written_receipt_missing", "考试提交停在 submitted，尚未进入评分汇总"
    elif task_type in ("ai_grade_formal", "ai_grade_practice"):
        last_activity = obj.started_at or obj.queued_at or obj.created_at
        age = _age_seconds(last_activity, current) or 0
        if manual_final:
            category, reason = "manual_finalized", "目标已有人工最终分，AI 结果不得覆盖"
        elif obj.status == "running" and age > 1800:
            err = (obj.last_error or "").lower()
            if any(marker in err for marker in _AI_UNKNOWN_MARKERS) or int(obj.attempt_count or 0) >= 3:
                category, reason = "ownership_conflict_or_external_unknown", "AI 运行超时且外部受理/结果状态未知"
            else:
                category, reason = "interrupted", f"AI 运行已 {age} 秒未完成"
        elif obj.status in ("pending", "queued") and age > 120:
            category, reason = "unclaimed", f"AI 任务已等待 {age} 秒未被认领"
        elif obj.status == "failed":
            category, reason = "interrupted", "AI 评分失败，需重试或转人工复核"
        elif (obj.status == "completed" and obj.mode == "active"
              and obj.submission_id and obj.final_score_100 is not None):
            target = db.get(Submission, obj.submission_id)
            if target is not None and target.score is None and not manual_final:
                category, reason = "result_written_receipt_missing", "AI 已完成正式评分但提交成绩未同步"
    elif task_type == "lab_run":
        last_activity = obj.finished_at or obj.started_at or obj.created_at
        leases = (_lab_run_resource_leases(db, obj.id) if lab_leases is None
                  else lab_leases.get(f"run:{obj.id}", []))
        lease_until = as_utc(obj.lease_until)
        if obj.status == "running":
            if lease_until is not None and lease_until <= current:
                category = "interrupted"
                worker_recovery = _lab_worker_recovery_details(obj, leases)
                reason = worker_recovery["guidance"] if worker_recovery else "实验运行租约已过期，执行中断"
        elif obj.status == "recovering":
            if lease_until is None or lease_until <= current:
                category = "interrupted"
                worker_recovery = _lab_worker_recovery_details(obj, leases)
                reason = worker_recovery["guidance"] if worker_recovery else "实验任务处于回收中状态"
        elif obj.status == "queued":
            if leases:
                category = "interrupted"
                worker_recovery = _lab_worker_recovery_details(obj, leases)
                reason = worker_recovery["guidance"] if worker_recovery else "排队中的实验任务仍关联资源租约"
            elif (_age_seconds(obj.created_at, current) or 0) > 60:
                category, reason = "unclaimed", "实验任务排队超过 60 秒未被认领"
    elif task_type == "kernel_exec":
        last_activity = obj.finished_at or obj.started_at or obj.created_at
        lease_until = as_utc(obj.lease_until)
        if obj.status == "running":
            if lease_until is not None and lease_until <= current:
                category = "interrupted"
                worker_recovery = _kernel_worker_recovery_details(obj)
                reason = worker_recovery["guidance"] if worker_recovery else "内核执行租约已过期，执行中断"
        elif obj.status == "recovering":
            if lease_until is None or lease_until <= current:
                category = "interrupted"
                worker_recovery = _kernel_worker_recovery_details(obj)
                reason = worker_recovery["guidance"] if worker_recovery else "内核执行处于回收中状态"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "内核执行排队超过 60 秒未被认领"
    elif task_type == "account_batch":
        last_activity = obj.finished_at or obj.updated_at or obj.created_at
        lease_until = as_utc(obj.lease_until)
        if obj.status in ("preparing", "applying") and lease_until is not None and lease_until <= current:
            category, reason = "interrupted", "账号批处理租约已过期"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "账号批处理排队超过 60 秒未被认领"
        elif obj.status == "failed" and obj.error_code not in _MANUAL_TRIAGE_ERROR_CODES:
            category, reason = "interrupted", "账号批处理失败，可人工核对后重试"
    elif task_type == "environment_build":
        last_activity = obj.finished_at or obj.heartbeat_at or obj.started_at or obj.created_at
        lease_until = as_utc(obj.lease_until)
        if obj.status == "building" and lease_until is not None and lease_until <= current:
            category, reason = "interrupted", "镜像构建租约已过期"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "镜像构建排队超过 60 秒未被认领"
        elif (obj.status in ("failed", "timed_out")
              and obj.error_code not in _MANUAL_TRIAGE_ERROR_CODES):
            env_build_check = _env_build_state_info(db, obj, ctx=env_build_ctx)
            if env_build_check[0]:
                category, reason = "interrupted", "镜像构建失败或超时，可重试或复核构建日志"

    allowed = list(ALLOWED_ACTIONS.get(category, []))
    if worker_recovery is not None:
        allowed = []
    if category == "interrupted" and task_type == "judge_assignment" and int(obj.attempt_count or 0) >= 3:
        allowed = [a for a in allowed if a != "requeue"]
    if category == "interrupted" and task_type == "judge_exam" and int(obj.attempt_count or 0) >= 3:
        allowed = [a for a in allowed if a != "requeue"]
    if isinstance(obj, CodeGrade) and "requeue" in allowed and (obj.attempt_count or 0) >= 3:
        allowed.remove("requeue")
        reason = "AI 评分已达到重试上限，请转人工复核"
    if task_type == "account_batch" and "requeue" in allowed:
        # prepare() cannot reuse a delivery whose ciphertext finish() cleared.
        cleared = (obj.id in cleared_batches if cleared_batches is not None else
                   db.scalar(select(CredentialDelivery.id).where(
                       CredentialDelivery.batch_id == obj.id,
                       CredentialDelivery.ciphertext.is_(None)).limit(1).with_for_update(read=True)) is not None)
        if cleared or int(obj.attempts or 0) >= 3:
            allowed.remove("requeue")
            reason = ("临时凭据已清理，请重新发起批次" if cleared else "账号批次已达到重试上限，请人工核对")
    if task_type == "environment_build" and "requeue" in allowed:
        env_valid, env_invalid_reason = (
            env_build_check if env_build_check is not None
            else _env_build_state_info(db, obj, ctx=env_build_ctx)
        )
        if not env_valid:
            allowed.remove("requeue")
            reason = f"{env_invalid_reason}，仅支持冻结或转人工复核"
        elif obj.build_mode == "v2" and obj.status in ("failed", "timed_out"):
            allowed.remove("requeue")
            reason = "V2 镜像构建已进入失败/超时终态，请通过环境编辑器重试构建（创建新尝试并同步草稿状态），此处仅支持转复核或冻结"
    state = _snapshot(task_type, obj)
    if worker_recovery is not None:
        state.update({
            "worker_recovery_required": True,
            "worker_target": worker_recovery["worker_target"],
            "has_resource_lease": worker_recovery["has_resource_lease"],
            "resource_lease_keys": worker_recovery["resource_lease_keys"],
            "recovery_guidance": worker_recovery["guidance"],
            "recommended_steps": worker_recovery["recommended_steps"],
        })
    return {
        "task_type": task_type,
        "task_id": _public_task_id(task_type, obj.id),
        "category": category,
        "category_label": CATEGORY_LABELS.get(category, category),
        "reason": reason,
        "allowed_actions": allowed,
        "manual_final": manual_final,
        "state_version": _state_version(task_type, obj),
        "last_activity_at": _iso(last_activity),
        "last_activity_age_seconds": _age_seconds(last_activity, current),
        "state": state,
    }


def _load_task(db: Session, task_type: str, task_id: int | str, *, for_update: bool = False):
    model = _model_for(task_type)
    normalized_id = _normalize_task_id(task_type, task_id)
    query = select(model).where(model.id == normalized_id)
    if for_update:
        query = query.with_for_update()
    obj = db.scalar(query.execution_options(populate_existing=True))
    if obj is None:
        raise api_error(404, "TASK_NOT_FOUND", "任务不存在")
    if isinstance(obj, CodeGrade):
        actual = _code_grade_type(obj)
        if actual != task_type:
            raise api_error(404, "TASK_NOT_FOUND", "任务不存在或类型不匹配")
    return obj


def list_recovery_tasks(
    db: Session,
    *,
    task_type: str | None = None,
    category: str | None = None,
    limit: int = 100,
    settings=None,
    now: datetime | None = None,
) -> dict:
    if task_type and task_type not in TASK_TYPES:
        raise api_error(422, "TASK_TYPE_INVALID", f"不支持的任务类型: {task_type}")
    if category and category not in CATEGORY_LABELS:
        raise api_error(422, "TASK_CATEGORY_INVALID", f"不支持的任务分类: {category}")
    types = [task_type] if task_type else list(TASK_TYPES)
    items: list[dict] = []
    counts: dict[str, int] = {}
    for kind in types:
        model = _model_for(kind)
        query = select(model)
        if kind in ("ai_grade_formal", "ai_grade_practice"):
            query = query.where(CodeGrade.practice_submission_id.is_(None) if kind == "ai_grade_formal"
                                else CodeGrade.practice_submission_id.is_not(None))
        if kind == "account_batch":
            # AdminBatch.id 为随机 UUIDv4，按 created_at 降序才能稳定覆盖最新批次。
            query = query.order_by(AdminBatch.created_at.desc(), AdminBatch.id.desc())
        else:
            query = query.order_by(model.id.desc())
        rows = db.scalars(query.limit(500)).all()
        lab_leases, cleared_batches = {}, set()
        if kind == "lab_run" and rows:
            # Both general and benchmark workers use a run:<id> suffix.
            for lease in db.scalars(select(LabResourceLease).where(
                    LabResourceLease.key.like("run:%") | LabResourceLease.key.like("benchmark:%:run:%"))):
                key = f"run:{lease.key.rsplit(':', 1)[-1]}"
                lab_leases.setdefault(key, []).append(lease)
        if kind == "account_batch" and rows:
            cleared_batches = set(db.scalars(select(CredentialDelivery.batch_id).where(
                CredentialDelivery.batch_id.in_([row.id for row in rows]),
                CredentialDelivery.ciphertext.is_(None)).distinct()))
        for obj in rows:
            info = classify_task(db, kind, obj, now=now, settings=settings,
                                 lab_leases=lab_leases, cleared_batches=cleared_batches)
            if info["category"] == "healthy":
                continue
            counts[info["category"]] = counts.get(info["category"], 0) + 1
            if category and info["category"] != category:
                continue
            items.append(info)
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break
    items.sort(key=lambda x: x.get("last_activity_at") or "", reverse=True)
    return {
        "generated_at": (as_utc(now) or utc_now()).isoformat(),
        "items": items[:limit],
        "counts": counts,
        "categories": CATEGORY_LABELS,
        "actions": ACTION_LABELS,
    }


def _worker_recovery_block(db: Session, task_type: str, obj, *, current=False) -> dict | None:
    if task_type == "lab_run":
        return _lab_worker_recovery_details(obj, _lab_run_resource_leases(db, obj.id, current=current))
    if task_type == "kernel_exec":
        return _kernel_worker_recovery_details(obj)
    return None


def preview_recovery(db: Session, *, task_type: str, task_id: int | str, action: str,
                     settings=None, now: datetime | None = None) -> dict:
    if action not in ACTION_LABELS:
        raise api_error(422, "TASK_ACTION_INVALID", f"不支持的处理动作: {action}")
    obj = _load_task(db, task_type, task_id)
    info = classify_task(db, task_type, obj, now=now, settings=settings)
    if info["category"] == "healthy":
        return {"task": info, "action": action, "action_label": ACTION_LABELS[action],
                "allowed": False, "blocking_reason": "任务当前状态正常，无需恢复",
                "planned_changes": {}}
    worker_block = _worker_recovery_block(db, task_type, obj)
    if worker_block is not None:
        return {
            "task": info,
            "action": action,
            "action_label": ACTION_LABELS[action],
            "allowed": False,
            "blocking_reason": worker_block["guidance"],
            "planned_changes": {},
            "worker_recovery_required": True,
            "worker_target": worker_block["worker_target"],
            "has_resource_lease": worker_block["has_resource_lease"],
            "resource_lease_keys": worker_block["resource_lease_keys"],
            "recommended_steps": worker_block["recommended_steps"],
        }
    if info["category"] == "manual_finalized" and action != "preserve":
        raise api_error(409, "MANUAL_FINAL_CONFLICT", "人工最终分受保护，拒绝覆盖或重试请求")
    if action not in info["allowed_actions"]:
        msg = f"当前分类 {info['category_label']} 不允许动作 {ACTION_LABELS[action]}"
        if task_type == "environment_build" and info.get("reason"):
            msg = f"{msg}：{info['reason']}"
        raise api_error(409, "TASK_ACTION_NOT_ALLOWED", msg)
    if isinstance(obj, CodeGrade) and action == "requeue":
        from app.services.ai_grading_source import validate_retry_source
        from app.services.grading_mutation import grade_target

        kind, target_id = grade_target(obj)
        model = {"submission": Submission, "exam_answer": ExamAnswer, "practice_submission": PracticeSubmission}[kind]
        validate_retry_source(db, obj, db.get(model, target_id), kind)
    return {
        "task": info,
        "action": action,
        "action_label": ACTION_LABELS[action],
        "allowed": True,
        "planned_changes": _planned_changes(task_type, action),
        "note": "预览不修改任何业务状态",
    }


def _planned_changes(task_type: str, action: str) -> dict:
    if action == "requeue":
        return {"status": "queued / pending→queued", "attempt_count": "保持不变",
                "claim": "清理过期认领并补发唤醒"}
    if action == "rebuild_receipt":
        return {"effect": "按现有结果重建回执或执行评分汇总，不重复运行、不计费"}
    if action == "to_review":
        return {"effect": "清除认领并转入人工复核，保留原结果供核对"}
    if action == "freeze":
        return {"effect": "停止自动重试与恢复扫描，转入人工核对"}
    return {"effect": "保留人工最终分与只读记录"}


def _audit_public(audit: OpsTaskRecoveryAudit) -> dict:
    return {
        "id": audit.id, "task_type": audit.task_type, "task_id": audit.task_id,
        "category": audit.category, "action": audit.action, "actor_id": audit.actor_id,
        "reason": audit.reason, "idempotency_key": audit.idempotency_key,
        "before_state": audit.before_state or {}, "after_state": audit.after_state or {},
        "result": audit.result, "error": audit.error,
        "created_at": _iso(audit.created_at),
    }


def _wake_redis(settings, fn) -> bool:
    try:
        import redis as _redis

        client = _redis.Redis.from_url(
            settings.redis_url, decode_responses=True,
            socket_connect_timeout=1, socket_timeout=2,
        )
        try:
            fn(client)
            return True
        finally:
            client.close()
    except Exception:
        return False


def execute_recovery(
    db: Session,
    *,
    task_type: str,
    task_id: int | str,
    action: str,
    actor: User,
    reason: str,
    idempotency_key: str,
    expected_state: str | None = None,
    settings=None,
    now: datetime | None = None,
) -> dict:
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    from app.services.maintenance_service import maintenance_active, current_maintenance_state

    if maintenance_active(settings, db=db):
        raise api_error(
            503, "MAINTENANCE_IN_PROGRESS",
            "系统维护中：暂停任务恢复与重试，等待维护完成",
            fields={"maintenance": current_maintenance_state(settings, db=db)},
            retryable=True,
        )
    reason = (reason or "").strip()
    if len(reason) < 2:
        raise api_error(422, "REASON_REQUIRED", "恢复操作必须填写原因")
    idempotency_key = (idempotency_key or "").strip()
    if not idempotency_key or len(idempotency_key) > 80:
        raise api_error(422, "IDEMPOTENCY_KEY_REQUIRED", "恢复操作必须提供 1-80 字符的幂等标识")
    if action not in ACTION_LABELS:
        raise api_error(422, "TASK_ACTION_INVALID", f"不支持的处理动作: {action}")
    normalized_id = _normalize_task_id(task_type, task_id)
    task_id_str = str(normalized_id)

    existing = db.scalar(
        select(OpsTaskRecoveryAudit).where(
            OpsTaskRecoveryAudit.task_type == task_type,
            OpsTaskRecoveryAudit.task_id == task_id_str,
            OpsTaskRecoveryAudit.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return {"idempotent_replay": True, "audit": _audit_public(existing)}

    current_time = as_utc(now) or utc_now()
    if task_type == "lab_run" and action in ("freeze", "to_review"):
        # 与 lab_queue.request_cancel / finish_run 保持同一父→子加锁顺序，
        # 先锁评测记录再锁 LabRun，避免 InnoDB 上与正式提交/批量重评倒锁。
        pre_run = db.get(LabRun, normalized_id)
        if pre_run is not None and pre_run.submission_id:
            from app.services.lab_grading import lock_evaluation_records

            lock_evaluation_records(db, pre_run)
    # Use the same parent -> answer -> grade lock order as a teacher override.
    ai_target = exam_parent = None
    if task_type in ("ai_grade_formal", "ai_grade_practice") and action != "preserve":
        from app.services.grading_mutation import grade_target, lock_grade_for_write

        reference = _load_task(db, task_type, normalized_id)
        expected_target = grade_target(reference)
        ai_target = lock_grade_for_write(db, actor, reference)
    elif task_type == "judge_exam":
        from app.services.grading_mutation import lock_exam_parent

        exam_parent = lock_exam_parent(db, _load_task(db, task_type, normalized_id))
    obj = _load_task(db, task_type, normalized_id, for_update=True)
    if ai_target is not None and grade_target(obj) != expected_target:
        raise api_error(409, "TASK_STATE_CHANGED", "评分目标已变化，请刷新后重新预览")
    if exam_parent is not None and exam_parent.id != obj.submission_id:
        raise api_error(409, "TASK_STATE_CHANGED", "答卷归属已变化，请刷新后重新预览")
    env_build_ctx = (
        _load_env_build_context(db, obj, lock=True)
        if task_type == "environment_build"
        else None
    )
    info = classify_task(
        db, task_type, obj, now=current_time, settings=settings,
        env_build_ctx=env_build_ctx,
    )
    if expected_state and expected_state != info["state_version"]:
        raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化，请刷新后重新预览")
    if info["category"] == "manual_finalized" and action != "preserve":
        raise api_error(409, "MANUAL_FINAL_CONFLICT", "人工最终分受保护，拒绝覆盖或重试请求")
    if info["category"] == "healthy" and action != "preserve":
        raise api_error(409, "TASK_NOT_RECOVERABLE", "任务状态正常，无需恢复")
    worker_block = _worker_recovery_block(db, task_type, obj, current=True)
    if worker_block is not None:
        raise api_error(
            409,
            worker_block["code"],
            worker_block["guidance"],
            fields={
                "worker_recovery_required": True,
                "worker_target": worker_block["worker_target"],
                "has_resource_lease": worker_block["has_resource_lease"],
                "resource_lease_keys": worker_block["resource_lease_keys"],
                "recommended_steps": worker_block["recommended_steps"],
            },
        )
    if action not in info["allowed_actions"]:
        msg = f"当前分类 {info['category_label']} 不允许动作 {ACTION_LABELS[action]}"
        if task_type == "environment_build" and info.get("reason"):
            msg = f"{msg}：{info['reason']}"
        raise api_error(409, "TASK_ACTION_NOT_ALLOWED", msg)

    finalize_submission_id = None
    if ai_target is not None and action == "requeue":
        from app.services.ai_grading_source import validate_retry_source
        validate_retry_source(db, obj, ai_target, expected_target[0])
    if (isinstance(ai_target, ExamAnswer) and obj.mode == "active"
            and action in ("requeue", "freeze", "to_review")):
        from app.services.exam_grading import reopen_for_ai_regrade
        reopen_for_ai_regrade(db, ai_target)
        if action != "requeue":
            finalize_submission_id = ai_target.submission_id
    before = _snapshot(task_type, obj)
    wake_action = None
    extra_detail: dict = {}
    outcome = "succeeded"

    if action == "preserve":
        after = before
        extra_detail["preserved"] = True
    elif action == "requeue":
        wake_action, after = _perform_requeue(db, task_type, obj, current_time, settings, extra_detail)
    elif action == "rebuild_receipt":
        after = _perform_rebuild_receipt(db, task_type, obj, current_time, extra_detail)
    elif action == "to_review":
        after = _perform_to_review(db, task_type, obj, current_time, reason, extra_detail)
    elif action == "freeze":
        after = _perform_freeze(db, task_type, obj, current_time, reason, extra_detail)
    else:  # pragma: no cover - guarded above
        raise api_error(422, "TASK_ACTION_INVALID", "不支持的处理动作")

    if ai_target is not None and action in ("freeze", "to_review"):
        from app.services.appeal_service import fail_regrading_appeals
        fail_regrading_appeals(db, obj.id, obj.review_reason or "转人工复核")
    regrade_batch_id = extra_detail.pop("_refresh_regrade_batch_id", None)
    audit = OpsTaskRecoveryAudit(
        task_type=task_type, task_id=task_id_str, category=info["category"],
        action=action, actor_id=actor.id if actor else None, reason=reason[:500],
        idempotency_key=idempotency_key, before_state=before, after_state=after,
        result=outcome, error=None,
    )
    db.add(audit)
    db.add(AuditEvent(
        actor_id=actor.id if actor else None, action="ops.task_recovery.execute",
        target_type="ops_task", target_id=f"{task_type}:{task_id_str}",
        reason=reason[:500],
        changes={"category": info["category"], "action": action,
                 "idempotency_key": idempotency_key,
                 "before": before, "after": after, **extra_detail},
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(OpsTaskRecoveryAudit).where(
                OpsTaskRecoveryAudit.task_type == task_type,
                OpsTaskRecoveryAudit.task_id == task_id_str,
                OpsTaskRecoveryAudit.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return {"idempotent_replay": True, "audit": _audit_public(existing)}
        raise
    if finalize_submission_id is not None:
        # Finalization owns its transaction, just as in the grading worker.
        from app.services.exam_grading import finalize_if_ready
        finalize_if_ready(finalize_submission_id, db)
    db.refresh(audit)

    if regrade_batch_id is not None:
        from app.services.lab_grading import refresh_regrade_batch

        refresh_regrade_batch(db, regrade_batch_id)
        db.commit()
        extra_detail["regrade_batch_refreshed"] = regrade_batch_id

    wake_result = None
    if wake_action is not None:
        wake_result = _wake_redis(settings, wake_action)
        audit.after_state = {**(audit.after_state or {}), "wakeup_sent": wake_result}
        db.commit()
    return {
        "idempotent_replay": False,
        "audit": _audit_public(audit),
        "before": before,
        "after": audit.after_state or after,
        "wakeup_sent": wake_result,
        "detail": extra_detail,
    }


def _settle_queued_lab_run_terminal(
    db: Session,
    obj: LabRun,
    now: datetime,
    *,
    error_code: str,
    label: str,
    extra: dict,
) -> dict:
    """Safely terminate a queued LabRun (no container/lease), clearing mutex & settling ancillary state."""
    leases = _lab_run_resource_leases(db, obj.id, current=True)
    worker_block = _lab_worker_recovery_details(obj, leases)
    if worker_block is not None:
        raise api_error(409, worker_block["code"], worker_block["guidance"], fields={
            "worker_recovery_required": True,
            "worker_target": worker_block["worker_target"],
            "has_resource_lease": worker_block["has_resource_lease"],
            "resource_lease_keys": worker_block["resource_lease_keys"],
            "recommended_steps": worker_block["recommended_steps"],
        })
    had_active_student = obj.active_student_id is not None
    result = db.execute(
        update(LabRun).execution_options(synchronize_session=False)
        .where(LabRun.id == obj.id, LabRun.status == "queued")
        .values(
            status="needs_review",
            active_student_id=None,
            error_code=error_code,
            error_message=label,
            lease_token=None,
            lease_until=None,
            finished_at=now,
        )
    )
    if result.rowcount != 1:
        raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
    from app.services.appeal_service import fail_lab_regrade_appeals
    from app.services.lab_queue import refund_ungraded_attempt

    settled_appeals = fail_lab_regrade_appeals(db, obj.id, label)
    if obj.submission_id:
        refund_ungraded_attempt(db, obj)
    batch_id = (obj.snapshot or {}).get("batch_id")
    if batch_id:
        extra["_refresh_regrade_batch_id"] = batch_id
    extra["active_student_cleared"] = had_active_student
    if settled_appeals:
        extra["settled_appeal_ids"] = settled_appeals
    db.refresh(obj)
    return _snapshot("lab_run", obj)


def _clear_account_batch_credentials(db: Session, batch_id: str) -> None:
    """Match account_batch_service.finish() hygiene when terminating an account batch."""
    db.execute(
        update(AdminBatchItem).execution_options(synchronize_session=False)
        .where(AdminBatchItem.batch_id == batch_id)
        .values(prepared_hash=None)
    )
    db.execute(
        update(CredentialDelivery).execution_options(synchronize_session=False)
        .where(CredentialDelivery.batch_id == batch_id, CredentialDelivery.state == "prepared")
        .values(ciphertext=None, state="cleared")
    )


def _sync_env_build_failed(db: Session, obj: EnvironmentBuildJob) -> None:
    """Keep EnvironmentVersion & V2 EnvironmentDraft consistent when a build job is frozen/reviewed."""
    version = db.get(EnvironmentVersion, obj.environment_version_id)
    if version is None:
        return
    other_active = db.scalar(
        select(EnvironmentBuildJob.id)
        .where(
            EnvironmentBuildJob.environment_version_id == version.id,
            EnvironmentBuildJob.id != obj.id,
            EnvironmentBuildJob.status.in_(("queued", "building")),
        )
        .limit(1)
    )
    if version.status not in ("available", "inactive") and other_active is None:
        version.status = "failed"
    draft = db.get(EnvironmentDraft, version.profile_id)
    if draft is not None and (
        draft.active_build_job_id == obj.id
        or (
            draft.active_build_job_id is None
            and draft.candidate_version_id == version.id
            and draft.state == "building"
        )
    ):
        draft.active_build_job_id = None
        draft.state = "failed"


def _perform_requeue(db: Session, task_type: str, obj, now: datetime, settings, extra: dict):
    """Reset stale running ownership or re-send a wakeup; attempts unchanged."""
    if task_type == "judge_assignment":
        queue_name = settings.judge_queue_name

        def wake(client):
            client.rpush(queue_name, json.dumps({"type": "assignment", "id": obj.id,
                                                  "attempt": int(obj.attempt_count or 0)}))
        if obj.grading_status == "running":
            result = db.execute(
                update(Submission).execution_options(synchronize_session=False)
                .where(Submission.id == obj.id, Submission.grading_status == "running",
                       Submission.claim_token.is_not_distinct_from(obj.claim_token))
                .values(grading_status="queued", status="queued", claim_token=None, queued_at=now,
                        started_at=None, heartbeat_at=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.grading_status == "pending":
            result = db.execute(
                update(Submission).execution_options(synchronize_session=False)
                .where(Submission.id == obj.id, Submission.grading_status == "pending")
                .values(grading_status="queued", status="queued", queued_at=now, last_error=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.grading_status == "system_error":
            result = db.execute(
                update(Submission).execution_options(synchronize_session=False)
                .where(Submission.id == obj.id, Submission.grading_status == "system_error")
                .values(grading_status="queued", status="queued", queued_at=now,
                        claim_token=None, heartbeat_at=None, last_error=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.grading_status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)
        extra["queue"] = queue_name
        return wake, _snapshot(task_type, obj)

    if task_type == "judge_exam":
        from app.worker.judge_worker import EXAM_JUDGE_QUEUE
        queue_name = EXAM_JUDGE_QUEUE

        def wake(client):
            client.rpush(queue_name, json.dumps({"type": "exam", "id": obj.id,
                                                  "attempt": int(obj.attempt_count or 0)}))
        if obj.grading_status == "running":
            result = db.execute(
                update(ExamAnswer).execution_options(synchronize_session=False)
                .where(ExamAnswer.id == obj.id, ExamAnswer.grading_status == "running",
                       ExamAnswer.claim_token.is_not_distinct_from(obj.claim_token))
                .values(grading_status="queued", claim_token=None, queued_at=now,
                        started_at=None, heartbeat_at=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.grading_status == "pending":
            result = db.execute(
                update(ExamAnswer).execution_options(synchronize_session=False)
                .where(ExamAnswer.id == obj.id, ExamAnswer.grading_status == "pending")
                .values(grading_status="queued", queued_at=now, last_error=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.grading_status == "system_error":
            result = db.execute(
                update(ExamAnswer).execution_options(synchronize_session=False)
                .where(ExamAnswer.id == obj.id, ExamAnswer.grading_status == "system_error")
                .values(grading_status="queued", queued_at=now, claim_token=None,
                        last_error=None, system_error=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.grading_status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)
        extra["queue"] = queue_name
        return wake, _snapshot(task_type, obj)

    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        from app.services.ai_grading_queue import queue_name_for_code_grade
        queue_name = queue_name_for_code_grade(obj)

        def wake(client):
            client.rpush(queue_name, json.dumps({"type": "ai_grade", "id": obj.id,
                                                  "attempt": int(obj.attempt_count or 0)}))
        if obj.status == "running":
            result = db.execute(
                update(CodeGrade).execution_options(synchronize_session=False)
                .where(CodeGrade.id == obj.id, CodeGrade.status == "running",
                       CodeGrade.claim_token.is_not_distinct_from(obj.claim_token))
                .values(status="queued", claim_token=None, queued_at=now, started_at=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.status == "pending":
            result = db.execute(
                update(CodeGrade).execution_options(synchronize_session=False)
                .where(CodeGrade.id == obj.id, CodeGrade.status == "pending")
                .values(status="queued", queued_at=now)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.status == "failed":
            result = db.execute(
                update(CodeGrade).execution_options(synchronize_session=False)
                .where(CodeGrade.id == obj.id, CodeGrade.status == "failed")
                .values(status="queued", queued_at=now, claim_token=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)
        extra["queue"] = queue_name
        return wake, _snapshot(task_type, obj)

    if task_type == "lab_run":
        worker_block = _worker_recovery_block(db, task_type, obj)
        if worker_block is not None:
            raise api_error(409, worker_block["code"], worker_block["guidance"])
        if obj.status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)

        def wake(client):
            client.publish("lab-runs", json.dumps({"id": obj.id, "event": "requeued"}))
        extra["queue"] = "lab-runs"
        return wake, _snapshot(task_type, obj)

    if task_type == "kernel_exec":
        worker_block = _worker_recovery_block(db, task_type, obj)
        if worker_block is not None:
            raise api_error(409, worker_block["code"], worker_block["guidance"])
        if obj.status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)

        def wake(client):
            client.publish("kernel-executions", json.dumps({"id": obj.id, "event": "requeued"}))
        extra["queue"] = "kernel-executions"
        return wake, _snapshot(task_type, obj)

    if task_type == "account_batch":
        if obj.status in ("preparing", "applying"):
            result = db.execute(
                update(AdminBatch).execution_options(synchronize_session=False)
                .where(AdminBatch.id == obj.id, AdminBatch.status == obj.status,
                       AdminBatch.lease_token.is_not_distinct_from(obj.lease_token))
                .values(status="queued", lease_token=None, lease_until=None,
                        error_code=None, finished_at=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.status == "failed":
            result = db.execute(
                update(AdminBatch).execution_options(synchronize_session=False)
                .where(AdminBatch.id == obj.id, AdminBatch.status == "failed")
                .values(status="queued", lease_token=None, lease_until=None,
                        error_code=None, finished_at=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        elif obj.status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)

        def wake(client):
            client.publish("account-batches", json.dumps({"batch_id": obj.id, "event": "requeued"}))
        extra["queue"] = "account-batches"
        return wake, _snapshot(task_type, obj)

    if task_type == "environment_build":
        if obj.build_mode == "v2" and obj.status in ("failed", "timed_out"):
            raise api_error(
                409,
                "TASK_ACTION_NOT_ALLOWED",
                "V2 镜像构建已进入失败/超时终态，请通过环境编辑器重试构建（创建新尝试并同步草稿状态）",
            )
        if obj.status in ("building", "failed", "timed_out"):
            conditions = [
                EnvironmentBuildJob.id == obj.id,
                EnvironmentBuildJob.status == obj.status,
            ]
            if obj.status == "building":
                conditions.append(
                    EnvironmentBuildJob.lease_token.is_not_distinct_from(obj.lease_token)
                )
            values = {
                "status": "queued",
                "lease_token": None,
                "lease_until": None,
                "worker_id": None,
                "error_code": None,
                "error_message": None,
                "error_detail": None,
                "started_at": None,
                "heartbeat_at": None,
                "finished_at": None,
            }
            if obj.build_mode == "v2":
                values["phase"] = "queued"
            result = db.execute(
                update(EnvironmentBuildJob).execution_options(synchronize_session=False)
                .where(*conditions)
                .values(**values)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
            if obj.status == "building":
                db.execute(
                    update(EnvironmentBuildJob).execution_options(synchronize_session=False)
                    .where(EnvironmentBuildJob.id == obj.id)
                    .values(attempt_number=EnvironmentBuildJob.attempt_number + 1)
                )
            version = db.get(EnvironmentVersion, obj.environment_version_id)
            if version is not None and version.status not in ("available", "inactive"):
                version.status = "queued"
        elif obj.status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)
        queue_name = settings.env_build_queue_name
        version_id = obj.environment_version_id

        def wake(client):
            client.rpush(queue_name, json.dumps({"version_id": version_id}))
        extra["queue"] = queue_name
        return wake, _snapshot(task_type, obj)

    raise api_error(422, "TASK_TYPE_INVALID", "不支持的任务类型")


def _perform_rebuild_receipt(db: Session, task_type: str, obj, now: datetime, extra: dict):
    """Rebuild derived receipt/finalization without re-running the task."""
    if task_type == "judge_assignment":
        result = db.execute(
            update(Submission).execution_options(synchronize_session=False)
            .where(
                Submission.id == obj.id,
                Submission.grading_status == "completed",
                Submission.score.is_not(None),
                (Submission.status.is_(None))
                | (Submission.status.notin_(tuple(_SUBMISSION_TERMINAL_DISPLAY_STATUSES))),
            )
            .values(status="graded")
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_NOT_RECOVERABLE", "提交结果不完整或已同步，无需重建回执")
        extra["receipt_rebuilt"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "judge_exam":
        from app.services.exam_grading import finalize_if_ready

        parent_id = obj.submission_id
        result = finalize_if_ready(parent_id, db)
        extra["finalize_outcome"] = result.outcome.value
        db.refresh(obj)
        after = _snapshot(task_type, obj)
        after["parent_finalize_outcome"] = result.outcome.value
        return after
    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        target = db.get(Submission, obj.submission_id) if obj.submission_id else None
        if target is None or obj.final_score_100 is None or obj.mode != "active":
            raise api_error(409, "TASK_NOT_RECOVERABLE", "AI 结果无对应正式成绩，无法重建回执")
        result = db.execute(
            update(Submission).execution_options(synchronize_session=False)
            .where(Submission.id == target.id, Submission.score.is_(None))
            .values(score=obj.final_score_100, status="graded",
                    result_revision=Submission.result_revision + 1)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "目标成绩已变化，未覆盖")
        extra["receipt_rebuilt"] = True
        db.expire_all()
        db.refresh(obj)
        after = _snapshot(task_type, obj)
        after["target_score"] = obj.final_score_100
        return after
    raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "该任务类型不支持重建回执")


def _perform_to_review(db: Session, task_type: str, obj, now: datetime, reason: str, extra: dict):
    label = f"人工转复核：{reason}"[:300]
    if task_type == "judge_assignment":
        result = db.execute(
            update(Submission).execution_options(synchronize_session=False)
            .where(Submission.id == obj.id,
                   Submission.grading_status.in_(("running", "pending", "queued", "system_error")))
            .values(grading_status="completed", status="review_required", claim_token=None,
                    finished_at=now, last_error=label,
                    result_revision=Submission.result_revision + 1)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "judge_exam":
        from app.services.exam_grading import finalize_if_ready

        result = db.execute(
            update(ExamAnswer).execution_options(synchronize_session=False)
            .where(ExamAnswer.id == obj.id,
                   ExamAnswer.grading_status.in_(("running", "pending", "queued", "system_error")))
            .values(grading_status="system_error", system_error=label, claim_token=None,
                    finished_at=now, result_revision=ExamAnswer.result_revision + 1)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        finalize = finalize_if_ready(obj.submission_id, db)
        extra["finalize_outcome"] = finalize.outcome.value
        after = _snapshot(task_type, obj)
        after["parent_finalize_outcome"] = finalize.outcome.value
        return after
    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        conditions = [
            CodeGrade.id == obj.id,
            CodeGrade.status.in_(("running", "pending", "queued", "failed")),
        ]
        if obj.status == "running":
            conditions.append(CodeGrade.claim_token.is_not_distinct_from(obj.claim_token))
        result = db.execute(
            update(CodeGrade).execution_options(synchronize_session=False)
            .where(*conditions)
            .values(status="review_required", needs_teacher_review=True, review_reason=label,
                    claim_token=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "lab_run":
        return _settle_queued_lab_run_terminal(
            db, obj, now, error_code="MANUAL_REVIEW", label=label, extra=extra,
        )
    if task_type == "kernel_exec":
        worker_block = _worker_recovery_block(db, task_type, obj)
        if worker_block is not None:
            raise api_error(409, worker_block["code"], worker_block["guidance"])
        result = db.execute(
            update(KernelExecution).execution_options(synchronize_session=False)
            .where(KernelExecution.id == obj.id, KernelExecution.status == "queued")
            .values(status="failed", error_code="MANUAL_REVIEW", error_message=label,
                    lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "account_batch":
        conditions = [
            AdminBatch.id == obj.id,
            AdminBatch.status.in_(("queued", "preparing", "applying", "failed")),
        ]
        if obj.status in ("preparing", "applying"):
            conditions.append(AdminBatch.lease_token.is_not_distinct_from(obj.lease_token))
        result = db.execute(
            update(AdminBatch).execution_options(synchronize_session=False)
            .where(*conditions)
            .values(status="failed", error_code="MANUAL_REVIEW", reason=label,
                    password_ciphertext=None, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        _clear_account_batch_credentials(db, obj.id)
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "environment_build":
        conditions = [
            EnvironmentBuildJob.id == obj.id,
            EnvironmentBuildJob.status.in_(("queued", "building", "failed", "timed_out")),
        ]
        if obj.status == "building":
            conditions.append(
                EnvironmentBuildJob.lease_token.is_not_distinct_from(obj.lease_token)
            )
        result = db.execute(
            update(EnvironmentBuildJob).execution_options(synchronize_session=False)
            .where(*conditions)
            .values(status="failed", phase="done", error_code="MANUAL_REVIEW",
                    error_message=label, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        _sync_env_build_failed(db, obj)
        db.refresh(obj)
        return _snapshot(task_type, obj)
    raise api_error(422, "TASK_TYPE_INVALID", "不支持的任务类型")


def _perform_freeze(db: Session, task_type: str, obj, now: datetime, reason: str, extra: dict):
    label = f"已冻结自动重试：{reason}"[:300]
    if task_type == "judge_assignment":
        result = db.execute(
            update(Submission).execution_options(synchronize_session=False)
            .where(Submission.id == obj.id,
                   Submission.grading_status.in_(("running", "pending", "queued", "system_error")))
            .values(grading_status="completed", status="review_required", claim_token=None,
                    finished_at=now, last_error=label,
                    result_revision=Submission.result_revision + 1)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "judge_exam":
        from app.services.exam_grading import finalize_if_ready

        result = db.execute(
            update(ExamAnswer).execution_options(synchronize_session=False)
            .where(ExamAnswer.id == obj.id,
                   ExamAnswer.grading_status.in_(("running", "pending", "queued", "system_error")))
            .values(grading_status="system_error", system_error=label, claim_token=None,
                    finished_at=now, result_revision=ExamAnswer.result_revision + 1)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        finalize = finalize_if_ready(obj.submission_id, db)
        extra["finalize_outcome"] = finalize.outcome.value
        extra["frozen"] = True
        db.refresh(obj)
        after = _snapshot(task_type, obj)
        after["parent_finalize_outcome"] = finalize.outcome.value
        return after
    if task_type in ("ai_grade_formal", "ai_grade_practice"):
        conditions = [
            CodeGrade.id == obj.id,
            CodeGrade.status.in_(("running", "pending", "queued", "failed")),
        ]
        if obj.status == "running":
            conditions.append(CodeGrade.claim_token.is_not_distinct_from(obj.claim_token))
        result = db.execute(
            update(CodeGrade).execution_options(synchronize_session=False)
            .where(*conditions)
            .values(status="review_required", needs_teacher_review=True, review_reason=label,
                    claim_token=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "lab_run":
        extra["frozen"] = True
        return _settle_queued_lab_run_terminal(
            db, obj, now, error_code="FROZEN_MANUAL_REVIEW", label=label, extra=extra,
        )
    if task_type == "kernel_exec":
        worker_block = _worker_recovery_block(db, task_type, obj)
        if worker_block is not None:
            raise api_error(409, worker_block["code"], worker_block["guidance"])
        result = db.execute(
            update(KernelExecution).execution_options(synchronize_session=False)
            .where(KernelExecution.id == obj.id, KernelExecution.status == "queued")
            .values(status="failed", error_code="FROZEN_MANUAL_REVIEW",
                    error_message=label, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "account_batch":
        conditions = [
            AdminBatch.id == obj.id,
            AdminBatch.status.in_(("queued", "preparing", "applying", "failed")),
        ]
        if obj.status in ("preparing", "applying"):
            conditions.append(AdminBatch.lease_token.is_not_distinct_from(obj.lease_token))
        result = db.execute(
            update(AdminBatch).execution_options(synchronize_session=False)
            .where(*conditions)
            .values(status="failed", error_code="MANUAL_FREEZE", reason=label,
                    password_ciphertext=None, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        _clear_account_batch_credentials(db, obj.id)
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "environment_build":
        conditions = [
            EnvironmentBuildJob.id == obj.id,
            EnvironmentBuildJob.status.in_(("queued", "building", "failed", "timed_out")),
        ]
        if obj.status == "building":
            conditions.append(
                EnvironmentBuildJob.lease_token.is_not_distinct_from(obj.lease_token)
            )
        result = db.execute(
            update(EnvironmentBuildJob).execution_options(synchronize_session=False)
            .where(*conditions)
            .values(status="failed", phase="done", error_code="MANUAL_FREEZE",
                    error_message=label, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        _sync_env_build_failed(db, obj)
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    raise api_error(422, "TASK_TYPE_INVALID", "不支持的任务类型")


def list_audits(db: Session, *, task_type: str | None = None, task_id: int | str | None = None,
                limit: int = 100) -> list[dict]:
    query = select(OpsTaskRecoveryAudit).order_by(OpsTaskRecoveryAudit.id.desc()).limit(limit)
    if task_type:
        query = query.where(OpsTaskRecoveryAudit.task_type == task_type)
    if task_id is not None:
        raw_id = str(task_id).strip()
        if raw_id:
            query = query.where(OpsTaskRecoveryAudit.task_id == raw_id)
    return [_audit_public(row) for row in db.scalars(query).all()]


__all__ = [
    "TASK_TYPES", "CATEGORY_LABELS", "ACTION_LABELS", "ALLOWED_ACTIONS",
    "classify_task", "list_recovery_tasks", "preview_recovery", "execute_recovery",
    "list_audits",
]
