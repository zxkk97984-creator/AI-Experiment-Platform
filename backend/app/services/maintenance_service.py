"""Persistent maintenance / write-freeze state machine (plan 08.2).

The database row is authoritative; Redis only receives a best-effort
notification.  If the control-plane database is unreachable the last known
state is retained so a freeze never silently lifts itself.  On a cold start
with no cached state the control plane fails closed (writes are kept blocked)
and the unavailable state is cached briefly so hot loops do not hammer a
failing database.
"""
from __future__ import annotations

import json
import logging
import posixpath
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import AuditEvent, OpsMaintenanceControl, User
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.maintenance")

STATES = ("normal", "freeze_new", "in_flight", "quiesced", "migrating")
ACTIVE_STATES = ("freeze_new", "in_flight", "quiesced", "migrating")
UNKNOWN_STATE = "unknown"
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
    UNKNOWN_STATE: "控制面不可用",
}
# Only operations-plane endpoints stay available during maintenance.  Each
# prefix must match a complete path segment; task recovery is intentionally
# excluded because its execute action mutates business task state.
_EXEMPT_PREFIXES = (
    "/api/v1/admin/maintenance", "/api/v1/admin/monitoring",
    "/api/v1/admin/alerts",
)
_EXEMPT_AUTH_PATHS = frozenset({
    "/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/logout",
    "/api/v1/auth/me",
})
# Task recovery preview is read-only; execute is a business write and is not
# exempt.
_EXEMPT_EXACT_PATHS = frozenset({
    "/api/v1/admin/task-recovery/preview",
})

# In-exam continuation paths allowed during freeze_new/in_flight.  Exact
# shapes avoid matching teacher grading writes such as
# /exams/{id}/grades/{sid}/answers/{aid}/score or the submissions/retry route
# (the old substring "/submit" also matched "/submissions").
_EXAM_CONTINUATION_PATTERNS = (
    re.compile(r"^/api/v1/exams/\d+/answers(?:/\d+)?$"),
    re.compile(r"^/api/v1/exams/\d+/submit$"),
    re.compile(r"^/api/v1/exams/\d+/takeover$"),
    re.compile(r"^/api/v1/exams/\d+/review-release$"),
    re.compile(r"^/api/v1/exams/\d+/submissions/\d+/(?:extend|force-submit)$"),
)

_CACHE_LOCK = threading.Lock()
_CACHE = {"key": None, "at": 0.0, "state": None}
_CACHE_TTL_SECONDS = 2.0
_WRITE_LOCK = threading.RLock()
_SESSION_FACTORIES_LOCK = threading.Lock()
_SESSION_FACTORIES: dict[str, object] = {}
_SESSION_FACTORIES_MAX = 8


def _instance_id(settings) -> str:
    return get_instance_identity(settings).instance_id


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


def _serialize_normal(latest: OpsMaintenanceControl | None) -> dict:
    data = _serialize(None)
    if latest is not None:
        data["generation"] = int(latest.generation or 0)
    return data


def _unavailable_status() -> dict:
    data = _serialize(None)
    data.update({
        "state": UNKNOWN_STATE,
        "label": STATE_LABELS[UNKNOWN_STATE],
        "generation": None,
        "reason": "维护控制面暂不可用，按停写保护处理",
        "control_plane_available": False,
        "retryable": True,
    })
    return data


def _active_row(db: Session, settings) -> OpsMaintenanceControl | None:
    return db.scalar(
        select(OpsMaintenanceControl).where(
            OpsMaintenanceControl.instance_id == _instance_id(settings),
            OpsMaintenanceControl.state != "normal",
        ).order_by(OpsMaintenanceControl.id.desc()).limit(1)
    )


def _latest_row(db: Session, settings) -> OpsMaintenanceControl | None:
    return db.scalar(
        select(OpsMaintenanceControl).where(
            OpsMaintenanceControl.instance_id == _instance_id(settings),
        ).order_by(OpsMaintenanceControl.id.desc()).limit(1)
    )


