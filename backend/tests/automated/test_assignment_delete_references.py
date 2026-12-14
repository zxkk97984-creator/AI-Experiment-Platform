"""References must survive deletion requests for shared assignment drafts."""
import pytest
from sqlalchemy import select

from app.models import (
    Assignment, CodeGrade, JudgeGradingVersion, JudgeQuestion, QuestionRubric, Submission,
)
from test_offering_task_grading_copy import _copy, _source
from test_school_offerings import school

__all__ = ["school"]


def test_template_delete_waits_for_last_copy(client, school, db_session_factory):
    with db_session_factory() as db:
        source_id, question_id, version_id = _source(db, school, "assignment", "active")
    copies = [_copy(client, school, "assignment", source_id, offering_index=i) for i in (0, 1)]

    def remove(ident, actor="owner"):
        return client.delete(f"/api/v1/assignments/{ident}", headers=school["headers"][actor])

    for ident, actor in zip(copies, ("owner", "other")):
        response = remove(source_id)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "ASSIGNMENT_IN_USE"
        with db_session_factory() as db:
            assert db.get(Assignment, ident).source_task_id == source_id
            assert db.get(JudgeQuestion, question_id).current_grading_version_id == version_id
            child = db.scalar(select(JudgeQuestion).where(JudgeQuestion.assignment_id == ident))
            assert child.current_grading_version_id not in (None, version_id)
            assert db.get(JudgeGradingVersion, version_id).status == "active"
        assert remove(ident, actor).status_code == 204

    assert remove(source_id).status_code == 204
    with db_session_factory() as db:
        assert db.get(Assignment, source_id) is None
        assert db.get(JudgeQuestion, question_id) is None
        assert db.get(JudgeGradingVersion, version_id) is None


@pytest.mark.parametrize("with_grade", [True, False])
def test_keep_unassigned_history_on_draft_delete(client, school, db_session_factory, with_grade):
    # Legacy tasks retain their work before an administrator assigns an offering.
    with db_session_factory() as db:
        source_id, question_id, version_id = _source(db, school, "assignment", "active")
        rubric_id = db.get(JudgeGradingVersion, version_id).rubric_id
        submission = Submission(
            question_id=question_id, student_id=school["users"]["a"].id, code="def f(x): return x + 1",
            grading_version_id=version_id, grading_status="completed", status="passed", score=85,
        )
        db.add(submission)
        db.flush()
        submission_id = submission.id
        if with_grade:
            grade = CodeGrade(submission_id=submission_id, rubric_id=rubric_id, mode="ai",
                              status="completed", final_score_100=85)
            db.add(grade)
            db.flush()
            grade_id = grade.id
        db.commit()

    response = client.delete(f"/api/v1/assignments/{source_id}", headers=school["headers"]["owner"])
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "ASSIGNMENT_HAS_SUBMISSIONS"
    with db_session_factory() as db:
        assert db.get(Assignment, source_id).offering_id is None
        assert db.get(JudgeQuestion, question_id).current_grading_version_id == version_id
        assert db.get(JudgeGradingVersion, version_id).rubric_id == rubric_id
        assert db.get(QuestionRubric, rubric_id).status == "locked"
        saved = db.get(Submission, submission_id)
        assert (saved.grading_version_id, saved.score) == (version_id, 85)
        if with_grade:
            grade = db.get(CodeGrade, grade_id)
            assert (grade.submission_id, grade.final_score_100) == (submission_id, 85)
