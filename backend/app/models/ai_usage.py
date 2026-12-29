"""AI pricing, usage ledger, budget configuration and bill reconciliation (plan 07.2)."""
from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String,
    UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import BIGINT_PK, TimestampMixin


class AiPricingVersion(TimestampMixin, Base):
    """Fixed-point price schedule. Used versions are immutable; changes add a version."""

    __tablename__ = "ai_pricing_versions"
    __table_args__ = (
        UniqueConstraint("provider", "model", "version", name="uq_ai_pricing_version"),
        Index("ix_ai_pricing_effective", "model", "effective_from"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    unit: Mapped[str] = mapped_column(String(20), default="per_1k_tokens")
    prompt_price: Mapped[float] = mapped_column(Numeric(18, 8), default=0)
    completion_price: Mapped[float] = mapped_column(Numeric(18, 8), default=0)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="")


class AiUsageLedger(TimestampMixin, Base):
    """One row per actual provider network attempt (logical call + attempt unique)."""

    __tablename__ = "ai_usage_ledger"
    __table_args__ = (
        UniqueConstraint("logical_call_id", "attempt_no", name="uq_ai_usage_attempt"),
        Index("ix_ai_usage_created_module", "created_at", "module"),
        Index("ix_ai_usage_model_created", "model", "created_at"),
        Index("ix_ai_usage_task", "task_type", "task_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), default="")
    logical_call_id: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    provider_request_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    task_type: Mapped[str] = mapped_column(String(40), default="")
    task_id: Mapped[str] = mapped_column(String(80), default="")
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    module: Mapped[str] = mapped_column(String(40), default="")
    purpose: Mapped[str] = mapped_column(String(40), default="")
    operation: Mapped[str] = mapped_column(String(40), default="")
    provider: Mapped[str] = mapped_column(String(60), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    pricing_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_pricing_versions.id"), nullable=True
    )
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str] = mapped_column(String(40), default="success")
    failure_class: Mapped[str | None] = mapped_column(String(60), nullable=True)
    estimated_cost: Mapped[float | None] = mapped_column(Numeric(18, 6), nullable=True)
    billed_unknown: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    usage_missing: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiBudgetConfig(TimestampMixin, Base):
    __tablename__ = "ai_budget_configs"
    __table_args__ = (
        UniqueConstraint("scope", "currency", "period", "version", name="uq_ai_budget_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(80), nullable=False)  # global / module:<x> / model:<x>
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")
    period: Mapped[str] = mapped_column(String(16), default="daily")
    amount: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    alert_ratios: Mapped[list] = mapped_column(JSON, default=lambda: [0.8, 1.0])
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class AiBillReconciliation(TimestampMixin, Base):
    __tablename__ = "ai_bill_reconciliations"
    __table_args__ = (
        Index("ix_ai_bill_reconcile_period", "period_start", "period_end"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(60), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    provider_usage: Mapped[dict] = mapped_column(JSON, default=dict)
    platform_estimated: Mapped[float] = mapped_column(Numeric(18, 6), default=0)
    missing_usage_count: Mapped[int] = mapped_column(Integer, default=0)
    pending_items: Mapped[list] = mapped_column(JSON, default=list)
    adjustment: Mapped[float] = mapped_column(Numeric(18, 6), default=0)
    adjustment_reason: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    reconciled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
