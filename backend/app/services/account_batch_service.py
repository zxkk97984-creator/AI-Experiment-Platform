"""Durable account operations. Database states, not Redis messages, are authoritative."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.errors import api_error
from app.models import (AdminBatch, AdminBatchItem, AuditEvent, User,
                        TeachingClass, TeachingClassStudent)
from app.roles import ACCOUNT_MANAGER_ROLES
from app.security import hash_password
from app.services import account_service as accounts
from app.services import credential_delivery_service as credentials
from app.models.credential_delivery import CredentialDelivery
from app.services.administrative_import_service import preflight, require_schema
from app.models import AdministrativeClass, AdministrativeClassMembership
from app.services import administrative_service
from app.services.time_utils import as_utc, utc_now

TERMINAL = {'succeeded', 'partially_succeeded', 'failed', 'conflict', 'expired'}


def now_db(db):
    return as_utc(db.scalar(select(func.current_timestamp())))


def _check_import_authority(batch, actor):
    if actor.role != 'teacher' or batch.kind == 'password_reset':
        return
    if batch.kind == 'administrative_classes':
        raise api_error(403, 'ADMINISTRATIVE_ARCHIVE_ADMIN_ONLY', '行政班档案导入仅管理员可执行')
    if batch.scope.get('class_policy') == 'optional':
        raise api_error(409, 'ACTOR_UNAVAILABLE', '操作权限已变化，请按教师权限重新预检')


def _lock_batch_actor(db, batch_id):
    """Lock the batch owner before any policy/batch row (actor -> policy -> batch).

    The unlocked read only discovers the actor id; the authoritative check and
    the lock happen on the user row itself so a revocation committed elsewhere
    is observed before the worker mutates accounts.
    """
    actor_id = db.scalar(select(AdminBatch.actor_id).where(AdminBatch.id == batch_id))
    actor = (db.scalar(select(User).where(User.id == actor_id).with_for_update()
                       .execution_options(populate_existing=True)) if actor_id else None)
    if (not actor or actor.role not in ACCOUNT_MANAGER_ROLES or actor.status != 'active'
            or actor.must_change_password):
        raise api_error(409, 'ACTOR_UNAVAILABLE', '操作人不再具有执行权限')
    return actor


def _batch_offering(db, batch, actor):
    """Resolve the import's bound offering with the same lock order as writes."""
    offering_id = batch.scope.get('offering_id')
    if not offering_id:
        return None
    from app.services.offering_service import require_offering
    return require_offering(db, offering_id, actor, write=True)


def create_import_preview(db, actor, kind, scope, inputs, settings, *, offering=None):
    results, summary, digest = preflight(db, kind, scope, inputs, offering=offering)
    _, _, version = accounts.temporary_policy(db, settings)
    batch = AdminBatch(id=str(uuid4()), actor_id=actor.id, kind=kind, scope=scope,
                       summary=summary, preview_digest=digest, policy_version=version,
                       expires_at=utc_now() + timedelta(hours=24))
    db.add(batch)
    db.flush()
    for (number, data), result in zip(inputs, results):
        db.add(AdminBatchItem(batch_id=batch.id, row_number=number, data=data, result=result,
                             user_id=result.get('user_id')))
    db.commit()
    return batch


