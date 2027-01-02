"""A committed metric batch must contribute its deltas exactly once to *both* histories."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from app.models import OpsMetricBatch, OpsMetricBucket
from app.services import monitoring_service as metrics, op_metrics
from conftest import auth_header, create_user, login

HOUR = datetime(2026, 12, 10, 10, tzinfo=timezone.utc)
GROUP = "exam_save_batch"
VERSION = "rollup-test"


def record(minute, status, latency, *, items=0, failed=0):
    timestamp = HOUR + timedelta(minutes=minute)
    op_metrics.record_request_metric(GROUP, status, latency, version=VERSION, now=timestamp)
    if items:
        op_metrics.record_business_result(
            GROUP, items=items, failed_items=failed, request_failed=bool(failed),
            version=VERSION, now=timestamp,
        )


def test_late_batch_after_minute_retention_preserves_admin_hour_trend(
    client, db_session_factory, test_settings, monkeypatch,
):
    create_user(db_session_factory, "rollup-admin", "admin")
    token, _ = login(client, "rollup-admin")
    record(0, 500, 80, items=2, failed=1)
    record(1, 200, 45)
    assert "merged" in metrics.flush_metrics_to_db(db_session_factory, test_settings, now=HOUR)
    later = HOUR + timedelta(hours=test_settings.monitoring_metric_retention_hours + 1)
    metrics.prune_monitoring_history(db_session_factory, test_settings, now=later)
    with db_session_factory() as db:
        assert db.query(OpsMetricBucket).filter_by(version=VERSION, granularity="minute").count() == 0
        assert db.query(OpsMetricBucket).filter_by(version=VERSION, granularity="hour").one().requests == 2

    # A previously unseen process batch from the original hour arrives after cleanup.
    record(2, 400, 101, items=4, failed=2)
    accepted = metrics.flush_metrics_to_db(db_session_factory, test_settings, now=later)
    assert "merged" in accepted
    # Replaying that very batch must not increment either level again.
    monkeypatch.setattr(metrics, "_next_batch_seq", lambda: accepted["batch_seq"])
    record(2, 400, 101, items=4, failed=2)
    assert metrics.flush_metrics_to_db(db_session_factory, test_settings, now=later)["duplicate"]
    response = client.get(
        "/api/v1/admin/monitoring/api-trends", headers=auth_header(token),
        params={"from": HOUR.isoformat(), "to": (HOUR + timedelta(minutes=59)).isoformat(),
                "granularity": "hour", "version": VERSION, "endpoint_group": GROUP},
    )
    assert response.status_code == 200
    point, = response.json()["series"]
    assert (point["requests"], point["server_errors"], point["client_errors"]) == (3, 1, 1)
    assert (point["item_count"], point["failed_item_count"], point["business_failed_requests"]) == (6, 3, 2)
    assert (point["latency_ms_sum"], point["histogram"][:3]) == (226, [1, 1, 1])


@pytest.mark.mysql_concurrency
def test_mysql_two_committed_batches_at_different_minutes_preserve_hour(
    db_session_factory, test_settings,
):
    if not test_settings.database_url.startswith("mysql"):
        pytest.skip("exercises concurrent InnoDB rollups on independent connections")

    # Prime two independent minute rows and their common hour. Hold A's actual
    # hour write uncommitted while B establishes a stale repeatable-read snapshot.
    record(1, 200, 20)
    record(2, 200, 20)
    assert "merged" in metrics.flush_metrics_to_db(db_session_factory, test_settings)
    a_ready, b_snapshot_ready = Event(), Event()

    def factory_a():
        db = db_session_factory()

        @event.listens_for(db, "before_commit", once=True)
        def hold_hour(_session):
            a_ready.set()
            if not b_snapshot_ready.wait(10):
                raise AssertionError("writer B never established its snapshot")

        return db

    def writer_b():
        with db_session_factory() as db:
            try:
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                hour_id, requests = db.execute(select(
                    OpsMetricBucket.id, OpsMetricBucket.requests,
                ).filter_by(granularity="hour", version=VERSION)).one()
                assert requests == 2, "B must not see A's uncommitted update"
                # Prove A holds the actual InnoDB row lock on a separate connection.
                # NOWAIT is intentional: waiting for B to reach a specific write
                # after its receipt INSERT can deadlock the test barrier itself.
                with pytest.raises(OperationalError) as blocked:
                    db.execute(select(OpsMetricBucket.id).where(
                        OpsMetricBucket.id == hour_id,
                    ).with_for_update(nowait=True))
                assert blocked.value.orig.args[0] == 3572
            finally:
                # Release A even on a failed probe so the original assertion is
                # reported by B's future rather than hidden by a barrier timeout.
                b_snapshot_ready.set()
            # Keep the same transaction and snapshot. A can now commit freely;
            # a stale minute recomputation would still drop A's increment.
            return metrics.flush_metrics_to_db(lambda: db, test_settings)

    with ThreadPoolExecutor(max_workers=2) as pool:
        record(1, 500, 222)
        a = pool.submit(metrics.flush_metrics_to_db, factory_a, test_settings)
        assert a_ready.wait(10), "writer A never reached its commit"
        record(2, 400, 333)
        b = pool.submit(writer_b)
        for result in (b.result(timeout=20), a.result(timeout=20)):
            assert "merged" in result, result

    with db_session_factory() as db:
        hour = db.query(OpsMetricBucket).filter_by(granularity="hour", version=VERSION).one()
        minutes = db.query(OpsMetricBucket).filter_by(granularity="minute", version=VERSION).all()
        assert db.query(OpsMetricBatch).filter_by(state="merged").count() == 3
        assert sorted(r.requests for r in minutes) == [2, 2]
        assert (hour.requests, hour.server_errors, hour.client_errors) == (4, 1, 1)
        assert hour.latency_ms_sum == 595 and sum(hour.histogram) == 4
