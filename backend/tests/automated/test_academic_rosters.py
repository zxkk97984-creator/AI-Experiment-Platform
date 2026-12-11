"""Administrative rosters search independently; course rosters use fixed previews."""
from datetime import date, timedelta

from sqlalchemy import select

from app.models import AcademicTerm, Course, CourseOffering, OfferingEnrollment
from conftest import create_user
from test_administrative_classes import add, make_context

BASE = '/api/v1'


def create_offering(client, db_session_factory, *, teacher, header, term_status='active'):
    with db_session_factory() as db:
        term = AcademicTerm(code=f'TERM-{teacher.id}', name='测试学期',
                            start_date=date.today(), end_date=date.today() + timedelta(days=100),
                            status=term_status)
        course = Course(title='课程名单搜索', teacher_id=teacher.id, status='published')
        db.add_all([term, course]); db.commit()
        course_id, term_id = course.id, term.id
    response = client.post(f'{BASE}/offerings', headers=header, json={
        'course_id': course_id, 'academic_term_id': term_id, 'teacher_id': teacher.id,
        'code': f'ROSTER-{teacher.id}', 'name': '合班授课A',
    })
    assert response.status_code == 201, response.text
    return response.json(), term_id


def preview(client, header, offering, classes, student_ids=()):
    return client.post(f'{BASE}/offerings/{offering["id"]}/students/preview', headers=header, json={
        'administrative_class_ids': [row['id'] for row in classes],
        'student_ids': list(student_ids),
    })


def test_legacy_teaching_class_roster_write_flow_is_disabled(client, db_session_factory):
    _, _, teacher, header, _, _ = make_context(client, db_session_factory)
    response = client.post(f'{BASE}/teaching-classes', headers=header, json={
        'academic_term_id': 1, 'code': 'LEGACY', 'name': '旧班',
    })
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'LEGACY_CLASS_READ_ONLY'


def test_academic_term_update_rejects_null_dates(client, db_session_factory):
    _, _, teacher, header, _, _ = make_context(client, db_session_factory)
    _, term_id = create_offering(client, db_session_factory, teacher=teacher, header=header)
    url = f'{BASE}/academic-terms/{term_id}'
    assert client.patch(url, headers=header, json={'name': '更新学期'}).status_code == 200
    for field in ('start_date', 'end_date'):
        response = client.patch(url, headers=header, json={field: None})
        assert response.status_code == 422, response.text


def test_administrative_class_student_search_filters_before_pagination(client, db_session_factory):
    _, first, _, header, _, (klass, _) = make_context(client, db_session_factory)
    extra = create_user(db_session_factory, 'admin-roster-search', 'student', real_name='搜索目标')
    with db_session_factory() as db:
        db.get(type(extra), extra.id).student_no = '20249999'
        db.commit()
    assert add(client, header, klass, first).status_code == 200
    assert add(client, header, klass, extra).status_code == 200
    response = client.get(f'{BASE}/administrative-classes/{klass["id"]}/students',
                          headers=header, params={'q': '20249999', 'page': 1, 'page_size': 1})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['total'] == 1
    assert body['items'][0]['real_name'] == '搜索目标'


def test_course_roster_preview_freezes_admin_membership(client, db_session_factory):
    _, student, teacher, header, _, (klass, _) = make_context(client, db_session_factory)
    assert add(client, header, klass, student).status_code == 200
    offering, _ = create_offering(client, db_session_factory, teacher=teacher, header=header)
    fixed = preview(client, header, offering, [klass])
    assert fixed.status_code == 200, fixed.text
    late = create_user(db_session_factory, 'late-admin-member', 'student')
    assert add(client, header, klass, late).status_code == 200
    confirmed = client.post(f'{BASE}/offerings/{offering["id"]}/students', headers=header, json={
        'preview_id': fixed.json()['preview_id'], 'reason': '确认固定课程名单',
    })
    assert confirmed.status_code == 409, confirmed.text
    assert confirmed.json()['detail']['code'] == 'ROSTER_CHANGED'
    with db_session_factory() as db:
        assert list(db.scalars(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == offering['id']))) == []
    renewed = preview(client, header, offering, [klass])
    assert renewed.status_code == 200
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students', headers=header, json={
        'preview_id': renewed.json()['preview_id'], 'reason': '重新预览后确认名单',
    }).status_code == 200
    with db_session_factory() as db:
        enrolled = set(db.scalars(select(OfferingEnrollment.student_id).where(
            OfferingEnrollment.offering_id == offering['id'], OfferingEnrollment.status == 'active')))
    assert enrolled == {student.id, late.id}


def test_closed_term_keeps_administrative_roster_writable_but_freezes_course_roster(client, db_session_factory):
    _, student, teacher, header, _, (klass, _) = make_context(client, db_session_factory)
    assert add(client, header, klass, student).status_code == 200
    offering, term_id = create_offering(client, db_session_factory, teacher=teacher, header=header)
    plan = preview(client, header, offering, [klass])
    assert plan.status_code == 200
    assert client.post(f'{BASE}/offerings/{offering["id"]}/students', headers=header, json={
        'preview_id': plan.json()['preview_id'], 'reason': '关闭前确认名单',
    }).status_code == 200
    assert client.delete(f'{BASE}/academic-terms/{term_id}', headers=header).status_code == 200
    late = create_user(db_session_factory, 'late-after-term-close', 'student')
    assert add(client, header, klass, late).status_code == 200
    frozen = preview(client, header, offering, [klass])
    assert frozen.status_code == 409
    assert frozen.json()['detail']['code'] == 'OFFERING_READ_ONLY'
    with db_session_factory() as db:
        assert db.get(CourseOffering, offering['id']).status == 'active'
        assert db.scalar(select(OfferingEnrollment.student_id).where(
            OfferingEnrollment.offering_id == offering['id'], OfferingEnrollment.status == 'active')) == student.id
