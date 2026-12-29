"""Server-side operations permissions (plan 02.4).

Five responsibility scopes are checked individually on each admin endpoint:

- monitoring:view   查看监控、队列、实验资源、考试保障与追踪
- alerts:ack        确认/解决告警、创建/取消维护静默
- alerts:configure  配置告警规则与通知渠道
- recovery:execute  执行任务恢复、补回执与冲突处置
- maintenance:switch 切换维护状态与停写控制

Administrators have all five permissions by default.  An administrator with
explicit grant rows is restricted to those rows, allowing a deployment to hand
a monitoring-only or recovery-only account to an operator.
"""
from __future__ import annotations

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.dependencies import get_current_user, get_db
from app.errors import api_error
from app.models import OpsOperatorGrant, User

OPS_PERMISSIONS: tuple[str, ...] = (
    "monitoring:view",
    "alerts:ack",
    "alerts:configure",
    "recovery:execute",
    "maintenance:switch",
    "governance:configure",
)

OPS_PERMISSION_LABELS: dict[str, str] = {
    "monitoring:view": "查看监控",
    "alerts:ack": "告警确认与静默",
    "alerts:configure": "规则与渠道配置",
    "recovery:execute": "任务恢复",
    "maintenance:switch": "维护切换",
    "governance:configure": "AI 治理与预算配置",
}

# Default responsibilities granted to an unrestricted administrator.
ALL_OPS_PERMISSIONS: frozenset[str] = frozenset(OPS_PERMISSIONS)

# Backwards-compatible aliases used by the plan wording.
PERMISSION_ALIASES = {
    "monitoring.view": "monitoring:view",
    "alert.ack": "alerts:ack",
    "alert.configure": "alerts:configure",
    "recovery.execute": "recovery:execute",
    "maintenance.switch": "maintenance:switch",
}


def permissions_for(user: User, db: Session | None = None) -> set[str]:
    if user is None or getattr(user, "role", None) != "admin" or getattr(user, "status", None) != "active":
        return set()
    if db is None:
        return set(ALL_OPS_PERMISSIONS)
    grants = set(db.scalars(
        select(OpsOperatorGrant.permission).where(OpsOperatorGrant.user_id == user.id)
    ).all())
    if not grants:
        return set(ALL_OPS_PERMISSIONS)
    # An explicit empty grant is stored as a sentinel row so it is distinct
    # from "never restricted" (empty table = default full admin permissions).
    return {p for p in grants if p in ALL_OPS_PERMISSIONS}


def has_permission(user: User, db: Session, permission: str) -> bool:
    permission = PERMISSION_ALIASES.get(permission, permission)
    return permission in permissions_for(user, db)


def require_ops_permission(permission: str):
    permission = PERMISSION_ALIASES.get(permission, permission)

    def dependency(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if current_user.role != "admin":
            raise api_error(403, "FORBIDDEN", "仅管理员可访问运维功能")
        if not has_permission(current_user, db, permission):
            raise api_error(
                403, "OPS_PERMISSION_DENIED",
                f"缺少运维权限: {OPS_PERMISSION_LABELS.get(permission, permission)}",
            )
        return current_user

    return dependency


def set_user_grants(db: Session, *, user_id: int, permissions: list[str], actor: User) -> list[str]:
    target = db.get(User, user_id)
    if target is None or target.role != "admin":
        raise api_error(404, "ADMIN_USER_NOT_FOUND", "目标管理员不存在")
    normalized = []
    for item in permissions:
        perm = PERMISSION_ALIASES.get(str(item).strip(), str(item).strip())
        if perm not in ALL_OPS_PERMISSIONS:
            raise api_error(422, "OPS_PERMISSION_INVALID", f"不支持的运维权限: {item}")
        if perm not in normalized:
            normalized.append(perm)
    actor_permissions = permissions_for(actor, db)
    if any(perm not in actor_permissions for perm in normalized):
        raise api_error(403, "OPS_PERMISSION_ESCALATION", "不能授予操作者自身不具备的运维权限")
    for row in db.scalars(select(OpsOperatorGrant).where(OpsOperatorGrant.user_id == user_id)).all():
        db.delete(row)
    db.flush()
    if not normalized:
        db.add(OpsOperatorGrant(user_id=user_id, permission="__none__", granted_by_id=actor.id))
    for perm in normalized:
        db.add(OpsOperatorGrant(user_id=user_id, permission=perm, granted_by_id=actor.id))
    db.commit()
    return sorted(normalized)
