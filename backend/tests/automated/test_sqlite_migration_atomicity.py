"""Exercise real SQLite batch migrations against pre-constraint exam rows."""

import shutil

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.database import create_engine_from_url
from migration_stage_support import BACKEND, historical_schema

pytestmark = pytest.mark.no_auto_env_seed
BEFORE_CHECKS = "20261212_0001"
WITH_CHECKS = "20261212_0002"


@pytest.fixture(scope="module")
def legacy_database(tmp_path_factory):
    path = tmp_path_factory.mktemp("sqlite-batch") / "legacy.db"
    historical_schema(path, BEFORE_CHECKS)
    return path


@pytest.fixture
def database(tmp_path, legacy_database):
    path = tmp_path / "migration.db"
    shutil.copyfile(legacy_database, path)
    url = f"sqlite:///{path}"
    config = Config()
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    config.attributes["database_url"] = url
    engine = create_engine_from_url(url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO courses (id, title) VALUES (1, 'course')")
            conn.exec_driver_sql("INSERT INTO exams (id, course_id, title) VALUES (1, 1, 'original')")
        yield config, engine
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("parent_id", "error", "message"),
    [
        (None, IntegrityError, "ck_exam_makeup_pair"),
        (99, RuntimeError, "foreign key.*exams"),
    ],
)
def test_failed_batch_preserves_schema_and_can_be_retried(database, parent_id, error, message):
    config, engine = database
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO exams (id, course_id, title, makeup_for_id, makeup_rule) "
            "VALUES (2, 1, 'retake', ?, 'highest')",
            (parent_id,),
        )
        original_ddl = conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='exams'").scalar_one()

    with pytest.raises(error, match=message):
        command.upgrade(config, WITH_CHECKS)

    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == BEFORE_CHECKS
        assert conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='exams'").scalar_one() == original_ddl
        assert not inspect(conn).has_table("_alembic_tmp_exams")
        assert conn.exec_driver_sql("SELECT makeup_for_id, makeup_rule FROM exams WHERE id=2").one() == (
            parent_id, "highest",
        )
        # Fix only the historical input; no DDL cleanup or re-stamping.
        conn.exec_driver_sql("UPDATE exams SET makeup_for_id=1 WHERE id=2")

    command.upgrade(config, WITH_CHECKS)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == WITH_CHECKS
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.exec_driver_sql("SELECT id, makeup_for_id FROM exams ORDER BY id").all() == [(1, None), (2, 1)]
        assert any(fk["name"] == "fk_exams_makeup_for_id" for fk in inspect(conn).get_foreign_keys("exams"))


def test_later_failure_keeps_completed_revision(database):
    config, engine = database
    with engine.begin() as conn:
        # The initial pair CHECK allows NULL; the next revision rejects it.
        conn.exec_driver_sql(
            "INSERT INTO exams (id, course_id, title, makeup_for_id) VALUES (2, 1, 'retake', 1)"
        )
    with pytest.raises(RuntimeError, match="缺失的计分规则"):
        command.upgrade(config, "20261213_0001")

    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == WITH_CHECKS
        conn.exec_driver_sql("UPDATE exams SET makeup_rule='highest' WHERE id=2")
    command.upgrade(config, "head")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.exec_driver_sql("SELECT id, is_original_exam FROM exams ORDER BY id").all() == [(1, 1), (2, 0)]