def create_reset_preview(db, actor, payload, settings):
    query = select(User).where(User.role == 'student')
    scope: dict = {}
    if payload.student_ids:
        student_ids = sorted(set(payload.student_ids))
        query = query.where(User.id.in_(student_ids))
        scope['student_ids'] = student_ids
    elif getattr(payload, 'administrative_class_id', None):
        klass = db.get(AdministrativeClass, payload.administrative_class_id)
        if klass is None:
            raise api_error(422, 'ADMINISTRATIVE_CLASS_NOT_FOUND', '行政班不存在')
        query = query.join(AdministrativeClassMembership, AdministrativeClassMembership.active_student_id == User.id).where(
            AdministrativeClassMembership.administrative_class_id == klass.id)
        scope['administrative_class_id'] = klass.id
    elif payload.class_id:
        query = query.join(TeachingClassStudent).where(
            TeachingClassStudent.teaching_class_id == payload.class_id, TeachingClassStudent.status == 'active')
        scope['class_id'] = payload.class_id
    elif payload.all_matching:
        scope['all_matching'] = True
        if payload.q:
            query = query.where(or_(User.username == payload.q, User.student_no == payload.q, User.real_name == payload.q))
            scope['q'] = payload.q
        if payload.status_filter:
            query = query.where(User.status == payload.status_filter)
            scope['status_filter'] = payload.status_filter
    else:
        raise api_error(422, 'EMPTY_SELECTION', '请选择学生或明确选择全部筛选结果')
    users = db.scalars(query.order_by(User.id).limit(5001)).all()
    if not users or len(users) > 5000:
        raise api_error(422, 'INVALID_SELECTION_SIZE', '请选择 1～5000 名学生')
    if payload.student_ids and len(users) != len(set(payload.student_ids)):
        raise api_error(422, 'INVALID_STUDENT', '所选名单包含不存在或非学生账号')
    _, _, version = accounts.temporary_policy(db, settings)
    batch = AdminBatch(id=str(uuid4()), actor_id=actor.id, kind='password_reset', scope=scope,
                       summary={}, preview_digest=str(uuid4()), policy_version=version,
                       expires_at=utc_now() + timedelta(hours=24))
    db.add(batch)
    db.flush()
    skipped = 0
    exam_students = set(db.scalars(accounts.active_exam_students([user.id for user in users])))
    for number, user in enumerate(users, 1):
        reason = 'disabled' if user.status != 'active' else 'exam_in_progress' if user.id in exam_students else None
        skipped += bool(reason)
        db.add(AdminBatchItem(batch_id=batch.id, row_number=number, user_id=user.id,
                             expected_version=user.credential_version,
                             data={'student_no': user.student_no, 'real_name': user.real_name},
                             result={'message': {'disabled': '账号已禁用，跳过', 'exam_in_progress': '学生正在考试，跳过'}.get(reason, '重置后旧登录失效，必须改密')},
                             status='skipped' if reason else 'pending'))
    batch.summary = {'selected': len(users), 'eligible': len(users) - skipped, 'skipped': skipped}
    db.commit()
    return batch


def _reset_skip_reason(db, item, user):
    if not user or user.role != 'student' or user.status != 'active':
        return '账号状态改变，未重置'
    if (item.data.get('student_no') != user.student_no
            or item.data.get('real_name') != user.real_name):
        return '学号或姓名已变化，请重新预览'
    if user.credential_version != item.expected_version:
        return '凭据已变化，请重新预览'
    if accounts.in_exam(db, user.id):
        return '学生正在考试，跳过'
    return None


