"""重连批次中的迟到重复：唯一约束生效后仍须保留其余事件和答案。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import false, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Exam, ExamAnswer, ExamEvent, ExamSubmission, User
from app.services import exam_service
from app.services.exam_service import record_exam_events
from app.services.time_utils import utc_now
from test_exam_integrity import _event, _generation, _publish, _save_batch, _seed, _start


def test_event_conflict_keeps_new_events_and_answer(client, db_session_factory, monkeypatch):
    ctx = _seed(client, db_session_factory, tag="late_event")
    _publish(client, ctx)
    student = ctx["student"]
    generation = _generation(_start(client, ctx, student))
    base = utc_now() - timedelta(seconds=15)
    blur = _event("blur", base)
    focus = _event("focus", base + timedelta(seconds=5), 5000)
    first = _save_batch(client, ctx, student, generation, events=[blur])
    assert first.status_code == 200, first.text
    assert first.json()["events_recorded"] == 1

    # 只让首次预读看不到已到达的 blur，模拟读快照与并发提交的时间差。
    # 下面的 INSERT、唯一约束、SAVEPOINT、计数查询和提交全部使用真实数据库。
    original = Session.scalars
    missed = False

    def miss_once(db, statement, *args, **kwargs):
        nonlocal missed
        if not missed and tuple(statement.selected_columns.keys()) == ("dedupe_key",):
            missed = True
            statement = statement.where(false())
        return original(db, statement, *args, **kwargs)

    events = [focus, blur, focus, _event("reconnect", base + timedelta(seconds=6))]
    answer = {"question_id": ctx["question_ids"][0], "selected_options": ["A"], "expected_version": 0}
    with monkeypatch.context() as patch:
        patch.setattr(Session, "scalars", miss_once)
        saved = _save_batch(client, ctx, student, generation, events=events, answers=[answer])
    assert missed
    assert saved.status_code == 200, saved.text
    assert saved.json()["events_recorded"] == 2
    assert saved.json()["results"][0]["ok"] is True

    replay = _save_batch(client, ctx, student, generation, events=events)
    assert replay.status_code == 200, replay.text
    assert replay.json()["events_recorded"] == 0
    with db_session_factory() as db:
        sub = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == ctx["exam_id"]))
        assert (sub.blur_count, sub.away_total_ms) == (1, 5000)
        assert sorted(db.scalars(select(ExamEvent.kind))) == ["blur", "focus", "reconnect"]
        saved_answer = db.scalar(select(ExamAnswer).where(ExamAnswer.submission_id == sub.id))
        assert saved_answer.selected_options == ["A"]


def test_event_replay_preserves_other_integrity_errors(client, db_session_factory, monkeypatch):
    ctx = _seed(client, db_session_factory, tag="event_error")
    _publish(client, ctx)
    _start(client, ctx, ctx["student"])
    with db_session_factory() as db:
        sub = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == ctx["exam_id"]))
        original = db.flush

        def fail_event_flush(*args, **kwargs):
            if any(isinstance(item, ExamEvent) for item in db.new):
                raise IntegrityError("event write", {}, ValueError("not a replay"))
            return original(*args, **kwargs)

        monkeypatch.setattr(db, "flush", fail_event_flush)
        with pytest.raises(IntegrityError, match="not a replay"):
            record_exam_events(db, sub, [{"kind": "blur", "client_ts": utc_now()}])
        assert db.scalar(select(ExamEvent.id)) is None


def test_replay_after_another_session_commits(client, db_session_factory):
    ctx = _seed(client, db_session_factory, tag="event_snapshot")
    _publish(client, ctx)
    _start(client, ctx, ctx["student"])
    base = utc_now() - timedelta(seconds=10)
    blur = {"kind": "blur", "client_ts": base}
    focus = {"kind": "focus", "client_ts": base + timedelta(seconds=5), "duration_ms": 5000}
    with db_session_factory() as reader:
        sub = reader.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == ctx["exam_id"]))
        assert reader.scalar(select(ExamEvent.id)) is None
        with db_session_factory.begin() as writer:
            assert record_exam_events(writer, writer.get(ExamSubmission, sub.id), [blur]) == 1
        # MySQL 的 REPEATABLE READ 普通查询可能仍然看不到 writer 提交的新事件。
        assert record_exam_events(reader, sub, [blur, focus]) == 1
        assert (sub.blur_count, sub.away_total_ms) == (1, 5000)
        reader.commit()
    with db_session_factory() as db:
        assert sorted(db.scalars(select(ExamEvent.kind))) == ["blur", "focus"]


def test_device_switch_and_its_event_roll_back_together(client, db_session_factory, monkeypatch):
    """换机事件落库中断后仍可由原设备状态重新发起，不能提前提交新代次。"""
    ctx = _seed(client, db_session_factory, tag="switch_rollback")
    _publish(client, ctx)
    generation = _generation(_start(client, ctx, ctx["student"]))
    original = exam_service._append_exam_events

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("event write interrupted")

    def switch(db):
        sub = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == ctx["exam_id"]))
        return exam_service.takeover_exam_session(
            db, db.get(Exam, sub.exam_id), db.get(User, sub.student_id),
            expected_write_generation=generation, device_id="second-device",
        )

    with monkeypatch.context() as patch:
        patch.setattr(exam_service, "_append_exam_events", interrupted)
        with pytest.raises(RuntimeError, match="event write interrupted"), db_session_factory() as db:
            switch(db)

    with db_session_factory() as db:
        sub = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == ctx["exam_id"]))
        assert sub.write_generation == generation
        assert sub.device_switch_count == 0
        assert db.scalar(select(ExamEvent.id).where(ExamEvent.kind == "device_switch")) is None
        assert switch(db)["submission"]["write_generation"] == generation + 1


def test_ordinary_device_switches_on_distinct_submissions(client, db_session_factory):
    """同场考试两名学生同时换机，首次事件都应写入，不能锁住对方的空键范围。"""
    ctx = _seed(client, db_session_factory, tag="parallel_switch")
    _publish(client, ctx)
    for key in ("student", "student2"):
        _start(client, ctx, ctx[key])
    with db_session_factory() as db:
        student_ids = db.scalars(select(ExamSubmission.student_id).where(
            ExamSubmission.exam_id == ctx["exam_id"],
        )).all()
    assert len(student_ids) == 2

    gate = Barrier(2, timeout=20)

    def switch(student_id):
        with db_session_factory() as db:
            exam = db.get(Exam, ctx["exam_id"])
            student = db.get(User, student_id)
            gate.wait()
            result = exam_service.takeover_exam_session(
                db, exam, student, expected_write_generation=1, device_id="new-device",
            )
            return result["submission"]["write_generation"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(switch, student_ids)) == [2, 2]
    with db_session_factory() as db:
        counts = db.scalars(select(ExamSubmission.device_switch_count).where(
            ExamSubmission.exam_id == ctx["exam_id"],
        )).all()
        assert counts == [1, 1]
