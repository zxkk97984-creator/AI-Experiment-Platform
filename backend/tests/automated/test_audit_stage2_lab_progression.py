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
from test_lab_stage_progression import staged_case  # noqa: F401
from test_lab_stage_api import (
    FakeKernelManager,
    error_code,
    finish_stage,
    get_progression,
    headers,
    post_execute,
    record,
    record_revision,
)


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
