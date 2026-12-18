"""专题08/09/10：教师读模型契约。

覆盖：正式 AI 来源/shadow 隔离、教师提交详情与统一列表/工作台的绑定环境/规则、
待办去重与普通实验未评 vs 待复核拆分、offering_id 过滤与班级/课程背景、options、搜索上下文。
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import (
    AcademicTerm, Assignment, Chapter, CodeGrade, Course, EnvironmentProfile, EnvironmentVersion,
    Exam, ExperimentRecord, ExperimentSubmission, JudgeGradingVersion, JudgeQuestion, Lesson,
    NotebookTemplate, NotebookTemplateVersion, QuestionRubric, Submission, TeachingClass, User,
)
from conftest import auth_header, create_user, grant_teaching_fixture, login


def _world(db_session_factory):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    teacher = create_user(db_session_factory, "rm-teacher", "teacher", real_name="读模教师")
    other = create_user(db_session_factory, "rm-other-teacher", "teacher")
    student = create_user(db_session_factory, "rm-student", "student", real_name="窗口学生")
    with db_session_factory() as db:
        db.get(User, student.id).student_no = "2026999"
        course = Course(title="窗口课程", code="WIN-101", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        offering.code = "OFF-01"
        offering.name = "窗口 A 班"
        klass = db.get(TeachingClass, offering.teaching_class_id)
        klass.code = "CS-01"
        klass.name = "计科 2601"
        term = db.get(AcademicTerm, offering.academic_term_id)
        term.code = "2026-FALL"
        term.name = "2026 秋季"
        db.flush()

        profile = db.scalar(select(EnvironmentProfile).where(EnvironmentProfile.slug == "basic"))
        env_version = EnvironmentVersion(
            profile_id=profile.id, version_number=2, status="available",
            base_image_ref="python:3.12-slim", image_digest="sha256:" + "2" * 64,
            python_version="3.10.7", minimum_memory_mb=256, manifest_sha256="d" * 64,
            resolved_spec={
                "direct_python_packages": [
                    {"name": "numpy", "resolved_version": "1.26.4", "import_names": ["numpy"]},
                ],
                "system_packages": [],
            },
        )
        db.add(env_version)
        db.flush()

        # 同一教师名下的第二个教学班：同名/同课不同班，用于 offering_id 过滤与上下文辨识。
        course2 = Course(title="窗口第二课程", code="WIN-102", status="published", teacher_id=teacher.id)
        db.add(course2)
        db.flush()
        offering2 = grant_teaching_fixture(db, course2)
        offering2.code = "OFF-02"
        offering2.name = "窗口 B 班"
        db.flush()

        assignment = Assignment(
            course_id=course.id, offering_id=offering.id, title="窗口特征工程",
            status="published", due_at=None,
        )
        template_assignment = Assignment(
            course_id=course2.id, offering_id=offering2.id, title="窗口第二班作业",
            status="published", due_at=None,
        )
        db.add_all([assignment, template_assignment])
        db.flush()
        q1 = JudgeQuestion(
            assignment_id=assignment.id, title="窗口题", function_name="featurize",
            hidden_tests="def test_hidden(): assert featurize([]) == 0",
        )
        q2 = JudgeQuestion(
            assignment_id=template_assignment.id, title="模板题", function_name="clean",
            hidden_tests="",
        )
        db.add_all([q1, q2])
        db.flush()
        version = JudgeGradingVersion(
            judge_question_id=q1.id, version=2, status="active", execution_mode="data_v1",
            grading_mode_snapshot="legacy", entry_function="featurize",
            payload={
                "binary_cases": [{"id": "c1", "input": {}, "expected": {}}],
                "groups": [{"id": "g1", "cases": [{"id": "c2"}, {"id": "c3"}]}],
            },
            source_digest="a" * 64, spec_digest="b" * 64,
        )
        db.add(version)
        db.flush()
        rubric = QuestionRubric(
            judge_question_id=q1.id, version=1, status="locked",
            source_hash="r" * 64, source_snapshot={}, rubric_json={}, model_name="test",
        )
        db.add(rubric)
        db.flush()

        def add_submission(question, *, code, status="completed", grading_status="completed",
                           score=None, details=None, env_id=None, version_id=None, **extra):
            submission = Submission(
                question_id=question.id, student_id=student.id, code=code, status=status,
                grading_status=grading_status, score=score, result_details=details,
                environment_version_id=env_id or env_version.id, grading_version_id=version_id,
                **extra,
            )
            db.add(submission)
            db.flush()
            return submission

        sub_auto = add_submission(
            q1, code="pass-auto", score=88.0, version_id=version.id,
            tests_passed=3, tests_total=3,
        )
        sub_shadow = add_submission(q1, code="pass-shadow", score=70.0, version_id=None)
        sub_ai_review = add_submission(q1, code="needs-review", score=None, version_id=version.id)
        sub_ai_ok = add_submission(q1, code="ai-ok", score=91.0, version_id=version.id)
        sub_manual = add_submission(
            q1, code="manual-score", score=65.0, version_id=version.id,
            details={"manual_review": {"score": 65.0, "reason": "教师核定", "actor_id": teacher.id}},
        )
        sub_queue = add_submission(
            q1, code="queued-code", status="queued", grading_status="queued", score=None,
            version_id=None,
        )
        sub_unassigned = add_submission(
            q2, code="template-auto", score=60.0,
            env_id=db.scalar(select(EnvironmentVersion.id).where(
                EnvironmentVersion.profile_id == profile.id, EnvironmentVersion.version_number == 1)),
            version_id=None,
        )
        db.add_all([
            CodeGrade(submission_id=sub_shadow.id, rubric_id=rubric.id, mode="shadow",
                      status="completed", needs_teacher_review=True, final_score_100=99.0),
            CodeGrade(submission_id=sub_ai_review.id, rubric_id=rubric.id, mode="active",
                      status="completed", needs_teacher_review=True, final_score_100=55.0),
            CodeGrade(submission_id=sub_ai_ok.id, rubric_id=rubric.id, mode="active",
                      status="completed", needs_teacher_review=False, final_score_100=91.0),
            CodeGrade(submission_id=sub_manual.id, rubric_id=rubric.id, mode="active",
                      status="completed", needs_teacher_review=True, final_score_100=10.0),
        ])

        # 普通实验未评（待评分桶），带独立绑定环境与授课背景。
        chapter = Chapter(course_id=course.id, title="窗口章节")
        db.add(chapter)
        db.flush()
        lesson = Lesson(chapter_id=chapter.id, title="窗口 Notebook 实验", due_at=None)
        db.add(lesson)
        db.flush()
        template = NotebookTemplate(name="窗口实验模板", status="published", owner_id=teacher.id)
        db.add(template)
        db.flush()
        template_version = NotebookTemplateVersion(
            template_id=template.id, version_number=1, sha256="x" * 64, cells=[],
            cell_order=[], notebook_metadata={}, published_by_id=teacher.id,
            environment_version_id=env_version.id,
        )
        db.add(template_version)
        db.flush()
        record = ExperimentRecord(
            lesson_id=lesson.id, template_version_id=template_version.id,
            student_id=student.id, offering_id=offering.id,
            scope_key=f"offering:{offering.id}", status="submitted",
            environment_version_id=env_version.id, submitted_at=now,
        )
        db.add(record)
        db.flush()
        exp_submission = ExperimentSubmission(
            record_id=record.id, attempt_number=1, client_request_id="rm-exp-1",
            cells_snapshot={}, submitted_at=now,
        )
        db.add(exp_submission)

        exam = Exam(
            course_id=course.id, offering_id=offering.id, title="窗口期中考试",
            status="published", start_at=now + timedelta(days=1),
            end_at=now + timedelta(days=1, hours=1),
        )
        db.add(exam)
        db.commit()
        return {
            "teacher": teacher, "other": other, "student": student,
            "course": course, "offering": offering, "env_version": env_version,
            "version": version, "rubric": rubric,
            "assignment": assignment, "template_assignment": template_assignment,
            "q1": q1, "q2": q2, "sub_auto": sub_auto, "sub_shadow": sub_shadow,
            "sub_ai_review": sub_ai_review, "sub_ai_ok": sub_ai_ok,
            "sub_manual": sub_manual, "sub_queue": sub_queue,
            "sub_unassigned": sub_unassigned, "offering2": offering2,
            "course2": course2, "exp_submission": exp_submission,
            "exam": exam,
        }


def _unified(client, headers, **params):
    response = client.get(
        "/api/v1/submissions/unified", headers=headers,
        params={"page_size": 50, **params},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_unified_submissions_carry_source_context_and_safe_ai_fields(client, db_session_factory):
    g = _world(db_session_factory)
    headers = auth_header(login(client, "rm-teacher")[0])
    body = _unified(client, headers)
    rows = {(row["kind"], row["id"]): row for row in body["items"]}
    assert body["total"] == len(body["items"]) == 8, [
        (row["kind"], row["id"], row["status"]) for row in body["items"]
    ]
    assert body["summary"] == {"total": 8, "pending": 2, "graded": 5, "review": 1, "failed": 0}

    auto_row = rows[("assignment", g["sub_auto"].id)]
    assert auto_row["status"] == "graded" and auto_row["grading_source"] == "auto"
    assert auto_row["grading_source_label"] == "自动判题完成"
    assert auto_row["route"] == f"/teacher/judge-submissions/{g['sub_auto'].id}"
    assert auto_row["offering_id"] == g["offering"].id
    assert auto_row["offering_code"] == "OFF-01"
    assert auto_row["offering_name"] == "窗口 A 班"
    assert auto_row["class_name"] == "计科 2601"
    assert auto_row["term_name"] == "2026 秋季"
    assert auto_row["course_title"] == "窗口课程" and auto_row["course_code"] == "WIN-101"
    assert auto_row["environment_version_id"] == g["env_version"].id
    assert auto_row["environment_version_number"] == 2
    assert auto_row["python_version"] == "3.10.7"
    assert auto_row["language"] == "python"
    assert auto_row["runtime_label"] == "Python 3.10.7"
    assert auto_row["grading_version_id"] == g["version"].id
    assert auto_row["grading_version_number"] == 2
    assert auto_row["grading_version_status"] == "active"
    assert auto_row["grading_rule"]["group_count"] == 1
    assert auto_row["grading_rule"]["case_count"] == 3
    assert auto_row["grading_rule"]["entry_function"] == "featurize"

    # shadow 不参与正式来源、不参与 ai_score；旧记录没绑规则时不猜版本。
    shadow_row = rows[("assignment", g["sub_shadow"].id)]
    assert shadow_row["status"] == "graded" and shadow_row["grading_source"] == "auto"
    assert shadow_row["ai_score"] is None
    assert shadow_row["grading_version_id"] is None and shadow_row["grading_rule"] is None

    review_row = rows[("assignment", g["sub_ai_review"].id)]
    assert review_row["status"] == "review_required"
    assert review_row["grading_source"] == "pending"
    assert review_row["ai_score"] == 55.0  # 仅正式 active AI 的建议分

    ai_row = rows[("assignment", g["sub_ai_ok"].id)]
    assert ai_row["status"] == "graded" and ai_row["grading_source"] == "ai" and ai_row["ai_score"] == 91.0

    manual_row = rows[("assignment", g["sub_manual"].id)]
    assert manual_row["status"] == "graded" and manual_row["grading_source"] == "manual"

    queue_row = rows[("assignment", g["sub_queue"].id)]
    assert queue_row["status"] == "pending_grading" and queue_row["grading_source"] == "pending"

    exp_row = rows[("experiment", g["exp_submission"].id)]
    assert exp_row["status"] == "pending_grading" and exp_row["grading_source"] == "pending"
    assert exp_row["attempt_number"] == 1
    assert exp_row["entry_type"] == "lesson"
    assert exp_row["offering_id"] == g["offering"].id
    assert exp_row["offering_name"] == "窗口 A 班"
    assert exp_row["course_code"] == "WIN-101"
    assert exp_row["python_version"] == "3.10.7"
    assert exp_row["runtime_label"] == "Python 3.10.7"
    assert exp_row["route"] == f"/teacher/submissions/{g['exp_submission'].id}"

    # 同课教师的另一个教学班：带自己的班级背景，且默认 basic 环境按实际 v1 展示。
    other_offering_row = rows[("assignment", g["sub_unassigned"].id)]
    assert other_offering_row["offering_id"] == g["offering2"].id
    assert other_offering_row["offering_code"] == "OFF-02"
    assert other_offering_row["offering_name"] == "窗口 B 班"
    assert other_offering_row["course_id"] == g["course2"].id
    assert other_offering_row["course_title"] == "窗口第二课程"
    assert other_offering_row["environment_version_number"] == 1
    assert other_offering_row["python_version"] == "3.12"

    # offering_id 过滤 + status=pending 组合视图；summary 保持同范围（状态过滤前）。
    scoped = _unified(client, headers, offering_id=g["offering"].id)
    assert scoped["total"] == 7 and all(row["offering_id"] == g["offering"].id for row in scoped["items"])
    assert scoped["summary"]["total"] == 7
    assert _unified(client, headers, offering_id=999999)["total"] == 0

    pending = _unified(client, headers, status="pending")
    assert pending["total"] == pending["summary"]["pending"] + pending["summary"]["review"] == 3
    assert {row["status"] for row in pending["items"]} == {"pending_grading", "review_required"}
    assert pending["summary"] == body["summary"]

    # 其他教师看不到该课程提交。
    other = auth_header(login(client, "rm-other-teacher")[0])
    assert _unified(client, other)["total"] == 0


def test_options_expose_course_and_offering_context(client, db_session_factory):
    g = _world(db_session_factory)
    headers = auth_header(login(client, "rm-teacher")[0])
    response = client.get("/api/v1/submissions/unified/options", headers=headers)
    assert response.status_code == 200, response.text
    options = response.json()
    course_option = next(item for item in options["courses"] if item["id"] == g["course"].id)
    assert course_option["name"] == "窗口课程"
    assert course_option["code"] == "WIN-101"
    offering = next(item for item in options["offerings"] if item["id"] == g["offering"].id)
    assert offering == {
        "id": g["offering"].id, "name": "窗口 A 班", "code": "OFF-01", "kind": "offering",
        "course_id": g["course"].id, "course_title": "窗口课程",
        "term_name": "2026 秋季", "status": "active", "read_only": False,
    }
    assignment_entry = next(item for item in options["entries"] if item["id"] == g["assignment"].id)
    assert assignment_entry["course_id"] == g["course"].id
    assert assignment_entry["course_title"] == "窗口课程"


def test_teacher_submission_detail_and_student_projection(client, db_session_factory):
    g = _world(db_session_factory)
    teacher = auth_header(login(client, "rm-teacher")[0])
    student = auth_header(login(client, "rm-student")[0])

    detail = client.get(f"/api/v1/judge/submissions/{g['sub_auto'].id}/teacher", headers=teacher)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["grading_source"] == "auto" and body["grading_source_label"] == "自动判题完成"
    assert body["language"] == "python" and body["python_version"] == "3.10.7"
    assert body["runtime_label"] == "Python 3.10.7"
    assert body["environment_version_id"] == g["env_version"].id
    assert body["environment_version_number"] == 2
    assert body["environment_profile_id"] == g["env_version"].profile_id
    assert body["grading_version_id"] == g["version"].id
    assert body["grading_version_number"] == 2
    assert body["grading_version_status"] == "active"
    assert body["grading_execution_mode"] == "data_v1"
    assert body["grading_mode_snapshot"] == "legacy"
    assert body["grading_entry_function"] == "featurize"
    assert body["grading_rule"]["case_count"] == 3
    assert "stdout" in body and "stderr" in body and "result_details" in body
    assert body["tests_passed"] == 3 and body["tests_total"] == 3

    shadow_detail = client.get(f"/api/v1/judge/submissions/{g['sub_shadow'].id}/teacher", headers=teacher).json()
    assert shadow_detail["grading_source"] == "auto"
    assert shadow_detail["ai_score"] is None
    review_detail = client.get(f"/api/v1/judge/submissions/{g['sub_ai_review'].id}/teacher", headers=teacher).json()
    assert review_detail["grading_source"] == "pending"
    ai_detail = client.get(f"/api/v1/judge/submissions/{g['sub_ai_ok'].id}/teacher", headers=teacher).json()
    assert ai_detail["grading_source"] == "ai"
    manual_detail = client.get(f"/api/v1/judge/submissions/{g['sub_manual'].id}/teacher", headers=teacher).json()
    assert manual_detail["grading_source"] == "manual"

    # 学生白名单投影：无 stdout/stderr/私测内容，来源与教师判定一致（未终结/待复核保持 None）。
    for submission_id, expected in (
        (g["sub_auto"].id, "auto"), (g["sub_shadow"].id, "auto"),
        (g["sub_ai_ok"].id, "ai"), (g["sub_manual"].id, "manual"),
        (g["sub_ai_review"].id, None), (g["sub_queue"].id, None),
    ):
        response = client.get(f"/api/v1/judge/submissions/{submission_id}", headers=student)
        assert response.status_code == 200, response.text
        projection = response.json()
        assert projection["grading_source"] == expected
        assert "stdout" not in projection and "stderr" not in projection
        assert "test_hidden" not in response.text and "def test_hidden" not in response.text
        assert "result_details" not in projection


def test_teacher_dashboard_splits_pending_review_and_dedupes_business_records(client, db_session_factory):
    g = _world(db_session_factory)
    headers = auth_header(login(client, "rm-teacher")[0])
    counts_response = client.get("/api/v1/dashboard/teacher/counts", headers=headers)
    assert counts_response.status_code == 200, counts_response.text
    counts = counts_response.json()
    assert counts["pending_grading_count"] == 2  # 作业判题队列 1 + 普通实验未评 1
    assert counts["pending_review_count"] == 1   # 仅正式 active AI 待复核（shadow/manual/已完成不计）
    assert counts["pending_total_count"] == 3
    assert counts["pending_overlap_count"] == 0

    dashboard = client.get("/api/v1/dashboard/teacher", headers=headers).json()
    summary = dashboard["summary"]
    assert summary["pending_grading_count"] == counts["pending_grading_count"]
    assert summary["pending_review_count"] == counts["pending_review_count"]
    assert summary["pending_total_count"] == counts["pending_total_count"]
    assert summary["pending_overlap_count"] == counts["pending_overlap_count"]
    assert dashboard["counts"]["pending_grading_count"] == counts["pending_grading_count"]
    assert dashboard["counts"]["pending_review_count"] == counts["pending_review_count"]
    assert dashboard["counts"]["pending_total_count"] == counts["pending_total_count"]
    assert dashboard["counts"]["pending_breakdown"] == counts["pending_breakdown"]
    assert dashboard["pending_breakdown"] == counts["pending_breakdown"]

    breakdown = {item["key"]: item for item in dashboard["pending_breakdown"]}
    assert breakdown["experiment_pending"]["count"] == 1
    assert breakdown["experiment_review"]["count"] == 0
    assert breakdown["assignment_pending"]["count"] == 1
    assert breakdown["assignment_ai_review"]["count"] == 1
    assert breakdown["exam_ai_review"]["count"] == 0
    assert all(item["total"] == item["count"] for item in breakdown.values())
    assert breakdown["experiment_pending"]["route"] == "/teacher/submissions/unified?kind=experiment&status=pending_grading"
    assert breakdown["assignment_ai_review"]["route"] == "/teacher/submissions/unified?kind=assignment&status=review_required"
    # 每个分组入口的同过滤范围真实总数与分组计数一致。
    for key in ("experiment_pending", "assignment_pending", "assignment_ai_review"):
        item = breakdown[key]
        listed = _unified(client, headers, kind=item["kind"], status=item["status"])
        assert listed["total"] == item["total"] == item["count"]

    work_items = dashboard["work_items"]
    assert dashboard["work_items_total"] == len(work_items) == 3
    assert dashboard["work_items_truncated"] is False
    experiment_item = next(item for item in work_items if item["kind"] == "experiment_review")
    assert experiment_item["status"] == "pending_grading"
    assert experiment_item["task_type"] == "experiment"
    assert experiment_item["status_group"] == "pending_grading"
    assert experiment_item["total"] == 1
    assert experiment_item["filter"]["kind"] == "experiment"
    assert experiment_item["filter"]["status"] == "pending_grading"
    assert experiment_item["offering_id"] == g["offering"].id
    assert experiment_item["offering_title"] == "窗口 A 班"

    assignment_item = next(item for item in work_items if item["kind"] == "assignment_grading")
    assert assignment_item["task_type"] == "assignment"
    assert assignment_item["status_group"] == "pending_grading"
    assert assignment_item["total"] == 1
    assert assignment_item["filter"]["entry_id"] == g["assignment"].id
    assert assignment_item["offering_id"] == g["offering"].id
    listed = _unified(
        client, headers, kind="assignment", status="pending_grading",
        entry_id=assignment_item["filter"]["entry_id"],
    )
    assert listed["total"] == assignment_item["total"]

    ai_item = next(item for item in work_items if item["kind"] == "ai_review")
    assert ai_item["task_type"] == "assignment"
    assert ai_item["status_group"] == "review_required"
    assert ai_item["total"] == 1 and ai_item["count"] == 1
    assert ai_item["filter"]["target"] == "ai_grading"
    listed = _unified(client, headers, kind="assignment", status="review_required")
    assert listed["total"] == ai_item["total"]

    recent = {(row["kind"], row["id"]): row for row in dashboard["recent_submissions"]}
    auto_recent = recent[("assignment", g["sub_auto"].id)]
    assert auto_recent["grading_source"] == "auto"
    assert auto_recent["python_version"] == "3.10.7"
    assert auto_recent["runtime_label"] == "Python 3.10.7"
    assert auto_recent["grading_version_id"] == g["version"].id
    assert auto_recent["grading_version_number"] == 2
    assert auto_recent["grading_rule"]["case_count"] == 3
    assert auto_recent["offering_id"] == g["offering"].id
    assert auto_recent["offering_name"] == "窗口 A 班"
    assert auto_recent["offering_code"] == "OFF-01"
    assert auto_recent["class_name"] == "计科 2601"
    assert recent[("assignment", g["sub_shadow"].id)]["grading_source"] == "auto"
    assert recent[("assignment", g["sub_shadow"].id)]["ai_score"] is None
    assert recent[("assignment", g["sub_ai_ok"].id)]["grading_source"] == "ai"
    assert recent[("assignment", g["sub_manual"].id)]["grading_source"] == "manual"
    assert recent[("assignment", g["sub_ai_review"].id)]["status"] == "review_required"
    assert recent[("assignment", g["sub_ai_review"].id)]["grading_source"] == "pending"
    exp_recent = recent[("experiment", g["exp_submission"].id)]
    assert exp_recent["grading_source"] == "pending"
    assert exp_recent["attempt_number"] == 1
    assert exp_recent["python_version"] == "3.10.7"
    assert exp_recent["offering_name"] == "窗口 A 班"


def test_search_results_include_class_and_status_context(client, db_session_factory):
    g = _world(db_session_factory)
    headers = auth_header(login(client, "rm-teacher")[0])
    response = client.get("/api/v1/search", params={"q": "窗口"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    course = next(item for item in body["courses"] if item["id"] == g["course"].id)
    assert course["kind"] == "course" and course["status"] == "published"
    assert course["course_code"] == "WIN-101" and course["title"] == "窗口课程"

    assignment = next(item for item in body["assignments"] if item["id"] == g["assignment"].id)
    assert assignment["kind"] == "assignment" and assignment["status"] == "published"
    assert assignment["course_title"] == "窗口课程" and assignment["course_code"] == "WIN-101"
    assert assignment["offering_id"] == g["offering"].id
    assert assignment["offering_code"] == "OFF-01" and assignment["offering_name"] == "窗口 A 班"
    assert assignment["class_name"] == "计科 2601" and assignment["term_name"] == "2026 秋季"

    exam = next(item for item in body["exams"] if item["id"] == g["exam"].id)
    assert exam["kind"] == "exam" and exam["status"] == "published"
    assert exam["offering_id"] == g["offering"].id
    assert exam["offering_name"] == "窗口 A 班" and exam["class_name"] == "计科 2601"

    student = next(item for item in body["students"] if item["id"] == g["student"].id)
    assert student["kind"] == "student" and student["status"] == "active"
    assert student["offering_id"] == g["offering"].id
    assert student["offering_code"] == "OFF-01" and student["offering_name"] == "窗口 A 班"
    assert student["class_name"] == "计科 2601" and student["class_code"] == "CS-01"
    assert student["course_code"] == "WIN-101" and student["term_name"] == "2026 秋季"

    # 按学号前缀匹配提交：带状态/课程/班级上下文，仍受教师课程范围限制。
    submitted = client.get("/api/v1/search", params={"q": "2026999"}, headers=headers).json()
    assert submitted["submissions"]
    exp_item = next(item for item in submitted["submissions"] if item["route"].endswith(f"/submissions/{g['exp_submission'].id}"))
    assert exp_item["kind"] == "submission" and exp_item["status"] == "pending_grading"
    assert exp_item["offering_id"] == g["offering"].id and exp_item["offering_name"] == "窗口 A 班"
    auto_item = next(item for item in submitted["submissions"] if item["route"].endswith(f"/judge-submissions/{g['sub_auto'].id}"))
    assert auto_item["status"] == "graded" and auto_item["course_code"] == "WIN-101"
    assert auto_item["offering_name"] == "窗口 A 班"

    other = client.get("/api/v1/search", params={"q": "2026999"}, headers=auth_header(login(client, "rm-other-teacher")[0])).json()
    assert other["students"] == [] and other["submissions"] == []


def test_notification_list_has_real_pagination_read_at_and_class_context(client, db_session_factory):
    g = _world(db_session_factory)
    headers = auth_header(login(client, "rm-teacher")[0])
    published = []
    for scope, extra in (
        ("course", {"course_id": g["course"].id}),
        ("offering", {"offering_id": g["offering"].id}),
    ):
        response = client.post("/api/v1/announcements", headers=headers, json={
            "scope": scope, "title": f"通知分页-{scope}", "content": "测试通知上下文。", **extra,
        })
        assert response.status_code == 201, response.text
        published.append(response.json()["id"])

    first_page = client.get(
        "/api/v1/notifications", headers=headers, params={"page": 1, "page_size": 2},
    )
    assert first_page.status_code == 200, first_page.text
    page1 = first_page.json()
    assert page1["page"] == 1 and page1["page_size"] == 2
    assert page1["total"] == 5  # 3 个工作台待办 + 2 条公告
    assert page1["has_more"] is True and len(page1["items"]) == 2
    assert page1["unread_count"] == 5
    assert all(item["read_at"] is None and item["is_read"] is False for item in page1["items"])

    collected = []
    for page in (1, 2, 3):
        body = client.get(
            "/api/v1/notifications", headers=headers, params={"page": page, "page_size": 2},
        ).json()
        collected.extend(body["items"])
        assert body["total"] == 5
        assert body["has_more"] is (page < 3)
    assert len(collected) == 5 and len({item["id"] for item in collected}) == 5

    announcement_items = {
        item["entity_id"]: item for item in collected if item["type"] == "announcement"
    }
    assert set(announcement_items) == set(published)
    offering_notice = announcement_items[published[1]]
    assert offering_notice["course_id"] == g["course"].id
    assert offering_notice["course_title"] == "窗口课程"
    assert offering_notice["offering_id"] == g["offering"].id
    assert offering_notice["offering_name"] == "窗口 A 班"
    assert offering_notice["class_name"] == "计科 2601"
    course_notice = announcement_items[published[0]]
    assert course_notice["course_title"] == "窗口课程" and course_notice["offering_id"] is None

    ai_work = next(item for item in collected if item["type"] == "work" and item["entity_kind"] == "ai_review")
    assert ai_work["course_title"] == "窗口课程"
    assert ai_work["offering_id"] == g["offering"].id
    assert ai_work["offering_name"] == "窗口 A 班"
    assignment_work = next(
        item for item in collected if item["type"] == "work" and item["entity_kind"] == "assignment_grading"
    )
    assert assignment_work["offering_name"] == "窗口 A 班"
    assert assignment_work["class_name"] == "计科 2601"

    # 标记已读后 read_at 持久化并随列表返回；分页 total 不因已读改变。
    target_id = collected[0]["id"]
    assert client.post(f"/api/v1/notifications/{target_id}/read", headers=headers).status_code == 204
    after = client.get(
        "/api/v1/notifications", headers=headers, params={"page": 1, "page_size": 100},
    ).json()
    assert after["total"] == 5 and after["unread_count"] == 4
    marked = next(item for item in after["items"] if item["id"] == target_id)
    assert marked["is_read"] is True and marked["read_at"] is not None
    unread_only = client.get(
        "/api/v1/notifications", headers=headers,
        params={"unread_only": "true", "page": 1, "page_size": 2},
    ).json()
    assert unread_only["total"] == 4 and unread_only["unread_count"] == 4
    assert all(item["is_read"] is False for item in unread_only["items"])
