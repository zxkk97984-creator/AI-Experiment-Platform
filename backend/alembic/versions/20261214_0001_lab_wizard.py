"""Private authoring progress, independent of validated assessments."""
from alembic import op
import sqlalchemy as sa

revision = "20261214_0001"
down_revision = "20261213_0002"
branch_labels = depends_on = None


def upgrade():
    op.create_table("lab_wizard_drafts",
        sa.Column("owner_id", sa.Integer(), primary_key=True),
        sa.Column("entry_key", sa.String(64), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False))


def downgrade():
    op.drop_table("lab_wizard_drafts")
