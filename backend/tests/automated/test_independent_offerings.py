"""Course rosters are independent, previewed sets of students across administrative classes."""
from datetime import date

import pytest
from sqlalchemy import select

from app.models import (AcademicTerm, AdministrativeClassMembership, Course, CourseEnrollment,
                        OfferingEnrollment, CourseOffering, AuditEvent)
from conftest import create_user, auth_header, login
from test_administrative_classes import make_context, add

BASE = '/api/v1'


@pytest.fixture()
def school(client, db_session_factory):
    context = make_context(client, db_session_factory)
    admin, student, teacher, header, major, classes = context
    peer = create_user(db_session_factory, 'cross-class-peer', 'student')
    add(client, header, classes[0], student)
    add(client, header, classes[1], peer)
    with db_session_factory() as db:
        old = AcademicTerm(code='OLD-CLOSED', name='旧学期', start_date=date(2025, 1, 1), end_date=date(2025, 6, 1), status='closed')
        current = AcademicTerm(code='CURRENT', name='当前学期', start_date=date(2026, 9, 1), end_date=date(2027, 1, 1), status='active')
        db.add_all([old, current]); db.flush()
        course = Course(title='Python共享课程', teacher_id=teacher.id, academic_term_id=old.id, status='published')
        db.add(course); db.commit()
        cid, tid = course.id, current.id
    response = client.post(BASE + '/offerings', headers=header,
                           json={'course_id': cid, 'academic_term_id': tid, 'teacher_id': teacher.id,
                                 'code': 'PY-A', 'name': 'Python A班'})
    assert response.status_code == 201, response.text
    return context, peer, cid, tid, response.json()


def preview(client, header, offering, classes, students=None):
    response = client.post(f'{BASE}/offerings/{offering["id"]}/students/preview', headers=header,
                           json={'administrative_class_ids': [c['id'] for c in classes], 'student_ids': students or []})
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, header, offering, selection):
    return client.post(f'{BASE}/offerings/{offering["id"]}/students', headers=header,
                       json={'preview_id': selection['preview_id'], 'reason': '确认合班授课名单'})


def test_cross_class_roster_preview_is_idempotent_and_not_continuously_synced(client, db_session_factory, school):
    context, peer, _, _, offering = school
    _, student, _, header, _, classes = context
    assert offering['teaching_class_id'] is None
    assert offering['class_name'] == 'Python A班'
    plan = preview(client, header, offering, classes, [student.id])
    assert plan['summary'] == {'selected': 2, 'add': 2, 'already_present': 0, 'conflicts': 0}
    assert confirm(client, header, offering, plan).status_code == 200
    assert confirm(client, header, offering, plan).json()['already_applied'] is True
    listed = next(row for row in client.get(BASE + '/offerings', headers=header).json()['items']
                  if row['id'] == offering['id'])
    assert listed['student_count'] == 2
    with db_session_factory() as db:
        before = list(db.execute(select(OfferingEnrollment.student_id, OfferingEnrollment.status, OfferingEnrollment.active_scope_key)))
        assert len(before) == 2
        assert len(list(db.scalars(select(AuditEvent).where(AuditEvent.action == 'offering.students.add')))) == 1
    client.post(f'{BASE}/administrative-classes/{classes[0]["id"]}/transfer', headers=header,
                json={'student_ids': [student.id], 'target_class_id': classes[1]['id'], 'reason': '行政转班'})
    late = create_user(db_session_factory, 'late-class-student', 'student')
    add(client, header, classes[1], late)
    with db_session_factory() as db:
        assert before == list(db.execute(select(OfferingEnrollment.student_id, OfferingEnrollment.status, OfferingEnrollment.active_scope_key)))
    supplemental = preview(client, header, offering, classes)
    assert supplemental['summary'] == {'selected': 3, 'add': 1, 'already_present': 2, 'conflicts': 0}


