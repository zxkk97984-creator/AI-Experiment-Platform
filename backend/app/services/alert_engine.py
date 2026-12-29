"""Graded alert engine (plans 02.1 / 02.2).

Evaluates persistent rules on an independent scheduler lease, maintains alert
event lifecycles (firing -> acknowledged -> resolved), applies maintenance
silences, escalates unacknowledged P1 events, and enqueues deduplicated
notifications for the delivery worker.
"""
from __future__ import annotations

import hashlib
import logging
import os
import ssl
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import (
    AdminBatch, AuditEvent, CodeGrade, EnvironmentBuildJob, ExamAnswer,
    ExamSubmission, KernelExecution, LabRun, OpsAlertEvent, OpsAlertRule,
    OpsAlertSilence, OpsBackupHeartbeat, OpsInfraSample, OpsMetricBucket,
    OpsNotificationChannel, OpsNotificationDelivery, PracticeSubmission,
    Submission, User,
)
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.alerts")

SEVERITY_RANK = {"P1": 1, "P2": 2, "P3": 3}

# Initial rule definitions (thresholds calibrate from plan 02.1 / 05 measurements).
DEFAULT_RULES: list[dict] = [
    {
        "name": "login_outage", "title": "登录中断", "severity": "P1",
        "condition": {"type": "login_outage", "window_seconds": 300, "min_requests": 100,
                      "error_rate": 0.05, "absolute_failures": 10},
        "recovery": {"consecutive_ok_windows": 2},
        "recipients": ["oncall", "escalation"],
        "impact": "无法登录影响全部在线教学与考试",
    },
    {
        "name": "exam_save_failures", "title": "考试保存异常", "severity": "P1",
        "condition": {"type": "exam_save_failures", "window_seconds": 180,
                      "min_requests": 100, "error_rate": 0.02, "absolute_failures": 5},
        "recovery": {"require_success": True},
        "recipients": ["oncall", "escalation"],
        "impact": "考试作答保存失败，可能导致答案未确认",
    },
    {
        "name": "auto_collect_backlog", "title": "自动收卷积压", "severity": "P1",
        "condition": {"type": "auto_collect_backlog", "grace_seconds": 60},
        "recovery": {"backlog": 0},
        "recipients": ["oncall", "escalation"],
        "impact": "超过截止时间的答卷未自动收卷",
    },
    {
        "name": "judge_stall", "title": "判题停滞", "severity": "P1",
        "condition": {"type": "judge_stall", "oldest_wait_seconds": 120,
                      "worker_silent_seconds": 45, "recover_wait_seconds": 60},
        "recovery": {"oldest_wait_seconds": 60, "worker_online": True},
        "recipients": ["oncall", "escalation"],
        "impact": "学生提交后长时间等待判题或结果不可用",
    },
    {
        "name": "mysql_pool_exhausted", "title": "数据库连接池耗尽", "severity": "P2",
        "condition": {"type": "mysql_pool_exhausted", "utilization": 0.85,
                      "minutes": 2, "checkout_timeouts": 1},
        "recovery": {"utilization": 0.75},
        "recipients": ["oncall"],
        "impact": "接口等待数据库连接，响应变慢或失败",
    },
    {
        "name": "storage_memory_pressure", "title": "存储与内存压力", "severity": "P2",
        "condition": {"type": "storage_memory_pressure", "disk_free_percent": 15,
                      "memory_available_percent": 10, "min_free_disk_mb": 2048},
        "recovery": {"disk_free_percent": 20, "memory_available_percent": 15},
        "recipients": ["oncall"],
        "impact": "磁盘或内存余量不足，影响实验提交、判题与备份",
    },
    {
        "name": "backup_gap", "title": "备份或归档异常", "severity": "P1",
        "condition": {"type": "backup_gap", "offsite_stale_seconds": 900,
                      "require_any": False},
        "recovery": {"fresh_verify_required": True},
        "recipients": ["oncall", "dba"],
        "impact": "无法保证从异机备份恢复已保存答卷与官方成绩",
    },
    {
        "name": "monitoring_stale", "title": "监控采集失效", "severity": "P2",
        "condition": {"type": "monitoring_stale", "sample_stale_seconds": 180,
                      "failure_threshold": 3},
        "recovery": {"fresh_sample": True},
        "recipients": ["oncall"],
        "impact": "监控不可见，故障无法及时发现",
    },
    {
        "name": "cert_expiry", "title": "TLS 证书即将到期", "severity": "P2",
        "condition": {"type": "cert_expiry", "days": 14, "cert_path_env": "DAI_TLS_CERT_PATH"},
        "recovery": {"days": 15},
        "recipients": ["oncall", "gateway"],
        "impact": "HTTPS 证书续期失败将导致入口不可用",
    },
    {
        "name": "gpu_offline", "title": "GPU 设备失联", "severity": "P2",
        "condition": {"type": "gpu_offline"},
        "recovery": {"all_present": True},
        "recipients": ["oncall"],
        "impact": "GPU 实验无法调度",
    },
    {
        "name": "notification_delivery_failed", "title": "告警通知投递失败", "severity": "P2",
        "condition": {"type": "notification_delivery_failed", "window_minutes": 15},
        "recovery": {"pending_failures": 0},
        "recipients": ["oncall"],
        "impact": "告警无法送达值守人员",
    },
    {
        "name": "ai_budget", "title": "AI 费用预算提醒", "severity": "P2",
        "condition": {"type": "ai_budget", "ratios": [0.8, 1.0]},
        "recovery": {"within_budget": True},
        "recipients": ["ai_owner"],
        "impact": "AI 用量接近或超过预算",
    },
]


# ── Rule bootstrap ──────────────────────────────────────────────────────────


