"""专题 06：教师作业列表批量进度与名单下钻（去重、口径、分页、权限、查询次数）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import event, func, select

from app.models import (
    Assignment,
    AssignmentAudienceClass,
    AssignmentAudienceStudent,
    Course,
    JudgeQuestion,
    OfferingEnrollment,
    Submission,
    TeachingClassStudent,
    User,
)
from app.models.teaching import CourseOffering
from app.services.offering_service import enroll_student
from conftest import auth_header, create_course_db, create_user, grant_teaching_fixture, login

API = "/api/v1"
UTC = timezone.utc


def _scenario(client, factory, *, prefix, students=("a", "b", "c", "d"), questions=3, publish=True):
    teacher = create_user(factory, f"{prefix}_teacher", "teacher")
    ids = {name: create_user(factory, f"{prefix}_{name}", "student").id for name in students}
    token, _ = login(client, teacher.username)
    headers = auth_header(token)
    course_id = create_course_db(
        factory, teacher_username=teacher.username, title=f"{prefix} 课程",
        status="published", visibility="public",
    )
    with factory() as db:
        course = db.get(Course, course_id)
        offering = grant_teaching_fixture(db, course, list(ids.values()))
        db.commit()
        offering_id = offering.id
        teaching_class_id = offering.teaching_class_id
    response = client.post(
        f"{API}/assignments", headers=headers,
        json={"course_id": course_id, "offering_id": offering_id,
              "title": f"{prefix} 作业", "status": "draft"},
    )
    assert response.status_code == 201, response.text
    assignment_id = response.json()["id"]
    question_ids = []
    for index in range(questions):
        created = client.post(
            f"{API}/assignments/{assignment_id}/questions", headers=headers,
            json={
                "title": f"第{index + 1}题", "grading_mode": "legacy", "function_name": "add",
                "signature": "def add(a, b):", "starter_code": "", "public_cases": [],
                "memory_limit_mb": 256, "time_limit_ms": 10000,
                "hidden_tests": "def test_add():\n    assert add(1, 2) == 3\n",
            },
        )
        assert created.status_code == 201, created.text
        question_ids.append(created.json()["id"])
    if publish:
        with factory() as db:
            db.get(Assignment, assignment_id).status = "published"
            db.commit()
    return {
        "headers": headers, "teacher_id": teacher.id, "course_id": course_id,
        "offering_id": offering_id, "teaching_class_id": teaching_class_id,
        "students": ids, "assignment_id": assignment_id, "questions": question_ids,
    }


def _submit(factory, question_id, student_id, *, status="accepted", grading_status="completed"):
    with factory() as db:
        row = Submission(
            question_id=question_id, student_id=student_id, code="def add(a,b): return a+b",
            status=status, grading_status=grading_status,
            score=100.0 if status == "accepted" else 0.0,
        )
        db.add(row)
        db.commit()
        return row.id


def _list_progress(client, ctx):
    response = client.get(
        f"{API}/assignments", headers=ctx["headers"],
        params={"course_id": ctx["course_id"], "page": 1, "page_size": 100},
    )
    assert response.status_code == 200, response.text
    item = next(row for row in response.json()["items"] if row["id"] == ctx["assignment_id"])
    return item["progress"]


def _drill(client, ctx, **params):
    response = client.get(
        f"{API}/assignments/{ctx['assignment_id']}/progress/students",
        headers=ctx["headers"], params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_teacher_list_progress_dedupes_attempts_and_keeps_history_submitters(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_list",
                    students=("a", "b", "c", "d", "e"), questions=3)
    q1, q2, q3 = ctx["questions"]
    s = ctx["students"]
    # a: 同一题重交两次 + 交第二题 → 部分（去重学生×题目）
    _submit(db_session_factory, q1, s["a"], status="wrong_answer")
    _submit(db_session_factory, q1, s["a"], status="accepted")
    _submit(db_session_factory, q2, s["a"], status="accepted")
    # b: 三题都交了，但两题未通过 → 仍算“已交齐”，不是“全部通过”
    _submit(db_session_factory, q1, s["b"], status="accepted")
    _submit(db_session_factory, q2, s["b"], status="wrong_answer")
    _submit(db_session_factory, q3, s["b"], status="runtime_error")
    # c: 未交
    # d: 交过一题后被排除；e：被排除且无提交
    _submit(db_session_factory, q1, s["d"], status="accepted")
    with db_session_factory() as db:
        for key in ("d", "e"):
            db.add(AssignmentAudienceStudent(
                assignment_id=ctx["assignment_id"], student_id=s[key], kind="exclude",
            ))
        db.commit()

    progress = _list_progress(client, ctx)
    assert progress["eligible"] == 4  # a,b,c + 历史提交者 d；被排除且无提交的 e 不计
    assert progress["completed"] == 1
    assert progress["partial"] == 2
    assert progress["not_started"] == 1
    assert progress["abnormal"] == 0
    assert progress["completed"] + progress["partial"] + progress["not_started"] == progress["eligible"]
    assert progress["question_count"] == 3
    assert progress["roster_basis"] == "live"
    assert progress["roster_recoverable"] is False
    assert progress["partial_roster"] is True
    assert progress["outside_roster_submitters"] == 1
    assert progress["available"] is True
    assert isinstance(progress["as_of"], str)
    datetime.fromisoformat(progress["as_of"].replace("Z", "+00:00"))

    # 单作业进度端点与列表一致
    single = client.get(f"{API}/assignments/{ctx['assignment_id']}/progress", headers=ctx["headers"])
    assert single.status_code == 200, single.text
    for key in ("eligible", "completed", "partial", "not_started", "abnormal", "question_count",
                "roster_basis", "roster_recoverable", "partial_roster", "outside_roster_submitters"):
        assert single.json()[key] == progress[key]

    # 学生列表不出现教师 progress 字段，且不破坏既有 is_submitted 行为
    student_headers = auth_header(login(client, "pg_list_a")[0])
    student_list = client.get(f"{API}/assignments", headers=student_headers,
                              params={"course_id": ctx["course_id"]})
    assert student_list.status_code == 200, student_list.text
    student_item = next(row for row in student_list.json()["items"] if row["id"] == ctx["assignment_id"])
    assert "progress" not in student_item
    assert student_item["is_submitted"] is False

    # 判题异常是交叉计数：b 的 q2 最近一次提交系统异常，b 仍是“已交齐”
    abnormal_id = _submit(db_session_factory, q2, s["b"], status="system_error",
                          grading_status="system_error")
    progress = _list_progress(client, ctx)
    assert progress["completed"] == 1 and progress["abnormal"] == 1
    abnormal = _drill(client, ctx, group="abnormal")
    assert abnormal["total"] == 1
    row = abnormal["items"][0]
    assert row["student_id"] == s["b"] and row["status"] == "completed"
    assert row["abnormal"] is True and row["abnormal_count"] == 1
    assert row["abnormal_questions"][0]["question_id"] == q2
    assert row["abnormal_questions"][0]["submission_id"] == abnormal_id
    assert row["abnormal_questions"][0]["status"] == "system_error"
    assert row["missing_questions"] == []

    # 下钻分组明细：部分提交 -> 缺题、最后提交时间；排除学生保留但标记不在当前名单
    partial = _drill(client, ctx, group="partial")
    assert partial["total"] == 2
    rows = {item["student_id"]: item for item in partial["items"]}
    assert set(rows) == {s["a"], s["d"]}
    assert rows[s["a"]]["missing_questions"] == [
        {"question_id": q3, "question_index": 3, "title": "第3题"},
    ]
    assert rows[s["a"]]["submitted_count"] == 2
    assert rows[s["a"]]["last_submission_at"] is not None
    assert rows[s["a"]]["in_current_roster"] is True
    assert [item["question_id"] for item in rows[s["d"]]["missing_questions"]] == [q2, q3]
    assert rows[s["d"]]["in_current_roster"] is False
    assert rows[s["d"]]["submitted_count"] == 1

    not_started = _drill(client, ctx, group="not_started")
    assert not_started["total"] == 1
    c_row = not_started["items"][0]
    assert c_row["student_id"] == s["c"] and c_row["status"] == "not_started"
    assert c_row["submitted_count"] == 0 and c_row["last_submission_at"] is None
    assert [item["question_id"] for item in c_row["missing_questions"]] == [q1, q2, q3]
    assert not_started["summary"]["eligible"] == 4
    assert not_started["summary"]["abnormal"] == 1

    completed = _drill(client, ctx, group="completed")
    assert completed["total"] == 1 and completed["items"][0]["student_id"] == s["b"]
    assert completed["items"][0]["missing_questions"] == []


def test_progress_drilldown_pagination_search_and_permissions(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_drawer",
                    students=("a", "b", "c", "d"), questions=3)
    q1, q2, q3 = ctx["questions"]
    s = ctx["students"]
    _submit(db_session_factory, q1, s["a"], status="wrong_answer")
    for question_id in (q1, q2, q3):
        _submit(db_session_factory, question_id, s["b"], status="accepted")
    abnormal_id = _submit(db_session_factory, q1, s["d"], status="system_error",
                          grading_status="system_error")
    _submit(db_session_factory, q2, s["d"], status="accepted")
    with db_session_factory() as db:
        labels = {"a": ("2026001", "张三"), "b": ("2026002", "李四"),
                  "c": ("2026003", "王五"), "d": ("2026004", "赵六")}
        for key, (student_no, real_name) in labels.items():
            user = db.get(User, s[key])
            user.student_no = student_no
            user.real_name = real_name
        db.commit()

    first = _drill(client, ctx, group="all", page=1, page_size=2)
    assert (first["page"], first["page_size"], first["total"]) == (1, 2, 4)
    assert [item["student_id"] for item in first["items"]] == [s["a"], s["b"]]
    second = _drill(client, ctx, group="all", page=2, page_size=2)
    assert [item["student_id"] for item in second["items"]] == [s["c"], s["d"]]
    third = _drill(client, ctx, group="all", page=3, page_size=2)
    assert third["items"] == [] and third["total"] == 4
    assert {row["student_id"] for row in first["items"] + second["items"]} == set(s.values())

    summary = first["summary"]
    assert (summary["eligible"], summary["completed"], summary["partial"],
            summary["not_started"], summary["abnormal"]) == (4, 1, 2, 1, 1)
    assert first["as_of"] == summary["as_of"]
    assert first["roster_basis"] == "live" and first["roster_recoverable"] is False

    partial = _drill(client, ctx, group="partial")
    assert partial["total"] == 2
    assert [item["student_id"] for item in partial["items"]] == [s["a"], s["d"]]
    a_row, d_row = partial["items"]
    assert a_row["status"] == "partial" and a_row["submitted_count"] == 1
    assert [item["question_id"] for item in a_row["missing_questions"]] == [q2, q3]
    assert a_row["missing_questions"][0]["question_index"] == 2
    assert a_row["abnormal"] is False and a_row["last_submission_at"] is not None
    assert d_row["submitted_count"] == 2 and d_row["abnormal"] is True
    assert [item["question_id"] for item in d_row["missing_questions"]] == [q3]
    assert d_row["abnormal_questions"] == [{
        "question_id": q1, "question_index": 1, "title": "第1题",
        "submission_id": abnormal_id, "status": "system_error",
        "grading_status": "system_error",
    }]

    started = _drill(client, ctx, group="not_started")
    assert started["total"] == 1 and started["items"][0]["student_id"] == s["c"]
    assert started["items"][0]["last_submission_at"] is None
    assert len(started["items"][0]["missing_questions"]) == 3
    completed = _drill(client, ctx, group="completed")
    assert completed["total"] == 1 and completed["items"][0]["student_id"] == s["b"]
    abnormal = _drill(client, ctx, group="abnormal")
    assert abnormal["total"] == 1 and abnormal["items"][0]["student_id"] == s["d"]

    found = _drill(client, ctx, group="all", q="2026002")
    assert found["total"] == 1 and found["items"][0]["student_id"] == s["b"]
    found = _drill(client, ctx, group="all", q="李四")
    assert found["total"] == 1 and found["items"][0]["student_id"] == s["b"]
    found = _drill(client, ctx, group="partial", q="2026004")
    assert found["total"] == 1 and found["items"][0]["student_id"] == s["d"]

    invalid_group = client.get(
        f"{API}/assignments/{ctx['assignment_id']}/progress/students",
        headers=ctx["headers"], params={"group": "bogus"},
    )
    assert invalid_group.status_code == 422
    student_headers = auth_header(login(client, "pg_drawer_a")[0])
    denied = client.get(
        f"{API}/assignments/{ctx['assignment_id']}/progress/students",
        headers=student_headers,
    )
    assert denied.status_code == 403, denied.text
    denied = client.get(f"{API}/assignments/{ctx['assignment_id']}/progress", headers=student_headers)
    assert denied.status_code == 403
    create_user(db_session_factory, "pg_other_teacher", "teacher")
    other_headers = auth_header(login(client, "pg_other_teacher")[0])
    scoped_out = client.get(
        f"{API}/assignments/{ctx['assignment_id']}/progress/students", headers=other_headers,
    )
    assert scoped_out.status_code == 404, scoped_out.text


def test_progress_zero_questions_never_counts_as_completed(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_zero",
                    students=("a", "b", "c"), questions=0)
    progress = _list_progress(client, ctx)
    assert progress["eligible"] == 3
    assert progress["completed"] == 0 and progress["partial"] == 0
    assert progress["not_started"] == 3 and progress["abnormal"] == 0
    assert progress["question_count"] == 0

    all_rows = _drill(client, ctx, group="all")
    assert all_rows["zero_questions"] is True and all_rows["question_count"] == 0
    assert all_rows["total"] == 3
    for row in all_rows["items"]:
        assert row["status"] == "not_started"
        assert row["missing_questions"] == [] and row["submitted_count"] == 0
    assert _drill(client, ctx, group="completed")["total"] == 0
    assert _drill(client, ctx, group="partial")["total"] == 0
    assert _drill(client, ctx, group="abnormal")["total"] == 0


def test_progress_follows_whitelist_exclusion_and_selected_classes_rules(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_aud",
                    students=("a", "b", "c", "d"), questions=1)
    q1 = ctx["questions"][0]
    s = ctx["students"]
    _submit(db_session_factory, q1, s["a"], status="accepted")

    base = _list_progress(client, ctx)
    assert base["eligible"] == 4 and base["completed"] == 1 and base["not_started"] == 3

    # 白名单模式：当前范围只有 b；a 因历史提交保留并标记在范围外
    with db_session_factory() as db:
        task = db.get(Assignment, ctx["assignment_id"])
        task.audience_mode = "whitelist_only"
        db.add(AssignmentAudienceStudent(
            assignment_id=task.id, student_id=s["b"], kind="include",
        ))
        db.commit()
    whitelist = _list_progress(client, ctx)
    assert whitelist["eligible"] == 2
    assert whitelist["completed"] == 1 and whitelist["not_started"] == 1
    assert whitelist["partial_roster"] is True and whitelist["outside_roster_submitters"] == 1
    rows = {item["student_id"]: item for item in _drill(client, ctx, group="all")["items"]}
    assert set(rows) == {s["a"], s["b"]}
    assert rows[s["a"]]["in_current_roster"] is False
    assert rows[s["b"]]["in_current_roster"] is True and rows[s["b"]]["status"] == "not_started"

    # 指定教学班模式：只取该班 active 成员；a 在班里已移除，但历史提交仍保留
    with db_session_factory() as db:
        include = db.scalar(select(AssignmentAudienceStudent).where(
            AssignmentAudienceStudent.assignment_id == ctx["assignment_id"],
            AssignmentAudienceStudent.student_id == s["b"],
        ))
        db.delete(include)
        task = db.get(Assignment, ctx["assignment_id"])
        task.audience_mode = "selected_classes"
        db.add(AssignmentAudienceClass(
            assignment_id=task.id, teaching_class_id=ctx["teaching_class_id"],
        ))
        db.add(TeachingClassStudent(
            teaching_class_id=ctx["teaching_class_id"], student_id=s["c"], status="active",
        ))
        db.add(TeachingClassStudent(
            teaching_class_id=ctx["teaching_class_id"], student_id=s["a"], status="removed",
        ))
        db.commit()
    selected = _list_progress(client, ctx)
    assert selected["eligible"] == 2  # c（班内在册）+ a（历史提交）
    assert selected["completed"] == 1 and selected["not_started"] == 1
    assert selected["partial_roster"] is True and selected["outside_roster_submitters"] == 1
    selected_rows = {item["student_id"]: item for item in _drill(client, ctx, group="all")["items"]}
    assert set(selected_rows) == {s["a"], s["c"]}
    assert selected_rows[s["c"]]["in_current_roster"] is True
    assert selected_rows[s["a"]]["in_current_roster"] is False


def test_progress_archived_offering_and_unassigned_template_are_explicit(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_arch",
                    students=("a", "b"), questions=1)
    q1 = ctx["questions"][0]
    s = ctx["students"]
    _submit(db_session_factory, q1, s["a"], status="accepted")
    with db_session_factory() as db:
        db.get(CourseOffering, ctx["offering_id"]).status = "archived"
        template = Assignment(
            course_id=ctx["course_id"], offering_id=None, title="课程共享模板",
            status="published", created_by_id=ctx["teacher_id"],
        )
        db.add(template)
        db.commit()
        template_id = template.id

    archived = _list_progress(client, ctx)
    assert archived["roster_basis"] == "offering_inactive"
    assert archived["roster_recoverable"] is False
    assert archived["eligible"] == 1 and archived["completed"] == 1
    assert archived["partial_roster"] is True and archived["outside_roster_submitters"] == 1

    listed = client.get(f"{API}/assignments", headers=ctx["headers"],
                        params={"course_id": ctx["course_id"], "page": 1, "page_size": 100})
    template_item = next(row for row in listed.json()["items"] if row["id"] == template_id)
    template_progress = template_item["progress"]
    assert template_progress["roster_basis"] == "unassigned"
    assert template_progress["eligible"] == 0
    assert (template_progress["completed"], template_progress["partial"],
            template_progress["not_started"]) == (0, 0, 0)
    response = client.get(f"{API}/assignments/{template_id}/progress", headers=ctx["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["roster_basis"] == "unassigned" and response.json()["eligible"] == 0


def test_progress_batch_and_drilldown_queries_stay_bounded(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_batch",
                    students=("a", "b", "c", "d"), questions=3)
    q1, q2, _q3 = ctx["questions"]
    _submit(db_session_factory, q1, ctx["students"]["a"], status="accepted")
    _submit(db_session_factory, q2, ctx["students"]["a"], status="accepted")
    _submit(db_session_factory, q1, ctx["students"]["b"], status="accepted")
    engine = db_session_factory.kw["bind"]

    def count_select(path, **params):
        queries = []

        def capture(_conn, _cursor, statement, *_args):
            if statement.lstrip().upper().startswith("SELECT"):
                queries.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            response = client.get(f"{API}{path}", headers=ctx["headers"], params=params)
            assert response.status_code == 200, response.text
            return len(queries), response.json()
        finally:
            event.remove(engine, "before_cursor_execute", capture)

    one_count, one_body = count_select(
        "/assignments", course_id=ctx["course_id"], page=1, page_size=100,
    )
    assert one_body["total"] == 1
    with db_session_factory() as db:
        for index in range(8):
            extra = Assignment(
                course_id=ctx["course_id"], offering_id=ctx["offering_id"],
                title=f"批量作业 {index}", status="draft", created_by_id=ctx["teacher_id"],
            )
            db.add(extra)
            db.flush()
            db.add(JudgeQuestion(
                assignment_id=extra.id, title=f"题 {index}", function_name="add",
                hidden_tests="def test_add():\n    assert add(1, 2) == 3\n",
                public_cases=[], grading_mode="legacy",
            ))
        db.commit()
    many_count, many_body = count_select(
        "/assignments", course_id=ctx["course_id"], page=1, page_size=100,
    )
    assert many_body["total"] == 9
    assert all(row.get("progress") for row in many_body["items"] if row["status"] == "draft")
    assert many_count == one_count, (one_count, many_count)
    assert one_count < 20

    drill_one, drill_body = count_select(
        f"/assignments/{ctx['assignment_id']}/progress/students", group="all",
        page=1, page_size=100,
    )
    assert drill_body["summary"]["eligible"] == 4
    with db_session_factory() as db:
        offering = db.get(CourseOffering, ctx["offering_id"])
        for index in range(24):
            user = User(
                username=f"pg_batch_extra_{index}", real_name=f"扩展学生{index}",
                role="student", status="active", password_hash="x",
            )
            db.add(user)
            db.flush()
            enroll_student(db, offering, user.id, origin="manual")
        db.commit()
        assert db.scalar(select(func.count()).select_from(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == ctx["offering_id"],
            OfferingEnrollment.status == "active",
        )) == 28
    drill_many, drill_many_body = count_select(
        f"/assignments/{ctx['assignment_id']}/progress/students", group="all",
        page=1, page_size=100,
    )
    assert drill_many_body["summary"]["eligible"] == 28
    assert drill_many == drill_one, (drill_one, drill_many)
    assert drill_one < 20


def test_teacher_assignment_list_supports_server_filters_sort_and_pagination(client, db_session_factory):
    ctx = _scenario(client, db_session_factory, prefix="pg_filter",
                    students=("a", "b"), questions=0)
    # 基础作业：已发布、无截止（视为开放中）；另加草稿/已截止/未截止三项
    with db_session_factory() as db:
        base = db.get(Assignment, ctx["assignment_id"])
        base.title = "Base Open"
        base.due_at = None
        base.status = "published"
        now = datetime.now(UTC)
        db.add_all([
            Assignment(course_id=ctx["course_id"], offering_id=ctx["offering_id"],
                       title="Draft Future", status="draft", due_at=now + timedelta(days=5),
                       created_by_id=ctx["teacher_id"]),
            Assignment(course_id=ctx["course_id"], offering_id=ctx["offering_id"],
                       title="Ended", status="published", due_at=now - timedelta(days=1),
                       created_by_id=ctx["teacher_id"]),
            Assignment(course_id=ctx["course_id"], offering_id=ctx["offering_id"],
                       title="Open Soon", status="published", due_at=now + timedelta(days=1),
                       created_by_id=ctx["teacher_id"]),
        ])
        db.commit()
    other_course = create_course_db(
        db_session_factory, teacher_username="pg_filter_teacher",
        title="另一端课程", status="published", visibility="public",
    )

    def listed(**params):
        response = client.get(
            f"{API}/assignments", headers=ctx["headers"],
            params={"course_id": ctx["course_id"], "page": 1, "page_size": 100, **params},
        )
        return response

    response = listed()
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 4
    # 不传 sort 保留旧客户端按 ID 升序的顺序
    ids = [row["id"] for row in response.json()["items"]]
    assert ids == sorted(ids)

    by_q = listed(q="Ended")
    assert by_q.status_code == 200, by_q.text
    assert [row["title"] for row in by_q.json()["items"]] == ["Ended"]
    # q 同时匹配课程名；通配符按字面量转义
    assert listed(q="pg_filter 课程").json()["total"] == 4
    assert listed(q="%").json()["total"] == 0

    drafts = listed(status="draft")
    assert drafts.status_code == 200, drafts.text
    assert [row["title"] for row in drafts.json()["items"]] == ["Draft Future"]
    open_rows = listed(status="published", deadline="open")
    assert open_rows.status_code == 200, open_rows.text
    assert {row["title"] for row in open_rows.json()["items"]} == {"Base Open", "Open Soon"}
    assert all(row["status"] == "published" for row in open_rows.json()["items"])
    ended = listed(status="published", deadline="ended")
    assert [row["title"] for row in ended.json()["items"]] == ["Ended"]

    assert listed(offering_id=ctx["offering_id"]).json()["total"] == 4
    assert listed(offering_id=ctx["offering_id"] + 999).json()["total"] == 0
    assert listed(course_id=other_course).json()["total"] == 0

    by_title = listed(sort="title")
    assert by_title.status_code == 200, by_title.text
    titles = [row["title"] for row in by_title.json()["items"]]
    assert titles == sorted(titles) and titles[0] == "Base Open"
    by_due = listed(sort="due")
    assert by_due.status_code == 200, by_due.text
    assert [row["title"] for row in by_due.json()["items"]] == [
        "Ended", "Open Soon", "Draft Future", "Base Open",
    ]
    by_updated = listed(sort="updated")
    assert by_updated.status_code == 200, by_updated.text
    stamps = [
        (datetime.fromisoformat(row["updated_at"].replace("Z", "+00:00")), row["id"])
        for row in by_updated.json()["items"]
    ]
    assert stamps == sorted(stamps, key=lambda pair: (pair[0], pair[1]), reverse=True)

    page2 = listed(sort="due", page=2, page_size=2)
    assert page2.status_code == 200, page2.text
    body = page2.json()
    assert (body["page"], body["page_size"], body["total"]) == (2, 2, 4)
    assert [row["title"] for row in body["items"]] == ["Draft Future", "Base Open"]
    # 每行仍带批量 progress（本场景零题：均未开始）
    assert all(row["progress"]["question_count"] == 0 for row in body["items"])
    assert all(row["progress"]["eligible"] == 2 for row in body["items"])

    assert listed(sort="bogus").status_code == 422
    assert listed(status="bogus").status_code == 422
    assert listed(deadline="bogus").status_code == 422