def test_changed_admin_roster_invalidates_preview_without_partial_enrollment(client, db_session_factory, school):
    context, _, _, _, offering = school
    _, _, _, header, _, classes = context
    plan = preview(client, header, offering, classes)
    late = create_user(db_session_factory, 'preview-change-student', 'student')
    add(client, header, classes[0], late)
    result = confirm(client, header, offering, plan)
    assert result.status_code == 409 and result.json()['detail']['code'] == 'ROSTER_CHANGED'
    with db_session_factory() as db:
        assert list(db.scalars(select(OfferingEnrollment))) == []


def test_other_group_conflict_prevents_whole_batch(client, db_session_factory, school):
    context, _, cid, tid, offering = school
    _, student, teacher, header, _, classes = context
    second = client.post(BASE + '/offerings', headers=header,
                         json={'course_id': cid, 'academic_term_id': tid, 'teacher_id': teacher.id,
                               'code': 'PY-B', 'name': 'Python B班'}).json()
    assert client.post(f'{BASE}/offerings/{second["id"]}/students', headers=header,
                       json={'student_ids': [student.id], 'reason': '加入B班'}).status_code == 200
    plan = preview(client, header, offering, classes)
    assert plan['summary']['conflicts'] == 1
    assert confirm(client, header, offering, plan).status_code == 409
    with db_session_factory() as db:
        assert list(db.scalars(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == offering['id']))) == []


def test_removing_one_term_keeps_other_term_and_administrative_identity(client, db_session_factory, school):
    context, _, cid, _, offering = school
    _, student, teacher, header, _, classes = context
    assert confirm(client, header, offering, preview(client, header, offering, classes)).status_code == 200
    with db_session_factory() as db:
        term = AcademicTerm(code='NEXT', name='下一学期', start_date=date(2027, 2, 1), end_date=date(2027, 7, 1), status='active')
        db.add(term); db.commit(); tid = term.id
    next_offering = client.post(BASE + '/offerings', headers=header,
                               json={'course_id': cid, 'academic_term_id': tid, 'teacher_id': teacher.id,
                                     'code': 'PY-A', 'name': '新学期A班'}).json()
    assert client.post(f'{BASE}/offerings/{next_offering["id"]}/students', headers=header,
                       json={'student_ids': [student.id], 'reason': '新学期重修'}).status_code == 200
    removed = client.request('DELETE', f'{BASE}/offerings/{offering["id"]}/students/{student.id}',
                             headers=header, json={'reason': '退出原教学班'})
    assert removed.status_code == 200, removed.text
    with db_session_factory() as db:
        assert db.scalar(select(CourseEnrollment.status).where(CourseEnrollment.student_id == student.id)) == 'enrolled'
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student.id)) == classes[0]['id']
    student_header = auth_header(login(client, student.username)[0])
    rows = client.get(BASE + '/offerings', headers=student_header).json()['items']
    assert [row['id'] for row in rows] == [next_offering['id']]


