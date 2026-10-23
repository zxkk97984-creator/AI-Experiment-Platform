"""Independent InnoDB transactions prove current write gates after lock waits.

Only the explicitly reserved empty schema is accepted. This suite never opens
or resets an application database.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier, Event, get_ident

from fastapi import HTTPException
import pytest
from sqlalchemy import event, inspect, select, text
from sqlalchemy.engine import make_url

from app.api.offerings import (OfferingUpdate, RecordTransfer, Transfer, transfer,
                               transfer_record_grade, update_offering)
from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.models import AcademicTerm, Course, TeachingClass, User
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services import account_service as accounts
from app.services.offering_service import lock_offerings_sorted, require_offering
from test_school_write_scope import cache_scope, make_scope_case

pytestmark = pytest.mark.no_auto_env_seed


@pytest.fixture()
def mysql_scope_factory():
    raw = os.environ.get('DAI_TEST_SCOPE_MYSQL_URL')
    if not raw:
        pytest.skip('Requires reserved disposable dai_school_scope_verify MySQL schema')
    url = make_url(raw)
    if url.get_backend_name() != 'mysql' or url.database != 'dai_school_scope_verify':
        pytest.fail('Refusing teaching concurrency tests outside the reserved disposable schema')
    engine = create_engine_from_url(raw).execution_options(isolation_level='REPEATABLE READ')
    if inspect(engine).get_table_names():
        engine.dispose()
        pytest.fail('Refusing to modify a nonempty teaching concurrency schema')
    Base.metadata.create_all(engine)
    factory = sessionmaker_for_engine(engine)
    try:
        yield factory
    finally:
        with engine.begin() as conn:
            conn.execute(text('UPDATE notebook_templates SET current_version_id = NULL'))
            conn.execute(text('UPDATE environment_profiles SET current_version_id = NULL'))
        Base.metadata.drop_all(engine)
        engine.dispose()


# The administrator holds the exact row the reader's current read must wait
# for. Each entry is (model, table fragment in the reader's locking SELECT).
BLOCKING_ROW = {
    'teacher': (CourseOffering, 'from course_offerings'),
    'member': (OfferingEnrollment, 'from offering_enrollments'),
    'course': (Course, 'from courses'),
    'term': (AcademicTerm, 'from academic_terms'),
    'class': (TeachingClass, 'from teaching_classes'),
    'disabled': (User, 'from users'),
    'role': (User, 'from users'),
    'session': (User, 'from users'),
    'credential': (User, 'from users'),
}


def _lock(db, model, ident):
    return db.scalar(select(model).where(model.id == ident).with_for_update()
                     .execution_options(populate_existing=True))


def acquire_administrator_rows(db, case, kind, actor_id):
    """Lock rows in the global order before the reader attempts its write."""
    if kind in ('disabled', 'role', 'session', 'credential'):
        accounts.lock_policy(db)
        _lock(db, User, actor_id)
    elif kind == 'teacher':
        # Requiring the offering takes actor -> offering -> term -> class ->
        # course, so update_offering can only extend the same transaction.
        require_offering(db, case.offering, db.get(User, case.admin), write=True)
    elif kind == 'member':
        _lock(db, User, case.admin)
        _lock(db, OfferingEnrollment, case.member)
    elif kind == 'course':
        _lock(db, User, case.admin)
        _lock(db, Course, case.course)
    elif kind == 'term':
        _lock(db, User, case.admin)
        _lock(db, AcademicTerm, case.term)
    else:
        _lock(db, User, case.admin)
        _lock(db, TeachingClass, case.klass)


def commit_administrator_change(db, case, kind, actor_id):
    if kind == 'teacher':
        update_offering(case.offering, OfferingUpdate(teacher_id=case.other, reason='Teacher revoked'),
                        db=db, user=db.get(User, case.admin))
    elif kind == 'member':
        _lock(db, OfferingEnrollment, case.member).status = 'transferred'
    elif kind == 'course':
        _lock(db, Course, case.course).status = 'draft'
    elif kind == 'term':
        _lock(db, AcademicTerm, case.term).status = 'closed'
    elif kind == 'class':
        _lock(db, TeachingClass, case.klass).status = 'archived'
    elif kind in ('disabled', 'role'):
        updates = {'status': 'disabled'} if kind == 'disabled' else {'role': 'admin'}
        accounts.update_identity(db, actor_id, {**updates, 'reason': 'Concurrency revocation'},
                                 db.get(User, case.admin))
    else:
        actor = _lock(db, User, actor_id)
        if kind == 'session':
            actor.session_version += 1
        else:
            actor.credential_version += 1


def _is_locking_select(statement, table):
    sql = statement.lower()
    return (table in sql and 'from ' in sql
            and ('for update' in sql or 'for share' in sql or 'lock in share mode' in sql))


@pytest.mark.parametrize('kind', sorted(BLOCKING_ROW))
def test_mysql_old_snapshot_write_waits_for_admin_row_then_rejects_revocation(mysql_scope_factory, kind):
    factory = mysql_scope_factory
    case = make_scope_case(factory)
    actor_id = case.student if kind in ('member', 'course') else case.teacher
    _, target_table = BLOCKING_ROW[kind]
    cached, held, waiting = Event(), Event(), Event()
    reader_done = Event()
    reader_thread = []
    connections = []
    engine = factory.kw['bind']

    def before_cursor(_connection, _cursor, statement, _parameters, _context, _executemany):
        if (reader_thread and get_ident() == reader_thread[0]
                and _is_locking_select(statement, target_table)):
            waiting.set()

    event.listen(engine, 'before_cursor_execute', before_cursor)

    def reader():
        reader_thread.append(get_ident())
        try:
            with factory() as db:
                db.execute(text('SET SESSION innodb_lock_wait_timeout=5'))
                connections.append(db.scalar(text('SELECT CONNECTION_ID()')))
                actor, strong_cache = cache_scope(db, case, actor_id)
                cached.set()
                assert held.wait(timeout=10)
                try:
                    require_offering(db, case.offering, actor, write=True)
                    db.commit()
                    return 'unexpectedly_authorized'
                except HTTPException as exc:
                    db.rollback()
                    assert len(strong_cache) == 5
                    return exc.status_code
        finally:
            reader_done.set()

    def administrator():
        assert cached.wait(timeout=10)
        with factory() as db:
            connections.append(db.scalar(text('SELECT CONNECTION_ID()')))
            acquire_administrator_rows(db, case, kind, actor_id)
            held.set()
            # The reader has issued the locking SELECT for this exact row and
            # is still waiting; commit only after that evidence exists.
            assert waiting.wait(timeout=10)
            assert not reader_done.is_set()
            commit_administrator_change(db, case, kind, actor_id)
            db.commit()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            reading, writing = pool.submit(reader), pool.submit(administrator)
            writing.result(timeout=20)
            assert reading.result(timeout=20) == (409 if kind in ('term', 'class') else 403)
    finally:
        event.remove(engine, 'before_cursor_execute', before_cursor)
    assert len(set(connections)) == 2


def _add_second_offering(factory, case):
    with factory() as db:
        klass = TeachingClass(code='scope-class-2', name='Scope class 2',
                              academic_term_id=case.term, status='active')
        second_admin = User(username='scope-admin-2', real_name='scope-admin-2', role='admin',
                            status='active', password_hash='not-login')
        db.add_all([klass, second_admin])
        db.flush()
        offering = CourseOffering(course_id=case.course, academic_term_id=case.term,
                                  teaching_class_id=klass.id, teacher_id=case.teacher,
                                  code='SECOND', status='active')
        db.add(offering)
        db.flush()
        result = (offering.id, second_admin.id, klass.id)
        db.commit()
        return result


def test_mysql_opposite_offering_locks_follow_id_order(mysql_scope_factory):
    factory = mysql_scope_factory
    case = make_scope_case(factory)
    second, second_admin, _ = _add_second_offering(factory, case)
    barrier = Barrier(2)

    def lock(actor_id, order):
        with factory() as db:
            db.execute(text('SET SESSION innodb_lock_wait_timeout=10'))
            actor = db.get(User, actor_id)
            barrier.wait(timeout=10)
            lock_offerings_sorted(db, order, actor, write=True)
            db.commit()
            return 'ok'

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(lock, case.admin, [case.offering, second]),
                   pool.submit(lock, second_admin, [second, case.offering])]
        assert sorted(future.result(timeout=20) for future in futures) == ['ok', 'ok']
    with factory() as db:
        transfer(case.offering, case.student,
                 Transfer(destination_offering_id=second, reason='Opposite order transfer'),
                 db=db, user=db.get(User, case.admin))
    with factory() as db:
        with pytest.raises(HTTPException) as denied:
            transfer_record_grade(case.offering, 10 ** 9,
                                  RecordTransfer(source_offering_id=second,
                                                 reason='Opposite order record transfer'),
                                  db=db, user=db.get(User, second_admin))
        assert denied.value.detail['code'] == 'HISTORY_SCOPE_CHANGED'
        db.rollback()
