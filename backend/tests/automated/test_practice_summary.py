"""The practice history and social calendar must show the same live streak."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import event

from app.models.practice import PracticeSubmission
from app.services import practice_stats_service
from practice_test_support import as_admin, as_student, create_and_publish

NOW = datetime(2026, 1, 14, 10, tzinfo=timezone.utc)


def _history(client, factory, attempts):
    _, admin = as_admin(client, factory)
    student, headers = as_student(client, factory)
    problems = {
        name: create_and_publish(client, admin, title=name)
        for name in dict.fromkeys(name for name, *_ in attempts)
    }
    with factory.begin() as db:
        for index, (name, days_ago, score, counted) in enumerate(attempts):
            problem, version = problems[name]
            when = NOW - timedelta(days=days_ago)
            db.add(PracticeSubmission(
                problem_id=problem["id"], student_id=student.id, code="pass",
                client_request_id=f"attempt-{index}", request_digest=str(index),
                grading_version_id=version["grading_version_id"], grading_status="completed",
                counted_for_rank=counted, score=score, created_at=when, finished_at=when,
            ))
    return student.id, headers


def test_streak_counts_only_first_eligible_solves_without_snapshot(
    client, db_session_factory, monkeypatch,
):
    monkeypatch.setattr(practice_stats_service, "utcnow", lambda: NOW)
    _, headers = _history(client, db_session_factory, [
        ("旧题", 6, 100, True), ("不计榜", 3, 100, False), ("未通过", 2, 0, True),
        ("昨天", 1, 100, True), ("今天", 0, 100, True), ("旧题", 0, 100, True),
    ])
    mine = client.get("/api/v1/practice/me", headers=headers).json()["summary"]
    overview = client.get("/api/v1/practice/social/me/overview", headers=headers).json()
    assert mine["streak_days"] == overview["checkin"]["streak_days"] == 2
    assert mine["submission_count"] == 6
    assert mine["accuracy"] == 0.8  # personal scores still include non-ranking results


def test_badge_progress_does_not_fall_back_to_non_ranking_solves(client, db_session_factory):
    student_id, headers = _history(client, db_session_factory, [("普通练习", 0, 100, False)])
    for has_snapshot in (False, True):
        if has_snapshot:
            with db_session_factory.begin() as db:
                practice_stats_service.recompute_student_stats(db, student_id=student_id)
        response = client.get("/api/v1/practice/social/me/overview", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["summary"]["solved_count"] == 1
        assert body["summary"]["ranked_solved_count"] == 0
        assert body["boards"]["deterministic"]["solved_count"] == 0
        badge = next(item for item in body["badges"] if item["key"] == "first_solved")
        assert badge["earned"] is False
        assert badge["progress"] == 0


def test_streak_expires_without_another_submission(client, db_session_factory, monkeypatch):
    monkeypatch.setattr(practice_stats_service, "utcnow", lambda: NOW)
    student_id, headers = _history(client, db_session_factory, [
        ("第一题", 4, 100, True), ("第二题", 3, 100, True), ("第一题", 0, 100, True),
    ])
    last = NOW.date() - timedelta(days=3)
    with db_session_factory.begin() as db:
        previous = practice_stats_service.recompute_student_stats(
            db, student_id=student_id, today=last,
        )
        assert previous["streak_days"] == 2
    mine = client.get("/api/v1/practice/me", headers=headers).json()["summary"]
    overview = client.get("/api/v1/practice/social/me/overview", headers=headers).json()
    assert mine["streak_days"] == overview["summary"]["streak_days"] == 0
    assert overview["checkin"]["streak_days"] == 0
    assert overview["checkin"]["last_active_date"] == last.isoformat()
    assert overview["summary"]["last_active_date"] == last.isoformat()


def test_practice_history_paginates_by_submission_time_then_id(client, db_session_factory):
    _, headers = _history(client, db_session_factory, [
        ("本日先提交", 0, 100, True), ("本日后提交", 0, 70, True), ("早期补录", 2, 60, True),
    ])
    rows = [
        client.get("/api/v1/practice/me", headers=headers, params={"page_size": 1, "page": page}).json()["items"][0]
        for page in range(1, 4)
    ]
    assert [row["problem_title"] for row in rows] == ["本日后提交", "本日先提交", "早期补录"]


def test_submission_history_pages_do_not_lookup_each_problem(client, db_session_factory):
    _, headers = _history(client, db_session_factory, [
        (f"练习 {i}", 0, 100, True) for i in range(5)
    ])
    url = "/api/v1/practice/me"
    client.get(url, headers=headers)  # warm up lazy settings
    with db_session_factory() as db:
        engine = db.get_bind()
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith("select"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        one = client.get(url, headers=headers, params={"page_size": 1}).json()
        small = len(statements)
        statements.clear()
        many = client.get(url, headers=headers, params={"page_size": 5}).json()
        assert len(one["items"]) == 1
        assert [row["problem_title"] for row in many["items"]] == [
            f"练习 {i}" for i in reversed(range(5))
        ]
        assert many["total"] == many["summary"]["submission_count"] == 5
        assert len(statements) == small > 0
        assert all("practice_submissions.code" not in sql for sql in statements)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
