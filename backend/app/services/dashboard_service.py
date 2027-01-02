"""角色首页聚合服务——学生/教师真实数据聚合，JOIN/子查询避免 N+1 循环"""

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, case, distinct, exists, func, or_, select
from sqlalchemy.orm import Session, aliased, load_only, selectinload

from app.services.submission_status import manual_final_condition, manual_review_pending_condition

from app.models import (
    AcademicTerm, Assignment, Chapter, CodeGrade, Course, CourseTeachingClass, Exam, ExamAnswer,
    ExamQuestion, ExamSubmission, ExperimentModule, ExperimentRecord,
    ExperimentSubmission, JudgeQuestion, Lesson, LessonProgress, Submission, TeachingClass,
    TeachingClassStudent, User, LabSubmission, LabGradeRevision, LabRun,
)
from app.services.announcement_service import (
    list_visible_announcements, unread_announcement_count,
)
from app.errors import api_error
from app.services.course_access_service import active_course_roster_predicate
from app.schemas.dashboard import (
    ContinueLearning, CourseHealth, CourseSnapshot, ManagedCourse,
    PendingBreakdownItem, PriorityItem, RecentFeedback, RecentSubmission, StudentDashboardRead,
    StudentSummary, TeacherActivity, TeacherDashboardCounts, TeacherDashboardRead, TeacherSummary,
    WorkItem,
)
from app.services.grading_source_service import (
    assignment_review_contexts, empty_environment_binding, environment_bindings,
    grading_rule_infos, grading_source_label,
    offering_contexts, official_ai_review_condition, resolve_exam_grading_source,
    resolve_experiment_grading_source,
)
from app.services.submission_status import (
    assignment_display, exam_display, exam_submitted_condition, experiment_display,
)
from app.services.offering_service import (
    course_offering_summaries, offering_read_only, student_offering_ids,
    teacher_course_condition, teacher_offering_ids,
)
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from app.services.audience_service import (
    assignment_visible_condition, exam_visible_condition,
)

PRIORITY_CAP = 8
FEEDBACK_CAP = 5
ACTIVITY_CAP = 8
RECENT_SUBMISSION_CAP = 8
URGENT_HOURS = 24
SOON_HOURS = 72
# 截止风险窗口：计划规定"未来 7 天内的截止"；urgency 分级仍用 24/72 小时
DEADLINE_WINDOW_HOURS = 24 * 7
_URGENCY_RANK = {"urgent": 0, "soon": 1, "normal": 2}


def _urgency(hours: float) -> str:
    if hours <= URGENT_HOURS:
        return "urgent"
    if hours <= SOON_HOURS:
        return "soon"
    return "normal"


def _hours_until(now: datetime, time_at: datetime | None) -> float:
    if time_at is None:
        return SOON_HOURS * 365
    if time_at.tzinfo is None:
        # SQLite/MySQL 的 DateTime(timezone=True) 返回 naive UTC，按 UTC 处理
        time_at = time_at.replace(tzinfo=timezone.utc)
    return (time_at - now).total_seconds() / 3600


def _asc_sort_key(value: datetime | None):
    """升序排序键：naive 视为 UTC；None 恒排最后"""
    if value is None:
        return (1, 0.0)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (0, value.timestamp())


def _desc_sort_key(value: datetime | None):
    """降序排序键：naive 视为 UTC；None 恒排最后"""
    if value is None:
        return (2, 0.0)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (1, -value.timestamp())


# ── 学生首页 ───────────────────────────────────────────────────


def _assignment_feedback_time(submission: Submission) -> datetime | None:
    """A manual final score is new feedback, not a new judge completion."""
    details = submission.result_details
    review = details.get("manual_review") if isinstance(details, dict) else None
    if isinstance(review, dict) and review.get("score") is not None:
        try:
            return datetime.fromisoformat(review.get("at"))
        except (TypeError, ValueError):
            pass  # Older records may not have a usable review timestamp.
    return submission.finished_at


def _scope_reference_rows(db: Session, *, term_id=None, course_id=None):
    term = db.get(AcademicTerm, term_id) if term_id is not None else None
    if term_id is not None and term is None:
        raise api_error(404, "TERM_NOT_FOUND", "学期不存在")
    if course_id is not None and db.get(Course, course_id) is None:
        raise api_error(404, "COURSE_NOT_FOUND", "课程不存在")
    return term


