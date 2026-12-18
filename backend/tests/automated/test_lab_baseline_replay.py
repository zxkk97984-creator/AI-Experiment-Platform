"""Normal teacher workflows using two editing windows on the same module."""
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.labs import baseline, save_assessment
from app.models import LabAssessment, LabRun, User
from app.schemas.lab import LabAssessmentConfig
from lab_test_support import make_case


def _draft(factory, settings):
    case = make_case(factory, settings)
    with factory() as db:
        row = save_assessment("module", case.module_id, LabAssessmentConfig.model_validate(case.config),
                              db=db, user=case.teacher, settings=settings)
    return case, row["id"]


def test_two_windows_reuse_current_baseline_run(db_session_factory, test_settings):
    case, draft_id = _draft(db_session_factory, test_settings)
    with db_session_factory() as delayed:
        actor = delayed.get(User, case.teacher.id)
        old_draft = delayed.get(LabAssessment, draft_id)
        assert old_draft.validation_run_id is None
        with db_session_factory() as fresh:
            first = baseline("module", case.module_id, db=fresh, user=case.teacher, settings=test_settings)
        replay = baseline("module", case.module_id, db=delayed, user=actor, settings=test_settings)
        assert replay["id"] == first["id"]

    with db_session_factory() as db:
        jobs = list(db.scalars(select(LabRun.id).where(
            LabRun.kind == "baseline", LabRun.assessment_id == draft_id)))
        assert jobs == [first["id"]]
        assert db.get(LabAssessment, draft_id).validation_run_id == first["id"]


def test_delayed_request_cannot_queue_old_config_after_edit(db_session_factory, test_settings):
    case, draft_id = _draft(db_session_factory, test_settings)
    with db_session_factory() as delayed:
        actor = delayed.get(User, case.teacher.id)
        old_draft = delayed.get(LabAssessment, draft_id)
        assert old_draft.config["max_submissions"] == 5
        with db_session_factory() as fresh:
            new_config = LabAssessmentConfig.model_validate({**case.config, "max_submissions": 7})
            save_assessment("module", case.module_id, new_config, db=fresh,
                            user=case.teacher, settings=test_settings)
        with pytest.raises(HTTPException) as conflict:
            baseline("module", case.module_id, db=delayed, user=actor, settings=test_settings)
        assert conflict.value.status_code == 409

    with db_session_factory() as db:
        current = db.get(LabAssessment, draft_id)
        assert current.config["max_submissions"] == 7
        assert current.validation_run_id is None
        assert db.scalar(select(LabRun.id).where(LabRun.assessment_id == draft_id)) is None


def test_failure_allows_one_replacement_and_old_window_reuses_it(db_session_factory, test_settings):
    case, draft_id = _draft(db_session_factory, test_settings)
    with db_session_factory() as db:
        failed = baseline("module", case.module_id, db=db, user=case.teacher, settings=test_settings)
        db.get(LabRun, failed["id"]).status = "failed"
        db.commit()
    with db_session_factory() as delayed:
        actor = delayed.get(User, case.teacher.id)
        original = delayed.get(LabAssessment, draft_id)
        assert original.validation_run_id == failed["id"]
        with db_session_factory() as fresh:
            retry = baseline("module", case.module_id, db=fresh, user=case.teacher, settings=test_settings)
        assert retry["id"] != failed["id"]
        again = baseline("module", case.module_id, db=delayed, user=actor, settings=test_settings)
        assert again["id"] == retry["id"]
    with db_session_factory() as db:
        assert set(db.scalars(select(LabRun.id).where(LabRun.assessment_id == draft_id))) == {
            failed["id"], retry["id"]}


