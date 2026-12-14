"""Notebook submissions across HTTP, the durable queue and grade publication.

Use the real worker and a disposable database. Only the two runtime boundaries
are replaced: no student code, teacher script, model or Docker daemon is needed.
"""
import json
from uuid import uuid4

import pytest

from app.models import ExperimentRecord, ExperimentSubmission, LabAssessment, LabRun
from app.schemas.lab import LabAssessmentConfig
from app.services.lab_processing import process_run
from app.services.lab_queue import claim_run
from app.services.lab_runtime import RuntimeFailure, RuntimeResult
from lab_test_support import complete, headers, make_case, record, save


@pytest.fixture()
def lab(client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    row = record(client, case, test_settings)
    return case, row["id"], row["record_revision"]


def submit(client, lab, settings, revision, *, key=None):
    case, record_id, _ = lab
    return client.post(
        f"/api/v1/experiments/records/{record_id}/submit",
        headers=headers(case.student, settings),
        json={"client_request_id": key or str(uuid4()), "expected_record_revision": revision},
    )


def overview(client, lab, settings):
    case, record_id, _ = lab
    response = client.get(
        f"/api/v1/labs/records/{record_id}/overview",
        headers=headers(case.student, settings),
    )
    assert response.status_code == 200, response.text
    return response.json()


def process_next(factory, settings):
    with factory() as db:
        claimed = claim_run(db, settings)
    assert claimed is not None
    process_run(factory, *claimed, settings)
    return claimed[0]


@pytest.mark.parametrize("phase", ["queued", "running", "recovering"])
def test_active_evaluation_blocks_only_new_requests(
    client, db_session_factory, test_settings, lab, phase,
):
    _, record_id, revision = lab
    key = str(uuid4())
    first = submit(client, lab, test_settings, revision, key=key)
    assert first.status_code == 201, first.text
    with db_session_factory() as db:
        run = db.query(LabRun).filter_by(submission_id=first.json()["id"]).one()
        run.status = phase
        db.commit()

    replay = submit(client, lab, test_settings, revision, key=key)
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["lab_status"] == phase
    new = submit(client, lab, test_settings, revision + 1)
    assert new.status_code == 409
    assert new.json()["detail"]["code"] == "LAB_EVALUATION_ACTIVE"
    with db_session_factory() as db:
        assert db.get(ExperimentRecord, record_id).record_revision == revision + 1
        assert db.query(ExperimentSubmission).filter_by(record_id=record_id).count() == 1
        assert db.query(LabRun).filter_by(record_id=record_id, kind="evaluate").count() == 1


def test_worker_retries_then_refunds_one_slot_without_erasing_attempt_history(
    client, db_session_factory, test_settings, lab, monkeypatch,
):
    case, _, revision = lab
    with db_session_factory() as db:
        assessment = db.get(LabAssessment, case.assessment_id)
        assessment.config = {**assessment.config, "max_submissions": 1}
        db.commit()
    settings = test_settings.model_copy(update={"lab_max_attempts": 2})

    def unavailable(**kwargs):
        raise RuntimeFailure("worker unavailable", "SANDBOX_UNAVAILABLE", infrastructure=True)

    monkeypatch.setattr("app.services.lab_processing.execute_training", unavailable)
    key = str(uuid4())
    first = submit(client, lab, settings, revision, key=key)
    assert first.status_code == 201, first.text
    run_id = process_next(db_session_factory, settings)
    retrying = overview(client, lab, settings)
    assert retrying["attempts_used"] == retrying["max_submissions"] == 1
    assert retrying["runs"][0]["status"] == "queued"
    assert retrying["score"] is None

    assert process_next(db_session_factory, settings) == run_id
    failed = overview(client, lab, settings)
    assert failed["runs"][0]["status"] == "failed"
    assert failed["attempts_used"] == 0
    assert failed["score"] is None and failed["selected_submission_id"] is None
    assert failed["submissions"][0]["history"] == []

    # A lost response can still be replayed; a fresh intent gets the refunded slot.
    replay = submit(client, lab, settings, revision, key=key)
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["lab_status"] == "failed"
    replacement = submit(client, lab, settings, revision + 1)
    assert replacement.status_code == 201, replacement.text
    assert replacement.json()["attempt_number"] == 2
    complete(db_session_factory, replacement.json()["id"], 81)
    final = overview(client, lab, settings)
    assert [row["attempt_number"] for row in final["submissions"]] == [2, 1]
    assert final["attempts_used"] == 1
    assert final["score"] == 81
    assert final["selected_submission_id"] == replacement.json()["id"]


@pytest.mark.parametrize(
    ("outcome", "score"),
    [("pass", 100), ("fail", 0), ("timeout", None), ("incomplete", None), ("invalid", None)],
)
def test_worker_grades_frozen_code_and_distinguishes_zero_from_missing_evidence(
    client, db_session_factory, test_settings, lab, monkeypatch, outcome, score,
):
    case, record_id, revision = lab
    executed, checked = [], []

    def execute(*, work_dir, cells, **kwargs):
        executed.extend(c["source"] for c in cells if c["id"] == "code")
        if outcome == "timeout":
            raise RuntimeFailure("time limit", "EXECUTION_TIMEOUT")
        work_dir.mkdir()
        return RuntimeResult(0, "", 1, work_dir)

    def check(*, evidence_dir, output_dir, **kwargs):
        evidence = json.loads((evidence_dir / "evidence.json").read_text(encoding="utf-8"))
        checked.extend(c["source"] for c in evidence["cells"] if c["id"] == "code")
        result = {"method": {"passed": outcome == "pass"}}
        if outcome == "incomplete":
            result = {}
        if outcome == "invalid":
            result = {"method": {"passed": "false"}}
        output_dir.mkdir()
        (output_dir / "checks.json").write_text(json.dumps(result), encoding="utf-8")
        return RuntimeResult(0, "", 1, output_dir)

    monkeypatch.setattr("app.services.lab_processing.execute_training", execute)
    monkeypatch.setattr("app.services.lab_processing.execute_check", check)
    revision = save(client, record_id, revision, case.student, test_settings, "x = 1")
    accepted = submit(client, lab, test_settings, revision)
    assert accepted.status_code == 201, accepted.text
    save(client, record_id, revision + 1, case.student, test_settings, "x = 2")
    process_next(db_session_factory, test_settings)

    assert executed == ["x = 1"]
    assert checked == ([] if outcome == "timeout" else ["x = 1"])
    result = overview(client, lab, test_settings)
    assert result["attempts_used"] == 1
    assert result["score"] == score
    submission, = result["submissions"]
    if score is None:
        assert submission["run"]["status"] == "needs_review"
        assert submission["grade"] is None and submission["history"] == []
        assert result["selected_submission_id"] is None
    else:
        assert submission["run"]["status"] == "succeeded"
        assert submission["grade"]["total"] == score
        assert submission["grade"]["items"][0]["score"] == score
        assert result["selected_submission_id"] == accepted.json()["id"]


def test_highest_score_tie_then_teacher_correction_reselects_without_losing_history(
    client, db_session_factory, test_settings, lab,
):
    case, record_id, revision = lab
    first = submit(client, lab, test_settings, revision).json()["id"]
    complete(db_session_factory, first, 85)
    revision = save(client, record_id, revision + 1, case.student, test_settings)
    second = submit(client, lab, test_settings, revision).json()["id"]
    complete(db_session_factory, second, 85)
    assert overview(client, lab, test_settings)["selected_submission_id"] == second

    review = client.post(
        f"/api/v1/labs/submissions/{second}/review",
        headers=headers(case.teacher, test_settings),
        json={"score": 0, "feedback": "Missing analysis", "reason": "Reviewed report"},
    )
    assert review.status_code == 200, review.text
    current = overview(client, lab, test_settings)
    assert current["selected_submission_id"] == first and current["score"] == 85
    assert current["attempts_used"] == 2
    corrected = next(item for item in current["submissions"] if item["id"] == second)
    assert corrected["grade"]["source"] == "manual"
    assert corrected["grade"]["total"] == 0
    assert [grade["total"] for grade in corrected["history"]] == [0, 85]


@pytest.fixture()
def practice_jobs(lab, db_session_factory, test_settings):
    case, record_id, revision = lab
    with db_session_factory() as db:
        assessment = db.get(LabAssessment, case.assessment_id)
        assessment.config = LabAssessmentConfig(
            criteria=[{"id": "output", "name": "Output", "description": "Print one",
                       "source": "cell", "max_score": 100}],
            cell_checks=[{"id": "output", "cell_id": "code", "kind": "stdout", "expected_output": "1"}],
            confirmed=True,
        ).model_dump()
        db.commit()
    base = f"/api/v1/labs/records/{record_id}"
    urls = {"train": f"{base}/train", "check": f"{base}/cells/code/check"}
    payload = {"client_request_id": str(uuid4()), "expected_record_revision": revision}
    return urls, payload, headers(case.student, test_settings)


@pytest.mark.parametrize("change", ["revision", "all_cells"])
def test_check_retry_cannot_reuse_a_request_for_a_different_snapshot(
    client, practice_jobs, db_session_factory, change,
):
    urls, payload, auth = practice_jobs
    accepted = client.post(urls["check"], headers=auth, json=payload)
    assert accepted.status_code == 202, accepted.text
    changed = dict(payload)
    if change == "revision":
        changed["expected_record_revision"] += 1
    else:
        changed["all_cells"] = True
    conflict = client.post(urls["check"], headers=auth, json=changed)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "LAB_REQUEST_CONFLICT"
    replay = client.post(urls["check"], headers=auth, json=payload)
    assert replay.json()["id"] == accepted.json()["id"]
    with db_session_factory() as db:
        run = db.get(LabRun, accepted.json()["id"])
        assert run.snapshot["record_revision"] == payload["expected_record_revision"]
        assert run.snapshot["check_all"] is False


@pytest.mark.parametrize(
    ("active", "next_kind", "expected"),
    [("train", "check", "LAB_CHECK_ACTIVE"), ("check", "train", "LAB_TRAINING_ACTIVE")],
)
def test_check_and_train_share_one_slot_but_neither_consumes_grading_quota(
    client, practice_jobs, lab, test_settings, active, next_kind, expected,
):
    urls, payload, auth = practice_jobs
    first = client.post(urls[active], headers=auth, json=payload)
    assert first.status_code == 202, first.text
    blocked = client.post(urls[next_kind], headers=auth, json=payload)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == expected
    cancel = client.post(f"/api/v1/labs/runs/{first.json()['id']}/cancel", headers=auth)
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    next_run = client.post(urls[next_kind], headers=auth, json=payload)
    assert next_run.status_code == 202 and next_run.json()["id"] != first.json()["id"]
    result = overview(client, lab, test_settings)
    assert result["attempts_used"] == 0 and result["submissions"] == []
    assert result["score"] is None