def _offering_read_only_rows(db: Session, offering_ids: list[int]) -> bool:
    if not offering_ids:
        return False
    rows = db.execute(
        select(CourseOffering, AcademicTerm, TeachingClass)
        .outerjoin(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .where(CourseOffering.id.in_(offering_ids))
    ).all()
    return bool(rows) and all(offering_read_only(offering, term, klass) for offering, term, klass in rows)


def _resolve_student_scope(
    db: Session, user: User, *, term_id=None, course_id=None, offering_id=None,
) -> tuple[list[int], bool, set[int]]:
    """Return (authorized offering intersection, read-only, currently open owned IDs).

    Explicit term/offering scopes are validated against the caller first. A
    legitimate empty intersection (for example a term with no classes) is not
    an error and yields an empty collection, never a fallback to other terms.
    """
    term = _scope_reference_rows(db, term_id=term_id, course_id=course_id)
    authorized_all = set(student_offering_ids(db, user.id, current_only=False))
    authorized_current = set(student_offering_ids(db, user.id, current_only=True))
    if offering_id is not None:
        offering = db.get(CourseOffering, offering_id)
        if offering is None:
            raise api_error(404, "OFFERING_NOT_FOUND", "授课实例不存在")
        if offering_id not in authorized_all:
            raise api_error(403, "FORBIDDEN", "无权访问该班级的教学数据")
        if term is not None and offering.academic_term_id != term.id:
            raise api_error(422, "INVALID_DASHBOARD_SCOPE", "所选学期与教学班不匹配")
        if course_id is not None and offering.course_id != course_id:
            raise api_error(422, "INVALID_DASHBOARD_SCOPE", "所选课程与教学班不匹配")
        allowed = [offering_id]
    else:
        candidates = authorized_all if term_id is not None else authorized_current
        if candidates:
            stmt = select(CourseOffering.id).where(CourseOffering.id.in_(candidates))
            if term_id is not None:
                stmt = stmt.where(CourseOffering.academic_term_id == term_id)
            if course_id is not None:
                stmt = stmt.where(CourseOffering.course_id == course_id)
            allowed = sorted(set(db.scalars(stmt).all()))
        else:
            allowed = []
    read_only = _offering_read_only_rows(db, allowed)
    if term is not None and term.status == "closed" and not allowed:
        read_only = True
    return allowed, read_only, authorized_current


def _resolve_teacher_scope(
    db: Session, user: User, *, term_id=None, course_id=None, offering_id=None,
) -> list[int]:
    """Authorize first, then intersect the teacher's offerings with the request."""
    term = _scope_reference_rows(db, term_id=term_id, course_id=course_id)
    authorized = set(teacher_offering_ids(db, user.id))
    if offering_id is not None:
        offering = db.get(CourseOffering, offering_id)
        if offering is None:
            raise api_error(404, "OFFERING_NOT_FOUND", "授课实例不存在")
        if offering_id not in authorized:
            raise api_error(403, "FORBIDDEN", "无权访问该班级的教学数据")
        if term is not None and offering.academic_term_id != term.id:
            raise api_error(422, "INVALID_DASHBOARD_SCOPE", "所选学期与教学班不匹配")
        if course_id is not None and offering.course_id != course_id:
            raise api_error(422, "INVALID_DASHBOARD_SCOPE", "所选课程与教学班不匹配")
        return [offering_id]
    if not authorized:
        return []
    stmt = select(CourseOffering.id).where(CourseOffering.id.in_(authorized))
    if term_id is not None:
        stmt = stmt.where(CourseOffering.academic_term_id == term_id)
    if course_id is not None:
        stmt = stmt.where(CourseOffering.course_id == course_id)
    return sorted(set(db.scalars(stmt).all()))


def build_student_dashboard(db: Session, user: User, now: datetime | None = None,
                            *, scope_course=None, scope_offering=None, scope_term=None):
    from app.services.exam_service import _frozen_exam_max_score

    def feedback_route(kind, submission_id, offering_id, route):
        if offering_id and offering_id not in current:
            return f"/student/history/{kind}/{submission_id}"
        return route

    def in_scope(item):
        return ((scope_course is None or item.course_id == scope_course)
                and (scope_offering is None or item.offering_id == scope_offering))

    allowed_offerings, read_only_scope, current = _resolve_student_scope(
        db, user, term_id=scope_term, course_id=scope_course, offering_id=scope_offering,
    )
    now = now or datetime.now(timezone.utc)
    summary = StudentSummary()
    priority_items: list[PriorityItem] = []
    courses: list[CourseSnapshot] = []
    feedback: list[RecentFeedback] = []
    continue_learning: ContinueLearning | None = None

    enrolled_ids = sorted(set(db.scalars(
        select(CourseOffering.course_id).where(CourseOffering.id.in_(allowed_offerings))
    ).all())) if allowed_offerings else []
    summary.course_count = len(enrolled_ids)

    # ── 待交作业：限定当前班级、发布范围与截止时间 ──
    pending_rows = db.execute(
        select(Assignment, Course.title)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            Course.status == "published",
            assignment_visible_condition(user.id),
            Assignment.offering_id.in_(allowed_offerings) if allowed_offerings else False,
            or_(Assignment.due_at.is_(None), Assignment.due_at > now),
            exists().where(
                and_(
                    JudgeQuestion.assignment_id == Assignment.id,
                    ~exists().where(
                        Submission.question_id == JudgeQuestion.id,
                        Submission.student_id == user.id,
                    ),
                )
            ),
        )
        .order_by(Assignment.due_at)
    ).all() if not read_only_scope else []
    summary.pending_assignment_count = len(pending_rows)
    for assignment, course_title in pending_rows:
        priority_items.append(
            PriorityItem(
                course_id=assignment.course_id, offering_id=assignment.offering_id,
                kind="assignment", id=assignment.id, title=assignment.title,
                course_title=course_title, time_at=assignment.due_at,
                urgency=_urgency(_hours_until(now, assignment.due_at)),
                route=f"/student/assignments/{assignment.id}",
            )
        )

    # ── 即将考试：任务发布范围优先于选课关系 ──
    exam_rows = db.execute(
        select(Exam, Course.title, ExamSubmission)
        .join(Course, Course.id == Exam.course_id)
        .outerjoin(ExamSubmission, and_(ExamSubmission.exam_id == Exam.id,
                                       ExamSubmission.student_id == user.id))
        .where(
            Exam.offering_id.in_(allowed_offerings) if allowed_offerings else False,
            exam_visible_condition(user.id),
            Exam.review_released_at.is_(None),
            # Like the exam list/entry point, an absent end time never closes admission.
            # Existing attempts instead follow their own deadline (per-student exams).
            or_(and_(ExamSubmission.id.is_(None), or_(Exam.end_at.is_(None), Exam.end_at > now)),
                and_(ExamSubmission.status == "started", ExamSubmission.expires_at > now)),
        )
    ).all() if not read_only_scope else []
    summary.upcoming_exam_count = len(exam_rows)
    for exam, course_title, attempt in exam_rows:
        time_at = attempt.expires_at if attempt else (
            exam.start_at if exam.start_at and _hours_until(now, exam.start_at) > 0 else exam.end_at)
        priority_items.append(
            PriorityItem(
                course_id=exam.course_id, offering_id=exam.offering_id, in_progress=attempt is not None,
                kind="exam", id=exam.id, title=exam.title,
                course_title=course_title, time_at=time_at,
                urgency=_urgency(_hours_until(now, time_at)),
                route=f"/student/exams/{exam.id}",
            )
        )

    if enrolled_ids:
        # Include the selected historical/closed offerings so a closed term can
        # render its own read-only course cards without leaking open-term ones.
        offering_map = course_offering_summaries(db, enrolled_ids, user, student_current_only=False)
        allowed_set = set(allowed_offerings)
        offering_map = {
            course_id: [item for item in items if item.get("id") in allowed_set]
            for course_id, items in offering_map.items()
        }
        resumable_offerings = {
            item["id"] for items in offering_map.values() for item in items if not item["read_only"]
        }
        # ── 进行中实验：课程课时记录（需课程可达）与模块记录 ──
        delivery = OfferingExperiment
        records = db.execute(
            select(ExperimentRecord, Lesson.title, ExperimentModule.name, Course.id, Course.title,
                   func.coalesce(delivery.deadline, Lesson.due_at, ExperimentModule.due_at))
            .join(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id)
            .join(Course, Course.id == CourseOffering.course_id)
            .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
            .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
            .join(delivery, and_(delivery.offering_id == CourseOffering.id, or_(
                and_(delivery.entry_kind == 'lesson', delivery.entry_id == Lesson.id),
                and_(delivery.entry_kind == 'module', delivery.entry_id == ExperimentModule.id))))
            .where(ExperimentRecord.student_id == user.id, CourseOffering.id.in_(resumable_offerings),
                   delivery.status == 'published', or_(delivery.opens_at.is_(None), delivery.opens_at <= now))
            .order_by(ExperimentRecord.updated_at.desc(), ExperimentRecord.id.desc())
        ).all()
        for record, lesson, module, course_id, course_title, deadline in records:
            if deadline and _hours_until(now, deadline) <= 0:
                continue
            route = (f"/student/courses/{course_id}/notebook/{record.lesson_id}" if record.lesson_id
                     else f"/student/experiments/{record.module_id}") + f"?offering_id={record.offering_id}"
            if not read_only_scope and record.status == 'started':
                priority_items.append(PriorityItem(
                    course_id=course_id, offering_id=record.offering_id,
                    kind="experiment", id=record.id, title=lesson or module,
                    course_title=course_title, time_at=deadline,
                    urgency=_urgency(_hours_until(now, deadline)), route=route,
                ))
            if not read_only_scope and continue_learning is None:
                continue_learning = ContinueLearning(
                    kind="lesson_experiment" if record.lesson_id else "module_experiment",
                    title=lesson or module, subtitle=course_title, updated_at=record.updated_at, route=route,
                )

        # Reading a regular lesson writes LessonProgress, not an ExperimentRecord.
        # Only compare resumable visits. Notebook page opens alone do not establish
        # delivery availability; the verified experiment record above takes precedence on ties.
        if resumable_offerings:
            reading = db.execute(
                select(Lesson.id, Lesson.title, Course.id, Course.title,
                       LessonProgress.offering_id, LessonProgress.last_accessed_at)
                .select_from(LessonProgress)
                .join(Lesson, Lesson.id == LessonProgress.lesson_id)
                .join(Chapter, Chapter.id == Lesson.chapter_id)
                .join(Course, Course.id == Chapter.course_id)
                .join(CourseOffering, and_(CourseOffering.id == LessonProgress.offering_id,
                                           CourseOffering.course_id == Course.id))
                .where(LessonProgress.student_id == user.id, LessonProgress.offering_id.in_(resumable_offerings),
                       LessonProgress.status == "in_progress", Lesson.status == "published",
                       Lesson.content_type != "notebook")
                .order_by(LessonProgress.last_accessed_at.desc(), LessonProgress.id.desc()).limit(1)
            ).first()
            if reading is not None:
                lesson_id, title, course_id, course_title, offering_id, accessed_at = reading
                if continue_learning is None or _desc_sort_key(accessed_at) < _desc_sort_key(continue_learning.updated_at):
                    continue_learning = ContinueLearning(
                        kind="lesson", title=title, subtitle=course_title, updated_at=accessed_at,
                        route=f"/student/courses/{course_id}/lessons/{lesson_id}?offering_id={offering_id}",
                    )

        pending_by_course = Counter(task.course_id for task, _ in pending_rows)
        exams_by_course = Counter(task.course_id for task, _, _ in exam_rows)
        activity_by_course = dict(
            db.execute(
                select(Course.id, func.max(ExperimentRecord.updated_at))
                .select_from(ExperimentRecord)
                .join(Lesson, Lesson.id == ExperimentRecord.lesson_id)
                .join(Chapter, Chapter.id == Lesson.chapter_id)
                .join(Course, Course.id == Chapter.course_id)
                .where(
                    ExperimentRecord.student_id == user.id,
                    ExperimentRecord.offering_id.in_(allowed_offerings),
                    Course.id.in_(enrolled_ids),
                )
                .group_by(Course.id)
            ).all()
        )
        course_rows = db.execute(
            select(Course).options(selectinload(Course.academic_term))
            .where(Course.id.in_(enrolled_ids)).order_by(Course.title)
        ).scalars().all()
        for course in course_rows:
            courses.append(
                CourseSnapshot(
                    id=course.id, title=course.title,
                    academic_term=course.academic_term.name if course.academic_term else None,
                    teaching_classes=[link.teaching_class.name for link in course.teaching_class_links],
                    course_offerings=offering_map.get(course.id, []),
                    pending_assignment_count=pending_by_course.get(course.id, 0),
                    upcoming_exam_count=exams_by_course.get(course.id, 0),
                    last_activity_at=activity_by_course.get(course.id),
                    route=f"/student/courses/{course.id}",
                )
            )
        courses.sort(key=lambda c: c.last_activity_at is None)

        # ── 最新反馈：实验复核 / 作业判题 / 考试评分 ──
        exp_fb = db.execute(
            select(
                ExperimentSubmission, ExperimentRecord, Lesson.title,
                ExperimentModule.name, Course.id, Course.title,
                func.coalesce(LabGradeRevision.published_at, ExperimentSubmission.reviewed_at).label("published_at"),
            )
            .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
            .outerjoin(LabGradeRevision, LabGradeRevision.id == LabSubmission.published_grade_id)
            .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
            .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
            .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
            .outerjoin(Chapter, Chapter.id == Lesson.chapter_id)
            .outerjoin(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id)
            .outerjoin(Course, Course.id == func.coalesce(CourseOffering.course_id, Chapter.course_id))
            .where(
                ExperimentRecord.student_id == user.id,
                or_(LabGradeRevision.published_at.is_not(None), and_(LabSubmission.submission_id.is_(None), ExperimentSubmission.reviewed_at.is_not(None))),
                # Feedback follows the exact authorized offering intersection,
                # including read-only history in a closed term.
                ExperimentRecord.offering_id.in_(allowed_offerings),
            )
            .order_by(
                func.coalesce(LabGradeRevision.published_at, ExperimentSubmission.reviewed_at).desc(),
                ExperimentSubmission.id.desc(),
            )
        ).all()
        exp_latest_by_record: dict[int, tuple] = {}
        exp_attempts_by_record: dict[int, int] = {}
        for row in exp_fb:
            record_id = row[1].id
            exp_attempts_by_record[record_id] = exp_attempts_by_record.get(record_id, 0) + 1
            if record_id not in exp_latest_by_record:
                exp_latest_by_record[record_id] = row
        for sub, record, lesson_title, module_name, course_id, course_title, published_at in exp_latest_by_record.values():
            title = lesson_title or module_name
            route = (
                f"/student/courses/{course_id}/notebook/{record.lesson_id}"
                if record.lesson_id
                else f"/student/experiments/{record.module_id}"
            )
            feedback.append(
                RecentFeedback(
                    course_id=course_id, offering_id=record.offering_id,
                    kind="experiment", id=sub.id, title=f"{title} 反馈",
                    attempt_count=exp_attempts_by_record.get(record.id, 1),
                    course_title=course_title, score=sub.score, feedback=sub.feedback,
                    graded_at=published_at, route=feedback_route('experiment', sub.id, record.offering_id,
                        route + (f"?offering_id={record.offering_id}" if record.offering_id else "")),
                )
            )
        assign_fb = db.execute(
            select(Submission, Assignment, JudgeQuestion.title, Course.title, CodeGrade)
            .options(
                load_only(
                    Submission.id, Submission.question_id, Submission.student_id,
                    Submission.status, Submission.grading_status, Submission.score,
                    Submission.created_at, Submission.finished_at, Submission.result_details,
                ),
                load_only(
                    Assignment.id, Assignment.course_id, Assignment.offering_id, Assignment.title,
                ),
                load_only(
                    CodeGrade.id, CodeGrade.submission_id, CodeGrade.mode, CodeGrade.status,
                    CodeGrade.needs_teacher_review, CodeGrade.final_score_100,
                    CodeGrade.result_revision,
                ),
            )
            .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
            .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
            .join(Course, Course.id == Assignment.course_id)
            .outerjoin(CodeGrade, and_(
                CodeGrade.submission_id == Submission.id, CodeGrade.mode == "active",
            ))
            .where(
                Submission.student_id == user.id,
                Submission.grading_status == "completed",
                Submission.score.is_not(None),
                Assignment.offering_id.in_(allowed_offerings),
                Course.id.in_(enrolled_ids),
                Course.status == "published",
            )
            .order_by(Submission.finished_at.desc(), Submission.id.desc())
        ).all()
        # 每题仅保留“最近一次有效反馈”（按反馈时间含人工改分时间降序，同时间按提交 ID 降序），
        # 旧尝试留在「往期提交」历史中，避免同一题的旧 0 分记录与最新通过记录并列误导学生。
        assign_latest_by_question: dict[int, tuple] = {}
        assign_attempts_by_question: dict[int, int] = {}
        for row in assign_fb:
            sub = row[0]
            qid = sub.question_id
            assign_attempts_by_question[qid] = assign_attempts_by_question.get(qid, 0) + 1
            prev = assign_latest_by_question.get(qid)
            if prev is None:
                assign_latest_by_question[qid] = row
            else:
                prev_sub = prev[0]
                cur_key = (_desc_sort_key(_assignment_feedback_time(sub)), -sub.id)
                prev_key = (_desc_sort_key(_assignment_feedback_time(prev_sub)), -prev_sub.id)
                if cur_key < prev_key:
                    assign_latest_by_question[qid] = row
        deduped_assign_fb = list(assign_latest_by_question.values())
        assign_review_contexts = assignment_review_contexts(
            db, [(sub, cg) for sub, _task, _qt, _ct, cg in deduped_assign_fb],
        )
        for sub, task, question_title, course_title, cg in deduped_assign_fb:
            review_context = assign_review_contexts[sub.id]
            feedback.append(
                RecentFeedback(
                    course_id=task.course_id, offering_id=task.offering_id,
                    kind="assignment", id=sub.id, title=task.title,
                    question_title=question_title,
                    attempt_count=assign_attempts_by_question.get(sub.question_id, 1),
                    course_title=course_title, score=sub.score, feedback=None,
                    graded_at=_assignment_feedback_time(sub), route=feedback_route(
                        'assignment', sub.id, task.offering_id, f"/student/submissions/{sub.id}"),
                    grading_source=review_context["grading_source"],
                    grading_source_label=review_context["grading_source_label"],
                    teacher_review_action=review_context["teacher_review_action"],
                    original_ai_score=review_context["original_ai_score"],
                )
            )
        exam_fb = db.execute(
            select(ExamSubmission, Exam, Course.title,
                   select(func.sum(ExamQuestion.points)).where(ExamQuestion.exam_id == Exam.id)
                   .correlate(Exam).scalar_subquery())
            .join(Exam, Exam.id == ExamSubmission.exam_id)
            .join(Course, Course.id == Exam.course_id)
            .where(
                ExamSubmission.student_id == user.id,
                ExamSubmission.status == "graded",
                ExamSubmission.score.is_not(None),
                Exam.show_score_after_grading.is_(True),
                Exam.offering_id.in_(allowed_offerings),
                Course.id.in_(enrolled_ids),
                Course.status == "published",
            )
            .order_by(ExamSubmission.graded_at.desc(), ExamSubmission.id.desc())
        ).all()
        exam_latest_by_exam: dict[int, tuple] = {}
        for row in exam_fb:
            exam_id = row[0].exam_id
            if exam_id not in exam_latest_by_exam:
                exam_latest_by_exam[exam_id] = row
        for sub, task, course_title, live_max in exam_latest_by_exam.values():
            maximum = _frozen_exam_max_score(sub) if sub.grading_version_map else live_max
            feedback.append(
                RecentFeedback(
                    course_id=task.course_id, offering_id=task.offering_id,
                    max_score=maximum, percentage=round(float(sub.score) * 100 / float(maximum), 2)
                    if maximum and maximum > 0 else None,
                    kind="exam", id=sub.id, title=f"{task.title} 成绩",
                    course_title=course_title, score=sub.score, feedback=None,
                    graded_at=sub.graded_at, route=feedback_route(
                        'exam', sub.id, task.offering_id, f"/student/exams/{sub.exam_id}"),
                )
            )
        feedback.sort(key=lambda f: _desc_sort_key(f.graded_at))
        feedback = [item for item in feedback if in_scope(item)][:FEEDBACK_CAP]

    if not read_only_scope and continue_learning is None and courses:
        first = courses[0]
        continue_learning = ContinueLearning(
            kind="course", title=first.title, subtitle=None,
            updated_at=first.last_activity_at, route=first.route,
        )

    announcements = list_visible_announcements(
        db, user, now, limit=PRIORITY_CAP, course_id=scope_course, offering_id=scope_offering,
        offering_ids=allowed_offerings,
    )
    summary.unread_announcement_count = unread_announcement_count(
        db, user, now, course_id=scope_course, offering_id=scope_offering,
        offering_ids=allowed_offerings,
    )
    priority_items = sorted(filter(in_scope, priority_items),
                            key=lambda item: (not item.in_progress, _asc_sort_key(item.time_at),
                                              item.kind != 'exam', item.id))
    schedule = [item for item in priority_items if item.time_at and item.kind in ('assignment', 'exam')]

    student_class_names = list(db.scalars(
        select(TeachingClass.name).join(TeachingClassStudent, TeachingClassStudent.teaching_class_id == TeachingClass.id)
        .where(TeachingClassStudent.student_id == user.id, TeachingClassStudent.status == "active", TeachingClass.status == "active")
        .order_by(TeachingClass.name)
    ).all())
    return StudentDashboardRead(
        student_no=user.student_no,
        teaching_classes=student_class_names,
        summary=summary, priority_items=priority_items[:PRIORITY_CAP], schedule_items=schedule[:PRIORITY_CAP],
        continue_learning=continue_learning, courses=courses,
        recent_feedback=feedback, announcements=announcements,
    )


