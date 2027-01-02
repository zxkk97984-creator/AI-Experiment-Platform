"""Stage 2 audit regressions: strict stage locking, python check evidence, idempotency, fencing."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import CourseOffering, ExperimentRecord
from app.models.kernel_exec import KernelExecution
from app.models.lab import LabRecord, LabRun, LabStageAttempt, LabStageFeedback, LabStageProgress
from app.schemas import ExperimentCellExecuteRequest
from app.schemas.lab_progression import LabStageCheckRule
from app.schemas.lab_stage_requests import StageDecisionRequest
from app.services import lab_cell_checks
from app.services import lab_progression_service as progression
from app.services import lab_stage_check_service as stage_checks
from app.services.lab_processing import _run_python_stage_rule
from app.services.lab_queue import LeaseLost
from kernel_test_support import kernel_runtime
from test_lab_stage_api import (
    FakeKernelManager,
    error_code,
    finish_stage,
    get_progression,
    headers,
    post_execute,
    record,
    record_revision,
    staged_case,
)

__all__ = ["staged_case"]


def test_p1_02_locked_stage_cannot_bypass_via_historical_execution(
    client, staged_case, db_session_factory, test_settings
):
    row = record(client, staged_case, test_settings)
    # Pass stage-1 so a historical succeeded execution exists for c1
    finish_stage(client, staged_case, db_session_factory, test_settings, row["id"], "stage-1")
    # Now mutate c1 so stage-1 becomes stale (stage-2 is locked again)
    rev = record_revision(db_session_factory, row["id"])
    save = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": rev, "cells": {"c1": "result = 0"}},
    )
    assert save.status_code == 200, save.text
    prog = get_progression(client, row["id"], staged_case.student, test_settings)
    stage2 = next(s for s in prog["stages"] if s["id"] == "stage-2")
    assert stage2["status"] == "locked"

    fake = FakeKernelManager()
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        blocked = post_execute(
            client, row["id"], "c2", "score = 0.62",
            record_revision(db_session_factory, row["id"]),
            staged_case.student, test_settings,
        )
    assert blocked.status_code == 403, blocked.text
    assert error_code(blocked) == "STAGE_LOCKED"


def test_p1_03_python_rule_rejects_failed_or_truncated_evidence():
    rule = LabStageCheckRule(
        id="py-rule", stage_id="stage-1", cell_id="c1", kind="python",
        variable="", required=True, script="pass",
        message_pass="ok", message_fail="fail",
    )
    failed_ev = {"status": "failed", "truncated": False, "observations": []}
    res_failed = lab_cell_checks.judge_stage_rule(rule, failed_ev, python_result={"passed": True})
    assert res_failed["status"] == lab_cell_checks.CHECK_UNAVAILABLE

    trunc_ev = {"status": "succeeded", "truncated": True, "observations": []}
    res_trunc = lab_cell_checks.judge_stage_rule(rule, trunc_ev, python_result={"passed": True})
    assert res_trunc["status"] == lab_cell_checks.CHECK_UNAVAILABLE

    ok_ev = {"status": "succeeded", "truncated": False, "observations": []}
    res_ok = lab_cell_checks.judge_stage_rule(rule, ok_ev, python_result={"passed": True})
    assert res_ok["status"] == lab_cell_checks.CHECK_PASSED

    # _run_python_stage_rule must short-circuit before spawning sandbox on failed/truncated evidence
    out = _run_python_stage_rule(
        None, SimpleNamespace(id=1),
        {"image_ref": "img", "stage_id": "stage-1", "evidence": failed_ev},
        rule, SimpleNamespace(), SimpleNamespace(), lambda _: None,
    )
    assert out == {"error": "evidence unavailable"}


def test_p2_01_markdown_edit_does_not_invalidate_stage_digest():
    identity = {"schema": 1}
    stage = SimpleNamespace(id="stage-1", cell_ids=["m1", "c1"])
    cells_a = [
        {"id": "m1", "type": "markdown", "source": "分析初稿"},
        {"id": "c1", "type": "code", "source": "x = 1"},
    ]
    cells_b = [
        {"id": "m1", "type": "markdown", "source": "修改后的分析报告"},
        {"id": "c1", "type": "code", "source": "x = 1"},
    ]
    cells_c = [
        {"id": "m1", "type": "markdown", "source": "修改后的分析报告"},
        {"id": "c1", "type": "code", "source": "x = 2"},
    ]
    d_a = progression._stage_digest(identity, cells_a, stage, "c1")
    d_b = progression._stage_digest(identity, cells_b, stage, "c1")
    d_c = progression._stage_digest(identity, cells_c, stage, "c1")
    assert d_a == d_b
    assert d_a != d_c


def test_p2_02_execute_cell_idempotent_replay_and_empty_request_id(
    client, staged_case, db_session_factory, test_settings
):
    req = ExperimentCellExecuteRequest(code="x = 1", client_request_id="   ")
    assert req.client_request_id is None

    row = record(client, staged_case, test_settings)
    fake = FakeKernelManager()
    req_id = str(uuid4())
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        first = client.post(
            f"/api/v1/experiments/records/{row['id']}/cells/c1/execute",
            headers=headers(staged_case.student, test_settings),
            json={"code": "result = 150", "client_request_id": req_id},
        )
        assert first.status_code == 202, first.text
        # Replay while active must return 202 with same execution_id (not 409 NOTEBOOK_OPERATION_ACTIVE)
        second = client.post(
            f"/api/v1/experiments/records/{row['id']}/cells/c1/execute",
            headers=headers(staged_case.student, test_settings),
            json={"code": "result = 150", "client_request_id": req_id},
        )
        assert second.status_code == 202, second.text
        assert second.json()["execution_id"] == first.json()["execution_id"]


def test_p2_03_queued_stage_check_blocks_edit_while_valid(
    client, staged_case, db_session_factory, test_settings
):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings, row["id"], "stage-1")
    with db_session_factory() as db:
        run = LabRun(
            owner_id=staged_case.student.id, kind="stage_check", status="queued",
            record_id=row["id"], assessment_id=staged_case.assessment_id,
            request_key=f"manual-active-{uuid4().hex}", snapshot={"stage_id": "stage-1"},
        )
        db.add(run)
        db.commit()
        assert progression.active_operation(db, row["id"])["kind"] == "stage_check"


def test_p2_04_restart_kernel_bumps_kernel_generation(
    client, staged_case, db_session_factory, test_settings
):
    row = record(client, staged_case, test_settings)
    with db_session_factory() as db:
        before = int(db.get(LabRecord, row["id"]).kernel_generation or 0)
    fake = FakeKernelManager()
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        res = client.post(
            f"/api/v1/experiments/records/{row['id']}/restart",
            headers=headers(staged_case.student, test_settings),
        )
    assert res.status_code == 200, res.text
    with db_session_factory() as db:
        after = int(db.get(LabRecord, row["id"]).kernel_generation or 0)
    assert after == before + 1


def test_p2_05_and_p2_06_feedback_repeat_pass_and_lease_fencing(
    client, staged_case, db_session_factory, test_settings
):
    row = record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        # Enable feedback on progression context
        ctx.progression.feedback.enabled = True
        digest = ctx.digests["stage-1"]
        a1 = LabStageAttempt(
            record_id=exp.id, assessment_id=ctx.assessment.id, stage_id="stage-1",
            source="auto", status="passed", input_digest=digest, result={},
        )
        a2 = LabStageAttempt(
            record_id=exp.id, assessment_id=ctx.assessment.id, stage_id="stage-1",
            source="manual", status="passed", input_digest=digest, result={},
        )
        db.add_all([a1, a2])
        db.flush()
        ai_settings = SimpleNamespace(ai_ready=True)
        stage_checks._maybe_enqueue_feedback(db, exp, ctx, "stage-1", a1, ai_settings)
        stage_checks._maybe_enqueue_feedback(db, exp, ctx, "stage-1", a2, ai_settings)
        db.commit()
        runs = db.scalars(select(LabRun).where(
            LabRun.record_id == exp.id, LabRun.kind == "stage_feedback",
        )).all()
        assert len(runs) == 1
        assert db.scalar(select(LabStageFeedback).where(
            LabStageFeedback.record_id == exp.id, LabStageFeedback.stage_id == "stage-1",
        )).run_id == runs[0].id

    # P2-06: finish_run returning False must roll back progress writes and raise LeaseLost
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        attempt = LabStageAttempt(
            record_id=exp.id, assessment_id=ctx.assessment.id, stage_id="stage-1",
            source="auto", status="pending", input_digest=ctx.digests["stage-1"], result={},
        )
        db.add(attempt)
        db.flush()
        run = LabRun(
            owner_id=staged_case.student.id, kind="stage_check", status="running",
            record_id=exp.id, assessment_id=ctx.assessment.id,
            lease_token="tok-1", request_key=f"lease-test-{uuid4().hex}",
            snapshot={"stage_id": "stage-1", "attempt_id": attempt.id},
        )
        db.add(run)
        db.commit()
        work = {
            "run_id": run.id, "lease_token": "tok-1", "attempt_id": attempt.id,
            "record_id": exp.id, "stage_id": "stage-1", "evidence": {},
        }
        with patch("app.services.lab_queue.finish_run", return_value=False):
            with pytest.raises(LeaseLost):
                stage_checks.complete_work(
                    db, work, {"checks": [], "summary": {}, "stage_status": "passed"}, settings=test_settings,
                )
        # Progress must NOT be committed as passed
        prog_row = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == exp.id, LabStageProgress.stage_id == "stage-1",
        ))
        assert prog_row is None or prog_row.status != "passed"


def test_p2_07_and_p2_08_teacher_decision_readonly_revoke_and_digest_check(
    client, staged_case, db_session_factory, test_settings
):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings, row["id"], "stage-1")
    finish_stage(client, staged_case, db_session_factory, test_settings, row["id"], "stage-2")

    # Confirm stage-1 (already passed programmatically), then revoke: stage-1 stays passed, stage-2 stays passed!
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        binding = db.get(LabRecord, row["id"])
        confirm = StageDecisionRequest(
            client_request_id=uuid4(), action="confirm", reason="人工复核确认",
            expected_record_revision=exp.record_revision,
            expected_progression_revision=binding.progression_revision,
        )
        res_c = stage_checks.teacher_decision(db, exp, staged_case.teacher, "stage-1", confirm)
        assert res_c["progress_status"] == "teacher_confirmed"

        # P2-08: apply_stage_attempt with a NEW digest must drop teacher_confirmed -> passed
        ctx = progression.load_context(db, exp)
        new_attempt = LabStageAttempt(
            record_id=exp.id, assessment_id=ctx.assessment.id, stage_id="stage-1",
            source="auto", status="pending", input_digest="different-digest", result={},
        )
        db.add(new_attempt)
        db.flush()
        out = progression.apply_stage_attempt(
            db, exp, ctx, "stage-1", new_attempt,
            {"checks": [], "summary": {}, "stage_status": "passed"},
            input_digest="different-digest",
        )
        assert out["progress_status"] == "passed"
        db.rollback()

        # Re-read and revoke: since valid_pass exists for current digest, stage-1 stays passed & stage-2 NOT relocked
        exp = db.get(ExperimentRecord, row["id"])
        binding = db.get(LabRecord, row["id"])
        revoke = StageDecisionRequest(
            client_request_id=uuid4(), action="revoke", reason="撤销人工确认",
            expected_record_revision=exp.record_revision,
            expected_progression_revision=binding.progression_revision,
        )
        res_r = stage_checks.teacher_decision(db, exp, staged_case.teacher, "stage-1", revoke)
        assert res_r["progress_status"] == "passed"
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-2"].status == "passed"

        # P2-07: Archived offering must reject teacher decision with 409 OFFERING_READ_ONLY
        rec_rev = exp.record_revision
        prog_rev = binding.progression_revision
        offering = db.get(CourseOffering, exp.offering_id)
        offering.status = "archived"
        db.commit()

    blocked = client.post(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/decisions",
        headers=headers(staged_case.teacher, test_settings),
        json={
            "client_request_id": str(uuid4()),
            "action": "confirm",
            "reason": "归档后尝试确认",
            "expected_record_revision": rec_rev,
            "expected_progression_revision": prog_rev,
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert error_code(blocked) == "OFFERING_READ_ONLY"


def test_p2_28_run_lookup_finds_beyond_old_limit(
    client, staged_case, db_session_factory, test_settings
):
    row = record(client, staged_case, test_settings)
    with db_session_factory() as db:
        target = LabRun(
            owner_id=staged_case.student.id, kind="stage_check", status="succeeded",
            record_id=row["id"], assessment_id=staged_case.assessment_id,
            request_key="stage_check:1001", snapshot={"execution_id": 1001, "attempt_id": 2001},
        )
        db.add(target)
        db.flush()
        target_id = target.id
        # Insert 55 newer stage_check runs so target falls outside old limit(20)/limit(50)
        for i in range(55):
            db.add(LabRun(
                owner_id=staged_case.student.id, kind="stage_check", status="succeeded",
                record_id=row["id"], assessment_id=staged_case.assessment_id,
                request_key=f"stage_check:filler-{i}", snapshot={"execution_id": 9000 + i},
            ))
        db.commit()
        found_exec = stage_checks._run_for_execution(db, row["id"], 1001)
        found_att = stage_checks._run_for_attempt(db, 2001, record_id=row["id"])
        assert found_exec is not None and found_exec.id == target_id
        assert found_att is not None and found_att.id == target_id


def test_recovery_rejects_locked_target_and_isolates_optional_stages(
    client, staged_case, db_session_factory, test_settings
):
    """Issue #1: 锁定目标关（含必做与选做）不得启动恢复；多选做关恢复仅含必做前置与目标选做。"""
    import copy

    from app.models import NotebookTemplateVersion
    from app.models.lab import LabAssessment, LabRecovery
    from app.services import lab_recovery_service as recovery_svc
    from test_lab_stage_api import STAGED_CELLS

    row = record(client, staged_case, test_settings)
    auth = headers(staged_case.student, test_settings)
    before = get_progression(client, row["id"], staged_case.student, test_settings)

    # 1) stage-1 未通过时，锁定必做关 stage-2 与锁定选做关 stage-3 都必须被 403 STAGE_LOCKED 拒绝
    for locked_target in ("stage-2", "stage-3"):
        resp = client.post(
            f"/api/v1/labs/records/{row['id']}/recoveries",
            headers=auth,
            json={
                "client_request_id": str(uuid4()),
                "target_stage_id": locked_target,
                "force": True,
                "expected_record_revision": before["record_revision"],
                "expected_progression_revision": before["progression_revision"],
            },
        )
        assert resp.status_code == 403, resp.text
        assert error_code(resp) == "STAGE_LOCKED"

    with db_session_factory() as db:
        assert db.scalars(select(LabRecovery).where(LabRecovery.record_id == row["id"])).all() == []
        assert db.scalars(select(KernelExecution).where(KernelExecution.record_id == row["id"])).all() == []

    # 2) stage-1 与 stage-2 通过后，修改 stage-1 导致两者 stale（stage-2.unlocked=False）：
    #    对 stale 但前置未过的 stage-2，恢复与单格执行都必须被 403 STAGE_LOCKED 拒绝
    finish_stage(client, staged_case, db_session_factory, test_settings, row["id"], "stage-1")
    finish_stage(client, staged_case, db_session_factory, test_settings, row["id"], "stage-2")
    save = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=auth,
        json={"record_revision": record_revision(db_session_factory, row["id"]), "cells": {"c1": "result = 0"}},
    )
    assert save.status_code == 200, save.text
    after_edit = get_progression(client, row["id"], staged_case.student, test_settings)
    blocked_rec = client.post(
        f"/api/v1/labs/records/{row['id']}/recoveries",
        headers=auth,
        json={
            "client_request_id": str(uuid4()),
            "target_stage_id": "stage-2",
            "force": True,
            "expected_record_revision": after_edit["record_revision"],
            "expected_progression_revision": after_edit["progression_revision"],
        },
    )
    assert blocked_rec.status_code == 403, blocked_rec.text
    assert error_code(blocked_rec) == "STAGE_LOCKED"

    fake = FakeKernelManager()
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        blocked_exec = post_execute(
            client, row["id"], "c2", "score = 0.62",
            record_revision(db_session_factory, row["id"]),
            staged_case.student, test_settings,
        )
    assert blocked_exec.status_code == 403, blocked_exec.text
    assert error_code(blocked_exec) == "STAGE_LOCKED"

    # 3) 双选做关场景：全部必做关通过后，恢复第二个选做关 stage-4 仅包含必做关 + stage-4，不执行未选的 stage-3
    with db_session_factory() as db:
        ver = db.get(NotebookTemplateVersion, staged_case.version_id)
        cells = copy.deepcopy(STAGED_CELLS) + [
            {"id": "c4", "type": "code", "source": "extra = 42", "student_editable": True},
        ]
        ver.cells = cells
        ver.cell_order = [c["id"] for c in cells]
        assess = db.get(LabAssessment, staged_case.assessment_id)
        cfg = copy.deepcopy(assess.config)
        cfg["progression"]["stages"].append({
            "id": "stage-4", "title": "选做扩展二", "required": False,
            "cell_ids": ["c4"], "check_ids": ["k4"], "report_cell_ids": [],
        })
        cfg["progression"]["checks"].append({
            "id": "k4", "stage_id": "stage-4", "cell_id": "c4", "kind": "numeric_range",
            "variable": "extra", "minimum": 42, "maximum": 42,
            "message_pass": "ok", "message_fail": "fail",
        })
        assess.config = cfg
        exp = db.get(ExperimentRecord, row["id"])
        exp.cells_sources = {**(exp.cells_sources or {}), "c1": "result = 150", "c4": "extra = 42"}
        ctx = progression.load_context(db, exp)
        for sid in ("stage-1", "stage-2"):
            pr = progression.ensure_progress_row(db, exp, ctx, sid, status="available")
            pr.status = "passed"
            pr.input_digest = ctx.digests[sid]
        db.commit()

        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        states = progression.computed_states(db, exp, ctx)
        target, plan = recovery_svc.plan_recovery(ctx, states, "stage-4")
        assert target == "stage-4"
        assert [step["cell_id"] for step in plan] == ["c1", "c2", "c4"]


