"""Real API regressions: sharing content never grants another class's data."""
from datetime import date, timedelta

import pytest
from conftest import auth_header, create_user, login, seed_basic_environment


@pytest.fixture()
def school(client, db_session_factory):
    from app.models import AcademicTerm, Chapter, Course, Lesson, TeachingClass, TeachingClassStudent
    seed_basic_environment(db_session_factory)
    users = {role: create_user(db_session_factory, 'school-' + role, actual)
             for role, actual in [('admin', 'admin'), ('owner', 'teacher'), ('other', 'teacher'), ('a', 'student'), ('b', 'student')]}
    with db_session_factory() as db:
        term = AcademicTerm(code='school-term', name='秋季', start_date=date.today(), end_date=date.today() + timedelta(days=100), status='active')
        course = Course(title='共享课程', description='课程', status='published', teacher_id=users['owner'].id)
        db.add_all([term, course]); db.flush()
        classes = [TeachingClass(academic_term_id=term.id, code=k, name=k, status='active') for k in ['A班', 'B班']]
        db.add_all(classes); db.flush()
        for klass, student in zip(classes, ['a', 'b']):
            db.add(TeachingClassStudent(teaching_class_id=klass.id, student_id=users[student].id, status='active'))
        chapter = Chapter(course_id=course.id, title='章节'); db.add(chapter); db.flush()
        lessons = [Lesson(chapter_id=chapter.id, title=state, content='secret-' + state, status=state) for state in ['published', 'draft', 'pending']]
        db.add_all(lessons); db.commit()
        ids = {'course': course.id, 'term': term.id, 'classes': [c.id for c in classes], 'lessons': [l.id for l in lessons], 'chapter': chapter.id}
    headers = {name: auth_header(login(client, user.username)[0]) for name, user in users.items()}
    offerings = []
    for index, (klass, teacher, student_key) in enumerate(zip(ids['classes'], ['owner', 'other'], ['a', 'b']), 1):
        response = client.post('/api/v1/offerings', json={
            'course_id': ids['course'], 'academic_term_id': ids['term'], 'teacher_id': users[teacher].id,
            'code': f'FIX-{index}', 'name': f'{teacher}教学班',
        }, headers=headers['admin'])
        assert response.status_code == 201, response.text
        offering_id = response.json()['id']
        roster = client.post(f'/api/v1/offerings/{offering_id}/students', json={
            'student_ids': [users[student_key].id], 'reason': '测试授课名单',
        }, headers=headers['admin'])
        assert roster.status_code == 200, roster.text
        offerings.append(offering_id)
    return {**ids, 'users': users, 'headers': headers, 'offerings': offerings}


def test_offerings_list_prefetches_related_rows(client, school, db_session_factory):
    """列表不得逐行 db.get 课程/学期/班级/教师，也不得逐行统计学生数。"""
    from sqlalchemy import event

    engine = db_session_factory.kw['bind']
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    event.listen(engine, 'before_cursor_execute', capture)
    try:
        response = client.get('/api/v1/offerings', headers=school['headers']['admin'])
    finally:
        event.remove(engine, 'before_cursor_execute', capture)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body['page'], body['page_size'], body['total']) == (1, 20, len(school['offerings']))
    items = body['items']
    assert {row['id'] for row in items} == set(school['offerings'])
    assert all(row['student_count'] == 1 for row in items)
    assert all(row['course_title'] == '共享课程' and row['term_name'] == '秋季' for row in items)

    assert sum('from courses' in statement for statement in statements) == 1
    assert sum('from academic_terms' in statement for statement in statements) == 1
    # 本 fixture 的授课实例未绑定教学班，不应为空集合发查询。
    assert sum('from teaching_classes' in statement for statement in statements) == 0
    count_queries = [
        statement for statement in statements
        if 'count(' in statement and 'group by' in statement and 'offering_enrollments' in statement
    ]
    assert len(count_queries) == 1, count_queries


def test_offerings_list_paginates_and_filters(client, school):
    headers = school['headers']['admin']
    first = client.get('/api/v1/offerings', params={'page': 1, 'page_size': 1}, headers=headers)
    assert first.status_code == 200, first.text
    first = first.json()
    assert (first['page'], first['page_size'], first['total']) == (1, 1, 2)
    second = client.get('/api/v1/offerings', params={'page': 2, 'page_size': 1}, headers=headers).json()
    assert (second['page'], second['page_size'], second['total']) == (2, 1, 2)
    assert {first['items'][0]['id'], second['items'][0]['id']} == set(school['offerings'])
    beyond = client.get('/api/v1/offerings', params={'page': 3, 'page_size': 1}, headers=headers).json()
    assert beyond == {'items': [], 'page': 3, 'page_size': 1, 'total': 2}
    archived = client.get('/api/v1/offerings', params={'status': 'archived'}, headers=headers).json()
    assert archived['items'] == [] and archived['total'] == 0
    searched = client.get('/api/v1/offerings', params={'q': 'FIX-2'}, headers=headers).json()
    assert [row['id'] for row in searched['items']] == [school['offerings'][1]]


