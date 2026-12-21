"""AI 复核新契约：结果修订乐观锁、十进制定点、完整历史快照与“核对无误”确认。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.models import (
    Assignment, AuditEvent, CodeGrade, Course, GradeOverride, JudgeGradingVersion,
    JudgeQuestion, Submission,
)
from tests.automated.conftest import (
    auth_header, create_user, login, make_rubric, make_submission, make_teacher,
)

API = "/api/v1/ai-grading"


def _teacher_headers(client, db_session_factory):
    make_teacher(db_session_factory)
    token, _ = login(client, "teacher")
    return auth_header(token)


def _setup_grade(
    db_session_factory, *, needs_review=True, result_revision=0, final_score=54.8037,
    grade_status=None, mode="active",
):
    submission_id = make_submission(
        db_session_factory, grading_status="completed", score=10.0, result_details={},
    )
    with db_session_factory() as db:
        submission = db.get(Submission, submission_id)
        question_id = submission.question_id
        question = db.get(JudgeQuestion, question_id)
        assignment = db.get(Assignment, question.assignment_id)
        course_id = assignment.course_id
        course_title = db.get(Course, course_id).title
    rubric_id = make_rubric(
        db_session_factory, judge_question_id=question_id, version=2, status="locked",
    )
    with db_session_factory() as db:
        submission = db.get(Submission, submission_id)
        version = JudgeGradingVersion(
            judge_question_id=question_id, version=3, status="active",
            execution_mode="data_v1", grading_mode_snapshot=mode, entry_function="f",
            payload={"schema_version": 2, "execution_model": "isolated_case_v2",
                     "binary_cases": [], "groups": [{"id": "F1", "dimension": "F", "max_score": 60.0}]},
            compare_rules={}, score_cap_rules=[], context_snapshot={"prompt": "fixture"},
            rubric_id=rubric_id, source_kind="manual",
            source_digest="a" * 64, spec_digest="b" * 64,
        )
        db.add(version)
        db.flush()
        submission.grading_version_id = version.id
        submission.result_revision = result_revision
        submission.score = 10.0
        submission.status = "accepted"
        submission.grading_status = "completed"
        grade = CodeGrade(
            submission_id=submission_id, rubric_id=rubric_id, mode=mode,
            status=grade_status or ("review_required" if needs_review else "completed"),
            functional_score=30.1234, robustness_score=5.0001,
            algorithm_score=14.68, quality_score=5.0002,
            raw_total=54.8037 if final_score is not None else None,
            score_cap=None, final_score_100=final_score, scaled_score=None,
            deterministic_details={
                "groups": [{"id": "F1", "dimension": "F", "max_score": 60.0}],
                "source": {"result_revision": 0, "grading_version_id": version.id},
                "grading_version_id": version.id,
            },
            ai_result={"rubric_version": 2, "needs_teacher_review": bool(needs_review)},
            needs_teacher_review=bool(needs_review),
            review_reason="AI 输出低于置信阈值" if needs_review else None,
            claim_token="stale-claim",
            result_revision=result_revision,
            finished_at=datetime.now(timezone.utc),
        )
        db.add(grade)
        db.flush()
        db.commit()
        return {
            "grade_id": grade.id, "submission_id": submission_id, "question_id": question_id,
            "assignment_id": assignment.id, "course_id": course_id, "course_title": course_title,
            "version_id": version.id, "rubric_id": rubric_id,
        }


def test_confirm_no_change_audits_without_fake_override_and_exposes_revision(
    client, db_session_factory,
):
    ids = _setup_grade(db_session_factory, needs_review=True, result_revision=0)
    headers = _teacher_headers(client, db_session_factory)

    listing_before = client.get(f"{API}/grades", headers=headers,
                                params={"kind": "assignment", "course_id": ids["course_id"]})
    assert listing_before.status_code == 200, listing_before.text
    page = listing_before.json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["result_revision"] == 0
    assert item["kind"] == "assignment"
    assert item["course_id"] == ids["course_id"] and item["course_title"] == ids["course_title"]
    assert item["question_id"] == ids["question_id"] and item["question_title"] == "测试题目"
    assert item["task_id"] == ids["assignment_id"] and item["task_title"] == "测试作业"
    assert item["entry_title"] == item["task_title"]
    assert client.get(f"{API}/grades", headers=headers,
                      params={"course_id": ids["course_id"] + 9999}).json()["total"] == 0

    detail_before = client.get(f"{API}/grades/{ids['grade_id']}", headers=headers).json()
    assert detail_before["result_revision"] == 0
    assert detail_before["kind"] == "assignment"
    assert detail_before["course_id"] == ids["course_id"]
    assert detail_before["task_title"] == "测试作业"
    assert detail_before["confirmations"] == []

    missing_revision = client.post(f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
                                   json={"reason": "核对无误"})
    assert missing_revision.status_code == 422
    blank_reason = client.post(f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
                               json={"expected_result_revision": 0, "reason": "   "})
    assert blank_reason.status_code == 422
    with_score = client.post(f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
                             json={"expected_result_revision": 0, "reason": "核对无误",
                                   "final_score_100": 90})
    assert with_score.status_code == 422
    assert client.get(f"{API}/grades/{ids['grade_id']}", headers=headers).json()["result_revision"] == 0

    confirmed = client.post(f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
                            json={"expected_result_revision": 0, "reason": "逐项核对证据后确认无误"})
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["action"] == "confirmed_no_change"
    assert body["changed"] is False and body["scores_changed"] is False
    assert body["result_revision"] == 1
    assert body["original"]["final_score_100"] == body["replacement"]["final_score_100"] == 54.8037
    assert body["original"]["components"] == body["replacement"]["components"]
    assert body["confirmation"]["reason"] == "逐项核对证据后确认无误"
    assert body["confirmation"]["event_type"] == "confirmed_no_change"
    assert body["confirmation"]["no_score_change"] is True

    with db_session_factory() as db:
        grade = db.get(CodeGrade, ids["grade_id"])
        target = db.get(Submission, ids["submission_id"])
        assert grade.final_score_100 == 54.8037
        assert grade.algorithm_score == 14.68 and grade.quality_score == 5.0002
        assert grade.functional_score == 30.1234 and grade.robustness_score == 5.0001
        assert grade.raw_total == 54.8037
        assert grade.status == "completed"
        assert grade.needs_teacher_review is False and grade.review_reason is None
        assert grade.claim_token is None and grade.result_revision == 1
        assert target.score == 54.8037 and target.result_revision == 1
        assert db.scalar(select(func.count()).select_from(GradeOverride)) == 0
        events = db.scalars(select(AuditEvent).where(AuditEvent.action == "ai_grade.review_confirmed")).all()
        assert len(events) == 1
        assert events[0].actor_id is not None and events[0].target_id == str(ids["grade_id"])
        assert events[0].changes["original_snapshot"]["final_score_100"] == 54.8037
        assert events[0].changes["replacement_snapshot"]["final_score_100"] == 54.8037
        assert events[0].changes["scores_changed"] is False

    detail_after = client.get(f"{API}/grades/{ids['grade_id']}", headers=headers).json()
    assert detail_after["result_revision"] == 1
    assert detail_after["overrides"] == []
    assert len(detail_after["confirmations"]) == 1
    confirmation = detail_after["confirmations"][0]
    assert confirmation["reason"] == "逐项核对证据后确认无误"
    assert confirmation["result_revision_before"] == 0 and confirmation["result_revision_after"] == 1
    assert confirmation["scores_before"] == confirmation["scores_after"]
    assert confirmation["replacement_snapshot"]["rules"]["grading_version"] == 3
    assert confirmation["replacement_snapshot"]["rules"]["grading_version_id"] == ids["version_id"]
    assert confirmation["replacement_snapshot"]["rules"]["rubric_version"] == 2
    assert client.get(f"{API}/grades", headers=headers, params={
        "kind": "assignment", "course_id": ids["course_id"]}).json()["items"][0]["result_revision"] == 1

    stale = client.post(f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
                        json={"expected_result_revision": 0, "reason": "重复确认"})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "RESULT_REVISION_CONFLICT"
    not_pending = client.post(f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
                              json={"expected_result_revision": 1, "reason": "再次确认"})
    assert not_pending.status_code == 409
    assert not_pending.json()["detail"]["code"] == "REVIEW_NOT_PENDING"
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == "ai_grade.review_confirmed")) == 1
        assert db.scalar(select(func.count()).select_from(GradeOverride)) == 0


def test_override_requires_expected_revision_fixed_point_and_records_full_precision(
    client, db_session_factory,
):
    ids = _setup_grade(db_session_factory, needs_review=False, result_revision=2)
    headers = _teacher_headers(client, db_session_factory)
    url = f"{API}/grades/{ids['grade_id']}/override"

    changed = client.post(url, headers=headers, json={
        "expected_result_revision": 2, "algorithm_score": "15.0000",
        "reason": "复核算法分项，仅调整算法得分",
    })
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["changed"] is True and body["result_revision"] == 3
    original, replacement = body["original"], body["replacement"]
    assert original["result_revision"] == 2 and replacement["result_revision"] == 3
    assert original["algorithm_score"] == 14.68 and original["score_decimal"]["algorithm_score"] == "14.68"
    assert original["quality_score"] == 5.0002
    assert original["raw_total"] == 54.8037 and original["final_score_100"] == 54.8037
    assert original["rules"]["grading_version_id"] == ids["version_id"]
    assert original["rules"]["grading_version"] == 3
    assert original["rules"]["rubric_version"] == 2
    assert original["rules"]["rubric_id"] == ids["rubric_id"]
    assert original["conversion"]["base_score_max"] == 100
    assert original["conversion"]["exam_points"] is None
    assert original["target"]["score"] == 10.0
    assert replacement["algorithm_score"] == 15.0 and replacement["quality_score"] == 5.0002
    assert replacement["raw_total"] == 55.1237 and replacement["final_score_100"] == 55.1237
    assert replacement["requested_scores"]["algorithm_score"] == "15.0000"
    assert replacement["needs_teacher_review"] is False

    with db_session_factory() as db:
        grade = db.get(CodeGrade, ids["grade_id"])
        target = db.get(Submission, ids["submission_id"])
        assert grade.algorithm_score == 15.0 and grade.quality_score == 5.0002
        assert grade.final_score_100 == 55.1237 and grade.result_revision == 3
        assert target.score == 55.1237 and target.result_revision == 3
        record = db.scalar(select(GradeOverride).where(GradeOverride.code_grade_id == ids["grade_id"]))
        assert record.original_snapshot["functional_score"] == 30.1234
        assert record.replacement_snapshot["robustness_score"] == 5.0001
        assert record.replacement_snapshot["rules"]["grading_version_id"] == ids["version_id"]

    stale = client.post(url, headers=headers, json={
        "expected_result_revision": 2, "final_score_100": "100",
        "reason": "旧页面并发改分不应静默覆盖",
    })
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "RESULT_REVISION_CONFLICT"
    invalid_precision = client.post(url, headers=headers, json={
        "expected_result_revision": 3, "algorithm_score": "15.12345",
        "reason": "小数位超出范围",
    })
    assert invalid_precision.status_code == 422
    non_finite = client.post(url, headers=headers, json={
        "expected_result_revision": 3, "algorithm_score": "NaN",
        "reason": "非有限数值",
    })
    assert non_finite.status_code == 422
    with db_session_factory() as db:
        grade = db.get(CodeGrade, ids["grade_id"])
        assert grade.final_score_100 == 55.1237 and grade.algorithm_score == 15.0
        assert grade.result_revision == 3
        assert db.scalar(select(func.count()).select_from(GradeOverride).where(
            GradeOverride.code_grade_id == ids["grade_id"])) == 1

    next_change = client.post(url, headers=headers, json={
        "expected_result_revision": 3, "quality_score": "6.5",
        "reason": "继续调整质量分并保持算法分历史",
    })
    assert next_change.status_code == 200, next_change.text
    second = next_change.json()
    assert second["original"]["algorithm_score"] == 15.0
    assert second["original"]["quality_score"] == 5.0002
    assert second["replacement"]["quality_score"] == 6.5
    assert second["replacement"]["raw_total"] == 56.6235
    assert second["replacement"]["final_score_100"] == 56.6235
    assert second["result_revision"] == 4

    detail = client.get(f"{API}/grades/{ids['grade_id']}", headers=headers).json()
    assert detail["result_revision"] == 4
    assert len(detail["overrides"]) == 2
    assert detail["overrides"][0]["replacement_snapshot"]["final_score_100"] == 56.6235
    assert detail["overrides"][1]["original_snapshot"]["final_score_100"] == 54.8037
    assert detail["confirmations"] == []
    assert client.get(f"{API}/grades", headers=headers, params={
        "kind": "assignment", "course_id": ids["course_id"]}).json()["items"][0]["result_revision"] == 4


def test_confirm_fails_closed_for_inflight_missing_score_stale_and_outsiders(
    client, db_session_factory,
):
    headers = _teacher_headers(client, db_session_factory)

    in_flight = _setup_grade(db_session_factory, needs_review=True, result_revision=0,
                             grade_status="running")
    denied = client.post(f"{API}/grades/{in_flight['grade_id']}/confirm", headers=headers,
                         json={"expected_result_revision": 0, "reason": "复核证据"})
    assert denied.status_code == 409
    assert denied.json()["detail"]["code"] == "AI_GRADING_IN_PROGRESS"
    with db_session_factory() as db:
        grade = db.get(CodeGrade, in_flight["grade_id"])
        assert grade.needs_teacher_review is True and grade.result_revision == 0
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == "ai_grade.review_confirmed")) == 0

    missing = _setup_grade(db_session_factory, needs_review=True, result_revision=0, final_score=None)
    no_score = client.post(f"{API}/grades/{missing['grade_id']}/confirm", headers=headers,
                           json={"expected_result_revision": 0, "reason": "尝试确认空分"})
    assert no_score.status_code == 409
    assert no_score.json()["detail"]["code"] == "GRADE_SCORE_MISSING"
    with db_session_factory() as db:
        grade = db.get(CodeGrade, missing["grade_id"])
        assert grade.needs_teacher_review is True and grade.final_score_100 is None

    stale = client.post(f"{API}/grades/{missing['grade_id']}/confirm", headers=headers,
                        json={"expected_result_revision": 9, "reason": "过期页面"})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "RESULT_REVISION_CONFLICT"

    create_user(db_session_factory, "outsider_teacher", "teacher")
    other_token, _ = login(client, "outsider_teacher")
    outsider = client.post(f"{API}/grades/{missing['grade_id']}/confirm",
                           headers=auth_header(other_token),
                           json={"expected_result_revision": 0, "reason": "跨课程访问"})
    assert outsider.status_code in (403, 404), outsider.text
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == "ai_grade.review_confirmed")) == 0
        assert db.get(CodeGrade, missing["grade_id"]).result_revision == 0


def _student_result(client, submission_id):
    token, _ = login(client, "student")
    response = client.get(
        f"/api/v1/judge/submissions/{submission_id}/result",
        headers=auth_header(token),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _unified_row(client, teacher_headers, course_id, submission_id, *, status="graded"):
    response = client.get(
        "/api/v1/submissions/unified",
        headers=teacher_headers,
        params={"kind": "assignment", "course_id": course_id, "status": status, "page_size": 50},
    )
    assert response.status_code == 200, response.text
    return next(row for row in response.json()["items"] if row["id"] == submission_id)


def test_student_result_reports_confirmed_teacher_review_not_ai_completion(client, db_session_factory):
    ids = _setup_grade(db_session_factory, needs_review=True, result_revision=0, final_score=54.8037)
    headers = _teacher_headers(client, db_session_factory)
    confirmed = client.post(
        f"{API}/grades/{ids['grade_id']}/confirm", headers=headers,
        json={"expected_result_revision": 0, "reason": "逐项核对评分证据，确认不改分"},
    )
    assert confirmed.status_code == 200, confirmed.text

    result = _student_result(client, ids["submission_id"])
    assert result["grading_source"] == "manual"
    assert result["grading_source_label"] == "教师已复核，分数未变"
    assert result["teacher_review_action"] == "confirmed"
    assert result["original_ai_score"] == pytest.approx(54.8037)
    assert result["score"] == pytest.approx(54.8037)
    assert result["score_finalized"] is True
    assert len(result["review_history"]) == 1
    entry = result["review_history"][0]
    assert entry["action"] == "confirmed"
    assert entry["score_before"] == entry["score_after"] == pytest.approx(54.8037)
    assert entry["changed"] is False
    # 学生侧只公开可核对的分数与动作，不返回教师内部审计理由。
    assert "reason" not in entry
    assert "逐项核对评分证据，确认不改分" not in str(result["review_history"])
    assert "original_snapshot" not in str(result["review_history"])
    assert "actor_id" not in str(result["review_history"])

    teacher_detail = client.get(
        f"/api/v1/judge/submissions/{ids['submission_id']}/teacher", headers=headers,
    ).json()
    assert teacher_detail["grading_source"] == "manual"
    assert teacher_detail["grading_source_label"] == "教师已复核，分数未变"
    assert teacher_detail["teacher_review_action"] == "confirmed"
    assert teacher_detail["original_ai_score"] == pytest.approx(54.8037)

    row = _unified_row(client, headers, ids["course_id"], ids["submission_id"])
    assert row["grading_source"] == "manual"
    assert row["grading_source_label"] == "教师已复核，分数未变"
    assert row["teacher_review_action"] == "confirmed"
    assert row["original_ai_score"] == pytest.approx(54.8037)


def test_student_result_tracks_override_high_low_and_repeat_history(client, db_session_factory):
    ids = _setup_grade(db_session_factory, needs_review=True, result_revision=0, final_score=44.5533)
    headers = _teacher_headers(client, db_session_factory)
    url = f"{API}/grades/{ids['grade_id']}/override"

    for revision, target, reason in (
        (0, "60", "教师复核后上调至 60"),
        (1, "70", "再次复核上调至 70"),
        (2, "35", "复核发现核心逻辑错误，下调至 35"),
    ):
        changed = client.post(url, headers=headers, json={
            "expected_result_revision": revision, "final_score_100": target, "reason": reason,
        })
        assert changed.status_code == 200, changed.text

    result = _student_result(client, ids["submission_id"])
    assert result["grading_source"] == "manual"
    assert result["grading_source_label"] == "教师已调整评分"
    assert result["teacher_review_action"] == "adjusted"
    assert result["original_ai_score"] == pytest.approx(44.5533)
    assert result["score"] == pytest.approx(35.0)
    # 历史 AI 详情保留原始建议分，不把教师最后一次调整值冒充 AI 分。
    assert result["grading_breakdown"]["final_score_100"] == pytest.approx(44.5533)
    assert result["grading_breakdown"]["algorithm_score"] == pytest.approx(14.68)
    history = result["review_history"]
    assert [(row["action"], row["score_before"], row["score_after"]) for row in history] == [
        ("adjusted", pytest.approx(44.5533), pytest.approx(60.0)),
        ("adjusted", pytest.approx(60.0), pytest.approx(70.0)),
        ("adjusted", pytest.approx(70.0), pytest.approx(35.0)),
    ]
    assert all("reason" not in row for row in history)
    assert "复核发现核心逻辑错误" not in str(result)
    assert [row["result_revision"] for row in history] == [1, 2, 3]
    assert all(row["changed"] is True for row in history)

    row = _unified_row(client, headers, ids["course_id"], ids["submission_id"])
    assert row["grading_source"] == "manual"
    assert row["grading_source_label"] == "教师已调整评分"
    assert row["teacher_review_action"] == "adjusted"
    assert row["original_ai_score"] == pytest.approx(44.5533)
    assert row["score"] == pytest.approx(35.0)


def test_direct_manual_zero_and_ordinary_auto_keep_distinct_sources(client, db_session_factory):
    from tests.automated.conftest import make_submission

    manual_id = make_submission(
        db_session_factory, status="review_required", grading_status="completed",
        score=None, result_revision=0, result_details={"diagnostic": {"code": "MISSING_GRADING_BASELINE"}},
    )
    headers = _teacher_headers(client, db_session_factory)
    graded = client.patch(
        f"/api/v1/judge/submissions/{manual_id}/manual-score", headers=headers,
        json={"score": 0, "reason": "缺可信基线，教师核阅后人工定为 0 分", "expected_result_revision": 0},
    )
    assert graded.status_code == 200, graded.text
    manual = _student_result(client, manual_id)
    assert manual["score"] == 0
    assert manual["score_finalized"] is True
    assert manual["grading_source"] == "manual"
    assert manual["grading_source_label"] == "教师已人工评定"
    assert manual["teacher_review_action"] == "manual"
    assert manual["original_ai_score"] is None
    assert manual["review_history"][-1]["action"] == "manual"
    assert manual["review_history"][-1]["score_after"] == 0

    auto_id = make_submission(
        db_session_factory, status="graded", grading_status="completed",
        score=88.0, result_revision=1, result_details={"tests": "passed"},
    )
    auto = _student_result(client, auto_id)
    assert auto["grading_source"] == "auto"
    assert auto["grading_source_label"] == "自动判题完成"
    assert auto["teacher_review_action"] is None
    assert auto["original_ai_score"] is None
    assert auto["review_history"] == []

    ai_ids = _setup_grade(db_session_factory, needs_review=False, result_revision=0, final_score=72.0)
    with db_session_factory() as db:
        target = db.get(Submission, ai_ids["submission_id"])
        target.score = 72.0
        target.status = "graded"
        db.commit()
    ai = _student_result(client, ai_ids["submission_id"])
    assert ai["grading_source"] == "ai"
    assert ai["grading_source_label"] == "AI 评分完成"
    assert ai["teacher_review_action"] is None
    assert ai["original_ai_score"] is None
    assert ai["review_history"] == []


def test_override_expires_after_later_ai_regrade_revision(client, db_session_factory):
    ids = _setup_grade(db_session_factory, needs_review=False, result_revision=0, final_score=44.5533)
    headers = _teacher_headers(client, db_session_factory)
    changed = client.post(
        f"{API}/grades/{ids['grade_id']}/override", headers=headers,
        json={"expected_result_revision": 0, "final_score_100": "60", "reason": "首次教师调整"},
    )
    assert changed.status_code == 200, changed.text
    # 模拟后续 AI 再次评分成功：修订号前进，旧 GradeOverride 仍留在审计表。
    with db_session_factory() as db:
        grade = db.get(CodeGrade, ids["grade_id"])
        target = db.get(Submission, ids["submission_id"])
        grade.result_revision = 2
        grade.status = "completed"
        grade.needs_teacher_review = False
        grade.final_score_100 = 66.0
        target.score = 66.0
        target.status = "graded"
        db.commit()

    result = _student_result(client, ids["submission_id"])
    assert result["score"] == pytest.approx(66.0)
    assert result["grading_source"] == "ai"
    assert result["grading_source_label"] == "AI 评分完成"
    assert result["teacher_review_action"] is None
    assert result["original_ai_score"] is None
    assert result["review_history"] == []
    row = _unified_row(client, headers, ids["course_id"], ids["submission_id"])
    assert row["grading_source"] == "ai"
    assert row["grading_source_label"] == "AI 评分完成"
    assert row["teacher_review_action"] is None
    assert row["original_ai_score"] is None
