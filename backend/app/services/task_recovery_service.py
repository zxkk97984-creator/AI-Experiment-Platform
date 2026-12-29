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
    AdminBatch, AuditEvent, CodeGrade, EnvironmentBuildJob, ExamAnswer, ExamSubmission,
    KernelExecution, LabRun, OpsTaskExecution, OpsTaskRecoveryAudit, PracticeSubmission,
    Submission, User,
)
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


def _code_grade_type(grade: CodeGrade) -> str:
    return "ai_grade_practice" if grade.practice_submission_id else "ai_grade_formal"


def _submission_manual_final(sub: Submission) -> bool:
    details = sub.result_details or {}
    manual = details.get("manual_review")
    return isinstance(manual, dict) and manual.get("score") is not None and sub.score is not None


def _exam_answer_manual_final(answer: ExamAnswer) -> bool:
    return answer.manual_score_at is not None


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
                  settings=None) -> dict:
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
        elif obj.grading_status == "completed" and obj.score is not None and obj.status != "graded":
            category, reason = "result_written_receipt_missing", "判题结果已写入但展示状态/回执未同步"
        elif obj.grading_status == "system_error":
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
        if obj.status in ("running", "recovering"):
            lease_until = as_utc(obj.lease_until)
            if lease_until is not None and lease_until <= current:
                category, reason = "interrupted", "实验运行租约已过期，执行中断"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "实验任务排队超过 60 秒未被认领"
    elif task_type == "kernel_exec":
        last_activity = obj.finished_at or obj.started_at or obj.created_at
        if obj.status == "running":
            lease_until = as_utc(obj.lease_until)
            if lease_until is not None and lease_until <= current:
                category, reason = "interrupted", "内核执行租约已过期，执行中断"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "内核执行排队超过 60 秒未被认领"
    elif task_type == "account_batch":
        last_activity = obj.finished_at or obj.updated_at or obj.created_at
        lease_until = as_utc(obj.lease_until)
        if obj.status in ("preparing", "applying") and lease_until is not None and lease_until <= current:
            category, reason = "interrupted", "账号批处理租约已过期"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "账号批处理排队超过 60 秒未被认领"
        elif obj.status == "failed":
            category, reason = "interrupted", "账号批处理失败，可人工核对后重试"
    elif task_type == "environment_build":
        last_activity = obj.finished_at or obj.heartbeat_at or obj.started_at or obj.created_at
        lease_until = as_utc(obj.lease_until)
        if obj.status == "building" and lease_until is not None and lease_until <= current:
            category, reason = "interrupted", "镜像构建租约已过期"
        elif obj.status == "queued" and (_age_seconds(obj.created_at, current) or 0) > 60:
            category, reason = "unclaimed", "镜像构建排队超过 60 秒未被认领"
        elif obj.status == "failed":
            category, reason = "interrupted", "镜像构建失败，可重试或复核构建日志"

    allowed = list(ALLOWED_ACTIONS.get(category, []))
    if category == "interrupted" and task_type == "judge_assignment" and int(obj.attempt_count or 0) >= 3:
        allowed = [a for a in allowed if a != "requeue"]
    if category == "interrupted" and task_type == "judge_exam" and int(obj.attempt_count or 0) >= 3:
        allowed = [a for a in allowed if a != "requeue"]
    return {
        "task_type": task_type,
        "task_id": int(obj.id),
        "category": category,
        "category_label": CATEGORY_LABELS.get(category, category),
        "reason": reason,
        "allowed_actions": allowed,
        "manual_final": manual_final,
        "state_version": _state_version(task_type, obj),
        "last_activity_at": _iso(last_activity),
        "last_activity_age_seconds": _age_seconds(last_activity, current),
        "state": _snapshot(task_type, obj),
    }


def _load_task(db: Session, task_type: str, task_id: int, *, for_update: bool = False):
    model = _model_for(task_type)
    query = select(model).where(model.id == task_id)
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
        rows = db.scalars(query.order_by(model.id.desc()).limit(500)).all()
        for obj in rows:
            info = classify_task(db, kind, obj, now=now, settings=settings)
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


