"""A retry must complete missing retake DDL, never silently lose uniqueness."""

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from migration_stage_support import load_revision

pytestmark = pytest.mark.no_auto_env_seed


@pytest.mark.parametrize("rule_present", [False, True])
def test_retry_finishes_retake_columns_and_unique_index(rule_present):
    migration = load_revision("20261212_0001")
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE gradebook_columns (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE exams (id INTEGER PRIMARY KEY, makeup_for_id INTEGER)")
        conn.exec_driver_sql("INSERT INTO exams VALUES (1, NULL), (2, 1)")
        if rule_present:
            conn.exec_driver_sql("ALTER TABLE exams ADD COLUMN makeup_rule VARCHAR(16)")
            conn.exec_driver_sql("UPDATE exams SET makeup_rule = 'highest' WHERE id = 2")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
        inspector = sa.inspect(conn)
        assert "makeup_rule" in {c["name"] for c in inspector.get_columns("exams")}
        assert "inactive" in {c["name"] for c in inspector.get_columns("gradebook_columns")}
        assert [(i["name"], i["column_names"]) for i in inspector.get_indexes("exams") if i["unique"]] == [
            ("uq_exam_makeup_for", ["makeup_for_id"])
        ]
        assert conn.exec_driver_sql("SELECT makeup_for_id, makeup_rule FROM exams WHERE id=2").one() == (
            1, "highest" if rule_present else None,
        )


def test_retry_keeps_existing_retake_link_and_generated_flags():
    migration = load_revision("20261213_0002")
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE exams (id INTEGER PRIMARY KEY, makeup_for_id INTEGER)")
        conn.exec_driver_sql("INSERT INTO exams VALUES (1, NULL), (2, 1)")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.exec_driver_sql(
            "SELECT id, makeup_for_id, is_original_exam, requires_original FROM exams ORDER BY id"
        ).all() == [(1, None, 1, 1), (2, 1, 0, 1)]
        assert [f["name"] for f in sa.inspect(conn).get_foreign_keys("exams")] == ["fk_exam_original_only"]


def test_retry_refuses_nonunique_index_with_reserved_name():
    migration = load_revision("20261212_0001")
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE gradebook_columns (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE exams (id INTEGER PRIMARY KEY, makeup_for_id INTEGER)")
        conn.exec_driver_sql("CREATE INDEX uq_exam_makeup_for ON exams (makeup_for_id)")
        with Operations.context(MigrationContext.configure(conn)), pytest.raises(RuntimeError, match="uq_exam_makeup_for"):
            migration.upgrade()


def test_retry_refuses_wrong_generated_expression():
    migration = load_revision("20261213_0002")
    with sa.create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE exams (id INTEGER PRIMARY KEY, makeup_for_id INTEGER, "
            "is_original_exam INTEGER GENERATED ALWAYS AS (1) STORED)"
        )
        with Operations.context(MigrationContext.configure(conn)), pytest.raises(RuntimeError, match="is_original_exam"):
            migration.upgrade()


def test_mysql_retry_does_not_drop_replaced_check(monkeypatch):
    from unittest.mock import Mock

    migration = load_revision("20261213_0001")
    bind = Mock()
    bind.dialect.name = "mysql"
    bind.scalar.return_value = 0
    op = Mock()
    op.get_bind.return_value = bind
    inspector = Mock()
    monkeypatch.setattr(migration, "op", op)
    monkeypatch.setattr(migration.sa, "inspect", lambda _: inspector)
    inspector.get_check_constraints.return_value = [{"name": migration.OLD}]
    migration.upgrade()
    inspector.get_check_constraints.return_value = [{"name": migration.NEW}]
    migration.upgrade()
    op.execute.assert_called_once()
    assert f"DROP CHECK {migration.OLD}" in op.execute.call_args.args[0]
