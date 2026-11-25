"""lab progression contract: staged-learning persistence

分关学习 P0 契约迁移（规格 §6.1 / §6.2）：新增四张状态表并扩展
``kernel_executions`` 与 ``lab_records``。纯增量、不改动已有数据：

- ``lab_stage_attempts``   每次检查尝试 / 教师决定（追加保存）
- ``lab_stage_progress``   学生每关当前有效状态（record_id + stage_id 唯一）
- ``lab_recoveries``       前置状态恢复批次（活动批次唯一）
- ``lab_stage_feedback``   AI 学习反馈缓存（输入摘要唯一）
- ``kernel_executions``    + stage_id / evidence / evidence_digest
- ``lab_records``          + progression_revision / kernel_generation /
                            runtime_state / active_recovery_id

跨 SQLite 与 MySQL 兼容：JSON、MEDIUMTEXT 变体、batch_alter_table 均沿用现有
迁移写法；未引入数据回填，历史实验读取不受影响（新列全部带默认值或可空）。

Revision ID: 20261102_0002
Revises: 20261102_0001
Create Date: 2026-11-02 20:36:44.187361
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "20261102_0002"
down_revision = "20261102_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lab_recoveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("assessment_id", sa.Integer(), nullable=False),
        sa.Column("active_record_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("target_stage_id", sa.String(length=64), nullable=True),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("cursor", sa.JSON(), nullable=False),
        sa.Column("current_execution_id", sa.Integer(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("client_request_id", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.String(length=1000), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_lab_recovery_status",
        ),
        sa.ForeignKeyConstraint(["active_record_id"], ["experiment_records.id"]),
        sa.ForeignKeyConstraint(["assessment_id"], ["lab_assessments.id"]),
        sa.ForeignKeyConstraint(["current_execution_id"], ["kernel_executions.id"]),
        sa.ForeignKeyConstraint(["record_id"], ["experiment_records.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("active_record_id", name="uq_lab_recovery_active_record"),
        sa.UniqueConstraint("record_id", "client_request_id", name="uq_lab_recovery_request"),
    )
    op.create_index(op.f("ix_lab_recoveries_record_id"), "lab_recoveries", ["record_id"], unique=False)
    op.create_index("ix_lab_recovery_status_created", "lab_recoveries", ["status", "created_at"], unique=False)

    op.create_table(
        "lab_stage_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("assessment_id", sa.Integer(), nullable=False),
        sa.Column("stage_id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.Integer(), nullable=True),
        sa.Column("kernel_generation", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("evidence_digest", sa.String(length=64), nullable=True),
        sa.Column("evidence_ref", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("decision_reason", sa.String(length=2000), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("client_request_id", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('confirm', 'revoke')",
            name="ck_lab_stage_attempt_decision",
        ),
        sa.CheckConstraint(
            "source IN ('auto', 'manual', 'teacher')",
            name="ck_lab_stage_attempt_source",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'passed', 'failed', 'error', 'superseded')",
            name="ck_lab_stage_attempt_status",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["assessment_id"], ["lab_assessments.id"]),
        sa.ForeignKeyConstraint(["execution_id"], ["kernel_executions.id"]),
        sa.ForeignKeyConstraint(["record_id"], ["experiment_records.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("actor_id", "client_request_id", name="uq_lab_stage_attempt_request"),
        sa.UniqueConstraint(
            "execution_id", "stage_id", "input_digest", name="uq_lab_stage_attempt_auto"
        ),
    )
    op.create_index("ix_lab_stage_attempt_record_stage", "lab_stage_attempts", ["record_id", "stage_id", "created_at"], unique=False)
    op.create_index("ix_lab_stage_attempt_status", "lab_stage_attempts", ["status", "created_at"], unique=False)
    op.create_index(op.f("ix_lab_stage_attempts_record_id"), "lab_stage_attempts", ["record_id"], unique=False)

    op.create_table(
        "lab_stage_feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("assessment_id", sa.Integer(), nullable=False),
        sa.Column("stage_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("model_digest", sa.String(length=64), nullable=True),
        sa.Column("content", sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql"), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'failed', 'stale')",
            name="ck_lab_stage_feedback_status",
        ),
        sa.ForeignKeyConstraint(["assessment_id"], ["lab_assessments.id"]),
        sa.ForeignKeyConstraint(["record_id"], ["experiment_records.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["lab_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "record_id", "stage_id", "input_digest", name="uq_lab_stage_feedback_digest"
        ),
    )
    op.create_index(op.f("ix_lab_stage_feedback_record_id"), "lab_stage_feedback", ["record_id"], unique=False)
    op.create_index("ix_lab_stage_feedback_stage_created", "lab_stage_feedback", ["record_id", "stage_id", "created_at"], unique=False)

    op.create_table(
        "lab_stage_progress",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("assessment_id", sa.Integer(), nullable=False),
        sa.Column("stage_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("latest_attempt_id", sa.Integer(), nullable=True),
        sa.Column("passed_attempt_id", sa.Integer(), nullable=True),
        sa.Column("input_digest", sa.String(length=64), nullable=True),
        sa.Column("stale_reason", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('locked', 'available', 'in_progress', 'failed', 'passed',"
            " 'teacher_confirmed', 'stale')",
            name="ck_lab_stage_progress_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_lab_stage_progress_attempts"),
        sa.ForeignKeyConstraint(["assessment_id"], ["lab_assessments.id"]),
        sa.ForeignKeyConstraint(["latest_attempt_id"], ["lab_stage_attempts.id"]),
        sa.ForeignKeyConstraint(["passed_attempt_id"], ["lab_stage_attempts.id"]),
        sa.ForeignKeyConstraint(["record_id"], ["experiment_records.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_id", "stage_id", name="uq_lab_stage_progress_record_stage"),
    )
    op.create_index(op.f("ix_lab_stage_progress_record_id"), "lab_stage_progress", ["record_id"], unique=False)
    op.create_index("ix_lab_stage_progress_record_status", "lab_stage_progress", ["record_id", "status"], unique=False)

    with op.batch_alter_table("kernel_executions") as batch_op:
        batch_op.add_column(sa.Column("stage_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("evidence", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("evidence_digest", sa.String(length=64), nullable=True))
    op.create_index(op.f("ix_kernel_executions_stage_id"), "kernel_executions", ["stage_id"], unique=False)

    with op.batch_alter_table("lab_records") as batch_op:
        batch_op.add_column(sa.Column("progression_revision", sa.Integer(), server_default=sa.text("0"), nullable=False))
        batch_op.add_column(sa.Column("kernel_generation", sa.Integer(), server_default=sa.text("0"), nullable=False))
        batch_op.add_column(sa.Column("runtime_state", sa.String(length=24), server_default="none", nullable=False))
        batch_op.add_column(sa.Column("active_recovery_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    # 只回滚本迁移新增的对象；先删列再删表，顺序与 upgrade 相反。
    with op.batch_alter_table("lab_records") as batch_op:
        batch_op.drop_column("active_recovery_id")
        batch_op.drop_column("runtime_state")
        batch_op.drop_column("kernel_generation")
        batch_op.drop_column("progression_revision")

    op.drop_index(op.f("ix_kernel_executions_stage_id"), table_name="kernel_executions")
    with op.batch_alter_table("kernel_executions") as batch_op:
        batch_op.drop_column("evidence_digest")
        batch_op.drop_column("evidence")
        batch_op.drop_column("stage_id")

    op.drop_index("ix_lab_stage_progress_record_status", table_name="lab_stage_progress")
    op.drop_index(op.f("ix_lab_stage_progress_record_id"), table_name="lab_stage_progress")
    op.drop_table("lab_stage_progress")

    op.drop_index("ix_lab_stage_feedback_stage_created", table_name="lab_stage_feedback")
    op.drop_index(op.f("ix_lab_stage_feedback_record_id"), table_name="lab_stage_feedback")
    op.drop_table("lab_stage_feedback")

    op.drop_index(op.f("ix_lab_stage_attempts_record_id"), table_name="lab_stage_attempts")
    op.drop_index("ix_lab_stage_attempt_status", table_name="lab_stage_attempts")
    op.drop_index("ix_lab_stage_attempt_record_stage", table_name="lab_stage_attempts")
    op.drop_table("lab_stage_attempts")

    op.drop_index("ix_lab_recovery_status_created", table_name="lab_recoveries")
    op.drop_index(op.f("ix_lab_recoveries_record_id"), table_name="lab_recoveries")
    op.drop_table("lab_recoveries")
