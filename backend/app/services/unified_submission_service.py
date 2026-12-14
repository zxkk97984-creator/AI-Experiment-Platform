"""统一提交中心服务——实验 / 作业 / 考试提交 UNION ALL 合并查询。"""

from __future__ import annotations


from sqlalchemy import and_, case, func, literal, literal_column, or_, select, union_all
from sqlalchemy.orm import Session

from app.services.submission_status import exam_submitted_condition, manual_final_condition

from app.models import (
    Assignment, Chapter, CodeGrade, Course, Exam, ExamSubmission,
    ExperimentModule, ExperimentRecord, ExperimentSubmission, JudgeQuestion,
    Lesson, Submission, User, LabSubmission, LabRun,
)
from app.schemas.unified_submissions import (
    UnifiedSubmissionEntryOption, UnifiedSubmissionFilterOption, UnifiedSubmissionFilterOptions,
    UnifiedSubmissionRead, UnifiedSubmissionSummary,
)

PAGE_SIZE_MAX = 50


def _teacher_course_ids(db: Session, user: User) -> list[int]:
    if user.role == "admin":
        return []
    return list(db.scalars(select(Course.id).where(teacher_course_condition(user.id))).all())


def _course_scope(db: Session, user: User) -> list[int] | None:
    ids = _teacher_course_ids(db, user)
    if user.role == "admin":
        return None
    return ids


def _teacher_scope(db: Session, user: User) -> list:
    """教师课程范围过滤条件：无课程时 in_([]) 恒假 → 零结果（fail-closed）；管理员不过滤。"""
    course_ids = _course_scope(db, user)
    return [Course.id.in_(course_ids)] if course_ids is not None else []


def _experiment_stmt(db: Session, user: User):
    # 教师可见：自己课程的课时实验（lesson→chapter→course 链路）+
    # 自己创建的实验模块（module 链路，无课程归属，course 链全 NULL）。
    # 曾仅按 Course 过滤，模块实验提交被整体排除；管理员不过滤。
    scope = None
    if user.role == "teacher":
        scope = or_(
            Course.id.in_(_teacher_course_ids(db, user)),
            ExperimentModule.owner_id == user.id,
        )
    stmt = (
        select(
            literal("experiment").label("kind"),
            ExperimentSubmission.id.label("id"),
            User.real_name.label("student_name"),
            User.student_no.label("student_no"),
            func.coalesce(Lesson.title, ExperimentModule.name).label("entry_title"),
            Course.id.label("course_id"),
            Course.title.label("course_title"),
            case(
                (LabSubmission.review_requested.is_(True), "review_required"),
                (LabRun.status == "needs_review", "review_required"),
                (LabRun.status == "failed", "failed"),
                (LabRun.status.in_(("queued", "running", "recovering")), "pending_grading"),
                (ExperimentSubmission.score.is_(None), "pending_grading"),
                else_="graded",
            ).label("status"),
            case(
                (LabSubmission.review_requested.is_(True), "warning"),
                (LabRun.status.in_(("needs_review", "failed", "queued", "running", "recovering")), "warning"),
                (ExperimentSubmission.score.is_(None), "warning"),
                else_="success",
            ).label("status_tone"),
            literal_column("NULL").label("tests_passed"),
            literal_column("NULL").label("tests_total"),
            case((LabSubmission.published_grade_id.is_not(None), ExperimentSubmission.score), else_=None).label("ai_score"),
            ExperimentSubmission.score.label("score"),
            ExperimentSubmission.submitted_at.label("submitted_at"),
            func.coalesce(Lesson.id, ExperimentModule.id).label("entry_id"),
            case((Lesson.id.is_not(None), "lesson"), (ExperimentModule.id.is_not(None), "module")).label("entry_type"),
            literal_column("NULL").label("context_id"),
        )
        .select_from(ExperimentSubmission)
        .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
        .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
        .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
        .outerjoin(Chapter, Chapter.id == Lesson.chapter_id)
        .outerjoin(Course, Course.id == func.coalesce(Chapter.course_id, select(CourseOffering.course_id).where(CourseOffering.id == ExperimentRecord.offering_id).correlate(ExperimentRecord).scalar_subquery()))
        .join(User, User.id == ExperimentRecord.student_id)
    )
    if scope is not None:
        stmt = stmt.where(scope)
    return stmt