def test_recovery_stops_on_upstream_revoke_and_honors_cancel_after_succeeded_step(
    client, staged_case, db_session_factory, test_settings
):
    """Issue #1: 恢复期间前置关被撤销或已请求取消，当前步即使执行成功也不得推进到锁定下一步或标成功。"""
    from app.models.lab import LabRecovery
    from app.services.lab_recovery_service import scan_recoveries
    from kernel_test_support import drain_execution

    row = record(client, staged_case, test_settings)
    rid = row["id"]
    stu_auth = headers(staged_case.student, test_settings)
    tea_auth = headers(staged_case.teacher, test_settings)

    # 教师放行 stage-1，使 stage-2 合法解锁
    before = get_progression(client, rid, staged_case.student, test_settings)
    confirmed = client.post(
        f"/api/v1/labs/records/{rid}/stages/stage-1/decisions",
        headers=tea_auth,
        json={
            "client_request_id": str(uuid4()),
            "action": "confirm",
            "reason": "放行第一关",
            "expected_record_revision": before["record_revision"],
            "expected_progression_revision": before["progression_revision"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text

    # A) 发起 2 步合法恢复（stage-1 -> stage-2）；步骤 0 成功后，教师撤销 stage-1
    with db_session_factory() as db:
        db.get(LabRecord, rid).runtime_state = "restore_required"
        db.commit()
    prog = get_progression(client, rid, staged_case.student, test_settings)
    created = client.post(
        f"/api/v1/labs/records/{rid}/recoveries",
        headers=stu_auth,
        json={
            "client_request_id": str(uuid4()),
            "target_stage_id": "stage-2",
            "expected_record_revision": prog["record_revision"],
            "expected_progression_revision": prog["progression_revision"],
        },
    )
    assert created.status_code == 200, created.text
    rec_id = created.json()["id"]
    assert created.json()["total_cell_ids"] == 2
    with db_session_factory() as db:
        step0_exec = db.get(LabRecovery, rec_id).current_execution_id

    with kernel_runtime(FakeKernelManager(values_by_cell={"c1": {"result": 150}})):
        drain_execution(db_session_factory, test_settings, step0_exec)

    revoked = client.post(
        f"/api/v1/labs/records/{rid}/stages/stage-1/decisions",
        headers=tea_auth,
        json={
            "client_request_id": str(uuid4()),
            "action": "revoke",
            "reason": "撤销第一关放行",
            "expected_record_revision": record_revision(db_session_factory, rid),
            "expected_progression_revision": get_progression(
                client, rid, staged_case.student, test_settings
            )["progression_revision"],
        },
    )
    assert revoked.status_code == 200, revoked.text

    with db_session_factory() as db:
        assert scan_recoveries(db, test_settings) == 1
        rec_row = db.get(LabRecovery, rec_id)
        assert rec_row.status == "failed"
        assert rec_row.error_code == "STAGE_LOCKED"
        assert db.get(LabRecord, rid).runtime_state == "restore_required"
        c2_execs = db.scalars(select(KernelExecution).where(
            KernelExecution.record_id == rid, KernelExecution.cell_id == "c2",
        )).all()
        assert c2_execs == [], "前置撤销后恢复不得入队锁定关卡 c2"

    # B) 恢复步骤 0 运行期间学生请求取消，但步骤 0 抢先 succeeded：scan_recoveries 须置 cancelled
    prog2 = get_progression(client, rid, staged_case.student, test_settings)
    reconfirm = client.post(
        f"/api/v1/labs/records/{rid}/stages/stage-1/decisions",
        headers=tea_auth,
        json={
            "client_request_id": str(uuid4()),
            "action": "confirm",
            "reason": "重新放行",
            "expected_record_revision": prog2["record_revision"],
            "expected_progression_revision": prog2["progression_revision"],
        },
    )
    assert reconfirm.status_code == 200, reconfirm.text
    prog3 = get_progression(client, rid, staged_case.student, test_settings)
    created2 = client.post(
        f"/api/v1/labs/records/{rid}/recoveries",
        headers=stu_auth,
        json={
            "client_request_id": str(uuid4()),
            "target_stage_id": "stage-2",
            "expected_record_revision": prog3["record_revision"],
            "expected_progression_revision": prog3["progression_revision"],
        },
    )
    assert created2.status_code == 200, created2.text
    rec_id2 = created2.json()["id"]
    with db_session_factory() as db:
        r2 = db.get(LabRecovery, rec_id2)
        r2.cancel_requested = True
        step0_exec2 = r2.current_execution_id
        db.commit()
    with kernel_runtime(FakeKernelManager(values_by_cell={"c1": {"result": 150}})):
        drain_execution(db_session_factory, test_settings, step0_exec2)
    with db_session_factory() as db:
        assert scan_recoveries(db, test_settings) == 1
        r2 = db.get(LabRecovery, rec_id2)
        assert r2.status == "cancelled"
        assert r2.active_record_id is None
        assert db.get(LabRecord, rid).runtime_state == "restore_required"
        c2_execs = db.scalars(select(KernelExecution).where(
            KernelExecution.record_id == rid, KernelExecution.cell_id == "c2",
        )).all()
        assert c2_execs == [], "cancel_requested 已置位时不得推进到下一步 c2"


def test_stage_check_complete_work_rejects_stage_after_upstream_revoked(
    client, staged_case, db_session_factory, test_settings
):
    """Issue #1: stage-2 检查在途时教师撤销 stage-1，complete_work 必须标 superseded 且保持 stage-2 锁定。"""
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run
    from kernel_test_support import drain_execution

    row = record(client, staged_case, test_settings)
    rid = row["id"]
    tea_auth = headers(staged_case.teacher, test_settings)

    # 教师放行 stage-1，使 stage-2 解锁
    before = get_progression(client, rid, staged_case.student, test_settings)
    confirmed = client.post(
        f"/api/v1/labs/records/{rid}/stages/stage-1/decisions",
        headers=tea_auth,
        json={
            "client_request_id": str(uuid4()),
            "action": "confirm",
            "reason": "放行第一关",
            "expected_record_revision": before["record_revision"],
            "expected_progression_revision": before["progression_revision"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text

    # 学生运行 stage-2 触发格 c2（代码通过，stage_check 排队在途）
    fake = FakeKernelManager(values_by_cell={"c2": {"score": 0.62}})
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        accepted = post_execute(
            client, rid, "c2", "score = 0.62",
            record_revision(db_session_factory, rid),
            staged_case.student, test_settings,
        )
        assert accepted.status_code == 202, accepted.text
        c2_exec_id = accepted.json()["execution_id"]
        drain_execution(db_session_factory, test_settings, c2_exec_id)

    # 在 stage-2 的 stage_check 完成写回前，教师撤销 stage-1
    prog_before_revoke = get_progression(client, rid, staged_case.student, test_settings)
    revoked = client.post(
        f"/api/v1/labs/records/{rid}/stages/stage-1/decisions",
        headers=tea_auth,
        json={
            "client_request_id": str(uuid4()),
            "action": "revoke",
            "reason": "撤销第一关",
            "expected_record_revision": prog_before_revoke["record_revision"],
            "expected_progression_revision": prog_before_revoke["progression_revision"],
        },
    )
    assert revoked.status_code == 200, revoked.text

    # 驱动 lab_worker 认领并完成在途的 stage-2 检查
    with db_session_factory() as db:
        claimed = claim_run(db, test_settings)
        assert claimed is not None
    process_run(db_session_factory, *claimed, test_settings)

    after = get_progression(client, rid, staged_case.student, test_settings)
    stage2 = next(s for s in after["stages"] if s["id"] == "stage-2")
    assert stage2["status"] == "locked"
    with db_session_factory() as db:
        progress2 = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == rid, LabStageProgress.stage_id == "stage-2",
        ))
        assert progress2 is None or progress2.status != "passed"
        att = db.scalar(select(LabStageAttempt).where(
            LabStageAttempt.execution_id == c2_exec_id,
        ))
        assert att is not None and att.status == "superseded"


@pytest.mark.parametrize("terminal_outcome", ["failed", "timeout", "cancelled"])
def test_pre_enqueued_stage_check_discarded_on_non_succeeded_execution(
    client, staged_case, db_session_factory, test_settings, terminal_outcome
):
    """Issue #3: 触发执行 failed/timeout/cancelled 后，lab_worker 不得认领预入队检查也不得污染进度与操作锁。"""
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run
    from kernel_test_support import drain_execution

    row = record(client, staged_case, test_settings)
    rid = row["id"]
    stu_auth = headers(staged_case.student, test_settings)

    # 先产生一次真实的 failed 检查，确保有具体检查提示与 attempt_count=1
    finish_stage(
        client, staged_case, db_session_factory, test_settings,
        rid, "stage-1", values={"result": 100},
    )
    baseline_prog = get_progression(client, rid, staged_case.student, test_settings)
    stage1_before = next(s for s in baseline_prog["stages"] if s["id"] == "stage-1")
    assert stage1_before["status"] == "failed"
    assert stage1_before["attempt_count"] == 1
    assert stage1_before["checks"][0]["message"] == "请确认读取的是完整数据"
    prog_rev_before = baseline_prog["progression_revision"]
    with db_session_factory() as db:
        latest_before = db.scalar(select(LabStageProgress.latest_attempt_id).where(
            LabStageProgress.record_id == rid, LabStageProgress.stage_id == "stage-1",
        ))
        assert latest_before is not None

    # 再次运行触发格 c1，但执行结果非 succeeded（failed / timeout / cancelled）
    fake = FakeKernelManager(outcome=terminal_outcome)
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        accepted = post_execute(
            client, rid, "c1", "result = 150",
            record_revision(db_session_factory, rid),
            staged_case.student, test_settings,
        )
        assert accepted.status_code == 202, accepted.text
        exec_id = accepted.json()["execution_id"]
        if terminal_outcome == "cancelled":
            with db_session_factory() as db:
                ex = db.get(KernelExecution, exec_id)
                ex.status = "cancelled"
                db.commit()
        else:
            drain_execution(db_session_factory, test_settings, exec_id)

    # 真实 lab_worker 轮询：不得认领该预入队 stage_check，而应将其取消、attempt 标 superseded
    with db_session_factory() as db:
        claimed = claim_run(db, test_settings)
    if claimed is not None:
        process_run(db_session_factory, *claimed, test_settings)
    assert claimed is None, f"非 succeeded 执行({terminal_outcome})的预入队 stage_check 不应被认领"

    with db_session_factory() as db:
        run = stage_checks._run_for_execution(db, rid, exec_id)
        assert run is not None and run.status == "cancelled"
        att = db.scalar(select(LabStageAttempt).where(LabStageAttempt.execution_id == exec_id))
        assert att is not None and att.status == "superseded"
        progress = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == rid, LabStageProgress.stage_id == "stage-1",
        ))
        assert progress.status == "failed"
        assert progress.attempt_count == 1
        assert progress.latest_attempt_id == latest_before

    after_prog = get_progression(client, rid, staged_case.student, test_settings)
    assert after_prog["progression_revision"] == prog_rev_before
    assert after_prog["active_task"] is None
    assert after_prog["can_edit"] is True
    stage1_after = next(s for s in after_prog["stages"] if s["id"] == "stage-1")
    assert stage1_after["checks"][0]["message"] == "请确认读取的是完整数据"

    # 学生可立即编辑保存，不会遇到 409 NOTEBOOK_OPERATION_ACTIVE
    saved = client.put(
        f"/api/v1/experiments/records/{rid}/cells",
        headers=stu_auth,
        json={"record_revision": record_revision(db_session_factory, rid), "cells": {"c1": "result = 150"}},
    )
    assert saved.status_code == 200, saved.text


def test_complete_work_rejects_non_succeeded_trigger_execution_directly(
    client, staged_case, db_session_factory, test_settings
):
    """Issue #3 纵深防御：即使已认领的 stage_check 进入 complete_work，非 succeeded 触发执行也不得污染进度。"""
    from datetime import datetime, timedelta, timezone

    row = record(client, staged_case, test_settings)
    rid = row["id"]
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, rid)
        ctx = progression.load_context(db, exp)
        ex = KernelExecution(
            record_id=rid, cell_id="c1", stage_id="stage-1", code="1/0",
            status="failed", evidence={"status": "error", "observations": []},
        )
        db.add(ex)
        db.flush()
        att = LabStageAttempt(
            record_id=rid, assessment_id=ctx.assessment.id, stage_id="stage-1",
            execution_id=ex.id, source="auto", status="pending",
            input_digest=ctx.digests["stage-1"], result={},
        )
        db.add(att)
        db.flush()
        run = LabRun(
            owner_id=staged_case.student.id, kind="stage_check", status="running",
            record_id=rid, assessment_id=ctx.assessment.id, lease_token="tok-fail",
            lease_until=datetime.now(timezone.utc) + timedelta(minutes=2),
            request_key=f"stage_check:{ex.id}",
            snapshot={"stage_id": "stage-1", "attempt_id": att.id, "execution_id": ex.id},
        )
        db.add(run)
        db.commit()
        work = stage_checks.load_work(db, run.id)
        out = stage_checks.complete_work(
            db, work, {"checks": [], "summary": {}, "stage_status": "unavailable"},
            settings=test_settings,
        )
        assert out == {"stage_status": "superseded", "reason": "execution_not_succeeded"}
        assert db.get(LabRun, run.id).status == "cancelled"
        assert db.get(LabStageAttempt, att.id).status == "superseded"
        assert db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == rid, LabStageProgress.stage_id == "stage-1",
        )) is None
        assert db.get(LabRecord, rid).progression_revision == 0


