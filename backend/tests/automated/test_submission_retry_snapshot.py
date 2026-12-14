"""限次作业：鉴权开始后，另一个会话可能已退回次数或接收学生的重试。"""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api import judge
from app.models import Submission, User
from app.schemas import SubmissionCreate
from test_judge_attempt_quota import _setup_question
from test_submission_idempotency import CODE, _submit


def _retry(db, actor, test_settings, redis_client, question_id, key):
    return judge.create_submission(
        SubmissionCreate(question_id=question_id, code=CODE, client_request_id=key),
        db=db, settings=test_settings, current_user=actor, redis_client=redis_client,
    )


def test_pending_attempt_refunded_while_request_in_flight(
    client, db_session_factory, test_settings, redis_client,
):
    token, question_id = _setup_question(client, db_session_factory)
    first = _submit(client, token, question_id, key=str(uuid4()))
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]
    key = str(uuid4())
    with db_session_factory() as db:
        actor = db.scalar(select(User).where(User.username == "student"))
        assert db.get(Submission, first_id).grading_status == "queued"
        with db_session_factory() as worker:
            failed = worker.get(Submission, first_id)
            failed.status = failed.grading_status = "system_error"
            worker.commit()

        accepted = _retry(db, actor, test_settings, redis_client, question_id, key)
        assert accepted.id != first_id
        assert accepted.grading_status == "queued"

    replay = _submit(client, token, question_id, key=key)
    assert replay.status_code == 201 and replay.json()["id"] == accepted.id
    blocked = _submit(client, token, question_id, key=str(uuid4()))
    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] == "MAX_ATTEMPTS_REACHED"
    assert redis_client.llen(test_settings.judge_queue_name) == 2


@pytest.mark.parametrize("replay", [False, True])
def test_only_one_retry_consumes_a_refunded_slot(
    client, db_session_factory, test_settings, redis_client, replay,
):
    token, question_id = _setup_question(client, db_session_factory)
    first = _submit(client, token, question_id, key=str(uuid4()))
    assert first.status_code == 201, first.text
    with db_session_factory() as worker:
        failed = worker.get(Submission, first.json()["id"])
        failed.status = failed.grading_status = "system_error"
        worker.commit()

    key = str(uuid4())
    with db_session_factory() as db:
        actor = db.scalar(select(User).where(User.username == "student"))
        assert db.get(Submission, first.json()["id"]).grading_status == "system_error"
        winner = _submit(client, token, question_id, key=key)
        assert winner.status_code == 201, winner.text
        if replay:
            accepted = _retry(db, actor, test_settings, redis_client, question_id, key)
            assert accepted.id == winner.json()["id"]
        else:
            with pytest.raises(HTTPException) as blocked:
                _retry(db, actor, test_settings, redis_client, question_id, str(uuid4()))
            assert blocked.value.status_code == 400
            assert blocked.value.detail["code"] == "MAX_ATTEMPTS_REACHED"

    with db_session_factory() as db:
        rows = db.scalars(select(Submission).where(Submission.question_id == question_id)).all()
        assert sorted(row.grading_status for row in rows) == ["queued", "system_error"]
    assert redis_client.llen(test_settings.judge_queue_name) == 2
