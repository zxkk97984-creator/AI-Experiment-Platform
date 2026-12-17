"""Account writes must preserve teaching relationships across request scopes."""
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import select

from app.models import AdminBatch, AdministrativeClassMembership, AuditEvent, User
from app.models.credential_delivery import CredentialDelivery
from app.services import account_service as accounts
from app.services.teaching_query_policy import install_request_scope
from conftest import auth_header, create_user, login, make_exam_submission
from test_account_batches import confirm, preview, run_worker
from test_account_mysql_concurrency import _major_class


@pytest.fixture
def manager(client, db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    actor = create_user(db_session_factory, 'other-teacher', 'teacher')
    return auth_header(login(client, actor.username)[0])


@pytest.mark.parametrize('phase', ['single', 'preview', 'confirm', 'worker'])
def test_reset_respects_exam_outside_teacher_scope(
    client, db_session_factory, test_settings, manager, phase,
):
    student = create_user(db_session_factory, 'student', 'student')

    def start():
        make_exam_submission(db_session_factory, status='started')

    if phase in ('single', 'preview'):
        start()
    request = dict(current_password='Passw0rd!', reason='学生申请')
    if phase == 'single':
        response = client.post(f'/api/v1/users/{student.id}/password-reset', headers=manager, json=request)
        assert response.status_code == 409, response.text
        assert response.json()['detail']['code'] == 'EXAM_IN_PROGRESS'
    else:
        response = client.post('/api/v1/admin/password-resets/preview', headers=manager,
                               json={'student_ids': [student.id]})
        assert response.status_code == 200, response.text
        batch = response.json()
        assert batch['summary']['skipped'] == int(phase == 'preview')
        if phase == 'confirm':
            start()
        assert confirm(client, manager, batch, **request).status_code == 202
        if phase == 'worker':
            start()
        run_worker(db_session_factory, test_settings)
        with db_session_factory() as db:
            assert db.get(AdminBatch, batch['id']).summary['skipped'] == 1
    with db_session_factory() as db:
        saved = db.get(User, student.id)
        assert saved.password_hash == student.password_hash
        assert saved.session_version == student.session_version
        if phase != 'worker':
            assert saved.credential_version == student.credential_version
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.action == 'password.reset')) is None
        assert db.scalar(select(CredentialDelivery.id).where(CredentialDelivery.state == 'issued')) is None


def test_student_cannot_leave_role_with_active_administrative_membership(client, db_session_factory):
    admin = create_user(db_session_factory, 'manager', 'admin')
    student = create_user(db_session_factory, 'enrolled', 'student')
    klass = _major_class(db_session_factory, code='HOMEROOM')
    from app.services.time_utils import utc_now
    with db_session_factory.begin() as db:
        db.add(AdministrativeClassMembership(administrative_class_id=klass, student_id=student.id,
                                             active_student_id=student.id, joined_at=utc_now()))
    response = client.patch(f'/api/v1/users/{student.id}', headers=auth_header(login(client, admin.username)[0]),
                            json={'role': 'teacher'})
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'STUDENT_HAS_ADMINISTRATIVE_CLASS'
    with db_session_factory() as db:
        assert db.get(User, student.id).role == 'student'


def test_temporary_student_cannot_be_promoted_and_disabled_creation_cannot_enroll(
    client, db_session_factory, test_settings,
):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, 'manager', 'admin')
    headers = auth_header(login(client, admin.username)[0])
    payload = {'student_no': '00042', 'real_name': '学生', 'role': 'student'}
    klass = _major_class(db_session_factory, code='ASSIGN')
    denied = client.post('/api/v1/users', headers=headers, json={
        **payload, 'status': 'disabled', 'administrative_class_id': klass,
    })
    assert denied.status_code == 422
    created = client.post('/api/v1/users', headers=headers, json=payload)
    assert created.status_code == 201, created.text
    ident = created.json()['id']
    result = client.patch(f'/api/v1/users/{ident}', headers=headers, json={'role': 'admin'})
    assert result.status_code == 409
    assert result.json()['detail']['code'] == 'PASSWORD_CHANGE_REQUIRED'
    with db_session_factory() as db:
        assert db.get(User, ident).role == 'student'
        assert db.scalar(select(AdministrativeClassMembership.id)) is None


