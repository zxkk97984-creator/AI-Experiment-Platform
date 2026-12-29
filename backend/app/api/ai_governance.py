"""AI governance API: pricing versions, budget configuration and bill reconciliation (07.2)."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from app.dependencies import get_db
from app.models import User
from app.services import ai_accounting_service as accounting
from app.services.ops_permissions import require_ops_permission

router = APIRouter(prefix="/ai-grading/governance", tags=["AI 治理与成本"])


@router.get("/pricing")
def list_pricing(
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return {"items": accounting.list_pricing(db)}


@router.post("/pricing", status_code=201)
def create_pricing(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("governance:configure")),
):
    return accounting.create_pricing_version(db, actor=current_user, payload=payload)


@router.get("/budgets")
def list_budgets(
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return {"items": accounting.list_budgets(db)}


@router.put("/budgets")
def upsert_budget(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("governance:configure")),
):
    return accounting.upsert_budget_config(db, actor=current_user, payload=payload)


@router.get("/reconciliations")
def list_reconciliations(
    db: Session = Depends(get_db),
    _: User = Depends(require_ops_permission("monitoring:view")),
):
    return {"items": accounting.list_reconciliations(db)}


@router.post("/reconciliations", status_code=201)
def create_reconciliation(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("governance:configure")),
):
    return accounting.reconcile_bill(db, actor=current_user, payload=payload)