def test_offering_options_are_scoped_and_lightweight(client, school):
    fields = {'id', 'code', 'name', 'course_id', 'course_title', 'academic_term_id', 'term_name',
              'teaching_class_id', 'class_name', 'status', 'read_only',
              'course_code', 'course_owner_name', 'offering_code', 'class_code',
              'student_count', 'can_write', 'term_status'}
    owner = client.get('/api/v1/offerings/options', headers=school['headers']['owner']).json()
    assert [row['id'] for row in owner['items']] == [school['offerings'][0]]
    assert fields <= set(owner['items'][0])
    # 同名课程/班级选择器现在返回人数与写权限上下文（专题10）。
    assert owner['items'][0]['student_count'] == 1
    assert owner['items'][0]['course_code'] is None  # fixture 课程没有编号，缺失不编造
    assert owner['items'][0]['course_owner_name'] == 'school-owner'
    assert owner['items'][0]['can_write'] is True
    student = client.get('/api/v1/offerings/options', headers=school['headers']['a']).json()
    assert [row['id'] for row in student['items']] == [school['offerings'][0]]
    assert student['items'][0]['can_write'] is False
    admin = client.get('/api/v1/offerings/options', params={'course_id': school['course']},
                       headers=school['headers']['admin']).json()
    assert {row['id'] for row in admin['items']} == set(school['offerings'])
    assert all(row['course_title'] == '共享课程' and row['term_name'] == '秋季'
               for row in admin['items'])
    filtered = client.get('/api/v1/offerings/options', params={'q': 'FIX-2'},
                          headers=school['headers']['admin']).json()
    assert [row['id'] for row in filtered['items']] == [school['offerings'][1]]


def test_teacher_cannot_create_authority_by_binding_course(client, school):
    result = client.patch(f"/api/v1/courses/{school['course']}", json={'teaching_class_ids': school['classes']}, headers=school['headers']['owner'])
    assert result.status_code == 403
    offerings = client.get('/api/v1/offerings', headers=school['headers']['owner']).json()['items']
    assert [row['id'] for row in offerings] == [school['offerings'][0]]


def test_same_course_content_owner_cannot_read_other_class(client, school):
    headers = school['headers']['owner']
    assert client.get(f"/api/v1/courses/{school['course']}/chapters", headers=school['headers']['other']).status_code == 200
    assert client.get(f"/api/v1/offerings/{school['offerings'][1]}/students", headers=headers).status_code == 403
    students = client.get('/api/v1/users/students', headers=headers).json()['items']
    assert [s['id'] for s in students] == [school['users']['a'].id]
    assert client.get(f"/api/v1/offerings/{school['offerings'][1]}/students", headers=headers).status_code == 403


def test_student_chapter_response_does_not_contain_drafts(client, school):
    response = client.get(f"/api/v1/courses/{school['course']}/chapters", headers=school['headers']['a'])
    assert response.status_code == 200, response.text
    lessons = response.json()['items'][0]['lessons']
    assert [lesson['status'] for lesson in lessons] == ['published']
    assert 'secret-draft' not in response.text
    body = client.get('/api/v1/teaching-classes', headers=school['headers']['a']).json()
    assert [c['id'] for c in body['items']] == [school['classes'][0]]


def test_authority_reassignment_immediately_revokes_teacher(client, school):
    offering = school['offerings'][0]
    response = client.patch(f'/api/v1/offerings/{offering}', json={'teacher_id': school['users']['other'].id, 'reason': '换老师'}, headers=school['headers']['admin'])
    assert response.status_code == 200, response.text
    assert client.get(f'/api/v1/offerings/{offering}/students', headers=school['headers']['owner']).status_code == 403
    assert client.get(f'/api/v1/offerings/{offering}/students', headers=school['headers']['other']).status_code == 200


