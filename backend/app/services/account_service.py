"""Account mutations. Callers own transactions; secrets never enter audit payloads."""
import json
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.errors import api_error
from app.models import AccountSecurityPolicy, AuditEvent, ExamSubmission, User
from app.security import hash_password, validate_password_rules, verify_password
from app.services.time_utils import utc_now, as_utc

DEFAULT_TEMPORARY_PASSWORD = "tzcaicode"


def audit(db, actor_id, action, target_type, target_id, *, reason=None, changes=None,
          batch_id=None, request_id=None, actor_role=None):
    if request_id is None:
        from app.logging_config import get_request_id
        request_id = get_request_id()
    payload = json.loads(json.dumps(changes or {}, default=str))
    if actor_role is None:
        # Request-scoped sessions already expose the authenticated role; worker
        # and CLI sessions pass it explicitly instead of querying the actor row.
        actor_role = (db.info.get('teaching_actor') or {}).get('role')
    if actor_role and 'actor_role' not in payload:
        payload['actor_role'] = actor_role
    db.add(AuditEvent(actor_id=actor_id, action=action, target_type=target_type,
                      target_id=str(target_id), reason=reason, changes=payload,
                      batch_id=batch_id, request_id=request_id))


def lock_policy(db):
    # SQLite needs an actual write to serialize administrator-count checks.
    if db.get(AccountSecurityPolicy, 1) is None:
        try:
            with db.begin_nested():
                db.add(AccountSecurityPolicy(id=1))
                db.flush()
        except IntegrityError:
            pass
    db.execute(update(AccountSecurityPolicy).where(AccountSecurityPolicy.id == 1)
               .values(version=AccountSecurityPolicy.version))
    return db.scalar(select(AccountSecurityPolicy).where(AccountSecurityPolicy.id == 1)
                     .execution_options(populate_existing=True).with_for_update())


def cipher(settings):
    try:
        keys = [Fernet(k.strip().encode()) for k in settings.account_security_keys.split(',') if k.strip()]
        if not keys:
            raise ValueError('missing key')
        return MultiFernet(keys)
    except (ValueError, TypeError):
        raise api_error(503, "ACCOUNT_KEY_NOT_CONFIGURED", "请配置独立账号加密密钥")


def encrypt_secret(settings, value, context):
    return cipher(settings).encrypt(json.dumps({'context': context, 'value': value}).encode()).decode()


def decrypt_secret(settings, value, context):
    try:
        payload = json.loads(cipher(settings).decrypt(value.encode()))
        if payload['context'] != context:
            raise ValueError('context mismatch')
        return payload['value']
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise api_error(503, "ACCOUNT_SECRET_INVALID", "账号配置密钥或密文无效")


def temporary_policy(db, settings):
    policy = db.get(AccountSecurityPolicy, 1)
    if policy is None:
        return DEFAULT_TEMPORARY_PASSWORD, 7, 1
    password = (decrypt_secret(settings, policy.password_ciphertext, f'policy:{policy.version}')
                if policy.password_ciphertext else DEFAULT_TEMPORARY_PASSWORD)
    return password, policy.temporary_days, policy.version


def ensure_password_session(user):
    if user.must_change_password and user.temporary_password_expires_at:
        if as_utc(user.temporary_password_expires_at) <= utc_now():
            raise api_error(403, 'TEMPORARY_PASSWORD_EXPIRED', '临时密码已过期，请联系教师或管理员重置')


def ensure_full_account(user):
    ensure_password_session(user)
    if user.must_change_password:
        raise api_error(403, 'PASSWORD_CHANGE_REQUIRED', '请先设置个人密码')


def verify_current(user, password):
    if not password or not verify_password(password, user.password_hash):
        raise api_error(422, 'CURRENT_PASSWORD_INVALID', '当前密码不正确')


def active_exam_students(student_ids):
    # Account eligibility spans all offerings. Do not expose papers or exam
    # metadata through this guard, even for delegated account managers.
    attempts = ExamSubmission.__table__.c
    return select(attempts.student_id).where(
        attempts.student_id.in_(student_ids), attempts.status == 'started')


def in_exam(db, user_id):
    # Callers hold the target user lock. Read the current attempt even if
    # authentication already opened an older MySQL repeatable-read snapshot.
    return db.scalar(active_exam_students([user_id]).limit(1).with_for_update(read=True)) is not None


