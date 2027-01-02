"""review_required 受控补救——promote_review_required_if_complete

覆盖：
- 全部答案有分 + 无在途 AI 评分 → 提升 graded、清复核标记、upsert ExamGrade
- 有答案缺分 / active CodeGrade 未完成 → 拒绝提升，父状态不变
- 幂等：已 graded 后再次调用为 False
- API 级：工作台覆盖评分（override）触发补救，父级收口
"""
from datetime import datetime, timezone

from conftest import grant_teaching_fixture, auth_header, create_user, login, seed_basic_environment

from app.models import (
    CodeGrade, Course, Exam, ExamAnswer, ExamGrade, ExamQuestion, ExamSubmission, QuestionRubric,
)
from app.services.exam_grading import promote_review_required_if_complete

API = "/api/v1"


def _seed_review_required(db, teacher, student):
    """建 review_required 提交：单选(10分, 已得10) + active 编程题(20分, 无分)。

    返回 (submission_id, code_answer_id, code_question_id)。
    """
    seed_basic_environment(db)
    course = Course(title="C补救", status="published", teacher_id=teacher.id)
    db.add(course)
    db.flush()
    exam = Exam(course_id=course.id, title="E补救", status="published", duration_minutes=60)
    db.add(exam)
    db.flush()
    choice = ExamQuestion(
        exam_id=exam.id, question_type="single_choice", prompt="Q单选",
        options={"A": "a", "B": "b"}, correct_answer={"correct": ["A"]},
        points=10, order_index=0,
    )
    code = ExamQuestion(
        exam_id=exam.id, question_type="code", prompt="Q代码", correct_answer={},
        points=20, order_index=1, grading_mode="active",
        test_groups=[{"id": "F1", "dimension": "F", "max_score": 60, "tests": "x"}],
    )
    db.add_all([choice, code])
    db.flush()
    rubric = QuestionRubric(
        exam_question_id=code.id, version=1, status="locked",
        source_hash="h", source_snapshot={}, rubric_json={}, model_name="m",
        locked_at=datetime.now(timezone.utc),
    )
    db.add(rubric)
    db.flush()
    es = ExamSubmission(
        exam_id=exam.id, student_id=student.id, status="review_required",
        review_reason="AI 评分终止需人工复核",
        review_required_at=datetime.now(timezone.utc),
        grading_version_map={
            str(choice.id): {"version_id": None, "points": float(choice.points)},
            str(code.id): {"version_id": None, "points": float(code.points)},
        },
    )
    db.add(es)
    db.flush()
    ans_choice = ExamAnswer(
        submission_id=es.id, question_id=choice.id,
        selected_options=["A"], grading_status="completed", score=10,
    )
    ans_code = ExamAnswer(
        submission_id=es.id, question_id=code.id,
        code_answer="def f(): pass", grading_status="completed", score=None,
    )
    db.add_all([ans_choice, ans_code])
    grant_teaching_fixture(db, course, [student.id])
    db.commit()
    return es.id, ans_code.id, code.id


def _add_active_cg(db, answer_id, rubric_question_id, *, status, scaled=None, needs_review=False):
    rubric = db.query(QuestionRubric).filter_by(
        exam_question_id=rubric_question_id, status="locked").one()
    cg = CodeGrade(
        exam_answer_id=answer_id, rubric_id=rubric.id, mode="active", status=status,
        functional_score=60, robustness_score=10, scaled_score=scaled,
        needs_teacher_review=needs_review,
    )
    db.add(cg)
    db.commit()
    return cg.id


def _setup(client, db_session_factory):
    teacher = create_user(db_session_factory, "prm_t", "teacher")
    student = create_user(db_session_factory, "prm_s", "student")
    with db_session_factory() as db:
        sub_id, ans_code_id, q_code_id = _seed_review_required(db, teacher, student)
    tok, _ = login(client, "prm_t")
    return tok, sub_id, ans_code_id, q_code_id


