"""Regression tests for exam batch transaction and grade detail query scaling."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import event

from app.models import Exam, ExamSubmission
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
