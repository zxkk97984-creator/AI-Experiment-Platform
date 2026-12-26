"""A schema upgrade must recover when MySQL commits CREATE TABLE before Alembic stamps it."""
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from migration_stage_support import historical_schema, load_revision, migrate_file

REV = "20261214_0001"
PREVIOUS = "20261213_0002"
TABLE = "lab_wizard_drafts"
pytestmark = pytest.mark.no_auto_env_seed


def test_restart_from_predecessor_preserves_existing_draft(tmp_path):
    path = tmp_path / "wizard-retry.db"
    historical_schema(path, PREVIOUS)
    engine = sa.create_engine(f"sqlite:///{path}")
    try:
        # Recreate the committed InnoDB DDL / old version-table boundary.
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            load_revision(REV).upgrade()
            conn.exec_driver_sql(
                "INSERT INTO lab_wizard_drafts VALUES (7, 'lesson:7', 3, '{\"step\":2}')"
            )
            assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == PREVIOUS
        migrate_file(path, "upgrade", "head")
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT * FROM lab_wizard_drafts").one() == (
                7, "lesson:7", 3, '{"step":2}',
            )
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "key_type,pk,extra",
    [
        ("VARCHAR(32)", "owner_id,entry_key", ""),
        ("VARCHAR(64)", "entry_key", ""),
        ("VARCHAR(64)", "owner_id,entry_key", ", UNIQUE (entry_key)"),
    ],
)
def test_retry_rejects_same_name_but_incompatible_table(key_type, pk, extra):
    with sa.create_engine("sqlite://").begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql(
            f"CREATE TABLE {TABLE} (owner_id INTEGER NOT NULL, entry_key {key_type} NOT NULL, "
            f"revision INTEGER NOT NULL, state JSON NOT NULL, PRIMARY KEY ({pk}){extra})"
        )
        conn.exec_driver_sql("INSERT INTO lab_wizard_drafts VALUES (5, 'lesson:2', 4, '{}')")
        with pytest.raises(RuntimeError, match=TABLE):
            load_revision(REV).upgrade()
        assert conn.exec_driver_sql("SELECT revision FROM lab_wizard_drafts").scalar_one() == 4


def test_retry_accepts_current_disposable_database_schema(db_session_factory):
    # Runs against real reflected MySQL types in the MySQL CI lane and SQLite locally;
    # the valid retry path should issue no DDL against its already-created table.
    engine = db_session_factory.kw["bind"]
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        load_revision(REV).upgrade()
