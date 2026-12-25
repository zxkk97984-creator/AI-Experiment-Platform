"""Expected counts on grade summaries include both current and historical students."""
import pytest
from sqlalchemy import event

from app.models import Exam, ExamAudienceClass, ExamAudienceStudent, ExamSubmission
from conftest import auth_header, create_user, login
from test_school_offerings import school  # noqa: F401
from test_task_audience import _seed


def test_roster_after_transfer_keeps_historical_attempt_once(
    client, db_session_factory, school,  # noqa: F811
):
    source, destination = school["offerings"]
    departing = school["users"]["a"].id
    current = create_user(db_session_factory, "remaining", "student")
    incoming = create_user(db_session_factory, "replacement", "student")
    admin = school["headers"]["admin"]
    teacher = school["headers"]["owner"]
    url = f"/api/v1/offerings/{source}/students"
    added = client.post(url, headers=admin, json={"student_ids": [current.id], "reason": "学期选课"})
    assert added.status_code == 200, added.text
    with db_session_factory.begin() as db:
        exam = Exam(course_id=school["course"], offering_id=source, title="期中考", status="published")
        db.add(exam)
        db.flush()
        for student_id in (departing, current.id):
            db.add(ExamSubmission(exam_id=exam.id, student_id=student_id, status="graded",
                                  score=80, grading_version_map={"1": {"points": 100}}))
    move = client.post(f"{url}/{departing}/transfer", headers=admin, json={
        "destination_offering_id": destination, "reason": "调整教学班",
    })
    assert move.status_code == 200, move.text
    added = client.post(url, headers=admin, json={"student_ids": [incoming.id], "reason": "补选课程"})
    assert added.status_code == 200, added.text

    detail = client.get(f"/api/v1/exams/{exam.id}/grades", headers=teacher).json()
    overview = client.get("/api/v1/teacher/grade-statistics", headers=teacher).json()["exams"][0]
    listing = client.get("/api/v1/exams", headers=teacher).json()["items"][0]
    # 应考名单只取当前有效范围（remaining + incoming = 2）；已转出的历史答卷
    # 单独归入名单外历史记录，但仍是成绩统计里的真实已评分答卷。
    assert detail["summary"]["expected_count"] == detail["summary"]["eligible_count"] == 2
    assert detail["summary"]["out_of_roster_count"] == 1
    assert detail["summary"]["total_people_count"] == detail["total"] == 3
    assert detail["summary"]["status_counts"]["graded"] == 2
    assert overview["graded_count"] == listing["graded_count"] == 2
    assert overview["expected_count"] == listing["expected_count"] == 2
    assert overview["out_of_roster_count"] == listing["out_of_roster_count"] == 1
    assert listing["participant_count"] == listing["submitted_total"] == 2
    assert overview["submitted_total"] == listing["submitted_total"] == 2


def test_expected_queries_do_not_scale_with_custom_exams(client, db_session_factory):
    ctx = _seed(db_session_factory)
    token, _ = login(client, ctx["teacher"].username)
    headers = auth_header(token)
    engine = db_session_factory.kw["bind"]

    def add_exams(n):
        with db_session_factory.begin() as db:
            for index in range(n):
                exam = Exam(course_id=ctx["course"].id, offering_id=ctx["exam"].offering_id,
                            title=f"班级测验 {index}", status="published",
                            audience_mode="selected_classes")
                db.add(exam)
                db.flush()
                db.add(ExamAudienceClass(exam_id=exam.id, teaching_class_id=ctx["cls"].id))
                db.add(ExamAudienceStudent(exam_id=exam.id, student_id=ctx["excluded"].id, kind="exclude"))
                db.add(ExamAudienceStudent(exam_id=exam.id, student_id=ctx["extra"].id, kind="include"))

    def counts():
        result = []
        for url, key in (("teacher/grade-statistics", "exams"), ("exams", "items")):
            statements = []

            def capture(conn, cursor, sql, params, context, executemany):
                if sql.lstrip().lower().startswith("select"):
                    statements.append(sql)

            event.listen(engine, "before_cursor_execute", capture)
            try:
                response = client.get(f"/api/v1/{url}", headers=headers, params={"page_size": 100})
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            assert response.status_code == 200, response.text
            rows = [r for r in response.json()[key] if r["title"].startswith("班级测验")]
            assert rows and all(r["expected_count"] == 2 for r in rows)
            result.append((len(rows), len(statements)))
        return result

    add_exams(2)
    small = counts()
    add_exams(10)
    large = counts()
    assert [n for n, _ in small] == [2, 2]
    assert [n for n, _ in large] == [12, 12]
    assert [q for _, q in large] == [q for _, q in small]