def test_legitimate_multi_stage_recovery_completes_and_scan_ignores_locked_exec(
    client, staged_case, db_session_factory, test_settings
):
    """确认合法逐格恢复链路完整可用，且 scan_stage_checks 对锁定关的遗留成功执行只记 superseded。"""
    from app.models.lab import LabRecovery
    from app.services.lab_recovery_service import scan_recoveries
    from kernel_test_support import drain_execution
    from test_lab_stage_api import drain_stage_checks

    row = record(client, staged_case, test_settings)
    rid = row["id"]
    stu_auth = headers(staged_case.student, test_settings)

    # 1) 遗留的锁定关 stage-3 成功执行不应被 scan_stage_checks 创建检查任务或解锁
    with db_session_factory() as db:
        orphan = KernelExecution(
            record_id=rid, cell_id="c3", stage_id="stage-3", code="n_k = 9",
            status="succeeded",
            evidence={"status": "succeeded", "observations": [{"id": "k3", "kind": "numeric", "ok": True, "value": 9}]},
        )
        db.add(orphan)
        db.commit()
        orphan_id = orphan.id
    with db_session_factory() as db:
        assert stage_checks.scan_stage_checks(db, test_settings) == 0
        att = db.scalar(select(LabStageAttempt).where(LabStageAttempt.execution_id == orphan_id))
        assert att is not None and att.status == "superseded"
        assert stage_checks._run_for_execution(db, rid, orphan_id) is None

    # 2) 合法逐格恢复：先过 stage-1，再模拟内核丢失恢复到已解锁的 stage-2（2 步：c1 -> c2）
    finish_stage(client, staged_case, db_session_factory, test_settings, rid, "stage-1")
    with db_session_factory() as db:
        db.get(LabRecord, rid).runtime_state = "restore_required"
        db.commit()

    prog = get_progression(client, rid, staged_case.student, test_settings)
    created = client.post(
        f"/api/v1/labs/records/{rid}/recoveries",
        headers=stu_auth,
        json={
            "client_request_id": str(uuid4()),
            "target_stage_id": "stage-2",
            "expected_record_revision": prog["record_revision"],
            "expected_progression_revision": prog["progression_revision"],
        },
    )
    assert created.status_code == 200, created.text
    rec_id = created.json()["id"]
    assert created.json()["total_cell_ids"] == 2

    fake = FakeKernelManager(values_by_cell={"c1": {"result": 150}, "c2": {"score": 0.62}})
    for _step in range(2):
        with db_session_factory() as db:
            exec_id = db.get(LabRecovery, rec_id).current_execution_id
            assert exec_id is not None
        with kernel_runtime(fake):
            drain_execution(db_session_factory, test_settings, exec_id)
        with db_session_factory() as db:
            assert scan_recoveries(db, test_settings) == 1

    with db_session_factory() as db:
        rec_row = db.get(LabRecovery, rec_id)
        assert rec_row.status == "succeeded"
        assert db.get(LabRecord, rid).runtime_state == "ready"
        assert stage_checks.scan_stage_checks(db, test_settings) == 1

    drain_stage_checks(db_session_factory, test_settings)
    after = get_progression(client, rid, staged_case.student, test_settings)
    by_id = {s["id"]: s for s in after["stages"]}
    assert by_id["stage-1"]["status"] == "passed"
    assert by_id["stage-2"]["status"] == "passed"
    assert by_id["stage-3"]["status"] == "available"
    assert after["kernel_state"] == "ready"


