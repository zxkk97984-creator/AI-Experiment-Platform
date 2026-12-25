"""Percentage statistics use only each attempt's complete frozen point snapshot."""

import pytest
from sqlalchemy import event, select

from conftest import auth_header, create_course_db, create_user, grant_teaching_fixture, login
from app.models import Course, Exam, ExamQuestion, ExamSubmission


def _snapshot(points):
    return {str(index): {"points": point} for index, point in enumerate(points, 1)}


def _seed(client, factory, *, attempts=None):
    teacher = create_user(factory, "pct_teacher", "teacher")
    cid = create_course_db(factory, teacher_username=teacher.username, title="Percentages", status="published")
    # 40/100/200 point papers have the same 60%, 80%, 90%, 100% boundaries.
    attempts = attempts or [(24, _snapshot([10, 30])), (80, _snapshot([100])), (180, _snapshot([50, 150])),
                (200, _snapshot([200])), (23.9, _snapshot([40])), (89.9, _snapshot([100])),
                (50, None), (50, {}), (50, []), (50, {"1": {"points": 100}, "2": {}}),
                (50, _snapshot([0])), (50, _snapshot([-1])), (50, _snapshot(["100"])),
                (50, _snapshot([True])), (50, {"1": 100}), (50, _snapshot([None]))]
    students = [create_user(factory, f"pct_{i:02}", "student") for i in range(len(attempts))]
    with factory() as db:
        offering = grant_teaching_fixture(db, db.get(Course, cid), [s.id for s in students])
        exam = Exam(course_id=cid, offering_id=offering.id, title="Frozen paper", status="published")
        db.add(exam)
        db.flush()
        # Must never be used as a substitute for missing/invalid snapshots.
        db.add(ExamQuestion(exam_id=exam.id, question_type="single_choice", prompt="Current paper", correct_answer={}, points=100))
        db.add_all([ExamSubmission(exam_id=exam.id, student_id=student.id, status="graded", score=score,
                                   grading_version_map=snapshot)
                    for student, (score, snapshot) in zip(students, attempts)])
        db.commit()
        eid = exam.id
    token, _ = login(client, teacher.username)
    return eid, auth_header(token)


def test_percentage_summary_filters_and_pagination_share_frozen_totals(client, db_session_factory):
    eid, headers = _seed(client, db_session_factory)
    statements = []
    engine = db_session_factory.kw["bind"]
    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement.lower())
    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = client.get(f"/api/v1/exams/{eid}/grades", headers=headers, params={"page_size": 1})
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    body = response.json()
    summary = body["summary"]
    assert summary["graded_count"] == 16
    assert summary["classified_count"] == 6
    assert summary["unclassified_count"] == 10
    assert summary["pass_count"] == 5
    assert summary["pass_rate"] == 83.3
    assert summary["excellent_rate"] == 33.3
    assert summary["average_percentage"] == 79.9
    assert summary["average_score"] == 68.6  # Original score unit remains intact.
    assert [bucket["count"] for bucket in body["distribution"]] == [2, 2, 0, 1, 1, 10]
    assert body["distribution"][-1]["label"] == "满分未知"
    assert body["total"] == 16 and len(body["items"]) == 1
    assert all(" limit " in sql for sql in statements if sql.lstrip().startswith("select users.") and "exam_submissions" in sql)
    expected = {"excellent": [180, 200], "good": [80, 89.9], "pass": [24], "fail": [23.9]}
    for score_filter, scores in expected.items():
        pages = [client.get(f"/api/v1/exams/{eid}/grades", headers=headers,
                            params={"score": score_filter, "page_size": 1, "page": page}).json()
                 for page in range(1, len(scores) + 1)]
        assert all(page["total"] == len(scores) for page in pages)
        assert sorted(page["items"][0]["score"] for page in pages) == scores


