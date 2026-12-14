"""The admin's seven-day practice report must come from one ledger read."""
from datetime import date, timedelta

from sqlalchemy import event

from app.models.practice import PracticeUsageLog
from practice_test_support import as_admin


def test_seven_day_totals_use_one_ledger_read_and_preserve_empty_days(client, db_session_factory):
    _, auth = as_admin(client, db_session_factory)
    end = date(2024, 2, 29)
    with db_session_factory() as db:
        for offset, student, metric, amount in [
            (-7, 1, "submissions", 400), (-6, 2, "submissions", 9),
            (-4, 0, "ai_amount", 1.25), (-3, 0, "ai_tokens", 0),
            (0, 1, "submissions", 3), (0, 2, "submissions", 7),
            (0, 0, "ai_tokens", 210), (0, 0, "ai_amount", 0.75),
            (1, 0, "ai_tokens", 999),
        ]:
            db.add(PracticeUsageLog(date=end + timedelta(days=offset), student_id=student,
                                    scope="student" if student else "platform",
                                    metric=metric, amount=amount))
        db.commit()
    engine = db_session_factory.kw["bind"]
    reads = []

    def collect(conn, cursor, sql, parameters, context, many):
        if sql.lstrip().upper().startswith("SELECT") and "practice_usage_logs" in sql.lower():
            reads.append(1)

    event.listen(engine, "before_cursor_execute", collect)
    try:
        response = client.get("/api/v1/admin/practice/usage", params={"date": end.isoformat()},
                              headers=auth)
    finally:
        event.remove(engine, "before_cursor_execute", collect)
    assert response.status_code == 200, response.text
    body = response.json()
    days = body["daily"]
    assert [row["date"] for row in days] == [
        (end - timedelta(days=n)).isoformat() for n in range(6, -1, -1)]
    assert [row["submissions"] for row in days] == [9, 0, 0, 0, 0, 0, 10]
    assert [row["ai_tokens"] for row in days] == [0, 0, 0, 0, 0, 0, 210]
    assert [row["ai_amount"] for row in days] == [0, 0, 1.25, 0, 0, 0, 0.75]
    assert body["date"] == days[-1]["date"] == end.isoformat()
    assert body["submissions_today"] == days[-1]["submissions"]
    assert body["ai_tokens_used"] == days[-1]["ai_tokens"]
    assert body["ai_amount_used"] == days[-1]["ai_amount"]
    assert body["queue"]["max_concurrent"] >= 1
    assert len(reads) == 1


def test_usage_rejects_invalid_calendar_date_without_affecting_valid_requests(
        client, db_session_factory):
    _, auth = as_admin(client, db_session_factory)
    url = "/api/v1/admin/practice/usage"
    for value in ("2025-02-29", "2026-04-31", "0001-01-01"):
        response = client.get(url, params={"date": value}, headers=auth)
        assert response.status_code == 422
    empty = client.get(url, params={"date": "2025-02-28"}, headers=auth)
    assert empty.status_code == 200
    assert len(empty.json()["daily"]) == 7
    assert empty.json()["submissions_today"] == empty.json()["ai_tokens_used"] == 0
    assert empty.json()["ai_amount_used"] == 0
