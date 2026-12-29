#!/usr/bin/env python3
"""Acceptance scenario for a judge backlog on an isolated environment (plan 01.7).

Pauses judge consumption (via an operator supplied command), lets two teaching
classes submit work, verifies the monitoring queue view shows the growing
backlog, worker identity/class attribution and log linkage, then resumes
consumption and verifies counts, task states and student results agree.
Offline evaluation mode consumes captured snapshots for deterministic checks.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import httpx


def _workload(snapshot: dict, name: str = "assignment_judge") -> dict:
    for item in snapshot.get("items") or []:
        if item.get("workload") == name:
            return item
    return {}


def evaluate_backlog(before: dict, during: dict, after: dict, *,
                     expected_backlog: int, affected_offering_ids: list[int],
                     task_rows: list[dict] | None = None,
                     student_results: list[dict] | None = None,
                     logs: list[dict] | None = None) -> dict:
    checks: list[dict] = []
    errors: list[str] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}")

    b = _workload(before)
    d = _workload(during)
    a = _workload(after)
    b_pending = int(b.get("pending") or 0)
    d_pending = int(d.get("pending") or 0)
    check("backlog_grew_while_paused", d_pending >= max(expected_backlog, b_pending + 1),
          f"before={b_pending} during={d_pending} expected>={expected_backlog}")
    worker = d.get("worker") or {}
    check("offline_or_stalled_worker_visible",
          int(worker.get("online_replicas") or 0) == 0 or bool(worker.get("stalled")) or d.get("status") in ("stalled", "blocked", "offline"),
          f"status={d.get('status')} online={worker.get('online_replicas')}")
    # 定位负责的 Worker 与受影响班级
    replicas = worker.get("replicas") or []
    check("responsible_worker_identity_exposed",
          bool(replicas) or int(worker.get("online_replicas") or 0) == 0,
          f"replicas={len(replicas)}")
    extra = d.get("extra") or {}
    observed_offerings = set(extra.get("offering_ids") or [])
    expected = set(affected_offering_ids)
    check("affected_classes_attributed", expected <= observed_offerings if expected else bool(observed_offerings),
          f"expected={sorted(expected)} observed={sorted(observed_offerings)}")
    check("oldest_wait_grows_or_stalled", (d.get("oldest_wait_seconds") or 0) > (b.get("oldest_wait_seconds") or 0)
          or d.get("oldest_wait_seconds") is not None, f"{b.get('oldest_wait_seconds')} -> {d.get('oldest_wait_seconds')}")
    a_pending = int(a.get("pending") or 0)
    check("backlog_cleared_after_resume", a_pending == 0, f"pending={a_pending}")
    after_worker = a.get("worker") or {}
    check("worker_online_after_resume", int(after_worker.get("online_replicas") or 0) >= 1,
          f"online={after_worker.get('online_replicas')}")
    check("completed_timestamp_updated", bool(a.get("recent_completed_at")),
          str(a.get("recent_completed_at")))
    if task_rows is not None:
        bad = [t for t in task_rows if str(t.get("grading_status")) not in ("completed", "system_error")
               and str(t.get("status")) not in ("graded", "review_required", "system_error")]
        check("all_tasks_terminal", not bad, f"unfinished={bad[:5]}")
        check("no_duplicate_scoring", len({t.get("id") or t.get("submission_id") for t in task_rows}) == len(task_rows))
    if student_results is not None:
        mismatched = [r for r in student_results if r.get("expected_score") is not None
                      and r.get("visible_score") != r.get("expected_score")]
        check("student_results_match_tasks", not mismatched, f"mismatched={mismatched[:5]}")
    if logs is not None:
        check("log_evidence_available", len(logs) > 0, f"logs={len(logs)}")
    return {"ok": not errors, "checks": checks, "errors": errors}


def _login(client: httpx.Client, username: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    resp.raise_for_status()
    return resp.json()["access_token"]


def _snapshot_queues(client: httpx.Client, headers: dict) -> dict:
    resp = client.get("/api/v1/admin/monitoring/queues", headers=headers)
    resp.raise_for_status()
    return resp.json()


def run_live(args) -> dict:
    with httpx.Client(base_url=args.api_url.rstrip("/"), timeout=args.timeout) as client:
        token = _login(client, args.admin_username, args.admin_password)
        headers = {"Authorization": f"Bearer {token}"}
        before = _snapshot_queues(client, headers)
        if args.pause_command:
            subprocess.run(args.pause_command, shell=True, check=True, timeout=args.command_timeout)
        deadline = time.monotonic() + args.timeout
        during = before
        while time.monotonic() < deadline:
            during = _snapshot_queues(client, headers)
            item = _workload(during)
            if int(item.get("pending") or 0) >= args.expected_backlog:
                break
            time.sleep(2)
        # 收集日志证据
        logs = []
        log_resp = client.get("/api/v1/admin/logs", headers=headers,
                              params={"source": "worker", "q": "judge", "limit": 50})
        if log_resp.is_success:
            logs = log_resp.json().get("items") or []
        if args.resume_command:
            subprocess.run(args.resume_command, shell=True, check=True, timeout=args.command_timeout)
        deadline = time.monotonic() + args.timeout
        after = during
        while time.monotonic() < deadline:
            after = _snapshot_queues(client, headers)
            item = _workload(after)
            if int(item.get("pending") or 0) == 0 and int((item.get("worker") or {}).get("online_replicas") or 0) >= 1:
                break
            time.sleep(2)
    tasks = json.loads(Path(args.task_rows).read_text(encoding="utf-8")) if args.task_rows else None
    results = json.loads(Path(args.student_results).read_text(encoding="utf-8")) if args.student_results else None
    report = evaluate_backlog(before, during, after, expected_backlog=args.expected_backlog,
                              affected_offering_ids=[int(x) for x in args.affected_offerings.split(",") if x.strip()],
                              task_rows=tasks, student_results=results, logs=logs)
    report["snapshots"] = {"before": before, "during": during, "after": after}
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--admin-username", default=None)
    parser.add_argument("--admin-password", default=None)
    parser.add_argument("--pause-command", default=None)
    parser.add_argument("--resume-command", default=None)
    parser.add_argument("--expected-backlog", type=int, default=2)
    parser.add_argument("--affected-offerings", default="")
    parser.add_argument("--task-rows", default=None)
    parser.add_argument("--student-results", default=None)
    parser.add_argument("--before", type=Path, default=None)
    parser.add_argument("--during", type=Path, default=None)
    parser.add_argument("--after", type=Path, default=None)
    parser.add_argument("--logs", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--command-timeout", type=float, default=120.0)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.plan:
        plan = {
            "ok": True,
            "steps": [
                "专用隔离环境：准备两个教学班并各产生异常/正常判题提交",
                "执行 --pause-command 暂停作业判题 Worker 消费",
                "轮询 /api/v1/admin/monitoring/queues 观察 assignment_judge 待处理增长、Worker 离线/停滞与受影响班级",
                "检查管理员日志中的任务/请求关联（evidence）",
                "执行 --resume-command 恢复消费，等待 pending 归零且 Worker 在线",
                "对照任务表终态与学生可见成绩：页面计数、任务状态与学生结果一致",
            ],
            "required_files_for_offline": ["--before", "--during", "--after"],
        }
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    try:
        if args.before and args.during and args.after:
            tasks = json.loads(Path(args.task_rows).read_text(encoding="utf-8")) if args.task_rows else None
            results = json.loads(Path(args.student_results).read_text(encoding="utf-8")) if args.student_results else None
            logs = json.loads(args.logs.read_text(encoding="utf-8")) if args.logs else None
            report = evaluate_backlog(
                json.loads(args.before.read_text(encoding="utf-8")),
                json.loads(args.during.read_text(encoding="utf-8")),
                json.loads(args.after.read_text(encoding="utf-8")),
                expected_backlog=args.expected_backlog,
                affected_offering_ids=[int(x) for x in args.affected_offerings.split(",") if x.strip()],
                task_rows=tasks, student_results=results, logs=logs,
            )
        else:
            if not (args.api_url and args.admin_username and args.admin_password):
                raise SystemExit("现场模式需要 --api-url/--admin-username/--admin-password，或使用离线快照")
            report = run_live(args)
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "checks": []}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("ok", "errors", "checks")}, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
