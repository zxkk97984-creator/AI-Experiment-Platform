"""公告可见性服务——供公告 API 与角色首页仪表盘复用，避免 api↔service 循环导入"""

from datetime import datetime

from sqlalchemy import and_, case, false as sa_false, func, or_, select
from sqlalchemy.orm import Session

from app.models import Announcement, AnnouncementRead, Course, TeachingClass, User
from app.schemas.announcements import AnnouncementRead as AnnouncementReadSchema


def effective_announcement_conditions(now: datetime) -> tuple:
    """公告生效窗口的唯一谓词：未归档且 ``published_at <= now < expires_at``。

    列表、未读数、标记已读、通知同步与已持久化通知复核必须全部复用这里，
    避免未来公告被提前读取，或过期公告仍能计数/写入已读。
    """
    return (
        Announcement.archived_at.is_(None),
        Announcement.published_at <= now,
        or_(Announcement.expires_at.is_(None), Announcement.expires_at > now),
    )


def effective_visible_conditions(user: User, now: datetime, *, course_id: int | None = None,
                                 offering_id: int | None = None):
    """生效窗口 + 原有受众/可见权（课程、教学班、全局）的合取条件。"""
    return and_(
        *effective_announcement_conditions(now),
        visible_conditions(user, course_id=course_id, offering_id=offering_id),
    )


def visible_conditions(user: User, *, course_id: int | None = None, offering_id: int | None = None):
    from app.models.teaching import CourseOffering, OfferingEnrollment
    global_visible = Announcement.scope == 'global'
    if user.role == 'admin':
        return or_(global_visible, Announcement.scope.in_(['course', 'offering']))
    if user.role == 'teacher':
        instances = select(CourseOffering.id).where(CourseOffering.teacher_id == user.id, CourseOffering.status.in_(['active', 'archived']))
        content = select(Course.id).where(or_(Course.teacher_id == user.id, Course.id.in_(select(CourseOffering.course_id).where(CourseOffering.id.in_(instances)))))
    elif user.role == 'student':
        instances = select(CourseOffering.id).join(OfferingEnrollment).where(
            OfferingEnrollment.student_id == user.id,
            OfferingEnrollment.status == 'active',
            CourseOffering.status == 'active',
        )
        # 课程页只显示当前选课范围内的课程公共公告及对应班级公告。
        # 从学生已选实例收窄，确保列表和未读数都先过滤再排序、截断。
        if course_id is not None or offering_id is not None:
            global_visible = sa_false()
        if course_id is not None:
            instances = instances.where(CourseOffering.course_id == course_id)
        if offering_id is not None:
            instances = instances.where(CourseOffering.id == offering_id)
        content = select(CourseOffering.course_id).where(CourseOffering.id.in_(instances))
    else:
        return sa_false()
    return or_(global_visible, and_(Announcement.scope == 'course', Announcement.course_id.in_(content)), and_(Announcement.scope == 'offering', Announcement.offering_id.in_(instances)))


def list_visible_announcements(
    db: Session, user: User, now: datetime, limit: int = 8, *,
    course_id: int | None = None, offering_id: int | None = None,
) -> list[AnnouncementReadSchema]:
    """当前用户可见的公告：未归档、已到生效点且未过期，按优先级 + 发布时间倒序"""
    priority_order = case(
        (Announcement.priority == "urgent", 0),
        (Announcement.priority == "important", 1),
        else_=2,
    )
    from app.models.teaching import CourseOffering

    rows = db.execute(
        select(
            Announcement, Course.title, User.real_name,
            CourseOffering.name, CourseOffering.code, TeachingClass.name,
        )
        .outerjoin(Course, Course.id == Announcement.course_id)
        .outerjoin(CourseOffering, CourseOffering.id == Announcement.offering_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .join(User, User.id == Announcement.author_id)
        .where(
            *effective_announcement_conditions(now),
            visible_conditions(user, course_id=course_id, offering_id=offering_id),
        )
        .order_by(priority_order, Announcement.published_at.desc())
        .limit(limit)
    ).all()
    if not rows:
        return []
    read_ids = set(
        db.scalars(
            select(AnnouncementRead.announcement_id).where(
                AnnouncementRead.user_id == user.id,
                AnnouncementRead.announcement_id.in_([row[0].id for row in rows]),
            )
        ).all()
    )
    items = []
    for notice, course_title, author_name, offering_name, offering_code, class_name in rows:
        items.append(AnnouncementReadSchema(
            id=notice.id,
            title=notice.title,
            content=notice.content,
            priority=notice.priority,
            scope=notice.scope,
            course_id=notice.course_id,
            course_title=course_title,
            offering_id=notice.offering_id,
            offering_name=(offering_name or offering_code or class_name) if notice.offering_id else None,
            author_name=author_name,
            published_at=notice.published_at,
            expires_at=notice.expires_at,
            is_read=notice.id in read_ids,
        ))
    return items


def unread_announcement_count(
    db: Session, user: User, now: datetime, *,
    course_id: int | None = None, offering_id: int | None = None,
) -> int:
    """当前用户可见但未标记已读的公告数（不受展示上限影响）"""
    read_ids = select(AnnouncementRead.announcement_id).where(
        AnnouncementRead.user_id == user.id
    )
    return (
        db.scalar(
            select(func.count(Announcement.id)).where(
                *effective_announcement_conditions(now),
                visible_conditions(user, course_id=course_id, offering_id=offering_id),
                ~Announcement.id.in_(read_ids),
            )
        )
        or 0
    )
