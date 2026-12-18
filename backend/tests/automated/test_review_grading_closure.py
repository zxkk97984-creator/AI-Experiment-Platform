"""Regression proofs for reviewed score mutations and manual result precedence."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models import AcademicTerm, Assignment, CodeGrade, Course, CourseOffering, ExamAnswer, ExamGrade, ExamSubmission, GradeOverride, ManualScoreAudit, Submission, TeachingClass, User
from app.services.gradebook_service import source_score
from app.services.submission_status import assignment_display
from tests.automated.conftest import auth_header, create_user, login, make_code_grade, make_rubric
from test_exam_review_promotion import _setup, _add_active_cg
from test_manual_score_and_projection import _case, _tokens
from test_ai_grade_terminal_state import grading_world, _seed_ai_grade, _FakeAIClient, _ai_payload

__all__ = ["grading_world"]


def test_override_recalculates_already_graded_exam(client, db_session_factory):
    token, parent_id, answer_id, question_id = _setup(client, db_session_factory)
    with db_session_factory() as db:
        grade_id = _add_active_cg(db, answer_id, question_id, status="completed", scaled=10)
        parent = db.get(ExamSubmission, parent_id)
        parent.status, parent.score = "graded", 20
        db.get(ExamAnswer, answer_id).score = 10
        db.add(ExamGrade(exam_id=parent.exam_id, student_id=parent.student_id, score=20))
        db.commit()
    response = client.post(f"/api/v1/ai-grading/grades/{grade_id}/override",
                           headers=auth_header(token),
                           json={"final_score_100": 91.25, "reason": "复核后修改",
                                 "expected_result_revision": 0})
    assert response.status_code == 200, response.text
    with db_session_factory() as db:
        parent = db.get(ExamSubmission, parent_id)
        assert db.get(ExamAnswer, answer_id).score == 18.3
        assert parent.score == 28.3
        assert db.scalar(select(ExamGrade.score).where(ExamGrade.exam_id == parent.exam_id)) == 28.3
        assert db.get(ExamAnswer, answer_id).result_revision == 1


@pytest.mark.parametrize("ai_status", ["review_required", "completed"])
def test_manual_final_wins_over_old_ai_review(client, db_session_factory, ai_status):
    submission_id, question_id = _case(db_session_factory)
    rubric_id = make_rubric(db_session_factory, judge_question_id=question_id)
    grade_id = make_code_grade(db_session_factory, submission_id=submission_id, rubric_id=rubric_id)
    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        grade.status, grade.needs_teacher_review = ai_status, True
        sub = db.get(Submission, submission_id)
        assignment = db.get(Assignment, sub.question.assignment_id)
        assignment.status = "published"
        offering_id, assignment_id, student_id = assignment.offering_id, assignment.id, sub.student_id
        db.commit()
    student_token, teacher_token = _tokens(client, db_session_factory)
    response = client.patch(f"/api/v1/judge/submissions/{submission_id}/manual-score",
                            headers=auth_header(teacher_token),
                            json={"score": 95, "reason": "教师已核定", "expected_result_revision": 0})
    assert response.status_code == 200, response.text
    view = client.get(f"/api/v1/judge/submissions/{submission_id}", headers=auth_header(student_token)).json()
    assert view["score_finalized"] is True
    assert view["grading_source"] == "manual"
    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        assert grade.status == ai_status and grade.needs_teacher_review is True
        sub = db.get(Submission, submission_id)
        assert assignment_display(sub, grade)[0] == "graded"
        column = SimpleNamespace(source_kind="assignment", source_id=assignment_id, selection="latest")
        result = source_score(db, column, offering_id, student_id)
        assert result["state"] == "scored" and result["score"] == "95.00"


@pytest.mark.parametrize("operation", ["override", "retry", "manual", "regrade"])
@pytest.mark.parametrize("closure", ["offering", "term"])
@pytest.mark.parametrize("role", ["teacher", "admin"])
def test_archived_offering_rejects_score_mutations(client, db_session_factory, operation, closure, role):
    submission_id, question_id = _case(db_session_factory)
    rubric_id = make_rubric(db_session_factory, judge_question_id=question_id)
    grade_id = make_code_grade(db_session_factory, submission_id=submission_id, rubric_id=rubric_id)
    _, teacher_token = _tokens(client, db_session_factory)
    if role == "admin":
        create_user(db_session_factory, "review-admin", "admin")
        teacher_token, _ = login(client, "review-admin")
    with db_session_factory() as db:
        sub = db.get(Submission, submission_id)
        db.get(CodeGrade, grade_id).status = "review_required"
        offering = db.get(CourseOffering, sub.question.assignment.offering_id)
        if closure == "offering":
            offering.status = "archived"
        else:
            db.get(AcademicTerm, offering.academic_term_id).status = "closed"
        db.commit()
    if operation == "manual":
        response = client.patch(f"/api/v1/judge/submissions/{submission_id}/manual-score",
                                headers=auth_header(teacher_token),
                                json={"score": 95, "reason": "不可修改", "expected_result_revision": 0})
    elif operation == "regrade":
        response = client.post(f"/api/v1/ai-grading/questions/assignment/{question_id}/regrade",
                               headers=auth_header(teacher_token))
    else:
        response = client.post(f"/api/v1/ai-grading/grades/{grade_id}/{operation}",
                               headers=auth_header(teacher_token),
                               json={"final_score_100": 95, "reason": "不可修改",
                                     "expected_result_revision": 0} if operation == "override" else None)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "OFFERING_READ_ONLY"
    with db_session_factory() as db:
        assert db.get(Submission, submission_id).score == 10
        assert db.get(CodeGrade, grade_id).status == "review_required"


def test_real_ai_success_can_requeue_twice(db_session_factory, test_settings, redis_client, grading_world):
    from app.api.ai_grading import _requeue_grade
    from app.worker.judge_worker import process_ai_grade

    grade_id = _seed_ai_grade(db_session_factory, grading_world)
    for revision in (1, 2, 3):
        with db_session_factory() as db, \
                patch("app.services.ai_client.DeepSeekClient", return_value=_FakeAIClient(_ai_payload())), \
                patch("app.services.ai_grading_service.analyze_python", return_value={"tool_status": {"ruff": "ok", "radon": "ok"}}):
            assert process_ai_grade(db, redis_client, test_settings, grade_id) is not None
        with db_session_factory() as db:
            grade = db.get(CodeGrade, grade_id)
            target = db.get(Submission, grade.submission_id)
            assert target.result_revision == revision
            assert grade.deterministic_details["source"]["result_revision"] == 0
            assert grade.deterministic_details["source"]["accepted_result_revision"] == revision
            if revision < 3:
                assert _requeue_grade(db, redis_client, grade, allow_completed=True)["ok"]


@pytest.mark.parametrize("mutation", [None, "revision", "score", "review", "accepted", "no_evidence", "manual_audit", "override"])
def test_old_ai_publication_requires_complete_unchanged_evidence(
        db_session_factory, test_settings, redis_client, grading_world, mutation):
    from fastapi import HTTPException
    from app.api.ai_grading import _requeue_grade
    from app.worker.judge_worker import process_ai_grade

    grade_id = _seed_ai_grade(db_session_factory, grading_world)
    with db_session_factory() as db, \
            patch("app.services.ai_client.DeepSeekClient", return_value=_FakeAIClient(_ai_payload())), \
            patch("app.services.ai_grading_service.analyze_python", return_value={"tool_status": {"ruff": "ok", "radon": "ok"}}):
        assert process_ai_grade(db, redis_client, test_settings, grade_id) is not None
    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        target = db.get(Submission, grade.submission_id)
        target.grading_status = "completed"
        details = dict(grade.deterministic_details)
        source = dict(details["source"])
        source.pop("accepted_result_revision")
        teacher_id = db.get(Course, grading_world["course_id"]).teacher_id
        if mutation == "revision": target.result_revision += 1
        elif mutation == "score": target.score += 1
        elif mutation == "review": grade.needs_teacher_review = True
        elif mutation == "accepted": source["accepted_result_revision"] = True
        elif mutation == "no_evidence": grade.ai_result = None
        elif mutation == "manual_audit":
            db.add(ManualScoreAudit(target_kind="submission", target_id=target.id, score=target.score,
                                   reason="same score", actor_id=teacher_id, actor_role="teacher", result_revision=1))
        elif mutation == "override":
            db.add(GradeOverride(code_grade_id=grade.id, original_snapshot={}, replacement_snapshot={}, reason="same score", reviewer_id=teacher_id))
        grade.deterministic_details = {**details, "source": source}
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(grade, "deterministic_details")
        db.commit()
        if mutation is None:
            assert _requeue_grade(db, redis_client, grade, allow_completed=True)["ok"]
            db.refresh(grade)
            assert grade.deterministic_details["source"]["accepted_result_revision"] == 1
        else:
            with pytest.raises(HTTPException) as denied:
                _requeue_grade(db, redis_client, grade, allow_completed=True)
            assert denied.value.detail["code"] == "STALE_GRADING_SOURCE"


def test_exam_override_rolls_back_with_audit_failure(client, db_session_factory):
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    token, parent_id, answer_id, question_id = _setup(client, db_session_factory)
    with db_session_factory() as db:
        grade_id = _add_active_cg(db, answer_id, question_id, status="completed", scaled=10)
        parent = db.get(ExamSubmission, parent_id)
        parent.status, parent.score = "graded", 20
        db.get(ExamAnswer, answer_id).score = 10
        db.add(ExamGrade(exam_id=parent.exam_id, student_id=parent.student_id, score=20))
        db.commit()
    def refuse_audit(session, *_):
        if any(isinstance(obj, GradeOverride) for obj in session.new):
            raise RuntimeError("audit persistence failed")
    event.listen(Session, "before_flush", refuse_audit)
    try:
        with pytest.raises(RuntimeError, match="audit persistence failed"):
            client.post(f"/api/v1/ai-grading/grades/{grade_id}/override", headers=auth_header(token),
                        json={"final_score_100": 95, "reason": "must be atomic",
                              "expected_result_revision": 0})
    finally:
        event.remove(Session, "before_flush", refuse_audit)
    with db_session_factory() as db:
        assert db.get(ExamAnswer, answer_id).score == 10
        assert db.get(ExamSubmission, parent_id).score == 20
        assert db.scalar(select(ExamGrade.score).where(ExamGrade.exam_id == db.get(ExamSubmission, parent_id).exam_id)) == 20


def test_two_appeals_after_ai_publications_with_retired_bound_version(
        db_session_factory, test_settings, redis_client, grading_world):
    from app.models import Course, GradeAppeal, JudgeGradingVersion
    from conftest import grant_teaching_fixture
    from app.services.appeal_service import create_appeal, handle_appeal
    from app.worker.judge_worker import process_ai_grade

    grade_id = _seed_ai_grade(db_session_factory, grading_world)
    with db_session_factory() as db:
        grant_teaching_fixture(db, db.get(Course, grading_world["course_id"]),
                               [grading_world["student_id"]])
        db.commit()
    def run_ai():
        with db_session_factory() as db, \
                patch("app.services.ai_client.DeepSeekClient", return_value=_FakeAIClient(_ai_payload())), \
                patch("app.services.ai_grading_service.analyze_python", return_value={"tool_status": {"ruff": "ok", "radon": "ok"}}):
            assert process_ai_grade(db, redis_client, test_settings, grade_id) is not None
    run_ai()
    for revision in (1, 2):
        with db_session_factory() as db:
            grade = db.get(CodeGrade, grade_id)
            target = db.get(Submission, grade.submission_id)
            db.get(JudgeGradingVersion, target.grading_version_id).status = "retired"
            db.commit()
            appeal = create_appeal(db, redis_client, student=db.get(User, target.student_id),
                                   target_kind="submission", target_id=target.id,
                                   reason="请求复核本次算法评分和边界情况，提供完整重评证据。" * 3, window_days=7)
            assert appeal.result_revision_snapshot == grade.result_revision
            appeal_id = appeal.id
            actor = db.scalar(select(User).where(User.username == "term_t"))
            handle_appeal(db, redis_client, appeal=appeal, actor=actor, action="regrade", comment="同意重新评分")
            assert db.get(GradeAppeal, appeal_id).status == "regrading"
        run_ai()
        with db_session_factory() as db:
            assert db.get(GradeAppeal, appeal_id).status == "upheld"
            grade = db.get(CodeGrade, grade_id)
            assert db.get(Submission, grade.submission_id).result_revision == revision + 1
