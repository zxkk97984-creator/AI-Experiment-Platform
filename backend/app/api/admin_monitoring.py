"""Admin monitoring API (plan 01 + shared 02/04/06/07 views)."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import PlainTextResponse
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db, get_redis_client, require_roles
from app.errors import api_error
from app.models import (
    OpsAlertEvent, OpsBackupHeartbeat, OpsExamSaveEvent, OpsInfraSample,
    OpsMetricBucket, SchedulerLease, User,
)
from app.security import decode_token
from app.services import monitoring_service
from app.services.instance_identity import get_instance_identity, public_config
from app.services.ops_permissions import permissions_for, require_ops_permission, set_user_grants
from app.services.time_utils import as_utc, utc_now

router = APIRouter(prefix="/admin/monitoring", tags=["运行监控中心"])
metrics_extra_router = APIRouter(tags=["运维指标"])

_optional_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def _parse_window(value: str | None, default: datetime) -> datetime:
    if not value:
        return default
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise api_error(422, "INVALID_TIME", "时间参数必须是 ISO-8601 格式")
    return as_utc(parsed)


@router.get("/overview")
def monitoring_overview(
    db: Session = Depends(get_db),
    redis_client=Depends(get_redis_client),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    now = utc_now()
    services = monitoring_service.build_service_status(db, redis_client, settings, now=now)
    queues = monitoring_service.build_queue_overview(db, redis_client, settings, now=now)
    infra = monitoring_service.latest_infra_overview(db, settings, now=now)
    open_alerts = int(db.scalar(
        select(func.count()).select_from(OpsAlertEvent).where(OpsAlertEvent.status.in_(("firing", "acknowledged")))
    ) or 0)
    p1_alerts = int(db.scalar(
        select(func.count()).select_from(OpsAlertEvent).where(
            OpsAlertEvent.status.in_(("firing", "acknowledged")), OpsAlertEvent.severity == "P1")
    ) or 0)
    latest_backup = db.scalar(
        select(OpsBackupHeartbeat).order_by(OpsBackupHeartbeat.reported_at.desc()).limit(1)
    )
    return {
        "generated_at": now.isoformat(),
        "identity": services["identity"],
        "config_digest": services["config_digest"],
        "maintenance": services["maintenance"],
        "service_summary": services["summary"],
        "degraded_services": [
            {"key": s["key"], "label": s["label"], "state": s["state"], "reason": s["reason"]}
            for s in services["services"] if s["state"] in ("degraded", "unavailable")
        ],
        "services": services["services"],
        "queues": queues["summary"],
        "queue_items": [
            {k: q[k] for k in ("workload", "label", "status", "pending", "running", "failed",
                               "pending_review", "oldest_wait_seconds", "recent_completed_at")}
            | {"online_replicas": q["worker"]["online_replicas"]}
            for q in queues["items"]
        ],
        "workers": {
            role: {"online_replicas": info["online_replicas"], "enabled": info["enabled"]}
            for role, info in queues["workers"].items()
        },
        "infra": [
            {k: item[k] for k in ("source", "status", "sample_state", "sampled_at",
                                  "last_valid_at", "reason")}
            for item in infra["items"]
        ],
        "collector": infra["collector"],
        "alerts": {"open": open_alerts, "p1_open": p1_alerts},
        "backup": {
            "latest_kind": latest_backup.kind if latest_backup else None,
            "latest_status": latest_backup.status if latest_backup else None,
            "latest_reported_at": as_utc(latest_backup.reported_at).isoformat() if latest_backup else None,
        } if latest_backup else None,
    }


@router.get("/services")
def monitoring_services(
    db: Session = Depends(get_db),
    redis_client=Depends(get_redis_client),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    status = monitoring_service.build_service_status(db, redis_client, settings)
    status["infra"] = monitoring_service.latest_infra_overview(db, settings)["items"]
    status["public_config"] = public_config(settings)
    return status


@router.get("/api-trends")
def monitoring_api_trends(
    from_ts: str | None = Query(default=None, alias="from"),
    to_ts: str | None = Query(default=None, alias="to"),
    version: str | None = Query(default=None, max_length=64),
    endpoint_group: str | None = Query(default=None, max_length=60),
    granularity: str = Query(default="auto"),
    instance_id: str | None = Query(default=None, max_length=120),
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    now = utc_now()
    to_dt = _parse_window(to_ts, now)
    from_dt = _parse_window(from_ts, to_dt - timedelta(hours=6))
    return monitoring_service.query_api_trends(
        db, window_from=from_dt, window_to=to_dt, version=version,
        endpoint_group=endpoint_group, granularity=granularity,
        instance_id=instance_id, now=now,
    )


@router.get("/infra")
def monitoring_infra(
    hours: int = Query(default=1, ge=1, le=168),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return {
        "latest": monitoring_service.latest_infra_overview(db, settings),
        "history": monitoring_service.query_infra_history(db, hours=hours, settings=settings),
    }


@router.get("/queues")
def monitoring_queues(
    db: Session = Depends(get_db),
    redis_client=Depends(get_redis_client),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return monitoring_service.build_queue_overview(db, redis_client, settings)


@router.get("/lab-resources")
def monitoring_lab_resources(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return monitoring_service.build_lab_resource_overview(db, settings)


@router.get("/trace")
def monitoring_trace(
    request_id: str = Query(min_length=1, max_length=80),
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return monitoring_service.trace_request(db, request_id)


@router.get("/exams")
def monitoring_exams(
    offering_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("monitoring:view")),
):
    from app.services.exam_assurance_service import list_exam_assurance

    return list_exam_assurance(db, actor=current_user, offering_id=offering_id, status=status)


@router.get("/exams/{exam_id}")
def monitoring_exam_detail(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("monitoring:view")),
):
    from app.services.exam_assurance_service import exam_assurance_detail

    return exam_assurance_detail(db, actor=current_user, exam_id=exam_id)


@router.get("/ai-overview")
def monitoring_ai_overview(
    hours: int = Query(default=24, ge=1, le=720),
    module: str | None = Query(default=None, max_length=40),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    from app.services.ai_accounting_service import ai_overview

    return ai_overview(db, settings=settings, hours=hours, module=module)


class BackupHeartbeatIn(BaseModel):
    batch_id: str = Field(min_length=1, max_length=80)
    kind: str = Field(pattern="^(generate|offsite|verify|restore)$")
    recovery_point_id: str | None = Field(default=None, max_length=80)
    status: str = Field(default="ok", pattern="^(ok|failed|stale)$")
    manifest_digest: str | None = Field(default=None, max_length=64)
    summary: dict = Field(default_factory=dict)
    reported_at: datetime | None = None


def _require_report_or_admin(
    token: str | None = Depends(_optional_oauth2),
    x_ops_report_token: str | None = Header(default=None, alias="X-Ops-Report-Token"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    configured = settings.ops_report_token.get_secret_value().strip()
    if configured and x_ops_report_token and secrets.compare_digest(x_ops_report_token, configured):
        return {"kind": "report"}
    if token:
        try:
            payload = decode_token(token, settings.secret_key, settings.algorithm)
        except ValueError:
            payload = None
        if payload and payload.get("type") == "access" and payload.get("sub"):
            user = db.get(User, int(payload["sub"]))
            if (user is not None and user.role == "admin" and user.status == "active"
                    and int(payload.get("sv", -1)) == user.session_version):
                return {"kind": "admin", "user": user}
    raise api_error(401, "UNAUTHORIZED", "需要受限上报令牌或管理员身份")


@router.post("/backup-heartbeats")
def post_backup_heartbeat(
    payload: BackupHeartbeatIn,
    identity=Depends(_require_report_or_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    reported = as_utc(payload.reported_at) or utc_now()
    instance_id = getattr(settings, "instance_id", "").strip() or "default"
    row = db.scalar(select(OpsBackupHeartbeat).where(
        OpsBackupHeartbeat.instance_id == instance_id,
        OpsBackupHeartbeat.batch_id == payload.batch_id,
    ))
    if row is None:
        row = OpsBackupHeartbeat(
            instance_id=instance_id, batch_id=payload.batch_id, kind=payload.kind,
            status=payload.status, reported_at=reported,
        )
        db.add(row)
    row.kind = payload.kind
    row.recovery_point_id = payload.recovery_point_id
    row.status = payload.status
    row.manifest_digest = payload.manifest_digest
    row.summary = payload.summary or {}
    row.reported_at = reported
    db.commit()
    db.refresh(row)
    return {
        "id": row.id, "instance_id": row.instance_id, "batch_id": row.batch_id,
        "kind": row.kind, "status": row.status, "reported_at": as_utc(row.reported_at).isoformat(),
    }


@router.get("/backup-heartbeats")
def list_backup_heartbeats(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    rows = db.scalars(
        select(OpsBackupHeartbeat).order_by(OpsBackupHeartbeat.reported_at.desc()).limit(limit)
    ).all()
    now = utc_now()
    stale_after = int(getattr(settings, "alert_offsite_stale_seconds", 900) or 900)
    items = []
    for row in rows:
        reported = as_utc(row.reported_at)
        age = int((now - reported).total_seconds()) if reported else None
        items.append({
            "id": row.id, "instance_id": row.instance_id, "batch_id": row.batch_id,
            "kind": row.kind, "status": row.status,
            "recovery_point_id": row.recovery_point_id,
            "manifest_digest": row.manifest_digest, "summary": row.summary or {},
            "reported_at": reported.isoformat() if reported else None,
            "age_seconds": age,
            "stale": age is not None and age > stale_after,
        })
    latest_by_kind = {}
    for item in items:
        latest_by_kind.setdefault(item["kind"], item)
    return {"items": items, "latest_by_kind": latest_by_kind, "stale_after_seconds": stale_after}


@router.get("/permissions")
def my_ops_permissions(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("monitoring:view")),
):
    from app.services.ops_permissions import OPS_PERMISSION_LABELS

    return {
        "permissions": sorted(permissions_for(current_user, db)),
        "labels": OPS_PERMISSION_LABELS,
    }


class GrantUpdateIn(BaseModel):
    permissions: list[str] = Field(default_factory=list)


@router.put("/permissions/{user_id}")
def update_ops_permissions(
    user_id: int,
    payload: GrantUpdateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("governance:configure")),
):
    granted = set_user_grants(db, user_id=user_id, permissions=payload.permissions, actor=current_user)
    return {"user_id": user_id, "permissions": granted}


def _prometheus_guard(
    authorization: str | None = Header(default=None),
    x_prometheus_token: str | None = Header(default=None, alias="X-Prometheus-Token"),
    settings: Settings = Depends(get_settings),
):
    if not getattr(settings, "monitoring_prometheus_enabled", False):
        raise api_error(404, "NOT_FOUND", "Prometheus 指标接口未启用")
    expected = settings.monitoring_prometheus_token.get_secret_value().strip()
    provided = (x_prometheus_token or "").strip()
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not expected or not provided or not secrets.compare_digest(provided, expected):
        raise api_error(403, "FORBIDDEN", "Prometheus 读取凭据无效")
    return True


@metrics_extra_router.get("/metrics/prometheus", response_class=PlainTextResponse)
def metrics_prometheus(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _=Depends(_prometheus_guard),
):
    """Optional Prometheus exposition endpoint (disabled by default)."""
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
    rows = db.scalars(
        select(OpsMetricBucket).where(
            OpsMetricBucket.granularity == "minute", OpsMetricBucket.window_start >= since,
        )
    ).all()
    lines = [
        "# HELP dai_http_requests_total Requests in the last 5 minutes.",
        "# TYPE dai_http_requests_total counter",
    ]
    grouped: dict[tuple[str, str], int] = {}
    errors: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (row.endpoint_group, row.version)
        grouped[key] = grouped.get(key, 0) + int(row.requests or 0)
        errors[key] = errors.get(key, 0) + int(row.client_errors or 0) + int(row.server_errors or 0)
    for (group, version), count in sorted(grouped.items()):
        lines.append(f'dai_http_requests_total{{endpoint_group="{group}",version="{version}"}} {count}')
        lines.append(f'dai_http_errors_total{{endpoint_group="{group}",version="{version}"}} {errors[(group, version)]}')
    # Worker heartbeat ages
    from app.services.worker_heartbeat import WORKER_ROLES, latest_worker_heartbeats

    workers = latest_worker_heartbeats(db, settings)
    lines.append("# TYPE dai_worker_online_replicas gauge")
    for role in WORKER_ROLES:
        info = workers.get(role, {})
        lines.append(f'dai_worker_online_replicas{{role="{role}"}} {int(info.get("online_replicas") or 0)}')
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")

@metrics_extra_router.get("/health/ops")
def ops_probe_health(
    x_ops_report_token: str | None = Header(default=None, alias="X-Ops-Report-Token"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """独立站外探测使用的受限健康视图（不暴露版本、队列或诊断详情）。"""
    configured = settings.ops_report_token.get_secret_value().strip()
    if not configured:
        raise api_error(404, "NOT_FOUND", "未配置站外探测读取凭据")
    if not x_ops_report_token or not secrets.compare_digest(x_ops_report_token, configured):
        raise api_error(403, "FORBIDDEN", "探测凭据无效")
    now = utc_now()
    stale_after = int(getattr(settings, "monitoring_stale_seconds", 180) or 180)
    collector = db.scalar(
        select(OpsInfraSample).where(OpsInfraSample.source == "collector")
        .order_by(OpsInfraSample.sampled_at.desc()).limit(1)
    )
    lease = db.scalar(select(SchedulerLease).where(SchedulerLease.task_name == "alert-evaluation"))
    collector_at = as_utc(collector.sampled_at) if collector else None
    evaluator_at = as_utc(lease.heartbeat_at) if lease else None
    collector_age = int((now - collector_at).total_seconds()) if collector_at else None
    evaluator_age = int((now - evaluator_at).total_seconds()) if evaluator_at else None
    collector_ok = bool(collector and collector.status == "ok" and collector_age is not None and collector_age <= stale_after)
    evaluator_ok = bool(evaluator_age is not None and evaluator_age <= max(stale_after, 120))
    return {
        "status": "ok" if (collector_ok and evaluator_ok) else "degraded",
        "checked_at": now.isoformat(),
        "collector": {"healthy": collector_ok, "last_ok_at": collector_at.isoformat() if collector_at else None,
                      "age_seconds": collector_age, "stale_after_seconds": stale_after},
        "evaluator": {"healthy": evaluator_ok, "last_evaluated_at": evaluator_at.isoformat() if evaluator_at else None,
                      "age_seconds": evaluator_age},
    }
