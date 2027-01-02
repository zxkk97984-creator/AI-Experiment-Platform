"""A completed staged recovery must survive normal worker polling."""
from uuid import uuid4

from sqlalchemy import select

from app.models import ExperimentRecord, User
from app.models.kernel_exec import KernelExecution
from app.models.lab import LabRecord, LabRecovery
from app.services.lab_recovery_service import scan_recoveries
from app.services.lab_stage_check_service import StageCheckScanState, scan_runtime_state
from kernel_test_support import drain_execution, kernel_runtime
from lab_test_support import headers, record
from test_lab_stage_api import (
    FakeKernelManager, drain_stage_checks, finish_stage, get_progression, run_cell,
    staged_case,
)


__all__ = ["staged_case"]


class LostKernel(FakeKernelManager):
    def execute(self, *args, **kwargs):
        return dict(super().execute(*args, **kwargs), outcome="timeout", state_lost=True)


def test_recovered_kernel_stays_ready_until_a_new_loss(
        client, db_session_factory, test_settings, staged_case):
    factory = db_session_factory
    actor = staged_case.student
    rid = record(client, staged_case, test_settings)["id"]

    def progression():
        return get_progression(client, rid, actor, test_settings)

    def lose_state():
        execution = run_cell(client, factory, test_settings, rid, "c1", "result = 150",
                             actor, LostKernel())
        drain_stage_checks(factory, test_settings)
        with factory() as db:
            assert db.get(KernelExecution, execution).state_lost
            assert scan_runtime_state(db) == 1
        assert progression()["kernel_state"] == "needs_recovery"

    lose_state()
    before = progression()
    response = client.post(
        f"/api/v1/labs/records/{rid}/recoveries", headers=headers(actor, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": before["record_revision"],
              "expected_progression_revision": before["progression_revision"]},
    )
    assert response.status_code == 200, response.text
    recovery_id = response.json()["id"]
    with factory() as db:
        execution = db.get(LabRecovery, recovery_id).current_execution_id
    with kernel_runtime(FakeKernelManager(values_by_cell={"c1": {"result": 150}})):
        drain_execution(factory, test_settings, execution)
    with factory() as db:
        assert scan_recoveries(db, test_settings) == 1
        assert db.get(LabRecovery, recovery_id).status == "succeeded"
    assert progression()["kernel_state"] == "ready"
    for _ in range(2):
        with factory() as db:
            assert scan_runtime_state(db) == 0
        assert progression()["kernel_state"] == "ready"
    lose_state()


def test_older_kernel_generation_cannot_invalidate_newer_runtime(
        client, db_session_factory, test_settings, staged_case):
    rid = record(client, staged_case, test_settings)["id"]
    with db_session_factory() as db:
        binding = db.get(LabRecord, rid)
        binding.kernel_generation = 3
        binding.runtime_state = "ready"
        db.add(KernelExecution(record_id=rid, stage_id="stage-1", cell_id="c1", code="result = 150",
                               status="failed", state_lost=True, evidence={"kernel_generation": 2}))
        db.commit()
    with db_session_factory() as db:
        assert scan_runtime_state(db) == 0
        binding = db.get(LabRecord, rid)
        assert (binding.kernel_generation, binding.runtime_state) == (3, "ready")


def test_recovery_wakes_only_after_binding_each_step(
        client, db_session_factory, test_settings, staged_case, monkeypatch):
    rid = record(client, staged_case, test_settings)["id"]
    # 合法前提：先通过 stage-1 解锁 stage-2，再模拟内核状态丢失以构造 2 步恢复（c1 -> c2）。
    finish_stage(client, staged_case, db_session_factory, test_settings, rid, "stage-1")
    with db_session_factory() as db:
        db.get(LabRecord, rid).runtime_state = "restore_required"
        db.commit()
    seen = []

    def published(_settings, execution_id):
        with db_session_factory() as db:
            recovery = db.scalar(select(LabRecovery).where(LabRecovery.record_id == rid))
            seen.append((execution_id, recovery.current_execution_id, recovery.cursor.get("step_index")))

    monkeypatch.setattr("app.services.kernel_queue.publish_wakeup", published)
    auth = headers(staged_case.student, test_settings)
    before = get_progression(client, rid, staged_case.student, test_settings)
    payload = {"client_request_id": str(uuid4()), "target_stage_id": "stage-2",
               "expected_record_revision": before["record_revision"],
               "expected_progression_revision": before["progression_revision"]}
    url = f"/api/v1/labs/records/{rid}/recoveries"
    created = client.post(url, headers=auth, json=payload)
    assert created.status_code == 200, created.text
    assert created.json()["total_cell_ids"] == 2
    assert client.post(url, headers=auth, json=payload).json()["id"] == created.json()["id"]
    for step in range(2):
        assert len(seen) == step + 1
        execution_id, current, index = seen[step]
        assert (current, index) == (execution_id, step)
        if step:
            # 作答版本确实发生变化时，终态校验仍须拒绝过期结果。
            with db_session_factory() as db:
                db.get(ExperimentRecord, rid).record_revision += 1
                db.commit()
        with kernel_runtime(FakeKernelManager()):
            drain_execution(db_session_factory, test_settings, execution_id)
        with db_session_factory() as db:
            assert scan_recoveries(db, test_settings) == 1
    with db_session_factory() as db:
        recovery = db.get(LabRecovery, created.json()["id"])
        assert (recovery.status, recovery.error_code) == ("failed", "REVISION_CONFLICT")
        assert db.get(LabRecord, rid).runtime_state == "restore_required"