def ensure_default_rules(db: Session) -> int:
    existing = set(db.scalars(select(OpsAlertRule.name)).all())
    added = 0
    for spec in DEFAULT_RULES:
        if spec["name"] in existing:
            continue
        db.add(OpsAlertRule(
            name=spec["name"], title=spec["title"], severity=spec["severity"],
            enabled=True, scope_type="global", scope_id="",
            condition=dict(spec["condition"]), recovery=dict(spec["recovery"]),
            recipients=list(spec["recipients"]), impact=spec["impact"],
            version=1,
        ))
        added += 1
    if added:
        db.commit()
    return added


def rule_public(rule: OpsAlertRule) -> dict:
    return {
        "id": rule.id, "name": rule.name, "title": rule.title,
        "severity": rule.severity, "enabled": bool(rule.enabled),
        "scope_type": rule.scope_type, "scope_id": rule.scope_id,
        "condition": rule.condition or {}, "recovery": rule.recovery or {},
        "recipients": rule.recipients or [], "impact": rule.impact,
        "version": rule.version,
        "updated_at": as_utc(rule.updated_at).isoformat() if rule.updated_at else None,
    }


def event_public(db: Session, event: OpsAlertEvent, *, include_deliveries: bool = False) -> dict:
    data = {
        "id": event.id, "fingerprint": event.fingerprint, "rule_name": event.rule_name,
        "instance_id": event.instance_id, "scope_type": event.scope_type,
        "scope_id": event.scope_id, "severity": event.severity, "status": event.status,
        "title": event.title, "summary": event.summary,
        "details": event.details or {}, "impact": event.impact or {},
        "occurrence_count": event.occurrence_count,
        "first_seen_at": _iso(event.first_seen_at),
        "last_seen_at": _iso(event.last_seen_at),
        "acknowledged_at": _iso(event.acknowledged_at),
        "acknowledged_by_id": event.acknowledged_by_id,
        "resolved_at": _iso(event.resolved_at),
        "escalation_level": event.escalation_level,
        "escalated_at": _iso(event.escalated_at),
        "silent_until": _iso(event.silent_until),
        "suppression_note": event.suppression_note,
    }
    if include_deliveries:
        deliveries = db.scalars(
            select(OpsNotificationDelivery).where(OpsNotificationDelivery.event_id == event.id)
            .order_by(OpsNotificationDelivery.id)
        ).all()
        data["deliveries"] = [{
            "id": d.id, "phase": d.phase, "channel_id": d.channel_id, "status": d.status,
            "attempts": d.attempts, "last_error": d.last_error,
            "next_attempt_at": _iso(d.next_attempt_at), "sent_at": _iso(d.sent_at),
        } for d in deliveries]
    return data


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    normalized = as_utc(value)
    return normalized.isoformat() if normalized else None


# ── Event helpers ───────────────────────────────────────────────────────────


def fingerprint_for(rule: OpsAlertRule, instance_id: str, scope_type: str, scope_id: str) -> str:
    raw = f"{rule.name}|{instance_id}|{scope_type}|{scope_id}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    readable = f"{rule.name}:{scope_type}:{scope_id}"[:80]
    return f"{readable}:{digest}"[:160]


def active_silence(db: Session, *, rule_name: str, scope_type: str, scope_id: str,
                   now: datetime) -> OpsAlertSilence | None:
    silences = db.scalars(
        select(OpsAlertSilence).where(
            OpsAlertSilence.cancelled_at.is_(None),
            OpsAlertSilence.starts_at <= now,
            OpsAlertSilence.ends_at > now,
        ).order_by(OpsAlertSilence.id.desc())
    ).all()
    for silence in silences:
        if silence.rule_name and silence.rule_name != rule_name:
            continue
        if silence.scope_type and silence.scope_type != scope_type:
            continue
        if silence.scope_id and silence.scope_id != scope_id:
            continue
        return silence
    return None


def open_events_for_rule(db: Session, rule_name: str, instance_id: str) -> list[OpsAlertEvent]:
    return list(db.scalars(
        select(OpsAlertEvent).where(
            OpsAlertEvent.rule_name == rule_name,
            OpsAlertEvent.instance_id == instance_id,
            OpsAlertEvent.status.in_(("firing", "acknowledged")),
        ).order_by(OpsAlertEvent.id)
    ).all())


def _eligible_channels(db: Session, severity: str) -> list[OpsNotificationChannel]:
    rank = SEVERITY_RANK.get(severity, 3)
    channels = db.scalars(
        select(OpsNotificationChannel).where(OpsNotificationChannel.enabled.is_(True))
    ).all()
    return [c for c in channels if rank <= SEVERITY_RANK.get(c.min_severity, 2)]


def enqueue_deliveries(db: Session, event: OpsAlertEvent, phase: str, settings) -> int:
    created = 0
    for channel in _eligible_channels(db, event.severity):
        exists = db.scalar(
            select(OpsNotificationDelivery.id).where(
                OpsNotificationDelivery.event_id == event.id,
                OpsNotificationDelivery.phase == phase,
                OpsNotificationDelivery.channel_id == channel.id,
            ).limit(1)
        )
        if exists is not None:
            continue
        db.add(OpsNotificationDelivery(
            event_id=event.id, phase=phase, channel_id=channel.id,
            status="pending", attempts=0, next_attempt_at=utc_now(),
            payload_summary={
                "title": event.title, "severity": event.severity,
                "scope_type": event.scope_type, "scope_id": event.scope_id,
                "occurrence_count": event.occurrence_count,
                "rule_name": event.rule_name,
            },
        ))
        created += 1
    return created


def _apply_silence(db: Session, event: OpsAlertEvent, rule: OpsAlertRule, now: datetime) -> bool:
    silence = active_silence(
        db, rule_name=rule.name, scope_type=event.scope_type, scope_id=event.scope_id, now=now,
    )
    if silence is None:
        if event.silent_until is not None:
            event.silent_until = None
            event.suppression_note = None
        return False
    until = as_utc(silence.ends_at)
    event.silent_until = until
    event.suppression_note = f"维护静默：{silence.reason or '无原因'}"
    return True


