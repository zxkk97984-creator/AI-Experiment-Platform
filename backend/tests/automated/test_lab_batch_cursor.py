"""Batch settlement must move past a full page of pending jobs, then revisit it."""
from unittest.mock import Mock

from sqlalchemy import select

from app.models import ExperimentRecord, ExperimentSubmission, User
from app.models.lab import LabGradeRevision, LabRecord, LabRegradeBatch, LabRun, LabSubmission
from app.worker import lab_worker
from lab_test_support import make_case


def _queued(db, case, start, count):
    students = [User(username=f"batch-{i}", real_name="Student", role="student", password_hash="test")
                for i in range(start, start + count)]
    db.add_all(students)
    db.flush()
    records = [ExperimentRecord(student_id=s.id, module_id=case.module_id,
                                template_version_id=case.version_id, environment_version_id=case.environment_id)
               for s in students]
    db.add_all(records)
    db.flush()
    attempts = [ExperimentSubmission(record_id=r.id, score=33) for r in records]
    db.add_all(attempts)
    db.add_all(LabRecord(record_id=r.id, assessment_id=case.assessment_id) for r in records)
    db.flush()
    batches = [LabRegradeBatch(assessment_id=case.assessment_id, owner_id=case.admin.id,
                               reason="Review", submission_ids=[s.id]) for s in attempts]
    db.add_all(batches)
    db.flush()
    runs = [LabRun(owner_id=case.admin.id, kind="evaluate", record_id=s.record_id,
                   submission_id=s.id, assessment_id=case.assessment_id, snapshot={"batch_id": b.id})
            for s, b in zip(attempts, batches, strict=True)]
    db.add_all(runs)
    db.flush()
    db.add_all(LabSubmission(submission_id=run.submission_id, assessment_id=case.assessment_id,
                             current_run_id=run.id, submission_hash="f" * 64) for run in runs)
    return batches, runs


def test_worker_settles_later_batch_and_wraps_despite_new_arrivals(db_session_factory, test_settings, monkeypatch):
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        batches, runs = _queued(db, case, 1, 21)
        completed = runs[-1]
        completed.status = "succeeded"
        db.add(LabGradeRevision(submission_id=completed.submission_id, assessment_id=case.assessment_id,
                                run_id=completed.id, source="automatic", total=82))
        db.commit()
        first, last, pending, scored = batches[0].id, batches[-1].id, runs[0].id, completed.submission_id

    # Keep the real worker loop, one transaction per batch and real grade publication.
    # No job is executed; only unrelated maintenance and Redis wakeups are stubbed.
    monkeypatch.setattr(lab_worker, "get_settings", lambda: test_settings.model_copy(update={"lab_enabled": True}))
    monkeypatch.setattr(lab_worker, "SessionLocal", db_session_factory)
    for name in ("recover_runs", "scan_recoveries", "scan_runtime_state", "scan_stage_checks", "claim_run"):
        monkeypatch.setattr(lab_worker, name, lambda *args: None)
    pages = []

    def poll(timeout):
        with db_session_factory() as db:
            pages.append((db.get(LabRegradeBatch, first).status, db.get(LabRegradeBatch, last).status,
                          db.get(ExperimentSubmission, scored).score))
            if len(pages) == 1:
                # Later arrivals must not extend the current pass.
                _queued(db, case, 22, 20)
                db.commit()
            if len(pages) == 2:
                db.get(LabRun, pending).status = "failed"
                db.commit()
        if len(pages) == 3:
            raise KeyboardInterrupt

    cache = Mock()
    cache.pubsub.return_value.get_message.side_effect = poll
    monkeypatch.setattr(lab_worker.redis.Redis, "from_url", lambda *args, **kwargs: cache)
    monkeypatch.setattr(lab_worker, "time", Mock(sleep=Mock(side_effect=AssertionError("poll failed"))))
    lab_worker.main()

    assert pages == [("running", "running", 33), ("running", "succeeded", 82),
                     ("needs_review", "succeeded", 82)]
    with db_session_factory() as db:
        other = db.scalars(select(LabRegradeBatch.status).where(LabRegradeBatch.id.not_in([first, last]))).all()
        assert other == ["running"] * 39
