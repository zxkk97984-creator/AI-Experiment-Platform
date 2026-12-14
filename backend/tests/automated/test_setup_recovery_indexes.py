"""Check the durable setup worker's actual recovery queries and index lifecycle."""

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.database import create_engine_from_url
from app.models import User
from app.models.ai_setup import AiGradingSetupJob, RubricTrialRun
from app.services.ai_grading_setup_service import recover_durable_setup_work
from migration_stage_support import historical_schema, load_revision, migrate_file

pytestmark = pytest.mark.no_auto_env_seed
INDEXES = {
    "ai_grading_setup_jobs": "ix_ai_setup_jobs_stage",
    "rubric_trial_runs": "ix_rubric_trial_runs_stage",
}


def test_idle_worker_does_not_scan_completed_history(sqlite_db_path, redis_client):
    engine = create_engine_from_url(f"sqlite:///{sqlite_db_path}")
    queries = []

    def capture(_conn, _cursor, sql, params, _ctx, _many):
        if sql.startswith("SELECT") and any(table in sql for table in INDEXES):
            queries.append((sql, params))

    try:
        with engine.begin() as conn:
            teacher = conn.execute(sa.insert(User).values(
                username="teacher", real_name="Teacher", role="teacher", password_hash="unused",
            )).inserted_primary_key[0]
            target = {"question_kind": "assignment", "teacher_id": teacher}
            conn.execute(sa.insert(AiGradingSetupJob), [
                dict(target, id=i, question_id=i, stage="enabled") for i in range(1, 257)
            ])
            conn.execute(sa.insert(RubricTrialRun), [
                dict(target, job_id=i, question_id=i, stage="completed", status="completed", code="pass")
                for i in range(1, 257)
            ])

        sa.event.listen(engine, "before_cursor_execute", capture)
        with Session(engine) as db:
            stats = recover_durable_setup_work(db, redis_client, deterministic_kinds={"assignment", "exam"})
            assert not any(stats.values())
        sa.event.remove(engine, "before_cursor_execute", capture)

        # Inspect the SQL emitted by the worker, not a hand-written substitute.
        with engine.connect() as conn:
            used = set()
            for sql, params in queries:
                plan = [row[-1] for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)]
                matching = {name for name in INDEXES.values() if any(name in detail for detail in plan)}
                assert matching, plan
                used.update(matching)
            assert used == set(INDEXES.values())
    finally:
        engine.dispose()


def test_recovery_indexes_round_trip_on_migrated_database(tmp_path):
    path = tmp_path / "setup-indexes.db"
    historical_schema(path, "20261214_0001")
    # Simulate the first successful DDL of an interrupted MySQL upgrade.
    engine = create_engine_from_url(f"sqlite:///{path}")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO lab_wizard_drafts (owner_id, entry_key, revision, state) "
                "VALUES (7, 'draft', 3, '{}')"
            )
            conn.exec_driver_sql("CREATE INDEX ix_ai_setup_jobs_stage ON ai_grading_setup_jobs (stage)")
    finally:
        engine.dispose()

    for direction, target in (("upgrade", "20261214_0002"), ("downgrade", "20261214_0001"),
                              ("upgrade", "20261214_0002")):
        migrate_file(path, direction, target)
        engine = create_engine_from_url(f"sqlite:///{path}")
        try:
            with engine.connect() as conn:
                assert conn.exec_driver_sql(
                    "SELECT owner_id, entry_key, revision, state FROM lab_wizard_drafts"
                ).one() == (7, "draft", 3, "{}")
            inspector = sa.inspect(engine)
            for table, name in INDEXES.items():
                indexes = {index["name"]: index["column_names"] for index in inspector.get_indexes(table)}
                if direction == "upgrade":
                    assert indexes[name] == ["stage"]
                else:
                    assert name not in indexes
        finally:
            engine.dispose()


def test_recovery_indexes_reject_ambiguous_pre_wizard_schema(tmp_path):
    path = tmp_path / "pre-wizard.db"
    historical_schema(path, "20261213_0002")
    engine = create_engine_from_url(f"sqlite:///{path}")
    try:
        with engine.begin() as conn:
            revision = load_revision("20261214_0002")
            with Operations.context(MigrationContext.configure(conn)):
                with pytest.raises(RuntimeError, match="20261214_0001 is missing lab_wizard_drafts"):
                    revision.upgrade()
            for table, name in INDEXES.items():
                assert name not in {index["name"] for index in sa.inspect(conn).get_indexes(table)}
    finally:
        engine.dispose()