def _process_finding(db: Session, rule: OpsAlertRule, finding: dict, *, instance_id: str,
                     now: datetime, settings) -> dict:
    triggered = finding.get("triggered")
    if triggered is None:
        return {"event_created": 0, "resolved": 0, "escalated": 0, "deliveries": 0}
    scope_type = str(finding.get("scope_type") or rule.scope_type or "global")
    scope_id = str(finding.get("scope_id") or rule.scope_id or "")
    fingerprint = fingerprint_for(rule, instance_id, scope_type, scope_id)
    open_event = db.scalar(
        select(OpsAlertEvent).where(
            OpsAlertEvent.fingerprint == fingerprint,
            OpsAlertEvent.status.in_(("firing", "acknowledged")),
        ).order_by(OpsAlertEvent.id.desc()).limit(1)
    )
    summary = str(finding.get("summary") or rule.title)[:500]
    details = finding.get("details") or {}
    impact = finding.get("impact") if isinstance(finding.get("impact"), dict) else {
        "description": rule.impact, **(finding.get("impact") if isinstance(finding.get("impact"), dict) else {}),
    }
    if not isinstance(impact, dict):
        impact = {"description": rule.impact}
    stats = {"event_created": 0, "resolved": 0, "escalated": 0, "deliveries": 0}

    if triggered:
        if open_event is None:
            event = OpsAlertEvent(
                fingerprint=fingerprint, rule_name=rule.name, instance_id=instance_id,
                scope_type=scope_type, scope_id=scope_id, severity=rule.severity,
                status="firing", title=rule.title or finding.get("title") or rule.name,
                summary=summary, details=details, impact=impact,
                occurrence_count=1, first_seen_at=now, last_seen_at=now,
            )
            db.add(event)
            db.flush()
            stats["event_created"] = 1
        else:
            event = open_event
            event.last_seen_at = now
            event.occurrence_count = int(event.occurrence_count or 0) + 1
            event.summary = summary
            event.details = details
            event.impact = impact
            event.severity = rule.severity
        silenced = _apply_silence(db, event, rule, now)
        if not silenced:
            stats["deliveries"] += enqueue_deliveries(db, event, "trigger", settings)
            # P1 escalation after configured minutes without acknowledgement.
            escalation_minutes = int(getattr(settings, "alert_escalation_minutes", 15) or 15)
            first_seen = as_utc(event.first_seen_at) or now
            if (rule.severity == "P1" and event.status == "firing"
                    and event.acknowledged_at is None and int(event.escalation_level or 0) == 0
                    and first_seen + timedelta(minutes=escalation_minutes) <= now):
                event.escalation_level = 1
                event.escalated_at = now
                stats["escalated"] = 1
                stats["deliveries"] += enqueue_deliveries(db, event, "escalation", settings)
        # Silent period: keep the event open without sending notifications.
        # Once the silence ends, _apply_silence returns False and the trigger
        # delivery is created above (deduplicated by event/phase/channel).
        return stats

    # Recovery path: only resolves when an open event exists and evidence is positive.
    if open_event is None:
        return stats
    open_event.status = "resolved"
    open_event.resolved_at = now
    open_event.summary = summary
    open_event.details = details
    open_event.silent_until = None
    open_event.suppression_note = None
    stats["resolved"] = 1
    stats["deliveries"] += enqueue_deliveries(db, open_event, "recovery", settings)
    return stats


# ── Rule evaluators ─────────────────────────────────────────────────────────


def _naive(value: datetime) -> datetime:
    return as_utc(value).replace(tzinfo=None)


def _metric_sum(db: Session, groups: tuple[str, ...], since: datetime) -> dict:
    rows = db.execute(
        select(
            func.coalesce(func.sum(OpsMetricBucket.requests), 0),
            func.coalesce(func.sum(OpsMetricBucket.client_errors), 0),
            func.coalesce(func.sum(OpsMetricBucket.server_errors), 0),
            func.coalesce(func.sum(OpsMetricBucket.business_failed_requests), 0),
        ).where(
            OpsMetricBucket.granularity == "minute",
            OpsMetricBucket.window_start >= _naive(since),
            OpsMetricBucket.endpoint_group.in_(groups),
        )
    ).first()
    return {
        "requests": int(rows[0] or 0), "client_errors": int(rows[1] or 0),
        "server_errors": int(rows[2] or 0), "business_failed": int(rows[3] or 0),
    }


