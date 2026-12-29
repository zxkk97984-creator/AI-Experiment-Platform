"""Operations monitoring, alerting, task recovery and release control tables.

These tables back the production-readiness plans 01, 02, 04 and 08.  They are
additive to the business schema: business tables stay authoritative for
submissions, grades and task states, while ops tables hold history, audit and
diagnostic snapshots.
"""
from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index,
    Integer, JSON, Numeric, String, Text, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import BIGINT_PK, TimestampMixin


# ── 01 运行监控 ─────────────────────────────────────────────────────────────


class OpsWorkerHeartbeat(TimestampMixin, Base):
    """Worker replica heartbeat separated by deployment instance, role and boot."""

    __tablename__ = "ops_worker_heartbeats"
    __table_args__ = (
        UniqueConstraint("instance_id", "role", "boot_id", name="uq_ops_worker_hb_boot"),
        Index("ix_ops_worker_hb_role_heartbeat", "role", "heartbeat_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    boot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    hostname: Mapped[str] = mapped_column(String(120), default="")
    pid: Mapped[int] = mapped_column(Integer, default=0)
    app_version: Mapped[str] = mapped_column(String(64), default="")
    git_sha: Mapped[str] = mapped_column(String(64), default="")
    queues: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(20), default="idle")
    active_tasks: Mapped[int] = mapped_column(Integer, default=0)
    last_claim_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_progress_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class OpsMetricBucket(TimestampMixin, Base):
    """Aggregated request metrics by instance, UTC window, granularity and version."""

    __tablename__ = "ops_metric_buckets"
    __table_args__ = (
        UniqueConstraint(
            "instance_id", "window_start", "granularity", "version", "endpoint_group",
            name="uq_ops_metric_bucket_key",
        ),
        Index("ix_ops_metric_buckets_window", "granularity", "window_start"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    granularity: Mapped[str] = mapped_column(String(8), nullable=False)  # minute / hour
    version: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    endpoint_group: Mapped[str] = mapped_column(String(60), nullable=False)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    client_errors: Mapped[int] = mapped_column(Integer, default=0)
    server_errors: Mapped[int] = mapped_column(Integer, default=0)
    business_failed_requests: Mapped[int] = mapped_column(Integer, default=0)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_item_count: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms_sum: Mapped[int] = mapped_column(BigInteger, default=0)
    histogram: Mapped[list] = mapped_column(JSON, default=list)
    sealed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class OpsMetricBatch(TimestampMixin, Base):
    """Idempotent per-process incremental batch ledger."""

    __tablename__ = "ops_metric_batches"
    __table_args__ = (
        UniqueConstraint("instance_id", "boot_id", "batch_seq", name="uq_ops_metric_batch_seq"),
        Index("ix_ops_metric_batches_received", "received_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    boot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(20), default="merged")
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OpsInfraSample(TimestampMixin, Base):
    """Host, container, connection-pool, MySQL and Redis samples."""

    __tablename__ = "ops_infra_samples"
    __table_args__ = (
        UniqueConstraint("instance_id", "node", "sampled_at", "source", name="uq_ops_infra_sample"),
        Index("ix_ops_infra_samples_source_time", "source", "sampled_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    node: Mapped[str] = mapped_column(String(120), nullable=False)
    sampled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ok")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OpsExamSaveCounter(TimestampMixin, Base):
    """Per-exam, per-minute save request/item counters for assurance rates (06.2)."""

    __tablename__ = "ops_exam_save_counters"
    __table_args__ = (
        UniqueConstraint("instance_id", "exam_id", "window_start", name="uq_ops_exam_save_counter"),
        Index("ix_ops_exam_save_counter_exam", "exam_id", "window_start"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    exam_id: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    failed_requests: Mapped[int] = mapped_column(Integer, default=0)
    expected_rejections: Mapped[int] = mapped_column(Integer, default=0)
    items: Mapped[int] = mapped_column(Integer, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, default=0)


class OpsExamSaveEvent(TimestampMixin, Base):
    """Exam answer save anomalies and their recovery basis (plan 06.2)."""

    __tablename__ = "ops_exam_save_events"
    __table_args__ = (
        UniqueConstraint(
            "instance_id", "exam_id", "submission_id", "request_id", "item_seq",
            name="uq_ops_exam_save_event",
        ),
        Index("ix_ops_exam_save_exam_time", "exam_id", "occurred_at"),
        Index("ix_ops_exam_save_submission", "submission_id", "question_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    exam_id: Mapped[int] = mapped_column(Integer, nullable=False)
    submission_id: Mapped[int] = mapped_column(Integer, nullable=False)
    question_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_id: Mapped[str] = mapped_column(String(80), nullable=False)
    item_seq: Mapped[int] = mapped_column(Integer, default=0)
    entry: Mapped[str] = mapped_column(String(40), nullable=False)
    write_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expected_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    server_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), default="pending")
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovery_basis: Mapped[str | None] = mapped_column(String(80), nullable=True)


# ── 02 告警、通知、任务恢复与 04/08 控制面 ──────────────────────────────────


class OpsAlertRule(TimestampMixin, Base):
    __tablename__ = "ops_alert_rules"
    __table_args__ = (UniqueConstraint("name", name="uq_ops_alert_rule_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(160), default="")
    severity: Mapped[str] = mapped_column(String(8), default="P2")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    scope_type: Mapped[str] = mapped_column(String(30), default="global")
    scope_id: Mapped[str] = mapped_column(String(80), default="")
    condition: Mapped[dict] = mapped_column(JSON, default=dict)
    recovery: Mapped[dict] = mapped_column(JSON, default=dict)
    recipients: Mapped[list] = mapped_column(JSON, default=list)
    impact: Mapped[str] = mapped_column(String(255), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class OpsAlertEvent(TimestampMixin, Base):
    __tablename__ = "ops_alert_events"
    __table_args__ = (
        Index("ix_ops_alert_events_fingerprint_status", "fingerprint", "status"),
        Index("ix_ops_alert_events_rule_last_seen", "rule_name", "last_seen_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(160), nullable=False)
    rule_name: Mapped[str] = mapped_column(String(80), nullable=False)
    instance_id: Mapped[str] = mapped_column(String(120), default="")
    scope_type: Mapped[str] = mapped_column(String(30), default="global")
    scope_id: Mapped[str] = mapped_column(String(80), default="")
    severity: Mapped[str] = mapped_column(String(8), default="P2")
    status: Mapped[str] = mapped_column(String(20), default="firing")
    title: Mapped[str] = mapped_column(String(200), default="")
    summary: Mapped[str] = mapped_column(String(500), default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    impact: Mapped[dict] = mapped_column(JSON, default=dict)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    silent_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suppression_note: Mapped[str | None] = mapped_column(String(255), nullable=True)


class OpsAlertSilence(TimestampMixin, Base):
    __tablename__ = "ops_alert_silences"
    __table_args__ = (Index("ix_ops_alert_silences_window", "starts_at", "ends_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    scope_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    scope_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reason: Mapped[str] = mapped_column(String(255), default="")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class OpsNotificationChannel(TimestampMixin, Base):
    __tablename__ = "ops_notification_channels"
    __table_args__ = (UniqueConstraint("name", name="uq_ops_notification_channel_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # webhook/wecom/dingtalk/feishu/smtp
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    min_severity: Mapped[str] = mapped_column(String(8), default="P2")
    config: Mapped[dict] = mapped_column(JSON, default=dict)  # secret references only, never plaintext
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class OpsNotificationDelivery(TimestampMixin, Base):
    __tablename__ = "ops_notification_deliveries"
    __table_args__ = (
        UniqueConstraint("event_id", "phase", "channel_id", name="uq_ops_notification_delivery"),
        Index("ix_ops_notification_delivery_due", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("ops_alert_events.id", ondelete="CASCADE"), nullable=False)
    phase: Mapped[str] = mapped_column(String(20), nullable=False)  # trigger/escalation/recovery
    channel_id: Mapped[int] = mapped_column(ForeignKey("ops_notification_channels.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload_summary: Mapped[dict] = mapped_column(JSON, default=dict)


class OpsTaskExecution(TimestampMixin, Base):
    """Request -> logical task -> execution attempt chain (plan 02.3)."""

    __tablename__ = "ops_task_executions"
    __table_args__ = (
        Index("ix_ops_task_exec_task", "task_type", "task_id"),
        Index("ix_ops_task_exec_request", "request_id"),
        Index("ix_ops_task_exec_instance", "execution_instance"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), default="")
    request_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    client_idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    task_type: Mapped[str] = mapped_column(String(60), nullable=False)
    task_id: Mapped[str] = mapped_column(String(80), nullable=False)
    result_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt_no: Mapped[int] = mapped_column(Integer, default=0)
    worker_role: Mapped[str] = mapped_column(String(40), default="")
    execution_instance: Mapped[str] = mapped_column(String(120), default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str] = mapped_column(String(30), default="enqueued")
    error_class: Mapped[str | None] = mapped_column(String(80), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class OpsTaskRecoveryAudit(Base):
    __tablename__ = "ops_task_recovery_audits"
    __table_args__ = (
        UniqueConstraint("task_type", "task_id", "idempotency_key", name="uq_ops_task_recovery_idem"),
        Index("ix_ops_task_recovery_task", "task_type", "task_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    task_type: Mapped[str] = mapped_column(String(60), nullable=False)
    task_id: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str] = mapped_column(String(500), default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    before_state: Mapped[dict] = mapped_column(JSON, default=dict)
    after_state: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[str] = mapped_column(String(20), default="succeeded")
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OpsBackupHeartbeat(TimestampMixin, Base):
    __tablename__ = "ops_backup_heartbeats"
    __table_args__ = (
        UniqueConstraint("instance_id", "batch_id", name="uq_ops_backup_hb_batch"),
        Index("ix_ops_backup_hb_kind_reported", "kind", "reported_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # generate/offsite/verify/restore
    recovery_point_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="ok")
    manifest_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OpsOperatorGrant(TimestampMixin, Base):
    """Server-side ops permission grants; empty grant set for an admin means all."""

    __tablename__ = "ops_operator_grants"
    __table_args__ = (
        UniqueConstraint("user_id", "permission", name="uq_ops_operator_grant"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    permission: Mapped[str] = mapped_column(String(60), nullable=False)
    granted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class OpsMaintenanceControl(TimestampMixin, Base):
    __tablename__ = "ops_maintenance_controls"
    __table_args__ = (
        UniqueConstraint("operation_id", name="uq_ops_maintenance_operation"),
        Index("ix_ops_maintenance_instance_state", "instance_id", "state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(120), nullable=False)
    operation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(30), default="normal")
    target_version: Mapped[str] = mapped_column(String(80), default="")
    generation: Mapped[int] = mapped_column(Integer, default=1)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str] = mapped_column(String(500), default="")
    allowed_recovery: Mapped[str] = mapped_column(String(255), default="")
    note: Mapped[dict] = mapped_column(JSON, default=dict)
    state_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
