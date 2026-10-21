"""Explicit legacy-class mapping and current administrative assignment previews."""
from collections import defaultdict
from datetime import timedelta
import hashlib
import json
from uuid import uuid4

from sqlalchemy import func, select

from app.errors import api_error
from app.models import (AcademicTerm, AdministrativeClass, AdministrativeClassMembership,
                        AdministrativeMigrationPreview, LegacyAdministrativeClassMapping,
                        TeachingClass, TeachingClassStudent, User)
from app.services.account_service import audit
from app.services.administrative_service import add_members
from app.services.time_utils import as_utc, utc_now


def inventory(db, *, page=1, page_size=20):
    mappings = {m.legacy_class_id: m for m in db.scalars(select(LegacyAdministrativeClassMapping))}
    query = select(TeachingClass, AcademicTerm.name).join(AcademicTerm)
    rows = db.execute(query.order_by(TeachingClass.id).offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for klass, term_name in rows:
        mapped = mappings.get(klass.id)
        items.append({'id': klass.id, 'code': klass.code, 'name': klass.name, 'term_name': term_name,
            'academic_term_id': klass.academic_term_id, 'status': klass.status,
            'administrative_class_id': mapped.administrative_class_id if mapped else None,
            'active_members': db.scalar(select(func.count()).select_from(TeachingClassStudent).where(
                TeachingClassStudent.teaching_class_id == klass.id, TeachingClassStudent.status == 'active'))})
    unassigned = db.scalar(select(func.count()).select_from(User).where(User.role == 'student', User.status == 'active',
        ~User.id.in_(select(AdministrativeClassMembership.active_student_id).where(
            AdministrativeClassMembership.active_student_id.is_not(None))))) or 0
    total = db.scalar(select(func.count()).select_from(TeachingClass)) or 0
    return {'items': items, 'total': total, 'page': page, 'page_size': page_size,
            'unmapped_classes': total - len(mappings), 'unassigned_students': unassigned}


def inspect_selection(db, selection):
    requested = {int(m['legacy_class_id']): int(m['administrative_class_id']) for m in selection['mappings']}
    overrides = {int(m['student_id']): int(m['administrative_class_id']) for m in selection.get('assignments', [])}
    existing = {m.legacy_class_id: m for m in db.scalars(select(LegacyAdministrativeClassMapping)
                .with_for_update().execution_options(populate_existing=True))}
    all_maps = {ident: row.administrative_class_id for ident, row in existing.items()}
    all_maps.update(requested)
    old_rows = list(db.scalars(select(TeachingClass).where(TeachingClass.id.in_(requested))
                               .order_by(TeachingClass.id).with_for_update().execution_options(populate_existing=True)))
    if len(old_rows) != len(requested):
        raise api_error(422, 'LEGACY_CLASS_NOT_FOUND', '所选旧班级不存在')
    targets = {c.id: c for c in db.scalars(select(AdministrativeClass).where(
        AdministrativeClass.id.in_(set(all_maps.values()))).with_for_update().execution_options(populate_existing=True))}
    if any(ident not in targets or targets[ident].status != 'active' for ident in requested.values()):
        raise api_error(409, 'ADMINISTRATIVE_CLASS_UNAVAILABLE', '请先创建有效目标行政班，不能自动推断专业或入学年级')
    if any(ident in existing and existing[ident].administrative_class_id != target for ident, target in requested.items()):
        raise api_error(409, 'LEGACY_MAPPING_ALREADY_CONFIRMED', '旧班级已有确认映射，不可覆盖；学生当前归属请通过行政转班处理')
    memberships = list(db.scalars(select(TeachingClassStudent).where(
        TeachingClassStudent.teaching_class_id.in_(all_maps), TeachingClassStudent.status == 'active')
        .order_by(TeachingClassStudent.id).with_for_update().execution_options(populate_existing=True)))
    ids = sorted({m.student_id for m in memberships if m.teaching_class_id in requested})
    # Include unmapped legacy relationships too: selecting just one old class must
    # not silently choose it as the student's current administrative identity.
    memberships = list(db.scalars(select(TeachingClassStudent).where(
        TeachingClassStudent.student_id.in_(ids), TeachingClassStudent.status == 'active')
        .order_by(TeachingClassStudent.id).with_for_update().execution_options(populate_existing=True)))
    unmapped = {m.student_id for m in memberships if m.teaching_class_id not in all_maps}
    if len(ids) > 5000:
        raise api_error(422, 'MIGRATION_TOO_LARGE', '单次最多核对5000名学生，请分批选择旧班级')
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)).order_by(User.id)
                                        .with_for_update().execution_options(populate_existing=True))}
    current = {m.student_id: m for m in db.scalars(select(AdministrativeClassMembership).where(
        AdministrativeClassMembership.active_student_id.in_(ids)).with_for_update().execution_options(populate_existing=True))}
    candidates = defaultdict(set)
    for member in memberships:
        if member.student_id in users and member.teaching_class_id in all_maps:
            candidates[member.student_id].add(all_maps[member.teaching_class_id])
    if set(overrides) - set(ids):
        raise api_error(422, 'INVALID_MIGRATION_ASSIGNMENT', '手工确认的学生不在本次旧名单中')
    items, conflicts = [], []
    for ident in ids:
        user, choices, assigned = users.get(ident), sorted(candidates[ident]), current.get(ident)
        target = overrides.get(ident)
        message = None
        if not user or user.role != 'student' or user.status != 'active':
            message = '学生不可用，需先核对账号'
        elif target is not None and target not in choices:
            message = '所选归属不是本次映射提供的候选行政班'
        elif target is None and ident in unmapped and not assigned:
            message = '存在其他尚未映射的旧班级，请补充映射或逐人确认当前归属'
        elif target is None and len(choices) == 1:
            target = choices[0]
        elif target is None:
            message = '旧关系对应多个行政班，请逐人确认当前归属'
        if target is not None and (target not in targets or targets[target].status != 'active'):
            message = '所选目标行政班已归档或不存在'
        if assigned and target is not None and assigned.administrative_class_id != target:
            message = '已有当前行政归属，不能被迁移覆盖，请先办理行政转班'
        item = {'student_id': ident, 'student_no': user.student_no if user else None,
                'real_name': user.real_name if user else '未知学生', 'candidate_class_ids': choices,
                'administrative_class_id': target, 'current_class_id': assigned.administrative_class_id if assigned else None,
                'action': 'conflict' if message else 'unchanged' if assigned else 'assign', 'message': message}
        items.append(item)
        if message:
            conflicts.append(item)
    snapshot = {'selection': selection, 'items': items,
                'old_classes': [[c.id, c.code, c.name, c.status, c.academic_term_id] for c in old_rows],
                'targets': sorted([c.id, c.code, c.name, c.major_id, c.entry_year, c.status] for c in targets.values()),
                'members': [[m.id, m.student_id, m.teaching_class_id] for m in memberships],
                'confirmed_maps': sorted([m.legacy_class_id, m.administrative_class_id] for m in existing.values()),
                'current_members': sorted([m.id, m.student_id, m.administrative_class_id] for m in current.values())}
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {'items': items, 'conflicts': conflicts, 'snapshot_digest': digest,
            'summary': {'students': len(ids), 'assign': sum(i['action'] == 'assign' for i in items),
                        'unchanged': sum(i['action'] == 'unchanged' for i in items), 'conflicts': len(conflicts)}}