def confirm_batch(db, batch_id, actor, payload, settings):
    # API reauthentication already locked the actor row; policy must follow it.
    accounts.lock_policy(db)
    batch = db.scalar(select(AdminBatch).where(AdminBatch.id == batch_id).with_for_update()
                      .execution_options(populate_existing=True))
    if not batch or batch.actor_id != actor.id:
        raise api_error(404, 'BATCH_NOT_FOUND', '批次不存在或不属于当前操作人')
    _check_import_authority(batch, actor)
    if batch.preview_digest != payload.preview_digest:
        raise api_error(409, 'PREVIEW_CHANGED', '预览已变化，请重新预检')
    if batch.kind != 'password_reset':
        require_schema(batch.kind, batch.scope)
    if batch.status != 'preview':
        return batch  # Batch ID is the confirmation idempotency key.
    if as_utc(batch.expires_at) <= utc_now():
        raise api_error(409, 'PREVIEW_EXPIRED', '预检已过期，请重新上传')
    if batch.summary.get('errors'):
        raise api_error(409, 'PREVIEW_ERRORS', '请修复所有错误后重新上传')
    offering = _batch_offering(db, batch, actor)
    if batch.kind != 'password_reset' and (actor.role == 'teacher'
                                           or batch.scope.get('class_policy') == 'required'
                                           or offering is not None):
        # Defensive: the API already rejects these requests without a reason.
        if not payload.reason or not payload.reason.strip():
            raise api_error(422, 'REASON_REQUIRED', '请填写操作原因')
    if batch.kind != 'password_reset':
        items = list(db.scalars(select(AdminBatchItem).where(AdminBatchItem.batch_id == batch.id)
                                .order_by(AdminBatchItem.row_number)))
        _results, summary, digest = preflight(db, batch.kind, batch.scope,
                                              [(item.row_number, item.data) for item in items],
                                              locking=True, offering=offering)
        if digest != batch.preview_digest or summary.get('errors'):
            raise api_error(409, 'PREVIEW_CHANGED', '名单或行政归属已变化，请重新预检')
    _legacy_password, days, version = accounts.temporary_policy(db, settings)
    if version != batch.policy_version:
        raise api_error(409, 'POLICY_CHANGED', '临时凭据策略已变化，请重新预检')
    if batch.kind == 'password_reset':
        accounts.verify_current(actor, payload.current_password)
        if not payload.reason or not payload.reason.strip():
            raise api_error(422, 'REASON_REQUIRED', '请填写重置原因')
        rows = db.scalars(select(AdminBatchItem).where(AdminBatchItem.batch_id == batch.id,
                                                       AdminBatchItem.status == 'pending').order_by(AdminBatchItem.user_id)).all()
        for item in rows:
            user = db.scalar(select(User).where(User.id == item.user_id).with_for_update()
                             .execution_options(populate_existing=True))
            skip = _reset_skip_reason(db, item, user)
            if skip:
                item.status, item.result = 'skipped', {'message': skip}
            else:
                user.credential_version += 1
                credentials.invalidate(db, user.id)
                item.expected_version = user.credential_version
    if batch.kind != 'administrative_classes':
        accounts.cipher(settings)  # Fail closed before queueing credential preparation.
    batch.password_ciphertext = None
    batch.scope = {**batch.scope, 'temporary_days': days}
    batch.reason, batch.status = payload.reason, 'queued'
    accounts.audit(db, actor.id, 'batch.confirm', 'batch', batch.id, batch_id=batch.id,
                   reason=payload.reason, actor_role=actor.role)
    db.commit()
    return batch


def claim_batch(db):
    now = now_db(db)
    eligible = or_(AdminBatch.status == 'queued',
                   (AdminBatch.status.in_(['preparing', 'applying'])) & (AdminBatch.lease_until < now))
    batch_id = db.scalar(select(AdminBatch.id).where(eligible).order_by(AdminBatch.created_at).limit(1))
    if not batch_id:
        return None
    token = str(uuid4())
    result = db.execute(update(AdminBatch).where(AdminBatch.id == batch_id, eligible).values(
        status='preparing', lease_token=token, lease_until=now + timedelta(seconds=120),
        attempts=AdminBatch.attempts + 1))
    db.commit()
    return (batch_id, token) if result.rowcount == 1 else None


def owned_batch(db, batch_id, token):
    batch = db.scalar(select(AdminBatch).where(AdminBatch.id == batch_id).with_for_update()
                      .execution_options(populate_existing=True))
    if not batch or batch.lease_token != token or batch.status in TERMINAL:
        raise api_error(409, 'LEASE_LOST', '任务已由其他执行进程接管')
    return batch


def heartbeat(db, batch_id, token):
    result = db.execute(update(AdminBatch).where(AdminBatch.id == batch_id, AdminBatch.lease_token == token,
                                               AdminBatch.status.in_(['preparing', 'applying']))
                        .values(lease_until=now_db(db) + timedelta(seconds=120)))
    db.commit()
    if result.rowcount != 1:
        raise api_error(409, 'LEASE_LOST', '执行租约已失效')


def finish(db, batch, status, error=None):
    batch.status, batch.error_code, batch.finished_at = status, error, utc_now()
    batch.password_ciphertext = None
    batch.lease_token = None
    batch.lease_until = None
    db.execute(update(AdminBatchItem).where(AdminBatchItem.batch_id == batch.id).values(prepared_hash=None))
    db.execute(update(CredentialDelivery).where(CredentialDelivery.batch_id == batch.id,
               CredentialDelivery.state == 'prepared').values(ciphertext=None, state='cleared'))


