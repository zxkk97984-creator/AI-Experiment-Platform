"""站内通知服务——从教师工作台待办、公告、成绩异议与 AI 评分结果派生并持久化已读状态。

通知按角色派生：教师看到工作台待办/公告/待处理异议，学生看到自己的成绩异议进度、
AI 评分完成与教师改分结果。所有条目用 ``dedupe_key`` 幂等物化，重复派生不会重复发。
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, SessionTransactionOrigin

from app.models import (
    CodeGrade,
    Exam,
    ExamAnswer,
    ExamSubmission,
    GradeAppeal,
    GradeOverride,
    Notification,
    NotificationRead,
    Submission,
    User,
)
from app.schemas.notifications import NotificationListRead, NotificationRead as NotificationReadSchema

NOTIFICATION_LIMIT = 50
STUDENT_GRADE_LIMIT = 20


def _urgency_priority(urgency: str) -> str:
    return {"urgent": "urgent", "soon": "important"}.get(urgency, "normal")


def sync_user_notifications(db: Session, user: User, now: datetime | None = None) -> None:
    """按角色派生物化通知：学生只看自己的成绩与异议，教师只看所教范围。"""
    if user.role == "student":
        sync_student_notifications(db, user, now=now)
    else:
        sync_teacher_notifications(db, user, now=now)


def _materialize(db: Session, user: User, current: dict[str, dict], *, commit: bool = True) -> None:
    """把当前可见通知物化到库：新增/更新/隐藏，已读回执保留。"""
    # A standalone inbox owns the transaction. SQLite SAVEPOINT before
    # SELECT pins a read lock that cannot upgrade while another tab saves;
    # MySQL rolls back the entire transaction on deadlock, including savepoints.
    dialect = db.get_bind().dialect.name
    transaction = db.get_transaction()
    standalone = (
        commit and not (db.new or db.dirty or db.deleted or db.in_nested_transaction())
        and (transaction is None or transaction.origin == SessionTransactionOrigin.AUTOBEGIN)
        and (dialect == "mysql" or (
            dialect == "sqlite" and not db.connection().connection.driver_connection.in_transaction
        ))
    )
    recipient_id = user.id
    try:
        _write_notifications(db, recipient_id, current, commit=commit, standalone=standalone)
    except OperationalError as exc:
        if not standalone or dialect != "mysql" or exc.orig.args[:1] != (1213,):
            raise
        # Two inboxes can insert the same initial set at once. InnoDB has
        # rolled back this writer; re-read once and reuse the original keys.
        db.rollback()
        _write_notifications(db, recipient_id, current, commit=commit, standalone=standalone)


def _write_notifications(db: Session, recipient_id: int, current: dict[str, dict], *,
                         commit: bool, standalone: bool) -> None:
    try:
        # Preserve the caller's transaction on uniqueness races (e.g. appeals).
        with nullcontext() if standalone else db.begin_nested():
            existing = db.scalars(
                select(Notification).where(Notification.recipient_id == recipient_id)
            ).all()
            by_key = {row.dedupe_key: row for row in existing}

            for key, payload in current.items():
                row = by_key.get(key)
                if row is None:
                    db.add(Notification(recipient_id=recipient_id, dedupe_key=key, **payload))
                    continue
                changed = False
                for field, value in payload.items():
                    if getattr(row, field) != value:
                        setattr(row, field, value)
                        changed = True
                if not row.visible or changed:
                    row.visible = True
            for key, row in by_key.items():
                if key not in current:
                    row.visible = False
            db.flush()
        if commit:
            db.commit()
    except IntegrityError:
        # 多实例同时派生时唯一键冲突视为已同步
        if commit:
            db.rollback()


def sync_teacher_notifications(db: Session, user: User, now: datetime | None = None) -> None:
    """物化当前可见通知；已消失的待办自动隐藏，已读回执保留。"""
    from app.services.dashboard_service import build_teacher_dashboard

    dashboard = build_teacher_dashboard(db, user, now=now)
    current: dict[str, dict] = {}

    for item in dashboard.work_items:
        key = f"work:{item.kind}:{item.id}"
        content = " · ".join(
            part for part in (item.course_title or "", item.detail or "") if part
        )
        current[key] = {
            "type": "work",
            "title": item.title[:200],
            "content": content[:500],
            "entity_kind": item.kind[:30],
            "entity_id": item.id,
            "route": item.route or "",
            "priority": _urgency_priority(item.urgency),
        }

    for notice in dashboard.announcements:
        key = f"announcement:{notice.id}"
        content = notice.content if notice.course_title is None else f"{notice.course_title} · {notice.content}"
        current[key] = {
            "type": "announcement",
            "title": notice.title[:200],
            "content": content[:500],
            "entity_kind": "announcement",
            "entity_id": notice.id,
            "route": "",
            "priority": notice.priority,
        }

    # 待处理异议：教师按在授范围派生，处理完成自动隐藏
    from app.services.appeal_service import teacher_pending_appeal_items

    current.update(teacher_pending_appeal_items(db, user))

    _materialize(db, user, current)


def sync_student_notifications(db: Session, user: User, now: datetime | None = None,
                               *, commit: bool = True) -> None:
    """学生通知：成绩异议进度/结果、AI 评分完成、教师改分。"""
    from app.services.exam_service import is_exam_score_visible

    current: dict[str, dict] = {}

    appeals = db.execute(
        select(GradeAppeal, ExamSubmission, Exam)
        .outerjoin(ExamAnswer, and_(GradeAppeal.target_kind == "exam_answer", ExamAnswer.id == GradeAppeal.target_id))
        .outerjoin(ExamSubmission, and_(ExamSubmission.id == ExamAnswer.submission_id, ExamSubmission.student_id == user.id))
        .outerjoin(Exam, Exam.id == ExamSubmission.exam_id)
        .where(GradeAppeal.student_id == user.id)
        .execution_options(teaching_history=True)
        .order_by(GradeAppeal.created_at.desc(), GradeAppeal.id.desc()).limit(STUDENT_GRADE_LIMIT)
    ).all()
    for appeal, exam_sub, exam in appeals:
        show_score = appeal.target_kind != "exam_answer" or is_exam_score_visible(exam, exam_sub)
        if appeal.status in ("pending", "regrading"):
            status_text = "已受理，等待教师处理" if appeal.status == "pending" else "重评进行中"
            if show_score:
                status_text += f"（{appeal.target_kind} 原分 {_score_text(appeal.score_before)}）"
            current[f"appeal:{appeal.id}:received"] = {
                "type": "appeal",
                "title": "成绩异议已提交",
                "content": status_text,
                "entity_kind": "grade_appeal",
                "entity_id": appeal.id,
                "route": appeal.route or "",
                "priority": "normal",
            }
        elif appeal.status in ("upheld", "adjusted", "rejected"):
            title = {"adjusted": "成绩异议已改分", "upheld": "成绩异议维持原分",
                     "rejected": "成绩异议未受理"}[appeal.status]
            content = "教师已完成处理"
            if show_score:
                if (appeal.status == "upheld" and appeal.score_before is not None
                        and appeal.score_after is not None and appeal.score_before != appeal.score_after):
                    title = "成绩异议维持最新成绩"
                comment = appeal.handler_comment or content
                content = f"原分 {_score_text(appeal.score_before)} → {_score_text(appeal.score_after)}；{comment}"
            current[f"appeal:{appeal.id}:resolved"] = {
                "type": "appeal",
                "title": title,
                "content": content[:500],
                "entity_kind": "grade_appeal",
                "entity_id": appeal.id,
                "route": appeal.route or "",
                "priority": "important" if appeal.status == "adjusted" else "normal",
            }

    # shadow 只用于对照，不能代替正式成绩或触发学生改分通知。
    official = CodeGrade.mode == "active"

    # AI 评分完成（作业提交）
    for grade, submission in db.execute(
        select(CodeGrade, Submission)
        .join(Submission, Submission.id == CodeGrade.submission_id)
        .where(Submission.student_id == user.id, official, CodeGrade.status == "completed")
        .order_by(CodeGrade.id.desc()).limit(STUDENT_GRADE_LIMIT)
    ).all():
        current[f"grade:{grade.id}:completed"] = {
            "type": "grading",
            "title": "AI 评分已完成",
            "content": f"你的作业提交已评分：{_score_text(grade.final_score_100)} 分",
            "entity_kind": "code_grade",
            "entity_id": grade.id,
            "route": f"/student/submissions/{submission.id}",
            "priority": "normal",
        }

    exam_score_visible = and_(ExamSubmission.status == "graded", Exam.show_score_after_grading.is_(True))

    # AI 评分完成（考试编程题）：仅在考试成绩已对学生公开时派发（F01）
    for grade, exam, score in db.execute(
        select(CodeGrade, Exam, ExamAnswer.score)
        .join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
        .join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .where(ExamSubmission.student_id == user.id, official, CodeGrade.status == "completed", exam_score_visible)
        .order_by(CodeGrade.id.desc()).limit(STUDENT_GRADE_LIMIT)
    ).all():
        content = "你的考试编程题已评分"
        if _exam_details_visible(exam) and score is not None:
            content += f"：{_score_text(score)} 分"
        current[f"grade:{grade.id}:completed"] = {
            "type": "grading",
            "title": "AI 评分已完成",
            "content": content,
            "entity_kind": "code_grade",
            "entity_id": grade.id,
            "route": f"/student/exams/{exam.id}",
            "priority": "normal",
        }

    # 教师改分（含异议改分）：按 GradeOverride 审计派生；考试类同样受成绩公开开关约束（F01）
    for override, grade, exam, exam_sub, question_id in db.execute(
        select(GradeOverride, CodeGrade, Exam, ExamSubmission, ExamAnswer.question_id)
        .join(CodeGrade, CodeGrade.id == GradeOverride.code_grade_id)
        .outerjoin(Submission, Submission.id == CodeGrade.submission_id)
        .outerjoin(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
        .outerjoin(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
        .outerjoin(Exam, Exam.id == ExamSubmission.exam_id)
        .where(official, or_(Submission.student_id == user.id,
                             and_(ExamSubmission.student_id == user.id, exam_score_visible)))
        .order_by(GradeOverride.id.desc()).limit(STUDENT_GRADE_LIMIT)
    ).all():
        current[f"grade:{grade.id}:override:{override.id}"] = {
            "type": "grading",
            "title": "教师已复核你的成绩",
            "content": _review_content(override, exam, exam_sub, question_id),
            "entity_kind": "code_grade",
            "entity_id": grade.id,
            "route": (f"/student/exams/{exam.id}" if exam is not None
                      else f"/student/submissions/{grade.submission_id}"),
            "priority": "important",
        }

    _materialize(db, user, current, commit=commit)


def _exam_details_visible(exam: Exam) -> bool:
    # 总分已公开不等于逐题讲评已开放。
    return bool(exam.review_released_at and exam.show_questions_after_review and exam.show_answers_after_review)


def _review_content(override, exam, exam_sub, question_id) -> str:
    before = (override.original_snapshot or {}).get("final_score_100")
    after = (override.replacement_snapshot or {}).get("final_score_100")
    if exam is not None:
        from app.services.exam_service import round_score
        from app.services.grading_version_service import frozen_points_for_question

        # 审计快照使用百分制。按改分时相同的冻结题分和舍入规则还原，不能套用当前题库分值。
        summary = "教师已复核你的考试编程题"
        if not _exam_details_visible(exam):
            return summary
        try:
            points = frozen_points_for_question(exam_sub, question_id)
            if not points or points <= 0 or before is None or after is None:
                return summary
            before = round_score(round(float(before) / 100 * points, 4))
            after = round_score(round(float(after) / 100 * points, 4))
        except (TypeError, ValueError, ArithmeticError):
            # 旧快照无法可靠折算时只给状态，不回退到题库或百分制。
            return summary
    return f"复核后成绩：{_score_text(before)} → {_score_text(after)}"


def _score_text(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)


def list_notifications(db: Session, user: User, unread_only: bool = False) -> NotificationListRead:
    sync_user_notifications(db, user)

    query = select(Notification).where(
        Notification.recipient_id == user.id,
        Notification.visible.is_(True),
    )
    if unread_only:
        read_ids = select(NotificationRead.notification_id).where(
            NotificationRead.user_id == user.id
        )
        query = query.where(~Notification.id.in_(read_ids))

    rows = db.scalars(
        query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(NOTIFICATION_LIMIT)
    ).all()
    read_ids = set(
        db.scalars(
            select(NotificationRead.notification_id).where(
                NotificationRead.user_id == user.id,
                NotificationRead.notification_id.in_([row.id for row in rows]),
            )
        ).all()
    )
    unread_count = (
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.recipient_id == user.id,
                Notification.visible.is_(True),
                ~Notification.id.in_(
                    select(NotificationRead.notification_id).where(
                        NotificationRead.user_id == user.id
                    )
                ),
            )
        )
        or 0
    )
    items = [
        NotificationReadSchema(
            id=row.id,
            type=row.type,
            title=row.title,
            content=row.content,
            entity_kind=row.entity_kind,
            entity_id=row.entity_id,
            route=row.route or None,
            priority=row.priority,
            created_at=row.created_at,
            is_read=row.id in read_ids,
        )
        for row in rows
    ]
    return NotificationListRead(items=items, unread_count=unread_count, total=len(items))


def mark_notification_read(db: Session, user: User, notification_id: int) -> bool:
    row = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.recipient_id == user.id,
            Notification.visible.is_(True),
        )
    )
    if row is None:
        return False
    existing = db.scalar(
        select(NotificationRead).where(
            NotificationRead.notification_id == notification_id,
            NotificationRead.user_id == user.id,
        )
    )
    if existing is None:
        db.add(NotificationRead(notification_id=notification_id, user_id=user.id))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
    return True


def mark_all_notifications_read(db: Session, user: User) -> int:
    read = select(NotificationRead.notification_id).where(NotificationRead.user_id == user.id)
    ids = db.scalars(select(Notification.id).where(
        Notification.recipient_id == user.id, Notification.visible.is_(True),
        ~Notification.id.in_(read),
    ).order_by(Notification.id)).all()
    if ids:
        # A single-item receipt may commit after this lookup. Resolve just the
        # duplicate row, not the entire batch, and keep its original read time.
        rows = [{"notification_id": ident, "user_id": user.id} for ident in ids]
        dialect = db.get_bind().dialect.name
        if dialect == "mysql":
            from sqlalchemy.dialects.mysql import insert
            statement = insert(NotificationRead.__table__).on_duplicate_key_update(read_at=NotificationRead.read_at)
            db.execute(statement, rows)
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert
            statement = insert(NotificationRead.__table__).on_conflict_do_nothing(
                index_elements=["notification_id", "user_id"],
            )
            db.execute(statement, rows)
        else:
            db.add_all(NotificationRead(**row) for row in rows)
    db.commit()
    return len(ids)