def get_maintenance_status(db: Session, settings) -> dict:
    row = _active_row(db, settings)
    if row is None:
        return _serialize_normal(_latest_row(db, settings))
    data = _serialize(row)
    from app.services.worker_heartbeat import WORKER_ROLES, role_enabled

    expected = ["api"] + [role for role in WORKER_ROLES if role_enabled(role, settings)]
    confirmed = {c.get("role") for c in data["confirmations"] if c.get("generation") == row.generation}
    data["expected_confirmations"] = expected
    data["unconfirmed_roles"] = [r for r in expected if r not in confirmed]
    return data


def _is_lightweight_settings(settings) -> bool:
    return getattr(settings, "database_url", None) is None or not hasattr(
        settings, "maintenance_enforce_writes"
    )


def _canonical_db_url(raw_url) -> str:
    text = str(raw_url or "")
    if not text:
        return ""
    try:
        return str(make_url(text))
    except Exception:
        return text


def _factory_key(session_factory) -> str | None:
    if session_factory is None:
        return None
    kw = getattr(session_factory, "kw", None)
    if isinstance(kw, dict):
        bind = kw.get("bind")
        if bind is not None and getattr(bind, "url", None) is not None:
            return str(bind.url)
    return f"factory:{id(session_factory)}"


def _cache_key(settings, session_factory=None):
    db_key = _factory_key(session_factory) or _canonical_db_url(
        getattr(settings, "database_url", "")
    )
    return (db_key, _instance_id(settings))


def _set_cache(settings, status: dict, *, session_factory=None) -> None:
    with _CACHE_LOCK:
        _CACHE["key"] = _cache_key(settings, session_factory=session_factory)
        _CACHE["at"] = time.monotonic()
        _CACHE["state"] = status


def _update_cache(settings, row: OpsMaintenanceControl | None) -> None:
    _set_cache(settings, _serialize(row))


def _session_factory_for(settings):
    """Return a session factory bound to ``settings.database_url``.

    Production shares the global ``SessionLocal``; tests or embedded apps may
    hand in another Settings instance whose URL differs from the process
    default.  Tests also patch ``app.database.SessionLocal`` directly, so a
    non-sessionmaker or rebound factory is respected as an explicit override.
    """
    url = getattr(settings, "database_url", None)
    if not url:
        return None
    from app import database

    candidate = getattr(database, "SessionLocal", None)
    if candidate is not None:
        kw = getattr(candidate, "kw", None)
        if not isinstance(kw, dict):
            # Monkeypatched callable/factory used by tests for fault injection.
            return candidate
        try:
            bind = kw.get("bind")
            if bind is not None:
                if bind.url == make_url(str(url)):
                    return candidate
                global_engine = getattr(database, "engine", None)
                if global_engine is not None and bind.url != global_engine.url:
                    # SessionLocal was rebound to a dedicated engine.
                    return candidate
        except Exception:
            return candidate

    key = str(url)
    with _SESSION_FACTORIES_LOCK:
        factory = _SESSION_FACTORIES.get(key)
        if factory is not None:
            return factory
        from app.database import create_engine_from_url, sessionmaker_for_engine

        try:
            engine = create_engine_from_url(key, settings=settings)
        except Exception:
            engine = create_engine_from_url(key)
        factory = sessionmaker_for_engine(engine)
        if len(_SESSION_FACTORIES) >= _SESSION_FACTORIES_MAX:
            old_key = next(iter(_SESSION_FACTORIES))
            old_factory = _SESSION_FACTORIES.pop(old_key)
            try:
                old_factory.kw.get("bind").dispose()
            except Exception:
                pass
        _SESSION_FACTORIES[key] = factory
        return factory


