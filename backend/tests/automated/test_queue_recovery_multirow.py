"""Expired ORM rows must not authorize a second push for a fresh queue timestamp."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy import event

from app.models.practice import PracticeProblem, PracticeSubmission
from app.services import ai_grading_queue, judge_queue, practice_queue
from conftest import create_user, make_code_grade, make_exam_answer, make_submission


def _stale_jobs(factory, kind):
    stamp = datetime.now(timezone.utc) - timedelta(hours=1)
    if kind == "ai":
        return [make_code_grade(factory, mode="active", status="queued", queued_at=stamp) for _ in range(2)]
    if kind != "practice":
        create = make_submission if kind == "assignment" else make_exam_answer
        return [create(factory, grading_status="queued", queued_at=stamp) for _ in range(2)]

    teacher = create_user(factory, "queue-admin", "admin")
    student = create_user(factory, "queue-student", "student")
    with factory() as db:
        task = PracticeProblem(title="Practice", status="published", created_by_id=teacher.id)
        db.add(task)
        db.flush()
        rows = [PracticeSubmission(problem_id=task.id, student_id=student.id, code=str(i),
                                   client_request_id=f"job-{i}", request_digest=str(i) * 64,
                                   grading_status="queued", queued_at=stamp) for i in range(2)]
        db.add_all(rows)
        db.commit()
        return [row.id for row in rows]


@pytest.mark.parametrize("kind", ["practice", "ai", "assignment", "exam"])
def test_interleaved_recovery_only_repushed_stale_jobs_once(db_session_factory, monkeypatch, kind):
    ids = _stale_jobs(db_session_factory, kind)
    redis = Mock()
    monkeypatch.setattr(judge_queue, "_get_redis", lambda: redis)

    def recover(session):
        if kind == "practice":
            return practice_queue.recover_stale_submissions(session, redis)["queued_repushed"]
        if kind == "ai":
            return ai_grading_queue.recover_stale_ai_grades(session, redis)["queued"]
        return judge_queue.requeue_stale_jobs(session, job_type=kind)["queued_repushed"]

    other = []

    def interrupt(step):
        if other or (kind in ("ai", "practice") and not step.is_update):
            return
        with db_session_factory() as second:
            other.append(recover(second))

    with db_session_factory() as first:
        # A competing scan wins the first row (rollback expires remaining rows)
        # or wins after judge_queue commits its first row and calls expire_all.
        hook = "do_orm_execute" if kind in ("ai", "practice") else "after_commit"
        event.listen(first, hook, interrupt)
        try:
            count = recover(first)
        finally:
            event.remove(first, hook, interrupt)
    assert other == [2 if kind in ("ai", "practice") else 1]
    pushed = [json.loads(call.args[1])["id"] for call in redis.rpush.call_args_list]
    assert sorted(pushed) == sorted(ids)
    assert count + other[0] == len(ids)
    with db_session_factory() as final:
        assert recover(final) == 0


@pytest.mark.parametrize("timing", ["before", "between"])
def test_running_practice_heartbeat_survives_recovery(db_session_factory, timing):
    live, expired = _stale_jobs(db_session_factory, "practice")
    past = datetime.now(timezone.utc) - timedelta(seconds=practice_queue.STALE_RUNNING_SECONDS + 60)
    redis = Mock()
    with db_session_factory() as worker, db_session_factory() as scan:
        claim = practice_queue.claim_submission(worker, live)
        assert claim and practice_queue.claim_submission(worker, expired)
        # Only advance elapsed time. Both submissions use the real claim and
        # heartbeat paths; the second worker never renews its old lease.
        with db_session_factory() as db:
            for ident in (live, expired):
                row = db.get(PracticeSubmission, ident)
                row.started_at = row.lease_until = past
            db.commit()

        renewed = False

        def renew(step=None):
            nonlocal renewed
            if renewed or (step is not None and not step.is_update):
                return
            assert practice_queue.heartbeat_submission(worker, live)
            renewed = True

        if timing == "before":
            renew()
        event.listen(scan, "do_orm_execute", renew)
        try:
            result = practice_queue.recover_stale_submissions(scan, redis)
        finally:
            event.remove(scan, "do_orm_execute", renew)
        assert renewed
        assert result == {"queued_repushed": 0, "running_reset": 1}
        assert [json.loads(call.args[1])["id"] for call in redis.rpush.call_args_list] == [expired]
        with db_session_factory() as check:
            active = check.get(PracticeSubmission, live)
            assert active.grading_status == "running" and active.claim_token == claim
            assert check.get(PracticeSubmission, expired).grading_status == "queued"

        final = {"grading_status": "completed", "score": 86.0, "deterministic_score": 86.0}
        assert practice_queue.finish_submission(worker, live, final)
        assert not practice_queue.finish_submission(worker, expired, final)
        with db_session_factory() as db:
            assert db.get(PracticeSubmission, live).score == 86.0
            assert db.get(PracticeSubmission, expired).score is None


def test_practice_recovery_still_requires_age_and_accepts_missing_lease(db_session_factory):
    old, recent = _stale_jobs(db_session_factory, "practice")
    past = datetime.now(timezone.utc) - timedelta(seconds=practice_queue.STALE_RUNNING_SECONDS + 60)
    with db_session_factory() as worker:
        assert practice_queue.claim_submission(worker, old)
        assert practice_queue.claim_submission(worker, recent)
    with db_session_factory() as db:
        db.get(PracticeSubmission, old).started_at = past
        db.get(PracticeSubmission, recent).lease_until = past
        db.commit()
    redis = Mock()
    with db_session_factory() as scan:
        result = practice_queue.recover_stale_submissions(scan, redis)
        assert result["running_reset"] == 1
        assert [json.loads(call.args[1])["id"] for call in redis.rpush.call_args_list] == [old]
        assert scan.get(PracticeSubmission, recent).grading_status == "running"
