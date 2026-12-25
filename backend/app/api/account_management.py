from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db, get_redis_client, pagination, PaginationParams, require_roles
from app.errors import api_error
from app.models import AcademicTerm, AdminBatch, AdminBatchItem, AuditEvent, TeachingClass, User
from app.roles import ACCOUNT_MANAGER_ROLES
from app.services import account_service as accounts
from app.services import account_batch_service as batches
from app.services import credential_delivery_service as credentials
from app.models.credential_delivery import CredentialDelivery
from app.services.offering_service import offering_read_only
from app.services.roster_import_service import parse_xlsx, spreadsheet
from app.services.time_utils import as_utc

router = APIRouter(prefix='/admin', tags=['account-management'])


class PolicyUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: str
    default_password: str | None = None
    temporary_days: int = Field(default=7, ge=1, le=30)


class BatchConfirm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preview_digest: str
    current_password: str | None = None
    reason: str | None = Field(default=None, max_length=500)


class ResetSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    student_ids: list[int] = Field(default_factory=list, max_length=5000)
    class_id: int | None = None  # Legacy reset scope retains its old meaning.
    administrative_class_id: int | None = Field(default=None, gt=0)
    all_matching: bool = False
    q: str | None = Field(default=None, max_length=120)
    status_filter: Literal['active', 'disabled'] | None = None

    @model_validator(mode='after')
    def selection(self):
        if sum([bool(self.student_ids), bool(self.class_id), bool(self.administrative_class_id), self.all_matching]) != 1:
            raise ValueError('请选择一种目标范围')
        return self


def batch_read(batch):
    return {key: getattr(batch, key) for key in ('id', 'actor_id', 'kind', 'status', 'scope', 'summary',
            'preview_digest', 'policy_version', 'reason', 'expires_at', 'finished_at', 'created_at', 'error_code')}


def require_batch(db, batch_id, actor=None):
    batch = db.get(AdminBatch, batch_id)
    if not batch or (actor is not None and actor.role == 'teacher' and batch.actor_id != actor.id):
        raise api_error(404, 'BATCH_NOT_FOUND', '批次不存在或不属于当前操作人')
    return batch


def verify_reauth(request, actor, password, redis, settings, db):
    """Re-check the caller's own current password and token before a sensitive action.

    Delegated account managers (admin/teacher) are both eligible; the lock on the
    actor row must be taken before the global policy row or a batch row.
    """
    from app.api.auth import _client_ip
    from app.dependencies import get_current_payload
    from app.services.auth_service import check_login_rate_limits, record_login_failure, reset_login_failures
    from app.services.teaching_query_policy import lock_current_actor
    actor = lock_current_actor(db, actor)
    if actor.role not in ACCOUNT_MANAGER_ROLES:
        raise api_error(403, 'FORBIDDEN', '当前账号角色无权复核本人密码')
    scheme, _, token = request.headers.get('Authorization', '').partition(' ')
    if scheme.lower() != 'bearer' or not token:
        raise api_error(401, 'INVALID_TOKEN', '缺少有效访问令牌')

    def current_token():
        payload = get_current_payload(token, settings, redis)
        if payload['sub'] != str(actor.id) or payload.get('sv') != actor.session_version:
            raise api_error(401, 'SESSION_REVOKED', '会话已失效，请重新登录')

    current_token()
    key = 'reauth:' + actor.username
    ip = _client_ip(request, settings)
    check_login_rate_limits(redis, settings, key, ip)
    try:
        accounts.verify_current(actor, password)
    except Exception:
        record_login_failure(redis, settings, key, ip)
        raise
    # Logout/expiry can occur while bcrypt verifies the password. Do not emit
    # credentials on an access token that became invalid during that work.
    current_token()
    reset_login_failures(redis, key)


def _offering_brief(db, offering_id):
    from app.models.teaching import CourseOffering
    offering = db.get(CourseOffering, offering_id)
    if offering is None:
        return None
    term = db.get(AcademicTerm, offering.academic_term_id)
    klass = db.get(TeachingClass, offering.teaching_class_id) if offering.teaching_class_id else None
    return {'id': offering.id, 'code': offering.code,
            'name': offering.name or (klass.name if klass else None) or offering.code or '课程教学班',
            'status': offering.status, 'read_only': offering_read_only(offering, term, klass)}


@router.get('/account-security')
def read_policy(db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                actor: User = Depends(require_roles('admin'))):
    policy = db.get(accounts.AccountSecurityPolicy, 1)
    return {'configured': True, 'custom_password': bool(policy and policy.password_ciphertext),
            'version': policy.version if policy else 1, 'temporary_days': policy.temporary_days if policy else 7,
            'generation_method': 'independent_random',
            'credential_export_hours': getattr(settings, 'account_credential_export_hours', 24),
            'encryption_ready': bool(getattr(settings, 'account_security_ready', False))}


