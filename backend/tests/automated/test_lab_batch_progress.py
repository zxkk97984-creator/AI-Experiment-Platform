"""Batch completion counts describe that batch, not the latest score action."""
import copy

import pytest
from sqlalchemy import select

from app.models import LabAssessment, LabRun, LabSubmission
from app.models.teaching import OfferingExperiment
from app.services.lab_grading import refresh_regrade_batch
from lab_test_support import complete, headers, make_case, record
from test_lab_api import submit


@pytest.mark.parametrize("succeeded", [True, False])
def test_batch_progress_survives_later_manual_review_or_regrade(
        client, db_session_factory, test_settings, succeeded):
    case = make_case(db_session_factory, test_settings)
    row = record(client, case, test_settings)
    submitted = submit(client, row["id"], row["record_revision"], case.student, test_settings)
    sid = submitted.json()["id"]
    complete(db_session_factory, sid, 85)
    teacher = headers(case.teacher, test_settings)
    with db_session_factory() as db:
        delivery = db.scalar(select(OfferingExperiment).where(
            OfferingExperiment.offering_id == case.offering_id))
        target = LabAssessment(
            owner_id=case.teacher.id, entry_key=f"module:{case.module_id}",
            version=2, status="published", config=copy.deepcopy(case.config),
            template_version_id=case.version_id,
        )
        db.add(target)
        db.flush()
        delivery.pending_assessment_id = target.id
        db.commit()
    endpoint = (f"/api/v1/offerings/{case.offering_id}/experiments/module/"
                f"{case.module_id}/assessment/regrade")
    payload = {"submission_ids": [sid], "reason": "统一按本班新标准复核"}
    response = client.post(endpoint, json=payload, headers=teacher)
    assert response.status_code == 202, response.text
    batch_id = response.json()["id"]
    url = f"/api/v1/labs/regrade-batches/{batch_id}"
    assert client.get(url, headers=teacher).json()["completed"] == 0
    if succeeded:
        complete(db_session_factory, sid, 90)
    else:
        with db_session_factory() as db:
            state = db.get(LabSubmission, sid)
            db.get(LabRun, state.current_run_id).status = "failed"
            db.commit()
    with db_session_factory() as db:
        refresh_regrade_batch(db, batch_id)
        db.commit()
    summary = {"id": batch_id, "total": 1, "completed": int(succeeded),
               "status": "succeeded" if succeeded else "needs_review"}
    assert client.get(url, headers=teacher).json() == summary
    if succeeded:
        review = client.post(
            f"/api/v1/labs/submissions/{sid}/review", headers=teacher,
            json={"score": 0, "reason": "核对本次作答", "feedback": "以复核结果为准"},
        )
        assert review.status_code == 200, review.text
    else:
        # 同一考核版本、同一份提交，另一个批次成功不能算作首个批次完成。
        retry = client.post(endpoint, json=payload, headers=teacher)
        assert retry.status_code == 202, retry.text
        assert retry.json()["id"] != batch_id
        complete(db_session_factory, sid, 93)
        with db_session_factory() as db:
            refresh_regrade_batch(db, retry.json()["id"])
            db.commit()
        new_url = f"/api/v1/labs/regrade-batches/{retry.json()['id']}"
        assert client.get(new_url, headers=teacher).json()["completed"] == 1
    assert client.get(url, headers=teacher).json() == summary
    assert client.get(url, headers=headers(case.admin, test_settings)).json() == summary
