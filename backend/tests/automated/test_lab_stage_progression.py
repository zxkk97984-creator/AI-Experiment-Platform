"""分关学习服务层测试：摘要/失效/状态机/证据判定/恢复计划/提交快照。

执行边界之外的全部业务判断在这里用真实实现覆盖（规格 §3.4、§4.3、§5.1-5.5、§6.2、§7.1）。
"""
from __future__ import annotations

import copy

import pytest

from app.models import ExperimentRecord
from app.models.lab import LabRecord, LabRun, LabStageAttempt, LabStageProgress
from app.schemas.lab_progression import LabStageCheckRule
from app.services import lab_cell_checks
from app.services import lab_progression_service as progression
from app.services import lab_recovery_service as recovery
from app.services import lab_stage_check_service as stage_checks
from test_lab_stage_api import (
    CHECK_OPTIONAL,
    CHECK_PASS_1,
    CHECK_PASS_2,
    CHECKS,
    FakeKernelManager,
    STAGED_CELLS,
    drain_stage_checks,
    finish_stage,
    get_progression,
    record_revision,
    stage_by_id,
    staged_case,
)
from lab_test_support import record

__all__ = ["staged_case"]


def _load(factory, record_id: int):
    with factory() as db:
        exp = db.get(ExperimentRecord, record_id)
        ctx = progression.load_context(db, exp)
        return exp, ctx


def _staged_record(client, case, settings):
    return record(client, case, settings)


# ═══════════════════════════════════════════════════════════════
# 内容摘要与失效规则
# ═══════════════════════════════════════════════════════════════


