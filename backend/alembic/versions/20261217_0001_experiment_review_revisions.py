"""普通实验评分修订号、追加式历史与幂等回执。

Revision ID: 20261217_0001
Revises: 20261214_0002
Create Date: 2026-12-17

- ``experiment_submissions.review_revision``：非空、默认 1；已有一次人工评分
  （score/reviewed_at 或非空 feedback）的历史行按实际基线初始化为 2，未评分
  行为 1。
- 新增 ``experiment_review_histories``：首次给分 / 改分 / 仅反馈分开追加，
  ``(submission_id, operation_id)`` 唯一用于重复请求返回原回执。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261217_0001"
down_revision = "20261214_0002"
branch_labels = None
depends_on = None

_TABLE = "experiment_review_histories"
_SUBMISSION_TABLE = "experiment_submissions"
_INDEX = "ix_experiment_review_history_submission_revision"
_UNIQUE = "uq_experiment_review_history_operation"


def _column_names(bind, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def _has_table(bind, table: str) -> bool:
    return table in sa.inspect(bind).get_table_names()


def _has_index(bind, table: str, name: str) -> bool:
    return any(index["name"] == name for index in sa.inspect(bind).get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    if "review_revision" not in _column_names(bind, _SUBMISSION_TABLE):
        with op.batch_alter_table(_SUBMISSION_TABLE) as batch:
            batch.add_column(sa.Column(
                "review_revision", sa.Integer(), nullable=False, server_default="1"
            ))
    if not _has_table(bind, _TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "submission_id", sa.Integer(),
                sa.ForeignKey("experiment_submissions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("action", sa.String(length=24), nullable=False),
            sa.Column("score_before", sa.Float(), nullable=True),
            sa.Column("score_after", sa.Float(), nullable=True),
            sa.Column("feedback_before", sa.Text(), nullable=True),
            sa.Column("feedback_after", sa.Text(), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("actor_role", sa.String(length=20), nullable=False),
            sa.Column(
                "reviewed_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True
            ),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("operation_id", sa.String(length=64), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True),
                nullable=False, server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True),
                nullable=False, server_default=sa.func.now(),
            ),
            sa.UniqueConstraint(
                "submission_id", "operation_id", name=_UNIQUE
            ),
        )
    if not _has_index(bind, _TABLE, _INDEX):
        op.create_index(_INDEX, _TABLE, ["submission_id", "revision"])
    # 历史记录按实际基线初始化：已有评分事实的行视为经过一次评分基线。
    bind.execute(sa.text(
        "UPDATE experiment_submissions SET review_revision = 2 "
        "WHERE review_revision = 1 AND ("
        "score IS NOT NULL OR reviewed_at IS NOT NULL "
        "OR (feedback IS NOT NULL AND feedback <> '')"
        ")"
    ))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, _TABLE):
        # The old schema can retain the current score, but cannot represent
        # grade changes, their reasons, or idempotency receipts. Check before
        # any DDL (MySQL implicitly commits DDL); see the quiesced migration
        # procedure in docs/backup-restore.md.
        if bind.scalar(sa.select(1).select_from(sa.table(_TABLE)).limit(1)) is not None:
            raise RuntimeError(
                "Cannot downgrade 20261217_0001: experiment review history exists. "
                "Use a forward migration or restore a verified pre-upgrade backup."
            )
        op.drop_table(_TABLE)
    if "review_revision" in _column_names(bind, _SUBMISSION_TABLE):
        with op.batch_alter_table(_SUBMISSION_TABLE) as batch:
            batch.drop_column("review_revision")
