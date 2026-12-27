"""Regression tests for backend core audit fixes (fix-be-core)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from pydantic import SecretStr
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models import (
    AcademicTerm,
    Announcement,
    Assignment,
    CodeGrade,
    Course,
    CourseOffering,
    Exam,
    ExamAnswer,
    ExamGrade,
    ExamQuestion,
    ExamSubmission,
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    GradeAppeal,
    Gradebook,
    GradebookEntry,
    GradebookSnapshot,
    JudgeGradingVersion,
    JudgeQuestion,
    LabAssessment,
    LabGradeRevision,
    LabSubmission,
    Lesson,
    NotebookTemplate,
    NotebookTemplateVersion,
    OfferingEnrollment,
    QuestionRubric,
    Submission,
    TeachingClass,
    User,
)
from app.models.ai_setup import AiGradingSetupJob, RubricTrialRun
from app.models.practice import (
    PracticeBadgeAward,
    PracticeProblem,
    PracticeStudentStat,
    PracticeSubmission,
)
from app.security import hash_password
from tests.automated.conftest import (
    auth_header,
    login,
)


def _make_user(db, username: str, role: str, password: str = "Passw0rd!") -> User:
    user = User(
        username=username,
        real_name=username,
        role=role,
        status="active",
        password_hash=hash_password(password),
    )
    db.add(user)
    db.flush()
    return user


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _valid_rubric_doc() -> dict:
    return {
        "rubric_version": 1,
        "question_type": "algorithm",
        "learning_objective": "实现函数",
        "explicit_requirements": ["返回正确结果"],
        "teacher_constraints": [],
        "accepted_strategies": ["直接实现"],
        "algorithm_criteria": [
            {"id": "A1", "name": "核心逻辑", "points": 20},
        ],
        "quality_criteria": [
            {"id": "Q1", "name": "可读性与命名", "points": 3},
            {"id": "Q2", "name": "代码结构", "points": 3},
            {"id": "Q3", "name": "重复与冗余", "points": 2},
            {"id": "Q4", "name": "接口、规范与安全", "points": 2},
        ],
        "uncertain_items": [],
    }


def _valid_test_groups() -> list[dict]:
    return [
        {
            "id": "F1",
            "name": "基础功能",
            "dimension": "F",
            "max_score": 60,
            "tests": "def test_basic():\n    assert solve(1) == 1\n",
        },
        {
            "id": "R1",
            "name": "边界情况",
            "dimension": "R",
            "max_score": 10,
            "tests": "def test_edge():\n    assert solve(0) == 0\n",
        },
    ]


def _seed_teaching_world(db, *, suffix: str = "1", term_status: str = "active", offering_status: str = "active"):
    admin = _make_user(db, f"core_admin_{suffix}", role="admin")
    teacher = _make_user(db, f"core_teacher_{suffix}", role="teacher")
    student = _make_user(db, f"core_student_{suffix}", role="student")
    student.student_no = f"202699{suffix}"
    term = AcademicTerm(
        code=f"TERM-CORE-{suffix}",
        name=f"核心测试学期-{suffix}",
        start_date=date.today() - timedelta(days=30),
        end_date=date.today() + timedelta(days=90),
        status=term_status,
    )
    db.add(term)
    db.flush()
    course = Course(
        title=f"数据结构-{suffix}",
        code=f"CSCORE{suffix}",
        description="desc",
        teacher_id=teacher.id,
        status="published",
        academic_term_id=term.id,
    )
    db.add(course)
    db.flush()
    klass = TeachingClass(
        academic_term_id=term.id,
        code=f"CLS-CORE-{suffix}",
        name=f"一班-{suffix}",
        status="active",
    )
    db.add(klass)
    db.flush()
    offering = CourseOffering(
        course_id=course.id,
        academic_term_id=term.id,
        teaching_class_id=klass.id,
        teacher_id=teacher.id,
        code=f"OFF-CORE-{suffix}",
        name=f"教学班-{suffix}",
        status=offering_status,
    )
    db.add(offering)
    db.flush()
    db.add(
        OfferingEnrollment(
            offering_id=offering.id,
            student_id=student.id,
            status="active",
            origin="manual",
            active_scope_key=f"c:{course.id}:s:{student.id}" if offering_status == "active" else None,
        )
    )
    db.flush()
    return {
        "admin": admin,
        "teacher": teacher,
        "student": student,
        "term": term,
        "course": course,
        "klass": klass,
        "offering": offering,
    }


def _headers(client, username: str) -> dict[str, str]:
    token, _ = login(client, username)
    return auth_header(token)


# ── BIZ-01: Exam history review release visibility ───────────────────────────


def test_biz01_exam_history_enforces_review_release(client, db_session_factory):
    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz01")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="期末考试",
            status="published",
            start_at=now - timedelta(hours=3),
            end_at=now - timedelta(hours=1),
            duration_minutes=60,
            show_score_after_grading=True,
            show_questions_after_review=True,
            show_answers_after_review=True,
            review_released_at=None,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        q = ExamQuestion(
            exam_id=exam.id,
            question_type="single_choice",
            prompt="1+1=?",
            options=[{"key": "A", "label": "2"}],
            correct_answer={"value": "A"},
            points=10.0,
            order_index=0,
        )
        db.add(q)
        db.flush()
        sub = ExamSubmission(
            exam_id=exam.id,
            student_id=world["student"].id,
            status="graded",
            started_at=now - timedelta(hours=3),
            submitted_at=now - timedelta(hours=2),
            graded_at=now - timedelta(hours=2),
            score=10.0,
            grading_version_map={str(q.id): {"points": 10.0}},
        )
        db.add(sub)
        db.flush()
        db.add(
            ExamAnswer(
                submission_id=sub.id,
                question_id=q.id,
                selected_options=["A"],
                score=10.0,
                grading_status="completed",
            )
        )
        db.commit()
        exam_id, sub_id, student_username = exam.id, sub.id, world["student"].username

    headers = _headers(client, student_username)

    # 1. Unreleased review: answers must NOT be exposed even when show_score_after_grading=True
    resp = client.get(f"/api/v1/users/me/history/exam/{sub_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["score"] == 10.0
    assert body["answers"] == []

    # 2. Released review with show_questions_after_review=False: still hidden
    with db_session_factory() as db:
        exam = db.get(Exam, exam_id)
        exam.review_released_at = now
        exam.show_questions_after_review = False
        exam.show_answers_after_review = True
        db.commit()
    resp = client.get(f"/api/v1/users/me/history/exam/{sub_id}", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["answers"] == []

    # 3. Released review with show_questions_after_review=True, show_answers_after_review=False:
    #    answers returned, per-question score masked as None
    with db_session_factory() as db:
        exam = db.get(Exam, exam_id)
        exam.show_questions_after_review = True
        exam.show_answers_after_review = False
        db.commit()
    resp = client.get(f"/api/v1/users/me/history/exam/{sub_id}", headers=headers)
    assert resp.status_code == 200
    answers = resp.json()["answers"]
    assert len(answers) == 1
    assert answers[0]["selected_options"] == ["A"]
    assert answers[0]["score"] is None

    # 4. Released review with both flags True and score visible: per-question score exposed
    with db_session_factory() as db:
        exam = db.get(Exam, exam_id)
        exam.show_answers_after_review = True
        db.commit()
    resp = client.get(f"/api/v1/users/me/history/exam/{sub_id}", headers=headers)
    assert resp.status_code == 200
    answers = resp.json()["answers"]
    assert len(answers) == 1
    assert answers[0]["score"] == 10.0


# ── BIZ-03 / DB-02: practice_problem across all 8 ai_grading endpoints ───────


def test_biz03_db02_practice_problem_does_not_corrupt_exam_question(
    client, db_session_factory, monkeypatch, test_settings
):
    from app.api import ai_grading as ai_api

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz03")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="同ID隔离考试",
            status="draft",
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        eq = ExamQuestion(
            exam_id=exam.id,
            question_type="code",
            prompt="考试原题",
            correct_answer={},
            grading_mode="legacy",
            teacher_constraints={"exam_only": True},
            reference_solution="def exam_fn(x): return x",
            hidden_tests="def test_exam(): assert True",
            points=20.0,
            order_index=0,
        )
        db.add(eq)
        db.flush()
        pp = PracticeProblem(
            id=eq.id,
            title="练习题同ID",
            prompt="练习题描述",
            grading_mode="deterministic",
            teacher_constraints={"practice_only": True},
            reference_solution="def solve(x): return x",
            function_name="solve",
            hidden_tests=[{"id": "c1", "input": {"t": "int", "v": 1}, "expected": {"t": "int", "v": 1}}],
            created_by_id=world["admin"].id,
        )
        db.add(pp)
        db.flush()
        eq_rubric = QuestionRubric(
            exam_question_id=eq.id,
            version=1,
            status="draft",
            source_hash="e" * 64,
            source_snapshot={"prompt": "exam"},
            rubric_json=_valid_rubric_doc(),
            model_name="deepseek-chat",
        )
        db.add(eq_rubric)
        db.commit()
        shared_id = pp.id
        admin_username = world["admin"].username
        student_id = world["student"].id

    admin_headers = _headers(client, admin_username)

    # 1. GET config reads PracticeProblem, not ExamQuestion
    r = client.get(f"/api/v1/ai-grading/questions/practice_problem/{shared_id}/config", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["teacher_constraints"] == {"practice_only": True}
    assert r.json()["grading_mode"] == "deterministic"

    # 2. PUT config updates PracticeProblem and leaves ExamQuestion untouched
    r = client.put(
        f"/api/v1/ai-grading/questions/practice_problem/{shared_id}/config",
        headers=admin_headers,
        json={
            "grading_mode": "active",
            "teacher_constraints": {"updated": True},
            "reference_solution": "def solve(x): return x + 1",
            "test_groups": _valid_test_groups(),
            "score_cap_rules": [],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["grading_mode"] == "ai"
    with db_session_factory() as db:
        assert db.get(ExamQuestion, shared_id).grading_mode == "legacy"
        assert db.get(ExamQuestion, shared_id).teacher_constraints == {"exam_only": True}
        assert db.get(PracticeProblem, shared_id).grading_mode == "ai"
        assert db.get(PracticeProblem, shared_id).teacher_constraints == {"updated": True}

    # 3. GET rubrics lists ONLY practice rubrics (initially empty; exam rubric not leaked)
    r = client.get(f"/api/v1/ai-grading/questions/practice_problem/{shared_id}/rubrics", headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["items"] == []

    # 4. POST rubrics/generate uses PracticeProblem snapshot & binds practice_problem_id
    test_settings.ai_enabled = True
    test_settings.ai_api_key = SecretStr("sk-test-key")
    seen_snapshots = []

    class FakeClient:
        def __init__(self, settings, metrics_sink=None):
            self._settings = settings

        def chat_json(self, messages, *, operation=None):
            seen_snapshots.append(messages)
            return _valid_rubric_doc()

        def close(self):
            pass

    monkeypatch.setattr(ai_api, "DeepSeekClient", FakeClient)
    r = client.post(
        f"/api/v1/ai-grading/questions/practice_problem/{shared_id}/rubrics/generate",
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    rubric_id = r.json()["id"]
    assert any("练习题同ID" in msg["content"] for msgs in seen_snapshots for msg in msgs)
    assert not any("考试原题" in msg["content"] for msgs in seen_snapshots for msg in msgs)

    # 5. PATCH /rubrics/{rubric_id} and POST /rubrics/{rubric_id}/lock work for practice rubrics
    r = client.patch(
        f"/api/v1/ai-grading/rubrics/{rubric_id}",
        headers=admin_headers,
        json=_valid_rubric_doc(),
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/ai-grading/rubrics/{rubric_id}/lock", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "locked"

    # 6. POST test-groups/generate uses PracticeProblem
    captured_tg_snapshots = []

    def fake_gen_tg(client_obj, snapshot, settings_obj, *, workdir, host_workdir=None):
        captured_tg_snapshots.append(snapshot)
        from app.schemas.ai_grading import TestGroup, TestGroupsGenerateResponse, TestGroupsValidationSummary

        groups = [TestGroup.model_validate(g) for g in _valid_test_groups()]
        return TestGroupsGenerateResponse(
            test_groups=groups,
            validation=TestGroupsValidationSummary(
                f_total=60, r_total=10, group_count=2, f_group_count=1, r_group_count=1
            ),
            warnings=[],
            generation_id="gen-1",
        )

    monkeypatch.setattr(ai_api, "generate_test_groups", fake_gen_tg)
    r = client.post(
        f"/api/v1/ai-grading/questions/practice_problem/{shared_id}/test-groups/generate",
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert captured_tg_snapshots[0]["title"] == "练习题同ID"

    # 7. POST regrade targets PracticeSubmission (NOT ExamAnswer)
    from app.services import grading_version_service as gv

    with db_session_factory() as db:
        ver = gv.create_draft(
            db,
            question_kind="practice_problem",
            question_id=shared_id,
            payload={
                "groups": [
                    {
                        "id": "F1",
                        "name": "基础",
                        "dimension": "F",
                        "max_score": 60,
                        "cases": [{"id": "c1", "input": {"t": "int", "v": 1}, "expected": {"t": "int", "v": 1}}],
                    },
                    {
                        "id": "R1",
                        "name": "边界",
                        "dimension": "R",
                        "max_score": 10,
                        "cases": [{"id": "c2", "input": {"t": "int", "v": 0}, "expected": {"t": "int", "v": 0}}],
                    },
                ]
            },
            entry_function="solve",
            rubric_id=rubric_id,
            grading_mode_snapshot="active",
        )
        gv.confirm_version(db, ver, confirm_isolated_case_v2=True)
        gv.activate_version(db, ver)
        ps = PracticeSubmission(
            problem_id=shared_id,
            student_id=student_id,
            code="def solve(x): return x",
            client_request_id="req-biz03-1",
            request_digest="d" * 64,
            grading_mode="ai",
            grading_version_id=ver.id,
            grading_status="completed",
            score=80.0,
            functional_score=60.0,
            robustness_score=10.0,
            result_details={"grading_version_id": ver.id, "f_score": 60.0, "r_score": 10.0, "groups": []},
        )
        db.add(ps)
        db.commit()
        ps_id = ps.id

    r = client.post(
        f"/api/v1/ai-grading/questions/practice_problem/{shared_id}/regrade",
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 1
    with db_session_factory() as db:
        cg = db.scalar(select(CodeGrade).where(CodeGrade.practice_submission_id == ps_id))
        assert cg is not None
        assert cg.exam_answer_id is None


# ── BIZ-04: Gradebook capped makeup exam formula ─────────────────────────────


def test_biz04_gradebook_capped_makeup_preserves_higher_original_score(db_session_factory):
    from app.services.gradebook_service import source_score

    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz04")
        s1 = world["student"]
        s2 = _make_user(db, "core_student_biz04_b", role="student")
        db.add(
            OfferingEnrollment(
                offering_id=world["offering"].id,
                student_id=s2.id,
                status="active",
                origin="manual",
                active_scope_key=f"c:{world['course'].id}:s:{s2.id}",
            )
        )
        orig = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="正考",
            status="published",
            show_score_after_grading=True,
            start_at=now - timedelta(days=5),
            end_at=now - timedelta(days=4),
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(orig)
        db.flush()
        makeup = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="补考",
            status="published",
            show_score_after_grading=True,
            makeup_for_id=orig.id,
            makeup_rule="capped",
            start_at=now - timedelta(days=2),
            end_at=now - timedelta(days=1),
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(makeup)
        db.flush()
        q1 = ExamQuestion(exam_id=orig.id, question_type="single_choice", prompt="q", correct_answer={}, points=100.0)
        q2 = ExamQuestion(exam_id=makeup.id, question_type="single_choice", prompt="q", correct_answer={}, points=100.0)
        db.add_all([q1, q2])
        db.flush()
        # Student 1: original 70, makeup 80 -> capped must keep 70 (not lower to 60!)
        db.add_all([
            ExamSubmission(
                exam_id=orig.id, student_id=s1.id, status="graded", score=70.0,
                grading_version_map={str(q1.id): {"points": 100.0}},
            ),
            ExamSubmission(
                exam_id=makeup.id, student_id=s1.id, status="graded", score=80.0,
                grading_version_map={str(q2.id): {"points": 100.0}},
            ),
            # Student 2: original 40, makeup 80 -> capped gives 60
            ExamSubmission(
                exam_id=orig.id, student_id=s2.id, status="graded", score=40.0,
                grading_version_map={str(q1.id): {"points": 100.0}},
            ),
            ExamSubmission(
                exam_id=makeup.id, student_id=s2.id, status="graded", score=80.0,
                grading_version_map={str(q2.id): {"points": 100.0}},
            ),
        ])
        db.commit()

        column = SimpleNamespace(source_kind="exam", source_id=orig.id)
        res1 = source_score(db, column, world["offering"].id, s1.id)
        res2 = source_score(db, column, world["offering"].id, s2.id)
        assert Decimal(str(res1["score"])) == Decimal("70.00")
        assert Decimal(str(res2["score"])) == Decimal("60.00")


# ── BIZ-05: Cross-teacher offering leak in unified/options ───────────────────


def test_biz05_unified_options_isolates_teacher_offerings(client, db_session_factory):
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz05")
        teacher_b = _make_user(db, "core_teacher_biz05_b", role="teacher")
        other_offering = CourseOffering(
            course_id=world["course"].id,
            academic_term_id=world["term"].id,
            teacher_id=teacher_b.id,
            code="OFF-BIZ05-OTHER",
            name="他师教学班",
            status="active",
        )
        db.add(other_offering)
        db.commit()
        my_offering_id = world["offering"].id
        other_offering_id = other_offering.id
        teacher_a_name = world["teacher"].username

    resp = client.get("/api/v1/submissions/unified/options", headers=_headers(client, teacher_a_name))
    assert resp.status_code == 200, resp.text
    offering_ids = [item["id"] for item in resp.json()["offerings"]]
    assert my_offering_id in offering_ids
    assert other_offering_id not in offering_ids


# ── BIZ-07: Closed-term read-only enforcement on ai_grading write routes ─────


def test_biz07_ai_grading_write_routes_enforce_closed_term_for_teacher_and_admin(
    client, db_session_factory, test_settings
):
    test_settings.ai_enabled = True
    test_settings.ai_api_key = SecretStr("sk-test-key")
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz07", term_status="closed")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="已关闭学期考试",
            status="draft",
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        eq = ExamQuestion(
            exam_id=exam.id,
            question_type="code",
            prompt="写一个函数",
            correct_answer={},
            starter_code="def solve(x):\n    pass\n",
            grading_mode="active",
            points=20.0,
            order_index=0,
        )
        db.add(eq)
        db.flush()
        rubric = QuestionRubric(
            exam_question_id=eq.id,
            version=1,
            status="draft",
            source_hash="b" * 64,
            source_snapshot={"prompt": "p"},
            rubric_json=_valid_rubric_doc(),
            model_name="deepseek-chat",
        )
        db.add(rubric)
        db.flush()
        job = AiGradingSetupJob(
            question_kind="exam",
            question_id=eq.id,
            teacher_id=world["teacher"].id,
            stage="draft_ready",
            progress=100,
            active_key=f"exam:{eq.id}",
            draft_rubric_id=rubric.id,
            draft_revision=1,
            draft_test_groups=_valid_test_groups(),
        )
        db.add(job)
        db.commit()
        eq_id, rubric_id, job_id = eq.id, rubric.id, job.id
        teacher_name, admin_name = world["teacher"].username, world["admin"].username

    for username in (teacher_name, admin_name):
        hdrs = _headers(client, username)
        r = client.put(
            f"/api/v1/ai-grading/questions/exam/{eq_id}/config",
            headers=hdrs,
            json={"grading_mode": "legacy", "teacher_constraints": {}, "test_groups": [], "score_cap_rules": []},
        )
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.post(f"/api/v1/ai-grading/questions/exam/{eq_id}/rubrics/generate", headers=hdrs)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.patch(f"/api/v1/ai-grading/rubrics/{rubric_id}", headers=hdrs, json=_valid_rubric_doc())
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.post(f"/api/v1/ai-grading/rubrics/{rubric_id}/lock", headers=hdrs)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.post(
            "/api/v1/ai-grading/setup-jobs",
            headers=hdrs,
            json={"question_kind": "exam", "question_id": eq_id},
        )
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.patch(
            f"/api/v1/ai-grading/setup-jobs/{job_id}/draft",
            headers=hdrs,
            json={
                "expected_revision": 1,
                "rubric": _valid_rubric_doc(),
                "test_groups": _valid_test_groups(),
                "entry_function": "solve",
                "teacher_constraints": {},
                "compare_rules": {},
                "score_cap_rules": [],
            },
        )
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.post(f"/api/v1/ai-grading/setup-jobs/{job_id}/retry", headers=hdrs)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.post(
            f"/api/v1/ai-grading/setup-jobs/{job_id}/trial-runs",
            headers=hdrs,
            json={"expected_revision": 1, "code": "def solve(x): return x"},
        )
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text

        r = client.post(
            f"/api/v1/ai-grading/setup-jobs/{job_id}/enable",
            headers=hdrs,
            json={"expected_revision": 1},
        )
        assert r.status_code == 409 and r.json()["detail"]["code"] == "OFFERING_READ_ONLY", r.text


# ── BIZ-08 / DB-04 & BIZ-09: Archived gradebook & offering archive guard ─────


def test_biz08_db04_and_biz09_gradebook_archive_and_offering_archive_guard(client, db_session_factory):
    from app.services.gradebook_service import unpublished_gradebook_changes

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz08")
        book = Gradebook(offering_id=world["offering"].id, revision=2)
        db.add(book)
        db.flush()
        db.commit()
        offering_id, term_id, book_id = world["offering"].id, world["term"].id, book.id
        admin_name = world["admin"].username

    admin_headers = _headers(client, admin_name)

    # BIZ-09: Archiving offering with unpublished gradebook MUST be blocked with 409 UNPUBLISHED_GRADEBOOKS
    r = client.patch(
        f"/api/v1/offerings/{offering_id}",
        headers=admin_headers,
        json={"status": "archived", "reason": "尝试归档"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "UNPUBLISHED_GRADEBOOKS"

    # Simulate publish at rev 2, then archive bumping rev to 3 with source_snapshot_id=pub.id
    with db_session_factory() as db:
        book = db.get(Gradebook, book_id)
        pub = GradebookSnapshot(
            id="snap-pub-biz08",
            gradebook_id=book.id,
            revision=2,
            kind="published",
            payload={"book_revision": 2, "rows": []},
            payload_hash="1" * 64,
            reason="测试发布",
            actor_id=world["admin"].id,
        )
        db.add(pub)
        db.flush()
        book.published_snapshot_id = pub.id
        book.revision = 3
        arch = GradebookSnapshot(
            id="snap-arch-biz08",
            gradebook_id=book.id,
            revision=3,
            kind="archive",
            payload={"book_revision": 2, "rows": []},
            payload_hash="1" * 64,
            source_snapshot_id=pub.id,
            reason="测试归档",
            actor_id=world["admin"].id,
        )
        db.add(arch)
        db.commit()

        # BIZ-08/DB-04: archived published gradebook must NOT count as unpublished
        assert unpublished_gradebook_changes(db, term_id=term_id) == []
        assert unpublished_gradebook_changes(db, offering_id=offering_id) == []

        # Subsequent edit (rev 4) MUST count as unpublished again
        book.revision = 4
        db.commit()
        assert len(unpublished_gradebook_changes(db, offering_id=offering_id)) == 1
        book.revision = 3
        db.commit()

    # Now archiving the offering succeeds!
    r = client.patch(
        f"/api/v1/offerings/{offering_id}",
        headers=admin_headers,
        json={"status": "archived", "reason": "已发布归档"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "archived"


# ── BIZ-10 / DB-05 & DB-14(2): AI regrade appeal lifecycle & dedupe race ─────


def test_biz10_db05_ai_regrade_appeals_unstick_on_fail_review_and_override(
    client, db_session_factory, redis_client
):
    from app.services.ai_grading_queue import claim_ai_grade, fail_ai_grade, finish_ai_grade
    from app.services.appeal_service import resolve_regrading_appeals

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz10")
        a = Assignment(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="异议作业",
            status="published",
        )
        db.add(a)
        db.flush()
        q = JudgeQuestion(
            assignment_id=a.id,
            title="Q1",
            description="d",
            function_name="solve",
            hidden_tests="def test_x(): assert True",
            grading_mode="active",
        )
        db.add(q)
        db.flush()
        rubric = QuestionRubric(
            judge_question_id=q.id,
            version=1,
            status="locked",
            source_hash="c" * 64,
            source_snapshot={"title": "Q1"},
            rubric_json=_valid_rubric_doc(),
            model_name="deepseek-chat",
        )
        db.add(rubric)
        db.flush()
        sub = Submission(
            question_id=q.id,
            student_id=world["student"].id,
            code="def solve(x): return x",
            status="graded",
            grading_status="completed",
            score=75.0,
        )
        db.add(sub)
        db.flush()
        cg = CodeGrade(
            submission_id=sub.id,
            rubric_id=rubric.id,
            mode="active",
            status="queued",
            functional_score=60.0,
            robustness_score=10.0,
            algorithm_score=5.0,
            quality_score=0.0,
            final_score_100=75.0,
            deterministic_details={"groups": [{"id": "F1", "dimension": "F", "max_score": 60}]},
            attempt_count=2,
            result_revision=2,
        )
        db.add(cg)
        db.flush()
        appeal = GradeAppeal(
            target_kind="submission",
            target_id=sub.id,
            student_id=world["student"].id,
            code_grade_id=cg.id,
            result_revision_snapshot=1,
            score_before=75.0,
            score_max=100.0,
            reason="请重新评定算法分项说明" * 2,
            status="regrading",
            visible_at=_utc_now(),
            dedupe_key=f"submission:{sub.id}:1",
        )
        db.add(appeal)
        db.commit()
        cg_id, appeal_id, teacher_name = cg.id, appeal.id, world["teacher"].username

    # 1. Permanent fail_ai_grade reverts regrading appeal -> pending and syncs snapshot
    with db_session_factory() as db:
        token = claim_ai_grade(db, cg_id)
        assert token is not None
        fail_ai_grade(db, redis_client, cg_id, "AI 不可用", retryable=False, max_attempts=3)
        db.expire_all()
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "pending"
        assert ap.result_revision_snapshot == db.get(CodeGrade, cg_id).result_revision
        assert "重评未能完成" in (ap.handler_comment or "")

    # 2. finish_ai_grade(status="review_required") also reverts regrading -> pending
    with db_session_factory() as db:
        cg = db.get(CodeGrade, cg_id)
        cg.status = "queued"
        ap = db.get(GradeAppeal, appeal_id)
        ap.status = "regrading"
        db.commit()
        assert claim_ai_grade(db, cg_id) is not None
        assert finish_ai_grade(
            db, cg_id,
            {"status": "review_required", "needs_teacher_review": True, "review_reason": "需人工核对"},
        )
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "pending"
        assert ap.result_revision_snapshot == db.get(CodeGrade, cg_id).result_revision

    # 3. Manual override resolves a regrading appeal to adjusted
    with db_session_factory() as db:
        ap = db.get(GradeAppeal, appeal_id)
        ap.status = "regrading"
        rev = db.get(CodeGrade, cg_id).result_revision
        db.commit()

    teacher_headers = _headers(client, teacher_name)
    r = client.post(
        f"/api/v1/ai-grading/grades/{cg_id}/override",
        headers=teacher_headers,
        json={"expected_result_revision": rev, "final_score_100": "88", "reason": "教师复核改分"},
    )
    assert r.status_code == 200, r.text
    with db_session_factory() as db:
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "adjusted"
        assert ap.score_after == 88.0

    # 4. Manual confirm resolves a regrading appeal to upheld (score unchanged)
    with db_session_factory() as db:
        cg = db.get(CodeGrade, cg_id)
        cg.status = "review_required"
        cg.needs_teacher_review = True
        ap = db.get(GradeAppeal, appeal_id)
        ap.status = "regrading"
        ap.score_before = 88.0
        ap.score_after = None
        rev = cg.result_revision
        db.commit()

    r = client.post(
        f"/api/v1/ai-grading/grades/{cg_id}/confirm",
        headers=teacher_headers,
        json={"expected_result_revision": rev, "reason": "核对无误"},
    )
    assert r.status_code == 200, r.text
    with db_session_factory() as db:
        ap = db.get(GradeAppeal, appeal_id)
        assert ap.status == "upheld"
        assert ap.score_after == 88.0

    # 5. Withdrawn appeal is NOT revived by resolve_regrading_appeals
    with db_session_factory() as db:
        ap = db.get(GradeAppeal, appeal_id)
        ap.status = "withdrawn"
        ap.dedupe_key = None
        db.commit()
        assert resolve_regrading_appeals(db, cg_id) == []
        assert db.get(GradeAppeal, appeal_id).status == "withdrawn"


def test_db14_create_appeal_integrity_error_maps_to_409_without_burning_quota(
    db_session_factory, redis_client, monkeypatch
):
    from fastapi import HTTPException
    from app.services import appeal_service

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="db14ap")
        a = Assignment(course_id=world["course"].id, offering_id=world["offering"].id, title="A", status="published")
        db.add(a)
        db.flush()
        q = JudgeQuestion(assignment_id=a.id, title="Q", description="d", function_name="f", hidden_tests="pass")
        db.add(q)
        db.flush()
        rubric = QuestionRubric(
            judge_question_id=q.id, version=1, status="locked", source_hash="d" * 64,
            source_snapshot={}, rubric_json=_valid_rubric_doc(), model_name="deepseek-chat",
        )
        db.add(rubric)
        db.flush()
        sub = Submission(question_id=q.id, student_id=world["student"].id, code="x=1", status="graded", grading_status="completed", score=60.0)
        db.add(sub)
        db.flush()
        cg = CodeGrade(
            submission_id=sub.id, rubric_id=rubric.id, mode="active", status="completed",
            final_score_100=60.0, finished_at=_utc_now(),
        )
        db.add(cg)
        db.flush()
        existing = GradeAppeal(
            target_kind="submission", target_id=sub.id, student_id=world["student"].id,
            code_grade_id=cg.id, result_revision_snapshot=0, score_before=60.0, score_max=100.0,
            reason="首次申诉理由超过二十个字确保合法有效", status="pending",
            visible_at=_utc_now(),
            dedupe_key=f"submission:{sub.id}:0",
        )
        db.add(existing)
        db.commit()
        sub_id, student_id = sub.id, world["student"].id

    # Simulate race where initial pre-check misses existing row and flush hits IntegrityError
    with db_session_factory() as db:
        student = db.get(User, student_id)
        real_scalar = db.scalar
        first_dedupe_lookup = {"done": False}

        def racy_scalar(stmt, *args, **kwargs):
            if not first_dedupe_lookup["done"] and "dedupe_key" in str(stmt):
                first_dedupe_lookup["done"] = True
                return None
            return real_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", racy_scalar)
        with pytest.raises(HTTPException) as exc_info:
            appeal_service.create_appeal(
                db,
                redis_client,
                student=student,
                target_kind="submission",
                target_id=sub_id,
                reason="并发二次点击的申诉理由也要超过二十个字符确保通过校验",
                window_days=7,
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "APPEAL_DUPLICATE"
        daily_key = f"appeal:daily:{student_id}:{_utc_now().date().isoformat()}"
        assert redis_client.get(daily_key) is None


# ── BIZ-11: enroll_course with closed-term offering only ─────────────────────


def test_biz11_enroll_course_closed_term_returns_409_not_500(client, db_session_factory):
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz11", term_status="closed")
        # Course itself has no academic_term_id so _ensure_course_term_writable passes,
        # while the student's only OfferingEnrollment is in a closed term.
        world["course"].academic_term_id = None
        db.commit()
        course_id, student_name = world["course"].id, world["student"].username

    r = client.post(f"/api/v1/courses/{course_id}/enroll", headers=_headers(client, student_name))
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "OFFERING_READ_ONLY"


# ── BIZ-12: Dashboard surfaces non-AI ExamSubmission(status='review_required') ─


def test_biz12_teacher_dashboard_surfaces_non_ai_exam_review_required(client, db_session_factory):
    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz12")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="非AI待复核考试",
            status="published",
            start_at=now - timedelta(hours=2),
            end_at=now + timedelta(hours=2),
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        db.add(
            ExamSubmission(
                exam_id=exam.id,
                student_id=world["student"].id,
                status="review_required",
                review_reason="判题系统错误",
                review_required_at=now - timedelta(minutes=10),
                submitted_at=now - timedelta(minutes=15),
            )
        )
        db.commit()
        teacher_name, exam_id = world["teacher"].username, exam.id

    hdrs = _headers(client, teacher_name)
    counts = client.get("/api/v1/dashboard/teacher/counts", headers=hdrs).json()
    assert counts["pending_review_count"] == 1
    breakdown = {item["key"]: item for item in counts["pending_breakdown"]}
    assert breakdown["exam_manual_review"]["count"] == 1

    dash = client.get("/api/v1/dashboard/teacher", headers=hdrs).json()
    assert dash["summary"]["pending_review_count"] == 1
    assert any(
        w["kind"] == "exam_manual_review" and w["id"] == exam_id and w["count"] == 1
        for w in dash["work_items"]
    )
    assert dash["course_health"][0]["pending_review_count"] == 1


# ── BIZ-13: Announcements for draft/archived courses hidden from students ────


def test_biz13_student_announcements_hide_draft_and_archived_courses(client, db_session_factory):
    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz13")
        world["course"].status = "draft"
        ann_course = Announcement(
            scope="course",
            course_id=world["course"].id,
            title="草稿课程公告",
            content="不应泄露",
            priority="normal",
            author_id=world["teacher"].id,
            published_at=now - timedelta(minutes=5),
        )
        ann_off = Announcement(
            scope="offering",
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="草稿课程班级公告",
            content="不应泄露",
            priority="normal",
            author_id=world["teacher"].id,
            published_at=now - timedelta(minutes=5),
        )
        db.add_all([ann_course, ann_off])
        db.commit()
        course_id, student_name = world["course"].id, world["student"].username

    from app.services.announcement_service import list_visible_announcements, unread_announcement_count

    hdrs = _headers(client, student_name)
    dash = client.get("/api/v1/dashboard/student", headers=hdrs).json()
    titles = [item["title"] for item in dash["announcements"]]
    assert "草稿课程公告" not in titles
    assert "草稿课程班级公告" not in titles
    with db_session_factory() as db:
        student = db.scalar(select(User).where(User.username == student_name))
        assert [a.title for a in list_visible_announcements(db, student, _utc_now())] == []
        assert unread_announcement_count(db, student, _utc_now()) == 0

    with db_session_factory() as db:
        db.get(Course, course_id).status = "archived"
        db.commit()
    dash = client.get("/api/v1/dashboard/student", headers=hdrs).json()
    titles = [item["title"] for item in dash["announcements"]]
    assert "草稿课程公告" not in titles
    assert "草稿课程班级公告" not in titles
    with db_session_factory() as db:
        student = db.scalar(select(User).where(User.username == student_name))
        assert [a.title for a in list_visible_announcements(db, student, _utc_now())] == []
        assert unread_announcement_count(db, student, _utc_now()) == 0


# ── BIZ-14 / DB-15: Lab appeal staleness & expected_result_revision ──────────


def test_biz14_db15_lab_appeal_staleness_and_expected_revision(client, db_session_factory):
    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz14")
        tmpl = NotebookTemplate(name="T", owner_id=world["teacher"].id)
        db.add(tmpl)
        db.flush()
        tv = NotebookTemplateVersion(
            template_id=tmpl.id,
            version_number=1,
            sha256="a" * 64,
            cells=[],
            cell_order=[],
            published_by_id=world["teacher"].id,
        )
        db.add(tv)
        db.flush()
        mod = ExperimentModule(
            name="LabMod",
            owner_id=world["teacher"].id,
            template_id=tmpl.id,
            status="published",
        )
        db.add(mod)
        db.flush()
        rec = ExperimentRecord(
            student_id=world["student"].id,
            offering_id=world["offering"].id,
            module_id=mod.id,
            template_version_id=tv.id,
            status="submitted",
            cells_outputs={},
            scope_key=f"offering:{world['offering'].id}",
        )
        db.add(rec)
        db.flush()
        esub = ExperimentSubmission(
            record_id=rec.id,
            attempt_number=1,
            cells_snapshot={},
            outputs_snapshot={},
            score=70.0,
            submitted_at=now - timedelta(hours=1),
        )
        db.add(esub)
        db.flush()
        assess = LabAssessment(
            entry_key=f"module:{mod.id}",
            owner_id=world["teacher"].id,
            status="published",
            config={},
        )
        db.add(assess)
        db.flush()
        rev1 = LabGradeRevision(
            submission_id=esub.id,
            assessment_id=assess.id,
            source="automatic",
            total=70.0,
            published_at=now - timedelta(minutes=30),
        )
        db.add(rev1)
        db.flush()
        lab_sub = LabSubmission(
            submission_id=esub.id,
            assessment_id=assess.id,
            published_grade_id=rev1.id,
            submission_hash="h" * 64,
        )
        db.add(lab_sub)
        db.commit()
        esub_id, assess_id, rev1_id = esub.id, assess.id, rev1.id
        student_name, teacher_name = world["student"].username, world["teacher"].username

    s_hdrs = _headers(client, student_name)
    t_hdrs = _headers(client, teacher_name)
    created = client.post(
        "/api/v1/appeals",
        headers=s_hdrs,
        json={"target_kind": "lab_submission", "target_id": esub_id, "reason": "实验指标计算结果偏低，请老师结合提交记录人工复核一下得分"},
    )
    assert created.status_code == 201, created.text
    appeal_id = created.json()["id"]

    # 1. Missing expected_result_revision -> 422
    r = client.post(
        f"/api/v1/appeals/{appeal_id}/handle",
        headers=t_hdrs,
        json={"action": "adjust", "comment": "改分", "score": 82},
    )
    assert r.status_code == 422 and r.json()["detail"]["code"] == "APPEAL_EXPECTED_REVISION_REQUIRED"

    # 2. Wrong expected_result_revision -> 409 RESULT_REVISION_CONFLICT
    r = client.post(
        f"/api/v1/appeals/{appeal_id}/handle",
        headers=t_hdrs,
        json={"action": "adjust", "comment": "改分", "score": 82, "expected_result_revision": rev1_id + 99},
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "RESULT_REVISION_CONFLICT"

    # 3. Publish a newer LabGradeRevision -> adjust & regrade fail with 409 APPEAL_RESULT_CHANGED
    with db_session_factory() as db:
        rev2 = LabGradeRevision(
            submission_id=esub_id,
            assessment_id=assess_id,
            source="manual",
            total=85.0,
            published_at=_utc_now(),
        )
        db.add(rev2)
        db.flush()
        db.get(LabSubmission, esub_id).published_grade_id = rev2.id
        db.get(ExperimentSubmission, esub_id).score = 85.0
        db.commit()
        rev2_id = rev2.id

    for action in ("adjust", "regrade"):
        payload = {"action": action, "comment": "尝试处理旧异议"}
        if action == "adjust":
            payload.update(score=82, expected_result_revision=rev2_id)
        r = client.post(f"/api/v1/appeals/{appeal_id}/handle", headers=t_hdrs, json=payload)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "APPEAL_RESULT_CHANGED", r.text

    # Uphold still closes the stale appeal with the latest score
    r = client.post(
        f"/api/v1/appeals/{appeal_id}/handle",
        headers=t_hdrs,
        json={"action": "uphold", "comment": "已更新为最新分"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["score_after"] == 85.0


# ── BIZ-15 / DB-06: Admin review override settles PracticeStudentStat & Badge ─


def test_biz15_db06_practice_override_settles_stats_and_badges(client, db_session_factory):
    from app.services import grading_version_service as gv

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz15")
        pp = PracticeProblem(
            title="练习徽章结算题",
            prompt="实现 solve",
            grading_mode="ai",
            function_name="solve",
            status="published",
            created_by_id=world["admin"].id,
        )
        db.add(pp)
        db.flush()
        rubric = QuestionRubric(
            practice_problem_id=pp.id, version=1, status="locked", source_hash="f" * 64,
            source_snapshot={}, rubric_json=_valid_rubric_doc(), model_name="deepseek-chat",
        )
        db.add(rubric)
        db.flush()
        ver = gv.create_draft(
            db, question_kind="practice_problem", question_id=pp.id,
            payload={
                "groups": [
                    {"id": "F1", "name": "F", "dimension": "F", "max_score": 60,
                     "cases": [{"id": "c1", "input": {"t": "int", "v": 1}, "expected": {"t": "int", "v": 1}}]},
                    {"id": "R1", "name": "R", "dimension": "R", "max_score": 10,
                     "cases": [{"id": "c2", "input": {"t": "int", "v": 0}, "expected": {"t": "int", "v": 0}}]},
                ]
            },
            entry_function="solve", rubric_id=rubric.id, grading_mode_snapshot="active",
        )
        gv.confirm_version(db, ver, confirm_isolated_case_v2=True)
        gv.activate_version(db, ver)
        pp.current_grading_version_id = ver.id
        ps = PracticeSubmission(
            problem_id=pp.id,
            student_id=world["student"].id,
            code="def solve(x): return x",
            client_request_id="req-biz15",
            request_digest="e" * 64,
            grading_mode="ai",
            grading_version_id=ver.id,
            grading_status="review_required",
            score=None,
        )
        db.add(ps)
        db.flush()
        cg = CodeGrade(
            practice_submission_id=ps.id,
            rubric_id=rubric.id,
            mode="active",
            status="review_required",
            needs_teacher_review=True,
            functional_score=60.0,
            robustness_score=10.0,
            deterministic_details={"groups": [{"id": "F1"}]},
            result_revision=0,
        )
        db.add(cg)
        db.commit()
        cg_id, student_id, admin_name = cg.id, world["student"].id, world["admin"].username

    r = client.post(
        f"/api/v1/ai-grading/grades/{cg_id}/override",
        headers=_headers(client, admin_name),
        json={"expected_result_revision": 0, "final_score_100": "90", "reason": "管理员复核通过"},
    )
    assert r.status_code == 200, r.text
    with db_session_factory() as db:
        stat = db.scalar(
            select(PracticeStudentStat).where(
                PracticeStudentStat.student_id == student_id,
                PracticeStudentStat.scope_kind == "platform",
                PracticeStudentStat.board_kind == "ai",
            )
        )
        assert stat is not None and stat.solved_count == 1
        badge = db.scalar(
            select(PracticeBadgeAward).where(
                PracticeBadgeAward.student_id == student_id,
                PracticeBadgeAward.badge_key == "first_solved",
            )
        )
        assert badge is not None


# ── BIZ-16 & BIZ-17 & DB-09 & DB-13 & UI-12 & UI-25: Exams ──────────────────


def test_biz16_takeover_exam_blocked_in_closed_term(client, db_session_factory):
    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz16", term_status="closed")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="已结课考试",
            status="published",
            start_at=now - timedelta(minutes=10),
            end_at=now + timedelta(hours=1),
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        db.add(
            ExamSubmission(
                exam_id=exam.id,
                student_id=world["student"].id,
                status="started",
                started_at=now - timedelta(minutes=5),
                expires_at=now + timedelta(minutes=55),
                write_generation=1,
            )
        )
        db.commit()
        exam_id, student_name = exam.id, world["student"].username

    r = client.post(
        f"/api/v1/exams/{exam_id}/takeover",
        headers=_headers(client, student_name),
        json={"current_password": "Passw0rd!", "expected_write_generation": 1, "device_id": "dev-2"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "OFFERING_READ_ONLY"


def test_biz17_refresh_exam_totals_uses_decimal_sum(db_session_factory):
    from app.services.exam_grading import refresh_exam_totals

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="biz17")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="十进制舍入考试",
            status="published",
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        q1 = ExamQuestion(exam_id=exam.id, question_type="single_choice", prompt="q1", correct_answer={}, points=5.0)
        q2 = ExamQuestion(exam_id=exam.id, question_type="single_choice", prompt="q2", correct_answer={}, points=5.0)
        db.add_all([q1, q2])
        db.flush()
        sub = ExamSubmission(exam_id=exam.id, student_id=world["student"].id, status="graded", score=0.0)
        db.add(sub)
        db.flush()
        # In binary float, 2.3 + 0.05 == 2.3499999999999996 -> rounds down to 2.3; Decimal gives 2.4!
        db.add_all([
            ExamAnswer(submission_id=sub.id, question_id=q1.id, score=2.3, grading_status="completed"),
            ExamAnswer(submission_id=sub.id, question_id=q2.id, score=0.05, grading_status="completed"),
        ])
        db.commit()

        assert refresh_exam_totals(sub.id, db) is True
        db.commit()
        assert db.get(ExamSubmission, sub.id).score == 2.4
        grade = db.scalar(select(ExamGrade).where(ExamGrade.exam_id == exam.id, ExamGrade.student_id == world["student"].id))
        assert grade.score == 2.4


def test_db09_extend_exam_submission_rechecks_locked_state(db_session_factory):
    from fastapi import HTTPException
    from app.services.exam_service import extend_exam_submission

    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="db09")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="延时锁测试",
            status="published",
            start_at=now - timedelta(minutes=10),
            end_at=now + timedelta(hours=1),
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        sub = ExamSubmission(
            exam_id=exam.id,
            student_id=world["student"].id,
            status="started",
            started_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(minutes=30),
        )
        db.add(sub)
        db.commit()
        sub_id, teacher_id = sub.id, world["teacher"].id

    # Session 1 holds stale snapshot with status='started'
    with db_session_factory() as db1:
        stale_sub = db1.get(ExamSubmission, sub_id)
        teacher = db1.get(User, teacher_id)
        assert stale_sub.status == "started"

        # Session 2 submits the exam concurrently
        with db_session_factory() as db2:
            live = db2.get(ExamSubmission, sub_id)
            live.status = "submitted"
            db2.commit()

        # extend_exam_submission must re-read locked row and reject as SUBMISSION_NOT_ACTIVE
        with pytest.raises(HTTPException) as exc_info:
            extend_exam_submission(stale_sub, 10, teacher, db1)
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "SUBMISSION_NOT_ACTIVE"


def test_db13_start_exam_binds_device_token_atomically_and_handles_integrity_error(
    client, db_session_factory, monkeypatch
):
    from app.services.exam_service import start_exam as svc_start_exam

    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="db13")
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="原子设备令牌测试",
            status="published",
            start_at=now - timedelta(minutes=5),
            end_at=now + timedelta(hours=1),
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        db.add(ExamQuestion(exam_id=exam.id, question_type="single_choice", prompt="q", correct_answer={"value": "A"}, options=[{"key": "A", "label": "A"}], points=10.0))
        db.commit()
        exam_id, student_id, student_name = exam.id, world["student"].id, world["student"].username

    # Direct svc_start_exam persists active_device_token_hash in the same creation tx
    with db_session_factory() as db:
        exam_obj = db.get(Exam, exam_id)
        student_obj = db.get(User, student_id)
        sub, token = svc_start_exam(exam_obj, student_obj, db, return_device_token=True)
        assert token is not None
        assert sub.active_device_token_hash is not None
        # Second call returns (existing, None)
        sub2, token2 = svc_start_exam(exam_obj, student_obj, db, return_device_token=True)
        assert sub2.id == sub.id
        assert token2 is None

    # Simulate IntegrityError on uq_exam_student during concurrent start
    with db_session_factory() as db:
        exam_obj = db.get(Exam, exam_id)
        student_obj = db.get(User, student_id)
        real_scalar = db.scalar
        skipped = {"once": False}

        def racy_scalar(stmt, *args, **kwargs):
            if not skipped["once"] and "exam_submissions" in str(stmt):
                skipped["once"] = True
                return None
            return real_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", racy_scalar)
        sub3, token3 = svc_start_exam(exam_obj, student_obj, db, return_device_token=True)
        assert sub3.id == sub.id
        assert token3 is None


# ── DB-01: Deleting draft exam question / assignment / judge question ────────


def test_db01_delete_draft_exam_and_assignment_cleans_setup_trials_and_practice_fk(
    client, db_session_factory
):
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="db01")
        # 1. Draft Exam + Question + Rubric + SetupJob + TrialRun
        exam = Exam(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="删除测试考试",
            status="draft",
            duration_minutes=60,
            created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        eq = ExamQuestion(exam_id=exam.id, question_type="code", prompt="code", correct_answer={}, points=10.0, order_index=0)
        db.add(eq)
        db.flush()
        eq_rubric = QuestionRubric(
            exam_question_id=eq.id, version=1, status="draft", source_hash="1" * 64,
            source_snapshot={}, rubric_json=_valid_rubric_doc(), model_name="deepseek-chat",
        )
        db.add(eq_rubric)
        db.flush()
        eq_job = AiGradingSetupJob(
            question_kind="exam", question_id=eq.id, teacher_id=world["teacher"].id,
            stage="generating_rubric", active_key=f"exam:{eq.id}", draft_rubric_id=eq_rubric.id,
        )
        db.add(eq_job)
        db.flush()
        eq_trial = RubricTrialRun(
            job_id=eq_job.id, question_kind="exam", question_id=eq.id,
            teacher_id=world["teacher"].id, draft_rubric_id=eq_rubric.id,
            code="x=1", status="completed", stage="completed",
        )
        db.add(eq_trial)

        # 2. Draft Assignment + 2 JudgeQuestions + SetupJob + TrialRun + PracticeProblem FK
        asgn = Assignment(
            course_id=world["course"].id,
            offering_id=world["offering"].id,
            title="删除测试作业",
            status="draft",
        )
        db.add(asgn)
        db.flush()
        jq1 = JudgeQuestion(assignment_id=asgn.id, title="JQ1", description="d", function_name="f", hidden_tests="pass")
        jq2 = JudgeQuestion(assignment_id=asgn.id, title="JQ2", description="d", function_name="g", hidden_tests="pass")
        db.add_all([jq1, jq2])
        db.flush()
        jq_rubric = QuestionRubric(
            judge_question_id=jq1.id, version=1, status="draft", source_hash="2" * 64,
            source_snapshot={}, rubric_json=_valid_rubric_doc(), model_name="deepseek-chat",
        )
        db.add(jq_rubric)
        db.flush()
        jq_job = AiGradingSetupJob(
            question_kind="assignment", question_id=jq1.id, teacher_id=world["teacher"].id,
            stage="generating_test_groups", active_key=f"assignment:{jq1.id}", draft_rubric_id=jq_rubric.id,
        )
        db.add(jq_job)
        db.flush()
        jq_trial = RubricTrialRun(
            job_id=jq_job.id, question_kind="assignment", question_id=jq1.id,
            teacher_id=world["teacher"].id, draft_rubric_id=jq_rubric.id,
            code="x=1", status="completed", stage="completed",
        )
        db.add(jq_trial)
        pp1 = PracticeProblem(
            title="复制自JQ1", prompt="p", source_kind="from_assignment",
            source_judge_question_id=jq1.id, created_by_id=world["admin"].id,
        )
        pp2 = PracticeProblem(
            title="复制自JQ2", prompt="p", source_kind="from_assignment",
            source_judge_question_id=jq2.id, created_by_id=world["admin"].id,
        )
        db.add_all([pp1, pp2])
        db.commit()
        ids = {
            "exam": exam.id, "eq": eq.id, "eq_job": eq_job.id,
            "asgn": asgn.id, "jq1": jq1.id, "jq_job": jq_job.id,
            "pp1": pp1.id, "pp2": pp2.id, "teacher": world["teacher"].username,
        }

    hdrs = _headers(client, ids["teacher"])

    # Active setup job blocks delete with 409
    assert client.delete(f"/api/v1/exams/{ids['exam']}/questions/{ids['eq']}", headers=hdrs).status_code == 409
    assert client.delete(f"/api/v1/assignments/{ids['asgn']}/questions/{ids['jq1']}", headers=hdrs).status_code == 409
    assert client.delete(f"/api/v1/assignments/{ids['asgn']}", headers=hdrs).status_code == 409

    # Once setup jobs finish (draft_ready), delete succeeds cleanly without FK 500
    with db_session_factory() as db:
        db.get(AiGradingSetupJob, ids["eq_job"]).stage = "draft_ready"
        db.get(AiGradingSetupJob, ids["jq_job"]).stage = "draft_ready"
        db.commit()

    assert client.delete(f"/api/v1/exams/{ids['exam']}/questions/{ids['eq']}", headers=hdrs).status_code == 204
    assert client.delete(f"/api/v1/assignments/{ids['asgn']}/questions/{ids['jq1']}", headers=hdrs).status_code == 204
    assert client.delete(f"/api/v1/assignments/{ids['asgn']}", headers=hdrs).status_code == 204

    with db_session_factory() as db:
        assert db.get(AiGradingSetupJob, ids["eq_job"]) is None
        assert db.get(AiGradingSetupJob, ids["jq_job"]) is None
        assert db.get(PracticeProblem, ids["pp1"]).source_judge_question_id is None
        assert db.get(PracticeProblem, ids["pp2"]).source_judge_question_id is None


# ── DB-07 & DB-14(3): Grading version & rubric concurrency safety ────────────


def test_db07_practice_grading_version_locking_and_recheck(db_session_factory):
    from app.services import grading_version_service as gv

    with db_session_factory() as db:
        admin = _make_user(db, "core_admin_db07", role="admin")
        pp = PracticeProblem(title="P", prompt="p", grading_mode="deterministic", created_by_id=admin.id)
        db.add(pp)
        db.commit()
        pp_id = pp.id

    payload = {"binary_cases": [{"id": "c1", "input": {"t": "int", "v": 1}, "expected": {"t": "int", "v": 1}}]}
    with db_session_factory() as db:
        v1 = gv.create_draft(db, question_kind="practice_problem", question_id=pp_id, payload=payload, entry_function="solve", grading_mode_snapshot="legacy")
        v2 = gv.create_draft(db, question_kind="practice_problem", question_id=pp_id, payload=payload, entry_function="solve", grading_mode_snapshot="legacy")
        assert (v1.version, v2.version) == (1, 2)
        gv.confirm_version(db, v1, confirm_isolated_case_v2=True)
        gv.activate_version(db, v1)
        gv.confirm_version(db, v2, confirm_isolated_case_v2=True)
        gv.activate_version(db, v2)
        db.commit()
        assert db.get(JudgeGradingVersion, v1.id).status == "retired"
        assert db.get(JudgeGradingVersion, v2.id).status == "active"

        # Stale draft object whose DB status changed to 'active' must be rejected by _lock_task_version
        v3 = gv.create_draft(db, question_kind="practice_problem", question_id=pp_id, payload=payload, entry_function="solve", grading_mode_snapshot="legacy")
        db.commit()
        v3_id = v3.id

    with db_session_factory() as db1:
        stale_v3 = db1.get(JudgeGradingVersion, v3_id)
        with db_session_factory() as db2:
            live = db2.get(JudgeGradingVersion, v3_id)
            live.status = "confirmed"
            db2.commit()
        with pytest.raises(gv.GradingVersionError, match="状态已变化"):
            gv.confirm_version(db1, stale_v3, confirm_isolated_case_v2=True)


def test_db14_rubric_version_allocated_after_chat_json_and_lock_supersedes(db_session_factory):
    from app.services import rubric_service

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="db14rub")
        a = Assignment(course_id=world["course"].id, offering_id=world["offering"].id, title="R", status="draft")
        db.add(a)
        db.flush()
        jq = JudgeQuestion(assignment_id=a.id, title="RQ", description="d", function_name="f", hidden_tests="pass")
        db.add(jq)
        db.commit()
        jq_id = jq.id

    class InterleavingClient:
        _settings = SimpleNamespace(ai_model="deepseek-chat")

        def chat_json(self, messages, *, operation=None):
            # Insert version 1 in a separate session DURING chat_json;
            # generate_rubric must allocate version 2 AFTER chat_json returns!
            with db_session_factory() as db2:
                db2.add(
                    QuestionRubric(
                        judge_question_id=jq_id, version=1, status="locked",
                        source_hash="a" * 64, source_snapshot={}, rubric_json=_valid_rubric_doc(),
                        model_name="deepseek-chat",
                    )
                )
                db2.commit()
            return _valid_rubric_doc()

    with db_session_factory() as db:
        rubric = rubric_service.generate_rubric(
            db, InterleavingClient(), kind="assignment", question_id=jq_id,
            snapshot={"title": "RQ", "description": "d", "function_name": "f", "is_exam": False,
                      "teacher_constraints": {}, "test_groups": [], "reference_solution": None},
        )
        assert rubric.version == 2
        db.commit()
        locked = rubric_service.lock_rubric(db, rubric.id)
        assert locked.status == "locked"
        statuses = {
            r.version: r.status
            for r in db.scalars(select(QuestionRubric).where(QuestionRubric.judge_question_id == jq_id)).all()
        }
        assert statuses == {1: "superseded", 2: "locked"}


# ── RT-02: DoD bind-mount workdir/host_workdir in preflight & sample_run ─────


def test_rt02_sample_run_uses_judge_work_dir_and_mapped_host_workdir(
    client, db_session_factory, monkeypatch, tmp_path, test_settings
):
    work_root = tmp_path / "container-work"
    host_root = tmp_path / "nonexistent-host-work"
    work_root.mkdir()
    test_settings.judge_work_dir = str(work_root)
    test_settings.judge_host_work_dir = str(host_root)

    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="rt02")
        asgn = Assignment(
            course_id=world["course"].id, offering_id=world["offering"].id,
            title="DoD自测作业", status="published",
        )
        db.add(asgn)
        db.flush()
        jq = JudgeQuestion(
            assignment_id=asgn.id, title="Q", description="d", function_name="add",
            hidden_tests="def test_h(): assert add(1,1)==2",
            public_cases=[{"input": {"args": [1, 2]}, "expected": 3}],
        )
        db.add(jq)
        db.commit()
        jq_id, student_name = jq.id, world["student"].username

    seen = {}

    def fake_docker(workdir, settings, timeout_s, mem_mb, test_filename="test_sample.py",
                    host_workdir=None, image_ref=None, extra_args=None):
        seen["workdir"] = Path(workdir)
        seen["host_workdir"] = Path(host_workdir) if host_workdir else None
        assert (Path(workdir) / test_filename).exists()
        return "1 passed in 0.01s\n", "", 0, 10

    monkeypatch.setattr("app.api.judge._run_docker_pytest", fake_docker)
    r = client.post(
        f"/api/v1/judge/questions/{jq_id}/sample-run",
        headers=_headers(client, student_name),
        json={"question_id": jq_id, "code": "def add(a, b):\n    return a + b\n"},
    )
    assert r.status_code == 200, r.text
    assert seen["workdir"].is_relative_to(work_root)
    rel = seen["workdir"].relative_to(work_root)
    assert seen["host_workdir"] == host_root / rel
    assert not host_root.exists()


# ── RT-12: Atomic rate limiter & TTL == -1 repair ────────────────────────────


def test_rt12_generation_rate_limit_repairs_negative_ttl_and_enforces_cap():
    from fastapi import HTTPException
    from app.api.ai_grading import _check_generation_rate_limit

    class StubRedis:
        def __init__(self):
            self.counts = {}
            self.ttls = {}

        def incr(self, key):
            self.counts[key] = self.counts.get(key, 0) + 1
            self.ttls.setdefault(key, -1)
            return self.counts[key]

        def ttl(self, key):
            return self.ttls.get(key, -2)

        def expire(self, key, seconds):
            self.ttls[key] = seconds
            return True

    r = StubRedis()
    key = "ai:gen:rubric:assignment:1:42"
    # Pre-seed corrupted key with count=2 and TTL=-1 (as if crashed between INCR and EXPIRE)
    r.counts[key] = 2
    r.ttls[key] = -1
    _check_generation_rate_limit(r, 42, "rubric:assignment:1")
    assert r.ttls[key] == 60
    assert r.counts[key] == 3

    _check_generation_rate_limit(r, 42, "rubric:assignment:1")
    _check_generation_rate_limit(r, 42, "rubric:assignment:1")
    with pytest.raises(HTTPException) as exc_info:
        _check_generation_rate_limit(r, 42, "rubric:assignment:1")
    assert exc_info.value.status_code == 429


# ── UI-12, UI-16, UI-25: read_only, student_no search, student_id filter ─────


def test_ui12_ui16_ui25_read_only_student_no_search_and_exam_student_id_filter(client, db_session_factory):
    now = _utc_now()
    with db_session_factory() as db:
        world = _seed_teaching_world(db, suffix="ui12", term_status="closed")
        s1 = world["student"]
        s2 = _make_user(db, "core_student_ui12_b", role="student")
        s2.student_no = "2026888888"
        db.add(
            OfferingEnrollment(
                offering_id=world["offering"].id, student_id=s2.id,
                status="active", origin="manual",
            )
        )
        asgn = Assignment(
            course_id=world["course"].id, offering_id=world["offering"].id,
            title="只读作业", status="published",
        )
        db.add(asgn)
        db.flush()
        jq = JudgeQuestion(assignment_id=asgn.id, title="JQ", description="d", function_name="f", hidden_tests="pass")
        db.add(jq)
        db.flush()
        rubric = QuestionRubric(
            judge_question_id=jq.id, version=1, status="locked", source_hash="9" * 64,
            source_snapshot={}, rubric_json=_valid_rubric_doc(), model_name="deepseek-chat",
        )
        db.add(rubric)
        db.flush()
        sub = Submission(
            question_id=jq.id, student_id=s2.id, code="x=1",
            status="graded", grading_status="completed", score=90.0,
        )
        db.add(sub)
        db.flush()
        cg = CodeGrade(
            submission_id=sub.id, rubric_id=rubric.id, mode="active",
            status="completed", final_score_100=90.0,
        )
        db.add(cg)

        exam = Exam(
            course_id=world["course"].id, offering_id=world["offering"].id,
            title="只读考试", status="published",
            start_at=now - timedelta(hours=2), end_at=now - timedelta(hours=1),
            duration_minutes=60, created_by_id=world["teacher"].id,
        )
        db.add(exam)
        db.flush()
        eq = ExamQuestion(exam_id=exam.id, question_type="single_choice", prompt="q", correct_answer={}, points=10.0)
        db.add(eq)
        db.flush()
        es1 = ExamSubmission(
            exam_id=exam.id, student_id=s1.id, status="graded", score=10.0,
            grading_version_map={str(eq.id): {"points": 10.0}},
        )
        es2 = ExamSubmission(
            exam_id=exam.id, student_id=s2.id, status="graded", score=8.0,
            grading_version_map={str(eq.id): {"points": 10.0}},
        )
        db.add_all([es1, es2])
        db.commit()
        ids = {
            "teacher": world["teacher"].username,
            "cg": cg.id,
            "sub": sub.id,
            "exam": exam.id,
            "es1": es1.id,
            "s2": s2.id,
        }

    hdrs = _headers(client, ids["teacher"])

    # UI-12: read_only=True on all 4 endpoints for closed-term offering
    r_cg = client.get(f"/api/v1/ai-grading/grades/{ids['cg']}", headers=hdrs)
    assert r_cg.status_code == 200 and r_cg.json()["read_only"] is True

    r_sub = client.get(f"/api/v1/judge/submissions/{ids['sub']}/teacher", headers=hdrs)
    assert r_sub.status_code == 200 and r_sub.json()["read_only"] is True

    r_eg = client.get(f"/api/v1/exams/{ids['exam']}/grades", headers=hdrs)
    assert r_eg.status_code == 200
    assert r_eg.json()["read_only"] is True
    assert r_eg.json()["exam"]["read_only"] is True
    assert r_eg.json()["total"] == 2

    r_egd = client.get(f"/api/v1/exams/{ids['exam']}/grades/{ids['es1']}", headers=hdrs)
    assert r_egd.status_code == 200
    assert r_egd.json()["read_only"] is True
    assert r_egd.json()["exam"]["read_only"] is True

    # UI-25: optional student_id filter on GET /exams/{id}/grades
    r_filtered = client.get(f"/api/v1/exams/{ids['exam']}/grades?student_id={ids['s2']}", headers=hdrs)
    assert r_filtered.status_code == 200
    assert r_filtered.json()["total"] == 1
    assert r_filtered.json()["items"][0]["student_id"] == ids["s2"]

    # UI-16: searching ai-grading/grades by numeric student_no via student_name works
    r_search = client.get("/api/v1/ai-grading/grades?student_name=2026888888", headers=hdrs)
    assert r_search.status_code == 200
    assert r_search.json()["total"] == 1
    assert r_search.json()["items"][0]["id"] == ids["cg"]
