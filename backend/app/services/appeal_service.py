"""单次成绩异议服务（批次 2）。

范围：作业（submission）、考试编程题（exam_answer）、实验（lab_submission）；
自主练习（practice_submission）由批次 5 的练习域接管，本批只保留目标类型。

不变量：

* 加锁顺序复用 ``api/ai_grading.py`` 的 target → CodeGrade → appeal，避免死锁；
* 改分**只走**既有 override 路径（三类 409 + 清 claim_token + 递增 CodeGrade.result_revision
  + 写 GradeOverride），绝不直接赋值分数；
* 重评走既有 retry 机制（重置为 pending → 入队），appeal 置 ``regrading``，
  重评完成前不关闭处理流程；
* 受理/维持/改分/重评/拒绝全部写 ``AuditEvent``；
* 同一 (target, result_revision) 只允许一条非撤回申请，撤回后可再申请。
"""
from __future__ import annotations

import logging
import math
from bisect import insort_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from redis import Redis
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import (
    Assignment,
    AuditEvent,
    CodeGrade,
    Course,
    CourseOffering,
    Exam,
    ExamAnswer,
    ExamQuestion,
    ExamSubmission,
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    GradeAppeal,
    JudgeQuestion,
    LabGradeRevision,
    LabSubmission,
    Lesson,
    Submission,
    User,
)
from app.services.offering_service import teacher_course_condition
from app.services.grading_mutation import lock_result_for_write
from app.services.submission_status import has_manual_final

logger = logging.getLogger("dai.appeal")

APPEAL_TARGET_KINDS = ("submission", "exam_answer", "lab_submission", "practice_submission")
APPEAL_OPEN_STATUSES = ("pending", "regrading")
APPEAL_TERMINAL_STATUSES = ("upheld", "adjusted", "rejected")
APPEAL_STATUS_GROUPS = {
    "pending": ("pending",),
    "regrading": ("regrading",),
    "processed": ("adjusted", "upheld", "rejected"),
    "withdrawn": ("withdrawn",),
    "open": ("pending", "regrading"),
    "all": ("pending", "withdrawn", "upheld", "adjusted", "regrading", "rejected"),
}
APPEAL_DAILY_LIMIT = 5
APPEAL_MIN_REASON = 20
APPEAL_MAX_REASON = 2000


@dataclass(frozen=True)
class AppealTarget:
    """被申请结果的解析结果：分数基线、结果修订号、可见时间与展示信息。"""

    target_kind: str
    target_id: int
    title: str
    route: str | None
    score_before: float | None
    score_max: float
    result_revision: int
    visible_at: datetime
    code_grade: CodeGrade | None
    scorable: bool
    manual_final: bool = False


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def appeal_dedupe_key(target_kind: str, target_id: int, revision: int) -> str:
    return f"{target_kind}:{target_id}:{revision}"


def sync_appeal_notification(db: Session, student_id: int) -> None:
    """Materialize the student's appeal state in the caller's transaction."""
    student = db.get(User, student_id)
    if student is not None and student.role == "student":
        from app.services.notification_service import sync_student_notifications

        sync_student_notifications(db, student, commit=False)


def resolve_appeal_target(
    db: Session, *, target_kind: str, target_id: int, student_id: int,
) -> AppealTarget:
    """解析目标并校验归属——fail-closed：解析不到或不属于该学生一律 404。"""
    if target_kind not in APPEAL_TARGET_KINDS:
        raise api_error(400, "INVALID_TARGET_KIND", "不支持的成绩异议目标类型")

    if target_kind == "submission":
        submission = db.get(Submission, target_id)
        if submission is None or submission.student_id != student_id:
            raise api_error(404, "APPEAL_TARGET_NOT_FOUND", "成绩记录不存在")
        question = db.get(JudgeQuestion, submission.question_id)
        assignment = db.get(Assignment, question.assignment_id) if question else None
        grade = db.scalar(select(CodeGrade).where(CodeGrade.submission_id == submission.id))
        visible = (grade.finished_at if grade and grade.finished_at else None) \
            or submission.finished_at or submission.created_at
        return AppealTarget(
            target_kind=target_kind, target_id=submission.id,
            title=(question.title if question else "作业提交"),
            route=f"/student/submissions/{submission.id}",
            score_before=grade.final_score_100 if grade is not None else submission.score,
            score_max=100.0,
            result_revision=(grade.result_revision or 0) if grade is not None else 0,
            visible_at=visible, code_grade=grade,
            scorable=bool(grade is not None and grade.mode == "active"),
            manual_final=has_manual_final(submission),
        )

    if target_kind == "exam_answer":
        from app.models import Exam
        from app.services.exam_service import exam_score_visible_at, is_exam_score_visible
        from app.services.grading_version_service import frozen_points_for_question

        answer = db.get(ExamAnswer, target_id)
        parent = db.get(ExamSubmission, answer.submission_id) if answer is not None else None
        if answer is None or parent is None or parent.student_id != student_id:
            raise api_error(404, "APPEAL_TARGET_NOT_FOUND", "成绩记录不存在")
        question = db.get(ExamQuestion, answer.question_id)
        exam_id = question.exam_id if question is not None else parent.exam_id
        exam = db.scalar(
            select(Exam).where(Exam.id == exam_id).execution_options(teaching_history=True)
        )
        if not is_exam_score_visible(exam, parent):
            raise api_error(403, "EXAM_SCORE_NOT_PUBLISHED", "考试成绩尚未向学生公开，暂不能查看或申请异议")

        score_max = frozen_points_for_question(parent, answer.question_id)
        if score_max is None or score_max <= 0:
            raise api_error(409, "FROZEN_POINTS_MISSING",
                            "该考试提交缺少可信分值快照，不能建立可处理的成绩异议")
        grade = db.scalar(select(CodeGrade).where(CodeGrade.exam_answer_id == answer.id))
        visible = exam_score_visible_at(exam, parent, grade=grade, answer=answer)
        return AppealTarget(
            target_kind=target_kind, target_id=answer.id,
            title=(question.prompt if question else "考试编程题"),
            route=f"/student/exams/{exam_id}" if exam_id else None,
            score_before=(answer.score if answer.score is not None
                          else grade.scaled_score if grade is not None else None),
            score_max=float(score_max),
            result_revision=(grade.result_revision or 0) if grade is not None else (answer.result_revision or 0),
            visible_at=visible, code_grade=grade,
            scorable=bool(grade is not None and grade.mode == "active"),
            manual_final=answer.manual_score_at is not None or answer.manual_score_reason is not None,
        )

    if target_kind == "lab_submission":
        state = db.get(LabSubmission, target_id)
        submission = db.get(ExperimentSubmission, target_id)
        record = db.get(ExperimentRecord, submission.record_id) if submission is not None else None
        if state is None or submission is None or record is None or record.student_id != student_id:
            raise api_error(404, "APPEAL_TARGET_NOT_FOUND", "成绩记录不存在")
        grade = db.get(LabGradeRevision, state.published_grade_id) if state.published_grade_id else None
        return AppealTarget(
            target_kind=target_kind, target_id=state.submission_id,
            title="实验提交",
            route="/student/experiments",
            score_before=grade.total if grade is not None else None,
            score_max=100.0,
            result_revision=state.published_grade_id or 0,
            visible_at=(_as_utc(grade.published_at) if grade is not None else None)
            or submission.submitted_at or submission.created_at,
            code_grade=None,
            scorable=grade is not None,
        )

    if target_kind == "practice_submission":
        # 自主练习（批次 5）：首期只覆盖实际参与计分的 AI 评分结果，
        # 普通判题成绩不提供异议入口（绝不给"看似受理、实际无处受理"的假入口）。
        from app.models.practice import PracticeProblem, PracticeSubmission

        submission = db.get(PracticeSubmission, target_id)
        if submission is None or submission.student_id != student_id:
            raise api_error(404, "APPEAL_TARGET_NOT_FOUND", "成绩记录不存在")
        grade = db.scalar(
            select(CodeGrade).where(CodeGrade.practice_submission_id == submission.id))
        if submission.grading_mode != "ai" or grade is None:
            raise api_error(409, "APPEAL_TARGET_UNSUPPORTED",
                            "普通判题成绩暂不支持异议申请")
        problem = db.get(PracticeProblem, submission.problem_id)
        visible = ((grade.finished_at if grade is not None and grade.finished_at else None)
                   or submission.finished_at or submission.created_at)
        return AppealTarget(
            target_kind=target_kind, target_id=submission.id,
            title=(problem.title if problem is not None else "练习题目"),
            route=f"/student/practice/submissions/{submission.id}",
            score_before=grade.final_score_100 if grade is not None else submission.score,
            score_max=100.0,
            result_revision=(grade.result_revision or 0) if grade is not None
            else (submission.result_revision or 0),
            visible_at=visible, code_grade=grade,
            scorable=bool(grade is not None and grade.mode == "active"),
        )

    # 未知目标类型：绝不静默接受
    raise api_error(409, "APPEAL_TARGET_UNSUPPORTED", "该成绩类型暂不支持异议申请")