def _cached_status(settings, *, session_factory=None) -> dict:
    if _is_lightweight_settings(settings):
        # Lightweight fake settings in worker-loop unit tests: no DB access.
        return _serialize(None)
    key = _cache_key(settings, session_factory=session_factory)
    with _CACHE_LOCK:
        if (_CACHE["key"] == key and _CACHE["state"] is not None
                and time.monotonic() - _CACHE["at"] < _CACHE_TTL_SECONDS):
            return dict(_CACHE["state"])
    try:
        factory = session_factory if session_factory is not None else _session_factory_for(settings)
        if factory is None:
            return _serialize(None)
        with factory() as db:
            row = _active_row(db, settings)
            status = _serialize(row) if row is not None else _serialize_normal(
                _latest_row(db, settings)
            )
        _set_cache(settings, status, session_factory=session_factory)
        return dict(status)
    except Exception:
        # Fail-safe: retain the last known state instead of assuming normal;
        # if nothing was cached yet, cache an unavailable state briefly so
        # hot worker loops do not hammer a failing control-plane database and
        # writes stay blocked until the control plane recovers.
        with _CACHE_LOCK:
            if _CACHE["key"] == key and _CACHE["state"] is not None:
                _CACHE["at"] = time.monotonic()
                return dict(_CACHE["state"])
            unavailable = _unavailable_status()
            _CACHE["key"] = key
            _CACHE["at"] = time.monotonic()
            _CACHE["state"] = unavailable
            return dict(unavailable)


def current_maintenance_state(
    settings=None, *, db: Session | None = None, session_factory=None,
) -> dict:
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if db is not None:
        try:
            row = _active_row(db, settings)
            if row is not None:
                return _serialize(row)
            return _serialize_normal(_latest_row(db, settings))
        except Exception:
            return _cached_status(settings, session_factory=session_factory)
    return _cached_status(settings, session_factory=session_factory)


def maintenance_active(
    settings=None, *, db: Session | None = None, session_factory=None,
) -> bool:
    """True while any maintenance state (or control-plane failure) is active."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if getattr(settings, "maintenance_enforce_writes", True) is False:
        return False
    state = (
        current_maintenance_state(
            settings, db=db, session_factory=session_factory
        ).get("state") or "normal"
    )
    return state != "normal"


def consumption_paused(
    settings=None, *, db: Session | None = None, session_factory=None,
) -> bool:
    """True while business state is frozen (quiesced/migrating): workers and
    background schedulers must not claim, scan, retry, GC or auto-submit."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if getattr(settings, "maintenance_enforce_writes", True) is False:
        return False
    return (
        current_maintenance_state(
            settings, db=db, session_factory=session_factory
        ).get("state") or "normal"
    ) in (
        "quiesced", "migrating", UNKNOWN_STATE,
    )


def _normalized_path(path: str) -> str:
    raw = unquote((path or "").split("?", 1)[0] or "/")
    normalized = posixpath.normpath(raw)
    normalized = re.sub(r"/+", "/", normalized)
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    return normalized.rstrip("/") or "/"


def _is_exempt_path(path: str) -> bool:
    normalized = _normalized_path(path)
    if normalized in ("/api/v1/health/live", "/api/v1/health/ready", "/health"):
        return True
    if normalized in _EXEMPT_AUTH_PATHS or normalized in _EXEMPT_EXACT_PATHS:
        return True
    for prefix in _EXEMPT_PREFIXES:
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return True
    return False


def _exam_continuation(path: str) -> bool:
    normalized = _normalized_path(path)
    return any(pattern.fullmatch(normalized) for pattern in _EXAM_CONTINUATION_PATTERNS)


