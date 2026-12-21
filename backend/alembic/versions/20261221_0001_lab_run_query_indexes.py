"""补充 lab_runs / lab_submissions 高频关联列索引。

Revision ID: 20261221_0001
Revises: 20261217_0001
Create Date: 2026-12-21

- ``lab_runs.record_id`` -> ``ix_lab_runs_record_id``
- ``lab_runs.submission_id`` -> ``ix_lab_runs_submission_id``
- ``lab_submissions.current_run_id`` -> ``ix_lab_submissions_current_run_id``
"""

from alembic import op
import sqlalchemy as sa


revision = "20261221_0001"
down_revision = "20261217_0001"
branch_labels = None
depends_on = None

_INDEXES = (
    ("lab_runs", "ix_lab_runs_record_id", ["record_id"]),
    ("lab_runs", "ix_lab_runs_submission_id", ["submission_id"]),
    ("lab_submissions", "ix_lab_submissions_current_run_id", ["current_run_id"]),
)


def _has_index(bind, table: str, name: str) -> bool:
    return any(index["name"] == name for index in sa.inspect(bind).get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    for table, name, columns in _INDEXES:
        if not _has_index(bind, table, name):
            op.create_index(name, table, columns)


def downgrade() -> None:
    bind = op.get_bind()
    for table, name, _columns in reversed(_INDEXES):
        if _has_index(bind, table, name):
            op.drop_index(name, table_name=table)
