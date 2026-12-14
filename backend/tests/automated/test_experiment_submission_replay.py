"""实验提交重试：另一个会话可在本次鉴权读取之后先保存回执。"""
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.api.experiments import submit_record
from app.models import ExperimentRecord, ExperimentSubmission, LabRun, LabSubmission, User
from app.schemas import ExperimentSubmitRequest
from app.services.teaching_query_policy import install_request_scope
from lab_test_support import complete, headers, make_case, record


@pytest.mark.parametrize("lab,finished", [(False, False), (True, False), (True, True)])
def test_replay_after_another_request_commits_receipt(client, db_session_factory, test_settings, lab, finished):
    case = make_case(db_session_factory, test_settings, published=lab)
    row = record(client, case, test_settings)
    rid, revision = row["id"], row["record_revision"]
    body = {"client_request_id": str(uuid4()), "expected_record_revision": revision}
    url = f"/api/v1/experiments/records/{rid}/submit"
    auth = headers(case.student, test_settings)
    with db_session_factory() as db:
        # Keep the same authenticated student and an older read view in flight.
        actor = db.get(User, case.student.id)
        install_request_scope(db, actor)
        db.info["teaching_request_method"] = "POST"
        initial = db.get(ExperimentRecord, rid)
        assert initial.record_revision == revision
        first = client.post(url, json=body, headers=auth)
        assert first.status_code == 201, first.text
        if finished:
            complete(db_session_factory, first.json()["id"], 84)

        replay = submit_record(rid, ExperimentSubmitRequest(**body),
                               db=db, current_user=actor, settings=test_settings)
        assert replay.id == first.json()["id"]
        assert replay.attempt_number == 1
        assert replay.offering_id == case.offering_id
        assert replay.lab_enabled is lab
        assert replay.lab_status == ("succeeded" if finished else "queued" if lab else None)
        if finished:
            assert replay.score == 84
    # A new key may not silently replay a different request with an old revision.
    blocked = client.post(url, json={**body, "client_request_id": str(uuid4())}, headers=auth)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "RECORD_REVISION_CONFLICT"
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ExperimentSubmission)) == 1
        assert db.scalar(select(func.count()).select_from(LabSubmission)) == int(lab)
        assert db.scalar(select(func.count()).select_from(LabRun)) == int(lab)
        assert db.get(ExperimentRecord, rid).record_revision == revision + 1
