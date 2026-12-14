"""教师成绩统计总览服务。"""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import Course, Exam, ExamSubmission, User
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services.course_access_service import active_course_roster_predicate
from app.services.offering_service import teacher_course_condition
from app.services.audience_service import effective_student_ids
from app.schemas.statistics import ExamStatisticsRead, TeacherGradeStatisticsRead
from app.services.exam_statistics_query import exam_score_percentage, frozen_exam_totals


def build_teacher_grade_statistics(db: Session, user: User) -> TeacherGradeStatisticsRead:
    courses = db.scalars(
        select(Course).where(teacher_course_condition(user.id)).order_by(Course.title)
    ).all()
    course_ids = [course.id for course in courses]
    result = TeacherGradeStatisticsRead(
        course_count=len(courses),
        active_course_count=sum(1 for course in courses if course.status == "published"),
    )
    if not course_ids:
        return result

    result.student_count = (
        db.scalar(
            select(func.count(func.distinct(OfferingEnrollment.student_id)))
            .join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)
            .where(CourseOffering.course_id.in_(course_ids), active_course_roster_predicate(user))
        )
        or 0
    )

    exam_rows = db.execute(
        select(Exam, Course.title)
        .join(Course, Course.id == Exam.course_id)
        .where(Exam.course_id.in_(course_ids))
        .order_by(Exam.start_at.desc(), Exam.id.desc())
    ).all()
    result.exam_count = len(exam_rows)

    totals = frozen_exam_totals(db, exam_ids=[exam.id for exam, _title in exam_rows])
    percentage = exam_score_percentage(totals)
    aggregates = db.execute(
        select(
            ExamSubmission.exam_id,
            func.count().label("attempt_count"),
            func.count(ExamSubmission.score).label("graded_count"),
            func.sum(ExamSubmission.score).label("score_sum"),
            func.count(percentage).label("classified_count"),
            func.sum(percentage).label("percentage_sum"),
            func.sum(case((percentage >= 60, 1), else_=0)).label("pass_count"),
        )
        .outerjoin(totals, totals.c.submission_id == ExamSubmission.id)
        .where(ExamSubmission.exam_id.in_([exam.id for exam, _title in exam_rows]))
        .group_by(ExamSubmission.exam_id)
    ).mappings().all() if exam_rows else []
    by_exam = {row["exam_id"]: row for row in aggregates}
    score_sum = percentage_sum = 0.0
    for exam, course_title in exam_rows:
        row = by_exam.get(exam.id, {})
        graded_count = row.get("graded_count", 0)
        classified_count = row.get("classified_count", 0)
        pass_count = int(row.get("pass_count", 0) or 0)
        audience_ids = effective_student_ids(
            db, task_type="exam", task_id=exam.id, course=exam.course,
        )
        expected = max(len(audience_ids), row.get("attempt_count", 0))
        exam_score_sum = row.get("score_sum", 0) or 0
        exam_percentage_sum = row.get("percentage_sum", 0) or 0
        result.exams.append(
            ExamStatisticsRead(
                id=exam.id, title=exam.title, course_id=exam.course_id,
                course_title=course_title, status=exam.status,
                review_released=exam.review_released_at is not None,
                expected_count=expected, graded_count=graded_count,
                average_score=round(exam_score_sum / graded_count, 1) if graded_count else None,
                average_percentage=round(exam_percentage_sum / classified_count, 1) if classified_count else None,
                classified_count=classified_count,
                unclassified_count=graded_count - classified_count,
                pass_count=pass_count,
                pass_rate=round(pass_count * 100 / classified_count, 1) if classified_count else 0,
                route=f"/teacher/exams/{exam.id}/grades",
            )
        )
        result.graded_count += graded_count
        result.classified_count += classified_count
        result.unclassified_count += graded_count - classified_count
        result.pass_count += pass_count
        score_sum += exam_score_sum
        percentage_sum += exam_percentage_sum
    result.average_score = round(score_sum / result.graded_count, 1) if result.graded_count else None
    result.average_percentage = round(percentage_sum / result.classified_count, 1) if result.classified_count else None
    result.pass_rate = round(result.pass_count * 100 / result.classified_count, 1) if result.classified_count else 0
    return result
