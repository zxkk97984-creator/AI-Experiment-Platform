"""Current teaching authority and parent-first locks for user score mutations."""
from sqlalchemy import select

from app.errors import api_error
from app.models import Assignment, Exam, ExamAnswer, ExamSubmission, ExperimentRecord, ExperimentSubmission, Submission
from app.models.practice import PracticeSubmission
from app.services.offering_service import record_teaching_access, require_task_manager
from app.services.teaching_query_policy import lock_current_actor


def lock_exam_parent(db, answer):
    return db.scalar(select(ExamSubmission).where(ExamSubmission.id == answer.submission_id)
                     .with_for_update().execution_options(populate_existing=True))


def lock_result_for_write(db, actor, kind, target_id):
    """Policy -> teaching context -> exam parent -> target, before any result write.

    System workers intentionally do not use this user-action gate: already queued
    work must still settle after the teaching context closes.
    """
    actor = lock_current_actor(db, actor)
    models = {"submission": Submission, "exam_answer": ExamAnswer,
              "practice_submission": PracticeSubmission, "lab_submission": ExperimentSubmission}
    model = models.get(kind)
    target = db.get(model, target_id) if model is not None else None
    if target is None:
        raise api_error(404, "GRADING_TARGET_MISSING", "评分目标不存在或无权访问")
    if kind == "submission":
        task = db.get(Assignment, target.question.assignment_id)
        require_task_manager(db, task, actor, write=True)
    elif kind == "exam_answer":
        task = db.get(Exam, target.question.exam_id)
        require_task_manager(db, task, actor, write=True)
        lock_exam_parent(db, target)
    elif kind == "lab_submission":
        record = db.get(ExperimentRecord, target.record_id)
        if record is None:
            raise api_error(404, "GRADING_TARGET_MISSING", "实验记录不存在")
        record_teaching_access(db, record, actor, write=True)
    elif actor.role != "admin":
        raise api_error(403, "FORBIDDEN", "仅管理员可以管理练习评分")
    return db.scalar(select(model).where(model.id == target_id).with_for_update()
                     .execution_options(populate_existing=True))


def grade_target(grade):
    for kind, field in (("submission", "submission_id"), ("exam_answer", "exam_answer_id"),
                        ("practice_submission", "practice_submission_id")):
        ident = getattr(grade, field)
        if ident is not None:
            return kind, ident
    raise api_error(409, "GRADING_TARGET_MISSING", "评分记录没有绑定提交")


def lock_grade_for_write(db, actor, grade):
    return lock_result_for_write(db, actor, *grade_target(grade))
