"""Aggregate practice access is separate from teaching/student-record access."""
from sqlalchemy import select

from app.errors import api_error
from app.models import (AcademicTerm, AdministrativeClass, AdministrativeClassMembership,
                        CourseOffering, OfferingEnrollment, User)
from app.services.administrative_service import current_class


def accessible_classes(db, viewer):
    query = select(AdministrativeClass).where(AdministrativeClass.status == 'active')
    if viewer.role == 'student':
        query = query.where(AdministrativeClass.id.in_(select(
            AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == viewer.id)))
    elif viewer.role == 'teacher':
        # Only the aggregate leaderboard uses this union; do not install it as teaching_actor scope.
        authorized = select(AdministrativeClassMembership.administrative_class_id).join(
            User, User.id == AdministrativeClassMembership.active_student_id).join(
            OfferingEnrollment, OfferingEnrollment.student_id == User.id).join(
            CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id).join(
            AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id).where(
            User.role == 'student', User.status == 'active',
            OfferingEnrollment.status == 'active', CourseOffering.status == 'active',
            CourseOffering.teacher_id == viewer.id, AcademicTerm.status != 'closed')
        query = query.where(AdministrativeClass.id.in_(authorized))
    elif viewer.role != 'admin':
        raise api_error(403, 'FORBIDDEN', '没有练习榜单访问权限')
    return query.order_by(AdministrativeClass.entry_year.desc(), AdministrativeClass.id)


def require_scope(db, *, viewer, scope_id):
    if scope_id is None and viewer.role == 'student':
        klass = current_class(db, viewer.id)
        if klass is None:
            raise api_error(409, 'ADMINISTRATIVE_CLASS_UNASSIGNED', '尚未分配行政班，请联系管理员')
        scope_id = klass.id
    if scope_id is None:
        raise api_error(422, 'PRACTICE_SCOPE_REQUIRED', '请选择行政班')
    row = db.scalar(accessible_classes(db, viewer).where(AdministrativeClass.id == scope_id))
    if row is None:
        raise api_error(403, 'FORBIDDEN', '没有该行政班练习榜单的访问权限')
    return row
