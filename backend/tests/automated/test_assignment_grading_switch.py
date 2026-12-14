"""A delayed teacher action must not leave two live versions or erase a newer choice."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident

import pytest
from sqlalchemy import event, select

from app.models import JudgeGradingVersion, JudgeQuestion, Submission
from conftest import SynchronousASGIClient, auth_header, login
from test_grading_version_service import _confirm_version, _draft, _grant_student_access

API = "/api/v1/judge"


def _post_while_paused(app, factory, headers, path, other_action):
    # Pause the late transaction before the first write/locking read, not
    # after acquiring a lock. Both windows have already loaded the old state.
    entered, resume = Event(), Event()
    engine = factory.kw["bind"]
    caller = get_ident()

    def pause(conn, cursor, statement, params, context, many):
        if get_ident() == caller or entered.is_set():
            return
        if (statement.startswith(("UPDATE judge_questions", "UPDATE judge_grading_versions"))
                or ("FOR UPDATE" in statement and "FROM judge_questions" in statement)):
            entered.set()
            assert resume.wait(15)

    def delayed():
        with SynchronousASGIClient(app) as window:
            return window.post(path, headers=headers)

    event.listen(engine, "before_cursor_execute", pause)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(delayed)
            try:
                assert entered.wait(15)
                other_action()
            finally:
                resume.set()
            return pending.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", pause)


@pytest.mark.parametrize("late_action", ["restore", "retire"])
def test_assignment_grading_switch_rechecks_current_version(
    app, client, db_session_factory, late_action,
):
    factory = db_session_factory
    first, question_id = _draft(factory)
    second, _ = _draft(factory, question_id=question_id)
    third, _ = _draft(factory, question_id=question_id)
    _grant_student_access(factory, question_id)
    with factory() as db:
        for vid in (first, second, third):
            _confirm_version(db, db.get(JudgeGradingVersion, vid))
        db.commit()
    teacher = auth_header(login(client, "teacher")[0])
    student = auth_header(login(client, "student")[0])

    def activate(vid):
        response = client.post(f"{API}/grading-versions/{vid}/activate", headers=teacher)
        assert response.status_code == 200, response.text

    def submit(step):
        response = client.post(
            f"{API}/submissions", headers=student,
            json={"question_id": question_id, "code": f"def solve():\n    return {step}"},
        )
        assert response.status_code == 201, response.text
        with factory() as db:
            row = db.get(Submission, response.json()["id"])
            row.status, row.grading_status, row.score = "passed", "completed", step
            db.commit()

    activate(first)
    submit(71)
    activate(second)
    submit(82)
    if late_action == "restore":
        path = f"{API}/grading-versions/{first}/activate"
        expected = first
    else:
        path = f"{API}/grading-versions/{second}/retire"
        expected = third

    result = _post_while_paused(app, factory, teacher, path, lambda: activate(third))
    submit(93)
    with factory() as db:
        current = db.get(JudgeQuestion, question_id).current_grading_version_id
        active = db.scalars(select(JudgeGradingVersion.id).where(
            JudgeGradingVersion.judge_question_id == question_id,
            JudgeGradingVersion.status == "active",
        )).all()
        frozen = db.execute(select(Submission.grading_version_id, Submission.score).where(
            Submission.question_id == question_id,
        ).order_by(Submission.id)).all()
        assert current == expected
        assert active == [expected]
        assert frozen == [(first, 71), (second, 82), (expected, 93)]
    if late_action == "restore":
        assert result.status_code == 200, result.text
    else:
        assert result.status_code == 409, result.text
        assert result.json()["detail"]["code"] == "GRADING_VERSION_CONFLICT"