def _assignment_status_expr():
    return case(
        (
            or_(
                Submission.status == "system_error",
                Submission.grading_status == "system_error",
            ),
            "failed",
        ),
        (
            Submission.grading_status.in_(("pending", "queued", "running")),
            "pending_grading",
        ),
        (manual_final_condition(), "graded"),
        (
            and_(CodeGrade.needs_teacher_review.is_(True)),
            "review_required",
        ),
        (Submission.score.is_not(None), "graded"),
        else_="pending_grading",
    )


def _assignment_tone_expr():
    return case(
        (
            or_(
                Submission.status == "system_error",
                Submission.grading_status == "system_error",
            ),
            "danger",
        ),
        (
            Submission.grading_status.in_(("pending", "queued", "running")),
            "warning",
        ),
        (manual_final_condition(), "success"),
        (CodeGrade.needs_teacher_review.is_(True), "info"),
        (Submission.score.is_not(None), "success"),
        else_="warning",
    )


def _assignment_stmt(db: Session, user: User):
    scope = _teacher_scope(db, user)
    return (
        select(
            literal("assignment").label("kind"),
            Submission.id.label("id"),
            User.real_name.label("student_name"),
            User.student_no.label("student_no"),
            func.concat(Assignment.title, " · ", JudgeQuestion.title).label("entry_title"),
            Course.id.label("course_id"),
            Course.title.label("course_title"),
            _assignment_status_expr().label("status"),
            _assignment_tone_expr().label("status_tone"),
            Submission.tests_passed.label("tests_passed"),
            Submission.tests_total.label("tests_total"),
            CodeGrade.final_score_100.label("ai_score"),
            Submission.score.label("score"),
            Submission.created_at.label("submitted_at"),
            Assignment.id.label("entry_id"),
            literal_column("NULL").label("entry_type"),
            literal_column("NULL").label("context_id"),
        )
        .select_from(Submission)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .join(User, User.id == Submission.student_id)
        .outerjoin(CodeGrade, CodeGrade.submission_id == Submission.id)
        .where(*scope)
    )


def _exam_status_expr():
    return case(
        (ExamSubmission.status == "review_required", "review_required"),
        (ExamSubmission.status == "graded", "graded"),
        else_="pending_grading",
    )


def _exam_tone_expr():
    return case(
        (ExamSubmission.status == "review_required", "info"),
        (ExamSubmission.status == "graded", "success"),
        else_="warning",
    )


def _exam_stmt(db: Session, user: User):
    scope = _teacher_scope(db, user)
    return (
        select(
            literal("exam").label("kind"),
            ExamSubmission.id.label("id"),
            User.real_name.label("student_name"),
            User.student_no.label("student_no"),
            Exam.title.label("entry_title"),
            Course.id.label("course_id"),
            Course.title.label("course_title"),
            _exam_status_expr().label("status"),
            _exam_tone_expr().label("status_tone"),
            literal_column("NULL").label("tests_passed"),
            literal_column("NULL").label("tests_total"),
            literal_column("NULL").label("ai_score"),
            ExamSubmission.score.label("score"),
            func.coalesce(ExamSubmission.submitted_at, ExamSubmission.last_saved_at).label("submitted_at"),
            Exam.id.label("entry_id"),
            literal_column("NULL").label("entry_type"),
            Exam.id.label("context_id"),
        )
        .select_from(ExamSubmission)
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .join(Course, Course.id == Exam.course_id)
        .join(User, User.id == ExamSubmission.student_id)
        .where(*scope, exam_submitted_condition())
    )


