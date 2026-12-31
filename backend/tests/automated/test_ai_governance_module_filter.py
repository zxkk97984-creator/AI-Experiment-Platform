"""AI 治理模块筛选：质量汇总与用量台账一样必须按 module 精确过滤。"""
from __future__ import annotations

from datetime import timedelta

from conftest import (
    get_or_create_user,
    make_exam_answer,
    make_exam_chain,
    make_exam_question,
    make_judge_question,
    make_rubric,
    make_submission,
)

from app.models import CodeGrade, GradeOverride, QuestionRubric
from app.models.practice import PracticeProblem, PracticeSubmission
from app.services import ai_accounting_service as accounting
from app.services.time_utils import utc_now


def _naive_at(now, minutes=10):
    return (now - timedelta(minutes=minutes)).replace(tzinfo=None)


def _seed_quality_rows(db_session_factory, now):
    """写入三类模块的 CodeGrade / GradeOverride，数值互不相同便于识别串模块。"""
    teacher = get_or_create_user(db_session_factory, "quality_teacher", "teacher")
    student = get_or_create_user(db_session_factory, "quality_student", "student")
    created_at = _naive_at(now)

    # ── 作业：3 条 active 合格结果（1 条转复核）+ 1 条教师改分；另有 1 条 shadow 不计入 ──
    assignment_qid = make_judge_question(db_session_factory, title="模块筛选作业题")
    assignment_rid = make_rubric(db_session_factory, judge_question_id=assignment_qid)
    assignment_submissions = [
        make_submission(db_session_factory, question_id=assignment_qid, student_username=f"q_asg_{i}")
        for i in range(3)
    ]
    shadow_submission = make_submission(
        db_session_factory, question_id=assignment_qid, student_username="q_asg_shadow",
    )

    # ── 考试：3 条 active 合格结果（1 条转复核）+ 2 条教师改分 ──
    chain = make_exam_chain(db_session_factory, student_username="q_exam_stu")
    exam_rid = make_rubric(db_session_factory, exam_question_id=chain["question_id"])
    extra_questions = [
        make_exam_question(db_session_factory, exam_id=chain["exam_id"], prompt=f"模块筛选考试题{i}")
        for i in range(2)
    ]
    extra_answers = [
        make_exam_answer(db_session_factory, submission_id=chain["submission_id"], question_id=qid)
        for qid in extra_questions
    ]
    exam_answer_ids = [chain["answer_id"], *extra_answers]

    with db_session_factory() as db:
        assignment_grades = [
            CodeGrade(
                submission_id=sid, rubric_id=assignment_rid, mode="active",
                status="review_required" if idx == 1 else "completed",
                needs_teacher_review=idx == 1, created_at=created_at,
            )
            for idx, sid in enumerate(assignment_submissions)
        ]
        db.add_all(assignment_grades)
        db.add(CodeGrade(
            submission_id=shadow_submission, rubric_id=assignment_rid, mode="shadow",
            status="review_required", needs_teacher_review=True, created_at=created_at,
        ))

        exam_grades = [
            CodeGrade(
                exam_answer_id=answer_id, rubric_id=exam_rid, mode="active",
                status="review_required" if idx == 2 else "completed",
                needs_teacher_review=idx == 2, created_at=created_at,
            )
            for idx, answer_id in enumerate(exam_answer_ids)
        ]
        db.add_all(exam_grades)

        # ── 练习：1 条 active 合格结果无改分；另有一条超窗记录不计入 ──
        problem = PracticeProblem(
            title="模块筛选练习题", prompt="实现 solution", status="published",
            grading_mode="ai", created_by_id=teacher.id,
        )
        db.add(problem)
        db.flush()
        practice_rid = QuestionRubric(
            practice_problem_id=problem.id, version=1, status="locked",
            source_hash="practice-quality-filter", source_snapshot={},
            rubric_json={"criteria": []}, model_name="test-model",
        )
        db.add(practice_rid)
        db.flush()
        practice_sub = PracticeSubmission(
            problem_id=problem.id, student_id=student.id, code="def solution(): return 1",
            client_request_id="quality-filter-practice", request_digest="digest-practice",
            grading_mode="ai", grading_status="completed",
        )
        stale_sub = PracticeSubmission(
            problem_id=problem.id, student_id=student.id, code="def solution(): return 2",
            client_request_id="quality-filter-practice-stale", request_digest="digest-practice-stale",
            grading_mode="ai", grading_status="completed",
        )
        db.add_all([practice_sub, stale_sub])
        db.flush()
        db.add_all([
            CodeGrade(
                practice_submission_id=practice_sub.id, rubric_id=practice_rid.id, mode="active",
                status="completed", needs_teacher_review=False, created_at=created_at,
            ),
            CodeGrade(
                practice_submission_id=stale_sub.id, rubric_id=practice_rid.id, mode="active",
                status="review_required", needs_teacher_review=True,
                created_at=_naive_at(now, minutes=60 * 48),
            ),
        ])
        db.flush()

        db.add_all([
            GradeOverride(
                code_grade_id=assignment_grades[0].id, original_snapshot={"score": 60},
                replacement_snapshot={"score": 80}, reason="作业人工复核改分",
                reviewer_id=teacher.id, created_at=created_at,
            ),
            GradeOverride(
                code_grade_id=exam_grades[0].id, original_snapshot={"score": 50},
                replacement_snapshot={"score": 55}, reason="考试人工复核改分 1",
                reviewer_id=teacher.id, created_at=created_at,
            ),
            GradeOverride(
                code_grade_id=exam_grades[1].id, original_snapshot={"score": 60},
                replacement_snapshot={"score": 65}, reason="考试人工复核改分 2",
                reviewer_id=teacher.id, created_at=created_at,
            ),
        ])
        db.commit()


def test_ai_overview_module_filter_applies_to_grade_quality(db_session_factory, test_settings):
    now = utc_now()
    _seed_quality_rows(db_session_factory, now)

    with db_session_factory() as db:
        expect = {
            "assignment": {"eligible_results": 3, "review_required": 1, "teacher_overrides": 1},
            "exam": {"eligible_results": 3, "review_required": 1, "teacher_overrides": 2},
            "practice": {"eligible_results": 1, "review_required": 0, "teacher_overrides": 0},
            "lab": {"eligible_results": 0, "review_required": 0, "teacher_overrides": 0},
        }
        for module, values in expect.items():
            overview = accounting.ai_overview(
                db, settings=test_settings, hours=24, module=module, now=now,
            )
            summary = overview["summary"]
            for key, value in values.items():
                assert summary[key] == value, f"{module}.{key} 应只统计本模块，实际 {summary[key]}"

        overall = accounting.ai_overview(db, settings=test_settings, hours=24, module=None, now=now)
        total = overall["summary"]
        assert total["eligible_results"] == 7
        assert total["review_required"] == 2
        assert total["teacher_overrides"] == 3
        assert total["review_required_rate"] == round(2 / 7, 4)
        assert total["teacher_override_rate"] == round(3 / 7, 4)
