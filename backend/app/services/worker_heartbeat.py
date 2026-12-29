"""Worker heartbeat reporting for operational monitoring (plan 01.1).

Each worker process reports a heartbeat keyed by deployment instance, role and
per-process boot id.  Heartbeats run in a daemon thread, separate from long
tasks, so a blocked task body does not stop liveness reporting.  Progress is
tracked separately from the heartbeat so monitoring can distinguish "alive and
busy" from "heartbeat alive but consumption stalled".
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from typing import Callable, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OpsWorkerHeartbeat
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.worker_heartbeat")

# 七个实际角色（六个 Worker 入口；Judge 与 AI 共享进程入口，Practice 入口含两队列）。
WORKER_ROLES: tuple[str, ...] = (
    "judge",
    "ai",
    "kernel",
    "lab",
    "practice",
    "account",
    "environment_builder",
)

WORKER_ROLE_LABELS: dict[str, str] = {
    "judge": "作业/考试判题 Worker",
    "ai": "正式 AI 评分 Worker",
    "kernel": "Notebook 内核 Worker",
    "lab": "实验训练与评分 Worker",
    "practice": "自主练习 Worker",
    "account": "账号批处理 Worker",
    "environment_builder": "环境构建 Worker",
}

_WORKER_STATES = ("idle", "busy", "recovering", "stopped")


def role_enabled(role: str, settings) -> bool:
    """Whether a role is expected to be online for this deployment configuration."""
    if role == "ai":
        return bool(getattr(settings, "ai_enabled", False))
    if role in ("kernel", "lab"):
        return bool(getattr(settings, "lab_enabled", True))
    return True


def heartbeat_interval_seconds(settings) -> int:
    return max(1, int(getattr(settings, "worker_heartbeat_interval_seconds", 10) or 10))


def heartbeat_ttl_seconds(settings) -> int:
    ttl = getattr(settings, "monitoring_worker_ttl_seconds", None)
    if ttl is None:
        ttl = getattr(settings, "worker_heartbeat_ttl_seconds", 30)
    return max(5, int(ttl or 30))


def stale_after_seconds(settings) -> int:
    """A worker heartbeat is considered offline after TTL or the 45s stall bound."""
    return max(heartbeat_ttl_seconds(settings), int(getattr(settings, "monitoring_worker_stall_seconds", 45) or 45))


def _apply_fields(row: OpsWorkerHeartbeat, *, identity, role, queues, state, active_tasks,
                  last_claim_at, last_progress_at, last_completed_at, now, stopped_at, detail):
    row.queues = list(queues or [])
    row.state = state if state in _WORKER_STATES else "idle"
    row.active_tasks = max(0, int(active_tasks or 0))
    row.heartbeat_at = now
    row.last_claim_at = last_claim_at
    row.last_progress_at = last_progress_at
    row.last_completed_at = last_completed_at
    row.stopped_at = stopped_at
    row.detail = dict(detail or {})


def write_worker_heartbeat(
    db: Session,
    *,
    role: str,
    queues: Iterable[str],
    settings,
    state: str = "idle",
    active_tasks: int = 0,
    last_claim_at: datetime | None = None,
    last_progress_at: datetime | None = None,
    last_completed_at: datetime | None = None,
    now: datetime | None = None,
    stopped_at: datetime | None = None,
    detail: dict | None = None,
) -> OpsWorkerHeartbeat:
    """Upsert one heartbeat row for (instance, role, boot).  Caller commits."""
    identity = get_instance_identity(settings)
    ts = as_utc(now) or utc_now()
    row = db.scalar(
        select(OpsWorkerHeartbeat).where(
            OpsWorkerHeartbeat.instance_id == identity.instance_id,
            OpsWorkerHeartbeat.role == role,
            OpsWorkerHeartbeat.boot_id == identity.boot_id,
        )
    )
    if row is None:
        row = OpsWorkerHeartbeat(
            instance_id=identity.instance_id,
            role=role,
            boot_id=identity.boot_id,
        )
        db.add(row)
    row.hostname = identity.hostname[:120]
    row.pid = os.getpid()
    row.app_version = identity.app_version[:64]
    row.git_sha = identity.git_sha[:64]
    _apply_fields(
        row, identity=identity, role=role, queues=queues, state=state,
        active_tasks=active_tasks, last_claim_at=as_utc(last_claim_at),
        last_progress_at=as_utc(last_progress_at),
        last_completed_at=as_utc(last_completed_at), now=ts,
        stopped_at=as_utc(stopped_at), detail=detail,
    )
    db.flush()
    return row


class WorkerHeartbeat:
    """Background heartbeat reporter usable as a context manager."""

    def __init__(
        self,
        role: str,
        queues: Iterable[str],
        *,
        settings=None,
        session_factory: Callable | None = None,
        redis_client=None,
        interval_seconds: int | None = None,
    ):
        if role not in WORKER_ROLES:
            raise ValueError(f"unknown worker role: {role}")
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        self.settings = settings
        self.role = role
        self.queues = [str(q) for q in queues]
        self.identity = get_instance_identity(settings)
        self.interval_seconds = max(
            1, int(interval_seconds or heartbeat_interval_seconds(settings))
        )
        self.session_factory = session_factory
        self._redis_client = redis_client
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = "idle"
        self.active_tasks = 0
        self.last_claim_at: datetime | None = None
        self.last_progress_at: datetime | None = None
        self.last_completed_at: datetime | None = None
        self.detail: dict = {}
        self.last_write_ok = False
        self.last_write_error: str | None = None

    # -- state transitions -------------------------------------------------
    def mark_claim(self, detail: dict | None = None) -> None:
        with self._lock:
            now = utc_now()
            self.active_tasks += 1
            self.last_claim_at = now
            self.last_progress_at = now
            self.state = "busy"
            if detail is not None:
                self.detail = dict(detail)

    def mark_progress(self) -> None:
        with self._lock:
            self.last_progress_at = utc_now()

    def sync_active(self, active: int) -> None:
        """Set active task count from the worker's own concurrency accounting."""
        with self._lock:
            self.active_tasks = max(0, int(active or 0))
            self.state = "busy" if self.active_tasks > 0 else "idle"
            if self.active_tasks > 0:
                self.last_progress_at = utc_now()

    def mark_complete(self) -> None:
        with self._lock:
            self.active_tasks = max(0, self.active_tasks - 1)
            self.last_completed_at = utc_now()
            self.last_progress_at = self.last_completed_at
            self.state = "idle" if self.active_tasks == 0 else "busy"

    def mark_state(self, state: str, detail: dict | None = None) -> None:
        if state not in _WORKER_STATES:
            raise ValueError(f"invalid worker state: {state}")
        with self._lock:
            self.state = state
            if detail is not None:
                self.detail = dict(detail)

    # -- persistence -------------------------------------------------------
    def get_state(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "active_tasks": self.active_tasks,
                "last_claim_at": self.last_claim_at,
                "last_progress_at": self.last_progress_at,
                "last_completed_at": self.last_completed_at,
                "detail": dict(self.detail),
            }

    def write_once(self, *, stopped: bool = False) -> bool:
        state = self.get_state()
        now = utc_now()
        try:
            if self.session_factory is None:
                from app.database import SessionLocal

                factory = SessionLocal
            else:
                factory = self.session_factory
            with factory() as db:
                write_worker_heartbeat(
                    db, role=self.role, queues=self.queues, settings=self.settings,
                    state="stopped" if stopped else state["state"],
                    active_tasks=state["active_tasks"],
                    last_claim_at=state["last_claim_at"],
                    last_progress_at=state["last_progress_at"],
                    last_completed_at=state["last_completed_at"],
                    now=now, stopped_at=now if stopped else None, detail=state["detail"],
                )
                db.commit()
            self.last_write_ok = True
            self.last_write_error = None
            self._write_redis_snapshot(state, stopped=stopped, now=now)
            return True
        except Exception as exc:  # noqa: BLE001 - heartbeat failure must not crash workers
            self.last_write_ok = False
            self.last_write_error = type(exc).__name__
            logger.warning("Worker 心跳写入失败 role=%s err=%s", self.role, type(exc).__name__)
            return False

    def _write_redis_snapshot(self, state: dict, *, stopped: bool, now: datetime) -> None:
        client = self._redis_client
        if client is None:
            return
        key = f"ops:worker:{self.robin_scope()}"
        payload = {
            "role": self.role,
            "instance_id": self.identity.instance_id,
            "boot_id": self.identity.boot_id,
            "state": "stopped" if stopped else state["state"],
            "active_tasks": state["active_tasks"],
            "queues": self.queues,
            "heartbeat_at": now.isoformat(),
            "version": self.identity.version_label,
        }
        try:
            ttl = max(heartbeat_ttl_seconds(self.settings) * 3, self.interval_seconds * 4)
            client.set(key, json.dumps(payload, ensure_ascii=False), ex=ttl)
        except Exception:
            logger.debug("Worker 心跳 Redis 快照写入失败 role=%s", self.role)

    def robin_scope(self) -> str:
        return f"{self.identity.instance_id}:{self.role}:{self.identity.boot_id[:12]}"

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            self.write_once()

    def start(self) -> "WorkerHeartbeat":
        self.write_once()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._loop, name=f"hb-{self.role}", daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=self.interval_seconds + 1)
        self._thread = None
        self.write_once(stopped=True)

    def __enter__(self) -> "WorkerHeartbeat":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


