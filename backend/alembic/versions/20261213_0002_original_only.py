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
    # MySQL emits four ALTERs here. Resume a partially applied revision
    # without replacing generated values or dropping an existing constraint.
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"]: c for c in inspector.get_columns("exams")}
    unique = {u["name"]: u["column_names"] for u in inspector.get_unique_constraints("exams")}
    fks = {f["name"]: f for f in inspector.get_foreign_keys("exams")}
    target = ["id", "is_original_exam"]
    source = ["makeup_for_id", "requires_original"]
    fk = fks.get("fk_exam_original_only")
    if "uq_exam_original_flag" in unique and unique["uq_exam_original_flag"] != target:
        raise RuntimeError("uq_exam_original_flag 与预期定义不一致，请先核对")
    if fk and (fk["constrained_columns"] != source or fk["referred_table"] != "exams"
               or fk["referred_columns"] != target or fk.get("options", {}).get("ondelete", "RESTRICT") != "RESTRICT"):
        raise RuntimeError("fk_exam_original_only 与预期定义不一致，请先核对")
    with op.batch_alter_table("exams") as batch:
        for name, expression in (("is_original_exam", "makeup_for_id IS NULL"), ("requires_original", "1")):
            if name not in columns:
                batch.add_column(sa.Column(name, sa.Integer(), sa.Computed(expression, persisted=True)))
                continue
            definition = columns[name].get("computed") or {}
            # MySQL wraps expressions in parentheses and quotes identifiers.
            sql = definition.get("sqltext", "").replace("`", "").strip("() ").lower()
            if not definition.get("persisted") or sql != expression.lower():
                raise RuntimeError(f"exams.{name} 不是预期的存储生成列，请先核对")
        if "uq_exam_original_flag" not in unique:
            batch.create_unique_constraint("uq_exam_original_flag", target)
        if not fk:
            batch.create_foreign_key("fk_exam_original_only", "exams", source, target, ondelete="RESTRICT")


def downgrade():
    with op.batch_alter_table("exams") as batch:
        batch.drop_constraint("fk_exam_original_only", type_="foreignkey")
        batch.drop_constraint("uq_exam_original_flag", type_="unique")
        batch.drop_column("requires_original")
        batch.drop_column("is_original_exam")
