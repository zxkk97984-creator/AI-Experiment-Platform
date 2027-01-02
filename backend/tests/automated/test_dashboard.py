"""角色首页聚合测试：真实数据、角色隔离、排序、路由、公告可见性。"""

from datetime import datetime, timedelta, timezone

import pytest
from conftest import auth_header, create_user, grant_teaching_fixture, login, seed_basic_environment

# 冻结在模块导入时刻，供种子数据相对偏移；HTTP 端点内部 now 与它仅差毫秒级
NOW = datetime.now(timezone.utc)


def _build_graph(db_session_factory):
    """构造最小混合角色数据图：
    两个教师、一个只选教师 A 课程的学生、一个 pending/一个 completed 作业、
    一场 upcoming 考试、一条最新实验记录（含已复核与未复核提交）、
    一条需教师复核的 AI 评分、一条可见与一条不可见课程公告。
    """
    seed_basic_environment(db_session_factory)
    from app.models import (
        Announcement, Assignment, Chapter, CodeGrade, Course, CourseEnrollment,
        Exam, ExperimentRecord, ExperimentSubmission, JudgeQuestion, Lesson,
        NotebookTemplate, NotebookTemplateVersion, QuestionRubric, Submission,
    )

    teacher_a = create_user(db_session_factory, "dash-teacher-a", "teacher")
    teacher_b = create_user(db_session_factory, "dash-teacher-b", "teacher")
    student = create_user(db_session_factory, "dash-student", "student")

    with db_session_factory() as db:
        course_a = Course(title="机器学习导论", status="published", teacher_id=teacher_a.id)
        course_b = Course(title="深度学习实践", status="published", teacher_id=teacher_b.id)
        db.add_all([course_a, course_b])
        db.flush()
        db.add(CourseEnrollment(course_id=course_a.id, student_id=student.id, status="enrolled"))

        chapter = Chapter(course_id=course_a.id, title="第一章")
        db.add(chapter)
        db.flush()
        lesson = Lesson(chapter_id=chapter.id, title="决策树实验")
        db.add(lesson)
        db.flush()

        pending = Assignment(
            title="特征工程", status="published", course_id=course_a.id,
            due_at=NOW + timedelta(days=1),
        )
        done = Assignment(
            title="数据清洗", status="published", course_id=course_a.id,
            due_at=NOW - timedelta(days=1),
        )
        db.add_all([pending, done])
        db.flush()
        q_pending = JudgeQuestion(
            assignment_id=pending.id, title="特征工程题", function_name="featurize",
            hidden_tests="",
        )
        q_done = JudgeQuestion(
            assignment_id=done.id, title="清洗题", function_name="clean", hidden_tests="",
        )
        db.add_all([q_pending, q_done])
        db.flush()
        sub_done = Submission(
            question_id=q_done.id, student_id=student.id, code="pass",
            status="completed", grading_status="completed", score=88.0,
            finished_at=NOW - timedelta(hours=5),
        )
        db.add(sub_done)

        exam = Exam(
            title="期中考试", status="published", course_id=course_a.id,
            start_at=NOW + timedelta(days=2),
        )
        db.add(exam)

        tpl = NotebookTemplate(name="决策树模板", status="published", owner_id=teacher_a.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="x" * 64,
            cells=[], cell_order=[], notebook_metadata={}, published_by_id=teacher_a.id,
        )
        db.add(ver)
        db.flush()
        record = ExperimentRecord(
            lesson_id=lesson.id, template_version_id=ver.id, student_id=student.id,
            status="submitted", started_at=NOW - timedelta(days=2),
            submitted_at=NOW - timedelta(hours=3),
        )
        db.add(record)
        db.flush()
        reviewed = ExperimentSubmission(
            record_id=record.id, attempt_number=1, client_request_id="r1",
            cells_snapshot={}, submitted_at=NOW - timedelta(hours=3),
            score=92.0, feedback="特征选择解释清晰。",
            reviewed_at=NOW - timedelta(minutes=30), reviewed_by_id=teacher_a.id,
        )
        unreviewed = ExperimentSubmission(
            record_id=record.id, attempt_number=2, client_request_id="r2",
            cells_snapshot={}, submitted_at=NOW - timedelta(minutes=10),
        )
        db.add_all([reviewed, unreviewed])
        db.flush()

        rubric = QuestionRubric(
            judge_question_id=q_done.id, version=1, status="published",
            source_hash="y" * 64, source_snapshot={}, rubric_json={}, model_name="test",
        )
        db.add(rubric)
        db.flush()
        code_grade = CodeGrade(
            submission_id=sub_done.id, rubric_id=rubric.id, mode="active",
            status="completed", needs_teacher_review=True, review_reason="分数低于阈值",
            finished_at=NOW - timedelta(hours=1),
        )
        db.add(code_grade)

        notice_visible = Announcement(
            title="机房调整", content="本周换机房。", scope="course",
            course_id=course_a.id, author_id=teacher_a.id,
        )
        notice_invisible = Announcement(
            title="B 课程公告", content="不可见。", scope="course",
            course_id=course_b.id, author_id=teacher_b.id,
        )
        db.add_all([notice_visible, notice_invisible])
        from app.models.teaching import OfferingExperiment
        offering = grant_teaching_fixture(db, course_a, student_ids=[student.id])
        db.add(OfferingExperiment(offering_id=offering.id, entry_kind='lesson', entry_id=lesson.id,
                                  status='published', template_version_id=ver.id))
        db.commit()
        for obj in [course_a, course_b, lesson, pending, done, exam, record]:
            db.refresh(obj)

    return {
        "teacher_a": teacher_a, "teacher_b": teacher_b, "student": student,
        "course_a": course_a, "course_b": course_b, "lesson": lesson,
        "pending": pending, "done": done, "exam": exam, "record": record,
        "notice_visible": notice_visible, "notice_invisible": notice_invisible,
    }