def change_credentials(db, user, password_hash, *, temporary=False, days=7):
    from app.services.credential_delivery_service import invalidate
    invalidate(db, user.id)
    user.password_hash = password_hash
    user.must_change_password = temporary
    user.password_changed_at = utc_now()
    user.temporary_password_expires_at = utc_now() + timedelta(days=days) if temporary else None
    user.session_version += 1
    user.credential_version += 1
    db.flush()


def change_own_password(db, user, password, current_password, settings):
    user = db.scalar(select(User).where(User.id == user.id).with_for_update()
                     .execution_options(populate_existing=True))
    ensure_password_session(user)
    verify_current(user, current_password)
    default, _, _ = temporary_policy(db, settings)
    try:
        validate_password_rules(password, user.username)
    except ValueError as exc:
        raise api_error(422, 'PASSWORD_EQUALS_USERNAME' if password.strip().casefold() == user.username.strip().casefold() else 'PASSWORD_POLICY', str(exc))
    forbidden = {DEFAULT_TEMPORARY_PASSWORD.casefold(), default.casefold(),
                 user.username.strip().casefold(), (user.student_no or '').strip().casefold()}
    if password.strip().casefold() in forbidden or verify_password(password, user.password_hash):
        raise api_error(422, 'PASSWORD_REUSED', '请使用不同于当前密码、共享密码及学号的个人密码')
    change_credentials(db, user, hash_password(password))
    audit(db, user.id, 'password.change', 'user', user.id)
    return user


def create_student_account(db, actor, *, student_no, real_name, department, reason,
                           administrative_class=None, offering=None, settings):
    """Create one student account, optionally assigning a class and offering.

    The administrative class is the primary enrolment unit; an offering is only
    an optional quick enrolment into the actor's own writable course offering.
    Callers own the transaction: any failure (uniqueness, membership conflict,
    enrollment conflict, credential preparation) must roll back the whole
    account creation so no half-created student is left behind.
    """
    from app.services import administrative_service
    from app.services import credential_delivery_service as credentials
    from app.services.offering_service import enroll_student

    student_no = student_no.strip() if student_no else None
    real_name = real_name.strip()
    if not student_no or len(student_no) > 80 or not real_name or len(real_name) > 120:
        raise api_error(422, 'INVALID_USER_FIELD', '请检查学号及姓名长度')
    if db.scalar(select(User).where(User.username == student_no)):
        raise api_error(409, 'USERNAME_EXISTS', '用户名已存在')
    if db.scalar(select(User).where(User.student_no == student_no)):
        raise api_error(409, 'STUDENT_NO_EXISTS', '学号已存在')
    _legacy_password, days, _version = temporary_policy(db, settings)
    delivery, password = credentials.prepare(db, actor.id, settings, f'student:{student_no}')
    try:
        validate_password_rules(password, student_no)
    except ValueError as exc:
        raise api_error(422, 'PASSWORD_POLICY', str(exc))
    user = User(username=student_no, student_no=student_no, real_name=real_name,
                department=department or None, role='student', status='active',
                password_hash=hash_password(password), must_change_password=True,
                temporary_password_expires_at=utc_now() + timedelta(days=days))
    db.add(user)
    db.flush()
    credentials.issue(db, delivery, user, settings)
    changes = {}
    if administrative_class is not None:
        administrative_service.add_members(db, klass=administrative_class, student_ids=[user.id],
                                           actor=actor, reason=reason, actor_role=actor.role)
        changes['administrative_class_id'] = administrative_class.id
    if offering is not None:
        enroll_student(db, offering, user.id, origin='manual')
        changes['offering_id'] = offering.id
    audit(db, actor.id, 'user.create', 'user', user.id, reason=reason,
          changes=changes, actor_role=actor.role)
    if offering is not None:
        audit(db, actor.id, 'offering.students.add', 'course_offering', offering.id, reason=reason,
              changes={'student_ids': [user.id], 'created': True}, actor_role=actor.role)
    return user


