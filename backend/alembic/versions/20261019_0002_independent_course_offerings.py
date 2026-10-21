"""Independent course offering identity; preserve former class-derived read-only state."""
import os

from alembic import op
import sqlalchemy as sa

revision = '20261019_0002'
down_revision = '20261019_0001'
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    busy = db.scalar(sa.text("""SELECT COUNT(*) FROM admin_batches
        WHERE kind IN ('classes', 'class_students', 'students')
          AND status IN ('queued', 'preparing', 'applying')"""))
    if busy:
        raise RuntimeError('Finish confirmed legacy roster batches before teaching decoupling')
    active_exams = db.scalar(sa.text("""SELECT COUNT(*) FROM exam_submissions s
        JOIN exams e ON e.id=s.exam_id JOIN course_offerings o ON o.id=e.offering_id
        JOIN teaching_classes c ON c.id=o.teaching_class_id
        WHERE s.status='started' AND c.status='archived' AND o.status<>'archived'"""))
    if active_exams:
        raise RuntimeError('Archived legacy classes contain unfinished exams; resolve them before cutover')
    with op.batch_alter_table('course_offerings') as batch:
        batch.add_column(sa.Column('code', sa.String(80), nullable=True))
        batch.add_column(sa.Column('name', sa.String(160), nullable=True))
        batch.alter_column('teaching_class_id', existing_type=sa.Integer(), nullable=True)
        batch.create_unique_constraint('uq_offering_course_term_code', ['course_id', 'academic_term_id', 'code'])
    rows = list(db.execute(sa.text('''SELECT o.id,c.name,c.status FROM course_offerings o
        LEFT JOIN teaching_classes c ON c.id=o.teaching_class_id''')))
    for ident, name, class_status in rows:
        db.execute(sa.text('UPDATE course_offerings SET code=:code,name=:name WHERE id=:id'),
                   {'id': ident, 'code': f'LEGACY-{ident}', 'name': name or f'课程教学班 {ident}'})
        if class_status == 'archived':
            db.execute(sa.text("UPDATE course_offerings SET status='archived' WHERE id=:id"), {'id': ident})
            db.execute(sa.text('UPDATE offering_enrollments SET active_scope_key=NULL WHERE offering_id=:id'), {'id': ident})
    db.execute(sa.text("""UPDATE admin_batches SET status='expired',error_code='ROSTER_SCHEMA_CHANGED'
        WHERE kind IN ('classes','class_students','students') AND status='preview'"""))
    op.create_table('offering_roster_previews',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('offering_id', sa.Integer(), sa.ForeignKey('course_offerings.id'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('administrative_class_ids', sa.JSON(), nullable=False),
        sa.Column('explicit_student_ids', sa.JSON(), nullable=False),
        sa.Column('student_ids', sa.JSON(), nullable=False),
        sa.Column('snapshot_digest', sa.String(64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index('ix_offering_roster_previews_offering_id', 'offering_roster_previews', ['offering_id'])
    op.create_index('ix_offering_roster_previews_actor_id', 'offering_roster_previews', ['actor_id'])


def downgrade():
    if os.environ.get('DAI_MIGRATION_MODE') != 'disposable' or os.environ.get('DAI_ENVIRONMENT') == 'production':
        raise RuntimeError('Teaching decoupling downgrade is only permitted in disposable non-production databases')
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM course_offerings WHERE teaching_class_id IS NULL')):
        raise RuntimeError('Independent course offerings cannot be downgraded to legacy class-bound offerings')
    op.drop_table('offering_roster_previews')
    with op.batch_alter_table('course_offerings') as batch:
        batch.drop_constraint('uq_offering_course_term_code', type_='unique')
        batch.drop_column('name')
        batch.drop_column('code')
        batch.alter_column('teaching_class_id', existing_type=sa.Integer(), nullable=False)
