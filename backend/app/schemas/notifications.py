"""站内通知契约。"""

from datetime import datetime

from pydantic import BaseModel, Field


class NotificationRead(BaseModel):
    id: int
    type: str
    title: str
    content: str = ""
    entity_kind: str | None = None
    entity_id: int | None = None
    route: str | None = None
    priority: str = "normal"
    created_at: datetime
    is_read: bool = False
    # 已读时间与来源上下文（追加字段；列表真实分页与同名课程/班级辨识）
    read_at: datetime | None = None
    course_id: int | None = None
    course_title: str | None = None
    offering_id: int | None = None
    offering_name: str | None = None
    offering_code: str | None = None
    class_name: str | None = None


class NotificationListRead(BaseModel):
    items: list[NotificationRead] = Field(default_factory=list)
    unread_count: int = 0
    total: int = 0
    page: int = 1
    page_size: int = 20
    has_more: bool = False