# ── 教师首页 ───────────────────────────────────────────────────


EXPERIMENT_PENDING = "experiment_pending"
EXPERIMENT_REVIEW = "experiment_review"
ASSIGNMENT_PENDING = "assignment_pending"
ASSIGNMENT_MANUAL_REVIEW = "assignment_manual_review"
ASSIGNMENT_AI_REVIEW = "assignment_ai_review"
EXAM_MANUAL_REVIEW = "exam_manual_review"
EXAM_AI_REVIEW = "exam_ai_review"


def _exam_has_active_ai_review_exists():
    return exists(
        select(1)
        .select_from(CodeGrade)
        .join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
        .where(
            ExamAnswer.submission_id == ExamSubmission.id,
            *_official_ai_review_condition(),
            ExamAnswer.manual_score_at.is_(None),
        )
    )


def _resolved_experiment_course_id():
    return func.coalesce(CourseOffering.course_id, Chapter.course_id)


def _experiment_review_condition():
    """实验待复核：显式请求复核或最近一次评测运行要求人工复核。"""
    return or_(LabSubmission.review_requested.is_(True), LabRun.status == "needs_review")


def _experiment_pending_only_condition():
    """普通实验待评分：非待复核、非失败，且仍在队列或尚未评分（与统一提交状态同序）。"""
    return and_(
        or_(LabSubmission.review_requested.is_(False), LabSubmission.review_requested.is_(None)),
        or_(LabRun.status.is_(None), LabRun.status.notin_(("needs_review", "failed"))),
        or_(
            LabRun.status.in_(("queued", "running", "recovering")),
            ExperimentSubmission.score.is_(None),
        ),
    )


def _apply_experiment_pending_joins(stmt):
    return (
        stmt.outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
        .outerjoin(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id)
        .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
        .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
        .outerjoin(Chapter, Chapter.id == Lesson.chapter_id)
        .outerjoin(Course, Course.id == _resolved_experiment_course_id())
    )


def _official_ai_review_condition():
    """正式 AI 待复核：仅 mode='active'；shadow/legacy 不进入待办。"""
    return official_ai_review_condition()


def _teacher_pending_experiment_rows(db: Session, owned_ids: list[int], offering_ids: list[int]):
    """教师课程内需要出现在待办中的实验提交（普通待评分与待复核两类）；排除大体积 Notebook 快照。"""
    resolved_course_id = _resolved_experiment_course_id()
    stmt = select(
        ExperimentSubmission, ExperimentRecord, User.real_name, User.student_no,
        Lesson.id, Lesson.title, Lesson.due_at,
        ExperimentModule.id, ExperimentModule.name, ExperimentModule.due_at,
        Course.id, Course.title,
        LabSubmission.review_requested, LabRun.status, ExperimentRecord.offering_id,
    ).select_from(ExperimentSubmission).options(
        load_only(
            ExperimentSubmission.id, ExperimentSubmission.score,
            ExperimentSubmission.submitted_at, ExperimentSubmission.record_id,
        ),
        load_only(
            ExperimentRecord.id, ExperimentRecord.student_id,
            ExperimentRecord.lesson_id, ExperimentRecord.module_id,
            ExperimentRecord.offering_id,
        ),
    )
    stmt = _apply_experiment_pending_joins(stmt).join(User, User.id == ExperimentRecord.student_id)
    stmt = stmt.where(
        resolved_course_id.in_(owned_ids),
        ExperimentRecord.offering_id.in_(offering_ids) if offering_ids else False,
        or_(_experiment_review_condition(), _experiment_pending_only_condition()),
    ).order_by(ExperimentSubmission.submitted_at)
    return db.execute(stmt).all()


def _teacher_pending_ai_rows(db: Session, owned_ids: list[int], offering_ids: list[int]):
    """正式 AI 待复核行：作业路径与考试路径；only active + 未被人工覆盖，按需投影排除代码与 AI 原始响应。"""
    ai_rows = db.execute(
        select(
            CodeGrade, Submission, Assignment, Course.id, Course.title, User.real_name,
            Assignment.offering_id,
        )
        .options(
            load_only(CodeGrade.id, CodeGrade.submission_id, CodeGrade.finished_at, CodeGrade.mode, CodeGrade.needs_teacher_review),
            load_only(Submission.id, Submission.question_id, Submission.student_id),
            load_only(Assignment.id, Assignment.title, Assignment.course_id, Assignment.offering_id),
        )
        .join(Submission, Submission.id == CodeGrade.submission_id)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .join(User, User.id == Submission.student_id)
        .where(
            *_official_ai_review_condition(), ~manual_final_condition(), Course.id.in_(owned_ids),
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
        )
    ).all()
    exam_ai_rows = db.execute(
        select(
            CodeGrade, ExamAnswer, Exam, Course.id, Course.title, User.real_name,
            Exam.offering_id, ExamSubmission.id,
        )
        .options(
            load_only(CodeGrade.id, CodeGrade.exam_answer_id, CodeGrade.finished_at, CodeGrade.mode, CodeGrade.needs_teacher_review),
            load_only(ExamAnswer.id, ExamAnswer.submission_id, ExamAnswer.manual_score_at),
            load_only(Exam.id, Exam.title, Exam.course_id, Exam.offering_id),
        )
        .join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
        .join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .join(Course, Course.id == Exam.course_id)
        .join(User, User.id == ExamSubmission.student_id)
        .where(
            *_official_ai_review_condition(),
            ExamAnswer.manual_score_at.is_(None),
            ExamSubmission.status == "review_required",
            Course.id.in_(owned_ids),
            Exam.offering_id.in_(offering_ids) if offering_ids else False,
        )
    ).all()
    return ai_rows, exam_ai_rows


