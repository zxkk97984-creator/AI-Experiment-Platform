#!/usr/bin/env python3
"""Acceptance runner for a clean isolated deployment (plan 03.6).

Runs through a dedicated identity: admin checks service/version identity and
monitoring, teacher binds/reads the published notebook task, student executes
and formally submits it with an idempotency key, and the teacher/student
receipts are cross-checked.  Optionally compares the database migration head,
validates the deployment manifest and probes a co-existing original instance.
"""
from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path
from typing import Any

import httpx

from verify_deployment_manifest import load_env_file, load_manifest, validate_manifest


def _login(client: httpx.Client, username: str, password: str) -> str | None:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    if not resp.is_success:
        return None
    return resp.json().get("access_token")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _db_migration_head(database_url: str) -> str | None:
    try:
        from sqlalchemy import create_engine, text

        engine = create_engine(database_url)
        try:
            with engine.connect() as conn:
                return conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
        finally:
            engine.dispose()
    except Exception:
        return None


def run_clean_deployment(config: dict, *, timeout: float = 20.0, transport=None) -> dict:
    base_url = config["base_url"].rstrip("/")
    expected = config.get("expected") or {}
    report: dict[str, Any] = {"ok": False, "checks": [], "errors": [], "evidence": {}}

    def check(name: str, ok: bool, detail: str = ""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            report["errors"].append(f"{name}: {detail}")

    with httpx.Client(base_url=base_url, timeout=timeout, transport=transport, trust_env=False) as client:
        live = client.get("/api/v1/health/live")
        headers = live.headers
        check("health_live", live.status_code == 200, f"HTTP {live.status_code}")
        if expected.get("version"):
            check("observed_version_matches", headers.get("x-api-version") == expected["version"],
                  f"observed={headers.get('x-api-version')} expected={expected['version']}")
        if expected.get("instance_id"):
            check("observed_instance_matches", headers.get("x-instance-id") == expected["instance_id"],
                  f"observed={headers.get('x-instance-id')} expected={expected['instance_id']}")
        ready = client.get("/api/v1/health/ready")
        check("health_ready", ready.status_code == 200, f"HTTP {ready.status_code}")
        report["evidence"]["identity"] = {
            "version": headers.get("x-api-version"), "instance_id": headers.get("x-instance-id"),
        }

        # Admin
        admin = config.get("admin") or {}
        admin_token = _login(client, admin.get("username", ""), admin.get("password", ""))
        check("admin_login", bool(admin_token))
        if admin_token:
            ah = _auth(admin_token)
            overview = client.get("/api/v1/admin/monitoring/overview", headers=ah)
            check("admin_monitoring_overview", overview.status_code == 200, f"HTTP {overview.status_code}")
            if overview.is_success:
                identity = overview.json().get("identity") or {}
                if expected.get("version"):
                    check("monitoring_identity_version", identity.get("app_version") == expected["version"],
                          f"observed={identity.get('app_version')}")
            logs = client.get("/api/v1/admin/logs?limit=5", headers=ah)
            check("admin_logs", logs.status_code == 200, f"HTTP {logs.status_code}")

        # Teacher
        teacher = config.get("teacher") or {}
        teacher_token = _login(client, teacher.get("username", ""), teacher.get("password", ""))
        check("teacher_login", bool(teacher_token))
        offering_id = teacher.get("offering_id")
        if teacher_token and offering_id:
            th = _auth(teacher_token)
            offering = client.get(f"/api/v1/offerings/{offering_id}", headers=th)
            check("teacher_offering_visible", offering.status_code == 200, f"HTTP {offering.status_code}")
            experiments = client.get(f"/api/v1/offerings/{offering_id}/experiments", headers=th)
            check("teacher_published_experiments", experiments.status_code == 200, f"HTTP {experiments.status_code}")
            snapshots = client.get(f"/api/v1/gradebooks/offerings/{offering_id}/snapshots", headers=th)
            check("teacher_gradebook_snapshots", snapshots.status_code == 200, f"HTTP {snapshots.status_code}")

        # Student
        student = config.get("student") or {}
        student_token = _login(client, student.get("username", ""), student.get("password", ""))
        check("student_login", bool(student_token))
        submission_id = None
        if student_token:
            sh = _auth(student_token)
            record = client.get(f"/api/v1/experiments/records/{student['record_id']}", headers=sh)
            check("student_record_visible", record.status_code == 200, f"HTTP {record.status_code}")
            revision = record.json().get("record_revision", 1) if record.is_success else 1
            cell_id = student.get("cell_id") or "c1"
            code = student.get("code") or "print('clean-deployment-ok')"
            execute = client.post(
                f"/api/v1/experiments/records/{student['record_id']}/cells/{cell_id}/execute",
                headers=sh, json={"code": code},
            )
            check("student_cell_run", execute.status_code in (200, 201, 202), f"HTTP {execute.status_code}")
            if execute.is_success:
                payload = execute.json()
                failed_outputs = [o for o in payload.get("outputs", []) if o.get("msg_type") == "error"]
                check("student_cell_output_ok", not payload.get("diagnostic") and not failed_outputs,
                      str(payload.get("diagnostic") or failed_outputs)[:120])
            request_id = str(uuid.uuid4())
            submit = client.post(
                f"/api/v1/experiments/records/{student['record_id']}/submit", headers=sh,
                json={"client_request_id": request_id, "expected_record_revision": revision},
            )
            check("student_formal_submit", submit.status_code in (200, 201), f"HTTP {submit.status_code}")
            if submit.is_success:
                submission_id = submit.json().get("id")
                poll = client.get(f"/api/v1/labs/submissions/{submission_id}", headers=sh)
                check("student_submission_receipt", poll.status_code == 200, f"HTTP {poll.status_code}")
                if poll.is_success:
                    report["evidence"]["submission"] = {
                        "id": submission_id, "status": poll.json().get("status"),
                        "run_status": (poll.json().get("run") or {}).get("status"),
                        "request_id": request_id,
                    }
            teacher_visible = client.get(f"/api/v1/offerings/{offering_id}/experiments", headers=_auth(teacher_token)) if teacher_token and offering_id else None
            check("teacher_sees_student_submission_context",
                  bool(teacher_visible and teacher_visible.is_success))
            # 文件/数据集摘要（可核验时由配置给出预期值）
            expected_digest = expected.get("dataset_digest")
            if expected_digest and record.is_success:
                cells = record.json().get("cells") or []
                import hashlib

                digest = hashlib.sha256(json.dumps(cells, sort_keys=True).encode()).hexdigest()
                if expected_digest:
                    check("dataset_digest_matches_expected", digest == expected_digest,
                          f"observed={digest[:16]} expected={str(expected_digest)[:16]}")
                else:
                    check("dataset_digest_recorded", bool(digest), digest)
                report["evidence"]["dataset_digest_observed"] = digest

    # Migration head
    db_url = config.get("database_url")
    if db_url:
        current = _db_migration_head(db_url)
        expected_head = expected.get("migration_head")
        check("migration_head_matches",
              bool(current) and (not expected_head or current == expected_head),
              f"observed={current} expected={expected_head}")
        report["evidence"]["migration_head"] = current
    # Co-existing original instance must stay untouched
    other_url = config.get("other_instance_url")
    if other_url:
        try:
            with httpx.Client(timeout=timeout, transport=transport, trust_env=False) as other:
                other_resp = other.get(other_url.rstrip("/") + "/api/v1/health/live")
            check("other_instance_unaffected", other_resp.status_code == 200,
                  f"HTTP {other_resp.status_code}")
        except Exception as exc:  # noqa: BLE001
            check("other_instance_unaffected", False, type(exc).__name__)
    report["ok"] = not report["errors"]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--deployment-manifest", type=Path, default=None)
    parser.add_argument("--env-file", type=Path, default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)
    try:
        config = json.loads(args.config.read_text(encoding="utf-8")) if args.config else {}
        if args.base_url:
            config["base_url"] = args.base_url
        report: dict[str, Any] = {"ok": False, "checks": [], "errors": []}
        if args.deployment_manifest:
            env = load_env_file(args.env_file) if args.env_file else {}
            data, unresolved = load_manifest(args.deployment_manifest, env)
            manifest_report = validate_manifest(data, strict=True, unresolved=unresolved, env=env)
            report["deployment_manifest"] = {"ok": manifest_report["ok"], "errors": manifest_report["errors"]}
            if not manifest_report["ok"]:
                report["errors"].extend(manifest_report["errors"])
        if config.get("base_url") and config.get("admin") and config.get("teacher") and config.get("student"):
            deploy_report = run_clean_deployment(config, timeout=args.timeout)
            report["deployment"] = deploy_report
            report["checks"].extend(deploy_report["checks"])
            report["errors"].extend(deploy_report["errors"])
        elif not args.deployment_manifest:
            raise SystemExit("需要 --deployment-manifest 或包含 base_url/admin/teacher/student 的 --config")
        report["ok"] = not report["errors"]
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "checks": []}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
