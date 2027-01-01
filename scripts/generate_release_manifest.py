#!/usr/bin/env python3
"""Generate a release manifest tying code, CI, images, schema, config and
runtime replicas together (plan 08.1).

Collects git/CI identity, single Alembic head + current DB revision, public
config digest, expected service roles/queues, actual worker heartbeat replicas
(when a database is reachable) and optional capacity/backup evidence summaries.
Detects protocol/queue/version mismatches and stale residual replicas.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

EXPECTED_SERVICES = [
    {"name": "api", "role": "api", "queues": []},
    {"name": "worker", "role": "judge", "queues": ["judge_queue_name", "exam_queue"]},
    {"name": "ai-worker", "role": "ai", "queues": ["ai_queue_name", "ai_setup_queue_name"]},
    {"name": "kernel-worker", "role": "kernel", "queues": ["kernel-executions(pubsub)"]},
    {"name": "lab-worker", "role": "lab", "queues": ["lab-runs(pubsub)"]},
    {"name": "practice-worker", "role": "practice", "queues": ["practice_judge_queue_name", "practice_ai_queue_name"]},
    {"name": "account-worker", "role": "account", "queues": ["account-batches(pubsub)"]},
    {"name": "environment-builder", "role": "environment_builder", "queues": ["env_build_queue_name"]},
]


def _run(argv: list[str], *, cwd: Path = ROOT, timeout: float = 20.0) -> str:
    try:
        proc = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def git_info(repo_root: Path = ROOT) -> dict:
    sha = _run(["git", "rev-parse", "HEAD"], cwd=repo_root) or os.environ.get("DAI_GIT_SHA", "unknown")
    branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root) or ""
    status = _run(["git", "status", "--porcelain"], cwd=repo_root)
    return {
        "git_sha": sha,
        "branch": branch,
        "dirty": bool(status),
        "ci": {
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_url": (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                        f"{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/{os.environ.get('GITHUB_RUN_ID')}")
            if os.environ.get("GITHUB_RUN_ID") else None,
            "conclusion": os.environ.get("DAI_CI_CONCLUSION") or None,
        },
    }


def alembic_info(backend_dir: Path = BACKEND) -> dict:
    heads: list[str] = []
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        heads = list(ScriptDirectory.from_config(cfg).get_heads())
    except Exception as exc:  # noqa: BLE001
        return {"heads": [], "error": type(exc).__name__, "single_head": False}
    return {"heads": sorted(heads), "single_head": len(heads) == 1}


def _settings_for(env_file: str | None = None):
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from app.config import Settings, get_settings

    if env_file:
        return Settings(_env_file=None, **{k: v for k, v in Settings(_env_file=env_file).model_dump().items()})
    try:
        return get_settings()
    except Exception:
        return Settings()


def expected_queues(settings) -> dict:
    return {
        "judge_queue_name": getattr(settings, "judge_queue_name", "judge:queue"),
        "exam_queue": "judge:exam:queue",
        "ai_queue_name": getattr(settings, "ai_queue_name", "judge:ai:queue"),
        "ai_setup_queue_name": getattr(settings, "ai_setup_queue_name", "judge:ai:setup:queue"),
        "practice_judge_queue_name": getattr(settings, "practice_judge_queue_name", "practice:judge:queue"),
        "practice_ai_queue_name": getattr(settings, "practice_ai_queue_name", "practice:ai:queue"),
        "env_build_queue_name": getattr(settings, "env_build_queue_name", "environment:build:queue"),
    }


def _instance_filter(db, column, instance_id: str):
    """Match deployment IDs exactly, including on case-insensitive MySQL tables."""
    match = column == instance_id
    if db.get_bind().dialect.name in {"mysql", "mariadb"}:
        from sqlalchemy import cast, literal
        from sqlalchemy.dialects.mysql import BINARY

        # Retain the indexed predicate, then exclude collation-equivalent IDs
        # before sorting or limiting the backup evidence.
        match = match & (cast(column, BINARY) == cast(literal(instance_id), BINARY))
    return match


def audit_replicas(db, settings, *, expected_version: str) -> dict:
    """Inspect worker heartbeats for queue/version mismatches and residual replicas."""
    from sqlalchemy import select

    from app.models import OpsWorkerHeartbeat
    from app.services.instance_identity import get_instance_identity
    from app.services.worker_heartbeat import WORKER_ROLES, classify_worker_health, role_enabled

    queues = expected_queues(settings)
    judge_queues = {queues["judge_queue_name"], queues["exam_queue"]}
    if not getattr(settings, "ai_ready", False):
        # judge worker intentionally drains formal AI grades to manual review
        # (zero outbound) when AI is not configured, as documented in judge_worker.
        judge_queues.add(queues["ai_queue_name"])
    expected_by_role = {"judge": judge_queues,
                        "ai": {queues["ai_queue_name"], queues["ai_setup_queue_name"]},
                        "kernel": {"kernel-executions"}, "lab": {"lab-runs"},
                        "practice": {queues["practice_judge_queue_name"], queues["practice_ai_queue_name"]},
                        "account": {"account-batches"},
                        "environment_builder": {queues["env_build_queue_name"]}}
    instance_id = get_instance_identity(settings).instance_id
    rows = db.scalars(select(OpsWorkerHeartbeat).where(
        _instance_filter(db, OpsWorkerHeartbeat.instance_id, instance_id)
    )).all()
    now = datetime.now(timezone.utc)
    replicas = []
    issues = []
    for row in rows:
        info = classify_worker_health(row, now=now, settings=settings)
        role_queues = set(row.queues) if isinstance(row.queues, list) else set()
        expected_q = expected_by_role.get(row.role, set())
        queue_mismatch = not expected_q or role_queues != expected_q
        version_mismatch = not (expected_version or "").strip() or row.app_version != expected_version
        stale_residual = info["state"] == "offline" and row.stopped_at is None
        entry = {
            "role": row.role, "instance_id": row.instance_id, "boot_id": row.boot_id,
            "app_version": row.app_version, "git_sha": row.git_sha, "state": info["state"],
            "queues": sorted(role_queues), "heartbeat_at": info["heartbeat_at"],
            "queue_mismatch": queue_mismatch, "version_mismatch": version_mismatch,
            "residual_process": stale_residual,
        }
        replicas.append(entry)
        if info["alive"] and queue_mismatch:
            if not expected_q:
                issues.append(f"发现未识别的在线角色 {row.role}")
            if role_queues - expected_q:
                issues.append(f"角色 {row.role} 消费了非预期队列: {sorted(role_queues - expected_q)}")
            if expected_q - role_queues:
                issues.append(f"角色 {row.role} 缺少预期队列: {sorted(expected_q - role_queues)}")
        if info["alive"] and version_mismatch:
            issues.append(f"角色 {row.role} 运行版本 {row.app_version} 与目标 {expected_version} 不一致")
        if stale_residual:
            issues.append(f"发现残留进程心跳（角色 {row.role} boot={row.boot_id[:8]} 已离线未记录停止）")
    for role in WORKER_ROLES:
        if role_enabled(role, settings) and not any(r["role"] == role and r["state"] in ("idle", "busy") for r in replicas):
            issues.append(f"预期启用的角色 {role} 没有在线副本")
    return {"checked": True, "instance_id": instance_id, "replicas": replicas, "issues": issues,
            "expected_roles": [r for r in WORKER_ROLES if role_enabled(r, settings)]}


def _latest_backup(db, instance_id: str) -> dict | None:
    try:
        from sqlalchemy import select

        from app.models import OpsBackupHeartbeat

        rows = db.scalars(
            select(OpsBackupHeartbeat).where(_instance_filter(db, OpsBackupHeartbeat.instance_id, instance_id))
            .order_by(OpsBackupHeartbeat.reported_at.desc()).limit(50)
        ).all()
    except Exception:
        return None
    latest = {}
    for row in rows:
        latest.setdefault(row.kind, {
            "batch_id": row.batch_id, "status": row.status,
            "reported_at": row.reported_at.isoformat() if row.reported_at else None,
            "recovery_point_id": row.recovery_point_id,
        })
    return latest


def generate_release_manifest(*, repo_root: Path = ROOT, db=None, settings=None,
                              env_file: str | None = None, capacity_report: Path | None = None,
                              target_version: str | None = None) -> dict:
    settings = settings or _settings_for(env_file)
    git = git_info(repo_root)
    alembic = alembic_info(repo_root / "backend")
    try:
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))
        from app.services.instance_identity import public_config, public_config_digest

        config_digest = public_config_digest(settings)
        config_public = public_config(settings)
    except Exception as exc:  # noqa: BLE001
        config_digest = None
        config_public = {}
        alembic["config_error"] = type(exc).__name__
    version = target_version or getattr(settings, "app_version", "1.0.0")
    images = {key: os.environ.get(env, "") for key, env in (
        ("backend", "DAI_BACKEND_IMAGE"), ("frontend", "DAI_FRONTEND_IMAGE"),
        ("judge", "DAI_JUDGE_IMAGE"), ("kernel", "DAI_KERNEL_IMAGE"),
        ("mysql", "DAI_MYSQL_IMAGE"), ("redis", "DAI_REDIS_IMAGE"),
        ("basic_environment_digest", "DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST"),
    )}
    import re
    pinned = {name: bool(re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}|sha256:[0-9a-f]{64}", ref or ""))
              and not re.search(r"sha256:(0{64}|1{64})", ref or "") for name, ref in images.items()}
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "target_version": version,
        "code": git,
        "config": {"digest": config_digest, "public": config_public},
        "database": alembic,
        "images": images,
        "images_pinned": pinned,
        "services": [{"name": s["name"], "role": s["role"],
                      "queues": [expected_queues(settings).get(q, q) for q in s["queues"]],
                      "enabled": (s["role"] == "api" or s["name"] != "ai-worker" or bool(getattr(settings, "ai_enabled", False)))}
                     for s in EXPECTED_SERVICES],
        "queues": expected_queues(settings),
        "environment": {
            "environment": getattr(settings, "environment", "development"),
            "ai_enabled": bool(getattr(settings, "ai_enabled", False)),
            "ai_allowed_modules": sorted(getattr(settings, "ai_allowed_module_set", set())),
            "storage_backend": getattr(settings, "storage_backend", "local"),
        },
        "backup": None,
        "capacity_report": None,
        "replicas": {"checked": False, "replicas": [], "issues": ["replica_audit_not_run:no_database"]},
    }
    if db is not None:
        try:
            manifest["replicas"] = audit_replicas(db, settings, expected_version=version)
            manifest["backup"] = _latest_backup(db, manifest["replicas"]["instance_id"])
        except Exception as exc:  # noqa: BLE001
            manifest["replicas"] = {"checked": False, "replicas": [], "issues": [f"replica_audit_error:{type(exc).__name__}"]}
    if capacity_report and Path(capacity_report).is_file():
        try:
            cap = json.loads(Path(capacity_report).read_text(encoding="utf-8"))
            manifest["capacity_report"] = {
                "path": str(capacity_report),
                "targets": cap.get("targets"),
                "students": cap.get("students") or cap.get("authenticated_students"),
                "generated_at": cap.get("generated_at"),
            }
        except Exception:
            manifest["capacity_report"] = {"path": str(capacity_report), "error": "unreadable"}
    checks = {
        "single_alembic_head": bool(alembic.get("single_head")),
        "config_digest_present": bool(config_digest),
        "images_pinned": all(pinned.values()),
        "replica_mismatches": manifest["replicas"]["checked"] and not manifest["replicas"]["issues"],
    }
    manifest["checks"] = checks
    manifest["ok"] = all(checks.values())
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", default=None)
    parser.add_argument("--target-version", default=None)
    parser.add_argument("--capacity-report", type=Path, default=None)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--require-ok", action="store_true")
    args = parser.parse_args(argv)
    try:
        # An environment URL must run the exact same audit as --database-url.
        # Do not silently certify an offline report if imports/queries fail.
        database_url = args.database_url or os.environ.get("DAI_DATABASE_URL")
        with ExitStack() as stack:
            db = None
            if database_url:
                if str(BACKEND) not in sys.path:
                    sys.path.insert(0, str(BACKEND))
                os.environ["DAI_DATABASE_URL"] = database_url
                from sqlalchemy import create_engine
                from sqlalchemy.orm import Session

                try:
                    engine = create_engine(database_url)
                except Exception as exc:
                    # Driver errors can include part of an invalid connection string.
                    raise ValueError(f"database_setup_error:{type(exc).__name__}") from None
                stack.callback(engine.dispose)
                db = stack.enter_context(Session(engine))
            manifest = generate_release_manifest(
                env_file=args.env_file, db=db, capacity_report=args.capacity_report,
                target_version=args.target_version,
            )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(json.dumps({"ok": manifest["ok"], "checks": manifest["checks"],
                          "output": str(args.output)}, ensure_ascii=False))
        return 0 if (manifest["ok"] or not args.require_ok) else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