def _build_union(db: Session, user: User):
    return union_all(_experiment_stmt(db, user), _assignment_stmt(db, user), _exam_stmt(db, user))


def _summary_from_union(
    db: Session, sub, filters: list | None = None
) -> UnifiedSubmissionSummary:
    status_stmt = select(sub.c.status, func.count()).group_by(sub.c.status)
    if filters:
        status_stmt = status_stmt.where(*filters)
    status_rows = dict(db.execute(status_stmt).all())
    return UnifiedSubmissionSummary(
        # 分组计数之和等于同 filters 下的 COUNT(*)，无需再发一次全表 COUNT。
        total=sum(status_rows.values()),
        pending=status_rows.get("pending_grading", 0),
        graded=status_rows.get("graded", 0),
        review=status_rows.get("review_required", 0),
        failed=status_rows.get("failed", 0),
    )


def _course_options(db: Session, user: User) -> list[UnifiedSubmissionFilterOption]:
    course_ids = _course_scope(db, user)
    stmt = select(Course.id, Course.title).order_by(Course.title)
    if course_ids is not None:
        stmt = stmt.where(Course.id.in_(course_ids))
    return [
        UnifiedSubmissionFilterOption(id=course_id, name=title, kind="course")
        for course_id, title in db.execute(stmt).all()
    ]


def _entry_options(db: Session, user: User) -> list[UnifiedSubmissionEntryOption]:
    course_ids = _course_scope(db, user)

    lesson_stmt = (
        select(
            Lesson.id.label("id"),
            Lesson.title.label("name"),
            literal("experiment").label("kind"),
            literal("lesson").label("entry_type"),
        )
        .join(Chapter, Chapter.id == Lesson.chapter_id)
        .join(Course, Course.id == Chapter.course_id)
    )
    module_stmt = select(
        ExperimentModule.id.label("id"),
        ExperimentModule.name.label("name"),
        literal("experiment").label("kind"),
        literal("module").label("entry_type"),
    )
    assignment_stmt = (
        select(
            Assignment.id.label("id"),
            Assignment.title.label("name"),
            literal("assignment").label("kind"),
            literal_column("NULL").label("entry_type"),
        )
        .join(Course, Course.id == Assignment.course_id)
    )
    exam_stmt = (
        select(
            Exam.id.label("id"),
            Exam.title.label("name"),
            literal("exam").label("kind"),
            literal_column("NULL").label("entry_type"),
        )
        .join(Course, Course.id == Exam.course_id)
    )
    if course_ids is not None:
        lesson_stmt = lesson_stmt.where(Course.id.in_(course_ids))
        assignment_stmt = assignment_stmt.where(Course.id.in_(course_ids))
        exam_stmt = exam_stmt.where(Course.id.in_(course_ids))
        if user.role == "teacher":
            module_stmt = module_stmt.where(ExperimentModule.owner_id == user.id)

    entries = union_all(
        lesson_stmt, module_stmt, assignment_stmt, exam_stmt
    ).subquery()
    rows = db.execute(
        select(entries.c.id, entries.c.name, entries.c.kind, entries.c.entry_type)
        .order_by(entries.c.name, entries.c.kind, entries.c.entry_type, entries.c.id)
    ).all()
    return [
        UnifiedSubmissionEntryOption(id=row_id, name=name, kind=kind, entry_type=entry_type)
        for row_id, name, kind, entry_type in rows
    ]


