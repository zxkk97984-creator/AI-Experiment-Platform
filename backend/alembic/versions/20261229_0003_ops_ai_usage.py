"""AI pricing, usage ledger, budget and bill reconciliation schema (plan 07.2).

Revision ID: 20261229_0003
Revises: 20261229_0002
Create Date: 2026-12-29
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261229_0003"
down_revision: Union[str, None] = "20261229_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ts():
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _id():
    return sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True)


def _has_table(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def _tables():
    return [
        ("ai_pricing_versions", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("provider", sa.String(60), nullable=False),
            sa.Column("model", sa.String(100), nullable=False),
            sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
            sa.Column("unit", sa.String(20), nullable=False, server_default="per_1k_tokens"),
            sa.Column("prompt_price", sa.Numeric(18, 8), nullable=False, server_default="0"),
            sa.Column("completion_price", sa.Numeric(18, 8), nullable=False, server_default="0"),
            sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
            sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.String(40), nullable=False),
            sa.Column("note", sa.String(255), nullable=False, server_default=""),
            *_ts(),
            sa.UniqueConstraint("provider", "model", "version", name="uq_ai_pricing_version"),
        ]),
        ("ai_usage_ledger", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False, server_default=""),
            sa.Column("logical_call_id", sa.String(64), nullable=False),
            sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("provider_request_id", sa.String(160), nullable=True),
            sa.Column("task_type", sa.String(40), nullable=False, server_default=""),
            sa.Column("task_id", sa.String(80), nullable=False, server_default=""),
            sa.Column("revision", sa.Integer(), nullable=True),
            sa.Column("module", sa.String(40), nullable=False, server_default=""),
            sa.Column("purpose", sa.String(40), nullable=False, server_default=""),
            sa.Column("operation", sa.String(40), nullable=False, server_default=""),
            sa.Column("provider", sa.String(60), nullable=False, server_default=""),
            sa.Column("model", sa.String(100), nullable=False, server_default=""),
            sa.Column("pricing_version_id", sa.Integer(), sa.ForeignKey("ai_pricing_versions.id"), nullable=True),
            sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("latency_ms", sa.Integer(), nullable=True),
            sa.Column("outcome", sa.String(40), nullable=False, server_default="success"),
            sa.Column("failure_class", sa.String(60), nullable=True),
            sa.Column("estimated_cost", sa.Numeric(18, 6), nullable=True),
            sa.Column("billed_unknown", sa.Boolean(), nullable=False, server_default=sa.text("0")),
            sa.Column("usage_missing", sa.Boolean(), nullable=False, server_default=sa.text("0")),
            *_ts(),
            sa.UniqueConstraint("logical_call_id", "attempt_no", name="uq_ai_usage_attempt"),
        ]),
        ("ai_budget_configs", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("scope", sa.String(80), nullable=False),
            sa.Column("currency", sa.String(8), nullable=False, server_default="CNY"),
            sa.Column("timezone", sa.String(60), nullable=False, server_default="UTC"),
            sa.Column("period", sa.String(16), nullable=False, server_default="daily"),
            sa.Column("amount", sa.Numeric(18, 4), nullable=False),
            sa.Column("alert_ratios", sa.JSON(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            *_ts(),
            sa.UniqueConstraint("scope", "currency", "period", "version", name="uq_ai_budget_version"),
        ]),
        ("ai_bill_reconciliations", [
            _id(),
            sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
            sa.Column("provider", sa.String(60), nullable=False, server_default=""),
            sa.Column("model", sa.String(100), nullable=False, server_default=""),
            sa.Column("provider_usage", sa.JSON(), nullable=False),
            sa.Column("platform_estimated", sa.Numeric(18, 6), nullable=False, server_default="0"),
            sa.Column("missing_usage_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pending_items", sa.JSON(), nullable=False),
            sa.Column("adjustment", sa.Numeric(18, 6), nullable=False, server_default="0"),
            sa.Column("adjustment_reason", sa.String(500), nullable=False, server_default=""),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("reconciled_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            *_ts(),
        ]),
    ]


_INDEXES = [
    ("ai_pricing_versions", "ix_ai_pricing_effective", ["model", "effective_from"]),
    ("ai_usage_ledger", "ix_ai_usage_created_module", ["created_at", "module"]),
    ("ai_usage_ledger", "ix_ai_usage_model_created", ["model", "created_at"]),
    ("ai_usage_ledger", "ix_ai_usage_task", ["task_type", "task_id"]),
    ("ai_bill_reconciliations", "ix_ai_bill_reconcile_period", ["period_start", "period_end"]),
]


def upgrade() -> None:
    bind = op.get_bind()
    for name, columns in _tables():
        if not _has_table(bind, name):
            op.create_table(name, *columns)
    for table, name, cols in _INDEXES:
        existing = {ix["name"] for ix in sa.inspect(bind).get_indexes(table)}
        if name not in existing:
            op.create_index(name, table, cols)


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    drop_order = ("ai_bill_reconciliations", "ai_budget_configs", "ai_usage_ledger",
                  "ai_pricing_versions")
    # The previous schema cannot represent any of these records, including
    # unknown charges and zero-value budgets. Check every table before the
    # first DROP: on MySQL a later failure cannot roll back committed DDL.
    for name in drop_order:
        if name in existing and bind.scalar(
            sa.select(1).select_from(sa.table(name)).limit(1)
        ) is not None:
            raise RuntimeError(
                f"Cannot downgrade {revision}: {name} contains AI accounting records. "
                "Use a forward migration or restore a verified pre-upgrade backup."
            )
    for name in drop_order:
        if name in existing:
            op.drop_table(name)