def test_unique_grade_class_and_transfer_preserve_identity(client, school):
    member = school['users']['a'].id
    target = school['offerings'][1]
    response = client.post(f'/api/v1/offerings/{target}/students', json={'student_ids': [member], 'reason': '冲突'}, headers=school['headers']['admin'])
    assert response.status_code == 409
    response = client.post(f"/api/v1/offerings/{school['offerings'][0]}/students/{member}/transfer", json={'destination_offering_id': target, 'reason': '转班'}, headers=school['headers']['admin'])
    assert response.status_code == 200, response.text
    assert [r['id'] for r in client.get('/api/v1/offerings', headers=school['headers']['a']).json()['items']] == [target]


def test_stale_remove_cannot_overwrite_transfer_history(client, school, db_session_factory):
    from sqlalchemy import select
    from app.models import AuditEvent, OfferingEnrollment

    student = school['users']['a'].id
    source, target = school['offerings']
    url = f'/api/v1/offerings/{source}/students/{student}'
    moved = client.post(f'{url}/transfer', headers=school['headers']['admin'],
                        json={'destination_offering_id': target, 'reason': '转入另一班'})
    assert moved.status_code == 200, moved.text
    removed = client.request('DELETE', url, headers=school['headers']['owner'],
                             json={'reason': '旧页面仍显示在班'})
    assert removed.status_code == 404, removed.text
    assert removed.json()['detail']['code'] == 'MEMBER_NOT_FOUND'
    with db_session_factory() as db:
        memberships = db.execute(select(OfferingEnrollment.offering_id, OfferingEnrollment.status)
                                 .where(OfferingEnrollment.student_id == student))
        assert dict(memberships.all()) == {source: 'transferred', target: 'active'}
        assert not db.scalar(select(AuditEvent.id).where(AuditEvent.action == 'offering.student.remove'))


def test_shared_course_submission_aggregation_is_scoped_before_count(client, school, db_session_factory):
    from app.models import Assignment, JudgeQuestion, Submission
    with db_session_factory() as db:
        for index, who in enumerate(['a', 'b']):
            task = Assignment(course_id=school['course'], offering_id=school['offerings'][index], title='作业' + who, status='published')
            db.add(task); db.flush()
            question = JudgeQuestion(assignment_id=task.id, title='题', function_name='f', hidden_tests='')
            db.add(question); db.flush()
            db.add(Submission(question_id=question.id, student_id=school['users'][who].id, code='pass', score=80, status='completed', grading_status='completed'))
        db.commit()
    response = client.get('/api/v1/submissions/unified', headers=school['headers']['owner'])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['total'] == 1
    assert all(r['student_name'] == 'school-a' for r in body['items'])
    response = client.get('/api/v1/search', params={'q': 'school-'}, headers=school['headers']['owner'])
    assert response.status_code == 200, response.text
    assert 'school-b' not in response.text


def test_archived_instance_is_read_only(client, school):
    offering = school['offerings'][0]
    response = client.patch(f'/api/v1/offerings/{offering}', json={'status': 'archived', 'reason': '归档'}, headers=school['headers']['admin'])
    assert response.status_code == 200
    assert client.get(f'/api/v1/offerings/{offering}/students', headers=school['headers']['owner']).status_code == 200
    response = client.post(f'/api/v1/offerings/{offering}/tasks/copy', json={'kind': 'assignment', 'source_id': 999}, headers=school['headers']['owner'])
    assert response.status_code == 409


def _course_projections(factory, course_id):
    from sqlalchemy import select
    from app.models import CourseEnrollment

    with factory() as db:
        rows = db.scalars(select(CourseEnrollment).where(CourseEnrollment.course_id == course_id))
        return {r.student_id: (r.id, r.status, r.origin) for r in rows}


@pytest.mark.parametrize('method', ['PATCH', 'DELETE'])
def test_term_close_refreshes_only_expired_course_projections(client, school, db_session_factory, method):
    from sqlalchemy import select
    from app.models import AcademicTerm, CourseOffering, OfferingEnrollment
    from app.services.offering_service import enroll_student

    course = school['course']
    a, b = (school['users'][key].id for key in ('a', 'b'))
    with db_session_factory.begin() as db:
        term = AcademicTerm(code='next', name='春季', start_date=date.today(),
                            end_date=date.today() + timedelta(days=120), status='active')
        db.add(term)
        db.flush()
        retake = CourseOffering(course_id=course, academic_term_id=term.id, code='retake',
                                teacher_id=school['users']['owner'].id, status='active')
        db.add(retake)
        db.flush()
        enroll_student(db, retake, b, origin='manual')
    before = _course_projections(db_session_factory, course)
    url = f"/api/v1/academic-terms/{school['term']}"
    response = client.request(method, url, headers=school['headers']['admin'],
                              json={'status': 'closed'} if method == 'PATCH' else None)
    assert response.status_code == 200, response.text
    assert _course_projections(db_session_factory, course) == {
        a: (before[a][0], 'dropped', before[a][2]), b: before[b],
    }
    with db_session_factory() as db:
        rows = db.scalars(select(OfferingEnrollment).where(OfferingEnrollment.offering_id.in_(school['offerings'])))
        assert {row.student_id: row.status for row in rows} == {a: 'active', b: 'active'}


