"""站内通知 API——教师端当前可见通知与已读回执。"""

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db, require_roles
from app.errors import api_error
from app.models import User
from app.schemas.notifications import NotificationListRead
from app.services.notification_service import (
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)

router = APIRouter(prefix="/notifications", tags=["通知"])


@router.get("", response_model=NotificationListRead)
def get_notifications(
    unread_only: bool = False,
    type: Literal["all", "teaching", "announcement"] | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "student")),
):
    return list_notifications(
        db,
        current_user,
        unread_only=unread_only,
        page=page,
        page_size=page_size,
        notification_type=None if type in (None, "all") else type,
        settings=settings,
    )


@router.post("/{notification_id}/read", status_code=204)
def read_notification(
    notification_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "student")),
):
    if not mark_notification_read(db, current_user, notification_id):
        raise api_error(404, "NOTIFICATION_NOT_FOUND", "通知不存在或不可见")
    return Response(status_code=204)


@router.post("/read-all", status_code=204)
def read_all_notifications(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "student")),
):
    mark_all_notifications_read(db, current_user)
    return Response(status_code=204)
