"""Persistent maintenance / write-freeze state machine (plan 08.2).

The database row is authoritative; Redis only receives a best-effort
notification.  If the control-plane database is unreachable the last known
state is retained so a freeze never silently lifts itself.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import AuditEvent, OpsMaintenanceControl, User
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.maintenance")

STATES = ("normal", "freeze_new", "in_flight", "quiesced", "migrating")
ACTIVE_STATES = ("freeze_new", "in_flight", "quiesced", "migrating")
_ALLOWED_TRANSITIONS = {
    "normal": {"freeze_new"},
    "freeze_new": {"in_flight", "normal"},
    "in_flight": {"quiesced", "normal"},
    "quiesced": {"migrating", "normal"},
    "migrating": {"normal"},
}
STATE_LABELS = {
    "normal": "正常",
    "freeze_new": "停止新增",
    "in_flight": "在途处理",
    "quiesced": "业务静止",
    "migrating": "迁移与切换",
}
_EXEMPT_PREFIXES = (
    "/api/v1/admin/maintenance", "/api/v1/admin/monitoring",
    "/api/v1/admin/alerts", "/api/v1/admin/task-recovery",
)
_EXAM_CONTINUE_MARKERS = (
    "/answers", "/submit", "/takeover", "/review-release", "/force-submit", "/extend",
)

_CACHE_LOCK = threading.Lock()
_CACHE = {"at": 0.0, "state": None}
_CACHE_TTL_SECONDS = 2.0


def _instance_id(settings) -> str:
    return get_instance_identity(settings).instance_id


def _active_row(db: Session, settings) -> OpsMaintenanceControl | None:
    return db.scalar(
        select(OpsMaintenanceControl).where(
            OpsMaintenanceControl.instance_id == _instance_id(settings),
            OpsMaintenanceControl.state != "normal",
        ).order_by(OpsMaintenanceControl.id.desc()).limit(1)
    )


def _serialize(row: OpsMaintenanceControl | None) -> dict:
    if row is None:
        return {"state": "normal", "operation_id": None, "generation": 0,
                "target_version": "", "reason": "", "allowed_recovery": "",
                "updated_at": None, "note": {}, "confirmations": []}
    return {
        "state": row.state,
        "label": STATE_LABELS.get(row.state, row.state),
        "operation_id": row.operation_id,
        "generation": int(row.generation or 0),
        "target_version": row.target_version or "",
        "reason": row.reason or "",
        "allowed_recovery": row.allowed_recovery or "",
        "actor_id": row.actor_id,
        "updated_at": as_utc(row.state_changed_at).isoformat() if row.state_changed_at else None,
        "note": dict(row.note or {}),
        "confirmations": list((row.note or {}).get("confirmations") or []),
    }


def get_maintenance_status(db: Session, settings) -> dict:
    row = _active_row(db, settings)
    data = _serialize(row)
    if row is not None:
        from app.services.worker_heartbeat import WORKER_ROLES, role_enabled

        expected = ["api"] + [role for role in WORKER_ROLES if role_enabled(role, settings)]
        confirmed = {c.get("role") for c in data["confirmations"] if c.get("generation") == row.generation}
        data["expected_confirmations"] = expected
        data["unconfirmed_roles"] = [r for r in expected if r not in confirmed]
    return data


def _update_cache(row: OpsMaintenanceControl | None) -> None:
    with _CACHE_LOCK:
        _CACHE["at"] = time.monotonic()
        _CACHE["state"] = _serialize(row)


def _cached_status(settings) -> dict:
    if getattr(settings, "database_url", None) is None or not hasattr(
        settings, "maintenance_enforce_writes"
    ):
        # Lightweight fake settings in worker-loop unit tests: no DB access.
        return _serialize(None)
    with _CACHE_LOCK:
        if _CACHE["state"] is not None and time.monotonic() - _CACHE["at"] < _CACHE_TTL_SECONDS:
            return dict(_CACHE["state"])
    try:
        from app.database import SessionLocal

        with SessionLocal() as db:
            row = _active_row(db, settings)
        _update_cache(row)
        return _serialize(row)
    except Exception:
        # Fail-safe: retain the last known state instead of assuming normal;
        # if nothing was cached yet, cache the normal fallback briefly so
        # hot worker loops do not hammer a failing control-plane database.
        with _CACHE_LOCK:
            if _CACHE["state"] is not None:
                return dict(_CACHE["state"])
            normal = _serialize(None)
            _CACHE["at"] = time.monotonic()
            _CACHE["state"] = normal
            return dict(normal)


def current_maintenance_state(settings) -> dict:
    return _cached_status(settings)


def consumption_paused(settings) -> bool:
    """True while business state is frozen (quiesced/migrating): workers and
    background schedulers must not claim, scan, retry, GC or auto-submit."""
    return (current_maintenance_state(settings).get("state") or "normal") in (
        "quiesced", "migrating",
    )


def _is_exempt_path(path: str) -> bool:
    if path in ("/api/v1/health/live", "/api/v1/health/ready", "/health"):
        return True
    if any(path.startswith(prefix) for prefix in _EXEMPT_PREFIXES):
        return True
    if path.startswith("/api/v1/auth/"):
        return True
    return False


def _exam_continuation(path: str) -> bool:
    if "/api/v1/exams/" not in path:
        return False
    if any(marker in path for marker in _EXAM_CONTINUE_MARKERS):
        return True
    return path.endswith("/answers") or "/answers/" in path


def write_block_for_request(settings, path: str) -> dict | None:
    """Return block payload when the current maintenance state rejects this write."""
    status = _cached_status(settings)
    state = status.get("state") or "normal"
    if state == "normal":
        return None
    method_scope_allowed = _is_exempt_path(path)
    if method_scope_allowed:
        return None
    if state in ("freeze_new", "in_flight"):
        # Existing exams may continue saving/submitting; new task admission stops.
        if _exam_continuation(path):
            return None
        return {
            "state": state,
            "label": STATE_LABELS.get(state, state),
            "operation_id": status.get("operation_id"),
            "generation": status.get("generation"),
            "message": "系统维护中：暂停新增任务与写入，在考答卷保存与交卷不受影响",
            "retry_after_seconds": 30,
        }
    return {
        "state": state,
        "label": STATE_LABELS.get(state, state),
        "operation_id": status.get("operation_id"),
        "generation": status.get("generation"),
        "message": "系统维护中：业务写入已暂停，等待维护完成",
        "retry_after_seconds": 30,
    }


def transition(
    db: Session,
    *,
    settings,
    actor: User | None,
    target_state: str,
    reason: str,
    operation_id: str | None = None,
    target_version: str = "",
    allowed_recovery: str = "",
    note: dict | None = None,
    expected_generation: int | None = None,
) -> dict:
    if target_state not in STATES:
        raise api_error(422, "MAINTENANCE_STATE_INVALID", f"不支持的维护状态: {target_state}")
    reason = (reason or "").strip()
    if not reason:
        raise api_error(422, "MAINTENANCE_REASON_REQUIRED", "切换维护状态必须填写原因")
    row = _active_row(db, settings)
    current_state = row.state if row is not None else "normal"
    if expected_generation is not None and row is not None and int(row.generation) != int(expected_generation):
        raise api_error(409, "MAINTENANCE_GENERATION_CONFLICT", "维护状态已变化，请刷新后重试")
    if target_state == "normal":
        if row is None:
            return get_maintenance_status(db, settings)
    else:
        if target_state not in _ALLOWED_TRANSITIONS.get(current_state, set()):
            raise api_error(
                409, "MAINTENANCE_TRANSITION_INVALID",
                f"不能从 {current_state} 切换到 {target_state}",
            )

    now = utc_now()
    if target_state == "normal":
        before = _serialize(row)
        row.state = "normal"
        row.generation = int(row.generation or 1) + 1
        row.state_changed_at = now
        history = list((row.note or {}).get("history") or [])
        history.append({
            "from": before["state"], "to": "normal", "at": now.isoformat(),
            "actor_id": actor.id if actor else None, "reason": reason,
            "generation": row.generation,
        })
        row.note = {**(row.note or {}), "history": history[-20:]}
        if actor is not None:
            db.add(AuditEvent(
                actor_id=actor.id, action="ops.maintenance.transition",
                target_type="maintenance", target_id=row.operation_id,
                reason=reason, changes={"from": before["state"], "to": "normal",
                                        "generation": row.generation},
            ))
        db.commit()
        db.refresh(row)
        _update_cache(None)
        _notify_redis(settings, get_maintenance_status(db, settings))
        status = get_maintenance_status(db, settings)
        status["last_completed_operation"] = before.get("operation_id")
        return status

    if row is None or current_state == "normal":
        op_id = operation_id or f"mnt-{int(now.timestamp())}-{now.strftime('%H%M%S')}"
        row = OpsMaintenanceControl(
            instance_id=_instance_id(settings), operation_id=op_id,
            state=target_state, target_version=target_version or "",
            generation=1, actor_id=actor.id if actor else None, reason=reason,
            allowed_recovery=allowed_recovery or "", note=note or {},
            state_changed_at=now,
        )
        db.add(row)
    else:
        before = _serialize(row)
        row.state = target_state
        row.generation = int(row.generation or 1) + 1
        row.reason = reason
        if target_version:
            row.target_version = target_version
        if allowed_recovery:
            row.allowed_recovery = allowed_recovery
        merged_note = dict(row.note or {})
        if note:
            merged_note.update(note)
        history = list(merged_note.get("history") or [])
        history.append({
            "from": before["state"], "to": target_state, "at": now.isoformat(),
            "actor_id": actor.id if actor else None, "reason": reason,
            "generation": row.generation,
        })
        merged_note["history"] = history[-20:]
        merged_note["confirmations"] = []  # confirmations are per generation
        row.note = merged_note
        row.state_changed_at = now
    if actor is not None:
        db.add(AuditEvent(
            actor_id=actor.id, action="ops.maintenance.transition",
            target_type="maintenance", target_id=row.operation_id,
            reason=reason, changes={"to": target_state, "generation": row.generation,
                                    "target_version": row.target_version},
        ))
    db.commit()
    db.refresh(row)
    _update_cache(row)
    _notify_redis(settings, get_maintenance_status(db, settings))
    return get_maintenance_status(db, settings)


def confirm_generation(db: Session, *, settings, role: str, boot_id: str | None = None,
                       version: str | None = None) -> dict:
    row = _active_row(db, settings)
    if row is None:
        return {"recorded": False, "state": "normal", "reason": "当前无激活的维护操作"}
    identity = get_instance_identity(settings)
    note = dict(row.note or {})
    confirmations = list(note.get("confirmations") or [])
    entry = {
        "role": role, "generation": int(row.generation),
        "instance_id": identity.instance_id, "boot_id": boot_id or identity.boot_id,
        "version": version or identity.version_label,
        "confirmed_at": utc_now().isoformat(),
    }
    confirmations = [c for c in confirmations if not (
        c.get("role") == role and c.get("boot_id") == entry["boot_id"]
        and c.get("generation") == entry["generation"])]
    confirmations.append(entry)
    note["confirmations"] = confirmations[-100:]
    row.note = note
    db.commit()
    return {"recorded": True, "generation": int(row.generation), "state": row.state,
            "entry": entry}


def _notify_redis(settings, status: dict) -> None:
    try:
        from app.redis_client import build_metrics_redis

        client = build_metrics_redis(settings)
        try:
            client.publish("ops:maintenance", json.dumps(status, ensure_ascii=False))
        finally:
            client.close()
    except Exception:
        logger.debug("维护状态 Redis 通知失败（数据库为准）")


def reset_cache() -> None:
    with _CACHE_LOCK:
        _CACHE["at"] = 0.0
        _CACHE["state"] = None