def test_teacher_manages_only_own_offering_roster(client, db_session_factory, school):
    context, peer, cid, tid, offering = school
    _, student, teacher, admin_header, _, classes = context
    owner = auth_header(login(client, teacher.username)[0])
    outsider = create_user(db_session_factory, 'roster-outsider-teacher', 'teacher')
    outsider_header = auth_header(login(client, outsider.username)[0])
    own_second = client.post(BASE + '/offerings', headers=admin_header,
                             json={'course_id': cid, 'academic_term_id': tid, 'teacher_id': teacher.id,
                                   'code': 'PY-B', 'name': 'Python B班'})
    assert own_second.status_code == 201, own_second.text
    foreign = client.post(BASE + '/offerings', headers=admin_header,
                          json={'course_id': cid, 'academic_term_id': tid, 'teacher_id': outsider.id,
                                'code': 'PY-C', 'name': 'Python C班'})
    assert foreign.status_code == 201, foreign.text
    # 他人的教学班：预览、加人、移出与转班全部拒绝。
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students/preview', headers=outsider_header,
                       json={'administrative_class_ids': [classes[0]['id']]}).status_code == 403
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students', headers=outsider_header,
                       json={'student_ids': [peer.id], 'reason': '越权加入'}).status_code == 403
    assert client.request('DELETE', f'{BASE}/offerings/{offering["id"]}/students/{student.id}',
                          headers=outsider_header, json={'reason': '越权移出'}).status_code == 403
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students/{student.id}/transfer',
                       headers=outsider_header,
                       json={'destination_offering_id': own_second.json()['id'],
                             'reason': '越权转班'}).status_code == 403
    # 本人教学班：教师可预览并确认名单。
    plan = preview(client, owner, offering, classes)
    assert plan['summary'] == {'selected': 2, 'add': 2, 'already_present': 0, 'conflicts': 0}
    assert confirm(client, owner, offering, plan).status_code == 200
    listed = client.get(f'{BASE}/offerings/{offering["id"]}/students', headers=owner).json()['items']
    assert {row['id'] for row in listed} == {student.id, peer.id}
    # 本人班间可转班；转入他人教学班仍被拒绝。
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students/{student.id}/transfer',
                       headers=owner,
                       json={'destination_offering_id': own_second.json()['id'],
                             'reason': '本人班间转班'}).status_code == 200
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students/{peer.id}/transfer',
                       headers=owner,
                       json={'destination_offering_id': foreign.json()['id'],
                             'reason': '转入他人班'}).status_code == 403
    with db_session_factory() as db:
        source_member = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == offering['id'],
            OfferingEnrollment.student_id == student.id))
        target_member = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == own_second.json()['id'],
            OfferingEnrollment.student_id == student.id))
        assert (source_member.status, source_member.active_scope_key) == ('transferred', None)
        assert (target_member.status, target_member.active_scope_key) == (
            'active', f'{cid}:{tid}:{student.id}')
        projections = list(db.scalars(select(CourseEnrollment).where(
            CourseEnrollment.course_id == cid, CourseEnrollment.student_id == student.id)))
        assert len(projections) == 1
        assert (projections[0].status, projections[0].origin) == ('enrolled', 'manual')


def test_teacher_remove_reconciles_course_enrollment_projection(client, db_session_factory, school):
    context, peer, cid, tid, offering = school
    _, student, teacher, admin_header, _, classes = context
    owner = auth_header(login(client, teacher.username)[0])
    assert confirm(client, owner, offering, preview(client, owner, offering, classes)).status_code == 200
    with db_session_factory() as db:
        next_term = AcademicTerm(code='NEXT-TERM', name='下一学期',
                                 start_date=date(2027, 2, 1), end_date=date(2027, 7, 1), status='active')
        db.add(next_term); db.commit(); next_tid = next_term.id
    other = client.post(BASE + '/offerings', headers=admin_header,
                        json={'course_id': cid, 'academic_term_id': next_tid, 'teacher_id': teacher.id,
                              'code': 'PY-NEXT', 'name': '新学期A班'})
    assert other.status_code == 201, other.text
    assert client.post(f'{BASE}/offerings/{other.json()["id"]}/students', headers=admin_header,
                       json={'student_ids': [peer.id], 'reason': '新学期仍在读'}).status_code == 200
    # 移出本班但同课程其它 active 教学班仍有归属：投影保持 enrolled。
    assert client.request('DELETE', f'{BASE}/offerings/{offering["id"]}/students/{peer.id}',
                          headers=owner, json={'reason': '教师移出本班'}).status_code == 200
    with db_session_factory() as db:
        assert db.scalar(select(CourseEnrollment.status).where(
            CourseEnrollment.course_id == cid, CourseEnrollment.student_id == peer.id)) == 'enrolled'
    # 移出唯一 active 教学班：投影转为 dropped。
    assert client.request('DELETE', f'{BASE}/offerings/{offering["id"]}/students/{student.id}',
                          headers=owner, json={'reason': '教师移出唯一班级'}).status_code == 200
    with db_session_factory() as db:
        assert db.scalar(select(CourseEnrollment.status).where(
            CourseEnrollment.course_id == cid, CourseEnrollment.student_id == student.id)) == 'dropped'
        assert db.scalar(select(OfferingEnrollment.status).where(
            OfferingEnrollment.offering_id == offering['id'],
            OfferingEnrollment.student_id == student.id)) == 'removed'


