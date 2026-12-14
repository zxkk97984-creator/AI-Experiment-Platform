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
