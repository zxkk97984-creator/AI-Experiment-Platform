#!/usr/bin/env python3
"""Grading interruption and recovery acceptance evaluator (plan 02.6).

The isolated drill interrupts one real experiment grading task while keeping a
normal task and a manually adjusted sample in the same batch.  This tool
evaluates the captured evidence (or drives the recovery step live via the
admin API) and requires: alert delivery, permission enforcement, recovery,
late-result rejection, resource release, manual score preservation and
consistent student/teacher/task results with single-effect scoring.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import httpx


def evaluate_scenario(observation: dict) -> dict:
    checks: list[dict] = []
    errors: list[str] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}")

    task = observation.get("interrupted_task") or {}
    check("interrupted_task_identified", bool(task.get("task_type")) and task.get("task_id") is not None,
          str(task)[:120])
    alerts = observation.get("alerts") or []
    phases = {a.get("phase") for a in alerts if a.get("delivered")}
    check("alert_trigger_delivered", "trigger" in phases, f"phases={sorted(p for p in phases if p)}")
    check("alert_recovery_delivered", "recovery" in phases, f"phases={sorted(p for p in phases if p)}")
    perms = observation.get("permission_checks") or {}
    check("teacher_cannot_execute_recovery", perms.get("teacher_denied") is True, str(perms))
    check("admin_executes_recovery", perms.get("admin_allowed") is True, str(perms))
    recovery = observation.get("recovery") or {}
    check("recovery_action_recorded", bool(recovery.get("action")) and bool(recovery.get("result") == "succeeded"),
          str(recovery)[:120])
    check("late_result_rejected", recovery.get("late_result_rejected") is True,
          str(recovery.get("late_result_detail") or ""))
    resources = observation.get("resources") or {}
    check("resource_released", resources.get("released") is True and resources.get("container_gone") is not False,
          str(resources))
    manual = observation.get("manual_sample") or {}
    check("manual_final_score_preserved",
          manual.get("score_before") is not None and manual.get("score_after") == manual.get("score_before"),
          f"{manual.get('score_before')} -> {manual.get('score_after')}")
    final = observation.get("final") or {}
    student_score = final.get("student_visible_score")
    teacher_score = final.get("teacher_result_score")
    task_score = final.get("task_score")
    consistent = (student_score is not None and student_score == teacher_score == task_score)
    check("student_teacher_task_consistent", consistent,
          f"student={student_score} teacher={teacher_score} task={task_score}")
    check("single_effective_scoring", final.get("single_effective_scoring") is True,
          str(final))
    audit = observation.get("audit") or {}
    check("audit_trail_complete",
          bool(audit.get("actor_id") is not None and audit.get("reason") and audit.get("before_state") is not None
               and audit.get("after_state") is not None),
          str(audit)[:120])
    return {"ok": not errors, "checks": checks, "errors": errors}


def drive_recovery_via_api(args) -> dict:
    """Execute the admin recovery step against a live isolated environment."""
    with httpx.Client(base_url=args.api_url.rstrip("/"), timeout=args.timeout) as client:
        login = client.post("/api/v1/auth/login", json={"username": args.admin_username, "password": args.admin_password})
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        before = client.get("/api/v1/admin/task-recovery/tasks", headers=headers,
                            params={"task_type": args.task_type, "limit": 50})
        before.raise_for_status()
        task = next((t for t in before.json().get("items", []) if int(t["task_id"]) == int(args.task_id)), None)
        preview = client.post("/api/v1/admin/task-recovery/preview", headers=headers, json={
            "task_type": args.task_type, "task_id": args.task_id, "action": args.action,
        })
        execute = client.post("/api/v1/admin/task-recovery/execute", headers=headers, json={
            "task_type": args.task_type, "task_id": args.task_id, "action": args.action,
            "reason": args.reason, "idempotency_key": args.idempotency_key,
            "expected_state": task.get("state_version") if task else None,
        })
        alerts = client.get("/api/v1/admin/alerts", headers=headers, params={"limit": 50})
        return {
            "task_before": task,
            "preview": {"status": preview.status_code, "body": preview.json() if preview.content else None},
            "execute": {"status": execute.status_code, "body": execute.json() if execute.content else None},
            "alerts": alerts.json().get("items", []) if alerts.status_code == 200 else [],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observation", type=Path, default=None)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--admin-username", default=None)
    parser.add_argument("--admin-password", default=None)
    parser.add_argument("--task-type", default=None)
    parser.add_argument("--task-id", type=int, default=None)
    parser.add_argument("--action", default="requeue")
    parser.add_argument("--reason", default="评分中断恢复演练")
    parser.add_argument("--idempotency-key", default=None)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.plan:
        print(json.dumps({
            "ok": True,
            "steps": [
                "隔离环境准备同批复核：一笔被中断的实验评分、一笔正常任务、一笔已人工调分样本",
                "中断评分 Worker（暂停/重启/超时），保留同批人工调分样本",
                "核对告警送达（触发与恢复）、教师越权被拒、管理员恢复成功",
                "验证迟到旧结果被拒绝、资源回收（容器/租约）完成",
                "学生端回执、教师端结果与任务记录三方一致且只计分一次；人工最终分保持原值",
            ],
            "live_helper": "drive_recovery_via_api 可在现场实例执行恢复并返回告警/预览/执行记录",
        }, ensure_ascii=False, indent=2))
        return 0
    try:
        if args.observation:
            report = evaluate_scenario(json.loads(args.observation.read_text(encoding="utf-8")))
        elif args.api_url and args.admin_username and args.admin_password and args.task_type and args.task_id is not None:
            args.idempotency_key = args.idempotency_key or f"recovery-drill-{args.task_type}-{args.task_id}"
            report = {"ok": True, "live_result": drive_recovery_via_api(args)}
            report["ok"] = bool(report["live_result"]["execute"]["status"] == 200)
        else:
            raise SystemExit("需要 --observation 文件或现场 API 恢复参数")
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
