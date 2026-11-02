"""Teachers may open offerings only for courses they own, always as themselves."""
import pytest
from sqlalchemy import select

from app.models import AuditEvent
from conftest import auth_header, create_course_db, create_user, login

BASE = '/api/v1'


@pytest.fixture()
def school(client, db_session_factory):
    admin = create_user(db_session_factory, 'creator-admin', 'admin')
    teacher_a = create_user(db_session_factory, 'creator-teacher-a', 'teacher')
    teacher_b = create_user(db_session_factory, 'creator-teacher-b', 'teacher')
    admin_header = auth_header(login(client, admin.username)[0])

    def term(code, status, start_date, end_date):
        response = client.post(BASE + '/academic-terms', headers=admin_header, json={
            'code': code, 'name': code, 'start_date': start_date, 'end_date': end_date, 'status': status})
        assert response.status_code == 201, response.text
        return response.json()['id']

    term_id = term('2026-FALL', 'active', '2026-09-01', '2027-01-20')
    closed_term_id = term('2025-FALL', 'closed', '2025-09-01', '2026-01-20')
    return {
        'admin': admin, 'teacher_a': teacher_a, 'teacher_b': teacher_b,
        'admin_header': admin_header,
        'teacher_a_header': auth_header(login(client, teacher_a.username)[0]),
        'teacher_b_header': auth_header(login(client, teacher_b.username)[0]),
        'term_id': term_id, 'closed_term_id': closed_term_id,
        'course_a': create_course_db(db_session_factory, teacher_username=teacher_a.username,
                                     title='教师A的课程', academic_term_id=term_id, status='published'),
        'course_b': create_course_db(db_session_factory, teacher_username=teacher_b.username,
                                     title='教师B的课程', academic_term_id=term_id, status='published'),
        'closed_course': create_course_db(db_session_factory, teacher_username=teacher_a.username,
                                          title='旧学期课程', academic_term_id=closed_term_id, status='published'),
    }


def payload(course_id, term_id, teacher_id, *, code='A-01', status='active'):
    return {'code': code, 'name': f'{code} 教学班', 'course_id': course_id,
            'academic_term_id': term_id, 'teacher_id': teacher_id, 'status': status}


def create(client, header, body):
    return client.post(BASE + '/offerings', headers=header, json=body)


def test_teacher_creates_offering_for_own_course(client, db_session_factory, school):
    response = create(client, school['teacher_a_header'],
                      payload(school['course_a'], school['term_id'], school['teacher_a'].id))
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body['teacher_id'], body['status']) == (school['teacher_a'].id, 'active')
    assert body['course_id'] == school['course_a']
    listed = client.get(BASE + '/offerings', headers=school['teacher_a_header']).json()['items']
    assert body['id'] in {row['id'] for row in listed}
    detail = client.get(f'{BASE}/offerings/{body["id"]}', headers=school['teacher_a_header'])
    assert detail.status_code == 200
    assert detail.json()['teacher_id'] == school['teacher_a'].id
    with db_session_factory() as db:
        event = db.scalar(select(AuditEvent).where(
            AuditEvent.action == 'offering.create', AuditEvent.target_id == str(body['id'])))
        assert event.actor_id == school['teacher_a'].id
        assert event.changes['actor_role'] == 'teacher'


def test_teacher_cannot_open_offering_for_another_teachers_course(client, school):
    response = create(client, school['teacher_a_header'],
                      payload(school['course_b'], school['term_id'], school['teacher_a'].id, code='B-01'))
    assert response.status_code == 403
    assert response.json()['detail']['code'] == 'FORBIDDEN'


def test_teacher_cannot_delegate_offering_to_another_teacher(client, school):
    response = create(client, school['teacher_a_header'],
                      payload(school['course_a'], school['term_id'], school['teacher_b'].id))
    assert response.status_code == 403
    assert response.json()['detail']['code'] == 'FORBIDDEN'
    # 管理员把本人课程的教学班分配给其他教师的行为不变。
    admin_created = create(client, school['admin_header'],
                           payload(school['course_a'], school['term_id'], school['teacher_b'].id))
    assert admin_created.status_code == 201, admin_created.text
    assert admin_created.json()['teacher_id'] == school['teacher_b'].id


def test_teacher_create_in_closed_term_rejected(client, school):
    response = create(client, school['teacher_a_header'],
                      payload(school['closed_course'], school['closed_term_id'],
                              school['teacher_a'].id, code='OLD-01'))
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'OFFERING_READ_ONLY'


def test_duplicate_offering_code_returns_conflict(client, school):
    assert create(client, school['teacher_a_header'],
                  payload(school['course_a'], school['term_id'], school['teacher_a'].id)).status_code == 201
    duplicate = create(client, school['teacher_a_header'],
                       payload(school['course_a'], school['term_id'], school['teacher_a'].id))
    assert duplicate.status_code == 409
    assert duplicate.json()['detail']['code'] == 'OFFERING_CONFLICT'


def test_pending_assignment_offering_remains_admin_only(client, school):
    teacher_attempt = create(client, school['teacher_a_header'],
                             payload(school['course_a'], school['term_id'], school['teacher_a'].id,
                                     code='PEND-01', status='pending_assignment'))
    assert teacher_attempt.status_code == 403
    assert teacher_attempt.json()['detail']['code'] == 'FORBIDDEN'
    admin_created = create(client, school['admin_header'],
                           payload(school['course_a'], school['term_id'], school['teacher_b'].id,
                                   code='PEND-01', status='pending_assignment'))
    assert admin_created.status_code == 201, admin_created.text
    assert admin_created.json()['status'] == 'pending_assignment'
    assert admin_created.json()['teacher_id'] == school['teacher_b'].id