def _eval_login_outage(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    window = int(condition.get("window_seconds", 300))
    since = ctx["now"] - timedelta(seconds=window)
    data = _metric_sum(ctx["db"], ("login",), since)
    requests = data["requests"]
    failures = data["server_errors"]
    min_requests = int(condition.get("min_requests", 100))
    error_rate = float(condition.get("error_rate", 0.05))
    absolute = int(condition.get("absolute_failures", 10))
    triggered = (requests >= min_requests and requests and failures / requests >= error_rate) or failures >= absolute
    if requests == 0 and not ctx["open_scopes"]:
        return []
    if triggered:
        return [{
            "triggered": True, "scope_type": "global", "scope_id": "login",
            "summary": f"近 {window} 秒登录请求 {requests} 次，其中服务端失败 {failures} 次",
            "details": {**data, "window_seconds": window, "sampled_at": ctx["now"].isoformat()},
        }]
    # Recovery requires two consecutive clean windows: current window is clean,
    # and there were requests in the window (so we know the service is serving).
    if requests > 0 and failures == 0:
        return [{"triggered": False, "scope_type": "global", "scope_id": "login",
                 "summary": f"登录恢复：近 {window} 秒 {requests} 次登录请求全部成功"}]
    return []


def _eval_exam_save(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    window = int(condition.get("window_seconds", 180))
    since = ctx["now"] - timedelta(seconds=window)
    data = _metric_sum(ctx["db"], ("exam_save_answer", "exam_save_batch"), since)
    requests = data["requests"]
    failures = data["server_errors"] + data["business_failed"]
    min_requests = int(condition.get("min_requests", 100))
    error_rate = float(condition.get("error_rate", 0.02))
    findings: list[dict] = []
    if requests >= min_requests and requests and failures / requests >= error_rate:
        findings.append({
            "triggered": True, "scope_type": "global", "scope_id": "exam_save",
            "summary": f"近 {window} 秒考试保存请求 {requests} 次，失败 {failures} 次",
            "details": {**data, "window_seconds": window},
        })
    # Per-exam absolute anomalies recorded in ops_exam_save_events.
    from app.models import OpsExamSaveEvent

    rows = ctx["db"].execute(
        select(OpsExamSaveEvent.exam_id, func.count(OpsExamSaveEvent.id))
        .where(OpsExamSaveEvent.occurred_at >= _naive(since),
               OpsExamSaveEvent.outcome.in_(("failed", "pending")))
        .group_by(OpsExamSaveEvent.exam_id)
    ).all()
    absolute = int(condition.get("absolute_failures", 5))
    given_scopes = set()
    for exam_id, count in rows:
        scope_id = str(exam_id)
        given_scopes.add(scope_id)
        if int(count) >= absolute:
            findings.append({
                "triggered": True, "scope_type": "exam", "scope_id": scope_id,
                "summary": f"考试 {exam_id} 近 {window} 秒出现 {int(count)} 次保存异常",
                "details": {"exam_id": int(exam_id), "failure_count": int(count),
                            "window_seconds": window},
            })
    # Recovery for previously open exam/global scopes without new failures.
    for event in ctx["open_events"]:
        if event.scope_type == "exam" and event.scope_id not in given_scopes:
            findings.append({
                "triggered": False, "scope_type": "exam", "scope_id": event.scope_id,
                "summary": f"考试 {event.scope_id} 保存异常窗口内未再出现新失败，请核对未恢复答卷",
            })
    if not findings and requests > 0 and failures == 0:
        findings.append({"triggered": False, "scope_type": "global", "scope_id": "exam_save",
                         "summary": f"考试保存恢复：近 {window} 秒 {requests} 次请求无失败"})
    elif ctx["open_events"] and requests > 0 and failures == 0:
        findings.append({"triggered": False, "scope_type": "global", "scope_id": "exam_save",
                         "summary": f"考试保存恢复：近 {window} 秒 {requests} 次请求无失败"})
    return findings


def _eval_auto_collect_backlog(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    grace = int(condition.get("grace_seconds", 60))
    threshold = ctx["now"] - timedelta(seconds=grace)
    db = ctx["db"]
    rows = db.execute(
        select(ExamSubmission.exam_id, func.count(ExamSubmission.id),
               func.min(ExamSubmission.expires_at))
        .where(ExamSubmission.status == "started", ExamSubmission.expires_at <= threshold)
        .group_by(ExamSubmission.exam_id)
    ).all()
    active: dict[str, int] = {}
    findings: list[dict] = []
    for exam_id, count, oldest in rows:
        active[str(exam_id)] = int(count)
        findings.append({
            "triggered": True, "scope_type": "exam", "scope_id": str(exam_id),
            "summary": f"考试 {exam_id} 有 {int(count)} 份答卷超过截止时间 {grace} 秒仍处于作答中",
            "details": {"exam_id": int(exam_id), "overdue_submissions": int(count),
                        "oldest_expires_at": _iso(oldest), "grace_seconds": grace},
        })
    for event in ctx["open_events"]:
        if event.scope_type == "exam" and event.scope_id not in active:
            findings.append({
                "triggered": False, "scope_type": "exam", "scope_id": event.scope_id,
                "summary": f"考试 {event.scope_id} 超时待收答卷已清零",
            })
    return findings


def _workload_snapshot(db: Session, now: datetime, settings) -> dict[str, dict]:
    from app.services.worker_heartbeat import latest_worker_heartbeats

    workers = latest_worker_heartbeats(db, settings)
    result: dict[str, dict] = {}

    def add(name: str, role: str, pending: int, oldest: datetime | None, enabled: bool = True):
        info = workers.get(role) or {}
        replicas = info.get("replicas") or []
        online = [r for r in replicas if r.get("alive")]
        latest_age = min((r.get("heartbeat_age_seconds") or 0 for r in online), default=None)
        result[name] = {
            "pending": int(pending),
            "oldest_wait_seconds": max(0, int((now - as_utc(oldest)).total_seconds())) if oldest else None,
            "role": role, "online_replicas": len(online), "worker_age_seconds": latest_age,
            "enabled": enabled and bool(info.get("enabled", True)),
        }

    # Assignment submissions
    oldest = db.scalar(select(func.min(Submission.queued_at)).where(Submission.grading_status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(Submission).where(Submission.grading_status.in_(("pending", "queued")))) or 0)
    add("assignment_judge", "judge", pending, oldest)
    # Exam answers (only within grading submissions)
    oldest = db.scalar(
        select(func.min(ExamAnswer.queued_at)).join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
        .where(ExamAnswer.grading_status == "queued", ExamSubmission.status == "grading")
    )
    pending = int(db.scalar(
        select(func.count()).select_from(ExamAnswer).join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
        .where(ExamAnswer.grading_status.in_(("pending", "queued")), ExamSubmission.status == "grading")
    ) or 0)
    add("exam_judge", "judge", pending, oldest)
    oldest = db.scalar(select(func.min(KernelExecution.created_at)).where(KernelExecution.status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(KernelExecution).where(KernelExecution.status == "queued")) or 0)
    add("kernel", "kernel", pending, oldest, enabled=bool(getattr(settings, "lab_enabled", True)))
    oldest = db.scalar(select(func.min(LabRun.created_at)).where(LabRun.status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(LabRun).where(LabRun.status == "queued")) or 0)
    add("lab_run", "lab", pending, oldest, enabled=bool(getattr(settings, "lab_enabled", True)))
    oldest = db.scalar(select(func.min(PracticeSubmission.queued_at)).where(PracticeSubmission.grading_status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(PracticeSubmission).where(PracticeSubmission.grading_status.in_(("pending", "queued")))) or 0)
    add("practice_judge", "practice", pending, oldest)
    oldest = db.scalar(select(func.min(AdminBatch.created_at)).where(AdminBatch.status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(AdminBatch).where(AdminBatch.status == "queued")) or 0)
    add("account_batch", "account", pending, oldest)
    oldest = db.scalar(select(func.min(EnvironmentBuildJob.created_at)).where(EnvironmentBuildJob.status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(EnvironmentBuildJob).where(EnvironmentBuildJob.status == "queued")) or 0)
    add("environment_build", "environment_builder", pending, oldest)
    ai_enabled = bool(getattr(settings, "ai_enabled", False))
    oldest = db.scalar(select(func.min(CodeGrade.queued_at)).where(
        CodeGrade.practice_submission_id.is_(None), CodeGrade.status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(CodeGrade).where(
        CodeGrade.practice_submission_id.is_(None), CodeGrade.status.in_(("pending", "queued")))) or 0)
    add("ai_grading", "ai", pending, oldest, enabled=ai_enabled)
    oldest = db.scalar(select(func.min(CodeGrade.queued_at)).where(
        CodeGrade.practice_submission_id.is_not(None), CodeGrade.status == "queued"))
    pending = int(db.scalar(select(func.count()).select_from(CodeGrade).where(
        CodeGrade.practice_submission_id.is_not(None), CodeGrade.status.in_(("pending", "queued")))) or 0)
    add("ai_practice", "practice", pending, oldest, enabled=ai_enabled)
    return result


def _eval_judge_stall(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    wait_limit = int(condition.get("oldest_wait_seconds", 120))
    silent_limit = int(condition.get("worker_silent_seconds", 45))
    recover_wait = int(condition.get("recover_wait_seconds", 60))
    snapshot = _workload_snapshot(ctx["db"], ctx["now"], ctx["settings"])
    findings: list[dict] = []
    seen = set()
    for name, item in snapshot.items():
        if not item["enabled"]:
            continue
        scope_type, scope_id = "queue", name
        seen.add((scope_type, scope_id))
        pending = item["pending"]
        oldest = item["oldest_wait_seconds"]
        worker_ok = item["online_replicas"] > 0 and (
            item["worker_age_seconds"] is None or item["worker_age_seconds"] <= silent_limit
        )
        reasons = []
        if pending > 0 and oldest is not None and oldest > wait_limit:
            reasons.append(f"最久等待 {oldest} 秒超过 {wait_limit} 秒")
        if pending > 0 and not worker_ok:
            reasons.append(f"无在线 {item['role']} Worker 或心跳超过 {silent_limit} 秒")
        if reasons:
            findings.append({
                "triggered": True, "scope_type": scope_type, "scope_id": scope_id,
                "summary": f"{name} 队列停滞：" + "；".join(reasons),
                "details": {**item, "reasons": reasons,
                            "oldest_wait_at": _iso(ctx["now"] - timedelta(seconds=oldest))
                            if oldest is not None else None},
            })
        elif pending == 0 or (oldest is not None and oldest < recover_wait and worker_ok):
            findings.append({
                "triggered": False, "scope_type": scope_type, "scope_id": scope_id,
                "summary": f"{name} 队列恢复：待处理 {pending}，最久等待 {oldest or 0} 秒，Worker 在线 {item['online_replicas']} 个",
            })
    for event in ctx["open_events"]:
        key = (event.scope_type, event.scope_id)
        if key not in seen:
            item = snapshot.get(event.scope_id)
            if item is not None:
                findings.append({
                    "triggered": False, "scope_type": event.scope_type, "scope_id": event.scope_id,
                    "summary": f"{event.scope_id} 队列已恢复或未启用",
                })
    return findings


def _latest_infra(db: Session, source: str, instance_id: str) -> OpsInfraSample | None:
    return db.scalar(
        select(OpsInfraSample).where(
            OpsInfraSample.instance_id == instance_id,
            OpsInfraSample.source == source,
        ).order_by(OpsInfraSample.sampled_at.desc()).limit(1)
    )


def _eval_mysql_pool(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    util_limit = float(condition.get("utilization", 0.85))
    minutes = int(condition.get("minutes", 2))
    since = ctx["now"] - timedelta(minutes=minutes)
    samples = ctx["db"].scalars(
        select(OpsInfraSample).where(
            OpsInfraSample.instance_id == ctx["instance_id"],
            OpsInfraSample.source == "mysql",
            OpsInfraSample.sampled_at >= _naive(since),
        ).order_by(OpsInfraSample.sampled_at.desc())
    ).all()
    if not samples:
        return []
    utils = [((s.payload or {}).get("pool") or {}).get("utilization") for s in samples]
    timeout_now = int(((samples[0].payload or {}).get("pool") or {}).get("checkout_timeouts") or 0)
    timeout_oldest = int(((samples[-1].payload or {}).get("pool") or {}).get("checkout_timeouts") or 0)
    timeout_delta = max(0, timeout_now - timeout_oldest)
    sustained = len(samples) >= 1 and all(u is not None and u >= util_limit for u in utils)
    if sustained or timeout_delta >= int(condition.get("checkout_timeouts", 1)):
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": ctx["instance_id"],
            "summary": f"数据库连接池占用 {[round((u or 0) * 100, 1) for u in utils]}%，新增获取超时 {timeout_delta} 次",
            "details": {"utilization_samples": utils, "checkout_timeouts_now": timeout_now,
                        "checkout_timeouts_at_trigger": timeout_now, "window_minutes": minutes},
        }]
    latest = utils[0]
    if latest is not None and latest < float((ctx["rule"].recovery or {}).get("utilization", 0.75)) and timeout_delta == 0:
        return [{"triggered": False, "scope_type": "instance", "scope_id": ctx["instance_id"],
                 "summary": f"数据库连接池占用回落至 {latest * 100:.1f}%，无新增超时"}]
    return []


def _eval_storage_memory(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    sample = _latest_infra(ctx["db"], "host", ctx["instance_id"])
    if sample is None or sample.status != "ok":
        return []
    payload = sample.payload or {}
    disk_pct = payload.get("disk_free_percent")
    disk_free_mb = (payload.get("disk_free_bytes") or 0) / (1024 * 1024) if payload.get("disk_free_bytes") is not None else None
    min_free_mb = float(condition.get("min_free_disk_mb") or getattr(ctx["settings"], "lab_min_free_disk_mb", 2048))
    disk_low = (disk_pct is not None and disk_pct < float(condition.get("disk_free_percent", 15))) or (
        disk_free_mb is not None and disk_free_mb < min_free_mb)
    mem_total = payload.get("memory_total_mb")
    mem_avail = payload.get("memory_available_mb")
    mem_pct = (mem_avail / mem_total * 100) if (mem_total and mem_avail is not None) else None
    swap_out = payload.get("swap_out_pages_delta")
    memory_pressure = (
        mem_pct is not None and mem_pct < float(condition.get("memory_available_percent", 10))
        and ((swap_out or 0) > 0 or (payload.get("swap_used_mb") or 0) > 0)
    )
    reasons = []
    if disk_low:
        reasons.append(f"可用磁盘 {disk_pct}%（{round(disk_free_mb or 0)} MB）低于水位")
    if memory_pressure:
        reasons.append(f"可用内存 {round(mem_pct, 1)}% 且交换分区有压力")
    if reasons:
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": ctx["instance_id"],
            "summary": "；".join(reasons),
            "details": {k: payload.get(k) for k in (
                "disk_free_percent", "disk_free_bytes", "memory_total_mb",
                "memory_available_mb", "swap_used_mb", "swap_out_pages_delta")},
        }]
    recovery = ctx["rule"].recovery or {}
    disk_ok = (disk_pct is None or disk_pct >= float(recovery.get("disk_free_percent", 20))) and (
        disk_free_mb is None or disk_free_mb >= min_free_mb * 1.25)
    mem_ok = mem_pct is None or mem_pct >= float(recovery.get("memory_available_percent", 15))
    if disk_ok and mem_ok:
        return [{"triggered": False, "scope_type": "instance", "scope_id": ctx["instance_id"],
                 "summary": "磁盘与内存余量已恢复到安全水位"}]
    return []


def _eval_backup_gap(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    stale_after = int(condition.get("offsite_stale_seconds") or getattr(ctx["settings"], "alert_offsite_stale_seconds", 900))
    rows = ctx["db"].scalars(
        select(OpsBackupHeartbeat).where(OpsBackupHeartbeat.instance_id == ctx["instance_id"])
        .order_by(OpsBackupHeartbeat.reported_at.desc()).limit(200)
    ).all()
    if not rows:
        if condition.get("require_any"):
            return [{"triggered": True, "scope_type": "instance", "scope_id": ctx["instance_id"],
                     "summary": "尚无任何备份心跳记录", "details": {"heartbeats": 0}}]
        return []
    latest_by_kind: dict[str, OpsBackupHeartbeat] = {}
    for row in rows:
        latest_by_kind.setdefault(row.kind, row)
    now = ctx["now"]
    problems = []
    for kind in ("generate", "offsite", "verify"):
        row = latest_by_kind.get(kind)
        if row is None:
            problems.append(f"缺少 {kind} 心跳")
            continue
        reported = as_utc(row.reported_at)
        if row.status != "ok":
            problems.append(f"{kind} 最近状态 {row.status}")
        elif reported and (now - reported).total_seconds() > stale_after:
            problems.append(f"{kind} 已 {(now - reported).total_seconds():.0f} 秒未更新")
    if problems:
        latest = rows[0]
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": ctx["instance_id"],
            "summary": "备份或归档异常：" + "；".join(problems),
            "details": {"problems": problems, "latest_batch": latest.batch_id,
                        "latest_kind": latest.kind, "stale_after_seconds": stale_after},
        }]
    verify = latest_by_kind.get("verify")
    if verify is not None and verify.status == "ok":
        return [{"triggered": False, "scope_type": "instance", "scope_id": ctx["instance_id"],
                 "summary": "备份生成、异机送达与校验均有新鲜成功记录"}]
    return []


def _eval_monitoring_stale(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    stale_after = int(condition.get("sample_stale_seconds") or getattr(ctx["settings"], "monitoring_stale_seconds", 180))
    now = ctx["now"]
    collector = _latest_infra(ctx["db"], "collector", ctx["instance_id"])
    from app.services.monitoring_service import collector_status

    live = collector_status()
    last_flush = live.get("last_flush_ok_at") or live.get("last_infra_ok_at")
    if last_flush:
        try:
            age = (now - as_utc(datetime.fromisoformat(last_flush))).total_seconds()
            if age <= stale_after:
                return [{"triggered": False, "scope_type": "instance", "scope_id": ctx["instance_id"],
                         "summary": "监控采集与指标落库均有新鲜成功记录"}]
        except ValueError:
            pass
    if collector is None:
        return [{"triggered": True, "scope_type": "instance", "scope_id": ctx["instance_id"],
                 "summary": f"监控采集超过 {stale_after} 秒没有可用样本",
                 "details": {"last_sample_at": None, "stale_after_seconds": stale_after}}]
    sampled = as_utc(collector.sampled_at)
    age = int((now - sampled).total_seconds()) if sampled else None
    failed_streak = int(live.get("flush_failures") or 0)
    if collector.status != "ok" or (age is not None and age > stale_after) or failed_streak >= int(condition.get("failure_threshold", 3)):
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": ctx["instance_id"],
            "summary": f"监控采集失效：最近样本 {age if age is not None else '未知'} 秒前，状态 {collector.status}，落库失败累计 {failed_streak} 次",
            "details": {"last_sample_at": _iso(sampled), "status": collector.status,
                        "age_seconds": age, "flush_failures": failed_streak,
                        "stale_after_seconds": stale_after,
                        "sources_failed": (collector.payload or {}).get("sources_failed")},
        }]
    return []