def prepare_hashes(factory, batch_id, token, settings):
    with factory() as db:
        batch = owned_batch(db, batch_id, token)
        if batch.kind != 'password_reset':
            require_schema(batch.kind, batch.scope)
        if batch.kind == 'administrative_classes':
            return
        rows = db.scalars(select(AdminBatchItem).where(AdminBatchItem.batch_id == batch_id).order_by(AdminBatchItem.row_number)).all()
        used = {accounts.decrypt_secret(settings, d.ciphertext, f'credential:{d.id}')
                for d in db.scalars(select(CredentialDelivery).where(
                    CredentialDelivery.batch_id == batch_id, CredentialDelivery.ciphertext.is_not(None)))}
        needed = []
        seen = set()
        for item in rows:
            key = item.user_id if batch.kind == 'password_reset' else item.data.get('student_no')
            requires = batch.kind == 'password_reset' or item.result.get('action') == 'create_user'
            if requires and item.status == 'pending' and key not in seen:
                seen.add(key)
                if not item.prepared_hash:
                    needed.append((item.id, f'user:{key}' if batch.kind == 'password_reset' else f'student:{key}'))
        db.commit()
    with ThreadPoolExecutor(max_workers=settings.account_worker_hash_concurrency) as pool:
        for offset in range(0, len(needed), 40):
            chunk = needed[offset:offset + 40]
            with factory() as db:
                batch = owned_batch(db, batch_id, token)
                secrets_to_hash = []
                for _, key in chunk:
                    target = db.get(User, int(key.split(':', 1)[1])) if key.startswith('user:') else None
                    secrets_to_hash.append(credentials.prepare(db, batch.actor_id, settings, key,
                                           batch_id=batch_id, used=used,
                                           identity=target.username if target else None)[1])
                db.commit()
            hashes = list(pool.map(hash_password, secrets_to_hash))
            with factory() as db:
                owned_batch(db, batch_id, token)
                for (item_id, _), hashed in zip(chunk, hashes):
                    db.get(AdminBatchItem, item_id).prepared_hash = hashed
                heartbeat(db, batch_id, token)


