"""空教学班发布实验后自动生成的无快照成绩簿草稿不应锁死教学班归档（BUG-08）。

覆盖：
1. 0 名在籍学生的空教学班发布实验产生自动成绩簿草稿后，归档可正常成功；
2. 有在籍学生的教学班发布实验后，归档仍被 409 UNPUBLISHED_GRADEBOOKS 拦截；
3. 学生全部移出但保留人工分数记录时，归档仍被拦截；
4. 已有已发布快照后又产生未发布修订时，归档仍被拦截。
"""
from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.models import AcademicTerm, Course, ExperimentModule, NotebookTemplate, NotebookTemplateVersion, TeachingClass
from app.models.gradebook import Gradebook, GradebookSnapshot
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services.offering_service import enroll_student
from conftest import auth_header, create_user, login, make_template_version

API_OFFERINGS = '/api/v1/offerings'
API_GRADEBOOKS = '/api/v1/gradebooks'


def _published_module(factory, teacher_id, name):
    version_id = make_template_version(factory)
    with factory() as db:
        version = db.get(NotebookTemplateVersion, version_id)
        template = db.get(NotebookTemplate, version.template_id)
        template.status, template.current_version_id = 'published', version_id
        module = ExperimentModule(name=name, status='published', owner_id=teacher_id,
                                  template_id=version.template_id)
        db.add(module)
        db.commit()
        return module.id


def _world(factory, client, *, suffix, student_count=0):
    admin = create_user(factory, f'empty-archive-admin-{suffix}', 'admin')
    teacher = create_user(factory, f'empty-archive-teacher-{suffix}', 'teacher')
    students = [create_user(factory, f'empty-archive-student-{suffix}-{index}', 'student')
                for index in range(student_count)]
    with factory() as db:
        term = AcademicTerm(code=f'EA-TERM-{suffix}', name=f'归档学期-{suffix}',
                            start_date=date.today() - timedelta(days=30),
                            end_date=date.today() + timedelta(days=90), status='active')
        db.add(term)
        db.flush()
        course = Course(title=f'空班归档课程-{suffix}', teacher_id=teacher.id,
                        status='published', academic_term_id=term.id)
        db.add(course)
        db.flush()
        klass = TeachingClass(academic_term_id=term.id, code=f'EA-CLS-{suffix}',
                              name=f'归档班-{suffix}', status='active')
        db.add(klass)
        db.flush()
        offering = CourseOffering(course_id=course.id, academic_term_id=term.id,
                                  teaching_class_id=klass.id, teacher_id=teacher.id,
                                  code=f'EA-OFF-{suffix}', name=f'教学班-{suffix}', status='active')
        db.add(offering)
        db.flush()
        for student in students:
            enroll_student(db, offering, student.id)
        db.commit()
        values = {'offering': offering.id, 'course': course.id, 'term': term.id}
    return SimpleNamespace(
        admin=admin, teacher=teacher, students=students,
        admin_headers=auth_header(login(client, admin.username)[0]),
        teacher_headers=auth_header(login(client, teacher.username)[0]),
        **values,
    )


def _release_experiment(client, world, db_session_factory):
    module_id = _published_module(db_session_factory, world.teacher.id, '空班发布实验')
    response = client.post(f'{API_OFFERINGS}/{world.offering}/experiments',
                           headers=world.teacher_headers,
                           json={'entry_kind': 'module', 'entry_id': module_id,
                                 'status': 'published',
                                 'gradebook_binding': {'enabled': True, 'category_key': 'labs'}})
    assert response.status_code == 200, response.text
    return response.json()['id']


def test_empty_offering_archive_succeeds_after_experiment_release_creates_draft(
        client, db_session_factory):
    world = _world(db_session_factory, client, suffix='empty', student_count=0)
    _release_experiment(client, world, db_session_factory)

    with db_session_factory() as db:
        assert db.scalar(select(OfferingEnrollment.id).where(
            OfferingEnrollment.offering_id == world.offering,
            OfferingEnrollment.status == 'active')) is None
        book = db.scalar(select(Gradebook).where(Gradebook.offering_id == world.offering))
        assert book is not None
        assert book.published_snapshot_id is None
        assert db.scalar(select(GradebookSnapshot.id).where(
            GradebookSnapshot.gradebook_id == book.id)) is None

    archived = client.patch(f'{API_OFFERINGS}/{world.offering}',
                            headers=world.admin_headers,
                            json={'status': 'archived', 'reason': '空教学班归档'})
    assert archived.status_code == 200, archived.text
    assert archived.json()['status'] == 'archived'


