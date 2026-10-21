"""Independent long-lived administrative identities (no inferred legacy mapping).

Revision ID: 20261019_0001
Revises: 20261014_0002
"""
import os

from alembic import op
import sqlalchemy as sa

revision = '20261019_0001'
down_revision = '20261014_0002'
branch_labels = None
depends_on = None


def _timestamps():
    return [sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())]


def upgrade():
    op.create_table('majors',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(80), nullable=False),
        sa.Column('name', sa.String(160), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        *_timestamps(),
        sa.UniqueConstraint('code', name='uq_major_code'),
        sa.CheckConstraint("status IN ('active', 'archived')", name='ck_major_status'))
    op.create_table('administrative_classes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('major_id', sa.Integer(), sa.ForeignKey('majors.id'), nullable=False),
        sa.Column('code', sa.String(80), nullable=False),
        sa.Column('name', sa.String(160), nullable=False),
        sa.Column('entry_year', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        *_timestamps(),
        sa.UniqueConstraint('code', name='uq_administrative_class_code'),
        sa.CheckConstraint('entry_year BETWEEN 1900 AND 9999', name='ck_administrative_class_year'),
        sa.CheckConstraint("status IN ('active', 'archived')", name='ck_administrative_class_status'))
    op.create_index('ix_administrative_classes_major_year', 'administrative_classes', ['major_id', 'entry_year'])
    op.create_table('administrative_class_memberships',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('administrative_class_id', sa.Integer(), sa.ForeignKey('administrative_classes.id'), nullable=False),
        sa.Column('student_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('active_student_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('joined_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('left_at', sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint('active_student_id', name='uq_administrative_active_student'),
        sa.CheckConstraint("status IN ('active', 'removed', 'transferred')", name='ck_administrative_member_status'),
        sa.CheckConstraint(
            "(status = 'active' AND active_student_id IS NOT NULL AND active_student_id = student_id AND left_at IS NULL) "
            "OR (status <> 'active' AND active_student_id IS NULL AND left_at IS NOT NULL)",
            name='ck_administrative_member_active_key'))
    op.create_index('ix_administrative_member_class_status', 'administrative_class_memberships', ['administrative_class_id', 'status'])
    op.create_index('ix_administrative_member_student', 'administrative_class_memberships', ['student_id'])


def downgrade():
    if os.environ.get('DAI_MIGRATION_MODE') != 'disposable' or os.environ.get('DAI_ENVIRONMENT') == 'production':
        raise RuntimeError('Administrative identity downgrade is only permitted in a disposable non-production database')
    op.drop_table('administrative_class_memberships')
    op.drop_table('administrative_classes')
    op.drop_table('majors')