def test_student_refresh_reconciles_only_own_course_projection(client, school, db_session_factory):
    course = school['course']
    before = _course_projections(db_session_factory, course)
    assert len(before) == 2
    for who in ('a', 'a', 'b'):
        result = client.post(f'/api/v1/courses/{course}/enroll', headers=school['headers'][who])
        assert result.status_code == 201, result.text
        student = school['users'][who].id
        assert result.json() == {'id': before[student][0], 'student_id': student,
                                 'course_id': course, 'status': 'enrolled'}
    assert _course_projections(db_session_factory, course) == before


def test_archiving_and_reactivating_refresh_course_projection_in_same_transaction(
        client, school, db_session_factory):
    source, target = school['offerings']
    admin = school['headers']['admin']
    student = school['users']['a'].id
    course = school['course']
    initial = _course_projections(db_session_factory, course)
    dropped = {**initial, student: (initial[student][0], 'dropped', 'manual')}

    def update(status):
        return client.patch(f'/api/v1/offerings/{source}', headers=admin,
                            json={'status': status, 'reason': '调整教学计划'})

    assert update('archived').status_code == 200
    assert _course_projections(db_session_factory, course) == dropped
    added = client.post(f'/api/v1/offerings/{target}/students', headers=admin,
                        json={'student_ids': [student], 'reason': '改选其他班'})
    assert added.status_code == 200, added.text
    conflict = update('active')
    assert conflict.status_code == 409 and conflict.json()['detail']['code'] == 'STUDENT_OFFERING_CONFLICT'
    assert _course_projections(db_session_factory, course) == initial
    removed = client.request('DELETE', f'/api/v1/offerings/{target}/students/{student}',
                             headers=admin, json={'reason': '恢复原班'})
    assert removed.status_code == 200, removed.text
    assert _course_projections(db_session_factory, course) == dropped
    assert update('active').status_code == 200
    assert _course_projections(db_session_factory, course) == initial