def write_block_for_request(settings, path: str) -> dict | None:
    """Return block payload when the current maintenance state rejects this write."""
    if getattr(settings, "maintenance_enforce_writes", True) is False:
        return None
    if _is_exempt_path(path):
        return None
    status = _cached_status(settings)
    state = status.get("state") or "normal"
    if state == "normal":
        return None
    if state in ("freeze_new", "in_flight") and _exam_continuation(path):
        # Existing exams may continue saving/submitting; new task admission stops.
        return None
    if state in ("freeze_new", "in_flight"):
        message = "系统维护中：暂停新增任务与写入，在考答卷保存与交卷不受影响"
    elif state in ("quiesced", "migrating"):
        message = "系统维护中：业务写入已暂停，等待维护完成"
    else:
        message = "系统维护中：维护控制面暂不可用，暂停业务写入，请稍后重试"
    return {
        "state": state,
        "label": STATE_LABELS.get(state, state),
        "operation_id": status.get("operation_id"),
        "generation": status.get("generation"),
        "message": message,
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
    with _WRITE_LOCK:
        rows = list(db.scalars(
            select(OpsMaintenanceControl)
            .where(OpsMaintenanceControl.instance_id == _instance_id(settings))
            .order_by(OpsMaintenanceControl.id.asc())
            .with_for_update()
        ).all())
        active_rows = [item for item in rows if item.state != "normal"]
        row = active_rows[-1] if active_rows else None
        last_generation = max((int(item.generation or 0) for item in rows), default=0)
        current_state = row.state if row is not None else "normal"
        if expected_generation is not None:
            current_generation = int(row.generation or 0) if row is not None else last_generation
            if current_generation != int(expected_generation):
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
            row.generation = max(last_generation, int(row.generation or 0)) + 1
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
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise api_error(409, "MAINTENANCE_GENERATION_CONFLICT", "维护状态已变化，请刷新后重试")
            db.refresh(row)
            status = get_maintenance_status(db, settings)
            _set_cache(settings, _serialize_normal(row))
            _notify_redis(settings, status)
            status["last_completed_operation"] = before.get("operation_id")
            return status

        if row is None or current_state == "normal":
            op_id = operation_id or (
                f"mnt-{int(now.timestamp())}-{now.strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}"
            )
            initial_note = dict(note or {})
            # Confirmations must only come from confirm_generation, never from
            # client-supplied note content.
            initial_note["confirmations"] = []
            row = OpsMaintenanceControl(
                instance_id=_instance_id(settings), operation_id=op_id,
                state=target_state, target_version=target_version or "",
                generation=last_generation + 1 if last_generation else 1,
                actor_id=actor.id if actor else None, reason=reason,
                allowed_recovery=allowed_recovery or "", note=initial_note,
                state_changed_at=now,
            )
            db.add(row)
        else:
            before = _serialize(row)
            row.state = target_state
            row.generation = max(last_generation, int(row.generation or 0)) + 1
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
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise api_error(409, "MAINTENANCE_GENERATION_CONFLICT", "维护状态已变化，请刷新后重试")
        db.refresh(row)
        _update_cache(settings, row)
        status = get_maintenance_status(db, settings)
        _notify_redis(settings, status)
        return status


def confirm_generation(
    db: Session,
    *,
    settings,
    role: str,
    boot_id: str | None = None,
    version: str | None = None,
    expected_generation: int | None = None,
) -> dict:
    with _WRITE_LOCK:
        row = db.scalar(
            select(OpsMaintenanceControl).where(
                OpsMaintenanceControl.instance_id == _instance_id(settings),
                OpsMaintenanceControl.state != "normal",
            ).order_by(OpsMaintenanceControl.id.desc()).limit(1).with_for_update()
        )
        if row is None:
            return {"recorded": False, "state": "normal", "reason": "当前无激活的维护操作"}
        if expected_generation is not None and int(row.generation or 0) != int(expected_generation):
            raise api_error(409, "MAINTENANCE_GENERATION_CONFLICT", "维护状态已变化，请刷新后重试")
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
        _CACHE["key"] = None
        _CACHE["at"] = 0.0
        _CACHE["state"] = None
    with _SESSION_FACTORIES_LOCK:
        factories = list(_SESSION_FACTORIES.values())
        _SESSION_FACTORIES.clear()
    for factory in factories:
        try:
            factory.kw.get("bind").dispose()
        except Exception:
            pass
