"""New roster templates through actual preview/confirmation and account worker."""
from io import BytesIO
from datetime import timedelta

from cryptography.fernet import Fernet
from openpyxl import Workbook, load_workbook
import pytest
from sqlalchemy import select, func

from app.models import (AdministrativeClass, AdministrativeClassMembership, AdminBatch, AuditEvent,
                        User, OfferingEnrollment, TeachingClassStudent)
from app.services import account_batch_service as worker
from app.services.time_utils import utc_now
from test_administrative_classes import make_context, add
from test_account_batches import run_worker, exported_passwords
from conftest import create_user

BASE = '/api/v1/admin'


@pytest.fixture()
def setup(client, db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    return make_context(client, db_session_factory)


def xlsx(headers, rows):
    book = Workbook(); book.active.append(headers)
    for row in rows:
        book.active.append(row)
    output = BytesIO(); book.save(output)
    return output.getvalue()


def preview(client, header, rows, *, kind='administrative_students', headers=None, **scope):
    headers = headers or ['学号', '姓名', '院系', '行政班编码']
    response = client.post(BASE + '/roster-imports/preview', headers=header, data={'kind': kind, **scope},
                           files={'file': ('roster.xlsx', xlsx(headers, rows), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, header, batch):
    return client.post(f'{BASE}/batches/{batch["id"]}/confirm', headers=header,
                       json={'preview_digest': batch['preview_digest'], 'reason': '确认新版行政名单'})


def test_new_students_batch_keeps_credentials_and_never_writes_legacy_or_course_rosters(client, db_session_factory, test_settings, setup):
    _, _, _, header, _, (klass, _) = setup
    batch = preview(client, header, [['0240001', '新增学生', '计算机学院', klass['code']]])
    assert batch['scope']['schema_version'] == 2
    assert batch['summary']['new_accounts'] == 1
    assert confirm(client, header, batch).status_code == 202
    run_worker(db_session_factory, test_settings)
    password = exported_passwords(client, header, batch['id'])['0240001']
    assert len(password) == 16
    with db_session_factory() as db:
        student = db.scalar(select(User).where(User.student_no == '0240001'))
        before = (student.password_hash, student.credential_version, student.session_version)
        assert student.must_change_password
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student.id)) == klass['id']
        assert db.scalar(select(func.count()).select_from(TeachingClassStudent)) == 0
        assert db.scalar(select(func.count()).select_from(OfferingEnrollment)) == 0
    repeated = preview(client, header, [['0240001', '新增学生', '计算机学院', klass['code']]])
    assert confirm(client, header, repeated).status_code == 202
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        student = db.scalar(select(User).where(User.student_no == '0240001'))
        assert before == (student.password_hash, student.credential_version, student.session_version)
        assert db.scalar(select(func.count()).select_from(AdministrativeClassMembership)) == 1


def test_same_student_two_classes_is_batch_error_and_existing_membership_cannot_be_overwritten(client, db_session_factory, setup):
    _, student, _, header, _, (a, b) = setup
    batch = preview(client, header, [['0240002', '同一个人', '', a['code']], ['0240002', '同一个人', '', b['code']]])
    assert batch['summary']['errors'] > 0
    assert confirm(client, header, batch).status_code == 409
    with db_session_factory() as db:
        user = db.get(User, student.id); user.student_no = '0240003'; db.commit()
    add(client, header, a, student)
    batch = preview(client, header, [['0240003', student.real_name, '', b['code']]])
    assert batch['summary']['errors'] > 0
    assert confirm(client, header, batch).status_code == 409


def test_empty_class_preserves_existing_assignment_and_unchanged_password(client, db_session_factory, test_settings, setup):
    _, student, _, header, _, (klass, _) = setup
    with db_session_factory() as db:
        db.get(User, student.id).student_no = '0240004'; db.commit()
    add(client, header, klass, student)
    batch = preview(client, header, [['0240004', student.real_name, '', '']])
    assert confirm(client, header, batch).status_code == 202
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student.id)) == klass['id']


def test_confirmation_revalidates_membership_and_worker_rechecks_after_queue(client, db_session_factory, test_settings, setup):
    _, student, _, header, _, (a, b) = setup
    with db_session_factory() as db:
        db.get(User, student.id).student_no = '0240005'; db.commit()
    batch = preview(client, header, [['0240005', student.real_name, '', a['code']]])
    add(client, header, b, student)
    assert confirm(client, header, batch).status_code == 409
    client.delete(f'/api/v1/administrative-classes/{b["id"]}/students/{student.id}', headers=header, params={'reason': '重新核对'})
    second = preview(client, header, [['0240005', student.real_name, '', a['code']]])
    assert confirm(client, header, second).status_code == 202
    add(client, header, b, student)
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        assert db.get(AdminBatch, second['id']).status == 'conflict'
        assert db.scalar(select(AdministrativeClassMembership.administrative_class_id).where(
            AdministrativeClassMembership.active_student_id == student.id)) == b['id']


