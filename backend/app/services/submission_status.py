"""跨实验 / 作业 / 考试的提交展示状态归一化。

Dashboard 最近提交表与统一提交中心共用同一套判定规则，避免前端三套映射漂移。
"""

from sqlalchemy import and_, exists, or_, select

from app.models import CodeGrade, ExamSubmission, ExperimentSubmission, Submission

PENDING = "pending_grading"
GRADED = "graded"
REVIEW = "review_required"
FAILED = "failed"
PUBLISH = "pending_release"
TONES = {
    PENDING: "warning",
    GRADED: "success",
    REVIEW: "info",
    FAILED: "danger",
    PUBLISH: "neutral",
}


def experiment_display(
    sub: ExperimentSubmission, *, review_requested: bool | None = None, run_status: str | None = None,
) -> tuple[str, str]:
    # Match the priority used by the unified submission list, including
    # a review or regrade that starts after a previous grade was published.
    if review_requested or run_status == "needs_review":
        return REVIEW, "warning"
    if run_status == "failed":
        return FAILED, "warning"
    if run_status in ("queued", "running", "recovering"):
        return PENDING, TONES[PENDING]
    if sub.score is not None:
        return GRADED, TONES[GRADED]
    return PENDING, TONES[PENDING]


def has_manual_final(sub: Submission) -> bool:
    manual = (sub.result_details or {}).get("manual_review")
    return isinstance(manual, dict) and manual.get("score") is not None


def is_manual_review_pending(sub: Submission, code_grade: CodeGrade | None = None) -> bool:
    """Python twin of the SQL manual-review bucket.

    Only an explicit business state awaiting manual grading is eligible.
    Effective manual finals (including 0), in-flight ordinary grading, system
    failures and reviews covered by an active AI record keep their own state.
    """
    if sub.status != "review_required" or sub.grading_status != "completed":
        return False
    if has_manual_final(sub) and sub.score is not None:
        return False
    if (
        code_grade is not None
        and code_grade.mode == "active"
        and bool(code_grade.needs_teacher_review)
    ):
        return False
    return True


def assignment_display(sub: Submission, code_grade: CodeGrade | None = None) -> tuple[str, str]:
    if sub.status == "system_error" or sub.grading_status == "system_error":
        return FAILED, TONES[FAILED]
    if sub.grading_status in ("pending", "queued", "running"):
        return PENDING, TONES[PENDING]
    if has_manual_final(sub) and sub.grading_status == "completed" and sub.score is not None \
            and not (code_grade is not None and code_grade.status in ("pending", "queued", "running")):
        return GRADED, TONES[GRADED]
    if code_grade is not None and code_grade.needs_teacher_review:
        return REVIEW, TONES[REVIEW]
    if is_manual_review_pending(sub, code_grade):
        return REVIEW, TONES[REVIEW]
    if sub.score is not None:
        return GRADED, TONES[GRADED]
    return PENDING, TONES[PENDING]


def exam_submitted_condition():
    """教师提交列表只统计交卷后的状态，自动保存的 started 作答仍属监考范围。"""
    return ExamSubmission.status.in_(("submitted", "grading", "graded", "review_required"))


def exam_display(sub: ExamSubmission) -> tuple[str, str]:
    mapping = {
        "started": (PENDING, TONES[PENDING]),
        "submitted": (PENDING, TONES[PENDING]),
        "grading": (PENDING, TONES[PENDING]),
        "review_required": (REVIEW, TONES[REVIEW]),
        "graded": (GRADED, TONES[GRADED]),
    }
    return mapping.get(sub.status, (sub.status, "neutral"))


def manual_final_record_condition():
    """A persisted effective manual final, including a legitimate zero."""
    return and_(
        Submission.grading_status == "completed",
        Submission.score.is_not(None),
        Submission.result_details["manual_review"]["score"].as_float().is_not(None),
    )


def manual_final_condition():
    """SQL counterpart used before filtering/pagination of teacher work queues."""
    return and_(
        manual_final_record_condition(),
        or_(CodeGrade.id.is_(None), CodeGrade.status.notin_(("pending", "queued", "running"))),
    )


def manual_review_pending_condition():
    """Assignment rows awaiting manual grading without effective AI coverage."""
    effective_ai_review = exists(
        select(CodeGrade.id).where(
            CodeGrade.submission_id == Submission.id,
            CodeGrade.mode == "active",
            CodeGrade.needs_teacher_review.is_(True),
        ).correlate(Submission)
    )
    return and_(
        Submission.status == "review_required",
        Submission.grading_status == "completed",
        ~manual_final_record_condition(),
        ~effective_ai_review,
    )
