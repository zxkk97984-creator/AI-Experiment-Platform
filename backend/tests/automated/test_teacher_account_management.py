"""Delegated account management: teachers create classes/accounts and imports.

New wave rules: the administrative class is the enrolment unit; a course offering
is only an optional quick enrolment. Teachers may create long-lived
administrative classes under an existing active major, must always bind a class
when creating students, and every import row must carry an administrative class
code (missing class metadata with a complete major/year/name definition creates
the class inside the worker's single transaction).
"""
from datetime import date
from io import BytesIO
from types import SimpleNamespace

from cryptography.fernet import Fernet
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.models import (AcademicTerm, AdminBatch, AdministrativeClass, Course,
                        OfferingEnrollment, User)
from conftest import auth_header, create_user, login
from test_account_batches import run_worker

API = '/api/v1'
COLUMNS7 = ['学号', '姓名', '院系', '行政班编码', '行政班名称', '专业编码', '入学年份']
COLUMNS4 = ['学号', '姓名', '院系', '行政班编码']


def workbook(rows, columns=COLUMNS7):
    book = Workbook()
    book.active.append(list(columns))
    for row in rows:
        book.active.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def school_setup(client, db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, 'tam-admin', 'admin')
    teacher = create_user(db_session_factory, 'tam-teacher', 'teacher')
    peer = create_user(db_session_factory, 'tam-peer', 'teacher')
    outsider = create_user(db_session_factory, 'tam-outsider', 'student')
    admin_headers = auth_header(login(client, admin.username)[0])
    teacher_headers = auth_header(login(client, teacher.username)[0])
    peer_headers = auth_header(login(client, peer.username)[0])
    major = client.post(f'{API}/majors', headers=admin_headers,
                        json={'code': 'TAM-MAJOR', 'name': '账号管理专业'}).json()
    klass = client.post(f'{API}/administrative-classes', headers=admin_headers,
                        json={'code': 'TAM-CLASS', 'name': '账号管理班', 'entry_year': 2026,
                              'major_id': major['id']}).json()
    with db_session_factory() as db:
        term = AcademicTerm(code='TAM-2026', name='2026秋', start_date=date(2026, 9, 1),
                            end_date=date(2027, 1, 15), status='active')
        db.add(term)
        db.flush()
        course = Course(title='账号授权课程', teacher_id=teacher.id, status='published')
        db.add(course)
        db.commit()
        term_id, course_id = term.id, course.id

    def offering(teacher_id, code):
        response = client.post(f'{API}/offerings', headers=admin_headers,
                               json={'course_id': course_id, 'academic_term_id': term_id,
                                     'teacher_id': teacher_id, 'code': code, 'name': code + '班'})
        assert response.status_code == 201, response.text
        return response.json()

    return SimpleNamespace(admin=admin, teacher=teacher, peer=peer, outsider=outsider,
                           admin_headers=admin_headers, teacher_headers=teacher_headers,
                           peer_headers=peer_headers, term_id=term_id, course_id=course_id,
                           major=major, klass=klass,
                           offering=offering(teacher.id, 'TAM-A'),
                           peer_offering=offering(peer.id, 'TAM-B'),
                           make_offering=offering)


