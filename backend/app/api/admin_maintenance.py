"""Admin maintenance / write-freeze control API (plan 08.2)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db
from app.models import User
from app.services import maintenance_service
from app.services.ops_permissions import require_ops_permission

router = APIRouter(prefix="/admin/maintenance", tags=["维护控制"])


@router.get("/status")
def maintenance_status(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("maintenance:switch")),
):
    return maintenance_service.get_maintenance_status(db, settings)


class TransitionIn(BaseModel):
    target_state: str
    reason: str = Field(min_length=1, max_length=500)
    operation_id: str | None = Field(default=None, max_length=64)
    target_version: str = Field(default="", max_length=80)
    allowed_recovery: str = Field(default="", max_length=255)
    expected_generation: int | None = None
    note: dict | None = None


@router.post("/transition")
def transition(
    payload: TransitionIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_ops_permission("maintenance:switch")),
):
    return maintenance_service.transition(
        db, settings=settings, actor=current_user, target_state=payload.target_state,
        reason=payload.reason, operation_id=payload.operation_id,
        target_version=payload.target_version, allowed_recovery=payload.allowed_recovery,
        note=payload.note, expected_generation=payload.expected_generation,
    )


class ConfirmIn(BaseModel):
    role: str = Field(min_length=1, max_length=40)
    boot_id: str | None = Field(default=None, max_length=64)
    version: str | None = Field(default=None, max_length=64)
    generation: int | None = Field(default=None, ge=1)
    expected_generation: int | None = Field(default=None, ge=1)


@router.post("/confirm")
def confirm(
    payload: ConfirmIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: User = Depends(require_ops_permission("maintenance:switch")),
):
    expected_generation = (
        payload.generation if payload.generation is not None else payload.expected_generation
    )
    return maintenance_service.confirm_generation(
        db, settings=settings, role=payload.role, boot_id=payload.boot_id,
        version=payload.version, expected_generation=expected_generation,
    )
