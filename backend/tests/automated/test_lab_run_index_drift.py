"""Do not claim or drop pre-existing indexes with different semantics."""
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from migration_stage_support import load_revision

REVISION = "20261221_0001"
CANONICAL = "ix_lab_submissions_current_run_id"
pytestmark = pytest.mark.no_auto_env_seed


def _indexes(connection):
    return connection.exec_driver_sql(
        "SELECT name,sql FROM sqlite_master WHERE type='index' ORDER BY name"
    ).all()


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
@pytest.mark.parametrize(("kind", "definition"), [
    ("", "(round_id)"),                         # right name, wrong column
    ("UNIQUE", "(current_run_id)"),              # operator-managed constraint
    ("", "(current_run_id) WHERE round_id=7"),   # not a full-column index
    ("", "(current_run_id DESC)"),               # custom sort order
    ("", "(abs(current_run_id))"),               # SQLite reflection skips expression indexes
])
def test_refuses_name_collision_before_changing_any_index(direction, kind, definition):
    migration = load_revision(REVISION)
    with sa.create_engine("sqlite://").begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql("CREATE TABLE lab_runs (record_id INTEGER, submission_id INTEGER)")
        conn.exec_driver_sql("CREATE TABLE lab_submissions (current_run_id INTEGER, round_id INTEGER)")
        if direction == "downgrade":
            migration.upgrade()
            conn.exec_driver_sql(f"DROP INDEX {CANONICAL}")
        conn.exec_driver_sql(f"CREATE {kind} INDEX {CANONICAL} ON lab_submissions {definition}")
        conn.exec_driver_sql("INSERT INTO lab_submissions VALUES (4,7)")
        before = _indexes(conn)
        with pytest.raises(RuntimeError, match=CANONICAL):
            getattr(migration, direction)()
        assert _indexes(conn) == before
        if kind == "UNIQUE":
            with pytest.raises(sa.exc.IntegrityError):
                conn.exec_driver_sql("INSERT INTO lab_submissions VALUES (4,9)")
        assert conn.exec_driver_sql("SELECT * FROM lab_submissions").all() == [(4, 7)]


def test_sqlite_name_in_another_table_is_detected_before_ddl():
    migration = load_revision(REVISION)
    with sa.create_engine("sqlite://").begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql("CREATE TABLE lab_runs (record_id INTEGER, submission_id INTEGER)")
        conn.exec_driver_sql("CREATE TABLE lab_submissions (current_run_id INTEGER)")
        conn.exec_driver_sql(f"CREATE INDEX {CANONICAL} ON lab_runs (record_id)")
        before = _indexes(conn)
        with pytest.raises(RuntimeError, match=CANONICAL):
            migration.upgrade()
        assert _indexes(conn) == before


def test_collision_keeps_historical_alembic_revision_in_both_directions(tmp_path):
    from migration_stage_support import historical_schema, migrate_file

    path = tmp_path / "existing-lab-index.db"
    previous = "20261217_0001"
    historical_schema(path, previous)
    engine = sa.create_engine(f"sqlite:///{path}")
    try:
        for direction, start, target in [("upgrade", previous, REVISION), ("downgrade", REVISION, previous)]:
            with engine.begin() as conn:
                if direction == "downgrade":
                    conn.exec_driver_sql(f"DROP INDEX {CANONICAL}")
                conn.exec_driver_sql(f"CREATE UNIQUE INDEX {CANONICAL} ON lab_submissions (current_run_id)")
                before = _indexes(conn)
            with pytest.raises(AssertionError, match=f"Unexpected definition of lab_submissions.{CANONICAL}"):
                migrate_file(path, direction, target)
            with engine.begin() as conn:
                assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == start
                assert _indexes(conn) == before
                # Explicit operator resolution: the revision must complete normally on retry.
                conn.exec_driver_sql(f"DROP INDEX {CANONICAL}")
                if direction == "downgrade":
                    conn.exec_driver_sql(f"CREATE INDEX {CANONICAL} ON lab_submissions (current_run_id)")
            migrate_file(path, direction, target)
            with engine.connect() as conn:
                assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == target
    finally:
        engine.dispose()
