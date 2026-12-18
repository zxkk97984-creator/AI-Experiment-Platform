"""Versioned administrative import preflight; no term or course synchronization."""
from collections import Counter
import hashlib
import json

from sqlalchemy import select

from app.errors import api_error
from app.models import (AcademicTerm, AdministrativeClass, AdministrativeClassMembership,
                        CourseOffering, Major, OfferingEnrollment, User)

IMPORT_KINDS = {'administrative_classes', 'administrative_students', 'administrative_class_students'}
SCHEMA_VERSION = 2

_PARSE_FIELD_HINTS = (
    ('学号', 'student_no'), ('姓名', 'real_name'), ('院系', 'department'),
    ('行政班编码', 'class_code'), ('班级编码', 'class_code'),
    ('行政班名称', 'class_name'), ('专业编码', 'major_code'),
    ('入学年份', 'entry_year'), ('入学年级', 'entry_year'),
    ('存在无表头数据', None), ('不允许公式', None),
)


def _parse_error_field(message: str):
    for prefix, field in _PARSE_FIELD_HINTS:
        if message.startswith(prefix):
            return field
    return None


def require_schema(kind, scope):
    if kind not in IMPORT_KINDS or scope.get('schema_version') != SCHEMA_VERSION:
        raise api_error(409, 'ROSTER_SCHEMA_CHANGED', '旧名单格式已停用，请下载新版行政名单模板并重新预览')
    if scope.get('term_id') or scope.get('class_id'):
        raise api_error(422, 'LEGACY_ROSTER_SCOPE', '行政名单不使用学期或旧班级ID')