def test_stage_digests_cover_prerequisite_prefix_and_config(client, staged_case,
                                                            db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    _, ctx = _load(db_session_factory, row["id"])
    assert set(ctx.digests) == {"stage-1", "stage-2", "stage-3"}
    assert len({ctx.digests[stage_id] for stage_id in ctx.digests}) == 3
    # 触发格派生：每关最后一个可执行代码格（report 是 Markdown，不触发检查）
    assert ctx.trigger_by_stage == {"stage-1": "c1", "stage-2": "c2", "stage-3": "c3"}
    # 修改第 1 关代码 → 第 1/2/3 关摘要全部变化；修改第 2 关只影响第 2 关之后
    changed_first = {cell["id"]: cell["source"] for cell in STAGED_CELLS}
    changed_first["c1"] = "result = 1"
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx_first = progression.load_context(db, exp, sources=changed_first,
                                             assessment=ctx.assessment)
    for stage_id, digest in ctx_first.digests.items():
        assert digest != ctx.digests[stage_id]
    changed_second = {cell["id"]: cell["source"] for cell in STAGED_CELLS}
    changed_second["c2"] = "score = 0.1"
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        new_ctx = progression.load_context(db, exp, sources=changed_second,
                                           assessment=ctx.assessment)
    assert new_ctx.digests["stage-1"] == ctx.digests["stage-1"]
    assert new_ctx.digests["stage-2"] != ctx.digests["stage-2"]
    assert new_ctx.digests["stage-3"] != ctx.digests["stage-3"]


def test_invalidate_for_sources_is_content_exact(client, staged_case,
                                                 db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        for stage_id in ("stage-1", "stage-2"):
            progress = progression.ensure_progress_row(db, exp, ctx, stage_id)
            progress.status = "passed"
            progress.input_digest = ctx.digests[stage_id]
        progression.bump_progression_revision(db, exp)
        db.commit()
        _, ctx = _load(db_session_factory, row["id"])
        sources = dict(exp.cells_sources or {})
        # 1) 相同内容保存：不失效、不递增
        info = progression.invalidate_for_sources(db, exp, ctx, sources, set())
        assert info["needs_revision_bump"] is False and info["invalidated"] == []
        db.commit()
        # 2) 修改第 1 关代码：第 1、2 关都失效
        merged = dict(sources, c1="result = 1")
        info = progression.invalidate_for_sources(db, exp, ctx, merged, {"c1"})
        assert info["needs_revision_bump"] is True
        assert set(info["invalidated"]) == {"stage-1", "stage-2"}
        db.commit()
        _, after = _load(db_session_factory, row["id"])
        states = progression.computed_states(db, exp, after)
        assert states["stage-1"].status == "stale"
        assert states["stage-2"].status in ("locked", "stale")


def test_markdown_answer_change_only_expires_feedback(client, staged_case,
                                                      db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        from app.models.lab import LabStageFeedback

        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        progress = progression.ensure_progress_row(db, exp, ctx, "stage-1")
        progress.status = "passed"
        progress.input_digest = ctx.digests["stage-1"]
        db.add(LabStageFeedback(record_id=row["id"], assessment_id=ctx.assessment.id,
                                stage_id="stage-1", status="ready",
                                input_digest=ctx.digests["stage-1"], is_current=True,
                                content="旧反馈"))
        db.commit()
        merged = dict(exp.cells_sources or {}, report="修改后的回答")
        info = progression.invalidate_for_sources(db, exp, ctx, merged, {"report"})
        assert info["needs_revision_bump"] is False
        assert info["invalidated"] == []
        db.commit()
        feedback = db.scalar(__import__("sqlalchemy").select(LabStageFeedback).where(
            LabStageFeedback.record_id == row["id"]))
        assert feedback.status == "stale" and feedback.is_current is False
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-1"].status == "passed"


# ═══════════════════════════════════════════════════════════════
# 观察声明与检查判定
# ═══════════════════════════════════════════════════════════════


def test_observation_declarations_only_for_trigger_cell(client, staged_case,
                                                        db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    _, ctx = _load(db_session_factory, row["id"])
    declarations = progression.observations_for_execution(ctx, "c1")
    assert declarations == [{"id": CHECK_PASS_1, "variable": "result", "kind": "numeric"}]
    # 其他关卡触发格声明各自关卡的观察；markdown 单元格不声明观察
    assert progression.observations_for_execution(ctx, "c2") == [
        {"id": CHECK_PASS_2, "variable": "score", "kind": "numeric"}]
    assert progression.observations_for_execution(ctx, "report") == []
    normalized = progression.validate_observations(declarations)
    assert normalized[0]["kind"] == "numeric"


def test_judge_stage_checks_covers_all_kinds():
    rule_base = dict(stage_id="stage-1", cell_id="c1", message_pass="通过",
                     message_fail="未通过")
    rules = [
        LabStageCheckRule(id="range", kind="numeric_range", variable="n", minimum=1, maximum=3,
                          **rule_base),
        LabStageCheckRule(id="close", kind="numeric_close", variable="x", expected_value=0.5,
                          tolerance=0.01, **rule_base),
        LabStageCheckRule(id="shape", kind="shape", variable="matrix", shape=[2, 3],
                          **rule_base),
        LabStageCheckRule(id="out", kind="stdout", stdout_mode="contains",
                          expected_output="done", **rule_base),
        LabStageCheckRule(id="table", kind="table", variable="frame",
                          table_columns=["a", "b"], minimum_rows=2,
                          expected_dtypes={"a": "float"}, **rule_base),
        LabStageCheckRule(id="labels", kind="array", variable="labels", array_kind="labels",
                          expected_length=3, expected_unique=3, **rule_base),
        LabStageCheckRule(id="plot", kind="plot", **rule_base),
        LabStageCheckRule(id="custom", kind="python", script="assert evidence", **rule_base),
    ]
    evidence = {
        "schema_version": 1, "status": "succeeded", "truncated": False,
        "stdout": "step 1\ndone\n",
        "observations": [
            {"id": "range", "kind": "numeric", "ok": True, "value": 2},
            {"id": "close", "kind": "numeric", "ok": True, "value": 0.5001},
            {"id": "shape", "kind": "shape", "ok": True, "value": {"shape": [2, 3]}},
            {"id": "table", "kind": "table", "ok": True,
             "value": {"columns": ["a", "b"], "rows": 3, "dtypes": ["float64", "object"]}},
            {"id": "labels", "kind": "array", "ok": True,
             "value": {"length": 3, "unique": ["0", "1", "2"], "unique_count": 3}},
            {"id": "plot", "kind": "plot", "ok": True,
             "value": {"present": True, "count": 1, "formats": ["image/png"]}},
        ],
    }
    result = lab_cell_checks.judge_stage_checks(
        rules, evidence, python_results={"custom": {"passed": True, "message": "ok"}})
    statuses = {check["id"]: check["status"] for check in result["checks"]}
    assert statuses == {rule.id: "passed" for rule in rules}
    assert result["stage_status"] == "passed"
    assert result["summary"]["required_total"] == 8
    # 未采集到观察 → 证据不足（不是学生未通过）
    broken = lab_cell_checks.judge_stage_checks(
        [rules[0]], {"status": "succeeded", "observations": []})
    assert broken["checks"][0]["status"] == "unavailable"
    assert broken["stage_status"] == "unavailable"
    # 观察失败 / 证据截断 → 证据不足
    failed_obs = lab_cell_checks.judge_stage_checks(
        [rules[0]], {"status": "succeeded", "truncated": True,
                     "observations": [{"id": "range", "kind": "numeric", "ok": False,
                                       "error": "boom"}]})
    assert failed_obs["stage_status"] == "unavailable"
    # 数值不达标 → failed，且学生消息使用规则自带的失败提示
    failed_value = lab_cell_checks.judge_stage_checks(
        [rules[0]], {"status": "succeeded",
                     "observations": [{"id": "range", "kind": "numeric", "ok": True,
                                       "value": 9}]})
    assert failed_value["stage_status"] == "failed"
    assert failed_value["checks"][0]["message"] == "未通过"
    # 私有脚本异常 → unavailable，不泄露脚本错误信息
    private = lab_cell_checks.judge_stage_checks(
        [rules[-1]], evidence, python_results={"custom": {"error": "RuntimeError: secret"}})
    assert private["stage_status"] == "unavailable"
    assert "secret" not in str(private)


def test_replayed_stdout_is_matched_to_the_configured_cell():
    rules = [
        LabStageCheckRule(id="out-1", stage_id="stage-1", cell_id="c1",
                          kind="stdout", expected_output="first"),
        LabStageCheckRule(id="out-2", stage_id="stage-1", cell_id="c2",
                          kind="stdout", expected_output="second"),
    ]
    evidence = lab_cell_checks.stage_evidence_from_training(rules, {
        "c1": {"completed": True, "stdout": "first\n"},
        "reference-c2": {"completed": True, "stdout": "second\n"},
    }, cell_id_overrides={"c2": "reference-c2"})

    assert lab_cell_checks.judge_stage_checks(rules, evidence)["stage_status"] == "passed"


def test_stdout_without_an_observation_is_unavailable_even_for_an_empty_expected_output():
    rule = LabStageCheckRule(id="out", stage_id="stage-1", cell_id="c1", kind="stdout")

    result = lab_cell_checks.judge_stage_checks([rule], {"status": "succeeded", "observations": []})

    assert result["stage_status"] == "unavailable"


def test_non_required_check_alone_controls_optional_stage(client, staged_case,
                                                          db_session_factory, test_settings):
    rule = LabStageCheckRule(id="opt-bonus", kind="numeric_range", variable="n",
                             minimum=0, maximum=1, required=False,
                             stage_id="stage-1", cell_id="c1",
                             message_pass="bonus", message_fail="no bonus")
    evidence = {"status": "succeeded",
                "observations": [{"id": "opt-bonus", "kind": "numeric", "ok": True, "value": 0.5}]}
    result = lab_cell_checks.judge_stage_checks([rule], evidence)
    assert result["checks"][0]["status"] == "passed"
    assert result["stage_status"] == "passed"
    # 选做关只配置非必过规则时：失败则不能计入选做通过（不影响必做解锁）
    failed = lab_cell_checks.judge_stage_checks(
        [rule], {"status": "succeeded",
                 "observations": [{"id": "opt-bonus", "kind": "numeric", "ok": True, "value": 9}]})
    assert failed["stage_status"] == "failed"


# ═══════════════════════════════════════════════════════════════
# 进度原子更新与解锁 / 失败回退
# ═══════════════════════════════════════════════════════════════


def _attempt(db, row, ctx, stage_id, *, source="auto", status="pending"):
    attempt = LabStageAttempt(record_id=row["id"], assessment_id=ctx.assessment.id,
                              stage_id=stage_id, source=source, status=status,
                              input_digest=ctx.digests[stage_id])
    db.add(attempt)
    db.flush()
    return attempt


def test_apply_stage_attempt_unlocks_and_failure_marks_downstream(client, staged_case,
                                                                  db_session_factory,
                                                                  test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        attempt = _attempt(db, row, ctx, "stage-1")
        judgement = {"stage_status": "passed",
                     "checks": [{"id": CHECK_PASS_1, "status": "passed", "message": "ok"}],
                     "summary": {"required_total": 1, "required_passed": 1}}
        outcome = progression.apply_stage_attempt(db, exp, ctx, "stage-1", attempt,
                                                  judgement, input_digest=ctx.digests["stage-1"])
        assert outcome["stage_status"] == "passed"
        db.commit()
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-1"].status == "passed"
        assert states["stage-2"].status == "available"
        assert states["stage-3"].status == "locked"
        revision = db.get(LabRecord, row["id"]).progression_revision
        # 第 2 关判定失败：本关 failed，已通过的下游（无）不变，版本继续递增
        ctx = progression.load_context(db, exp)
        attempt2 = _attempt(db, row, ctx, "stage-2")
        failed = progression.apply_stage_attempt(
            db, exp, ctx, "stage-2", attempt2,
            {"stage_status": "failed",
             "checks": [{"id": CHECK_PASS_2, "status": "failed", "message": "bad"}],
             "summary": {"required_total": 1, "required_failed": 1}},
            input_digest=ctx.digests["stage-2"])
        db.commit()
        assert failed["stage_status"] == "failed"
        assert db.get(LabRecord, row["id"]).progression_revision > revision
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-2"].status == "failed"
        assert states["stage-3"].status == "locked"


def test_unavailable_attempt_keeps_status(client, staged_case,
                                         db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        attempt = _attempt(db, row, ctx, "stage-1")
        progression.apply_stage_attempt(
            db, exp, ctx, "stage-1", attempt,
            {"stage_status": "unavailable", "checks": [], "summary": {}},
            input_digest=ctx.digests["stage-1"])
        db.commit()
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-1"].status == "available"
        assert states["stage-1"].attempt_count == 1


# ═══════════════════════════════════════════════════════════════
# 恢复计划 / 提交快照
# ═══════════════════════════════════════════════════════════════


def test_recovery_plan_targets_first_incomplete_stage(client, staged_case,
                                                      db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        states = progression.computed_states(db, exp, ctx)
        target, plan = recovery.plan_recovery(ctx, states)
        assert target == "stage-1"
        assert [step["cell_id"] for step in plan] == ["c1"]
        # 第 1 关通过后，恢复目标变为第 2 关，计划包含前置代码
        progress = progression.ensure_progress_row(db, exp, ctx, "stage-1", status="available")
        progress.status = "passed"
        progress.input_digest = ctx.digests["stage-1"]
        db.commit()
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        target, plan = recovery.plan_recovery(ctx, states)
        assert target == "stage-2"
        assert [step["cell_id"] for step in plan] == ["c1", "c2"]


def test_progression_snapshot_freezes_required_and_optional_lists(
        client, staged_case, db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        snapshot = progression.progression_snapshot(db, exp)
        assert [stage["id"] for stage in snapshot["stages"]] == ["stage-1", "stage-2", "stage-3"]
        assert snapshot["optional_stage_ids"] == []
        for stage_id in ("stage-1", "stage-2", "stage-3"):
            progress = progression.ensure_progress_row(db, exp, ctx, stage_id, status="available")
            progress.status = "passed"
            progress.input_digest = ctx.digests[stage_id]
        db.commit()
        snapshot = progression.progression_snapshot(db, exp)
        assert snapshot["optional_stage_ids"] == ["stage-3"]
        assert snapshot["bonus_criteria"][0]["id"] == "bonus-k"
        # 学生取消勾选选做 → 快照只保留必做
        snapshot = progression.progression_snapshot(db, exp, optional_stage_ids=[])
        assert snapshot["optional_stage_ids"] == []
        # 提交闸门：必做全部通过后允许提交
        gate = progression.assert_submit_allowed(db, exp)
        assert gate["enabled"] is True
        assert gate["passed_optional_stage_ids"] == ["stage-3"]


def test_submit_gate_blocks_when_required_stage_stale(client, staged_case,
                                                      db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        for stage_id in ("stage-1", "stage-2"):
            progress = progression.ensure_progress_row(db, exp, ctx, stage_id, status="available")
            progress.status = "stale"
        db.commit()
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as rejected:
            progression.assert_submit_allowed(db, exp)
        assert rejected.value.status_code == 409
        assert rejected.value.detail.get("code") == "REQUIRED_STAGES_INCOMPLETE"


def test_teacher_confirm_advances_downstream_and_revoke_relocks(
        client, staged_case, db_session_factory, test_settings):
    row = _staged_record(client, staged_case, test_settings)
    with db_session_factory() as db:
        from app.schemas.lab_stage_requests import StageDecisionRequest

        exp = db.get(ExperimentRecord, row["id"])
        ctx = progression.load_context(db, exp)
        user = staged_case.teacher
        confirm = StageDecisionRequest(
            client_request_id=__import__("uuid").uuid4(), action="confirm",
            reason="人工确认", expected_record_revision=exp.record_revision,
            expected_progression_revision=exp and db.get(LabRecord, row["id"]).progression_revision)
        result = stage_checks.teacher_decision(db, exp, user, "stage-1", confirm)
        assert result["progress_status"] == "teacher_confirmed"
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-2"].status == "available"
        revoke = StageDecisionRequest(
            client_request_id=__import__("uuid").uuid4(), action="revoke",
            reason="撤销放行", expected_record_revision=exp.record_revision,
            expected_progression_revision=db.get(LabRecord, row["id"]).progression_revision)
        result = stage_checks.teacher_decision(db, exp, user, "stage-1", revoke)
        assert result["progress_status"] == "available"
        states = progression.computed_states(db, exp, progression.load_context(db, exp))
        assert states["stage-2"].status == "locked"
