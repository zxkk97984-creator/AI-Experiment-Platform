"""Align SQLite integer primary keys with the ORM.

Revision ID: 20261210_0001
Revises: 20261208_0001
"""

from alembic import op
import sqlalchemy as sa


revision = "20261210_0001"
down_revision = "20261208_0001"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("environment_build_jobs", "id"),
    ("environment_profiles", "id"),
    ("environment_versions", "id"),
    ("notifications", "id"),
    ("notification_reads", "notification_id"),
    ("package_catalog", "id"),
)


def _alter_sqlite_columns(existing_type, new_type) -> None:
    if op.get_context().dialect.name != "sqlite":
        return
    for table, column in _COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(column, existing_type=existing_type, type_=new_type)


def upgrade() -> None:
    _alter_sqlite_columns(sa.BigInteger(), sa.Integer())


def downgrade() -> None:
    _alter_sqlite_columns(sa.Integer(), sa.BigInteger())
