"""QA-003/QA-004：Demo Seed 事务原子性与演示考试冻结/正式评分。"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from app.models import (
    CodeGrade, Exam, ExamAnswer, ExamGrade, ExamQuestion, ExamSubmission, User,
)
from app.seed_demo import DemoSeedError, run_demo_seed
from app.services.exam_service import score_non_code_answer
from app.services.grading_version_service import version_id_from_map_entry
from test_seed_demo import _counts, _run_seed, _seed_basic_env


def _mark_count(db_session_factory) -> int:
    with db_session_factory() as db:
        return int(db.scalar(text("SELECT COUNT(*) FROM demo_seed_marks")) or 0)


def test_seed_validation_failure_rolls_back_business_rows_and_marks_then_retry_succeeds(
    db_session_factory, monkeypatch,
):
    _seed_basic_env(db_session_factory)
    with db_session_factory() as db:
        sentinel = User(
            username="external_seed_sentinel", real_name="外部保留用户", role="student",
            status="active", password_hash="external-only",
        )
        db.add(sentinel)
        db.commit()
        sentinel_id = sentinel.id
    before_counts = _counts(db_session_factory)
    assert _mark_count(db_session_factory) == 0

    with monkeypatch.context() as scope:
        scope.setattr("app.seed_demo.verify_demo_data", lambda db: (_ for _ in ()).throw(
            RuntimeError("注入校验失败：模拟最终校验阶段错误")
        ))
        with pytest.raises(DemoSeedError) as caught:
            _run_seed(db_session_factory)
        message = str(caught.value)
        assert "阶段=最终校验" in message
        assert "注入校验失败" in message
        assert "回滚结果=已回滚本批未提交业务写入" in message

    # 新连接/新会话重新计数；半套演示行、标记、成绩均不得残留。
    assert _counts(db_session_factory) == before_counts
    assert _mark_count(db_session_factory) == 0
    with db_session_factory() as db:
        kept = db.get(User, sentinel_id)
        assert kept is not None and kept.username == "external_seed_sentinel"
        assert db.scalar(select(func.count()).select_from(ExamSubmission)) == 0
        assert db.scalar(select(func.count()).select_from(ExamGrade)) == 0

    # 注入解除后重试，首次播种可完整成功。
    summary = _run_seed(db_session_factory)
    assert summary["submissions"] > 200
    assert summary["exam_grades"] > 0
    assert _mark_count(db_session_factory) > 0
    with db_session_factory() as db:
        assert db.get(User, sentinel_id) is not None


def test_seed_finalizer_midway_failure_rolls_back_all_batches(
    db_session_factory, monkeypatch,
):
    _seed_basic_env(db_session_factory)
    before_counts = _counts(db_session_factory)
    before_marks = _mark_count(db_session_factory)
    from app.services import exam_grading

    original = exam_grading.finalize_if_ready
    calls = {"count": 0}

    def flaky_finalizer(submission_id, db):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError(f"注入 finalizer 失败: exam_submission={submission_id}")
        return original(submission_id, db)

    with monkeypatch.context() as scope:
        scope.setattr(exam_grading, "finalize_if_ready", flaky_finalizer)
        with pytest.raises(DemoSeedError) as caught:
            _run_seed(db_session_factory)
    message = str(caught.value)
    assert "阶段=考试正式汇总" in message
    assert "exam_submission=" in message
    assert "回滚结果=已回滚本批未提交业务写入" in message
    assert calls["count"] == 2
    assert _counts(db_session_factory) == before_counts
    assert _mark_count(db_session_factory) == before_marks
    # 回滚会话标识不泄漏；重试正常播种。
    summary = _run_seed(db_session_factory)
    assert summary["exam_grades"] > 0


def test_demo_exam_answers_use_frozen_snapshot_and_formal_scoring(db_session_factory):
    _seed_basic_env(db_session_factory)
    _run_seed(db_session_factory)
    with db_session_factory() as db:
        exams = {row.title: row for row in db.scalars(select(Exam)).all()}
        midterm = next(exam for title, exam in exams.items() if title.startswith("期中测验："))
        quiz = next(exam for title, exam in exams.items() if title.startswith("章节测验："))
        subs = list(db.scalars(select(ExamSubmission).where(
            ExamSubmission.exam_id.in_([midterm.id, quiz.id])
        )).all())
        assert subs
        midterm_subs = [sub for sub in subs if sub.exam_id == midterm.id]
        assert len(midterm_subs) == 60
        assert all(sub.status == "graded" for sub in midterm_subs)
        assert {sub.status for sub in subs if sub.exam_id == quiz.id} >= {"submitted"}
        assert any(sub.status in ("graded", "review_required") for sub in subs if sub.exam_id == quiz.id)

        single_wrong = single_right = 0
        for sub in subs:
            questions = {
                q.id: q for q in db.scalars(
                    select(ExamQuestion).where(ExamQuestion.exam_id == sub.exam_id)
                ).all()
            }
            mapping = sub.grading_version_map
            assert isinstance(mapping, dict) and mapping
            assert set(mapping) == {str(qid) for qid in questions}
            for qid, question in questions.items():
                entry = mapping[str(qid)]
                assert entry["points"] == pytest.approx(float(question.points))
                if question.question_type == "code":
                    assert version_id_from_map_entry(entry) is not None
                else:
                    assert version_id_from_map_entry(entry) is None

            answers = list(db.scalars(
                select(ExamAnswer).where(ExamAnswer.submission_id == sub.id)
            ).all())
            assert {a.question_id for a in answers} == set(questions)
            for answer in answers:
                question = questions[answer.question_id]
                if question.question_type == "code":
                    assert answer.grading_version_id == version_id_from_map_entry(
                        mapping[str(question.id)]
                    )
                    continue
                assert answer.grading_status == "completed" and answer.score is not None
                expected = score_non_code_answer(
                    question, answer, points=float(mapping[str(question.id)]["points"]),
                )
                assert answer.score == pytest.approx(expected)
                if question.question_type == "single_choice":
                    correct = set((question.correct_answer or {}).get("correct", []))
                    chosen = set(answer.selected_options or [])
                    if chosen == correct:
                        single_right += 1
                    else:
                        single_wrong += 1
                        assert answer.score == 0
            if sub.status == "graded":
                grade = db.scalar(select(ExamGrade).where(
                    ExamGrade.exam_id == sub.exam_id, ExamGrade.student_id == sub.student_id,
                ))
                assert grade is not None and grade.score == pytest.approx(sub.score)
                assert abs(sum(a.score or 0 for a in answers) - sub.score) < 0.11
            elif sub.status == "review_required":
                assert db.scalar(select(ExamGrade.id).where(
                    ExamGrade.exam_id == sub.exam_id, ExamGrade.student_id == sub.student_id,
                )) is None
                assert db.scalar(
                    select(CodeGrade.id)
                    .join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
                    .where(ExamAnswer.submission_id == sub.id,
                           CodeGrade.mode == "active", CodeGrade.status == "review_required")
                ) is not None
        # 旧 bug 会把首项 A 当成正确答案再独立随机给满分；两侧都必须真实出现。
        assert single_right > 0 and single_wrong > 0
        # 期中编程题是 active 可信版本，题目绑定与提交冻结版本一致。
        for question in db.scalars(select(ExamQuestion).where(
            ExamQuestion.exam_id == midterm.id, ExamQuestion.question_type == "code",
        )).all():
            assert question.current_grading_version_id is not None
