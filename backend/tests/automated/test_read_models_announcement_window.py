"""专题05：公告唯一生效窗口（未归档、published_at <= now < expires_at）。

覆盖列表、未读数、标记已读、通知同步/已持久化通知复核与全部已读。
"""

from datetime import datetime, timedelta, timezone

from app.models import Announcement, AnnouncementRead, Course, Notification, NotificationRead
from conftest import auth_header, create_user, grant_teaching_fixture, login


def _world(db_session_factory):
    admin = create_user(db_session_factory, "win-admin", "admin")
    teacher = create_user(db_session_factory, "win-teacher", "teacher", real_name="窗口教师")
    student = create_user(db_session_factory, "win-student", "student", real_name="窗口学生")
    with db_session_factory() as db:
        course = Course(title="窗口课程", code="WIN-101", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        db.commit()
        return {
            "admin": admin, "teacher": teacher, "student": student,
            "course": course, "offering": offering,
        }


def test_effective_window_boundaries_drive_list_and_unread_counts(client, db_session_factory):
    from app.services.announcement_service import list_visible_announcements, unread_announcement_count

    world = _world(db_session_factory)
    base = datetime.now(timezone.utc).replace(microsecond=0)
    with db_session_factory() as db:
        future = Announcement(
            title="未来公告", content="尚未生效。", scope="global", author_id=world["admin"].id,
            published_at=base + timedelta(hours=1), expires_at=base + timedelta(hours=2),
        )
        active = Announcement(
            title="生效中公告", content="当前有效。", scope="global", author_id=world["admin"].id,
            published_at=base - timedelta(minutes=1), expires_at=base + timedelta(minutes=30),
        )
        expired = Announcement(
            title="过期公告", content="已过期。", scope="global", author_id=world["admin"].id,
            published_at=base - timedelta(hours=2), expires_at=base - timedelta(minutes=1),
        )
        offering_future = Announcement(
            title="未来班级公告", content="班级公告尚未生效。", scope="offering",
            course_id=world["course"].id, offering_id=world["offering"].id,
            author_id=world["teacher"].id, published_at=base + timedelta(hours=1),
        )
        db.add_all([future, active, expired, offering_future])
        db.commit()
        ids = (future.id, active.id, expired.id, offering_future.id)

    with db_session_factory() as db:
        # 生效前 1 秒：未来公告（全局/班级）不可见、不计数；生效中可见；过期不可见。
        before = base - timedelta(seconds=1)
        visible = {item.id for item in list_visible_announcements(db, world["student"], before, limit=20)}
        assert active.id in visible
        assert future.id not in visible and offering_future.id not in visible and expired.id not in visible
        assert unread_announcement_count(db, world["student"], before) == 1

        # 生效点：published_at == now 立即进入列表与未读数（学生、教师）。
        released = {item.id for item in list_visible_announcements(db, world["student"], future.published_at, limit=20)}
        assert future.id in released and offering_future.id in released
        assert unread_announcement_count(db, world["student"], future.published_at) >= 2
        teacher_released = {item.id for item in list_visible_announcements(db, world["teacher"], future.published_at, limit=20)}
        assert offering_future.id in teacher_released

        # 到期点：expires_at == now 视为已过期，不可见也不计数。
        at_expiry = {item.id for item in list_visible_announcements(db, world["student"], active.expires_at, limit=20)}
        assert active.id not in at_expiry
        assert unread_announcement_count(db, world["student"], active.expires_at) == 0
        after_expiry = {item.id for item in list_visible_announcements(db, world["student"], active.expires_at + timedelta(seconds=1), limit=20)}
        assert active.id not in after_expiry
    assert len(set(ids)) == 4


def test_future_and_expired_notice_cannot_be_listed_or_marked_read_via_api(client, db_session_factory):
    world = _world(db_session_factory)
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        future = Announcement(
            title="将来才发布", content="提前不可见。", scope="global", author_id=world["admin"].id,
            published_at=now + timedelta(days=1),
        )
        expired = Announcement(
            title="已经过期", content="不可见。", scope="global", author_id=world["admin"].id,
            published_at=now - timedelta(days=2), expires_at=now - timedelta(hours=1),
        )
        db.add_all([future, expired])
        db.commit()
        future_id, expired_id = future.id, expired.id

    student = auth_header(login(client, "win-student")[0])
    teacher = auth_header(login(client, "win-teacher")[0])
    for headers, path in ((student, "/api/v1/dashboard/student"), (teacher, "/api/v1/dashboard/teacher")):
        body = client.get(path, headers=headers).json()
        assert future_id not in {item["id"] for item in body["announcements"]}
        assert expired_id not in {item["id"] for item in body["announcements"]}
        assert body["summary"]["unread_announcement_count"] == 0
    # 未来公告/过期公告的已读写入必须 404，且不留下回执。
    for notice_id in (future_id, expired_id):
        assert client.post(f"/api/v1/announcements/{notice_id}/read", headers=student).status_code == 404
        assert client.post(f"/api/v1/announcements/{notice_id}/read", headers=teacher).status_code == 404
    with db_session_factory() as db:
        assert db.query(AnnouncementRead).count() == 0


def test_persisted_notification_is_rechecked_against_original_notice(client, db_session_factory):
    world = _world(db_session_factory)
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        notice = Announcement(
            title="持久化通知来源", content="先有效，后失效。", scope="global",
            author_id=world["admin"].id, published_at=now - timedelta(hours=1),
            expires_at=now + timedelta(hours=1),
        )
        future = Announcement(
            title="未来持久化通知来源", content="尚未生效。", scope="global",
            author_id=world["admin"].id, published_at=now + timedelta(hours=1),
        )
        db.add_all([notice, future])
        db.commit()
        notice_id, future_id = notice.id, future.id

    teacher = auth_header(login(client, "win-teacher")[0])
    first = client.get("/api/v1/notifications", headers=teacher).json()
    announcement_items = [item for item in first["items"] if item["type"] == "announcement"]
    assert any(item["entity_id"] == notice_id and item["read_at"] is None for item in announcement_items)
    assert all(item["entity_id"] != future_id for item in announcement_items)
    notification_id = next(item["id"] for item in announcement_items if item["entity_id"] == notice_id)

    # 来源公告变为未来时间（如时钟回拨/错误落库）：已持久化通知读取时必须复核并隐藏。
    with db_session_factory() as db:
        db.get(Announcement, notice_id).published_at = now + timedelta(hours=1)
        db.commit()
    second = client.get("/api/v1/notifications", headers=teacher).json()
    assert all(item["id"] != notification_id for item in second["items"])
    assert client.post(f"/api/v1/notifications/{notification_id}/read", headers=teacher).status_code == 404

    # 过期同理。
    with db_session_factory() as db:
        row = db.get(Announcement, notice_id)
        row.published_at = now - timedelta(hours=2)
        row.expires_at = now - timedelta(minutes=1)
        db.commit()
    third = client.get("/api/v1/notifications", headers=teacher).json()
    assert all(item["id"] != notification_id for item in third["items"])
    with db_session_factory() as db:
        assert db.query(NotificationRead).count() == 0


def test_persisted_future_notice_notification_cannot_be_marked_by_any_path(client, db_session_factory):
    world = _world(db_session_factory)
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        active = Announcement(
            title="当前有效公告", content="有效内容。", scope="global",
            author_id=world["admin"].id, published_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(hours=1),
        )
        future = Announcement(
            title="未来公告", content="未生效内容。", scope="global",
            author_id=world["admin"].id, published_at=now + timedelta(hours=1),
        )
        db.add_all([active, future])
        db.flush()
        valid_row = Notification(
            recipient_id=world["teacher"].id, type="announcement", title="当前有效公告",
            content="有效内容。", entity_kind="announcement", entity_id=active.id,
            priority="normal", dedupe_key=f"announcement:{active.id}", visible=True,
        )
        future_row = Notification(
            recipient_id=world["teacher"].id, type="announcement", title="未来公告",
            content="未生效内容。", entity_kind="announcement", entity_id=future.id,
            priority="normal", dedupe_key=f"announcement:{future.id}", visible=True,
        )
        db.add_all([valid_row, future_row])
        db.commit()
        valid_id, future_id = valid_row.id, future_row.id

    teacher = auth_header(login(client, "win-teacher")[0])
    # 单条：未来公告通知不可标已读（404），当前有效公告通知可以。
    assert client.post(f"/api/v1/notifications/{future_id}/read", headers=teacher).status_code == 404
    assert client.post(f"/api/v1/notifications/{valid_id}/read", headers=teacher).status_code == 204
    with db_session_factory() as db:
        receipts = {row.notification_id for row in db.query(NotificationRead).all()}
        assert receipts == {valid_id}
        assert db.get(Notification, future_id).visible is False

    # 全部已读：另一条未来公告通知不会被写入回执，有效公告通知仍会被处理。
    with db_session_factory() as db:
        extra_future = Announcement(
            title="另一条未来公告", content="未生效。", scope="global",
            author_id=world["admin"].id, published_at=now + timedelta(hours=2),
        )
        db.add(extra_future)
        db.flush()
        row = Notification(
            recipient_id=world["teacher"].id, type="announcement", title="另一条未来公告",
            content="未生效。", entity_kind="announcement", entity_id=extra_future.id,
            priority="normal", dedupe_key=f"announcement:{extra_future.id}", visible=True,
        )
        db.add(row)
        db.commit()
        extra_id = row.id
    assert client.post("/api/v1/notifications/read-all", headers=teacher).status_code == 204
    with db_session_factory() as db:
        from sqlalchemy import select

        receipt = db.scalar(select(NotificationRead).where(
            NotificationRead.notification_id == extra_id,
            NotificationRead.user_id == world["teacher"].id,
        ))
        assert receipt is None
        assert db.get(Notification, extra_id).visible is False
