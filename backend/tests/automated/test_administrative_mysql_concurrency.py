"""Real MySQL race: one student cannot acquire two active administrative classes.

Opt in only with ``DAI_TEST_ADMIN_MYSQL_URL`` naming an EMPTY disposable
database whose name starts with ``dai_test_admin_``. Never uses the application
or the shared account-review database.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier

import pytest
from fastapi import HTTPException
from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import make_url

from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.models import AdministrativeClass, AdministrativeClassMembership, AuditEvent, Major, User
from app.services import account_service as accounts
from app.services import administrative_service
from conftest import create_user


@pytest.fixture()
def db_session_factory():
    raw = os.environ.get('DAI_TEST_ADMIN_MYSQL_URL')
    if not raw:
        pytest.skip('Requires DAI_TEST_ADMIN_MYSQL_URL pointing to a dedicated empty dai_test_admin_* MySQL database')
    url = make_url(raw)
    if url.get_backend_name() != 'mysql' or not (url.database or '').startswith('dai_test_admin_'):
        pytest.fail('Refusing MySQL tests outside a dedicated dai_test_admin_* database')
    engine = create_engine_from_url(raw)
    if inspect(engine).get_table_names():
        engine.dispose()
        pytest.fail('Refusing to modify a nonempty database; supply a newly created disposable MySQL database')
    Base.metadata.create_all(engine)
    factory = sessionmaker_for_engine(engine)
    try:
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(text('UPDATE notebook_templates SET current_version_id = NULL'))
            connection.execute(text('UPDATE environment_profiles SET current_version_id = NULL'))
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_mysql_parallel_assign_same_student_to_two_classes_has_one_winner(db_session_factory):
    admin = create_user(db_session_factory, 'parallel-class-admin', 'admin')
    student = create_user(db_session_factory, '20240001', 'student')
    with db_session_factory() as db:
        major = Major(code='DATA', name='大数据专业', status='active')
        db.add(major); db.flush()
        classes = [
            AdministrativeClass(major_id=major.id, code=f'DATA-2024-0{i}', name=f'{i}班',
                                entry_year=2024, status='active')
            for i in (1, 2)
        ]
        db.add_all(classes); db.commit()
        class_ids = [row.id for row in classes]
        student_id = student.id
        admin_id = admin.id
        accounts.lock_policy(db); db.commit()

    barrier = Barrier(2)
    def assign(class_id):
        with db_session_factory() as db:
            barrier.wait(timeout=10)
            accounts.lock_policy(db)
            actor = db.get(User, admin_id)
            klass = db.get(AdministrativeClass, class_id)
            try:
                result = administrative_service.add_members(
                    db, klass=klass, student_ids=[student_id], actor=actor,
                    reason='MySQL 并发分班验收',
                )
                db.commit()
                return ('success', result)
            except HTTPException as exc:
                db.rollback()
                return ('failure', exc.detail['code'])

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(assign, ident) for ident in class_ids]
        outcomes = [future.result(timeout=30) for future in futures]

    assert sorted(outcome[0] for outcome in outcomes) == ['failure', 'success']
    assert [outcome[1] for outcome in outcomes if outcome[0] == 'failure'] == ['ADMINISTRATIVE_MEMBERSHIP_CONFLICT']
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(AdministrativeClassMembership).where(
            AdministrativeClassMembership.active_student_id == student_id)) == 1
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student_id)) in class_ids
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'administrative_class.assign')) == 1
