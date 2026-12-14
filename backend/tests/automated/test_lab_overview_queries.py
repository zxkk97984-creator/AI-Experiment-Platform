"""The overview keeps single-item projections without loading per-item snapshots."""
from datetime import datetime, timezone

from sqlalchemy import event

from app.models import (
    ExperimentSubmission, LabArtifact, LabAssessment, LabFile, LabGradeRevision, LabRecord, LabRun,
    LabSubmission, StorageObject,
)
from lab_test_support import headers, make_case, record


def _add_attempt(db, case, rid, number, count):
    sub = ExperimentSubmission(record_id=rid, attempt_number=number, score=number,
                               cells_snapshot={"code": f"trial {number}"})
    artifact = LabArtifact(owner_id=case.student.id, record_id=rid, status="ready",
                           assessment_id=case.assessment_id if number % 2 else None)
    obj = StorageObject(namespace="preview", object_key=f"record-{rid}-{number}",
                        size_bytes=number, status="active", sha256="b" * 64)
    db.add_all([sub, artifact, obj])
    db.flush()
    for i in reversed(range(count)):
        db.add(LabFile(artifact_id=artifact.id, object_id=obj.id,
                       path=f"item-{number}-{i:03}.txt", role="result"))
    run = LabRun(owner_id=case.student.id, kind="evaluate", status="succeeded",
                 assessment_id=case.assessment_id, record_id=rid, submission_id=sub.id,
                 logs=f"teacher log {number}", result={"score": number})
    db.add(run)
    db.flush()
    grade = LabGradeRevision(submission_id=sub.id, assessment_id=case.assessment_id,
                             run_id=run.id, source="automatic", total=number,
                             published_at=datetime.now(timezone.utc))
    db.add(grade)
    db.flush()
    db.add(LabGradeRevision(submission_id=sub.id, assessment_id=case.assessment_id,
                             source="manual", total=90))
    db.add(LabSubmission(submission_id=sub.id, assessment_id=case.assessment_id,
                         current_run_id=run.id, published_grade_id=grade.id,
                         submission_hash=f"{number:064x}"))
    db.get(LabRecord, rid).selected_submission_id = sub.id
    return sub.id


def test_overview_query_count_and_projection_parity(client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    rid = record(client, case, test_settings)["id"]
    other = record(client, case, test_settings, case.other_student)["id"]
    with db_session_factory() as db:
        _add_attempt(db, case, other, 1, 1)
        _add_attempt(db, case, rid, 1, 52)
        db.commit()

    def measure(actor, size):
        engine = db_session_factory.kw["bind"]
        statements = []

        def collect(conn, cursor, sql, parameters, context, many):
            if sql.lstrip().upper().startswith("SELECT"):
                statements.append(sql)

        auth = headers(actor, test_settings)
        event.listen(engine, "before_cursor_execute", collect)
        try:
            response = client.get(f"/api/v1/labs/records/{rid}/overview", headers=auth)
        finally:
            event.remove(engine, "before_cursor_execute", collect)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["attempts_used"] == size and body["score"] == size
        assert len(body["submissions"]) == len(body["artifacts"]) == size
        assert [s["attempt_number"] for s in body["submissions"]] == list(range(size, 0, -1))
        for sub in body["submissions"]:
            number = sub["attempt_number"]
            assert sub["record_id"] == rid
            assert sub["grade"]["total"] == number
            assert sub["history"] == [sub["grade"]]
            assert sub["run"]["logs"] == ("" if actor.role == "student" else f"teacher log {number}")
            assert sub["run"]["result"] == ({} if actor.role == "student" else {"score": number})
        for number, artifact in enumerate(reversed(body["artifacts"]), start=1):
            count = 52 if number == 1 else number % 3
            assert artifact["compatible"] == bool(number % 2)
            assert artifact["file_count"] == count
            assert artifact["files_truncated"] == (count > 50)
            assert [f["path"] for f in artifact["files"]] == [
                f"item-{number}-{i:03}.txt" for i in range(min(count, 50))]
            assert all(f["size_bytes"] == number for f in artifact["files"])
        newest = body["submissions"][0]
        detail = client.get(f"/api/v1/labs/submissions/{newest['id']}", headers=auth)
        assert detail.status_code == 200
        assert all(newest[key] == value for key, value in detail.json().items())
        sql = " ".join(statements).lower()
        assert all(field not in sql for field in (
            "experiment_submissions.cells_snapshot", "lab_artifacts.code_snapshot", "lab_runs.snapshot"))
        return len(statements)

    actors = (case.student, case.teacher)
    one = [measure(actor, 1) for actor in actors]
    with db_session_factory() as db:
        for number in range(2, 6):
            _add_attempt(db, case, rid, number, number % 3)
        db.commit()
    five = [measure(actor, 5) for actor in actors]
    print(f"overview SELECTs: {one} -> {five}")
    assert five == one


def test_overview_preserves_legacy_and_individual_assessment_versions(
        client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    rid = record(client, case, test_settings)["id"]
    with db_session_factory() as db:
        current = db.get(LabAssessment, case.assessment_id)
        other = LabAssessment(entry_key=current.entry_key, owner_id=case.teacher.id,
                              version=current.version + 1, config=current.config, status="published")
        sub = ExperimentSubmission(record_id=rid, attempt_number=1)
        db.add_all([other, sub])
        db.flush()
        second = ExperimentSubmission(record_id=rid, attempt_number=2)
        db.add(second)
        db.flush()
        db.add(LabSubmission(submission_id=second.id, assessment_id=other.id, review_requested=True,
                             review_reason="核对结果", quota_charged=False, submission_hash="e" * 64))
        db.commit()
        version_id = other.id
    for actor in (case.teacher, case.student):
        auth = headers(actor, test_settings)
        response = client.get(f"/api/v1/labs/records/{rid}/overview", headers=auth)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["assessment"]["id"] == case.assessment_id
        assert body["score"] is None and body["attempts_used"] == 0
        latest, legacy = body["submissions"]
        assert not legacy["enabled"] and legacy["attempt_number"] == 1
        assert latest["assessment"]["id"] == version_id
        assert latest["review_requested"] and latest["review_reason"] == "核对结果"
        assert latest["grade"] is None and latest["run"] is None and latest["history"] == []