def preview_recovery(db: Session, *, task_type: str, task_id: int, action: str,
                     settings=None, now: datetime | None = None) -> dict:
    if action not in ACTION_LABELS:
        raise api_error(422, "TASK_ACTION_INVALID", f"不支持的处理动作: {action}")
    obj = _load_task(db, task_type, task_id)
    info = classify_task(db, task_type, obj, now=now, settings=settings)
    if info["category"] == "healthy":
        return {"task": info, "action": action, "action_label": ACTION_LABELS[action],
                "allowed": False, "blocking_reason": "任务当前状态正常，无需恢复",
                "planned_changes": {}}
    if info["category"] == "manual_finalized" and action != "preserve":
        raise api_error(409, "MANUAL_FINAL_CONFLICT", "人工最终分受保护，拒绝覆盖或重试请求")
    if action not in info["allowed_actions"]:
        raise api_error(409, "TASK_ACTION_NOT_ALLOWED",
                        f"当前分类 {info['category_label']} 不允许动作 {ACTION_LABELS[action]}")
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
    task_id: int,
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

    existing = db.scalar(
        select(OpsTaskRecoveryAudit).where(
            OpsTaskRecoveryAudit.task_type == task_type,
            OpsTaskRecoveryAudit.task_id == str(task_id),
            OpsTaskRecoveryAudit.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return {"idempotent_replay": True, "audit": _audit_public(existing)}

    current_time = as_utc(now) or utc_now()
    obj = _load_task(db, task_type, task_id, for_update=True)
    info = classify_task(db, task_type, obj, now=current_time, settings=settings)
    if expected_state and expected_state != info["state_version"]:
        raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化，请刷新后重新预览")
    if info["category"] == "manual_finalized" and action != "preserve":
        raise api_error(409, "MANUAL_FINAL_CONFLICT", "人工最终分受保护，拒绝覆盖或重试请求")
    if info["category"] == "healthy" and action != "preserve":
        raise api_error(409, "TASK_NOT_RECOVERABLE", "任务状态正常，无需恢复")
    if action not in info["allowed_actions"]:
        raise api_error(409, "TASK_ACTION_NOT_ALLOWED",
                        f"当前分类 {info['category_label']} 不允许动作 {ACTION_LABELS[action]}")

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

    audit = OpsTaskRecoveryAudit(
        task_type=task_type, task_id=str(task_id), category=info["category"],
        action=action, actor_id=actor.id if actor else None, reason=reason[:500],
        idempotency_key=idempotency_key, before_state=before, after_state=after,
        result=outcome, error=None,
    )
    db.add(audit)
    db.add(AuditEvent(
        actor_id=actor.id if actor else None, action="ops.task_recovery.execute",
        target_type="ops_task", target_id=f"{task_type}:{task_id}",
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
                OpsTaskRecoveryAudit.task_id == str(task_id),
                OpsTaskRecoveryAudit.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return {"idempotent_replay": True, "audit": _audit_public(existing)}
        raise
    db.refresh(audit)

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
                .values(grading_status="queued", claim_token=None, queued_at=now,
                        started_at=None, heartbeat_at=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.grading_status == "pending":
            result = db.execute(
                update(Submission).execution_options(synchronize_session=False)
                .where(Submission.id == obj.id, Submission.grading_status == "pending")
                .values(grading_status="queued", queued_at=now, last_error=None)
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
                .values(grading_status="queued", queued_at=now, claim_token=None, last_error=None)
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
        if obj.status in ("running", "recovering"):
            result = db.execute(
                update(LabRun).execution_options(synchronize_session=False)
                .where(LabRun.id == obj.id, LabRun.status.in_(("running", "recovering")),
                       LabRun.lease_token.is_not_distinct_from(obj.lease_token))
                .values(status="queued", lease_token=None, lease_until=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.status not in ("queued",):
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)

        def wake(client):
            client.publish("lab-runs", json.dumps({"id": obj.id, "event": "requeued"}))
        extra["queue"] = "lab-runs"
        return wake, _snapshot(task_type, obj)

    if task_type == "kernel_exec":
        if obj.status == "running":
            result = db.execute(
                update(KernelExecution).execution_options(synchronize_session=False)
                .where(KernelExecution.id == obj.id, KernelExecution.status == "running",
                       KernelExecution.lease_token.is_not_distinct_from(obj.lease_token))
                .values(status="queued", lease_token=None, lease_until=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务所有权已变化，未执行重置")
        elif obj.status != "queued":
            raise api_error(409, "TASK_ACTION_NOT_ALLOWED", "当前状态无法重新入队")
        db.refresh(obj)

        def wake(client):
            client.publish("kernel-executions", json.dumps({"id": obj.id, "event": "requeued"}))
        extra["queue"] = "kernel-executions"
        return wake, _snapshot(task_type, obj)

    if task_type == "account_batch":
        if obj.status in ("preparing", "applying", "failed"):
            result = db.execute(
                update(AdminBatch).execution_options(synchronize_session=False)
                .where(AdminBatch.id == obj.id, AdminBatch.status == obj.status)
                .values(status="queued", lease_token=None, lease_until=None)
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
        if obj.status in ("building", "failed"):
            result = db.execute(
                update(EnvironmentBuildJob).execution_options(synchronize_session=False)
                .where(EnvironmentBuildJob.id == obj.id, EnvironmentBuildJob.status == obj.status)
                .values(status="queued", lease_token=None, lease_until=None, worker_id=None)
            )
            if result.rowcount != 1:
                raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
            if obj.status == "building":
                db.execute(
                    update(EnvironmentBuildJob).execution_options(synchronize_session=False)
                    .where(EnvironmentBuildJob.id == obj.id)
                    .values(attempt_number=EnvironmentBuildJob.attempt_number + 1)
                )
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
            .where(Submission.id == obj.id, Submission.grading_status == "completed",
                   Submission.score.is_not(None))
            .values(status="graded")
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_NOT_RECOVERABLE", "提交结果不完整，无法仅重建回执")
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
        result = db.execute(
            update(CodeGrade).execution_options(synchronize_session=False)
            .where(CodeGrade.id == obj.id,
                   CodeGrade.status.in_(("running", "pending", "queued", "failed")))
            .values(status="review_required", needs_teacher_review=True, review_reason=label,
                    claim_token=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "lab_run":
        result = db.execute(
            update(LabRun).execution_options(synchronize_session=False)
            .where(LabRun.id == obj.id, LabRun.status.in_(("running", "recovering", "queued")))
            .values(status="needs_review", error_code="MANUAL_REVIEW",
                    error_message=label, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "kernel_exec":
        result = db.execute(
            update(KernelExecution).execution_options(synchronize_session=False)
            .where(KernelExecution.id == obj.id, KernelExecution.status.in_(("running", "queued")))
            .values(status="failed", error_code="MANUAL_REVIEW", error_message=label,
                    lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "account_batch":
        result = db.execute(
            update(AdminBatch).execution_options(synchronize_session=False)
            .where(AdminBatch.id == obj.id)
            .values(status="failed", error_code="MANUAL_REVIEW", reason=label,
                    lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "environment_build":
        result = db.execute(
            update(EnvironmentBuildJob).execution_options(synchronize_session=False)
            .where(EnvironmentBuildJob.id == obj.id, EnvironmentBuildJob.status.in_(("queued", "building", "failed")))
            .values(status="failed", error_code="MANUAL_REVIEW", error_message=label,
                    lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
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
        result = db.execute(
            update(CodeGrade).execution_options(synchronize_session=False)
            .where(CodeGrade.id == obj.id,
                   CodeGrade.status.in_(("running", "pending", "queued", "failed")))
            .values(status="review_required", needs_teacher_review=True, review_reason=label,
                    claim_token=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "lab_run":
        result = db.execute(
            update(LabRun).execution_options(synchronize_session=False)
            .where(LabRun.id == obj.id, LabRun.status.in_(("running", "recovering", "queued")))
            .values(status="needs_review", error_code="FROZEN_MANUAL_REVIEW",
                    error_message=label, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type == "kernel_exec":
        result = db.execute(
            update(KernelExecution).execution_options(synchronize_session=False)
            .where(KernelExecution.id == obj.id, KernelExecution.status.in_(("running", "queued")))
            .values(status="failed", error_code="FROZEN_MANUAL_REVIEW",
                    error_message=label, lease_token=None, lease_until=None, finished_at=now)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    if task_type in ("account_batch", "environment_build"):
        model = AdminBatch if task_type == "account_batch" else EnvironmentBuildJob
        values = {"status": "failed", "error_code": "MANUAL_FREEZE",
                  "lease_token": None, "lease_until": None, "finished_at": now}
        if task_type == "account_batch":
            values["reason"] = label
        else:
            values["error_message"] = label
        result = db.execute(
            update(model).execution_options(synchronize_session=False)
            .where(model.id == obj.id)
            .values(**values)
        )
        if result.rowcount != 1:
            raise api_error(409, "TASK_STATE_CHANGED", "任务状态已变化")
        extra["frozen"] = True
        db.refresh(obj)
        return _snapshot(task_type, obj)
    raise api_error(422, "TASK_TYPE_INVALID", "不支持的任务类型")


def list_audits(db: Session, *, task_type: str | None = None, task_id: int | None = None,
                limit: int = 100) -> list[dict]:
    query = select(OpsTaskRecoveryAudit).order_by(OpsTaskRecoveryAudit.id.desc()).limit(limit)
    if task_type:
        query = query.where(OpsTaskRecoveryAudit.task_type == task_type)
    if task_id is not None:
        query = query.where(OpsTaskRecoveryAudit.task_id == str(task_id))
    return [_audit_public(row) for row in db.scalars(query).all()]


__all__ = [
    "TASK_TYPES", "CATEGORY_LABELS", "ACTION_LABELS", "ALLOWED_ACTIONS",
    "classify_task", "list_recovery_tasks", "preview_recovery", "execute_recovery",
    "list_audits",
]