def test_revoked_operator_cannot_finish_identity_write(db_session_factory):
    actor = create_user(db_session_factory, 'revoked', 'admin')
    student = create_user(db_session_factory, 'unchanged', 'student')
    with db_session_factory() as db:
        current = db.get(User, actor.id)
        install_request_scope(db, current)
        with db_session_factory.begin() as other:
            other.get(User, actor.id).status = 'disabled'
        with pytest.raises(HTTPException) as error:
            accounts.update_identity(db, student.id, {'real_name': 'changed'}, current)
        assert error.value.status_code == 403
        db.rollback()
    with db_session_factory() as db:
        assert db.get(User, student.id).real_name == student.real_name


def test_admin_import_cannot_run_with_teacher_permissions(client, db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    actor = create_user(db_session_factory, 'former-admin', 'admin')
    headers = auth_header(login(client, actor.username)[0])
    batch = preview(client, headers, [['0099', '待分班']])
    assert confirm(client, headers, batch, reason='入学').status_code == 202
    with db_session_factory.begin() as db:
        db.get(User, actor.id).role = 'teacher'
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch['id']).status == 'failed'
        assert db.scalar(select(User.id).where(User.student_no == '0099')) is None


def test_cli_does_not_convert_existing_student(db_session_factory, monkeypatch):
    from app import cli
    student = create_user(db_session_factory, 'reserved', 'student')
    monkeypatch.setattr(cli, 'SessionLocal', db_session_factory)
    with db_session_factory() as db:
        monkeypatch.setattr(cli, 'engine', db.get_bind())
    with pytest.raises(SystemExit, match='非管理员'):
        cli.create_admin(student.username, 'FixtureAdmin!42', '管理员')
    with db_session_factory() as db:
        saved = db.get(User, student.id)
        assert saved.role == 'student'
        assert saved.real_name == student.real_name
        assert saved.password_hash == student.password_hash
        assert saved.session_version == student.session_version


@pytest.mark.parametrize('phase', ['preview', 'confirmed'])
def test_excel_reset_is_bound_to_preview_identity(client, db_session_factory, test_settings, manager, phase):
    from test_password_reset_excel import upload
    from app.models import AdminBatchItem
    student = create_user(db_session_factory, 'legacy-login', 'student')
    with db_session_factory.begin() as db:
        db.get(User, student.id).student_no = '0012'
    batch = upload(client, manager, [['0012']]).json()
    assert batch['summary']['eligible'] == 1

    def correct_number():
        with db_session_factory.begin() as db:
            db.get(User, student.id).student_no = '0013'

    if phase == 'preview':
        correct_number()
    assert confirm(client, manager, batch, current_password='Passw0rd!', reason='更正').status_code == 202
    if phase == 'confirmed':
        correct_number()
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        item = db.scalar(select(AdminBatchItem).where(AdminBatchItem.batch_id == batch['id']))
        assert item.status == 'skipped'
        assert '学号' in item.result['message']
        assert db.get(User, student.id).password_hash == student.password_hash


def test_excel_reset_skips_exam_outside_teacher_scope(client, db_session_factory, manager):
    from test_password_reset_excel import upload
    student = create_user(db_session_factory, 'student', 'student')
    with db_session_factory.begin() as db:
        db.get(User, student.id).student_no = '0012'
    make_exam_submission(db_session_factory, status='started')
    result = upload(client, manager, [['0012']])
    assert result.status_code == 200
    assert result.json()['summary'] == {'selected': 1, 'skipped': 1, 'eligible': 0, 'errors': 0}


def test_reset_progress_tracks_committed_rows_across_pages(
    client, db_session_factory, test_settings, manager, monkeypatch,
):
    from app.services import account_batch_service as worker
    students = [create_user(db_session_factory, name, 'student') for name in ('alpha', 'beta')]
    batch = client.post('/api/v1/admin/password-resets/preview', headers=manager,
                        json={'student_ids': [s.id for s in students]}).json()
    assert confirm(client, manager, batch, current_password='Passw0rd!', reason='补发').status_code == 202
    url = f"/api/v1/admin/batches/{batch['id']}?page=1&page_size=1"
    heartbeat = worker.heartbeat
    observed = []

    def after_commit(db, batch_id, token):
        heartbeat(db, batch_id, token)
        detail = client.get(url, headers=manager).json()
        assert len(detail['items']) == 1
        if detail['status'] == 'applying':
            observed.append(detail['progress'])

    monkeypatch.setattr(worker, 'heartbeat', after_commit)
    run_worker(db_session_factory, test_settings)
    assert observed == [{'succeeded': 1, 'pending': 1}, {'succeeded': 2}]
    final = client.get(url, headers=manager).json()
    assert final['status'] == 'succeeded'
    assert final['progress'] == {'succeeded': 2}
    with db_session_factory() as db:
        assert all(db.get(User, s.id).session_version == s.session_version + 1 for s in students)