def update_identity(db, user_id, updates, actor, *, request_id=None):
    if actor.role != 'admin':
        raise api_error(403, 'FORBIDDEN', '教务身份只能由管理员修改')
    # Do not lock policy -> actor on MySQL: batch confirmations take actor
    # -> policy. Lock active administrators in a stable order before a removal
    # so two concurrent requests cannot both remove the last administrator.
    if db.get_bind().dialect.name == 'sqlite':
        lock_policy(db)
    removing_admin = updates.get('status') == 'disabled' or (
        'role' in updates and updates['role'] != 'admin')
    if removing_admin:
        active_admins = list(db.scalars(select(User.id).where(
            User.role == 'admin', User.status == 'active'
        ).order_by(User.id).with_for_update()))
        if active_admins == [user_id]:
            raise api_error(409, 'LAST_ADMIN', '不能禁用或降级最后一个有效管理员')
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, actor)
    user = db.scalar(select(User).where(User.id == user_id).with_for_update()
                     .execution_options(populate_existing=True))
    if not user:
        raise api_error(404, 'USER_NOT_FOUND', '用户不存在')
    reason = updates.pop('reason', None)
    for field, maximum in (('real_name', 120), ('department', 120), ('student_no', 80)):
        if updates.get(field) is not None and len(updates[field]) > maximum:
            raise api_error(422, 'INVALID_USER_FIELD', f'{field} 长度超过限制')
    for key in ('real_name', 'role', 'status'):
        if key in updates and (updates[key] is None or not str(updates[key]).strip()):
            raise api_error(422, 'INVALID_USER_FIELD', f'{key} 不能为空')
    if updates.get('role', user.role) not in {'student', 'teacher', 'admin'}:
        raise api_error(422, 'INVALID_ROLE', '角色无效')
    if updates.get('status', user.status) not in {'active', 'disabled'}:
        raise api_error(422, 'INVALID_STATUS', '状态无效')
    leaving_student = user.role == 'student' and updates.get('role', user.role) != 'student'
    disabling = updates.get('status') == 'disabled' and user.status != 'disabled'
    if (disabling or leaving_student) and in_exam(db, user.id):
        raise api_error(409, 'EXAM_IN_PROGRESS', '学生有尚未收卷的考试，交卷后才能禁用或变更角色')
    student_no = updates.get('student_no', user.student_no)
    student_no = student_no.strip() if student_no else None
    if updates.get('role', user.role) == 'student' and not student_no and ('role' in updates or 'student_no' in updates):
        raise api_error(422, 'STUDENT_NO_REQUIRED', '学生必须填写学号')
    if 'student_no' in updates:
        updates['student_no'] = student_no
        if user.student_no and user.username == user.student_no and student_no:
            updates['username'] = student_no
    if leaving_student:
        from app.models import AdministrativeClassMembership
        from app.models.teaching import OfferingEnrollment
        active_enrollment_id = db.scalar(
            select(OfferingEnrollment.id).where(
                OfferingEnrollment.student_id == user.id,
                OfferingEnrollment.status == 'active',
            ).limit(1).with_for_update(read=True)
        )
        if active_enrollment_id is not None:
            raise api_error(
                409,
                'STUDENT_HAS_ACTIVE_ENROLLMENTS',
                '该学生仍有有效课程教学班选课记录，请先移出相关课程名单后再变更角色',
            )
        if db.scalar(select(AdministrativeClassMembership.id).where(
                AdministrativeClassMembership.active_student_id == user.id
        ).with_for_update(read=True)) is not None:
            raise api_error(409, 'STUDENT_HAS_ADMINISTRATIVE_CLASS', '请先将学生移出行政班再变更角色')
        if user.must_change_password:
            raise api_error(409, 'PASSWORD_CHANGE_REQUIRED', '学生须先完成个人改密，再变更角色')
    changes = {key: {'before': getattr(user, key), 'after': value}
               for key, value in updates.items() if getattr(user, key) != value}
    for key, value in updates.items():
        setattr(user, key, value)
    if {'role', 'status', 'username'} & changes.keys():
        user.session_version += 1
        user.credential_version += 1
        from app.services.credential_delivery_service import invalidate
        invalidate(db, user.id)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'USER_IDENTITY_CONFLICT', '学号或登录账号已被占用')
    audit(db, actor.id, 'user.update', 'user', user.id, reason=reason, changes=changes, request_id=request_id)
    return user
