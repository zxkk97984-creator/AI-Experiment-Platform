"""考试重评状态转换、进行中可见性、成绩簿阻断与手工终评一致性回归测试。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import select

from app.models import (
    AuditEvent,
    CodeGrade,
    Course,
    Exam,
    ExamAnswer,
    ExamGrade,
    ExamQuestion,
    ExamSubmission,
    GradeAppeal,
    GradeOverride,
    JudgeGradingVersion,
    QuestionRubric,
)
from app.services.ai_grading_queue import claim_ai_grade, fail_ai_grade, finish_ai_grade
from app.services.gradebook_service import source_score
from app.worker.judge_worker import process_ai_grade
from conftest import auth_header, create_user, grant_teaching_fixture, login, seed_basic_environment
from test_ai_grade_terminal_state import _FakeAIClient, _REAL_RUBRIC, _ai_payload, _full_grade_payload

API = "/api/v1"
REASON = "老师您好，我对这道编程题的算法和代码质量维度评分有疑问，请复核并重新评分。"


def _seed_graded_exam_world(
    db,
    teacher,
    students: list,
    *,
    code_mode: str = "active",
    tag: str = "rg",
):
    """建已发布且已评分（graded）的双题考试（Q1 编程 50 分 + Q2 单选 50 分），绑定教学班。"""
    seed_basic_environment(db)
    now = datetime.now(timezone.utc)
    course = Course(title=f"C-{tag}", status="published", teacher_id=teacher.id)
    db.add(course)
    db.flush()
    exam = Exam(
        course_id=course.id,
        title=f"E-{tag}",
        status="published",
        duration_minutes=60,
        start_at=now - timedelta(hours=2),
        end_at=now - timedelta(hours=1),
        show_score_after_grading=True,
        score_published_at=now - timedelta(minutes=30),
        created_by_id=teacher.id,
    )
    db.add(exam)
    db.flush()
    q_code = ExamQuestion(
        exam_id=exam.id,
        question_type="code",
        prompt="实现 solve 函数",
        correct_answer={},
        points=50.0,
        order_index=0,
        grading_mode=code_mode,
        test_groups=[{"id": "F1", "dimension": "F", "max_score": 60, "tests": "x"}],
    )
    q_choice = ExamQuestion(
        exam_id=exam.id,
        question_type="single_choice",
        prompt="单选题 Q2",
        options={"A": "对", "B": "错"},
        correct_answer={"correct": ["A"]},
        points=50.0,
        order_index=1,
        grading_mode="legacy",
    )
    db.add_all([q_code, q_choice])
    db.flush()
    rubric = QuestionRubric(
        exam_question_id=q_code.id,
        version=1,
        status="locked",
        source_hash="a" * 64,
        source_snapshot={},
        rubric_json=_REAL_RUBRIC,
        model_name="fake",
        locked_at=now - timedelta(hours=3),
    )
    db.add(rubric)
    db.flush()
    version = JudgeGradingVersion(
        exam_question_id=q_code.id,
        version=1,
        status="active",
        execution_mode="data_v1",
        grading_mode_snapshot=code_mode,
        entry_function="solve",
        payload={
            "schema_version": 2,
            "execution_model": "isolated_case_v2",
            "entry_function": "solve",
            "groups": [],
            "binary_cases": [],
        },
        score_cap_rules=[],
        context_snapshot={
            "prompt": q_code.prompt,
            "title": q_code.prompt,
            "description": q_code.prompt,
            "function_name": "solve",
            "teacher_constraints": {},
            "rubric_snapshot": rubric.rubric_json,
            "rubric_version": rubric.version,
        },
        rubric_id=rubric.id,
        source_kind="manual",
        source_digest="a" * 64,
        spec_digest="b" * 64,
    )
    db.add(version)
    db.flush()

    offering_id = grant_teaching_fixture(db, course, [s.id for s in students]).id
    per_student = {}
    for s in students:
        sub = ExamSubmission(
            exam_id=exam.id,
            student_id=s.id,
            status="graded",
            score=70.0,
            started_at=now - timedelta(hours=2),
            submitted_at=now - timedelta(hours=1, minutes=30),
            graded_at=now - timedelta(minutes=30),
            grading_version_map={
                str(q_code.id): {"version_id": version.id, "points": 50.0},
                str(q_choice.id): {"version_id": None, "points": 50.0},
            },
        )
        db.add(sub)
        db.flush()
        ans_code = ExamAnswer(
            submission_id=sub.id,
            question_id=q_code.id,
            code_answer="def solve(x): return x + 1",
            grading_status="completed",
            score=30.0,
            grading_version_id=version.id,
            result_revision=1,
            result_details={
                "groups": [],
                "grading_version_id": version.id,
                "f_score": 60,
                "r_score": 10,
            },
        )
        ans_choice = ExamAnswer(
            submission_id=sub.id,
            question_id=q_choice.id,
            selected_options=["A"],
            grading_status="completed",
            score=40.0,
            result_revision=1,
        )
        db.add_all([ans_code, ans_choice])
        db.flush()
        cg = CodeGrade(
            exam_answer_id=ans_code.id,
            rubric_id=rubric.id,
            mode=code_mode,
            status="completed",
            needs_teacher_review=False,
            functional_score=60.0,
            robustness_score=10.0,
            algorithm_score=0.0,
            quality_score=0.0,
            final_score_100=60.0,
            scaled_score=30.0,
            finished_at=now - timedelta(minutes=30),
            deterministic_details={
                "groups": [],
                "grading_version_id": version.id,
                "source": {
                    "result_revision": 0,
                    "accepted_result_revision": 1,
                    "grading_version_id": version.id,
                },
            },
        )
        db.add(cg)
        db.add(ExamGrade(exam_id=exam.id, student_id=s.id, score=70.0))
        db.flush()
        per_student[s.id] = {
            "sub_id": sub.id,
            "ans_code_id": ans_code.id,
            "ans_choice_id": ans_choice.id,
            "cg_id": cg.id,
        }
    db.commit()
    return {
        "course_id": course.id,
        "offering_id": offering_id,
        "exam_id": exam.id,
        "q_code_id": q_code.id,
        "q_choice_id": q_choice.id,
        "version_id": version.id,
        "students": per_student,
    }


def _configure_exam_gradebook(client, offering_id: int, exam_id: int, teacher_headers: dict):
    resp = client.put(
        f"{API}/gradebooks/offerings/{offering_id}/config",
        headers=teacher_headers,
        json={
            "expected_revision": 0,
            "categories": [{
                "key": "exam",
                "title": "考试",
                "weight": "100",
                "columns": [{
                    "key": "final",
                    "title": "期末考",
                    "weight": "100",
                    "source_kind": "exam",
                    "source_id": exam_id,
                }],
            }],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_exam_appeal_regrade_transitions_parent_blocks_gradebook_and_recovers(
    client, db_session_factory, test_settings, redis_client,
):
    """已 graded 考试走申诉重评：在途转 grading 阻断成绩簿和同卷手改；失败转 review_required 可见；成功后回 graded。"""
    teacher = create_user(db_session_factory, "ear_t", "teacher")
    student = create_user(db_session_factory, "ear_s", "student")
    with db_session_factory() as db:
        ctx = _seed_graded_exam_world(db, teacher, [student], tag="ear")
    t_headers = auth_header(login(client, "ear_t")[0])
    s_headers = auth_header(login(client, "ear_s")[0])
    st = ctx["students"][student.id]

    # 基线：成绩簿就绪（70.00）
    gb_cfg = _configure_exam_gradebook(client, ctx["offering_id"], ctx["exam_id"], t_headers)
    assert gb_cfg["draft"]["blockers"] == []
    assert gb_cfg["draft"]["rows"][0]["cells"]["final"]["score"] == "70.00"

    # 1. 学生对 Q1 发起申诉，教师选择 regrade
    created = client.post(
        f"{API}/appeals",
        headers=s_headers,
        json={"target_kind": "exam_answer", "target_id": st["ans_code_id"], "reason": REASON},
    )
    assert created.status_code == 201, created.text
    appeal_id = created.json()["id"]

    regraded = client.post(
        f"{API}/appeals/{appeal_id}/handle",
        headers=t_headers,
        json={"action": "regrade", "comment": "同意重评本题"},
    )
    assert regraded.status_code == 200, regraded.text
    assert regraded.json()["status"] == "regrading"

    # 2. 重评在途：父提交必须退出 graded → grading；成绩簿必须阻断发布；同卷手改 Q2 被拒；学生端隐藏脏分
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, st["sub_id"])
        cg = db.get(CodeGrade, st["cg_id"])
        assert sub.status == "grading", f"重评入队后父提交必须转为 grading，实际 {sub.status}"
        assert sub.score is None and sub.graded_at is None
        assert db.scalar(select(ExamGrade.id).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == student.id
        )) is None
        assert cg.status == "queued"
        assert cg.needs_teacher_review is False

    draft = client.get(
        f"{API}/gradebooks/offerings/{ctx['offering_id']}",
        headers=t_headers,
        params={"include_draft": True},
    ).json()
    assert draft["draft"]["rows"][0]["cells"]["final"]["state"] == "pending"
    assert draft["draft"]["blockers"], "重评在途必须阻断成绩簿发布"
    pub = client.post(
        f"{API}/gradebooks/offerings/{ctx['offering_id']}/publish",
        headers=t_headers,
        json={
            "expected_revision": draft["revision"],
            "expected_preview_hash": draft["draft"]["preview_hash"],
            "reason": "重评未完成不应发布",
        },
    )
    assert pub.status_code == 409, pub.text

    # 学生视角隐藏未定分，AI 复核列表仅在 queued 可见、不在 review_required/completed
    my_grade = client.get(f"{API}/exams/{ctx['exam_id']}/my-grade", headers=s_headers).json()
    assert my_grade["status"] == "grading"
    assert my_grade["score_visible"] is False and my_grade["score"] is None
    assert [i["id"] for i in client.get(
        f"{API}/ai-grading/grades?kind=exam&status=queued", headers=t_headers
    ).json()["items"]] == [st["cg_id"]]
    assert client.get(
        f"{API}/ai-grading/grades?kind=exam&status=review_required", headers=t_headers
    ).json()["items"] == []
    assert client.get(
        f"{API}/ai-grading/grades?kind=exam&status=completed", headers=t_headers
    ).json()["items"] == []

    # 在途期间手改同卷 Q2 必须被拒（禁止静默总分失步）
    edit_q2 = client.patch(
        f"{API}/exams/{ctx['exam_id']}/grades/{st['sub_id']}/answers/{st['ans_choice_id']}/score",
        headers=t_headers,
        json={"score": 20.0, "reason": "在途改另一题", "expected_result_revision": 1},
    )
    assert edit_q2.status_code == 409, edit_q2.text
    assert edit_q2.json()["detail"]["code"] == "SUBMISSION_NOT_EDITABLE"

    # 3. 重评永久失败：CodeGrade 和父提交双双转 review_required，申诉退回 pending，复核台可见，成绩簿继续阻断
    with db_session_factory() as db:
        assert claim_ai_grade(db, st["cg_id"]) is not None
        fail_ai_grade(db, redis_client, st["cg_id"], "模型超时", retryable=False, max_attempts=3)

    with db_session_factory() as db:
        assert db.get(CodeGrade, st["cg_id"]).status == "review_required"
        assert db.get(ExamSubmission, st["sub_id"]).status == "review_required"
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "pending"
        assert ap.result_revision_snapshot == db.get(CodeGrade, st["cg_id"]).result_revision

    assert [i["id"] for i in client.get(
        f"{API}/ai-grading/grades?kind=exam&status=review_required", headers=t_headers
    ).json()["items"]] == [st["cg_id"]]
    dash = client.get(f"{API}/dashboard/teacher", headers=t_headers).json()
    assert dash["summary"]["pending_review_count"] >= 1
    with db_session_factory() as db:
        col = SimpleNamespace(source_kind="exam", source_id=ctx["exam_id"])
        assert source_score(db, col, ctx["offering_id"], student.id)["state"] == "pending"

    # 4. 教师再次对退回 pending 的申诉发起重评，Worker 成功（100% × 50 = 50.0）：恢复 graded，总分=90，成绩簿可发布
    regraded2 = client.post(
        f"{API}/appeals/{appeal_id}/handle",
        headers=t_headers,
        json={"action": "regrade", "comment": "服务恢复后再次重评"},
    )
    assert regraded2.status_code == 200, regraded2.text
    with db_session_factory() as db, \
            patch("app.services.ai_client.DeepSeekClient",
                  return_value=_FakeAIClient(_full_grade_payload())), \
            patch("app.services.ai_grading_service.analyze_python",
                  return_value={"tool_status": {"ruff": "ok", "radon": "ok"}}):
        assert process_ai_grade(db, redis_client, test_settings, st["cg_id"]) is not None

    with db_session_factory() as db:
        sub = db.get(ExamSubmission, st["sub_id"])
        assert sub.status == "graded"
        assert sub.score == 90.0  # 50.0 + 40.0
        assert sub.review_reason is None
        assert db.scalar(select(ExamGrade.score).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == student.id
        )) == 90.0
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "adjusted" and ap.score_after == 50.0

    draft_after = client.get(
        f"{API}/gradebooks/offerings/{ctx['offering_id']}",
        headers=t_headers,
        params={"include_draft": True},
    ).json()
    assert draft_after["draft"]["blockers"] == []
    assert draft_after["draft"]["rows"][0]["cells"]["final"]["score"] == "90.00"
    pub_ok = client.post(
        f"{API}/gradebooks/offerings/{ctx['offering_id']}/publish",
        headers=t_headers,
        json={
            "expected_revision": draft_after["revision"],
            "expected_preview_hash": draft_after["draft"]["preview_hash"],
            "reason": "重评完成后正式发布",
        },
    )
    assert pub_ok.status_code == 201, pub_ok.text


def test_exam_question_batch_regrade_transitions_parent_skips_manual_and_settles(
    client, db_session_factory, test_settings, redis_client,
):
    """题目批量重评：active 已评分学生退回 grading 并阻断成绩簿；已手工终评学生保持 graded 不被覆盖；失败转 review_required，重试成功恢复 graded。"""
    teacher = create_user(db_session_factory, "eqr_t", "teacher")
    s_auto = create_user(db_session_factory, "eqr_s1", "student")
    s_manual = create_user(db_session_factory, "eqr_s2", "student")
    with db_session_factory() as db:
        ctx = _seed_graded_exam_world(db, teacher, [s_auto, s_manual], tag="eqr")
        st_m = ctx["students"][s_manual.id]
        ans_m = db.get(ExamAnswer, st_m["ans_code_id"])
        ans_m.score = 35.0
        ans_m.manual_score_at = datetime.now(timezone.utc)
        ans_m.manual_score_reason = "教师已人工终评"
        db.get(ExamSubmission, st_m["sub_id"]).score = 75.0
        db.scalar(select(ExamGrade).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == s_manual.id
        )).score = 75.0
        db.commit()
    t_headers = auth_header(login(client, "eqr_t")[0])
    st_a = ctx["students"][s_auto.id]
    st_m = ctx["students"][s_manual.id]

    resp = client.post(
        f"{API}/ai-grading/questions/exam/{ctx['q_code_id']}/regrade",
        headers=t_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 1 and resp.json()["queued"] == 1

    col = SimpleNamespace(source_kind="exam", source_id=ctx["exam_id"])
    with db_session_factory() as db:
        assert db.get(ExamSubmission, st_a["sub_id"]).status == "grading"
        assert db.get(CodeGrade, st_a["cg_id"]).status == "queued"
        assert db.get(CodeGrade, st_a["cg_id"]).needs_teacher_review is False
        assert source_score(db, col, ctx["offering_id"], s_auto.id)["state"] == "pending"
        # 手工终评学生不受影响
        assert db.get(ExamSubmission, st_m["sub_id"]).status == "graded"
        assert db.get(ExamSubmission, st_m["sub_id"]).score == 75.0
        assert db.get(CodeGrade, st_m["cg_id"]).status == "completed"
        assert source_score(db, col, ctx["offering_id"], s_manual.id)["score"] == "75.00"

    # 走与 process_ai_grade 相同的两步，先写入评分终态，再汇总父提交。
    with db_session_factory() as db:
        assert claim_ai_grade(db, st_a["cg_id"]) is not None
        assert finish_ai_grade(
            db,
            st_a["cg_id"],
            {"status": "review_required", "needs_teacher_review": True, "review_reason": "证据不足"},
            target_revision_guard=(ExamAnswer, st_a["ans_code_id"], 1),
        ) is True
        from app.services.exam_grading import FinalizeOutcome, finalize_if_ready
        assert finalize_if_ready(st_a["sub_id"], db).outcome == FinalizeOutcome.REVIEW_REQUIRED

    with db_session_factory() as db:
        assert db.get(ExamSubmission, st_a["sub_id"]).status == "review_required"
    assert [i["id"] for i in client.get(
        f"{API}/ai-grading/grades?kind=exam&status=review_required", headers=t_headers
    ).json()["items"]] == [st_a["cg_id"]]

    # 复核台重试并成功（70% × 50 = 35.0）：恢复 graded，总分 = 35 + 40 = 75
    assert client.post(
        f"{API}/ai-grading/grades/{st_a['cg_id']}/retry", headers=t_headers
    ).status_code == 200
    with db_session_factory() as db, \
            patch("app.services.ai_client.DeepSeekClient", return_value=_FakeAIClient(_ai_payload())), \
            patch("app.services.ai_grading_service.analyze_python",
                  return_value={"tool_status": {"ruff": "ok", "radon": "ok"}}):
        assert process_ai_grade(db, redis_client, test_settings, st_a["cg_id"]) is not None

    with db_session_factory() as db:
        sub_a = db.get(ExamSubmission, st_a["sub_id"])
        assert sub_a.status == "graded" and sub_a.score == 75.0
        assert db.scalar(select(ExamGrade.score).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == s_auto.id
        )) == 75.0
        assert source_score(db, col, ctx["offering_id"], s_auto.id)["score"] == "75.00"


def test_exam_shadow_regrade_preserves_graded_parent(client, db_session_factory):
    """对照：shadow 模式题目重评不影响正式分，不得回退已 graded 父提交。"""
    teacher = create_user(db_session_factory, "esr_t", "teacher")
    student = create_user(db_session_factory, "esr_s", "student")
    with db_session_factory() as db:
        ctx = _seed_graded_exam_world(db, teacher, [student], code_mode="shadow", tag="esr")
    t_headers = auth_header(login(client, "esr_t")[0])
    st = ctx["students"][student.id]

    resp = client.post(
        f"{API}/ai-grading/questions/exam/{ctx['q_code_id']}/regrade",
        headers=t_headers,
    )
    assert resp.status_code == 200, resp.text
    with db_session_factory() as db:
        assert db.get(ExamSubmission, st["sub_id"]).status == "graded"
        assert db.get(CodeGrade, st["cg_id"]).status == "queued"
        col = SimpleNamespace(source_kind="exam", source_id=ctx["exam_id"])
        assert source_score(db, col, ctx["offering_id"], student.id)["score"] == "70.00"


def test_manual_answer_score_rejects_graded_submission_when_totals_cannot_refresh(
    client, db_session_factory,
):
    """防御不变量：若 graded 提交下存在未决 active CodeGrade，手改另一题不得静默提交失步总分，必须回滚返 409。"""
    teacher = create_user(db_session_factory, "eds_t", "teacher")
    student = create_user(db_session_factory, "eds_s", "student")
    with db_session_factory() as db:
        ctx = _seed_graded_exam_world(db, teacher, [student], tag="eds")
        st = ctx["students"][student.id]
        # 构造退化态：父提交仍是 graded，但 Q1 active CodeGrade 处于 review_required
        cg = db.get(CodeGrade, st["cg_id"])
        cg.status = "review_required"
        cg.needs_teacher_review = True
        db.commit()
    t_headers = auth_header(login(client, "eds_t")[0])
    st = ctx["students"][student.id]
    with db_session_factory() as db:
        col = SimpleNamespace(source_kind="exam", source_id=ctx["exam_id"])
        assert source_score(db, col, ctx["offering_id"], student.id)["state"] == "pending"
    config = _configure_exam_gradebook(client, ctx["offering_id"], ctx["exam_id"], t_headers)
    assert config["draft"]["rows"][0]["cells"]["final"]["state"] == "pending"

    resp = client.patch(
        f"{API}/exams/{ctx['exam_id']}/grades/{st['sub_id']}/answers/{st['ans_choice_id']}/score",
        headers=t_headers,
        json={"score": 25.0, "reason": "尝试在未决态改另一题", "expected_result_revision": 1},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "SUBMISSION_NOT_SETTLEABLE"
    with db_session_factory() as db:
        assert db.get(ExamAnswer, st["ans_choice_id"]).score == 40.0
        assert db.get(ExamSubmission, st["sub_id"]).score == 70.0
        assert db.scalar(select(ExamGrade.score).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == student.id
        )) == 70.0


def test_manual_score_reason_only_hides_exam_grade_from_ai_review_queue(client, db_session_factory):
    """仅设置 manual_score_reason 的手工终评同样受保护，且从 AI 待复核队列与教师工作台 AI 计数隐藏。"""
    teacher = create_user(db_session_factory, "emr_t", "teacher")
    student = create_user(db_session_factory, "emr_s", "student")
    with db_session_factory() as db:
        ctx = _seed_graded_exam_world(db, teacher, [student], tag="emr")
        st = ctx["students"][student.id]
        db.get(ExamSubmission, st["sub_id"]).status = "review_required"
        ans = db.get(ExamAnswer, st["ans_code_id"])
        ans.manual_score_at = None
        ans.manual_score_reason = "历史手工终评原因"
        cg = db.get(CodeGrade, st["cg_id"])
        cg.status = "review_required"
        cg.needs_teacher_review = True
        db.commit()
    t_headers = auth_header(login(client, "emr_t")[0])

    items = client.get(
        f"{API}/ai-grading/grades?kind=exam&status=review_required",
        headers=t_headers,
    ).json()["items"]
    assert items == []

    counts_resp = client.get(f"{API}/dashboard/teacher/counts", headers=t_headers)
    assert counts_resp.status_code == 200, counts_resp.text
    counts_breakdown = {item["key"]: item["count"] for item in counts_resp.json()["pending_breakdown"]}
    assert counts_breakdown["exam_ai_review"] == 0
    assert counts_breakdown["exam_manual_review"] == 1

    dash_resp = client.get(f"{API}/dashboard/teacher", headers=t_headers)
    assert dash_resp.status_code == 200, dash_resp.text
    dash = dash_resp.json()
    dash_breakdown = {item["key"]: item["count"] for item in dash["pending_breakdown"]}
    assert dash_breakdown["exam_ai_review"] == 0
    assert dash_breakdown["exam_manual_review"] == 1
    assert not any(
        item["kind"] == "ai_review" and item["task_type"] == "exam"
        for item in dash["work_items"]
    )
    assert any(
        item["kind"] == "exam_manual_review" and item["id"] == ctx["exam_id"] and item["count"] == 1
        for item in dash["work_items"]
    )


def _seed_two_active_code_exam_world(db, teacher, student, *, submission_status: str, tag: str):
    """建两道 active 编程题（Q1 20 分 + Q2 30 分）的考试及绑定教学班。"""
    seed_basic_environment(db)
    now = datetime.now(timezone.utc)
    course = Course(title=f"C-{tag}", status="published", teacher_id=teacher.id)
    db.add(course)
    db.flush()
    exam = Exam(
        course_id=course.id,
        title=f"E-{tag}",
        status="published",
        duration_minutes=60,
        start_at=now - timedelta(hours=2),
        end_at=now - timedelta(hours=1),
        show_score_after_grading=True,
        score_published_at=now - timedelta(minutes=30),
        created_by_id=teacher.id,
    )
    db.add(exam)
    db.flush()
    q1 = ExamQuestion(
        exam_id=exam.id,
        question_type="code",
        prompt="实现 f1",
        correct_answer={},
        points=20.0,
        order_index=0,
        grading_mode="active",
        test_groups=[{"id": "F1", "dimension": "F", "max_score": 60, "tests": "x"}],
    )
    q2 = ExamQuestion(
        exam_id=exam.id,
        question_type="code",
        prompt="实现 f2",
        correct_answer={},
        points=30.0,
        order_index=1,
        grading_mode="active",
        test_groups=[{"id": "F1", "dimension": "F", "max_score": 60, "tests": "x"}],
    )
    db.add_all([q1, q2])
    db.flush()
    r1 = QuestionRubric(
        exam_question_id=q1.id, version=1, status="locked",
        source_hash="a" * 64, source_snapshot={}, rubric_json=_REAL_RUBRIC,
        model_name="fake", locked_at=now - timedelta(hours=3),
    )
    r2 = QuestionRubric(
        exam_question_id=q2.id, version=1, status="locked",
        source_hash="b" * 64, source_snapshot={}, rubric_json=_REAL_RUBRIC,
        model_name="fake", locked_at=now - timedelta(hours=3),
    )
    db.add_all([r1, r2])
    db.flush()
    v1 = JudgeGradingVersion(
        exam_question_id=q1.id, version=1, status="active",
        execution_mode="data_v1", grading_mode_snapshot="active", entry_function="f1",
        payload={"schema_version": 2, "execution_model": "isolated_case_v2",
                 "entry_function": "f1", "groups": [], "binary_cases": []},
        score_cap_rules=[],
        context_snapshot={"prompt": q1.prompt, "title": q1.prompt, "description": q1.prompt,
                          "function_name": "f1", "teacher_constraints": {},
                          "rubric_snapshot": r1.rubric_json, "rubric_version": r1.version},
        rubric_id=r1.id, source_kind="manual", source_digest="a" * 64, spec_digest="b" * 64,
    )
    v2 = JudgeGradingVersion(
        exam_question_id=q2.id, version=1, status="active",
        execution_mode="data_v1", grading_mode_snapshot="active", entry_function="f2",
        payload={"schema_version": 2, "execution_model": "isolated_case_v2",
                 "entry_function": "f2", "groups": [], "binary_cases": []},
        score_cap_rules=[],
        context_snapshot={"prompt": q2.prompt, "title": q2.prompt, "description": q2.prompt,
                          "function_name": "f2", "teacher_constraints": {},
                          "rubric_snapshot": r2.rubric_json, "rubric_version": r2.version},
        rubric_id=r2.id, source_kind="manual", source_digest="c" * 64, spec_digest="d" * 64,
    )
    db.add_all([v1, v2])
    db.flush()
    grant_teaching_fixture(db, course, [student.id])

    graded = submission_status == "graded"
    sub = ExamSubmission(
        exam_id=exam.id,
        student_id=student.id,
        status=submission_status,
        score=35.0 if graded else None,
        started_at=now - timedelta(hours=2),
        submitted_at=now - timedelta(hours=1, minutes=30),
        graded_at=now - timedelta(minutes=30) if graded else None,
        review_reason=None if graded else "AI 评分终止需人工复核",
        review_required_at=None if graded else now - timedelta(minutes=30),
        grading_version_map={
            str(q1.id): {"version_id": v1.id, "points": 20.0},
            str(q2.id): {"version_id": v2.id, "points": 30.0},
        },
    )
    db.add(sub)
    db.flush()
    a1 = ExamAnswer(
        submission_id=sub.id, question_id=q1.id, code_answer="def f1(x): return x",
        grading_status="completed", score=14.0 if graded else None,
        grading_version_id=v1.id, result_revision=1,
        result_details={"groups": [], "grading_version_id": v1.id, "f_score": 60, "r_score": 10},
    )
    a2 = ExamAnswer(
        submission_id=sub.id, question_id=q2.id, code_answer="def f2(x): return x + 1",
        grading_status="completed", score=21.0 if graded else None,
        grading_version_id=v2.id, result_revision=1,
        result_details={"groups": [], "grading_version_id": v2.id, "f_score": 60, "r_score": 10},
    )
    db.add_all([a1, a2])
    db.flush()
    cg1 = CodeGrade(
        exam_answer_id=a1.id, rubric_id=r1.id, mode="active",
        status="review_required", needs_teacher_review=True, review_reason="Q1 AI 待复核",
        functional_score=60.0, robustness_score=10.0,
        final_score_100=70.0 if graded else None, scaled_score=14.0 if graded else None,
        result_revision=1,
        deterministic_details={"groups": [], "grading_version_id": v1.id,
                               "source": {"result_revision": 0, "accepted_result_revision": 1,
                                          "grading_version_id": v1.id}},
    )
    cg2 = CodeGrade(
        exam_answer_id=a2.id, rubric_id=r2.id, mode="active",
        status="completed" if graded else "review_required",
        needs_teacher_review=not graded,
        review_reason=None if graded else "Q2 AI 待复核",
        functional_score=60.0, robustness_score=10.0,
        algorithm_score=0.0 if graded else None, quality_score=0.0 if graded else None,
        final_score_100=70.0 if graded else None, scaled_score=21.0 if graded else None,
        finished_at=now - timedelta(minutes=30) if graded else None,
        result_revision=1,
        deterministic_details={"groups": [], "grading_version_id": v2.id,
                               "source": {"result_revision": 0, "accepted_result_revision": 1,
                                          "grading_version_id": v2.id}},
    )
    db.add_all([cg1, cg2])
    if graded:
        db.add(ExamGrade(exam_id=exam.id, student_id=student.id, score=35.0))
    db.commit()
    return {"exam_id": exam.id, "sub_id": sub.id, "a1_id": a1.id, "a2_id": a2.id,
            "cg1_id": cg1.id, "cg2_id": cg2.id}


def test_ai_override_and_confirm_reject_graded_submission_when_totals_cannot_refresh(
    client, db_session_factory,
):
    """与人工改分对称：graded 退化答卷存在未决 active CodeGrade 时，override/申诉 adjust/confirm 必须回滚返 409。"""
    teacher = create_user(db_session_factory, "aor_t", "teacher")
    student = create_user(db_session_factory, "aor_s", "student")
    with db_session_factory() as db:
        ctx = _seed_two_active_code_exam_world(db, teacher, student, submission_status="graded", tag="aor")
    t_headers = auth_header(login(client, "aor_t")[0])
    s_headers = auth_header(login(client, "aor_s")[0])

    # 1. 直接 override Q2 必须拒绝并完整回滚
    ov = client.post(
        f"{API}/ai-grading/grades/{ctx['cg2_id']}/override",
        headers=t_headers,
        json={"final_score_100": 100, "reason": "尝试覆盖 Q2", "expected_result_revision": 1},
    )
    assert ov.status_code == 409, ov.text
    assert ov.json()["detail"]["code"] == "SUBMISSION_NOT_SETTLEABLE"
    with db_session_factory() as db:
        assert db.get(ExamAnswer, ctx["a2_id"]).score == 21.0
        cg2 = db.get(CodeGrade, ctx["cg2_id"])
        assert cg2.final_score_100 == 70.0 and cg2.result_revision == 1
        assert db.scalar(select(GradeOverride.id).where(GradeOverride.code_grade_id == ctx["cg2_id"])) is None
        assert db.get(ExamSubmission, ctx["sub_id"]).score == 35.0
        assert db.scalar(select(ExamGrade.score).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == student.id
        )) == 35.0

    # 2. 通过成绩申诉 adjust Q2 同样走 _finalize_active_review，必须拒绝并回滚异议状态
    created = client.post(
        f"{API}/appeals",
        headers=s_headers,
        json={"target_kind": "exam_answer", "target_id": ctx["a2_id"], "reason": REASON},
    )
    assert created.status_code == 201, created.text
    appeal_id = created.json()["id"]
    adj = client.post(
        f"{API}/appeals/{appeal_id}/handle",
        headers=t_headers,
        json={"action": "adjust", "comment": "尝试申诉改分", "score": 27.0, "expected_result_revision": 1},
    )
    assert adj.status_code == 409, adj.text
    assert adj.json()["detail"]["code"] == "SUBMISSION_NOT_SETTLEABLE"
    with db_session_factory() as db:
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "pending" and ap.score_after is None
        assert db.get(ExamAnswer, ctx["a2_id"]).score == 21.0
        assert db.scalar(select(GradeOverride.id).where(GradeOverride.code_grade_id == ctx["cg2_id"])) is None
        assert db.get(ExamSubmission, ctx["sub_id"]).score == 35.0

    # 3. confirm Q2（待复核但同卷 Q1 仍未决）也必须拒绝并回滚
    with db_session_factory() as db:
        cg2 = db.get(CodeGrade, ctx["cg2_id"])
        cg2.status = "review_required"
        cg2.needs_teacher_review = True
        db.commit()
    conf = client.post(
        f"{API}/ai-grading/grades/{ctx['cg2_id']}/confirm",
        headers=t_headers,
        json={"reason": "尝试核对确认 Q2", "expected_result_revision": 1},
    )
    assert conf.status_code == 409, conf.text
    assert conf.json()["detail"]["code"] == "SUBMISSION_NOT_SETTLEABLE"
    with db_session_factory() as db:
        cg2 = db.get(CodeGrade, ctx["cg2_id"])
        assert cg2.status == "review_required" and cg2.needs_teacher_review is True
        assert cg2.result_revision == 1
        assert db.scalar(select(AuditEvent.id).where(
            AuditEvent.action == "ai_grade.review_confirmed",
            AuditEvent.target_id == str(ctx["cg2_id"]),
        )) is None
        assert db.get(ExamSubmission, ctx["sub_id"]).score == 35.0


def test_ai_override_allows_partial_review_on_review_required_submission(
    client, db_session_factory,
):
    """review_required 答卷逐题部分覆盖不被误拦：首题提交后保持 review_required，末题完成后收口 graded。"""
    teacher = create_user(db_session_factory, "apr_t", "teacher")
    student = create_user(db_session_factory, "apr_s", "student")
    with db_session_factory() as db:
        ctx = _seed_two_active_code_exam_world(db, teacher, student, submission_status="review_required", tag="apr")
    t_headers = auth_header(login(client, "apr_t")[0])

    first = client.post(
        f"{API}/ai-grading/grades/{ctx['cg1_id']}/override",
        headers=t_headers,
        json={"final_score_100": 80, "reason": "先评定 Q1", "expected_result_revision": 1},
    )
    assert first.status_code == 200, first.text
    with db_session_factory() as db:
        assert db.get(ExamAnswer, ctx["a1_id"]).score == 16.0
        cg1 = db.get(CodeGrade, ctx["cg1_id"])
        assert cg1.status == "completed" and cg1.needs_teacher_review is False
        sub = db.get(ExamSubmission, ctx["sub_id"])
        assert sub.status == "review_required" and sub.score is None
        assert db.scalar(select(ExamGrade.id).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == student.id
        )) is None

    second = client.post(
        f"{API}/ai-grading/grades/{ctx['cg2_id']}/override",
        headers=t_headers,
        json={"final_score_100": 90, "reason": "再评定 Q2 收口", "expected_result_revision": 1},
    )
    assert second.status_code == 200, second.text
    with db_session_factory() as db:
        assert db.get(ExamAnswer, ctx["a2_id"]).score == 27.0
        sub = db.get(ExamSubmission, ctx["sub_id"])
        assert sub.status == "graded" and sub.score == 43.0
        assert db.scalar(select(ExamGrade.score).where(
            ExamGrade.exam_id == ctx["exam_id"], ExamGrade.student_id == student.id
        )) == 43.0