def apply_import(factory, batch_id, token, settings):
    with factory() as db:
        # Fixed lock order: actor -> policy -> batch -> offering -> term/class/
        # course -> user -> enrollment/credential. This matches interactive
        # reauthentication/confirmation so no actor<->policy ABBA can form.
        actor = _lock_batch_actor(db, batch_id)
        accounts.lock_policy(db)
        batch = owned_batch(db, batch_id, token)
        if batch.actor_id != actor.id:
            raise api_error(409, 'LEASE_LOST', '任务已由其他执行进程接管')
        _check_import_authority(batch, actor)
        offering = _batch_offering(db, batch, actor)
        items = list(db.scalars(select(AdminBatchItem).where(AdminBatchItem.batch_id == batch_id)
                                .order_by(AdminBatchItem.row_number)))
        results, summary, digest = preflight(db, batch.kind, batch.scope,
                                             [(i.row_number, i.data) for i in items],
                                             locking=True, offering=offering)
        if digest != batch.preview_digest or summary.get('errors'):
            for item, result in zip(items, results):
                item.result = result
            finish(db, batch, 'conflict', 'PREVIEW_CHANGED')
            db.commit()
            return
        batch.status = 'applying'
        pending_classes = {}
        for result in results:
            definition = result.get('new_class')
            if definition and definition['code'] not in pending_classes:
                pending_classes[definition['code']] = definition
        created_classes = {}
        for code in sorted(pending_classes):
            definition = pending_classes[code]
            try:
                with db.begin_nested():
                    cls = AdministrativeClass(major_id=definition['major_id'],
                                              entry_year=definition['entry_year'],
                                              code=code, name=definition['name'])
                    db.add(cls)
                    db.flush()
            except IntegrityError:
                # A concurrent batch created the same class code. Roll back the
                # whole import (no class/account/membership is left behind) and
                # record the stale preview as a conflict.
                db.rollback()
                batch = owned_batch(db, batch_id, token)
                finish(db, batch, 'conflict', 'PREVIEW_CHANGED')
                db.commit()
                return
            created_classes[code] = cls
            accounts.audit(db, actor.id, 'administrative_class.create', 'administrative_class', cls.id,
                           batch_id=batch.id, reason=batch.reason, actor_role=actor.role,
                           changes={'code': code, 'name': definition['name'],
                                    'entry_year': definition['entry_year'],
                                    'major_id': definition['major_id']})
        cache = {}
        hashes = {i.data.get('student_no'): i.prepared_hash for i in items if i.prepared_hash}
        enrolled_ids = []
        for item, result in zip(items, results):
            if result.get('duplicate'):
                item.status = 'skipped'
                continue
            data = item.data
            if batch.kind == 'administrative_classes':
                if result['action'] == 'create_class':
                    cls = AdministrativeClass(major_id=result['major_id'], entry_year=result['entry_year'],
                                              code=data['class_code'], name=data['class_name'])
                    db.add(cls)
                    db.flush()
                    accounts.audit(db, actor.id, 'administrative_class.create', 'administrative_class',
                                   cls.id, batch_id=batch.id, reason=batch.reason, actor_role=actor.role)
                item.status = 'succeeded'
                continue
            no = data['student_no']
            user = cache.get(no) or (db.get(User, result['user_id']) if result['user_id'] else None)
            if user is None:
                user = User(username=no, student_no=no, real_name=data['real_name'], department=data.get('department') or None,
                            role='student', status='active', password_hash=hashes[no], must_change_password=True,
                            temporary_password_expires_at=utc_now() + timedelta(days=batch.scope['temporary_days']))
                db.add(user)
                db.flush()
                delivery = db.scalar(select(CredentialDelivery).where(
                    CredentialDelivery.batch_id == batch_id, CredentialDelivery.recipient_key == f'student:{no}'))
                if not delivery or delivery.state != 'prepared':
                    raise api_error(409, 'CREDENTIAL_UNAVAILABLE', '临时凭据准备状态异常')
                credentials.issue(db, delivery, user, settings)
                accounts.audit(db, actor.id, 'user.create', 'user', user.id, batch_id=batch.id,
                               reason=batch.reason, actor_role=actor.role)
            cache[no] = user
            if offering is not None and result.get('enroll') == 'add':
                from app.services.offering_service import enroll_student
                enroll_student(db, offering, user.id, origin='manual')
                enrolled_ids.append(user.id)
            if not user.department and data.get('department'):
                user.department = data['department']
                accounts.audit(db, actor.id, 'user.department_fill', 'user', user.id, batch_id=batch.id,
                               reason=batch.reason, changes={'department': data['department']},
                               actor_role=actor.role)
            klass = created_classes.get(result.get('class_code'))
            if klass is None and result.get('class_id'):
                klass = administrative_service.require_class(db, result['class_id'], active=True)
            if klass is not None:
                administrative_service.add_members(db, klass=klass, student_ids=[user.id], actor=actor,
                                                   reason=batch.reason or '行政名单导入', batch_id=batch.id,
                                                   actor_role=actor.role)
            item.user_id, item.status = user.id, 'succeeded'
            db.flush()
        if enrolled_ids and offering is not None:
            accounts.audit(db, actor.id, 'offering.students.add', 'course_offering', offering.id,
                           batch_id=batch.id, reason=batch.reason,
                           changes={'student_ids': sorted(set(enrolled_ids)), 'source': 'import',
                                    'batch_id': batch.id}, actor_role=actor.role)
        batch.summary = summary
        accounts.audit(db, actor.id, 'batch.complete', 'batch', batch.id, batch_id=batch.id,
                       reason=batch.reason, changes=summary, actor_role=actor.role)
        finish(db, batch, 'succeeded')
        db.commit()


