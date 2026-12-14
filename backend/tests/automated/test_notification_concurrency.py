"""Real teacher inbox requests spanning first writes, plus retry-boundary checks."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from app.models import Notification, User
from app.services.gradebook_service import default_config
from app.services.notification_service import _materialize
from conftest import SynchronousASGIClient, auth_header, login, make_teacher
from test_teacher_workbench_v3 import _seed


def test_notification_during_gradebook_write(app, client, db_session_factory):
    with db_session_factory() as db:
        engine = db.get_bind()
    data = _seed(db_session_factory)
    token, _ = login(client, "wb-teacher")
    headers = auth_header(token)
    base = f"/api/v1/gradebooks/offerings/{data['offering'].id}"
    config = default_config()
    saved = client.put(base + "/config", headers=headers, json={"expected_revision": 0, "categories": config})
    assert saved.status_code == 200, saved.text
    revision = saved.json()["revision"]
    config[0]["title"] = "Updated in another window"
    reserved, proceed = Event(), Event()

    # Hold the gradebook's first write until the inbox needs to insert a
    # notification. SQLite must not pin a read lock before that first insert.
    def writer_lock(conn, cursor, statement, parameters, context, many):
        if statement.lower().startswith("update gradebooks set") and not reserved.is_set():
            reserved.set()
            assert proceed.wait(15)

    def inbox_write(conn, cursor, statement, parameters, context, many):
        if reserved.is_set() and statement.lower().startswith("insert into notifications "):
            proceed.set()

    def save_from_another_tab():
        with SynchronousASGIClient(app) as teacher:
            return teacher.put(base + "/config", headers=headers, json={
                "expected_revision": revision, "categories": config,
            })

    event.listen(engine, "after_cursor_execute", writer_lock)
    event.listen(engine, "before_cursor_execute", inbox_write)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(save_from_another_tab)
            try:
                assert reserved.wait(15)
                inbox = client.get("/api/v1/notifications", headers=headers)
                assert proceed.is_set()
            finally:
                proceed.set()
            updated = pending.result(timeout=15)
    finally:
        event.remove(engine, "after_cursor_execute", writer_lock)
        event.remove(engine, "before_cursor_execute", inbox_write)

    assert updated.status_code == 200 and updated.json()["revision"] == revision + 1
    assert inbox.status_code == 200 and inbox.json()["unread_count"] > 0
    received = inbox.json()["items"][0]["id"]
    assert client.post(f"/api/v1/notifications/{received}/read", headers=headers).status_code == 204
    after = client.get("/api/v1/notifications", headers=headers).json()
    assert after["unread_count"] == inbox.json()["unread_count"] - 1
    assert client.get(base, headers=headers).json()["config"][0]["title"] == config[0]["title"]
    with db_session_factory() as db:
        keys = db.scalars(select(Notification.dedupe_key).where(
            Notification.recipient_id == data["teacher"].id,
        )).all()
        assert len(keys) == len(set(keys)) == len(inbox.json()["items"])


def test_header_and_inbox_first_sync(app, client, db_session_factory):
    data = _seed(db_session_factory)
    token, _ = login(client, "wb-teacher")
    headers = auth_header(token)
    with db_session_factory() as db:
        engine = db.get_bind()
    # The header asks for unread items while the page asks for everything.
    # Both requests finish reading the initially empty inbox before either writes.
    rendezvous, seen, gate = Barrier(2), set(), Lock()

    def pair_writes(conn, cursor, statement, parameters, context, many):
        if not statement.lower().startswith("insert into notifications "):
            return
        with gate:
            if conn in seen or len(seen) == 2:
                return
            seen.add(conn)
        rendezvous.wait(timeout=20)

    def get_inbox(*, header=False):
        with SynchronousASGIClient(app) as tab:
            return tab.get("/api/v1/notifications", headers=headers, params={"unread_only": header})

    event.listen(engine, "before_cursor_execute", pair_writes)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, other = pool.submit(get_inbox, header=True), pool.submit(get_inbox)
            responses = [first.result(timeout=25), other.result(timeout=25)]
    finally:
        event.remove(engine, "before_cursor_execute", pair_writes)

    assert len(seen) == 2
    assert [r.status_code for r in responses] == [200, 200]
    ids = [{row["id"] for row in r.json()["items"]} for r in responses]
    assert ids[0] == ids[1] and ids[0]
    with db_session_factory() as db:
        rows = db.scalars(select(Notification).where(Notification.recipient_id == data["teacher"].id)).all()
        assert len(rows) == len({row.dedupe_key for row in rows}) == len(ids[0])
        assert {row.id for row in rows} == ids[0]


@pytest.mark.parametrize("code,duration,commit", [(1213, 1, True), (1213, 2, True), (1205, 1, True), (1213, 1, False)])
def test_notification_retry_bounds(db_session_factory, code, duration, commit):
    teacher = make_teacher(db_session_factory)
    current = {f"work:{i}": {"title": f"Homework {i}", "type": "work"} for i in range(3)}
    # Deadlock timing varies on InnoDB. Inject the code at the first write to
    # test the retry limit independently of which request won the real race.
    failures = 0

    def fail_once(conn, cursor, statement, parameters, context, many):
        nonlocal failures
        if statement.lower().startswith("insert into notifications ") and failures < duration:
            failures += 1
            raise OperationalError(statement, {}, Exception(code, "isolated transaction error"))

    with db_session_factory() as db:
        engine = db.get_bind()
        user = db.get(User, teacher.id)
        retry = (engine.dialect.name == "mysql" and code == 1213 and commit)
        success = retry and duration == 1
        event.listen(engine, "before_cursor_execute", fail_once)
        try:
            if success:
                _materialize(db, user, current, commit=commit)
            else:
                with pytest.raises(OperationalError):
                    _materialize(db, user, current, commit=commit)
        finally:
            event.remove(engine, "before_cursor_execute", fail_once)
        assert failures == (duration if retry else 1)
    with db_session_factory() as db:
        written = db.scalar(select(func.count()).select_from(Notification))
        assert written == (len(current) if success else 0)