def test_exact_boundaries_survive_frozen_point_summation(client, db_session_factory):
    # Ten five-point questions plus a fifty-point project. Scaling each term
    # by 1/11 and multiplying back can produce 100.00000000000001.
    snapshot = _snapshot([5] * 10 + [50])
    scores = [59.99, 60, 69.99, 70, 79.99, 80, 89.99, 90]
    eid, headers = _seed(client, db_session_factory, attempts=[(score, snapshot) for score in scores])
    path = f"/api/v1/exams/{eid}/grades"
    result = client.get(path, headers=headers).json()
    dashboard = client.get("/api/v1/teacher/grade-statistics", headers=headers).json()
    for summary in (result["summary"], dashboard, dashboard["exams"][0]):
        assert summary["pass_count"] == 7
        assert summary["pass_rate"] == 87.5
    assert result["summary"]["excellent_rate"] == 12.5
    assert [bucket["count"] for bucket in result["distribution"]][:5] == [1, 2, 2, 2, 1]
    expected = {"excellent": [90], "good": [80, 89.99], "pass": [60, 69.99, 70, 79.99], "fail": [59.99]}
    for key, values in expected.items():
        rows = client.get(path, headers=headers, params={"score": key}).json()
        assert rows["total"] == len(values)
        assert sorted(item["score"] for item in rows["items"]) == pytest.approx(values)


def test_equal_weight_papers_keep_exact_pass_and_just_below_separate(client, db_session_factory):
    # Non-binary scaling can turn 10 * 7 into 70.00000000000001 in MySQL.
    papers = [(10, 7, 42), (20, 1, 12), (25, 1, 15), (50, 0.1, 3)]
    attempts = [
        (score, _snapshot([points] * count))
        for count, points, passing in papers
        for score in (passing, passing - 0.01)
    ]
    eid, headers = _seed(client, db_session_factory, attempts=attempts)
    path = f"/api/v1/exams/{eid}/grades"
    report = client.get(path, headers=headers).json()
    dashboard = client.get("/api/v1/teacher/grade-statistics", headers=headers).json()
    for summary in (report["summary"], dashboard, dashboard["exams"][0]):
        assert summary["classified_count"] == 8
        assert summary["pass_count"] == 4
        assert summary["pass_rate"] == 50
    for band, expected in (("pass", [3, 12, 15, 42]), ("fail", [2.99, 11.99, 14.99, 41.99])):
        page = client.get(path, headers=headers, params={"score": band}).json()
        assert page["total"] == 4
        assert sorted(row["score"] for row in page["items"]) == pytest.approx(expected)


