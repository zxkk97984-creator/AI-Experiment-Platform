"""Persist keyset cursors for bounded exam scans.

Without a persisted cursor, grading rows that stay in ``grading`` (waiting on
AI) permanently occupy the first scan window, so IDs beyond the window are
never visited. The scanner rotates through all IDs and wraps at the end.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261025_0005'
down_revision = '20261023_0004'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'scheduler_cursors',
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('last_id', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('name'),
    )


def downgrade():
    op.drop_table('scheduler_cursors')