def test_stale_downstream_blocks_save_and_legacy_check_but_preserves_unlocked_rerun_and_draft(
    client, staged_case, db_session_factory, test_settings
):
    """上游修改/撤销后，status=stale 且 unlocked=False 的下游拒绝保存与旧检查；已解锁 stale 仍可编辑重跑且保留未改草稿。"""
    import copy

    from app.models.lab import LabAssessment

    row = record(client, staged_case, test_settings)
    rid = row["id"]
    auth = headers(staged_case.student, test_settings)

    # 给 c2 增加一条旧 cell_checks 规则，验证旧检查入口确实在 STAGE_LOCKED 处被拦下而非进入 enqueue_cell_check
    with db_session_factory() as db:
        assess = db.get(LabAssessment, staged_case.assessment_id)
        cfg = copy.deepcopy(assess.config)
        cfg["cell_checks"] = [{"id": "legacy-c2", "cell_id": "c2", "kind": "stdout", "expected": ""}]
        assess.config = cfg
        db.commit()

    # 1) 依次通过 stage-1 与 stage-2
    finish_stage(client, staged_case, db_session_factory, test_settings, rid, "stage-1")
    finish_stage(client, staged_case, db_session_factory, test_settings, rid, "stage-2")

    # 2) 已通过后正常修改/重跑 stage-2（stage-1 仍有效，stage-2 为 stale 但 unlocked=True）必须放行
    edit_c2_ok = client.put(
        f"/api/v1/experiments/records/{rid}/cells",
        headers=auth,
        json={"record_revision": record_revision(db_session_factory, rid), "cells": {"c2": "score = 0.65"}},
    )
    assert edit_c2_ok.status_code == 200, edit_c2_ok.text
    prog_s2_stale = get_progression(client, rid, staged_case.student, test_settings)
    assert next(s for s in prog_s2_stale["stages"] if s["id"] == "stage-2")["status"] == "stale"

    edit_c2_again = client.put(
        f"/api/v1/experiments/records/{rid}/cells",
        headers=auth,
        json={"record_revision": record_revision(db_session_factory, rid), "cells": {"c2": "score = 0.62"}},
    )
    assert edit_c2_again.status_code == 200, edit_c2_again.text
    finish_stage(client, staged_case, db_session_factory, test_settings, rid, "stage-2")

    # 3) 修改上游 c1：stage-1 变 stale(unlocked=True)，stage-2 变 stale(unlocked=False)
    save_c1 = client.put(
        f"/api/v1/experiments/records/{rid}/cells",
        headers=auth,
        json={"record_revision": record_revision(db_session_factory, rid), "cells": {"c1": "result = 0"}},
    )
    assert save_c1.status_code == 200, save_c1.text

    # 3a) 携带未改动的 c2 草稿同时保存 c1 修改，仍应放行（不误伤未改动草稿）
    save_full_draft = client.put(
        f"/api/v1/experiments/records/{rid}/cells",
        headers=auth,
        json={
            "record_revision": record_revision(db_session_factory, rid),
            "cells": {"c1": "result = 10", "c2": "score = 0.62"},
        },
    )
    assert save_full_draft.status_code == 200, save_full_draft.text

    # 3b) 直接修改前置未通过的下游 c2 必须返回 403 STAGE_LOCKED
    rev_before_blocked = record_revision(db_session_factory, rid)
    blocked_save = client.put(
        f"/api/v1/experiments/records/{rid}/cells",
        headers=auth,
        json={"record_revision": rev_before_blocked, "cells": {"c2": "score = 0.99"}},
    )
    assert blocked_save.status_code == 403, blocked_save.text
    assert error_code(blocked_save) == "STAGE_LOCKED"
    assert record_revision(db_session_factory, rid) == rev_before_blocked

    # 3c) 旧单格检查入口 POST /labs/records/{id}/cells/c2/check 必须返回 403 STAGE_LOCKED
    blocked_legacy = client.post(
        f"/api/v1/labs/records/{rid}/cells/c2/check",
        headers=auth,
        json={
            "client_request_id": str(uuid4()),
            "expected_record_revision": rev_before_blocked,
            "all_cells": False,
        },
    )
    assert blocked_legacy.status_code == 403, blocked_legacy.text
    assert error_code(blocked_legacy) == "STAGE_LOCKED"

    # 3d) 已解锁且 stale 的 stage-1 携带未保存新代码直接执行仍可正常受理
    fake = FakeKernelManager(values_by_cell={"c1": {"result": 150}})
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        rerun_c1 = post_execute(
            client, rid, "c1", "result = 150",
            rev_before_blocked, staged_case.student, test_settings,
        )
    assert rerun_c1.status_code == 202, rerun_c1.text