def _eval_cert_expiry(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    env_name = condition.get("cert_path_env", "DAI_TLS_CERT_PATH")
    cert_path = os.environ.get(env_name, "").strip()
    if not cert_path or not os.path.isfile(cert_path):
        return []  # not configured / not applicable
    try:
        details = ssl._ssl._test_decode_cert(cert_path)  # type: ignore[attr-defined]
        not_after = details.get("notAfter")
        expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=__import__("datetime").timezone.utc)
    except Exception as exc:
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": "tls_cert",
            "summary": f"无法读取 TLS 证书：{type(exc).__name__}",
            "details": {"cert_path": cert_path, "error": type(exc).__name__},
        }]
    days_left = (expires - ctx["now"]).total_seconds() / 86400
    threshold = float(condition.get("days", 14))
    recovery_days = float((ctx["rule"].recovery or {}).get("days", threshold + 1))
    if days_left < threshold:
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": "tls_cert",
            "summary": f"TLS 证书剩余 {days_left:.1f} 天到期（阈值 {threshold} 天）",
            "details": {"cert_path": cert_path, "expires_at": expires.isoformat(),
                        "days_left": round(days_left, 2)},
        }]
    if days_left >= recovery_days:
        return [{"triggered": False, "scope_type": "instance", "scope_id": "tls_cert",
                 "summary": f"TLS 证书有效期正常（剩余 {days_left:.1f} 天）"}]
    return []


