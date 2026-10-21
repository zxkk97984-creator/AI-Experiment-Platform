"""MySQL：finalize_if_ready 的等待分支不得持有父行锁。

SQLite 会忽略 ``FOR UPDATE``，因此只有在真实 InnoDB 上才能证明：某个 worker
返回 WAITING（不 commit，等待其他答案）后，另一个会话仍能立即更新父行。
修复前该 UPDATE 会被行锁阻塞直至 ``innodb_lock_wait_timeout``。

需要 ``DAI_TEST_EXAM_FINALIZE_MYSQL_URL`` 指向专用空库
``dai_exam_finalize_verify``；未提供时跳过，不计通过。
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import inspect, text, update
from sqlalchemy.engine import make_url

from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.models import Course, Exam, ExamAnswer, ExamQuestion, ExamSubmission, User
from app.services.exam_grading import FinalizeOutcome, finalize_if_ready

pytestmark = pytest.mark.no_auto_env_seed

DB_NAME = "dai_exam_finalize_verify"


@pytest.fixture()
def mysql_session_factory():
    raw = os.environ.get("DAI_TEST_EXAM_FINALIZE_MYSQL_URL")
    if not raw:
        pytest.skip("Requires DAI_TEST_EXAM_FINALIZE_MYSQL_URL pointing to empty " + DB_NAME)
    url = make_url(raw)
    if url.get_backend_name() != "mysql" or url.database != DB_NAME:
        pytest.fail(f"Refusing MySQL tests outside disposable schema {DB_NAME}")
    engine = create_engine_from_url(raw)
    if inspect(engine).get_table_names():
        engine.dispose()
        pytest.fail("Refusing to modify a nonempty database; supply a newly created disposable MySQL database")
    Base.metadata.create_all(engine)
    factory = sessionmaker_for_engine(engine)
    try:
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(text("UPDATE notebook_templates SET current_version_id = NULL"))
            connection.execute(text("UPDATE environment_profiles SET current_version_id = NULL"))
        Base.metadata.drop_all(engine)
        engine.dispose()


def _seed_waiting_submission(factory) -> int:
    with factory() as db:
        teacher = User(username="ef_t", real_name="EFT", role="teacher", status="active",
                       password_hash="x")
        student = User(username="ef_s", real_name="EFS", role="student", status="active",
                       password_hash="x")
        db.add_all([teacher, student]); db.flush()
        course = Course(title="EFC", status="published", teacher_id=teacher.id)
        db.add(course); db.flush()
        exam = Exam(course_id=course.id, title="EFE", status="published", duration_minutes=60)
        db.add(exam); db.flush()
        question = ExamQuestion(exam_id=exam.id, question_type="code", prompt="Q",
                                correct_answer={}, points=10, hidden_tests="assert True")
        db.add(question); db.flush()
        submission = ExamSubmission(exam_id=exam.id, student_id=student.id, status="grading")
        db.add(submission); db.flush()
        db.add(ExamAnswer(submission_id=submission.id, question_id=question.id,
                          code_answer="def a(): pass", grading_status="pending"))
        db.commit()
        return submission.id


def test_waiting_returns_without_holding_parent_row_lock(mysql_session_factory):
    submission_id = _seed_waiting_submission(mysql_session_factory)

    with mysql_session_factory() as waiter:
        result = finalize_if_ready(submission_id, waiter)
        assert result.outcome == FinalizeOutcome.WAITING

        # waiter 尚未 commit：修复前它持有父行 FOR UPDATE，这里会超时。
        with mysql_session_factory() as other:
            other.execute(text("SET SESSION innodb_lock_wait_timeout = 2"))
            updated = other.execute(
                update(ExamSubmission)
                .where(ExamSubmission.id == submission_id)
                .values(review_reason="probe")
            )
            other.commit()
            assert updated.rowcount == 1
