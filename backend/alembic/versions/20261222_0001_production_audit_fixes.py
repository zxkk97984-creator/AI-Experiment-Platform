"""Production audit schema fixes: AI settlement quote fields and wide text columns.

Revision ID: 20261222_0001
Revises: 20261221_0001
Create Date: 2026-12-22

- PracticeSubmission: per-admission AI budget quote and one-time settlement marker.
- CodeGrade: provider token usage recorded with the grading terminal transaction.
- User-authored long text/code columns upgraded to MySQL MEDIUMTEXT.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "20261222_0001"
down_revision = "20261221_0001"
branch_labels = None
depends_on = None

_NEW_COLUMNS = (
    ("practice_submissions", "ai_reserved_tokens", sa.Column("ai_reserved_tokens", sa.Integer(), nullable=True)),
    ("practice_submissions", "ai_price_per_1k", sa.Column("ai_price_per_1k", sa.Float(), nullable=True)),
    ("practice_submissions", "ai_actual_tokens", sa.Column("ai_actual_tokens", sa.Integer(), nullable=True)),
    ("practice_submissions", "ai_settled_at", sa.Column("ai_settled_at", sa.DateTime(timezone=True), nullable=True)),
    ("code_grades", "ai_token_usage", sa.Column("ai_token_usage", sa.Integer(), nullable=True)),
)

_WIDE_TEXT_COLUMNS = (
    ("lessons", "content", True),
    ("judge_questions", "starter_code", True),
    ("judge_questions", "hidden_tests", False),
    ("judge_questions", "reference_solution", True),
    ("submissions", "code", False),
    ("exam_questions", "prompt", False),
    ("exam_questions", "starter_code", True),
    ("exam_questions", "hidden_tests", True),
    ("exam_questions", "reference_solution", True),
    ("exam_answers", "code_answer", True),
    ("practice_submissions", "code", False),
)


def _columns(inspector, table):
    return {column["name"]: column for column in inspector.get_columns(table)}


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table, name, column in _NEW_COLUMNS:
        if name not in _columns(inspector, table):
            op.add_column(table, column)
    if bind.dialect.name == "mysql":
        inspector = sa.inspect(bind)
        for table, column, nullable in _WIDE_TEXT_COLUMNS:
            existing = _columns(inspector, table).get(column)
            if existing is None:
                continue
            if "mediumtext" in str(existing["type"]).lower():
                continue
            op.alter_column(
                table, column,
                existing_type=sa.Text(), type_=mysql.MEDIUMTEXT(),
                existing_nullable=nullable,
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # The aggregate usage ledger survives this downgrade, but the previous
    # schema has nowhere to retain a reservation, settlement receipt or meter.
    # A downgrade/re-upgrade would let a replay settle that submission again.
    # Check all present columns before the first DDL (MySQL implicitly commits).
    by_table = {}
    for table, name, _ in _NEW_COLUMNS:
        by_table.setdefault(table, []).append(name)
    for table, names in by_table.items():
        existing = _columns(inspector, table)
        columns = [sa.column(name) for name in names if name in existing]
        if not columns:
            continue
        target = sa.table(table, *columns)
        recorded = sa.or_(*(column.is_not(None) for column in target.c))
        if bind.scalar(sa.select(1).select_from(target).where(recorded).limit(1)) is not None:
            raise RuntimeError(
                f"Cannot downgrade 20261222_0001: {table} contains AI accounting evidence. "
                "Use a forward migration or restore a verified pre-upgrade backup."
            )
    if bind.dialect.name == "mysql":
        # TEXT is capped at 65,535 bytes, not characters. MySQL DDL implicitly
        # commits, so verify every candidate before altering the first column.
        narrow = []
        for table, column, nullable in reversed(_WIDE_TEXT_COLUMNS):
            existing = _columns(inspector, table).get(column)
            if existing is None or "mediumtext" not in str(existing["type"]).lower():
                continue
            oversized = bind.scalar(sa.text(
                f"SELECT 1 FROM `{table}` WHERE OCTET_LENGTH(`{column}`) > 65535 LIMIT 1"
            ))
            if oversized:
                raise RuntimeError(f"{table}.{column} contains text longer than 65535 bytes")
            narrow.append((table, column, nullable))
        for table, column, nullable in narrow:
            op.alter_column(
                table, column,
                existing_type=mysql.MEDIUMTEXT(), type_=sa.Text(),
                existing_nullable=nullable,
            )
    inspector = sa.inspect(bind)
    for table, name, _column in reversed(_NEW_COLUMNS):
        if name in _columns(inspector, table):
            op.drop_column(table, name)