def preview_import(client, headers, rows, *, offering_id=None, kind='administrative_students',
                   columns=COLUMNS7):
    data = {'kind': kind}
    if offering_id is not None:
        data['offering_id'] = str(offering_id)
    return client.post(f'{API}/admin/roster-imports/preview', headers=headers, data=data,
                       files={'file': ('students.xlsx', workbook(rows, columns),
                                       'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})


def confirm(client, headers, batch, **extra):
    payload = {'preview_digest': batch['preview_digest'], **extra}
    return client.post(f"{API}/admin/batches/{batch['id']}/confirm", headers=headers, json=payload)


def create_student(client, headers, *, no, name='学生', klass_id, offering_id=None, reason='建号'):
    payload = {'student_no': no, 'real_name': name, 'role': 'student',
               'administrative_class_id': klass_id, 'reason': reason}
    if offering_id is not None:
        payload['offering_id'] = offering_id
    return client.post(f'{API}/users', headers=headers, json=payload)


def membership_class(db_session_factory, user_id):
    from app.models import AdministrativeClassMembership
    with db_session_factory() as db:
        return db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == user_id))


def audit_rows(db_session_factory, **filters):
    from app.models import AuditEvent
    with db_session_factory() as db:
        query = select(AuditEvent).order_by(AuditEvent.id)
        for key, value in filters.items():
            query = query.where(getattr(AuditEvent, key) == value)
        return [{'id': row.id, 'actor_id': row.actor_id, 'action': row.action,
                 'target_type': row.target_type, 'target_id': row.target_id,
                 'batch_id': row.batch_id, 'reason': row.reason, 'changes': row.changes}
                for row in db.scalars(query)]


def test_teacher_creates_administrative_classes_but_cannot_maintain_majors(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    majors = client.get(f'{API}/majors', headers=school.teacher_headers)
    assert majors.status_code == 200, majors.text
    assert {row['code'] for row in majors.json()['items']} == {'TAM-MAJOR'}
    created = client.post(f'{API}/administrative-classes', headers=school.teacher_headers,
                          json={'code': 'TAM-TEACHER-CLASS', 'name': '教师新建班',
                                'entry_year': 2026, 'major_id': school.major['id'],
                                'reason': '教师建班'})
    assert created.status_code == 201, created.text
    assert created.json()['code'] == 'TAM-TEACHER-CLASS'
    duplicate = client.post(f'{API}/administrative-classes', headers=school.teacher_headers,
                            json={'code': 'TAM-TEACHER-CLASS', 'name': '重复班',
                                  'entry_year': 2026, 'major_id': school.major['id']})
    assert duplicate.status_code == 409
    archived_major = client.post(f'{API}/majors', headers=school.admin_headers,
                                 json={'code': 'TAM-OLD', 'name': '归档专业'}).json()
    assert client.patch(f"{API}/majors/{archived_major['id']}", headers=school.admin_headers,
                        json={'status': 'archived', 'reason': '停用'}).status_code == 200
    rejected = client.post(f'{API}/administrative-classes', headers=school.teacher_headers,
                           json={'code': 'TAM-OLD-1', 'name': '归档专业新班',
                                 'entry_year': 2026, 'major_id': archived_major['id']})
    assert rejected.status_code == 409, rejected.text
    class_audits = [row for row in audit_rows(db_session_factory, action='administrative_class.create')
                    if row['actor_id'] == school.teacher.id]
    assert len(class_audits) == 1
    assert class_audits[0]['reason'] == '教师建班'
    assert 'reason' not in class_audits[0]['changes']
    assert class_audits[0]['changes']['actor_role'] == 'teacher'
    # Teachers may not create majors, edit/archive classes or touch rosters.
    assert client.post(f'{API}/majors', headers=school.teacher_headers,
                       json={'code': 'X', 'name': '越权专业'}).status_code == 403
    assert client.patch(f"{API}/administrative-classes/{school.klass['id']}",
                        headers=school.teacher_headers,
                        json={'status': 'archived', 'reason': '越权归档'}).status_code == 403
    assert client.post(f"{API}/administrative-classes/{school.klass['id']}/students",
                       headers=school.teacher_headers,
                       json={'student_ids': [school.outsider.id], 'reason': '越权加入'}).status_code == 403


def test_teacher_creation_requires_class_and_audits_every_change(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    missing = client.post(f'{API}/users', headers=school.teacher_headers,
                          json={'student_no': 'TAM001', 'real_name': '无班学生', 'role': 'student'})
    assert missing.status_code == 422
    assert missing.json()['detail']['code'] == 'ADMINISTRATIVE_CLASS_REQUIRED'
    no_reason = client.post(f'{API}/users', headers=school.teacher_headers,
                            json={'student_no': 'TAM001', 'real_name': '无因学生', 'role': 'student',
                                  'administrative_class_id': school.klass['id']})
    assert no_reason.status_code == 422
    assert no_reason.json()['detail']['code'] == 'REASON_REQUIRED'
    non_student = client.post(f'{API}/users', headers=school.teacher_headers,
                              json={'username': 'TAM-TEACHER-B', 'password': 'Passw0rd!',
                                    'real_name': '越权教师', 'role': 'teacher'})
    assert non_student.status_code == 403
    assert non_student.json()['detail']['code'] == 'TARGET_ROLE_FORBIDDEN'
    created = create_student(client, school.teacher_headers, no='TAM001', name='班级学生',
                             klass_id=school.klass['id'], reason='课堂建号')
    assert created.status_code == 201, created.text
    student = created.json()
    assert student['must_change_password'] is True
    assert membership_class(db_session_factory, student['id']) == school.klass['id']
    with db_session_factory() as db:
        assert db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.student_id == student['id'])) is None
    creates = audit_rows(db_session_factory, action='user.create')
    assert creates[0]['actor_id'] == school.teacher.id
    assert creates[0]['reason'] == '课堂建号'
    assert creates[0]['changes'] == {'administrative_class_id': school.klass['id'],
                                     'actor_role': 'teacher'}
    assigns = audit_rows(db_session_factory, action='administrative_class.assign')
    assert assigns[0]['actor_id'] == school.teacher.id
    assert assigns[0]['reason'] == '课堂建号'
    assert assigns[0]['changes'] == {'from_class_id': None, 'to_class_id': school.klass['id'],
                                     'actor_role': 'teacher'}
    deliveries = client.get(f'{API}/admin/credential-deliveries', headers=school.teacher_headers,
                            params={'user_id': student['id']}).json()['items']
    assert len(deliveries) == 1 and deliveries[0]['available'] is True
    # Optional quick enrolment into the caller's own writable offering.
    with_offering = create_student(client, school.teacher_headers, no='TAM002', name='快捷入班',
                                   klass_id=school.klass['id'], offering_id=school.offering['id'],
                                   reason='快捷入班')
    assert with_offering.status_code == 201, with_offering.text
    with db_session_factory() as db:
        enrollment = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.student_id == with_offering.json()['id']))
        assert enrollment is not None and enrollment.origin == 'manual'
        assert enrollment.offering_id == school.offering['id']
    added = audit_rows(db_session_factory, action='offering.students.add')
    assert added and added[0]['changes']['created'] is True
    foreign = create_student(client, school.teacher_headers, no='TAM003', name='越权入班',
                             klass_id=school.klass['id'],
                             offering_id=school.peer_offering['id'], reason='越权入班')
    assert foreign.status_code == 403


