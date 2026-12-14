"""Published content discoverable only through administrator-granted offerings."""
from sqlalchemy import and_, select
from app.models import AcademicTerm, Course, User
from app.models.teaching import CourseOffering, OfferingEnrollment

def student_visible_course_predicate(student_id: int):
    return and_(Course.status == 'published', Course.id.in_(
        select(CourseOffering.course_id).join(OfferingEnrollment).join(
            AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id).where(
            OfferingEnrollment.student_id == student_id,
            OfferingEnrollment.status == 'active',
            CourseOffering.status == 'active',
            AcademicTerm.status != 'closed')))


def active_course_roster_predicate(user: User):
    """在册统计仅计有效授课班与有效选课；任课教师只统计本人授课班。"""
    active = and_(CourseOffering.status == "active", OfferingEnrollment.status == "active")
    if user.role == "teacher":
        return and_(active, CourseOffering.teacher_id == user.id)
    return active