def test_promote_blocked_while_codegrade_open(db_session_factory):
    """active CodeGrade 仍在 review_required → 拒绝提升。"""
    teacher = create_user(db_session_factory, "prb_t", "teacher")
    student = create_user(db_session_factory, "prb_s", "student")
    with db_session_factory() as db:
        sub_id, ans_code_id, q_code_id = _seed_review_required(db, teacher, student)
        _add_active_cg(db, ans_code_id, q_code_id, status="review_required")

    with db_session_factory() as db:
        assert promote_review_required_if_complete(sub_id, db) is False
        sub = db.get(ExamSubmission, sub_id)
        assert sub.status == "review_required"
        assert sub.review_reason == "AI 评分终止需人工复核"


def test_promote_blocked_when_answer_unscored(db_session_factory):
    """编程题答案仍无分（即使无 CodeGrade）→ 拒绝提升。"""
    teacher = create_user(db_session_factory, "pru_t", "teacher")
    student = create_user(db_session_factory, "pru_s", "student")
    with db_session_factory() as db:
        sub_id, _ans_id, _q_id = _seed_review_required(db, teacher, student)

    with db_session_factory() as db:
        assert promote_review_required_if_complete(sub_id, db) is False
        assert db.get(ExamSubmission, sub_id).status == "review_required"


def test_promote_finalizes_and_upserts_grade(db_session_factory):
    """全部收齐后提升：graded + 总分 + 清复核字段 + ExamGrade upsert；幂等。"""
    teacher = create_user(db_session_factory, "pro_t", "teacher")
    student = create_user(db_session_factory, "pro_s", "student")
    with db_session_factory() as db:
        sub_id, ans_code_id, q_code_id = _seed_review_required(db, teacher, student)
        _add_active_cg(db, ans_code_id, q_code_id, status="completed", scaled=17.6)
        ans = db.get(ExamAnswer, ans_code_id)
        ans.score = 17.6
        db.commit()

    with db_session_factory() as db:
        assert promote_review_required_if_complete(sub_id, db) is True
        sub = db.get(ExamSubmission, sub_id)
        assert sub.status == "graded"
        assert sub.score == 27.6
        assert sub.review_reason is None
        assert sub.review_required_at is None
        assert sub.graded_at is not None
        grade = db.query(ExamGrade).filter_by(exam_id=sub.exam_id, student_id=sub.student_id).one()
        assert grade.score == 27.6

    # 幂等：已 graded 后再调返回 False，不重复写
    with db_session_factory() as db:
        assert promote_review_required_if_complete(sub_id, db) is False
    with db_session_factory() as db:
        grades = db.query(ExamGrade).filter_by(student_id=student.id).all()
        assert len(grades) == 1


def test_override_endpoint_promotes_parent(client, db_session_factory):
    """API：教师覆盖确认后，卡在 review_required 的提交自动收口。"""
    tok, sub_id, ans_code_id, q_code_id = _setup(client, db_session_factory)
    with db_session_factory() as db:
        cg_id = _add_active_cg(db, ans_code_id, q_code_id, status="review_required",
                               needs_review=True)
        # 覆盖前先把答案补上分（模拟工作台重试已成功的场景）
        db.get(ExamAnswer, ans_code_id).score = 18.4
        db.get(CodeGrade, cg_id).status = "completed"
        db.get(CodeGrade, cg_id).needs_teacher_review = False
        db.commit()

    resp = client.post(
        f"{API}/ai-grading/grades/{cg_id}/override",
        headers=auth_header(tok),
        json={"final_score_100": 92, "reason": "确认 AI 折算分", "expected_result_revision": 0},
    )
    assert resp.status_code == 200, resp.text

    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        assert sub.status == "graded"
        # 覆盖按题目分值重算折算分：92% × 20 = 18.4；总分 18.4 + 10
        assert sub.score == 28.4
        assert sub.review_reason is None


