"""Downgrading must not erase the only durable AI quote, receipt or provider meter."""
import shutil
from datetime import datetime

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.database import create_engine_from_url
from app.models import CodeGrade, QuestionRubric, User
from app.models.practice import PracticeProblem, PracticeSubmission, PracticeUsageLog
from app.services.practice_service import settle_practice_ai_usage
from migration_stage_support import BACKEND, historical_schema

REVISION = "20261222_0001"
PREVIOUS = "20261221_0001"
pytestmark = pytest.mark.no_auto_env_seed


@pytest.fixture(scope="module")
def accounted_schema(tmp_path_factory):
    path = tmp_path_factory.mktemp("ai-receipt") / "seed.db"
    historical_schema(path, REVISION)
    engine = create_engine_from_url(f"sqlite:///{path}")
    with Session(engine) as db:
        user = User(id=1, username="meter", password_hash="x", real_name="Meter", role="student")
        db.add(user)
        db.flush()
        db.add(PracticeProblem(id=1, title="meter", prompt="test", created_by_id=user.id))
        db.flush()
        db.add(PracticeSubmission(id=1, problem_id=1, student_id=user.id, grading_mode="ai", code="pass",
                                  client_request_id="test", request_digest="a" * 64))
        db.add(QuestionRubric(id=1, practice_problem_id=1, version=1, source_hash="b" * 64,
                              source_snapshot={}, rubric_json={}, model_name="test"))
        db.flush()
        db.add(CodeGrade(practice_submission_id=1, rubric_id=1, mode="ai"))
        db.commit()
    engine.dispose()
    return path


@pytest.fixture
def database(tmp_path, accounted_schema):
    path = tmp_path / "case.db"
    shutil.copyfile(accounted_schema, path)
    url = f"sqlite:///{path}"
    config = Config()
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    config.attributes["database_url"] = url
    engine = create_engine_from_url(url)
    try:
        yield config, engine
    finally:
        engine.dispose()


@pytest.mark.parametrize(("table", "column", "value"), [
    ("practice_submissions", "ai_reserved_tokens", 0),
    ("practice_submissions", "ai_price_per_1k", 0.0),
    ("practice_submissions", "ai_actual_tokens", 0),
    ("practice_submissions", "ai_settled_at", datetime(2026, 12, 1, 12, 0)),
    ("code_grades", "ai_token_usage", 0),
])
def test_refuses_loss_even_for_zero_usage(database, table, column, value):
    config, engine = database
    with engine.begin() as conn:
        tab = sa.Table(table, sa.MetaData(), autoload_with=conn)
        conn.execute(tab.update().values({column: value}))
    with pytest.raises(RuntimeError, match=table):
        command.downgrade(config, PREVIOUS)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == REVISION
        assert conn.scalar(sa.select(tab.c[column])) == value
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_metadata_free_rows_can_round_trip(database):
    config, engine = database
    command.downgrade(config, PREVIOUS)
    with engine.connect() as conn:
        assert "ai_settled_at" not in {c["name"] for c in sa.inspect(conn).get_columns("practice_submissions")}
        assert conn.exec_driver_sql("SELECT count(*) FROM code_grades").scalar_one() == 1
    command.upgrade(config, REVISION)
    with Session(engine) as db:
        assert db.get(PracticeSubmission, 1).ai_settled_at is None
        assert db.scalar(sa.select(CodeGrade)).ai_token_usage is None


def test_rejected_rollback_keeps_replay_idempotent(database):
    config, engine = database
    with Session(engine) as db:
        row = db.get(PracticeSubmission, 1)
        row.ai_reserved_tokens, row.ai_price_per_1k = 6000, 0.02
        db.add(PracticeUsageLog(date=row.created_at.date(), scope="platform", student_id=0,
                                metric="ai_tokens", amount=6000))
        db.commit()
        assert settle_practice_ai_usage(db, 1, actual_tokens=7000, fallback_reserved_tokens=6000)
    with pytest.raises(RuntimeError, match="practice_submissions"):
        command.downgrade(config, PREVIOUS)
    with Session(engine) as db:
        assert not settle_practice_ai_usage(db, 1, actual_tokens=7000, fallback_reserved_tokens=6000)
        assert db.scalar(sa.select(PracticeUsageLog.amount)) == 7000


def test_mysql_preflight_precedes_implicitly_committed_ddl(db_session_factory, monkeypatch):
    from uuid import uuid4

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from migration_stage_support import load_revision

    engine = db_session_factory.kw["bind"]
    if engine.dialect.name != "mysql":
        pytest.skip("Requires the disposable MySQL test database")

    migration = load_revision(REVISION)
    name = "tmp_meter_" + uuid4().hex
    monkeypatch.setattr(migration, "_NEW_COLUMNS", ((name, "used", None),))
    monkeypatch.setattr(migration, "_WIDE_TEXT_COLUMNS", ((name, "body", True),))
    with engine.connect() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql(f"CREATE TEMPORARY TABLE `{name}` (body MEDIUMTEXT, used INT)")
        try:
            conn.exec_driver_sql(f"INSERT INTO `{name}` VALUES ('original', 0)")
            with pytest.raises(RuntimeError, match=name):
                migration.downgrade()
            assert conn.exec_driver_sql(f"SELECT body, used FROM `{name}`").one() == ("original", 0)
            assert str(sa.inspect(conn).get_columns(name)[0]["type"]).upper() == "MEDIUMTEXT"
        finally:
            conn.exec_driver_sql(f"DROP TEMPORARY TABLE IF EXISTS `{name}`")
