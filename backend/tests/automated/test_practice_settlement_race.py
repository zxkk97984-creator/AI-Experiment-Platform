"""At-least-once delivery must not settle the same practice reservation twice."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from sqlalchemy import event, select

from app.models.practice import PracticeSubmission, PracticeUsageLog
from app.services.practice_service import settle_practice_ai_usage
from practice_test_support import as_admin
from test_practice_ai_recovery import _ai_submission


@pytest.mark.parametrize("delta", [1000, -1000], ids=["charge", "refund"])
def test_overlapping_ai_settlements_apply_one_delta(
    delta, client, db_session_factory, test_settings, redis_client, monkeypatch,
):
    sqlite = db_session_factory.kw["bind"].dialect.name == "sqlite"

    # Use the real admission API and worker; AI/Docker runners are fixtures.
    _, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        day = row.created_at.date()
        reserved, price = row.ai_reserved_tokens, row.ai_price_per_1k

    def amount(db, metric):
        return db.scalar(select(PracticeUsageLog.amount).where(
            PracticeUsageLog.scope == "platform", PracticeUsageLog.student_id == 0,
            PracticeUsageLog.date == day, PracticeUsageLog.metric == metric))

    actual = reserved + delta
    with db_session_factory() as db:
        initial_tokens, initial_cost = amount(db, "ai_tokens"), amount(db, "ai_amount")

    start = Barrier(2, timeout=15)
    replay_read = Event()
    first_committed = Event()

    def settle(db):
        return settle_practice_ai_usage(
            db, submission_id, actual_tokens=actual, fallback_reserved_tokens=reserved)

    def replay_worker():
        with db_session_factory() as db:
            start.wait()
            if not sqlite:
                # Do not pause while holding a real SELECT FOR UPDATE lock.
                return settle(db)
            # Pause *after* a genuine SQLite read, before the worker uses it.
            # No data/transaction operations are mocked. The other connection
            # is now free to commit first, just as with a delayed message.
            def pause_after_read(_session, row):
                if isinstance(row, PracticeSubmission) and not replay_read.is_set():
                    replay_read.set()
                    assert first_committed.wait(10)

            event.listen(db, "loaded_as_persistent", pause_after_read)
            return settle(db)

    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(replay_worker)
        try:
            start.wait()
            if sqlite:
                assert replay_read.wait(10)
            with db_session_factory() as db:
                first_changed = settle(db)
        finally:
            first_committed.set()
        replay_changed = delayed.result(timeout=10)

    with db_session_factory() as db:
        # Check the durable result first: a second refund/charge corrupts the
        # daily quota seen by unrelated students, even if workers report success.
        assert amount(db, "ai_tokens") == pytest.approx(initial_tokens + delta)
        assert price > 0
        assert amount(db, "ai_amount") == pytest.approx(initial_cost + delta / 1000 * price)
        row = db.get(PracticeSubmission, submission_id)
        assert row.ai_settled_at is not None and row.ai_actual_tokens == actual
        assert sorted([first_changed, replay_changed]) == [False, True]

    _, admin = as_admin(client, db_session_factory, "settlement-auditor")
    report = client.get("/api/v1/admin/practice/usage", headers=admin,
                        params={"date": day.isoformat()})
    assert report.status_code == 200, report.text
    assert report.json()["ai_tokens_used"] == pytest.approx(initial_tokens + delta)
    assert report.json()["ai_amount_used"] == pytest.approx(initial_cost + delta / 1000 * price)


def test_failed_settlement_rolls_back_marker_and_ledger_before_retry(
    client, db_session_factory, test_settings, redis_client, monkeypatch,
):
    _, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        reserved = row.ai_reserved_tokens
        ledger = select(PracticeUsageLog.amount).where(
            PracticeUsageLog.date == row.created_at.date(), PracticeUsageLog.scope == "platform",
            PracticeUsageLog.student_id == 0, PracticeUsageLog.metric == "ai_tokens")
        initial = db.scalar(ledger)

    def fail_after_flush(*_):
        raise RuntimeError("simulated worker interruption")

    def settle(db):
        return settle_practice_ai_usage(
            db, submission_id, actual_tokens=reserved + 1000, fallback_reserved_tokens=reserved)

    with db_session_factory() as db:
        event.listen(db, "after_flush", fail_after_flush, once=True)
        with pytest.raises(RuntimeError, match="simulated worker interruption"):
            settle(db)

    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert (row.ai_settled_at, row.ai_actual_tokens) == (None, None)
        assert db.scalar(ledger) == initial
        assert settle(db) is True
        # Sessions in this app do not auto-expire their identity map on commit.
        assert row.ai_settled_at is not None and row.ai_actual_tokens == reserved + 1000
        assert db.scalar(ledger) == pytest.approx(initial + 1000)