def test_admin_creates_unassigned_students_and_can_assign_class(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    unassigned = client.post(f'{API}/users', headers=school.admin_headers,
                             json={'student_no': 'TAM010', 'real_name': '未分班学生',
                                   'role': 'student'})
    assert unassigned.status_code == 201, unassigned.text
    assert membership_class(db_session_factory, unassigned.json()['id']) is None
    assigned = client.post(f'{API}/users', headers=school.admin_headers,
                           json={'student_no': 'TAM011', 'real_name': '管理员分班',
                                 'role': 'student', 'administrative_class_id': school.klass['id'],
                                 'reason': '管理员分班'})
    assert assigned.status_code == 201, assigned.text
    assert membership_class(db_session_factory, assigned.json()['id']) == school.klass['id']
    invalid = client.post(f'{API}/users', headers=school.admin_headers,
                          json={'username': 'TAM012', 'password': 'Passw0rd!',
                                'real_name': '非法分班', 'role': 'teacher',
                                'administrative_class_id': school.klass['id']})
    assert invalid.status_code == 422


def test_teacher_import_template_and_auto_class_creation(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    template = client.get(f'{API}/admin/roster-imports/template', headers=school.teacher_headers,
                          params={'kind': 'administrative_students'})
    assert template.status_code == 200
    book = load_workbook(BytesIO(template.content), read_only=True)
    try:
        headers = list(next(book.active.iter_rows(min_row=1, max_row=1, values_only=True)))
    finally:
        book.close()
    assert headers == COLUMNS7
    batch = preview_import(client, school.teacher_headers, [
        ['TAM100', '已有班学生', '计算机学院', school.klass['code'], '', '', ''],
        ['TAM101', '新班学生一', '计算机学院', 'AUTO-1', '自动一班', 'TAM-MAJOR', '2026'],
        ['TAM102', '新班学生二', '计算机学院', 'AUTO-1', '自动一班', 'TAM-MAJOR', '2026'],
    ])
    assert batch.status_code == 200, batch.text
    batch = batch.json()
    assert batch['scope']['class_policy'] == 'required'
    assert batch['scope']['offering_id'] is None
    assert batch['summary']['new_classes'] == 1
    assert batch['summary']['new_accounts'] == 3
    assert batch['summary']['memberships'] == 3
    no_password = confirm(client, school.teacher_headers, batch, reason='批量建号')
    assert no_password.status_code == 422
    assert no_password.json()['detail']['code'] == 'CURRENT_PASSWORD_REQUIRED'
    no_reason = confirm(client, school.teacher_headers, batch, current_password='Passw0rd!')
    assert no_reason.status_code == 422
    assert no_reason.json()['detail']['code'] == 'REASON_REQUIRED'
    accepted = confirm(client, school.teacher_headers, batch,
                       current_password='Passw0rd!', reason='批量建号')
    assert accepted.status_code == 202, accepted.text
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch['id']).status == 'succeeded'
        auto = db.scalar(select(AdministrativeClass).where(AdministrativeClass.code == 'AUTO-1'))
        assert auto is not None
        assert (auto.name, auto.entry_year, auto.major_id) == ('自动一班', 2026, school.major['id'])
        ids = {}
        for no in ('TAM100', 'TAM101', 'TAM102'):
            user = db.scalar(select(User).where(User.student_no == no))
            assert user is not None and user.must_change_password is True
            ids[no] = user.id
        assert db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == school.offering['id'])) is None
    assert membership_class(db_session_factory, ids['TAM100']) == school.klass['id']
    assert membership_class(db_session_factory, ids['TAM101']) == auto.id
    class_creates = [row for row in audit_rows(db_session_factory, action='administrative_class.create')
                     if row['batch_id'] == batch['id']]
    assert len(class_creates) == 1
    assert class_creates[0]['actor_id'] == school.teacher.id
    assert class_creates[0]['batch_id'] == batch['id']
    assert class_creates[0]['reason'] == '批量建号'
    assert class_creates[0]['changes']['actor_role'] == 'teacher'
    user_creates = [row for row in audit_rows(db_session_factory, action='user.create')
                    if row['batch_id'] == batch['id']]
    assert len(user_creates) == 3
    assert all(row['reason'] == '批量建号' for row in user_creates)
    assert all(row['changes']['actor_role'] == 'teacher' for row in user_creates)
    assigns = [row for row in audit_rows(db_session_factory, action='administrative_class.assign')
               if row['batch_id'] == batch['id']]
    assert len(assigns) == 3
    assert all(row['changes']['actor_role'] == 'teacher' for row in assigns)
    completes = audit_rows(db_session_factory, action='batch.complete')
    assert completes[0]['changes']['new_classes'] == 1
    assert completes[0]['changes']['actor_role'] == 'teacher'
    exported = client.post(f"{API}/admin/batches/{batch['id']}/credentials",
                           headers=school.teacher_headers, json={'current_password': 'Passw0rd!'})
    assert exported.status_code == 200, exported.text


