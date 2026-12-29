"""考试与成绩保障（专项 06）自动化回归：截止时间、保存异常、保障视图。"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import HTTPException
from app.models import (
    Exam, ExamAnswer, ExamSubmission, OpsExamSaveCounter, OpsExamSaveEvent, User,
)
from app.services import time_utils
from app.services.exam_service import (
    extend_exam_submission, force_submit_exam_submission, scan_expired_exams,
    takeover_exam_session,
)
from app.services.time_utils import as_utc, utc_now
from conftest import auth_header, create_user, login
from test_exam_integrity import (
    _CHOICE, _generation, _publish, _save_batch, _seed, _start, _submit,
)

API = "/api/v1"


def _lock_probe(engine):
    from sqlalchemy import event

    state = {"locked": False}

    def after_cursor_execute(conn, cursor, sql, params, context, many):
        stmt = getattr(getattr(context, "compiled", None), "statement", None)
        if getattr(stmt, "_for_update_arg", None) is not None and any(
            desc.get("entity") is ExamSubmission
            for desc in getattr(stmt, "column_descriptions", ())
        ):
            state["locked"] = True

    event.listen(engine, "after_cursor_execute", after_cursor_execute)
    return state, after_cursor_execute


def test_extend_and_takeover_use_time_after_lock_crossing_deadline(
    client, db_session_factory, test_settings, monkeypatch, redis_client,
):
    from sqlalchemy import event

    ctx = _seed(client, db_session_factory, tag="dl_ext", questions=_CHOICE)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        deadline = (utc_now() - timedelta(seconds=5)).replace(tzinfo=None, microsecond=0)
        sub.expires_at = deadline
        db.commit()
        teacher = db.query(User).filter_by(username="integrity_teacher_dl_ext").one()
        state, listener = _lock_probe(db.get_bind())
        # 锁前时间早于截止、锁后时间越过截止（模拟等待行锁跨过截止时刻）。
        monkeypatch.setattr(
            time_utils, "utc_now",
            lambda: as_utc(deadline) if state["locked"] else as_utc(deadline) - timedelta(seconds=3),
        )
        try:
            with pytest.raises(HTTPException) as exc:
                extend_exam_submission(sub, 10, teacher, db, settings=test_settings)
        finally:
            event.remove(db.get_bind(), "after_cursor_execute", listener)
        assert state["locked"] is True
        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == "EXAM_EXPIRED"
        db.refresh(sub)
        assert sub.status in ("submitted", "grading", "graded")
        assert sub.submission_reason == "time_expired"
        assert as_utc(sub.expires_at) == as_utc(deadline)  # 延时未生效

    ctx2 = _seed(client, db_session_factory, tag="dl_take", questions=_CHOICE)
    _publish(client, ctx2)
    started2 = _start(client, ctx2, ctx2["student"])
    sub2_id = started2["submission"]["id"]
    generation = _generation(started2)
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub2_id)
        exam = db.get(Exam, ctx2["exam_id"])
        student = db.query(User).filter_by(username="integrity_student_dl_take").one()
        deadline = (utc_now() - timedelta(seconds=5)).replace(tzinfo=None, microsecond=0)
        sub.expires_at = deadline
        db.commit()
        state, listener = _lock_probe(db.get_bind())
        monkeypatch.setattr(
            time_utils, "utc_now",
            lambda: as_utc(deadline) if state["locked"] else as_utc(deadline) - timedelta(seconds=3),
        )
        try:
            with pytest.raises(HTTPException) as exc:
                takeover_exam_session(db, exam, student, expected_write_generation=generation)
        finally:
            event.remove(db.get_bind(), "after_cursor_execute", listener)
        assert state["locked"] is True
        assert exc.value.status_code == 403
        assert exc.value.detail["code"] == "EXAM_EXPIRED"
        db.refresh(sub)
        assert sub.status in ("submitted", "grading", "graded")
        assert sub.submission_reason == "time_expired"
        assert int(sub.write_generation) == generation  # 未提升写入代次


def test_save_events_counters_and_recovery_via_api(client, db_session_factory, redis_client):
    ctx = _seed(client, db_session_factory, tag="save_ev", questions=[_CHOICE, {**_CHOICE, "prompt": "3+3=?"}])
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    generation = _generation(started)
    q1, q2 = ctx["question_ids"]

    # 第一次成功保存 q1（v1）
    ok1 = _save_batch(client, ctx, ctx["student"], generation, answers=[
        {"question_id": q1, "selected_options": ["A"], "expected_version": 0},
    ])
    assert ok1.status_code == 200 and ok1.json()["results"][0]["ok"]
    assert ok1.json()["results"][0]["version"] == 1

    # 批量：q1 期望版本过旧（冲突）+ q2 正常；HTTP 200 但逐题失败分开统计
    batch = _save_batch(client, ctx, ctx["student"], generation, answers=[
        {"question_id": q1, "selected_options": ["B"], "expected_version": 0},
        {"question_id": q2, "selected_options": ["A"], "expected_version": 0},
    ])
    assert batch.status_code == 200, batch.text
    results = {r["question_id"]: r for r in batch.json()["results"]}
    assert results[q1]["ok"] is False and results[q1]["code"] == "ANSWER_VERSION_CONFLICT"
    assert results[q2]["ok"] is True

    with db_session_factory() as db:
        events = db.query(OpsExamSaveEvent).order_by(OpsExamSaveEvent.id).all()
        assert len(events) == 1
        event = events[0]
        assert event.question_id == q1 and event.error_code == "ANSWER_VERSION_CONFLICT"
        assert event.outcome == "pending" and event.entry == "save_answer_batch"
        assert event.request_id.startswith("req_")
        counter = db.query(OpsExamSaveCounter).one()
        assert counter.requests >= 2 and counter.failed_items >= 1 and counter.items >= 2
        submission_id = event.submission_id

    # 后续成功版本使异常恢复
    recover = _save_batch(client, ctx, ctx["student"], generation, answers=[
        {"question_id": q1, "selected_options": ["A"], "expected_version": 1},
    ])
    assert recover.status_code == 200 and recover.json()["results"][0]["ok"]
    with db_session_factory() as db:
        event = db.query(OpsExamSaveEvent).one()
        assert event.outcome == "recovered" and event.recovered_at is not None
        assert "batch_save" in (event.recovery_basis or "")

    # 单题 HTTP 409 冲突也记录事件，并在恢复后转为 recovered
    single = client.put(
        f"{API}/exams/{ctx['exam_id']}/answers/{q1}",
        headers=auth_header(ctx["student"]),
        json={"selected_options": ["C"], "expected_version": 0,
              "expected_write_generation": generation},
    )
    assert single.status_code == 409
    with db_session_factory() as db:
        pending = db.query(OpsExamSaveEvent).filter_by(
            question_id=q1, outcome="pending", entry="save_answer").all()
        assert len(pending) == 1
    fixed = client.put(
        f"{API}/exams/{ctx['exam_id']}/answers/{q1}",
        headers=auth_header(ctx["student"]),
        json={"selected_options": ["A"], "expected_version": 2,
              "expected_write_generation": generation},
    )
    assert fixed.status_code == 201, fixed.text
    with db_session_factory() as db:
        assert db.query(OpsExamSaveEvent).filter_by(
            question_id=q1, outcome="pending", entry="save_answer").count() == 0

    # 到期后保存：按规则拒绝（rejected_by_rule）并自动交卷
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, submission_id)
        sub.expires_at = (utc_now() - timedelta(seconds=5)).replace(tzinfo=None)
        db.commit()
    expired = client.put(
        f"{API}/exams/{ctx['exam_id']}/answers/{q2}",
        headers=auth_header(ctx["student"]),
        json={"selected_options": ["A"], "expected_version": 1,
              "expected_write_generation": generation},
    )
    assert expired.status_code == 403
    assert expired.json()["detail"]["code"] == "EXAM_EXPIRED"
    with db_session_factory() as db:
        rejected = db.query(OpsExamSaveEvent).filter_by(error_code="EXAM_EXPIRED").all()
        assert len(rejected) == 1 and rejected[0].outcome == "rejected_by_rule"
        sub = db.get(ExamSubmission, submission_id)
        assert sub.status in ("submitted", "grading", "graded", "review_required")
        assert sub.submission_reason == "time_expired"

    # 保障视图（管理员 与 任课教师）
    create_user(db_session_factory, "assurance_admin", "admin")
    admin_token, _ = login(client, "assurance_admin")
    exam_view = client.get(f"{API}/admin/monitoring/exams", headers=auth_header(admin_token))
    assert exam_view.status_code == 200, exam_view.text
    item = next(i for i in exam_view.json()["items"] if i["exam_id"] == ctx["exam_id"])
    assert item["counts"]["expected"] >= 1
    assert item["counts"]["started"] >= 1
    assert item["save_stats"]["requests"] >= 4
    assert item["rates"]["save_request_failure_rate"] is not None
    assert item["rates"]["item_failure_rate"] is not None

    detail = client.get(f"{API}/admin/monitoring/exams/{ctx['exam_id']}", headers=auth_header(admin_token))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["students"] and body["events"]
    assert body["students"][0]["name"]
    assert "code_answer" not in body["events"][0]
    # 无分母场景：无保存记录时返回 unknown 而不是 0
    no_save_ctx = _seed(client, db_session_factory, tag="nosave", questions=_CHOICE)
    empty = client.get(f"{API}/admin/monitoring/exams/{no_save_ctx['exam_id']}",
                       headers=auth_header(admin_token))
    assert empty.json()["rates"]["save_request_failure_rate"] is None
    assert empty.json()["rates"]["denominator_status"]["save_requests"] == "no_denominator"

    # 任课教师可读取本人考试的保障明细；其他教师被拒绝
    teacher_assurance = client.get(f"{API}/exams/{ctx['exam_id']}/assurance",
                                   headers=auth_header(ctx["teacher"]))
    assert teacher_assurance.status_code == 200
    create_user(db_session_factory, "other_assurance_teacher", "teacher")
    other_token, _ = login(client, "other_assurance_teacher")
    denied = client.get(f"{API}/exams/{ctx['exam_id']}/assurance", headers=auth_header(other_token))
    assert denied.status_code == 403


def test_exam_list_scoping_for_teachers(client, db_session_factory):
    ctx_a = _seed(client, db_session_factory, tag="scope_a", questions=_CHOICE)
    ctx_b = _seed(client, db_session_factory, tag="scope_b", questions=_CHOICE)
    teacher_a = ctx_a["teacher"]
    listed = client.get(f"{API}/admin/monitoring/exams", headers=auth_header(teacher_a))
    assert listed.status_code == 403  # 管理监控接口仅管理员
    my_exams = client.get(f"{API}/exams", headers=auth_header(teacher_a)).json()
    ids = {e["id"] for e in my_exams.get("items", my_exams if isinstance(my_exams, list) else [])}
    assert ctx_a["exam_id"] in ids and ctx_b["exam_id"] not in ids


def test_sqlite_scan_submit_idempotency_and_force_submit(
    client, db_session_factory, test_settings, redis_client,
):
    ctx = _seed(client, db_session_factory, tag="scan_dl", questions=_CHOICE, start_delta=-10, end_delta=5)
    _publish(client, ctx)
    started = _start(client, ctx, ctx["student"])
    sub_id = started["submission"]["id"]
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        sub.expires_at = (utc_now() - timedelta(seconds=2)).replace(tzinfo=None)
        db.commit()
        now = utc_now()
        metrics1 = scan_expired_exams(db, now)
        metrics2 = scan_expired_exams(db, now)
        assert metrics1["expired_claimed"] >= 1
        db.expire_all()
        sub = db.get(ExamSubmission, sub_id)
        assert sub.submission_reason == "time_expired"
        assert sub.status in ("graded", "grading", "review_required")
        assert metrics2["expired_claimed"] == 0  # 扫描重入不重复认领

    # 重复交卷返回同一结果，不重复计分
    resubmit = _submit(client, ctx, ctx["student"], _generation(started))
    assert resubmit.status_code == 201
    body = resubmit.json()
    assert body["submission"]["submission_reason"] == "time_expired"
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        assert sub.submission_reason == "time_expired"
        grade_count = db.query(ExamAnswer).filter_by(submission_id=sub_id).count()
        assert grade_count == 1

    # 教师强制收卷原因保留
    ctx2 = _seed(client, db_session_factory, tag="force_sub", questions=_CHOICE)
    _publish(client, ctx2)
    started2 = _start(client, ctx2, ctx2["student2"])
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, started2["submission"]["id"])
        teacher = db.query(User).filter_by(username="integrity_teacher_force_sub").one()
        force_submit_exam_submission(sub, teacher, db)
        db.refresh(sub)
        assert sub.status != "started"
        assert sub.submission_reason == "teacher_forced"
        assert int(sub.write_generation) == _generation(started2)


def test_batch_save_before_start_returns_rule_error_without_crashing(
    client, db_session_factory, redis_client,
):
    ctx = _seed(client, db_session_factory, tag="batch_nosub", questions=[_CHOICE])
    _publish(client, ctx)
    qid = ctx["question_ids"][0]
    resp = _save_batch(client, ctx, ctx["student"], 1, answers=[
        {"question_id": qid, "selected_options": ["A"], "expected_version": 0},
    ])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"] and body["results"][0]["ok"] is False
    assert body["results"][0]["code"] == "EXAM_NOT_STARTED"


def test_assurance_grading_counts_do_not_double_count_pending_submissions(
    client, db_session_factory, redis_client,
):
    ctx = _seed(client, db_session_factory, tag="grading_counts", questions=_CHOICE)
    _publish(client, ctx)
    started1 = _start(client, ctx, ctx["student"])
    started2 = _start(client, ctx, ctx["student2"])
    qid = ctx["question_ids"][0]
    with db_session_factory() as db:
        sub1 = db.get(ExamSubmission, started1["submission"]["id"])
        sub2 = db.get(ExamSubmission, started2["submission"]["id"])
        sub1.status = "grading"
        sub1.submitted_at = utc_now().replace(tzinfo=None)
        sub2.status = "submitted"
        sub2.submitted_at = utc_now().replace(tzinfo=None)
        db.add(ExamAnswer(
            submission_id=sub1.id, question_id=qid,
            selected_options=["A"], grading_status="running", version=1,
        ))
        db.add(ExamAnswer(
            submission_id=sub2.id, question_id=qid,
            selected_options=["B"], grading_status="pending", version=1,
        ))
        db.commit()

    create_user(db_session_factory, "assurance_counts_admin", "admin")
    admin_token, _ = login(client, "assurance_counts_admin")
    detail = client.get(f"{API}/admin/monitoring/exams/{ctx['exam_id']}",
                        headers=auth_header(admin_token))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["roster_summary"]["status_counts"]["grading"] == 1
    assert body["roster_summary"]["status_counts"]["submitted"] == 1
    # counts.grading 只反映名单状态分布；待评分任务单列在 pending_grading
    assert body["counts"]["grading"] == 1
    assert body["counts"]["pending_grading"] == 2
    assert body["counts"]["grading"] + body["counts"]["submitted"] == 2

    listed = client.get(f"{API}/admin/monitoring/exams", headers=auth_header(admin_token))
    assert listed.status_code == 200, listed.text
    item = next(i for i in listed.json()["items"] if i["exam_id"] == ctx["exam_id"])
    assert item["counts"]["grading"] == 1
    assert item["counts"]["pending_grading"] == 2
