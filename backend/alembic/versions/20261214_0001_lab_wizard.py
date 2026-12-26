"""Private authoring progress, independent of validated assessments."""
from alembic import op
import sqlalchemy as sa

revision = "20261214_0001"
down_revision = "20261213_0002"
branch_labels = depends_on = None


_TABLE = "lab_wizard_drafts"


def _matches_draft_schema(inspector):
    columns = {c["name"]: c for c in inspector.get_columns(_TABLE)}
    expected = {"owner_id": sa.INTEGER, "entry_key": sa.VARCHAR,
                "revision": sa.INTEGER, "state": sa.JSON}
    if columns.keys() != expected.keys():
        return False
    for name, kind in expected.items():
        c = columns[name]
        if not isinstance(c["type"], kind) or c["nullable"] or c.get("computed"):
            return False
    return (
        columns["entry_key"]["type"].length == 64
        and inspector.get_pk_constraint(_TABLE)["constrained_columns"] == ["owner_id", "entry_key"]
        and not inspector.get_unique_constraints(_TABLE)
        and not any(i["unique"] for i in inspector.get_indexes(_TABLE))
        and not inspector.get_foreign_keys(_TABLE)
        and not inspector.get_check_constraints(_TABLE)
    )


def upgrade():
    # InnoDB commits CREATE TABLE before Alembic records the revision. A
    # restart at that boundary must keep the original table and its drafts.
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table(_TABLE):
        if not _matches_draft_schema(inspector):
            raise RuntimeError(f"Unexpected schema for {_TABLE}; inspect the existing draft table before retrying")
        return
    op.create_table(_TABLE,
        sa.Column("owner_id", sa.Integer(), primary_key=True),
        sa.Column("entry_key", sa.String(64), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False))


def downgrade():
    op.drop_table(_TABLE)
