"""Large expired queues must not strand validation on another node's first page."""
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

from sqlalchemy import func, select

from app.models import LabRun, User
from app.worker import lab_worker


def test_general_worker_rotates_recovery_past_other_nodes(db_session_factory, test_settings, monkeypatch):
    with db_session_factory() as db:
        owner = User(username="lab-recovery-owner", real_name="Lab", role="teacher",
                     password_hash="fixture")
        db.add(owner)
        db.flush()
        now = db.scalar(select(func.now()))
        expired = now - timedelta(minutes=10)
        benchmark = {"benchmark_node_id": "other-node", "assessment_config": {
            "criteria": [{"id": "speed", "source": "efficiency", "max_score": 100}]}}
        others = [LabRun(owner_id=owner.id, kind="evaluate", status="running",
                         snapshot=benchmark, lease_token=str(uuid4()), lease_until=expired)
                  for _ in range(100)]
        local = LabRun(owner_id=owner.id, kind="dataset_validate", status="running",
                       lease_token=str(uuid4()), lease_until=expired)
        live = LabRun(owner_id=owner.id, kind="artifact_validate", status="running",
                      lease_token=str(uuid4()), lease_until=now + timedelta(hours=1))
        early = LabRun(owner_id=owner.id, kind="artifact_validate", status="running",
                       lease_token=str(uuid4()), lease_until=now + timedelta(hours=1))
        db.add_all([early, *others, local, live])
        db.commit()
        owner_id, local_id, early_id = owner.id, local.id, early.id
        unchanged = {r.id: r.lease_token for r in [*others, live]}

    # Exercise real worker polling with a fresh SQL session on each turn.
    settings = test_settings.model_copy(update={"lab_enabled": True, "lab_worker_mode": "general"})
    monkeypatch.setattr(lab_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(lab_worker, "SessionLocal", db_session_factory)
    for name in ("scan_recoveries", "scan_runtime_state", "scan_stage_checks", "claim_run"):
        monkeypatch.setattr(lab_worker, name, lambda *args: None)
    pages = []

    def poll(timeout):
        with db_session_factory() as db:
            early = db.get(LabRun, early_id)
            pages.append((early.status, db.get(LabRun, local_id).status))
            if len(pages) == 1:
                # This earlier lease expires after the cursor has passed it.
                # Later arrivals must not postpone wrapping to it indefinitely.
                early.lease_until = expired
                more = [LabRun(owner_id=owner_id, kind="evaluate", status="recovering",
                               snapshot=benchmark, lease_token=str(uuid4()), lease_until=expired)
                        for _ in range(100)]
                db.add_all(more)
                db.commit()
                unchanged.update({r.id: r.lease_token for r in more})
        if len(pages) == 3:
            raise KeyboardInterrupt

    cache = Mock()
    cache.pubsub.return_value.get_message.side_effect = poll
    monkeypatch.setattr(lab_worker.redis.Redis, "from_url", lambda *args, **kwargs: cache)
    monkeypatch.setattr(lab_worker, "time", Mock(sleep=Mock(side_effect=AssertionError("poll failed"))))
    stop = Mock(return_value=True)
    monkeypatch.setattr("app.services.lab_runtime.stop_run_containers", stop)
    lab_worker.main()

    assert pages == [("running", "running"), ("running", "queued"), ("queued", "queued")]
    stop.assert_not_called()
    with db_session_factory() as db:
        run = db.get(LabRun, local_id)
        assert run.status == "queued" and run.lease_token is None
        active = db.execute(select(LabRun.id, LabRun.lease_token)
                            .where(LabRun.status.in_(("running", "recovering")))).all()
        assert dict(active) == unchanged