def classify_worker_health(
    row: OpsWorkerHeartbeat,
    *,
    now: datetime,
    settings,
) -> dict:
    """Classify one persisted heartbeat row into monitoring states."""
    ts = as_utc(now) or utc_now()
    heartbeat_at = as_utc(row.heartbeat_at)
    ttl = heartbeat_ttl_seconds(settings)
    stall_limit = int(getattr(settings, "monitoring_worker_stall_seconds", 45) or 45)
    age = max(0, int((ts - heartbeat_at).total_seconds())) if heartbeat_at else None
    stopped = row.stopped_at is not None
    active = int(row.active_tasks or 0)
    last_progress = as_utc(row.last_progress_at)
    progress_age = int((ts - last_progress).total_seconds()) if last_progress else None

    if stopped:
        state, reason = "offline", "worker 已正常停止"
    elif age is None or age > max(ttl, stall_limit):
        state, reason = "offline", f"心跳已超过 {max(ttl, stall_limit)} 秒未更新"
    elif row.state == "recovering":
        state, reason = "recovering", "正在恢复中断任务"
    elif active > 0 and progress_age is not None and progress_age > stall_limit:
        state, reason = "stalled", f"任务运行中但已 {progress_age} 秒无进展"
    elif active > 0:
        state, reason = "busy", "正在处理任务"
    else:
        state, reason = "idle", "空闲待命"

    alive = state != "offline"
    executable = state in ("idle", "busy")
    sample_state = "valid" if alive else "stale"
    return {
        "role": row.role,
        "label": WORKER_ROLE_LABELS.get(row.role, row.role),
        "instance_id": row.instance_id,
        "boot_id": row.boot_id,
        "hostname": row.hostname,
        "pid": row.pid,
        "app_version": row.app_version,
        "git_sha": row.git_sha,
        "queues": list(row.queues or []),
        "state": state,
        "reason": reason,
        "alive": alive,
        "executable": executable,
        "active_tasks": active,
        "heartbeat_at": heartbeat_at.isoformat() if heartbeat_at else None,
        "heartbeat_age_seconds": age,
        "last_claim_at": as_utc(row.last_claim_at).isoformat() if row.last_claim_at else None,
        "last_progress_at": last_progress.isoformat() if last_progress else None,
        "last_completed_at": as_utc(row.last_completed_at).isoformat() if row.last_completed_at else None,
        "stopped_at": as_utc(row.stopped_at).isoformat() if row.stopped_at else None,
        "stale_after_seconds": max(ttl, stall_limit),
        "sample_state": sample_state,
        "detail": dict(row.detail or {}),
    }


