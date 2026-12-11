"""Administrative identity is unique and never grants/revokes course enrollment."""
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import (AcademicTerm, AdministrativeClassMembership, AuditEvent, Course,
                        CourseEnrollment, CourseOffering, OfferingEnrollment, TeachingClass)
from app.services.time_utils import utc_now
from conftest import auth_header, create_user, login

BASE = '/api/v1'


def make_context(client, db_session_factory):
    admin = create_user(db_session_factory, 'admin-identity', 'admin')
    student = create_user(db_session_factory, 'student-identity', 'student')
    teacher = create_user(db_session_factory, 'teacher-identity', 'teacher')
    header = auth_header(login(client, admin.username)[0])
    major = client.post(BASE + '/majors', headers=header, json={'code': 'DATA', 'name': '大数据'}).json()
    classes = []
    for code, year in [('DATA-24-2', 2024), ('DATA-25-3', 2025)]:
        response = client.post(BASE + '/administrative-classes', headers=header,
                               json={'code': code, 'name': '同名班', 'entry_year': year, 'major_id': major['id']})
        assert response.status_code == 201, response.text
        classes.append(response.json())
    return admin, student, teacher, header, major, classes


@pytest.fixture()
def context(client, db_session_factory):
    return make_context(client, db_session_factory)


def add(client, header, klass, student):
    return client.post(f'{BASE}/administrative-classes/{klass["id"]}/students', headers=header,
                       json={'student_ids': [student.id], 'reason': '管理员确认行政归属'})


def test_assign_transfer_history_and_course_independence(client, db_session_factory, context):
    admin, student, teacher, header, _, (source, target) = context
    with db_session_factory() as db:
        term = AcademicTerm(code='T', name='旧学期', start_date=date(2025, 1, 1), end_date=date(2025, 6, 1), status='closed')
        db.add(term); db.flush()
        old = TeachingClass(academic_term_id=term.id, code='OLD', name='旧班')
        course = Course(title='Python', teacher_id=teacher.id, academic_term_id=term.id, status='published')
        db.add_all([old, course]); db.flush()
        offering = CourseOffering(course_id=course.id, academic_term_id=term.id, teaching_class_id=old.id, teacher_id=teacher.id)
        db.add(offering); db.flush()
        db.add(OfferingEnrollment(offering_id=offering.id, student_id=student.id, status='active', origin='class',
                                  active_scope_key=f'{course.id}:{term.id}:{student.id}'))
        db.add(CourseEnrollment(course_id=course.id, student_id=student.id, status='enrolled', origin='class'))
        db.commit()
        before = list(db.execute(select(OfferingEnrollment.id, OfferingEnrollment.offering_id, OfferingEnrollment.status,
                                        OfferingEnrollment.active_scope_key)))
    assert add(client, header, source, student).status_code == 200
    # Existing same-class membership is an idempotent add, not another history segment.
    assert add(client, header, source, student).json() == {'added': 0, 'already_present': 1}
    conflict = add(client, header, target, student)
    assert conflict.status_code == 409
    moved = client.post(f'{BASE}/administrative-classes/{source["id"]}/transfer', headers=header,
                        json={'student_ids': [student.id], 'target_class_id': target['id'], 'reason': '跨年级转班核对'})
    assert moved.status_code == 200, moved.text
    replay = client.post(f'{BASE}/administrative-classes/{source["id"]}/transfer', headers=header,
                        json={'student_ids': [student.id], 'target_class_id': target['id'], 'reason': '重复提交'})
    assert replay.status_code == 409
    history = client.get(f'{BASE}/administrative-classes/{source["id"]}/students?history=true', headers=header).json()
    assert history['total'] == 1 and history['items'][0]['status'] == 'transferred'
    assert history['items'][0]['left_at']
    removed = client.delete(f'{BASE}/administrative-classes/{target["id"]}/students/{student.id}',
                            headers=header, params={'reason': '行政离班'})
    assert removed.status_code == 200
    with db_session_factory() as db:
        assert before == list(db.execute(select(OfferingEnrollment.id, OfferingEnrollment.offering_id,
                                                OfferingEnrollment.status, OfferingEnrollment.active_scope_key)))
        assert db.scalar(select(CourseEnrollment.status)) == 'enrolled'
        assert db.scalar(select(AdministrativeClassMembership).where(AdministrativeClassMembership.active_student_id == student.id)) is None
        assert len(list(db.scalars(select(AdministrativeClassMembership)))) == 2
        assert len(list(db.scalars(select(AuditEvent).where(AuditEvent.action == 'administrative_class.transfer')))) == 1


def test_archive_guards_and_restore(client, context):
    _, student, _, header, major, (klass, _) = context
    assert add(client, header, klass, student).status_code == 200
    response = client.patch(f'{BASE}/administrative-classes/{klass["id"]}', headers=header,
                            json={'status': 'archived', 'reason': '测试归档'})
    assert response.status_code == 409
    response = client.patch(f'{BASE}/majors/{major["id"]}', headers=header,
                            json={'status': 'archived', 'reason': '测试专业归档'})
    assert response.status_code == 409
    client.delete(f'{BASE}/administrative-classes/{klass["id"]}/students/{student.id}', headers=header, params={'reason': '离班'})
    assert client.patch(f'{BASE}/administrative-classes/{klass["id"]}', headers=header,
                        json={'status': 'archived', 'reason': '归档'}).status_code == 200
    assert add(client, header, klass, student).status_code == 409
    assert client.patch(f'{BASE}/administrative-classes/{klass["id"]}', headers=header,
                        json={'status': 'active', 'reason': '恢复'}).status_code == 200
    assert add(client, header, klass, student).status_code == 200