def test_teacher_import_rejects_missing_class_and_incomplete_metadata(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    missing_code = preview_import(client, school.teacher_headers,
                                  [['TAM200', '缺编码', '', '', '', '', '']])
    assert missing_code.status_code == 200
    missing_code = missing_code.json()
    assert missing_code['summary']['errors'] >= 1
    assert missing_code['summary']['new_classes'] == 0
    unknown_no_metadata = preview_import(
        client, school.teacher_headers, [['TAM201', '缺元数据', '', 'UNKNOWN-1', '', '', '']])
    assert unknown_no_metadata.status_code == 200
    assert unknown_no_metadata.json()['summary']['errors'] >= 1
    partial_metadata = preview_import(
        client, school.teacher_headers,
        [['TAM202', '元数据不全', '', 'UNKNOWN-2', '只填班名', '', '']])
    assert partial_metadata.json()['summary']['errors'] >= 1
    archived_major = client.post(f'{API}/majors', headers=school.admin_headers,
                                 json={'code': 'TAM-OLD-2', 'name': '归档专业二'}).json()
    assert client.patch(f"{API}/majors/{archived_major['id']}", headers=school.admin_headers,
                        json={'status': 'archived', 'reason': '停用'}).status_code == 200
    archived_major_class = preview_import(
        client, school.teacher_headers,
        [['TAM203', '归档专业', '', 'UNKNOWN-3', '归档班', 'TAM-OLD-2', '2026']])
    assert archived_major_class.json()['summary']['errors'] >= 1
    conflicting = preview_import(client, school.teacher_headers, [
        ['TAM204', '定义一', '', 'AUTO-2', '自动二班', 'TAM-MAJOR', '2026'],
        ['TAM205', '定义二', '', 'AUTO-2', '另一个班名', 'TAM-MAJOR', '2026'],
    ])
    assert conflicting.status_code == 200
    assert conflicting.json()['summary']['errors'] >= 1
    blocked = confirm(client, school.teacher_headers, conflicting.json(),
                      current_password='Passw0rd!', reason='冲突导入')
    assert blocked.status_code == 409
    assert blocked.json()['detail']['code'] == 'PREVIEW_ERRORS'
    with db_session_factory() as db:
        assert db.scalar(select(AdministrativeClass).where(
            AdministrativeClass.code == 'AUTO-2')) is None
        assert db.scalar(select(User).where(User.student_no == 'TAM200')) is None


def test_teacher_import_with_offering_enrolls_and_audits(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM300', '入班学生', '计算机学院', school.klass['code'], '', '', ''],
    ], offering_id=school.offering['id'])
    assert batch.status_code == 200, batch.text
    batch = batch.json()
    assert batch['scope']['offering_id'] == school.offering['id']
    assert batch['summary']['enrolled'] == 1
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='名单入班').status_code == 202
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        user = db.scalar(select(User).where(User.student_no == 'TAM300'))
        assert user is not None
        enrollment = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == school.offering['id'],
            OfferingEnrollment.student_id == user.id))
        assert enrollment is not None and enrollment.origin == 'manual'
        user_id = user.id
    assert membership_class(db_session_factory, user_id) == school.klass['id']
    aggregated = [row for row in audit_rows(db_session_factory, action='offering.students.add')
                  if row['batch_id'] == batch['id']]
    assert len(aggregated) == 1
    assert aggregated[0]['changes']['source'] == 'import'
    assert aggregated[0]['batch_id'] == batch['id']
    assert aggregated[0]['reason'] == '名单入班'
    assert aggregated[0]['changes']['actor_role'] == 'teacher'


