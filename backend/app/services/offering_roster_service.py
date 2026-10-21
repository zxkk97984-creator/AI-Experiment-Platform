"""Fixed roster previews: administrative classes select people, never synchronize them."""
from datetime import timedelta
import hashlib
import json
from uuid import uuid4

from sqlalchemy import select

from app.errors import api_error
from app.models import AdministrativeClass, AdministrativeClassMembership, User
from app.models.teaching import OfferingEnrollment, OfferingRosterPreview
from app.services.account_service import audit
from app.services.offering_service import enroll_student
from app.services.time_utils import as_utc, utc_now


def selection(db, offering, class_ids, explicit_ids):
    class_ids, explicit_ids = sorted(set(class_ids)), sorted(set(explicit_ids))
    classes = list(db.scalars(select(AdministrativeClass).where(AdministrativeClass.id.in_(class_ids))
                              .order_by(AdministrativeClass.id).with_for_update().execution_options(populate_existing=True)))
    if len(classes) != len(class_ids) or any(c.status != 'active' for c in classes):
        raise api_error(409, 'ADMINISTRATIVE_CLASS_UNAVAILABLE', '所选行政班不存在或已归档，请重新预览')
    memberships = list(db.execute(select(AdministrativeClassMembership.id,
        AdministrativeClassMembership.administrative_class_id, AdministrativeClassMembership.student_id).where(
        AdministrativeClassMembership.administrative_class_id.in_(class_ids),
        AdministrativeClassMembership.status == 'active').order_by(AdministrativeClassMembership.id).with_for_update()))
    ids = sorted(set(explicit_ids) | {row.student_id for row in memberships})
    if not ids or len(ids) > 5000:
        raise api_error(422, 'INVALID_SELECTION_SIZE', '请选择1至5000名已有学生')
    users = list(db.scalars(select(User).where(User.id.in_(ids)).order_by(User.id)
                            .with_for_update().execution_options(populate_existing=True)))
    if len(users) != len(ids):
        raise api_error(422, 'INVALID_STUDENTS', '所选学生不存在')
    keys = [f'{offering.course_id}:{offering.academic_term_id}:{ident}' for ident in ids]
    active = list(db.scalars(select(OfferingEnrollment).where(OfferingEnrollment.active_scope_key.in_(keys))
                             .order_by(OfferingEnrollment.id).with_for_update().execution_options(populate_existing=True)))
    by_student = {row.student_id: row for row in active}
    conflicts, items = [], []
    for user in users:
        member = by_student.get(user.id)
        conflict = user.role != 'student' or user.status != 'active' or (member and member.offering_id != offering.id)
        action = 'conflict' if conflict else 'already_present' if member else 'add'
        item = {'id': user.id, 'student_id': user.id, 'student_no': user.student_no,
                'real_name': user.real_name, 'action': action}
        if conflict:
            item['message'] = '学生不可用' if user.role != 'student' or user.status != 'active' else '同课程同学期已在其他教学班，请办理课程转班'
            conflicts.append(item)
        items.append(item)
    fingerprint = {
        'offering': [offering.id, offering.course_id, offering.academic_term_id, offering.teacher_id, offering.status],
        'classes': [[c.id, c.status, c.updated_at.isoformat()] for c in classes],
        'memberships': [list(row) for row in memberships],
        'explicit_ids': explicit_ids,
        'users': [[u.id, u.role, u.status, u.credential_version, u.real_name, u.student_no] for u in users],
        'enrollments': [[e.id, e.student_id, e.offering_id, e.status, e.active_scope_key] for e in active],
    }
    digest = hashlib.sha256(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {'student_ids': ids, 'items': items, 'conflicts': conflicts, 'snapshot_digest': digest,
            'summary': {'selected': len(ids), 'add': sum(i['action'] == 'add' for i in items),
                        'already_present': sum(i['action'] == 'already_present' for i in items),
                        'conflicts': len(conflicts)}}


def create_preview(db, *, offering, actor, class_ids, student_ids):
    result = selection(db, offering, class_ids, student_ids)
    preview = OfferingRosterPreview(id=str(uuid4()), offering_id=offering.id, actor_id=actor.id,
        administrative_class_ids=sorted(set(class_ids)), explicit_student_ids=sorted(set(student_ids)),
        student_ids=result['student_ids'], snapshot_digest=result['snapshot_digest'],
        expires_at=utc_now() + timedelta(minutes=30))
    db.add(preview)
    db.flush()
    return {**result, 'preview_id': preview.id, 'expires_at': preview.expires_at}


def confirm_preview(db, *, offering, actor, preview_id, reason):
    preview = db.scalar(select(OfferingRosterPreview).where(OfferingRosterPreview.id == preview_id)
                         .with_for_update().execution_options(populate_existing=True))
    if not preview or preview.actor_id != actor.id or preview.offering_id != offering.id:
        raise api_error(404, 'ROSTER_PREVIEW_NOT_FOUND', '名单预览不存在')
    if preview.applied_at:
        return {'preview_id': preview.id, 'already_applied': True}
    if as_utc(preview.expires_at) <= utc_now():
        raise api_error(409, 'ROSTER_PREVIEW_EXPIRED', '名单预览已过期，请重新预览')
    result = selection(db, offering, preview.administrative_class_ids, preview.explicit_student_ids)
    if result['snapshot_digest'] != preview.snapshot_digest:
        raise api_error(409, 'ROSTER_CHANGED', '名单或课程归属已变化，请重新预览')
    if result['conflicts']:
        raise api_error(409, 'STUDENT_OFFERING_CONFLICT', '名单存在冲突，请先处理后重新预览')
    for ident in preview.student_ids:
        enroll_student(db, offering, ident, origin='manual')
    preview.applied_at = utc_now()
    audit(db, actor.id, 'offering.students.add', 'course_offering', offering.id, reason=reason,
          changes={'student_ids': preview.student_ids, 'preview_id': preview.id,
                   'source_administrative_class_ids': preview.administrative_class_ids})
    db.flush()
    return {'preview_id': preview.id, 'already_applied': False}
