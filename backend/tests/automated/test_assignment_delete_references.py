"""References must survive deletion requests for shared assignment drafts."""
import pytest
from sqlalchemy import select

from app.models import (
    Assignment, CodeGrade, JudgeGradingVersion, JudgeQuestion, QuestionRubric, Submission,
)
from test_offering_task_grading_copy import _copy, _source
from test_school_offerings import school

__all__ = ["school"]


@pytest.mark.parametrize("disabled", [False, True])
def test_withdrawn_assignment_preserves_gradebook_reference(client, school, db_session_factory, disabled):
    from app.services.gradebook_service import bound_column

    with db_session_factory() as db:
        source_id, _, _ = _source(db, school, "assignment")
    task_id = _copy(client, school, "assignment", source_id)
    offering = school["offerings"][0]
    headers = school["headers"]["owner"]
    url = f"/api/v1/assignments/{task_id}"
    published = client.post(f"{url}/publish", headers=headers,
                            json={"gradebook_binding": {"enabled": True, "category_key": "regular"}})
    assert published.status_code == 200, published.text
    if disabled:
        binding = f"/api/v1/gradebooks/offerings/{offering}/binding/assignment/{task_id}"
        response = client.put(binding, headers=headers, json={"enabled": False})
        assert response.status_code == 200, response.text
    assert client.post(f"{url}/unpublish", headers=headers).status_code == 200
    removed = client.delete(url, headers=headers)
    assert removed.status_code == 409, removed.text
    assert removed.json()["detail"]["code"] == "ASSIGNMENT_IN_USE"
    with db_session_factory() as db:
        assert db.get(Assignment, task_id).status == "draft"
        assert bound_column(db, offering, "assignment", task_id).inactive is disabled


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


def test_unpublished_legacy_assignment_keeps_scoring_but_allows_metadata(client, school, db_session_factory):
    with db_session_factory() as db:
        source_id, qid, version_id = _source(db, school, "assignment")
        db.get(Assignment, source_id).status = "published"
        db.add(Submission(
            question_id=qid, student_id=school["users"]["a"].id, code="def f(x): return x + 1",
            grading_version_id=version_id, grading_status="completed", status="accepted", score=85,
        ))
        db.commit()

    headers = school["headers"]["owner"]
    url = f"/api/v1/assignments/{source_id}"
    assert client.post(f"{url}/unpublish", headers=headers).status_code == 200
    metadata = client.patch(url, headers=headers, json={"title": "旧作业", "due_at": "2099-01-01T00:00:00Z"})
    assert metadata.status_code == 200, metadata.text
    assert metadata.json()["title"] == "旧作业"
    assert metadata.json()["due_at"].startswith("2099-01-01")

    changes = [
        client.post(f"{url}/questions", headers=headers, json={"title": "新题", "function_name": "g", "hidden_tests": "pass"}),
        client.patch(f"{url}/questions/{qid}", headers=headers, json={"hidden_tests": "assert f(2) == 3"}),
        client.patch(url, headers=headers, json={"import_policy_mode": "restricted", "allowed_imports": ["os"]}),
        client.put(f"/api/v1/ai-grading/questions/assignment/{qid}/config", headers=headers,
                   json={"grading_mode": "legacy", "teacher_constraints": {}, "reference_solution": "def f(x): return x+1"}),
    ]
    for change in changes:
        assert change.status_code == 409, change.text
        assert change.json()["detail"]["code"] == "ASSIGNMENT_HAS_SUBMISSIONS"
    with db_session_factory() as db:
        assert db.scalars(select(JudgeQuestion.id).where(JudgeQuestion.assignment_id == source_id)).all() == [qid]
        question = db.get(JudgeQuestion, qid)
        assert question.hidden_tests == "assert f(1) == 2"
        assert question.current_grading_version_id == version_id
        submission = db.scalar(select(Submission).where(Submission.question_id == qid))
        assert (submission.grading_version_id, submission.score) == (version_id, 85)