def test_admin_legacy_import_contract_is_unchanged(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.admin_headers, [['TAM400', '未分班导入', '', '']],
                           columns=COLUMNS4)
    assert batch.status_code == 200, batch.text
    batch = batch.json()
    assert batch['scope']['class_policy'] == 'optional'
    assert batch['summary']['new_classes'] == 0
    accepted = confirm(client, school.admin_headers, batch, reason='旧导入确认')
    assert accepted.status_code == 202, accepted.text
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        user = db.scalar(select(User).where(User.student_no == 'TAM400'))
        assert user is not None
        user_id = user.id
    assert membership_class(db_session_factory, user_id) is None
    unknown = preview_import(client, school.admin_headers,
                             [['TAM401', '未知班', '', 'NO-SUCH-CLASS']], columns=COLUMNS4)
    assert unknown.json()['summary']['errors'] >= 1
    blocked = confirm(client, school.admin_headers, unknown.json(), reason='未知班确认')
    assert blocked.status_code == 409
    assert blocked.json()['detail']['code'] == 'PREVIEW_ERRORS'


def test_teacher_batch_ownership_and_review_matrix_isolation(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    teacher_batch = preview_import(client, school.teacher_headers, [
        ['TAM500', '教师批次', '', school.klass['code'], '', '', '']]).json()
    peer_batch = preview_import(client, school.peer_headers, [
        ['TAM501', '他人批次', '', school.klass['code'], '', '', '']]).json()
    mine = client.get(f'{API}/admin/batches', headers=school.teacher_headers).json()
    assert {row['id'] for row in mine['items']} == {teacher_batch['id']}
    assert mine['total'] == 1
    detail = client.get(f"{API}/admin/batches/{peer_batch['id']}", headers=school.teacher_headers)
    assert detail.status_code == 404 and detail.json()['detail']['code'] == 'BATCH_NOT_FOUND'
    denied = confirm(client, school.teacher_headers, peer_batch,
                     current_password='Passw0rd!', reason='越权确认')
    assert denied.status_code == 404
    assert client.get(f"{API}/admin/batches/{peer_batch['id']}/report",
                      headers=school.teacher_headers).status_code == 404
    with db_session_factory() as db:
        assert db.get(AdminBatch, peer_batch['id']).status == 'preview'
    wrong_reauth = confirm(client, school.teacher_headers, teacher_batch,
                           current_password='IncorrectPassword!', reason='错误复核')
    assert wrong_reauth.status_code == 422
    assert wrong_reauth.json()['detail']['code'] == 'CURRENT_PASSWORD_INVALID'
    with db_session_factory() as db:
        unchanged = db.get(AdminBatch, teacher_batch['id'])
        assert unchanged.status == 'preview' and unchanged.reason is None
    own = client.get(f"{API}/admin/batches/{teacher_batch['id']}", headers=school.teacher_headers).json()
    assert 'offering' not in own


def test_worker_revoked_actor_leaves_no_class_account_or_membership(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM600', '撤权学生', '', 'AUTO-REVOKE', '撤权班', 'TAM-MAJOR', '2026']]).json()
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='撤权前确认').status_code == 202
    disabled = client.patch(f"{API}/users/{school.teacher.id}/status", headers=school.admin_headers,
                            json={'status': 'disabled'})
    assert disabled.status_code == 200, disabled.text
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        saved = db.get(AdminBatch, batch['id'])
        assert saved.status == 'failed'
        assert saved.error_code == 'ACTOR_UNAVAILABLE'
        assert db.scalar(select(AdministrativeClass).where(
            AdministrativeClass.code == 'AUTO-REVOKE')) is None
        assert db.scalar(select(User).where(User.student_no == 'TAM600')) is None
    assert audit_rows(db_session_factory, action='administrative_class.create')[1:] == []
    assert audit_rows(db_session_factory, action='batch.complete') == []
    confirmed = audit_rows(db_session_factory, action='batch.confirm')
    assert len(confirmed) == 1 and confirmed[0]['reason'] == '撤权前确认'


def test_worker_read_only_offering_fails_without_class_or_account(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM700', '关学期学生', '', 'AUTO-CLOSED', '关学期班', 'TAM-MAJOR', '2026']],
        offering_id=school.offering['id']).json()
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='关学期前确认').status_code == 202
    with db_session_factory() as db:
        db.get(AcademicTerm, school.term_id).status = 'closed'
        db.commit()
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        saved = db.get(AdminBatch, batch['id'])
        assert saved.status == 'failed'
        assert saved.error_code == 'OFFERING_READ_ONLY'
        assert db.scalar(select(AdministrativeClass).where(
            AdministrativeClass.code == 'AUTO-CLOSED')) is None
        assert db.scalar(select(User).where(User.student_no == 'TAM700')) is None
    assert audit_rows(db_session_factory, action='batch.complete') == []