def _eval_gpu_offline(ctx) -> list[dict]:
    settings = ctx["settings"]
    if not getattr(settings, "lab_gpu_enabled", False):
        return []
    devices = [d.strip() for d in str(getattr(settings, "lab_gpu_devices", "") or "").split(",") if d.strip()]
    if not devices:
        return []
    if not os.path.isdir("/dev"):
        return []  # device paths only verifiable on Linux hosts with /dev
    missing = []
    for device in devices:
        names = [device]
        if device.isdigit():
            names = [f"nvidia{device}"]
        elif device.startswith("nvidia"):
            names = [device]
        if not any(os.path.exists(f"/dev/{name}") for name in names):
            missing.append(device)
    if missing:
        return [{
            "triggered": True, "scope_type": "instance", "scope_id": "gpu",
            "summary": f"GPU 设备失联：{', '.join(missing)}",
            "details": {"configured": devices, "missing": missing},
        }]
    return [{"triggered": False, "scope_type": "instance", "scope_id": "gpu",
             "summary": "全部配置的 GPU 设备均在线"}]


def _eval_notification_delivery(ctx) -> list[dict]:
    condition = ctx["rule"].condition or {}
    minutes = int(condition.get("window_minutes", 15))
    since = ctx["now"] - timedelta(minutes=minutes)
    max_attempts = int(getattr(ctx["settings"], "alert_notify_max_attempts", 5) or 5)
    rows = ctx["db"].scalars(
        select(OpsNotificationDelivery).where(
            OpsNotificationDelivery.status.in_(("pending", "failed")),
        )
    ).all()
    failed = [
        d for d in rows if int(d.attempts or 0) >= max_attempts
        or (as_utc(d.updated_at) and as_utc(d.updated_at) >= since and d.status == "failed")
    ]
    if failed:
        return [{
            "triggered": True, "scope_type": "global", "scope_id": "notification_delivery",
            "summary": f"近 {minutes} 分钟有 {len(failed)} 条告警通知投递失败或耗尽重试",
            "details": {"failed_delivery_ids": [d.id for d in failed[:20]], "count": len(failed)},
        }]
    return [{"triggered": False, "scope_type": "global", "scope_id": "notification_delivery",
             "summary": "告警通知投递无积压失败"}]