def test_ready_recovery_not_starved_by_twenty_waiting_students(
        db_session_factory, test_settings, staged_case):
    case = staged_case
    with db_session_factory() as db:
        for index in range(21):
            student = User(username=f"restore-{index}", real_name=f"Student {index}",
                           role="student", status="active", password_hash="test")
            row = ExperimentRecord(module_id=case.module_id, template_version_id=case.version_id,
                                   environment_version_id=case.environment_id, student=student)
            db.add(row)
            db.flush()
            db.add(LabRecord(record_id=row.id, assessment_id=case.assessment_id,
                             runtime_state="restore_required"))
            execution = KernelExecution(record_id=row.id, cell_id="c1", stage_id="stage-1",
                                        code="result = 150", status="queued" if index < 20 else "succeeded")
            db.add(execution)
            db.flush()
            recovery = LabRecovery(record_id=row.id, active_record_id=row.id,
                                   assessment_id=case.assessment_id, status="running",
                                   plan=[{"cell_id": "c1", "stage_id": "stage-1"}],
                                   current_execution_id=execution.id)
            db.add(recovery)
            db.flush()
            row.active_recovery_id = recovery.id
        db.commit()
    with db_session_factory() as db:
        assert scan_recoveries(db, test_settings) == 1
        assert db.get(LabRecovery, recovery.id).status == "succeeded"
        assert len(list(db.scalars(select(LabRecovery.id).where(LabRecovery.status == "running")))) == 20


def test_loss_pagination_commits_generation_without_state_change(
        client, db_session_factory, test_settings, staged_case):
    rid = record(client, staged_case, test_settings)["id"]
    with db_session_factory() as db:
        binding = db.get(LabRecord, rid)
        binding.runtime_state = "restore_required"
        binding.kernel_generation = 5
        for index in range(21):
            db.add(KernelExecution(record_id=rid, stage_id="stage-1", cell_id="c1", code="",
                                   status="timeout", state_lost=True,
                                   evidence={"kernel_generation": 2 if index < 20 else 6}))
        db.commit()
    cursor = StageCheckScanState()
    with db_session_factory() as db:
        assert scan_runtime_state(db, scan=cursor) == 0
        assert cursor.after_id > 0
        assert scan_runtime_state(db, scan=cursor) == 1
        assert cursor.high_water is None
    with db_session_factory() as db:
        assert db.get(LabRecord, rid).kernel_generation == 6

def test_late_timeout_is_not_lost_behind_a_newer_execution(
        client, db_session_factory, test_settings, staged_case):
    rid = record(client, staged_case, test_settings)["id"]
    other = record(client, staged_case, test_settings, staged_case.other_student)["id"]
    with db_session_factory() as db:
        first = KernelExecution(record_id=rid, stage_id="stage-1", cell_id="c1", code="", status="running")
        db.add(first)
        db.flush()
        db.add(KernelExecution(record_id=other, stage_id="stage-1", cell_id="c1", code="",
                               status="cancelled", state_lost=True))
        db.commit()
    cursor = StageCheckScanState()
    with db_session_factory() as db:
        assert scan_runtime_state(db, scan=cursor) == 1
        assert db.get(LabRecord, other).runtime_state == "restore_required"
        assert db.get(LabRecord, rid).runtime_state != "restore_required"
    with db_session_factory() as db:
        earlier = db.get(KernelExecution, first.id)
        earlier.status = "timeout"
        earlier.state_lost = True
        db.commit()
    with db_session_factory() as db:
        assert scan_runtime_state(db, scan=cursor) == 1
        assert db.get(LabRecord, rid).runtime_state == "restore_required"
        assert scan_runtime_state(db, scan=cursor) == 0
        assert cursor.after_id > first.id