def list_unified_submissions(
    db: Session,
    user: User,
    *,
    q: str | None = None,
    course_id: int | None = None,
    kind: str | None = None,
    status: str | None = None,
    entry_id: int | None = None,
    entry_type: str | None = None,
    sort: str = "submitted_desc",
    page: int = 1,
    page_size: int = 20,
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), PAGE_SIZE_MAX)
    union = _build_union(db, user)
    sub = union.subquery()

    filters = []
    normalized_q = (q or "").strip()
    if normalized_q:
        like = f"%{normalized_q}%"
        filters.append(
            or_(
                sub.c.student_name.ilike(like),
                sub.c.student_no.ilike(like),
                sub.c.entry_title.ilike(like),
                sub.c.course_title.ilike(like),
            )
        )
    if course_id is not None:
        filters.append(sub.c.course_id == course_id)
    if kind and kind != "all":
        filters.append(sub.c.kind == kind)
    if entry_id is not None:
        filters.append(sub.c.entry_id == entry_id)
    if entry_type is not None:
        filters.append(sub.c.entry_type == entry_type)
    status_filter = sub.c.status == status if status and status != "all" else None

    # Status tabs are a view over the same query: summary windows are computed
    # before the tab filter, while the pagination total is counted after it.
    # Both ride along with the page query so a normal load scans the union once.
    summary_columns = [
        func.count().over().label("all_total"),
        func.sum(case((sub.c.status == "pending_grading", 1), else_=0)).over().label("pending_count"),
        func.sum(case((sub.c.status == "graded", 1), else_=0)).over().label("graded_count"),
        func.sum(case((sub.c.status == "review_required", 1), else_=0)).over().label("review_count"),
        func.sum(case((sub.c.status == "failed", 1), else_=0)).over().label("failed_count"),
    ]
    scoped = select(*sub.c, *summary_columns)
    if filters:
        scoped = scoped.where(*filters)
    scoped = scoped.subquery()

    order_col = scoped.c.submitted_at.desc() if sort == "submitted_desc" else scoped.c.submitted_at.asc()
    statement = select(*scoped.c, func.count().over().label("filtered_total"))
    if status_filter is not None:
        statement = statement.where(scoped.c.status == status)
    rows = db.execute(
        statement.order_by(order_col, scoped.c.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    if rows:
        first = rows[0]
        summary = UnifiedSubmissionSummary(
            total=int(first.all_total or 0),
            pending=int(first.pending_count or 0),
            graded=int(first.graded_count or 0),
            review=int(first.review_count or 0),
            failed=int(first.failed_count or 0),
        )
        total = int(first.filtered_total or 0)
    else:
        # Empty page (tab with no rows or an out-of-range page): windows have no
        # row to ride on, so fall back to the aggregate queries.
        summary = _summary_from_union(db, sub, filters)
        row_filters = list(filters) + ([status_filter] if status_filter is not None else [])
        total = db.scalar(select(func.count()).select_from(sub).where(*row_filters)) or 0

    prefix = "/admin" if user.role == "admin" else "/teacher"
    items = []
    for row in rows:
        kind_value = row.kind
        if kind_value == "experiment":
            route = f"{prefix}/submissions/{row.id}"
        elif kind_value == "assignment":
            route = f"{prefix}/judge-submissions/{row.id}"
        else:
            route = f"{prefix}/exams/{row.context_id}/grades/{row.id}"
        items.append(
            UnifiedSubmissionRead(
                kind=kind_value,
                id=row.id,
                student_name=row.student_name,
                student_no=row.student_no,
                entry_title=row.entry_title,
                course_id=row.course_id,
                course_title=row.course_title,
                status=row.status,
                status_tone=row.status_tone,
                tests_passed=row.tests_passed,
                tests_total=row.tests_total,
                ai_score=row.ai_score,
                score=row.score,
                submitted_at=row.submitted_at,
                route=route,
            )
        )

    return items, total, page, page_size, summary


def filter_options(db: Session, user: User) -> UnifiedSubmissionFilterOptions:
    return UnifiedSubmissionFilterOptions(
        courses=_course_options(db, user),
        entries=_entry_options(db, user),
    )

from app.services.offering_service import teacher_course_condition

from app.models.teaching import CourseOffering
