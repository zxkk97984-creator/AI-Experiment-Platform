"""An exam cannot be its own retake or the retake of a retake."""
from alembic import op
import sqlalchemy as sa

revision = "20261213_0002"
down_revision = "20261213_0001"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().scalar(sa.text(
        "SELECT count(*) FROM exams e JOIN exams p ON e.makeup_for_id=p.id "
        "WHERE p.makeup_for_id IS NOT NULL"
    )):
        raise RuntimeError("请先解除补考自关联或多级补考")
    with op.batch_alter_table("exams") as batch:
        batch.add_column(sa.Column("is_original_exam", sa.Integer(),
                                   sa.Computed("makeup_for_id IS NULL", persisted=True)))
        batch.add_column(sa.Column("requires_original", sa.Integer(), sa.Computed("1", persisted=True)))
        batch.create_unique_constraint("uq_exam_original_flag", ["id", "is_original_exam"])
        batch.create_foreign_key("fk_exam_original_only", "exams",
                                 ["makeup_for_id", "requires_original"], ["id", "is_original_exam"],
                                 ondelete="RESTRICT")


def downgrade():
    with op.batch_alter_table("exams") as batch:
        batch.drop_constraint("fk_exam_original_only", type_="foreignkey")
        batch.drop_constraint("uq_exam_original_flag", type_="unique")
        batch.drop_column("requires_original")
        batch.drop_column("is_original_exam")
