"""Student course navigation keeps stable IDs and read-only historical results."""
from app import models
from app.models.teaching import CourseOffering, OfferingEnrollment
from conftest import auth_header, create_user, login
from sqlalchemy import select
from test_gradebook import case, column, edit, publish, save, scored, single_config  # noqa: F401
from test_school_offerings import school  # noqa: F401


def test_gradebook_offerings_include_course_id_and_keep_student_scope(client, case):  # noqa: F811
    response = client.get('/api/v1/gradebooks/offerings', headers=case.student_headers)
    assert response.status_code == 200, response.text
    assert [(item['id'], item['course_id']) for item in response.json()['items']] == [(case.offering, case.course)]
    assert case.other_offering not in [item['id'] for item in response.json()['items']]
    teacher = client.get('/api/v1/gradebooks/offerings', headers=case.headers)
    assert teacher.json()['items'][0]['course_id'] == case.course


def test_course_catalog_and_content_use_offering_membership_not_projection(client, case, db_session_factory):  # noqa: F811
    with db_session_factory() as db:
        assert db.scalar(select(models.CourseEnrollment.id).where(
            models.CourseEnrollment.course_id == case.course,
            models.CourseEnrollment.student_id == case.student.id)) is None
    catalog = client.get('/api/v1/courses', headers=case.student_headers)
    assert catalog.status_code == 200, catalog.text
    item = next(row for row in catalog.json()['items'] if row['id'] == case.course)
    assert item['is_enrolled'] is True and item['can_enroll'] is False
    assert [(row['id'], row['class_name'], row['term_name']) for row in item['course_offerings']] == [
        (case.offering, 'Class one', 'Term')]
    detail = client.get(f'/api/v1/courses/{case.course}', headers=case.student_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()['is_enrolled'] is True
    assert detail.json()['course_offerings'][0]['id'] == case.offering


def test_course_level_roster_writes_are_retired(client, case, db_session_factory):  # noqa: F811
    create_user(db_session_factory, 'navigation-admin', 'admin')
    headers = auth_header(login(client, 'navigation-admin')[0])
    responses = [
        client.post(f'/api/v1/courses/{case.course}/students', headers=headers,
                    json={'student_id': case.second.id}),
        client.delete(f'/api/v1/courses/{case.course}/students/{case.student.id}', headers=headers),
        client.post(f'/api/v1/courses/{case.course}/students/import', headers=headers,
                    files={'file': ('legacy.csv', b'username\nbook-student\n', 'text/csv')}),
    ]
    assert [response.status_code for response in responses] == [409, 409, 409]
    assert {response.json()['detail']['code'] for response in responses} == {'COURSE_ROSTER_MOVED'}
    with db_session_factory() as db:
        statuses = list(db.scalars(select(OfferingEnrollment.status).where(
            OfferingEnrollment.offering_id == case.offering)))
    assert statuses == ['active', 'active']


def test_closed_term_leaves_current_catalog_but_keeps_read_only_course_detail(client, case, db_session_factory):  # noqa: F811
    with db_session_factory() as db:
        offering = db.get(CourseOffering, case.offering)
        db.get(models.AcademicTerm, offering.academic_term_id).status = 'closed'
        db.commit()
    catalog = client.get('/api/v1/courses', headers=case.student_headers)
    assert catalog.status_code == 200, catalog.text
    assert all(row['id'] != case.course for row in catalog.json()['items'])
    detail = client.get(f'/api/v1/courses/{case.course}', headers=case.student_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()['is_enrolled'] is True
    assert detail.json()['course_offerings'][0]['read_only'] is True


def test_archived_course_preserves_student_published_snapshot(client, case, db_session_factory):  # noqa: F811
    book = save(client, case, single_config([column()]))
    book = edit(client, case, scored(case, {'main': '88'}), book['revision'])
    published = publish(client, case, book['revision'])
    assert published.status_code == 201, published.text
    with db_session_factory() as db:
        db.get(CourseOffering, case.offering).status = 'archived'
        member = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == case.offering,
                                                           OfferingEnrollment.student_id == case.student.id))
        member.status = 'transferred'
        db.commit()
    offerings = client.get('/api/v1/gradebooks/offerings', headers=case.student_headers).json()['items']
    assert offerings[0]['course_id'] == case.course
    assert offerings[0]['read_only'] is True
    result = client.get(f'/api/v1/gradebooks/offerings/{case.offering}', headers=case.student_headers)
    assert result.status_code == 200, result.text
    rows = result.json()['snapshot']['payload']['rows']
    assert [row['student_id'] for row in rows] == [case.student.id]
    assert str(rows[0]['final_score']) == '88.00'


def test_legacy_submission_details_link_back_to_the_corresponding_task(client, school, db_session_factory):  # noqa: F811
    with db_session_factory() as db:
        task = models.Assignment(course_id=school['course'], offering_id=school['offerings'][0],
                                 title='导航作业', status='published')
        exam = models.Exam(course_id=school['course'], offering_id=school['offerings'][0],
                           title='导航考试', status='published')
        module = models.ExperimentModule(name='导航实验', owner_id=school['users']['owner'].id)
        db.add_all([task, exam, module]); db.flush()
        question = models.JudgeQuestion(assignment_id=task.id, title='导航题', function_name='f', hidden_tests='')
        db.add(question); db.flush()
        template = models.NotebookTemplate(name='导航模板', owner_id=school['users']['owner'].id)
        db.add(template); db.flush()
        version = models.NotebookTemplateVersion(template_id=template.id, version_number=1,
            sha256='c' * 64, cells=[], cell_order=[], published_by_id=school['users']['owner'].id)
        db.add(version); db.flush()
        record = models.ExperimentRecord(module_id=module.id, offering_id=school['offerings'][0],
                                         student_id=school['users']['a'].id, template_version_id=version.id,
                                         scope_key=f'offering:{school["offerings"][0]}')
        db.add(record); db.flush()
        assignment_submission = models.Submission(question_id=question.id, student_id=school['users']['a'].id, code='pass')
        exam_submission = models.ExamSubmission(exam_id=exam.id, student_id=school['users']['a'].id, status='submitted')
        experiment_submission = models.ExperimentSubmission(record_id=record.id, attempt_number=1,
                                                            client_request_id='navigation', cells_snapshot={})
        db.add_all([assignment_submission, exam_submission, experiment_submission]); db.commit()
        expected = [('assignment', assignment_submission.id, f'/student/assignments/{task.id}'),
                    ('exam', exam_submission.id, f'/student/exams/{exam.id}'),
                    ('experiment', experiment_submission.id,
                     f'/student/experiments/{module.id}?offering_id={school["offerings"][0]}')]
    for kind, ident, route in expected:
        response = client.get(f'/api/v1/users/me/history/{kind}/{ident}', headers=school['headers']['a'])
        assert response.status_code == 200, response.text
        assert response.json()['task_route'] == route
        assert client.get(f'/api/v1/users/me/history/{kind}/{ident}', headers=school['headers']['b']).status_code == 404