def _seed_two_active_code_review_required(db, teacher, student):
    """建两道 active 编程题均失败进入 review_required 的考试，并挂载教学班。"""
    from app.models import JudgeGradingVersion
    from test_ai_grade_terminal_state import _REAL_RUBRIC

    seed_basic_environment(db)
    course = Course(title="C混合复核", status="published", teacher_id=teacher.id)
    db.add(course)
    db.flush()
    exam = Exam(
        course_id=course.id, title="E混合复核", status="published",
        duration_minutes=60, show_score_after_grading=True,
    )
    db.add(exam)
    db.flush()
    q1 = ExamQuestion(
        exam_id=exam.id, question_type="code", prompt="Q代码1", correct_answer={},
        points=20, order_index=0, grading_mode="active",
        test_groups=[{"id": "F1", "dimension": "F", "max_score": 60, "tests": "x"}],
    )
    q2 = ExamQuestion(
        exam_id=exam.id, question_type="code", prompt="Q代码2", correct_answer={},
        points=30, order_index=1, grading_mode="active",
        test_groups=[{"id": "F1", "dimension": "F", "max_score": 60, "tests": "x"}],
    )
    db.add_all([q1, q2])
    db.flush()
    r1 = QuestionRubric(
        exam_question_id=q1.id, version=1, status="locked",
        source_hash="a" * 64, source_snapshot={}, rubric_json=_REAL_RUBRIC,
        model_name="m", locked_at=datetime.now(timezone.utc),
    )
    r2 = QuestionRubric(
        exam_question_id=q2.id, version=1, status="locked",
        source_hash="b" * 64, source_snapshot={}, rubric_json=_REAL_RUBRIC,
        model_name="m", locked_at=datetime.now(timezone.utc),
    )
    db.add_all([r1, r2])
    db.flush()
    v1 = JudgeGradingVersion(
        exam_question_id=q1.id, version=1, status="active",
        execution_mode="data_v1", grading_mode_snapshot="active", entry_function="solve",
        payload={"schema_version": 2, "execution_model": "isolated_case_v2",
                 "entry_function": "solve", "groups": [], "binary_cases": []},
        score_cap_rules=[],
        context_snapshot={"prompt": q1.prompt, "title": q1.prompt, "description": q1.prompt,
                          "function_name": "solve", "teacher_constraints": {},
                          "rubric_snapshot": r1.rubric_json, "rubric_version": r1.version},
        rubric_id=r1.id, source_kind="manual", source_digest="a" * 64, spec_digest="b" * 64,
    )
    v2 = JudgeGradingVersion(
        exam_question_id=q2.id, version=1, status="active",
        execution_mode="data_v1", grading_mode_snapshot="active", entry_function="solve",
        payload={"schema_version": 2, "execution_model": "isolated_case_v2",
                 "entry_function": "solve", "groups": [], "binary_cases": []},
        score_cap_rules=[],
        context_snapshot={"prompt": q2.prompt, "title": q2.prompt, "description": q2.prompt,
                          "function_name": "solve", "teacher_constraints": {},
                          "rubric_snapshot": r2.rubric_json, "rubric_version": r2.version},
        rubric_id=r2.id, source_kind="manual", source_digest="c" * 64, spec_digest="d" * 64,
    )
    db.add_all([v1, v2])
    db.flush()
    es = ExamSubmission(
        exam_id=exam.id, student_id=student.id, status="review_required",
        review_reason="AI 评分终止需人工复核",
        review_required_at=datetime.now(timezone.utc),
        grading_version_map={
            str(q1.id): {"version_id": v1.id, "points": 20.0},
            str(q2.id): {"version_id": v2.id, "points": 30.0},
        },
    )
    db.add(es)
    db.flush()
    a1 = ExamAnswer(
        submission_id=es.id, question_id=q1.id, code_answer="def solve(x): return x",
        grading_status="completed", score=None, grading_version_id=v1.id,
        result_details={"groups": [], "grading_version_id": v1.id, "f_score": 60, "r_score": 10},
    )
    a2 = ExamAnswer(
        submission_id=es.id, question_id=q2.id, code_answer="def solve(x): return x + 1",
        grading_status="completed", score=None, grading_version_id=v2.id,
        result_details={"groups": [], "grading_version_id": v2.id, "f_score": 60, "r_score": 10},
    )
    db.add_all([a1, a2])
    db.flush()
    cg1 = CodeGrade(
        exam_answer_id=a1.id, rubric_id=r1.id, mode="active",
        status="review_required", needs_teacher_review=True, review_reason="AI 失败1",
        functional_score=60, robustness_score=10,
        deterministic_details={"groups": [], "grading_version_id": v1.id,
                               "source": {"result_revision": 0, "grading_version_id": v1.id}},
    )
    cg2 = CodeGrade(
        exam_answer_id=a2.id, rubric_id=r2.id, mode="active",
        status="review_required", needs_teacher_review=True, review_reason="AI 失败2",
        functional_score=60, robustness_score=10,
        deterministic_details={"groups": [], "grading_version_id": v2.id,
                               "source": {"result_revision": 0, "grading_version_id": v2.id}},
    )
    db.add_all([cg1, cg2])
    offering_id = grant_teaching_fixture(db, course, [student.id]).id
    db.commit()
    return {
        "exam_id": exam.id, "offering_id": offering_id, "student_id": student.id,
        "sub_id": es.id, "a1_id": a1.id, "a2_id": a2.id, "cg1_id": cg1.id, "cg2_id": cg2.id,
    }


