"""A second tab may read one or all visible items before the first tab commits."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock

from sqlalchemy import event, select

from app.models import Notification, NotificationRead
from conftest import SynchronousASGIClient, auth_header, login
from test_teacher_workbench_v3 import _seed


def test_teacher_marks_one_while_second_tab_marks_all(app, client, db_session_factory):
    data = _seed(db_session_factory)
    token, _ = login(client, "wb-teacher")
    headers = auth_header(token)
    with db_session_factory() as db:
        engine = db.get_bind()
    first = client.get("/api/v1/notifications", headers=headers)
    ids = [item["id"] for item in first.json()["items"]]
    assert first.status_code == 200 and len(ids) == first.json()["unread_count"] > 1

    # Pause only the batch, after selection but before its first receipt.
    selected, proceed = Event(), Event()

    def before_write(conn, cursor, statement, parameters, context, many):
        if not selected.is_set() and statement.lower().startswith("insert into notification_reads "):
            selected.set()
            assert proceed.wait(15)

    def mark_all():
        with SynchronousASGIClient(app) as tab:
            return tab.post("/api/v1/notifications/read-all", headers=headers)

    event.listen(engine, "before_cursor_execute", before_write)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            all_pending = pool.submit(mark_all)
            try:
                assert selected.wait(15)
                one = client.post(f"/api/v1/notifications/{ids[-1]}/read", headers=headers)
                with db_session_factory() as db:
                    receipt = db.scalar(select(NotificationRead).where(
                        NotificationRead.notification_id == ids[-1], NotificationRead.user_id == data["teacher"].id))
                    previous = (receipt.id, receipt.read_at)
            finally:
                proceed.set()
            all_done = all_pending.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", before_write)

    assert one.status_code == all_done.status_code == 204
    after = client.get("/api/v1/notifications", headers=headers).json()
    with db_session_factory() as db:
        rows = db.scalars(select(NotificationRead.notification_id).where(
            NotificationRead.user_id == data["teacher"].id)).all()

    again = client.post("/api/v1/notifications/read-all", headers=headers)
    assert again.status_code == 204
    with db_session_factory() as db:
        receipt = db.scalar(select(NotificationRead).where(
            NotificationRead.notification_id == ids[-1], NotificationRead.user_id == data["teacher"].id))
        assert (receipt.id, receipt.read_at) == previous
    assert after["unread_count"] == 0 and all(item["is_read"] for item in after["items"])
    assert len(rows) == len(set(rows)) == len(ids) and set(rows) == set(ids)


def test_concurrent_mark_all_can_share_the_original_receipts(app, client, db_session_factory):
    data = _seed(db_session_factory)
    token, _ = login(client, "wb-teacher")
    headers = auth_header(token)
    engine = db_session_factory.kw["bind"]
    inbox = client.get("/api/v1/notifications", headers=headers)
    ids = [item["id"] for item in inbox.json()["items"]]
    assert len(ids) == inbox.json()["unread_count"] > 1
    barrier, lock, seen = Barrier(2), Lock(), set()

    def at_first_insert(conn, cursor, statement, parameters, context, many):
        if statement.lower().startswith("insert into notification_reads "):
            with lock:
                if conn in seen:
                    return
                seen.add(conn)
            barrier.wait(timeout=15)

    def mark_all():
        with SynchronousASGIClient(app) as tab:
            return tab.post("/api/v1/notifications/read-all", headers=headers)

    event.listen(engine, "before_cursor_execute", at_first_insert)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            other = pool.submit(mark_all)
            current = client.post("/api/v1/notifications/read-all", headers=headers)
            assert current.status_code == other.result(timeout=20).status_code == 204
    finally:
        event.remove(engine, "before_cursor_execute", at_first_insert)
    with db_session_factory() as db:
        rows = db.scalars(select(NotificationRead.notification_id).where(
            NotificationRead.user_id == data["teacher"].id)).all()
        assert len(seen) == 2
        assert len(rows) == len(ids) and set(ids) == set(rows)


def test_mark_all_only_receipts_for_visible_items_of_this_reader(client, db_session_factory):
    data = _seed(db_session_factory)
    token, _ = login(client, "wb-teacher")
    headers = auth_header(token)
    with db_session_factory() as db:
        mine = Notification(recipient_id=data["teacher"].id, type="work", title="Visible", dedupe_key="own")
        hidden = Notification(recipient_id=data["teacher"].id, type="work", title="Hidden", dedupe_key="hidden",
                              visible=False)
        other = Notification(recipient_id=data["other"].id, type="work", title="Other", dedupe_key="other")
        db.add_all([mine, hidden, other])
        db.commit()
    for _ in range(2):
        assert client.post("/api/v1/notifications/read-all", headers=headers).status_code == 204
    with db_session_factory() as db:
        row = db.scalars(select(NotificationRead)).one()
        assert (row.notification_id, row.user_id) == (mine.id, data["teacher"].id)
