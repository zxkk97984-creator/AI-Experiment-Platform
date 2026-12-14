"""Two windows saving one teacher's draft must never both win."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event

from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case


@pytest.mark.parametrize("revision", [0, 1], ids=["first-save", "edit-vs-clear"])
def test_concurrent_wizard_writes_have_one_winner(
    app, client, db_session_factory, test_settings, revision,
):
    case = make_case(db_session_factory, test_settings)
    url = f"/api/v1/labs/entries/module/{case.module_id}/wizard"
    teacher = headers(case.teacher, test_settings)
    if revision:
        seed = {"mode": "auto", "step": 0, "config": {}}
        assert client.put(url, headers=teacher, json={"revision": 0, "state": seed}).json() == {"revision": 1}

    states = [
        {"mode": "manual", "step": 1, "config": {"title": "A"}},
        {} if revision else {"mode": "auto", "step": 2, "config": {"title": "B"}},
    ]
    engine = db_session_factory.kw["bind"]
    barrier = Barrier(2, timeout=15)

    def before_write(conn, cursor, statement, params, context, many):
        # SQLite ignores SELECT FOR UPDATE. Align the writes *after* both
        # requests have read the entry and before either changes the draft.
        if statement.startswith(("INSERT INTO lab_wizard_drafts", "UPDATE lab_wizard_drafts")):
            barrier.wait()

    def save(state):
        window = SynchronousASGIClient(app)
        try:
            if engine.dialect.name != "sqlite":
                # MySQL already holds the parent row lock when issuing DML.
                barrier.wait()
            return window.put(url, headers=teacher, json={"revision": revision, "state": state})
        finally:
            window.close()

    sqlite = engine.dialect.name == "sqlite"
    if sqlite:
        event.listen(engine, "before_cursor_execute", before_write)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, states))
    finally:
        if sqlite:
            event.remove(engine, "before_cursor_execute", before_write)

    codes = [response.status_code for response in results]
    assert sorted(codes) == [200, 409]
    assert results[codes.index(409)].json()["detail"]["code"] == "WIZARD_CONFLICT"
    assert results[codes.index(200)].json() == {"revision": revision + 1}
    saved = client.get(url, headers=teacher).json()
    assert saved["revision"] == revision + 1
    assert saved["state"] == states[codes.index(200)]

    retry = {"revision": saved["revision"], "state": states[codes.index(409)]}
    assert client.put(url, headers=teacher, json=retry).json() == {"revision": revision + 2}
    assert client.get(url, headers=teacher).json()["state"] == retry["state"]
