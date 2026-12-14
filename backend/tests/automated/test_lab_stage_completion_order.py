"""Two students finish offline recovery in reverse order on separate workers."""
from uuid import uuid4

from sqlalchemy import select

from app.models.lab import LabStageAttempt
from app.services.kernel_queue import claim_execution
from app.services.lab_recovery_service import scan_recoveries
from app.services.lab_stage_check_service import StageCheckScanState, scan_stage_checks
from app.worker.kernel_worker import process_execution
from kernel_test_support import kernel_runtime
from lab_test_support import headers, record
from test_lab_stage_api import FakeKernelManager, get_progression, staged_case

__all__ = ["staged_case"]


def test_late_recovery_gets_one_check_even_when_another_student_finishes_first(
        client, db_session_factory, test_settings, staged_case):
    claimed = []
    for actor in (staged_case.student, staged_case.other_student):
        rid = record(client, staged_case, test_settings, actor)["id"]
        before = get_progression(client, rid, actor, test_settings)
        created = client.post(
            f"/api/v1/labs/records/{rid}/recoveries", headers=headers(actor, test_settings),
            json={"client_request_id": str(uuid4()),
                  "expected_record_revision": before["record_revision"],
                  "expected_progression_revision": before["progression_revision"]},
        )
        assert created.status_code == 200, created.text
        with db_session_factory() as db:
            task = claim_execution(db, test_settings)
            assert task is not None
            claimed.append(task)
    cursor = StageCheckScanState()
    for eid, token in reversed(claimed):
        with kernel_runtime(FakeKernelManager(values_by_cell={"c1": {"result": 150}})):
            process_execution(db_session_factory, eid, token, test_settings)
        with db_session_factory() as db:
            assert scan_recoveries(db, test_settings) == 1
        with db_session_factory() as db:
            scan_stage_checks(db, test_settings, cursor)
    for _ in range(3):
        with db_session_factory() as db:
            scan_stage_checks(db, test_settings, cursor)
    with db_session_factory() as db:
        checked = list(db.scalars(select(LabStageAttempt.execution_id).where(
            LabStageAttempt.source == "auto").order_by(LabStageAttempt.execution_id)))
        assert checked == [eid for eid, _ in claimed]
