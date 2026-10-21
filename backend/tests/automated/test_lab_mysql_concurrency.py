"""Lab submission lock-scope proofs using independent MySQL transactions.

Opt in with DAI_TEST_LAB_LOCK_MYSQL_URL. Only the explicitly reserved empty
schema dai_lab_lock_verify is accepted; application databases are never used.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import make_url

from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.models import (EnvironmentProfile, EnvironmentVersion, ExperimentRecord, LabRecord,
    NotebookTemplateVersion, User)
from app.schemas import ExperimentSubmitRequest
from app.services.lab_submission_service import submit_lab
from lab_test_support import make_case

pytestmark = pytest.mark.no_auto_env_seed

SCHEMA = 'dai_lab_lock_verify'


@pytest.fixture()
def mysql_factory():
    raw = os.environ.get('DAI_TEST_LAB_LOCK_MYSQL_URL')
    if not raw:
        pytest.skip('Requires dedicated empty dai_lab_lock_verify MySQL schema')
    url = make_url(raw)
    if url.get_backend_name() != 'mysql' or url.database != SCHEMA:
        pytest.fail('Refusing lab lock tests outside reserved disposable schema')
    engine = create_engine_from_url(raw).execution_options(isolation_level='REPEATABLE READ')
    if inspect(engine).get_table_names():
        engine.dispose()
        pytest.fail('Refusing to modify nonempty concurrency verification schema')
    Base.metadata.create_all(engine)
    factory = sessionmaker_for_engine(engine)
    with factory() as db:
        profile = EnvironmentProfile(slug='basic', display_name='Python 基础', status='active')
        db.add(profile)
        db.flush()
        db.add(EnvironmentVersion(profile_id=profile.id, version_number=1, status='available',
            base_image_ref='python:3.12-slim@sha256:' + '0' * 64,
            image_digest='sha256:' + '1' * 64, python_version='3.12',
            minimum_memory_mb=256, manifest_sha256='c' * 64))
        db.commit()
    try:
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(text('UPDATE notebook_templates SET current_version_id = NULL'))
            connection.execute(text('UPDATE environment_profiles SET current_version_id = NULL'))
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def case(mysql_factory, test_settings):
    source = make_case(mysql_factory, test_settings)
    with mysql_factory() as db:
        version = db.get(NotebookTemplateVersion, source.version_id)
        record_ids = {}
        for name, student, offering in (
                ('one', source.student, source.offering_id),
                ('two', source.other_student, source.other_offering_id)):
            row = ExperimentRecord(offering_id=offering, scope_key=f'offering:{offering}',
                module_id=source.module_id, template_version_id=version.id,
                environment_version_id=version.environment_version_id, student_id=student.id,
                status='started', cells_sources={'code': 'print(1)', 'report': 'My analysis'})
            db.add(row)
            db.flush()
            db.add(LabRecord(record_id=row.id, assessment_id=source.assessment_id))
            record_ids[name] = row.id
        db.commit()
    return SimpleNamespace(student_one=source.student.id, student_two=source.other_student.id,
        record_one=record_ids['one'], record_two=record_ids['two'], settings=test_settings)


def _submit(factory, settings, user_id, record_id, expected_revision=1):
    with factory() as db:
        db.execute(text('SET SESSION innodb_lock_wait_timeout=2'))
        try:
            submission = submit_lab(db, db.get(ExperimentRecord, record_id), db.get(User, user_id),
                ExperimentSubmitRequest(client_request_id=uuid4(),
                                        expected_record_revision=expected_revision), settings)
            db.commit()
            return 'ok', submission.id
        except HTTPException as exc:
            db.rollback()
            return 'http', exc.status_code
        except Exception as exc:  # noqa: BLE001 - lock timeout is the regression signal
            db.rollback()
            return 'error', repr(exc)


def test_different_students_submit_without_blocking(mysql_factory, case):
    """Different learners hold only shared course/term locks; neither waits for the other."""
    started, finished = Event(), Event()
    result = {}

    def second():
        started.set()
        try:
            result['second'] = _submit(mysql_factory, case.settings, case.student_two, case.record_two)
        finally:
            finished.set()

    with mysql_factory() as db:
        db.execute(text('SET SESSION innodb_lock_wait_timeout=2'))
        first = submit_lab(db, db.get(ExperimentRecord, case.record_one),
            db.get(User, case.student_one),
            ExperimentSubmitRequest(client_request_id=uuid4(), expected_record_revision=1), case.settings)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(second)
            assert started.wait(timeout=5)
            assert finished.wait(timeout=8), 'second student blocked on first student transaction'
            db.commit()

    assert first.id is not None
    assert result['second'][0] == 'ok', result['second']
    with mysql_factory() as db:
        assert db.scalar(select(func.count()).select_from(ExperimentRecord)) == 2


def test_same_student_concurrent_submissions_only_one_wins(mysql_factory, case):
    """The actor row serializes one learner's concurrent formal submissions."""
    started, finished = Event(), Event()
    result = {}

    def second():
        started.set()
        try:
            result['second'] = _submit(mysql_factory, case.settings, case.student_one, case.record_one)
        finally:
            finished.set()

    with mysql_factory() as db:
        db.execute(text('SET SESSION innodb_lock_wait_timeout=2'))
        first = submit_lab(db, db.get(ExperimentRecord, case.record_one),
            db.get(User, case.student_one),
            ExperimentSubmitRequest(client_request_id=uuid4(), expected_record_revision=1), case.settings)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(second)
            assert started.wait(timeout=5)
            db.commit()
            assert finished.wait(timeout=8), 'second request never returned'

    assert first.id is not None
    assert result['second'] == ('http', 409), result['second']
    with mysql_factory() as db:
        from app.models import ExperimentSubmission

        assert db.scalar(select(func.count()).select_from(ExperimentSubmission)) == 1
