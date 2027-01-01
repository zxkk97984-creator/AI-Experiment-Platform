from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import (
    Course,
    CourseEnrollment,
)


def sync_course_enrollment_projection(db: Session, course_id: int, *, only_student_id: int | None = None) -> None:
    """CourseEnrollment is a compatibility projection, never a source of authority."""
    from app.models import AcademicTerm
    from app.models.teaching import CourseOffering, OfferingEnrollment
    from app.services.teaching_query_policy import roster_projection_write
    with roster_projection_write(db):
        members = select(OfferingEnrollment.student_id).join(CourseOffering).join(
            AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id).where(
            CourseOffering.course_id == course_id, CourseOffering.status == 'active',
            AcademicTerm.status != 'closed', OfferingEnrollment.status == 'active')
        projections = select(CourseEnrollment).where(CourseEnrollment.course_id == course_id)
        if only_student_id is not None:
            # A student can only see their own projection. Diff the same subset
            # on both sides rather than trying to reinsert hidden classmates.
            members = members.where(OfferingEnrollment.student_id == only_student_id)
            projections = projections.where(CourseEnrollment.student_id == only_student_id)
        active_ids = set(db.scalars(members))
        existing = {row.student_id: row for row in db.scalars(
            projections.with_for_update().execution_options(populate_existing=True))}
        for student_id in active_ids:
            if student_id not in existing:
                db.add(CourseEnrollment(course_id=course_id, student_id=student_id, status='enrolled', origin='manual'))
            else:
                existing[student_id].status = 'enrolled'
        for student_id, row in existing.items():
            if student_id not in active_ids:
                row.status = 'dropped'
        db.flush()


def close_term_enrollment_projections(db: Session, term_id: int) -> None:
    """End only current course projections whose last open term just closed.

    Keep offering memberships as the historical roster. A student retaking
    the course in another open term must retain the same projection row.
    """
    from app.models import AcademicTerm
    from app.models.teaching import CourseOffering, OfferingEnrollment

    membership = (select(OfferingEnrollment.id).join(CourseOffering)
                  .where(CourseOffering.course_id == CourseEnrollment.course_id,
                         OfferingEnrollment.student_id == CourseEnrollment.student_id,
                         OfferingEnrollment.status == 'active', CourseOffering.status == 'active')
                  .correlate(CourseEnrollment))
    closing = membership.where(CourseOffering.academic_term_id == term_id)
    remaining = (membership.join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
                 .where(AcademicTerm.id != term_id, AcademicTerm.status != 'closed'))
    db.execute(update(CourseEnrollment)
               .where(CourseEnrollment.status == 'enrolled', closing.exists(), ~remaining.exists())
               .values(status='dropped').execution_options(synchronize_session=False))


def sync_course_class_enrollments(db: Session, course: Course) -> None:
    """Legacy callers may refresh a projection, but cannot enroll from class rosters."""
    sync_course_enrollment_projection(db, course.id)


def sync_courses_for_class(db: Session, teaching_class_id: int) -> None:
    """Retired legacy callback: class changes deliberately have no teaching side effects."""
    return None


def resolve_student_identity(db, student_no, username=None, real_name=None):
    """Never choose arbitrarily when the supplied identifiers disagree."""
    from app.models import User
    by_no = db.scalar(select(User).where(User.student_no == student_no)) if student_no else None
    by_name = db.scalar(select(User).where(User.username == username)) if username else None
    if student_no and username and (by_no is None or by_name is None or by_no.id != by_name.id):
        return None
    user = by_no if student_no else by_name
    if not user or user.role != 'student' or user.status != 'active':
        return None
    if real_name and real_name.strip() != user.real_name:
        return None
    return user
