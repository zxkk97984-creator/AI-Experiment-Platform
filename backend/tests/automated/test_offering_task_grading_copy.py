"""Copied class tasks retain independent, executable grading baselines."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import (Assignment, Exam, ExamQuestion, JudgeGradingVersion,
                        JudgeQuestion, QuestionRubric)
from app.services import grading_version_service as versions
from app.services.grading_values import encode_value
from app.services.rubric_service import build_question_snapshot, _canonical_json, _sha256
from test_school_offerings import school

__all__ = ["school"]


def _source(db, school, kind, mode="legacy"):
    task_model = Assignment if kind == "assignment" else Exam
    task = task_model(course_id=school["course"], title="共享评分模板", status="draft")
    if kind == "exam":
        task.start_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        task.end_at = datetime.now(timezone.utc) + timedelta(hours=2)
    db.add(task); db.flush()
    fields = dict(grading_mode=mode, hidden_tests="assert f(1) == 2")
    if kind == "assignment":
        question = JudgeQuestion(assignment_id=task.id, title="加一", function_name="f", **fields)
    else:
        question = ExamQuestion(exam_id=task.id, question_type="code", prompt="加一",
                                correct_answer={}, points=50, **fields)
    db.add(question); db.flush()
    payload = {"groups": [{"id": "F", "dimension": "F", "max_score": 60,
                           "cases": [{"id": "F1", "input": encode_value((1,)),
                                      "expected": encode_value(2)}]},
                          {"id": "R", "dimension": "R", "max_score": 10,
                           "cases": [{"id": "R1", "input": encode_value((-1,)),
                                      "expected": encode_value(0)}]}]}
    rubric_id = None
    if mode != "legacy":
        question.test_groups = [{"id": "F", "dimension": "F", "max_score": 60},
                                {"id": "R", "dimension": "R", "max_score": 10}]
        snapshot = build_question_snapshot(
            title=getattr(question, "title", None) or question.prompt,
            description=getattr(question, "description", None) if kind == "assignment" else question.prompt,
            function_name=question.function_name if kind == "assignment" else question.prompt,
            teacher_constraints=question.teacher_constraints,
            test_groups=question.test_groups, is_exam=kind == "exam")
        rubric = QuestionRubric(
            **{"judge_question_id" if kind == "assignment" else "exam_question_id": question.id},
            version=3, status="locked", source_snapshot=snapshot,
            source_hash=_sha256(_canonical_json({k: v for k, v in snapshot.items() if k != "reference_solution"})),
            rubric_json={"criteria": [{"name": "算法", "max_score": 20}]}, model_name="fixture",
            locked_at=datetime.now(timezone.utc))
        db.add(rubric); db.flush()
        rubric_id = rubric.id
    version = versions.create_draft(db, question_kind=kind, question_id=question.id,
                                    payload=payload, entry_function="f", rubric_id=rubric_id)
    versions.confirm_version(db, version, confirm_isolated_case_v2=True, actor_id=school["users"]["owner"].id)
    versions.activate_version(db, version)
    question.current_grading_version_id = version.id
    db.commit()
    return task.id, question.id, version.id


def _copy(client, school, kind, source_id, *, offering_index=0):
    role = "owner" if offering_index == 0 else "other"
    response = client.post(f"/api/v1/offerings/{school['offerings'][offering_index]}/tasks/copy",
                           json={"kind": kind, "source_id": source_id}, headers=school["headers"][role])
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _publish(client, school, kind, task_id):
    if kind == "assignment":
        return client.post(f"/api/v1/assignments/{task_id}/publish", headers=school["headers"]["owner"],
                           json={"gradebook_binding": {"enabled": False}})
    return client.patch(f"/api/v1/exams/{task_id}", headers=school["headers"]["owner"],
                        json={"status": "published", "gradebook_binding": {"enabled": False}})


@pytest.mark.parametrize("kind", ["assignment", "exam"])
@pytest.mark.parametrize("mode", ["legacy", "active"])
def test_copy_independently_clones_active_version_and_locked_rubric(client, school, db_session_factory, kind, mode):
    with db_session_factory() as db:
        task_id, question_id, version_id = _source(db, school, kind, mode)
    copied_id = _copy(client, school, kind, task_id)
    sibling_id = _copy(client, school, kind, task_id, offering_index=1)
    task_model, question_model = (Assignment, JudgeQuestion) if kind == "assignment" else (Exam, ExamQuestion)
    target_column = question_model.assignment_id if kind == "assignment" else question_model.exam_id
    with db_session_factory() as db:
        copied = db.get(task_model, copied_id)
        copied_question = db.scalar(select(question_model).where(target_column == copied_id))
        sibling_question = db.scalar(select(question_model).where(target_column == sibling_id))
        source = db.get(JudgeGradingVersion, version_id)
        clone = versions.active_version_for(db, question_kind=kind, question_id=copied_question.id)
        assert copied.status == "draft"
        assert copied.source_task_id == task_id
        assert clone is not None, "copy must include an active grading baseline for the new question"
        assert clone.id != source.id
        assert copied_question.current_grading_version_id == clone.id
        assert sibling_question.current_grading_version_id not in (source.id, clone.id)
        assert clone.version == 1
        assert clone.payload == source.payload
        assert clone.context_snapshot["copied_from"]["grading_version_id"] == source.id
        assert clone.spec_digest == versions.compute_spec_digest(
            clone.payload, clone.entry_function, clone.compare_rules, clone.context_snapshot,
            clone.rubric_id, clone.score_cap_rules)
        if mode == "active":
            source_rubric = db.get(QuestionRubric, source.rubric_id)
            clone_rubric = db.get(QuestionRubric, clone.rubric_id)
            assert clone_rubric is not None and clone_rubric.id != source_rubric.id
            assert clone_rubric.status == "locked" and clone_rubric.version == 1
            assert getattr(clone_rubric, "judge_question_id" if kind == "assignment" else "exam_question_id") == copied_question.id
            assert clone_rubric.rubric_json == source_rubric.rubric_json
            assert clone.context_snapshot["rubric_version"] == 1
            assert clone.spec_digest != source.spec_digest
        cloned_version_id, copied_question_id = clone.id, copied_question.id
        original_payload = deepcopy(source.payload)
        versions.retire_version(db, clone)
        db.commit()
        assert source.status == "active" and source.payload == original_payload
        # Re-enabling a copied version must not retire either other class or source.
        versions.activate_version(db, clone)
        db.commit()
    published = _publish(client, school, kind, copied_id)
    assert published.status_code == 200, published.text
    if kind == "assignment":
        submitted = client.post("/api/v1/judge/submissions", headers=school["headers"]["a"],
                                json={"question_id": copied_question_id, "code": "def f(x): return x + 1"})
        assert submitted.status_code == 201, submitted.text
        from app.models import Submission
        with db_session_factory() as db:
            row = db.scalar(select(Submission).where(Submission.question_id == copied_question_id))
            assert row.grading_version_id == cloned_version_id
    else:
        started = client.post(f"/api/v1/exams/{copied_id}/start", headers=school["headers"]["a"])
        assert started.status_code == 201, started.text
        from app.models import ExamSubmission
        with db_session_factory() as db:
            row = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == copied_id))
            assert row.grading_version_map[str(copied_question_id)]["version_id"] == cloned_version_id


@pytest.mark.parametrize("kind", ["assignment", "exam"])
@pytest.mark.parametrize("invalid", ["draft", "retired", "unconfirmed", "v1", "digest", "wrong_target", "rubric"])
def test_ineligible_template_copies_as_draft_and_cannot_publish(client, school, db_session_factory, kind, invalid):
    with db_session_factory() as db:
        task_id, question_id, version_id = _source(db, school, kind, "active" if invalid == "rubric" else "legacy")
        source = db.get(JudgeGradingVersion, version_id)
        if invalid in ("draft", "retired"):
            source.status = invalid
        elif invalid == "unconfirmed":
            source.context_snapshot = {**source.context_snapshot, "isolated_case_v2_confirmed": False}
        elif invalid == "v1":
            source.payload = {**source.payload, "schema_version": 1, "execution_model": "data_v1"}
        elif invalid == "digest":
            source.spec_digest = "invalid"
        elif invalid == "wrong_target":
            _, other_question, other_version = _source(db, school, kind)
            question = db.get(JudgeQuestion if kind == "assignment" else ExamQuestion, question_id)
            question.current_grading_version_id = other_version
        elif invalid == "rubric":
            rubric = db.get(QuestionRubric, source.rubric_id)
            rubric.status = "draft"
        db.commit()
    copied_id = _copy(client, school, kind, task_id)
    with db_session_factory() as db:
        model = JudgeQuestion if kind == "assignment" else ExamQuestion
        column = model.assignment_id if kind == "assignment" else model.exam_id
        question = db.scalar(select(model).where(column == copied_id))
        assert question.current_grading_version_id is None
        assert versions.active_version_for(db, question_kind=kind, question_id=question.id) is None
    response = _publish(client, school, kind, copied_id)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "GRADING_VERSION_REQUIRED"



@pytest.mark.parametrize("kind", ["assignment", "exam"])
def test_copied_ai_draft_question_can_be_deleted(client, school, db_session_factory, kind):
    with db_session_factory() as db:
        source_id, _, _ = _source(db, school, kind, "active")
        db.commit()
    copied_id = _copy(client, school, kind, source_id)
    with db_session_factory() as db:
        model = JudgeQuestion if kind == "assignment" else ExamQuestion
        column = model.assignment_id if kind == "assignment" else model.exam_id
        copied_question = db.scalar(select(model).where(column == copied_id))
        question_id = copied_question.id
        version_id = copied_question.current_grading_version_id
        rubric_id = db.get(JudgeGradingVersion, version_id).rubric_id
    response = client.delete(f"/api/v1/{'assignments' if kind == 'assignment' else 'exams'}/{copied_id}/questions/{question_id}", headers=school["headers"]["owner"])
    assert response.status_code == 204, response.text
    with db_session_factory() as db:
        assert db.get(model, question_id) is None
        assert db.get(JudgeGradingVersion, version_id) is None
        assert db.get(QuestionRubric, rubric_id) is None