@router.put('/account-security')
def update_policy(payload: PolicyUpdate, request: Request, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings), actor: User = Depends(require_roles('admin')),
                  redis=Depends(get_redis_client)):
    verify_reauth(request, actor, payload.current_password, redis, settings, db)
    if payload.default_password is not None:
        raise api_error(422, 'SHARED_PASSWORD_UNSUPPORTED', '学生临时密码由系统独立随机生成，不再设置共享默认密码')
    accounts.cipher(settings)
    policy = accounts.lock_policy(db)
    policy.version += 1
    # Keep legacy ciphertext tied to its original version by re-encrypting it.
    if policy.password_ciphertext:
        legacy = accounts.decrypt_secret(settings, policy.password_ciphertext, f'policy:{policy.version - 1}')
        policy.password_ciphertext = accounts.encrypt_secret(settings, legacy, f'policy:{policy.version}')
    policy.temporary_days, policy.updated_by = payload.temporary_days, actor.id
    accounts.audit(db, actor.id, 'account_policy.update', 'account_policy', 1,
                   request_id=getattr(request.state, 'request_id', None),
                   changes={'version': policy.version, 'temporary_days': policy.temporary_days})
    db.commit()
    return read_policy(db, settings, actor)


@router.get('/roster-imports/template')
def import_template(kind: Literal['administrative_classes', 'administrative_students', 'administrative_class_students', 'classes', 'students', 'class_students'] = 'administrative_students',
                    actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    if not kind.startswith('administrative_'):
        raise api_error(409, 'ROSTER_SCHEMA_CHANGED', '请下载新版行政名单模板')
    if actor.role == 'teacher' and kind == 'administrative_classes':
        raise api_error(403, 'ADMINISTRATIVE_ARCHIVE_ADMIN_ONLY', '行政班档案导入仅管理员可执行')
    return Response(spreadsheet(kind), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="{kind}.xlsx"'})


@router.post('/roster-imports/preview')
def preview_import(file: UploadFile = File(...), kind: Literal['administrative_classes', 'administrative_students', 'administrative_class_students', 'classes', 'students', 'class_students'] = Form(...),
                   term_id: int | None = Form(None), class_id: int | None = Form(None),
                   administrative_class_id: int | None = Form(None),
                   offering_id: int | None = Form(None),
                   db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                   actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    from app.services.administrative_import_service import require_schema
    if actor.role == 'teacher' and kind == 'administrative_classes':
        raise api_error(403, 'ADMINISTRATIVE_ARCHIVE_ADMIN_ONLY', '行政班档案导入仅管理员可执行')
    if kind == 'administrative_classes':
        offering_id = None  # Administrative archives never bind an offering.
    offering = None
    if offering_id is not None:
        from app.services.offering_service import require_offering
        offering = require_offering(db, offering_id, actor, write=True)
    import_scope = {'schema_version': 2, 'administrative_class_id': administrative_class_id,
                    'term_id': term_id, 'class_id': class_id,
                    'class_policy': 'required' if actor.role == 'teacher' else 'optional',
                    'offering_id': offering.id if offering is not None else None}
    require_schema(kind, import_scope)
    if kind == 'administrative_class_students' and administrative_class_id is None:
        raise api_error(422, 'ADMINISTRATIVE_CLASS_REQUIRED', '请选择目标行政班')
    content = file.file.read(5 * 1024 * 1024 + 1)
    inputs = parse_xlsx(content, file.filename, kind)
    batch = batches.create_import_preview(db, actor, kind, import_scope, inputs, settings, offering=offering)
    return batch_read(batch)


@router.get('/password-resets/template')
def reset_template(actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    return Response(spreadsheet('password_reset'),
                    media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': 'attachment; filename="password-reset-students.xlsx"'})


@router.post('/password-resets/preview-file')
def preview_reset_file(file: UploadFile = File(...), db: Session = Depends(get_db),
                       settings: Settings = Depends(get_settings),
                       actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    from app.services.password_reset_import_service import create_preview
    inputs = parse_xlsx(file.file.read(5 * 1024 * 1024 + 1), file.filename, 'password_reset')
    return batch_read(create_preview(db, actor, inputs, settings))


@router.post('/password-resets/preview')
def preview_reset(payload: ResetSelection, db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                  actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    return batch_read(batches.create_reset_preview(db, actor, payload, settings))


@router.post('/batches/{batch_id}/confirm', status_code=202)
def confirm(batch_id: str, payload: BatchConfirm, request: Request, db: Session = Depends(get_db),
            settings: Settings = Depends(get_settings),
            actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES)),
            redis=Depends(get_redis_client)):
    batch = require_batch(db, batch_id, actor)
    if actor.role == 'teacher' and batch.kind == 'administrative_classes':
        raise api_error(403, 'ADMINISTRATIVE_ARCHIVE_ADMIN_ONLY', '行政班档案导入仅管理员可执行')
    # Review matrix: password resets and every teacher import always require the
    # caller's current password plus a reason. Legacy admin imports without an
    # offering keep the old (reason only, no reauthentication) contract.
    bound = (actor.role == 'teacher' or batch.kind == 'password_reset'
             or bool(batch.scope.get('offering_id'))
             or batch.scope.get('class_policy') == 'required')
    if bound and batch.status == 'preview':
        if not payload.current_password:
            raise api_error(422, 'CURRENT_PASSWORD_REQUIRED', '请填写当前密码')
        if not payload.reason or not payload.reason.strip():
            raise api_error(422, 'REASON_REQUIRED', '请填写操作原因')
        verify_reauth(request, actor, payload.current_password, redis, settings, db)
    elif batch.status == 'preview':
        from app.services.teaching_query_policy import lock_current_actor
        actor = lock_current_actor(db, actor)
    result = batches.confirm_batch(db, batch_id, actor, payload, settings)
    try:
        redis.publish('account-batches', batch_id)
    except Exception:
        pass  # DB polling recovers a lost wakeup.
    return batch_read(result)


@router.get('/batches')
def list_batches(page: PaginationParams = Depends(pagination), db: Session = Depends(get_db),
                 actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    filters = [AdminBatch.actor_id == actor.id] if actor.role == 'teacher' else []
    total = db.scalar(select(func.count()).select_from(AdminBatch).where(*filters))
    rows = db.scalars(select(AdminBatch).where(*filters)
                      .order_by(AdminBatch.created_at.desc(), AdminBatch.id)
                      .offset((page.page - 1) * page.page_size).limit(page.page_size)).all()
    return {'items': [batch_read(b) for b in rows], 'total': total, 'page': page.page, 'page_size': page.page_size}


@router.get('/batches/{batch_id}')
def get_batch(batch_id: str, page: PaginationParams = Depends(pagination), db: Session = Depends(get_db),
              actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    batch = require_batch(db, batch_id, actor)
    query = select(AdminBatchItem).where(AdminBatchItem.batch_id == batch.id)
    # A reset commits per student. Count durable outcomes across all pages,
    # independently of the preview totals and prepared password hashes.
    counts = db.execute(select(AdminBatchItem.status, func.count(), func.count(AdminBatchItem.prepared_hash))
                        .where(AdminBatchItem.batch_id == batch.id).group_by(AdminBatchItem.status)).all()
    total = sum(count for _, count, _ in counts)
    rows = db.scalars(query.order_by(AdminBatchItem.row_number).offset((page.page - 1) * page.page_size).limit(page.page_size)).all()
    prepared = sum(ready for _, _, ready in counts)
    result = {**batch_read(batch), 'credentials': credentials.metadata(db, batch_id=batch.id),
              'prepared': prepared, 'total': total, 'page': page.page, 'page_size': page.page_size,
              'items': [{'row_number': i.row_number, 'status': i.status, 'data': {k: v for k, v in i.data.items() if not k.startswith('_')},
                         'result': i.result} for i in rows]}
    if batch.kind == 'password_reset' and batch.status not in ('preview', 'expired'):
        result['progress'] = {state: count for state, count, _ in counts}
    offering = _offering_brief(db, batch.scope.get('offering_id')) if batch.scope.get('offering_id') else None
    if offering is not None:
        result['offering'] = offering
    return result


class CredentialExport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: str


def _credential_response(content):
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': 'attachment; filename="temporary-credentials.xlsx"',
                             'Cache-Control': 'private, no-store', 'Pragma': 'no-cache',
                             'X-Content-Type-Options': 'nosniff'})


@router.get('/credential-deliveries')
def list_credential_deliveries(user_id: int, db: Session = Depends(get_db),
                               actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    return {'items': credentials.metadata(db, user_id=user_id,
                                          actor_id=actor.id if actor.role == 'teacher' else None)}


@router.post('/credential-deliveries/{delivery_id}/export')
def export_credential(delivery_id: str, payload: CredentialExport, request: Request,
                      db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                      actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES)),
                      redis=Depends(get_redis_client)):
    verify_reauth(request, actor, payload.current_password, redis, settings, db)
    delivery = db.get(CredentialDelivery, delivery_id)
    if not delivery or (actor.role == 'teacher' and delivery.actor_id != actor.id):
        raise api_error(404, 'CREDENTIAL_NOT_FOUND', '凭据交付不存在')
    user = db.scalar(select(User).where(User.id == delivery.user_id).with_for_update()
                     .execution_options(populate_existing=True)) if delivery.user_id else None
    content = credentials.workbook(db, [(delivery, user)], actor, settings,
                                   target_type='credential_delivery', target_id=delivery_id)
    db.commit()
    return _credential_response(content)


@router.post('/batches/{batch_id}/credentials')
def export_batch_credentials(batch_id: str, payload: CredentialExport, request: Request,
                             db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                             actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES)),
                             redis=Depends(get_redis_client)):
    verify_reauth(request, actor, payload.current_password, redis, settings, db)
    require_batch(db, batch_id, actor)
    user_ids = list(db.scalars(select(CredentialDelivery.user_id).where(
        CredentialDelivery.batch_id == batch_id, CredentialDelivery.user_id.is_not(None))))
    # Match reset/change-password lock order: users first, delivery records second.
    # A joined FOR UPDATE may let MySQL lock deliveries first and deadlock a reset.
    list(db.scalars(select(User).where(User.id.in_(user_ids)).order_by(User.id)
                    .with_for_update().execution_options(populate_existing=True)))
    rows = db.execute(select(CredentialDelivery, User).join(User, User.id == CredentialDelivery.user_id)
                      .where(CredentialDelivery.batch_id == batch_id).order_by(User.id)
                      .execution_options(populate_existing=True)).all()
    content = credentials.workbook(db, rows, actor, settings, target_type='batch', target_id=batch_id)
    db.commit()
    return _credential_response(content)


@router.get('/batches/{batch_id}/report')
def report(batch_id: str, db: Session = Depends(get_db),
           actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    require_batch(db, batch_id, actor)
    rows = db.scalars(select(AdminBatchItem).where(AdminBatchItem.batch_id == batch_id).order_by(AdminBatchItem.row_number)).all()
    values = [[i.row_number, i.status, '; '.join(i.result.get('errors', [])) or i.result.get('message', i.result.get('action', '')),
               i.data.get('student_no'), i.data.get('real_name'), i.data.get('class_code')] for i in rows]
    return Response(spreadsheet('report', values), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': 'attachment; filename="result.xlsx"', 'Cache-Control': 'private, no-store'})


def _audit_items(db, rows):
    ids = set()
    for row in rows:
        if row.actor_id is not None:
            ids.add(row.actor_id)
        if row.target_type == 'user':
            try:
                ids.add(int(row.target_id))
            except (TypeError, ValueError):
                pass
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    items = []
    for row in rows:
        item = {k: getattr(row, k) for k in ('id', 'actor_id', 'action', 'target_type', 'target_id',
                                             'batch_id', 'reason', 'changes', 'created_at')}
        item['created_at'] = as_utc(row.created_at)
        changes = row.changes or {}
        actor = users.get(row.actor_id) if row.actor_id is not None else None
        item['actor_role'] = changes.get('actor_role') or (actor.role if actor is not None else None)
        item['actor_name'] = (actor.real_name or actor.username) if actor is not None else None
        target = None
        if row.target_type == 'user':
            try:
                target = users.get(int(row.target_id))
            except (TypeError, ValueError):
                target = None
        item['target_label'] = (' '.join(part for part in (target.student_no, target.real_name) if part)
                                if target is not None else None)
        items.append(item)
    return items


@router.get('/audit-events')
def list_audit(action: str | None = None, target_id: str | None = None,
               sort: Literal['time_desc', 'time_asc', 'id_desc', 'id_asc'] = 'time_desc',
               start_at: datetime | None = None,
               end_at: datetime | None = None,
               page: PaginationParams = Depends(pagination), db: Session = Depends(get_db),
               actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    start_dt = as_utc(start_at)
    end_dt = as_utc(end_at)
    if start_dt and end_dt and start_dt > end_dt:
        raise api_error(422, 'INVALID_TIME_RANGE', '结束时间不能早于开始时间')
    filters = []
    if action:
        filters.append(AuditEvent.action == action)
    if target_id:
        filters.append(AuditEvent.target_id == target_id)
    if start_dt is not None:
        filters.append(AuditEvent.created_at >= start_dt)
    if end_dt is not None:
        filters.append(AuditEvent.created_at <= end_dt)
    if actor.role == 'teacher':
        filters.append(AuditEvent.actor_id == actor.id)
    sort_expressions = {
        'time_desc': (AuditEvent.created_at.desc(), AuditEvent.id.desc()),
        'time_asc': (AuditEvent.created_at.asc(), AuditEvent.id.asc()),
        'id_desc': (AuditEvent.id.desc(),),
        'id_asc': (AuditEvent.id.asc(),),
    }
    total = db.scalar(select(func.count()).select_from(AuditEvent).where(*filters))
    rows = db.scalars(select(AuditEvent).where(*filters).order_by(*sort_expressions[sort])
                      .offset((page.page - 1) * page.page_size).limit(page.page_size)).all()
    return {'items': _audit_items(db, rows),
            'total': total, 'page': page.page, 'page_size': page.page_size, 'sort': sort}
