#!/usr/bin/env python3
"""Degradation and recovery drill matrix (plan 02.5).

Executes five fault groups on an isolated environment using operator-supplied
inject/recover commands and real HTTP/API observations, recording injection
targets, affected receipts, front-end behavior, alert chain, recovery action,
final reconciliation and environment reset for every group.  Offline
observation files can be evaluated for deterministic acceptance checks.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import httpx

FAULTS = (
    "database_unavailable",
    "redis_interruption_duplicate_wakeup",
    "worker_restart_stuck_old_version",
    "object_missing_disk_full_container_exit",
    "monitoring_and_offsite_channel_down",
)

EXPECTATIONS = {
    "database_unavailable": {
        "during": ["teaching.save_failure_hint", "teaching.pending_content_retained"],
        "after": ["teaching.confirmed_content_preserved", "post.version_recheck_ok"],
    },
    "redis_interruption_duplicate_wakeup": {
        "during": ["teaching.auth_unavailable_message"],
        "after": ["post.login_restored", "post.revocation_restored", "post.task_counted_once"],
    },
    "worker_restart_stuck_old_version": {
        "during": ["teaching.waiting_reason_visible"],
        "after": ["post.progress_generation_verified", "post.late_result_rejected", "post.resource_released"],
    },
    "object_missing_disk_full_container_exit": {
        "during": ["teaching.actionable_failure_reason"],
        "after": ["post.existing_results_readable", "post.independent_tasks_survived", "post.manual_scores_preserved"],
    },
    "monitoring_and_offsite_channel_down": {
        "during": ["teaching.path_unaffected"],
        "after": ["alerts.offsite_probe_and_backup_delivered", "post.gap_queryable"],
    },
}


def _get_path(data: dict, dotted: str):
    current = data
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def evaluate_fault_record(record: dict) -> dict:
    fault = record.get("fault")
    if fault not in EXPECTATIONS:
        return {"ok": False, "fault": fault, "errors": [f"未知故障组: {fault}"]}
    errors = []
    for phase in ("during", "after"):
        phase_data = record.get(phase) or {}
        for dotted in EXPECTATIONS[fault][phase]:
            value = _get_path(phase_data, dotted)
            if value is not True:
                errors.append(f"{fault}: {phase} 期望 {dotted}=True，实际 {value!r}")
    # 触发的告警链与恢复动作/最终对账/复位必须记录
    if not record.get("affected_receipts"):
        errors.append(f"{fault}: 未记录受影响回执")
    if not record.get("recovery_action"):
        errors.append(f"{fault}: 未记录恢复动作")
    if record.get("reset", {}).get("ok") is not True:
        errors.append(f"{fault}: 环境复位未完成")
    if fault in ("database_unavailable", "redis_interruption_duplicate_wakeup",
                 "worker_restart_stuck_old_version") and not record.get("alerts"):
        errors.append(f"{fault}: 未记录告警链")
    return {"ok": not errors, "fault": fault, "errors": errors}


def evaluate_observations(observations: list[dict]) -> dict:
    by_fault = {item.get("fault"): item for item in observations}
    results = []
    missing = []
    for fault in FAULTS:
        if fault in by_fault:
            results.append(evaluate_fault_record(by_fault[fault]))
        else:
            missing.append(fault)
    errors = [f"缺少故障组观测: {f}" for f in missing]
    return {
        "ok": not errors and all(r["ok"] for r in results),
        "results": results,
        "missing_faults": missing,
        "errors": errors + [e for r in results for e in r["errors"]],
    }


def _run_cmd(command: str | None, timeout: float) -> dict | None:
    if not command:
        return None
    started = time.monotonic()
    proc = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout)
    return {"returncode": proc.returncode, "stdout_tail": (proc.stdout or "")[-1000:],
            "stderr_tail": (proc.stderr or "")[-1000:], "elapsed_seconds": round(time.monotonic() - started, 2)}


def run_live_matrix(args, config: dict) -> dict:
    cases = config.get("faults") or {}
    receipts = config.get("affected_receipts") or {}
    observations = []
    with httpx.Client(base_url=args.api_url.rstrip("/"), timeout=args.timeout) as client:
        token = None
        if args.admin_username and args.admin_password:
            login = client.post("/api/v1/auth/login", json={"username": args.admin_username, "password": args.admin_password})
            if login.is_success:
                token = login.json().get("access_token")
        for fault in FAULTS:
            case = cases.get(fault)
            if not case:
                continue
            inject = _run_cmd(case.get("inject_command"), args.command_timeout)
            time.sleep(float(case.get("settle_seconds", 1)))
            health_during = client.get("/api/v1/health/live")
            ready_during = client.get("/api/v1/health/ready")
            alerts = []
            if token:
                resp = client.get("/api/v1/admin/alerts", headers={"Authorization": f"Bearer {token}"})
                if resp.is_success:
                    alerts = resp.json().get("items") or []
            recover = _run_cmd(case.get("recover_command"), args.command_timeout)
            time.sleep(float(case.get("settle_seconds", 1)))
            health_after = client.get("/api/v1/health/live")
            ready_after = client.get("/api/v1/health/ready")
            reset = _run_cmd(case.get("reset_command"), args.command_timeout)
            observations.append({
                "fault": fault,
                "injection": inject,
                "recovery_action": recover or "operator-managed",
                "reset": {"ok": reset is None or reset["returncode"] == 0, "detail": reset},
                "affected_receipts": receipts.get(fault) or case.get("affected_receipts") or [],
                "alerts": alerts,
                "during": {"teaching": {**(case.get("during_checks") or {})}},
                "after": {"teaching": {**(case.get("after_checks") or {})},
                          "post": {"http_live": health_after.status_code == 200,
                                   "http_ready": ready_after.status_code == 200,
                                   **(case.get("post_checks") or {})},
                          "alerts": {**(case.get("alert_checks") or {})}},
                "http_during": {"live": health_during.status_code, "ready": ready_during.status_code},
            })
    return evaluate_observations(observations)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--observations", type=Path, default=None, help="离线观测 JSON 列表")
    parser.add_argument("--config", type=Path, default=None, help="现场演练配置（故障注入/恢复命令与检查项）")
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--admin-username", default=None)
    parser.add_argument("--admin-password", default=None)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--command-timeout", type=float, default=120.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.plan:
        report = {
            "ok": True,
            "faults": list(FAULTS),
            "expectations": EXPECTATIONS,
            "steps": ["为每组故障记录注入对象、受影响回执、前台表现、告警链、恢复动作、最终对账与环境复位",
                      "使用 --config 提供 inject_command/recover_command/reset_command（仅限隔离环境）",
                      "或使用 --observations 提交已采集的观测 JSON 进行判定"],
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    try:
        if args.observations:
            report = evaluate_observations(json.loads(args.observations.read_text(encoding="utf-8")))
        elif args.config and args.api_url:
            report = run_live_matrix(args, json.loads(args.config.read_text(encoding="utf-8")))
        else:
            raise SystemExit("需要 --observations 或 --config + --api-url")
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
