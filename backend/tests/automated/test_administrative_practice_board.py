"""Administrative ranking uses current roster, never course-group score copies."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.models import (AcademicTerm, Course, CourseOffering,
                        OfferingEnrollment, TeachingClass)
from app.models.practice import PracticeStudentStat
from conftest import auth_header, create_user, login
from test_administrative_classes import make_context, add

BASE = '/api/v1'


@pytest.fixture()
def ranking(client, db_session_factory):
    context = make_context(client, db_session_factory)
    admin, student, teacher, header, major, (klass, other) = context
    peer = create_user(db_session_factory, 'administrative-peer', 'student', real_name='未任课同班学生')
    stranger = create_user(db_session_factory, 'administrative-stranger', 'student', real_name='另一行政班学生')
    add(client, header, klass, student); add(client, header, klass, peer); add(client, header, other, stranger)
    with db_session_factory() as db:
        term = AcademicTerm(code='RANKTERM', name='教学学期', start_date=date(2026, 9, 1), end_date=date(2027, 1, 1), status='active')
        db.add(term); db.flush()
        legacy = TeachingClass(academic_term_id=term.id, code='OLD-RANK', name='旧授课班')
        course = Course(title='Python合班课', teacher_id=teacher.id, status='published')
        db.add_all([legacy, course]); db.flush()
        offering = CourseOffering(course_id=course.id, academic_term_id=term.id, teaching_class_id=legacy.id,
                                  teacher_id=teacher.id, status='active')
        db.add(offering); db.flush()
        db.add(OfferingEnrollment(offering_id=offering.id, student_id=student.id, status='active',
                                  active_scope_key=f'{course.id}:{term.id}:{student.id}'))
        for actor, score in [(student, 80), (peer, 100), (stranger, 90)]:
            db.add(PracticeStudentStat(student_id=actor.id, scope_kind='platform', scope_id=0,
                                       board_kind='deterministic', solved_count=1, total_score=score,
                                       avg_score=score, achieved_at=datetime(2026, 10, 1, tzinfo=timezone.utc)))
        # A stale legacy offering stat must not get added a second time.
        db.add(PracticeStudentStat(student_id=student.id, scope_kind='offering', scope_id=offering.id,
                                   board_kind='deterministic', solved_count=1, total_score=999, avg_score=999))
        db.commit()
        offering_id, term_id = offering.id, term.id
    return context, peer, stranger, offering_id, term_id


def test_teacher_reads_whole_administrative_rank_but_not_roster(client, ranking):
    context, peer, _, _, _ = ranking
    _, student, teacher, _, _, (klass, other) = context
    header = auth_header(login(client, teacher.username)[0])
    scopes = client.get(BASE + '/practice/social/scopes', headers=header).json()
    assert [item['id'] for item in scopes['items']] == [klass['id']]
    response = client.get(BASE + '/practice/social/leaderboard', headers=header,
                          params={'scope': 'administrative_class', 'scope_id': klass['id']})
    assert response.status_code == 200, response.text
    board = response.json()
    assert board['total'] == 2
    assert [row['total_score'] for row in board['items']] == [100, 80]
    assert board['items'][0]['display_name'] == peer.real_name
    assert board['me'] is None
    assert board['podium'] == board['items']
    assert all(set(row) == {'rank', 'display_name', 'solved_count', 'total_score', 'avg_score', 'achieved_at', 'is_me'} for row in board['items'])
    assert client.get(f'{BASE}/administrative-classes/{klass["id"]}/students', headers=header).status_code == 403
    assert client.get(BASE + '/practice/social/leaderboard', headers=header,
                      params={'scope': 'administrative_class', 'scope_id': other['id']}).status_code == 403
    assert client.put(BASE + '/practice/social/me/opt-in', headers=header, json={'opt_in': True}).status_code == 403


def test_student_class_rank_does_not_require_platform_opt_in(client, ranking):
    context, _, _, _, _ = ranking
    _, student, _, _, _, (klass, other) = context
    header = auth_header(login(client, student.username)[0])
    profile = client.get(BASE + '/users/me/profile', headers=header).json()
    assert profile['administrative_class']['id'] == klass['id']
    assert profile['administrative_class']['entry_year'] == 2024
    platform = client.get(BASE + '/practice/social/leaderboard', headers=header).json()
    assert platform['total'] == 0
    board = client.get(BASE + '/practice/social/leaderboard', headers=header,
                       params={'scope': 'administrative_class', 'view': 'me'}).json()
    assert board['me']['total_score'] == 80 and board['me']['rank'] == 2
    assert len(board['window']) == 2 and len(board['podium']) == 2
    assert client.get(BASE + '/practice/social/leaderboard', headers=header,
                      params={'scope': 'administrative_class', 'scope_id': other['id']}).status_code == 403


@pytest.mark.parametrize('change', ['transfer', 'remove_course', 'close_term', 'archive_offering'])
def test_teacher_scope_is_recomputed_after_relationship_change(client, db_session_factory, ranking, change):
    context, _, _, offering_id, term_id = ranking
    _, student, teacher, admin_header, _, (klass, other) = context
    header = auth_header(login(client, teacher.username)[0])
    if change == 'transfer':
        assert client.post(f'{BASE}/administrative-classes/{klass["id"]}/transfer', headers=admin_header,
                           json={'student_ids': [student.id], 'target_class_id': other['id'], 'reason': '确认转班'}).status_code == 200
    else:
        with db_session_factory() as db:
            if change == 'remove_course':
                member = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == offering_id))
                member.status, member.active_scope_key = 'removed', None
            elif change == 'close_term':
                db.get(AcademicTerm, term_id).status = 'closed'
            else:
                db.get(CourseOffering, offering_id).status = 'archived'
            db.commit()
    assert client.get(BASE + '/practice/social/leaderboard', headers=header,
                      params={'scope': 'administrative_class', 'scope_id': klass['id']}).status_code == 403
    if change == 'transfer':
        teacher_board = client.get(BASE + '/practice/social/leaderboard', headers=header,
                                   params={'scope': 'administrative_class', 'scope_id': other['id']}).json()
        assert sorted(row['total_score'] for row in teacher_board['items']) == [80, 90]
        with db_session_factory() as db:
            assert db.scalar(select(PracticeStudentStat.total_score).where(
                PracticeStudentStat.student_id == student.id, PracticeStudentStat.scope_kind == 'platform')) == 80
            assert db.scalar(select(OfferingEnrollment.status).where(OfferingEnrollment.student_id == student.id)) == 'active'


def test_unassigned_student_can_read_platform_but_not_class(client, db_session_factory):
    student = create_user(db_session_factory, 'unassigned-practice', 'student')
    header = auth_header(login(client, student.username)[0])
    assert client.get(BASE + '/practice/social/scopes', headers=header).json() == {'items': [], 'current_class_id': None}
    response = client.get(BASE + '/practice/social/leaderboard', headers=header, params={'scope': 'administrative_class'})
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'ADMINISTRATIVE_CLASS_UNASSIGNED'
    assert client.get(BASE + '/practice/social/leaderboard', headers=header).status_code == 200
    assert client.get(BASE + '/users/me/profile', headers=header).json()['administrative_class'] is None
