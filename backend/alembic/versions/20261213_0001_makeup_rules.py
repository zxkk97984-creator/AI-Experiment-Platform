"""Require a rule for every retake and forbid self-reference."""
from alembic import op
import sqlalchemy as sa

revision = "20261213_0001"
down_revision = "20261212_0002"
branch_labels = depends_on = None
depends_on = None

OLD = "ck_exam_makeup_pair"
NEW = "ck_exam_makeup_rule_required"
PAIR = ("(makeup_for_id IS NULL AND makeup_rule IS NULL) OR "
        "(makeup_for_id IS NOT NULL AND makeup_rule IN ('highest', 'replace', 'capped'))")
STRICT = PAIR.replace("AND makeup_rule IN", "AND makeup_rule IS NOT NULL AND makeup_rule IN")


def change(up):
    bind = op.get_bind()
    old, new, rule = (OLD, NEW, STRICT) if up else (NEW, OLD, PAIR)
    if up and bind.scalar(sa.text("SELECT count(*) FROM exams WHERE makeup_for_id = id "
                                  "OR (makeup_for_id IS NOT NULL AND makeup_rule IS NULL)")):
        raise RuntimeError("请先修正补考自关联或缺失的计分规则")
    if bind.dialect.name == "mysql":
        # A committed ALTER may already have replaced the check before Alembic
        # recorded this revision. Do not attempt to drop the old check twice.
        checks = {c["name"] for c in sa.inspect(bind).get_check_constraints("exams")}
        if new in checks and old not in checks:
            return
        # MySQL CHECK cannot reference the AUTO_INCREMENT primary key.
        op.execute(f"ALTER TABLE exams DROP CHECK {old}, ADD CONSTRAINT {new} CHECK ({rule})")
    else:
        with op.batch_alter_table("exams") as batch:
            batch.drop_constraint(old, type_="check")
            batch.create_check_constraint(new, rule)
            if up:
                batch.create_check_constraint("ck_exam_no_self", "makeup_for_id <> id")
            else:
                batch.drop_constraint("ck_exam_no_self", type_="check")


def upgrade():
    change(True)


def downgrade():
    change(False)
