"""Explicit reviewed legacy mappings; no guessed assignment or teaching-record merge."""
import os
from alembic import op
import sqlalchemy as sa

revision = '20261019_0003'
down_revision = '20261019_0002'
branch_labels = None
depends_on = None


def stamps():
    return [sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())]


def upgrade():
    op.create_table('legacy_administrative_class_mappings',
        sa.Column('legacy_class_id', sa.Integer(), sa.ForeignKey('teaching_classes.id'), primary_key=True),
        sa.Column('administrative_class_id', sa.Integer(), sa.ForeignKey('administrative_classes.id'), nullable=False),
        sa.Column('confirmed_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False), *stamps())
    op.create_index('ix_legacy_administrative_class_mappings_administrative_class_id',
                    'legacy_administrative_class_mappings', ['administrative_class_id'])
    op.create_table('administrative_migration_previews',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('selection', sa.JSON(), nullable=False),
        sa.Column('snapshot_digest', sa.String(64), nullable=False),
        sa.Column('outcome', sa.JSON(), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True), *stamps())
    op.create_index('ix_administrative_migration_previews_actor_id', 'administrative_migration_previews', ['actor_id'])


def downgrade():
    if os.environ.get('DAI_MIGRATION_MODE') != 'disposable' or os.environ.get('DAI_ENVIRONMENT') == 'production':
        raise RuntimeError('Administrative mapping downgrade is only allowed in disposable non-production databases')
    op.drop_table('administrative_migration_previews')
    op.drop_table('legacy_administrative_class_mappings')