# ── 学生首页 ───────────────────────────────────────────────────


@pytest.mark.parametrize("start_offset", [None, timedelta(days=-1)], ids=["unscheduled", "already-open"])
def test_open_ended_exam_stays_on_student_dashboard(client, db_session_factory, start_offset):
    """The dashboard and the active exam list agree before the student's first entry."""
    from app.models import Exam

    graph = _build_graph(db_session_factory)
    exam_id = graph["exam"].id
    with db_session_factory() as db:
        exam = db.get(Exam, exam_id)
        exam.start_at = NOW + start_offset if start_offset is not None else None
        exam.end_at = None
        db.add(Exam(title="已关闭考场", status="published", course_id=exam.course_id,
                    offering_id=exam.offering_id, start_at=NOW - timedelta(days=2),
                    end_at=NOW - timedelta(days=1)))
        db.commit()

    token, _ = login(client, "dash-student")
    headers = auth_header(token)
    active = client.get("/api/v1/exams", params={"phase": "active"}, headers=headers)
    assert active.status_code == 200
    assert [item["id"] for item in active.json()["items"]] == [exam_id]

    dashboard = client.get("/api/v1/dashboard/student", headers=headers)
    assert dashboard.status_code == 200
    data = dashboard.json()
    assert data["summary"]["upcoming_exam_count"] == data["courses"][0]["upcoming_exam_count"] == 1
    exams = [item for item in data["priority_items"] if item["kind"] == "exam"]
    assert [(item["id"], item["time_at"], item["in_progress"]) for item in exams] == [(exam_id, None, False)]
    # An available exam with no calendar date belongs in priorities, not the dated schedule.
    assert not any(item["kind"] == "exam" for item in data["schedule_items"])


def test_student_dashboard_real_data(client, db_session_factory):
    g = _build_graph(db_session_factory)
    token, _ = login(client, "dash-student")
    resp = client.get("/api/v1/dashboard/student", headers=auth_header(token))
    assert resp.status_code == 200
    body = resp.json()

    # 真实计数
    assert body["summary"]["course_count"] == 1
    assert body["summary"]["pending_assignment_count"] == 1
    assert body["summary"]["upcoming_exam_count"] == 1

    # 优先项：待交作业排第一，路由正确
    assert body["priority_items"][0]["kind"] == "assignment"
    assert body["priority_items"][0]["id"] == g["pending"].id
    assert body["priority_items"][0]["route"] == f"/student/assignments/{g['pending'].id}"

    # 续学：最近实验记录
    assert body["continue_learning"]["kind"] == "lesson_experiment"
    assert body["continue_learning"]["route"] == (
        f"/student/courses/{g['course_a'].id}/notebook/{g['lesson'].id}?offering_id={g['record'].offering_id}"
    )

    # 课程快照：真实计数而非编造完成率
    assert body["courses"][0]["pending_assignment_count"] == 1
    assert body["courses"][0]["upcoming_exam_count"] == 1
    assert body["courses"][0]["route"] == f"/student/courses/{g['course_a'].id}"

    # 最新反馈：真实评分与评语
    assert len(body["recent_feedback"]) >= 1
    assert body["recent_feedback"][0]["score"] == 92.0
    assert body["recent_feedback"][0]["feedback"] == "特征选择解释清晰。"

    # 公告隔离：只可见本课程公告
    assert {a["id"] for a in body["announcements"]} == {g["notice_visible"].id}
    assert body["summary"]["unread_announcement_count"] == 1