def preview(db, *, actor, selection):
    result = inspect_selection(db, selection)
    row = AdministrativeMigrationPreview(id=str(uuid4()), actor_id=actor.id, selection=selection,
        snapshot_digest=result['snapshot_digest'], expires_at=utc_now() + timedelta(minutes=30))
    db.add(row); db.flush()
    return {**result, 'preview_id': row.id, 'expires_at': row.expires_at}


def apply(db, *, actor, preview_id, reason):
    row = db.scalar(select(AdministrativeMigrationPreview).where(AdministrativeMigrationPreview.id == preview_id)
                     .with_for_update().execution_options(populate_existing=True))
    if not row or row.actor_id != actor.id:
        raise api_error(404, 'MIGRATION_PREVIEW_NOT_FOUND', '映射预览不存在或不属于当前管理员')
    if row.applied_at:
        return {**row.outcome, 'already_applied': True}
    if as_utc(row.expires_at) <= utc_now():
        raise api_error(409, 'MIGRATION_PREVIEW_EXPIRED', '映射预览已过期，请重新核对')
    result = inspect_selection(db, row.selection)
    if result['snapshot_digest'] != row.snapshot_digest or result['conflicts']:
        raise api_error(409, 'MIGRATION_PREVIEW_CHANGED', '映射或名单存在冲突/变化，请重新预览')
    for item in row.selection['mappings']:
        previous = db.get(LegacyAdministrativeClassMapping, item['legacy_class_id'])
        if previous is None:
            db.add(LegacyAdministrativeClassMapping(**item, confirmed_by_id=actor.id, reason=reason))
            audit(db, actor.id, 'administrative_migration.map', 'teaching_class', item['legacy_class_id'], reason=reason,
                  changes={'administrative_class_id': item['administrative_class_id'], 'preview_id': row.id})
    for item in result['items']:
        if item['action'] == 'assign':
            add_members(db, klass=db.get(AdministrativeClass, item['administrative_class_id']),
                        student_ids=[item['student_id']], actor=actor, reason=reason)
    row.applied_at, row.outcome = utc_now(), result['summary']
    db.flush()
    return {**row.outcome, 'already_applied': False}