def test_offering_with_students_still_blocks_archive_on_unpublished_draft(
        client, db_session_factory):
    world = _world(db_session_factory, client, suffix='roster', student_count=2)
    _release_experiment(client, world, db_session_factory)

    with db_session_factory() as db:
        book = db.scalar(select(Gradebook).where(Gradebook.offering_id == world.offering))
        assert book is not None and book.published_snapshot_id is None
        active_count = len(list(db.scalars(select(OfferingEnrollment.id).where(
            OfferingEnrollment.offering_id == world.offering,
            OfferingEnrollment.status == 'active'))))
        assert active_count == 2

    blocked = client.patch(f'{API_OFFERINGS}/{world.offering}',
                           headers=world.admin_headers,
                           json={'status': 'archived', 'reason': '未发布成绩阻止归档'})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['detail']['code'] == 'UNPUBLISHED_GRADEBOOKS'


def test_removed_student_with_manual_score_still_blocks_archive(client, db_session_factory):
    world = _world(db_session_factory, client, suffix='scores', student_count=1)
    student_id = world.students[0].id
    config = [{'key': 'regular', 'title': '平时', 'weight': '100', 'weight_mode': 'custom',
               'columns': [{'key': 'main', 'title': '人工分项', 'weight': '100',
                            'source_kind': 'manual'}]}]
    saved = client.put(f'{API_GRADEBOOKS}/offerings/{world.offering}/config',
                       headers=world.teacher_headers,
                       json={'expected_revision': 0, 'categories': config})
    if saved.status_code == 409 and saved.json().get('detail', {}).get('code') == 'GRADEBOOK_CONFIG_CONFIRM':
        token = saved.json()['detail']['fields']['confirmation'][0]
        saved = client.put(f'{API_GRADEBOOKS}/offerings/{world.offering}/config',
                           headers=world.teacher_headers,
                           json={'expected_revision': 0, 'categories': config, 'confirmation': token})
    assert saved.status_code == 200, saved.text
    revision = saved.json()['revision']
    scored = client.patch(f'{API_GRADEBOOKS}/offerings/{world.offering}/entries',
                          headers=world.teacher_headers,
                          json={'expected_revision': revision, 'entries': [
                              {'student_id': student_id, 'column_key': 'main',
                               'state': 'scored', 'score': '88'}]})
    assert scored.status_code == 200, scored.text
    removed = client.delete(f'{API_OFFERINGS}/{world.offering}/students/{student_id}',
                            headers=world.admin_headers, json={'reason': '退课核对'})
    assert removed.status_code == 200, removed.text
    with db_session_factory() as db:
        assert db.scalar(select(OfferingEnrollment.id).where(
            OfferingEnrollment.offering_id == world.offering,
            OfferingEnrollment.status == 'active')) is None
        book = db.scalar(select(Gradebook).where(Gradebook.offering_id == world.offering))
        assert book is not None and book.published_snapshot_id is None

    blocked = client.patch(f'{API_OFFERINGS}/{world.offering}',
                           headers=world.admin_headers,
                           json={'status': 'archived', 'reason': '保留人工成绩阻止归档'})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['detail']['code'] == 'UNPUBLISHED_GRADEBOOKS'


def test_published_snapshot_with_newer_edits_still_blocks_archive(client, db_session_factory):
    world = _world(db_session_factory, client, suffix='snapshot', student_count=0)
    actor_id = world.teacher.id
    with db_session_factory() as db:
        book = Gradebook(offering_id=world.offering, revision=2)
        db.add(book)
        db.flush()
        snapshot = GradebookSnapshot(
            id=f'ea-snapshot-{world.offering}', gradebook_id=book.id, revision=1,
            kind='published', payload={'book_revision': 1, 'rows': []},
            payload_hash='1' * 64, reason='已发布版本', actor_id=actor_id,
        )
        db.add(snapshot)
        db.flush()
        book.published_snapshot_id = snapshot.id
        db.commit()
        book_id = book.id

    blocked = client.patch(f'{API_OFFERINGS}/{world.offering}',
                           headers=world.admin_headers,
                           json={'status': 'archived', 'reason': '已发布后有未发布修改'})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['detail']['code'] == 'UNPUBLISHED_GRADEBOOKS'
    fields = blocked.json()['detail'].get('fields', {})
    assert [item['gradebook_id'] for item in fields.get('items', [])] == [book_id]
