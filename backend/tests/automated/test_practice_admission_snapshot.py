"""练习提交排队过程中，其他请求可能先提交、改题发布或归档。"""

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import User
from app.models.practice import PracticeProblem, PracticeSubmission, PracticeUsageLog
from app.services import practice_service
from practice_test_support import as_admin, as_student, create_and_publish

CODE = "def solution(a, b):\n    return a + b\n"


@pytest.mark.parametrize("action", ["retry", "conflict", "second", "republish", "archive"])
def test_admission_after_another_transaction(client, db_session_factory, test_settings, action):
    _, admin = as_admin(client, db_session_factory)
    problem, published = create_and_publish(client, admin)
    student, auth = as_student(client, db_session_factory)
    pid = problem["id"]
    admin_path = f"/api/v1/admin/practice/problems/{pid}"
    submit_path = f"/api/v1/practice/problems/{pid}/submissions"
    with db_session_factory() as db:
        actor = db.get(User, student.id)
        initial = db.get(PracticeProblem, pid)
        assert initial.status == "published" and initial.total_attempts == 0
        if action == "archive":
            archived = client.post(f"{admin_path}/archive", headers=admin)
            assert archived.status_code == 200, archived.text
        elif action == "republish":
            patch = client.patch(admin_path, headers=admin, json={
                "hidden_tests": [{"id": "c3", "args": [5, 6], "expected": 11}],
            })
            assert patch.status_code == 200, patch.text
            updated = client.post(f"{admin_path}/publish", headers=admin)
            assert updated.status_code == 200, updated.text
            assert updated.json()["grading_version_id"] != published["grading_version_id"]
        else:
            first = client.post(submit_path, headers=auth, json={
                "code": CODE, "client_request_id": "first-key",
            })
            assert first.status_code == 202, first.text

        def submit():
            return practice_service.create_submission(
                db, None, student=actor, problem=initial,
                client_request_id="second-key" if action == "second" else "first-key",
                code=CODE + "\n" if action == "conflict" else CODE,
                token_estimate=test_settings.practice_ai_token_estimate,
            )

        if action in ("conflict", "archive"):
            with pytest.raises(HTTPException) as exc:
                submit()
            if action == "conflict":
                assert exc.value.status_code == 409
                assert exc.value.detail["code"] == "PRACTICE_IDEMPOTENCY_CONFLICT"
            else:
                assert exc.value.status_code == 404
        else:
            submission, created = submit()
            assert created is (action != "retry")
            if action == "retry":
                assert submission.id == first.json()["id"]
            if action == "republish":
                assert submission.grading_version_id == updated.json()["grading_version_id"]

    expected = {"archive": 0, "second": 2}.get(action, 1)
    with db_session_factory() as db:
        assert db.get(PracticeProblem, pid).total_attempts == expected
        assert db.scalar(select(func.count()).select_from(PracticeSubmission)) == expected
        assert db.scalar(select(func.coalesce(func.sum(PracticeUsageLog.amount), 0))
                         .where(PracticeUsageLog.metric == "submissions")) == expected