def test_student_cannot_read_or_write_administrative_rosters(client, context):
    _, student, _, _, _, (klass, _) = context
    header = auth_header(login(client, student.username)[0])
    for url in ['/majors', '/administrative-classes', f'/administrative-classes/{klass["id"]}/students']:
        assert client.get(BASE + url, headers=header).status_code == 403
    assert client.post(BASE + '/majors', headers=header, json={'code': 'X', 'name': '不能创建'}).status_code == 403


def test_teacher_reads_directories_and_creates_classes_only(client, db_session_factory, context):
    _, _, teacher, admin_header, major, (klass, target) = context
    header = auth_header(login(client, teacher.username)[0])
    listing = client.get(BASE + '/administrative-classes', headers=header)
    assert listing.status_code == 200, listing.text
    assert {row['code'] for row in listing.json()['items']} == {'DATA-24-2', 'DATA-25-3'}
    majors = client.get(BASE + '/majors', headers=header)
    assert majors.status_code == 200, majors.text
    assert {row['code'] for row in majors.json()['items']} == {'DATA'}
    # Teachers may create long-lived administrative classes under an active major.
    created = client.post(BASE + '/administrative-classes', headers=header,
                          json={'code': 'DATA-26-1', 'name': '教师新建班',
                                'entry_year': 2026, 'major_id': major['id'],
                                'reason': '教师建班'})
    assert created.status_code == 201, created.text
    assert created.json()['code'] == 'DATA-26-1'
    duplicate = client.post(BASE + '/administrative-classes', headers=header,
                            json={'code': 'DATA-26-1', 'name': '重复班',
                                  'entry_year': 2026, 'major_id': major['id']})
    assert duplicate.status_code == 409, duplicate.text
    with db_session_factory() as db:
        event = db.scalar(select(AuditEvent).where(
            AuditEvent.action == 'administrative_class.create').order_by(AuditEvent.id.desc()))
        assert event.actor_id == teacher.id
        assert event.reason == '教师建班'
        assert (event.changes or {}).get('actor_role') == 'teacher'
    # Archived majors can never back a new class.
    archived_major = client.post(BASE + '/majors', headers=admin_header,
                                 json={'code': 'OLD', 'name': '归档专业'}).json()
    assert client.patch(BASE + f'/majors/{archived_major["id"]}', headers=admin_header,
                        json={'status': 'archived', 'reason': '停用'}).status_code == 200
    rejected = client.post(BASE + '/administrative-classes', headers=header,
                           json={'code': 'OLD-1', 'name': '不能建', 'entry_year': 2026,
                                 'major_id': archived_major['id']})
    assert rejected.status_code == 409, rejected.text
    # Archive/maintenance and roster/migration writes remain administrator-only.
    for url in [f'/administrative-classes/{klass["id"]}/students',
                '/administrative-class-migrations']:
        assert client.get(BASE + url, headers=header).status_code == 403
    writes = [
        ('POST', '/majors', {'json': {'code': 'X', 'name': '不能创建'}}),
        ('PATCH', f'/administrative-classes/{klass["id"]}',
         {'json': {'status': 'archived', 'reason': '越权归档'}}),
        ('POST', f'/administrative-classes/{klass["id"]}/students',
         {'json': {'student_ids': [1], 'reason': '越权加入'}}),
        ('DELETE', f'/administrative-classes/{klass["id"]}/students/1', {'params': {'reason': '越权移出'}}),
        ('POST', f'/administrative-classes/{klass["id"]}/transfer',
         {'json': {'student_ids': [1], 'target_class_id': target['id'], 'reason': '越权转班'}}),
    ]
    for method, url, kwargs in writes:
        assert client.request(method, BASE + url, headers=header, **kwargs).status_code == 403


def test_db_enforces_single_active_identity_and_consistent_key(db_session_factory, context):
    _, student, _, _, _, (source, target) = context
    with db_session_factory() as db:
        db.add(AdministrativeClassMembership(administrative_class_id=source['id'], student_id=student.id,
                                            active_student_id=student.id, joined_at=utc_now()))
        db.commit()
        db.add(AdministrativeClassMembership(administrative_class_id=target['id'], student_id=student.id,
                                            active_student_id=student.id, joined_at=utc_now()))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        db.add(AdministrativeClassMembership(administrative_class_id=target['id'], student_id=student.id,
                                            active_student_id=None, joined_at=utc_now()))
        if db.get_bind().dialect.name == "mysql":
            with pytest.raises(OperationalError) as err:
                db.commit()
            assert err.value.orig.args[0] == 3819
            assert "ck_administrative_member_active_key" in str(err.value.orig)
        else:
            with pytest.raises(IntegrityError):
                db.commit()
        db.rollback()


def test_search_pagination_unique_code_and_blank_validation(client, context):
    _, _, _, header, major, _ = context
    body = client.get(BASE + '/administrative-classes', headers=header,
                      params={'entry_year': 2025, 'page_size': 1}).json()
    assert body['total'] == 1 and body['items'][0]['code'] == 'DATA-25-3'
    assert client.post(BASE + '/majors', headers=header, json={'code': 'DATA', 'name': '重复'}).status_code == 409
    assert client.post(BASE + '/majors', headers=header, json={'code': '  ', 'name': '空白'}).status_code == 422
    assert client.post(BASE + '/administrative-classes', headers=header,
                       json={'code': 'BAD', 'name': '错误年级', 'major_id': major['id'], 'entry_year': 24}).status_code == 422
