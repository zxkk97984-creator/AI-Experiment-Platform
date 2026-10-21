"""Course authority and legacy projection semantics after administrative separation."""
import pytest
from sqlalchemy import select

from app.models import CourseEnrollment
from app.models.teaching import OfferingEnrollment
from conftest import auth_header, create_course_db, create_user, login

API = '/api/v1'


@pytest.fixture()
def roster(client, db_session_factory):
    admin = create_user(db_session_factory, 'roster-admin', 'admin')
    teacher = create_user(db_session_factory, 'roster-teacher', 'teacher')
    student = create_user(db_session_factory, 'roster-student', 'student')
    admin_headers = auth_header(login(client, admin.username)[0])
    teacher_headers = auth_header(login(client, teacher.username)[0])
    student_headers = auth_header(login(client, student.username)[0])
    term = client.post(f'{API}/academic-terms', headers=admin_headers, json={
        'code': '2026-FALL', 'name': 'Fall', 'start_date': '2026-09-01',
        'end_date': '2027-01-20', 'status': 'active',
    })
    assert term.status_code == 201, term.text
    course_id = create_course_db(db_session_factory, teacher_username=teacher.username,
                                 academic_term_id=term.json()['id'], status='published', visibility='public')
    offering = client.post(f'{API}/offerings', headers=admin_headers, json={
        'course_id': course_id, 'academic_term_id': term.json()['id'], 'teacher_id': teacher.id,
        'code': 'CS-A', 'name': '计算机A班',
    })
    assert offering.status_code == 201, offering.text
    return {
        'student': student, 'admin': admin_headers, 'teacher': teacher_headers,
        'headers': student_headers, 'offering_id': offering.json()['id'],
        'course_id': course_id, 'term_id': term.json()['id'],
    }


def _manual_add(client, roster):
    response = client.post(f"{API}/offerings/{roster['offering_id']}/students", headers=roster['admin'],
                           json={'student_ids': [roster['student'].id], 'reason': '管理员批准加入课程'})
    assert response.status_code == 200, response.text


def test_self_enrollment_requires_offering_and_respects_manual_roster(client, db_session_factory, roster):
    student_id, course_id = roster['student'].id, roster['course_id']
    assert client.post(f'{API}/courses/{course_id}/enroll', headers=roster['headers']).status_code == 403
    _manual_add(client, roster)
    response = client.post(f'{API}/courses/{course_id}/enroll', headers=roster['headers'])
    assert response.status_code in (200, 201), response.text
    with db_session_factory() as db:
        row = db.scalar(select(CourseEnrollment).where(CourseEnrollment.course_id == course_id,
                                                      CourseEnrollment.student_id == student_id))
        assert (row.status, row.origin) == ('enrolled', 'manual')
        authority = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == roster['offering_id'],
            OfferingEnrollment.student_id == student_id))
        assert (authority.status, authority.origin) == ('active', 'manual')
    assert client.delete(f'{API}/courses/{course_id}/enroll', headers=roster['headers']).status_code == 409


def test_manual_offering_removal_syncs_projection_and_blocks_self_return(client, db_session_factory, roster):
    student_id, course_id = roster['student'].id, roster['course_id']
    _manual_add(client, roster)
    removed = client.request('DELETE', f"{API}/offerings/{roster['offering_id']}/students/{student_id}",
                             headers=roster['admin'], json={'reason': '管理员移出课程'})
    assert removed.status_code == 200, removed.text
    assert client.post(f'{API}/courses/{course_id}/enroll', headers=roster['headers']).status_code == 403
    with db_session_factory() as db:
        row = db.scalar(select(CourseEnrollment).where(CourseEnrollment.course_id == course_id,
                                                      CourseEnrollment.student_id == student_id))
        assert row.status == 'dropped'


def test_new_offering_roster_reactivates_previous_self_withdrawal(client, db_session_factory, roster):
    student_id, course_id = roster['student'].id, roster['course_id']
    with db_session_factory() as db:
        db.add(CourseEnrollment(course_id=course_id, student_id=student_id, status='dropped', origin='self'))
        db.commit()
    _manual_add(client, roster)
    with db_session_factory() as db:
        row = db.scalar(select(CourseEnrollment).where(CourseEnrollment.course_id == course_id,
                                                      CourseEnrollment.student_id == student_id))
        assert (row.status, row.origin) == ('enrolled', 'manual')


@pytest.mark.parametrize('operation', ['add', 'remove'])
def test_archived_offering_freezes_membership(client, db_session_factory, roster, operation):
    student_id = roster['student'].id
    if operation == 'remove':
        _manual_add(client, roster)
    archived = client.patch(f"{API}/offerings/{roster['offering_id']}", headers=roster['admin'],
                            json={'status': 'archived', 'reason': '停止授课'})
    assert archived.status_code == 200, archived.text
    if operation == 'add':
        response = client.post(f"{API}/offerings/{roster['offering_id']}/students", headers=roster['admin'],
                               json={'student_ids': [student_id], 'reason': '不应加入'})
    else:
        response = client.request('DELETE', f"{API}/offerings/{roster['offering_id']}/students/{student_id}",
                                  headers=roster['admin'], json={'reason': '不应移出'})
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'OFFERING_READ_ONLY'


def test_offering_membership_survives_administrative_transfer(client, db_session_factory, roster):
    student = roster['student']
    major = client.post(f'{API}/majors', headers=roster['admin'], json={'code': 'DATA', 'name': '大数据'}).json()
    classes = []
    for number in (1, 2):
        classes.append(client.post(f'{API}/administrative-classes', headers=roster['admin'], json={
            'code': f'DATA-{number}', 'name': f'{number}班', 'entry_year': 2024, 'major_id': major['id'],
        }).json())
    add = client.post(f"{API}/administrative-classes/{classes[0]['id']}/students", headers=roster['admin'],
                      json={'student_ids': [student.id], 'reason': '初次分班'})
    assert add.status_code == 200, add.text
    _manual_add(client, roster)
    moved = client.post(f"{API}/administrative-classes/{classes[0]['id']}/transfer", headers=roster['admin'],
                        json={'student_ids': [student.id], 'target_class_id': classes[1]['id'], 'reason': '行政转班'})
    assert moved.status_code == 200, moved.text
    with db_session_factory() as db:
        authority = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == roster['offering_id'],
            OfferingEnrollment.student_id == student.id))
        assert (authority.status, authority.origin) == ('active', 'manual')


@pytest.mark.parametrize('removed', [False, True])
def test_legacy_csv_import_neither_grants_offering_nor_restores_removed_projection(client, roster, removed):
    student = roster['student']
    _manual_add(client, roster)
    if removed:
        response = client.request('DELETE', f"{API}/offerings/{roster['offering_id']}/students/{student.id}",
                                  headers=roster['admin'], json={'reason': '人工移出'})
        assert response.status_code == 200
    denied = client.post(f"{API}/courses/{roster['course_id']}/students/import", headers=roster['teacher'],
                         files={'file': ('roster.csv', f'username\n{student.username}\n'.encode(), 'text/csv')})
    assert denied.status_code == 409
    assert denied.json()['detail']['code'] == 'COURSE_ROSTER_MOVED'
    response = client.post(f"{API}/courses/{roster['course_id']}/students/import", headers=roster['admin'],
                           files={'file': ('roster.csv', f'username\n{student.username}\n'.encode(), 'text/csv')})
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'COURSE_ROSTER_MOVED'
