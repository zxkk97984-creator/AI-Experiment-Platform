"""站内通知服务——从教师工作台待办、公告、成绩异议与 AI 评分结果派生并持久化已读状态。

通知按角色派生：教师看到工作台待办/公告/待处理异议，学生看到自己的成绩异议进度、
AI 评分完成与教师改分结果。所有条目用 ``dedupe_key`` 幂等物化，重复派生不会重复发。
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, SessionTransactionOrigin

from app.models import (
    Announcement,
    Assignment,
    CodeGrade,
    Course,
    Exam,
    ExamAnswer,
    ExamSubmission,
    GradeAppeal,
    GradeOverride,
    JudgeQuestion,
    Notification,
    NotificationRead,
    Submission,
    User,
)
from app.schemas.notifications import NotificationListRead, NotificationRead as NotificationReadSchema
from app.services.announcement_service import effective_visible_conditions
from app.services.audience_service import assignment_visible_condition
from app.services.grading_source_service import offering_contexts

NOTIFICATION_LIMIT = 50
STUDENT_GRADE_LIMIT = 20


def _urgency_priority(urgency: str) -> str:
    return {"urgent": "urgent", "soon": "important"}.get(urgency, "normal")


def sync_user_notifications(db: Session, user: User, now: datetime | None = None, *,
                            commit: bool = True) -> None:
    """按角色派生物化通知：学生只看自己的成绩与异议，教师只看所教范围。"""
    if user.role == "student":
        sync_student_notifications(db, user, now=now, commit=commit)
    else:
        sync_teacher_notifications(db, user, now=now, commit=commit)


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
    existing = db.scalars(
        select(Notification).where(Notification.recipient_id == recipient_id)
    ).all()
    by_key = {row.dedupe_key: row for row in existing}

    to_insert: list[tuple[str, dict]] = []
    to_update: list[tuple[Notification, dict, bool]] = []
    to_hide: list[Notification] = []

    for key, payload in current.items():
        row = by_key.get(key)
        if row is None:
            to_insert.append((key, payload))
            continue
        diffs = {field: value for field, value in payload.items() if getattr(row, field) != value}
        needs_unhide = not row.visible
        if diffs or needs_unhide:
            to_update.append((row, diffs, needs_unhide))
    for key, row in by_key.items():
        if key not in current and row.visible:
            to_hide.append(row)

    # 无任何新增/变更/隐藏：保持只读，不开启写事务也不提交，避免 GET 轮询写放大。
    if not to_insert and not to_update and not to_hide:
        return

    try:
        # Preserve the caller's transaction on uniqueness races (e.g. appeals).
        with nullcontext() if standalone else db.begin_nested():
            for key, payload in to_insert:
                db.add(Notification(recipient_id=recipient_id, dedupe_key=key, **payload))
            for row, diffs, needs_unhide in to_update:
                for field, value in diffs.items():
                    setattr(row, field, value)
                if needs_unhide:
                    row.visible = True
            for row in to_hide:
                row.visible = False
            db.flush()
        if commit:
            db.commit()
    except IntegrityError:
        # 多实例同时派生时唯一键冲突视为已同步
        if commit:
            db.rollback()


def sync_teacher_notifications(db: Session, user: User, now: datetime | None = None, *,
                               commit: bool = True) -> None:
    """物化当前可见通知；仅查询工作项与公告，不重建完整工作台，无变更时不提交写事务。"""
    from app.services.dashboard_service import build_teacher_notification_sources

    work_items, announcements = build_teacher_notification_sources(db, user, now=now)
    current: dict[str, dict] = {}

    for item in work_items:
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

    for notice in announcements:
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

    _materialize(db, user, current, commit=commit)


def _student_published_assignments(student_id: int):
    # Match the course, offering and audience rules of the student assignment list.
    return (
        select(Assignment).join(Course, Course.id == Assignment.course_id)
        .where(Course.status == "published", assignment_visible_condition(student_id))
    )


def _assignment_deadline_text(due_at: datetime | None) -> str:
    if due_at is None:
        return "不设截止时间"
    # Database drivers may return naive UTC even for DateTime(timezone=True).
    aware = due_at if due_at.tzinfo is not None else due_at.replace(tzinfo=timezone.utc)
    local = aware.astimezone(timezone(timedelta(hours=8)))
    return f"截止时间：{local:%Y-%m-%d %H:%M}（北京时间）"


def sync_student_notifications(db: Session, user: User, now: datetime | None = None,
                               *, commit: bool = True) -> None:
    """学生通知：已发布作业、成绩异议进度/结果、AI 评分完成、教师改分。"""
    from app.services.exam_service import is_exam_score_visible

    current: dict[str, dict] = {}

    # Derive from the committed published assignment, never from editor input. Retractions
    # and audience changes are reconciled by the same materialization as other notices.
    tasks = db.scalars(
        _student_published_assignments(user.id)
        .where(Assignment.published_at.is_not(None))
        .order_by(Assignment.published_at.desc(), Assignment.id.desc()).limit(NOTIFICATION_LIMIT)
    ).all()
    for task in tasks:
        current[f"assignment:{task.id}:published"] = {
            "type": "work", "title": "新作业已发布",
            "content": f"{task.title} · {_assignment_deadline_text(task.due_at)}",
            "entity_kind": "assignment_published", "entity_id": task.id,
            "route": f"/student/assignments/{task.id}", "priority": "normal",
        }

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
            before = round_score(round(float(before) / 100 * points, 4), points=points)
            after = round_score(round(float(after) / 100 * points, 4), points=points)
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


NOTIFICATION_PAGE_SIZE_MAX = 100


def _announcement_notification_valid_ids(db: Session, user: User, announcement_ids, now: datetime) -> set[int]:
    ids = {int(value) for value in announcement_ids if value is not None}
    if not ids:
        return set()
    return set(db.scalars(
        select(Announcement.id).where(
            Announcement.id.in_(ids),
            # 已持久化通知读取时必须重新核对原公告的生效窗口与受众。
            effective_visible_conditions(user, now),
        )
    ).all())


def revalidate_persisted_announcement_notifications(
    db: Session, user: User, now: datetime | None = None,
) -> int:
    """隐藏来源公告尚未生效/已过期/已失权的持久化通知，返回隐藏条数。"""
    now = now or datetime.now(timezone.utc)
    rows = db.scalars(
        select(Notification).where(
            Notification.recipient_id == user.id,
            Notification.visible.is_(True),
            Notification.type == "announcement",
        )
    ).all()
    if not rows:
        return 0
    valid = _announcement_notification_valid_ids(
        db, user, [row.entity_id for row in rows], now,
    )
    hidden = 0
    for row in rows:
        if row.entity_id is None or row.entity_id not in valid:
            row.visible = False
            hidden += 1
    if hidden:
        db.commit()
    return hidden


def _work_contexts(db: Session, rows) -> dict[int, dict]:
    """为持久化通知派生课程/教学班上下文；查不到的来源返回空上下文，不编造。"""
    contexts: dict[int, dict] = {row.id: {} for row in rows}
    by_kind: dict[str, list] = {}
    for row in rows:
        by_kind.setdefault(row.entity_kind or "", []).append(row)

    def fill(selected_rows, context_by_entity):
        for row in selected_rows:
            context = context_by_entity.get(row.entity_id)
            if context:
                contexts[row.id].update(context)

    def course_context(course, offering=None):
        data = {
            "course_id": course.id if course is not None else None,
            "course_title": course.title if course is not None else None,
        }
        if offering is not None:
            data.update(offering)
        return data

    offering_ids: set[int] = set()

    ann_rows = by_kind.get("announcement", [])
    if ann_rows:
        ann_ids = {row.entity_id for row in ann_rows if row.entity_id is not None}
        from app.models.teaching import CourseOffering
        selected = db.execute(
            select(Announcement, Course, CourseOffering)
            .outerjoin(Course, Course.id == Announcement.course_id)
            .outerjoin(CourseOffering, CourseOffering.id == Announcement.offering_id)
            .where(Announcement.id.in_(ann_ids))
        ).all() if ann_ids else []
        announcement_ctx = {}
        for notice, course, offering in selected:
            ctx = course_context(course)
            ctx.update({
                "offering_id": notice.offering_id,
                "offering_code": offering.code if offering is not None else None,
                "offering_name": (offering.name if offering is not None else None),
            })
            if notice.offering_id:
                offering_ids.add(notice.offering_id)
            announcement_ctx[notice.id] = ctx
        fill(ann_rows, announcement_ctx)

    assignment_rows = [
        row for kind in ("assignment_grading", "deadline", "assignment_published")
        for row in by_kind.get(kind, [])
    ]
    if assignment_rows:
        ids = {row.entity_id for row in assignment_rows if row.entity_id is not None}
        selected = db.execute(
            select(Assignment, Course).join(Course, Course.id == Assignment.course_id)
            .where(Assignment.id.in_(ids))
        ).all() if ids else []
        assignment_ctx = {}
        for assignment, course in selected:
            ctx = course_context(course)
            ctx.update({"offering_id": assignment.offering_id})
            if assignment.offering_id:
                offering_ids.add(assignment.offering_id)
            assignment_ctx[assignment.id] = ctx
        fill(assignment_rows, assignment_ctx)

    exam_rows = by_kind.get("exam_release", [])
    if exam_rows:
        ids = {row.entity_id for row in exam_rows if row.entity_id is not None}
        selected = db.execute(
            select(Exam, Course).join(Course, Course.id == Exam.course_id)
            .where(Exam.id.in_(ids))
        ).all() if ids else []
        exam_ctx = {}
        for exam, course in selected:
            ctx = course_context(course)
            ctx.update({"offering_id": exam.offering_id})
            if exam.offering_id:
                offering_ids.add(exam.offering_id)
            exam_ctx[exam.id] = ctx
        fill(exam_rows, exam_ctx)

    grade_rows = by_kind.get("code_grade", [])
    ai_rows = by_kind.get("ai_review", [])
    if grade_rows or ai_rows:
        grade_ids = {row.entity_id for row in grade_rows + ai_rows if row.entity_id is not None}
        selected = db.execute(
            select(CodeGrade, Submission, Assignment, Course)
            .outerjoin(Submission, Submission.id == CodeGrade.submission_id)
            .outerjoin(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
            .outerjoin(Assignment, Assignment.id == JudgeQuestion.assignment_id)
            .outerjoin(Course, Course.id == Assignment.course_id)
            .where(CodeGrade.id.in_(grade_ids))
        ).all() if grade_ids else []
        grade_ctx = {}
        for grade, submission, assignment, course in selected:
            if course is not None:
                ctx = course_context(course)
                ctx["offering_id"] = assignment.offering_id if assignment is not None else None
                if ctx["offering_id"]:
                    offering_ids.add(ctx["offering_id"])
                grade_ctx[grade.id] = ctx
        fill(grade_rows + ai_rows, grade_ctx)
        # 考试 AI 复核与考试改分通知：entity_id 是 CodeGrade，转考试课程上下文。
        unresolved = [row for row in grade_rows + ai_rows if not contexts.get(row.id)]
        if unresolved:
            exam_selected = db.execute(
                select(CodeGrade, Exam, Course)
                .join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
                .join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
                .join(Exam, Exam.id == ExamSubmission.exam_id)
                .join(Course, Course.id == Exam.course_id)
                .where(CodeGrade.id.in_({row.entity_id for row in unresolved if row.entity_id is not None}))
            ).all()
            exam_grade_ctx = {}
            for grade, exam, course in exam_selected:
                ctx = course_context(course)
                ctx["offering_id"] = exam.offering_id
                if exam.offering_id:
                    offering_ids.add(exam.offering_id)
                exam_grade_ctx[grade.id] = ctx
            fill(unresolved, exam_grade_ctx)

    exp_rows = by_kind.get("experiment_review", [])
    if exp_rows:
        route_course: dict[int, int] = {}
        for row in exp_rows:
            query = parse_qs(urlsplit(row.route or "").query)
            values = query.get("course_id") or []
            if values and values[0].isdigit():
                route_course[row.id] = int(values[0])
        course_ctx = {}
        if route_course:
            for course in db.scalars(select(Course).where(Course.id.in_(set(route_course.values())))).all():
                course_ctx[course.id] = course_context(course)
        for row in exp_rows:
            course_id = route_course.get(row.id)
            if course_id is not None and course_id in course_ctx:
                contexts[row.id].update(course_ctx[course_id])

    if offering_ids:
        offerings = offering_contexts(db, offering_ids)
        for row in rows:
            offering_id = contexts[row.id].get("offering_id")
            offering = offerings.get(offering_id) if offering_id else None
            if offering:
                contexts[row.id]["offering_code"] = offering.get("offering_code")
                contexts[row.id]["offering_name"] = offering.get("offering_name")
                contexts[row.id]["class_name"] = offering.get("class_name")
                if contexts[row.id].get("course_id") is None:
                    contexts[row.id]["course_id"] = offering.get("course_id")
                    contexts[row.id]["course_title"] = offering.get("course_title")
            elif offering_id:
                contexts[row.id].setdefault("class_name", None)
    return contexts


def list_notifications(
    db: Session, user: User, unread_only: bool = False,
    page: int = 1, page_size: int = 20,
    notification_type: str | None = None, *, settings=None,
) -> NotificationListRead:
    from app.services.maintenance_service import maintenance_active

    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    # GET-triggered notification materialization is a write side effect; while
    # maintenance is active the list stays readable but performs no writes.
    if not maintenance_active(settings, db=db):
        sync_user_notifications(db, user)
        # 列表复核：即便物化/同步过程未覆盖，也按原公告的生效窗口与受众再过滤一次。
        revalidate_persisted_announcement_notifications(db, user)

    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), NOTIFICATION_PAGE_SIZE_MAX)
    read_ids_subquery = select(NotificationRead.notification_id).where(
        NotificationRead.user_id == user.id
    )
    base_filters = [
        Notification.recipient_id == user.id,
        Notification.visible.is_(True),
    ]
    if unread_only:
        base_filters.append(~Notification.id.in_(read_ids_subquery))
    if notification_type == "announcement":
        base_filters.append(Notification.type == "announcement")
    elif notification_type == "teaching":
        base_filters.append(Notification.type != "announcement")

    total = db.scalar(select(func.count(Notification.id)).where(*base_filters)) or 0
    rows = db.scalars(
        select(Notification).where(*base_filters)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    receipts = {
        notification_id: read_at
        for notification_id, read_at in db.execute(
            select(NotificationRead.notification_id, NotificationRead.read_at).where(
                NotificationRead.user_id == user.id,
                NotificationRead.notification_id.in_([row.id for row in rows]),
            )
        ).all()
    } if rows else {}
    unread_count = (
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.recipient_id == user.id,
                Notification.visible.is_(True),
                ~Notification.id.in_(read_ids_subquery),
            )
        )
        or 0
    )
    contexts = _work_contexts(db, rows)
    items = []
    for row in rows:
        context = contexts.get(row.id) or {}
        read_at = receipts.get(row.id)
        items.append(NotificationReadSchema(
            id=row.id,
            type=row.type,
            title=row.title,
            content=row.content,
            entity_kind=row.entity_kind,
            entity_id=row.entity_id,
            route=row.route or None,
            priority=row.priority,
            created_at=row.created_at,
            is_read=read_at is not None,
            read_at=read_at,
            course_id=context.get("course_id"),
            course_title=context.get("course_title"),
            offering_id=context.get("offering_id"),
            offering_name=context.get("offering_name"),
            offering_code=context.get("offering_code"),
            class_name=context.get("class_name"),
        ))
    return NotificationListRead(
        items=items, unread_count=unread_count, total=total,
        page=page, page_size=page_size, has_more=page * page_size < total,
    )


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
    if row.entity_kind == "assignment_published":
        source = db.scalar(_student_published_assignments(user.id).where(
            Assignment.id == row.entity_id, Assignment.published_at.is_not(None),
        ))
        if source is None:
            row.visible = False
            db.commit()
            return False
    if row.type == "announcement":
        now = datetime.now(timezone.utc)
        valid = _announcement_notification_valid_ids(db, user, [row.entity_id], now)
        if row.entity_id is None or row.entity_id not in valid:
            # 已持久化通知的来源公告尚未生效/已过期/不可见：不可标为已读。
            row.visible = False
            db.commit()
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
    # 全部已读同样复核原公告生效窗口；不合规的公告通知先隐藏再排除。
    now = datetime.now(timezone.utc)
    revalidate_persisted_announcement_notifications(db, user, now)
    read = select(NotificationRead.notification_id).where(NotificationRead.user_id == user.id)
    query = select(Notification.id).where(
        Notification.recipient_id == user.id, Notification.visible.is_(True),
        ~Notification.id.in_(read),
    )
    if user.role == "student":
        visible = _student_published_assignments(user.id).where(
            Assignment.published_at.is_not(None),
        ).with_only_columns(Assignment.id)
        query = query.where(or_(
            Notification.entity_kind.is_(None), Notification.entity_kind != "assignment_published",
            Notification.entity_id.in_(visible),
        ))
    ids = db.scalars(query.order_by(Notification.id)).all()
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
