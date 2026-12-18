"""专题 04：无可统计成绩时不得显示 0%；真实 0 分、非百分制与历史满分边界。"""

from conftest import create_course_db  # noqa: F401  (fixtures share conftest)
from app.models import ExamQuestion, ExamSubmission
from test_exam_roster_unified import _headers, _make_base

API = "/api/v1"


def _stats_for(client, headers, exam_id):
    response = client.get(f"{API}/teacher/grade-statistics", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return body, next(row for row in body["exams"] if row["id"] == exam_id)


def _assert_uncomputable(summary, *, reason, graded_count, scored_count=0,
                         classified_count=0, unclassified_count=0):
    assert summary["graded_count"] == graded_count
    assert summary["scored_count"] == scored_count
    assert summary["classified_count"] == summary["valid_count"] == classified_count
    assert summary["unclassified_count"] == summary["missing_baseline_count"] == unclassified_count
    assert summary["calculable"] is False
    assert summary["reason"] == reason
    assert summary["reasons"] == [reason]
    assert summary["pass_rate"] is None
    assert summary["excellent_rate"] is None
    assert summary["average_percentage"] is None
    assert summary["pass_count"] == 0
    assert summary["excellent_count"] == 0


def test_no_graded_attempts_is_uncomputable_not_zero_percent(client, db_session_factory):
    ctx = _make_base(db_session_factory, "nostats", student_count=2)
    headers = _headers(client, ctx["teacher_username"])
    body = client.get(f"{API}/exams/{ctx['exam_id']}/grades", headers=headers).json()
    summary = body["summary"]
    _assert_uncomputable(summary, reason="no_graded_attempts", graded_count=0)
    assert summary["average_score"] is None
    assert summary["highest_score"] is None
    assert summary["average_score_calculable"] is False
    assert summary["warnings"] == []
    # 没有已评分答卷时分布各桶都是 0，且不伪造「满分未知」样本。
    assert [bucket["count"] for bucket in body["distribution"]] == [0, 0, 0, 0, 0]

    statistics, exam_stats = _stats_for(client, headers, ctx["exam_id"])
    for item in (statistics, exam_stats):
        _assert_uncomputable(item, reason="no_graded_attempts", graded_count=0)
        assert item["average_score"] is None
        assert item["highest_score"] is None
        assert item["average_score_calculable"] is False
    assert statistics["reason"] == "no_graded_attempts"
    assert statistics["reasons"] == ["no_graded_attempts"]


def test_all_missing_baselines_keeps_raw_scores_but_rates_are_null(client, db_session_factory):
    ctx = _make_base(db_session_factory, "nobase", student_count=2)
    eid = ctx["exam_id"]
    with db_session_factory() as db:
        # 当前题目有 100 分，但历史答卷没有冻结满分；绝不按当前题分回填。
        db.add(ExamQuestion(
            exam_id=eid, question_type="single_choice", prompt="当前 100 分题",
            correct_answer={"correct": ["A"]}, points=100,
        ))
        db.add_all([
            ExamSubmission(
                exam_id=eid, student_id=ctx["student_ids"][0], status="graded",
                score=70.0, grading_version_map=None,
            ),
            ExamSubmission(
                exam_id=eid, student_id=ctx["student_ids"][1], status="graded",
                score=50.0, grading_version_map={"1": {}},
            ),
        ])
        db.commit()
    headers = _headers(client, ctx["teacher_username"])
    body = client.get(f"{API}/exams/{eid}/grades", headers=headers).json()
    summary = body["summary"]
    _assert_uncomputable(
        summary, reason="missing_score_baseline", graded_count=2,
        scored_count=2, classified_count=0, unclassified_count=2,
    )
    assert summary["average_score"] == 60.0
    assert summary["highest_score"] == 70.0
    assert summary["average_score_calculable"] is True
    assert summary["warnings"] == []
    assert [bucket["count"] for bucket in body["distribution"]] == [0, 0, 0, 0, 0, 2]
    assert body["distribution"][-1]["label"] == "满分未知"
    # 原始分逐条保留，不被清零或按当前题分换算。
    assert sorted(row["score"] for row in body["items"]) == [50.0, 70.0]
    assert all(row["status"] == "graded" for row in body["items"])

    statistics, exam_stats = _stats_for(client, headers, eid)
    for item in (statistics, exam_stats):
        _assert_uncomputable(
            item, reason="missing_score_baseline", graded_count=2,
            scored_count=2, classified_count=0, unclassified_count=2,
        )
        assert item["average_score"] == 60.0
        assert item["highest_score"] == 70.0
        assert item["average_score_calculable"] is True
    assert statistics["average_score"] == 60.0
    assert statistics["average_percentage"] is None
    assert statistics["pass_rate"] is None


def test_real_zero_score_is_valid_and_partial_missing_baseline_warns(client, db_session_factory):
    ctx = _make_base(db_session_factory, "realzero", student_count=2)
    eid = ctx["exam_id"]
    with db_session_factory() as db:
        db.add_all([
            ExamSubmission(
                exam_id=eid, student_id=ctx["student_ids"][0], status="graded", score=0.0,
                grading_version_map={"1": {"version_id": None, "points": 100.0}},
            ),
            ExamSubmission(
                exam_id=eid, student_id=ctx["student_ids"][1], status="graded", score=80.0,
                grading_version_map=None,
            ),
        ])
        db.commit()
    headers = _headers(client, ctx["teacher_username"])
    body = client.get(f"{API}/exams/{eid}/grades", headers=headers).json()
    summary = body["summary"]
    assert summary["graded_count"] == 2 and summary["scored_count"] == 2
    assert summary["classified_count"] == summary["valid_count"] == 1
    assert summary["unclassified_count"] == summary["missing_baseline_count"] == 1
    assert summary["calculable"] is True
    assert summary["reason"] is None and summary["reasons"] == []
    assert summary["warnings"] == ["partial_missing_score_baseline"]
    assert summary["pass_count"] == 0 and summary["excellent_count"] == 0
    assert summary["pass_rate"] == 0.0 and summary["excellent_rate"] == 0.0
    assert summary["average_percentage"] == 0.0
    assert summary["average_score"] == 40.0 and summary["highest_score"] == 80.0
    assert [bucket["count"] for bucket in body["distribution"]] == [0, 0, 0, 0, 1, 1]

    statistics, exam_stats = _stats_for(client, headers, eid)
    for item in (statistics, exam_stats):
        assert item["calculable"] is True
        assert item["classified_count"] == item["valid_count"] == 1
        assert item["missing_baseline_count"] == 1
        assert item["pass_rate"] == 0.0
        assert item["excellent_rate"] == 0.0
        assert item["average_percentage"] == 0.0
        assert item["average_score"] == 40.0
        assert item["warnings"] == ["partial_missing_score_baseline"]


def test_non_percentage_papers_convert_by_frozen_max_not_current_points(client, db_session_factory):
    ctx = _make_base(db_session_factory, "tenpoint", student_count=3)
    eid = ctx["exam_id"]
    with db_session_factory() as db:
        # 当前试卷 100 分只是当前配置；三份历史答卷各自冻结满分为 10 分。
        db.add(ExamQuestion(
            exam_id=eid, question_type="single_choice", prompt="当前题",
            correct_answer={"correct": ["A"]}, points=100,
        ))
        db.add_all([
            ExamSubmission(
                exam_id=eid, student_id=student_id, status="graded", score=score,
                grading_version_map={"1": {"version_id": None, "points": 10.0}},
            )
            for student_id, score in zip(ctx["student_ids"], (6.0, 9.0, 3.0))
        ])
        db.commit()
    headers = _headers(client, ctx["teacher_username"])
    summary = client.get(f"{API}/exams/{eid}/grades", headers=headers).json()["summary"]
    assert summary["graded_count"] == summary["scored_count"] == 3
    assert summary["classified_count"] == summary["valid_count"] == 3
    assert summary["unclassified_count"] == summary["missing_baseline_count"] == 0
    assert summary["calculable"] is True
    assert summary["pass_count"] == 2 and summary["excellent_count"] == 1
    assert summary["pass_rate"] == 66.7 and summary["excellent_rate"] == 33.3
    assert summary["average_percentage"] == 60.0
    assert summary["average_score"] == 6.0  # 原始分保留在原始量纲。
    assert summary["highest_score"] == 9.0

    statistics, exam_stats = _stats_for(client, headers, eid)
    for item in (statistics, exam_stats):
        assert item["classified_count"] == 3 and item["calculable"] is True
        assert item["pass_count"] == 2 and item["excellent_count"] == 1
        assert item["pass_rate"] == 66.7 and item["excellent_rate"] == 33.3
        assert item["average_percentage"] == 60.0
        assert item["average_score"] == 6.0
        assert item["reason"] is None and item["warnings"] == []