@pytest.mark.parametrize("in_class", [False, True], ids=["shared", "class"])
def test_parallel_teacher_clicks_share_one_baseline(app, db_session_factory, test_settings, in_class):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, local

    from sqlalchemy import event

    from conftest import SynchronousASGIClient
    from lab_test_support import headers

    if in_class:
        case, draft_id = _class_draft(db_session_factory, test_settings)
        url = f"/api/v1/offerings/{case.offering_id}/experiments/module/{case.module_id}/assessment/baseline"
    else:
        case, draft_id = _draft(db_session_factory, test_settings)
        url = f"/api/v1/labs/entries/module/{case.module_id}/assessment/baseline"
    teacher = headers(case.teacher, test_settings)
    engine = db_session_factory.kw["bind"]
    barrier, window = Barrier(2, timeout=15), local()

    def before_write(conn, cursor, statement, params, context, many):
        if not getattr(window, "ready", False) and statement.startswith(
                ("INSERT INTO lab_runs", "UPDATE lab_assessments")):
            window.ready = True
            barrier.wait()

    def click():
        client = SynchronousASGIClient(app)
        try:
            if in_class and engine.dialect.name != "sqlite":
                # InnoDB serializes both windows at the existing delivery lock.
                barrier.wait()
            return client.post(url, headers=teacher)
        finally:
            client.close()

    align_writes = not in_class or engine.dialect.name == "sqlite"
    if align_writes:
        event.listen(engine, "before_cursor_execute", before_write)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = [workers.submit(click) for _ in range(2)]
            responses = [result.result() for result in results]
    finally:
        if align_writes:
            event.remove(engine, "before_cursor_execute", before_write)

    assert [item.status_code for item in responses] == [202, 202]
    first_id = responses[0].json()["id"]
    assert responses[1].json()["id"] == first_id
    with db_session_factory() as db:
        assert db.get(LabAssessment, draft_id).validation_run_id == first_id
        assert list(db.scalars(select(LabRun.id).where(LabRun.assessment_id == draft_id))) == [first_id]


def _class_draft(factory, settings):
    from app.api.offerings import save_offering_assessment

    case = make_case(factory, settings)
    with factory() as db:
        config = LabAssessmentConfig.model_validate(case.config)
        row = save_offering_assessment(case.offering_id, "module", case.module_id, config,
                                       db=db, user=case.teacher, settings=settings)
    return case, row["id"]


def test_class_replay_after_authentication_uses_current_run(db_session_factory, test_settings):
    from app.api.offerings import offering_baseline

    case, draft_id = _class_draft(db_session_factory, test_settings)
    args = case.offering_id, "module", case.module_id
    with db_session_factory() as delayed:
        actor = delayed.get(User, case.teacher.id)
        with db_session_factory() as fresh:
            first = offering_baseline(*args, db=fresh, user=case.teacher, settings=test_settings)
        replay = offering_baseline(*args, db=delayed, user=actor, settings=test_settings)
        assert replay["id"] == first["id"]

    with db_session_factory() as db:
        assert db.get(LabAssessment, draft_id).validation_run_id == first["id"]


def test_teacher_baseline_execution_error_is_retryable_failure_not_grade_review(
    client, db_session_factory, test_settings,
):
    from app.services.lab_processing import _failure
    from app.services.lab_queue import claim_run
    from app.services.lab_runtime import RuntimeFailure
    from lab_test_support import headers

    case, draft_id = _draft(db_session_factory, test_settings)
    actor = headers(case.teacher, test_settings)
    endpoint = f"/api/v1/labs/entries/module/{case.module_id}/assessment"
    queued = client.post(endpoint + "/baseline", headers=actor)
    assert queued.status_code == 202, queued.text
    rid = queued.json()["id"]
    with db_session_factory() as db:
        claim = claim_run(db, test_settings)
        assert claim and claim[0] == rid
    # Exercise the ordinary worker error handler, not a directly injected run status.
    # The optional real-container test covers the exception source (a bad notebook assertion).
    _failure(db_session_factory, *claim, test_settings,
             RuntimeFailure("Arithmetic assertion failed", "STUDENT_EXECUTION_FAILED"))
    run = client.get(f"/api/v1/labs/runs/{rid}", headers=actor).json()
    assert run["status"] == "failed" and run["error_code"] == "STUDENT_EXECUTION_FAILED"
    with db_session_factory() as db:
        assert db.get(LabRun, rid).status == "needs_review"  # raw worker audit state is preserved
        assert db.get(LabAssessment, draft_id).validated_hash is None
    denied = client.post(endpoint + "/publish", headers=actor)
    assert denied.status_code == 422 and denied.json()["detail"]["code"] == "LAB_BASELINE_REQUIRED"
    retry = client.post(endpoint + "/baseline", headers=actor)
    assert retry.status_code == 202 and retry.json()["id"] != rid


def test_legacy_reference_failure_is_presented_as_failure_only_for_reference_runs():
    from types import SimpleNamespace
    from app.services.lab_assessment_service import run_read

    historical = SimpleNamespace(id=22, kind="baseline", status="needs_review", device="cpu",
                                 result={}, logs="", error_code="STUDENT_EXECUTION_FAILED",
                                 error_message="Arithmetic assertion failed", created_at=None,
                                 started_at=None, finished_at=None)
    assert run_read(historical, teacher=True)["status"] == "failed"
    historical.kind = "evaluate"
    assert run_read(historical, teacher=True)["status"] == "needs_review"
