"""2026-10-28 业务逻辑审计修复（F01–F11 + B01）回归测试。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import uuid
from urllib.parse import parse_qs, urlsplit

from app.models import (
    AcademicTerm,
    Chapter,
    CodeGrade,
    Course,
    CourseOffering,
    CourseTeachingClass,
    Exam,
    ExamAnswer,
    ExamQuestion,
    ExamSubmission,
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    GradeOverride,
    LabAssessment,
    LabSubmission,
    Lesson,
    NotebookTemplate,
    NotebookTemplateVersion,
    OfferingExperiment,
    QuestionRubric,
    TeachingClass,
    User,
)
from app.services import gradebook_service, notification_service, offering_service
from tests.automated.conftest import (
    auth_header,
    create_user,
    grant_teaching_fixture,
    login,
    seed_basic_environment,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _make_exam_with_graded_answer(
    db,
    *,
    course,
    offering,
    student,
    teacher,
    show_score_after_grading: bool = False,
    graded_at: datetime | None = None,
    score_published_at: datetime | None = None,
):
    now = _utc_now()
    ts = graded_at or (now - timedelta(days=20))
    exam = Exam(
        course_id=course.id,
        offering_id=offering.id,
        title="期中测验",
        status="published",
        start_at=now - timedelta(days=30),
        end_at=now - timedelta(days=29),
        duration_minutes=60,
        show_score_after_grading=show_score_after_grading,
        score_published_at=score_published_at,
        created_by_id=teacher.id,
    )
    db.add(exam)
    db.flush()
    question = ExamQuestion(
        exam_id=exam.id,
        question_type="code",
        prompt="实现 PCA 主成分提取",
        correct_answer={"test_file": "def test_pca():\n    assert True\n"},
        hidden_tests="def test_pca():\n    assert True\n",
        points=100.0,
        order_index=0,
    )
    db.add(question)
    db.flush()
    rubric = QuestionRubric(
        exam_question_id=question.id,
        version=1,
        status="locked",
        source_hash="a" * 64,
        source_snapshot={"prompt": question.prompt},
        rubric_json={"criteria": []},
        model_name="deepseek-chat",
    )
    db.add(rubric)
    db.flush()
    sub = ExamSubmission(
        exam_id=exam.id,
        student_id=student.id,
        status="graded",
        started_at=now - timedelta(days=30),
        submitted_at=now - timedelta(days=30) + timedelta(minutes=30),
        graded_at=ts,
        score=85.0,
        grading_version_map={str(question.id): {"points": 100.0}},
    )
    db.add(sub)
    db.flush()
    ans = ExamAnswer(
        submission_id=sub.id,
        question_id=question.id,
        code_answer="def pca(x): return x",
        score=85.0,
        grading_status="completed",
        finished_at=ts,
    )
    db.add(ans)
    db.flush()
    grade = CodeGrade(
        exam_answer_id=ans.id,
        rubric_id=rubric.id,
        mode="active",
        status="succeeded",
        final_score_100=85.0,
        scaled_score=85.0,
        finished_at=ts,
    )
    db.add(grade)
    db.flush()
    override = GradeOverride(
        code_grade_id=grade.id,
        original_snapshot={"score": 80.0},
        replacement_snapshot={"score": 85.0},
        reason="补加步骤分",
        reviewer_id=teacher.id,
    )
    db.add(override)
    db.flush()
    return exam, sub, ans, grade


def test_f01_exam_score_hidden_across_notifications_appeals_and_dashboard(client, db_session_factory):
    teacher = create_user(db_session_factory, "f01_teacher", "teacher")
    student = create_user(db_session_factory, "f01_stu", "student")
    with db_session_factory() as db:
        course = Course(title="机器学习 F01", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        exam, _sub, ans, _grade = _make_exam_with_graded_answer(
            db,
            course=course,
            offering=offering,
            student=student,
            teacher=teacher,
            show_score_after_grading=False,
            graded_at=_utc_now() - timedelta(hours=2),
            score_published_at=None,
        )
        db.commit()
        exam_id, ans_id = exam.id, ans.id

    stu_token, _ = login(client, student.username)
    tea_token, _ = login(client, teacher.username)

    # 1. 成绩未公布时：学生通知不得出现考试 AI 评分/改分通知
    with db_session_factory() as db:
        stu_obj = db.get(User, student.id)
        notification_service.sync_student_notifications(db, stu_obj)
    notifs = client.get("/api/v1/notifications", headers=auth_header(stu_token)).json()["items"]
    assert not any("期中测验" in (n.get("title", "") + n.get("content", "")) for n in notifs)

    # 2. 成绩未公布时：学生首页最近反馈不得泄露考试分数
    dash = client.get("/api/v1/dashboard/student", headers=auth_header(stu_token)).json()
    assert not any(item.get("kind") == "exam" for item in dash.get("recent_feedback", []))

    # 3. 成绩未公布时：发起异议必须被 403 EXAM_SCORE_NOT_PUBLISHED 拦截
    res = client.post(
        "/api/v1/appeals",
        json={"target_kind": "exam_answer", "target_id": ans_id, "reason": "我认为本题步骤完整，申请复核本道编程题的详细扣分原因。"},
        headers=auth_header(stu_token),
    )
    assert res.status_code == 403, res.text
    assert res.json()["detail"]["code"] == "EXAM_SCORE_NOT_PUBLISHED"

    # 4. 教师公开成绩后：可以发起异议，通知/首页可见
    pub_res = client.patch(
        f"/api/v1/exams/{exam_id}",
        json={"show_score_after_grading": True},
        headers=auth_header(tea_token),
    )
    assert pub_res.status_code == 200, pub_res.text
    appeal_res = client.post(
        "/api/v1/appeals",
        json={"target_kind": "exam_answer", "target_id": ans_id, "reason": "公开成绩后发现扣分偏多，申请教师复核本题评分明细。"},
        headers=auth_header(stu_token),
    )
    assert appeal_res.status_code == 201, appeal_res.text
    assert appeal_res.json()["score_before"] == 85.0

    # 5. 若教师后续重新隐藏成绩，学生查看已有异议时 score_before/score_after 必须脱敏为 None
    hide_res = client.patch(
        f"/api/v1/exams/{exam_id}",
        json={"show_score_after_grading": False},
        headers=auth_header(tea_token),
    )
    assert hide_res.status_code == 200, hide_res.text
    mine = client.get("/api/v1/appeals/mine", headers=auth_header(stu_token)).json()["items"]
    assert len(mine) == 1
    assert mine[0]["score_before"] is None
    assert mine[0]["score_after"] is None


def test_f04_delayed_exam_score_publish_starts_appeal_window_from_publish_time(client, db_session_factory):
    teacher = create_user(db_session_factory, "f04_teacher", "teacher")
    student = create_user(db_session_factory, "f04_stu", "student")
    with db_session_factory() as db:
        course = Course(title="深度学习 F04", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        # 20 天前就已经评完分（远超默认 7 天异议期），但一直未公开成绩
        exam, _sub, ans, _grade = _make_exam_with_graded_answer(
            db,
            course=course,
            offering=offering,
            student=student,
            teacher=teacher,
            show_score_after_grading=False,
            graded_at=_utc_now() - timedelta(days=20),
            score_published_at=None,
        )
        db.commit()
        exam_id, ans_id = exam.id, ans.id

    tea_token, _ = login(client, teacher.username)
    stu_token, _ = login(client, student.username)

    # 教师今天公开成绩 → score_published_at 被记录为当前时间
    res = client.patch(
        f"/api/v1/exams/{exam_id}",
        json={"show_score_after_grading": True},
        headers=auth_header(tea_token),
    )
    assert res.status_code == 200, res.text

    # 学生立即发起异议必须成功，不应因为 graded_at 是 20 天前而被误判过期
    appeal_res = client.post(
        "/api/v1/appeals",
        json={"target_kind": "exam_answer", "target_id": ans_id, "reason": "成绩今天刚刚公开，我对扣分依据存在疑问，申请复核本题分数。"},
        headers=auth_header(stu_token),
    )
    assert appeal_res.status_code == 201, appeal_res.text


def test_f02_cannot_unpublish_or_archive_course_during_active_exam_of_another_teacher(
    client, db_session_factory
):
    owner = create_user(db_session_factory, "f02_owner", "teacher")
    other_teacher = create_user(db_session_factory, "f02_other_tea", "teacher")
    student = create_user(db_session_factory, "f02_stu", "student")
    now = _utc_now()
    with db_session_factory() as db:
        term = AcademicTerm(
            code="f02-term",
            name="2026秋",
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=90),
            status="active",
        )
        db.add(term)
        db.flush()
        course = Course(title="数据挖掘 F02", status="published", teacher_id=owner.id, academic_term_id=term.id)
        db.add(course)
        db.flush()
        klass = TeachingClass(academic_term_id=term.id, code="f02-c1", name="二班", status="active")
        db.add(klass)
        db.flush()
        db.add(CourseTeachingClass(course_id=course.id, teaching_class_id=klass.id))
        # 由另一位教师授课的班级正在开考
        other_offering = CourseOffering(
            course_id=course.id,
            academic_term_id=term.id,
            teaching_class_id=klass.id,
            teacher_id=other_teacher.id,
            status="active",
        )
        db.add(other_offering)
        db.flush()
        offering_service.enroll_student(db, other_offering, student.id, origin="manual")
        exam = Exam(
            course_id=course.id,
            offering_id=other_offering.id,
            title="随堂测验",
            status="published",
            start_at=now - timedelta(minutes=10),
            end_at=now + timedelta(minutes=50),
            duration_minutes=60,
            created_by_id=other_teacher.id,
        )
        db.add(exam)
        db.flush()
        db.add(
            ExamSubmission(
                exam_id=exam.id,
                student_id=student.id,
                status="started",
                started_at=now - timedelta(minutes=5),
            )
        )
        db.commit()
        course_id = course.id

    owner_token, _ = login(client, owner.username)
    # 撤回为草稿：被 409 COURSE_HAS_ACTIVE_EXAMS 拒绝
    res_draft = client.patch(
        f"/api/v1/courses/{course_id}",
        json={"status": "draft"},
        headers=auth_header(owner_token),
    )
    assert res_draft.status_code == 409
    assert res_draft.json()["detail"]["code"] == "COURSE_HAS_ACTIVE_EXAMS"

    # 归档：同样被 409 COURSE_HAS_ACTIVE_EXAMS 拒绝
    res_arch = client.patch(
        f"/api/v1/courses/{course_id}",
        json={"status": "archived"},
        headers=auth_header(owner_token),
    )
    assert res_arch.status_code == 409
    assert res_arch.json()["detail"]["code"] == "COURSE_HAS_ACTIVE_EXAMS"


def test_f03_direct_lesson_endpoint_loads_lesson_beyond_first_page(client, db_session_factory):
    teacher = create_user(db_session_factory, "f03_tea", "teacher")
    student = create_user(db_session_factory, "f03_stu", "student")
    with db_session_factory() as db:
        course = Course(title="长章节课程 F03", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        grant_teaching_fixture(db, course, student_ids=[student.id])
        target_lesson_id = None
        for idx in range(25):
            ch = Chapter(course_id=course.id, title=f"第{idx + 1}章", order_index=idx)
            db.add(ch)
            db.flush()
            ls = Lesson(
                chapter_id=ch.id,
                title=f"课时 {idx + 1}",
                content_type="markdown",
                content=f"# 第{idx + 1}课内容",
                order_index=0,
                status="published",
            )
            db.add(ls)
            db.flush()
            if idx == 24:
                target_lesson_id = ls.id
        db.commit()
        course_id = course.id

    stu_token, _ = login(client, student.username)
    p1 = client.get(f"/api/v1/courses/{course_id}/chapters?page=1&page_size=20", headers=auth_header(stu_token)).json()
    p2 = client.get(f"/api/v1/courses/{course_id}/chapters?page=2&page_size=20", headers=auth_header(stu_token)).json()
    assert p1["total"] == 25 and len(p1["items"]) == 20 and len(p2["items"]) == 5

    # 单课时直读接口可直接定位第 25 章的课时
    direct = client.get(f"/api/v1/lessons/{target_lesson_id}", headers=auth_header(stu_token))
    assert direct.status_code == 200
    assert direct.json()["id"] == target_lesson_id
    assert direct.json()["title"] == "课时 25"


def test_f05_block_role_change_with_active_enrollment_and_keep_gradebook_roster(client, db_session_factory):
    admin = create_user(db_session_factory, "f05_admin", "admin")
    teacher = create_user(db_session_factory, "f05_tea", "teacher")
    student = create_user(db_session_factory, "f05_stu", "student")
    with db_session_factory() as db:
        course = Course(title="数据结构 F05", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        db.commit()
        offering_id = offering.id

    admin_token, _ = login(client, admin.username)
    res = client.patch(
        f"/api/v1/users/{student.id}",
        json={"role": "teacher"},
        headers=auth_header(admin_token),
    )
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "STUDENT_HAS_ACTIVE_ENROLLMENTS"

    # 即使历史数据里已存在非 student 角色的在籍选课人，成绩簿花名册也不得将其静默过滤丢失
    with db_session_factory() as db:
        u = db.get(User, student.id)
        u.role = "teacher"
        db.commit()
        roster = gradebook_service.roster(db, offering_id)
        assert any(row.id == student.id for row in roster)
        # require_student 正常返回不抛错，表示未因角色过滤而被误判移出班级
        gradebook_service.require_student(db, offering_id, student.id)


def test_f06_offering_freezes_initial_gradebook_config_from_course_template(client, db_session_factory):
    admin = create_user(db_session_factory, "f06_admin", "admin")
    teacher = create_user(db_session_factory, "f06_tea", "teacher")
    with db_session_factory() as db:
        term = AcademicTerm(
            code="f06-term",
            name="2026秋",
            start_date=date.today(),
            end_date=date.today() + timedelta(days=120),
            status="active",
        )
        db.add(term)
        db.flush()
        course = Course(
            title="算法 F06",
            status="published",
            teacher_id=teacher.id,
            academic_term_id=term.id,
            default_gradebook_config=[
                {"key": "regular", "title": "平时", "weight": 40},
                {"key": "final", "title": "期末", "weight": 60},
            ],
        )
        db.add(course)
        db.commit()
        course_id, term_id = course.id, term.id

    admin_token, _ = login(client, admin.username)
    def open_class(code, name):
        result = client.post(
            "/api/v1/offerings",
            json={"course_id": course_id, "academic_term_id": term_id, "teacher_id": teacher.id,
                  "code": code, "name": name},
            headers=auth_header(admin_token),
        )
        assert result.status_code == 201, result.text
        assert result.json()["teaching_class_id"] is None
        return result.json()["id"]

    first_id = open_class("ALG-F06-01", "算法一班")
    # 开班后再修改课程默认模板（平时 40/期末 60 -> 平时 10/期末 90）
    with db_session_factory() as db:
        course_obj = db.get(Course, course_id)
        course_obj.default_gradebook_config = [
            {"key": "regular", "title": "平时", "weight": 10},
            {"key": "final", "title": "期末", "weight": 90},
        ]
        db.commit()

    second_id = open_class("ALG-F06-02", "算法二班")
    with db_session_factory() as db:
        def weights(offering_id):
            return {item["key"]: item["weight"] for item in gradebook_service.book_config_for(db, offering_id)}

        assert weights(first_id) == {"regular": "40", "final": "60"}
        assert weights(second_id) == {"regular": "10", "final": "90"}


def test_f07_cross_term_retake_resolves_active_term_offering(db_session_factory):
    teacher = create_user(db_session_factory, "f07_tea", "teacher")
    student = create_user(db_session_factory, "f07_stu", "student")
    with db_session_factory() as db:
        old_term = AcademicTerm(
            code="f07-old",
            name="2025秋",
            start_date=date.today() - timedelta(days=300),
            end_date=date.today() - timedelta(days=180),
            status="closed",
        )
        cur_term = AcademicTerm(
            code="f07-cur",
            name="2026秋",
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() + timedelta(days=100),
            status="active",
        )
        db.add_all([old_term, cur_term])
        db.flush()
        course = Course(title="重修课程 F07", status="published", teacher_id=teacher.id, academic_term_id=cur_term.id)
        db.add(course)
        db.flush()
        old_cls = TeachingClass(academic_term_id=old_term.id, code="f07-c1", name="旧班", status="active")
        cur_cls = TeachingClass(academic_term_id=cur_term.id, code="f07-c2", name="新班", status="active")
        db.add_all([old_cls, cur_cls])
        db.flush()
        old_off = CourseOffering(
            course_id=course.id, academic_term_id=old_term.id, teaching_class_id=old_cls.id, teacher_id=teacher.id, status="active"
        )
        cur_off = CourseOffering(
            course_id=course.id, academic_term_id=cur_term.id, teaching_class_id=cur_cls.id, teacher_id=teacher.id, status="active"
        )
        db.add_all([old_off, cur_off])
        db.flush()
        offering_service.enroll_student(db, old_off, student.id, origin="manual")
        db.flush()
        offering_service.enroll_student(db, cur_off, student.id, origin="manual")
        db.commit()

        stu_user = db.get(User, student.id)
        # 不传 offering_id 时，应自动排除 closed 学期，唯一解析到当前活跃学期班级
        resolved = offering_service.resolve_student_offering(db, course.id, stu_user, None)
        assert resolved.id == cur_off.id
        # 显式传旧学期 offering_id 时仍可回查历史班级
        historical = offering_service.resolve_student_offering(db, course.id, stu_user, old_off.id, write=False)
        assert historical.id == old_off.id


def test_f09_teacher_dashboard_includes_module_experiment_and_lab_review(client, db_session_factory):
    teacher = create_user(db_session_factory, "f09_tea", "teacher")
    student = create_user(db_session_factory, "f09_stu", "student")
    with db_session_factory() as db:
        seed_basic_environment(db)
        course = Course(title="综合实验 F09", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        tpl = NotebookTemplate(name="独立模块模板", owner_id=teacher.id, status="published")
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id,
            version_number=1,
            sha256="b" * 64,
            cells=[{"id": "c1", "type": "code", "source": "x = 1", "order": 0}],
            cell_order=["c1"],
            published_by_id=teacher.id,
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        module = ExperimentModule(name="独立模块实验", status="published", owner_id=teacher.id, template_id=tpl.id)
        db.add(module)
        db.flush()
        assess = LabAssessment(
            entry_key=f"module:{module.id}",
            owner_id=teacher.id,
            version=1,
            status="published",
            config={"criteria": []},
            template_version_id=ver.id,
        )
        db.add(assess)
        db.flush()
        rec = ExperimentRecord(
            student_id=student.id,
            module_id=module.id,
            offering_id=offering.id,
            scope_key=f"offering:{offering.id}",
            template_version_id=ver.id,
            status="submitted",
        )
        db.add(rec)
        db.flush()
        # The ordinary submission is pending manual grading. A later Lab
        # submission for the same entry has explicitly requested review.
        ordinary = ExperimentSubmission(
            record_id=rec.id,
            attempt_number=1,
            cells_snapshot={"c1": "x = 0"},
            submitted_at=_utc_now(),
            client_request_id="req-f09-ordinary",
        )
        db.add(ordinary)
        exp_sub = ExperimentSubmission(
            record_id=rec.id,
            attempt_number=2,
            cells_snapshot={"c1": "x = 1"},
            submitted_at=_utc_now(),
            client_request_id="req-f09-1",
        )
        db.add(exp_sub)
        db.flush()
        db.add(
            LabSubmission(
                submission_id=exp_sub.id,
                assessment_id=assess.id,
                submission_hash="c" * 64,
                review_requested=True,
                review_reason="AI 复核触发",
            )
        )
        db.flush()
        expected = {"pending_grading": ordinary.id, "review_required": exp_sub.id}
        course_id, module_id = course.id, module.id
        db.commit()

    tea_token, _ = login(client, teacher.username)
    counts = client.get("/api/v1/dashboard/teacher/counts", headers=auth_header(tea_token)).json()
    dash = client.get("/api/v1/dashboard/teacher", headers=auth_header(tea_token)).json()

    assert counts["pending_review_count"] >= 1
    assert any(
        item["kind"] == "experiment_review" and "独立模块实验" in item["title"]
        for item in dash["work_items"]
    )
    recent = [row for row in dash["recent_submissions"] if row["kind"] == "experiment"]
    assert {row["status"]: row["id"] for row in recent} == expected
    assert {row["id"] for row in dash["recent_activity"]} == set(expected.values())
    assert all(row["course_id"] == course_id and row["entry_title"] == "独立模块实验" for row in recent)
    queue = [item for item in dash["work_items"] if item["kind"] == "experiment_review"]
    assert len(queue) == 2
    assert {item["status"] for item in queue} == set(expected)
    for item in queue:
        link = urlsplit(item["route"])
        assert link.path == "/teacher/submissions/unified"
        assert parse_qs(link.query) == {
            "kind": ["experiment"], "course_id": [str(course_id)],
            "entry_type": ["module"], "entry_id": [str(module_id)],
            "status": [item["status"]],
        }
        response = client.get(f"/api/v1/submissions/unified?{link.query}", headers=auth_header(tea_token))
        assert response.status_code == 200
        result = response.json()
        assert result["total"] == item["count"] == 1
        assert [(row["status"], row["id"]) for row in result["items"]] == [
            (item["status"], expected[item["status"]])
        ]


def test_f10_and_b01_idempotent_retry_after_deadline_and_offering_deadline_override(
    client, db_session_factory
):
    teacher = create_user(db_session_factory, "f10_tea", "teacher")
    student = create_user(db_session_factory, "f10_stu", "student")
    now = _utc_now()
    with db_session_factory() as db:
        seed_basic_environment(db)
        course = Course(title="聚类实验 F10/B01", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        ch = Chapter(course_id=course.id, title="第一章", order_index=0)
        db.add(ch)
        db.flush()
        # 共享课时 due_at 已经过期（2 天前）
        lesson = Lesson(
            chapter_id=ch.id,
            title="KMeans 实验",
            content_type="notebook",
            order_index=0,
            status="published",
            due_at=now - timedelta(days=2),
        )
        db.add(lesson)
        db.flush()
        tpl = NotebookTemplate(name="KMeans 模板", owner_id=teacher.id, status="published")
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id,
            version_number=1,
            sha256="d" * 64,
            cells=[{"id": "c1", "type": "code", "source": "x = 1", "order": 0, "student_editable": True}],
            cell_order=["c1"],
            published_by_id=teacher.id,
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        lesson.template_id = tpl.id
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        # B01：班级单独延期到 2 天后，应覆盖已过期的共享 due_at！
        delivery = OfferingExperiment(
            offering_id=offering.id,
            entry_kind="lesson",
            entry_id=lesson.id,
            template_version_id=ver.id,
            status="published",
            deadline=now + timedelta(days=2),
        )
        db.add(delivery)
        rec = ExperimentRecord(
            student_id=student.id,
            lesson_id=lesson.id,
            offering_id=offering.id,
            scope_key=f"offering:{offering.id}",
            template_version_id=ver.id,
            cells_sources={"c1": "x = 42"},
            status="started",
            record_revision=1,
        )
        db.add(rec)
        db.commit()
        rec_id, delivery_id = rec.id, delivery.id

    stu_token, _ = login(client, student.username)
    req_id = str(uuid.uuid4())

    # B01 验证：共享 due_at 已过，但班级 deadline 延期至未来 → 允许提交
    first = client.post(
        f"/api/v1/experiments/records/{rec_id}/submit",
        json={"client_request_id": req_id, "expected_record_revision": 1},
        headers=auth_header(stu_token),
    )
    assert first.status_code == 201, first.text
    sub_id = first.json()["id"]

    # 现在把班级截止时间调到过去（模拟网络重试发生在截止之后）
    with db_session_factory() as db:
        d = db.get(OfferingExperiment, delivery_id)
        d.deadline = now - timedelta(minutes=5)
        db.commit()

    # F10 验证：携带同一个 client_request_id 重试，必须幂等返回原提交回执，而不是 409 截止错误
    retry = client.post(
        f"/api/v1/experiments/records/{rec_id}/submit",
        json={"client_request_id": req_id, "expected_record_revision": 1},
        headers=auth_header(stu_token),
    )
    assert retry.status_code == 201, retry.text
    assert retry.json()["id"] == sub_id

    # 换一个新的 client_request_id 在截止后提交：应被 409 拒绝
    late = client.post(
        f"/api/v1/experiments/records/{rec_id}/submit",
        json={"client_request_id": str(uuid.uuid4()), "expected_record_revision": 1},
        headers=auth_header(stu_token),
    )
    assert late.status_code == 409
