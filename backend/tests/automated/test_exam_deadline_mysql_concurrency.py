"""MySQL 并发回归（06.1）：等待答卷行锁期间跨过截止时间与收卷竞争。

仅在独立可丢弃 MySQL（DAI_DATABASE_URL=mysql...）运行；SQLite 分支由
test_exam_assurance.py 覆盖。
"""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.models import Exam, ExamAnswer, ExamSubmission, User
from app.services.exam_service import (
    extend_exam_submission, save_answer, save_answers_batch, scan_expired_exams,
    submit_exam, takeover_exam_session,
)
from app.services.time_utils import as_utc, utc_now
from conftest import auth_header, login
from test_exam_integrity import (
    _CHOICE, _generation, _publish, _save_batch, _seed, _start, _submit,
)

pytestmark = pytest.mark.mysql_concurrency


def _require_mysql():
    import os

    url = os.environ.get("DAI_DATABASE_URL", "")
    if not url.startswith("mysql"):
        pytest.skip("需要独立可丢弃 MySQL（DAI_DATABASE_URL=mysql...）")
    if os.environ.get("DAI_ALLOW_TEST_DB_RESET") != "1":
        pytest.skip("需要显式 DAI_ALLOW_TEST_DB_RESET=1 的可丢弃测试库")


@pytest.fixture()
def mysql_env():
    _require_mysql()


def _device_token(client, exam_id: int) -> str | None:
    try:
        for cookie in client.cookies.jar:
            if cookie.name == f"dai_exam_device_{exam_id}":
                return cookie.value
    except Exception:
        pass
    return None


def _hold_row_lock(engine, table, row_id, *, expires_at=None):
    """Open a transaction holding SELECT ... FOR UPDATE on a row."""
    conn = engine.connect()
    trans = conn.begin()
    if expires_at is not None:
        conn.execute(
            table.__table__.update().where(table.id == row_id).values(expires_at=expires_at)
        )
    conn.execute(select(table).where(table.id == row_id).with_for_update())
    return conn, trans


def _run_in_thread(fn):
    result = {}

    def target():
        try:
            result["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, result


def _wait_blocked(thread, timeout=10.0):
    deadline = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)


