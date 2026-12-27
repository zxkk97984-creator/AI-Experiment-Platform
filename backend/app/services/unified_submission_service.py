"""统一提交中心服务——实验 / 作业 / 考试提交 UNION ALL 合并查询。

读模型约定：
* 只有正式 ``mode='active'`` 的 AI 记录参与作业待复核状态与 ``ai_score``；
  shadow / legacy 记录既不改状态也不改分数列。
* 每行都带最终评分来源、课程/教学班背景、绑定环境与规则版本（缺失不编造）。
* 支持 ``offering_id`` 过滤与 ``status=pending``（待评分 ∪ 待复核）组合视图；
  ``summary`` 始终是过滤后、状态标签之前的同一范围汇总，``total`` 是状态过滤后的真实条数。
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean, String, and_, case, cast, exists, func, literal, literal_column, null, or_, select, union_all,
)
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, load_only
from sqlalchemy.sql.expression import ColumnElement

from app.models import (
    AcademicTerm, Assignment, AuditEvent, Chapter, CodeGrade, Course, CourseOffering, Exam, ExamSubmission,
    ExperimentModule, ExperimentRecord, ExperimentSubmission, GradeOverride, JudgeQuestion, LabGradeRevision,
    LabSubmission, LabRun, Lesson, Submission, TeachingClass, User,
)
from app.schemas.unified_submissions import (
    UnifiedSubmissionEntryOption, UnifiedSubmissionFilterOption, UnifiedSubmissionFilterOptions,
    UnifiedSubmissionOfferingOption, UnifiedSubmissionRead, UnifiedSubmissionSummary,
)
from app.services.grading_source_service import (
    assignment_review_contexts, empty_environment_binding, environment_bindings,
    grading_rule_infos, grading_source_label,
    offering_contexts,
)
from app.services.offering_service import teacher_course_condition
from app.services.submission_status import (
    exam_submitted_condition, manual_final_condition, manual_review_pending_condition,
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
    # 管理员不过滤。
    scope = None
    if user.role == "teacher":
        scope = or_(
            Course.id.in_(_teacher_course_ids(db, user)),
            ExperimentModule.owner_id == user.id,
        )
    status_expr = case(
        (LabSubmission.review_requested.is_(True), "review_required"),
        (LabRun.status == "needs_review", "review_required"),
        (LabRun.status == "failed", "failed"),
        (LabRun.status.in_(("queued", "running", "recovering")), "pending_grading"),
        (ExperimentSubmission.score.is_(None), "pending_grading"),
        else_="graded",
    )
    tone_expr = case(
        (LabSubmission.review_requested.is_(True), "warning"),
        (LabRun.status.in_(("needs_review", "failed", "queued", "running", "recovering")), "warning"),
        (ExperimentSubmission.score.is_(None), "warning"),
        else_="success",
    )
    grading_source_expr = case(
        (or_(LabSubmission.review_requested.is_(True), LabRun.status == "needs_review"), literal("pending")),
        (LabRun.status == "failed", literal("pending")),
        (LabRun.status.in_(("queued", "running", "recovering")), literal("pending")),
        (ExperimentSubmission.score.is_(None), literal("pending")),
        (LabGradeRevision.source == "manual", literal("manual")),
        (ExperimentSubmission.reviewed_by_id.is_not(None), literal("manual")),
        (LabGradeRevision.source == "automatic", literal("auto")),
        else_=null(),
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
            status_expr.label("status"),
            tone_expr.label("status_tone"),
            literal_column("NULL").label("tests_passed"),
            literal_column("NULL").label("tests_total"),
            case((LabSubmission.published_grade_id.is_not(None), ExperimentSubmission.score), else_=None).label("ai_score"),
            ExperimentSubmission.score.label("score"),
            ExperimentSubmission.submitted_at.label("submitted_at"),
            func.coalesce(Lesson.id, ExperimentModule.id).label("entry_id"),
            case((Lesson.id.is_not(None), "lesson"), (ExperimentModule.id.is_not(None), "module")).label("entry_type"),
            literal_column("NULL").label("context_id"),
            ExperimentRecord.offering_id.label("offering_id"),
            grading_source_expr.label("grading_source"),
            ExperimentSubmission.attempt_number.label("attempt_number"),
            ExperimentRecord.environment_version_id.label("environment_version_id"),
            literal_column("NULL").label("grading_version_id"),
            literal_column("NULL").label("review_kind"),
        )
        .select_from(ExperimentSubmission)
        .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .outerjoin(LabGradeRevision, LabGradeRevision.id == LabSubmission.published_grade_id)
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
        # CodeGrade 在统一列表里只连接 mode='active'，shadow/legacy 永不标记待复核。
        (
            and_(CodeGrade.needs_teacher_review.is_(True)),
            "review_required",
        ),
        (manual_review_pending_condition(), "review_required"),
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
        (manual_review_pending_condition(), "info"),
        (Submission.score.is_not(None), "success"),
        else_="warning",
    )


class _TextEqualsInt(ColumnElement):
    """Compare a string column against an integer column without MySQL collation conflicts."""

    type = Boolean()
    inherit_cache = True

    def __init__(self, text_col, int_col):
        self.text_col = text_col
        self.int_col = int_col


@compiles(_TextEqualsInt)
def _compile_text_equals_int_default(element, compiler, **kw):
    left = compiler.process(element.text_col, **kw)
    right = compiler.process(cast(element.int_col, String), **kw)
    return f"{left} = {right}"


@compiles(_TextEqualsInt, "mysql")
def _compile_text_equals_int_mysql(element, compiler, **kw):
    left = compiler.process(element.text_col, **kw)
    right = compiler.process(element.int_col, **kw)
    return f"CAST({left} AS BINARY) = CAST(CAST({right} AS CHAR) AS BINARY)"


def _effective_teacher_review_exists():
    """A teacher override/confirmation is current only while its revision matches."""
    override_current = exists(
        select(GradeOverride.id).where(
            GradeOverride.code_grade_id == CodeGrade.id,
            GradeOverride.replacement_snapshot["result_revision"].as_integer()
            == CodeGrade.result_revision,
        ).correlate(CodeGrade)
    )
    confirmation_current = exists(
        select(AuditEvent.id).where(
            AuditEvent.action == "ai_grade.review_confirmed",
            AuditEvent.target_type == "code_grade",
            _TextEqualsInt(AuditEvent.target_id, CodeGrade.id),
            AuditEvent.changes["result_revision_after"].as_integer()
            == CodeGrade.result_revision,
        ).correlate(CodeGrade)
    )
    return and_(CodeGrade.status == "completed", or_(override_current, confirmation_current))


def _assignment_grading_source_expr():
    """作业行最终评分来源：教师覆盖优先，其次正式 active AI，再自动判题，否则待处理。"""
    official_ai_ready = and_(
        CodeGrade.status == "completed",
        CodeGrade.needs_teacher_review.is_not(True),
        Submission.grading_status == "completed",
        Submission.score.is_not(None),
        Submission.status != "system_error",
    )
    return case(
        (or_(manual_final_condition(), _effective_teacher_review_exists()), literal("manual")),
        (CodeGrade.id.is_not(None), case((official_ai_ready, literal("ai")), else_=literal("pending"))),
        (
            or_(
                Submission.grading_status.in_(("pending", "queued", "running", "system_error")),
                Submission.status == "system_error",
                Submission.score.is_(None),
                manual_review_pending_condition(),
            ),
            literal("pending"),
        ),
        else_=literal("auto"),
    )


def _assignment_review_kind_expr():
    return case(
        (manual_review_pending_condition(), literal("manual")),
        (
            and_(
                CodeGrade.id.is_not(None),
                CodeGrade.needs_teacher_review.is_(True),
                ~manual_final_condition(),
            ),
            literal("ai"),
        ),
        else_=None,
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
            Assignment.offering_id.label("offering_id"),
            _assignment_grading_source_expr().label("grading_source"),
            literal_column("NULL").label("attempt_number"),
            Submission.environment_version_id.label("environment_version_id"),
            Submission.grading_version_id.label("grading_version_id"),
            _assignment_review_kind_expr().label("review_kind"),
        )
        .select_from(Submission)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .join(User, User.id == Submission.student_id)
        # 只连接正式 active AI；shadow/legacy 不参与状态、待办、来源与 ai_score。
        .outerjoin(CodeGrade, and_(
            CodeGrade.submission_id == Submission.id, CodeGrade.mode == "active",
        ))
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
    grading_source_expr = case(
        (ExamSubmission.status == "graded", null()),
        else_=literal("pending"),
    )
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
            Exam.offering_id.label("offering_id"),
            grading_source_expr.label("grading_source"),
            literal_column("NULL").label("attempt_number"),
            literal_column("NULL").label("environment_version_id"),
            literal_column("NULL").label("grading_version_id"),
            literal_column("NULL").label("review_kind"),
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
    stmt = select(Course.id, Course.title, Course.code).order_by(Course.title)
    if course_ids is not None:
        stmt = stmt.where(Course.id.in_(course_ids))
    return [
        UnifiedSubmissionFilterOption(id=course_id, name=title, kind="course", code=code)
        for course_id, title, code in db.execute(stmt).all()
    ]


def _offering_options(db: Session, user: User) -> list[UnifiedSubmissionOfferingOption]:
    course_ids = _course_scope(db, user)
    stmt = (
        select(CourseOffering, Course, AcademicTerm, TeachingClass)
        .join(Course, Course.id == CourseOffering.course_id)
        .join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .order_by(Course.title, CourseOffering.id)
    )
    if course_ids is not None:
        stmt = stmt.where(CourseOffering.course_id.in_(course_ids))
    if user.role == "teacher":
        stmt = stmt.where(
            CourseOffering.teacher_id == user.id,
            CourseOffering.status.in_(("active", "archived")),
        )
    options: list[UnifiedSubmissionOfferingOption] = []
    for offering, course, term, klass in db.execute(stmt).all():
        read_only = (
            offering.status != "active" or term is None or term.status == "closed"
            or (klass is not None and (klass.status == "archived" or klass.academic_term_id != offering.academic_term_id))
        )
        options.append(UnifiedSubmissionOfferingOption(
            id=offering.id,
            name=offering.name or (klass.name if klass is not None else None) or offering.code,
            code=offering.code,
            kind="offering",
            course_id=offering.course_id,
            course_title=course.title,
            term_name=term.name if term is not None else None,
            status=offering.status,
            read_only=read_only,
        ))
    return options


def _entry_options(db: Session, user: User) -> list[UnifiedSubmissionEntryOption]:
    course_ids = _course_scope(db, user)

    lesson_stmt = (
        select(
            Lesson.id.label("id"),
            Lesson.title.label("name"),
            literal("experiment").label("kind"),
            literal("lesson").label("entry_type"),
            Course.id.label("course_id"),
            Course.title.label("course_title"),
        )
        .join(Chapter, Chapter.id == Lesson.chapter_id)
        .join(Course, Course.id == Chapter.course_id)
    )
    module_stmt = select(
        ExperimentModule.id.label("id"),
        ExperimentModule.name.label("name"),
        literal("experiment").label("kind"),
        literal("module").label("entry_type"),
        literal_column("NULL").label("course_id"),
        literal_column("NULL").label("course_title"),
    )
    assignment_stmt = (
        select(
            Assignment.id.label("id"),
            Assignment.title.label("name"),
            literal("assignment").label("kind"),
            literal_column("NULL").label("entry_type"),
            Course.id.label("course_id"),
            Course.title.label("course_title"),
        )
        .join(Course, Course.id == Assignment.course_id)
    )
    exam_stmt = (
        select(
            Exam.id.label("id"),
            Exam.title.label("name"),
            literal("exam").label("kind"),
            literal_column("NULL").label("entry_type"),
            Course.id.label("course_id"),
            Course.title.label("course_title"),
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
        select(
            entries.c.id, entries.c.name, entries.c.kind, entries.c.entry_type,
            entries.c.course_id, entries.c.course_title,
        )
        .order_by(entries.c.name, entries.c.kind, entries.c.entry_type, entries.c.id)
    ).all()
    return [
        UnifiedSubmissionEntryOption(
            id=row_id, name=name, kind=kind, entry_type=entry_type,
            course_id=course_id, course_title=course_title,
        )
        for row_id, name, kind, entry_type, course_id, course_title in rows
    ]


def _row_offering_context(db: Session, rows):
    offering_map = offering_contexts(db, [row.offering_id for row in rows])
    course_ids = {row.course_id for row in rows if row.course_id is not None}
    course_codes = (
        dict(db.execute(select(Course.id, Course.code).where(Course.id.in_(course_ids))).all())
        if course_ids else {}
    )
    env_map = environment_bindings(db, [row.environment_version_id for row in rows])
    rule_map = grading_rule_infos(db, [row.grading_version_id for row in rows])
    return offering_map, course_codes, env_map, rule_map


def list_unified_submissions(
    db: Session,
    user: User,
    *,
    q: str | None = None,
    course_id: int | None = None,
    offering_id: int | None = None,
    review_kind: str | None = None,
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
    if offering_id is not None:
        filters.append(sub.c.offering_id == offering_id)
    if kind and kind != "all":
        filters.append(sub.c.kind == kind)
    if entry_id is not None:
        filters.append(sub.c.entry_id == entry_id)
    if entry_type is not None:
        filters.append(sub.c.entry_type == entry_type)
    if review_kind is not None:
        filters.append(sub.c.review_kind == review_kind)
    # status=pending 是「待处理」组合视图：待评分 ∪ 待复核，与 summary 同范围。
    status_values: list[str] | None = None
    if status == "pending":
        status_values = ["pending_grading", "review_required"]
    elif status and status != "all":
        status_values = [status]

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
    if status_values:
        statement = statement.where(scoped.c.status.in_(status_values))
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
        row_filters = list(filters)
        if status_values:
            row_filters.append(sub.c.status.in_(status_values))
        total = db.scalar(select(func.count()).select_from(sub).where(*row_filters)) or 0

    offering_map, course_codes, env_map, rule_map = _row_offering_context(db, rows)
    manual_review_contexts = {}
    manual_submission_ids = [row.id for row in rows if row.kind == "assignment" and row.grading_source == "manual"]
    if manual_submission_ids:
        manual_pairs = db.execute(
            select(Submission, CodeGrade)
            .options(
                load_only(
                    Submission.id, Submission.score, Submission.status,
                    Submission.grading_status, Submission.result_details,
                ),
                load_only(
                    CodeGrade.id, CodeGrade.submission_id, CodeGrade.mode,
                    CodeGrade.status, CodeGrade.needs_teacher_review,
                    CodeGrade.final_score_100, CodeGrade.result_revision,
                ),
            )
            .outerjoin(CodeGrade, and_(
                CodeGrade.submission_id == Submission.id, CodeGrade.mode == "active",
            ))
            .where(Submission.id.in_(manual_submission_ids))
        ).all()
        manual_review_contexts = assignment_review_contexts(db, manual_pairs)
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
        offering = offering_map.get(row.offering_id) if row.offering_id is not None else None
        env = (
            env_map.get(row.environment_version_id)
            if row.environment_version_id is not None else None
        ) or empty_environment_binding()
        rule = (
            rule_map.get(row.grading_version_id)
            if row.grading_version_id is not None else None
        )
        review_context = manual_review_contexts.get(row.id) if kind_value == "assignment" else None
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
                grading_source=row.grading_source,
                grading_source_label=(
                    review_context.get("grading_source_label")
                    if review_context is not None else grading_source_label(row.grading_source)
                ),
                review_kind=row.review_kind,
                teacher_review_action=review_context.get("teacher_review_action") if review_context else None,
                original_ai_score=review_context.get("original_ai_score") if review_context else None,
                attempt_number=row.attempt_number,
                entry_id=row.entry_id,
                entry_type=row.entry_type,
                course_code=course_codes.get(row.course_id),
                offering_id=row.offering_id,
                offering_code=offering.get("offering_code") if offering else None,
                offering_name=offering.get("offering_name") if offering else None,
                class_name=offering.get("class_name") if offering else None,
                term_name=offering.get("term_name") if offering else None,
                environment_version_id=env["environment_version_id"],
                environment_version_number=env["environment_version_number"],
                environment_name=env["environment_name"],
                python_version=env["python_version"],
                language=env["language"],
                runtime_label=env["runtime_label"],
                grading_version_id=row.grading_version_id,
                grading_version_number=rule["version"] if rule else None,
                grading_version_status=rule["status"] if rule else None,
                grading_rule=rule,
            )
        )

    return items, total, page, page_size, summary


def filter_options(db: Session, user: User) -> UnifiedSubmissionFilterOptions:
    return UnifiedSubmissionFilterOptions(
        courses=_course_options(db, user),
        entries=_entry_options(db, user),
        offerings=_offering_options(db, user),
    )