def test_promote_mixed_manual_and_ai_retry_promotes_parent_and_unblocks_gradebook(
    client, db_session_factory, test_settings, redis_client,
):
    """双 AI 编程题失败：Q1 手工终评 + Q2 工作台重试成功后，父提交应自动升为 graded 且解锁成绩簿。"""
    from types import SimpleNamespace
    from unittest.mock import patch

    from app.services.gradebook_service import source_score
    from app.worker.judge_worker import process_ai_grade
    from test_ai_grade_terminal_state import _FakeAIClient, _ai_payload

    teacher = create_user(db_session_factory, "mix_prm_t", "teacher")
    student = create_user(db_session_factory, "mix_prm_s", "student")
    with db_session_factory() as db:
        ctx = _seed_two_active_code_review_required(db, teacher, student)
    tok, _ = login(client, "mix_prm_t")
    headers = auth_header(tok)

    # 1. 手工评定 Q1（15/20）；Q2 仍无分，父级保持 review_required
    scored = client.patch(
        f"{API}/exams/{ctx['exam_id']}/grades/{ctx['sub_id']}/answers/{ctx['a1_id']}/score",
        headers=headers,
        json={"score": 15.0, "reason": "教师手工终评 Q1", "expected_result_revision": 0},
    )
    assert scored.status_code == 200, scored.text
    assert scored.json()["submission"]["status"] == "review_required"

    # Q1 已手工终评：AI 复核台隐藏 Q1，且对 Q1 的 override/confirm/retry 全部返回 409 MANUAL_SCORE_FINAL
    review_items = client.get(f"{API}/ai-grading/grades?kind=exam&status=review_required",
                              headers=headers).json()["items"]
    assert [item["id"] for item in review_items] == [ctx["cg2_id"]]
    assert client.post(f"{API}/ai-grading/grades/{ctx['cg1_id']}/retry",
                       headers=headers).status_code == 409
    assert client.post(
        f"{API}/ai-grading/grades/{ctx['cg1_id']}/override", headers=headers,
        json={"final_score_100": 80, "reason": "禁止覆盖手工终评", "expected_result_revision": 0},
    ).status_code == 409

    # 2. 在 AI 复核台重试 Q2：进入 queued，不再挂在 review_required
    retried = client.post(f"{API}/ai-grading/grades/{ctx['cg2_id']}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    with db_session_factory() as db:
        cg2 = db.get(CodeGrade, ctx["cg2_id"])
        assert cg2.status == "queued"
        assert cg2.needs_teacher_review is False
    queued_items = client.get(f"{API}/ai-grading/grades?kind=exam&status=queued",
                              headers=headers).json()["items"]
    assert [item["id"] for item in queued_items] == [ctx["cg2_id"]]
    assert client.get(f"{API}/ai-grading/grades?kind=exam&status=review_required",
                      headers=headers).json()["items"] == []

    # 重试进行中，成绩簿仍阻止出分
    col = SimpleNamespace(source_kind="exam", source_id=ctx["exam_id"])
    with db_session_factory() as db:
        assert source_score(db, col, ctx["offering_id"], ctx["student_id"])["state"] == "pending"

    # 3. Worker 完成 Q2 AI 评分（70% × 30 = 21.0）：即使 Q1 旧 CodeGrade 仍是 review_required，也必须提升为 graded
    with db_session_factory() as db, \
            patch("app.services.ai_client.DeepSeekClient", return_value=_FakeAIClient(_ai_payload())), \
            patch("app.services.ai_grading_service.analyze_python",
                  return_value={"tool_status": {"ruff": "ok", "radon": "ok"}}):
        assert process_ai_grade(db, redis_client, test_settings, ctx["cg2_id"]) is not None

    with db_session_factory() as db:
        sub = db.get(ExamSubmission, ctx["sub_id"])
        assert sub.status == "graded", f"混合手工+AI重试收齐后应自动升为 graded，实际 {sub.status}"
        assert sub.score == 36.0  # 15.0 + 21.0
        assert sub.review_reason is None
        assert sub.review_required_at is None
        grade = db.query(ExamGrade).filter_by(exam_id=sub.exam_id, student_id=sub.student_id).one()
        assert grade.score == 36.0
        gb = source_score(db, col, ctx["offering_id"], ctx["student_id"])
        assert gb["state"] == "scored" and gb["score"] == "72.00"


def test_finalize_if_ready_exempts_manually_finalized_codegrade_review(db_session_factory):
    """finalize_if_ready：已手工终评答案的旧 review_required CodeGrade 不得阻碍 grading 汇总；未手工终评的待复核仍应拦截。"""
    from app.services.exam_grading import FinalizeOutcome, finalize_if_ready

    teacher = create_user(db_session_factory, "fin_mix_t", "teacher")
    student = create_user(db_session_factory, "fin_mix_s", "student")
    with db_session_factory() as db:
        ctx = _seed_two_active_code_review_required(db, teacher, student)
        sub = db.get(ExamSubmission, ctx["sub_id"])
        sub.status = "grading"
        a1 = db.get(ExamAnswer, ctx["a1_id"])
        a1.score = 16.0
        a1.manual_score_at = datetime.now(timezone.utc)
        a1.manual_score_reason = "手工定分"
        a2 = db.get(ExamAnswer, ctx["a2_id"])
        a2.score = 24.0
        cg2 = db.get(CodeGrade, ctx["cg2_id"])
        cg2.status = "completed"
        cg2.needs_teacher_review = True  # 未手工终评但仍待教师复核
        db.commit()

    with db_session_factory() as db:
        blocked = finalize_if_ready(ctx["sub_id"], db)
        assert blocked.outcome == FinalizeOutcome.REVIEW_REQUIRED

    with db_session_factory() as db:
        db.get(ExamSubmission, ctx["sub_id"]).status = "grading"
        db.get(CodeGrade, ctx["cg2_id"]).needs_teacher_review = False
        db.commit()

    with db_session_factory() as db:
        settled = finalize_if_ready(ctx["sub_id"], db)
        assert settled.outcome == FinalizeOutcome.GRADED, f"手工终评豁免后应 graded，实际 {settled}"
        sub = db.get(ExamSubmission, ctx["sub_id"])
        assert sub.status == "graded"
        assert sub.score == 40.0
        assert sub.review_reason is None