def _teacher_pending_counts(db: Session, owned_ids: list[int], offering_ids: list[int]) -> dict[str, int]:
    """侧栏徽标只需要数量：与工作队列相同的 join/where，但不加载实体。"""
    resolved_course_id = _resolved_experiment_course_id()
    review_cond = _experiment_review_condition()
    pending_cond = _experiment_pending_only_condition()
    exp_stmt = select(
        func.coalesce(func.sum(case((review_cond, 1), else_=0)), 0),
        func.coalesce(func.sum(case((pending_cond, 1), else_=0)), 0),
    ).select_from(ExperimentSubmission)
    exp_stmt = _apply_experiment_pending_joins(exp_stmt).where(
        resolved_course_id.in_(owned_ids),
        ExperimentRecord.offering_id.in_(offering_ids) if offering_ids else False,
        or_(review_cond, pending_cond),
    )
    exp_review_count, exp_pending_count = db.execute(exp_stmt).one()
    ai_count = db.scalar(
        select(func.count(CodeGrade.id))
        .join(Submission, Submission.id == CodeGrade.submission_id)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            *_official_ai_review_condition(),
            ~manual_final_condition(),
            Course.id.in_(owned_ids),
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
        )
    ) or 0
    exam_ai_count = db.scalar(
        select(func.count(func.distinct(ExamSubmission.id)))
        .select_from(CodeGrade)
        .join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id)
        .join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .join(Course, Course.id == Exam.course_id)
        .where(
            *_official_ai_review_condition(),
            ExamAnswer.manual_score_at.is_(None),
            ExamSubmission.status == "review_required",
            Course.id.in_(owned_ids),
            Exam.offering_id.in_(offering_ids) if offering_ids else False,
        )
    ) or 0
    assignment_pending = db.scalar(
        select(func.count(Submission.id))
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            Course.id.in_(owned_ids),
            Assignment.status == "published",
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
            Submission.grading_status.in_(("pending", "queued", "running")),
        )
    ) or 0
    # 同一业务记录（作业提交）既在判题队列又挂着需人工复核的正式 AI 记录时只计一次。
    overlap = db.scalar(
        select(func.count(func.distinct(Submission.id)))
        .select_from(Submission)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .join(CodeGrade, and_(
            CodeGrade.submission_id == Submission.id,
            CodeGrade.mode == "active",
            CodeGrade.needs_teacher_review.is_(True),
        ))
        .where(
            Course.id.in_(owned_ids),
            Assignment.status == "published",
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
            Submission.grading_status.in_(("pending", "queued", "running")),
            ~manual_final_condition(),
        )
    ) or 0
    assignment_manual_review = db.scalar(
        select(func.count(func.distinct(Submission.id)))
        .select_from(Submission)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            Course.id.in_(owned_ids),
            Assignment.status == "published",
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
            manual_review_pending_condition(),
        )
    ) or 0
    exam_manual_review = db.scalar(
        select(func.count(func.distinct(ExamSubmission.id)))
        .select_from(ExamSubmission)
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .join(Course, Course.id == Exam.course_id)
        .where(
            ExamSubmission.status == "review_required",
            ~_exam_has_active_ai_review_exists(),
            Course.id.in_(owned_ids),
            Exam.offering_id.in_(offering_ids) if offering_ids else False,
        )
    ) or 0
    return {
        EXPERIMENT_PENDING: int(exp_pending_count or 0),
        EXPERIMENT_REVIEW: int(exp_review_count or 0),
        ASSIGNMENT_PENDING: int(assignment_pending),
        ASSIGNMENT_MANUAL_REVIEW: int(assignment_manual_review),
        ASSIGNMENT_AI_REVIEW: int(ai_count),
        EXAM_MANUAL_REVIEW: int(exam_manual_review),
        EXAM_AI_REVIEW: int(exam_ai_count),
        "overlap": int(overlap),
    }


def _pending_totals(counts: dict[str, int]) -> tuple[int, int, int, int]:
    pending = counts.get(EXPERIMENT_PENDING, 0) + counts.get(ASSIGNMENT_PENDING, 0)
    review = (
        counts.get(EXPERIMENT_REVIEW, 0)
        + counts.get(ASSIGNMENT_AI_REVIEW, 0)
        + counts.get(EXAM_MANUAL_REVIEW, 0)
        + counts.get(EXAM_AI_REVIEW, 0)
        + counts.get(ASSIGNMENT_MANUAL_REVIEW, 0)
    )
    overlap = counts.get("overlap", 0)
    return pending, review, overlap, pending + review - overlap


def _pending_breakdown(
    counts: dict[str, int], *, prefix: str = "/teacher", offering_id: int | None = None,
) -> list[PendingBreakdownItem]:
    """分组待办的真实计数与同一过滤范围入口（与统一提交/AI 列表口径一致）。"""
    def unified(kind: str, status: str) -> str:
        route = f"{prefix}/submissions/unified?kind={kind}&status={status}"
        return route + (f"&offering_id={offering_id}" if offering_id is not None else "")

    definitions = [
        (EXPERIMENT_PENDING, "普通实验待评分", "experiment", "pending_grading", unified("experiment", "pending_grading")),
        (EXPERIMENT_REVIEW, "实验评测待复核", "experiment", "review_required", unified("experiment", "review_required")),
        (ASSIGNMENT_PENDING, "作业待评分", "assignment", "pending_grading", unified("assignment", "pending_grading")),
        (
            ASSIGNMENT_MANUAL_REVIEW, "作业待人工评定", "assignment", "review_required",
            unified("assignment", "review_required") + "&review_kind=manual",
        ),
        (ASSIGNMENT_AI_REVIEW, "作业 AI 待复核", "assignment", "review_required", unified("assignment", "review_required")),
        (EXAM_MANUAL_REVIEW, "考试待人工复核", "exam", "review_required", unified("exam", "review_required")),
        (EXAM_AI_REVIEW, "考试 AI 待复核", "exam", "review_required", unified("exam", "review_required")),
    ]
    return [
        PendingBreakdownItem(
            key=key, label=label, kind=kind, status=status,
            count=counts.get(key, 0), total=counts.get(key, 0), route=route,
        )
        for key, label, kind, status, route in definitions
    ]


def _pending_exam_release_conditions(owned_ids: list[int], now: datetime, offering_ids: list[int]):
    """入场截止不代表个人作答结束；徽标和工作台共用同一组条件。"""
    return (
        Exam.course_id.in_(owned_ids),
        Exam.offering_id.in_(offering_ids) if offering_ids else False,
        Exam.status == "published",
        Exam.review_released_at.is_(None),
        Exam.end_at.is_not(None),
        Exam.end_at <= now,
        ~exists().where(ExamSubmission.exam_id == Exam.id, ExamSubmission.status == "started"),
        exists().where(ExamSubmission.exam_id == Exam.id, exam_submitted_condition()),
    )


def _teacher_pending_exam_release_count(
    db: Session, owned_ids: list[int], now: datetime, offering_ids: list[int]
) -> int:
    return db.scalar(
        select(func.count(Exam.id))
        .join(Course, Course.id == Exam.course_id)
        .where(*_pending_exam_release_conditions(owned_ids, now, offering_ids))
    ) or 0


def _deadline_stats_batch(db: Session, assignments: list[Assignment]) -> dict[int, tuple[int, int]]:
    """批量统计一组作业的 (完成全部题目的当前选课学生数, 选课学生数)，避免逐作业 N+1

    已提交定义：学生对作业的全部题目都有提交记录（只答一题不算已提交）；
    且该学生必须仍处于 enrolled 状态——退课/异常提交者不进入分子。
    """
    if not assignments:
        return {}
    assignment_ids = [a.id for a in assignments]
    total = (
        select(JudgeQuestion.assignment_id, func.count(JudgeQuestion.id).label("questions"))
        .where(JudgeQuestion.assignment_id.in_(assignment_ids))
        .group_by(JudgeQuestion.assignment_id).subquery()
    )
    answered = (
        select(JudgeQuestion.assignment_id, Submission.student_id,
               func.count(distinct(Submission.question_id)).label("questions"))
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .where(JudgeQuestion.assignment_id.in_(assignment_ids))
        .group_by(JudgeQuestion.assignment_id, Submission.student_id).subquery()
    )
    # 使用学生端相同的发布条件，以别名区分外层名单与条件中的选课子查询。
    # 每名在册学生一行；只关联已经逐题提交完毕的答题计数。零题作业不算完成。
    member = aliased(OfferingEnrollment)
    rows = db.execute(
        select(Assignment.id, func.count(answered.c.student_id), func.count(member.id))
        .select_from(Assignment)
        .join(CourseOffering, CourseOffering.id == Assignment.offering_id)
        .join(member, member.offering_id == CourseOffering.id)
        .outerjoin(total, total.c.assignment_id == Assignment.id)
        .outerjoin(answered, and_(
            answered.c.assignment_id == Assignment.id, answered.c.student_id == member.student_id,
            answered.c.questions == total.c.questions,
        ))
        .where(Assignment.id.in_(assignment_ids), CourseOffering.status == "active",
               member.status == "active", assignment_visible_condition(member.student_id))
        .group_by(Assignment.id)
    )
    result = dict.fromkeys(assignment_ids, (0, 0))
    for assignment_id, submitted, expected in rows:
        result[assignment_id] = (submitted, expected)
    return result


def _task_urgency(now: datetime, due_at: datetime | None, oldest_at: datetime | None) -> str:
    """工作队列 urgency：优先使用截止时间；无截止时间时按最旧待办滞留时长分级。"""
    if due_at is not None:
        return _urgency(_hours_until(now, due_at))
    if oldest_at is None:
        return "normal"
    waiting_hours = -_hours_until(now, oldest_at)
    if waiting_hours >= 48:
        return "urgent"
    if waiting_hours >= 24:
        return "soon"
    return "normal"


def _exp_entry_route(lesson_id, module_id, course_id, status):
    route = f"/teacher/submissions/unified?kind=experiment&course_id={course_id}&status={status}"
    if lesson_id is not None:
        return f"{route}&entry_type=lesson&entry_id={lesson_id}"
    if module_id is not None:
        return f"{route}&entry_type=module&entry_id={module_id}"
    return route


