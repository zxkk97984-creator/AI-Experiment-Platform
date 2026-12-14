"""A second teacher tab cannot mutate a published class assessment or reuse an old trial."""
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from threading import Event

import pytest
from sqlalchemy import event, select

from app.models import (ExperimentModule, ExperimentRecord, ExperimentSubmission, LabAssessment, LabRegradeBatch,
                        LabRun, LabSubmission, OfferingExperiment)
from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case, record
from test_lab_cell_api import _published


def _interleave(app, client, db_session_factory, winner_request, delayed_request):
    reached, resume = Event(), Event()
    engine = db_session_factory.kw["bind"]

    def before_lock(conn, cursor, sql, params, context, many):
        # SQLite ignores SELECT FOR UPDATE; its first write actually serializes edits.
        if reached.is_set():
            return
        if engine.dialect.name == "sqlite":
            pause = sql.startswith(("UPDATE ", "INSERT INTO "))
        else:
            pause = "FOR UPDATE" in sql
        if pause:
            reached.set()
            assert resume.wait(15)

    def second_window():
        with SynchronousASGIClient(app) as tab:
            return delayed_request(tab)

    event.listen(engine, "before_cursor_execute", before_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(second_window)
            try:
                assert reached.wait(15)
                first = winner_request(client)
                assert first.status_code in (200, 202), first.text
            finally:
                resume.set()
            return first, future.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", before_lock)

@pytest.mark.parametrize("winner", ["publish", "edit", "baseline"])
def test_class_edit_and_publish_use_the_current_draft(
    app, client, db_session_factory, test_settings, winner,
):
    case = make_case(db_session_factory, test_settings)
    teacher = headers(case.teacher, test_settings)
    url = f"/api/v1/offerings/{case.offering_id}/experiments/module/{case.module_id}/assessment"
    saved = client.put(url, json=case.config, headers=teacher)
    assert saved.status_code == 200, saved.text
    ident = saved.json()["id"]
    with db_session_factory() as db:
        draft = db.get(LabAssessment, ident)
        assert draft.config["max_submissions"] == 5
        initial_hash = draft.config_hash
        if winner != "baseline":
            draft.validated_hash = initial_hash
            db.commit()

    def request(tab, action):
        if action == "edit":
            return tab.put(url, json={**case.config, "max_submissions": 7}, headers=teacher)
        return tab.post(url + "/" + action, headers=teacher)

    first, delayed = _interleave(
        app, client, db_session_factory, lambda tab: request(tab, winner),
        lambda tab: request(tab, "publish" if winner == "edit" else "edit"),
    )
    with db_session_factory() as db:
        delivery = db.scalar(select(OfferingExperiment).where(
            OfferingExperiment.offering_id == case.offering_id))
        current = db.get(LabAssessment, ident)
        if winner == "publish":
            assert current.status == "published" and current.config["max_submissions"] == 5
            assert current.config_hash == current.validated_hash == initial_hash
            assert delivery.assessment_id == ident
            assert delayed.status_code == 200, delayed.text
            edited = db.get(LabAssessment, delayed.json()["id"])
            assert edited.id != ident and edited.version == current.version + 1
        else:
            assert delivery.assessment_id == case.assessment_id
            edited = current
            if winner == "edit":
                assert delayed.status_code == 422, delayed.text
                assert delayed.json()["detail"]["code"] == "LAB_BASELINE_REQUIRED"
            else:
                assert delayed.status_code == 200, delayed.text
                trial = db.get(LabRun, first.json()["id"])
                assert trial.snapshot["assessment_hash"] == initial_hash
        assert edited.status == "draft" and edited.config["max_submissions"] == 7
        assert edited.config_hash != initial_hash
        assert edited.validation_run_id is None and edited.validated_hash is None


def _second_module(case, factory):
    # Two independent experiments in the same offering share the class-wide limit.
    other = copy(case)
    with factory() as db:
        module = ExperimentModule(name="Second lab", owner_id=case.teacher.id,
                                  template_id=case.template_id, status="published")
        db.add(module)
        db.flush()
        src = db.get(LabAssessment, case.assessment_id)
        assessment = LabAssessment(owner_id=case.teacher.id, entry_key=f"module:{module.id}",
                                   version=1, status="published", config=src.config,
                                   template_version_id=case.version_id, config_hash=src.config_hash)
        db.add(assessment)
        db.flush()
        db.add(OfferingExperiment(offering_id=case.offering_id, entry_kind="module",
                                  entry_id=module.id, status="published",
                                  template_version_id=case.version_id, assessment_id=assessment.id))
        other.module_id, other.assessment_id = module.id, assessment.id
        db.commit()
    return other


def _regrade_request(client, db_session_factory, test_settings, case):
    teacher = headers(case.teacher, test_settings)
    url = f"/api/v1/offerings/{case.offering_id}/experiments/module/{case.module_id}/assessment"
    own = record(client, case, test_settings)
    with db_session_factory() as db:
        row = db.get(ExperimentRecord, own["id"])
        ident = _published(db, row, case.student, case.assessment_id, 88)
        db.commit()
    saved = client.put(url, json={**case.config, "max_submissions": 7}, headers=teacher)
    assert saved.status_code == 200, saved.text
    with db_session_factory() as db:
        draft = db.get(LabAssessment, saved.json()["id"])
        draft.validated_hash = draft.config_hash
        db.commit()
    published = client.post(url + "/publish", headers=teacher)
    assert published.status_code == 200, published.text

    def regrade(tab):
        return tab.post(url + "/regrade", headers=teacher,
                        json={"reason": "本班评分修订", "submission_ids": [ident]})

    return ident, regrade


@pytest.mark.parametrize("same_module", [True, False])
def test_class_regrade_can_only_start_once(app, client, db_session_factory, test_settings, same_module):
    case = make_case(db_session_factory, test_settings)
    ident, regrade = _regrade_request(client, db_session_factory, test_settings, case)
    second = regrade
    if not same_module:
        _, second = _regrade_request(client, db_session_factory, test_settings,
                                     _second_module(case, db_session_factory))
    first, delayed = _interleave(app, client, db_session_factory, regrade, second)
    assert first.status_code == 202
    with db_session_factory() as db:
        batches = list(db.scalars(select(LabRegradeBatch.id)))
        assert batches == [first.json()["id"]]
        queued = db.scalars(select(LabRun).where(
            LabRun.submission_id == ident, LabRun.status == "queued")).one()
        assert queued.snapshot["batch_id"] == batches[0]
        assert db.get(LabSubmission, ident).current_run_id == queued.id
        assert db.get(ExperimentSubmission, ident).score == 88
    assert delayed.status_code == 409, delayed.text
    assert delayed.json()["detail"]["code"] == "LAB_REGRADE_RUNNING"


@pytest.mark.parametrize("in_flight", [False, True])
def test_regrade_reviewed_target_cannot_change_between_tabs(
    app, client, db_session_factory, test_settings, in_flight,
):
    case = make_case(db_session_factory, test_settings)
    ident, _ = _regrade_request(client, db_session_factory, test_settings, case)
    teacher = headers(case.teacher, test_settings)
    url = f"/api/v1/offerings/{case.offering_id}/experiments/module/{case.module_id}/assessment"
    reviewed = client.get(url, headers=teacher).json()["pending_assessment_id"]
    assert reviewed
    next_draft = client.put(url, headers=teacher, json={**case.config, "max_submissions": 8})
    assert next_draft.status_code == 200, next_draft.text
    with db_session_factory() as db:
        draft = db.get(LabAssessment, next_draft.json()["id"])
        draft.validated_hash = draft.config_hash
        db.commit()

    def confirm(tab, target):
        return tab.post(url + "/regrade", headers=teacher,
                        params={"expected_assessment_id": target},
                        json={"reason": "确认当前标准", "submission_ids": [ident]})

    def publish(tab):
        return tab.post(url + "/publish", headers=teacher)

    assert confirm(client, 0).status_code == 422
    if in_flight:
        published, late = _interleave(app, client, db_session_factory, publish,
                                      lambda tab: confirm(tab, reviewed))
    else:
        published = publish(client)
        late = confirm(client, reviewed)
    assert published.status_code == 200, published.text
    current = published.json()["id"]
    assert current != reviewed
    with db_session_factory() as db:
        assert list(db.scalars(select(LabRegradeBatch.assessment_id))) == [], (reviewed, current, late.status_code)
        assert db.get(ExperimentSubmission, ident).score == 88
        assert db.scalar(select(LabRun.id).where(LabRun.submission_id == ident,
                                                  LabRun.status == "queued")) is None
    assert late.status_code == 409 and late.json()["detail"]["code"] == "LAB_TARGET_CHANGED"
    accepted = confirm(client, current)
    assert accepted.status_code == 202
    with db_session_factory() as db:
        assert db.get(LabRegradeBatch, accepted.json()["id"]).assessment_id == current
