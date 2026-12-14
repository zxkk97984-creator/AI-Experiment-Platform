"""更正班级实验评分标准时，已打开但未正式提交的记录也需要随班切换。"""
import pytest

from app.models import ExperimentRecord, ExperimentSubmission, User
from app.models.lab import LabRecord, LabRegradeBatch, LabRun, LabSubmission
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from app.services.lab_grading import refresh_regrade_batch
from lab_test_support import complete, record, save
from test_lab_api import submit
from test_lab_cell_api import (
    _class_config, _complete_class_baseline, _published,
    cell_case,  # noqa: F401
)


def _publish(client, factory, settings, case, monkeypatch):
    endpoint, teacher, config = _class_config(client, case, settings)
    saved = client.put(endpoint, headers=teacher, json=config)
    assert saved.status_code == 200, saved.text
    _complete_class_baseline(client, factory, settings, endpoint, teacher, monkeypatch)
    response = client.post(endpoint + "/publish", headers=teacher)
    assert response.status_code == 200, response.text
    return endpoint, teacher, response.json()["id"]


def test_no_formal_history_switches_without_an_empty_regrade_batch(
    client, db_session_factory, test_settings, cell_case, monkeypatch,  # noqa: F811
):
    own = record(client, cell_case, test_settings)
    other = record(client, cell_case, test_settings, cell_case.other_student)
    revision = save(client, own["id"], own["record_revision"], cell_case.student, test_settings, "result=7")
    endpoint, teacher, target_id = _publish(client, db_session_factory, test_settings, cell_case, monkeypatch)
    first = submit(client, own["id"], revision, cell_case.student, test_settings)
    assert first.status_code == 201, first.text
    with db_session_factory() as db:
        release = db.query(OfferingExperiment).filter_by(offering_id=cell_case.offering_id).one()
        assert release.assessment_id == target_id and release.pending_assessment_id is None
        assert db.get(LabRecord, own["id"]).assessment_id == target_id
        assert db.get(LabSubmission, first.json()["id"]).assessment_id == target_id
        assert db.get(LabRecord, other["id"]).assessment_id == cell_case.assessment_id
        assert db.get(ExperimentRecord, own["id"]).cells_sources["code"] == "result=7"
        assert db.query(LabRegradeBatch).count() == 0
    state = client.get(endpoint, headers=teacher).json()
    assert state["assessment_id"] == target_id and state["pending_assessment_id"] is None


@pytest.mark.parametrize("failed", [False, True])
def test_only_successful_batch_switches_unsubmitted_classmates_together(
    client, db_session_factory, test_settings, cell_case, monkeypatch, failed,  # noqa: F811
):
    own = record(client, cell_case, test_settings)
    other = record(client, cell_case, test_settings, cell_case.other_student)
    with db_session_factory() as db:
        ident = _published(db, db.get(ExperimentRecord, own["id"]), cell_case.student, cell_case.assessment_id, 88)
        mate = User(username="class-mate", real_name="同班学生", role="student", status="active", password_hash="test")
        db.add(mate)
        db.flush()
        offering = db.get(CourseOffering, cell_case.offering_id)
        db.add(OfferingEnrollment(
            offering_id=offering.id, student_id=mate.id, status="active",
            active_scope_key=f"{offering.course_id}:{offering.academic_term_id}:{mate.id}",
        ))
        db.commit()
    opened = record(client, cell_case, test_settings, mate)
    endpoint, teacher, target_id = _publish(client, db_session_factory, test_settings, cell_case, monkeypatch)
    state = client.get(endpoint, headers=teacher).json()
    assert state["assessment_id"] == cell_case.assessment_id and state["pending_assessment_id"] == target_id
    blocked = submit(client, opened["id"], opened["record_revision"], mate, test_settings)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "ASSESSMENT_SWITCH_PENDING"
    response = client.post(
        endpoint + "/regrade", headers=teacher,
        json={"submission_ids": [ident], "reason": "修订本班评分标准"},
    )
    assert response.status_code == 202, response.text
    batch_id = response.json()["id"]
    with db_session_factory() as db:
        assert db.get(LabRecord, opened["id"]).assessment_id == cell_case.assessment_id
        assert db.get(ExperimentSubmission, ident).score == 88

    if failed:
        with db_session_factory() as db:
            state = db.get(LabSubmission, ident)
            db.get(LabRun, state.current_run_id).status = "failed"
            db.commit()
    else:
        complete(db_session_factory, ident, 93)
    with db_session_factory() as db:
        refresh_regrade_batch(db, batch_id)
        db.commit()
        if failed:
            release = db.query(OfferingExperiment).filter_by(offering_id=cell_case.offering_id).one()
            assert release.assessment_id == cell_case.assessment_id and release.pending_assessment_id == target_id
            assert db.get(LabRegradeBatch, batch_id).status == "needs_review"
            assert db.get(ExperimentSubmission, ident).score == 88
            assert db.get(LabRecord, opened["id"]).assessment_id == cell_case.assessment_id
            return
        assert db.get(LabRegradeBatch, batch_id).status == "succeeded"
        assert db.get(ExperimentSubmission, ident).score == 93
        assert db.get(LabRecord, own["id"]).assessment_id == target_id
        assert db.get(LabRecord, opened["id"]).assessment_id == target_id
        assert db.get(LabRecord, other["id"]).assessment_id == cell_case.assessment_id
    first = submit(client, opened["id"], opened["record_revision"], mate, test_settings)
    assert first.status_code == 201, first.text
    with db_session_factory() as db:
        assert db.get(LabSubmission, first.json()["id"]).assessment_id == target_id
