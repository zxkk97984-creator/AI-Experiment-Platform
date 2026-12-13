"""Add database-level makeup exam integrity.

Revision ID: 20261212_0002
Revises: 20261212_0001
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0002"
down_revision = "20261212_0001"
branch_labels = depends_on = None

FK_NAME = "fk_exams_makeup_for_id"
CHECK_NAME = "ck_exam_makeup_pair"


def _has_fk(inspector) -> bool:
    return any(
        fk.get("constrained_columns") == ["makeup_for_id"]
        for fk in inspector.get_foreign_keys("exams")
    )


def _has_check(inspector) -> bool:
    return any(
        check.get("name") == CHECK_NAME
        or CHECK_NAME in (check.get("sqltext") or "")
        for check in inspector.get_check_constraints("exams")
    )


def upgrade():
    inspector = sa.inspect(op.get_bind())
    missing_fk = not _has_fk(inspector)
    missing_check = not _has_check(inspector)
    if not missing_fk and not missing_check:
        return
    with op.batch_alter_table("exams", recreate="auto") as batch:
        if missing_fk:
            batch.create_foreign_key(
                FK_NAME, "exams", ["makeup_for_id"], ["id"], ondelete="RESTRICT"
            )
        if missing_check:
            batch.create_check_constraint(
                CHECK_NAME,
                "(makeup_for_id IS NULL AND makeup_rule IS NULL) OR "
                "(makeup_for_id IS NOT NULL AND makeup_rule IN ('highest', 'replace', 'capped'))",
            )


def downgrade():
    inspector = sa.inspect(op.get_bind())
    has_fk = _has_fk(inspector)
    has_check = _has_check(inspector)
    if not has_fk and not has_check:
        return
    with op.batch_alter_table("exams", recreate="auto") as batch:
        if has_check:
            batch.drop_constraint(CHECK_NAME, type_="check")
        if has_fk:
            batch.drop_constraint(FK_NAME, type_="foreignkey")
