"""Request -> logical task -> execution attempt traceability (plan 02.3).

Task ownership remains in each business table; this module records the linked
chain (enqueue link, per-attempt execution rows) for administrator tracing.
All writes are best-effort and isolated so tracing never breaks business flow.
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OpsTaskExecution
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.task_trace")


def current_request_id() -> str | None:
    try:
        from app.logging_config import get_request_id

        value = get_request_id()
        return None if value in (None, "", "-") else value
    except Exception:
        return None


def current_client_request_id() -> str | None:
    try:
        from app.logging_config import get_client_request_id

        value = get_client_request_id()
        return None if value in (None, "", "-") else value
    except Exception:
        return None


def _identity(settings=None):
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    return get_instance_identity(settings)


def record_task_link(
    db: Session,
    *,
    task_type: str,
    task_id,
    idempotency_key: str | None = None,
    request_id: str | None = None,
    detail: dict | None = None,
    settings=None,
) -> bool:
    """Record that a logical task was enqueued (best effort, no extra commit)."""
    try:
        identity = _identity(settings)
        rid = request_id or current_request_id()
        client_key = idempotency_key or current_client_request_id()
        if rid:
            existing = db.scalar(
                select(OpsTaskExecution.id).where(
                    OpsTaskExecution.task_type == task_type,
                    OpsTaskExecution.task_id == str(task_id),
                    OpsTaskExecution.attempt_no == 0,
                    OpsTaskExecution.request_id == rid,
                ).limit(1)
            )
            if existing is not None:
                return False
        row = OpsTaskExecution(
            instance_id=identity.instance_id,
            request_id=rid,
            client_idempotency_key=(client_key or None) and str(client_key)[:120],
            task_type=str(task_type)[:60],
            task_id=str(task_id)[:80],
            attempt_no=0,
            worker_role="",
            execution_instance="",
            outcome="enqueued",
            detail=dict(detail or {}),
        )
        db.add(row)
        db.flush()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("任务追踪入队记录失败: %s", type(exc).__name__)
        try:
            db.rollback()
        except Exception:
            pass
        return False


def record_execution_attempt(
    session_factory,
    *,
    task_type: str,
    task_id,
    worker_role: str,
    execution_instance: str,
    payload: dict | None = None,
    request_id: str | None = None,
    attempt_no: int | None = None,
    settings=None,
) -> str | None:
    """Create/refresh one execution attempt row; returns execution_instance."""
    payload = payload or {}
    identity = _identity(settings)
    trace = payload.get("trace")
    rid = (request_id or payload.get("request_id")
           or (trace.get("request_id") if isinstance(trace, dict) else None)) or None
    if attempt_no is None:
        raw_attempt = payload.get("attempt")
        attempt_no = int(raw_attempt) if isinstance(raw_attempt, int) and raw_attempt >= 0 else 1
    client_key = payload.get("client_request_id") or payload.get("idempotency_key")
    now = utc_now()
    try:
        factory = session_factory
        with factory() as db:
            existing = db.scalar(
                select(OpsTaskExecution).where(
                    OpsTaskExecution.task_type == str(task_type),
                    OpsTaskExecution.task_id == str(task_id),
                    OpsTaskExecution.attempt_no == int(attempt_no),
                    OpsTaskExecution.execution_instance == execution_instance,
                ).order_by(OpsTaskExecution.id.desc()).limit(1)
            )
            if existing is None:
                # Carry the request id from enqueue link rows when the message
                # did not embed a trace field (compatible with existing payloads).
                linked_request = rid
                if not linked_request:
                    linked_request = db.scalar(
                        select(OpsTaskExecution.request_id).where(
                            OpsTaskExecution.task_type == str(task_type),
                            OpsTaskExecution.task_id == str(task_id),
                            OpsTaskExecution.request_id.is_not(None),
                        ).order_by(OpsTaskExecution.id).limit(1)
                    )
                row = OpsTaskExecution(
                    instance_id=identity.instance_id,
                    request_id=linked_request,
                    client_idempotency_key=(client_key or None) and str(client_key)[:120],
                    task_type=str(task_type)[:60],
                    task_id=str(task_id)[:80],
                    attempt_no=int(attempt_no),
                    worker_role=str(worker_role)[:40],
                    execution_instance=str(execution_instance)[:120],
                    started_at=now,
                    outcome="running",
                    detail={"queue": payload.get("queue")} if payload.get("queue") else {},
                )
                db.add(row)
            else:
                existing.started_at = existing.started_at or now
                existing.outcome = "running"
                if rid and not existing.request_id:
                    existing.request_id = rid
            db.commit()
        return execution_instance
    except Exception as exc:  # noqa: BLE001
        logger.debug("任务执行追踪写入失败: %s", type(exc).__name__)
        return None


def record_execution_result(
    session_factory,
    *,
    task_type: str,
    task_id,
    execution_instance: str,
    outcome: str = "completed",
    error_class: str | None = None,
    result_revision: int | None = None,
    detail: dict | None = None,
    settings=None,
) -> bool:
    """Mark the latest attempt for this execution instance finished."""
    now = utc_now()
    try:
        with session_factory() as db:
            row = db.scalar(
                select(OpsTaskExecution).where(
                    OpsTaskExecution.task_type == str(task_type),
                    OpsTaskExecution.task_id == str(task_id),
                    OpsTaskExecution.execution_instance == execution_instance,
                    OpsTaskExecution.attempt_no > 0,
                ).order_by(OpsTaskExecution.id.desc()).limit(1)
            )
            if row is None:
                identity = _identity(settings)
                row = OpsTaskExecution(
                    instance_id=identity.instance_id, task_type=str(task_type)[:60],
                    task_id=str(task_id)[:80], attempt_no=1, worker_role="",
                    execution_instance=execution_instance, started_at=now,
                )
                db.add(row)
            row.ended_at = now
            row.outcome = str(outcome)[:30]
            row.error_class = (str(error_class)[:80] if error_class else None)
            if result_revision is not None:
                row.result_revision = int(result_revision)
            if detail:
                row.detail = {**(row.detail or {}), **detail}
            db.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("任务执行结果追踪写入失败: %s", type(exc).__name__)
        return False


def list_task_executions(db: Session, *, task_type: str, task_id) -> list[OpsTaskExecution]:
    return list(db.scalars(
        select(OpsTaskExecution).where(
            OpsTaskExecution.task_type == str(task_type),
            OpsTaskExecution.task_id == str(task_id),
        ).order_by(OpsTaskExecution.id)
    ).all())