def test_teacher_readd_student_with_historical_dropped_projection(client, db_session_factory, school):
    context, peer, cid, tid, offering = school
    _, student, teacher, _, _, classes = context
    owner = auth_header(login(client, teacher.username)[0])
    with db_session_factory() as db:
        db.add_all([
            CourseEnrollment(course_id=cid, student_id=student.id, status='dropped', origin='manual'),
            CourseEnrollment(course_id=cid, student_id=peer.id, status='dropped', origin='manual'),
        ])
        db.commit()
    added = client.post(f'{BASE}/offerings/{offering["id"]}/students', headers=owner,
                        json={'student_ids': [student.id], 'reason': '教师重新加入'})
    assert added.status_code == 200, added.text
    assert confirm(client, owner, offering, preview(client, owner, offering, classes[1:])).status_code == 200
    with db_session_factory() as db:
        rows = list(db.scalars(select(CourseEnrollment).where(CourseEnrollment.course_id == cid)))
        assert {row.student_id: row.status for row in rows} == {student.id: 'enrolled', peer.id: 'enrolled'}


def test_new_create_does_not_accept_legacy_class_binding(client, school):
    context, _, cid, tid, _ = school
    _, _, teacher, header, _, _ = context
    response = client.post(
        BASE + '/offerings',
        headers=header,
        json={
            'code': 'LEGACY-BIND-1',
            'name': '禁止绑定旧教学班',
            'course_id': cid,
            'academic_term_id': tid,
            'teacher_id': teacher.id,
            'teaching_class_id': 1,
        },
    )
    assert response.status_code == 422
    assert response.json()['detail']['code'] == 'LEGACY_CLASS_BINDING_FORBIDDEN'


def test_legacy_class_write_entrypoints_cannot_restore_synchronization(client, school):
    context, _, _, tid, _ = school
    _, _, _, header, _, _ = context
    result = client.post(BASE + '/teaching-classes', headers=header,
                         json={'code': 'OLD', 'name': '旧路径', 'academic_term_id': tid})
    assert result.status_code == 409
    assert result.json()['detail']['code'] == 'LEGACY_CLASS_READ_ONLY'


def test_duplicate_code_update_returns_conflict_without_altering_original(client, school):
    context, _, cid, tid, offering = school
    _, _, teacher, header, _, _ = context
    second = client.post(BASE + '/offerings', headers=header,
                         json={'course_id': cid, 'academic_term_id': tid, 'teacher_id': teacher.id,
                               'code': 'PY-B', 'name': 'B班'}).json()
    response = client.patch(f'{BASE}/offerings/{second["id"]}', headers=header,
                            json={'code': offering['code'], 'reason': '编码冲突'})
    assert response.status_code == 409
    assert client.get(f'{BASE}/offerings/{second["id"]}', headers=header).json()['code'] == 'PY-B'


def test_offering_read_only_reflects_term_and_offering_status(client, db_session_factory, school):
    context, _, _, term_id, offering = school
    header = context[3]
    assert offering['read_only'] is False
    with db_session_factory() as db:
        db.get(AcademicTerm, term_id).status = 'closed'
        db.commit()
    rows = client.get(BASE + '/offerings', headers=header).json()['items']
    row = next(row for row in rows if row['id'] == offering['id'])
    assert row['read_only'] is True
    assert row['term_status'] == 'closed'
    with db_session_factory() as db:
        db.get(AcademicTerm, term_id).status = 'active'
        db.get(CourseOffering, offering['id']).status = 'archived'
        db.commit()
    rows = client.get(BASE + '/offerings', headers=header).json()['items']
    assert next(row for row in rows if row['id'] == offering['id'])['read_only'] is True
