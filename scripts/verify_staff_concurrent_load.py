#!/usr/bin/env python3
"""Run teacher/admin read/authoring operations during student load (plan 05.4).

Validates pagination totals, cross-class permission boundaries, roster/offering
switching, snapshot visibility and final student visibility while staff and
optional student sessions operate concurrently over real HTTP.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from pathlib import Path

import httpx


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)], 2)


async def _login(client: httpx.AsyncClient, username: str, password: str) -> str | None:
    resp = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    if not resp.is_success:
        return None
    try:
        return resp.json()["access_token"]
    except (ValueError, KeyError):
        return None


async def _get(client: httpx.AsyncClient, token: str, path: str, params=None):
    started = time.monotonic()
    try:
        resp = await client.get(path, headers={"Authorization": f"Bearer {token}"}, params=params or {})
        return resp, (time.monotonic() - started) * 1000
    except httpx.HTTPError as exc:
        return {"error": type(exc).__name__}, (time.monotonic() - started) * 1000


async def check_pagination(client: httpx.AsyncClient, token: str, path: str, page_size: int = 20) -> dict:
    first, _ = await _get(client, token, path, {"page": 1, "page_size": page_size})
    if not hasattr(first, "status_code") or not first.is_success:
        return {"ok": False, "detail": f"GET {path} failed: {getattr(first, 'status_code', 'error')}"}
    data = first.json()
    total = int(data.get("total", 0))
    items = data.get("items") or []
    if total > page_size:
        second, _ = await _get(client, token, path, {"page": 2, "page_size": page_size})
        if not hasattr(second, "status_code") or not second.is_success:
            return {"ok": False, "detail": f"GET {path} page 2 failed"}
        items2 = second.json().get("items") or []
        expected = min(page_size, max(0, total - page_size))
        if len(items2) != expected:
            return {"ok": False, "detail": f"{path} 第二页数量 {len(items2)} != 期望 {expected}"}
        ids1 = {item.get("id") for item in items}
        ids2 = {item.get("id") for item in items2}
        if ids1 & ids2:
            return {"ok": False, "detail": f"{path} 分页出现重复项"}
    elif len(items) != total:
        return {"ok": False, "detail": f"{path} 第一页数量 {len(items)} != total {total}"}
    return {"ok": True, "total": total}


async def run_staff_load(manifest: dict, *, rounds: int, timeout: float, transport=None) -> dict:
    base_url = str(manifest["base_url"]).rstrip("/")
    admin = manifest.get("admin") or {}
    teachers = manifest.get("teachers") or []
    students = manifest.get("students") or []
    limits = httpx.Limits(max_connections=32, max_keepalive_connections=16)
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout, limits=limits, transport=transport) as client:
        admin_token = await _login(client, admin.get("username", ""), admin.get("password", "")) if admin else None
        teacher_tokens = []
        for teacher in teachers:
            token = await _login(client, teacher.get("username", ""), teacher.get("password", ""))
            teacher_tokens.append((teacher, token))
        student_tokens = []
        for student in students:
            token = await _login(client, student.get("username", ""), student.get("password", ""))
            if token:
                student_tokens.append((student, token))
        latencies: dict[str, list[float]] = {}
        failures: list[str] = []
        checks: dict = {}

        def record(name: str, resp, elapsed: float):
            latencies.setdefault(name, []).append(elapsed)
            if not hasattr(resp, "status_code"):
                failures.append(f"{name}:transport_error")
            elif not resp.is_success:
                failures.append(f"{name}:{resp.status_code}")

        # Pagination integrity (admin + teacher read paths)
        if admin_token:
            for path in ("/api/v1/users", "/api/v1/administrative-classes", "/api/v1/offerings"):
                result = await check_pagination(client, admin_token, path)
                checks[f"pagination:{path}"] = result
                if not result["ok"]:
                    failures.append(f"pagination:{path}:{result['detail']}")
        else:
            failures.append("admin_login_failed")

        # Cross-class permission check: teacher must not see an offering outside their allow-list
        for teacher, token in teacher_tokens:
            if not token:
                failures.append(f"teacher_login_failed:{teacher.get('username')}")
                continue
            forbidden = teacher.get("forbidden_offering_id")
            if forbidden:
                resp, elapsed = await _get(client, token, f"/api/v1/offerings/{forbidden}")
                latencies.setdefault("cross_class_check", []).append(elapsed)
                allowed_status = getattr(resp, "status_code", 0) in (403, 404)
                checks[f"cross_class:{teacher.get('username')}"] = {
                    "ok": allowed_status, "status": getattr(resp, "status_code", 0),
                }
                if not allowed_status:
                    failures.append(f"cross_class:{teacher.get('username')}:{getattr(resp, 'status_code', 0)}")
            resp, elapsed = await _get(client, token, "/api/v1/offerings", {"page": 1, "page_size": 20})
            record("teacher_offering_list", resp, elapsed)

        async def staff_round(index: int):
            tasks = []
            if admin_token:
                tasks.append(_get(client, admin_token, "/api/v1/users/students", {"page": 1, "page_size": 20}))
            for teacher, token in teacher_tokens:
                if not token:
                    continue
                offering_ids = teacher.get("offering_ids") or []
                if not offering_ids:
                    continue
                offering_id = offering_ids[index % len(offering_ids)]
                tasks.append(_get(client, token, f"/api/v1/offerings/{offering_id}"))
                tasks.append(_get(client, token, f"/api/v1/offerings/{offering_id}/students", {"page": 1, "page_size": 20}))
                tasks.append(_get(client, token, f"/api/v1/gradebooks/offerings/{offering_id}/snapshots"))
                tasks.append(_get(client, token, f"/api/v1/offerings/{offering_id}/experiments", {"page": 1, "page_size": 20}))
            results = await asyncio.gather(*tasks)
            for resp, elapsed in results:
                record("staff_read", resp, elapsed)

        async def student_reader(index: int, stop_event: asyncio.Event):
            if not student_tokens:
                return
            student, token = student_tokens[index % len(student_tokens)]
            while not stop_event.is_set():
                resp, elapsed = await _get(client, token, f"/api/v1/experiments/records/{student['record_id']}")
                record("student_read", resp, elapsed)
                resp2, elapsed2 = await _get(client, token, f"/api/v1/offerings/{student['offering_id']}")
                record("student_offer_read", resp2, elapsed2)
                await asyncio.sleep(0.2)

        stop_event = asyncio.Event()
        readers = [asyncio.create_task(student_reader(i, stop_event)) for i in range(min(4, len(student_tokens)))]
        for index in range(rounds):
            await staff_round(index)
        stop_event.set()
        await asyncio.gather(*readers, return_exceptions=True)

        # Snapshots and final student visibility after concurrent operations
        snapshot_ok = True
        for teacher, token in teacher_tokens:
            if not token:
                continue
            for offering_id in (teacher.get("offering_ids") or [])[:1]:
                resp, _ = await _get(client, token, f"/api/v1/gradebooks/offerings/{offering_id}/snapshots")
                if not hasattr(resp, "status_code") or not resp.is_success:
                    snapshot_ok = False
                    failures.append("snapshot_read_failed")
        checks["snapshots_readable"] = {"ok": snapshot_ok}
        final_ok = True
        for student, token in student_tokens:
            resp, _ = await _get(client, token, f"/api/v1/experiments/records/{student['record_id']}")
            if not hasattr(resp, "status_code") or not resp.is_success:
                final_ok = False
                failures.append("student_final_read_failed")
        checks["student_final_visible"] = {"ok": final_ok, "students": len(student_tokens)}

        return {
            "ok": not failures,
            "failures": failures,
            "checks": checks,
            "latency_ms": {
                name: {"count": len(values), "p50_ms": percentile(values, 0.5),
                       "p95_ms": percentile(values, 0.95), "max_ms": round(max(values), 2)}
                for name, values in latencies.items() if values
            },
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        report = asyncio.run(run_staff_load(manifest, rounds=max(1, args.rounds), timeout=args.timeout))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": report["ok"], "failures": report["failures"]}, ensure_ascii=False))
        return 0 if report["ok"] else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
