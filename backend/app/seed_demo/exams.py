# -*- coding: utf-8 -*-
"""考试全链：考试、题目、考试提交、答案、成绩。

状态机（当前代码为准）：exam.status draft/published；exam_submissions.status
started/submitted/grading/graded/review_required。期中全量 graded 且复核已发布；
期末已发布未开始；章节测验混合状态。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Exam,
    ExamAnswer,
    ExamQuestion,
    ExamSubmission,
    User,
)

from .constants import ARCHETYPES, BACKGROUND_ARCHETYPE, FIXED_STUDENT_DEFS, FLAGSHIP_COURSE_TITLE
from .marks import mark
from .rng import make_rng
from .tasks import BASIC_TASKS
from .timeline import DemoClock

logger = logging.getLogger("dai.seed_demo.exams")


def _ensure_frozen_snapshot(db: Session, exam: Exam, submission: ExamSubmission) -> dict:
    """Freeze the same per-question version/points map at demo 'start exam' time.

    Existing valid demo snapshots are preserved. Demo-owned historical rows
    created before this fix have no map and are rebuilt from the deterministic
    seed rules before any scoring/validation.
    """
    from app.services.exam_service import freeze_exam_shuffle
    from app.services.grading_version_service import freeze_exam_versions

    if not isinstance(submission.grading_version_map, dict) or not submission.grading_version_map:
        freeze_exam_versions(db, submission)
        freeze_exam_shuffle(exam, submission, db)
    db.flush()
    return submission.grading_version_map or {}


def _repair_answer_versions(db: Session, submission: ExamSubmission, questions: list[ExamQuestion]) -> None:
    """Copy frozen code versions to existing demo answers without rewriting snapshots."""
    from app.services.grading_version_service import version_id_from_map_entry

    mapping = submission.grading_version_map or {}
    q_map = {question.id: question for question in questions}
    for answer in submission.answers:
        question = q_map.get(answer.question_id)
        if question is None or question.question_type != "code":
            continue
        expected = version_id_from_map_entry(mapping.get(str(question.id)))
        if expected is not None and answer.grading_version_id is None:
            answer.grading_version_id = expected
    db.flush()


def _objective_fields(question: ExamQuestion, profile: dict, rng) -> dict:
    """Build an answer first, then let the formal scorer decide its points."""
    qtype = question.question_type
    correct = list((question.correct_answer or {}).get("correct") or [])
    if qtype == "single_choice":
        correct_prob = max(0.05, min(0.95, (profile["score_lo"] + profile["score_hi"]) / 200.0))
        if rng.random() < correct_prob and correct:
            selected = [correct[0]]
        else:
            wrong_pool = [key for key in (question.options or {}) if key not in set(correct)]
            selected = [rng.choice(wrong_pool)] if wrong_pool else correct[:1]
        return {"selected_options": selected}
    if qtype == "multi_choice":
        correct_prob = max(0.05, min(0.95, (profile["score_lo"] + profile["score_hi"]) / 200.0))
        correct_set = set(correct)
        all_options = list((question.options or {}).keys())
        roll = rng.random()
        if roll < correct_prob:
            selected = sorted(correct_set)
        elif roll < correct_prob + 0.2 and len(correct_set) > 1:
            # 少选：真实漏选仍交给正式评分（全对全错模式下为 0 分）。
            selected = sorted(rng.sample(sorted(correct_set), len(correct_set) - 1))
        else:
            wrong_pool = [key for key in all_options if key not in correct_set]
            if wrong_pool and correct:
                # 错选：混入错误选项，正式评分为 0，绝不按“同名正确”虚增分。
                selected = sorted(set(correct[:1] + [rng.choice(wrong_pool)]))
            elif not correct:
                selected = [rng.choice(all_options)] if all_options else []
            elif len(correct_set) > 1:
                # 没有错误备选项（例如四个选项全对）时只可能全选或少选。
                selected = sorted(rng.sample(sorted(correct_set), len(correct_set) - 1))
            else:
                selected = sorted(correct_set)
        return {"selected_options": selected}
    if qtype == "fill_blank":
        correct_prob = max(0.1, min(0.9, (profile["score_lo"] + profile["score_hi"]) / 200.0))
        filled = {}
        for blank in (question.correct_answer or {}).get("blanks", []):
            blank_id = str(blank.get("id", ""))
            accepted = list(blank.get("accepted_answers") or [])
            if rng.random() < correct_prob and accepted:
                filled[blank_id] = accepted[0]
            elif accepted:
                filled[blank_id] = f"{accepted[0]}__错误"
            else:
                filled[blank_id] = ""
        return {"text_answers": filled}
    if qtype == "true_false":
        if rng.random() < 0.75 and correct:
            selected = correct[:1]
        else:
            selected = ["F" if correct == ["T"] else "T"]
        return {"selected_options": selected}
    return {}


def _formal_objective_answer(
    db: Session, submission: ExamSubmission, question: ExamQuestion, profile: dict, rng,
) -> ExamAnswer:
    from app.services.exam_service import score_non_code_answer
    from app.services.grading_version_service import frozen_points_for_question

    fields = _objective_fields(question, profile, rng)
    answer = ExamAnswer(
        submission_id=submission.id, question_id=question.id,
        score=None, grading_status="completed", **fields,
    )
    points = frozen_points_for_question(submission, question.id)
    if points is None:
        raise RuntimeError(
            f"演示答卷缺少冻结分值: exam_submission={submission.id}, question={question.id}"
        )
    answer.score = score_non_code_answer(question, answer, points=points)
    db.add(answer)
    db.flush()
    mark(db, "exam_answers", answer.id)
    return answer


def _code_version_for(submission: ExamSubmission, question: ExamQuestion) -> int | None:
    from app.services.grading_version_service import version_id_from_map_entry

    return version_id_from_map_entry((submission.grading_version_map or {}).get(str(question.id)))


def create_exams(
    db: Session, clock: DemoClock, users: dict, courses: dict, offerings: dict | None = None,
) -> dict:
    """创建 3 场考试及题目；返回 {'midterm': Exam, 'final': Exam, 'quiz': Exam}。"""
    flagship = courses[FLAGSHIP_COURSE_TITLE]
    ml_course = courses.get("机器学习基础", flagship)
    teacher_zhang = users["teacher_zhang"]
    teacher_chen = users["teacher_chen"]
    teacher_zhao = users["teacher_zhao"]
    offerings = offerings or {}

    exams = {
        "midterm": _ensure_exam(
            db, flagship, "期中测验：Python 函数与数据结构",
            clock.midterm_start(), clock.midterm_end(), teacher_zhang.id,
            offering_id=offerings.get(FLAGSHIP_COURSE_TITLE).id if offerings.get(FLAGSHIP_COURSE_TITLE) else None,
            show_score=True, show_questions=True, show_answers=True,
            review_released_at=clock.midterm_review_released(), exam_kind="midterm",
        ),
        "final": _ensure_exam(
            db, flagship, "期末上机考试：Python 与 AI 综合",
            clock.final_start(), clock.final_end(), teacher_zhang.id,
            offering_id=offerings.get(FLAGSHIP_COURSE_TITLE).id if offerings.get(FLAGSHIP_COURSE_TITLE) else None,
            exam_kind="final",
        ),
        "quiz": _ensure_exam(
            db, ml_course, "章节测验：线性模型",
            clock.quiz_start(), clock.quiz_end(), teacher_chen.id,
            offering_id=offerings.get("机器学习基础").id if offerings.get("机器学习基础") else None,
            exam_kind="quiz",
        ),
        "draft": _ensure_exam(
            db, courses.get("Web API 开发入门", flagship), "草稿考试：REST 接口基础",
            None, None, teacher_zhao.id,
            offering_id=offerings.get("Web API 开发入门").id if offerings.get("Web API 开发入门") else None,
            exam_kind="other", status="draft",
        ),
        "open": _ensure_exam(
            db, flagship, "随堂测验：函数与列表（开放中）",
            datetime.now(timezone.utc) - timedelta(minutes=10),
            datetime.now(timezone.utc) + timedelta(minutes=90),
            teacher_zhang.id,
            offering_id=offerings.get(FLAGSHIP_COURSE_TITLE).id if offerings.get(FLAGSHIP_COURSE_TITLE) else None,
            exam_kind="quiz",
        ),
        "makeup": _ensure_exam(
            db, flagship, "期中补考：Python 函数与数据结构",
            clock.day(-21, 9), clock.day(-20, 17), teacher_zhang.id,
            offering_id=offerings.get(FLAGSHIP_COURSE_TITLE).id if offerings.get(FLAGSHIP_COURSE_TITLE) else None,
            show_score=True, show_questions=True, show_answers=True,
            review_released_at=clock.day(-19, 10), exam_kind="midterm",
            makeup_for_id=None,
        ),
    }
    # 关联必须在正考已经落库后设置；移动作业范围之外的考试不会进入任何成绩册分项。
    exams["makeup"].makeup_for_id = exams["midterm"].id
    exams["makeup"].makeup_rule = "capped"

    # 题目（幂等：按 exam + order_index + question_type 查重）
    _ensure_questions(db, exams["midterm"], "midterm")
    _ensure_questions(db, exams["final"], "final")
    _ensure_questions(db, exams["quiz"], "quiz")
    _ensure_questions(db, exams["makeup"], "makeup")
    _ensure_questions(db, exams["open"], "open")
    _ensure_questions(db, exams["draft"], "draft")
    db.flush()
    return exams


def _ensure_exam(db, course, title, start_at, end_at, teacher_id, *,
                 show_score=False, show_questions=False, show_answers=False,
                 review_released_at=None, offering_id=None, exam_kind="quiz",
                 makeup_for_id=None, status="published") -> Exam:
    exam = db.scalar(select(Exam).where(Exam.course_id == course.id, Exam.title == title))
    if exam is None:
        exam = Exam(
            course_id=course.id,
            offering_id=offering_id,
            title=title,
            status=status,
            duration_minutes=60,
            start_at=start_at,
            end_at=end_at,
            created_by_id=teacher_id,
            show_score_after_grading=show_score,
            show_questions_after_review=show_questions,
            show_answers_after_review=show_answers,
            review_released_at=review_released_at,
            review_released_by_id=teacher_id if review_released_at else None,
            exam_kind=exam_kind,
        )
        db.add(exam)
        db.flush()
        logger.info("[创建] 考试 %s", title)
    else:
        exam.status = status
        exam.start_at = start_at
        exam.end_at = end_at
        exam.show_score_after_grading = show_score
        exam.show_questions_after_review = show_questions
        exam.show_answers_after_review = show_answers
        exam.review_released_at = review_released_at
        exam.exam_kind = exam_kind
        if offering_id is not None:
            exam.offering_id = offering_id
        db.flush()
        logger.info("[更新] 考试 %s", title)
    mark(db, "exams", exam.id)
    return exam


def _ensure_questions(db, exam: Exam, kind: str) -> None:
    """按考试类型定义题目（order_index 递增，幂等）。"""
    if kind == "midterm":
        spec = [
            ("single_choice", "下列关于 Python 列表的说法，正确的是？", 20,
             {"A": "列表元素类型必须一致", "B": "列表可以通过下标访问元素", "C": "列表不可变", "D": "列表只能存数字"},
             {"correct": ["B"]}),
            ("single_choice", "调用 len('Python') 的返回值是？", 20,
             {"A": "5", "B": "6", "C": "7", "D": "报错"}, {"correct": ["B"]}),
            ("multi_choice", "以下哪些是 Python 内置数据结构？（多选）", 20,
             {"A": "list", "B": "dict", "C": "set", "D": "tuple"}, {"correct": ["A", "B", "C", "D"]}),
            ("fill_blank", "Python 中定义函数使用关键字 ____。", 20, None,
             {"blanks": [{"id": "b1", "accepted_answers": ["def"], "case_sensitive": False}]}),
            ("code", "编程题：实现正数求和函数（AI 评分）", 20, None, {}),
        ]
    elif kind == "draft":
        spec = [
            ("single_choice", "REST 中 GET 请求的语义是？", 20,
             {"A": "读取资源", "B": "删除资源", "C": "替换资源", "D": "局部更新"},
             {"correct": ["A"]}),
        ]
    elif kind == "open":
        spec = [
            ("single_choice", "Python 中列表下标从几开始？", 5,
             {"A": "0", "B": "1", "C": "-1", "D": "任意"}, {"correct": ["A"]}),
            ("single_choice", "len([1, 2, 3]) 的结果是？", 5,
             {"A": "2", "B": "3", "C": "4", "D": "报错"}, {"correct": ["B"]}),
        ]
    elif kind == "makeup":
        # 补考只使用客观题，便于确定性汇总，不伪造 AI 编程评分。
        spec = [
            ("single_choice", "补考：Python 函数返回值使用哪个关键字？", 20,
             {"A": "return", "B": "yield", "C": "break", "D": "pass"}, {"correct": ["A"]}),
            ("single_choice", "补考：列表下标从几开始？", 20,
             {"A": "0", "B": "1", "C": "-1", "D": "任意"}, {"correct": ["A"]}),
            ("multi_choice", "补考：以下哪些是可变对象？（多选）", 20,
             {"A": "list", "B": "dict", "C": "tuple", "D": "set"}, {"correct": ["A", "B", "D"]}),
            ("fill_blank", "补考：Python 中定义函数使用关键字 ____。", 20, None,
             {"blanks": [{"id": "b1", "accepted_answers": ["def"], "case_sensitive": False}]}),
            ("fill_blank", "补考：len('补考') 的结果是 ____。", 20, None,
             {"blanks": [{"id": "b1", "accepted_answers": ["2"], "case_sensitive": False}]}),
        ]
    elif kind == "final":
        spec = [
            ("single_choice", "下列关于 Python 字典的说法，正确的是？", 40,
             {"A": "键必须唯一", "B": "值必须唯一", "C": "键可以是列表", "D": "字典不可遍历"},
             {"correct": ["A"]}),
            ("single_choice", "import numpy as np 中 np 是 numpy 的？", 40,
             {"A": "函数", "B": "别名", "C": "模块", "D": "包"}, {"correct": ["B"]}),
            ("multi_choice", "以下哪些操作会修改原列表？（多选）", 40,
             {"A": "append", "B": "extend", "C": "sort", "D": "sorted"}, {"correct": ["A", "B", "C"]}),
            ("fill_blank", "Python 中生成 1 到 5 的整数序列使用 range(____)。", 40, None,
             {"blanks": [{"id": "b1", "accepted_answers": ["1, 6", "1,6"], "case_sensitive": False}]}),
            ("code", "编程题：实现括号匹配（AI 评分）", 40, None, {}),
        ]
    else:  # quiz
        spec = [
            ("single_choice", "线性回归模型的最常见损失函数是？", 20,
             {"A": "交叉熵", "B": "均方误差", "C": "Hinge Loss", "D": "KL 散度"}, {"correct": ["B"]}),
            ("single_choice", "过拟合通常表现为？", 20,
             {"A": "训练误差低、验证误差高", "B": "训练误差高、验证误差低",
              "C": "训练与验证误差都低", "D": "训练与验证误差都高"}, {"correct": ["A"]}),
            ("multi_choice", "以下哪些属于模型评估指标？（多选）", 20,
             {"A": "准确率", "B": "召回率", "C": "F1", "D": "学习率"}, {"correct": ["A", "B", "C"]}),
            ("fill_blank", "train_test_split 用于划分训练集与____集。", 20, None,
             {"blanks": [{"id": "b1", "accepted_answers": ["验证"], "case_sensitive": False}]}),
            ("code", "编程题：实现简单线性预测（AI 评分）", 20, None, {}),
        ]
    for order_index, (qtype, prompt, points, options, correct) in enumerate(spec):
        question = db.scalar(
            select(ExamQuestion).where(
                ExamQuestion.exam_id == exam.id,
                ExamQuestion.order_index == order_index,
            )
        )
        if question is None:
            question = ExamQuestion(
                exam_id=exam.id,
                question_type=qtype,
                prompt=prompt,
                points=points,
                options=options,
                correct_answer=correct,
                order_index=order_index,
                starter_code=("def sum_positive(values):\n    pass" if qtype == "code" and kind == "midterm" else
                              "def is_balanced(text):\n    pass" if qtype == "code" and kind == "final" else
                              "def predict(x, y, target):\n    pass" if qtype == "code" else None),
                grading_mode="active" if qtype == "code" else "legacy",
                time_limit_ms=10000 if qtype == "code" else None,
                memory_limit_mb=256 if qtype == "code" else None,
            )
            db.add(question)
            db.flush()
            logger.info("[创建] 考试题目 %s/%s", exam.title, prompt[:20])
        else:
            # 幂等修复：同步字段（尤其历史 correct_answer=None 的编程题）
            changed = False
            for field, value in (
                ("question_type", qtype),
                ("prompt", prompt),
                ("points", points),
                ("options", options),
                ("correct_answer", correct),
                ("grading_mode", "active" if qtype == "code" else "legacy"),
                ("starter_code", "def sum_positive(values):\n    pass" if qtype == "code" and kind == "midterm" else
                                 "def is_balanced(text):\n    pass" if qtype == "code" and kind == "final" else
                                 "def predict(x, y, target):\n    pass" if qtype == "code" else None),
            ):
                if getattr(question, field) != value:
                    setattr(question, field, value)
                    changed = True
            if changed:
                db.flush()
                logger.info("[更新] 考试题目 %s/%s（字段同步）", exam.title, prompt[:20])
        mark(db, "exam_questions", question.id)
    db.flush()


def create_exam_submissions(
    db: Session, clock: DemoClock, users: dict, exams: dict,
) -> None:
    """创建考试提交与答案。

    - 期中：全部选课学生 graded（成绩已发布）；
    - 期末：已发布未开始，不创建 started 提交；
    - 测验：混合状态（graded/submitted/review_required/missed）。
    """
    students: list[User] = users["students"]
    archetype_map = {uname: a for uname, _n, a in FIXED_STUDENT_DEFS}

    _fill_midterm(db, clock, users, exams["midterm"], students, archetype_map)
    _fill_open(db, clock, users, exams["open"], students)
    _fill_final(db, clock, users, exams["final"], students, archetype_map)
    _fill_quiz(db, clock, users, exams["quiz"], students, archetype_map)
    db.flush()


def sync_exam_grades(db: Session, exams: dict) -> int:
    """通过正式考试 finalizer 汇总 seed 构造的历史时间线。

    Seed 仍然可以预先构造历史提交，但必须把可评分提交留在 ``grading``，
    由生产链路共用的 ``finalize_if_ready`` 负责状态转换、求和和 ExamGrade
    幂等 upsert。这样演示数据不会再维护一份可能与线上规则漂移的汇总实现。
    """
    from app.services.exam_grading import FinalizeOutcome, finalize_if_ready

    exam_ids = [exam.id for exam in exams.values()]
    submission_ids = list(
        db.scalars(
            select(ExamSubmission.id).where(
                ExamSubmission.exam_id.in_(exam_ids),
                ExamSubmission.status == "grading",
            )
        ).all()
    )
    finalized = 0
    for submission_id in submission_ids:
        result = finalize_if_ready(submission_id, db)
        if result.outcome == FinalizeOutcome.GRADED:
            finalized += 1
    return finalized


def _exam_questions(db, exam: Exam) -> list[ExamQuestion]:
    return list(
        db.scalars(
            select(ExamQuestion).where(ExamQuestion.exam_id == exam.id)
            .order_by(ExamQuestion.order_index)
        ).all()
    )


def _fill_midterm(db, clock, users, exam, students, archetype_map):
    """期中：60 名学生全部 graded。"""
    questions = _exam_questions(db, exam)
    teacher = users["teacher_zhang"]
    for student in students:
        archetype = archetype_map.get(student.username, BACKGROUND_ARCHETYPE)
        profile = ARCHETYPES[archetype]
        rng = make_rng("exam_midterm", student.username, exam.title)

        sub = db.scalar(
            select(ExamSubmission).where(
                ExamSubmission.exam_id == exam.id,
                ExamSubmission.student_id == student.id,
            )
        )
        if sub is not None:
            _ensure_frozen_snapshot(db, exam, sub)
            _repair_answer_versions(db, sub, questions)
            mark(db, "exam_submissions", sub.id)
            for ans in sub.answers:
                mark(db, "exam_answers", ans.id)
            continue

        started_at = clock.midterm_start() + timedelta(minutes=rng.randint(5, 40))
        expires_at = started_at + timedelta(minutes=exam.duration_minutes)
        submitted_at = started_at + timedelta(minutes=rng.randint(20, 55))
        sub = ExamSubmission(
            exam_id=exam.id,
            student_id=student.id,
            status="grading",
            score=None,
            started_at=started_at,
            expires_at=expires_at,
            last_saved_at=submitted_at,
            submission_reason="time_up" if rng.random() < 0.2 else "submit",
            submitted_at=submitted_at,
            graded_at=None,
        )
        db.add(sub)
        db.flush()
        _ensure_frozen_snapshot(db, exam, sub)
        mark(db, "exam_submissions", sub.id)

        for question in questions:
            # 选择题：按画像正确率决定对错；编程题：AI 评分（CodeGrade 单独处理）
            ans = db.scalar(
                select(ExamAnswer).where(
                    ExamAnswer.submission_id == sub.id,
                    ExamAnswer.question_id == question.id,
                )
            )
            if ans is not None:
                mark(db, "exam_answers", ans.id)
                continue
            if question.question_type != "code":
                # 先构造真实作答内容，再统一走正式 score_non_code_answer + 冻结分值。
                ans = _formal_objective_answer(db, sub, question, profile, rng)
            else:  # code：AI 评分题目，答案先记录，CodeGrade 在 ai_grading 模块创建
                task = BASIC_TASKS[0]
                score = None
                grading = "pending"
                ans = ExamAnswer(
                    submission_id=sub.id, question_id=question.id,
                    code_answer=task["solution"], score=score, grading_status=grading,
                    grading_version_id=_code_version_for(sub, question),
                )
            db.add(ans)
            db.flush()
            mark(db, "exam_answers", ans.id)

        # The formal finalizer computes the total after the code answer is
        # completed.  Do not persist a partial score while the parent is
        # still in grading.
        sub.score = None
        db.flush()


def _fill_open(db, clock, users, exam, students):
    """保留一名正在随堂测验中的学生，供在考账号保护回归与演示。"""
    student = next((row for row in students if row.username == "demo_student_average"), None)
    if student is None:
        return
    existing = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id,
        ExamSubmission.student_id == student.id,
    ))
    if existing is not None:
        _ensure_frozen_snapshot(db, exam, existing)
        mark(db, "exam_submissions", existing.id)
        return
    now = datetime.now(timezone.utc)
    sub = ExamSubmission(
        exam_id=exam.id, student_id=student.id, status="started", score=None,
        started_at=now, expires_at=now + timedelta(minutes=exam.duration_minutes),
        last_saved_at=None, submission_reason=None, submitted_at=None,
        write_generation=1,
    )
    db.add(sub)
    db.flush()
    _ensure_frozen_snapshot(db, exam, sub)
    mark(db, "exam_submissions", sub.id)


def fill_makeup(db, clock, users, exams):
    """仅为未及格学生安排补考，保留缺考、通过和未通过样例。"""
    from app.models import ExamAudienceStudent
    from app.services.exam_service import score_non_code_answer
    exam = exams["makeup"]
    students = list(db.scalars(select(User).join(
        ExamSubmission, ExamSubmission.student_id == User.id
    ).where(ExamSubmission.exam_id == exams["midterm"].id,
            ExamSubmission.status == "graded", ExamSubmission.score < 60).order_by(User.username)))
    exam.audience_mode = "whitelist_only"
    targets = {}
    for student in students:
        member = db.scalar(select(ExamAudienceStudent).where(
            ExamAudienceStudent.exam_id == exam.id,
            ExamAudienceStudent.student_id == student.id))
        if member is None:
            member = ExamAudienceStudent(exam_id=exam.id, student_id=student.id,
                                         kind="include", created_by_id=exam.created_by_id)
            db.add(member)
            db.flush()
        mark(db, "exam_audience_students", member.id)
        if student.username != "demo_student_new":
            targets[student.username] = 2 if student.username == "demo_student_struggling" else 4
    questions = _exam_questions(db, exam)
    for student in students:
        target = targets.get(student.username)
        if target is None:
            continue
        existing = db.scalar(select(ExamSubmission).where(
            ExamSubmission.exam_id == exam.id,
            ExamSubmission.student_id == student.id,
        ))
        if existing is not None:
            _ensure_frozen_snapshot(db, exam, existing)
            _repair_answer_versions(db, existing, questions)
            mark(db, "exam_submissions", existing.id)
            for ans in existing.answers:
                mark(db, "exam_answers", ans.id)
            continue
        started_at = clock.day(-21, 10)
        submitted_at = started_at + timedelta(minutes=45)
        sub = ExamSubmission(
            exam_id=exam.id, student_id=student.id, status="grading", score=None,
            started_at=started_at, expires_at=started_at + timedelta(minutes=exam.duration_minutes),
            last_saved_at=submitted_at, submission_reason="submit", submitted_at=submitted_at,
        )
        db.add(sub)
        db.flush()
        _ensure_frozen_snapshot(db, exam, sub)
        mark(db, "exam_submissions", sub.id)
        for index, question in enumerate(questions):
            from app.services.grading_version_service import frozen_points_for_question

            frozen_points = frozen_points_for_question(sub, question.id)
            if frozen_points is None:
                raise RuntimeError(
                    f"补考答卷缺少冻结分值: exam_submission={sub.id}, question={question.id}"
                )
            score = None
            if question.question_type == "fill_blank":
                blanks = (question.correct_answer or {}).get("blanks", [])
                answers = {str(b.get("id", "")): (b.get("accepted_answers") or [""])[0] for b in blanks}
                ans = ExamAnswer(submission_id=sub.id, question_id=question.id,
                                 text_answers=answers, score=score, grading_status="completed")
            elif question.question_type == "multi_choice":
                correct = sorted((question.correct_answer or {}).get("correct", []))
                ans = ExamAnswer(submission_id=sub.id, question_id=question.id,
                                 selected_options=correct, score=score, grading_status="completed")
            else:
                correct = (question.correct_answer or {}).get("correct", [])
                ans = ExamAnswer(submission_id=sub.id, question_id=question.id,
                                 selected_options=correct, score=score, grading_status="completed")
            if index >= target:
                ans.text_answers = {}
                ans.selected_options = []
            ans.score = score_non_code_answer(question, ans, points=frozen_points)
            db.add(ans)
            db.flush()
            mark(db, "exam_answers", ans.id)
    db.flush()


def _fill_final(db, clock, users, exam, students, archetype_map):
    """期末：已发布未开始，不创建 started 提交。

    历史版本曾用 clock.final_start() 创建未来 started 提交，导致学生端把
    60 分钟的考试倒计时显示为 817 小时（expires_at 远晚于服务器当前时间）。
    """
    return


def _fill_quiz(db, clock, users, exam, students, archetype_map):
    """章节测验：混合状态（graded / submitted / review_required / missed）。"""
    from .ai_grading import _task_for_exam_question

    questions = _exam_questions(db, exam)
    teacher = users["teacher_chen"]
    enrolled = [u for u in students if u.username.startswith("student_")][:12]
    for student in enrolled:
        rng = make_rng("exam_quiz", student.username, exam.title)
        archetype = archetype_map.get(student.username, BACKGROUND_ARCHETYPE)
        profile = ARCHETYPES[archetype]
        existing = db.scalar(
            select(ExamSubmission).where(
                ExamSubmission.exam_id == exam.id,
                ExamSubmission.student_id == student.id,
            )
        )
        if existing is not None:
            _ensure_frozen_snapshot(db, exam, existing)
            _repair_answer_versions(db, existing, questions)
            mark(db, "exam_submissions", existing.id)
            for ans in existing.answers:
                mark(db, "exam_answers", ans.id)
            continue
        # 状态分布：graded / submitted / review_required；missed 不建提交行
        # （考试成绩视图的 missed 是"已选课但无提交"的派生状态，不是存储状态）
        state_roll = rng.random()
        if state_roll < 0.55:
            # Leave publishable submissions in the same intermediate state as
            # the production submit -> grading -> finalize path.
            status, score = "grading", None
        elif state_roll < 0.75:
            status, score = "submitted", None
        else:
            status, score = "review_required", None

        started_at = clock.quiz_start() + timedelta(minutes=rng.randint(5, 40))
        sub = ExamSubmission(
            exam_id=exam.id, student_id=student.id,
            status=status, score=score,
            started_at=started_at,
            expires_at=started_at + timedelta(minutes=exam.duration_minutes),
            last_saved_at=started_at + timedelta(minutes=20) if status != "review_required" else None,
            submitted_at=started_at + timedelta(minutes=rng.randint(20, 55)) if status in ("grading", "submitted", "review_required") else None,
            graded_at=None,
            review_reason="编程题需要教师复核" if status == "review_required" else None,
            review_required_at=clock.quiz_end() if status == "review_required" else None,
        )
        db.add(sub)
        db.flush()
        _ensure_frozen_snapshot(db, exam, sub)
        mark(db, "exam_submissions", sub.id)
        for question in questions:
            if question.question_type == "code":
                task = _task_for_exam_question(question)
                ans = ExamAnswer(
                    submission_id=sub.id, question_id=question.id,
                    code_answer=task["solution"], score=None, grading_status="pending",
                    grading_version_id=_code_version_for(sub, question),
                )
                db.add(ans)
                db.flush()
                mark(db, "exam_answers", ans.id)
            else:
                # 真实作答内容 + 冻结分值 + 正式非代码评分函数，不再固定选 A 虚增分。
                _formal_objective_answer(db, sub, question, profile, rng)
        # ``grading`` is finalized after AI code grading below; ``submitted``
        # and ``review_required`` intentionally have no aggregate score.
