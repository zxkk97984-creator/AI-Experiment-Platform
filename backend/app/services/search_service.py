"""全局搜索服务——按角色收敛可见范围，统一返回课程/作业/考试/学生/提交摘要。"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Assignment, Chapter, Course, Exam, ExperimentModule,
    ExperimentRecord, ExperimentSubmission, JudgeQuestion, Lesson, Submission, TeachingClass, User,
)
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.schemas.search import SearchResultItem, SearchResponse
from app.services.course_access_service import student_visible_course_predicate
from app.services.offering_service import teacher_course_condition
from app.services.audience_service import assignment_visible_condition, exam_visible_condition
from app.services.grading_source_service import offering_contexts

SEARCH_LIMIT = 6


def _like(q: str) -> str:
    return f"%{q}%"


def _text_search(column, q: str, like: str, mysql: bool):
    """MySQL 走 ngram 全文索引；SQLite 测试库保持 LIKE 语义。"""
    if not mysql:
        return column.ilike(like)
    # 自然语言模式避免用户输入被当作布尔运算符解析。
    return column.match(q, mysql_boolean_mode=False, mysql_natural_language=True)


def _prefix_search(column, q: str, mysql: bool):
    pattern = f"{q}%"
    return column.like(pattern) if mysql else column.ilike(pattern)


def _teacher_prefix(user: User) -> str:
    return "/admin" if user.role == "admin" else "/teacher"


def search_all(db: Session, user: User, q: str) -> SearchResponse:
    q = (q or "").strip()
    # 与接口 min_length=2 对齐，同时拦住仅由空白组成的输入。
    if len(q) < 2:
        return SearchResponse()
    like = _like(q)
    mysql = db.get_bind().dialect.name == "mysql"
    response = SearchResponse()

    # ── 课程 ──
    course_stmt = select(Course).order_by(Course.title).limit(SEARCH_LIMIT)
    if user.role == "teacher":
        course_stmt = select(Course).where(teacher_course_condition(user.id)).order_by(Course.title).limit(SEARCH_LIMIT)
    elif user.role == "student":
        course_stmt = (
            select(Course)
            .where(student_visible_course_predicate(user.id))
            .order_by(Course.title)
            .limit(SEARCH_LIMIT)
        )
    elif user.role != "admin":
        course_stmt = select(Course).where(Course.id == -1).limit(1)
    course_stmt = course_stmt.where(or_(
        _text_search(Course.title, q, like, mysql),
        _prefix_search(Course.code, q, mysql),
    ))
    for course in db.scalars(course_stmt).all():
        route = (
            f"{_teacher_prefix(user)}/courses/{course.id}/manage"
            if user.role in ("teacher", "admin")
            else f"/student/courses/{course.id}"
        )
        response.courses.append(SearchResultItem(
            id=course.id, title=course.title,
            subtitle=course.code or "课程", route=route,
            kind="course", status=course.status, course_id=course.id,
            course_title=course.title, course_code=course.code,
        ))

    # 教师/管理员可查自己课程范围内的作业
    if user.role in ("teacher", "admin"):
        assignment_stmt = (
            select(Assignment, Course.title, Course.code)
            .join(Course, Course.id == Assignment.course_id)
            .where(_text_search(Assignment.title, q, like, mysql))
            .order_by(Assignment.updated_at.desc())
            .limit(SEARCH_LIMIT)
        )
        if user.role == "teacher":
            assignment_stmt = assignment_stmt.where(teacher_course_condition(user.id))
        for assignment, course_title, course_code in db.execute(assignment_stmt).all():
            response.assignments.append(SearchResultItem(
                id=assignment.id, title=assignment.title, subtitle=course_title,
                route=f"{_teacher_prefix(user)}/assignments/{assignment.id}/edit",
                kind="assignment", status=assignment.status,
                course_id=assignment.course_id, course_title=course_title, course_code=course_code,
                offering_id=assignment.offering_id,
            ))
        exam_stmt = (
            select(Exam, Course.title, Course.code)
            .join(Course, Course.id == Exam.course_id)
            .where(_text_search(Exam.title, q, like, mysql))
            .order_by(Exam.updated_at.desc())
            .limit(SEARCH_LIMIT)
        )
        if user.role == "teacher":
            exam_stmt = exam_stmt.where(teacher_course_condition(user.id))
        for exam, course_title, course_code in db.execute(exam_stmt).all():
            response.exams.append(SearchResultItem(
                id=exam.id, title=exam.title, subtitle=course_title,
                route=f"{_teacher_prefix(user)}/exams/{exam.id}/grades",
                kind="exam", status=exam.status,
                course_id=exam.course_id, course_title=course_title, course_code=course_code,
                offering_id=exam.offering_id,
            ))

    if user.role == "student":
        assignment_stmt = (
            select(Assignment, Course.title, Course.code)
            .join(Course, Course.id == Assignment.course_id)
            .where(
                Course.status == "published",
                assignment_visible_condition(user.id),
                _text_search(Assignment.title, q, like, mysql),
            )
            .order_by(Assignment.published_at.desc())
            .limit(SEARCH_LIMIT)
        )
        for assignment, course_title, course_code in db.execute(assignment_stmt).all():
            response.assignments.append(SearchResultItem(
                id=assignment.id, title=assignment.title, subtitle=course_title,
                route=f"/student/assignments/{assignment.id}",
                kind="assignment", status=assignment.status,
                course_id=assignment.course_id, course_title=course_title, course_code=course_code,
                offering_id=assignment.offering_id,
            ))
        exam_stmt = (
            select(Exam, Course.title, Course.code)
            .join(Course, Course.id == Exam.course_id)
            .where(
                Course.status == "published",
                exam_visible_condition(user.id),
                _text_search(Exam.title, q, like, mysql),
            )
            .order_by(Exam.start_at.desc())
            .limit(SEARCH_LIMIT)
        )
        for exam, course_title, course_code in db.execute(exam_stmt).all():
            response.exams.append(SearchResultItem(
                id=exam.id, title=exam.title, subtitle=course_title,
                route=f"/student/exams/{exam.id}",
                kind="exam", status=exam.status,
                course_id=exam.course_id, course_title=course_title, course_code=course_code,
                offering_id=exam.offering_id,
            ))

    # ── 学生：教师只查自己课程在册学生；学生不查其他学生 ──
    if user.role in ("teacher", "admin"):
        # One enrolled learner can appear in many courses. Pick an in-scope
        # active class first, then the newest archived class, before limiting.
        student_stmt = (
            select(
                User.id, User.real_name, User.username, User.student_no,
                Course.id.label("course_id"), Course.title.label("course_title"),
                Course.code.label("course_code"), CourseOffering.id.label("offering_id"),
                CourseOffering.code.label("offering_code"), CourseOffering.name.label("offering_name"),
                CourseOffering.status.label("offering_status"),
                TeachingClass.code.label("class_code"),
                func.coalesce(TeachingClass.name, CourseOffering.name, CourseOffering.code).label("class_name"),
                func.row_number().over(
                    partition_by=User.id,
                    order_by=((CourseOffering.status == "active").desc(), CourseOffering.id.desc()),
                ).label("position"),
            )
            .select_from(User)
            .join(OfferingEnrollment, OfferingEnrollment.student_id == User.id)
            .join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)
            .join(Course, Course.id == CourseOffering.course_id)
            .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
            .where(
                User.role == "student",
                OfferingEnrollment.status == "active",
                CourseOffering.status.in_(["active", "archived"]),
                or_(
                    _text_search(User.real_name, q, like, mysql),
                    _prefix_search(User.username, q, mysql),
                    _prefix_search(User.student_no, q, mysql),
                ),
            )
        )
        if user.role == "teacher":
            student_stmt = student_stmt.where(CourseOffering.teacher_id == user.id)
        ranked = student_stmt.subquery()
        students = (select(ranked).where(ranked.c.position == 1)
                    .order_by(ranked.c.real_name, ranked.c.id).limit(SEARCH_LIMIT))
        for student in db.execute(students):
            route = (f"/admin/users/{student.id}/edit" if user.role == "admin" else
                     f"/teacher/classes?offering_id={student.offering_id}&student_id={student.id}")
            response.students.append(SearchResultItem(
                id=student.id, title=student.real_name or student.username,
                subtitle=student.student_no or student.username,
                route=route, meta=" · ".join(filter(None, [student.course_title, student.class_name])),
                kind="student", status=student.offering_status,
                course_id=student.course_id, course_title=student.course_title,
                course_code=student.course_code, offering_id=student.offering_id,
                offering_code=student.offering_code, offering_name=student.offering_name,
                class_name=student.class_name, class_code=student.class_code,
            ))

    # ── 提交：按角色范围查实验与作业提交 ──
    if user.role in ("teacher", "admin"):
        course_ids = []
        if user.role == "teacher":
            course_ids = list(db.scalars(select(Course.id).where(teacher_course_condition(user.id))).all())
        exp_stmt = (
            select(
                ExperimentSubmission, User.real_name, User.student_no, Course.id, Course.title,
                Course.code, ExperimentRecord.offering_id,
            )
            .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
            .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
            .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
            .outerjoin(Chapter, Chapter.id == Lesson.chapter_id)
            .outerjoin(Course, Course.id == func.coalesce(Chapter.course_id, select(CourseOffering.course_id).where(CourseOffering.id == ExperimentRecord.offering_id).correlate(ExperimentRecord).scalar_subquery()))
            .join(User, User.id == ExperimentRecord.student_id)
            .where(
                or_(
                    _text_search(User.real_name, q, like, mysql),
                    _prefix_search(User.student_no, q, mysql),
                )
            )
            .order_by(ExperimentSubmission.submitted_at.desc())
            .limit(SEARCH_LIMIT)
        )
        assign_stmt = (
            select(
                Submission, User.real_name, User.student_no, Course.id, Course.title,
                Course.code, Assignment.offering_id,
            )
            .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
            .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
            .join(Course, Course.id == Assignment.course_id)
            .join(User, User.id == Submission.student_id)
            .where(or_(
                _text_search(User.real_name, q, like, mysql),
                _prefix_search(User.student_no, q, mysql),
            ))
            .order_by(Submission.created_at.desc())
            .limit(SEARCH_LIMIT)
        )
        if user.role == "teacher":
            exp_stmt = exp_stmt.where(Course.id.in_(course_ids))
            assign_stmt = assign_stmt.where(Course.id.in_(course_ids))
        for sub, name, student_no, course_id, course_title, course_code, offering_id in db.execute(exp_stmt).all():
            response.submissions.append(SearchResultItem(
                id=sub.id, title=f"{name or '学生'} 的实验提交",
                subtitle=f"{student_no or ''} · {course_title or '独立实验'}",
                route=f"{_teacher_prefix(user)}/submissions/{sub.id}",
                kind="submission", status="graded" if sub.score is not None else "pending_grading",
                course_id=course_id, course_title=course_title, course_code=course_code,
                offering_id=offering_id,
            ))
        for sub, name, student_no, course_id, course_title, course_code, offering_id in db.execute(assign_stmt).all():
            if sub.status == "system_error" or sub.grading_status == "system_error":
                sub_status = "failed"
            elif sub.grading_status in ("pending", "queued", "running"):
                sub_status = "pending_grading"
            elif sub.score is not None:
                sub_status = "graded"
            else:
                sub_status = "pending_grading"
            response.submissions.append(SearchResultItem(
                id=sub.id, title=f"{name or '学生'} 的作业提交",
                subtitle=f"{student_no or ''} · {course_title or ''}",
                route=f"{_teacher_prefix(user)}/judge-submissions/{sub.id}",
                kind="submission", status=sub_status,
                course_id=course_id, course_title=course_title, course_code=course_code,
                offering_id=offering_id,
            ))

    if user.role == "student":
        # Match the current student's submission titles before truncating the
        # list. These queries deliberately project no source, outputs or scores.
        entry = func.coalesce(Lesson.title, ExperimentModule.name)
        exp_stmt = (
            select(
                ExperimentSubmission.id, entry, Course.id, Course.title, Course.code,
                ExperimentRecord.offering_id, ExperimentSubmission.score,
            )
            .join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id)
            .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
            .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
            .outerjoin(Chapter, Chapter.id == Lesson.chapter_id)
            .outerjoin(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id)
            .outerjoin(Course, Course.id == func.coalesce(CourseOffering.course_id, Chapter.course_id))
            .where(
                ExperimentRecord.student_id == user.id,
                or_(entry.icontains(q, autoescape=True), Course.title.icontains(q, autoescape=True)),
            )
            .order_by(ExperimentSubmission.submitted_at.desc(), ExperimentSubmission.id.desc())
            .limit(SEARCH_LIMIT)
        )
        assign_stmt = (
            select(
                Submission.id, JudgeQuestion.title, Assignment.title, Course.id, Course.title,
                Course.code, Assignment.offering_id, Submission.score, Submission.grading_status,
            )
            .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
            .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
            .join(Course, Course.id == Assignment.course_id)
            .where(
                Submission.student_id == user.id,
                or_(
                    JudgeQuestion.title.icontains(q, autoescape=True),
                    Assignment.title.icontains(q, autoescape=True),
                    Course.title.icontains(q, autoescape=True),
                ),
            )
            .order_by(Submission.created_at.desc(), Submission.id.desc())
            .limit(SEARCH_LIMIT)
        )
        for ident, title, course_id, course_title, course_code, offering_id, score in db.execute(exp_stmt):
            response.submissions.append(SearchResultItem(
                id=ident, title=title or "我的实验提交",
                subtitle=f"实验提交 #{ident} · {course_title or '独立实验'}",
                route=f"/student/history/experiment/{ident}",
                kind="submission", status="graded" if score is not None else "pending_grading",
                course_id=course_id, course_title=course_title, course_code=course_code,
                offering_id=offering_id,
            ))
        for ident, title, assignment_title, course_id, course_title, course_code, offering_id, score, grading_status in db.execute(assign_stmt):
            if grading_status in ("pending", "queued", "running"):
                sub_status = "pending_grading"
            elif score is not None:
                sub_status = "graded"
            elif grading_status == "system_error":
                sub_status = "failed"
            else:
                sub_status = "pending_grading"
            response.submissions.append(SearchResultItem(
                id=ident, title=title, subtitle=f"作业提交 #{ident} · {assignment_title}",
                route=f"/student/submissions/{ident}",
                kind="submission", status=sub_status,
                course_id=course_id, course_title=course_title, course_code=course_code,
                offering_id=offering_id,
            ))

    _enrich_offering_context(db, response)
    return response


def _enrich_offering_context(db: Session, response: SearchResponse) -> None:
    """为搜索结果补齐教学班/课程上下文；缺失不编造。"""
    from app.models import Course as CourseModel

    groups = (
        response.courses, response.assignments, response.exams,
        response.students, response.submissions,
    )
    items = [item for group in groups for item in group]
    offering_ids = {item.offering_id for item in items if item.offering_id is not None}
    contexts = offering_contexts(db, offering_ids)
    missing_course_ids = {
        item.course_id for item in items
        if item.course_id is not None and (item.course_code is None or item.course_title is None)
    }
    course_rows = {}
    if missing_course_ids:
        course_rows = {
            course.id: course
            for course in db.scalars(select(CourseModel).where(CourseModel.id.in_(missing_course_ids))).all()
        }
    for item in items:
        offering = contexts.get(item.offering_id) if item.offering_id is not None else None
        if offering:
            item.offering_code = item.offering_code or offering.get("offering_code")
            item.offering_name = item.offering_name or offering.get("offering_name")
            item.class_name = item.class_name or offering.get("class_name")
            item.class_code = item.class_code or offering.get("class_code")
            item.term_name = item.term_name or offering.get("term_name")
            if item.course_id is None:
                item.course_id = offering.get("course_id")
            if item.course_title is None:
                item.course_title = offering.get("course_title")
        course = course_rows.get(item.course_id) if item.course_id is not None else None
        if course is not None:
            if item.course_code is None:
                item.course_code = course.code
            if item.course_title is None:
                item.course_title = course.title
