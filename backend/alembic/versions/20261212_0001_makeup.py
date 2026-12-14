"""Keep one makeup per original exam and preserve disabled grade columns."""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0001"
down_revision = "20261210_0001"
branch_labels = depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    # MySQL commits each DDL separately; the first column alone is not a completion marker.
    columns = {c["name"] for c in inspector.get_columns("exams")}
    index = next((i for i in inspector.get_indexes("exams") if i["name"] == "uq_exam_makeup_for"), None)
    if index and (not index["unique"] or index["column_names"] != ["makeup_for_id"]):
        raise RuntimeError("uq_exam_makeup_for 不符合补考唯一索引定义，请先核对")
    if "makeup_for_id" not in columns:
        op.add_column('exams', sa.Column('makeup_for_id', sa.Integer()))
    if "makeup_rule" not in columns:
        op.add_column('exams', sa.Column('makeup_rule', sa.String(16)))
    if index is None:
        op.create_index('uq_exam_makeup_for', 'exams', ['makeup_for_id'], unique=True)
    if "inactive" not in {c['name'] for c in inspector.get_columns('gradebook_columns')}:
        op.add_column('gradebook_columns', sa.Column('inactive', sa.Boolean(), nullable=False, server_default=sa.text('0')))


def downgrade():
    op.drop_index('uq_exam_makeup_for', table_name='exams')
    op.drop_column('exams', 'makeup_rule')
    op.drop_column('exams', 'makeup_for_id')
    op.drop_column('gradebook_columns', 'inactive')
