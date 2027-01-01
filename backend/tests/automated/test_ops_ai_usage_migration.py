"""A rollback must not silently discard the only record of provider costs."""
import shutil

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.services.ai_accounting_service import record_ai_attempt

from migration_stage_support import BACKEND, historical_schema

REVISION = "20261229_0003"
PREVIOUS = "20261229_0002"
FACTS = {
    "ai_pricing_versions": (
        "provider, model, effective_from, version", "'test', 'model', '2026-12-29', 'v1'",
    ),
    "ai_usage_ledger": (
        "logical_call_id, attempt_no, billed_unknown", "'timed-out-request', 2, 1",
    ),
    "ai_budget_configs": (
        "scope, amount, alert_ratios", "'global', 0, '[]'",
    ),
    "ai_bill_reconciliations": (
        "period_start, period_end, provider_usage, pending_items, adjustment_reason",
        "'2026-12-29', '2026-12-30', '{}', '[]', 'manual credit verified'",
    ),
}


@pytest.fixture(scope="module")
def source_schema(tmp_path_factory):
    path = tmp_path_factory.mktemp("ops-cost-history") / "source.db"
    historical_schema(path, REVISION)
    return path


@pytest.fixture
def database(source_schema, tmp_path):
    path = tmp_path / "case.db"
    shutil.copyfile(source_schema, path)
    url = f"sqlite:///{path}"
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    cfg.attributes["database_url"] = url
    engine = sa.create_engine(url)
    try:
        yield cfg, engine
    finally:
        engine.dispose()


@pytest.mark.parametrize("name", FACTS)
def test_recorded_accounting_blocks_entire_downgrade(database, name):
    cfg, engine = database
    columns, values = FACTS[name]
    with engine.begin() as conn:
        conn.exec_driver_sql(f"INSERT INTO {name} ({columns}) VALUES ({values})")
        old = conn.exec_driver_sql(f"SELECT * FROM {name}").one()
    with pytest.raises(RuntimeError, match=name):
        command.downgrade(cfg, PREVIOUS)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == REVISION
        assert set(FACTS) <= set(sa.inspect(conn).get_table_names())
        assert conn.exec_driver_sql(f"SELECT * FROM {name}").one() == old
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_failed_rollback_preserves_provider_attempt_for_replay(database):
    cfg, engine = database
    args = dict(
        settings=get_settings(), session_factory=sessionmaker(engine),
        logical_call_id="one-attempt", attempt_no=2, operation="practice",
        outcome="success", provider="fixture", model="local",
    )
    original_id = record_ai_attempt(**args, prompt_tokens=1247)
    assert original_id is not None
    with pytest.raises(RuntimeError, match="ai_usage_ledger"):
        command.downgrade(cfg, PREVIOUS)
    # A replay cannot overwrite the original usage or make a second receipt.
    assert record_ai_attempt(**args, prompt_tokens=9999) == original_id
    with engine.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT id, prompt_tokens FROM ai_usage_ledger"
        ).all() == [(original_id, 1247)]


def test_empty_accounting_tables_can_still_roll_back_and_reupgrade(database):
    cfg, engine = database
    command.downgrade(cfg, PREVIOUS)
    with engine.connect() as conn:
        assert set(FACTS).isdisjoint(sa.inspect(conn).get_table_names())
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == PREVIOUS
    command.upgrade(cfg, REVISION)
    with engine.connect() as conn:
        assert set(FACTS) <= set(sa.inspect(conn).get_table_names())
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == REVISION