def test_class_template_requires_explicit_major_year_and_worker_creates_long_lived_class(client, db_session_factory, test_settings, setup):
    _, _, _, header, _, _ = setup
    response = client.get(BASE + '/roster-imports/template', headers=header, params={'kind': 'administrative_classes'})
    book = load_workbook(BytesIO(response.content), read_only=True)
    assert next(book.active.values) == ('专业编码', '入学年份', '行政班编码', '行政班名称')
    book.close()
    batch = preview(client, header, [['DATA', '2024', 'DATA-24-4', '四班']], kind='administrative_classes',
                    headers=['专业编码', '入学年份', '行政班编码', '行政班名称'])
    assert confirm(client, header, batch).status_code == 202
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        klass = db.scalar(select(AdministrativeClass).where(AdministrativeClass.code == 'DATA-24-4'))
        assert klass.entry_year == 2024 and klass.name == '四班'
        assert not hasattr(klass, 'academic_term_id')


def test_legacy_preview_cannot_be_confirmed_or_reinterpreted(client, db_session_factory, test_settings, setup):
    admin, _, _, header, _, _ = setup
    assert client.get(BASE + '/roster-imports/template', headers=header, params={'kind': 'classes'}).status_code == 409
    response = client.post(BASE + '/roster-imports/preview', headers=header, data={'kind': 'students'},
                           files={'file': ('old.xlsx', xlsx(['学号', '姓名'], [['0240006', '旧格式']]))})
    assert response.status_code == 409
    with db_session_factory() as db:
        old = AdminBatch(id='legacy-import', actor_id=admin.id, kind='students', scope={}, summary={},
                         preview_digest='old-digest', policy_version=1, expires_at=utc_now()+timedelta(hours=1))
        db.add(old); db.commit()
    assert confirm(client, header, {'id': 'legacy-import', 'preview_digest': 'old-digest'}).status_code == 409


def test_seven_column_template_and_worker_auto_creates_class(client, db_session_factory, test_settings, setup):
    _, _, _, header, major, (klass, _) = setup
    columns = ['学号', '姓名', '院系', '行政班编码', '行政班名称', '专业编码', '入学年份']
    response = client.get(BASE + '/roster-imports/template', headers=header,
                          params={'kind': 'administrative_students'})
    book = load_workbook(BytesIO(response.content), read_only=True)
    assert next(book.active.values) == tuple(columns)
    book.close()
    batch = preview(client, header, [
        ['0240010', '自动建一班学生', '计算机学院', 'DATA-26-9', '九班', 'DATA', '2026'],
        ['0240011', '自动建二班学生', '计算机学院', 'DATA-26-9', '九班', 'DATA', '2026'],
    ], headers=columns)
    assert batch['summary']['new_classes'] == 1
    assert batch['summary']['new_accounts'] == 2
    assert batch['summary']['memberships'] == 2
    assert confirm(client, header, batch).status_code == 202
    run_worker(db_session_factory, test_settings)
    with db_session_factory() as db:
        auto = db.scalar(select(AdministrativeClass).where(AdministrativeClass.code == 'DATA-26-9'))
        assert auto is not None
        assert (auto.name, auto.entry_year, auto.major_id) == ('九班', 2026, major['id'])
        memberships = list(db.scalars(select(AdministrativeClassMembership).where(
            AdministrativeClassMembership.administrative_class_id == auto.id,
            AdministrativeClassMembership.status == 'active')))
        assert len(memberships) == 2
        audit = db.scalar(select(AuditEvent).where(
            AuditEvent.action == 'administrative_class.create').order_by(AuditEvent.id.desc()))
        assert audit.batch_id == batch['id']
        assert audit.reason == '确认新版行政名单'
        assert (audit.changes or {}).get('actor_role') == 'admin'


def test_unknown_class_without_full_metadata_is_rejected(client, setup):
    _, _, _, header, _, _ = setup
    batch = preview(client, header, [['0240012', '未知班学生', '', 'NO-SUCH-CLASS']])
    assert batch['summary']['errors'] > 0
    assert batch['summary']['new_classes'] == 0
    assert confirm(client, header, batch).status_code == 409