def check_daily_appeal_limit(redis_client: Redis, student_id: int) -> None:
    """每生每天最多 5 次异议：复用 reauth 的限流键模式；Redis 故障 fail-closed。"""
    key = f"appeal:daily:{student_id}:{datetime.now(timezone.utc).date().isoformat()}"
    try:
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, 48 * 3600)
    except Exception as exc:
        logger.error("appeal_rate_limit_unavailable", extra={"student_id": student_id})
        raise api_error(503, "APPEAL_RATE_LIMIT_UNAVAILABLE", "限流服务不可用，请稍后再试") from exc
    if count > APPEAL_DAILY_LIMIT:
        raise api_error(429, "APPEAL_DAILY_LIMITED",
                        f"每天最多提交 {APPEAL_DAILY_LIMIT} 次成绩异议，请明天再试")


def _duplicate_appeal(existing_id: int):
    return api_error(409, "APPEAL_DUPLICATE", "该次结果已提交过异议，请等待处理",
                     fields={"existing_appeal_id": existing_id})


def _is_dedupe_conflict(exc: IntegrityError) -> bool:
    msg = str(exc.orig)
    return (msg == "UNIQUE constraint failed: grade_appeals.dedupe_key"
            or (exc.orig.args[:1] == (1062,) and "uq_grade_appeal_dedupe" in msg))


def create_appeal(
    db: Session, redis_client: Redis, *, student: User, target_kind: str, target_id: int,
    reason: str, window_days: int,
) -> GradeAppeal:
    reason = (reason or "").strip()
    if len(reason) < APPEAL_MIN_REASON or len(reason) > APPEAL_MAX_REASON:
        raise api_error(422, "APPEAL_REASON_INVALID",
                        f"异议说明需 {APPEAL_MIN_REASON}-{APPEAL_MAX_REASON} 字")
    target = resolve_appeal_target(db, target_kind=target_kind, target_id=target_id,
                                   student_id=student.id)
    if not target.scorable:
        raise api_error(409, "APPEAL_NOT_SCORED", "该结果尚未产生正式 AI 成绩，不能申请异议")
    # 人工定分后保留旧 AI 记录供查阅，但它已不参与计分，也无法通过 AI 通道改分或重评。
    if target.manual_final:
        raise api_error(409, "MANUAL_SCORE_FINAL", "教师已人工定分，原 AI 成绩不再计分，如有疑问请联系教师")
    if target.code_grade is not None and target.code_grade.status in ("pending", "queued", "running"):
        raise api_error(409, "GRADING_IN_PROGRESS", "评分仍在进行，请等成绩公布后再申请")
    if target.code_grade is not None and target.code_grade.needs_teacher_review:
        raise api_error(409, "APPEAL_NOT_SCORED", "该结果已转人工复核，请等待教师处理")

    now = datetime.now(timezone.utc)
    visible_at = _as_utc(target.visible_at) or now
    deadline = visible_at + timedelta(days=window_days)
    if now > deadline:
        raise api_error(403, "APPEAL_WINDOW_CLOSED",
                        f"异议申请窗口已关闭（成绩公布后 {window_days} 天内可申请）")

    dedupe_key = appeal_dedupe_key(target_kind, target_id, target.result_revision)
    by_key = select(GradeAppeal.id).where(
        GradeAppeal.dedupe_key == dedupe_key, GradeAppeal.student_id == student.id)
    existing_id = db.scalar(by_key)
    if existing_id is not None:
        raise _duplicate_appeal(existing_id)

    appeal = GradeAppeal(
        target_kind=target_kind, target_id=target_id, student_id=student.id,
        code_grade_id=target.code_grade.id if target.code_grade is not None else None,
        result_revision_snapshot=target.result_revision,
        score_before=target.score_before,
        score_max=target.score_max,
        reason=reason,
        status="pending",
        route=target.route,
        visible_at=visible_at,
        dedupe_key=dedupe_key,
    )
    # Claim the unique result revision before consuming one of the student's
    # five slots. A daily-limit or Redis failure rolls back the claim as well.
    try:
        with db.begin_nested():
            db.add(appeal)
            db.flush()
            check_daily_appeal_limit(redis_client, student.id)
    except IntegrityError as exc:
        if not _is_dedupe_conflict(exc):
            raise
        # InnoDB's repeatable-read snapshot can predate the winning INSERT.
        winner_id = db.scalar(by_key.with_for_update(read=True))
        if winner_id is not None:
            raise _duplicate_appeal(winner_id) from exc
        # A concurrent withdrawal may have released the key already.
        raise api_error(409, "APPEAL_CHANGED", "该次结果的异议已变更，请刷新后重试",
                        retryable=True) from exc
    db.add(AuditEvent(
        actor_id=student.id, action="appeal.created",
        target_type="grade_appeal", target_id=str(appeal.id),
        reason=f"学生申请成绩异议（{target_kind}#{target_id}）",
        changes={"target_kind": target_kind, "target_id": target_id,
                 "result_revision": target.result_revision, "score_before": target.score_before},
    ))
    sync_appeal_notification(db, student.id)
    db.commit()
    db.refresh(appeal)
    return appeal


