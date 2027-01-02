"""Admin task recovery API (plan 02.4)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db
from app.models import User
from app.services import task_recovery_service
from app.services.ops_permissions import require_ops_permission

router = APIRouter(prefix="/admin/task-recovery", tags=["任务恢复"])


@router.get("/tasks")
def list_tasks(
    task_type: str | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return task_recovery_service.list_recovery_tasks(
        db, task_type=task_type, category=category, limit=limit, settings=settings,
    )


class PreviewIn(BaseModel):
    task_type: str
    task_id: StrictInt | str
    action: str


@router.post("/preview")
def preview(
    payload: PreviewIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return task_recovery_service.preview_recovery(
        db, task_type=payload.task_type, task_id=payload.task_id, action=payload.action,
        settings=settings,
    )


class ExecuteIn(BaseModel):
    task_type: str
    task_id: StrictInt | str
    action: str
    reason: str = Field(min_length=2, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=80)
    expected_state: str | None = Field(default=None, max_length=64)


@router.post("/execute")
def execute(
    payload: ExecuteIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_ops_permission("recovery:execute")),
):
    return task_recovery_service.execute_recovery(
        db, task_type=payload.task_type, task_id=payload.task_id, action=payload.action,
        actor=current_user, reason=payload.reason, idempotency_key=payload.idempotency_key,
        expected_state=payload.expected_state, settings=settings,
    )


@router.get("/audits")
def list_audits(
    task_type: str | None = Query(default=None),
    task_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=100, ge=1, le=300),
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return {"items": task_recovery_service.list_audits(
        db, task_type=task_type, task_id=task_id, limit=limit)}
