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


def test_recovery_cannot_freeze_a_lease_added_after_preview(mysql_factory, test_settings):
    from datetime import timedelta
    from app.models import LabResourceLease, LabRun
    from app.services.task_recovery_service import execute_recovery, preview_recovery
    from app.services.time_utils import utc_now

    old = utc_now() - timedelta(hours=1)
    with mysql_factory.begin() as db:
        admin = User(username='recovery-admin', role='admin', real_name='测试管理员',
                     status='active', password_hash='non-login-fixture')
        db.add(admin)
        db.flush()
        run = LabRun(owner_id=admin.id, kind='train', status='queued', created_at=old)
        db.add(run)
    args = dict(task_type='lab_run', task_id=run.id, action='freeze', settings=test_settings)
    with mysql_factory() as db:
        actor = db.get(User, admin.id)
        preview = preview_recovery(db, **args)
        assert preview['allowed']
        with mysql_factory.begin() as other:
            other.add(LabResourceLease(key=f'run:{run.id}', token='other-owner', kind='job',
                                       cpus=1, memory_mb=1024, expires_at=old))
        with pytest.raises(HTTPException) as caught:
            execute_recovery(db, **args, actor=actor, reason='核实资源租约',
                             expected_state=preview['task']['state_version'], idempotency_key='lease-after-preview')
        assert caught.value.status_code == 409
        assert caught.value.detail['fields']['worker_recovery_required'] is True
    with mysql_factory() as db:
        assert db.get(LabRun, run.id).status == 'queued'
        assert db.get(LabResourceLease, f'run:{run.id}').token == 'other-owner'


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


@pytest.mark.parametrize(
    ("second_score", "chosen_index"),
    [(65, 0), (70, 1)],
)
def test_interleaved_reviews_select_current_highest(mysql_factory, case, second_score, chosen_index):
    """Two windows review different attempts. The second commit must compare current scores."""
    from app.api.labs import review
    from app.models import ExperimentSubmission
    from app.schemas.lab import LabReviewRequest
    from lab_test_support import complete

    result, first = _submit(mysql_factory, case.settings, case.student_one, case.record_one)
    assert result == "ok", first
    complete(mysql_factory, first, 95)
    with mysql_factory() as db:
        record = db.get(ExperimentRecord, case.record_one)
        record.cells_sources = {**record.cells_sources, "code": "print(2)"}
        record.record_revision += 1
        revision = record.record_revision
        db.commit()
    result, second = _submit(mysql_factory, case.settings, case.student_one, case.record_one, revision)
    assert result == "ok", second
    complete(mysql_factory, second, 85)

    def teacher(db):
        return db.scalar(select(User).where(User.username == "lab-teacher"))

    def change(db, user, ident, score):
        return review(ident, LabReviewRequest(score=score, reason="Checked notebook", feedback="Final"),
                      db=db, user=user)

    with mysql_factory() as delayed:
        actor = teacher(delayed)  # authentication establishes a REPEATABLE READ snapshot
        with mysql_factory() as fresh:
            assert change(fresh, teacher(fresh), second, second_score)["total"] == second_score
        assert change(delayed, actor, first, 70)["total"] == 70

    with mysql_factory() as db:
        assert db.get(ExperimentSubmission, first).score == 70
        assert db.get(ExperimentSubmission, second).score == second_score
        assert db.get(LabRecord, case.record_one).selected_submission_id == (first, second)[chosen_index]


def test_selection_does_not_lock_another_student_on_same_assessment(mysql_factory, case):
    from app.models import ExperimentSubmission
    from app.api.labs import review
    from app.schemas.lab import LabReviewRequest
    from app.services.lab_grading import lock_lab_records, refresh_selected
    from lab_test_support import complete

    for user_id, record_id in ((case.student_one, case.record_one), (case.student_two, case.record_two)):
        status, ident = _submit(mysql_factory, case.settings, user_id, record_id)
        assert status == "ok", ident
        complete(mysql_factory, ident, 75)

    with mysql_factory() as first, mysql_factory() as second:
        lock_lab_records(first, [case.record_one])
        refresh_selected(first, case.record_one)
        second.execute(text("SET SESSION innodb_lock_wait_timeout=2"))
        actor = second.scalar(select(User).where(User.username == "lab-teacher"))
        other_id = second.scalar(select(ExperimentSubmission.id).where(
            ExperimentSubmission.record_id == case.record_two))
        # The first transaction is still open. Another learner's grade can publish.
        review(other_id, LabReviewRequest(score=87, reason="Checked notebook", feedback="Final"),
               db=second, user=actor)
    with mysql_factory() as db:
        assert db.get(ExperimentSubmission, other_id).score == 87


def test_review_restoring_previous_values_updates_submission_projection(mysql_factory, case):
    """The published revision and the submission row must agree, even for a restored score."""
    from app.api.labs import review
    from app.models import ExperimentSubmission, LabGradeRevision, LabSubmission
    from app.schemas.lab import LabReviewRequest
    from lab_test_support import complete

    status, ident = _submit(mysql_factory, case.settings, case.student_one, case.record_one)
    assert status == "ok", ident
    complete(mysql_factory, ident, 95)

    def teacher(db):
        return db.scalar(select(User).where(User.username == "lab-teacher"))

    with mysql_factory() as delayed:
        actor = teacher(delayed)
        original = delayed.get(ExperimentSubmission, ident)
        restore = LabReviewRequest(score=original.score, feedback=original.feedback, reason="Rechecked")
        with mysql_factory() as fresh:
            review(ident, LabReviewRequest(score=80, feedback="Provisional", reason="First check"),
                   db=fresh, user=teacher(fresh))
        published = review(ident, restore, db=delayed, user=actor)

    with mysql_factory() as db:
        cached = db.get(ExperimentSubmission, ident)
        grade = db.get(LabGradeRevision, db.get(LabSubmission, ident).published_grade_id)
        assert grade.id == published["id"]
        assert (grade.total, grade.feedback) == (restore.score, restore.feedback)
        assert (cached.score, cached.feedback) == (grade.total, grade.feedback)