def test_cross_exam_statistics_weight_attempt_percentages_not_raw_points(client, db_session_factory):
    _eid, headers = _seed(client, db_session_factory)
    response = client.get("/api/v1/teacher/grade-statistics", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    for summary in (data, data["exams"][0]):
        assert summary["classified_count"] == 6
        assert summary["unclassified_count"] == 10
        assert summary["pass_count"] == 5
        assert summary["pass_rate"] == 83.3
        assert summary["average_percentage"] == 79.9
        assert summary["average_score"] == 68.6


@pytest.mark.parametrize("bad_points", [float("inf"), float("nan"), 1e308])
def test_nonfinite_snapshot_or_total_is_unclassified(client, db_session_factory, bad_points):
    eid, headers = _seed(client, db_session_factory)
    with db_session_factory() as db:
        if db.get_bind().dialect.name == "mysql" and bad_points != 1e308:
            # MySQL rejects non-JSON Infinity/NaN at storage; exercise the same
            # untrusted snapshot using the JSON string those tokens represent.
            bad_points = str(bad_points)
        submission = db.scalar(select(ExamSubmission).where(ExamSubmission.exam_id == eid).order_by(ExamSubmission.id))
        submission.grading_version_map = _snapshot([bad_points, bad_points])
        db.commit()
    body = client.get(f"/api/v1/exams/{eid}/grades", headers=headers).json()
    assert body["summary"]["classified_count"] == 5
    assert body["summary"]["unclassified_count"] == 11


def test_grade_list_items_expose_consistent_percentage_and_frozen_max_score(client, db_session_factory):
    """T01：成绩列表每行返回与详情/汇总一致的 percentage、max_score 与快照完整标记。"""
    teacher = create_user(db_session_factory, "t01_teacher", "teacher")
    cid = create_course_db(db_session_factory, teacher_username=teacher.username, title="T01 课程", status="published")
    students = [create_user(db_session_factory, f"t01_s{i}", "student") for i in range(6)]
    with db_session_factory() as db:
        offering = grant_teaching_fixture(db, db.get(Course, cid), [s.id for s in students])
        exam = Exam(course_id=cid, offering_id=offering.id, title="T01 测验", status="published")
        db.add(exam)
        db.flush()
        db.add(ExamQuestion(exam_id=exam.id, question_type="single_choice", prompt="题1", correct_answer={}, points=100))
        db.add_all([
            # 100 满分得分 50 -> 50.0%
            ExamSubmission(exam_id=exam.id, student_id=students[0].id, status="graded", score=50.0, grading_version_map=_snapshot([25, 25, 25, 25])),
            # 非 100 满分（80）得分 50 -> 62.5%
            ExamSubmission(exam_id=exam.id, student_id=students[1].id, status="graded", score=50.0, grading_version_map=_snapshot([30, 50])),
            # 真实 0 分 -> 0.0%
            ExamSubmission(exam_id=exam.id, student_id=students[2].id, status="graded", score=0.0, grading_version_map=_snapshot([100])),
            # 待复核（非 graded） -> percentage 为 None，且不进入分数段筛选
            ExamSubmission(exam_id=exam.id, student_id=students[3].id, status="review_required", score=50.0, grading_version_map=_snapshot([100])),
            # 缺冻结满分基线 -> max_score/percentage 为 None，保留原始分
            ExamSubmission(exam_id=exam.id, student_id=students[4].id, status="graded", score=50.0, grading_version_map=None),
            # 已交未评分（score 为 None） -> percentage 为 None
            ExamSubmission(exam_id=exam.id, student_id=students[5].id, status="submitted", score=None, grading_version_map=_snapshot([100])),
        ])
        db.commit()
        eid = exam.id
    token, _ = login(client, teacher.username)
    headers = auth_header(token)
    body = client.get(f"/api/v1/exams/{eid}/grades", headers=headers, params={"page_size": 20}).json()
    by_student = {row["student_id"]: row for row in body["items"]}
    assert by_student[students[0].id]["percentage"] == 50.0
    assert by_student[students[0].id]["max_score"] == 100.0
    assert by_student[students[0].id]["frozen_total_score"] == 100.0
    assert by_student[students[0].id]["points_snapshot_complete"] is True

    assert by_student[students[1].id]["percentage"] == 62.5
    assert by_student[students[1].id]["max_score"] == 80.0

    assert by_student[students[2].id]["percentage"] == 0.0
    assert by_student[students[2].id]["max_score"] == 100.0

    assert by_student[students[3].id]["percentage"] is None
    assert by_student[students[3].id]["score"] == 50.0

    assert by_student[students[4].id]["percentage"] is None
    assert by_student[students[4].id]["max_score"] is None
    assert by_student[students[4].id]["points_snapshot_complete"] is False
    assert by_student[students[4].id]["score"] == 50.0

    assert by_student[students[5].id]["percentage"] is None
    assert by_student[students[5].id]["score"] is None

    # 分数段 fail(0-59) 仅包含已评分的 students[0](50%) 与 students[2](0%)，不包含待复核的 students[3]
    fail_rows = client.get(f"/api/v1/exams/{eid}/grades", headers=headers, params={"score": "fail"}).json()["items"]
    assert {row["student_id"] for row in fail_rows} == {students[0].id, students[2].id}
