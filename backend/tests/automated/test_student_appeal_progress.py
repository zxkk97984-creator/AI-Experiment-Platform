"""A submission's progress link must search its student's history, not just the inbox page."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models import CodeGrade, GradeAppeal, Submission
from test_appeals_flow import API, REASON, _headers, _simple_grade, make_student_fixture


@pytest.fixture()
def old_appeal(client, db_session_factory):
    grade_id, target_id = _simple_grade(db_session_factory)
    headers = _headers(client, "student")
    response = client.post(API, headers=headers, json={
        "target_kind": "submission", "target_id": target_id, "reason": REASON,
    })
    assert response.status_code == 201, response.text
    appeal_id = response.json()["id"]
    other = make_student_fixture(db_session_factory, username="other-history-student")
    now = datetime.now(timezone.utc)
    with db_session_factory.begin() as db:
        old = db.get(GradeAppeal, appeal_id)
        old.created_at = now - timedelta(days=30)
        old.visible_at = old.created_at - timedelta(hours=1)
        db.get(CodeGrade, grade_id).finished_at = old.visible_at
        original = db.get(Submission, target_id)
        original.created_at = old.visible_at - timedelta(minutes=2)
        original.finished_at = old.visible_at
        # Target numbering is independent across the four kinds.
        db.add(GradeAppeal(target_kind="exam_answer", target_id=target_id, student_id=old.student_id,
                           created_at=now, visible_at=now, reason="another kind", status="withdrawn"))
        foreign = Submission(question_id=original.question_id, student_id=other.id,
                             grading_status="completed", code="pass", score=72)
        db.add(foreign)
        db.flush()
        foreign_target_id = foreign.id
        db.add(GradeAppeal(target_kind="submission", target_id=foreign_target_id, student_id=other.id,
                           created_at=now, visible_at=now, reason="other student", status="withdrawn"))
        for i in range(50):
            # Spread the later history over a term, below the five-per-day creation cap.
            created = now - timedelta(hours=8 * i + 1)
            sub = Submission(question_id=original.question_id, student_id=old.student_id,
                             created_at=created - timedelta(minutes=10),
                             finished_at=created - timedelta(minutes=5),
                             grading_status="completed", code="pass", score=60)
            db.add(sub)
            db.flush()
            db.add(GradeAppeal(target_kind="submission", target_id=sub.id, student_id=old.student_id,
                               created_at=created, visible_at=created, reason="later appeal", status="withdrawn"))
    return headers, target_id, appeal_id, foreign_target_id


def test_progress_link_finds_an_older_target_without_widening_the_inbox(client, old_appeal):
    headers, target_id, appeal_id, foreign_target_id = old_appeal
    latest = client.get(f"{API}/mine", headers=headers)
    assert latest.status_code == 200
    assert len(latest.json()["items"]) == 50
    assert appeal_id not in [row["id"] for row in latest.json()["items"]]
    selected = client.get(f"{API}/mine", headers=headers, params={
        "target_kind": "submission", "target_id": target_id,
    })
    assert selected.status_code == 200
    assert [row["id"] for row in selected.json()["items"]] == [appeal_id]
    foreign = client.get(f"{API}/mine", headers=headers, params={
        "target_kind": "submission", "target_id": foreign_target_id,
    })
    assert foreign.status_code == 200
    assert foreign.json()["items"] == []


@pytest.mark.parametrize("params", [
    {"target_kind": "unsupported", "target_id": 1},
    {"target_kind": "submission", "target_id": 0},
    {"target_kind": "submission", "target_id": "99999999999999999999999999999"},
    {"target_kind": "submission"},
    {"target_id": 1},
])
def test_incomplete_or_invalid_progress_target_does_not_return_general_history(
    params, client, db_session_factory,
):
    make_student_fixture(db_session_factory)
    response = client.get(f"{API}/mine", params=params, headers=_headers(client, "student"))
    assert response.status_code == 422
