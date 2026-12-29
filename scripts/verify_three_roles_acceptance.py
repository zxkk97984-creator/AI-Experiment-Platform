#!/usr/bin/env python3
"""Three-role teaching acceptance against real API + optional Playwright (plan 08.3).

Uses a scenario manifest (admin/teacher/student accounts, offering, record and
task identifiers) to verify administrator management, teacher scoping and
review surfaces, and student run/submit/result access; optional transfer and
retake samples verify historical ownership.  `--with-browser` additionally runs
the Playwright desktop+mobile acceptance spec against the same base URL.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx


def _login(client: httpx.Client, username: str, password: str) -> str | None:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    if not resp.is_success:
        return None
    return resp.json().get("access_token")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _record(result: dict, name: str, ok: bool, detail: str = ""):
    result["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    if not ok:
        result["errors"].append(f"{name}: {detail}")


def run_api_acceptance(manifest: dict, *, timeout: float = 20.0, transport=None) -> dict:
    base_url = str(manifest["base_url"]).rstrip("/")
    result: dict = {"ok": False, "checks": [], "errors": [], "requests": [], "accounts": {}}
    with httpx.Client(base_url=base_url, timeout=timeout, transport=transport) as client:
        # ── Admin ───────────────────────────────────────────────
        admin = manifest["admin"]
        admin_token = _login(client, admin["username"], admin["password"])
        _record(result, "admin_login", bool(admin_token))
        if not admin_token:
            return result
        ah = _auth(admin_token)
        for path in ("/api/v1/users?page=1&page_size=5", "/api/v1/administrative-classes?page=1&page_size=5",
                     "/api/v1/admin/logs?limit=5", "/api/v1/admin/monitoring/overview"):
            resp = client.get(path, headers=ah)
            result["requests"].append({"role": "admin", "method": "GET", "path": path.split("?")[0],
                                       "status": resp.status_code})
            _record(result, f"admin:{path.split('?')[0]}", resp.status_code == 200, f"HTTP {resp.status_code}")

        # ── Teacher ─────────────────────────────────────────────
        teacher = manifest["teacher"]
        teacher_token = _login(client, teacher["username"], teacher["password"])
        _record(result, "teacher_login", bool(teacher_token))
        if teacher_token:
            th = _auth(teacher_token)
            offering_id = teacher["offering_id"]
            allowed = set(teacher.get("allowed_offering_ids") or [offering_id])
            listed = client.get("/api/v1/offerings?page=1&page_size=50", headers=th)
            listed_ids = {item.get("id") for item in (listed.json().get("items") or [])} if listed.is_success else set()
            _record(result, "teacher_offering_list", listed.status_code == 200 and offering_id in listed_ids,
                    f"HTTP {listed.status_code} ids={sorted(x for x in listed_ids if x is not None)[:10]}")
            detail = client.get(f"/api/v1/offerings/{offering_id}", headers=th)
            _record(result, "teacher_offering_detail", detail.status_code == 200, f"HTTP {detail.status_code}")
            forbidden = teacher.get("forbidden_offering_id")
            if forbidden:
                denied = client.get(f"/api/v1/offerings/{forbidden}", headers=th)
                _record(result, "teacher_cross_class_denied", denied.status_code in (403, 404),
                        f"HTTP {denied.status_code}")
            snapshots = client.get(f"/api/v1/gradebooks/offerings/{offering_id}/snapshots", headers=th)
            _record(result, "teacher_snapshots_visible", snapshots.status_code == 200,
                    f"HTTP {snapshots.status_code}")
            exam_id = teacher.get("exam_id")
            if exam_id:
                proctor = client.get(f"/api/v1/exams/{exam_id}/proctor", headers=th)
                _record(result, "teacher_proctor_access", proctor.status_code == 200, f"HTTP {proctor.status_code}")
                assurance = client.get(f"/api/v1/exams/{exam_id}/assurance", headers=th)
                _record(result, "teacher_exam_assurance", assurance.status_code == 200, f"HTTP {assurance.status_code}")
                grades = client.get(f"/api/v1/exams/{exam_id}/grades", headers=th)
                _record(result, "teacher_grades_visible", grades.status_code == 200, f"HTTP {grades.status_code}")

        # ── Student ─────────────────────────────────────────────
        student = manifest["student"]
        student_token = _login(client, student["username"], student["password"])
        _record(result, "student_login", bool(student_token))
        if student_token:
            sh = _auth(student_token)
            record_resp = client.get(f"/api/v1/experiments/records/{student['record_id']}", headers=sh)
            _record(result, "student_record_visible", record_resp.status_code == 200, f"HTTP {record_resp.status_code}")
            owning = client.get(f"/api/v1/offerings/{student['offering_id']}", headers=sh)
            _record(result, "student_offering_visible", owning.status_code == 200, f"HTTP {owning.status_code}")
            if record_resp.is_success and student.get("execute"):
                revision = record_resp.json().get("record_revision", 1)
                cell_id = student.get("cell_id") or "c1"
                execute = client.post(
                    f"/api/v1/experiments/records/{student['record_id']}/cells/{cell_id}/execute",
                    headers=sh, json={"code": student.get("code") or "print('three-role-ok')"},
                )
                _record(result, "student_cell_execute", execute.status_code in (200, 201, 202),
                        f"HTTP {execute.status_code}")
            if record_resp.is_success and student.get("submit"):
                revision = record_resp.json().get("record_revision", 1)
                request_id = str(uuid.uuid4())
                submit = client.post(
                    f"/api/v1/experiments/records/{student['record_id']}/submit", headers=sh,
                    json={"client_request_id": request_id, "expected_record_revision": revision},
                )
                _record(result, "student_formal_submit", submit.status_code in (200, 201),
                        f"HTTP {submit.status_code}")
                if submit.is_success:
                    submission_id = submit.json().get("id")
                    if submission_id:
                        poll = client.get(f"/api/v1/labs/submissions/{submission_id}", headers=sh)
                        _record(result, "student_submission_poll", poll.status_code == 200,
                                f"HTTP {poll.status_code}")
                        payload = poll.json() if poll.is_success else {}
                        result["submission"] = {"id": submission_id,
                                                "run_status": (payload.get("run") or {}).get("status")}
            exam_id = student.get("exam_id")
            if exam_id:
                grade = client.get(f"/api/v1/exams/{exam_id}/my-grade", headers=sh)
                _record(result, "student_my_grade", grade.status_code == 200, f"HTTP {grade.status_code}")

        # ── History (transfer / retake) ─────────────────────────
        for sample in manifest.get("history") or []:
            token = _login(client, sample["username"], sample["password"])
            label = sample.get("kind", "history") + ":" + sample["username"]
            _record(result, f"{label}_login", bool(token))
            if not token:
                continue
            hh = _auth(token)
            current = client.get(f"/api/v1/offerings/{sample['current_offering_id']}", headers=hh)
            _record(result, f"{label}_current_offering", current.status_code == 200, f"HTTP {current.status_code}")
            old_id = sample.get("old_offering_id")
            if old_id and old_id != sample["current_offering_id"]:
                old = client.get(f"/api/v1/offerings/{old_id}", headers=hh)
                _record(result, f"{label}_old_offering_denied", old.status_code in (403, 404),
                        f"HTTP {old.status_code}")
            records = client.get("/api/v1/experiments/records", headers=hh)
            if records.is_success:
                items = records.json().get("items") or []
                allowed_offerings = {sample["current_offering_id"]}
                if old_id and not sample.get("hide_old_offering", True):
                    allowed_offerings.add(old_id)
                leaks = [r.get("id") for r in items if r.get("offering_id") not in allowed_offerings]
                _record(result, f"{label}_history_scope", not leaks, f"leaks={leaks[:5]}")
    result["ok"] = not result["errors"]
    return result


def run_browser_acceptance(base_url: str, *, timeout: int = 600) -> dict:
    frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    npx = "npx.cmd" if os.name == "nt" else "npx"
    spec = frontend_dir / "e2e" / "three-roles-acceptance.spec.js"
    if not spec.exists():
        return {"ok": False, "skipped": True, "detail": "缺少 e2e/three-roles-acceptance.spec.js"}
    env = os.environ.copy()
    env["E2E_BASE_URL"] = base_url
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [npx, "playwright", "test", "e2e/three-roles-acceptance.spec.js", "--reporter=line"],
            cwd=str(frontend_dir), env=env, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "skipped": True, "detail": type(exc).__name__}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "stdout_tail": (proc.stdout or "")[-1500:],
        "stderr_tail": (proc.stderr or "")[-1500:],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--with-browser", action="store_true")
    parser.add_argument("--plan", action="store_true", help="仅打印验收步骤与前提，不发请求")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.plan:
        plan = {
            "ok": True,
            "steps": [
                "管理员：登录 → 用户分页 → 行政班/名单 → 审计/监控入口 → 建班导入（由 Playwright 覆盖真实表单）",
                "教师：登录 → 教学班切换 → 授予范围内授课详情 → 跨班拒绝 → 成绩簿快照可见 → 监考/保障/成绩页",
                "学生：登录 → 运行单元格 → 正式提交 → 轮询提交结果 → 查看本人成绩",
                "历史样本：转班/重修学生在当前授课可访问，旧授课越权拒绝且记录列表不泄露历史归属",
                "浏览器：Playwright 三端桌面与移动视口检查（--with-browser）",
            ],
            "required_manifest_fields": ["base_url", "admin{username,password}", "teacher{username,password,offering_id}",
                                         "student{username,password,offering_id,record_id}"],
        }
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    if not args.manifest:
        print(json.dumps({"ok": False, "errors": ["需要 --manifest 或 --plan"]}, ensure_ascii=False))
        return 2
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if args.base_url:
        manifest["base_url"] = args.base_url
    report: dict[str, Any] = {"ok": False, "api": None, "browser": None, "errors": []}
    try:
        report["api"] = run_api_acceptance(manifest, timeout=args.timeout)
        report["errors"].extend(report["api"]["errors"])
        if args.with_browser:
            report["browser"] = run_browser_acceptance(manifest["base_url"])
            if not report["browser"].get("ok") and not report["browser"].get("skipped"):
                report["errors"].append("browser_acceptance_failed")
        report["ok"] = not report["errors"] and (not args.with_browser or bool(report["browser"].get("ok")))
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "errors": report["errors"]}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
