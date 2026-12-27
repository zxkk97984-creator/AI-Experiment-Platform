"""Regression tests for exam batch transaction and grade detail query scaling."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from sqlalchemy import event, select

from app.models import Exam, ExamAnswer, ExamSubmission
from test_exam_integrity import _CHOICE, _generation, _publish, _save_batch, _seed, _start, _submit


def _twenty_questions():
    return [{**_CHOICE, "prompt": f"2 + 2 = ? ({index})"} for index in range(20)]


def test_exam_batch_save_uses_one_transaction_and_bounded_queries(client, db_session_factory):
    ctx = _seed(client, db_session_factory, questions=_twenty_questions(),
                start_delta=-5, end_delta=30)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    answers = [{"question_id": qid, "selected_options": ["A"], "expected_version": 0}
               for qid in ctx["question_ids"]]
    counts = Counter()
    with db_session_factory() as db:
        engine = db.get_bind()

    def before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            counts["select"] += 1

    def on_commit(conn):
        counts["commit"] += 1

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "commit", on_commit)
    try:
        response = _save_batch(client, ctx, ctx["student"], _generation(started), answers=answers)
    finally:
        event.remove(engine, "before_cursor_execute", before)
        event.remove(engine, "commit", on_commit)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["results"]) == 20 and all(item["ok"] for item in body["results"])
    assert counts["commit"] <= 3
    assert counts["select"] < 60, counts


def test_batch_uses_deadline_after_submission_lock(client, db_session_factory, monkeypatch):
    """Grade the previous answer if the deadline arrives while the writer waits."""
    from app.services import time_utils

    ctx = _seed(client, db_session_factory, questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    generation = _generation(started)
    qid = ctx["question_ids"][0]
    original = _save_batch(client, ctx, ctx["student"], generation, answers=[
        {"question_id": qid, "selected_options": ["B"], "expected_version": 0},
    ])
    assert original.status_code == 200 and original.json()["results"][0]["ok"]
    version = original.json()["results"][0]["version"]
    with db_session_factory() as db:
        submission = db.scalars(select(ExamSubmission).where(ExamSubmission.exam_id == ctx["exam_id"])).one()
        deadline = time_utils.as_utc(submission.expires_at)
        submission_id = submission.id
        engine = db.get_bind()

    # Model the passage of time, not a real SQLite row lock. The companion
    # InnoDB suite exercises serialization on two actual database connections.
    locked = False

    def after_cursor_execute(conn, cursor, sql, params, context, many):
        nonlocal locked
        stmt = getattr(getattr(context, "compiled", None), "statement", None)
        if getattr(stmt, "_for_update_arg", None) is not None and any(
            desc.get("entity") is ExamSubmission for desc in getattr(stmt, "column_descriptions", ())
        ):
            locked = True

    monkeypatch.setattr(time_utils, "utc_now", lambda: deadline if locked else deadline - timedelta(seconds=1))
    event.listen(engine, "after_cursor_execute", after_cursor_execute)
    try:
        late = _save_batch(client, ctx, ctx["student"], generation, answers=[
            {"question_id": qid, "selected_options": ["A"], "expected_version": version},
        ])
    finally:
        event.remove(engine, "after_cursor_execute", after_cursor_execute)
    assert locked and late.status_code == 200, late.text
    result = late.json()["results"][0]
    assert not result["ok"] and result["code"] == "EXAM_EXPIRED", result
    with db_session_factory() as db:
        answer = db.scalars(select(ExamAnswer).where(ExamAnswer.submission_id == submission_id)).one()
        submission = db.get(ExamSubmission, submission_id)
        assert (answer.selected_options, answer.version, answer.score) == (["B"], version, 0)
        assert (submission.status, submission.score) == ("graded", 0)


def test_my_grade_query_count_is_independent_of_question_count(client, db_session_factory):
    from app.services.time_utils import utc_now

    ctx = _seed(client, db_session_factory, questions=_twenty_questions(),
                start_delta=-5, end_delta=30)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    answers = [{"question_id": qid, "selected_options": ["A"], "expected_version": 0}
               for qid in ctx["question_ids"]]
    assert _save_batch(client, ctx, ctx["student"], _generation(started), answers=answers).status_code == 200
    submitted = _submit(client, ctx, ctx["student"], _generation(started))
    assert submitted.status_code == 201, submitted.text
    with db_session_factory() as db:
        exam = db.get(Exam, ctx["exam_id"])
        exam.show_score_after_grading = True
        exam.show_questions_after_review = True
        exam.show_answers_after_review = True
        exam.review_released_at = utc_now()
        db.commit()
        engine = db.get_bind()
    counts = Counter()

    def before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            counts["select"] += 1

    event.listen(engine, "before_cursor_execute", before)
    try:
        response = client.get(f"/api/v1/exams/{ctx['exam_id']}/my-grade",
                              headers=__import__("conftest").auth_header(ctx["student"]))
    finally:
        event.remove(engine, "before_cursor_execute", before)
    assert response.status_code == 200, response.text
    assert len(response.json()["answers"]) == 20
    assert counts["select"] < 15, counts
