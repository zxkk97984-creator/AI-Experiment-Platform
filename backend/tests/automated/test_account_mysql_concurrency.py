"""Real parallel MySQL checks; opt in only with a dedicated disposable database.

DAI_TEST_MYSQL_URL must name an EMPTY database beginning ``dai_test_account_``.
Never uses DAI_DATABASE_URL or the developer's application database.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import os
from threading import Barrier

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.api.account_management import BatchConfirm
from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.models import (AcademicTerm, AdminBatch, AdministrativeClass,
                        AdministrativeClassMembership, AuditEvent, Course, Major,
                        OfferingEnrollment, User)
from app.models.teaching import CourseOffering
from app.services import account_batch_service as batches, account_service as accounts
from app.services.teaching_query_policy import lock_current_actor
from conftest import create_user


@pytest.fixture()
def db_session_factory():
    raw = os.environ.get('DAI_TEST_MYSQL_URL')
    if not raw:
        pytest.skip('Requires DAI_TEST_MYSQL_URL pointing to a dedicated empty dai_test_account_* MySQL database')
    url = make_url(raw)
    if url.get_backend_name() != 'mysql' or not (url.database or '').startswith('dai_test_account_'):
        pytest.fail('Refusing MySQL tests outside a dedicated dai_test_account_* database')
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


def test_mysql_account_clock_uses_utc(db_session_factory):
    from app.services.time_utils import as_utc
    with db_session_factory() as db:
        current = batches.now_db(db)
        utc = as_utc(db.scalar(text('SELECT UTC_TIMESTAMP()')))
        assert abs((current - utc).total_seconds()) < 5


def test_mysql_role_change_rechecks_enrollment_after_authentication(db_session_factory):
    admin = create_user(db_session_factory, 'admin-identity', 'admin')
    teacher = create_user(db_session_factory, 'teacher-identity', 'teacher')
    student = create_user(db_session_factory, 'student-identity', 'student')
    offering_id, _ = _offering(db_session_factory, teacher, code='RACE')
    with db_session_factory() as db:
        actor = db.get(User, admin.id)
        assert db.scalar(select(OfferingEnrollment.id)) is None
        with db_session_factory.begin() as other:
            other.add(OfferingEnrollment(offering_id=offering_id, student_id=student.id, status='active'))
        with pytest.raises(HTTPException) as exc:
            accounts.update_identity(db, student.id, {'role': 'teacher'}, actor)
        assert exc.value.detail['code'] == 'STUDENT_HAS_ACTIVE_ENROLLMENTS'
        db.rollback()
    with db_session_factory() as db:
        assert db.get(User, student.id).role == 'student'
        assert db.scalar(select(OfferingEnrollment.student_id)) == student.id


def test_mysql_reset_rechecks_new_exam_after_old_snapshot(db_session_factory, test_settings):
    from app.api.account_management import ResetSelection
    from app.models import AdminBatchItem
    from conftest import make_exam_submission
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, 'admin-reset', 'admin')
    student = create_user(db_session_factory, 'student', 'student')
    with db_session_factory() as db:
        batch = batches.create_reset_preview(db, admin, ResetSelection(student_ids=[student.id]), test_settings)
        actor = db.get(User, admin.id)
        make_exam_submission(db_session_factory, status='started')
        batches.confirm_batch(db, batch.id, actor, BatchConfirm(
            preview_digest=batch.preview_digest, current_password='Passw0rd!', reason='重置'), test_settings)
    with db_session_factory() as db:
        assert db.scalar(select(AdminBatchItem.status).where(AdminBatchItem.batch_id == batch.id)) == 'skipped'
        assert db.get(User, student.id).credential_version == student.credential_version


def test_mysql_enrollment_rechecks_changed_student_before_writing(db_session_factory):
    from app.services.offering_service import enroll_student
    teacher = create_user(db_session_factory, 'teacher-roster', 'teacher')
    student = create_user(db_session_factory, 'student-roster', 'student')
    offering_id, _ = _offering(db_session_factory, teacher, code='ROSTER')
    with db_session_factory() as db:
        offering = db.get(CourseOffering, offering_id)
        cached = db.get(User, student.id)
        with db_session_factory.begin() as other:
            other.get(User, student.id).status = 'disabled'
        with pytest.raises(HTTPException) as exc:
            enroll_student(db, offering, cached.id, origin='manual')
        assert exc.value.detail['code'] == 'INVALID_STUDENT'
        db.rollback()
    with db_session_factory() as db:
        assert db.scalar(select(OfferingEnrollment.id)) is None


def test_mysql_simultaneous_admin_disables_preserve_one_active_admin(db_session_factory):
    first = create_user(db_session_factory, 'parallel-admin-a', 'admin')
    second = create_user(db_session_factory, 'parallel-admin-b', 'admin')
    with db_session_factory() as db:
        accounts.lock_policy(db)
        db.commit()
    barrier = Barrier(2)
    def disable(actor_id, target_id):
        with db_session_factory() as db:
            actor = db.get(User, actor_id)
            barrier.wait(timeout=10)
            try:
                accounts.update_identity(db, target_id, {'status': 'disabled'}, actor)
                db.commit()
                return 'success'
            except HTTPException as exc:
                db.rollback()
                return exc.detail['code']
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(disable, first.id, second.id), pool.submit(disable, second.id, first.id)]
        results = [future.result(timeout=30) for future in futures]
    assert sorted(results) == ['LAST_ADMIN', 'success']
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(User).where(User.role == 'admin', User.status == 'active')) == 1


def test_mysql_two_workers_claim_and_apply_batch_once(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, 'parallel-batch-admin', 'admin')
    with db_session_factory() as db:
        db.add(Major(code='DATA', name='大数据专业', status='active'))
        db.commit()
        actor = db.get(User, admin.id)
        preview = batches.create_import_preview(db, actor, 'administrative_classes',
                  {'schema_version': 2},
                  [(2, {'class_code': 'ONCE', 'class_name': 'Only once',
                        'major_code': 'DATA', 'entry_year': 2024})], test_settings)
        batch_id = preview.id
        batches.confirm_batch(db, preview.id, actor, BatchConfirm(preview_digest=preview.preview_digest), test_settings)
    barrier = Barrier(2)
    def run():
        with db_session_factory() as db:
            barrier.wait(timeout=10)
            claim = batches.claim_batch(db)
        if claim:
            batches.process_batch(db_session_factory, *claim, test_settings)
        return claim
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run), pool.submit(run)]
        claims = [future.result(timeout=30) for future in futures]
    assert sum(claim is not None for claim in claims) == 1
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch_id).status == 'succeeded'
        assert db.scalar(select(func.count()).select_from(AdministrativeClass).where(
            AdministrativeClass.code == 'ONCE')) == 1
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.batch_id == batch_id, AuditEvent.action == 'administrative_class.create')) == 1


def test_mysql_import_detects_identity_change_committed_by_another_session(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, 'conflict-batch-admin', 'admin')
    student = create_user(db_session_factory, '00009000', 'student', real_name='Original name')
    with db_session_factory() as db:
        db.get(User, student.id).student_no = '00009000'
        db.commit()
        actor = db.get(User, admin.id)
        preview = batches.create_import_preview(db, actor, 'administrative_students',
                  {'schema_version': 2}, [
            (2, {'student_no': '00009000', 'real_name': 'Original name'}),
            (3, {'student_no': '00009001', 'real_name': 'Must not be created'}),
        ], test_settings)
        batch_id = preview.id
        batches.confirm_batch(db, batch_id, actor, BatchConfirm(preview_digest=preview.preview_digest), test_settings)
        claim = batches.claim_batch(db)
    batches.prepare_hashes(db_session_factory, *claim, test_settings)
    with db_session_factory() as other:
        other.get(User, student.id).real_name = 'Corrected name'
        other.commit()
    batches.process_batch(db_session_factory, *claim, test_settings)
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch_id).status == 'conflict'
        assert db.get(User, student.id).real_name == 'Corrected name'
        assert db.scalar(select(User).where(User.student_no == '00009001')) is None


# ── Delegated account management (teacher) concurrency ──────────────────────


def _offering(db_session_factory, teacher, *, code):
    with db_session_factory() as db:
        term = AcademicTerm(code=f'TERM-{code}', name='并发学期', start_date=date(2026, 9, 1),
                            end_date=date(2027, 1, 15), status='active')
        db.add(term)
        db.flush()
        course = Course(title=f'并发课程-{code}', teacher_id=teacher.id, status='published')
        db.add(course)
        db.flush()
        offering = CourseOffering(course_id=course.id, academic_term_id=term.id,
                                  teacher_id=teacher.id, status='active', code=code, name=code)
        db.add(offering)
        db.commit()
        return offering.id, term.id


def _import_preview(db_session_factory, test_settings, actor, offering_id, rows):
    with db_session_factory() as db:
        current = db.get(User, actor.id)
        preview = batches.create_import_preview(
            db, current, 'administrative_students',
            {'schema_version': 2, 'offering_id': offering_id},
            [(2 + index, {'student_no': no, 'real_name': name})
             for index, (no, name) in enumerate(rows)],
            test_settings, offering=db.get(CourseOffering, offering_id))
        return preview.id, preview.preview_digest


def _confirm_import(db_session_factory, test_settings, actor, batch_id, digest, *, reason='并发确认'):
    with db_session_factory() as db:
        current = db.get(User, actor.id)
        batches.confirm_batch(db, batch_id, current,
                              BatchConfirm(preview_digest=digest, current_password='Passw0rd!',
                                           reason=reason), test_settings)


def _major_class(db_session_factory, *, code):
    with db_session_factory() as db:
        major = Major(code=f'MAJ-{code}', name=f'专业{code}', status='active')
        db.add(major)
        db.flush()
        klass = AdministrativeClass(major_id=major.id, entry_year=2026, code=f'CLS-{code}',
                                    name=f'班{code}', status='active')
        db.add(klass)
        db.commit()
        return klass.id


def test_mysql_concurrent_teacher_creation_of_same_student_is_exactly_once(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    teacher = create_user(db_session_factory, 'par-create-teacher', 'teacher')
    offering_id, _ = _offering(db_session_factory, teacher, code='CREATE')
    class_id = _major_class(db_session_factory, code='CREATE')
    barrier = Barrier(2)

    def create():
        with db_session_factory() as db:
            actor = db.get(User, teacher.id)
            offering = db.get(CourseOffering, offering_id)
            administrative_class = db.get(AdministrativeClass, class_id)
            barrier.wait(timeout=10)
            try:
                accounts.create_student_account(
                    db, actor, student_no='00007777', real_name='并发学生', department=None,
                    reason='并发建号', administrative_class=administrative_class,
                    offering=offering, settings=test_settings)
                db.commit()
                return 'success'
            except IntegrityError:
                db.rollback()
                return 'identity_conflict'
            except HTTPException as exc:
                db.rollback()
                return exc.detail['code']

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create), pool.submit(create)]
        results = [future.result(timeout=60) for future in futures]
    assert sum(result == 'success' for result in results) == 1, results
    other = next(result for result in results if result != 'success')
    assert other in {'identity_conflict', 'USERNAME_EXISTS', 'STUDENT_NO_EXISTS'}, results
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(User).where(
            User.student_no == '00007777')) == 1
        student = db.scalar(select(User).where(User.student_no == '00007777'))
        assert db.scalar(select(func.count()).select_from(OfferingEnrollment).where(
            OfferingEnrollment.student_id == student.id)) == 1


def test_mysql_concurrent_auto_class_creation_is_exactly_once(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    first = create_user(db_session_factory, 'par-class-admin-a', 'admin')
    second = create_user(db_session_factory, 'par-class-admin-b', 'admin')
    with db_session_factory() as db:
        db.add(Major(code='PAR-CLASS', name='并发建班专业', status='active'))
        db.commit()
    definition = {'class_code': 'PAR-AUTO-CLASS', 'class_name': '并发自动班',
                  'major_code': 'PAR-CLASS', 'entry_year': '2026'}

    def preview(actor, student_no, name):
        with db_session_factory() as db:
            current = db.get(User, actor.id)
            row = {'student_no': student_no, 'real_name': name, **definition}
            batch = batches.create_import_preview(
                db, current, 'administrative_students', {'schema_version': 2},
                [(2, row)], test_settings)
            batches.confirm_batch(db, batch.id, current,
                                  BatchConfirm(preview_digest=batch.preview_digest,
                                               reason='并发自动建班'), test_settings)
            return batch.id

    batch_a = preview(first, '00008201', 'A班学生')
    batch_b = preview(second, '00008202', 'B班学生')
    with db_session_factory() as db:
        claim_a = batches.claim_batch(db)
        claim_b = batches.claim_batch(db)
    assert claim_a is not None and claim_b is not None
    barrier = Barrier(2)

    def work(claim):
        barrier.wait(timeout=10)
        batches.process_batch(db_session_factory, *claim, test_settings)
        return claim[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(work, claim_a), pool.submit(work, claim_b)]
        [future.result(timeout=120) for future in futures]
    with db_session_factory() as db:
        statuses = {batch_id: db.get(AdminBatch, batch_id).status
                    for batch_id in (batch_a, batch_b)}
        assert sorted(statuses.values()) == ['conflict', 'succeeded'], statuses
        classes = list(db.scalars(select(AdministrativeClass).where(
            AdministrativeClass.code == 'PAR-AUTO-CLASS')))
        assert len(classes) == 1
        users = list(db.scalars(select(User).where(User.student_no.in_(
            ['00008201', '00008202']))))
        assert len(users) == 1
        memberships = list(db.scalars(select(AdministrativeClassMembership).where(
            AdministrativeClassMembership.administrative_class_id == classes[0].id,
            AdministrativeClassMembership.status == 'active')))
        assert len(memberships) == 1
        class_audits = db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'administrative_class.create',
            AuditEvent.batch_id.in_([batch_a, batch_b])))
        assert class_audits == 1
        completed = db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'batch.complete',
            AuditEvent.batch_id.in_([batch_a, batch_b])))
        assert completed == 1


def test_mysql_import_creation_races_term_close_without_partial_accounts(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    teacher = create_user(db_session_factory, 'par-term-teacher', 'teacher')
    offering_id, term_id = _offering(db_session_factory, teacher, code='TERM')
    batch_id, digest = _import_preview(db_session_factory, test_settings, teacher, offering_id,
                                       [('00007801', '关学期学生')])
    _confirm_import(db_session_factory, test_settings, teacher, batch_id, digest, reason='关学期并发')
    barrier = Barrier(2)

    def run_worker():
        with db_session_factory() as db:
            claim = batches.claim_batch(db)
        barrier.wait(timeout=10)
        batches.process_batch(db_session_factory, *claim, test_settings)
        return 'worker'

    def close_term():
        barrier.wait(timeout=10)
        with db_session_factory() as db:
            db.get(AcademicTerm, term_id).status = 'closed'
            db.commit()
        return 'closed'

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_worker), pool.submit(close_term)]
        [future.result(timeout=120) for future in futures]
    # Operational errors (if any) requeue the batch; finish it deterministically.
    for _ in range(3):
        with db_session_factory() as db:
            status = db.get(AdminBatch, batch_id).status
        if status != 'queued':
            break
        with db_session_factory() as db:
            claim = batches.claim_batch(db)
        if claim:
            batches.process_batch(db_session_factory, *claim, test_settings)
    with db_session_factory() as db:
        batch = db.get(AdminBatch, batch_id)
        student = db.scalar(select(User).where(User.student_no == '00007801'))
        enrollment = (db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.student_id == student.id)) if student else None)
        assert batch.status in ('succeeded', 'failed'), batch.status
        if batch.status == 'succeeded':
            assert batch.error_code is None
            assert student is not None and enrollment is not None
            assert enrollment.status == 'active'
        else:
            assert batch.error_code == 'OFFERING_READ_ONLY'
            assert student is None and enrollment is None
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'batch.complete')) == (1 if batch.status == 'succeeded' else 0)


def test_mysql_worker_actor_revocation_blocks_batch_without_partial_accounts(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    teacher = create_user(db_session_factory, 'par-revoke-teacher', 'teacher')
    offering_id, _ = _offering(db_session_factory, teacher, code='REVOKE')
    batch_id, digest = _import_preview(db_session_factory, test_settings, teacher, offering_id,
                                       [('00007901', '撤权学生')])
    _confirm_import(db_session_factory, test_settings, teacher, batch_id, digest, reason='撤权前确认')
    with db_session_factory() as db:
        db.get(User, teacher.id).status = 'disabled'
        db.commit()
        claim = batches.claim_batch(db)
    batches.process_batch(db_session_factory, *claim, test_settings)
    with db_session_factory() as db:
        batch = db.get(AdminBatch, batch_id)
        assert batch.status == 'failed'
        assert batch.error_code == 'ACTOR_UNAVAILABLE'
        assert db.scalar(select(User).where(User.student_no == '00007901')) is None
        assert db.scalar(select(func.count()).select_from(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == offering_id)) == 0
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'batch.complete')) == 0
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'batch.confirm', AuditEvent.batch_id == batch_id)) == 1


def test_mysql_worker_duplicate_retry_does_not_duplicate_accounts(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, 'par-retry-admin', 'admin')
    with db_session_factory() as db:
        actor = db.get(User, admin.id)
        preview = batches.create_import_preview(
            db, actor, 'administrative_students', {'schema_version': 2},
            [(2, {'student_no': '00008001', 'real_name': '重试学生'})], test_settings)
        batch_id = preview.id
        batches.confirm_batch(db, batch_id, actor,
                              BatchConfirm(preview_digest=preview.preview_digest, reason='重复重试'),
                              test_settings)
        claim = batches.claim_batch(db)
    batches.process_batch(db_session_factory, *claim, test_settings)
    # A duplicate delivery of the same lease must not replay successful work.
    batches.process_batch(db_session_factory, *claim, test_settings)
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch_id).status == 'succeeded'
        assert db.scalar(select(func.count()).select_from(User).where(
            User.student_no == '00008001')) == 1
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'user.create', AuditEvent.batch_id == batch_id)) == 1
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == 'batch.complete', AuditEvent.batch_id == batch_id)) == 1


def test_mysql_teacher_confirm_batch_b_while_worker_applies_batch_a_no_deadlock(db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    teacher = create_user(db_session_factory, 'par-cross-teacher', 'teacher')
    offering_id, _ = _offering(db_session_factory, teacher, code='CROSS')
    batch_a, digest_a = _import_preview(db_session_factory, test_settings, teacher, offering_id,
                                        [('00008101', 'A学生')])
    _confirm_import(db_session_factory, test_settings, teacher, batch_a, digest_a, reason='批次A')
    batch_b, digest_b = _import_preview(db_session_factory, test_settings, teacher, offering_id,
                                        [('00008102', 'B学生')])
    barrier = Barrier(2)

    def worker_a():
        with db_session_factory() as db:
            claim = batches.claim_batch(db)
        barrier.wait(timeout=10)
        batches.process_batch(db_session_factory, *claim, test_settings)
        return 'worker'

    def confirmer_b():
        with db_session_factory() as db:
            actor = db.get(User, teacher.id)
            barrier.wait(timeout=10)
            # Simulate the API reauthentication path: actor lock before policy.
            lock_current_actor(db, actor)
            batches.confirm_batch(db, batch_b, actor,
                                  BatchConfirm(preview_digest=digest_b,
                                               current_password='Passw0rd!', reason='批次B'),
                                  test_settings)
        return 'confirmer'

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker_a), pool.submit(confirmer_b)]
        results = [future.result(timeout=120) for future in futures]
    assert sorted(results) == ['confirmer', 'worker']
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch_a).status == 'succeeded'
        assert db.get(AdminBatch, batch_b).status == 'queued'
        assert db.scalar(select(User).where(User.student_no == '00008101')) is not None
        assert db.scalar(select(User).where(User.student_no == '00008102')) is None