def test_ensure_progress_row_locks_preserves_unflushed_and_complete_unavailable_observes_revoke(
    client, staged_case, db_session_factory, test_settings
):
    """ensure_progress_row/progress_rows(current=True) 使用 FOR UPDATE 且不覆盖未 flush 数据；complete_unavailable 锁记录并识别并发撤销。"""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import event

    row = record(client, staged_case, test_settings)
    rid = row["id"]

    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, rid)
        ctx = progression.load_context(db, exp)
        p1 = progression.ensure_progress_row(db, exp, ctx, "stage-1", status="passed")
        p1.status = "passed"
        p1.input_digest = ctx.digests["stage-1"]
        db.commit()

    # 1) ensure_progress_row 与 progress_rows(current=True) 须带 FOR UPDATE，且不得覆盖未 flush 的脏修改
    for_update_tables: list[str] = []

    def _capture_orm(execute_state):
        stmt = execute_state.statement
        if getattr(stmt, "_for_update_arg", None) is not None:
            for_update_tables.append(str(stmt))

    with db_session_factory() as db:
        event.listen(db, "do_orm_execute", _capture_orm)
        try:
            exp = db.get(ExperimentRecord, rid)
            ctx = progression.load_context(db, exp)
            dirty_row = progression.ensure_progress_row(db, exp, ctx, "stage-1")
            assert any("lab_stage_progress" in sql for sql in for_update_tables), (
                "ensure_progress_row 必须对 lab_stage_progress 执行 FOR UPDATE 当前读"
            )
            # 未 flush 修改（Session autoflush=False）不得被再次 ensure_progress_row 或 current=True 覆盖
            dirty_row.status = "failed"
            again = progression.ensure_progress_row(db, exp, ctx, "stage-1")
            assert again is dirty_row
            assert dirty_row.status == "failed"
            rows_cur = progression.progress_rows(db, rid, current=True)
            assert rows_cur["stage-1"] is dirty_row
            assert rows_cur["stage-1"].status == "failed"
            db.rollback()

            # 干净缓存行在另一会话更新后，ensure_progress_row 与 progress_rows(current=True) 均须刷新为最新提交值
            cached = progression.progress_rows(db, rid)["stage-1"]
            assert cached.status == "passed"
            with db_session_factory() as other:
                other_row = progression.progress_rows(other, rid)["stage-1"]
                other_row.status = "available"
                other.commit()
            refreshed = progression.ensure_progress_row(db, exp, ctx, "stage-1")
            assert refreshed.status == "available"
            # Release the first FOR UPDATE before the second writer commits.
            # Open a new read view so the next current read still has to refresh.
            db.commit()
            cached = progression.progress_rows(db, rid)["stage-1"]
            assert cached.status == "available"
            with db_session_factory() as other:
                other_row = progression.progress_rows(other, rid)["stage-1"]
                other_row.status = "passed"
                other.commit()
            assert progression.progress_rows(db, rid, current=True)["stage-1"].status == "passed"
        finally:
            event.remove(db, "do_orm_execute", _capture_orm)

    # 2) complete_unavailable 须锁 ExperimentRecord/LabRecord 并以 current=True 识别并发撤销
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, rid)
        ctx = progression.load_context(db, exp)
        attempt = LabStageAttempt(
            record_id=rid, assessment_id=ctx.assessment.id, stage_id="stage-2",
            source="auto", status="pending", input_digest=ctx.digests["stage-2"], result={},
        )
        db.add(attempt)
        db.flush()
        run = LabRun(
            owner_id=staged_case.student.id, kind="stage_check", status="running",
            record_id=rid, assessment_id=ctx.assessment.id, lease_token="tok-unavail",
            lease_until=datetime.now(timezone.utc) + timedelta(minutes=2),
            request_key=f"stage-unavail:{uuid4().hex}",
            snapshot={"stage_id": "stage-2", "attempt_id": attempt.id},
        )
        db.add(run)
        db.commit()
        run_id, attempt_id = run.id, attempt.id
        rev_before = db.get(LabRecord, rid).progression_revision

    locked_sql: list[str] = []

    def _capture_unavail(execute_state):
        stmt = execute_state.statement
        if getattr(stmt, "_for_update_arg", None) is not None:
            locked_sql.append(str(stmt))

    with db_session_factory() as db:
        event.listen(db, "do_orm_execute", _capture_unavail)
        try:
            # 模拟旧缓存：先在当前会话缓存 stage-1=passed
            assert progression.progress_rows(db, rid)["stage-1"].status == "passed"
            # 另一会话撤销 stage-1
            with db_session_factory() as teacher:
                teacher_p1 = progression.progress_rows(teacher, rid)["stage-1"]
                teacher_p1.status = "available"
                teacher.commit()
            stage_checks.complete_unavailable(
                db, run_id, "tok-unavail", reason="sandbox unavailable", settings=test_settings,
            )
        finally:
            event.remove(db, "do_orm_execute", _capture_unavail)

    assert any("experiment_records" in sql for sql in locked_sql), "complete_unavailable 须锁 ExperimentRecord"
    assert any("lab_records" in sql for sql in locked_sql), "complete_unavailable 须锁 LabRecord"
    assert any("lab_stage_progress" in sql for sql in locked_sql), "complete_unavailable 须当前读 LabStageProgress"
    with db_session_factory() as db:
        assert db.get(LabStageAttempt, attempt_id).status == "superseded"
        p2 = progression.progress_rows(db, rid).get("stage-2")
        assert p2 is None or p2.attempt_count == 0
        assert db.get(LabRecord, rid).progression_revision == rev_before
