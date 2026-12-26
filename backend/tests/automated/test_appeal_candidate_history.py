"""Appeal selection must filter the student's actual history before taking a page."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models import CodeGrade, Exam, ExamAnswer, ExamSubmission, JudgeQuestion, Submission, User
from app.services.appeal_service import list_student_appeal_candidates
from test_appeals_flow import API, _active_exam_grade, _headers, _simple_grade


@pytest.mark.parametrize("newer_manual", [True, False], ids=["manually-final", "still-eligible"])
def test_older_appeal_candidate_is_searchable_beyond_first_batch(
    client, db_session_factory, newer_manual,
):
    _, old_id = _simple_grade(db_session_factory, finished_days_ago=2)
    grade_id, newer_id = _simple_grade(db_session_factory)
    student_headers = _headers(client, "student")
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        old = db.get(Submission, old_id)
        db.get(JudgeQuestion, old.question_id).title = "历史上的并查集"
        template = db.get(Submission, newer_id)
        manual = {"manual_review": {"score": 0}} if newer_manual else {}
        template.result_details = manual
        rubric = db.get(CodeGrade, grade_id).rubric_id
        for idx in range(80):
            submitted = Submission(
                question_id=template.question_id, student_id=template.student_id,
                code="pass", grading_status="completed", result_details=manual,
            )
            db.add(submitted)
            db.flush()
            db.add(CodeGrade(
                submission_id=submitted.id, rubric_id=rubric, mode="active", status="completed",
                finished_at=now - timedelta(minutes=idx), final_score_100=60,
            ))
        db.commit()

    def fetch(q=None):
        params = {"kind": "submission"}
        if q:
            params["q"] = q
        response = client.get(f"{API}/candidates", params=params, headers=student_headers)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    if newer_manual:
        assert [r["target_id"] for r in fetch()] == [old_id]
    else:
        page = fetch()
        assert len(page) == 50
        assert old_id not in [r["target_id"] for r in page]
    for kw in ("历史上的并查集", f"#{old_id}"):
        results = fetch(kw)
        assert any(item["target_id"] == old_id and item["eligible"] for item in results)


def test_exam_candidate_ranking_uses_release_time_not_answer_id(db_session_factory):
    # Read order is by answer ID: middle undercuts newest, oldest was published
    # most recently. Stopping at the middle would miss the actual top result.
    chains = [_active_exam_grade(db_session_factory) for _ in range(3)]
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        for (chain, grade_id), hours in zip(chains, (0, 5, 2), strict=True):
            finished = now - timedelta(days=1)
            db.get(CodeGrade, grade_id).finished_at = finished
            db.get(ExamAnswer, chain["answer_id"]).finished_at = finished
            db.get(ExamSubmission, chain["submission_id"]).graded_at = finished
            db.get(Exam, chain["exam_id"]).score_published_at = now - timedelta(hours=hours)
        db.commit()
        first = chains[0][0]
        student_id = db.get(ExamSubmission, first["submission_id"]).student_id
        results = list_student_appeal_candidates(
            db, student=db.get(User, student_id), target_kind="exam_answer", limit=1,
        )
        assert [r["target_id"] for r in results] == [first["answer_id"]]
        db.get(Exam, first["exam_id"]).show_score_after_grading = False
        db.commit()
        results = list_student_appeal_candidates(
            db, student=db.get(User, student_id), target_kind="exam_answer", limit=1,
        )
        assert [r["target_id"] for r in results] == [chains[2][0]["answer_id"]]
