"""Administrative roster transactions never synchronize course enrollments."""
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.errors import api_error
from app.models import AdministrativeClass, AdministrativeClassMembership, Major, User
from app.services.account_service import audit
from app.services.time_utils import utc_now


def _flush(db):
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'ADMINISTRATIVE_MEMBERSHIP_CONFLICT', '行政归属已变化，请刷新后重新核对')


def require_major(db, ident, *, active=False):
    row = db.scalar(select(Major).where(Major.id == ident).with_for_update()
                    .execution_options(populate_existing=True))
    if row is None:
        raise api_error(404, 'MAJOR_NOT_FOUND', '专业不存在')
    if active and row.status != 'active':
        raise api_error(409, 'MAJOR_ARCHIVED', '专业已归档')
    return row


def require_class(db, ident, *, active=False):
    row = db.scalar(select(AdministrativeClass).where(AdministrativeClass.id == ident)
                    .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise api_error(404, 'ADMINISTRATIVE_CLASS_NOT_FOUND', '行政班不存在')
    if active and row.status != 'active':
        raise api_error(409, 'ADMINISTRATIVE_CLASS_ARCHIVED', '行政班已归档')
    return row


def class_read(db, row):
    return classes_read(db, [row])[0]


def classes_read(db, rows):
    """Batch-serialize administrative classes with 2 queries total (majors + active member counts)."""
    if not rows:
        return []
    major_ids = sorted({row.major_id for row in rows})
    class_ids = [row.id for row in rows]
    majors = {
        m.id: {'id': m.id, 'code': m.code, 'name': m.name}
        for m in db.scalars(select(Major).where(Major.id.in_(major_ids))).all()
    }
    counts = dict(
        db.execute(
            select(
                AdministrativeClassMembership.administrative_class_id,
                func.count(AdministrativeClassMembership.id),
            )
            .where(
                AdministrativeClassMembership.administrative_class_id.in_(class_ids),
                AdministrativeClassMembership.status == 'active',
            )
            .group_by(AdministrativeClassMembership.administrative_class_id)
        ).all()
    )
    return [
        {
            'id': row.id,
            'code': row.code,
            'name': row.name,
            'entry_year': row.entry_year,
            'major_id': row.major_id,
            'major': majors[row.major_id],
            'status': row.status,
            'student_count': int(counts.get(row.id, 0)),
        }
        for row in rows
    ]


def current_class(db, student_id):
    return db.scalar(select(AdministrativeClass).join(
        AdministrativeClassMembership,
        AdministrativeClassMembership.administrative_class_id == AdministrativeClass.id,
    ).where(AdministrativeClassMembership.active_student_id == student_id))


def _students(db, student_ids):
    ids = sorted(set(student_ids))
    students = list(db.scalars(select(User).where(User.id.in_(ids)).order_by(User.id)
                              .with_for_update().execution_options(populate_existing=True)))
    if len(students) != len(ids) or any(s.role != 'student' or s.status != 'active' for s in students):
        raise api_error(422, 'INVALID_STUDENTS', '名单包含不存在或不可用的学生')
    return ids


def add_members(db, *, klass, student_ids, actor, reason, batch_id=None, actor_role=None):
    ids = _students(db, student_ids)
    current = {m.student_id: m for m in db.scalars(select(AdministrativeClassMembership).where(
        AdministrativeClassMembership.active_student_id.in_(ids)).with_for_update()
        .execution_options(populate_existing=True))}
    if any(m.administrative_class_id != klass.id for m in current.values()):
        raise api_error(409, 'ADMINISTRATIVE_MEMBERSHIP_CONFLICT', '学生已有其他行政班归属，请办理行政转班')
    added = []
    for ident in ids:
        if ident in current:
            continue
        db.add(AdministrativeClassMembership(administrative_class_id=klass.id, student_id=ident,
                                            active_student_id=ident, joined_at=utc_now()))
        audit(db, actor.id, 'administrative_class.assign', 'user', ident, reason=reason, batch_id=batch_id,
              changes={'from_class_id': None, 'to_class_id': klass.id}, actor_role=actor_role)
        added.append(ident)
    _flush(db)
    return {'added': len(added), 'already_present': len(ids) - len(added)}


def remove_member(db, *, klass, student_id, actor, reason):
    # Disabled students still need to be removable from an administrative roster.
    db.scalar(select(User).where(User.id == student_id).with_for_update())
    member = db.scalar(select(AdministrativeClassMembership).where(
        AdministrativeClassMembership.active_student_id == student_id,
        AdministrativeClassMembership.administrative_class_id == klass.id,
    ).with_for_update().execution_options(populate_existing=True))
    if member is None:
        raise api_error(404, 'ADMINISTRATIVE_MEMBER_NOT_FOUND', '学生不在该行政班的有效名单中')
    member.status, member.active_student_id, member.left_at = 'removed', None, utc_now()
    audit(db, actor.id, 'administrative_class.remove', 'user', student_id, reason=reason,
          changes={'from_class_id': klass.id, 'to_class_id': None})
    _flush(db)


def transfer_members(db, *, source, target, student_ids, actor, reason):
    if source.id == target.id:
        raise api_error(422, 'INVALID_TRANSFER', '请选择不同的目标行政班')
    ids = _students(db, student_ids)
    members = list(db.scalars(select(AdministrativeClassMembership).where(
        AdministrativeClassMembership.active_student_id.in_(ids)).with_for_update()
        .execution_options(populate_existing=True)))
    by_student = {m.student_id: m for m in members}
    if len(by_student) != len(ids) or any(m.administrative_class_id != source.id for m in members):
        raise api_error(409, 'ADMINISTRATIVE_ROSTER_CHANGED', '源行政班名单已变化，请重新核对')
    now = utc_now()
    for member in members:
        member.status, member.active_student_id, member.left_at = 'transferred', None, now
    _flush(db)  # Release unique active keys before inserting the new history segments.
    for ident in ids:
        db.add(AdministrativeClassMembership(administrative_class_id=target.id, student_id=ident,
                                            active_student_id=ident, joined_at=now))
        audit(db, actor.id, 'administrative_class.transfer', 'user', ident, reason=reason,
              changes={'from_class_id': source.id, 'to_class_id': target.id})
    _flush(db)
    return {'transferred': len(ids)}