def _teacher_pending_assignment_rows(db: Session, owned_ids: list[int], offering_ids: list[int]):
    """教师课程内仍在判题队列中的作业提交，按提交行返回供工作队列聚合。"""
    return db.execute(
        select(Submission, Assignment, JudgeQuestion.title, Course.id, Course.title, Assignment.offering_id)
        .options(
            load_only(Submission.id, Submission.question_id, Submission.created_at, Submission.grading_status),
            load_only(Assignment.id, Assignment.title, Assignment.due_at, Assignment.course_id, Assignment.offering_id),
        )
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            Course.id.in_(owned_ids),
            Assignment.status == "published",
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
            Submission.grading_status.in_(("pending", "queued", "running")),
        )
        .order_by(Submission.created_at)
    ).all()


def _teacher_manual_review_rows(db: Session, owned_ids: list[int], offering_ids: list[int]):
    """Business-state review waits not covered by an effective active AI review."""
    return db.execute(
        select(Submission, Assignment, Course.id, Course.title, Assignment.offering_id)
        .options(
            load_only(Submission.id, Submission.question_id, Submission.created_at, Submission.grading_status),
            load_only(Assignment.id, Assignment.title, Assignment.due_at, Assignment.course_id, Assignment.offering_id),
        )
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .where(
            Course.id.in_(owned_ids),
            Assignment.status == "published",
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
            manual_review_pending_condition(),
        )
        .order_by(Submission.created_at, Submission.id)
    ).all()


def _teacher_exam_manual_review_rows(db: Session, owned_ids: list[int], offering_ids: list[int]):
    """非 AI 路径进入 review_required 的考试提交（无待复核的 active CodeGrade）。"""
    return db.execute(
        select(ExamSubmission, Exam, Course.id, Course.title, Exam.offering_id)
        .options(
            load_only(
                ExamSubmission.id, ExamSubmission.exam_id,
                ExamSubmission.submitted_at, ExamSubmission.review_required_at,
            ),
            load_only(Exam.id, Exam.title, Exam.course_id, Exam.offering_id, Exam.end_at),
        )
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .join(Course, Course.id == Exam.course_id)
        .where(
            ExamSubmission.status == "review_required",
            ~_exam_has_active_ai_review_exists(),
            Course.id.in_(owned_ids),
            Exam.offering_id.in_(offering_ids) if offering_ids else False,
        )
        .order_by(ExamSubmission.review_required_at, ExamSubmission.submitted_at, ExamSubmission.id)
    ).all()


def _teacher_pending_exam_release_rows(db: Session, owned_ids: list[int], now: datetime, offering_ids: list[int]):
    """已结束、有交卷数据且未发布讲评/成绩的考试。"""
    return db.execute(
        select(Exam, Course.id, Course.title, Exam.offering_id)
        .options(load_only(Exam.id, Exam.title, Exam.end_at, Exam.course_id, Exam.offering_id))
        .join(Course, Course.id == Exam.course_id)
        .where(*_pending_exam_release_conditions(owned_ids, now, offering_ids))
        .order_by(Exam.end_at)
    ).all()


def _teacher_recent_experiments(db: Session, owned_ids: list[int], offering_ids: list[int]):
    """同一个范围和时间截点供最近动态、最近提交使用；不加载 Notebook 快照。"""
    from sqlalchemy.orm import load_only

    return db.execute(
        select(
            ExperimentSubmission, User.real_name, User.student_no,
            func.coalesce(Lesson.title, ExperimentModule.name), Course.id, Course.title,
            LabSubmission.review_requested, LabRun.status,
            ExperimentRecord.environment_version_id, ExperimentSubmission.reviewed_by_id,
            LabGradeRevision.source, ExperimentRecord.offering_id,
            ExperimentSubmission.attempt_number,
        )
        .options(load_only(
            ExperimentSubmission.id, ExperimentSubmission.score, ExperimentSubmission.submitted_at,
            ExperimentSubmission.reviewed_by_id, ExperimentSubmission.attempt_number,
        ))
        .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .outerjoin(LabGradeRevision, LabGradeRevision.id == LabSubmission.published_grade_id)
        .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
        .outerjoin(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id)
        .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
        .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
        .outerjoin(Chapter, Chapter.id == Lesson.chapter_id)
        .join(Course, Course.id == func.coalesce(CourseOffering.course_id, Chapter.course_id))
        .join(User, User.id == ExperimentRecord.student_id)
        .where(
            Course.id.in_(owned_ids),
            ExperimentRecord.offering_id.in_(offering_ids) if offering_ids else False,
        )
        .order_by(ExperimentSubmission.submitted_at.desc(), ExperimentSubmission.id.desc())
        .limit(max(ACTIVITY_CAP, RECENT_SUBMISSION_CAP))
    ).all()


def _teacher_recent_submissions(
    db: Session, owned_ids: list[int], exp_rows, offering_ids: list[int],
) -> list[RecentSubmission]:
    """最近实验/作业/考试提交摘要；各源取最近 8 条后在 Python 中合并排序。

    统一补最终评分来源（仅正式 active AI）与提交绑定的环境/规则版本。
    """
    rows: list[dict] = []
    for (
        sub, name, student_no, title, course_id, course_title, review, run_status,
        env_version_id, reviewed_by_id, published_source, offering_id, attempt_number,
    ) in exp_rows[:RECENT_SUBMISSION_CAP]:
        status, tone = experiment_display(sub, review_requested=review, run_status=run_status)
        source = resolve_experiment_grading_source(
            status=status, reviewed_by_id=reviewed_by_id, published_source=published_source,
        )
        rows.append({
            "sort_at": sub.submitted_at,
            "kind": "experiment", "id": sub.id, "student_name": name, "student_no": student_no,
            "entry_title": title, "course_id": course_id, "course_title": course_title,
            "status": status, "status_tone": tone, "tests_passed": None, "tests_total": None,
            "ai_score": None, "score": sub.score, "submitted_at": sub.submitted_at,
            "route": f"/teacher/submissions/{sub.id}",
            "grading_source": source, "attempt_number": attempt_number,
            "offering_id": offering_id, "environment_version_id": env_version_id,
            "grading_version_id": None,
        })

    assign_rows = db.execute(
        select(
            Submission, User.real_name, User.student_no, JudgeQuestion.title,
            Assignment.title, Course.id, Course.title, CodeGrade,
            Submission.environment_version_id, Submission.grading_version_id, Assignment.offering_id,
        )
        .options(
            load_only(
                Submission.id, Submission.question_id, Submission.student_id,
                Submission.status, Submission.grading_status, Submission.score,
                Submission.tests_passed, Submission.tests_total, Submission.created_at,
                Submission.result_details, Submission.environment_version_id,
                Submission.grading_version_id,
            ),
            load_only(
                CodeGrade.id, CodeGrade.submission_id, CodeGrade.mode, CodeGrade.status,
                CodeGrade.needs_teacher_review, CodeGrade.final_score_100,
                CodeGrade.result_revision,
            ),
        )
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
        .join(Course, Course.id == Assignment.course_id)
        .join(User, User.id == Submission.student_id)
        # 仅正式 active AI；shadow/legacy 不参与状态、来源与 ai_score。
        .outerjoin(CodeGrade, and_(
            CodeGrade.submission_id == Submission.id, CodeGrade.mode == "active",
        ))
        .where(
            Course.id.in_(owned_ids),
            Assignment.offering_id.in_(offering_ids) if offering_ids else False,
        )
        .order_by(Submission.created_at.desc(), Submission.id.desc())
        .limit(RECENT_SUBMISSION_CAP)
    ).all()
    recent_review_contexts = assignment_review_contexts(
        db, [(row[0], row[7]) for row in assign_rows],
    )
    for (
        sub, name, student_no, question_title, assignment_title, course_id, course_title, cg,
        env_version_id, grading_version_id, offering_id,
    ) in assign_rows:
        status, tone = assignment_display(sub, cg)
        submitted_at = sub.created_at
        review_context = recent_review_contexts[sub.id]
        source = review_context["grading_source"]
        rows.append({
            "sort_at": submitted_at,
            "kind": "assignment", "id": sub.id, "student_name": name, "student_no": student_no,
            "entry_title": f"{assignment_title} · {question_title}",
            "course_id": course_id, "course_title": course_title, "status": status,
            "status_tone": tone, "tests_passed": sub.tests_passed, "tests_total": sub.tests_total,
            "ai_score": cg.final_score_100 if cg is not None else None,
            "score": sub.score, "submitted_at": submitted_at,
            "route": f"/teacher/judge-submissions/{sub.id}",
            "grading_source": source, "attempt_number": None,
            "grading_source_label": review_context["grading_source_label"],
            "teacher_review_action": review_context["teacher_review_action"],
            "original_ai_score": review_context["original_ai_score"],
            "offering_id": offering_id, "environment_version_id": env_version_id,
            "grading_version_id": grading_version_id,
        })

    exam_rows = db.execute(
        select(
            ExamSubmission, User.real_name, User.student_no,
            Exam.title, Course.id, Course.title, Exam.offering_id,
        )
        .join(Exam, Exam.id == ExamSubmission.exam_id)
        .join(Course, Course.id == Exam.course_id)
        .join(User, User.id == ExamSubmission.student_id)
        .where(
            Course.id.in_(owned_ids), exam_submitted_condition(),
            Exam.offering_id.in_(offering_ids) if offering_ids else False,
        )
        .order_by(ExamSubmission.submitted_at.desc(), ExamSubmission.id.desc())
        .limit(RECENT_SUBMISSION_CAP)
    ).all()
    for sub, name, student_no, exam_title, course_id, course_title, offering_id in exam_rows:
        status, tone = exam_display(sub)
        submitted_at = sub.submitted_at or sub.last_saved_at
        source = resolve_exam_grading_source(status)
        rows.append({
            "sort_at": submitted_at,
            "kind": "exam", "id": sub.id, "student_name": name, "student_no": student_no,
            "entry_title": exam_title, "course_id": course_id, "course_title": course_title,
            "status": status, "status_tone": tone, "tests_passed": None, "tests_total": None,
            "ai_score": None, "score": sub.score, "submitted_at": submitted_at,
            "route": f"/teacher/exams/{sub.exam_id}/grades/{sub.id}",
            "grading_source": source, "attempt_number": None,
            "grading_source_label": grading_source_label(source),
            "teacher_review_action": None,
            "original_ai_score": None,
            "offering_id": offering_id, "environment_version_id": None,
            "grading_version_id": None,
        })

    rows.sort(key=lambda row: _desc_sort_key(row["sort_at"]))
    rows = rows[:RECENT_SUBMISSION_CAP]
    env_map = environment_bindings(db, [row["environment_version_id"] for row in rows])
    rule_map = grading_rule_infos(db, [row["grading_version_id"] for row in rows])
    offerings = offering_contexts(db, [row["offering_id"] for row in rows])
    items: list[RecentSubmission] = []
    for row in rows:
        env = env_map.get(row["environment_version_id"]) or empty_environment_binding()
        rule = rule_map.get(row["grading_version_id"]) if row["grading_version_id"] is not None else None
        offering = offerings.get(row["offering_id"]) or {}
        source = row["grading_source"]
        items.append(RecentSubmission(
            kind=row["kind"], id=row["id"], student_name=row["student_name"],
            student_no=row["student_no"], entry_title=row["entry_title"],
            course_id=row["course_id"], course_title=row["course_title"],
            status=row["status"], status_tone=row["status_tone"],
            tests_passed=row["tests_passed"], tests_total=row["tests_total"],
            ai_score=row["ai_score"], score=row["score"], submitted_at=row["submitted_at"],
            route=row["route"], grading_source=source,
            grading_source_label=row.get("grading_source_label") or grading_source_label(source),
            teacher_review_action=row.get("teacher_review_action"),
            original_ai_score=row.get("original_ai_score"),
            attempt_number=row["attempt_number"], offering_id=row["offering_id"],
            offering_name=offering.get("offering_name"),
            offering_code=offering.get("offering_code"),
            class_name=offering.get("class_name"),
            environment_version_id=env["environment_version_id"],
            environment_version_number=env["environment_version_number"],
            environment_name=env["environment_name"],
            python_version=env["python_version"], language=env["language"],
            runtime_label=env["runtime_label"],
            grading_version_id=row["grading_version_id"],
            grading_version_number=rule["version"] if rule else None,
            grading_version_status=rule["status"] if rule else None,
            grading_rule=rule,
        ))
    return items


