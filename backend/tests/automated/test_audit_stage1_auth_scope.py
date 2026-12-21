"""Stage 1 audit regressions: collation, authZ scope isolation, and read-only guards."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects import mysql

from app.models import (
    AcademicTerm,
    Assignment,
    Chapter,
    CodeGrade,
    Course,
    CourseOffering,
    Exam,
    ExamAnswer,
    ExamAudienceStudent,
    ExamQuestion,
    ExamSubmission,
    GradeAppeal,
    JudgeQuestion,
    OfferingEnrollment,
    QuestionRubric,
    Submission,
    TeachingClass,
    User,
)
from app.services import grading_version_service as versions
from app.services.grading_values import encode_value
from app.services.unified_submission_service import _effective_teacher_review_exists
from conftest import auth_header, create_user, login


def _binary_payload(entry="solve"):
    return {
        "schema_version": 2,
        "entry_function": entry,
        "execution_model": "isolated_case_v2",
        "binary_cases": [
            {
                "id": "B1",
                "input": encode_value((1, 2)),
                "expected": encode_value(3),
                "compare": {"kind": "literal"},
            }
        ],
        "groups": [],
    }


def _active_payload(entry="solve"):
    return {
        "schema_version": 2,
        "entry_function": entry,
        "execution_model": "isolated_case_v2",
        "groups": [
            {
                "id": "F1",
                "name": "功能",
                "dimension": "F",
                "max_score": 60,
                "cases": [
                    {
                        "id": "F1-1",
                        "input": encode_value((1, 2)),
                        "expected": encode_value(3),
                        "compare": {"kind": "literal"},
                    }
                ],
            },
            {
                "id": "R1",
                "name": "边界",
                "dimension": "R",
                "max_score": 10,
                "cases": [
                    {
                        "id": "R1-1",
                        "input": encode_value((0, 0)),
                        "expected": encode_value(0),
                        "compare": {"kind": "literal"},
                    }
                ],
            },
        ],
    }


def _setup_two_parallel_offerings(db_session_factory):
    admin_id = create_user(db_session_factory, "admin_s1", "admin", real_name="管理员").id
    t1_id = create_user(db_session_factory, "t_scope_1", "teacher", real_name="教师甲").id
    t2_id = create_user(db_session_factory, "t_scope_2", "teacher", real_name="教师乙").id
    s1_id = create_user(db_session_factory, "s_scope_1", "student", real_name="学生甲").id
    s2_id = create_user(db_session_factory, "s_scope_2", "student", real_name="学生乙").id
    with db_session_factory() as db:
        db.get(User, s1_id).student_no = "20261001"
        db.get(User, s2_id).student_no = "20261002"
        term = AcademicTerm(
            name="2026秋", code="2026-FALL-S1", status="active",
            start_date=date(2026, 9, 1), end_date=date(2027, 1, 31),
        )
        db.add(term)
        db.flush()
        course = Course(title="并行班共享课", code="CS-S1", status="published", teacher_id=t1_id)
        db.add(course)
        db.flush()
        o1 = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=t1_id,
            code="CS-S1-01", name="甲班", status="active",
        )
        o2 = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=t2_id,
            code="CS-S1-02", name="乙班", status="active",
        )
        db.add_all([o1, o2])
        db.flush()
        db.add_all([
            OfferingEnrollment(
                offering_id=o1.id, student_id=s1_id, status="active",
                active_scope_key=f"{course.id}:{term.id}:{s1_id}", origin="manual",
            ),
            OfferingEnrollment(
                offering_id=o2.id, student_id=s2_id, status="active",
                active_scope_key=f"{course.id}:{term.id}:{s2_id}", origin="manual",
            ),
        ])
        db.commit()
        return {
            "admin_id": admin_id,
            "t1_id": t1_id, "t2_id": t2_id,
            "s1_id": s1_id, "s2_id": s2_id,
            "term_id": term.id, "course_id": course.id,
            "o1_id": o1.id, "o2_id": o2.id,
        }


def test_p1_01_mysql_collation_safe_compilation():
    compiled = str(_effective_teacher_review_exists().compile(dialect=mysql.dialect()))
    assert "CAST(audit_events.target_id AS BINARY)" in compiled
    assert "CAST(CAST(code_grades.id AS CHAR) AS BINARY)" in compiled


def test_p1_04_grading_versions_enforce_offering_readonly(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    t1_tok, _ = login(client, "t_scope_1")
    with db_session_factory() as db:
        assignment = Assignment(
            course_id=ctx["course_id"], offering_id=ctx["o1_id"],
            title="归档前作业", status="draft", created_by_id=ctx["t1_id"],
        )
        db.add(assignment)
        db.flush()
        jq = JudgeQuestion(
            assignment_id=assignment.id, title="Q1", description="add",
            function_name="solve", grading_mode="legacy", hidden_tests="",
        )
        exam = Exam(
            course_id=ctx["course_id"], offering_id=ctx["o1_id"],
            title="归档前考试", status="draft", created_by_id=ctx["t1_id"],
            duration_minutes=60,
        )
        db.add_all([jq, exam])
        db.flush()
        eq = ExamQuestion(
            exam_id=exam.id, question_type="code", prompt="add", points=10,
            correct_answer={"function_name": "solve"}, grading_mode="legacy",
        )
        db.add(eq)
        db.flush()
        jq_id, eq_id = jq.id, eq.id
        db.commit()

    # Archive offering
    admin_tok, _ = login(client, "admin_s1")
    arch = client.patch(
        f"/api/v1/offerings/{ctx['o1_id']}",
        headers=auth_header(admin_tok),
        json={"status": "archived", "reason": "结课归档"},
    )
    assert arch.status_code == 200, arch.text

    # Assignment & exam grading version writes must return 409 OFFERING_READ_ONLY
    r1 = client.post(
        f"/api/v1/judge/questions/{jq_id}/grading-versions",
        headers=auth_header(t1_tok),
        json={"payload": _binary_payload(), "entry_function": "solve"},
    )
    assert r1.status_code == 409, r1.text
    assert r1.json()["detail"]["code"] == "OFFERING_READ_ONLY"

    r2 = client.post(
        f"/api/v1/exams/questions/{eq_id}/grading-versions",
        headers=auth_header(t1_tok),
        json={"payload": _binary_payload(), "entry_function": "solve"},
    )
    assert r2.status_code == 409, r2.text
    assert r2.json()["detail"]["code"] == "OFFERING_READ_ONLY"


def test_p1_05_teacher_appeals_isolated_by_offering(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        a2 = Assignment(
            course_id=ctx["course_id"], offering_id=ctx["o2_id"],
            title="乙班作业", status="published", created_by_id=ctx["t2_id"],
        )
        db.add(a2)
        db.flush()
        q2 = JudgeQuestion(assignment_id=a2.id, title="Q2", description="d", function_name="solve", hidden_tests="")
        db.add(q2)
        db.flush()
        sub2 = Submission(
            question_id=q2.id, student_id=ctx["s2_id"], code="def solve(): return 1",
            status="accepted", grading_status="completed", score=80.0,
        )
        db.add(sub2)
        db.flush()
        rubric2 = QuestionRubric(
            judge_question_id=q2.id, version=1, status="locked",
            source_hash="hash-q2", source_snapshot={}, rubric_json={"criteria": []}, model_name="test-model",
        )
        db.add(rubric2)
        db.flush()
        cg2 = CodeGrade(
            submission_id=sub2.id, rubric_id=rubric2.id, mode="active", status="completed",
            final_score_100=80.0, result_revision=1, finished_at=now,
        )
        db.add(cg2)
        db.flush()
        appeal = GradeAppeal(
            student_id=ctx["s2_id"], target_kind="submission", target_id=sub2.id,
            code_grade_id=cg2.id, status="pending", reason="乙班学生的异议申请说明",
            score_before=80.0, score_max=100.0, result_revision_snapshot=1,
            visible_at=now,
        )
        db.add(appeal)
        db.commit()
        appeal_id = appeal.id

    t1_tok, _ = login(client, "t_scope_1")
    t2_tok, _ = login(client, "t_scope_2")

    res_t1 = client.get("/api/v1/appeals", headers=auth_header(t1_tok))
    assert res_t1.status_code == 200, res_t1.text
    assert res_t1.json()["items"] == []
    assert res_t1.json()["status_counts"]["open"] == 0

    handle_t1 = client.post(
        f"/api/v1/appeals/{appeal_id}/handle",
        headers=auth_header(t1_tok),
        json={"action": "uphold", "comment": "越权尝试处理"},
    )
    assert handle_t1.status_code == 403, handle_t1.text

    res_t2 = client.get("/api/v1/appeals", headers=auth_header(t2_tok))
    assert res_t2.status_code == 200, res_t2.text
    assert [item["id"] for item in res_t2.json()["items"]] == [appeal_id]


def test_p1_06_create_offering_rejects_legacy_class_binding(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    with db_session_factory() as db:
        legacy = TeachingClass(code="OLD-2026", name="旧教学班", academic_term_id=ctx["term_id"], status="active")
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id

    t1_tok, _ = login(client, "t_scope_1")
    res = client.post(
        "/api/v1/offerings",
        headers=auth_header(t1_tok),
        json={
            "code": "NEW-BIND",
            "name": "尝试绑定旧班",
            "course_id": ctx["course_id"],
            "academic_term_id": ctx["term_id"],
            "teacher_id": ctx["t1_id"],
            "teaching_class_id": legacy_id,
        },
    )
    assert res.status_code == 422, res.text
    assert res.json()["detail"]["code"] == "LEGACY_CLASS_BINDING_FORBIDDEN"


def test_p1_07_grading_version_rejects_foreign_rubric(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    with db_session_factory() as db:
        a1 = Assignment(course_id=ctx["course_id"], offering_id=ctx["o1_id"], title="A1", created_by_id=ctx["t1_id"])
        a2 = Assignment(course_id=ctx["course_id"], offering_id=ctx["o2_id"], title="A2", created_by_id=ctx["t2_id"])
        db.add_all([a1, a2])
        db.flush()
        q1 = JudgeQuestion(assignment_id=a1.id, title="Q1", description="d", function_name="solve", grading_mode="active", hidden_tests="")
        q2 = JudgeQuestion(assignment_id=a2.id, title="Q2", description="d", function_name="solve", grading_mode="active", hidden_tests="")
        db.add_all([q1, q2])
        db.flush()
        foreign_rubric = QuestionRubric(
            judge_question_id=q2.id, version=1, status="locked",
            source_hash="hash-foreign", source_snapshot={}, rubric_json={"criteria": []}, model_name="test-model",
        )
        db.add(foreign_rubric)
        db.commit()
        q1_id, foreign_rubric_id = q1.id, foreign_rubric.id

    t1_tok, _ = login(client, "t_scope_1")
    res = client.post(
        f"/api/v1/judge/questions/{q1_id}/grading-versions",
        headers=auth_header(t1_tok),
        json={
            "payload": _active_payload(),
            "entry_function": "solve",
            "rubric_id": foreign_rubric_id,
        },
    )
    assert res.status_code == 422, res.text

    # Also verify rubric_binding_ok directly rejects cross-question rubric
    with db_session_factory() as db:
        own_rubric = QuestionRubric(
            judge_question_id=q1_id, version=1, status="locked",
            source_hash="hash-own", source_snapshot={}, rubric_json={"criteria": []}, model_name="test-model",
        )
        db.add(own_rubric)
        db.flush()
        v = versions.create_draft(
            db, question_kind="assignment", question_id=q1_id,
            payload=_active_payload(), entry_function="solve",
            rubric_id=own_rubric.id, actor_id=ctx["t1_id"],
        )
        assert versions.rubric_binding_ok(db, v) is True
        # Tamper rubric_id to foreign rubric
        v.rubric_id = foreign_rubric_id
        assert versions.rubric_binding_ok(db, v) is False


def test_p2_09_and_p2_10_archived_offering_blocks_exam_question_and_metadata_edits(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    with db_session_factory() as db:
        exam = Exam(
            course_id=ctx["course_id"], offering_id=ctx["o1_id"],
            title="草稿考试", status="draft", created_by_id=ctx["t1_id"],
            duration_minutes=60,
        )
        db.add(exam)
        db.commit()
        exam_id = exam.id

    admin_tok, _ = login(client, "admin_s1")
    t1_tok, _ = login(client, "t_scope_1")

    assert client.patch(
        f"/api/v1/offerings/{ctx['o1_id']}",
        headers=auth_header(admin_tok),
        json={"status": "archived", "reason": "归档"},
    ).status_code == 200

    # P2-09: Archived offering must reject exam question creation even if exam is draft
    q_res = client.post(
        f"/api/v1/exams/{exam_id}/questions",
        headers=auth_header(t1_tok),
        json={
            "question_type": "single_choice",
            "prompt": "1+1=?",
            "points": 5,
            "options": {"A": "2", "B": "3"},
            "correct_answer": {"correct": ["A"]},
        },
    )
    assert q_res.status_code == 409, q_res.text
    assert q_res.json()["detail"]["code"] == "OFFERING_READ_ONLY"

    # P2-10: Archived offering must reject metadata-only PATCH (without reactivation)
    meta_res = client.patch(
        f"/api/v1/offerings/{ctx['o1_id']}",
        headers=auth_header(admin_tok),
        json={"name": "试图改名", "reason": "测试修改归档元数据"},
    )
    assert meta_res.status_code == 409, meta_res.text
    assert meta_res.json()["detail"]["code"] == "OFFERING_READ_ONLY"


def test_p2_11_removed_student_cannot_read_offering(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    admin_tok, _ = login(client, "admin_s1")
    s1_tok, _ = login(client, "s_scope_1")

    assert client.get(f"/api/v1/offerings/{ctx['o1_id']}", headers=auth_header(s1_tok)).status_code == 200
    rem = client.request(
        "DELETE",
        f"/api/v1/offerings/{ctx['o1_id']}/students/{ctx['s1_id']}",
        headers=auth_header(admin_tok),
        json={"reason": "退课"},
    )
    assert rem.status_code == 200, rem.text
    assert client.get(f"/api/v1/offerings/{ctx['o1_id']}", headers=auth_header(s1_tok)).status_code == 403


def test_p2_12_chapter_write_rechecks_actor_and_course_owner(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    with db_session_factory() as db:
        ch = Chapter(course_id=ctx["course_id"], title="第一章", order_index=0)
        db.add(ch)
        db.commit()
        ch_id = ch.id

    t1_tok, _ = login(client, "t_scope_1")
    # Transfer course owner to t2
    with db_session_factory() as db:
        course = db.get(Course, ctx["course_id"])
        course.teacher_id = ctx["t2_id"]
        db.commit()

    res = client.patch(
        f"/api/v1/chapters/{ch_id}",
        headers=auth_header(t1_tok),
        json={"title": "越权修改"},
    )
    assert res.status_code == 403, res.text


def test_p2_17_and_p2_18_exam_audience_and_answer_score_visibility(client, db_session_factory):
    ctx = _setup_two_parallel_offerings(db_session_factory)
    now = datetime.now(timezone.utc)
    s3_id = create_user(db_session_factory, "s_scope_3", "student", real_name="学生丙").id
    with db_session_factory() as db:
        db.get(User, s3_id).student_no = "20261003"
        db.add(OfferingEnrollment(
            offering_id=ctx["o1_id"], student_id=s3_id, status="active",
            active_scope_key=f"{ctx['course_id']}:{ctx['term_id']}:{s3_id}", origin="manual",
        ))
        exam = Exam(
            course_id=ctx["course_id"], offering_id=ctx["o1_id"],
            title="限定名单考试", status="published", created_by_id=ctx["t1_id"],
            duration_minutes=60, audience_mode="whitelist_only",
            start_at=now - timedelta(hours=2), end_at=now - timedelta(hours=1),
            show_score_after_grading=True,
            show_questions_after_review=True,
            show_answers_after_review=False,
            review_released_at=now - timedelta(minutes=10),
        )
        db.add(exam)
        db.flush()
        db.add(ExamAudienceStudent(exam_id=exam.id, student_id=ctx["s1_id"], kind="include"))
        q = ExamQuestion(
            exam_id=exam.id, question_type="single_choice", prompt="1+1=?", points=10,
            options={"A": "2", "B": "3"},
            correct_answer={"correct": ["A"]}, order_index=0,
        )
        db.add(q)
        db.flush()
        sub = ExamSubmission(
            exam_id=exam.id, student_id=ctx["s1_id"], status="graded",
            score=10.0, started_at=now - timedelta(hours=2),
            submitted_at=now - timedelta(hours=1, minutes=30),
            graded_at=now - timedelta(hours=1, minutes=20),
        )
        db.add(sub)
        db.flush()
        ans = ExamAnswer(
            submission_id=sub.id, question_id=q.id, selected_options=["A"],
            score=10.0, grading_status="completed", manual_score_reason="人工加分说明",
        )
        db.add(ans)
        db.commit()
        exam_id = exam.id

    # P2-17: s3 is enrolled in offering o1 but NOT in exam whitelist -> 403 NOT_IN_EXAM_AUDIENCE
    s3_tok, _ = login(client, "s_scope_3")
    q_res = client.get(f"/api/v1/exams/{exam_id}/questions", headers=auth_header(s3_tok))
    assert q_res.status_code == 403, q_res.text
    assert q_res.json()["detail"]["code"] == "NOT_IN_EXAM_AUDIENCE"

    # P2-18: s1 has show_questions_after_review=True, show_answers_after_review=False
    # session.saved_answers must NOT leak per-question score or manual_score_reason
    s1_tok, _ = login(client, "s_scope_1")
    sess_res = client.get(f"/api/v1/exams/{exam_id}/session", headers=auth_header(s1_tok))
    assert sess_res.status_code == 200, sess_res.text
    saved = sess_res.json()["saved_answers"]
    assert len(saved) == 1
    assert "score" not in saved[0]
    assert "manual_score_reason" not in saved[0]
