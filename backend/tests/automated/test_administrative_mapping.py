"""Legacy mappings require explicit choices and never merge teaching records."""
from datetime import date

import pytest
from sqlalchemy import select, func

from app.models import (AcademicTerm, AdministrativeClassMembership, AuditEvent, Course, CourseOffering,
                        LegacyAdministrativeClassMapping, OfferingEnrollment, TeachingClass, TeachingClassStudent)
from conftest import auth_header, login
from test_administrative_classes import make_context

BASE = '/api/v1/administrative-class-migrations'


@pytest.fixture()
def source(client, db_session_factory):
    context = make_context(client, db_session_factory)
    _, student, teacher, header, _, classes = context
    with db_session_factory() as db:
        terms, old_classes = [], []
        for i in range(2):
            term = AcademicTerm(code=f'LEGACY-TERM-{i}', name=f'旧学期{i}', start_date=date(2025+i, 1, 1),
                                end_date=date(2025+i, 6, 1), status='closed' if i == 0 else 'active')
            db.add(term); db.flush(); terms.append(term)
            old = TeachingClass(academic_term_id=term.id, code='OLD-SAME-CODE', name='同名旧班', status='active')
            db.add(old); db.flush(); old_classes.append(old)
            db.add(TeachingClassStudent(teaching_class_id=old.id, student_id=student.id, status='active'))
        course = Course(title='同一课程', teacher_id=teacher.id, status='published')
        db.add(course); db.flush()
        for term, old in zip(terms, old_classes):
            offering = CourseOffering(course_id=course.id, academic_term_id=term.id, teaching_class_id=old.id,
                                      teacher_id=teacher.id, code=f'LEGACY-{term.id}', name='历史教学班', status='active')
            db.add(offering); db.flush()
            db.add(OfferingEnrollment(offering_id=offering.id, student_id=student.id, status='active',
                                      active_scope_key=f'{course.id}:{term.id}:{student.id}'))
        db.commit()
        ids = [old.id for old in old_classes]
    return context, ids


def preview(client, header, pairs, assignments=None):
    response = client.post(BASE + '/preview', headers=header,
                           json={'mappings': [{'legacy_class_id': old, 'administrative_class_id': new} for old, new in pairs],
                                 'assignments': assignments or []})
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, header, plan):
    return client.post(BASE + '/confirm', headers=header,
                       json={'preview_id': plan['preview_id'], 'reason': '管理员核对专业年级及当前归属'})


def test_multiple_terms_map_to_one_class_without_merging_courses(client, db_session_factory, source):
    context, old_ids = source
    _, student, _, header, _, classes = context
    with db_session_factory() as db:
        offerings_before = list(db.execute(select(CourseOffering.id, CourseOffering.academic_term_id, CourseOffering.teaching_class_id)))
        members_before = list(db.execute(select(OfferingEnrollment.id, OfferingEnrollment.offering_id, OfferingEnrollment.student_id)))
    plan = preview(client, header, [(old, classes[0]['id']) for old in old_ids])
    assert plan['summary'] == {'students': 1, 'assign': 1, 'unchanged': 0, 'conflicts': 0}
    assert confirm(client, header, plan).status_code == 200
    assert confirm(client, header, plan).json()['already_applied'] is True
    second = preview(client, header, [(old, classes[0]['id']) for old in old_ids])
    assert second['summary']['unchanged'] == 1
    assert confirm(client, header, second).status_code == 200
    with db_session_factory() as db:
        assert offerings_before == list(db.execute(select(CourseOffering.id, CourseOffering.academic_term_id, CourseOffering.teaching_class_id)))
        assert members_before == list(db.execute(select(OfferingEnrollment.id, OfferingEnrollment.offering_id, OfferingEnrollment.student_id)))
        assert db.scalar(select(func.count()).select_from(AdministrativeClassMembership)) == 1
        assert db.scalar(select(func.count()).select_from(LegacyAdministrativeClassMapping)) == 2
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == 'administrative_migration.map')) == 2
    inventory = client.get(BASE, headers=header).json()
    assert inventory['unmapped_classes'] == 0 and inventory['unassigned_students'] == 0


def test_ambiguous_old_membership_requires_explicit_current_assignment(client, db_session_factory, source):
    context, old_ids = source
    _, student, _, header, _, classes = context
    pairs = [(old_ids[0], classes[0]['id']), (old_ids[1], classes[1]['id'])]
    plan = preview(client, header, pairs)
    assert plan['summary']['conflicts'] == 1
    assert confirm(client, header, plan).status_code == 409
    chosen = preview(client, header, pairs, [{'student_id': student.id, 'administrative_class_id': classes[1]['id']}])
    assert chosen['summary']['conflicts'] == 0
    assert confirm(client, header, chosen).status_code == 200
    with db_session_factory() as db:
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student.id)) == classes[1]['id']


def test_selecting_only_one_legacy_class_cannot_silently_choose_current_identity(client, source):
    context, old_ids = source
    _, student, _, header, _, classes = context
    plan = preview(client, header, [(old_ids[0], classes[0]['id'])])
    assert plan['summary']['conflicts'] == 1
    assert '尚未映射' in plan['items'][0]['message']
    explicit = preview(client, header, [(old_ids[0], classes[0]['id'])],
                       [{'student_id': student.id, 'administrative_class_id': classes[0]['id']}])
    assert confirm(client, header, explicit).status_code == 200


def test_mapping_confirmation_rechecks_changes_and_does_not_overwrite_existing_identity(client, db_session_factory, source):
    context, old_ids = source
    _, student, _, header, _, classes = context
    plan = preview(client, header, [(old, classes[0]['id']) for old in old_ids])
    response = client.post(f'/api/v1/administrative-classes/{classes[1]["id"]}/students', headers=header,
                           json={'student_ids': [student.id], 'reason': '其他管理员已经核对当前归属'})
    assert response.status_code == 200
    assert confirm(client, header, plan).status_code == 409
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(LegacyAdministrativeClassMapping)) == 0
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student.id)) == classes[1]['id']


def test_nonadmin_cannot_read_mapping_inventory_or_preview(client, source):
    context, old_ids = source
    _, student, teacher, _, _, classes = context
    for user in [student, teacher]:
        header = auth_header(login(client, user.username)[0])
        assert client.get(BASE, headers=header).status_code == 403
        assert client.post(BASE + '/preview', headers=header, json={'mappings': [
            {'legacy_class_id': old_ids[0], 'administrative_class_id': classes[0]['id']}]}).status_code == 403