def test_student_dashboard_excludes_self_enrollment_hidden_by_class_visibility(
    client, db_session_factory,
):
    """首页课程、计数与学生课程列表必须使用同一套 class 可见性规则。"""
    from app.models import Course, CourseEnrollment

    teacher = create_user(db_session_factory, "dash-class-teacher", "teacher")
    student = create_user(db_session_factory, "dash-class-student", "student")
    with db_session_factory() as db:
        course = Course(
            title="已切换为教学班可见",
            status="published",
            visibility="class",
            teacher_id=teacher.id,
        )
        db.add(course)
        db.flush()
        db.add(CourseEnrollment(
            course_id=course.id,
            student_id=student.id,
            status="enrolled",
            origin="self",
        ))
        db.commit()

    token, _ = login(client, "dash-class-student")
    headers = auth_header(token)

    course_list = client.get("/api/v1/courses", headers=headers)
    assert course_list.status_code == 200
    assert course_list.json()["total"] == 0

    dashboard = client.get("/api/v1/dashboard/student", headers=headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["summary"]["course_count"] == 0
    assert dashboard.json()["courses"] == []


def test_priority_experiments_only_unsubmitted(client, db_session_factory):
    """待办实验仅显示 started（未提交）；submitted/graded 已交记录不进 priority_items"""
    from app.models import (
        ExperimentModule, ExperimentRecord, Lesson,
        NotebookTemplate, NotebookTemplateVersion,
    )

    g = _build_graph(db_session_factory)
    with db_session_factory() as db:
        tpl = NotebookTemplate(name="待办模板", status="published", owner_id=g["teacher_a"].id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="z" * 64,
            cells=[], cell_order=[], notebook_metadata={}, published_by_id=g["teacher_a"].id,
        )
        db.add(ver)
        db.flush()
        lesson_started = Lesson(chapter_id=g["lesson"].chapter_id, title="未提交课时实验")
        lesson_graded = Lesson(chapter_id=g["lesson"].chapter_id, title="已评分课时实验")
        db.add_all([lesson_started, lesson_graded])
        db.flush()
        module_started = ExperimentModule(
            name="未提交模块实验", status="published", owner_id=g["teacher_a"].id,
        )
        module_submitted = ExperimentModule(
            name="已提交模块实验", status="published", owner_id=g["teacher_a"].id,
        )
        db.add_all([module_started, module_submitted])
        db.flush()
        rec_started = ExperimentRecord(
            lesson_id=lesson_started.id, template_version_id=ver.id,
            student_id=g["student"].id, status="started", started_at=NOW - timedelta(hours=1),
        )
        rec_graded = ExperimentRecord(
            lesson_id=lesson_graded.id, template_version_id=ver.id,
            student_id=g["student"].id, status="graded", started_at=NOW - timedelta(days=1),
            submitted_at=NOW - timedelta(hours=20),
        )
        rec_mod_started = ExperimentRecord(
            module_id=module_started.id, template_version_id=ver.id,
            student_id=g["student"].id, status="started", started_at=NOW - timedelta(minutes=30),
        )
        rec_mod_submitted = ExperimentRecord(
            module_id=module_submitted.id, template_version_id=ver.id,
            student_id=g["student"].id, status="submitted", started_at=NOW - timedelta(days=2),
            submitted_at=NOW - timedelta(hours=5),
        )
        db.add_all([rec_started, rec_graded, rec_mod_started, rec_mod_submitted])
        from app.models import Course
        from app.models.teaching import OfferingExperiment
        offering = grant_teaching_fixture(db, db.get(Course, g["course_a"].id), student_ids=[g["student"].id])
        rec_mod_started.offering_id = rec_mod_submitted.offering_id = offering.id
        for kind, entry in [('lesson', lesson_started), ('module', module_started),
                            ('lesson', lesson_graded), ('module', module_submitted)]:
            db.add(OfferingExperiment(offering_id=offering.id, entry_kind=kind, entry_id=entry.id,
                                      status='published', template_version_id=ver.id))
        db.commit()

    token, _ = login(client, "dash-student")
    body = client.get("/api/v1/dashboard/student", headers=auth_header(token)).json()
    exp_ids = [i["id"] for i in body["priority_items"] if i["kind"] == "experiment"]
    # 仅未提交（started）记录：课时 + 模块各一条；已提交/已评分（含 _build_graph 原记录）全部隐藏
    assert set(exp_ids) == {rec_started.id, rec_mod_started.id}


# ── 教师首页 ───────────────────────────────────────────────────


def test_teacher_dashboard_real_data(client, db_session_factory):
    g = _build_graph(db_session_factory)
    token, _ = login(client, "dash-teacher-a")
    resp = client.get("/api/v1/dashboard/teacher", headers=auth_header(token))
    assert resp.status_code == 200
    body = resp.json()

    assert body["summary"]["course_count"] == 1
    assert body["summary"]["student_count"] == 1
    # 只有正式 active AI 计入待复核；普通实验未评计入待评分，两类分开且总数为去重并集。
    assert body["summary"]["pending_review_count"] == 1
    assert body["summary"]["pending_grading_count"] == 1
    assert body["summary"]["pending_total_count"] == 2
    assert body["counts"]["pending_total_count"] == 2
    assert body["pending_breakdown"]
    breakdown = {item["key"]: item for item in body["pending_breakdown"]}
    assert breakdown["experiment_pending"]["count"] == 1
    assert breakdown["assignment_ai_review"]["count"] == 1
    assert breakdown["experiment_review"]["count"] == 0
    # 72 小时内截止的作业
    assert body["summary"]["upcoming_deadline_count"] == 1

    assert body["managed_courses"] == [{"id": g["course_a"].id, "title": "机器学习导论"}]
    assert all(item["course_id"] == g["course_a"].id for item in body["course_health"])

    # 工作队列含两类待复核
    kinds = {item["kind"] for item in body["work_items"]}
    assert "ai_review" in kinds
    assert "experiment_review" in kinds
    review = next(item for item in body["work_items"] if item["kind"] == "ai_review")
    task_id = review["filter"]["entry_id"]
    assert f"entry_id={task_id}" in review["route"]
    queue = "/api/v1/ai-grading/grades?kind=assignment&status=review_required"
    for entry_id, expected in [(task_id, review["total"]), (task_id + 9999, 0)]:
        response = client.get(f"{queue}&entry_id={entry_id}", headers=auth_header(token))
        assert response.status_code == 200
        assert response.json()["total"] == expected

    # 最近动态来自真实提交
    assert len(body["recent_activity"]) >= 1
    assert body["recent_activity"][0]["actor_name"] == "dash-student"
    assert body["recent_activity"][0]["route"].startswith("/teacher/submissions/")

    # 公告隔离：只见自己课程的公告
    assert {a["id"] for a in body["announcements"]} == {g["notice_visible"].id}


# ── 排序健壮性 ─────────────────────────────────────────────────


def test_teacher_dashboard_counts_use_aggregate_queries(client, db_session_factory):
    """侧栏计数端点不得加载待复核实体，只发 COUNT 查询。"""
    from sqlalchemy import event

    _build_graph(db_session_factory)
    token, _ = login(client, "dash-teacher-a")
    engine = db_session_factory.kw["bind"]
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        counts = client.get(
            "/api/v1/dashboard/teacher/counts", headers=auth_header(token)
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert counts.status_code == 200, counts.text
    body = counts.json()

    full = client.get("/api/v1/dashboard/teacher", headers=auth_header(token)).json()
    assert body["pending_review_count"] == full["summary"]["pending_review_count"]
    assert body["pending_grading_count"] == full["summary"]["pending_grading_count"]
    assert body["pending_total_count"] == full["summary"]["pending_total_count"]
    assert body["pending_breakdown"] == full["pending_breakdown"]
    assert body["pending_release_count"] == full["summary"]["pending_release_count"]
    assert body["upcoming_deadline_count"] == full["summary"]["upcoming_deadline_count"]

    entity_loads = [
        statement for statement in statements
        if ("from experiment_submissions" in statement.lower()
            or "from code_grades" in statement.lower())
        # 聚合 COUNT/SUM 仍是纯计数查询；只禁止加载实体行。
        and "count(" not in statement.lower() and "sum(" not in statement.lower()
    ]
    assert entity_loads == [], entity_loads


def test_dashboard_tolerates_null_grading_timestamps(client, db_session_factory):
    """finished_at/graded_at 为 None 时排序不抛 TypeError，端点正常返回"""
    from sqlalchemy import select

    from app.models import CodeGrade, JudgeQuestion, QuestionRubric, Submission

    g = _build_graph(db_session_factory)
    with db_session_factory() as db:
        q_done = db.scalar(
            select(JudgeQuestion).where(JudgeQuestion.assignment_id == g["done"].id)
        )
        sub2 = Submission(
            question_id=q_done.id, student_id=g["student"].id, code="y",
            status="completed", grading_status="completed", score=80.0, finished_at=None,
        )
        db.add(sub2)
        db.flush()
        rubric = db.scalar(
            select(QuestionRubric).where(QuestionRubric.judge_question_id == q_done.id)
        )
        db.add(CodeGrade(
            submission_id=sub2.id, rubric_id=rubric.id, mode="ai",
            status="completed", needs_teacher_review=True, finished_at=None,
        ))
        db.commit()

    student_token, _ = login(client, "dash-student")
    resp = client.get("/api/v1/dashboard/student", headers=auth_header(student_token))
    assert resp.status_code == 200
    teacher_token, _ = login(client, "dash-teacher-a")
    resp = client.get("/api/v1/dashboard/teacher", headers=auth_header(teacher_token))
    assert resp.status_code == 200


# ── 截止窗口与已提交语义 ───────────────────────────────────────


def test_teacher_deadline_window_covers_seven_days(client, db_session_factory):
    """5 天后截止的作业计入 summary 与工作队列（7 天窗口），urgency 仍为 normal"""
    from app.models import Assignment, Course, CourseEnrollment, JudgeQuestion

    teacher = create_user(db_session_factory, "dl-seven-teacher", "teacher")
    seed_basic_environment(db_session_factory)
    student = create_user(db_session_factory, "dl-seven-student", "student")
    with db_session_factory() as db:
        course = Course(title="七日窗口课", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        db.add(CourseEnrollment(course_id=course.id, student_id=student.id, status="enrolled"))
        a = Assignment(
            title="五天后的作业", status="published", course_id=course.id,
            due_at=NOW + timedelta(days=5),
        )
        db.add(a)
        db.flush()
        db.add(JudgeQuestion(assignment_id=a.id, title="题一", function_name="f", hidden_tests=""))
        grant_teaching_fixture(db, course, student_ids=[student.id])
        db.commit()

    token, _ = login(client, "dl-seven-teacher")
    body = client.get("/api/v1/dashboard/teacher", headers=auth_header(token)).json()
    assert body["summary"]["upcoming_deadline_count"] == 1
    deadlines = [w for w in body["work_items"] if w["kind"] == "deadline"]
    assert len(deadlines) == 1
    # 5 天 > 72 小时：计入窗口但 urgency 为 normal
    assert deadlines[0]["urgency"] == "normal"


def test_deadline_submitted_requires_all_questions_completed(client, db_session_factory):
    """两题作业只答一题：不计入已提交学生数"""
    from app.models import Assignment, Course, CourseEnrollment, JudgeQuestion, Submission

    teacher = create_user(db_session_factory, "dl-partial-teacher", "teacher")
    student = create_user(db_session_factory, "dl-partial-student", "student")
    seed_basic_environment(db_session_factory)
    with db_session_factory() as db:
        course = Course(title="多选题课", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        db.add(CourseEnrollment(course_id=course.id, student_id=student.id, status="enrolled"))
        a = Assignment(
            title="两题作业", status="published", course_id=course.id,
            due_at=NOW + timedelta(days=1),
        )
        db.add(a)
        db.flush()
        q1 = JudgeQuestion(assignment_id=a.id, title="题一", function_name="f1", hidden_tests="")
        q2 = JudgeQuestion(assignment_id=a.id, title="题二", function_name="f2", hidden_tests="")
        db.add_all([q1, q2])
        db.flush()
        db.add(Submission(
            question_id=q1.id, student_id=student.id, code="x",
            status="completed", grading_status="completed", score=50.0,
        ))
        grant_teaching_fixture(db, course, student_ids=[student.id])
        db.commit()

    token, _ = login(client, "dl-partial-teacher")
    body = client.get("/api/v1/dashboard/teacher", headers=auth_header(token)).json()
    deadlines = [w for w in body["work_items"] if w["kind"] == "deadline"]
    assert len(deadlines) == 1
    assert deadlines[0]["detail"] == "0/1 已提交"


def test_deadline_full_participation_omits_work_item(client, db_session_factory):
    """全员已提交：summary 计数保留，但工作队列省略该 deadline 项"""
    from app.models import Assignment, Course, CourseEnrollment, JudgeQuestion, Submission

    teacher = create_user(db_session_factory, "dl-full-teacher", "teacher")
    seed_basic_environment(db_session_factory)
    student = create_user(db_session_factory, "dl-full-student", "student")
    with db_session_factory() as db:
        course = Course(title="全答课", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        db.add(CourseEnrollment(course_id=course.id, student_id=student.id, status="enrolled"))
        a = Assignment(
            title="两题全答作业", status="published", course_id=course.id,
            due_at=NOW + timedelta(days=1),
        )
        db.add(a)
        db.flush()
        q1 = JudgeQuestion(assignment_id=a.id, title="题一", function_name="f1", hidden_tests="")
        q2 = JudgeQuestion(assignment_id=a.id, title="题二", function_name="f2", hidden_tests="")
        db.add_all([q1, q2])
        db.flush()
        for q in (q1, q2):
            db.add(Submission(
                question_id=q.id, student_id=student.id, code="x",
                status="completed", grading_status="completed", score=50.0,
            ))
        grant_teaching_fixture(db, course, student_ids=[student.id])
        db.commit()

    token, _ = login(client, "dl-full-teacher")
    body = client.get("/api/v1/dashboard/teacher", headers=auth_header(token)).json()
    # 7 天 summary 计数保留
    assert body["summary"]["upcoming_deadline_count"] == 1
    # 全员已提交 → 工作队列无该 deadline 项
    assert all(w["kind"] != "deadline" for w in body["work_items"])


def test_deadline_submitted_counts_only_currently_enrolled(client, db_session_factory):
    """完成全部题目后退课的学生的提交不计入分子（也不计入分母）"""
    from sqlalchemy import select

    from app.models import Assignment, Course, CourseEnrollment, JudgeQuestion, Submission
    from app.models.teaching import OfferingEnrollment

    teacher = create_user(db_session_factory, "dl-withdrawn-teacher", "teacher")
    seed_basic_environment(db_session_factory)
    student = create_user(db_session_factory, "dl-withdrawn-student", "student")
    with db_session_factory() as db:
        course = Course(title="退课课", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        db.add(CourseEnrollment(course_id=course.id, student_id=student.id, status="enrolled"))
        a = Assignment(
            title="退课作业", status="published", course_id=course.id,
            due_at=NOW + timedelta(days=1),
        )
        db.add(a)
        db.flush()
        q = JudgeQuestion(assignment_id=a.id, title="题一", function_name="f", hidden_tests="")
        db.add(q)
        db.flush()
        db.add(Submission(
            question_id=q.id, student_id=student.id, code="x",
            status="completed", grading_status="completed", score=80.0,
        ))
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        allocated = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == offering.id,
            OfferingEnrollment.student_id == student.id,
        ))
        allocated.status, allocated.active_scope_key = "dropped", None
        enrollment = db.scalar(
            select(CourseEnrollment).where(
                CourseEnrollment.course_id == course.id,
                CourseEnrollment.student_id == student.id,
            )
        )
        enrollment.status = "withdrawn"
        db.commit()

    token, _ = login(client, "dl-withdrawn-teacher")
    body = client.get("/api/v1/dashboard/teacher", headers=auth_header(token)).json()
    deadlines = [w for w in body["work_items"] if w["kind"] == "deadline"]
    assert len(deadlines) == 1
    # 退课者既不进分子也不进分母
    assert deadlines[0]["detail"] == "0/0 已提交"


def test_student_feedback_excludes_non_enrolled_courses(client, db_session_factory):
    """学生对未选课课程的作业/课时实验反馈不出现在 recent_feedback 中"""
    from app.models import (
        Assignment, Chapter, ExperimentRecord, ExperimentSubmission,
        JudgeQuestion, Lesson, NotebookTemplate, NotebookTemplateVersion, Submission,
    )

    g = _build_graph(db_session_factory)
    with db_session_factory() as db:
        # course_b 属于 teacher_b，学生未选课
        chapter_b = Chapter(course_id=g["course_b"].id, title="B 章")
        db.add(chapter_b)
        db.flush()
        lesson_b = Lesson(chapter_id=chapter_b.id, title="B 课实验")
        db.add(lesson_b)
        db.flush()
        a_b = Assignment(
            title="B 课作业", status="published", course_id=g["course_b"].id,
            due_at=NOW + timedelta(days=10),
        )
        db.add(a_b)
        db.flush()
        q_b = JudgeQuestion(assignment_id=a_b.id, title="B 题", function_name="fb", hidden_tests="")
        db.add(q_b)
        db.flush()
        db.add(Submission(
            question_id=q_b.id, student_id=g["student"].id, code="z",
            status="completed", grading_status="completed", score=70.0,
            finished_at=NOW - timedelta(minutes=20),
        ))
        tpl_b = NotebookTemplate(name="B 模板", status="published", owner_id=g["teacher_b"].id)
        db.add(tpl_b)
        db.flush()
        ver_b = NotebookTemplateVersion(
            template_id=tpl_b.id, version_number=1, sha256="c" * 64,
            cells=[], cell_order=[], notebook_metadata={}, published_by_id=g["teacher_b"].id,
        )
        db.add(ver_b)
        db.flush()
        record_b = ExperimentRecord(
            lesson_id=lesson_b.id, template_version_id=ver_b.id,
            student_id=g["student"].id, status="submitted",
            submitted_at=NOW - timedelta(minutes=15),
        )
        db.add(record_b)
        db.flush()
        db.add(ExperimentSubmission(
            record_id=record_b.id, attempt_number=1, client_request_id="b-1",
            cells_snapshot={}, submitted_at=NOW - timedelta(minutes=15),
            score=66.0, feedback="B 课反馈",
            reviewed_at=NOW - timedelta(minutes=10), reviewed_by_id=g["teacher_b"].id,
        ))
        db.commit()

    token, _ = login(client, "dash-student")
    body = client.get("/api/v1/dashboard/student", headers=auth_header(token)).json()
    titles = [f["title"] for f in body["recent_feedback"]]
    assert "B 课作业" not in titles
    assert "B 课实验 反馈" not in titles
    # 原有 enrolled 课程的反馈仍在
    assert any("决策树实验" in t for t in titles)


# ── 角色隔离 ───────────────────────────────────────────────────


def test_dashboard_role_isolation(client, db_session_factory):
    _build_graph(db_session_factory)
    student_token, _ = login(client, "dash-student")
    teacher_token, _ = login(client, "dash-teacher-a")

    assert (
        client.get("/api/v1/dashboard/teacher", headers=auth_header(student_token)).status_code
        == 403
    )
    assert (
        client.get("/api/v1/dashboard/student", headers=auth_header(teacher_token)).status_code
        == 403
    )


def test_recent_assignment_feedback_tracks_manual_revision_without_retiming_submission(client, db_session_factory):
    from sqlalchemy import select

    from app.models import JudgeQuestion, Submission
    from app.services.time_utils import as_utc, utc_now

    graph = _build_graph(db_session_factory)
    with db_session_factory() as db:
        old = db.scalar(select(Submission).join(JudgeQuestion)
                        .where(JudgeQuestion.assignment_id == graph["done"].id))
        old.finished_at = utc_now().replace(microsecond=0) - timedelta(days=10)
        old.result_revision = 1
        # Five newer submissions would normally push the old feedback off the dashboard.
        for days in range(1, 6):
            db.add(Submission(question_id=old.question_id, student_id=old.student_id, code="pass",
                              status="completed", grading_status="completed", score=75.0,
                              finished_at=utc_now() - timedelta(days=days)))
        old_id, finished = old.id, old.finished_at
        db.commit()
    student = auth_header(login(client, "dash-student")[0])
    teacher = auth_header(login(client, "dash-teacher-a")[0])

    def feedback():
        result = client.get("/api/v1/dashboard/student", headers=student)
        assert result.status_code == 200, result.text
        return result.json()["recent_feedback"]

    assert not any(row["kind"] == "assignment" and row["id"] == old_id for row in feedback())
    revised = client.patch(f"/api/v1/judge/submissions/{old_id}/manual-score", headers=teacher,
                           json={"score": 0, "reason": "Teacher review", "expected_result_revision": 1})
    assert revised.status_code == 200, revised.text
    row = feedback()[0]
    assert (row["kind"], row["id"], row["score"]) == ("assignment", old_id, 0.0)
    with db_session_factory() as db:
        old = db.get(Submission, old_id)
        review_at = datetime.fromisoformat(old.result_details["manual_review"]["at"])
        assert as_utc(old.finished_at) == finished
    assert as_utc(datetime.fromisoformat(row["graded_at"])) == review_at
    assert row["feedback"] is None


def test_assignment_feedback_legacy_review_time_falls_back_to_judge_completion():
    from app.models import Submission
    from app.services.dashboard_service import _assignment_feedback_time

    for review in (None, {"required": True, "at": NOW.isoformat()}, {"score": 88}, {"score": 88, "at": "unknown"}):
        sub = Submission(finished_at=NOW - timedelta(days=1), result_details={"manual_review": review})
        assert _assignment_feedback_time(sub) == sub.finished_at


def test_student_resumes_recent_unfinished_reading_in_its_offering(client, db_session_factory):
    from app.models import Chapter, ExperimentRecord, Lesson, TeachingClass
    from app.models.teaching import CourseOffering

    graph = _build_graph(db_session_factory)
    course, student = graph['course_b'], graph['student']
    with db_session_factory() as db:
        offering = grant_teaching_fixture(db, course, [student.id])
        chapter = Chapter(course_id=course.id, title='Reading chapter')
        db.add(chapter)
        db.flush()
        lesson = Lesson(chapter_id=chapter.id, title='Reading lesson', status='published')
        db.add(lesson)
        notebook = db.get(ExperimentRecord, graph['record'].id)
        notebook.updated_at = NOW - timedelta(days=2)
        db.commit()
        lesson_id, offering_id = lesson.id, offering.id
        notebook_offering_id = notebook.offering_id

    token, _ = login(client, 'dash-student')
    headers = auth_header(token)
    progress_url = f'/api/v1/lessons/{lesson_id}/progress'
    assert client.post(f'{progress_url}/start', params={'offering_id': offering_id}, headers=headers).status_code == 200

    def resume(**scope):
        response = client.get('/api/v1/dashboard/student', params=scope, headers=headers)
        assert response.status_code == 200
        return response.json()['continue_learning']

    previous = resume(offering_id=notebook_offering_id)
    assert previous['kind'] == 'lesson_experiment'
    expected = f'/student/courses/{course.id}/lessons/{lesson_id}?offering_id={offering_id}'
    for scope in ({}, {'offering_id': offering_id}):
        card = resume(**scope)
        assert (card['title'], card['route']) == ('Reading lesson', expected)
        assert card['updated_at']

    # A genuinely more recent notebook remains the resume destination.
    with db_session_factory() as db:
        db.get(ExperimentRecord, graph['record'].id).updated_at = NOW + timedelta(hours=1)
        db.commit()
    assert resume()['route'] == previous['route']
    # An archived class is read-only even when the same student also has an open class.
    with db_session_factory() as db:
        klass_id = db.get(CourseOffering, notebook_offering_id).teaching_class_id
        db.get(TeachingClass, klass_id).status = 'archived'
        db.commit()
    assert resume()['route'] == expected
    assert resume(offering_id=notebook_offering_id) is None
    # Completing an ordinary lesson must not override the existing next-step UI.
    assert client.post(f'{progress_url}/complete', params={'offering_id': offering_id}, headers=headers).status_code == 200
    assert resume(offering_id=offering_id)['kind'] == 'course'


def test_student_resume_filters_unreachable_lessons_before_choosing_latest(client, db_session_factory):
    from app.models import Chapter, Course, Lesson, LessonProgress

    teacher = create_user(db_session_factory, 'reading-teacher', 'teacher')
    student = create_user(db_session_factory, 'reading-student', 'student')
    peer = create_user(db_session_factory, 'reading-peer', 'student')
    with db_session_factory() as db:
        course = Course(title='Reading course', status='published', teacher_id=teacher.id)
        db.add(course)
        offering = grant_teaching_fixture(db, course, [student.id, peer.id])
        chapter = Chapter(course_id=course.id, title='Reading chapter')
        db.add(chapter)
        db.flush()
        # A Notebook's detail page also records a visit before redirecting. Only its
        # experiment record can prove that the notebook is actually available.
        for i, (title, status, kind, who) in enumerate([
            ('Available article', 'published', 'markdown', student),
            ('Withdrawn article', 'draft', 'markdown', student),
            ('Undelivered notebook', 'published', 'notebook', student),
            ('Someone else’s recent video', 'published', 'video', peer),
        ]):
            lesson = Lesson(chapter_id=chapter.id, title=title, status=status, content_type=kind)
            db.add(lesson)
            db.flush()
            db.add(LessonProgress(offering_id=offering.id, scope_key=f'offering:{offering.id}',
                                  lesson_id=lesson.id, student_id=who.id, status='in_progress',
                                  last_accessed_at=NOW - timedelta(days=5-i)))
        db.commit()

    token, _ = login(client, student.username)
    response = client.get('/api/v1/dashboard/student', headers=auth_header(token))
    assert response.status_code == 200
    assert response.json()['continue_learning']['title'] == 'Available article'