def test_worker_class_conflict_rolls_back_without_partial_rows(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM800', '冲突排期学生', '', 'AUTO-CONFLICT', '冲突班', 'TAM-MAJOR', '2026']]).json()
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='冲突前确认').status_code == 202
    # The same code is created by another operator after confirmation; the
    # worker must detect the stale definition and write nothing else.
    assert client.post(f'{API}/administrative-classes', headers=school.admin_headers,
                       json={'code': 'AUTO-CONFLICT', 'name': '抢先建立班',
                             'entry_year': 2026, 'major_id': school.major['id']}).status_code == 201
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        saved = db.get(AdminBatch, batch['id'])
        assert saved.status == 'conflict'
        assert saved.error_code == 'PREVIEW_CHANGED'
        assert db.scalar(select(User).where(User.student_no == 'TAM800')) is None
        assert db.scalar(select(AdministrativeClass).where(
            AdministrativeClass.code == 'AUTO-CONFLICT')).name == '抢先建立班'


def test_worker_import_lock_order_is_actor_policy_batch_offering(
        client, db_session_factory, test_settings, monkeypatch):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM900', '锁序学生', '', school.klass['code'], '', '', '']],
        offering_id=school.offering['id']).json()
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='锁序测试').status_code == 202
    from app.services import account_batch_service as worker
    calls = []
    original_actor = worker._lock_batch_actor
    original_policy = worker.accounts.lock_policy
    original_batch = worker.owned_batch
    original_offering = worker._batch_offering

    def record_actor(db, batch_id):
        calls.append('actor')
        return original_actor(db, batch_id)

    def record_policy(db):
        calls.append('policy')
        return original_policy(db)

    def record_batch(db, batch_id, token):
        calls.append('batch')
        return original_batch(db, batch_id, token)

    def record_offering(db, batch, actor):
        calls.append('offering')
        return original_offering(db, batch, actor)

    monkeypatch.setattr(worker, '_lock_batch_actor', record_actor)
    monkeypatch.setattr(worker.accounts, 'lock_policy', record_policy)
    monkeypatch.setattr(worker, 'owned_batch', record_batch)
    monkeypatch.setattr(worker, '_batch_offering', record_offering)
    run_worker(db_session_factory, test_settings)
    first_actor = calls.index('actor')
    assert calls[first_actor:first_actor + 4] == ['actor', 'policy', 'batch', 'offering']
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch['id']).status == 'succeeded'


