"""发布清单、维护停写回退、三端验收脚本与证据追溯回归（专项 08）。"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from conftest import auth_header, create_user, login

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import generate_release_manifest as release_manifest  # noqa: E402
import verify_readiness_traceability as traceability  # noqa: E402
import verify_three_roles_acceptance as three_roles  # noqa: E402
from app.config import Settings  # noqa: E402
from app.models import (  # noqa: E402
    OpsBackupHeartbeat, OpsWorkerHeartbeat, Submission,
)

API = "/api/v1"


def test_release_evidence_uses_exact_instance_even_on_case_insensitive_mysql(db_session_factory, test_settings):
    settings = test_settings.model_copy(update={"instance_id": "campus-lab", "ai_enabled": False})
    with db_session_factory() as db:
        db.add(OpsWorkerHeartbeat(
            instance_id="Campus-Lab", role="judge", boot_id="other-boot", state="idle",
            app_version=settings.app_version, queues=["judge:queue", "judge:exam:queue", "judge:ai:queue"],
        ))
        db.add(OpsBackupHeartbeat(
            instance_id="Campus-Lab", batch_id="other-batch", kind="verify", status="ok",
            reported_at=datetime.now(timezone.utc),
        ))
        db.commit()
        report = release_manifest.generate_release_manifest(repo_root=ROOT, db=db, settings=settings)
    assert report["replicas"]["checked"]
    assert report["replicas"]["replicas"] == []
    assert report["backup"] == {}
    assert not report["ok"]


def test_release_manifest_collects_versions_queues_backups_and_replicas(
    client, db_session_factory, test_settings,
):
    settings = Settings(**{**test_settings.model_dump(), "ai_enabled": False,
                           "app_version": "1.0.0", "git_sha": "abc123", "instance_id": "inst-rel"})
    create_user(db_session_factory, "rel_admin", "admin")
    token, _ = login(client, "rel_admin")
    with db_session_factory() as db:
        # 仅创建 judge 角色心跳（队列与版本不一致）
        row = OpsWorkerHeartbeat(
            instance_id="inst-rel", role="judge", boot_id="boot-1", hostname="h", pid=1,
            app_version="0.9.0", git_sha="old", queues=["legacy:queue"], state="idle",
            active_tasks=0, heartbeat_at=datetime.now(timezone.utc).replace(tzinfo=None),
            detail={},
        )
        db.add(row)
        db.add(OpsBackupHeartbeat(
            instance_id="inst-rel", batch_id="rp-1", kind="verify", status="ok",
            recovery_point_id="rp-1", manifest_digest="a" * 64, summary={},
            reported_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))
        db.commit()
        manifest = release_manifest.generate_release_manifest(
            repo_root=ROOT, db=db, settings=settings, target_version="1.0.0",
        )
    assert manifest["target_version"] == "1.0.0"
    assert manifest["database"]["single_head"] is True
    assert manifest["database"]["heads"] == ["20261229_0003"]
    assert manifest["checks"]["single_alembic_head"] is True
    assert manifest["checks"]["config_digest_present"] is True
    assert manifest["images_pinned"]["backend"] is False  # 未配置环境镜像变量
    assert manifest["queues"]["judge_queue_name"] == "judge:queue"
    assert manifest["backup"]["verify"]["batch_id"] == "rp-1"
    replicas = manifest["replicas"]
    assert replicas["checked"] is True
    judge_entry = next(r for r in replicas["replicas"] if r["role"] == "judge")
    assert judge_entry["queue_mismatch"] is True and judge_entry["version_mismatch"] is True
    assert any("非预期队列" in issue for issue in replicas["issues"])
    assert any("运行版本" in issue for issue in replicas["issues"])
    assert any("预期启用的角色 lab 没有在线副本" in issue for issue in replicas["issues"])
    assert manifest["ok"] is False  # 镜像未固定 + 副本不一致

    # 通过后端接口也可见发布所需的安装标识与版本头
    health = client.get(f"{API}/health/live")
    assert health.headers.get("X-API-Version") is not None
    assert health.headers.get("X-Instance-Id") is not None
    assert health.headers.get("X-Request-ID", "").startswith("req_")
    assert token


def test_maintenance_upgrade_rollback_flow_and_new_submission_protection(
    client, db_session_factory,
):
    from conftest import make_submission

    admin_token_holder = {}
    create_user(db_session_factory, "mnt_admin2", "admin")
    token, _ = login(client, "mnt_admin2")
    admin_token_holder["token"] = token
    headers = auth_header(token)
    # 升级前已有在途提交
    old_sub = make_submission(db_session_factory, student_username="mnt_student_old")

    freeze = client.post(f"{API}/admin/maintenance/transition", headers=headers, json={
        "target_state": "freeze_new", "reason": "升级演练", "target_version": "v2",
    })
    assert freeze.status_code == 200, freeze.text
    gen = freeze.json()["generation"]
    # 旧提交记录保持可查；新写入返回维护回执
    assert client.get(f"{API}/exams/1/answers", headers=headers).status_code != 200  # 未登录学生路径正常拒绝
    blocked = client.post(f"{API}/judge/submissions", headers=headers, json={})
    assert blocked.status_code == 503 and blocked.headers.get("Retry-After") == "30"
    assert blocked.json()["detail"]["fields"]["maintenance"]["state"] == "freeze_new"
    # 确认代次后推进到停止写入；并发代次冲突被拒绝
    confirm = client.post(f"{API}/admin/maintenance/confirm", headers=headers, json={"role": "api", "version": "v2"})
    assert confirm.json()["generation"] == gen
    assert client.post(f"{API}/admin/maintenance/transition", headers=headers, json={
        "target_state": "quiesced", "reason": "跳过状态", "expected_generation": gen,
    }).status_code == 409
    for state in ("in_flight", "quiesced", "migrating"):
        resp = client.post(f"{API}/admin/maintenance/transition", headers=headers, json={
            "target_state": state, "reason": "升级演练",
        })
        assert resp.status_code == 200, resp.text
    assert client.put(f"{API}/exams/1/answers", headers=headers, json={}).status_code == 503
    stale_gen = client.post(f"{API}/admin/maintenance/transition", headers=headers, json={
        "target_state": "normal", "reason": "过期代次", "expected_generation": gen,
    })
    assert stale_gen.status_code == 409
    resume = client.post(f"{API}/admin/maintenance/transition", headers=headers, json={
        "target_state": "normal", "reason": "升级完成恢复",
    })
    assert resume.status_code == 200 and resume.json()["state"] == "normal"
    # 恢复后新写入不再被维护拦截（由业务/认证返回）
    after = client.post(f"{API}/judge/submissions", headers=headers, json={})
    assert after.status_code != 503
    # 旧提交未被维护操作改变，保持唯一记录
    with db_session_factory() as db:
        row = db.get(Submission, old_sub)
        assert row is not None and row.result_revision == 0


def test_traceability_requires_all_48_tasks_and_evidence(tmp_path):
    tasks = {}
    for idx in range(1, 9):
        for sub in range(1, 7):
            tasks[f"{idx:02d}.{sub}"] = f"任务 {idx}-{sub}"
    rows = {
        task_id: {
            "id": task_id, "task": "任务", "implementation": "已完成",
            "automated_tests": "通过（pytest）", "isolated_integration": "通过",
            "onsite": "待现场", "commits": "abc1234", "remaining": "待现场验证",
        }
        for task_id in tasks
    }
    report = traceability.evaluate_traceability(tasks, rows)
    assert report["ok"] is True and report["plan_task_count"] == 48
    assert len(report["pending_onsite"]) == 48
    # 缺失实现/自动化、缺提交、多出任务都失败
    broken = json.loads(json.dumps(rows))
    broken["01.1"]["implementation"] = "进行中"
    broken["01.2"]["automated_tests"] = "未运行"
    broken["01.3"]["commits"] = "待提交"
    del broken["08.6"]
    broken["09.1"] = dict(broken["01.1"], id="09.1")
    bad = traceability.evaluate_traceability(tasks, broken)
    assert bad["ok"] is False
    assert bad["missing_tasks"] == ["08.6"] and bad["extra_tasks"] == ["09.1"]
    assert {i["id"] for i in bad["incomplete_implementation"]} == {"01.1"}
    assert {i["id"] for i in bad["automation_gaps"]} == {"01.2"}
    assert "01.3" in bad["missing_commits"]

    # 解析真实 48 项计划与运行记录格式
    real_tasks = traceability.parse_plan_tasks(ROOT / "docs" / "production-readiness-plan.md")
    assert len(real_tasks) == 48
    runlog = tmp_path / "runlog.md"
    runlog.write_text(
        "| 编号 | 任务 | 实现状态 | 自动化测试 | 隔离集成验证 | 现场验收 | 关联提交 | 剩余问题 |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| 01.1 | 统一服务状态 | 已完成 | 通过 | 通过 | 待现场 | abc1234 | 待现场 |\n",
        encoding="utf-8",
    )
    parsed, meta = traceability.parse_runlog(runlog)
    assert "01.1" in parsed and parsed["01.1"]["automated_tests"] == "通过"
    assert meta["malformed"] == []


def test_three_roles_acceptance_runner_and_boundary_failures():
    manifest = {
        "base_url": "http://test",
        "admin": {"username": "admin", "password": "p"},
        "teacher": {"username": "t1", "password": "p", "offering_id": 1,
                    "allowed_offering_ids": [1], "forbidden_offering_id": 2, "exam_id": 3},
        "student": {"username": "s1", "password": "p", "offering_id": 1,
                    "record_id": 4, "cell_id": "c1", "execute": True, "submit": False, "exam_id": 3},
        "history": [{"kind": "transfer", "username": "s2", "password": "p",
                     "current_offering_id": 1, "old_offering_id": 2}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        auth = request.headers.get("authorization", "")
        if path == "/api/v1/auth/login":
            body = json.loads(request.content)
            return httpx.Response(200, json={"access_token": f"tok-{body['username']}", "expires_in": 1800})
        if path == "/api/v1/users" and "admin" in auth:
            return httpx.Response(200, json={"items": [], "total": 0})
        if path == "/api/v1/administrative-classes":
            return httpx.Response(200, json={"items": [], "total": 0})
        if path == "/api/v1/admin/logs" or path == "/api/v1/admin/monitoring/overview":
            return httpx.Response(200, json={"items": [], "services": []})
        if path == "/api/v1/offerings":
            return httpx.Response(200, json={"items": [{"id": 1}], "total": 1})
        if path == "/api/v1/offerings/2":
            return httpx.Response(403, json={"detail": {"code": "FORBIDDEN"}})
        if path.endswith("/snapshots"):
            return httpx.Response(200, json={"items": [{"id": "s"}]})
        if path.startswith("/api/v1/offerings/") or path.startswith("/api/v1/experiments/"):
            return httpx.Response(200, json={"id": 1, "record_revision": 2, "cells": []})
        if path.endswith("/proctor") or path.endswith("/assurance") or path.endswith("/grades") or path.endswith("/my-grade"):
            return httpx.Response(200, json={"students": [], "items": []})
        if path.endswith("/execute"):
            return httpx.Response(200, json={"outputs": []})
        if path == "/api/v1/experiments/records":
            return httpx.Response(200, json={"items": [{"id": 4, "offering_id": 1}]})
        return httpx.Response(404)

    report = three_roles.run_api_acceptance(manifest, transport=httpx.MockTransport(handler))
    assert report["ok"] is True, report["errors"]
    names = {c["name"] for c in report["checks"]}
    assert "admin:/api/v1/admin/monitoring/overview" in names
    assert "teacher_cross_class_denied" in names
    assert "student_cell_execute" in names
    assert "transfer:s2_history_scope" in names
    # 跨班越权被放行时验收失败
    def leaky(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/offerings/2" and "t1" in request.headers.get("authorization", ""):
            return httpx.Response(200, json={"id": 2})
        return handler(request)

    leaked = three_roles.run_api_acceptance(manifest, transport=httpx.MockTransport(leaky))
    assert leaked["ok"] is False
    assert any("teacher_cross_class_denied" in e for e in leaked["errors"])


def test_traceability_rejects_release_manifest_version_mismatch(tmp_path):
    import verify_readiness_traceability as traceability

    tasks = {f"{i:02d}.{j}": f"任务 {i}-{j}" for i in range(1, 9) for j in range(1, 7)}
    rows = {
        tid: {"id": tid, "task": "任务", "implementation": "已完成",
              "automated_tests": "通过（pytest）", "isolated_integration": "部分通过",
              "onsite": "待现场", "commits": "abc1234", "remaining": "现场待验证"}
        for tid in tasks
    }
    meta = {"header": {"version": "1.0.0 @ abc1234", "commits": "abc1234"}}
    manifest_ok = {"ok": True, "target_version": "1.0.0",
                   "code": {"git_sha": "abc1234567890"}}
    good = traceability.evaluate_traceability(
        tasks, rows, release_manifest=manifest_ok, runlog_meta=meta)
    assert good["ok"] is True
    assert good["version_check"]["commit_match"] is True
    assert good["version_check"]["version_match"] is True
    mismatched = {"ok": True, "target_version": "2.0.0",
                  "code": {"git_sha": "def5678901234"}}
    bad = traceability.evaluate_traceability(
        tasks, rows, release_manifest=mismatched, runlog_meta=meta)
    assert bad["ok"] is False
    assert bad["version_check"]["commit_match"] is False
    assert bad["version_check"]["version_match"] is False
    manifest_bad = {"ok": False, "target_version": "1.0.0",
                    "code": {"git_sha": "abc1234567890"}}
    assert traceability.evaluate_traceability(
        tasks, rows, release_manifest=manifest_bad, runlog_meta=meta)["ok"] is False
    # 发布清单在 runlog 提交之后于 HEAD 生成时，允许清单提交等于当前 HEAD
    head_manifest = {"ok": True, "target_version": "1.0.0",
                     "code": {"git_sha": "feedface12345678"}}
    assert traceability.evaluate_traceability(
        tasks, rows, release_manifest=head_manifest, runlog_meta=meta,
        head_sha="feedface12345678")["ok"] is True


def test_ai_grading_degradation_script_evaluates_and_flags_missing_evidence(tmp_path):
    import verify_ai_grading_degradation as degradation

    observation = {
        "samples": [{"sample_id": "s1"}, {"sample_id": "s2"}],
        "disabled": {"outbound_attempts": 0, "affected_modules": ["assignment", "exam"]},
        "partial": {"enabled_module_attempts": 2, "blocked_module_attempts": 0, "policy_events": 1},
        "normal": {"actual_attempts": 2, "ledger_rows": 2, "provider_receipts": 2,
                   "final_scores": {"s1": 80, "s2": 90}},
        "unknown_cost": {"billed_unknown_rows": 1, "pending_review_items": 1},
        "retry": {"attempts": [1, 2], "ledger_attempt_count": 2, "single_final_effect": True},
        "manual_override": {"score_before": 88, "score_after": 88, "ai_late_result_rejected": True},
        "pricing_change": {"version_before": "v1", "version_after": "v2",
                           "old_version_preserved": True, "new_version_used": True},
        "recovery": {"service_restored": True, "pending_resolved_or_review": True, "duplicate_charges": 0},
        "bills": {"simulated_matched": True},
        "final": {"student_score": 88, "teacher_score": 88,
                  "platform_failure_not_counted_as_wrong": True,
                  "adopted_results_match_ledger": True},
    }
    good = degradation.evaluate_observation(observation)
    assert good["ok"] is True, good["errors"]
    broken = json.loads(json.dumps(observation))
    broken["disabled"]["outbound_attempts"] = 1
    broken["manual_override"]["score_after"] = 92
    bad = degradation.evaluate_observation(broken)
    assert bad["ok"] is False
    names = {c["name"] for c in bad["checks"] if not c["ok"]}
    assert {"disabled_zero_outbound", "manual_final_score_preserved"} <= names
    # CLI --plan 可直接输出验收步骤
    assert degradation.main(["--plan"]) == 0


def test_release_and_rollback_drill_enters_migrating_before_commands_and_fails_closed():
    import types
    import verify_release_and_rollback as drill

    transitions: list[str] = []
    state = {"current": "normal", "generation": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        if path == "/api/v1/admin/maintenance/status":
            return httpx.Response(200, json={"state": state["current"], "generation": state["generation"]})
        if path == "/api/v1/admin/maintenance/confirm":
            return httpx.Response(200, json={"recorded": True, "generation": state["generation"]})
        if path == "/api/v1/admin/maintenance/transition":
            target = json.loads(request.content)["target_state"]
            transitions.append(target)
            state["current"] = target
            state["generation"] += 1
            return httpx.Response(200, json={"state": target, "generation": state["generation"]})
        if path == "/api/v1/judge/submissions":
            if state["current"] != "normal":
                return httpx.Response(503, json={"detail": {"code": "MAINTENANCE_IN_PROGRESS"}})
            return httpx.Response(422, json={"detail": "validation"})
        if path == "/api/v1/exams/1/answers":
            if state["current"] in ("quiesced", "migrating"):
                return httpx.Response(503, json={"detail": {"code": "MAINTENANCE_IN_PROGRESS"}})
            return httpx.Response(404, json={"detail": "not found"})
        if path == "/api/v1/health/ready":
            return httpx.Response(200, json={"status": "ready"})
        return httpx.Response(404)

    # 1. 成功路径：先进入 migrating，再执行迁移命令，最后恢复 normal
    observed_state_during_migration = []
    orig_run = drill.subprocess.run

    def fake_run(cmd, **kwargs):
        observed_state_during_migration.append(state["current"])
        rc = 0 if "ok" in str(cmd) else 1
        return types.SimpleNamespace(returncode=rc, stdout="", stderr="")

    drill.subprocess.run = fake_run
    try:
        args_ok = types.SimpleNamespace(
            base_url="http://test", admin_username="a", admin_password="p",
            target_version="v2", reason="test", migration_command="echo ok",
            rollback_command=None, command_timeout=10, timeout=5.0,
        )
        res_ok = drill.run_drill(args_ok, transport=httpx.MockTransport(handler))
        assert res_ok["ok"] is True, res_ok["errors"]
        assert observed_state_during_migration == ["migrating"]
        assert transitions == ["freeze_new", "in_flight", "quiesced", "migrating", "normal"]

        # 2. 迁移命令失败时 fail-closed，不得恢复 normal
        transitions.clear()
        observed_state_during_migration.clear()
        state["current"] = "normal"
        args_fail = types.SimpleNamespace(
            base_url="http://test", admin_username="a", admin_password="p",
            target_version="v2", reason="test", migration_command="echo fail",
            rollback_command=None, command_timeout=10, timeout=5.0,
        )
        res_fail = drill.run_drill(args_fail, transport=httpx.MockTransport(handler))
        assert res_fail["ok"] is False
        assert "normal" not in transitions
        assert state["current"] == "migrating"
    finally:
        drill.subprocess.run = orig_run
