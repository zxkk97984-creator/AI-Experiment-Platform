"""Alerting, notification, task recovery, backup heartbeat and maintenance control
schema (plans 02.1-02.4, 04.3, 08.2).

Revision ID: 20261229_0002
Revises: 20261229_0001
Create Date: 2026-12-29
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261229_0002"
down_revision: Union[str, None] = "20261229_0001"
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
        ("ops_alert_rules", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("title", sa.String(160), nullable=False, server_default=""),
            sa.Column("severity", sa.String(8), nullable=False, server_default="P2"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("scope_type", sa.String(30), nullable=False, server_default="global"),
            sa.Column("scope_id", sa.String(80), nullable=False, server_default=""),
            sa.Column("condition", sa.JSON(), nullable=False),
            sa.Column("recovery", sa.JSON(), nullable=False),
            sa.Column("recipients", sa.JSON(), nullable=False),
            sa.Column("impact", sa.String(255), nullable=False, server_default=""),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            *_ts(),
            sa.UniqueConstraint("name", name="uq_ops_alert_rule_name"),
        ]),
        ("ops_alert_events", [
            _id(),
            sa.Column("fingerprint", sa.String(160), nullable=False),
            sa.Column("rule_name", sa.String(80), nullable=False),
            sa.Column("instance_id", sa.String(120), nullable=False, server_default=""),
            sa.Column("scope_type", sa.String(30), nullable=False, server_default="global"),
            sa.Column("scope_id", sa.String(80), nullable=False, server_default=""),
            sa.Column("severity", sa.String(8), nullable=False, server_default="P2"),
            sa.Column("status", sa.String(20), nullable=False, server_default="firing"),
            sa.Column("title", sa.String(200), nullable=False, server_default=""),
            sa.Column("summary", sa.String(500), nullable=False, server_default=""),
            sa.Column("details", sa.JSON(), nullable=False),
            sa.Column("impact", sa.JSON(), nullable=False),
            sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("acknowledged_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("escalation_level", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("silent_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("suppression_note", sa.String(255), nullable=True),
            *_ts(),
        ]),
        ("ops_alert_silences", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("rule_name", sa.String(80), nullable=True),
            sa.Column("scope_type", sa.String(30), nullable=True),
            sa.Column("scope_id", sa.String(80), nullable=True),
            sa.Column("reason", sa.String(255), nullable=False, server_default=""),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancelled_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            *_ts(),
        ]),
        ("ops_notification_channels", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("min_severity", sa.String(8), nullable=False, server_default="P2"),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            *_ts(),
            sa.UniqueConstraint("name", name="uq_ops_notification_channel_name"),
        ]),
        ("ops_notification_deliveries", [
            _id(),
            sa.Column("event_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                      sa.ForeignKey("ops_alert_events.id", ondelete="CASCADE"), nullable=False),
            sa.Column("phase", sa.String(20), nullable=False),
            sa.Column("channel_id", sa.Integer(), sa.ForeignKey("ops_notification_channels.id"), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.String(255), nullable=True),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("payload_summary", sa.JSON(), nullable=False),
            *_ts(),
            sa.UniqueConstraint("event_id", "phase", "channel_id", name="uq_ops_notification_delivery"),
        ]),
        ("ops_task_executions", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False, server_default=""),
            sa.Column("request_id", sa.String(80), nullable=True),
            sa.Column("client_idempotency_key", sa.String(120), nullable=True),
            sa.Column("task_type", sa.String(60), nullable=False),
            sa.Column("task_id", sa.String(80), nullable=False),
            sa.Column("result_revision", sa.Integer(), nullable=True),
            sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("worker_role", sa.String(40), nullable=False, server_default=""),
            sa.Column("execution_instance", sa.String(120), nullable=False, server_default=""),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("outcome", sa.String(30), nullable=False, server_default="enqueued"),
            sa.Column("error_class", sa.String(80), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=False),
            *_ts(),
        ]),
        ("ops_task_recovery_audits", [
            _id(),
            sa.Column("task_type", sa.String(60), nullable=False),
            sa.Column("task_id", sa.String(80), nullable=False),
            sa.Column("category", sa.String(40), nullable=False),
            sa.Column("action", sa.String(40), nullable=False),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("reason", sa.String(500), nullable=False, server_default=""),
            sa.Column("idempotency_key", sa.String(80), nullable=True),
            sa.Column("before_state", sa.JSON(), nullable=False),
            sa.Column("after_state", sa.JSON(), nullable=False),
            sa.Column("result", sa.String(20), nullable=False, server_default="succeeded"),
            sa.Column("error", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("task_type", "task_id", "idempotency_key", name="uq_ops_task_recovery_idem"),
        ]),
        ("ops_backup_heartbeats", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("batch_id", sa.String(80), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("recovery_point_id", sa.String(80), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="ok"),
            sa.Column("manifest_digest", sa.String(64), nullable=True),
            sa.Column("summary", sa.JSON(), nullable=False),
            sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
            *_ts(),
            sa.UniqueConstraint("instance_id", "batch_id", name="uq_ops_backup_hb_batch"),
        ]),
        ("ops_operator_grants", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("permission", sa.String(60), nullable=False),
            sa.Column("granted_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            *_ts(),
            sa.UniqueConstraint("user_id", "permission", name="uq_ops_operator_grant"),
        ]),
        ("ops_maintenance_controls", [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("operation_id", sa.String(64), nullable=False),
            sa.Column("state", sa.String(30), nullable=False, server_default="normal"),
            sa.Column("target_version", sa.String(80), nullable=False, server_default=""),
            sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("reason", sa.String(500), nullable=False, server_default=""),
            sa.Column("allowed_recovery", sa.String(255), nullable=False, server_default=""),
            sa.Column("note", sa.JSON(), nullable=False),
            sa.Column("state_changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            *_ts(),
            sa.UniqueConstraint("operation_id", name="uq_ops_maintenance_operation"),
        ]),
    ]


_INDEXES = [
    ("ops_alert_events", "ix_ops_alert_events_fingerprint_status", ["fingerprint", "status"]),
    ("ops_alert_events", "ix_ops_alert_events_rule_last_seen", ["rule_name", "last_seen_at"]),
    ("ops_alert_silences", "ix_ops_alert_silences_window", ["starts_at", "ends_at"]),
    ("ops_notification_deliveries", "ix_ops_notification_delivery_due", ["status", "next_attempt_at"]),
    ("ops_task_executions", "ix_ops_task_exec_task", ["task_type", "task_id"]),
    ("ops_task_executions", "ix_ops_task_exec_request", ["request_id"]),
    ("ops_task_executions", "ix_ops_task_exec_instance", ["execution_instance"]),
    ("ops_task_recovery_audits", "ix_ops_task_recovery_task", ["task_type", "task_id", "created_at"]),
    ("ops_backup_heartbeats", "ix_ops_backup_hb_kind_reported", ["kind", "reported_at"]),
    ("ops_maintenance_controls", "ix_ops_maintenance_instance_state", ["instance_id", "state"]),
    ("ops_operator_grants", "ix_ops_operator_grants_user_id", ["user_id"]),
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
    for name in ("ops_operator_grants", "ops_maintenance_controls", "ops_backup_heartbeats", "ops_task_recovery_audits",
                 "ops_task_executions", "ops_notification_deliveries", "ops_notification_channels",
                 "ops_alert_silences", "ops_alert_events", "ops_alert_rules"):
        if _has_table(bind, name):
            op.drop_table(name)