def test_teacher_audit_and_credential_isolation(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    created = create_student(client, school.teacher_headers, no='TAM950', name='审计学生',
                             klass_id=school.klass['id'], reason='审计建号')
    assert created.status_code == 201, created.text
    admin_created = client.post(f'{API}/users', headers=school.admin_headers,
                                json={'student_no': 'TAM951', 'real_name': '管理员学生',
                                      'role': 'student'})
    assert admin_created.status_code == 201
    teacher_items = client.get(f'{API}/admin/audit-events', headers=school.teacher_headers,
                               params={'action': 'user.create'}).json()['items']
    assert teacher_items
    assert all(item['actor_id'] == school.teacher.id for item in teacher_items)
    assert all(item['actor_role'] == 'teacher' for item in teacher_items)
    target = next(item for item in teacher_items if item['target_id'] == str(created.json()['id']))
    assert target['target_label'] == 'TAM950 审计学生'
    admin_items = client.get(f'{API}/admin/audit-events', headers=school.admin_headers,
                             params={'action': 'user.create'}).json()['items']
    assert {item['actor_id'] for item in admin_items} == {school.teacher.id, school.admin.id}
    admin_deliveries = client.get(f'{API}/admin/credential-deliveries', headers=school.admin_headers,
                                  params={'user_id': admin_created.json()['id']}).json()['items']
    assert len(admin_deliveries) == 1
    hidden = client.get(f'{API}/admin/credential-deliveries', headers=school.teacher_headers,
                        params={'user_id': admin_created.json()['id']}).json()['items']
    assert hidden == []
    denied = client.post(f"{API}/admin/credential-deliveries/{admin_deliveries[0]['id']}/export",
                         headers=school.teacher_headers, json={'current_password': 'Passw0rd!'})
    assert denied.status_code == 404
    assert denied.json()['detail']['code'] == 'CREDENTIAL_NOT_FOUND'
    teacher_delivery = client.get(f'{API}/admin/credential-deliveries', headers=school.teacher_headers,
                                  params={'user_id': created.json()['id']}).json()['items']
    assert len(teacher_delivery) == 1 and teacher_delivery[0]['available'] is True
    admin_export = client.post(f"{API}/admin/credential-deliveries/{teacher_delivery[0]['id']}/export",
                               headers=school.admin_headers, json={'current_password': 'Passw0rd!'})
    assert admin_export.status_code == 200, admin_export.text


def test_worker_pending_password_change_blocks_execution(client, db_session_factory, test_settings):
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM960', '未改密教师', '', school.klass['code'], '', '', '']]).json()
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='未改密确认').status_code == 202
    with db_session_factory() as db:
        db.get(User, school.teacher.id).must_change_password = True
        db.commit()
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        saved = db.get(AdminBatch, batch['id'])
        assert saved.status == 'failed'
        assert saved.error_code == 'ACTOR_UNAVAILABLE'
        assert db.scalar(select(User).where(User.student_no == 'TAM960')) is None


