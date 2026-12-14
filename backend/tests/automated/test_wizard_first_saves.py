"""Unrelated first saves are not competing revisions of the same draft."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from app.models import ExperimentModule, NotebookTemplate
from app.models.lab import LabWizardDraft
from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case


def test_independent_first_wizard_saves_preserve_both_drafts(
    app, client, db_session_factory, test_settings,
):
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        template = NotebookTemplate(
            name="Second template", owner_id=case.other_teacher.id, draft_cells=[], draft_metadata={},
            draft_environment_version_id=case.environment_id,
        )
        db.add(template)
        db.flush()
        other = ExperimentModule(name="Second notebook", owner_id=case.other_teacher.id, template_id=template.id)
        db.add(other)
        db.flush()
        ids = [case.module_id, other.id]
        db.commit()

    urls = [f"/api/v1/labs/entries/module/{ident}/wizard" for ident in ids]
    auth = [headers(user, test_settings) for user in (case.teacher, case.other_teacher)]
    states = []
    for index, url in enumerate(urls):
        initial = client.get(url, headers=auth[index]).json()
        assert initial["revision"] == 0 and initial["state"] == {}
        states.append({"mode": "manual", "step": 1, "base": initial["current"] or 0, "config": {"title": str(index)}})
    barrier = Barrier(2, timeout=15)
    engine = db_session_factory.kw["bind"]

    def before_insert(conn, cursor, statement, params, context, many):
        # Each teacher owns a different module. Both saves can reach the insert.
        if statement.startswith("INSERT INTO lab_wizard_drafts"):
            barrier.wait()

    def save(index):
        with SynchronousASGIClient(app) as window:
            return window.put(urls[index], headers=auth[index], json={"revision": 0, "state": states[index]})

    event.listen(engine, "before_cursor_execute", before_insert)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, range(2)))
    finally:
        event.remove(engine, "before_cursor_execute", before_insert)

    assert [response.status_code for response in results] == [200, 200]
    with db_session_factory() as db:
        assert db.query(LabWizardDraft).count() == 2
    for index, url in enumerate(urls):
        saved = client.get(url, headers=auth[index]).json()
        assert saved["revision"] == 1 and saved["state"] == states[index]
        retry = client.put(url, headers=auth[index], json={"revision": 0, "state": {}})
        assert retry.status_code == 409 and retry.json()["detail"]["code"] == "WIZARD_CONFLICT"
        assert client.get(url, headers=auth[index]).json()["state"] == states[index]


@pytest.mark.parametrize("error", [(1062, "Duplicate entry for key 'other_unique'"), (1048, "Column cannot be null")])
def test_wizard_does_not_mask_unrelated_integrity_errors(client, db_session_factory, test_settings, error):
    case = make_case(db_session_factory, test_settings)
    url = f"/api/v1/labs/entries/module/{case.module_id}/wizard"
    teacher = headers(case.teacher, test_settings)
    engine = db_session_factory.kw["bind"]

    def fail_insert(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO lab_wizard_drafts"):
            raise IntegrityError(statement, None, Exception(*error))

    event.listen(engine, "before_cursor_execute", fail_insert)
    try:
        with pytest.raises(IntegrityError) as caught:
            client.put(url, headers=teacher, json={"revision": 0, "state": {}})
        assert caught.value.orig.args == error
    finally:
        event.remove(engine, "before_cursor_execute", fail_insert)
    assert client.get(url, headers=teacher).json()["revision"] == 0
