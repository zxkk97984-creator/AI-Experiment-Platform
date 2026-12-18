"""普通实验人工评分：修订冲突、幂等、审计历史与 0.5 步长验收。"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select

from app.models import (
    AcademicTerm,
    AuditEvent,
    ExperimentRecord,
    ExperimentReviewHistory,
    ExperimentSubmission,
    LabAssessment,
    LabRecord,
    LabSubmission,
    User,
)
from app.models.teaching import CourseOffering, OfferingExperiment
from conftest import auth_header
from test_experiment_reviews import _setup_submission

API = "/api/v1"


def _url(sub_id):
    return f"{API}/experiments/submissions/{sub_id}/review"


def _review(client, token, sub_id, **payload):
    return client.patch(_url(sub_id), headers=auth_header(token), json=payload)


def _detail(client, token, sub_id):
    return client.get(f"{API}/experiments/submissions/{sub_id}", headers=auth_header(token))


def _history(client, token, sub_id):
    response = client.get(
        f"{API}/experiments/submissions/{sub_id}/review-history",
        headers=auth_header(token),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _history_count(db_sf, sub_id):
    with db_sf() as db:
        return db.scalar(
            select(func.count()).select_from(ExperimentReviewHistory).where(
                ExperimentReviewHistory.submission_id == sub_id
            )
        )


def test_first_score_zero_is_explicit_and_returns_reviewer_and_history(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    response = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=0, feedback="0 分也要写清原因", expected_revision=1,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["score"] == 0.0
    assert body["feedback"] == "0 分也要写清原因"
    assert body["review_revision"] == 2
    assert body["reviewed_by_id"] is not None
    assert body["reviewed_by_name"] == "erv_t"
    assert body["reviewed_at"] is not None

    detail = _detail(client, ctx["t_tok"], ctx["sub_id"])
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["score"] == 0.0
    assert detail_body["review_revision"] == 2
    assert detail_body["reviewed_by_name"] == "erv_t"
    assert detail_body["reviewed_at"].endswith(("Z", "+00:00"))
    assert detail_body["reviewed_by_id"] == body["reviewed_by_id"]

    record = client.get(
        f"{API}/experiments/records/{ctx['rid']}", headers=auth_header(ctx["s_tok"])
    )
    assert record.json()["status"] == "graded"

    items = _history(client, ctx["t_tok"], ctx["sub_id"])
    assert len(items) == 1
    assert items[0]["action"] == "first_score"
    assert items[0]["revision"] == 2
    assert items[0]["score_before"] is None
    assert items[0]["score_after"] == 0.0
    assert items[0]["feedback_before"] is None
    assert items[0]["feedback_after"] == "0 分也要写清原因"
    assert items[0]["actor_name"] == "erv_t"
    assert items[0]["reason"] is None
    with db_session_factory() as db:
        audits = db.scalars(
            select(AuditEvent).where(
                AuditEvent.target_type == "experiment_submission",
                AuditEvent.target_id == str(ctx["sub_id"]),
            )
        ).all()
        assert [a.action for a in audits] == ["experiment.review.first_score"]


def test_new_or_changed_score_requires_half_point_decimal_step_and_range(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    for bad in (88.3, 100.5, -0.5, 0.25, 101):
        response = _review(client, ctx["t_tok"], ctx["sub_id"], score=bad, expected_revision=1)
        assert response.status_code == 422, (bad, response.text)
        assert response.json()["detail"]["code"] == "INVALID_SCORE"
    assert _history_count(db_session_factory, ctx["sub_id"]) == 0
    current = _detail(client, ctx["t_tok"], ctx["sub_id"]).json()
    assert current["score"] is None and current["review_revision"] == 1

    # 显式 null、空请求与缺失 expected_revision 都不等于 0 分/未提供。
    assert _review(
        client, ctx["t_tok"], ctx["sub_id"], score=None, expected_revision=1
    ).json()["detail"]["code"] == "INVALID_SCORE"
    assert _review(
        client, ctx["t_tok"], ctx["sub_id"], feedback=None, expected_revision=1
    ).json()["detail"]["code"] == "INVALID_FEEDBACK"
    empty = _review(client, ctx["t_tok"], ctx["sub_id"], expected_revision=1)
    assert empty.status_code == 422 and empty.json()["detail"]["code"] == "EMPTY_REVIEW"
    missing_revision = client.patch(
        _url(ctx["sub_id"]), headers=auth_header(ctx["t_tok"]), json={"score": 88.5}
    )
    assert missing_revision.status_code == 422

    first = _review(client, ctx["t_tok"], ctx["sub_id"], score=88.5, expected_revision=1)
    assert first.status_code == 200, first.text
    assert first.json()["score"] == 88.5 and first.json()["review_revision"] == 2
    changed = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=100, reason="复核实操", expected_revision=2,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["score"] == 100.0 and changed.json()["review_revision"] == 3
    rejected = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=88.3, reason="非法步长", expected_revision=3,
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "INVALID_SCORE"
    unchanged = _detail(client, ctx["t_tok"], ctx["sub_id"]).json()
    assert unchanged["score"] == 100.0 and unchanged["review_revision"] == 3
    assert _history_count(db_session_factory, ctx["sub_id"]) == 2


def test_regrade_requires_reason_and_separates_history(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    first = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=80, feedback="初评", expected_revision=1,
    )
    assert first.status_code == 200, first.text
    for payload in ({"score": 90}, {"score": 90, "reason": "   "}):
        rejected = _review(client, ctx["t_tok"], ctx["sub_id"], expected_revision=2, **payload)
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["detail"]["code"] == "REASON_REQUIRED"
    assert _history_count(db_session_factory, ctx["sub_id"]) == 1
    assert _detail(client, ctx["t_tok"], ctx["sub_id"]).json()["score"] == 80.0

    # 仅反馈也不需要改分原因，且不改变分数。
    feedback = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        feedback="补充说明", expected_revision=2,
    )
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["score"] == 80.0
    assert feedback.json()["feedback"] == "补充说明"
    assert feedback.json()["review_revision"] == 3

    regraded = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=92, reason="复核实操扣分调整", expected_revision=3,
    )
    assert regraded.status_code == 200, regraded.text
    body = regraded.json()
    assert body["score"] == 92.0 and body["review_revision"] == 4
    assert body["feedback"] == "补充说明"
    items = _history(client, ctx["t_tok"], ctx["sub_id"])
    assert [item["action"] for item in items] == ["score_changed", "feedback_only", "first_score"]
    latest = items[0]
    assert latest["score_before"] == 80.0 and latest["score_after"] == 92.0
    assert latest["feedback_before"] == "补充说明" and latest["feedback_after"] == "补充说明"
    assert latest["reason"] == "复核实操扣分调整"
    assert latest["revision"] == 4 and latest["actor_name"] == "erv_t"
    # 无实际变化的重复提交不增修订/历史。
    noop = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=92, feedback="补充说明", expected_revision=4,
    )
    assert noop.status_code == 200, noop.text
    assert noop.json()["review_revision"] == 4
    assert _history_count(db_session_factory, ctx["sub_id"]) == 3


def test_feedback_only_keeps_score_and_record_status_semantics(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    pending = client.get(
        f"{API}/experiments/submissions?review_status=pending",
        headers=auth_header(ctx["t_tok"]),
    ).json()
    assert [item["id"] for item in pending["items"]] == [ctx["sub_id"]]

    only_feedback = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        feedback="请补充分析", expected_revision=1,
    )
    assert only_feedback.status_code == 200, only_feedback.text
    body = only_feedback.json()
    assert body["score"] is None
    assert body["feedback"] == "请补充分析"
    assert body["review_revision"] == 2
    assert body["reviewed_by_id"] is not None and body["reviewed_by_name"] == "erv_t"
    record = client.get(
        f"{API}/experiments/records/{ctx['rid']}", headers=auth_header(ctx["s_tok"])
    )
    assert record.json()["status"] == "submitted"
    still_pending = client.get(
        f"{API}/experiments/submissions?review_status=pending",
        headers=auth_header(ctx["t_tok"]),
    ).json()
    assert [item["id"] for item in still_pending["items"]] == [ctx["sub_id"]]
    history = _history(client, ctx["t_tok"], ctx["sub_id"])
    assert history[0]["action"] == "feedback_only"
    assert history[0]["score_before"] is None and history[0]["score_after"] is None
    student_history = client.get(
        f"{API}/users/me/history/experiment/{ctx['sub_id']}",
        headers=auth_header(ctx["s_tok"]),
    ).json()
    assert student_history["status"] == "submitted"
    assert student_history["feedback"] == "请补充分析"

    graded = _review(client, ctx["t_tok"], ctx["sub_id"], score=0, expected_revision=2)
    assert graded.status_code == 200, graded.text
    assert graded.json()["review_revision"] == 3
    regraded_feedback = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        feedback="已复核", expected_revision=3,
    )
    assert regraded_feedback.status_code == 200, regraded_feedback.text
    assert regraded_feedback.json()["score"] == 0.0
    assert regraded_feedback.json()["feedback"] == "已复核"
    assert regraded_feedback.json()["review_revision"] == 4
    record = client.get(
        f"{API}/experiments/records/{ctx['rid']}", headers=auth_header(ctx["s_tok"])
    )
    assert record.json()["status"] == "graded"
    items = _history(client, ctx["t_tok"], ctx["sub_id"])
    assert [item["action"] for item in items] == ["feedback_only", "first_score", "feedback_only"]
    assert items[0]["score_before"] == 0.0 and items[0]["score_after"] == 0.0


def test_historical_non_step_score_is_readable_and_only_real_changes_are_validated(
    client, db_session_factory
):
    ctx = _setup_submission(client, db_session_factory)
    old_time = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
    with db_session_factory() as db:
        teacher = db.scalar(select(User).where(User.username == "erv_t"))
        submission = db.get(ExperimentSubmission, ctx["sub_id"])
        submission.score = 88.3
        submission.feedback = "历史评语"
        submission.reviewed_by_id = teacher.id
        submission.reviewed_at = old_time
        submission.review_revision = 2
        db.get(ExperimentRecord, ctx["rid"]).status = "graded"
        db.commit()
        teacher_id = teacher.id

    detail = _detail(client, ctx["t_tok"], ctx["sub_id"]).json()
    assert detail["score"] == 88.3 and detail["review_revision"] == 2
    assert detail["reviewed_by_name"] == "erv_t"

    # 仅改评语（即使回传原分值）不重算、不按 0.5 步长拒绝。
    changed = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=88.3, feedback="更新后的评语", expected_revision=2,
    )
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["score"] == 88.3 and body["feedback"] == "更新后的评语"
    assert body["review_revision"] == 3
    history = _history(client, ctx["t_tok"], ctx["sub_id"])
    assert history[0]["action"] == "feedback_only"
    assert history[0]["score_before"] == 88.3 and history[0]["score_after"] == 88.3
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, ctx["rid"])
        assert record.status == "graded"

    # 改分必须合法：88.7 非半步拒绝；88.5 缺原因拒绝；带原因成功且记录前后分。
    bad = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=88.7, reason="非法步长", expected_revision=3,
    )
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "INVALID_SCORE"
    no_reason = _review(client, ctx["t_tok"], ctx["sub_id"], score=88.5, expected_revision=3)
    assert no_reason.status_code == 422 and no_reason.json()["detail"]["code"] == "REASON_REQUIRED"
    assert _history_count(db_session_factory, ctx["sub_id"]) == 1
    good = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=88.5, reason="复核历史精度", expected_revision=3,
    )
    assert good.status_code == 200, good.text
    assert good.json()["score"] == 88.5 and good.json()["review_revision"] == 4
    items = _history(client, ctx["t_tok"], ctx["sub_id"])
    assert items[0]["action"] == "score_changed"
    assert items[0]["score_before"] == 88.3 and items[0]["score_after"] == 88.5
    assert items[0]["reason"] == "复核历史精度"
    # 仅评分字段变化后会记录新的评分人；同一历史基线时间仍原样可读。
    assert items[0]["reviewed_by_id"] == teacher_id


def test_stale_revision_returns_review_conflict_with_current_view_without_writing(
    client, db_session_factory
):
    ctx = _setup_submission(client, db_session_factory)
    first = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=85, feedback="第一页", expected_revision=1,
    )
    assert first.status_code == 200, first.text
    reviewer_id = first.json()["reviewed_by_id"]

    stale = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=70, feedback="旧标签页", expected_revision=1,
    )
    assert stale.status_code == 409, stale.text
    detail = stale.json()["detail"]
    assert detail["code"] == "REVIEW_CONFLICT"
    fields = detail["fields"]
    assert fields["expected_revision"] == 1
    assert fields["current_revision"] == 2
    current = fields["current"]
    assert current["score"] == 85.0
    assert current["feedback"] == "第一页"
    assert current["review_revision"] == 2
    assert current["reviewed_by_id"] == reviewer_id
    assert current["reviewed_by_name"] == "erv_t"
    assert current["reviewed_at"]
    assert _history_count(db_session_factory, ctx["sub_id"]) == 1
    persisted = _detail(client, ctx["t_tok"], ctx["sub_id"]).json()
    assert persisted["score"] == 85.0 and persisted["feedback"] == "第一页"
    assert persisted["review_revision"] == 2

    # 仅改评语也必须携带最新修订；冲突时返回当前最新评语，不覆盖。
    feedback = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        feedback="第二页补充", expected_revision=2,
    )
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["score"] == 85.0
    stale_again = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        feedback="旧页面重新提交", expected_revision=1,
    )
    assert stale_again.status_code == 409
    assert stale_again.json()["detail"]["fields"]["current_revision"] == 3
    assert stale_again.json()["detail"]["fields"]["current"]["feedback"] == "第二页补充"
    assert _history_count(db_session_factory, ctx["sub_id"]) == 2


def test_operation_id_replays_original_receipt_without_duplicate_history(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    operation = str(uuid.uuid4())
    first = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=90, feedback="首次", expected_revision=1, operation_id=operation,
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["review_revision"] == 2

    # 模拟响应丢失后的慢网重试：expected_revision 仍为旧值也必须返回原回执。
    replay = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=90, feedback="首次", expected_revision=1, operation_id=operation,
    )
    assert replay.status_code == 200, replay.text
    replay_body = replay.json()
    assert replay_body["score"] == 90.0
    assert replay_body["feedback"] == "首次"
    assert replay_body["review_revision"] == 2
    assert replay_body["reviewed_at"] == first_body["reviewed_at"]
    assert replay_body["reviewed_by_id"] == first_body["reviewed_by_id"]
    assert _history_count(db_session_factory, ctx["sub_id"]) == 1
    with db_session_factory() as db:
        assert db.scalar(
            select(func.count()).select_from(AuditEvent).where(
                AuditEvent.target_type == "experiment_submission",
                AuditEvent.target_id == str(ctx["sub_id"]),
            )
        ) == 1

    later = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=95, reason="复核调整", expected_revision=2,
        operation_id=str(uuid.uuid4()),
    )
    assert later.status_code == 200, later.text
    assert later.json()["review_revision"] == 3 and later.json()["score"] == 95.0
    assert _history_count(db_session_factory, ctx["sub_id"]) == 2

    # 后来又有变更时，旧操作 ID 仍返回首次操作的原结果（不是当前值）。
    old_replay = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=90, feedback="首次", expected_revision=1, operation_id=operation,
    )
    assert old_replay.status_code == 200, old_replay.text
    old_body = old_replay.json()
    assert old_body["score"] == 90.0
    assert old_body["feedback"] == "首次"
    assert old_body["review_revision"] == 2
    assert old_body["reviewed_at"] == first_body["reviewed_at"]
    assert _history_count(db_session_factory, ctx["sub_id"]) == 2
    current = _detail(client, ctx["t_tok"], ctx["sub_id"]).json()
    assert current["score"] == 95.0 and current["review_revision"] == 3


def test_reused_operation_id_always_returns_original_receipt(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    operation = "review-op-reused"
    first = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=60, expected_revision=1, operation_id=operation,
    )
    assert first.status_code == 200, first.text
    # 同 ID 不同载荷不会成为新写入，仍返回原结果，避免重复扣改。
    reused = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=99, reason="不应生效", expected_revision=1, operation_id=operation,
    )
    assert reused.status_code == 200, reused.text
    assert reused.json()["score"] == 60.0
    assert reused.json()["review_revision"] == 2
    assert _history_count(db_session_factory, ctx["sub_id"]) == 1
    assert _detail(client, ctx["t_tok"], ctx["sub_id"]).json()["score"] == 60.0


def test_lab_submission_stays_on_dedicated_review_path(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, ctx["rid"])
        teacher = db.scalar(select(User).where(User.username == "erv_t"))
        assessment = LabAssessment(
            entry_key=f"lesson:{record.lesson_id}", owner_id=teacher.id,
            version=1, status="published", config={},
        )
        db.add(assessment)
        db.flush()
        db.add(LabRecord(record_id=record.id, assessment_id=assessment.id))
        db.add(LabSubmission(
            submission_id=ctx["sub_id"], assessment_id=assessment.id,
            submission_hash="a" * 64,
        ))
        db.commit()
    response = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=91, feedback="绕过复核", reason="尝试", expected_revision=1,
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "LAB_REVIEW_REQUIRED"
    assert _history_count(db_session_factory, ctx["sub_id"]) == 0
    current = _detail(client, ctx["t_tok"], ctx["sub_id"]).json()
    assert current["score"] is None and current["review_revision"] == 1
    assert current["lab_enabled"] is True


def test_closed_term_rejects_review_before_revision_check(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, ctx["rid"])
        offering = db.get(CourseOffering, record.offering_id)
        term = db.get(AcademicTerm, offering.academic_term_id)
        term.status = "closed"
        db.commit()
    response = _review(
        client, ctx["t_tok"], ctx["sub_id"], score=90, expected_revision=1,
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "OFFERING_READ_ONLY"
    assert _history_count(db_session_factory, ctx["sub_id"]) == 0
    assert _detail(client, ctx["t_tok"], ctx["sub_id"]).json()["review_revision"] == 1


def test_review_syncs_gradebook_draft_and_keeps_published_snapshot(client, db_session_factory):
    """评分/改分实时进入成绩簿草稿；已发布官方快照保持冻结。"""
    ctx = _setup_submission(client, db_session_factory)
    headers = auth_header(ctx["t_tok"])
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, ctx["rid"])
        offering_id = record.offering_id
        release = db.scalar(select(OfferingExperiment).where(
            OfferingExperiment.offering_id == offering_id,
            OfferingExperiment.entry_kind == "lesson",
            OfferingExperiment.entry_id == record.lesson_id,
        ))
        assert release is not None
        release_id = release.id
    config = {
        "expected_revision": 0,
        "categories": [{
            "key": "regular", "title": "实验成绩", "weight": "100", "weight_mode": "custom",
            "columns": [{
                "key": "main", "title": "实验", "weight": "100",
                "source_kind": "experiment", "source_id": release_id, "selection": "highest",
            }],
        }],
    }
    saved = client.put(
        f"{API}/gradebooks/offerings/{offering_id}/config", headers=headers, json=config,
    )
    assert saved.status_code == 200, saved.text
    before = client.get(
        f"{API}/gradebooks/offerings/{offering_id}", headers=headers,
        params={"include_draft": True},
    ).json()["draft"]
    assert before["rows"][0]["cells"]["main"]["state"] == "pending"

    first = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=80.5, feedback="初评", expected_revision=1,
    )
    assert first.status_code == 200, first.text
    draft_after_first = client.get(
        f"{API}/gradebooks/offerings/{offering_id}", headers=headers,
        params={"include_draft": True},
    ).json()["draft"]
    cell = draft_after_first["rows"][0]["cells"]["main"]
    assert cell["state"] == "scored" and cell["score"] == "80.50"
    assert cell["source"]["submission_id"] == ctx["sub_id"]
    assert draft_after_first["preview_hash"] != before["preview_hash"]

    published = client.post(
        f"{API}/gradebooks/offerings/{offering_id}/publish", headers=headers,
        json={
            "expected_revision": saved.json()["revision"],
            "expected_preview_hash": draft_after_first["preview_hash"],
            "reason": "期末确认",
        },
    )
    assert published.status_code == 201, published.text
    snapshot_id = published.json()["id"]
    assert published.json()["payload"]["rows"][0]["final_score"] == "80.50"

    regraded = _review(
        client, ctx["t_tok"], ctx["sub_id"],
        score=90, reason="复核改分", expected_revision=2,
    )
    assert regraded.status_code == 200, regraded.text
    draft_after_regrade = client.get(
        f"{API}/gradebooks/offerings/{offering_id}", headers=headers,
        params={"include_draft": True},
    ).json()["draft"]
    assert draft_after_regrade["rows"][0]["final_score"] == "90.00"
    assert draft_after_regrade["preview_hash"] != draft_after_first["preview_hash"]
    snapshot = client.get(f"{API}/gradebooks/snapshots/{snapshot_id}", headers=headers)
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["payload"]["rows"][0]["final_score"] == "80.50"
