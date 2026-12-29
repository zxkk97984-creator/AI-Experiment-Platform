"""Admin alerting, silence, notification channel and delivery API (plan 02.1-02.2)."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db
from app.errors import api_error
from app.models import (
    AuditEvent, OpsAlertEvent, OpsAlertRule, OpsAlertSilence, OpsNotificationChannel,
    OpsNotificationDelivery, User,
)
from app.services import alert_engine, alert_notifier
from app.services.ops_permissions import require_ops_permission
from app.services.time_utils import as_utc, utc_now

router = APIRouter(prefix="/admin/alerts", tags=["告警与通知"])


def _parse_dt(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return as_utc(value)
    try:
        return as_utc(datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")))
    except ValueError:
        raise api_error(422, "INVALID_TIME", "时间参数必须是 ISO-8601 格式")


@router.get("")
def list_events(
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    rule_name: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    if status and status not in ("firing", "acknowledged", "resolved"):
        raise api_error(422, "INVALID_STATUS", "状态必须是 firing/acknowledged/resolved")
    if severity and severity not in ("P1", "P2", "P3"):
        raise api_error(422, "INVALID_SEVERITY", "级别必须是 P1/P2/P3")
    query = select(OpsAlertEvent).order_by(OpsAlertEvent.last_seen_at.desc()).limit(limit)
    if status:
        query = query.where(OpsAlertEvent.status == status)
    if severity:
        query = query.where(OpsAlertEvent.severity == severity)
    if rule_name:
        query = query.where(OpsAlertEvent.rule_name == rule_name)
    events = db.scalars(query).all()
    return {"items": [alert_engine.event_public(db, e, include_deliveries=True) for e in events]}


@router.get("/rules")
def list_rules(
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    alert_engine.ensure_default_rules(db)
    rules = db.scalars(select(OpsAlertRule).order_by(OpsAlertRule.id)).all()
    return {"items": [alert_engine.rule_public(r) for r in rules]}


class RuleUpdateIn(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    severity: str | None = Field(default=None, pattern="^P[123]$")
    enabled: bool | None = None
    condition: dict | None = None
    recovery: dict | None = None
    recipients: list[str] | None = None
    impact: str | None = Field(default=None, max_length=255)


@router.put("/rules/{name}")
def update_rule(
    name: str,
    payload: RuleUpdateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:configure")),
):
    alert_engine.ensure_default_rules(db)
    rule = db.scalar(select(OpsAlertRule).where(OpsAlertRule.name == name))
    if rule is None:
        raise api_error(404, "RULE_NOT_FOUND", "告警规则不存在")
    if payload.condition is not None:
        cond = dict(payload.condition)
        if (cond.get("type") or "") not in alert_engine._EVALUATORS:
            raise api_error(422, "RULE_CONDITION_INVALID", "不支持的规则条件类型")
        rule.condition = cond
    if payload.recovery is not None:
        rule.recovery = dict(payload.recovery)
    if payload.recipients is not None:
        if len(payload.recipients) > 20 or any(not isinstance(r, str) or len(r) > 60 for r in payload.recipients):
            raise api_error(422, "RULE_RECIPIENTS_INVALID", "接收人列表格式无效")
        rule.recipients = list(payload.recipients)
    if payload.severity is not None:
        rule.severity = payload.severity
    if payload.enabled is not None:
        rule.enabled = payload.enabled
    if payload.title is not None:
        rule.title = payload.title
    if payload.impact is not None:
        rule.impact = payload.impact
    rule.version = int(rule.version or 1) + 1
    rule.updated_by_id = current_user.id
    db.add(AuditEvent(
        actor_id=current_user.id, action="ops.alert_rule.update", target_type="ops_alert_rule",
        target_id=name, reason="更新告警规则",
        changes={"version": rule.version, "severity": rule.severity, "enabled": rule.enabled},
    ))
    db.commit()
    db.refresh(rule)
    return alert_engine.rule_public(rule)


class AckIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.post("/{event_id}/acknowledge")
def acknowledge_event(
    event_id: int,
    payload: AckIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:ack")),
):
    event = alert_engine.acknowledge_event(
        db, event_id=event_id, actor=current_user, reason=payload.reason or "",
    )
    return alert_engine.event_public(db, event, include_deliveries=True)


class ResolveIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/{event_id}/resolve")
def resolve_event(
    event_id: int,
    payload: ResolveIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:ack")),
):
    event = alert_engine.resolve_event_manual(
        db, event_id=event_id, actor=current_user, reason=payload.reason,
    )
    return alert_engine.event_public(db, event, include_deliveries=True)


@router.get("/silences")
def list_silences(
    include_cancelled: bool = Query(default=False),
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    query = select(OpsAlertSilence).order_by(OpsAlertSilence.id.desc()).limit(200)
    if not include_cancelled:
        query = query.where(OpsAlertSilence.cancelled_at.is_(None))
    rows = db.scalars(query).all()
    return {"items": [alert_engine.active_silence_public(s) for s in rows]}


class SilenceIn(BaseModel):
    reason: str = Field(min_length=1, max_length=255)
    rule_name: str | None = Field(default=None, max_length=80)
    scope_type: str | None = Field(default=None, max_length=30)
    scope_id: str | None = Field(default=None, max_length=80)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=1, le=10080)


@router.post("/silences", status_code=201)
def create_silence(
    payload: SilenceIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:ack")),
):
    now = utc_now()
    starts = _parse_dt(payload.starts_at) or now
    ends = _parse_dt(payload.ends_at)
    if ends is None:
        ends = starts + timedelta(minutes=int(payload.duration_minutes or 30))
    silence = alert_engine.create_silence(
        db, actor=current_user, rule_name=payload.rule_name,
        scope_type=payload.scope_type, scope_id=payload.scope_id,
        starts_at=starts, ends_at=ends, reason=payload.reason,
    )
    return alert_engine.active_silence_public(silence)


@router.delete("/silences/{silence_id}")
def cancel_silence(
    silence_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:ack")),
):
    silence = alert_engine.cancel_silence(db, silence_id=silence_id, actor=current_user)
    return alert_engine.active_silence_public(silence)


@router.get("/channels")
def list_channels(
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    rows = db.scalars(select(OpsNotificationChannel).order_by(OpsNotificationChannel.id)).all()
    return {"items": [alert_notifier.channel_public(c) for c in rows]}


class ChannelIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str
    enabled: bool = True
    min_severity: str = Field(default="P2", pattern="^P[123]$")
    config: dict = Field(default_factory=dict)


@router.post("/channels", status_code=201)
def create_channel(
    payload: ChannelIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:configure")),
):
    alert_notifier.validate_channel_config(payload.kind, payload.config)
    if db.scalar(select(OpsNotificationChannel.id).where(OpsNotificationChannel.name == payload.name)):
        raise api_error(409, "CHANNEL_NAME_CONFLICT", "渠道名称已存在")
    channel = OpsNotificationChannel(
        name=payload.name, kind=payload.kind, enabled=payload.enabled,
        min_severity=payload.min_severity, config=payload.config,
        version=1, updated_by_id=current_user.id,
    )
    db.add(channel)
    db.add(AuditEvent(
        actor_id=current_user.id, action="ops.notification_channel.create",
        target_type="ops_notification_channel", target_id=payload.name,
        reason="创建通知渠道", changes={"kind": payload.kind, "min_severity": payload.min_severity},
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, "CHANNEL_NAME_CONFLICT", "渠道名称已存在")
    db.refresh(channel)
    return alert_notifier.channel_public(channel)


@router.put("/channels/{channel_id}")
def update_channel(
    channel_id: int,
    payload: ChannelIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:configure")),
):
    channel = db.get(OpsNotificationChannel, channel_id)
    if channel is None:
        raise api_error(404, "CHANNEL_NOT_FOUND", "通知渠道不存在")
    alert_notifier.validate_channel_config(payload.kind, payload.config)
    duplicate = db.scalar(select(OpsNotificationChannel.id).where(
        OpsNotificationChannel.name == payload.name, OpsNotificationChannel.id != channel_id))
    if duplicate is not None:
        raise api_error(409, "CHANNEL_NAME_CONFLICT", "渠道名称已存在")
    channel.name = payload.name
    channel.kind = payload.kind
    channel.enabled = payload.enabled
    channel.min_severity = payload.min_severity
    channel.config = payload.config
    channel.version = int(channel.version or 1) + 1
    channel.updated_by_id = current_user.id
    db.add(AuditEvent(
        actor_id=current_user.id, action="ops.notification_channel.update",
        target_type="ops_notification_channel", target_id=str(channel.id),
        reason="更新通知渠道", changes={"kind": channel.kind, "enabled": channel.enabled},
    ))
    db.commit()
    db.refresh(channel)
    return alert_notifier.channel_public(channel)


@router.delete("/channels/{channel_id}")
def disable_channel(
    channel_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("alerts:configure")),
):
    channel = db.get(OpsNotificationChannel, channel_id)
    if channel is None:
        raise api_error(404, "CHANNEL_NOT_FOUND", "通知渠道不存在")
    channel.enabled = False
    channel.version = int(channel.version or 1) + 1
    channel.updated_by_id = current_user.id
    db.add(AuditEvent(
        actor_id=current_user.id, action="ops.notification_channel.disable",
        target_type="ops_notification_channel", target_id=str(channel.id),
        reason="停用通知渠道",
    ))
    db.commit()
    return alert_notifier.channel_public(channel)


@router.get("/deliveries")
def list_deliveries(
    status: str | None = Query(default=None),
    event_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    query = select(OpsNotificationDelivery).order_by(OpsNotificationDelivery.id.desc()).limit(limit)
    if status:
        query = query.where(OpsNotificationDelivery.status == status)
    if event_id is not None:
        query = query.where(OpsNotificationDelivery.event_id == event_id)
    rows = db.scalars(query).all()
    return {"items": [{
        "id": d.id, "event_id": d.event_id, "phase": d.phase, "channel_id": d.channel_id,
        "status": d.status, "attempts": d.attempts, "last_error": d.last_error,
        "next_attempt_at": as_utc(d.next_attempt_at).isoformat() if d.next_attempt_at else None,
        "sent_at": as_utc(d.sent_at).isoformat() if d.sent_at else None,
    } for d in rows]}


@router.post("/deliveries/process")
def process_deliveries(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("alerts:configure")),
):
    return alert_notifier.deliver_pending_notifications(db, settings)


class EvaluateIn(BaseModel):
    rule_names: list[str] | None = None


@router.post("/evaluate")
def evaluate_now(
    payload: EvaluateIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("alerts:configure")),
):
    stats = alert_engine.evaluate_alerts(db, settings, rule_names=payload.rule_names)
    delivery = alert_notifier.deliver_pending_notifications(db, settings)
    return {"evaluation": stats, "delivery": delivery}