def _update_open_appeal(db: Session, appeal: GradeAppeal, student: User, *,
                        closed_message: str, **changes) -> None:
    # 学生读到的状态可能早于教师结案；条件写将检查与修改合为一次操作，
    # 也适用于不支持 SELECT FOR UPDATE 的 SQLite。
    result = db.execute(
        update(GradeAppeal)
        .where(GradeAppeal.id == appeal.id, GradeAppeal.student_id == student.id,
               GradeAppeal.status.in_(APPEAL_OPEN_STATUSES))
        .values(**changes)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise api_error(409, "APPEAL_NOT_OPEN", closed_message)
    db.refresh(appeal)  # 同一事务内派生通知需要最新状态


def withdraw_appeal(db: Session, *, appeal: GradeAppeal, student: User) -> GradeAppeal:
    if appeal.student_id != student.id:
        raise api_error(403, "FORBIDDEN", "只能撤回自己的异议申请")
    # 只有成功撤回才能清空唯一键、允许同一结果版本重新申请。
    _update_open_appeal(
        db, appeal, student, closed_message="该异议已处理完成，不能撤回",
        status="withdrawn", withdrawn_at=datetime.now(timezone.utc), dedupe_key=None,
    )
    db.add(AuditEvent(
        actor_id=student.id, action="appeal.withdrawn", target_type="grade_appeal",
        target_id=str(appeal.id), reason="学生撤回成绩异议",
    ))
    sync_appeal_notification(db, student.id)
    db.commit()
    db.refresh(appeal)
    return appeal


def reply_appeal(db: Session, *, appeal: GradeAppeal, student: User, message: str) -> GradeAppeal:
    if appeal.student_id != student.id:
        raise api_error(403, "FORBIDDEN", "只能回复自己的异议申请")
    if appeal.status not in APPEAL_OPEN_STATUSES:
        raise api_error(409, "APPEAL_NOT_OPEN", "该异议已处理完成，不能补充说明")
    message = (message or "").strip()
    if not message or len(message) > APPEAL_MAX_REASON:
        raise api_error(422, "APPEAL_REPLY_INVALID", f"补充说明需 1-{APPEAL_MAX_REASON} 字")
    _update_open_appeal(
        db, appeal, student, closed_message="该异议已处理完成，不能补充说明",
        student_reply=message,
    )
    db.add(AuditEvent(
        actor_id=student.id, action="appeal.replied", target_type="grade_appeal",
        target_id=str(appeal.id), reason="学生补充异议说明",
    ))
    sync_appeal_notification(db, student.id)
    db.commit()
    db.refresh(appeal)
    return appeal


# ── 作用域与列表 ────────────────────────────────────────────────


def appeal_scope_condition(db: Session, user: User):
    """教师可见范围：本人在授教学班（及未绑定教学班的本人负责课程旧任务）的目标；管理员不过滤。"""
    if user.role == "admin":
        return None
    owned_course_ids = select(Course.id).where(Course.teacher_id == user.id)
    offering_ids = select(CourseOffering.id).where(
        CourseOffering.teacher_id == user.id,
        CourseOffering.status.in_(("active", "archived")),
    )
    submission_scope = GradeAppeal.target_id.in_(
        select(Submission.id)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .where(or_(
            Assignment.offering_id.in_(offering_ids),
            and_(Assignment.offering_id.is_(None), Assignment.course_id.in_(owned_course_ids)),
        ))
    )
    exam_scope = GradeAppeal.target_id.in_(
        select(ExamAnswer.id)
        .join(ExamQuestion, ExamQuestion.id == ExamAnswer.question_id)
        .join(Exam, Exam.id == ExamQuestion.exam_id)
        .where(or_(
            Exam.offering_id.in_(offering_ids),
            and_(Exam.offering_id.is_(None), Exam.course_id.in_(owned_course_ids)),
        ))
    )
    lab_scope = GradeAppeal.target_id.in_(
        select(LabSubmission.submission_id)
        .join(ExperimentSubmission, ExperimentSubmission.id == LabSubmission.submission_id)
        .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
        .where(ExperimentRecord.offering_id.in_(offering_ids))
    )
    return or_(
        and_(GradeAppeal.target_kind == "submission", submission_scope),
        and_(GradeAppeal.target_kind == "exam_answer", exam_scope),
        and_(GradeAppeal.target_kind == "lab_submission", lab_scope),
    )


def require_appeal_permission(db: Session, appeal: GradeAppeal, actor: User) -> None:
    condition = appeal_scope_condition(db, actor)
    if condition is None:
        return
    visible = db.scalar(select(GradeAppeal.id).where(GradeAppeal.id == appeal.id).where(condition))
    if visible is None:
        raise api_error(403, "FORBIDDEN", "无权处理该成绩异议")


def _default_handler(actor: User) -> str:
    return "教师" if actor.role == "teacher" else "管理员"


def handle_appeal(
    db: Session, redis_client: Redis, *, appeal: GradeAppeal, actor: User, action: str,
    comment: str = "", score: float | Decimal | None = None,
    functional_score: float | Decimal | None = None,
    robustness_score: float | Decimal | None = None,
    algorithm_score: float | Decimal | None = None,
    quality_score: float | Decimal | None = None,
    final_score_100: float | Decimal | None = None,
    expected_result_revision: int | None = None,
) -> dict:
    """处理异议：维持 / 改分（走既有 override 通道）/ 重评（走既有 retry）/ 拒绝。"""
    require_appeal_permission(db, appeal, actor)
    target = lock_result_for_write(db, actor, appeal.target_kind, appeal.target_id)
    grade = None
    lab_state = None
    if appeal.code_grade_id is not None:
        grade = db.scalar(
            select(CodeGrade).where(CodeGrade.id == appeal.code_grade_id).with_for_update()
            .execution_options(populate_existing=True)
        )
    elif appeal.target_kind == "lab_submission":
        lab_state = db.scalar(
            select(LabSubmission).where(LabSubmission.submission_id == appeal.target_id)
            .with_for_update().execution_options(populate_existing=True)
        )
    appeal = db.scalar(select(GradeAppeal).where(GradeAppeal.id == appeal.id).with_for_update()
                       .execution_options(populate_existing=True))
    if appeal is None:
        raise api_error(404, "NOT_FOUND", "异议记录不存在")
    if appeal.status not in APPEAL_OPEN_STATUSES:
        raise api_error(409, "APPEAL_CLOSED", "该异议已处理完成")
    comment = (comment or "").strip()
    if appeal.status == "regrading":
        # 重评中的异议只能由真实重评结果（分数变化→adjusted，未变→upheld）
        # 或重评失败回到 pending 后按既有流程处理，不允许教师/管理员提前关闭。
        raise api_error(
            409, "APPEAL_REGRADING",
            "该异议正在重评中，必须等待重评结果，不能提前维持、拒绝、改分或重复发起重评",
        )

    # 待处理异议绑定申请时的评分版本。正在重评的异议会主动推进版本，仍走原收尾流程。
    pending_grade = appeal.status == "pending" and grade is not None
    pending_lab = appeal.status == "pending" and appeal.target_kind == "lab_submission"
    if (pending_grade and action in ("adjust", "regrade")
            and (grade.result_revision or 0) != appeal.result_revision_snapshot):
        raise api_error(409, "APPEAL_RESULT_CHANGED",
                        "申请后成绩已有更新，不能按旧异议改分或重评。请核对最新成绩，确认后可选择维持。")
    if pending_lab and action in ("adjust", "regrade"):
        current_lab_rev = (lab_state.published_grade_id or 0) if lab_state is not None else 0
        if current_lab_rev != appeal.result_revision_snapshot:
            raise api_error(409, "APPEAL_RESULT_CHANGED",
                            "申请后成绩已有更新，不能按旧异议改分或重评。请核对最新成绩，确认后可选择维持。")

    if action in ("uphold", "reject"):
        if not comment:
            raise api_error(422, "APPEAL_COMMENT_REQUIRED", "维持或拒绝必须填写处理说明")
        appeal.status = "upheld" if action == "uphold" else "rejected"
        # 人工定分不改写旧 AI 记录；考试题也要读取折算并舍入后的实际得分。
        appeal.score_after = (
            target.score
            if (pending_grade or pending_lab) and target.score is not None
            else appeal.score_before
        )
        appeal.handler_comment = comment
        appeal.resolved_by_id = actor.id
        appeal.resolved_at = datetime.now(timezone.utc)
        db.add(AuditEvent(
            actor_id=actor.id, action=f"appeal.{appeal.status}", target_type="grade_appeal",
            target_id=str(appeal.id), reason=comment[:500],
            changes={"score_before": appeal.score_before, "score_after": appeal.score_after,
                     "handler_comment": comment},
        ))
        sync_appeal_notification(db, appeal.student_id)
        db.commit()
        db.refresh(appeal)
        return _handle_result(appeal)

    if action == "adjust":
        return _adjust_appeal(
            db, appeal, actor, comment=comment, score=score,
            functional_score=functional_score, robustness_score=robustness_score,
            algorithm_score=algorithm_score, quality_score=quality_score,
            final_score_100=final_score_100,
            expected_result_revision=expected_result_revision,
        )

    if action == "regrade":
        return _regrade_appeal(db, redis_client, appeal, actor, comment)

    raise api_error(400, "INVALID_ACTION", "action 必须是 uphold/adjust/regrade/reject")


def _handle_result(appeal: GradeAppeal) -> dict:
    return {
        "ok": True, "appeal_id": appeal.id, "status": appeal.status,
        "score_before": appeal.score_before, "score_after": appeal.score_after,
        "score_max": appeal.score_max,
        "regrade_run_id": appeal.regrade_run_id,
    }


def _adjust_appeal(
    db: Session, appeal: GradeAppeal, actor: User, *, comment: str,
    score: float | Decimal | None, functional_score: float | Decimal | None,
    robustness_score: float | Decimal | None, algorithm_score: float | Decimal | None,
    quality_score: float | Decimal | None, final_score_100: float | Decimal | None,
    expected_result_revision: int | None,
) -> dict:
    """改分：作业/考试编程题与自主练习走既有 override 路径；实验走既有 lab manual_review 通道。"""
    if not comment:
        raise api_error(422, "APPEAL_COMMENT_REQUIRED", "改分必须填写处理说明")

    if appeal.target_kind in ("submission", "exam_answer", "practice_submission"):
        from app.api.ai_grading import _apply_grade_override
        from app.schemas.appeals import AppealScoreOverride

        grade = db.get(CodeGrade, appeal.code_grade_id) if appeal.code_grade_id else None
        if grade is None:
            raise api_error(409, "APPEAL_TARGET_MISSING", "评分记录不存在，无法改分")
        if score is not None and final_score_100 is not None:
            raise api_error(422, "APPEAL_SCORE_FIELDS_CONFLICT",
                            "普通分数 score 与高级百分制 final_score_100 不能同时提交")
        if appeal.target_kind == "exam_answer" and appeal.score_max is None:
            raise api_error(409, "FROZEN_POINTS_MISSING",
                            "该异议没有可信冻结满分，不能修改考试成绩")
        if expected_result_revision is None:
            raise api_error(422, "APPEAL_EXPECTED_REVISION_REQUIRED",
                            "改分必须携带 expected_result_revision，请刷新当前结果后再提交")

        def as_decimal(value, field_name):
            try:
                number = value if isinstance(value, Decimal) else Decimal(str(value))
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise api_error(422, "SCORE_INVALID", f"{field_name} 必须是有限十进制数") from exc
            if not number.is_finite():
                raise api_error(422, "SCORE_INVALID", f"{field_name} 必须是有限十进制数")
            return number

        effective_final = as_decimal(final_score_100, "final_score_100") if final_score_100 is not None else None
        if score is not None:
            ordinary = as_decimal(score, "score")
            maximum = Decimal(str(appeal.score_max or 100.0))
            if ordinary < 0 or ordinary > maximum:
                raise api_error(422, "SCORE_OUT_OF_RANGE",
                                f"得分必须在 0 到本任务满分 {float(maximum):g} 分之间",
                                fields={"score": [f"得分必须在 0 到 {float(maximum):g} 之间"]})
            effective_final = (ordinary / maximum * Decimal(100)).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if effective_final is not None and (effective_final < 0 or effective_final > 100):
            raise api_error(422, "SCORE_OUT_OF_RANGE", "百分制分数必须在 0 到 100 分之间")
        from pydantic import ValidationError

        try:
            payload = AppealScoreOverride(
                algorithm_score=algorithm_score, quality_score=quality_score,
                functional_score=functional_score, robustness_score=robustness_score,
                final_score_100=effective_final,
                reason=comment,
                expected_result_revision=expected_result_revision,
            )
        except ValidationError as exc:
            first_msg = exc.errors()[0].get("msg", "改分参数不合法") if exc.errors() else "改分参数不合法"
            raise api_error(422, "APPEAL_OVERRIDE_INVALID", first_msg) from exc
        # 既有 override 路径自带：target → CodeGrade 锁序 + 三类 409 + 清 claim_token
        # + 递增 CodeGrade.result_revision + 写 GradeOverride
        result = _apply_grade_override(db, grade.id, payload, actor)
        appeal.status = "adjusted"
        final_after = (result.get("replacement") or {}).get("final_score_100")
        appeal.score_after = (
            db.get(ExamAnswer, appeal.target_id).score
            if appeal.target_kind == "exam_answer" and final_after is not None
            else final_after
        )
    elif appeal.target_kind == "lab_submission":
        from app.schemas.lab import LabReviewRequest
        from app.services.lab_grading import manual_review

        submission = db.get(ExperimentSubmission, appeal.target_id)
        record = db.get(ExperimentRecord, submission.record_id) if submission is not None else None
        if submission is None or record is None or record.student_id != appeal.student_id:
            raise api_error(404, "APPEAL_TARGET_NOT_FOUND", "实验提交不存在")
        lab_state = db.scalar(
            select(LabSubmission).where(LabSubmission.submission_id == appeal.target_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        current_lab_rev = (lab_state.published_grade_id or 0) if lab_state is not None else 0
        if expected_result_revision is None:
            raise api_error(422, "APPEAL_EXPECTED_REVISION_REQUIRED",
                            "改分必须携带 expected_result_revision，请刷新当前结果后再提交")
        if int(expected_result_revision) != current_lab_rev:
            raise api_error(
                409, "RESULT_REVISION_CONFLICT",
                "评分结果已被其他操作更新，请刷新后核对当前分数再重试",
                fields={
                    "expected_result_revision": [str(expected_result_revision)],
                    "current_result_revision": [str(current_lab_rev)],
                },
            )
        if score is None or final_score_100 is not None:
            raise api_error(422, "APPEAL_SCORE_REQUIRED", "实验改分必须给出 0-100 的总分")
        try:
            lab_score = score if isinstance(score, Decimal) else Decimal(str(score))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise api_error(422, "SCORE_INVALID", "实验改分必须是有限十进制数") from exc
        if not lab_score.is_finite() or lab_score < 0 or lab_score > 100:
            raise api_error(422, "SCORE_OUT_OF_RANGE", "实验改分必须在 0 到 100 分之间")
        manual_review(db, submission, actor,
                      LabReviewRequest(score=float(lab_score), feedback=comment, reason=comment))
        appeal.status = "adjusted"
        appeal.score_after = float(lab_score)
    else:
        raise api_error(409, "APPEAL_TARGET_UNSUPPORTED", "该成绩类型暂不支持人工改分")

    appeal.handler_comment = comment
    appeal.resolved_by_id = actor.id
    appeal.resolved_at = datetime.now(timezone.utc)
    db.add(AuditEvent(
        actor_id=actor.id, action="appeal.adjusted", target_type="grade_appeal",
        target_id=str(appeal.id), reason=comment[:500],
        changes={"score_before": appeal.score_before, "score_after": appeal.score_after,
                 "target_kind": appeal.target_kind, "target_id": appeal.target_id,
                 "handler_comment": comment},
    ))
    sync_appeal_notification(db, appeal.student_id)
    db.commit()
    db.refresh(appeal)
    return _handle_result(appeal)


def _regrade_appeal(
    db: Session, redis_client: Redis, appeal: GradeAppeal, actor: User, comment: str,
) -> dict:
    """重评：走既有 retry 机制，appeal 置 regrading，完成前不关闭处理流程。"""
    if not comment:
        raise api_error(422, "APPEAL_COMMENT_REQUIRED", "发起重评必须填写处理说明")

    # 先落 appeal 状态与审计，再触发重评：重评入队内部会 commit，
    # 顺序反过来会留下「已重新入队但异议仍显示待处理」的半提交窗口。
    appeal.status = "regrading"
    appeal.handler_comment = comment
    appeal.score_after = None
    appeal.resolved_at = None
    db.add(AuditEvent(
        actor_id=actor.id, action="appeal.regrade_requested", target_type="grade_appeal",
        target_id=str(appeal.id), reason=comment[:500],
        changes={"target_kind": appeal.target_kind, "target_id": appeal.target_id,
                 "handler_comment": comment},
    ))
    db.flush()

    if appeal.target_kind in ("submission", "exam_answer", "practice_submission"):
        from app.api.ai_grading import _requeue_grade

        grade = db.get(CodeGrade, appeal.code_grade_id) if appeal.code_grade_id else None
        if grade is None:
            raise api_error(409, "APPEAL_TARGET_MISSING", "评分记录不存在，无法发起重评")
        # allow_completed：异议本身就是「对已完成结果的合法重评理由」；
        # 其余保护（来源版本校验、三类 409、清认领、代次递增）与普通 retry 完全一致
        result = _requeue_grade(db, redis_client, grade, allow_completed=True, commit=False, actor=actor)
        if not result.get("ok"):
            raise api_error(409, "APPEAL_REGRADE_REJECTED", result.get("message") or "重评入队失败")
    elif appeal.target_kind == "lab_submission":
        from app.services.lab_submission_service import enqueue_regrade

        submission = db.get(ExperimentSubmission, appeal.target_id)
        state = db.get(LabSubmission, appeal.target_id)
        if submission is None or state is None:
            raise api_error(404, "APPEAL_TARGET_NOT_FOUND", "实验提交不存在")
        run = enqueue_regrade(db, submission, actor, reason=f"成绩异议重评：{comment}")
        appeal.regrade_run_id = run.id
        # 重评由实验判题 worker 异步完成，现有复核标志让教师侧能看到待办
        state.review_requested = True
        state.review_reason = f"成绩异议重评：{comment}"[:2000]
    else:
        raise api_error(409, "APPEAL_TARGET_UNSUPPORTED", "该成绩类型暂不支持重评")

    sync_appeal_notification(db, appeal.student_id)
    db.commit()
    if appeal.target_kind in ("submission", "exam_answer", "practice_submission"):
        from app.services.ai_grading_queue import wake_ai_grade
        wake_ai_grade(db, redis_client, appeal.code_grade_id)
    db.refresh(appeal)
    return _handle_result(appeal)


def resolve_regrading_appeals(db: Session, code_grade_id: int) -> list[int]:
    """AI 终态写入成功后回查该目标的重评异议：按分数是否变化转 adjusted / upheld。

    仅有效的新分数可以结案。重评失败或转人工复核时，队列调用
    ``fail_regrading_appeals`` 将异议退回待处理。
    """
    grade = db.scalar(
        select(CodeGrade).where(CodeGrade.id == code_grade_id)
        .execution_options(populate_existing=True)
    )
    if grade is None or grade.status != "completed":
        return []
    if grade.submission_id:
        target_kind, target_id = "submission", grade.submission_id
    elif grade.exam_answer_id:
        target_kind, target_id = "exam_answer", grade.exam_answer_id
    elif grade.practice_submission_id:
        target_kind, target_id = "practice_submission", grade.practice_submission_id
    else:
        return []
    after_value = (db.get(ExamAnswer, target_id).score if target_kind == "exam_answer"
                   else grade.final_score_100)
    if after_value is None or not math.isfinite(float(after_value)):
        return []

    rows = db.scalars(
        select(GradeAppeal).where(
            GradeAppeal.target_kind == target_kind,
            GradeAppeal.target_id == target_id,
            GradeAppeal.status == "regrading",
        ).with_for_update().execution_options(populate_existing=True)
    ).all()
    resolved: list[int] = []
    now = datetime.now(timezone.utc)
    for appeal in rows:
        after = float(after_value)
        before = appeal.score_before
        changed = before is not None and abs(float(before) - after) > 1e-9
        appeal.status = "adjusted" if changed else "upheld"
        appeal.score_after = after
        appeal.resolved_at = now
        if not appeal.handler_comment:
            appeal.handler_comment = "重评完成"
        db.add(AuditEvent(
            actor_id=None, action=f"appeal.regrade_{appeal.status}", target_type="grade_appeal",
            target_id=str(appeal.id), reason="重评完成，按分数变化自动结转",
            changes={"score_before": before, "score_after": after,
                     "code_grade_id": code_grade_id, "result_revision": grade.result_revision},
        ))
        sync_appeal_notification(db, appeal.student_id)
        resolved.append(appeal.id)
    if resolved:
        logger.info("appeal_regrade_resolved", extra={"appeals": resolved, "grade": code_grade_id})
    return resolved


def fail_regrading_appeals(db: Session, code_grade_id: int, reason: str) -> list[int]:
    """AI 重评失败或进入 review_required 时把关联 regrading 异议退回 pending，避免永久锁死。"""
    grade = db.scalar(
        select(CodeGrade).where(CodeGrade.id == code_grade_id)
        .execution_options(populate_existing=True)
    )
    if grade is None:
        return []
    if grade.submission_id:
        target_kind, target_id = "submission", grade.submission_id
    elif grade.exam_answer_id:
        target_kind, target_id = "exam_answer", grade.exam_answer_id
    elif grade.practice_submission_id:
        target_kind, target_id = "practice_submission", grade.practice_submission_id
    else:
        return []

    rows = db.scalars(
        select(GradeAppeal).where(
            GradeAppeal.target_kind == target_kind,
            GradeAppeal.target_id == target_id,
            GradeAppeal.status == "regrading",
        ).with_for_update().execution_options(populate_existing=True)
    ).all()
    affected: list[int] = []
    current_revision = int(grade.result_revision or 0)
    for appeal in rows:
        appeal.status = "pending"
        appeal.score_after = None
        appeal.resolved_at = None
        appeal.result_revision_snapshot = current_revision
        prior = (appeal.handler_comment or "").strip()
        appeal.handler_comment = (
            f"{prior}\n重评未能完成：{reason}" if prior else f"重评未能完成：{reason}"
        )[:2000]
        db.add(AuditEvent(
            actor_id=None, action="appeal.regrade_failed", target_type="grade_appeal",
            target_id=str(appeal.id), reason=reason[:500],
            changes={"code_grade_id": code_grade_id, "status": "pending",
                     "result_revision": current_revision},
        ))
        sync_appeal_notification(db, appeal.student_id)
        affected.append(appeal.id)
    if affected:
        logger.info("appeal_regrade_failed", extra={"appeals": affected, "grade": code_grade_id})
    return affected


def resolve_lab_regrade_appeals(db: Session, run_id: int, score: float) -> list[int]:
    """Close only appeals linked to this successfully published lab run."""
    if not math.isfinite(float(score)):
        return []
    rows = db.scalars(
        select(GradeAppeal).where(
            GradeAppeal.target_kind == "lab_submission",
            GradeAppeal.regrade_run_id == run_id,
            GradeAppeal.status == "regrading",
        ).with_for_update()
    ).all()
    if not rows:
        return []
    now = datetime.now(timezone.utc)
    resolved = []
    for appeal in rows:
        before = appeal.score_before
        changed = before is not None and abs(float(before) - float(score)) > 0.005
        appeal.status = "adjusted" if changed else "upheld"
        appeal.score_after = float(score)
        appeal.resolved_at = now
        appeal.handler_comment = appeal.handler_comment or "异议重评已发布"
        db.add(AuditEvent(
            actor_id=None, action=f"appeal.regrade_{appeal.status}",
            target_type="grade_appeal", target_id=str(appeal.id),
            reason="关联实验重评成绩已正式发布",
            changes={"score_before": before, "score_after": appeal.score_after,
                     "regrade_run_id": run_id},
        ))
        sync_appeal_notification(db, appeal.student_id)
        resolved.append(appeal.id)
    return resolved


def fail_lab_regrade_appeals(db: Session, run_id: int, reason: str) -> list[int]:
    """Return appeals to pending when their linked run fails or cannot publish."""
    rows = db.scalars(
        select(GradeAppeal).where(
            GradeAppeal.target_kind == "lab_submission",
            GradeAppeal.regrade_run_id == run_id,
            GradeAppeal.status == "regrading",
        ).with_for_update()
    ).all()
    affected = []
    for appeal in rows:
        appeal.status = "pending"
        appeal.score_after = None
        appeal.resolved_at = None
        prior = (appeal.handler_comment or "").strip()
        appeal.handler_comment = (f"{prior}\n重评未能发布：{reason}" if prior else
                                  f"重评未能发布：{reason}")[:2000]
        db.add(AuditEvent(
            actor_id=None, action="appeal.regrade_failed", target_type="grade_appeal",
            target_id=str(appeal.id), reason=reason[:500],
            changes={"regrade_run_id": run_id, "status": "pending"},
        ))
        sync_appeal_notification(db, appeal.student_id)
        affected.append(appeal.id)
    return affected


# ── 通知派生（供 notification_service 使用） ──────────────────────


def teacher_pending_appeal_items(db: Session, teacher: User, limit: int = 20) -> dict[str, dict]:
    condition = appeal_scope_condition(db, teacher)
    if condition is None:
        return {}
    rows = db.scalars(
        select(GradeAppeal).where(GradeAppeal.status.in_(APPEAL_OPEN_STATUSES))
        .where(condition)
        .order_by(GradeAppeal.created_at.desc(), GradeAppeal.id.desc()).limit(limit)
    ).all()
    items: dict[str, dict] = {}
    for appeal in rows:
        student = db.get(User, appeal.student_id)
        status_text = "待处理" if appeal.status == "pending" else "重评中"
        items[f"appeal:{appeal.id}:pending"] = {
            "type": "appeal",
            "title": f"成绩异议{status_text}",
            "content": f"{student.real_name if student else '学生'} 对 {appeal.target_kind} 成绩提出异议"
                       f"（原分 {appeal.score_before if appeal.score_before is not None else '—'}）",
            "entity_kind": "grade_appeal",
            "entity_id": appeal.id,
            "route": f"/teacher/ai-grading?appeal={appeal.id}",
            "priority": "important",
        }
    return items


def count_offering_pending_appeals(db: Session, offering_id: int) -> int:
    """教学班范围内未决（待处理/重评中）异议数——成绩册只提示，不阻止发布。"""
    submission_scope = GradeAppeal.target_id.in_(
        select(Submission.id)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .where(Assignment.offering_id == offering_id)
    )
    exam_scope = GradeAppeal.target_id.in_(
        select(ExamAnswer.id)
        .join(ExamQuestion, ExamQuestion.id == ExamAnswer.question_id)
        .join(Exam, Exam.id == ExamQuestion.exam_id)
        .where(Exam.offering_id == offering_id)
    )
    lab_scope = GradeAppeal.target_id.in_(
        select(LabSubmission.submission_id)
        .join(ExperimentSubmission, ExperimentSubmission.id == LabSubmission.submission_id)
        .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
        .where(ExperimentRecord.offering_id == offering_id)
    )
    return int(db.scalar(
        select(func.count()).select_from(GradeAppeal).where(
            GradeAppeal.status.in_(APPEAL_OPEN_STATUSES),
            or_(
                and_(GradeAppeal.target_kind == "submission", submission_scope),
                and_(GradeAppeal.target_kind == "exam_answer", exam_scope),
                and_(GradeAppeal.target_kind == "lab_submission", lab_scope),
            ),
        )
    ) or 0)


def list_student_appeal_candidates(
    db: Session,
    *,
    student: User,
    target_kind: str | None = None,
    query: str | None = None,
    window_days: int = 7,
    limit: int = 50,
) -> list[dict]:
    """列出学生本人可搜索选择的已评分记录，避免手动输入原始 ID（S07）。

    严格遵守单次成绩异议边界：
    - 仅返回学生本人记录；
    - 绝不包含课程总评，绝不泄露未向学生公开的考试成绩；
    - 标明是否在异议窗口内、是否已提交过同版本异议。
    """
    from sqlalchemy.orm import defer

    if target_kind is not None and target_kind not in APPEAL_TARGET_KINDS:
        raise api_error(400, "INVALID_TARGET_KIND", "不支持的成绩异议目标类型")

    if limit <= 0:
        return []
    now = datetime.now(timezone.utc)
    keyword = (query or "").strip().lower()
    kinds = [target_kind] if target_kind else list(APPEAL_TARGET_KINDS)

    existing_keys = set(
        db.scalars(
            select(GradeAppeal.dedupe_key).where(
                GradeAppeal.student_id == student.id,
                GradeAppeal.dedupe_key.is_not(None),
            )
        ).all()
    )

    candidates: list[tuple[bool, float, int, dict]] = []

    # Stream only this student's qualifying grades. The fetch batch is not a
    # history cutoff: an eligible / searched result may lie beyond an entire
    # batch of manual or already appealed grades.
    source_exhausted = False

    def _source_rows(statement):
        nonlocal source_exhausted
        source_exhausted = False
        with db.execute(statement.execution_options(yield_per=80)) as result:
            for row in result:
                yield row
                if source_exhausted:
                    break

    def _add_candidate(
        *,
        kind: str,
        target_id: int,
        title: str,
        subtitle: str,
        course_title: str | None,
        score: float | None,
        score_max: float,
        visible_at: datetime | None,
        result_revision: int,
        route: str | None,
    ) -> None:
        nonlocal source_exhausted
        vis = _as_utc(visible_at) or now
        expires_at = vis + timedelta(days=window_days)
        dedupe = appeal_dedupe_key(kind, target_id, result_revision)
        already_appealed = dedupe in existing_keys
        within_window = now <= expires_at
        order = (-vis.timestamp(), -target_id)
        if len(candidates) == limit:
            tail = candidates[-1]
            # No later row in a visible-time ordered source can beat the
            # retained tail once it too is eligible, or this source has expired.
            # Exam publication time is derived separately (SQL orders by ID).
            if (not tail[0] or not within_window) and tail[1:3] <= order:
                source_exhausted = kind != "exam_answer"
                return
        eligible = within_window and not already_appealed
        ineligible_reason = None
        if already_appealed:
            ineligible_reason = "已提交异议"
        elif not within_window:
            ineligible_reason = f"已超过 {window_days} 天申请期"

        if keyword:
            haystack = " ".join(
                part for part in (title, subtitle, course_title or "", str(target_id), f"#{target_id}") if part
            ).lower()
            if keyword not in haystack:
                return

        item = {
            "target_kind": kind,
            "target_id": target_id,
            "title": title,
            "subtitle": subtitle,
            "course_title": course_title,
            "score": score,
            "score_max": score_max,
            "graded_at": vis.isoformat(),
            "window_expires_at": expires_at.isoformat(),
            "eligible": eligible,
            "ineligible_reason": ineligible_reason,
            "route": route,
        }
        insort_right(candidates, (not eligible, *order, item), key=lambda entry: entry[:3])
        if len(candidates) > limit:
            candidates.pop()

    if "submission" in kinds:
        rows = _source_rows(
            select(Submission, CodeGrade, JudgeQuestion, Assignment, Course)
            .options(defer(Submission.code, raiseload=True))
            .join(CodeGrade, CodeGrade.submission_id == Submission.id)
            .outerjoin(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
            .outerjoin(Assignment, Assignment.id == JudgeQuestion.assignment_id)
            .outerjoin(Course, Course.id == Assignment.course_id)
            .where(
                Submission.student_id == student.id,
                CodeGrade.mode == "active",
                CodeGrade.status == "completed",
                CodeGrade.needs_teacher_review.is_(False),
            )
            .order_by(
                func.coalesce(CodeGrade.finished_at, Submission.finished_at, Submission.created_at).desc(),
                Submission.id.desc(),
            )
        )
        for submission, grade, question, assignment, course in rows:
            if has_manual_final(submission):
                continue
            visible_at = grade.finished_at or submission.finished_at or submission.created_at
            title = question.title if question is not None else f"作业提交 #{submission.id}"
            subtitle = " · ".join(
                p for p in (course.title if course else None, assignment.title if assignment else None) if p
            )
            _add_candidate(
                kind="submission",
                target_id=submission.id,
                title=title,
                subtitle=subtitle,
                course_title=course.title if course else None,
                score=grade.final_score_100 if grade.final_score_100 is not None else submission.score,
                score_max=100.0,
                visible_at=visible_at,
                result_revision=grade.result_revision or 0,
                route=f"/student/submissions/{submission.id}",
            )

    if "exam_answer" in kinds:
        from app.services.exam_service import exam_score_visible_at, is_exam_score_visible
        from app.services.grading_version_service import frozen_points_for_question

        rows = _source_rows(
            select(ExamAnswer, ExamSubmission, CodeGrade, ExamQuestion, Exam, Course)
            .options(defer(ExamAnswer.code_answer, raiseload=True))
            .join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
            .join(CodeGrade, CodeGrade.exam_answer_id == ExamAnswer.id)
            .outerjoin(ExamQuestion, ExamQuestion.id == ExamAnswer.question_id)
            .outerjoin(Exam, Exam.id == func.coalesce(ExamQuestion.exam_id, ExamSubmission.exam_id))
            .outerjoin(Course, Course.id == Exam.course_id)
            .where(
                ExamSubmission.student_id == student.id,
                CodeGrade.mode == "active",
                CodeGrade.status == "completed",
                CodeGrade.needs_teacher_review.is_(False),
            )
            .order_by(ExamAnswer.id.desc())
            .execution_options(teaching_history=True)
        )
        for answer, parent, grade, question, exam, course in rows:
            if exam is None or not is_exam_score_visible(exam, parent):
                continue
            if answer.manual_score_at is not None or answer.manual_score_reason is not None:
                continue
            score_max = frozen_points_for_question(parent, answer.question_id)
            if score_max is None or score_max <= 0:
                continue
            visible_at = exam_score_visible_at(exam, parent, grade=grade, answer=answer)
            raw_prompt = (question.prompt if question is not None else "") or ""
            first_line = next((ln.strip() for ln in raw_prompt.splitlines() if ln.strip()), "")
            title = (first_line[:60] + "…") if len(first_line) > 60 else (first_line or f"考试编程题 #{answer.id}")
            subtitle = " · ".join(
                p for p in (course.title if course else None, exam.title if exam else None) if p
            )
            _add_candidate(
                kind="exam_answer",
                target_id=answer.id,
                title=title,
                subtitle=subtitle,
                course_title=course.title if course else None,
                score=answer.score if answer.score is not None else grade.scaled_score,
                score_max=float(score_max),
                visible_at=visible_at,
                result_revision=grade.result_revision or 0,
                route=f"/student/exams/{exam.id}",
            )

    if "lab_submission" in kinds:
        rows = _source_rows(
            select(LabSubmission, ExperimentSubmission, ExperimentRecord, LabGradeRevision, Lesson, ExperimentModule, CourseOffering, Course)
            .options(
                defer(ExperimentSubmission.cells_snapshot, raiseload=True),
                defer(ExperimentSubmission.outputs_snapshot, raiseload=True),
            )
            .join(ExperimentSubmission, ExperimentSubmission.id == LabSubmission.submission_id)
            .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
            .join(LabGradeRevision, LabGradeRevision.id == LabSubmission.published_grade_id)
            .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
            .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
            .outerjoin(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id)
            .outerjoin(Course, Course.id == CourseOffering.course_id)
            .where(
                ExperimentRecord.student_id == student.id,
                LabSubmission.published_grade_id.is_not(None),
            )
            .order_by(
                func.coalesce(LabGradeRevision.published_at, ExperimentSubmission.submitted_at, ExperimentSubmission.created_at).desc(),
                ExperimentSubmission.id.desc(),
            )
            .execution_options(teaching_history=True)
        )
        for state, exp_sub, _record, grade, lesson, module, _offering, course in rows:
            visible_at = grade.published_at or exp_sub.submitted_at or exp_sub.created_at
            title = (lesson.title if lesson else None) or (module.name if module else None) or f"实验提交 #{state.submission_id}"
            _add_candidate(
                kind="lab_submission",
                target_id=state.submission_id,
                title=title,
                subtitle=course.title if course else "独立实验",
                course_title=course.title if course else None,
                score=grade.total,
                score_max=100.0,
                visible_at=visible_at,
                result_revision=state.published_grade_id or 0,
                route=f"/student/history/experiment/{state.submission_id}",
            )

    if "practice_submission" in kinds:
        from app.models.practice import PracticeProblem, PracticeSubmission

        rows = _source_rows(
            select(PracticeSubmission, CodeGrade, PracticeProblem)
            .options(defer(PracticeSubmission.code, raiseload=True))
            .join(CodeGrade, CodeGrade.practice_submission_id == PracticeSubmission.id)
            .outerjoin(PracticeProblem, PracticeProblem.id == PracticeSubmission.problem_id)
            .where(
                PracticeSubmission.student_id == student.id,
                PracticeSubmission.grading_mode == "ai",
                CodeGrade.mode == "active",
                CodeGrade.status == "completed",
                CodeGrade.needs_teacher_review.is_(False),
            )
            .order_by(
                func.coalesce(CodeGrade.finished_at, PracticeSubmission.finished_at, PracticeSubmission.created_at).desc(),
                PracticeSubmission.id.desc(),
            )
        )
        for sub, grade, problem in rows:
            visible_at = grade.finished_at or sub.finished_at or sub.created_at
            title = problem.title if problem is not None else f"练习提交 #{sub.id}"
            _add_candidate(
                kind="practice_submission",
                target_id=sub.id,
                title=title,
                subtitle="自主练习",
                course_title=None,
                score=grade.final_score_100 if grade.final_score_100 is not None else sub.score,
                score_max=100.0,
                visible_at=visible_at,
                result_revision=grade.result_revision or 0,
                route=f"/student/practice/submissions/{sub.id}",
            )

    return [entry[3] for entry in candidates]
