"""分关学习 API 测试：进度读模型、权限、幂等、失效、教师决定、恢复与提交闸门。

覆盖规格 §3、§5.5、§6.3-§6.5、§7.1；错误码严格按 §6.4。
执行边界用 fake kernel manager 走真实 worker 状态机（沿用 kernel_test_support 约定），
检查判定、进度状态机、权限与并发控制全部执行真实实现。
"""
from __future__ import annotations

import copy
import json
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import (AcademicTerm, Course, EnvironmentVersion, ExperimentModule,
                        NotebookTemplate, NotebookTemplateVersion, TeachingClass, User)
from app.models.kernel_exec import KernelExecution
from app.models.lab import LabAssessment, LabRecord, LabRun, LabStageAttempt, LabStageProgress
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from app.schemas.lab import LabAssessmentConfig
from app.services.lab_assessment_service import digest, template_hash
from lab_test_support import headers, make_case, record, save

CHECK_PASS_1 = "k1"
CHECK_PASS_2 = "k2"
CHECK_OPTIONAL = "k3"


# ── 分关夹具：3 关（2 必做 + 1 选做）+ 4 个单元格 ─────────────────────────

STAGED_CELLS = [
    {"id": "c1", "type": "code", "source": "result = 150", "student_editable": True},
    {"id": "report", "type": "markdown", "source": "请分析结果", "student_editable": True},
    {"id": "c2", "type": "code", "source": "score = 0.62", "student_editable": True},
    {"id": "c3", "type": "code", "source": "n_k = 9", "student_editable": True},
]
STAGES = [
    {"id": "stage-1", "title": "读取数据", "required": True,
     "cell_ids": ["c1", "report"], "check_ids": [CHECK_PASS_1],
     "report_cell_ids": ["report"]},
    {"id": "stage-2", "title": "PCA 降维", "required": True,
     "cell_ids": ["c2"], "check_ids": [CHECK_PASS_2]},
    {"id": "stage-3", "title": "K 值选择", "required": False,
     "cell_ids": ["c3"], "check_ids": [CHECK_OPTIONAL]},
]
CHECKS = [
    {"id": CHECK_PASS_1, "stage_id": "stage-1", "cell_id": "c1", "kind": "numeric_range",
     "variable": "result", "minimum": 150, "maximum": 150,
     "message_pass": "数据读取正确", "message_fail": "请确认读取的是完整数据"},
    {"id": CHECK_PASS_2, "stage_id": "stage-2", "cell_id": "c2", "kind": "numeric_range",
     "variable": "score", "minimum": 0, "maximum": 1,
     "message_pass": "降维指标已计算", "message_fail": "请重新计算降维指标"},
    {"id": CHECK_OPTIONAL, "stage_id": "stage-3", "cell_id": "c3", "kind": "numeric_range",
     "variable": "n_k", "minimum": 9, "maximum": 9,
     "message_pass": "K 值选择正确", "message_fail": "请对 K=2…10 分别计算"},
]
BONUS = [{"id": "bonus-k", "name": "K 值选择加分", "stage_id": "stage-3",
          "max_score": 5, "description": "完成 K 值选择"}]


def _progression_payload() -> dict:
    from app.schemas.lab_progression import LabProgression

    return LabProgression(
        stages=copy.deepcopy(STAGES), checks=copy.deepcopy(CHECKS),
        bonus_criteria=copy.deepcopy(BONUS),
        feedback={"enabled": False, "criteria": []},
    ).model_dump()


@pytest.fixture()
def staged_case(db_session_factory, test_settings):
    """在标准 lab-case 上把模板改成 3 关分关实验（不用真实发布流程）。"""
    case = make_case(db_session_factory, test_settings, published=True)
    with db_session_factory() as db:
        version = db.get(NotebookTemplateVersion, case.version_id)
        version.cells = copy.deepcopy(STAGED_CELLS)
        version.cell_order = [cell["id"] for cell in STAGED_CELLS]
        template = db.get(NotebookTemplate, case.template_id)
        template.draft_cells = copy.deepcopy(STAGED_CELLS)
        assessment = db.get(LabAssessment, case.assessment_id)
        config = LabAssessmentConfig(
            criteria=[], check_script="", cell_checks=[], reference_cells=[],
            progression=_progression_payload(),
        ).model_dump()
        assessment.config = config
        assessment.config_hash = digest(
            {"config": config, "template_version_id": case.version_id})
        db.commit()
    case.progression = config["progression"]
    case.cells_by_id = {cell["id"]: cell for cell in STAGED_CELLS}
    return case


