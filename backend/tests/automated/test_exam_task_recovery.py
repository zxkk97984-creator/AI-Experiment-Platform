"""Recovery actions must respect the same final scores and frozen source as grading."""
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models import CodeGrade, ExamAnswer, ExamGrade, ExamSubmission, OpsTaskRecoveryAudit
from conftest import auth_header, create_user, login
from test_exam_regrade_state_consistency import _seed_graded_exam_world

BASE = "/api/v1/admin/task-recovery"


@pytest.fixture()
def failed_exam_grade(client, db_session_factory):
    admin = create_user(db_session_factory, "recovery-admin", "admin")
    teacher = create_user(db_session_factory, "recovery-teacher", "teacher")
    student = create_user(db_session_factory, "recovery-student", "student")
    with db_session_factory() as db:
        ctx = _seed_graded_exam_world(db, teacher, [student], tag="recover")
        keys = ctx["students"][student.id]
        grade = db.get(CodeGrade, keys["cg_id"])
        grade.status, grade.attempt_count = "failed", 1
        db.commit()
    return keys, auth_header(login(client, admin.username)[0])


def execute(client, headers, grade_id, action):
    return client.post(f"{BASE}/execute", headers=headers, json={
        "task_type": "ai_grade_formal", "task_id": grade_id, "action": action,
        "reason": "核实失败的考试评分", "idempotency_key": f"review-{grade_id}-{action}",
    })


@pytest.mark.parametrize("cause", ["stale", "manual", "exhausted"])
def test_recovery_does_not_requeue_invalid_exam_grade(client, db_session_factory, failed_exam_grade, cause):
    keys, headers = failed_exam_grade
    with db_session_factory.begin() as db:
        answer = db.get(ExamAnswer, keys["ans_code_id"])
        if cause == "stale":
            answer.result_revision += 1
        elif cause == "manual":
            answer.manual_score_reason = "历史人工终评"
        else:
            db.get(CodeGrade, keys["cg_id"]).attempt_count = 3
    with patch("app.services.task_recovery_service._wake_redis", return_value=True) as wake:
        preview = client.post(f"{BASE}/preview", headers=headers, json={
            "task_type": "ai_grade_formal", "task_id": keys["cg_id"], "action": "requeue",
        })
        assert preview.status_code == 409, preview.text
        result = execute(client, headers, keys["cg_id"], "requeue")
        assert result.status_code == 409, result.text
        wake.assert_not_called()
    with db_session_factory() as db:
        assert db.get(CodeGrade, keys["cg_id"]).status == "failed"
        assert db.get(ExamSubmission, keys["sub_id"]).status == "graded"
        assert not db.scalar(select(OpsTaskRecoveryAudit.id))


@pytest.mark.parametrize("action", ["requeue", "freeze", "to_review"])
def test_recovery_updates_current_exam_total(client, db_session_factory, failed_exam_grade, action):
    keys, headers = failed_exam_grade
    with patch("app.services.task_recovery_service._wake_redis", return_value=True):
        result = execute(client, headers, keys["cg_id"], action)
    assert result.status_code == 200, result.text
    with db_session_factory() as db:
        parent = db.get(ExamSubmission, keys["sub_id"])
        assert parent.status == ("grading" if action == "requeue" else "review_required")
        assert parent.score is None
        assert not db.scalar(select(ExamGrade.id).where(
            ExamGrade.exam_id == parent.exam_id, ExamGrade.student_id == parent.student_id))
        grade = db.get(CodeGrade, keys["cg_id"])
        assert grade.status == ("queued" if action == "requeue" else "review_required")