def test_exam_summary_keeps_separate_whitelist_and_empty_rosters(client, db_session_factory):
    ctx = _seed(db_session_factory)
    with db_session_factory.begin() as db:
        def add(title):
            exam = Exam(course_id=ctx["course"].id, offering_id=ctx["exam"].offering_id,
                        title=title, status="draft", audience_mode="whitelist_only")
            db.add(exam)
            db.flush()
            return exam.id

        selected = add("补考名单")
        empty = add("待设置名单")
        db.add(ExamAudienceStudent(exam_id=selected, student_id=ctx["extra"].id, kind="include"))
    token, _ = login(client, ctx["teacher"].username)
    headers = auth_header(token)
    for url, key in (("teacher/grade-statistics", "exams"), ("exams", "items")):
        response = client.get(f"/api/v1/{url}", headers=headers)
        assert response.status_code == 200, response.text
        counts = {row["id"]: row["expected_count"] for row in response.json()[key]}
        assert counts == {ctx["exam"].id: 3, selected: 1, empty: 0}


@pytest.mark.parametrize(("mode", "archive"), [
    ("all_enrolled", True),
    ("whitelist_only", False),
    ("selected_classes", False),
])
def test_roster_changes_do_not_add_absent_students(
    client, db_session_factory, school, mode, archive,  # noqa: F811
):
    source, destination = school["offerings"]
    departing = school["users"]["a"].id
    graded = create_user(db_session_factory, "exam-graded", "student")
    admin, teacher = school["headers"]["admin"], school["headers"]["owner"]
    url = f"/api/v1/offerings/{source}"
    added = client.post(f"{url}/students", headers=admin, json={"student_ids": [graded.id], "reason": "补选"})
    assert added.status_code == 200, added.text
    with db_session_factory.begin() as db:
        exam = Exam(course_id=school["course"], offering_id=source, title="期末考",
                    status="published", audience_mode=mode)
        db.add(exam)
        db.flush()
        if mode == "selected_classes":
            db.add(ExamAudienceClass(exam_id=exam.id, teaching_class_id=school["classes"][0]))
        if mode == "whitelist_only":
            db.add(ExamAudienceStudent(exam_id=exam.id, student_id=departing, kind="include"))
        if mode != "all_enrolled":
            db.add(ExamAudienceStudent(exam_id=exam.id, student_id=graded.id, kind="include"))
        db.add(ExamSubmission(exam_id=exam.id, student_id=graded.id, status="graded",
                              score=80, grading_version_map={"1": {"points": 100}}))
    grades = f"/api/v1/exams/{exam.id}/grades"
    assert client.get(grades, headers=teacher).json()["total"] == 2
    if archive:
        changed = client.patch(url, headers=admin, json={"status": "archived", "reason": "结课"})
    else:
        changed = client.post(f"{url}/students/{departing}/transfer", headers=admin, json={
            "destination_offering_id": destination, "reason": "转班",
        })
    assert changed.status_code == 200, changed.text
    detail = client.get(grades, headers=teacher).json()
    overview = client.get("/api/v1/teacher/grade-statistics", headers=teacher).json()["exams"][0]
    listing = client.get("/api/v1/exams", headers=teacher).json()["items"][0]
    expected_eligible = 0 if archive else 1
    assert overview["expected_count"] == listing["expected_count"] == detail["summary"]["expected_count"] == expected_eligible
    assert overview["out_of_roster_count"] == listing["out_of_roster_count"] == (1 if archive else 0)
    assert overview["graded_count"] == listing["graded_count"] == 1
    assert detail["total"] == detail["summary"]["total_people_count"] == 1
    assert [row["student_id"] for row in detail["items"]] == [graded.id]
    assert detail["items"][0]["in_roster"] is (not archive)


def test_grade_statistics_exposes_offering_and_term_for_duplicate_titles(
    client, db_session_factory, school,  # noqa: F811
):
    """T08：同课程同名考试在统计总览中携带学期、教学班名称与编码以便区分。"""
    from app.models.teaching import CourseOffering

    source, _destination = school["offerings"]
    teacher = school["headers"]["owner"]
    with db_session_factory.begin() as db:
        first_offering = db.get(CourseOffering, source)
        first_offering.code = "AI101-2026-1-01"
        first_offering.name = "2025级旗舰一班"
        second_offering = CourseOffering(
            course_id=school["course"],
            academic_term_id=first_offering.academic_term_id,
            teacher_id=first_offering.teacher_id,
            code="AI101-2026-1-04",
            name="2024级重修平行班",
            status="active",
        )
        db.add(second_offering)
        db.flush()
        second_id = second_offering.id
        db.add_all([
            Exam(course_id=school["course"], offering_id=source, title="章节测验", status="published"),
            Exam(course_id=school["course"], offering_id=second_id, title="章节测验", status="published"),
        ])
    response = client.get("/api/v1/teacher/grade-statistics", headers=teacher)
    assert response.status_code == 200, response.text
    exams = [row for row in response.json()["exams"] if row["title"] == "章节测验"]
    assert len(exams) == 2
    assert {row["offering_id"] for row in exams} == {source, second_id}
    assert {row["offering_code"] for row in exams} == {"AI101-2026-1-01", "AI101-2026-1-04"}
    assert {row["class_name"] for row in exams} == {"2025级旗舰一班", "2024级重修平行班"}
    assert all(row["term_name"] for row in exams)
