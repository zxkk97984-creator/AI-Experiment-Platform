"""Deduplicate graded notebook content, not requests or revision counters."""
from uuid import uuid4

import pytest

from app.models import ExperimentRecord, ExperimentSubmission, LabAssessment, LabRun, LabSubmission
from app.services.lab_assessment_service import digest, record_snapshot
from lab_test_support import complete, headers, make_case, record, save
from test_lab_stage_api import finish_stage, record_revision, staged_case  # noqa: F401


def post(client, case, settings, record_id, revision, *, key=None, **options):
    return client.post(
        f"/api/v1/experiments/records/{record_id}/submit",
        headers=headers(case.student, settings),
        json={"client_request_id": key or str(uuid4()), "expected_record_revision": revision, **options},
    )


def assert_duplicate(response):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "LAB_IDENTICAL_SUBMISSION"


@pytest.mark.parametrize("legacy", [False, True])
def test_unchanged_submission_preserves_quota_revision_and_receipt(
    client, db_session_factory, test_settings, legacy,
):
    case = make_case(db_session_factory, test_settings)
    row = record(client, case, test_settings)
    record_id, revision = row["id"], row["record_revision"]
    # Model the pre-upgrade digest from its original, pre-enqueue snapshot.
    with db_session_factory() as db:
        assessment = db.get(LabAssessment, case.assessment_id)
        frozen = record_snapshot(db, db.get(ExperimentRecord, record_id))
        frozen["assessment_config"] = assessment.config
        old_hash = digest({"snapshot": frozen, "artifact": None, "assessment": assessment.config_hash})

    key = str(uuid4())
    response = post(client, case, test_settings, record_id, revision, key=key)
    assert response.status_code == 201, response.text
    first = response.json()["id"]
    run_id = complete(db_session_factory, first, 75)
    if legacy:
        with db_session_factory() as db:
            db.get(LabSubmission, first).submission_hash = old_hash
            db.commit()
        # Review clears current_run_id; the original evaluation remains the source
        # of the pre-upgrade revision, even after a teacher has adjusted the grade.
        review = client.post(
            f"/api/v1/labs/submissions/{first}/review",
            headers=headers(case.teacher, test_settings),
            json={"score": 76, "reason": "Checked analysis"},
        )
        assert review.status_code == 200, review.text

    replay = post(client, case, test_settings, record_id, revision, key=key)
    assert replay.status_code == 201 and replay.json()["id"] == first
    assert_duplicate(post(client, case, test_settings, record_id, revision + 1))
    with db_session_factory() as db:
        assert db.get(ExperimentRecord, record_id).record_revision == revision + 1
        assert db.get(LabRun, run_id).snapshot["record_revision"] == revision
        assert db.query(ExperimentSubmission).filter_by(record_id=record_id).count() == 1
        assert db.query(LabRun).filter_by(record_id=record_id, kind="evaluate").count() == 1
        if legacy:
            assert db.get(LabSubmission, first).submission_hash == old_hash

    # Changing the solution is valid. Reverting to an earlier charged solution is not.
    changed = save(client, record_id, revision + 1, case.student, test_settings, "print(2)")
    second = post(client, case, test_settings, record_id, changed)
    assert second.status_code == 201 and second.json()["attempt_number"] == 2
    complete(db_session_factory, second.json()["id"], 80)
    reverted = save(client, record_id, changed + 1, case.student, test_settings, "print(1)")
    assert_duplicate(post(client, case, test_settings, record_id, reverted))
    overview = client.get(
        f"/api/v1/labs/records/{record_id}/overview", headers=headers(case.student, test_settings),
    ).json()
    assert overview["attempts_used"] == 2 and overview["score"] == 80


def test_refunded_attempt_does_not_block_an_identical_replacement(client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    row = record(client, case, test_settings)
    record_id, revision = row["id"], row["record_revision"]
    first = post(client, case, test_settings, record_id, revision)
    assert first.status_code == 201
    with db_session_factory() as db:
        state = db.get(LabSubmission, first.json()["id"])
        db.get(LabRun, state.current_run_id).status = "failed"
        state.quota_charged = False
        db.commit()
    replacement = post(client, case, test_settings, record_id, revision + 1)
    assert replacement.status_code == 201 and replacement.json()["attempt_number"] == 2


def test_staged_duplicate_keeps_frozen_versions_but_changed_optional_scope_is_new(
    client, staged_case, db_session_factory, test_settings,  # noqa: F811
):
    case = staged_case
    record_id = record(client, case, test_settings)["id"]
    for stage in ("stage-1", "stage-2", "stage-3"):
        finish_stage(client, case, db_session_factory, test_settings, record_id, stage)
    revision = record_revision(db_session_factory, record_id)
    first = post(client, case, test_settings, record_id, revision, optional_stage_ids=[])
    assert first.status_code == 201, first.text
    run_id = complete(db_session_factory, first.json()["id"], 75)
    with db_session_factory() as db:
        snapshot = db.get(LabRun, run_id).snapshot
        assert snapshot["progression"]["record_revision"] == snapshot["record_revision"] == revision
    assert_duplicate(post(client, case, test_settings, record_id, revision + 1, optional_stage_ids=[]))
    second = post(client, case, test_settings, record_id, revision + 1, optional_stage_ids=["stage-3"])
    assert second.status_code == 201 and second.json()["attempt_number"] == 2