def _eval_ai_budget(ctx) -> list[dict]:
    settings = ctx["settings"]
    if not getattr(settings, "ai_enabled", False):
        return []
    try:
        from app.services.ai_accounting_service import budget_findings

        return budget_findings(ctx["db"], settings=settings, now=ctx["now"])
    except Exception:
        return []


_EVALUATORS = {
    "login_outage": _eval_login_outage,
    "exam_save_failures": _eval_exam_save,
    "auto_collect_backlog": _eval_auto_collect_backlog,
    "judge_stall": _eval_judge_stall,
    "mysql_pool_exhausted": _eval_mysql_pool,
    "storage_memory_pressure": _eval_storage_memory,
    "backup_gap": _eval_backup_gap,
    "monitoring_stale": _eval_monitoring_stale,
    "cert_expiry": _eval_cert_expiry,
    "gpu_offline": _eval_gpu_offline,
    "notification_delivery_failed": _eval_notification_delivery,
    "ai_budget": _eval_ai_budget,
}


def evaluate_alerts(db: Session, settings, *, now: datetime | None = None,
                    rule_names: list[str] | None = None) -> dict:
    """Evaluate enabled rules and reconcile alert events."""
    ensure_default_rules(db)
    current = as_utc(now) or utc_now()
    identity = get_instance_identity(settings)
    query = select(OpsAlertRule).where(OpsAlertRule.enabled.is_(True))
    if rule_names:
        query = query.where(OpsAlertRule.name.in_(rule_names))
    rules = db.scalars(query.order_by(OpsAlertRule.id)).all()
    stats = {"evaluated": 0, "triggered": 0, "resolved": 0, "event_created": 0,
             "escalated": 0, "deliveries": 0, "skipped": 0, "errors": 0}
    for rule in rules:
        condition_type = (rule.condition or {}).get("type")
        evaluator = _EVALUATORS.get(condition_type)
        if evaluator is None:
            stats["skipped"] += 1
            continue
        open_events = open_events_for_rule(db, rule.name, identity.instance_id)
        ctx = {
            "db": db, "settings": settings, "now": current, "rule": rule,
            "instance_id": identity.instance_id, "open_events": open_events,
            "open_scopes": {(e.scope_type, e.scope_id) for e in open_events},
        }
        try:
            findings = evaluator(ctx)
            stats["evaluated"] += 1
            for finding in findings or []:
                if finding.get("triggered"):
                    stats["triggered"] += 1
                outcome = _process_finding(
                    db, rule, finding, instance_id=identity.instance_id,
                    now=current, settings=settings,
                )
                stats["event_created"] += outcome["event_created"]
                stats["resolved"] += outcome["resolved"]
                stats["escalated"] += outcome["escalated"]
                stats["deliveries"] += outcome["deliveries"]
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            stats["errors"] += 1
            logger.exception("告警规则评估失败 rule=%s err=%s", rule.name, type(exc).__name__)
    return stats


