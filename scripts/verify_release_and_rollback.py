#!/usr/bin/env python3
"""Maintenance, upgrade and rollback drill against a running instance (plan 08.2).

Drives the persistent maintenance state machine through freeze_new → in_flight
→ quiesced → migrating → normal, verifies new writes are blocked with a
recognizable maintenance receipt while existing exam continuations remain
allowed, runs optional migration/rollback commands only while writes are
frozen, and verifies writes resume afterward.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import httpx


def _login(client: httpx.Client, username: str, password: str) -> str | None:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    if not resp.is_success:
        return None
    return resp.json().get("access_token")


def _transition(client: httpx.Client, headers: dict, state: str, reason: str, **extra) -> httpx.Response:
    return client.post("/api/v1/admin/maintenance/transition", headers=headers,
                       json={"target_state": state, "reason": reason, **extra})


def run_drill(args, *, transport: httpx.BaseTransport | None = None) -> dict:
    base_url = args.base_url.rstrip("/")
    report: dict = {"ok": False, "checks": [], "errors": [], "steps": []}

    def check(name: str, ok: bool, detail: str = ""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            report["errors"].append(f"{name}: {detail}")

    with httpx.Client(base_url=base_url, timeout=args.timeout, trust_env=False, transport=transport) as client:
        token = _login(client, args.admin_username, args.admin_password)
        if not token:
            check("admin_login", False, "管理员登录失败")
            return report
        headers = {"Authorization": f"Bearer {token}"}
        before = client.get("/api/v1/admin/maintenance/status", headers=headers)
        check("initial_status", before.status_code == 200 and before.json().get("state") == "normal",
              f"HTTP {before.status_code} state={before.json().get('state') if before.is_success else '?'}")
        if report["errors"]:
            return report
        generation = before.json().get("generation", 0)
        freeze = _transition(client, headers, "freeze_new", args.reason or "发布回退演练",
                             target_version=args.target_version,
                             expected_generation=generation)
        check("freeze_new", freeze.status_code == 200 and freeze.json().get("state") == "freeze_new",
              freeze.text[:200])
        blocked = client.post("/api/v1/judge/submissions", json={}, headers=headers)
        blocked_ok = blocked.status_code == 503 and blocked.json().get("detail", {}).get("code") == "MAINTENANCE_IN_PROGRESS"
        check("new_write_blocked_with_receipt", blocked_ok, f"HTTP {blocked.status_code}")
        exam_probe = client.put("/api/v1/exams/1/answers", json={}, headers=headers)
        check("exam_continuation_not_blocked_by_maintenance", exam_probe.status_code != 503,
              f"HTTP {exam_probe.status_code}")
        # confirm current generation from API role plus all expected roles reported in status
        confirm = client.post("/api/v1/admin/maintenance/confirm", headers=headers, json={"role": "api"})
        check("confirm_generation", confirm.status_code == 200 and confirm.json().get("recorded") is True,
              confirm.text[:200])
        for state in ("in_flight", "quiesced"):
            resp = _transition(client, headers, state, args.reason or "发布回退演练")
            check(f"transition_{state}", resp.status_code == 200 and resp.json().get("state") == state,
                  resp.text[:200])
            report["steps"].append(state)
        quiesced_block = client.put("/api/v1/exams/1/answers", json={}, headers=headers)
        check("quiesced_blocks_exam_continuation", quiesced_block.status_code == 503,
              f"HTTP {quiesced_block.status_code}")
        migrating = _transition(client, headers, "migrating", "进入受控迁移阶段")
        check("migrating", migrating.status_code == 200 and migrating.json().get("state") == "migrating",
              migrating.text[:200])
        report["steps"].append("migrating")
        if not report["errors"] and args.migration_command:
            started = time.monotonic()
            proc = subprocess.run(args.migration_command, shell=True, capture_output=True, text=True,
                                  timeout=args.command_timeout)
            report["migration"] = {"returncode": proc.returncode,
                                   "stdout_tail": (proc.stdout or "")[-2000:],
                                   "stderr_tail": (proc.stderr or "")[-2000:],
                                   "elapsed_seconds": round(time.monotonic() - started, 2)}
            check("migration_command", proc.returncode == 0, f"exit {proc.returncode}")
        if not report["errors"] and args.rollback_command:
            started = time.monotonic()
            proc = subprocess.run(args.rollback_command, shell=True, capture_output=True, text=True,
                                  timeout=args.command_timeout)
            report["rollback"] = {"returncode": proc.returncode,
                                  "stdout_tail": (proc.stdout or "")[-2000:],
                                  "stderr_tail": (proc.stderr or "")[-2000:],
                                  "elapsed_seconds": round(time.monotonic() - started, 2)}
            check("rollback_command", proc.returncode == 0, f"exit {proc.returncode}")
        if report["errors"]:
            # Fail-closed: do not reopen writes when migration or rollback failed.
            return report
        resumed = _transition(client, headers, "normal", "恢复业务写入", expected_generation=None)
        check("resume_normal", resumed.status_code == 200 and resumed.json().get("state") == "normal",
              resumed.text[:200])
        after_write = client.post("/api/v1/judge/submissions", json={}, headers=headers)
        check("writes_resumed", after_write.status_code != 503, f"HTTP {after_write.status_code}")
        health = client.get("/api/v1/health/ready")
        check("health_ready_after_resume", health.status_code == 200, f"HTTP {health.status_code}")
    report["ok"] = not report["errors"]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--admin-username", required=True)
    parser.add_argument("--admin-password", required=True)
    parser.add_argument("--target-version", default="")
    parser.add_argument("--reason", default="发布回退演练")
    parser.add_argument("--migration-command", default=None)
    parser.add_argument("--rollback-command", default=None)
    parser.add_argument("--command-timeout", type=int, default=600)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        report = run_drill(args)
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "checks": []}
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
