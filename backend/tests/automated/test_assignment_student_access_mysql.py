"""Assignment execution rechecks audience after an InnoDB policy-lock wait."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, local

from fastapi import HTTPException
import pytest
from sqlalchemy import func, select, text

from app.api import judge
from app.models import (Assignment, AssignmentAudienceStudent, Course, CourseEnrollment,
                        JudgeQuestion, Submission, TeachingClass, User)
from app.schemas import SubmissionCreate
from app.services.audience_service import effective_student_ids, save_audience
from app.services.offering_service import require_task_manager
from conftest import seed_basic_environment
from test_school_write_scope import cache_scope, make_scope_case
from test_teaching_readonly_mysql import (
    _connection_id,
    _sql_listeners,
    _wait,
    mysql_readonly_factory,  # noqa: F401
)

pytestmark = pytest.mark.no_auto_env_seed


def _make_assignment_case(factory, restriction):
    case = make_scope_case(factory)
    seed_basic_environment(factory)
    with factory() as db:
        db.add(CourseEnrollment(course_id=case.course, student_id=case.student, status="enrolled"))
        assignment = Assignment(course_id=case.course, offering_id=case.offering,
                                title="Audience current-read race", status="published",
                                audience_mode="whitelist_only" if restriction == "remove_whitelist" else "all_enrolled")
        db.add(assignment)
        db.flush()
        if restriction == "remove_whitelist":
            db.add(AssignmentAudienceStudent(assignment_id=assignment.id,
                                             student_id=case.student, kind="include"))
        question = JudgeQuestion(assignment_id=assignment.id, title="Public example",
                                 function_name="f", hidden_tests="assert True",
                                 public_cases=[{"args": [], "expected": 1}], grading_mode="legacy")
        db.add(question)
        db.commit()
        case.assignment, case.question = assignment.id, question.id
    return case


@pytest.mark.parametrize("restriction", ["exclude", "remove_whitelist"])
@pytest.mark.parametrize("entrypoint", ["sample", "submit"])
def test_mysql_assignment_write_rejects_audience_revocation_after_wait(
    mysql_readonly_factory, test_settings, redis_client, monkeypatch, restriction, entrypoint,  # noqa: F811
):
    factory = mysql_readonly_factory
    case = _make_assignment_case(factory, restriction)
    cached, held, waiting = Event(), Event(), Event()
    thread = local()
    connections, side_effects = [], []

    def runner(*_args, **_kwargs):
        side_effects.append("runner")
        return "1 passed", "", 0, 1

    def enqueue(*_args, **_kwargs):
        side_effects.append("enqueue")
        return True

    monkeypatch.setattr(judge, "_run_docker_pytest", runner)
    # Keep a regression from ever touching a real daemon or Redis server.
    # Authorization itself and all its database reads remain unpatched.
    monkeypatch.setattr(judge, "resolve_run_image_ref", lambda *_args: "sha256:" + "1" * 64)
    monkeypatch.setattr("app.services.judge_queue.enqueue_job", enqueue)

    def before(_conn, _cursor, statement, _parameters, _context, _many):
        sql = statement.lower()
        if (getattr(thread, "role", None) == "student" and "from course_offerings" in sql
                and any(token in sql for token in ("for update", "for share", "lock in share mode"))):
            waiting.set()

    def student():
        thread.role = "student"
        with factory() as db:
            connections.append(_connection_id(db))
            actor, cached_scope = cache_scope(db, case, case.student)
            assignment = db.get(Assignment, case.assignment)
            course = db.get(Course, case.course)
            cached_links = list(db.scalars(select(AssignmentAudienceStudent).where(
                AssignmentAudienceStudent.assignment_id == assignment.id)))
            assert case.student in effective_student_ids(
                db, task_type="assignment", task_id=assignment.id, course=course)
            cached.set()
            _wait(held, "teacher did not lock the offering context")
            payload = SubmissionCreate(question_id=case.question, code="def f(): return 1")
            try:
                if entrypoint == "sample":
                    judge.sample_run(case.question, payload, db, test_settings, actor)
                else:
                    judge.create_submission(payload, db, test_settings, actor, redis_client)
                return "unexpectedly_allowed"
            except HTTPException as exc:
                db.rollback()
                assert len(cached_scope) == 5
                assert len(cached_links) == (1 if restriction == "remove_whitelist" else 0)
                return exc.status_code, exc.detail["code"]

    def teacher():
        thread.role = "teacher"
        _wait(cached, "student did not establish its prior audience snapshot")
        with factory() as db:
            connections.append(_connection_id(db))
            actor = db.get(User, case.teacher)
            assignment = db.get(Assignment, case.assignment)
            require_task_manager(db, assignment, actor, write=True)
            held.set()
            _wait(waiting, "student did not wait for the teacher's offering lock")
            save_audience(db, task_type="assignment", task_id=assignment.id,
                          course=db.get(Course, case.course), audience_mode=assignment.audience_mode,
                          audience_class_ids=[], whitelist_student_ids=[],
                          excluded_student_ids=[case.student] if restriction == "exclude" else [],
                          actor_id=actor.id)
            db.commit()

    with _sql_listeners(factory.kw["bind"], before=before), ThreadPoolExecutor(max_workers=2) as pool:
        reading, changing = pool.submit(student), pool.submit(teacher)
        changing.result(timeout=20)
        assert reading.result(timeout=20) == (403, "NOT_IN_ASSIGNMENT_AUDIENCE")
    assert len(set(connections)) == 2
    assert side_effects == []
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Submission)) == 0
        assert case.student not in effective_student_ids(
            db, task_type="assignment", task_id=case.assignment, course=db.get(Course, case.course))


def test_mysql_class_archive_and_student_submit_serialize_without_deadlock(
    mysql_readonly_factory, test_settings, redis_client, monkeypatch,  # noqa: F811
):
    from app.api.academics import archive_class

    factory = mysql_readonly_factory
    case = _make_assignment_case(factory, "exclude")
    monkeypatch.setattr(judge, "_run_docker_pytest", lambda *_a, **_k: ("1 passed", "", 0, 1))
    monkeypatch.setattr(judge, "resolve_run_image_ref", lambda *_a: "sha256:" + "1" * 64)
    monkeypatch.setattr("app.services.judge_queue.enqueue_job", lambda *_a, **_k: True)
    barrier = Barrier(2)

    def submit():
        with factory() as db:
            db.execute(text("SET SESSION innodb_lock_wait_timeout=10"))
            actor = db.get(User, case.student)
            barrier.wait(timeout=10)
            try:
                judge.create_submission(SubmissionCreate(question_id=case.question,
                                                         code="def f(): return 1"),
                                        db, test_settings, actor, redis_client)
                db.commit()
                return "submitted"
            except HTTPException as exc:
                db.rollback()
                return "http", exc.status_code

    def archive():
        with factory() as db:
            db.execute(text("SET SESSION innodb_lock_wait_timeout=10"))
            admin = db.get(User, case.admin)
            barrier.wait(timeout=10)
            archive_class(case.klass, db=db, _=admin)
            return "archived"

    with ThreadPoolExecutor(max_workers=2) as pool:
        submitted, archived = pool.submit(submit), pool.submit(archive)
        assert archived.result(timeout=20) == "archived"
        assert submitted.result(timeout=20) in ("submitted", ("http", 409))
    with factory() as db:
        assert db.get(TeachingClass, case.klass).status == "archived"
        assert db.scalar(select(func.count()).select_from(Submission)) in (0, 1)


@pytest.mark.parametrize("same_key", [False, True])
def test_mysql_unlimited_submissions_share_admission_and_queue_once_per_key(
    mysql_readonly_factory, test_settings, redis_client, monkeypatch, same_key,  # noqa: F811
):
    """Both readers must reach the insert before either releases its task lock."""
    from uuid import uuid4

    from app.services import grading_version_service

    factory = mysql_readonly_factory
    case = _make_assignment_case(factory, "exclude")
    admitted = Barrier(2)
    original_bind = grading_version_service.bind_submission_version

    def rendezvous(db, submission):
        version_id = original_bind(db, submission)
        admitted.wait(timeout=10)
        return version_id

    monkeypatch.setattr(grading_version_service, "bind_submission_version", rendezvous)

    def submit(key):
        with factory() as db:
            actor, _ = cache_scope(db, case, case.student)
            payload = SubmissionCreate(question_id=case.question, code="def f(): return 1",
                                       client_request_id=key)
            return judge.create_submission(payload, db, test_settings, actor, redis_client).id

    key = str(uuid4())
    keys = [key, key if same_key else str(uuid4())]
    with ThreadPoolExecutor(max_workers=2) as pool:
        submitted = set(pool.map(submit, keys, timeout=20))
    assert len(submitted) == len(set(keys))
    with factory() as db:
        assert set(db.scalars(select(Submission.id))) == submitted
    assert redis_client.llen(test_settings.judge_queue_name) == len(submitted)