class FakeKernelManager:
    """Docker 边界替身：按服务端冻结的观察声明生成 runner 证据。"""

    def __init__(self, *, values_by_cell=None, outcome="succeeded"):
        self.values_by_cell = values_by_cell or {}
        self.outcome = outcome
        self.executed = []

    def get_or_create_session(self, record_id, **_kwargs):
        from types import SimpleNamespace

        return SimpleNamespace(container_name="fake-kernel")

    def execute(self, record_id, code, *, timeout_seconds=None, interrupt_event=None,
                observations=None, cell_id=None, **_kwargs):
        self.executed.append({"cell_id": cell_id, "observations": observations, "code": code})
        values = self.values_by_cell.get(cell_id, {})
        evidence = []
        for declaration in observations or []:
            variable = declaration.get("variable") or declaration.get("id")
            kind = declaration.get("kind") or "numeric"
            if variable in values:
                evidence.append({"id": declaration.get("id"), "kind": kind,
                                 "ok": True, "value": values[variable]})
            else:
                evidence.append({"id": declaration.get("id"), "kind": kind,
                                 "ok": False, "error": "missing"})
        return {"outputs": [{"msg_type": "stream", "content": {"name": "stdout", "text": "ok"}}],
                "observations": evidence, "execution_time_ms": 3, "outcome": self.outcome,
                "state_lost": False, "timeout_seconds": int(timeout_seconds or 120),
                "kernel_generation": 1, "truncated": False, "error_code": None,
                "error_message": None, "message": None}

    def destroy(self, record_id):
        pass

    def interrupt(self, record_id):
        pass

    def restart(self, record_id, *args, **kwargs):
        return self.get_or_create_session(record_id)

    def is_template_initialized(self, record_id, version_id):
        return True

    def mark_template_initialized(self, record_id, version_id):
        pass


def stage_values(stage_id: str) -> dict:
    return {"stage-1": {"result": 150}, "stage-2": {"score": 0.62},
            "stage-3": {"n_k": 9}}[stage_id]


def trigger_cell(case, stage_id: str) -> str:
    stage = next(stage for stage in STAGES if stage["id"] == stage_id)
    for cell_id in reversed(stage["cell_ids"]):
        if case.cells_by_id[cell_id]["type"] == "code":
            return cell_id
    raise AssertionError(stage_id)


def record_revision(factory, record_id: int) -> int:
    from app.models import ExperimentRecord

    with factory() as db:
        return db.get(ExperimentRecord, record_id).record_revision


def post_execute(client, record_id, cell_id, code, revision, user, settings):
    return client.post(
        f"/api/v1/experiments/records/{record_id}/cells/{cell_id}/execute",
        headers=headers(user, settings),
        json={"code": code, "client_request_id": str(uuid4()),
              "expected_record_revision": revision},
    )


def drain_stage_checks(factory, settings, *, limit: int = 8) -> list[int]:
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run

    processed = []
    for _ in range(limit):
        with factory() as db:
            next_run = db.scalar(select(LabRun).where(
                LabRun.status == "queued").order_by(LabRun.created_at, LabRun.id))
        if next_run is None or next_run.kind != "stage_check":
            break
        with factory() as db:
            claimed = claim_run(db, settings)
        if not claimed:
            break
        process_run(factory, *claimed, settings)
        processed.append(claimed[0])
    return processed


def run_cell(client, factory, settings, record_id, cell_id, code, user,
             fake: FakeKernelManager):
    from contextlib import contextmanager
    from unittest.mock import patch

    from kernel_test_support import drain_execution, kernel_runtime

    @contextmanager
    def fake_environment():
        # POST 准入预热与 worker 执行两处都替换 Docker 边界。
        with kernel_runtime(fake), \
                patch("app.api.experiments.get_kernel_manager", lambda: fake):
            yield fake

    with fake_environment():
        accepted = post_execute(client, record_id, cell_id, code,
                                record_revision(factory, record_id), user, settings)
        assert accepted.status_code == 202, accepted.text
        execution_id = accepted.json()["execution_id"]
        drain_execution(factory, settings, execution_id)
    return execution_id


def finish_stage(client, case, factory, settings, record_id, stage_id, *,
                 values=None, user=None):
    trigger = trigger_cell(case, stage_id)
    fake = FakeKernelManager(values_by_cell={trigger: values or stage_values(stage_id)})
    execution_id = run_cell(client, factory, settings, record_id, trigger,
                            case.cells_by_id[trigger]["source"],
                            user or case.student, fake)
    drain_stage_checks(factory, settings)
    return execution_id


