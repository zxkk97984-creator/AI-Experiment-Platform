"""Terminal infrastructure failures cannot refund earlier, published work."""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models import LabRun, LabSubmission
from app.services.lab_processing import process_run
from app.services.lab_queue import claim_run, recover_runs
from app.services.lab_runtime import RuntimeFailure
from lab_test_support import complete, headers, make_case, record


@pytest.mark.parametrize("failure", ["resource", "recovery", "processing"])
@pytest.mark.parametrize("published", [False, True])
def test_infrastructure_refunds_only_ungraded_attempts(
        client, db_session_factory, test_settings, monkeypatch, published, failure):
    case = make_case(db_session_factory, test_settings)
    row = record(client, case, test_settings)
    student = headers(case.student, test_settings)
    response = client.post(f"/api/v1/experiments/records/{row['id']}/submit", headers=student, json={
        "expected_record_revision": row["record_revision"], "client_request_id": str(uuid4()),
    })
    assert response.status_code == 201, response.text
    sid = response.json()["id"]
    if published:
        complete(db_session_factory, sid, 0)
        again = client.post(f"/api/v1/labs/submissions/{sid}/regrade",
                            headers=headers(case.teacher, test_settings),
                            json={"reason": "复核本次实验的结果"})
        assert again.status_code == 202, again.text

    settings = test_settings.model_copy(update={"lab_max_attempts": 1})
    with db_session_factory() as db:
        state = db.get(LabSubmission, sid)
        assert state.quota_charged
        previous = state.published_grade_id
        run_id = state.current_run_id
        if failure == "resource":
            small = settings.model_copy(update={"lab_total_cpus": 0.1})
            assert claim_run(db, small) is None
        else:
            claimed, token = claim_run(db, settings)
            assert claimed == run_id
            if failure == "recovery":
                run = db.get(LabRun, run_id)
                run.lease_until = db.scalar(select(func.now())) - timedelta(seconds=1)
                db.commit()
                monkeypatch.setattr("app.services.lab_runtime.stop_run_containers", lambda *_: True)
                assert recover_runs(db, settings) == 1
    if failure == "processing":
        def unavailable(**kwargs):
            raise RuntimeFailure("runner temporarily unavailable", "SANDBOX_UNAVAILABLE", infrastructure=True)

        monkeypatch.setattr("app.services.lab_processing.execute_training", unavailable)
        process_run(db_session_factory, run_id, token, settings)

    with db_session_factory() as db:
        failed = db.get(LabRun, run_id)
        assert failed.status == "failed", failed.error_code
        state = db.get(LabSubmission, sid)
        assert state.published_grade_id == previous
        assert state.quota_charged is published
    overview = client.get(f"/api/v1/labs/records/{row['id']}/overview", headers=student)
    assert overview.status_code == 200, overview.text
    assert overview.json()["attempts_used"] == int(published)
    assert overview.json()["score"] == (0 if published else None)

def test_resource_rejection_returns_lab_appeal_to_pending(client, db_session_factory, test_settings):
    from app.models import GradeAppeal
    from test_appeals_flow import API, REASON, _seed_lab_appeal_target

    target = _seed_lab_appeal_target(client, db_session_factory, test_settings)
    sid = target["submission_id"]
    appeal = client.post(API, headers=target["student_headers"], json={
        "target_kind": "lab_submission", "target_id": sid, "reason": REASON,
    })
    assert appeal.status_code == 201, appeal.text
    aid = appeal.json()["id"]
    regrade = client.post(f"{API}/{aid}/handle", headers=target["teacher_headers"],
                          json={"action": "regrade", "comment": "核对评测结果"})
    assert regrade.status_code == 200, regrade.text
    small = test_settings.model_copy(update={"lab_total_cpus": 0.1})
    with db_session_factory() as db:
        assert claim_run(db, small) is None
        run = db.get(LabRun, regrade.json()["regrade_run_id"])
        assert run.error_code == "RESOURCE_CONFIGURATION"
        current = db.get(GradeAppeal, aid)
        assert current.status == "pending"
        assert "重评未能发布" in current.handler_comment
        assert db.get(LabSubmission, sid).published_grade_id == target["published_grade_id"]
        assert db.get(LabSubmission, sid).quota_charged