def build_teacher_dashboard_counts(
    db: Session, user: User, now: datetime | None = None, *,
    scope_term=None, scope_course=None, scope_offering=None,
):
    """侧栏徽标轻量计数；只统计数量，不组装工作队列与最近提交明细。

    Every count uses the same authorized offering intersection as the full
    dashboard. Preview truncation never applies to these complete totals.
    """
    now = now or datetime.now(timezone.utc)
    offering_ids = _resolve_teacher_scope(
        db, user, term_id=scope_term, course_id=scope_course, offering_id=scope_offering,
    )
    if not offering_ids:
        unread = unread_announcement_count(db, user, now, offering_ids=[])
        return TeacherDashboardCounts(
            unread_announcement_count=unread,
            pending_breakdown=_pending_breakdown({}, offering_id=scope_offering),
        )
    owned_ids = sorted(set(db.scalars(
        select(CourseOffering.course_id).where(CourseOffering.id.in_(offering_ids))
    ).all()))
    bucket_counts = _teacher_pending_counts(db, owned_ids, offering_ids)
    pending_grading, pending_review, overlap, pending_total = _pending_totals(bucket_counts)
    upcoming_deadlines = db.scalar(
        select(func.count(Assignment.id))
        .where(
            Assignment.course_id.in_(owned_ids),
            Assignment.offering_id.in_(offering_ids),
            Assignment.status == "published",
            Assignment.due_at > now,
            Assignment.due_at <= now + timedelta(hours=DEADLINE_WINDOW_HOURS),
        )
    ) or 0
    pending_release = _teacher_pending_exam_release_count(db, owned_ids, now, offering_ids)
    return TeacherDashboardCounts(
        pending_grading_count=pending_grading,
        pending_review_count=pending_review,
        pending_total_count=pending_total,
        pending_overlap_count=overlap,
        upcoming_deadline_count=upcoming_deadlines,
        pending_release_count=pending_release,
        unread_announcement_count=unread_announcement_count(
            db, user, now, offering_ids=offering_ids,
        ),
        pending_breakdown=_pending_breakdown(bucket_counts, offering_id=scope_offering),
    )