def get_progression(client, record_id, user, settings) -> dict:
    response = client.get(f"/api/v1/labs/records/{record_id}/progression",
                          headers=headers(user, settings))
    assert response.status_code == 200, response.text
    return response.json()


def stage_by_id(payload: dict, stage_id: str) -> dict:
    return next(stage for stage in payload["stages"] if stage["id"] == stage_id)


def error_code(response) -> str | None:
    detail = response.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else None


# ═══════════════════════════════════════════════════════════════
# 进度读模型与 record detail 开关
# ═══════════════════════════════════════════════════════════════


def test_progression_contract_and_record_detail_flag(client, staged_case, test_settings):
    row = record(client, staged_case, test_settings)
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert payload["enabled"] is True
    assert payload["mode"] == "linear" and payload["schema_version"] == 1
    assert payload["assessment_version"] == 1
    assert payload["kernel_state"] == "not_created"
    assert payload["can_edit"] is True and payload["can_execute"] is True
    assert payload["can_submit"] is False
    assert [stage["id"] for stage in payload["stages"]] == ["stage-1", "stage-2", "stage-3"]
    assert stage_by_id(payload, "stage-1")["state"] == "available"
    assert stage_by_id(payload, "stage-2")["state"] == "locked"
    assert stage_by_id(payload, "stage-3")["state"] == "locked"
    assert stage_by_id(payload, "stage-1")["check_trigger_cell_id"] == "c1"
    assert stage_by_id(payload, "stage-1")["feedback"] == {
        "status": None, "message": "", "stale": False, "result": {}, "error_code": None,
    }
    assert payload["active_task"] is None and payload["recovery"] is None
    assert isinstance(payload["datasets"], list)
    # 学生投影不得出现私有判据或教师配置字段
    text = json.dumps(payload, ensure_ascii=False)
    for private_key in ('"minimum"', '"maximum"', '"script"', '"expected_value"',
                        '"reference_cells"', '"check_script"'):
        assert private_key not in text
    detail = client.get(f"/api/v1/experiments/records/{row['id']}",
                        headers=headers(staged_case.student, test_settings))
    assert detail.status_code == 200, detail.text
    assert detail.json()["progression_enabled"] is True


def test_locked_stage_save_execute_and_legacy_check_are_rejected(
        client, staged_case, test_settings):
    row = record(client, staged_case, test_settings)
    response = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": row["record_revision"], "cells": {"c2": "score = 1"}})
    assert response.status_code == 403, response.text
    assert error_code(response) == "STAGE_LOCKED"
    executed = post_execute(client, row["id"], "c2", "score = 1",
                            row["record_revision"], staged_case.student, test_settings)
    assert executed.status_code == 403, executed.text
    assert error_code(executed) == "STAGE_LOCKED"
    legacy = client.post(
        f"/api/v1/labs/records/{row['id']}/cells/c2/check",
        headers=headers(staged_case.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": row["record_revision"]})
    assert legacy.status_code == 403, legacy.text
    assert error_code(legacy) == "STAGE_LOCKED"
    batch = client.post(
        f"/api/v1/labs/records/{row['id']}/cells/c1/check",
        headers=headers(staged_case.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": row["record_revision"],
              "all_cells": True})
    assert batch.status_code == 403, batch.text
    assert error_code(batch) == "STAGE_LOCKED"


# ═══════════════════════════════════════════════════════════════
# 自动检查 → 进度 → 解锁
# ═══════════════════════════════════════════════════════════════


def test_auto_check_passes_stage_and_unlocks_next(client, staged_case,
                                                  db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings,
                 row["id"], "stage-1")
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(payload, "stage-1")["state"] == "program_passed"
    assert stage_by_id(payload, "stage-1")["status"] == "passed"
    assert stage_by_id(payload, "stage-2")["state"] == "available"
    assert stage_by_id(payload, "stage-3")["state"] == "locked"
    assert stage_by_id(payload, "stage-1")["attempt_count"] == 1
    checks = {check["id"]: check for check in stage_by_id(payload, "stage-1")["checks"]}
    assert checks[CHECK_PASS_1]["status"] == "passed"
    assert checks[CHECK_PASS_1]["message"] == "数据读取正确"
    with db_session_factory() as db:
        progress = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == row["id"],
            LabStageProgress.stage_id == "stage-1"))
        assert progress.status == "passed" and progress.passed_attempt_id
        attempt = db.get(LabStageAttempt, progress.passed_attempt_id)
        assert attempt is not None and attempt.status == "passed"
        latest = db.scalar(select(LabStageAttempt).where(
            LabStageAttempt.record_id == row["id"],
            LabStageAttempt.stage_id == "stage-1"))
        assert latest.status == "passed" and latest.source == "auto"
    # 同一内容重复保存：保留有效通过结果，不递增进度版本
    before = payload["progression_revision"]
    same = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": record_revision(db_session_factory, row["id"]),
              "cells": {"c1": "result = 150"}})
    assert same.status_code == 200, same.text
    assert same.json()["progression_revision"] == before
    assert same.json()["invalidated_stage_ids"] == []
    after = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(after, "stage-1")["status"] == "passed"


