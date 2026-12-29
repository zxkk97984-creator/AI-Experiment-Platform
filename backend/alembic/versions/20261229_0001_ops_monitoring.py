"""Operations monitoring schema: worker heartbeats, metric buckets/batches,
infra samples and exam save events (plans 01.1-01.3, 06.2).

Revision ID: 20261229_0001
Revises: 20261222_0001
Create Date: 2026-12-29
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261229_0001"
down_revision: Union[str, None] = "20261222_0001"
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
        ("ops_worker_heartbeats", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("role", sa.String(40), nullable=False),
            sa.Column("boot_id", sa.String(64), nullable=False),
            sa.Column("hostname", sa.String(120), nullable=False, server_default=""),
            sa.Column("pid", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("app_version", sa.String(64), nullable=False, server_default=""),
            sa.Column("git_sha", sa.String(64), nullable=False, server_default=""),
            sa.Column("queues", sa.JSON(), nullable=False),
            sa.Column("state", sa.String(20), nullable=False, server_default="idle"),
            sa.Column("active_tasks", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_claim_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_progress_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=False),
            *_ts(),
            sa.UniqueConstraint("instance_id", "role", "boot_id", name="uq_ops_worker_hb_boot"),
        ]),
        ("ops_metric_buckets", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("granularity", sa.String(8), nullable=False),
            sa.Column("version", sa.String(64), nullable=False),
            sa.Column("endpoint_group", sa.String(60), nullable=False),
            sa.Column("requests", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("client_errors", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("server_errors", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("business_failed_requests", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("failed_item_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("latency_ms_sum", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("histogram", sa.JSON(), nullable=False),
            sa.Column("sealed", sa.Boolean(), nullable=False, server_default=sa.text("0")),
            *_ts(),
            sa.UniqueConstraint(
                "instance_id", "window_start", "granularity", "version", "endpoint_group",
                name="uq_ops_metric_bucket_key",
            ),
        ]),
        ("ops_metric_batches", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("boot_id", sa.String(64), nullable=False),
            sa.Column("batch_seq", sa.Integer(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("state", sa.String(20), nullable=False, server_default="merged"),
            sa.Column("error", sa.String(255), nullable=True),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
            *_ts(),
            sa.UniqueConstraint("instance_id", "boot_id", "batch_seq", name="uq_ops_metric_batch_seq"),
        ]),
        ("ops_infra_samples", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("node", sa.String(120), nullable=False),
            sa.Column("sampled_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("source", sa.String(30), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="ok"),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            *_ts(),
            sa.UniqueConstraint("instance_id", "node", "sampled_at", "source", name="uq_ops_infra_sample"),
        ]),
        ("ops_exam_save_counters", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("exam_id", sa.Integer(), nullable=False),
            sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("requests", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("failed_requests", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("expected_rejections", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("items", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("failed_items", sa.Integer(), nullable=False, server_default="0"),
            *_ts(),
            sa.UniqueConstraint("instance_id", "exam_id", "window_start", name="uq_ops_exam_save_counter"),
        ]),
        ("ops_exam_save_events", [
            _id(),
            sa.Column("instance_id", sa.String(120), nullable=False),
            sa.Column("exam_id", sa.Integer(), nullable=False),
            sa.Column("submission_id", sa.Integer(), nullable=False),
            sa.Column("question_id", sa.Integer(), nullable=True),
            sa.Column("request_id", sa.String(80), nullable=False),
            sa.Column("item_seq", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("entry", sa.String(40), nullable=False),
            sa.Column("write_generation", sa.Integer(), nullable=True),
            sa.Column("expected_version", sa.Integer(), nullable=True),
            sa.Column("server_version", sa.Integer(), nullable=True),
            sa.Column("error_code", sa.String(64), nullable=False),
            sa.Column("detail", sa.JSON(), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("outcome", sa.String(24), nullable=False, server_default="pending"),
            sa.Column("recovered_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("recovery_basis", sa.String(80), nullable=True),
            *_ts(),
            sa.UniqueConstraint(
                "instance_id", "exam_id", "submission_id", "request_id", "item_seq",
                name="uq_ops_exam_save_event",
            ),
        ]),
    ]


_INDEXES = [
    ("ops_worker_heartbeats", "ix_ops_worker_hb_role_heartbeat", ["role", "heartbeat_at"]),
    ("ops_metric_buckets", "ix_ops_metric_buckets_window", ["granularity", "window_start"]),
    ("ops_metric_batches", "ix_ops_metric_batches_received", ["received_at"]),
    ("ops_infra_samples", "ix_ops_infra_samples_source_time", ["source", "sampled_at"]),
    ("ops_exam_save_counters", "ix_ops_exam_save_counter_exam", ["exam_id", "window_start"]),
    ("ops_exam_save_events", "ix_ops_exam_save_exam_time", ["exam_id", "occurred_at"]),
    ("ops_exam_save_events", "ix_ops_exam_save_submission", ["submission_id", "question_id"]),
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
    for name in ("ops_exam_save_events", "ops_exam_save_counters", "ops_infra_samples", "ops_metric_batches",
                 "ops_metric_buckets", "ops_worker_heartbeats"):
        if _has_table(bind, name):
            op.drop_table(name)
