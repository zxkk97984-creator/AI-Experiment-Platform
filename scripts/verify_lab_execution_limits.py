#!/usr/bin/env python3
"""Ramp experiment/kernel/judge concurrency to find admission limits (plan 05.3).

For each level (1..N concurrent cohort requests) the runner measures accepted,
queued, rejected and failed requests, latency percentiles, resource-limit
errors and whether a probe request succeeds after the batch (resource release).
Optional fault students verify timeout/memory/disk isolation do not affect
other students.  It never seeds data or accesses raw accounts beyond the
manifest allow-list.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

SAFE_ERRORS = {
    "KERNEL_BUSY", "KERNEL_ERROR", "ENVIRONMENT_IMAGE_MISSING", "LAB_DISABLED",
    "LAB_CHECK_ACTIVE", "LAB_TRAINING_ACTIVE", "LAB_EVALUATION_ACTIVE",
    "LAB_ATTEMPTS_EXHAUSTED", "LAB_CELL_CHECK_UNAVAILABLE", "LAB_GPU_UNAVAILABLE",
    "RESOURCE_CONFIGURATION", "WORKER_LOST", "TIMEOUT", "DISK_LIMIT", "MEMORY_LIMIT",
    "RATE_LIMITED", "LOGIN_RATE_LIMITED", "EXECUTION_TIMEOUT", "OUTPUT_LIMIT",
    "SANDBOX_UNAVAILABLE", "SANDBOX_CLEANUP_FAILED", "GPU_UNAVAILABLE", "GPU_NOT_READY",
    "LAB_TRAINING_BUSY", "QUEUE_FULL", "LAB_RECORD_NOT_READY",
}


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)
    return round(ordered[max(0, index)], 2)


def latency_summary(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    return {
        "count": len(values),
        "p50_ms": percentile(values, 0.50),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": round(max(values), 2),
    }


def _error_code(response: httpx.Response) -> str | None:
    try:
        data = response.json()
        detail = data.get("detail") if isinstance(data, dict) else None
        if isinstance(detail, dict):
            code = detail.get("code")
            if isinstance(code, str) and code in SAFE_ERRORS:
                return code
            return f"HTTP_{response.status_code}"
    except (ValueError, AttributeError):
        pass
    return f"HTTP_{response.status_code}" if not response.is_success else None


def summarize_levels(levels: list[dict], *, gpu: bool = False) -> dict:
    highest_stable = 0
    first_degraded = None
    for item in sorted(levels, key=lambda x: x["level"]):
        clean = (item.get("failed", 0) == 0 and item.get("unexpected_errors", 0) == 0
                 and item.get("release_probe_ok", False) and item.get("completed", 0) > 0)
        if clean:
            highest_stable = max(highest_stable, item["level"])
        elif first_degraded is None:
            first_degraded = item["level"]
    return {
        "highest_stable_level": highest_stable,
        "first_degraded_level": first_degraded,
        "reached_upper_bound": first_degraded is not None,
        "conclusion": (
            f"稳定并发下界 {highest_stable}（未观察上限，仅记录实测下界）" if first_degraded is None
            else f"稳定并发 {highest_stable}；首次退化并发 {first_degraded}"
        ),
        "gpu": gpu,
        "gpu_note": "GPU 结论需逐卡单独验证；本报告仅覆盖所配置设备" if gpu else "CPU 档位结论",
    }


async def _login(client: httpx.AsyncClient, student: dict) -> str | None:
    response = await client.post("/api/v1/auth/login", json={
        "username": student["username"], "password": student["password"],
    })
    if not response.is_success:
        return None
    try:
        return response.json()["access_token"]
    except (ValueError, KeyError):
        return None


async def run_level(base_url: str, students: list[dict], level: int, *, mode: str,
                    code: str, timeout: float, transport=None, fault_student: int | None = None) -> dict:
    cohort = students[:max(1, min(level, len(students)))]
    limits = httpx.Limits(max_connections=max(4, level * 2), max_keepalive_connections=level)
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout, limits=limits, transport=transport) as client:
        tokens = {}
        for idx, student in enumerate(cohort):
            token = await _login(client, student)
            if token:
                tokens[idx] = token
        semaphore = asyncio.Semaphore(level)
        results: list[dict] = []

        async def fire(idx: int, student: dict):
            token = tokens.get(idx)
            if not token:
                results.append({"status": 0, "error": "LOGIN_FAILED", "elapsed_ms": 0, "accepted": False, "queued": False})
                return
            cell_code = code
            if fault_student is not None and idx == fault_student:
                cell_code = "import time\ntime.sleep(600)"
            path = f"/api/v1/experiments/records/{student['record_id']}/cells/{quote(student.get('cell_id') or 'c1', safe='')}/execute"
            started = time.monotonic()
            try:
                async with semaphore:
                    response = await client.post(path, json={"code": cell_code},
                                                headers={"Authorization": f"Bearer {token}"})
                elapsed = (time.monotonic() - started) * 1000
                code_error = _error_code(response)
                status = response.status_code
                accepted = status in (200, 201, 202)
                queued = status in (202, 409, 429) and bool(code_error) and any(
                    marker in (code_error or "") for marker in ("BUSY", "QUEUE", "ACTIVE", "RATE")
                )
                failed = status >= 500 or (status == 0)
                results.append({
                    "status": status, "error": code_error, "elapsed_ms": round(elapsed, 2),
                    "accepted": accepted, "queued": queued, "failed": failed,
                    "fault": fault_student is not None and idx == fault_student,
                })
            except (httpx.HTTPError, asyncio.TimeoutError) as exc:
                results.append({"status": 0, "error": type(exc).__name__, "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
                                "accepted": False, "queued": False, "failed": True})

        await asyncio.gather(*(fire(i, s) for i, s in enumerate(cohort)))
        # Release probe: after the cohort settles, the first student must run a trivial cell again.
        probe_ok = False
        probe_wait = 0.0
        if tokens:
            probe_student = cohort[0]
            probe_code = "print('release-probe')"
            path = f"/api/v1/experiments/records/{probe_student['record_id']}/cells/{quote(probe_student.get('cell_id') or 'c1', safe='')}/execute"
            started = time.monotonic()
            for _ in range(10):
                try:
                    response = await client.post(path, json={"code": probe_code},
                                                 headers={"Authorization": f"Bearer {tokens[0]}"})
                    if response.is_success:
                        probe_ok = True
                        break
                    if response.status_code not in (409, 429, 503):
                        break
                except (httpx.HTTPError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(min(2.0, 0.2 * (_ + 1)))
                if time.monotonic() - started > timeout:
                    break
            probe_wait = round(time.monotonic() - started, 2)
        latencies = [r["elapsed_ms"] for r in results if r.get("elapsed_ms")]
        errors: dict[str, int] = {}
        for r in results:
            if r.get("error"):
                errors[r["error"]] = errors.get(r["error"], 0) + 1
        unexpected = sum(1 for r in results if r.get("error") and r["error"] not in SAFE_ERRORS and r["error"] != "LOGIN_FAILED")
        return {
            "level": len(cohort),
            "mode": mode,
            "accepted": sum(1 for r in results if r["accepted"]),
            "queued": sum(1 for r in results if r["queued"]),
            "failed": sum(1 for r in results if r.get("failed")),
            "rejected": sum(1 for r in results if r["status"] in (403, 409, 429)),
            "completed": sum(1 for r in results if r["accepted"]),
            "unexpected_errors": unexpected,
            "errors": errors,
            "latency": latency_summary(latencies),
            "release_probe_ok": probe_ok,
            "release_wait_seconds": probe_wait,
        }


async def run_all(args, manifest: dict) -> dict:
    students = manifest.get("students") or []
    levels = [int(x) for x in args.levels.split(",") if x.strip().isdigit()]
    results = []
    for level in levels:
        result = await run_level(
            manifest["base_url"].rstrip("/"), students, level, mode=args.mode,
            code=args.code, timeout=args.timeout,
            fault_student=args.fault_timeout_index if args.fault_timeout_index is not None else None,
        )
        results.append(result)
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps({"partial": True, "levels": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = summarize_levels(results, gpu=args.mode == "gpu")
    return {"ok": all(not r["unexpected_errors"] for r in results), "run_id": manifest.get("run_id"),
            "mode": args.mode, "levels": results, "summary": summary,
            "notes": "故障注入与隔离结论需结合服务端日志和资源租约核对"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--levels", default="1,5,10,20")
    parser.add_argument("--mode", choices=["kernel", "execute", "training", "grading", "gpu"], default="execute")
    parser.add_argument("--code", default="print('limit-probe')")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--fault-timeout-index", type=int, default=None)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        if not manifest.get("base_url") or not manifest.get("students"):
            raise ValueError("manifest 需要 base_url 与 students")
        report = asyncio.run(run_all(args, manifest))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": report["ok"], "summary": report["summary"]}, ensure_ascii=False))
        return 0 if report["ok"] else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
