"""练习 AI 阶段的崩溃恢复：重跑必须复用已有 CodeGrade，不得撞唯一约束。

``code_grades.practice_submission_id`` 唯一；恢复扫描把 running 超时的提交
重置为 queued 后，worker 会从头再跑确定性判题并再次进入 AI 阶段。修复前
无条件 INSERT 必然 IntegrityError，提交永远回不到 AI 队列。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import CodeGrade
from app.models.practice import PracticeSubmission
from app.services import practice_queue, practice_service
from practice_test_support import (
    as_admin, as_student, create_and_publish, expected_value_map, grade_now,
)
from test_practice_grading_flow import _install_fake_ai, _switch_ai

CODE = "def solution(a, b):\n    return a + b\n"


def _ai_submission(client, db_session_factory, monkeypatch, test_settings, redis_client):
    admin, admin_header = as_admin(client, db_session_factory, "practice-ai-recover-admin")
    problem, _ = create_and_publish(client, admin_header)
    _switch_ai(client, admin_header, db_session_factory, problem["id"], admin.id)
    _install_fake_ai(monkeypatch)
    _, student = as_student(client, db_session_factory, "practice-ai-recover-student")
    created = client.post(f"/api/v1/practice/problems/{problem['id']}/submissions",
                          json={"code": CODE, "client_request_id": "ai-recover-1"},
                          headers=student)
    assert created.status_code == 202, created.text
    submission_id = created.json()["id"]
    grade_now(db_session_factory, redis_client, submission_id, monkeypatch,
              expected_value_map(db_session_factory, problem["id"], mode="ai"),
              test_settings, pass_ids={"f1", "r1"})
    return problem, submission_id


def _recover_as_stale(db_session_factory, redis_client, submission_id) -> int:
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert row.grading_status == "running"
        row.started_at = datetime.now(timezone.utc) - timedelta(
            seconds=practice_queue.STALE_RUNNING_SECONDS + 60)
        row.claim_token = None
        db.commit()
        stats = practice_queue.recover_stale_submissions(db, redis_client)
    assert stats["running_reset"] == 1, stats
    return row.code_grade_id


def _single_grade(db_session_factory, submission_id):
    with db_session_factory() as db:
        rows = db.scalars(select(CodeGrade).where(
            CodeGrade.practice_submission_id == submission_id)).all()
        assert len(rows) == 1, f"每个练习提交只能有一条 CodeGrade: {rows}"
        return rows[0].id


def test_rerun_after_crash_reuses_code_grade(client, db_session_factory,
                                             test_settings, redis_client, monkeypatch):
    """恢复后重跑：复用同一 CodeGrade，提交回到 running 并最终拿到 AI 分数。"""
    problem, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    grade_id = _recover_as_stale(db_session_factory, redis_client, submission_id)

    grade_now(db_session_factory, redis_client, submission_id, monkeypatch,
              expected_value_map(db_session_factory, problem["id"], mode="ai"),
              test_settings, pass_ids={"f1", "r1"})

    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert row.grading_status == "running", f"应重新进入 AI 阶段: {row.last_error}"
        assert row.last_error is None
        assert row.code_grade_id == grade_id, "必须复用原 CodeGrade id"
        assert practice_service.distinct_solver_counts(db, [problem["id"]]) == {}
    assert _single_grade(db_session_factory, submission_id) == grade_id

    # 复用后的评分行仍可正常完成 AI，最终分数写回提交
    from app.worker import practice_worker

    practice_worker.process_ai_grade_message(db_session_factory, test_settings, grade_id)
    practice_worker.process_ai_grade_message(db_session_factory, test_settings, grade_id)
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert row.grading_status == "completed", row.last_error
        assert row.score == 100.0
        assert row.code_grade_id == grade_id
        assert practice_service.distinct_solver_counts(db, [problem["id"]]) == {problem["id"]: 1}


def test_rerun_reuses_pending_grade_without_integrity_error(
        client, db_session_factory, test_settings, redis_client, monkeypatch):
    """排队/运行态复用：同一行被重置为 pending 再入队，行数始终为 1。"""
    problem, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    grade_id = _recover_as_stale(db_session_factory, redis_client, submission_id)

    grade_now(db_session_factory, redis_client, submission_id, monkeypatch,
              expected_value_map(db_session_factory, problem["id"], mode="ai"),
              test_settings, pass_ids={"f1", "r1"})

    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        assert grade.status in ("pending", "queued"), grade.status
        assert grade.claim_token is None
    assert _single_grade(db_session_factory, submission_id) == grade_id


def test_rerun_repairs_submission_when_ai_already_completed(
        client, db_session_factory, test_settings, redis_client, monkeypatch):
    """AI 已 completed 但提交行未回写：复用终态分数修复，不重复调用 AI。"""
    problem, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    grade_id = _recover_as_stale(db_session_factory, redis_client, submission_id)

    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        grade.status = "completed"
        grade.final_score_100 = 88.5
        db.commit()

    grade_now(db_session_factory, redis_client, submission_id, monkeypatch,
              expected_value_map(db_session_factory, problem["id"], mode="ai"),
              test_settings, pass_ids={"f1", "r1"})

    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert row.grading_status == "completed"
        assert row.score == 88.5
        assert row.code_grade_id == grade_id
    assert _single_grade(db_session_factory, submission_id) == grade_id


def test_rerun_marks_incomplete_when_ai_requires_review(
        client, db_session_factory, test_settings, redis_client, monkeypatch):
    """AI 已是 review_required 终态：收口为人工复核，保留确定性分，不重跑。"""
    problem, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    grade_id = _recover_as_stale(db_session_factory, redis_client, submission_id)

    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        grade.status = "review_required"
        db.commit()

    grade_now(db_session_factory, redis_client, submission_id, monkeypatch,
              expected_value_map(db_session_factory, problem["id"], mode="ai"),
              test_settings, pass_ids={"f1", "r1"})

    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert row.grading_status == "review_required"
        assert row.score == row.deterministic_score == 70.0
        assert "AI 评分未完成" in (row.last_error or "")
        assert db.get(CodeGrade, grade_id).status == "review_required"
    assert _single_grade(db_session_factory, submission_id) == grade_id
