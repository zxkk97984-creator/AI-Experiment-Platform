"""跨实验 / 作业 / 考试的提交展示状态归一化。

Dashboard 最近提交表与统一提交中心共用同一套判定规则，避免前端三套映射漂移。
"""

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


def manual_final_condition():
    """SQL counterpart used before filtering/pagination of teacher work queues."""
    from sqlalchemy import and_, or_
    return and_(Submission.grading_status == "completed", Submission.score.is_not(None),
                Submission.result_details["manual_review"]["score"].as_float().is_not(None),
                or_(CodeGrade.id.is_(None), CodeGrade.status.notin_(("pending", "queued", "running"))))
