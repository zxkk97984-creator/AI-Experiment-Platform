"""Student search should link only relevant, student-owned submission summaries."""
from app.models import ExperimentRecord, ExperimentSubmission
from conftest import (make_assignment, make_chapter, make_course, make_experiment_module,
                      make_judge_question, make_lesson, make_submission, make_template_version)
from test_student_history import history_owner  # noqa: F401


def _search(client, headers, query):
    response = client.get("/api/v1/search", params={"q": query}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["submissions"]


def _experiment(factory, student_id, **entry):
    version = make_template_version(factory)
    with factory.begin() as db:
        record = ExperimentRecord(template_version_id=version, student_id=student_id, **entry)
        db.add(record)
        db.flush()
        submission = ExperimentSubmission(record_id=record.id, cells_snapshot={}, outputs_snapshot={})
        db.add(submission)
        db.flush()
        return submission.id


def test_search_matches_task_or_course_and_opens_experiment_history(
    client, db_session_factory, history_owner,  # noqa: F811
):
    owner, headers, other = history_owner
    course = make_course(db_session_factory, title="计算方法")
    assignment = make_assignment(db_session_factory, course_id=course, title="误差分析")
    question = make_judge_question(db_session_factory, assignment_id=assignment, title="舍入误差")
    solution = make_submission(db_session_factory, question_id=question, student_username=owner.username,
                               code="# ANSWER_ONLY_TOKEN")
    chapter = make_chapter(db_session_factory, course_id=course)
    lesson = make_lesson(db_session_factory, chapter_id=chapter, title="矩阵求逆")
    lab = _experiment(db_session_factory, owner.id, lesson_id=lesson)
    module = make_experiment_module(db_session_factory, name="独立回归实验")
    standalone = _experiment(db_session_factory, owner.id, module_id=module)

    assert _search(client, headers, "完全不相关") == []
    assert _search(client, headers, "ANSWER_ONLY_TOKEN") == []
    for query in ("舍入", "误差分析", "矩阵", "回归"):
        assert _search(client, other, query) == []

    for query in ("舍入", "误差分析"):
        item, = _search(client, headers, query)
        assert item["route"] == f"/student/submissions/{solution}"
        assert "舍入误差" in item["title"]
    for query, ident in (("矩阵", lab), ("回归", standalone)):
        item, = _search(client, headers, query)
        assert item["id"] == ident and query in item["title"]
        assert item["route"] == f"/student/history/experiment/{ident}"
        detail = client.get(f"/api/v1/users/me/history/experiment/{ident}", headers=headers)
        assert detail.status_code == 200 and detail.json()["submission_id"] == ident
    assert {item["route"] for item in _search(client, headers, "计算方法")} == {
        f"/student/history/experiment/{lab}", f"/student/submissions/{solution}",
    }


def test_student_filter_precedes_result_limit(client, db_session_factory, history_owner):  # noqa: F811
    owner, headers, _ = history_owner
    assignment = make_assignment(db_session_factory)
    for i in range(8):
        question = make_judge_question(db_session_factory, assignment_id=assignment,
                                       title="早期成果" if i == 0 else f"近期练习 {i}")
        ident = make_submission(db_session_factory, question_id=question, student_username=owner.username)
        if i == 0:
            first = ident
    found, = _search(client, headers, "早期成果")
    assert found["id"] == first
    recent = _search(client, headers, "近期练习")
    assert len(recent) == 6
    assert first not in {item["id"] for item in recent}


def test_search_groups_enrolled_students_before_limit_and_links_to_current_roster(
    client, db_session_factory,
):
    from conftest import auth_header, create_user, grant_teaching_fixture, login
    from app.models import Course, User
    from test_teacher_workbench_v3 import _seed

    case = _seed(db_session_factory)
    first = case["student"]
    admin = create_user(db_session_factory, "search-admin", "admin")
    second = create_user(db_session_factory, "roster-second", "student")
    with db_session_factory.begin() as db:
        db.get(User, first.id).real_name = "查找同学甲"
        db.get(User, second.id).real_name = "查找同学乙"
        teacher = case["teacher"]
        for i in range(7):
            course = Course(title=f"检索课程 {i}", status="published", teacher_id=teacher.id)
            db.add(course)
            offering = grant_teaching_fixture(db, course, student_ids=[first.id])
            if i == 5:
                expected = offering.id
            if i == 6:
                offering.status = "archived"
        grant_teaching_fixture(db, db.get(Course, case["course_a"].id), student_ids=[second.id])

    def search(account):
        headers = auth_header(login(client, account.username)[0])
        response = client.get("/api/v1/search", params={"q": "查找同学"}, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["students"]

    students = search(teacher)
    assert len(students) == 2
    items = {item["id"]: item for item in students}
    assert set(items) == {first.id, second.id}
    assert items[first.id]["route"] == f"/teacher/classes?offering_id={expected}&student_id={first.id}"
    assert "检索课程 5" in items[first.id]["meta"]
    assert search(case["other"]) == []
    assert {item["route"] for item in search(admin)} == {
        f"/admin/users/{first.id}/edit", f"/admin/users/{second.id}/edit",
    }