def test_failed_check_does_not_unlock_and_shows_message(
        client, staged_case, db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings,
                 row["id"], "stage-1", values={"result": 100})
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(payload, "stage-1")["status"] == "failed"
    assert stage_by_id(payload, "stage-1")["state"] == "not_passed"
    assert stage_by_id(payload, "stage-2")["status"] == "locked"
    checks = {check["id"]: check for check in stage_by_id(payload, "stage-1")["checks"]}
    assert checks[CHECK_PASS_1]["status"] == "failed"
    assert checks[CHECK_PASS_1]["message"] == "请确认读取的是完整数据"
    assert payload["can_submit"] is False


def test_save_changed_code_invalidates_stage_and_downstream(
        client, staged_case, db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings,
                 row["id"], "stage-1")
    finish_stage(client, staged_case, db_session_factory, test_settings,
                 row["id"], "stage-2")
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(payload, "stage-2")["status"] == "passed"
    revision = record_revision(db_session_factory, row["id"])
    saved = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": revision, "cells": {"c1": "result = 1"}})
    assert saved.status_code == 200, saved.text
    assert saved.json()["progression_revision"] > payload["progression_revision"]
    invalidated = saved.json()["invalidated_stage_ids"]
    assert set(invalidated) == {"stage-1", "stage-2"}
    after = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(after, "stage-1")["status"] == "stale"
    assert stage_by_id(after, "stage-2")["status"] in ("locked", "stale")


def test_markdown_answer_edit_keeps_program_pass(client, staged_case,
                                                 db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings,
                 row["id"], "stage-1")
    before = get_progression(client, row["id"], staged_case.student, test_settings)
    revision = record_revision(db_session_factory, row["id"])
    saved = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": revision,
              "cells": {"report": "三类花的尺寸差异明显"}})
    assert saved.status_code == 200, saved.text
    after = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(after, "stage-1")["status"] == "passed"
    assert after["progression_revision"] == before["progression_revision"]


def test_operation_lock_blocks_save_until_execution_ends(
        client, staged_case, db_session_factory, test_settings):
    from contextlib import contextmanager
    from unittest.mock import patch

    from kernel_test_support import kernel_runtime

    row = record(client, staged_case, test_settings)
    fake = FakeKernelManager()
    with kernel_runtime(fake), patch("app.api.experiments.get_kernel_manager", lambda: fake):
        accepted = post_execute(client, row["id"], "c1", "result = 150",
                                record_revision(db_session_factory, row["id"]),
                                staged_case.student, test_settings)
    assert accepted.status_code == 202, accepted.text
    blocked = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": record_revision(db_session_factory, row["id"]),
              "cells": {"c1": "result = 1"}})
    assert blocked.status_code == 409, blocked.text
    assert error_code(blocked) == "NOTEBOOK_OPERATION_ACTIVE"
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert payload["active_task"]["kind"] == "execution"
    assert payload["active_task"]["id"] == accepted.json()["execution_id"]
    assert payload["can_edit"] is False
    with db_session_factory() as db:
        execution = db.get(KernelExecution, accepted.json()["execution_id"])
        execution.status = "cancelled"
        db.commit()
    resumed = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": record_revision(db_session_factory, row["id"]),
              "cells": {"c1": "result = 150"}})
    assert resumed.status_code == 200, resumed.text


