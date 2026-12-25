"""UX 逐界面体验补充报告（16 项）后端回归测试。"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.exams import _tests_counts_from_details
from app.api.judge import _diagnostic_of
from app.models import (
    AcademicTerm,
    Assignment,
    AuditEvent,
    CodeGrade,
    Course,
    CourseOffering,
    GradeAppeal,
    JudgeGradingVersion,
    JudgeQuestion,
    NotebookTemplate,
    OfferingEnrollment,
    QuestionRubric,
    Submission,
)
from app.models.practice import PracticeSubmission
from app.services import gradebook_service, offering_service, practice_stats_service, studio_service
from app.services.import_policy import diagnose_syntax_error
from app.services.student_ai_results import build_student_grading_breakdown
from practice_test_support import as_admin, as_student, as_teacher, create_and_publish


def test_item2_audit_events_explicit_utc_and_stable_desc(client, db_session_factory):
    """Item 2: 审计日志返回显式 UTC 时间，按 (created_at DESC, id DESC) 稳定排序。"""
    admin_user, headers = as_admin(client, db_session_factory)
    base = datetime(2026, 12, 23, 8, 10, 0, tzinfo=timezone.utc)
    with db_session_factory.begin() as db:
        # 故意让较大 ID 拥有较早时间，验证 time_desc 按 created_at 倒序而非按 ID 倒序
        db.add_all([
            AuditEvent(actor_id=admin_user.id, action="appeal.created", target_type="grade_appeal",
                       target_id="1", created_at=base + timedelta(minutes=4, seconds=19)),
            AuditEvent(actor_id=admin_user.id, action="appeal.created", target_type="grade_appeal",
                       target_id="2", created_at=base + timedelta(seconds=16)),
            AuditEvent(actor_id=admin_user.id, action="appeal.created", target_type="grade_appeal",
                       target_id="3", created_at=base + timedelta(seconds=35)),
        ])
    res = client.get("/api/v1/admin/audit-events", params={"sort": "time_desc", "action": "appeal.created"}, headers=headers)
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert [it["target_id"] for it in items[:3]] == ["1", "3", "2"]
    assert all(it["created_at"].endswith("+00:00") or it["created_at"].endswith("Z") for it in items[:3])


def test_item3_and_13_data_v1_group_normalization_and_exam_counts():
    """Items 3 & 13: data_v1 扁平字段正确归一化，不再出现 0/0 或空白分子，并剔除内部 cases 明细。"""
    cg = SimpleNamespace(
        ai_result={"algorithm": {"items": []}, "code_quality": {"items": []}, "student_feedback": {}},
        deterministic_details={
            "grading_version_id": 42,
            "groups": [
                {
                    "id": "F1", "dimension": "F", "max_score": 60.0,
                    "passed": 6, "failed": 0, "platform_errors": [],
                    "earned": 60.0, "case_total": 6, "cases": [{"secret": "hidden"}],
                },
                {
                    "id": "R1", "dimension": "R", "max_score": 10.0,
                    "passed": 2, "failed": 0, "platform_errors": [],
                    "earned": 10.0, "case_total": 2,
                },
            ],
        },
        functional_score=60.0, algorithm_score=20.0, robustness_score=10.0, quality_score=10.0,
        raw_total=100.0, score_cap=None, final_score_100=100.0, scaled_score=None,
        result_revision=2,
    )
    breakdown = build_student_grading_breakdown(cg)
    assert breakdown["grading_version_id"] == 42
    assert breakdown["result_revision"] == 2
    assert breakdown["test_groups"][0]["score"] == 60.0
    assert breakdown["test_groups"][0]["max_score"] == 60.0
    assert breakdown["test_groups"][0]["counts"] == {"passed": 6, "failed": 0, "errors": 0, "skipped": 0}
    assert breakdown["test_groups"][0]["has_counts"] is True
    assert "cases" not in breakdown["test_groups"][0]
    assert breakdown["test_groups"][1]["score"] == 10.0
    assert breakdown["test_groups"][1]["counts"]["passed"] == 2

    passed, total = _tests_counts_from_details(cg.deterministic_details)
    assert (passed, total) == (8, 8)
    assert _tests_counts_from_details({"groups": [{"id": "F1", "max_score": 60}]}) == (None, None)


@pytest.mark.parametrize("missing", [
    {"counts": {}}, {"case_total": 4}, {"platform_errors": []}, {"passed": 0, "failed": 0},
    {"passed": 3, "case_total": 2}, {"passed": "unknown"}, {"counts": {"passed": None}},
])
def test_incomplete_counts_do_not_become_real_zero_or_partial_totals(missing):
    details = {"groups": [{"passed": 4, "failed": 0, "case_total": 4}, missing]}
    assert _tests_counts_from_details(details) == (None, None)
    from app.services.student_ai_results import _safe_test_groups
    assert _safe_test_groups(details)[1]["counts"] is None
    assert _tests_counts_from_details({"groups": [{"passed": 0, "failed": 4}]}) == (0, 4)


def test_item4_formal_appeals_exclude_practice_and_practice_adjust_works(client, db_session_factory):
    """Item 4: 正式成绩异议列表与处理入口严格排除自主练习；练习复核改分携带版本号可正常生效。"""
    _, admin_headers = as_admin(client, db_session_factory)
    student, student_headers = as_student(client, db_session_factory)
    problem, version = create_and_publish(client, admin_headers, title="自主练习边界回归题")
    with db_session_factory.begin() as db:
        rubric = QuestionRubric(
            practice_problem_id=problem["id"], version=1, status="locked",
            source_hash="ux4-hash", source_snapshot={},
            rubric_json={"dimensions": []}, model_name="test-model",
        )
        db.add(rubric)
        db.flush()
        ps = PracticeSubmission(
            problem_id=problem["id"], student_id=student.id, code="def solution(x): return x",
            client_request_id="ux4-req-1", request_digest="ux4-dig-1",
            grading_version_id=version["grading_version_id"], grading_mode="ai",
            grading_status="completed", counted_for_rank=True, score=75.0,
            tests_passed=0, tests_total=4,
            result_details={"groups": [
                {"id": "F", "counts": {"passed": 0, "failed": 4}},
                {"id": "R", "counts": {}},
                {"id": "X", "passed": 0, "failed": 0, "platform_errors": ["隐藏用例标识及内部路径"]},
            ]},
        )
        db.add(ps)
        db.flush()
        cg = CodeGrade(
            practice_submission_id=ps.id, rubric_id=rubric.id, mode="active", status="completed",
            functional_score=60.0, robustness_score=10.0, algorithm_score=3.0, quality_score=2.0,
            raw_total=75.0, final_score_100=75.0, result_revision=1,
        )
        db.add(cg)
        db.flush()
        ps.code_grade_id = cg.id
        appeal = GradeAppeal(
            target_kind="practice_submission", target_id=ps.id, student_id=student.id,
            code_grade_id=cg.id, result_revision_snapshot=1, score_before=75.0,
            reason="请求复核算法维度评分", status="pending",
            visible_at=datetime.now(timezone.utc),
        )
        db.add(appeal)
        db.flush()
        appeal_id = appeal.id
        submission_id = ps.id

    evidence = client.get(f"/api/v1/practice/submissions/{submission_id}", headers=student_headers)
    assert evidence.status_code == 200, evidence.text
    assert "隐藏用例标识及内部路径" not in evidence.text
    groups = evidence.json()["deterministic"]["groups"]
    assert (groups[0]["passed"], groups[0]["total"]) == (0, 4)
    assert groups[1]["passed"] is None and groups[1]["status"] == "unknown"
    assert groups[2]["status"] == "error"

    # 1. 管理员访问正式成绩异议列表，不得包含自主练习异议
    formal = client.get("/api/v1/appeals", params={"status_group": "pending"}, headers=admin_headers)
    assert formal.status_code == 200, formal.text
    assert all(it["target_kind"] != "practice_submission" for it in formal.json()["items"])

    # 2. 显式按 kind=practice_submission 查正式异议返回 422 边界错误
    bad_kind = client.get("/api/v1/appeals", params={"kind": "practice_submission"}, headers=admin_headers)
    assert bad_kind.status_code == 422
    assert bad_kind.json()["detail"]["code"] == "PRACTICE_APPEAL_USE_PRACTICE_REVIEW"

    # 3. 通过正式异议处理端点处理自主练习返回 409 拒绝
    bad_handle = client.post(
        f"/api/v1/appeals/{appeal_id}/handle",
        json={"action": "uphold", "comment": "尝试跨入口处理"},
        headers=admin_headers,
    )
    assert bad_handle.status_code == 409
    assert bad_handle.json()["detail"]["code"] == "PRACTICE_APPEAL_USE_PRACTICE_REVIEW"

    # 4. 练习复核列表返回 result_revision_snapshot，并支持 adjust 改分
    practice_list = client.get("/api/v1/admin/practice/appeals", params={"status": "pending"}, headers=admin_headers)
    assert practice_list.status_code == 200
    found = next(it for it in practice_list.json()["items"] if it["id"] == appeal_id)
    assert found["result_revision_snapshot"] == 1

    ok_adjust = client.post(
        f"/api/v1/admin/practice/appeals/{appeal_id}/handle",
        json={
            "action": "adjust", "score": 88.0,
            "comment": "算法逻辑清晰，复核调整为 88 分",
            "expected_result_revision": found["result_revision_snapshot"],
        },
        headers=admin_headers,
    )
    assert ok_adjust.status_code == 200, ok_adjust.text
    assert ok_adjust.json()["appeal"]["status"] == "adjusted"
    assert ok_adjust.json()["appeal"]["score_after"] == 88.0
    duplicate = client.post(
        f"/api/v1/admin/practice/appeals/{appeal_id}/handle",
        json={"action": "uphold", "comment": "不应重复处理"}, headers=admin_headers,
    )
    assert duplicate.status_code == 409
    with db_session_factory() as db:
        assert db.get(GradeAppeal, appeal_id).score_after == 88.0


def test_item15_syntax_error_diagnostic_on_zero_score_submission():
    """Item 15: 未闭合括号语法错误生成脱敏行/列定位，不暴露任何隐藏测试信息。"""
    bad_code = "def selection_sort(arr):\n    return (arr\n"
    diag = diagnose_syntax_error(bad_code)
    assert diag is not None
    assert diag.code == "SYNTAX_ERROR"
    assert "第 2 行" in diag.message
    assert "括号" in diag.message and "return" not in diag.message

    fake_sub = SimpleNamespace(
        code=bad_code, grading_status="completed", score=0.0, result_details={},
    )
    fallback = _diagnostic_of(fake_sub)
    assert fallback is not None
    assert fallback.code == "SYNTAX_ERROR"
    assert "第 2 行" in fallback.message


def test_item16_practice_badge_progress_includes_ai_and_deterministic_distinct_problems(
    client, db_session_factory,
):
    """Item 16: /practice/me 与成长记录徽章进度均统一统计普通判题与 AI 综合判题的去重通过题数。"""
    _, admin_headers = as_admin(client, db_session_factory)
    student, student_headers = as_student(client, db_session_factory)
    p_det, v_det = create_and_publish(client, admin_headers, title="普通判题通过题")
    p_ai, _ = create_and_publish(client, admin_headers, title="AI 综合判题通过题")

    with db_session_factory.begin() as db:
        ai_ver = JudgeGradingVersion(
            practice_problem_id=p_ai["id"], version=2, status="active",
            grading_mode_snapshot="active", entry_function="solution",
            payload={"schema_version": 2, "entry_function": "solution",
                     "execution_model": "isolated_case_v2", "binary_cases": [], "groups": []},
            source_digest="ux16-ai-digest",
            spec_digest="ux16-ai-spec",
        )
        db.add(ai_ver)
        db.flush()
        now = datetime.now(timezone.utc)
        db.add_all([
            PracticeSubmission(
                problem_id=p_det["id"], student_id=student.id, code="def solution(x): return x",
                client_request_id="ux16-det-1", request_digest="ux16-det-1",
                grading_version_id=v_det["grading_version_id"], grading_mode="deterministic",
                grading_status="completed", counted_for_rank=True, score=100.0,
                created_at=now, finished_at=now,
            ),
            PracticeSubmission(
                problem_id=p_ai["id"], student_id=student.id, code="def solution(x): return x",
                client_request_id="ux16-ai-1", request_digest="ux16-ai-1",
                grading_version_id=ai_ver.id, grading_mode="ai",
                grading_status="completed", counted_for_rank=True, score=92.0,
                created_at=now, finished_at=now,
            ),
        ])

    with db_session_factory.begin() as db:
        stats = practice_stats_service.recompute_student_stats(db, student_id=student.id)
        assert stats["solved_count"] == 2

    mine = client.get("/api/v1/practice/me", headers=student_headers).json()["summary"]
    overview = client.get("/api/v1/practice/social/me/overview", headers=student_headers).json()
    assert mine["solved_count"] == 2
    assert mine["ranked_solved_count"] == 2
    assert overview["summary"]["solved_count"] == 2
    badge_50 = next(b for b in overview["badges"] if b["key"] == "solved_50")
    assert badge_50["progress"] == 2


def test_item6_and_10_gradebook_unsaved_flag_and_pending_offering_message(db_session_factory):
    """Items 6 & 10: 未持久化成绩簿返回 config_saved=False；待确认教学班写保护文案区分于归档/关闭。"""
    from conftest import create_user
    admin = create_user(db_session_factory, "ux610-admin", "admin")
    teacher = create_user(db_session_factory, "ux610-teacher", "teacher")
    with db_session_factory.begin() as db:
        term = AcademicTerm(
            code="2026-UX-PLAN", name="2026 计划中测试学期", status="planned",
            start_date=datetime(2026, 9, 1, tzinfo=timezone.utc).date(),
            end_date=datetime(2027, 1, 15, tzinfo=timezone.utc).date(),
        )
        db.add(term)
        db.flush()
        course = Course(title="UX 成绩簿与待确认回归课", teacher_id=teacher.id, status="published")
        db.add(course)
        db.flush()
        active_off = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=teacher.id,
            code="UX-ACT-1", name="活跃测试班", status="active",
        )
        pending_off = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=teacher.id,
            code="UX-PEND-1", name="待确认测试班", status="pending_assignment",
        )
        db.add_all([active_off, pending_off])
        db.flush()
        active_id, pending_id = active_off.id, pending_off.id

    with db_session_factory() as db:
        book_data = gradebook_service.read_book(db, active_id, teacher)
        assert book_data["revision"] == 0
        assert book_data["config_saved"] is False

        with pytest.raises(HTTPException) as exc:
            offering_service.require_offering(db, pending_id, admin, write=True)
        assert exc.value.status_code == 409
        assert "待确认" in exc.value.detail["message"]


def test_item7_sample_run_empty_code_returns_compile_error(client, db_session_factory):
    """Item 7: 公开样例试跑提交空白代码时直接返回 compile_error + empty_code，不返回裸 runtime_error。"""
    teacher, headers = as_teacher(client, db_session_factory, username="ux7-teacher")
    with db_session_factory.begin() as db:
        course = Course(title="UX7 试跑课程", teacher_id=teacher.id, status="draft")
        db.add(course)
        db.flush()
        assignment = Assignment(course_id=course.id, title="UX7 草稿作业", status="draft")
        db.add(assignment)
        db.flush()
        q = JudgeQuestion(
            assignment_id=assignment.id, title="两数之和", description="desc",
            function_name="solution", public_cases=[{"args": [1, 2], "expected": 3}],
            hidden_tests="assert solution(1, 2) == 3",
        )
        db.add(q)
        db.flush()
        qid = q.id

    res = client.post(
        f"/api/v1/judge/questions/{qid}/sample-run",
        json={"question_id": qid, "code": "   \n  "},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "compile_error"
    assert body["error_category"] == "empty_code"
    assert body["error_message"]


def test_item8_studio_missing_packages_detected(db_session_factory, monkeypatch):
    """Item 8: 草稿代码引用了当前环境未安装的第三方库（如 sklearn）时返回 missing_packages。"""
    from conftest import create_user
    teacher = create_user(db_session_factory, "ux8-teacher", "teacher")
    monkeypatch.setattr(
        "app.services.environment_service.installed_imports_for_version",
        lambda db, env_id: ["numpy", "pandas"],
    )
    tpl = NotebookTemplate(
        name="鸢尾花分类模板", owner_id=teacher.id,
        draft_environment_version_id=1,
        draft_import_policy_mode="restricted",
        draft_allowed_imports=["numpy"],
        draft_cells=[
            {"type": "code", "source": "import numpy as np\nfrom sklearn.datasets import load_iris\n"},
            {"type": "markdown", "source": "import not_a_dependency"},
        ],
    )
    with db_session_factory() as db:
        missing = studio_service._draft_missing_packages(db, tpl, tpl.draft_cells)
    assert missing == ["sklearn"]


def test_item9_course_context_flags_non_owner_lecturer_readonly(client, db_session_factory):
    """Item 9: 受邀教师能查看课程和管理班级，但不能编辑共享内容。"""
    owner, owner_headers = as_teacher(client, db_session_factory, username="ux9-owner")
    lecturer, lecturer_headers = as_teacher(client, db_session_factory, username="ux9-lecturer")
    with db_session_factory.begin() as db:
        term = AcademicTerm(
            code="2026-UX9", name="2026 UX9 学期", status="active",
            start_date=datetime(2026, 9, 1, tzinfo=timezone.utc).date(),
            end_date=datetime(2027, 1, 15, tzinfo=timezone.utc).date(),
        )
        db.add(term)
        db.flush()
        course = Course(title="共享课程#130模拟", teacher_id=owner.id, status="published")
        db.add(course)
        db.flush()
        db.add(CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=lecturer.id,
            code="UX9-OFF-1", name="协作授课班", status="active",
        ))
        course_id = course.id

    owner_res = client.get(f"/api/v1/courses/{course_id}", headers=owner_headers)
    assert owner_res.status_code == 200
    assert owner_res.json()["can_manage"] is True
    assert owner_res.json()["can_write"] is True
    assert owner_res.json()["read_only"] is False

    lec_res = client.get(f"/api/v1/courses/{course_id}", headers=lecturer_headers)
    assert lec_res.status_code == 200
    lec_data = lec_res.json()
    assert lec_data["can_manage"] is False
    assert lec_data["can_write"] is False
    assert lec_data["teacher_name"] == owner.real_name
    denied = client.patch(f"/api/v1/courses/{course_id}", json={"title": "试改共享课程"}, headers=lecturer_headers)
    assert denied.status_code == 403
    assert client.get(f"/api/v1/courses/{course_id}", headers=owner_headers).json()["title"] == "共享课程#130模拟"


def test_item14_student_feedback_deduplicates_attempts_per_question(client, db_session_factory):
    """Item 14: 学生 /dashboard/student 的 recent_feedback 同一编程题仅展示最新一条并标注总尝试次数。"""
    teacher, _ = as_teacher(client, db_session_factory, username="ux14-teacher")
    student, student_headers = as_student(client, db_session_factory, username="ux14-student")
    with db_session_factory.begin() as db:
        term = AcademicTerm(
            code="2026-UX14", name="2026 UX14 学期", status="active",
            start_date=datetime(2026, 9, 1, tzinfo=timezone.utc).date(),
            end_date=datetime(2027, 1, 15, tzinfo=timezone.utc).date(),
        )
        db.add(term)
        db.flush()
        course = Course(title="算法基础", teacher_id=teacher.id, status="published")
        db.add(course)
        db.flush()
        off = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=teacher.id,
            code="UX14-OFF", name="算法班", status="active",
        )
        db.add(off)
        db.flush()
        db.add(OfferingEnrollment(offering_id=off.id, student_id=student.id, status="active"))
        asgn = Assignment(course_id=course.id, offering_id=off.id, title="排序作业", status="published")
        db.add(asgn)
        db.flush()
        q = JudgeQuestion(
            assignment_id=asgn.id, title="选择排序", description="desc",
            function_name="selection_sort", public_cases=[],
            hidden_tests="assert selection_sort([2, 1]) == [1, 2]",
        )
        db.add(q)
        db.flush()
        base = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)
        s1 = Submission(
            question_id=q.id, student_id=student.id, code="bad1",
            status="wrong_answer", grading_status="completed", score=0.0,
            finished_at=base, created_at=base,
        )
        s2 = Submission(
            question_id=q.id, student_id=student.id, code="bad2",
            status="wrong_answer", grading_status="completed", score=0.0,
            finished_at=base + timedelta(minutes=2), created_at=base + timedelta(minutes=2),
        )
        s3 = Submission(
            question_id=q.id, student_id=student.id, code="good",
            status="accepted", grading_status="completed", score=100.0,
            finished_at=base + timedelta(minutes=5), created_at=base + timedelta(minutes=5),
        )
        db.add_all([s1, s2, s3])
        db.flush()
        latest_id = s3.id

    res = client.get("/api/v1/dashboard/student", headers=student_headers)
    assert res.status_code == 200, res.text
    feedbacks = [f for f in res.json()["recent_feedback"] if f["kind"] == "assignment"]
    assert len(feedbacks) == 1
    assert feedbacks[0]["id"] == latest_id
    assert feedbacks[0]["score"] == 100.0
    assert feedbacks[0]["question_title"] == "选择排序"
    assert feedbacks[0]["attempt_count"] == 3