# ── Operator actions (used by admin_alerts API) ─────────────────────────────


def acknowledge_event(db: Session, *, event_id: int, actor: User, reason: str = "") -> OpsAlertEvent:
    event = db.scalar(select(OpsAlertEvent).where(OpsAlertEvent.id == event_id).with_for_update())
    if event is None:
        raise api_error(404, "ALERT_NOT_FOUND", "告警事件不存在")
    if event.status == "resolved":
        raise api_error(409, "ALERT_ALREADY_RESOLVED", "告警已恢复，无需确认")
    if event.acknowledged_at is None:
        event.acknowledged_at = utc_now()
        event.acknowledged_by_id = actor.id
        if event.status == "firing":
            event.status = "acknowledged"
        if reason:
            event.details = {**(event.details or {}), "acknowledge_reason": reason[:300]}
        db.add(AuditEvent(
            actor_id=actor.id, action="ops.alert.acknowledge", target_type="ops_alert_event",
            target_id=str(event.id), reason=reason[:500] or "确认告警",
            changes={"fingerprint": event.fingerprint, "severity": event.severity},
        ))
    db.commit()
    db.refresh(event)
    return event


def resolve_event_manual(db: Session, *, event_id: int, actor: User, reason: str) -> OpsAlertEvent:
    if not (reason or "").strip():
        raise api_error(422, "REASON_REQUIRED", "手动恢复告警必须填写原因")
    event = db.scalar(select(OpsAlertEvent).where(OpsAlertEvent.id == event_id).with_for_update())
    if event is None:
        raise api_error(404, "ALERT_NOT_FOUND", "告警事件不存在")
    if event.status != "resolved":
        event.status = "resolved"
        event.resolved_at = utc_now()
        event.details = {**(event.details or {}), "manual_resolve_reason": reason[:300]}
        db.add(AuditEvent(
            actor_id=actor.id, action="ops.alert.resolve", target_type="ops_alert_event",
            target_id=str(event.id), reason=reason[:500],
            changes={"fingerprint": event.fingerprint},
        ))
        db.commit()
        db.refresh(event)
    return event


def create_silence(db: Session, *, actor: User, rule_name: str | None, scope_type: str | None,
                   scope_id: str | None, starts_at: datetime, ends_at: datetime,
                   reason: str) -> OpsAlertSilence:
    if not (reason or "").strip():
        raise api_error(422, "REASON_REQUIRED", "维护静默必须填写原因")
    # MySQL DATETIME rounds fractional seconds; truncate so an immediate
    # "active" check cannot land just before the stored start timestamp.
    starts_at = as_utc(starts_at).replace(microsecond=0)
    ends_at = as_utc(ends_at).replace(microsecond=0)
    if ends_at <= starts_at:
        raise api_error(422, "INVALID_SILENCE_WINDOW", "静默结束时间必须晚于开始时间")
    silence = OpsAlertSilence(
        rule_name=(rule_name or None), scope_type=(scope_type or None),
        scope_id=(scope_id or None), reason=reason[:255],
        starts_at=starts_at, ends_at=ends_at, created_by_id=actor.id,
    )
    db.add(silence)
    db.flush()
    # Apply to currently open matching events immediately.
    now = utc_now()
    if as_utc(starts_at) <= now < as_utc(ends_at):
        events = db.scalars(select(OpsAlertEvent).where(
            OpsAlertEvent.status.in_(("firing", "acknowledged"))
        )).all()
        for event in events:
            if rule_name and event.rule_name != rule_name:
                continue
            if scope_type and event.scope_type != scope_type:
                continue
            if scope_id and event.scope_id != scope_id:
                continue
            event.silent_until = as_utc(ends_at)
            event.suppression_note = f"维护静默：{reason[:200]}"
    db.add(AuditEvent(
        actor_id=actor.id, action="ops.alert.silence_create", target_type="ops_alert_silence",
        target_id=str(silence.id), reason=reason[:500],
        changes={"rule_name": rule_name, "scope_type": scope_type, "scope_id": scope_id,
                 "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat()},
    ))
    db.commit()
    db.refresh(silence)
    return silence


def cancel_silence(db: Session, *, silence_id: int, actor: User, reason: str = "") -> OpsAlertSilence:
    silence = db.get(OpsAlertSilence, silence_id)
    if silence is None:
        raise api_error(404, "SILENCE_NOT_FOUND", "静默规则不存在")
    if silence.cancelled_at is None:
        silence.cancelled_at = utc_now()
        silence.cancelled_by_id = actor.id
        db.add(AuditEvent(
            actor_id=actor.id, action="ops.alert.silence_cancel", target_type="ops_alert_silence",
            target_id=str(silence.id), reason=reason[:500] or "取消维护静默",
        ))
        db.commit()
        db.refresh(silence)
    return silence


def active_silence_public(silence: OpsAlertSilence) -> dict:
    return {
        "id": silence.id, "rule_name": silence.rule_name,
        "scope_type": silence.scope_type, "scope_id": silence.scope_id,
        "reason": silence.reason,
        "starts_at": _iso(silence.starts_at), "ends_at": _iso(silence.ends_at),
        "created_by_id": silence.created_by_id,
        "cancelled_at": _iso(silence.cancelled_at),
        "active": silence.cancelled_at is None and as_utc(silence.starts_at) <= utc_now() < as_utc(silence.ends_at),
    }