@pytest.mark.parametrize("publish_source", [False, True])
def test_parallel_class_transfer_makeup_and_term_close_keep_history(client, school, db_session_factory, publish_source):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.models import Course, Exam, ExamSubmission
    from test_gradebook import column, edit, publish, save, single_config
    from test_gradebook_templates import create_exam, read

    api = "/api/v1"
    source, destination = school["offerings"]
    a, b = (school["users"][key] for key in ("a", "b"))
    admin, owner, instructor = (school["headers"][key] for key in ("admin", "owner", "other"))
    with db_session_factory.begin() as db:
        original = db.get(Course, school["course"])
        original.code = "T06-PRIMARY"
        other_course = Course(title=original.title, code="T06-SAME-NAME", status="published",
                              teacher_id=school["users"]["owner"].id)
        db.add(other_course)
        db.flush()
        other_id = other_course.id
    added = client.post(f"{api}/offerings", headers=admin, json={
        "course_id": other_id, "academic_term_id": school["term"],
        "teacher_id": school["users"]["owner"].id, "code": "T06-OTHER", "name": "同名课程班",
    })
    assert added.status_code == 201, added.text
    all_options = client.get(f"{api}/offerings/options", headers=admin).json()["items"]
    assert {x["course_code"] for x in all_options if x["course_title"] == "共享课程"} == {
        "T06-PRIMARY", "T06-SAME-NAME",
    }
    assert {x["id"] for x in all_options if x["course_id"] == school["course"]} == {source, destination}

    def scope(ident, actor):
        return SimpleNamespace(course=school["course"], offering=ident, headers=actor)

    old = create_exam(client, scope(source, owner), exam_kind="midterm", title="A 班正考")
    new = create_exam(client, scope(destination, instructor), exam_kind="midterm", title="B 班正考")
    for exam_id, header in [(old, owner), (new, instructor)]:
        published = client.patch(f"{api}/exams/{exam_id}", headers=header, json={
            "status": "published", "show_score_after_grading": True,
            "gradebook_binding": {"enabled": publish_source or exam_id == new, "category_key": "midterm"},
        })
        assert published.status_code == 200, published.text
    with db_session_factory.begin() as db:
        db.get(Exam, old).end_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        completion = ExamSubmission(exam_id=old, student_id=a.id, status="graded", score=4,
                                    grading_version_map={"1": {"points": 10}})
        db.add(completion)
        db.flush()
        saved_id = completion.id

    def publish_reviewed(ident, actor, exam, scores, *, absent=None):
        book = scope(ident, actor)
        config = single_config([column(source_kind="exam", source_id=exam)])
        saved = save(client, book, config, revision=read(client, book)["revision"])
        if absent is not None:
            # Confirm absence from the regular sitting; the bound makeup remains a real score source.
            saved = edit(client, book, [{"student_id": absent, "column_key": "main", "state": "missing",
                                         "reason": "转班后参加补考，未参加正考"}], saved["revision"])
        assert {row["student_id"]: row["cells"]["main"]["score"] for row in saved["draft"]["rows"]} == scores
        result = publish(client, book, saved["revision"])
        assert result.status_code == 201, result.text
        assert {row["student_id"]: row["final_score"] for row in result.json()["payload"]["rows"]} == scores
        return result.json()

    close_url = f"{api}/academic-terms/{school['term']}"

    def assert_pending(*identifiers):
        blocked = client.delete(close_url, headers=admin)
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()["detail"]
        assert error["code"] == "UNPUBLISHED_GRADEBOOKS"
        assert sorted(item["offering_id"] for item in error["fields"]["items"]) == sorted(identifiers)

    # Cover both an unbound source exam and a published snapshot before transfer.
    if publish_source:
        assert_pending(source, destination)
        previous = publish_reviewed(source, owner, old, {a.id: "40.00"})
    moved = client.post(f"{api}/offerings/{source}/students/{a.id}/transfer", headers=admin,
                        json={"destination_offering_id": destination, "reason": "验收用转班"})
    assert moved.status_code == 200, moved.text

    targets = client.get(f"{api}/exams/{old}/makeup-candidates", headers=owner)
    assert targets.status_code == 200 and targets.json()["student_ids"] == []
    with db_session_factory.begin() as db:
        db.get(Exam, new).end_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.add(ExamSubmission(exam_id=new, student_id=b.id, status="graded", score=8,
                              grading_version_map={"1": {"points": 10}}))
    targets = client.get(f"{api}/exams/{new}/makeup-candidates", headers=instructor)
    assert targets.status_code == 200 and targets.json()["student_ids"] == [a.id]
    makeup = create_exam(client, scope(destination, instructor), exam_kind="midterm", title="B 班补考")
    response = client.patch(f"{api}/exams/{makeup}", headers=instructor, json={
        "status": "published", "show_score_after_grading": True, "makeup_for_id": new, "makeup_rule": "highest",
        "audience_mode": "whitelist_only", "whitelist_student_ids": targets.json()["student_ids"],
    })
    assert response.status_code == 200, response.text
    assert response.json()["offering_id"] == destination and response.json()["whitelist_student_ids"] == [a.id]
    for who in ("a", "b"):
        listing = client.get(f"{api}/exams", headers=school["headers"][who])
        displayed = {item["id"] for item in listing.json()["items"]}
        assert old not in displayed and (makeup in displayed) == (who == "a")

    assert_pending(destination)
    with db_session_factory.begin() as db:
        db.get(Exam, makeup).end_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.add(ExamSubmission(exam_id=makeup, student_id=a.id, status="graded", score=6,
                              grading_version_map={"1": {"points": 10}}))
    publish_reviewed(destination, instructor, new, {a.id: "60.00", b.id: "80.00"}, absent=a.id)
    closed = client.delete(close_url, headers=admin)
    assert closed.status_code == 200, closed.text
    options = client.get(f"{api}/offerings/options", headers=instructor).json()["items"]
    assert any(x["id"] == destination and x["read_only"] and not x["can_write"] for x in options)
    stale = client.patch(f"{api}/exams/{makeup}", headers=instructor, json={"title": "不可写"})
    assert stale.status_code == 409, stale.text
    history = client.get(f"{api}/exams/{old}/grades", headers=owner)
    assert history.status_code == 200 and history.json()["summary"]["out_of_roster_count"] == 1
    if publish_source:
        unchanged = client.get(f"{api}/gradebooks/snapshots/{previous['id']}", headers=owner)
        assert unchanged.status_code == 200, unchanged.text
        assert unchanged.json()["payload_hash"] == previous["payload_hash"]
    with db_session_factory() as db:
        frozen = db.get(ExamSubmission, saved_id)
        assert (frozen.exam_id, frozen.student_id, frozen.score) == (old, a.id, 4)
        assert db.get(Exam, makeup).title == "B 班补考"