def _assemble_teacher_work_items(
    db: Session,
    now: datetime,
    *,
    exp_all_rows,
    assignment_pending_rows,
    assignment_manual_rows,
    ai_rows,
    exam_ai_rows,
    exam_manual_rows=(),
    exam_release_rows,
    deadline_rows,
) -> tuple[list[WorkItem], int, dict]:
    """Assemble teacher priority work items (shared by dashboard and notification sync)."""
    work_items: list[WorkItem] = []
    context_offering_ids: set[int] = set()
    for row in exp_all_rows:
        if row[14] is not None:
            context_offering_ids.add(row[14])
    for row in assignment_pending_rows:
        if row[5] is not None:
            context_offering_ids.add(row[5])
    for row in assignment_manual_rows:
        if row[4] is not None:
            context_offering_ids.add(row[4])
    for row in ai_rows:
        if row[6] is not None:
            context_offering_ids.add(row[6])
    for row in exam_ai_rows:
        if row[6] is not None:
            context_offering_ids.add(row[6])
    for row in exam_manual_rows:
        if row[4] is not None:
            context_offering_ids.add(row[4])
    for row in exam_release_rows:
        if row[3] is not None:
            context_offering_ids.add(row[3])
    for row in deadline_rows:
        if row[3] is not None:
            context_offering_ids.add(row[3])
    offering_map = offering_contexts(db, context_offering_ids)

    def offering_title(offering_id):
        info = offering_map.get(offering_id) if offering_id else None
        if not info:
            return None
        return info.get("offering_name") or info.get("offering_code")

    exp_groups: dict[tuple, dict] = {}
    for row in exp_all_rows:
        (
            sub, _record, _student_name, _student_no, lesson_id, lesson_title, lesson_due,
            module_id, module_name, module_due, course_id, course_title,
            review_requested, run_status, row_offering_id,
        ) = row
        status, _tone = experiment_display(
            sub, review_requested=review_requested, run_status=run_status,
        )
        if status not in ("pending_grading", "review_required"):
            continue
        key = (course_id, lesson_id, module_id, status, row_offering_id)
        bucket = exp_groups.setdefault(key, {
            "count": 0, "oldest": sub.submitted_at, "last": sub.submitted_at,
            "title": lesson_title or module_name,
            "due_at": lesson_due or module_due,
            "course_title": course_title,
        })
        bucket["count"] += 1
        if sub.submitted_at is not None and (
            bucket["oldest"] is None or sub.submitted_at < bucket["oldest"]
        ):
            bucket["oldest"] = sub.submitted_at
        if sub.submitted_at is not None and (
            bucket["last"] is None or sub.submitted_at > bucket["last"]
        ):
            bucket["last"] = sub.submitted_at
    for (course_id, lesson_id, module_id, status, group_offering), bucket in exp_groups.items():
        action = "待复核" if status == "review_required" else "待评分"
        entry_type = "lesson" if lesson_id is not None else "module"
        entry_id = lesson_id or module_id
        work_items.append(
            WorkItem(
                kind="experiment_review",
                id=lesson_id or module_id or course_id,
                title=f"{bucket['title']} · {bucket['count']} 份提交{action}",
                course_id=course_id or None,
                course_title=bucket["course_title"],
                detail=f"共 {bucket['count']} 份等待教师反馈",
                count=bucket["count"], status=status,
                due_at=bucket["due_at"],
                time_at=bucket["due_at"] or bucket["oldest"],
                urgency=_task_urgency(now, bucket["due_at"], bucket["oldest"]),
                route=_exp_entry_route(lesson_id, module_id, course_id, status),
                task_type="experiment", status_group=status, total=bucket["count"],
                filter={
                    "kind": "experiment", "status": status, "course_id": course_id,
                    "entry_type": entry_type, "entry_id": entry_id,
                    "offering_id": group_offering,
                },
                offering_id=group_offering,
                offering_title=offering_title(group_offering),
            )
        )

    assign_groups: dict[int, dict] = {}
    for sub, assignment, _question_title, course_id, course_title, row_offering_id in assignment_pending_rows:
        bucket = assign_groups.setdefault(assignment.id, {
            "count": 0, "oldest": sub.created_at, "title": assignment.title,
            "due_at": assignment.due_at, "course_id": course_id,
            "course_title": course_title, "offering_ids": set(),
        })
        bucket["count"] += 1
        if row_offering_id is not None:
            bucket["offering_ids"].add(row_offering_id)
        if sub.created_at is not None and (
            bucket["oldest"] is None or sub.created_at < bucket["oldest"]
        ):
            bucket["oldest"] = sub.created_at
    for assignment_id, bucket in assign_groups.items():
        group_offering = next(iter(bucket["offering_ids"])) if len(bucket["offering_ids"]) == 1 else None
        work_items.append(
            WorkItem(
                kind="assignment_grading",
                id=assignment_id,
                title=f"{bucket['title']} · {bucket['count']} 份提交待评分",
                course_id=bucket["course_id"],
                course_title=bucket["course_title"],
                detail=f"{bucket['count']} 份提交仍在判题队列",
                count=bucket["count"], status="pending_grading",
                due_at=bucket["due_at"],
                time_at=bucket["due_at"] or bucket["oldest"],
                urgency=_task_urgency(now, bucket["due_at"], bucket["oldest"]),
                route=f"/teacher/submissions/unified?kind=assignment&entry_id={assignment_id}&status=pending_grading",
                task_type="assignment", status_group="pending_grading", total=bucket["count"],
                filter={
                    "kind": "assignment", "status": "pending_grading",
                    "course_id": bucket["course_id"], "entry_id": assignment_id,
                    "entry_type": None, "offering_id": group_offering,
                },
                offering_id=group_offering,
                offering_title=offering_title(group_offering),
            )
        )

    manual_groups: dict[tuple[int, int | None], dict] = {}
    for sub, assignment, course_id, course_title, row_offering_id in assignment_manual_rows:
        key = (assignment.id, row_offering_id)
        bucket = manual_groups.setdefault(key, {
            "count": 0, "oldest": sub.created_at, "title": assignment.title,
            "due_at": assignment.due_at, "course_id": course_id,
            "course_title": course_title,
        })
        bucket["count"] += 1
        if sub.created_at is not None and (
            bucket["oldest"] is None or sub.created_at < bucket["oldest"]
        ):
            bucket["oldest"] = sub.created_at
    for (assignment_id, group_offering), bucket in manual_groups.items():
        route = (
            "/teacher/submissions/unified?"
            f"kind=assignment&status=review_required&review_kind=manual"
            f"&entry_id={assignment_id}&course_id={bucket['course_id']}"
        )
        if group_offering is not None:
            route += f"&offering_id={group_offering}"
        work_items.append(
            WorkItem(
                kind="assignment_manual_review",
                id=assignment_id,
                title=f"{bucket['title']} · {bucket['count']} 份待人工评定",
                course_id=bucket["course_id"],
                course_title=bucket["course_title"],
                detail=f"{bucket['count']} 份提交等待教师人工评定",
                count=bucket["count"], status="review_required",
                pending_text=f"{bucket['count']} 份待人工评定",
                due_at=bucket["due_at"],
                time_at=bucket["due_at"] or bucket["oldest"],
                urgency=_task_urgency(now, bucket["due_at"], bucket["oldest"]),
                route=route,
                task_type="assignment", status_group="review_required", total=bucket["count"],
                filter={
                    "target": "unified", "kind": "assignment", "status": "review_required",
                    "review_kind": "manual", "course_id": bucket["course_id"],
                    "entry_id": assignment_id, "entry_type": None, "offering_id": group_offering,
                },
                offering_id=group_offering,
                offering_title=offering_title(group_offering),
            )
        )

    ai_groups: dict[tuple, dict] = {}
    for cg, sub, assignment, course_id, course_title, _student_name, row_offering_id in ai_rows:
        key = ("assignment", assignment.id)
        bucket = ai_groups.setdefault(key, {
            "id": cg.id, "oldest": cg.finished_at, "title": assignment.title,
            "course_id": course_id, "course_title": course_title,
            "target_id": assignment.id, "offering_ids": set(), "records": set(),
        })
        bucket["records"].add(("submission", sub.id))
        if row_offering_id is not None:
            bucket["offering_ids"].add(row_offering_id)
        if cg.finished_at is not None and (
            bucket["oldest"] is None or cg.finished_at < bucket["oldest"]
        ):
            bucket["oldest"] = cg.finished_at
    for (
        cg, _answer, exam, course_id, course_title, _student_name, row_offering_id,
        exam_submission_id,
    ) in exam_ai_rows:
        key = ("exam", exam.id)
        bucket = ai_groups.setdefault(key, {
            "id": cg.id, "oldest": cg.finished_at, "title": exam.title,
            "course_id": course_id, "course_title": course_title,
            "target_id": exam.id, "offering_ids": set(), "records": set(),
        })
        bucket["records"].add(("exam_submission", exam_submission_id))
        if row_offering_id is not None:
            bucket["offering_ids"].add(row_offering_id)
        if cg.finished_at is not None and (
            bucket["oldest"] is None or cg.finished_at < bucket["oldest"]
        ):
            bucket["oldest"] = cg.finished_at
    for (ai_kind, _target_id), bucket in ai_groups.items():
        ai_count = len(bucket["records"])
        group_offering = next(iter(bucket["offering_ids"])) if len(bucket["offering_ids"]) == 1 else None
        work_items.append(
            WorkItem(
                kind="ai_review",
                id=bucket["id"],
                title=f"AI 评分待复核 · {ai_count} 份",
                course_id=bucket["course_id"],
                course_title=bucket["course_title"],
                detail=f"{bucket['title']} · 模型已给出建议分",
                count=ai_count, status="review_required",
                time_at=bucket["oldest"],
                urgency=_task_urgency(now, None, bucket["oldest"]),
                route=f"/teacher/ai-grading?kind={ai_kind}&entry_id={_target_id}",
                task_type=ai_kind, status_group="review_required", total=ai_count,
                filter={
                    "target": "ai_grading", "kind": ai_kind, "status": "review_required",
                    "course_id": bucket["course_id"], "entry_id": bucket["target_id"],
                    "entry_type": None, "offering_id": group_offering,
                },
                offering_id=group_offering,
                offering_title=offering_title(group_offering),
            )
        )

    exam_manual_groups: dict[tuple[int, int | None], dict] = {}
    for sub, exam, course_id, course_title, row_offering_id in exam_manual_rows:
        key = (exam.id, row_offering_id)
        event_time = sub.review_required_at or sub.submitted_at
        bucket = exam_manual_groups.setdefault(key, {
            "count": 0, "oldest": event_time, "title": exam.title,
            "course_id": course_id, "course_title": course_title,
        })
        bucket["count"] += 1
        if event_time is not None and (
            bucket["oldest"] is None or event_time < bucket["oldest"]
        ):
            bucket["oldest"] = event_time
    for (exam_id, group_offering), bucket in exam_manual_groups.items():
        route = (
            "/teacher/submissions/unified?"
            f"kind=exam&status=review_required&entry_id={exam_id}&course_id={bucket['course_id']}"
        )
        if group_offering is not None:
            route += f"&offering_id={group_offering}"
        work_items.append(
            WorkItem(
                kind="exam_manual_review",
                id=exam_id,
                title=f"{bucket['title']} · {bucket['count']} 份待人工复核",
                course_id=bucket["course_id"],
                course_title=bucket["course_title"],
                detail=f"{bucket['count']} 份考试答卷需教师人工复核",
                count=bucket["count"], status="review_required",
                pending_text=f"{bucket['count']} 份待人工复核",
                due_at=None,
                time_at=bucket["oldest"],
                urgency=_task_urgency(now, None, bucket["oldest"]),
                route=route,
                task_type="exam", status_group="review_required", total=bucket["count"],
                filter={
                    "target": "unified", "kind": "exam", "status": "review_required",
                    "course_id": bucket["course_id"], "entry_id": exam_id,
                    "entry_type": None, "offering_id": group_offering,
                },
                offering_id=group_offering,
                offering_title=offering_title(group_offering),
            )
        )

    for exam, course_id, course_title, row_offering_id in exam_release_rows:
        work_items.append(
            WorkItem(
                kind="exam_release",
                id=exam.id,
                title=f"{exam.title} · 待发布成绩",
                course_id=course_id, course_title=course_title,
                detail="已结束作答，核对评分后发布讲评",
                count=None, status="pending_release",
                time_at=exam.end_at,
                urgency=_task_urgency(now, exam.end_at, exam.end_at),
                route=f"/teacher/exams/{exam.id}/grades",
                task_type="exam", status_group="pending_release", total=1,
                filter={
                    "kind": "exam", "status": "pending_release", "course_id": course_id,
                    "entry_id": exam.id, "entry_type": None, "offering_id": row_offering_id,
                },
                offering_id=row_offering_id, offering_title=offering_title(row_offering_id),
            )
        )

    deadline_stats = _deadline_stats_batch(db, [row[0] for row in deadline_rows])
    for assignment, course_id, course_title, row_offering_id in deadline_rows:
        submitted, expected = deadline_stats[assignment.id]
        if expected > 0 and submitted >= expected:
            continue
        work_items.append(
            WorkItem(
                kind="deadline", id=assignment.id, title=assignment.title,
                course_id=course_id, course_title=course_title,
                detail=f"{submitted}/{expected} 已提交", time_at=assignment.due_at,
                urgency=_urgency(_hours_until(now, assignment.due_at)),
                route=f"/teacher/assignments/{assignment.id}/edit",
                task_type="assignment", status_group="deadline", total=None,
                filter={
                    "kind": "assignment", "status": "deadline", "course_id": course_id,
                    "entry_id": assignment.id, "entry_type": None,
                    "offering_id": row_offering_id,
                },
                offering_id=row_offering_id, offering_title=offering_title(row_offering_id),
            )
        )
    work_items.sort(
        key=lambda w: (_URGENCY_RANK[w.urgency], _asc_sort_key(w.time_at))
    )
    work_items_total = len(work_items)
    return work_items[:PRIORITY_CAP], work_items_total, deadline_stats


def build_teacher_notification_sources(
    db: Session, user: User, now: datetime | None = None,
) -> tuple[list[WorkItem], list]:
    """Lightweight notification inputs for teachers: only work_items + visible announcements.

    Avoids computing full teacher dashboard panels (course health, enrolled student
    counts, recent experiments, recent submissions, and KPI breakdowns).
    """
    now = now or datetime.now(timezone.utc)
    scoped_offering_ids = _resolve_teacher_scope(db, user)
    owned_ids = list(
        db.scalars(
            select(distinct(CourseOffering.course_id)).where(
                CourseOffering.id.in_(scoped_offering_ids) if scoped_offering_ids else False,
            )
        ).all()
    )
    work_items: list[WorkItem] = []
    if owned_ids:
        exp_all_rows = _teacher_pending_experiment_rows(db, owned_ids, scoped_offering_ids)
        ai_rows, exam_ai_rows = _teacher_pending_ai_rows(db, owned_ids, scoped_offering_ids)
        exam_manual_rows = _teacher_exam_manual_review_rows(db, owned_ids, scoped_offering_ids)
        assignment_pending_rows = _teacher_pending_assignment_rows(db, owned_ids, scoped_offering_ids)
        assignment_manual_rows = _teacher_manual_review_rows(db, owned_ids, scoped_offering_ids)
        exam_release_rows = _teacher_pending_exam_release_rows(db, owned_ids, now, scoped_offering_ids)
        deadline_rows = db.execute(
            select(Assignment, Course.id, Course.title, Assignment.offering_id)
            .options(load_only(Assignment.id, Assignment.title, Assignment.due_at, Assignment.course_id, Assignment.offering_id))
            .join(Course, Course.id == Assignment.course_id)
            .where(
                Assignment.course_id.in_(owned_ids),
                Assignment.offering_id.in_(scoped_offering_ids) if scoped_offering_ids else False,
                Assignment.status == "published",
                Assignment.due_at > now,
                Assignment.due_at <= now + timedelta(hours=DEADLINE_WINDOW_HOURS),
            )
            .order_by(Assignment.due_at)
        ).all()
        work_items, _, _ = _assemble_teacher_work_items(
            db,
            now,
            exp_all_rows=exp_all_rows,
            assignment_pending_rows=assignment_pending_rows,
            assignment_manual_rows=assignment_manual_rows,
            ai_rows=ai_rows,
            exam_ai_rows=exam_ai_rows,
            exam_manual_rows=exam_manual_rows,
            exam_release_rows=exam_release_rows,
            deadline_rows=deadline_rows,
        )
    announcements = list_visible_announcements(
        db, user, now, limit=PRIORITY_CAP, offering_ids=scoped_offering_ids,
    )
    return work_items, announcements