def preflight(db, kind, scope, inputs, *, locking=False, offering=None):
    require_schema(kind, scope)
    class_policy = scope.get('class_policy', 'optional')
    def query(statement):
        return statement.with_for_update().execution_options(populate_existing=True) if locking else statement
    target_id = scope.get('administrative_class_id')
    target = db.scalar(query(select(AdministrativeClass).where(AdministrativeClass.id == target_id))) if target_id else None
    if kind == 'administrative_class_students' and target is None:
        raise api_error(422, 'ADMINISTRATIVE_CLASS_REQUIRED', '请选择目标行政班')
    if target_id and (target is None or target.status != 'active'):
        raise api_error(409, 'ADMINISTRATIVE_CLASS_UNAVAILABLE', '行政班不存在或已归档')
    classes = {c.code: c for c in db.scalars(query(select(AdministrativeClass)))}
    majors = {m.code: m for m in db.scalars(query(select(Major)))}
    users, usernames = {}, {}
    numbers = sorted({d.get('student_no') for _, d in inputs if d.get('student_no')})
    for start in range(0, len(numbers), 500):
        part = numbers[start:start + 500]
        users.update({u.student_no: u for u in db.scalars(query(select(User).where(User.student_no.in_(part))))})
        usernames.update({u.username: u for u in db.scalars(query(select(User).where(User.username.in_(part))))})
    current = {}
    ids = [u.id for u in users.values()]
    for start in range(0, len(ids), 500):
        current.update({m.student_id: m for m in db.scalars(query(select(AdministrativeClassMembership).where(
            AdministrativeClassMembership.active_student_id.in_(ids[start:start + 500]))))})
    # A bound offering fixes the course and term for the whole import, so every
    # imported student either joins it, is already present, or conflicts with a
    # different offering in the same course term. This is never a silent merge.
    enroll_offering = offering is not None and kind != 'administrative_classes'
    term, enrollment_rows, active_enrollments = None, [], {}
    if enroll_offering:
        term = db.scalar(select(AcademicTerm).where(AcademicTerm.id == offering.academic_term_id))
        sibling_offerings = select(CourseOffering.id).where(
            CourseOffering.course_id == offering.course_id,
            CourseOffering.academic_term_id == offering.academic_term_id)
        if ids:
            enrollment_rows = list(db.scalars(query(select(OfferingEnrollment).where(
                OfferingEnrollment.offering_id.in_(sibling_offerings),
                OfferingEnrollment.student_id.in_(ids)).order_by(OfferingEnrollment.id))))
        active_enrollments = {e.student_id: e for e in enrollment_rows if e.active_scope_key}
    totals, results, seen, identities, assignments, unique_users = Counter(), [], set(), {}, {}, set()
    pending_classes = {}
    identity_rows: dict[str, int] = {}
    assignment_rows: dict[str, int] = {}
    pending_class_rows: dict[str, int] = {}
    for number, data in inputs:
        errors: list[str] = []
        error_details: list[dict] = []

        def add_error(message, *, field=None, code=None, conflict_with_row=None):
            errors.append(message)
            error_details.append({
                'row': number, 'field': field, 'code': code or 'IMPORT_ROW_INVALID',
                'message': message, 'conflict_with_row': conflict_with_row,
            })

        for message in data.get('_parse_errors', []):
            add_error(message, field=_parse_error_field(message), code='INVALID_CELL')
        code = target.code if target else data.get('class_code', '')
        klass = classes.get(code) if code else None
        result = {'row': number, 'class_id': klass.id if klass else None, 'class_code': code}
        if kind == 'administrative_classes':
            major = majors.get(data.get('major_code'))
            year_text, name = str(data.get('entry_year', '')), data.get('class_name', '')
            year = int(year_text) if len(year_text) == 4 and year_text.isdecimal() else None
            if not code or not name:
                add_error('行政班编码和名称必填', field='class_code' if not code else 'class_name',
                          code='REQUIRED_FIELD')
            if year is None or not 1900 <= year <= 9999:
                add_error('入学年份必须为四位年份', field='entry_year', code='INVALID_ENTRY_YEAR')
            if not major or major.status != 'active':
                add_error('专业不存在或已归档，请先建立专业档案', field='major_code',
                          code='MAJOR_UNAVAILABLE')
            identity = (name, year, major.id if major else None)
            if klass and (identity != (klass.name, klass.entry_year, klass.major_id) or klass.status != 'active'):
                add_error('行政班档案不一致或已归档，请在教务管理中核对', field='class_code',
                          code='CLASS_ARCHIVE_MISMATCH')
            if code in identities and identities[code] != identity:
                add_error('同一行政班编码对应不同档案', field='class_code',
                          code='CLASS_DEFINITION_CONFLICT',
                          conflict_with_row=identity_rows.get(code))
            identities[code] = identity
            identity_rows.setdefault(code, number)
            result.update(action='unchanged' if klass else 'create_class', major_id=identity[2], entry_year=year,
                          observed=[klass.id, klass.name, klass.major_id, klass.entry_year, klass.status] if klass else None)
            duplicate = code in seen
            seen.add(code)
        else:
            new_class, class_action = None, None
            if kind == 'administrative_class_students':
                class_action = 'existing'
            elif code:
                class_name = (data.get('class_name') or '').strip()
                major_code = (data.get('major_code') or '').strip()
                year_text = str(data.get('entry_year') or '').strip()
                file_year = int(year_text) if len(year_text) == 4 and year_text.isdecimal() else None
                file_major = majors.get(major_code) if major_code else None
                if major_code and file_major is None:
                    add_error('专业不存在', field='major_code', code='MAJOR_NOT_FOUND')
                if year_text and file_year is None:
                    add_error('入学年份必须为四位年份', field='entry_year', code='INVALID_ENTRY_YEAR')
                if klass is not None:
                    if klass.status != 'active':
                        # An archived class code can never be recreated by import.
                        add_error('行政班不存在或已归档，请先建立行政班', field='class_code',
                                  code='CLASS_UNAVAILABLE')
                    else:
                        class_action = 'existing'
                        if class_name and class_name != klass.name:
                            add_error('行政班名称与档案不一致', field='class_name',
                                      code='CLASS_NAME_MISMATCH')
                        if major_code and file_major is not None and file_major.id != klass.major_id:
                            add_error('专业编码与档案不一致', field='major_code',
                                      code='CLASS_MAJOR_MISMATCH')
                        if file_year is not None and file_year != klass.entry_year:
                            add_error('入学年份与档案不一致', field='entry_year',
                                      code='CLASS_ENTRY_YEAR_MISMATCH')
                elif class_name and file_year is not None and file_major is not None:
                    if file_major.status != 'active':
                        add_error('专业不存在或已归档，请先建立专业档案', field='major_code',
                                  code='MAJOR_UNAVAILABLE')
                    else:
                        definition = {'code': code, 'name': class_name,
                                      'entry_year': file_year, 'major_id': file_major.id}
                        existing_definition = pending_classes.get(code)
                        if existing_definition is not None and existing_definition != definition:
                            add_error('同一行政班编码对应不同档案', field='class_code',
                                      code='CLASS_DEFINITION_CONFLICT',
                                      conflict_with_row=pending_class_rows.get(code))
                        else:
                            pending_classes.setdefault(code, definition)
                            pending_class_rows.setdefault(code, number)
                            class_action = 'create'
                            new_class = definition
                else:
                    add_error('行政班不存在或已归档，请先建立行政班', field='class_code',
                              code='CLASS_UNAVAILABLE')
            if class_policy == 'required' and not code:
                add_error('行政班编码必填', field='class_code', code='REQUIRED_FIELD')
            no, name, department = data.get('student_no', ''), data.get('real_name', ''), data.get('department', '')
            user = users.get(no)
            if not no or not name:
                add_error('学号和姓名必填', field='student_no' if not no else 'real_name',
                          code='REQUIRED_FIELD')
            identity = identities.get(no)
            if identity and (identity[0] != name or (identity[1] and department and identity[1] != department)):
                conflict_field = 'real_name' if identity[0] != name else 'department'
                add_error('同学号基础资料不一致', field=conflict_field,
                          code='STUDENT_IDENTITY_CONFLICT', conflict_with_row=identity_rows.get(no))
            identities[no] = (name, department or (identity[1] if identity else ''))
            identity_rows.setdefault(no, number)
            if user:
                if user.role != 'student' or user.status != 'active':
                    add_error('账号不是有效学生', field='student_no', code='ACCOUNT_INVALID')
                if user.real_name != name or (user.department and department and user.department != department):
                    conflict_field = 'real_name' if user.real_name != name else 'department'
                    add_error('已有学生姓名或院系冲突', field=conflict_field,
                              code='EXISTING_ACCOUNT_CONFLICT')
            elif no in usernames:
                add_error('学号对应的登录名已被占用', field='student_no', code='USERNAME_TAKEN')
            if code and no in assignments and assignments[no] != code:
                add_error('同一学生不能同时导入两个行政班', field='class_code',
                          code='STUDENT_MULTIPLE_CLASSES', conflict_with_row=assignment_rows.get(no))
            if code:
                assignments[no] = code
                assignment_rows.setdefault(no, number)
            if target and data.get('class_code') and data['class_code'] != target.code:
                add_error('文件行政班与当前选择不一致', field='class_code',
                          code='CLASS_TARGET_MISMATCH')
            member = current.get(user.id) if user else None
            has_class_target = klass is not None or new_class is not None
            if has_class_target and member is not None and (
                    klass is None or member.administrative_class_id != klass.id):
                add_error('学生已有其他行政归属，请使用行政转班流程', field='class_code',
                          code='ADMINISTRATIVE_MEMBERSHIP_CONFLICT')
            result.update(user_id=user.id if user else None, action='reuse_user' if user else 'create_user',
                          membership=('unchanged' if member is not None and klass is not None
                                      and member.administrative_class_id == klass.id
                                      else 'add') if has_class_target else None,
                          fill_department=bool(user and not user.department and department),
                          observed=[user.id, user.real_name, user.department, user.role, user.status,
                                    [member.id, member.administrative_class_id] if member else None] if user else None)
            result['class_action'] = class_action
            if new_class is not None:
                result['new_class'] = new_class
            if enroll_offering:
                enrolled = active_enrollments.get(user.id) if user else None
                if enrolled is not None and enrolled.offering_id != offering.id:
                    add_error('同一课程学期已在其他教学班，请先办理转班', field='student_no',
                              code='OFFERING_ENROLLMENT_CONFLICT')
                    result['enroll'] = 'conflict'
                elif enrolled is not None:
                    result['enroll'] = 'already_present'
                else:
                    result['enroll'] = 'add'
            duplicate = (no, code) in seen
            seen.add((no, code))
            if not errors and no not in unique_users:
                totals['reused_accounts' if user else 'new_accounts'] += 1
                unique_users.add(no)
        result['errors'] = errors
        result['error_details'] = error_details
        if error_details:
            first_conflict = next(
                (item['conflict_with_row'] for item in error_details
                 if item.get('conflict_with_row') is not None), None,
            )
            result['conflict_with_row'] = first_conflict
        if duplicate:
            result['duplicate'] = True
        if errors:
            totals['errors'] += 1
        elif duplicate:
            totals['unchanged'] += 1
        else:
            totals[result['action']] += 1
            if result.get('membership') == 'add':
                totals['memberships'] += 1
            if result.get('fill_department'):
                totals['filled_departments'] += 1
            if enroll_offering:
                if result.get('enroll') == 'add':
                    totals['enrolled'] += 1
                elif result.get('enroll') == 'already_present':
                    totals['already_enrolled'] += 1
        results.append(result)
    if kind != 'administrative_classes':
        totals['new_classes'] = len(pending_classes)
    used_codes = {r['class_code'] for r in results}
    referenced_classes = [[c.id, c.code, c.status, c.major_id, c.entry_year, c.name]
                          for c in classes.values() if c.code in used_codes and c.code not in pending_classes]
    fingerprint = {'schema_version': SCHEMA_VERSION, 'results': results,
        'target': target_id, 'class_policy': class_policy,
        'classes': sorted(referenced_classes),
        'majors': sorted([m.id, m.code, m.status] for m in majors.values()
                         if m.code in {d.get('major_code') for _, d in inputs}),
        'new_classes': sorted([d['code'], d['name'], d['entry_year'], d['major_id']]
                              for d in pending_classes.values())}
    if enroll_offering:
        fingerprint['offering'] = [offering.id, offering.course_id, offering.academic_term_id,
                                   offering.teacher_id, offering.status,
                                   term.status if term is not None else None]
        fingerprint['enrollments'] = sorted([e.id, e.offering_id, e.status, e.active_scope_key]
                                            for e in enrollment_rows)
    digest = hashlib.sha256(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return results, dict(totals), digest