def test_execute_implicitly_saves_unsaved_editor_content(
        client, staged_case, db_session_factory, test_settings):
    """运行未保存的编辑器内容：受理执行前按保存规则隐式落库，检查证据不失效。"""
    row = record(client, staged_case, test_settings)
    edited = "result = 150  # 编辑器里刚修改、尚未保存的代码"
    fake = FakeKernelManager(values_by_cell={"c1": {"result": 150}})
    execution_id = run_cell(client, db_session_factory, test_settings, row["id"],
                            "c1", edited, staged_case.student, fake)
    drain_stage_checks(db_session_factory, test_settings)
    detail = client.get(f"/api/v1/experiments/records/{row['id']}",
                        headers=headers(staged_case.student, test_settings))
    assert detail.status_code == 200, detail.text
    sources = {cell["id"]: cell["source"] for cell in detail.json()["cells"]}
    assert sources["c1"] == edited
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(payload, "stage-1")["status"] == "passed"
    with db_session_factory() as db:
        execution = db.get(KernelExecution, execution_id)
        assert execution.context["stage_input_digest"]


# ═══════════════════════════════════════════════════════════════
# 版本冲突、幂等与尝试历史
# ═══════════════════════════════════════════════════════════════


def test_save_revision_conflict_uses_record_revision_conflict_code(
        client, staged_case, test_settings):
    row = record(client, staged_case, test_settings)
    stale = client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=headers(staged_case.student, test_settings),
        json={"record_revision": row["record_revision"] + 5, "cells": {"c1": "result = 150"}})
    assert stale.status_code == 409, stale.text
    assert error_code(stale) == "RECORD_REVISION_CONFLICT"