def latest_worker_heartbeats(db: Session, settings) -> dict[str, dict]:
    """Latest heartbeat per role across all replicas, plus replica lists."""
    identity = get_instance_identity(settings)
    rows = db.scalars(
        select(OpsWorkerHeartbeat)
        .where(OpsWorkerHeartbeat.instance_id == identity.instance_id)
        .order_by(OpsWorkerHeartbeat.heartbeat_at.desc())
    ).all()
    now = utc_now()
    by_role: dict[str, list[dict]] = {}
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        key = (row.instance_id, row.role, row.boot_id)
        if key in seen:
            continue
        seen.add(key)
        item = classify_worker_health(row, now=now, settings=settings)
        by_role.setdefault(row.role, []).append(item)

    result: dict[str, dict] = {}
    for role in WORKER_ROLES:
        replicas = by_role.get(role, [])
        # Prefer the newest live replica as representative; otherwise newest any.
        replicas.sort(key=lambda w: (not w["alive"], w["heartbeat_at"] or ""), reverse=False)
        replicas.sort(key=lambda w: w["heartbeat_at"] or "", reverse=True)
        live = [r for r in replicas if r["alive"]]
        representative = (live or replicas or [None])[0]
        result[role] = {
            "role": role,
            "label": WORKER_ROLE_LABELS.get(role, role),
            "enabled": role_enabled(role, settings),
            "online_replicas": len(live),
            "total_replicas": len(replicas),
            "representative": representative,
            "replicas": replicas[:20],
        }
    return result


def parse_heartbeat_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return as_utc(parsed)


__all__ = [
    "WORKER_ROLES", "WORKER_ROLE_LABELS", "WorkerHeartbeat", "write_worker_heartbeat",
    "classify_worker_health", "latest_worker_heartbeats", "role_enabled",
    "heartbeat_interval_seconds", "heartbeat_ttl_seconds", "stale_after_seconds",
]
