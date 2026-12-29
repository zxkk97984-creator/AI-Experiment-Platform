"""Background operations runtime started by the API lifespan (plans 01/02).

Three independent loops: metric flush, infrastructure sampling and alert
evaluation + notification delivery.  Every loop swallows and logs its own
errors so monitoring downtime cannot break the teaching request path.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import uuid

logger = logging.getLogger("dai.ops_runtime")


def _owner(prefix: str = "ops") -> str:
    return f"{prefix}:{socket.gethostname()}:{uuid.uuid4().hex[:8]}"


def _paused(settings) -> bool:
    from app.services.maintenance_service import consumption_paused

    try:
        return consumption_paused(settings)
    except Exception:
        # A broken control plane must not let background writes through.
        return True


async def _flush_loop(settings) -> None:
    from app.services import monitoring_service

    while True:
        interval = max(1.0, float(getattr(settings, "monitoring_flush_interval_seconds", 5) or 5))
        try:
            await asyncio.sleep(interval)
            if _paused(settings):
                continue
            await asyncio.to_thread(monitoring_service.flush_metrics_to_db, None, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("监控指标落库循环异常")


async def _infra_loop(settings, redis_client) -> None:
    from app.services import monitoring_service

    while True:
        interval = max(5, int(getattr(settings, "monitoring_infra_interval_seconds", 60) or 60))
        try:
            await asyncio.sleep(interval)
            if _paused(settings):
                continue
            await asyncio.to_thread(
                monitoring_service.collect_and_store_infra, None, settings,
                redis_client=redis_client,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("基础设施监控采集循环异常")


def _evaluate_alerts_once(settings, owner_id: str) -> dict:
    """Evaluate alert rules under an independent scheduler lease."""
    from app.database import SessionLocal
    from app.services.alert_engine import evaluate_alerts
    from app.services.scheduler_lease import try_acquire_lease

    if _paused(settings):
        return {"skipped": True, "reason": "maintenance"}
    with SessionLocal() as db:
        if not try_acquire_lease(db, "alert-evaluation", owner_id, ttl_seconds=60):
            return {"skipped": True}
        return evaluate_alerts(db, settings)


def _deliver_notifications_once(settings, owner_id: str) -> dict:
    from app.database import SessionLocal
    from app.services.alert_notifier import deliver_pending_notifications
    from app.services.scheduler_lease import try_acquire_lease

    if _paused(settings):
        return {"skipped": True, "reason": "maintenance"}
    with SessionLocal() as db:
        if not try_acquire_lease(db, "alert-delivery", owner_id, ttl_seconds=60):
            return {"skipped": True}
        return deliver_pending_notifications(db, settings)


async def _alert_loop(settings) -> None:
    owner = _owner("alerts")
    while True:
        interval = max(5, int(getattr(settings, "alert_evaluation_interval_seconds", 30) or 30))
        try:
            await asyncio.sleep(interval)
            if _paused(settings):
                continue
            if getattr(settings, "alert_evaluator_enabled", True):
                await asyncio.to_thread(_evaluate_alerts_once, settings, owner)
                await asyncio.to_thread(_deliver_notifications_once, settings, owner)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("告警评估/通知循环异常")


async def _cleanup_loop(settings) -> None:
    from app.services.monitoring_service import prune_monitoring_history

    while True:
        try:
            await asyncio.sleep(3600)
            if _paused(settings):
                continue
            await asyncio.to_thread(prune_monitoring_history, None, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("监控历史清理循环异常")


def start_ops_runtime(settings, redis_client) -> list[asyncio.Task]:
    tasks = []
    if getattr(settings, "monitoring_enabled", True):
        tasks.append(asyncio.create_task(_flush_loop(settings), name="ops-monitor-flush"))
        tasks.append(asyncio.create_task(_infra_loop(settings, redis_client), name="ops-monitor-infra"))
        tasks.append(asyncio.create_task(_alert_loop(settings), name="ops-alert-eval"))
        tasks.append(asyncio.create_task(_cleanup_loop(settings), name="ops-monitor-cleanup"))
    return tasks
