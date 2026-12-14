"""Metadata-only history for staff; students still see their own previous results."""
import re

from sqlalchemy import event, select

from app.models.teaching import OfferingEnrollment
from conftest import auth_header, create_user, login
from test_gradebook import API, case, column, edit, publish, save, scored, single_config  # noqa: F401


def test_history_list_skips_staff_payloads_but_keeps_student_membership(client, db_session_factory, case):  # noqa: F811
    admin = create_user(db_session_factory, "history-admin", "admin")
    admin_headers = auth_header(login(client, admin.username)[0])
    base = f"{API}/offerings/{case.offering}"
    save(client, case, single_config([column()]))
    edit(client, case, scored(case, {"main": "81"}), 1)
    first = publish(client, case, 2)
    assert first.status_code == 201
    archived = client.post(base + "/archive", headers=case.headers, json={
        "expected_revision": 3, "reason": "Close the first review",
    })
    assert archived.status_code == 201

    with db_session_factory() as db:
        member = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == case.offering, OfferingEnrollment.student_id == case.student.id))
        member.status, member.active_scope_key = "transferred", None
        db.commit()
    current = publish(client, case, 4)
    assert current.status_code == 201
    expected = [response.json()["id"] for response in (current, archived, first)]

    engine = db_session_factory.kw["bind"]
    statements = []

    def observe(conn, cursor, statement, params, context, many):
        query = " ".join(statement.lower().split())
        if "from gradebook_snapshots" in query:
            statements.append(query)

    event.listen(engine, "before_cursor_execute", observe)
    try:
        for headers in (case.headers, admin_headers):
            statements.clear()
            response = client.get(base + "/snapshots", headers=headers)
            assert response.status_code == 200
            items = response.json()["items"]
            assert [item["id"] for item in items] == expected
            assert [item["kind"] for item in items] == ["published", "archive", "published"]
            assert items[1]["reason"] == "Close the first review"
            assert len(statements) == 1
            assert not re.search(r"\bgradebook_snapshots\.payload\b", statements[0])
    finally:
        event.remove(engine, "before_cursor_execute", observe)

    own = client.get(base + "/snapshots", headers=case.student_headers)
    assert own.status_code == 200
    assert [item["id"] for item in own.json()["items"]] == expected[1:]
    detail = client.get(f"{API}/snapshots/{expected[1]}", headers=case.headers)
    assert detail.status_code == 200
    assert detail.json()["payload_hash"] == first.json()["payload_hash"]
    assert len(detail.json()["payload"]["rows"]) == 2