def test_worker_class_unique_conflict_aborts_whole_import(
        client, db_session_factory, test_settings, monkeypatch):
    from app.models import AdminBatchItem
    from app.services import account_batch_service as worker
    school = school_setup(client, db_session_factory, test_settings)
    batch = preview_import(client, school.teacher_headers, [
        ['TAM980', '唯一冲突学生', '', 'AUTO-DUP', '重复班', 'TAM-MAJOR', '2026']]).json()
    assert confirm(client, school.teacher_headers, batch,
                   current_password='Passw0rd!', reason='唯一冲突确认').status_code == 202
    # Another operator creates the class between confirmation and execution.
    assert client.post(f'{API}/administrative-classes', headers=school.admin_headers,
                       json={'code': 'AUTO-DUP', 'name': '抢先重复班',
                             'entry_year': 2026, 'major_id': school.major['id']}).status_code == 201
    # Replay the accepted preview inside the worker so the unique constraint
    # (not the digest recheck) is the failing step.
    with db_session_factory() as db:
        saved = db.get(AdminBatch, batch['id'])
        items = list(db.scalars(select(AdminBatchItem).where(
            AdminBatchItem.batch_id == batch['id']).order_by(AdminBatchItem.row_number)))
        stale_results = [item.result for item in items]
        stale_summary, stale_digest = saved.summary, saved.preview_digest
    monkeypatch.setattr(worker, 'preflight',
                        lambda *args, **kwargs: (stale_results, stale_summary, stale_digest))
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        saved = db.get(AdminBatch, batch['id'])
        assert saved.status == 'conflict'
        assert saved.error_code == 'PREVIEW_CHANGED'
        assert db.scalar(select(User).where(User.student_no == 'TAM980')) is None
        assert db.scalar(select(AdministrativeClass).where(
            AdministrativeClass.code == 'AUTO-DUP')).name == '抢先重复班'
    assert audit_rows(db_session_factory, action='batch.complete') == []


def test_audit_events_sort_by_created_at_and_filter_by_time_range(client, db_session_factory, test_settings):
    """A05：审计事件默认按操作时间倒序，支持时间正序/编号倒序与时间范围筛选。"""
    from datetime import datetime, timezone
    from app.models import AuditEvent

    school = school_setup(client, db_session_factory, test_settings)
    with db_session_factory() as db:
        # 刻意让更大 id 对应更早年份，复现跨年种子记录按 id 排序导致时间乱序的问题
        e_2025 = AuditEvent(
            actor_id=school.admin.id, action='password.change', target_type='user',
            target_id='9001', created_at=datetime(2025, 9, 12, 15, 59, 45, tzinfo=timezone.utc),
        )
        e_2024 = AuditEvent(
            actor_id=school.admin.id, action='password.change', target_type='user',
            target_id='9002', created_at=datetime(2024, 8, 30, 14, 39, 7, tzinfo=timezone.utc),
        )
        e_2023 = AuditEvent(
            actor_id=school.admin.id, action='password.change', target_type='user',
            target_id='9003', created_at=datetime(2023, 8, 23, 17, 32, 8, tzinfo=timezone.utc),
        )
        db.add_all([e_2025, e_2024, e_2023])
        db.commit()
        ids = (e_2025.id, e_2024.id, e_2023.id)

    base = f'{API}/admin/audit-events'
    # 默认 time_desc：2025 -> 2024 -> 2023（即使 2023 的 id 最大）
    desc = client.get(base, headers=school.admin_headers, params={'action': 'password.change'})
    assert desc.status_code == 200, desc.text
    assert desc.json()['sort'] == 'time_desc'
    assert [item['target_id'] for item in desc.json()['items']] == ['9001', '9002', '9003']
    assert desc.json()['items'][0]['actor_name']

    # time_asc：2023 -> 2024 -> 2025
    asc = client.get(base, headers=school.admin_headers, params={'action': 'password.change', 'sort': 'time_asc'})
    assert asc.status_code == 200, asc.text
    assert [item['target_id'] for item in asc.json()['items']] == ['9003', '9002', '9001']

    # id_desc：按记录编号倒序（最大 id 在前）
    by_id = client.get(base, headers=school.admin_headers, params={'action': 'password.change', 'sort': 'id_desc'})
    assert by_id.status_code == 200, by_id.text
    assert [item['id'] for item in by_id.json()['items']] == sorted(ids, reverse=True)

    # 时间范围筛选：仅 2024 年记录
    ranged = client.get(base, headers=school.admin_headers, params={
        'action': 'password.change',
        'start_at': '2024-01-01T00:00:00Z',
        'end_at': '2024-12-31T23:59:59Z',
    })
    assert ranged.status_code == 200, ranged.text
    assert [item['target_id'] for item in ranged.json()['items']] == ['9002']

    # 非法时间范围：start_at > end_at 返回 422
    invalid = client.get(base, headers=school.admin_headers, params={
        'start_at': '2025-10-01T00:00:00Z',
        'end_at': '2025-09-01T00:00:00Z',
    })
    assert invalid.status_code == 422
    assert invalid.json()['detail']['code'] == 'INVALID_TIME_RANGE'