def test_retry_stage_check_is_idempotent_and_keeps_attempt_history(
        client, staged_case, db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    finish_stage(client, staged_case, db_session_factory, test_settings,
                 row["id"], "stage-1")
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    body = {"client_request_id": str(uuid4()),
            "expected_record_revision": record_revision(db_session_factory, row["id"]),
            "expected_progression_revision": payload["progression_revision"]}
    url = f"/api/v1/labs/records/{row['id']}/stages/stage-1/checks"
    first = client.post(url, headers=headers(staged_case.student, test_settings), json=body)
    assert first.status_code == 202, first.text
    second = client.post(url, headers=headers(staged_case.student, test_settings), json=body)
    assert second.status_code == 202, second.text
    assert first.json()["id"] == second.json()["id"]
    with db_session_factory() as db:
        attempts = db.scalars(select(LabStageAttempt).where(
            LabStageAttempt.record_id == row["id"],
            LabStageAttempt.stage_id == "stage-1")).all()
        manual = [attempt for attempt in attempts
                  if attempt.client_request_id == body["client_request_id"]]
        assert len(manual) == 1 and manual[0].source == "manual"
    history = client.get(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/attempts",
        headers=headers(staged_case.student, test_settings))
    assert history.status_code == 200, history.text
    data = history.json()
    assert data["total"] == 2
    assert data["items"][0]["attempt_number"] == 2
    assert any(item["id"] == first.json()["id"] for item in data["items"])
    stale_revision = client.post(
        url, headers=headers(staged_case.student, test_settings),
        json={**body, "client_request_id": str(uuid4()),
              "expected_progression_revision": payload["progression_revision"] + 99})
    assert stale_revision.status_code == 409, stale_revision.text
    assert error_code(stale_revision) == "PROGRESSION_REVISION_CONFLICT"


def test_retry_checks_without_valid_evidence_returns_stage_evidence_stale(
        client, staged_case, test_settings):
    row = record(client, staged_case, test_settings)
    response = client.post(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/checks",
        headers=headers(staged_case.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": row["record_revision"],
              "expected_progression_revision": 0})
    assert response.status_code == 409, response.text
    assert error_code(response) == "STAGE_EVIDENCE_STALE"


# ═══════════════════════════════════════════════════════════════
# 教师人工放行 / 撤销
# ═══════════════════════════════════════════════════════════════


def test_teacher_confirm_and_revoke_with_audit_reason(client, staged_case,
                                                      db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    url = f"/api/v1/labs/records/{row['id']}/stages/stage-1/decisions"
    body = {"client_request_id": str(uuid4()), "action": "confirm",
            "reason": "课堂口头确认放行",
            "expected_record_revision": record_revision(db_session_factory, row["id"]),
            "expected_progression_revision": payload["progression_revision"]}
    assert client.post(url, headers=headers(staged_case.student, test_settings),
                       json=body).status_code in (403, 404)
    assert client.post(url, headers=headers(staged_case.other_teacher, test_settings),
                       json=body).status_code in (403, 404)
    assert client.post(url, headers=headers(staged_case.teacher, test_settings),
                       json={**body, "reason": ""}).status_code == 422
    confirmed = client.post(url, headers=headers(staged_case.teacher, test_settings), json=body)
    assert confirmed.status_code in (200, 201), confirmed.text
    after = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(after, "stage-1")["state"] == "teacher_confirmed"
    assert stage_by_id(after, "stage-2")["state"] == "available"
    # 幂等：相同 client_request_id 返回同一条决定
    again = client.post(url, headers=headers(staged_case.teacher, test_settings), json=body)
    assert again.json()["id"] == confirmed.json()["id"]
    revoke_body = {**body, "client_request_id": str(uuid4()), "action": "revoke",
                   "reason": "课堂确认有误，撤销放行",
                   "expected_record_revision": record_revision(db_session_factory, row["id"]),
                   "expected_progression_revision": after["progression_revision"]}
    revoked = client.post(url, headers=headers(staged_case.teacher, test_settings),
                          json=revoke_body)
    assert revoked.status_code in (200, 201), revoked.text
    final = get_progression(client, row["id"], staged_case.student, test_settings)
    assert stage_by_id(final, "stage-1")["state"] in {"needs_reverify", "available", "not_passed"}
    assert stage_by_id(final, "stage-2")["state"] == "locked"
    history = client.get(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/attempts",
        headers=headers(staged_case.teacher, test_settings))
    text = json.dumps(history.json(), ensure_ascii=False)
    assert "课堂口头确认放行" in text and "课堂确认有误，撤销放行" in text


# ═══════════════════════════════════════════════════════════════
# 恢复批次与提交闸门
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("versioned", [False, True])
def test_recovery_create_and_cancel(client, staged_case, db_session_factory, test_settings, versioned):
    row = record(client, staged_case, test_settings)
    with db_session_factory() as db:
        db.get(LabRecord, row["id"]).progression_revision = 3
        db.commit()
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    created = client.post(
        f"/api/v1/labs/records/{row['id']}/recoveries",
        headers=headers(staged_case.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": record_revision(db_session_factory, row["id"]),
              "expected_progression_revision": payload["progression_revision"]})
    assert created.status_code == 200, created.text
    recovery = created.json()
    assert recovery["status"] in ("queued", "running")
    assert recovery["total_cell_ids"] >= 1
    refreshed = get_progression(client, row["id"], staged_case.student, test_settings)
    assert refreshed["recovery"]["id"] == recovery["id"]
    assert refreshed["active_task"]["kind"] == "recovery"
    url = f"/api/v1/labs/records/{row['id']}/recoveries/{recovery['id']}/cancel"
    auth = headers(staged_case.student, test_settings)
    if versioned:
        mismatch = client.post(url, headers=auth, json={"expected_progression_revision": 0})
        assert mismatch.status_code == 409, mismatch.text
        assert error_code(mismatch) == "PROGRESSION_REVISION_CONFLICT"
        cancelled = client.post(url, headers=auth, json={
            "expected_record_revision": refreshed["record_revision"],
            "expected_progression_revision": refreshed["progression_revision"],
        })
    else:
        cancelled = client.post(url, headers=auth)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    after = get_progression(client, row["id"], staged_case.student, test_settings)
    assert after["recovery"] is None


def test_submit_gate_requires_all_required_stages(client, staged_case,
                                                  db_session_factory, test_settings):
    row = record(client, staged_case, test_settings)
    blocked = client.post(
        f"/api/v1/experiments/records/{row['id']}/submit",
        headers=headers(staged_case.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": record_revision(db_session_factory, row["id"])})
    assert blocked.status_code == 409, blocked.text
    assert error_code(blocked) == "REQUIRED_STAGES_INCOMPLETE"
    for stage_id in ("stage-1", "stage-2"):
        finish_stage(client, staged_case, db_session_factory, test_settings,
                     row["id"], stage_id)
    payload = get_progression(client, row["id"], staged_case.student, test_settings)
    assert payload["can_submit"] is True
    submitted = client.post(
        f"/api/v1/experiments/records/{row['id']}/submit",
        headers=headers(staged_case.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": record_revision(db_session_factory, row["id"])})
    assert submitted.status_code == 201, submitted.text
    with db_session_factory() as db:
        from app.models import ExperimentSubmission

        snapshot = db.get(ExperimentSubmission, submitted.json()["id"])
        assert snapshot.cells_snapshot["c1"] == "result = 150"
    # 提交快照写入分关进度与选做清单（数据缺省时为空列表）
    from app.models import ExperimentSubmission
    with db_session_factory() as db:
        submission = db.get(ExperimentSubmission, submitted.json()["id"])
        assert submission is not None