def build_teacher_dashboard(
    db: Session, user: User, now: datetime | None = None, *,
    scope_term=None, scope_course=None, scope_offering=None,
):
    now = now or datetime.now(timezone.utc)
    summary = TeacherSummary()
    work_items: list[WorkItem] = []
    course_health: list[CourseHealth] = []
    activity: list[TeacherActivity] = []
    recent_submissions: list[RecentSubmission] = []
    managed: list[ManagedCourse] = []
    bucket_counts: dict[str, int] = {
        EXPERIMENT_PENDING: 0, EXPERIMENT_REVIEW: 0, ASSIGNMENT_PENDING: 0,
        ASSIGNMENT_MANUAL_REVIEW: 0, ASSIGNMENT_AI_REVIEW: 0,
        EXAM_MANUAL_REVIEW: 0, EXAM_AI_REVIEW: 0, "overlap": 0,
    }
    work_items_total = 0
    scoped_offering_ids = _resolve_teacher_scope(
        db, user, term_id=scope_term, course_id=scope_course, offering_id=scope_offering,
    )
    courses = (
        db.scalars(
            select(Course).where(Course.id.in_(
                select(CourseOffering.course_id).where(
                    CourseOffering.id.in_(scoped_offering_ids) if scoped_offering_ids else False,
                )
            )).order_by(Course.title)
        ).all()
    )
    owned_ids = [course.id for course in courses]
    summary.course_count = len(courses)
    summary.active_course_count = sum(
        1 for course in courses if course.status == "published"
    )
    managed = [ManagedCourse(id=course.id, title=course.title) for course in courses]

    if owned_ids:
        summary.student_count = (
            db.scalar(
                select(func.count(distinct(OfferingEnrollment.student_id)))
                .join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)
                .where(
                    CourseOffering.course_id.in_(owned_ids),
                    CourseOffering.id.in_(scoped_offering_ids) if scoped_offering_ids else False,
                    active_course_roster_predicate(user),
                )
            )
            or 0
        )

        exp_all_rows = _teacher_pending_experiment_rows(db, owned_ids, scoped_offering_ids)
        pending_exp_rows, review_exp_rows = [], []
        for row in exp_all_rows:
            sub, _record = row[0], row[1]
            review_requested, run_status = row[12], row[13]
            status, _tone = experiment_display(
                sub, review_requested=review_requested, run_status=run_status,
            )
            if status == "review_required":
                review_exp_rows.append(row)
            elif status == "pending_grading":
                pending_exp_rows.append(row)
        ai_rows, exam_ai_rows = _teacher_pending_ai_rows(db, owned_ids, scoped_offering_ids)
        exam_manual_rows = _teacher_exam_manual_review_rows(db, owned_ids, scoped_offering_ids)
        assignment_pending_rows = _teacher_pending_assignment_rows(db, owned_ids, scoped_offering_ids)
        assignment_manual_rows = _teacher_manual_review_rows(db, owned_ids, scoped_offering_ids)
        exam_release_rows = _teacher_pending_exam_release_rows(
            db, owned_ids, now, scoped_offering_ids,
        )

        # 业务记录键：实验提交/作业提交/考试提交分别去重；同一作业提交既在判题队列
        # 又挂着正式 AI 待复核时只计一次，并单独给出 overlap。
        pending_keys = {("experiment", row[0].id) for row in pending_exp_rows}
        pending_keys.update(("submission", row[0].id) for row in assignment_pending_rows)
        review_keys = {("experiment", row[0].id) for row in review_exp_rows}
        review_keys.update(("submission", cg.submission_id or sub.id) for cg, sub, *_ in ai_rows)
        review_keys.update(("submission", sub.id) for sub, *_ in assignment_manual_rows)
        exam_review_submissions = {row[7] for row in exam_ai_rows if row[7] is not None}
        review_keys.update(("exam_submission", ident) for ident in exam_review_submissions)
        review_keys.update(("exam_submission", sub.id) for sub, *_ in exam_manual_rows)
        overlap_keys = pending_keys & review_keys

        bucket_counts = {
            EXPERIMENT_PENDING: len(pending_exp_rows),
            EXPERIMENT_REVIEW: len(review_exp_rows),
            ASSIGNMENT_PENDING: len(assignment_pending_rows),
            ASSIGNMENT_MANUAL_REVIEW: len(assignment_manual_rows),
            ASSIGNMENT_AI_REVIEW: len(ai_rows),
            EXAM_MANUAL_REVIEW: len(exam_manual_rows),
            EXAM_AI_REVIEW: len(exam_review_submissions),
            "overlap": len(overlap_keys),
        }
        pending_grading, pending_review, overlap_count, pending_total = _pending_totals(bucket_counts)
        summary.pending_grading_count = pending_grading
        summary.pending_review_count = pending_review
        summary.pending_overlap_count = overlap_count
        summary.pending_total_count = pending_total
        summary.pending_release_count = len(exam_release_rows)

        # ── 7 天内截止的作业（urgency 分级仍按 24/72 小时）──
        deadline_rows = db.execute(
            select(Assignment, Course.id, Course.title, Assignment.offering_id)
            .options(load_only(Assignment.id, Assignment.title, Assignment.due_at, Assignment.course_id, Assignment.offering_id))
            .join(Course, Course.id == Assignment.course_id)
            .where(
                Assignment.course_id.in_(owned_ids),
                Assignment.offering_id.in_(scoped_offering_ids) if scoped_offering_ids else False,
                Assignment.status == "published",
                Assignment.due_at > now,
                Assignment.due_at <= now + timedelta(hours=DEADLINE_WINDOW_HOURS),
            )
            .order_by(Assignment.due_at)
        ).all()
        summary.upcoming_deadline_count = len(deadline_rows)

        work_items, work_items_total, deadline_stats = _assemble_teacher_work_items(
            db,
            now,
            exp_all_rows=exp_all_rows,
            assignment_pending_rows=assignment_pending_rows,
            assignment_manual_rows=assignment_manual_rows,
            ai_rows=ai_rows,
            exam_ai_rows=exam_ai_rows,
            exam_manual_rows=exam_manual_rows,
            exam_release_rows=exam_release_rows,
            deadline_rows=deadline_rows,
        )

        # ── 课程概览：按课程聚合待复核（仅复核类）与截止数 ──
        exp_by_course: dict[int, int] = {}
        ai_by_course: dict[int, int] = {}
        manual_by_course: dict[int, int] = {}
        exam_submissions_by_course: dict[int, set] = {}
        for row in review_exp_rows:
            course_id = row[10]
            exp_by_course[course_id] = exp_by_course.get(course_id, 0) + 1
        for _cg, _s, _a, course_id, _ct, _n, _oid in ai_rows:
            ai_by_course[course_id] = ai_by_course.get(course_id, 0) + 1
        for _sub, _assignment, course_id, _ct, _oid in assignment_manual_rows:
            manual_by_course[course_id] = manual_by_course.get(course_id, 0) + 1
        for _sub, _exam, course_id, _ct, _oid in exam_manual_rows:
            manual_by_course[course_id] = manual_by_course.get(course_id, 0) + 1
        for _cg, _ans, _e, course_id, _ct, _uname, _oid, exam_submission_id in exam_ai_rows:
            exam_submissions_by_course.setdefault(course_id, set()).add(exam_submission_id)
        for course_id, ids in exam_submissions_by_course.items():
            ai_by_course[course_id] = ai_by_course.get(course_id, 0) + len(ids)
        deadline_by_course: dict[int, list] = {}
        for row in deadline_rows:
            deadline_by_course.setdefault(row[1], []).append(row[0])

        # 批量统计所有课程的选课学生数（一次查询）
        enrolled_counts = dict(
            db.execute(
                select(CourseOffering.course_id, func.count(distinct(OfferingEnrollment.student_id)))
                .join(OfferingEnrollment, OfferingEnrollment.offering_id == CourseOffering.id)
                .where(
                    CourseOffering.course_id.in_(owned_ids),
                    CourseOffering.id.in_(scoped_offering_ids) if scoped_offering_ids else False,
                    active_course_roster_predicate(user),
                )
                .group_by(CourseOffering.course_id)
            ).all()
        )

        for course in courses:
            cid = course.id
            deadline_list = deadline_by_course.get(cid, [])
            at_risk_submitted = sum(deadline_stats[a.id][0] for a in deadline_list)
            at_risk_expected = sum(deadline_stats[a.id][1] for a in deadline_list)
            course_health.append(
                CourseHealth(
                    course_id=cid, title=course.title,
                    student_count=enrolled_counts.get(cid, 0),
                    pending_review_count=exp_by_course.get(cid, 0)
                    + ai_by_course.get(cid, 0) + manual_by_course.get(cid, 0),
                    upcoming_deadline_count=len(deadline_list),
                    at_risk_submitted_count=at_risk_submitted,
                    at_risk_expected_count=at_risk_expected,
                    route=f"/teacher/courses/{cid}/manage",
                )
            )
        course_health.sort(
            key=lambda h: (
                h.upcoming_deadline_count == 0,
                -h.upcoming_deadline_count,
                -h.pending_review_count,
                h.title,
            )
        )

        # ── 最近动态：真实实验提交（兼容旧客户端） ──
        activity_rows = _teacher_recent_experiments(db, owned_ids, scoped_offering_ids)
        for row in activity_rows[:ACTIVITY_CAP]:
            sub, student_name, _no, item_title, _cid, course_title = row[:6]
            activity.append(
                TeacherActivity(
                    kind="experiment_submission", id=sub.id,
                    title=f"{student_name} 提交了{item_title}",
                    course_title=course_title, actor_name=student_name,
                    happened_at=sub.submitted_at, route=f"/teacher/submissions/{sub.id}",
                )
            )

        # ── 最近提交表格（混合实验/作业/考试，含来源/环境/规则） ──
        recent_submissions = _teacher_recent_submissions(
            db, owned_ids, activity_rows, scoped_offering_ids,
        )

    announcements = list_visible_announcements(
        db, user, now, limit=PRIORITY_CAP, offering_ids=scoped_offering_ids,
    )
    summary.unread_announcement_count = unread_announcement_count(
        db, user, now, offering_ids=scoped_offering_ids,
    )
    breakdown = _pending_breakdown(bucket_counts, offering_id=scope_offering)
    dashboard_counts = TeacherDashboardCounts(
        pending_grading_count=summary.pending_grading_count,
        pending_review_count=summary.pending_review_count,
        pending_total_count=summary.pending_total_count,
        pending_overlap_count=summary.pending_overlap_count,
        upcoming_deadline_count=summary.upcoming_deadline_count,
        pending_release_count=summary.pending_release_count,
        unread_announcement_count=summary.unread_announcement_count,
        pending_breakdown=breakdown,
    )
    return TeacherDashboardRead(
        summary=summary, work_items=work_items, counts=dashboard_counts,
        pending_breakdown=breakdown, work_items_total=work_items_total,
        work_items_truncated=work_items_total > len(work_items),
        course_health=course_health, recent_activity=activity,
        recent_submissions=recent_submissions, managed_courses=managed,
        announcements=announcements,
    )
