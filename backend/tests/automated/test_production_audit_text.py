from sqlalchemy.dialects import mysql

from app.models import ExamAnswer, ExamQuestion, JudgeQuestion, Lesson, Submission
from app.models.practice import PracticeSubmission
from app.schemas import ExamQuestionCreate, LessonCreate


def test_wide_text_models_use_mediumtext_on_mysql():
    dialect = mysql.dialect()
    for column in (Lesson.__table__.c.content, ExamQuestion.__table__.c.prompt,
                   ExamQuestion.__table__.c.starter_code, ExamQuestion.__table__.c.hidden_tests,
                   JudgeQuestion.__table__.c.starter_code, JudgeQuestion.__table__.c.hidden_tests,
                   Submission.__table__.c.code, ExamAnswer.__table__.c.code_answer,
                   PracticeSubmission.__table__.c.code):
        assert column.type.compile(dialect=dialect).upper() == "MEDIUMTEXT", column


def test_rich_text_accepts_72kb_and_rejects_above_two_mib():
    text = "a" * 72000
    assert LessonCreate(title="x", content=text).content == text
    assert ExamQuestionCreate(question_type="single_choice", prompt=text).prompt == text
    chinese = "汉" * 30000
    assert ExamQuestionCreate(question_type="single_choice", prompt=chinese).prompt == chinese
    try:
        ExamQuestionCreate(question_type="single_choice", prompt="汉" * 800000)
    except Exception:
        pass
    else:
        raise AssertionError("oversized rich text must be rejected before writing")


def test_mysql_downgrade_checks_every_text_in_bytes_before_first_alter(db_session_factory, monkeypatch):
    from uuid import uuid4

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    import pytest
    import sqlalchemy as sa

    from migration_stage_support import load_revision

    engine = db_session_factory.kw["bind"]
    if engine.dialect.name != "mysql":
        pytest.skip("Requires the disposable MySQL test database")
    migration = load_revision("20261222_0001")
    # Only short-lived, randomly named connection-local tables are touched.
    table = "tmp_text_guard_" + uuid4().hex
    monkeypatch.setattr(migration, "_NEW_COLUMNS", ())
    monkeypatch.setattr(migration, "_WIDE_TEXT_COLUMNS", ((table, "later", True), (table, "first", True)))
    ceiling = "汉" * 21845  # 65535 bytes; add one ASCII byte to cross the real TEXT limit
    with engine.connect() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql(f"CREATE TEMPORARY TABLE `{table}` (first MEDIUMTEXT, later MEDIUMTEXT) CHARACTER SET utf8mb4")
        conn.execute(sa.text(f"INSERT INTO `{table}` (first, later) VALUES (:fits, :oversize)"),
                     {"fits": ceiling, "oversize": ceiling + "!"})
        with pytest.raises(RuntimeError, match="later.*65535 bytes"):
            migration.downgrade()

        def types():
            return {c["name"]: str(c["type"]).upper() for c in sa.inspect(conn).get_columns(table)}

        assert types() == {"first": "MEDIUMTEXT", "later": "MEDIUMTEXT"}
        assert conn.exec_driver_sql(f"SELECT OCTET_LENGTH(first), OCTET_LENGTH(later) FROM `{table}`").one() == (65535, 65536)
        conn.execute(sa.text(f"UPDATE `{table}` SET later=:fits"), {"fits": ceiling})
        migration.downgrade()
        assert types() == {"first": "TEXT", "later": "TEXT"}
        assert conn.exec_driver_sql(f"SELECT first, later FROM `{table}`").one() == (ceiling, ceiling)
        conn.exec_driver_sql(f"DROP TEMPORARY TABLE `{table}`")