def apply_resets(factory, batch_id, token, settings):
    with factory() as db:
        batch = owned_batch(db, batch_id, token)
        batch.status = 'applying'
        ids = list(db.scalars(select(AdminBatchItem.id).where(AdminBatchItem.batch_id == batch_id,
                                                            AdminBatchItem.status == 'pending').order_by(AdminBatchItem.id)))
        db.commit()
    for item_id in ids:
        with factory() as db:
            # Actor before batch row, matching confirmation's reauth order.
            actor = _lock_batch_actor(db, batch_id)
            batch = owned_batch(db, batch_id, token)
            if batch.actor_id != actor.id:
                raise api_error(409, 'LEASE_LOST', '任务已由其他执行进程接管')
            item = db.get(AdminBatchItem, item_id)
            if item.status != 'pending':
                continue
            user = db.scalar(select(User).where(User.id == item.user_id).with_for_update())
            skip = _reset_skip_reason(db, item, user)
            if skip:
                item.status, item.result = 'skipped', {'message': skip}
            else:
                accounts.change_credentials(db, user, item.prepared_hash, temporary=True,
                                            days=batch.scope['temporary_days'])
                delivery = db.scalar(select(CredentialDelivery).where(
                    CredentialDelivery.batch_id == batch_id, CredentialDelivery.recipient_key == f'user:{user.id}'))
                if not delivery or delivery.state != 'prepared':
                    raise api_error(409, 'CREDENTIAL_UNAVAILABLE', '临时凭据准备状态异常')
                credentials.issue(db, delivery, user, settings)
                item.status, item.result = 'succeeded', {'message': '密码已重置，下次登录必须改密'}
                accounts.audit(db, actor.id, 'password.reset', 'user', user.id,
                               batch_id=batch.id, reason=batch.reason, actor_role=actor.role)
            item.prepared_hash = None
            heartbeat(db, batch_id, token)
    with factory() as db:
        batch = owned_batch(db, batch_id, token)
        counts = dict(db.execute(select(AdminBatchItem.status, func.count()).where(AdminBatchItem.batch_id == batch_id)
                                 .group_by(AdminBatchItem.status)).all())
        batch.summary = {**batch.summary, **counts}
        finish(db, batch, 'partially_succeeded' if counts.get('skipped') else 'succeeded')
        db.commit()


def process_batch(factory, batch_id, token, settings):
    try:
        with factory() as db:
            batch = owned_batch(db, batch_id, token)
            kind, attempts = batch.kind, batch.attempts
        if attempts > 3:
            raise api_error(409, 'RETRY_EXHAUSTED', '任务重试次数已达上限')
        prepare_hashes(factory, batch_id, token, settings)
        if kind == 'password_reset':
            apply_resets(factory, batch_id, token, settings)
        else:
            apply_import(factory, batch_id, token, settings)
    except (HTTPException, IntegrityError, OperationalError) as exc:
        code = exc.detail.get('code') if isinstance(exc, HTTPException) else 'DATABASE_CONFLICT'
        if code == 'LEASE_LOST':
            return
        with factory() as db:
            batch = owned_batch(db, batch_id, token)
            if isinstance(exc, OperationalError) and batch.attempts < 3:
                batch.status, batch.lease_token, batch.lease_until = 'queued', None, None
            else:
                counts = dict(db.execute(select(AdminBatchItem.status, func.count()).where(AdminBatchItem.batch_id == batch_id)
                                         .group_by(AdminBatchItem.status)).all())
                batch.summary = {**batch.summary, **counts}
                finish(db, batch, 'partially_succeeded' if counts.get('succeeded') else 'failed', code)
            db.commit()


def cleanup_batches(db, settings):
    now = utc_now()
    credentials.cleanup(db)
    for batch in db.scalars(select(AdminBatch).where(AdminBatch.status == 'preview', AdminBatch.expires_at < now)).all():
        finish(db, batch, 'expired')
    old = select(AdminBatch.id).where(AdminBatch.finished_at < now - timedelta(days=settings.account_batch_retention_days))
    db.execute(delete(AdminBatchItem).where(AdminBatchItem.batch_id.in_(old)))
    db.execute(delete(AuditEvent).where(AuditEvent.created_at < now - timedelta(days=settings.account_audit_retention_days)))
    db.execute(delete(AdminBatch).where(AdminBatch.finished_at < now - timedelta(days=settings.account_audit_retention_days)))
    db.commit()