@pytest.mark.parametrize("with_device_token", [False, True])
def test_duplicate_receipt_releases_exam_lock_before_response(
        client, db_session_factory, test_settings, mysql_env, with_device_token):
    """A duplicated submission must not hold up the rest of the class."""
    ctx = _seed(client, db_session_factory, tag="my_dupe", questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    generation = _generation(started)
    token = _device_token(client, ctx["exam_id"]) if with_device_token else None
    if with_device_token:
        assert token
    status = select(ExamSubmission.status).where(ExamSubmission.id == sub_id)
    with db_session_factory() as duplicate:
        # Take the repeatable-read snapshot before the other request wins.
        stale = duplicate.get(ExamSubmission, sub_id)
        exam = duplicate.get(Exam, ctx["exam_id"])
        student = duplicate.get(User, stale.student_id)
        assert stale.status == "started"
        first = _submit(client, ctx, ctx["student"], generation)
        assert first.status_code == 201
        assert first.json()["submission"]["status"] == "graded"
        assert duplicate.scalar(status) == "started"  # Earlier InnoDB REPEATABLE READ snapshot.
        receipt = submit_exam(exam, student, duplicate, expected_write_generation=generation,
                              device_token=token, settings=test_settings)
        assert receipt.id == first.json()["submission"]["id"] == sub_id
        assert receipt.status == "graded"
        assert receipt.submission_reason == "manual"
        # Keep the duplicate session open while another connection takes both locks.
        with db_session_factory() as other:
            for model, ident in ((Exam, ctx["exam_id"]), (ExamSubmission, sub_id)):
                assert other.scalar(select(model.id).where(model.id == ident)
                                    .with_for_update(nowait=True)) == ident
        # Receipt queries must also see the winner, beyond the refreshed ORM object.
        assert duplicate.scalar(status) == "graded"


def test_extend_waits_for_lock_then_sees_deadline(client, db_session_factory, mysql_env):
    ctx = _seed(client, db_session_factory, tag="my_ext", questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    with db_session_factory() as db:
        engine = db.get_bind()
        teacher = db.query(User).filter_by(username="integrity_teacher_my_ext").one()
        teacher_id = teacher.id
    lock_conn, lock_trans = _hold_row_lock(engine, ExamSubmission, sub_id,
                                           expires_at=(utc_now() - timedelta(seconds=2)).replace(tzinfo=None))
    try:
        def action():
            with db_session_factory() as db:
                submission = db.get(ExamSubmission, sub_id)
                teacher_row = db.get(User, teacher_id)
                return extend_exam_submission(submission, 10, teacher_row, db)

        thread, result = _run_in_thread(action)
        _wait_blocked(thread)
        assert thread.is_alive(), "extend 必须在行锁上等待"
        lock_trans.commit()
        thread.join(timeout=15)
        assert "error" in result and not thread.is_alive()
        exc = result["error"]
        assert isinstance(exc, HTTPException) and exc.status_code == 409
        assert exc.detail["code"] == "EXAM_EXPIRED"
    finally:
        try:
            lock_trans.rollback()
        except Exception:
            pass
        lock_conn.close()
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        assert sub.status in ("submitted", "grading", "graded")
        assert sub.submission_reason == "time_expired"
        assert as_utc(sub.expires_at) < utc_now()


def test_save_answer_waits_for_lock_then_expires_without_overwriting(client, db_session_factory, mysql_env):
    ctx = _seed(client, db_session_factory, tag="my_save", questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    generation = _generation(started)
    qid = ctx["question_ids"][0]
    device_token = _device_token(client, ctx["exam_id"])
    assert device_token
    first = _save_batch(client, ctx, ctx["student"], generation, answers=[
        {"question_id": qid, "selected_options": ["B"], "expected_version": 0},
    ])
    assert first.status_code == 200 and first.json()["results"][0]["ok"]
    version = first.json()["results"][0]["version"]
    with db_session_factory() as db:
        engine = db.get_bind()
        student = db.query(User).filter_by(username="integrity_student_my_save").one()
        student_id = student.id
    lock_conn, lock_trans = _hold_row_lock(engine, ExamSubmission, sub_id,
                                           expires_at=(utc_now() - timedelta(seconds=2)).replace(tzinfo=None))
    try:
        def action():
            with db_session_factory() as db:
                student_row = db.get(User, student_id)
                return save_answer(
                    db, ctx["exam_id"], qid, student_row,
                    {"selected_options": ["A"], "expected_version": version},
                    expected_write_generation=generation, device_token=device_token,
                )

        thread, result = _run_in_thread(action)
        _wait_blocked(thread)
        assert thread.is_alive(), "save_answer 必须在行锁上等待"
        lock_trans.commit()
        thread.join(timeout=15)
        assert isinstance(result.get("error"), HTTPException)
        assert result["error"].detail["code"] == "EXAM_EXPIRED"
    finally:
        try:
            lock_trans.rollback()
        except Exception:
            pass
        lock_conn.close()
    with db_session_factory() as db:
        answer = db.scalar(select(ExamAnswer).where(
            ExamAnswer.submission_id == sub_id, ExamAnswer.question_id == qid))
        assert answer.selected_options == ["B"] and answer.version == version
        sub = db.get(ExamSubmission, sub_id)
        assert sub.status in ("submitted", "grading", "graded")
        assert sub.submission_reason == "time_expired"


def test_takeover_and_batch_wait_for_lock_then_reject_expired(client, db_session_factory, mysql_env):
    ctx = _seed(client, db_session_factory, tag="my_take", questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    generation = _generation(started)
    with db_session_factory() as db:
        engine = db.get_bind()
        student = db.query(User).filter_by(username="integrity_student_my_take").one()
        student_id = student.id
        exam_id = ctx["exam_id"]
    lock_conn, lock_trans = _hold_row_lock(engine, ExamSubmission, sub_id,
                                           expires_at=(utc_now() - timedelta(seconds=2)).replace(tzinfo=None))
    try:
        def takeover():
            with db_session_factory() as db:
                exam = db.get(Exam, exam_id)
                row = db.get(User, student_id)
                return takeover_exam_session(db, exam, row, expected_write_generation=generation)

        thread, result = _run_in_thread(takeover)
        _wait_blocked(thread)
        assert thread.is_alive()
        lock_trans.commit()
        thread.join(timeout=15)
        exc = result.get("error")
        assert isinstance(exc, HTTPException) and exc.status_code == 403
        assert exc.detail["code"] == "EXAM_EXPIRED"
    finally:
        try:
            lock_trans.rollback()
        except Exception:
            pass
        lock_conn.close()
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        assert int(sub.write_generation) == generation
        assert sub.status in ("submitted", "grading", "graded")

    # batch 等待锁后整批到期拒绝
    ctx2 = _seed(client, db_session_factory, tag="my_batch", questions=_CHOICE)
    _publish(client, ctx2)
    started2 = _start(client, ctx2, ctx2["student"])
    sub2_id = started2["submission"]["id"]
    generation2 = _generation(started2)
    device_token2 = _device_token(client, ctx2["exam_id"])
    assert device_token2
    with db_session_factory() as db:
        engine = db.get_bind()
        student2 = db.query(User).filter_by(username="integrity_student_my_batch").one()
        student2_id = student2.id
        exam2_id = ctx2["exam_id"]
        qid2 = ctx2["question_ids"][0]
    lock_conn, lock_trans = _hold_row_lock(engine, ExamSubmission, sub2_id,
                                           expires_at=(utc_now() - timedelta(seconds=2)).replace(tzinfo=None))
    try:
        def batch():
            with db_session_factory() as db:
                exam = db.get(Exam, exam2_id)
                row = db.get(User, student2_id)
                return save_answers_batch(
                    db, exam, row,
                    [{"question_id": qid2, "selected_options": ["A"], "expected_version": 0}],
                    expected_write_generation=generation2, device_token=device_token2,
                )

        thread, result = _run_in_thread(batch)
        _wait_blocked(thread)
        assert thread.is_alive()
        lock_trans.commit()
        thread.join(timeout=15)
        value = result.get("value")
        assert value is not None
        assert all(not item["ok"] and item["code"] == "EXAM_EXPIRED" for item in value["results"])
    finally:
        try:
            lock_trans.rollback()
        except Exception:
            pass
        lock_conn.close()
    with db_session_factory() as db:
        assert db.get(ExamSubmission, sub2_id).submission_reason == "time_expired"


def test_scan_and_submit_race_single_submission_and_single_grade(client, db_session_factory, mysql_env):
    ctx = _seed(client, db_session_factory, tag="my_race", questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    generation = _generation(started)
    # 考试已在 end_at 之后，但本场统一模式下提交创建时已过期？改用直接扫描与手动提交并发。
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        sub.expires_at = (utc_now() - timedelta(seconds=1)).replace(tzinfo=None)
        db.commit()
        student_id = db.query(User).filter_by(username="integrity_student_my_race").one().id
        exam_id = ctx["exam_id"]
    barrier = threading.Barrier(2)

    def scan_once():
        barrier.wait(timeout=10)
        with db_session_factory() as db:
            return scan_expired_exams(db, utc_now())

    def submit_once():
        barrier.wait(timeout=10)
        with db_session_factory() as db:
            exam = db.get(Exam, exam_id)
            row = db.get(User, student_id)
            try:
                submit_exam(exam, row, db, expected_write_generation=generation)
                return {"ok": True}
            except HTTPException as exc:
                return {"error": exc.detail.get("code") if isinstance(exc.detail, dict) else str(exc)}

    results = []

    def wrap(fn):
        try:
            results.append(fn())
        except Exception as exc:  # noqa: BLE001
            results.append({"exception": type(exc).__name__})

    t1 = threading.Thread(target=wrap, args=(scan_once,), daemon=True)
    t2 = threading.Thread(target=wrap, args=(submit_once,), daemon=True)
    t1.start(); t2.start(); t1.join(timeout=30); t2.join(timeout=30)
    assert not t1.is_alive() and not t2.is_alive()
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        assert sub.status in ("graded", "grading", "review_required")
        assert sub.submission_reason in ("time_expired", "manual")
        answers = db.scalars(select(ExamAnswer).where(ExamAnswer.submission_id == sub_id)).all()
        assert len(answers) == 1
        # 计分只发生一次：单选答对应正确得分或未作答 0，不能出现重复汇总
        assert answers[0].score is not None
