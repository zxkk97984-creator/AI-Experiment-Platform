"""Index durable setup and trial scans by stage, without indexing heartbeats."""

from alembic import op
import sqlalchemy as sa

revision = "20261214_0002"
down_revision = "20261214_0001"
branch_labels = None
depends_on = None

_INDEXES = (
    ("ai_grading_setup_jobs", "ix_ai_setup_jobs_stage"),
    ("rubric_trial_runs", "ix_rubric_trial_runs_stage"),
)


def _present(table: str, name: str) -> bool:
    # MySQL commits DDL individually. A retry may find only the first index.
    for index in sa.inspect(op.get_bind()).get_indexes(table):
        if index["name"] == name:
            if index["column_names"] != ["stage"] or index["unique"]:
                raise RuntimeError(f"Unexpected definition for {table}.{name}")
            return True
    return False


def upgrade() -> None:
    # An unpublished preview used the same revision ID as the wizard migration.
    # Never silently advance an ambiguous database or rewrite its version.
    if not sa.inspect(op.get_bind()).has_table("lab_wizard_drafts"):
        raise RuntimeError(
            "20261214_0001 is missing lab_wizard_drafts; check for an older "
            "recovery-index preview before upgrading."
        )
    for table, name in _INDEXES:
        if not _present(table, name):
            op.create_index(name, table, ["stage"])


def downgrade() -> None:
    for table, name in reversed(_INDEXES):
        if _present(table, name):
            op.drop_index(name, table_name=table)
