#!/usr/bin/env python3
"""Restore a recovery point into an isolated environment and audit it (plan 04.4).

Safety gates: disposable target markers, fresh/empty target directory, free
space check, explicit consumer-paused confirmation, and file digest/decryption
verification before anything touches the target database.  After restore it
runs a read-only post-restore audit (sessions, leases, pending tasks, old
containers) and, when Redis freshness cannot be proven, invalidates all
existing sessions by bumping session_version.  It never starts consumers.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from backup_consistent import decrypt_file, load_encryption_key, sha256_file  # noqa: E402

SAFE_TARGET_MARKERS = ("isolated", "restore", "drill", "test", "disposable", "restore_drill", "recovery")


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key_from_args(args):
    if getattr(args, "key_file", None):
        return load_encryption_key(Path(args.key_file).read_text(encoding="utf-8"))
    if getattr(args, "key_env", None):
        value = __import__("os").environ.get(args.key_env, "")
        if not value:
            raise ValueError(f"环境变量 {args.key_env} 未设置")
        return load_encryption_key(value)
    return None


def validate_target(args, manifest: dict) -> list[str]:
    errors = []
    db_url = args.target_database_url or ""
    if not db_url:
        errors.append("必须显式指定 --target-database-url")
    elif not db_url.startswith("sqlite"):
        lowered = db_url.lower()
        if not any(marker in lowered for marker in SAFE_TARGET_MARKERS):
            errors.append("目标数据库名必须包含 isolated/restore/drill/test/disposable 标记")
        parsed = urlparse(db_url)
        if parsed.path.lstrip("/") == str((manifest.get("database") or {}).get("database") or ""):
            errors.append("目标数据库不能与被恢复源数据库同名")
    target_dir = Path(args.target_dir)
    if target_dir.exists():
        if any(target_dir.iterdir()):
            errors.append("目标目录必须为空或不存在，避免覆盖既有环境")
    try:
        free = shutil.disk_usage(target_dir.parent if target_dir.parent.exists() else Path(".")).free
        required = int(manifest.get("total_plaintext_bytes") or 0) * 2 + 512 * 1024 * 1024
        if free < required:
            errors.append(f"目标磁盘可用空间不足（需要约 {required // (1024 * 1024)} MiB）")
    except OSError:
        errors.append("无法检查目标磁盘空间")
    if not args.audit_only:
        if not args.confirm_isolated_target:
            errors.append("必须显式 --confirm-isolated-target 确认目标为隔离可丢弃环境")
        if not args.confirm_consumers_paused:
            errors.append("必须显式 --confirm-consumers-paused 确认已暂停 API 写入、消费与调度")
    return errors


def _record_heartbeat(args, manifest: dict, kind: str, status: str, summary: dict) -> dict:
    if not getattr(args, "api_url", None):
        return {"reported": False, "reason": "未配置 --api-url"}
    token = __import__("os").environ.get(getattr(args, "report_token_env", "") or "DAI_OPS_REPORT_TOKEN", "")
    if not token:
        return {"reported": False, "reason": "上报令牌未设置"}
    import urllib.request

    payload = {
        "batch_id": f"{manifest.get('recovery_point_id')}-{kind}",
        "kind": kind, "recovery_point_id": manifest.get("recovery_point_id"),
        "status": status, "manifest_digest": manifest.get("manifest_self_sha256"),
        "summary": summary,
    }
    req = urllib.request.Request(
        f"{args.api_url.rstrip('/')}/api/v1/admin/monitoring/backup-heartbeats",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Ops-Report-Token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return {"reported": 200 <= resp.status < 300}
    except Exception as exc:  # noqa: BLE001
        return {"reported": False, "reason": type(exc).__name__}


def restore_files(manifest: dict, base_dir: Path, target_dir: Path, key: bytes | None) -> dict:
    restored = []
    errors = []
    for entry in manifest.get("files", []):
        rel = entry.get("relative_path")
        if not rel:
            continue
        source = (base_dir / rel).resolve()
        if base_dir.resolve() not in source.parents:
            errors.append(f"非法清单位置: {rel}")
            continue
        if not source.is_file():
            errors.append(f"恢复点缺少文件: {rel}")
            continue
        area = str(entry.get("area") or "files")
        if area == "database":
            dest = target_dir / "database" / Path(str(entry.get("source_name") or Path(rel).name)).name
            if dest.name.endswith(".enc"):
                dest = dest.with_suffix("")
        else:
            source_name = str(entry.get("source_name") or "").replace("\\", "/").lstrip("/")
            if ".." in Path(source_name).parts:
                errors.append(f"不安全的对象路径: {source_name}")
                continue
            dest = target_dir / "files" / area / source_name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if entry.get("encrypted"):
                if key is None:
                    errors.append(f"缺少解密密钥: {rel}")
                    continue
                if entry.get("encrypted_sha256") and sha256_file(source) != entry["encrypted_sha256"]:
                    errors.append(f"密文摘要不匹配: {rel}")
                    continue
                info = decrypt_file(source, dest, key)
                if info["sha256"] != entry.get("sha256"):
                    errors.append(f"解密内容摘要不匹配: {rel}")
                    continue
            else:
                if sha256_file(source) != entry.get("sha256"):
                    errors.append(f"文件摘要不匹配: {rel}")
                    continue
                shutil.copy2(source, dest)
            restored.append({"area": area, "path": str(dest), "sha256": entry.get("sha256"),
                             "size": entry.get("size")})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"恢复失败 {rel}: {type(exc).__name__}")
    return {"ok": not errors, "errors": errors, "restored": restored}


def restore_database(manifest: dict, target_dir: Path, target_url: str) -> dict:
    db_meta = manifest.get("database") or {}
    engine = db_meta.get("engine")
    if engine == "sqlite":
        candidate = target_dir / "database" / "database.sqlite"
        if not candidate.is_file():
            matches = list((target_dir / "database").glob("*.sqlite*"))
            candidate = matches[0] if matches else candidate
        if not candidate.is_file():
            return {"ok": False, "errors": ["恢复点缺少 SQLite 数据库文件"]}
        if not target_url.startswith("sqlite:///"):
            return {"ok": False, "errors": ["SQLite 恢复点只能恢复到 sqlite 目标"], }
        target_path = Path(target_url[len("sqlite:///"):])
        if target_path.exists() and target_path.stat().st_size > 0:
            return {"ok": False, "errors": ["目标 SQLite 数据库已存在且非空，拒绝覆盖"]}
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate, target_path)
        return {"ok": True, "errors": [], "target": str(target_path), "bytes": target_path.stat().st_size}
    if engine == "mysql":
        dump = target_dir / "database" / "mysql.sql"
        if not dump.is_file():
            return {"ok": False, "errors": ["恢复点缺少 MySQL dump"]}
        mysql = shutil.which("mysql")
        if not mysql:
            return {"ok": False, "errors": ["mysql 客户端不可用"]}
        parsed = urlparse(target_url)
        target_db = parsed.path.lstrip("/")
        source_db = str(db_meta.get("database") or "")
        sql = dump.read_text(encoding="utf-8", errors="replace")
        if source_db and source_db != target_db:
            sql = re.sub(rf"(?i)(CREATE DATABASE[^;]*?)`?{re.escape(source_db)}`?", rf"\1`{target_db}`", sql, count=1)
            sql = re.sub(rf"(?i)(USE\s+)`?{re.escape(source_db)}`?", rf"\1`{target_db}`", sql, count=1)
        env = __import__("os").environ.copy()
        env["MYSQL_PWD"] = unquote(parsed.password or "")
        proc = subprocess.run(
            [mysql, "-h", parsed.hostname or "localhost", "-P", str(parsed.port or 3306),
             "-u", unquote(parsed.username or "root"), target_db],
            input=sql.encode("utf-8"), env=env, capture_output=True, timeout=3600,
        )
        if proc.returncode != 0:
            return {"ok": False, "errors": [proc.stderr.decode("utf-8", "replace")[:300]]}
        return {"ok": True, "errors": [], "target_database": target_db}
    return {"ok": False, "errors": [f"不支持的数据库引擎: {engine}"]}


def _connect(target_url: str):
    if target_url.startswith("sqlite:///"):
        path = target_url[len("sqlite:///"):]
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return "sqlite", conn
    import pymysql
    parsed = urlparse(target_url)
    conn = pymysql.connect(
        host=parsed.hostname or "localhost", port=parsed.port or 3306,
        user=unquote(parsed.username or ""), password=unquote(parsed.password or ""),
        database=parsed.path.lstrip("/"), cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )
    return "mysql", conn


def post_restore_audit(target_url: str, manifest: dict, *, invalidate_sessions: bool,
                       keep_sessions: bool) -> dict:
    dialect, conn = _connect(target_url)
    audit: dict = {"checked_at": _iso(), "dialect": dialect}

    def query(sql: str, params=()):
        if dialect == "sqlite":
            cur = conn.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
        with conn.cursor() as cur:
            cur.execute(sql.replace("%s", "%s"), params)
            return list(cur.fetchall())

    def scalar(sql: str) -> int:
        rows = query(sql)
        if not rows:
            return 0
        return int(list(rows[0].values())[0] or 0)

    # sessions / revocation freshness
    user_count = scalar("SELECT COUNT(*) AS n FROM users")
    redis_info = manifest.get("redis") or {}
    redis_restored = redis_info.get("strategy") == "rdb_snapshot" and not manifest.get("redis_freshness_unknown", False)
    should_invalidate = invalidate_sessions or (not keep_sessions and not redis_restored)
    invalidated = 0
    if should_invalidate:
        try:
            if dialect == "sqlite":
                cur = conn.execute("UPDATE users SET session_version = session_version + 1")
                invalidated = cur.rowcount
                conn.commit()
            else:
                with conn.cursor() as cur:
                    invalidated = cur.execute("UPDATE users SET session_version = session_version + 1")
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            audit["session_error"] = type(exc).__name__
    audit["sessions"] = {
        "users": user_count,
        "redis_strategy": redis_info.get("strategy"),
        "invalidated_users": int(invalidated or 0),
        "old_sessions_revoked": bool(should_invalidate),
        "reason": "Redis 撤销记录新鲜度无法证明，已使旧会话整体失效" if should_invalidate else "保留恢复点会话状态",
    }
    # leases
    try:
        audit["scheduler_leases"] = query("SELECT task_name, owner_id, lease_until FROM scheduler_leases")
    except Exception:
        audit["scheduler_leases"] = []
    try:
        audit["lab_resource_leases"] = query(
            "SELECT key, kind, expires_at FROM lab_resource_leases WHERE key <> '__lab_resource_lock__'"
        )
    except Exception:
        audit["lab_resource_leases"] = []
    pending = {}
    for name, sql in {
        "assignment_submissions": "SELECT COUNT(*) AS n FROM submissions WHERE grading_status IN ('queued','running')",
        "exam_answers": "SELECT COUNT(*) AS n FROM exam_answers WHERE grading_status IN ('queued','running')",
        "code_grades": "SELECT COUNT(*) AS n FROM code_grades WHERE status IN ('pending','queued','running')",
        "lab_runs": "SELECT COUNT(*) AS n FROM lab_runs WHERE status IN ('queued','running','recovering')",
        "kernel_executions": "SELECT COUNT(*) AS n FROM kernel_executions WHERE status IN ('queued','running')",
        "admin_batches": "SELECT COUNT(*) AS n FROM admin_batches WHERE status IN ('queued','preparing','applying')",
        "environment_builds": "SELECT COUNT(*) AS n FROM environment_build_jobs WHERE status IN ('queued','building')",
    }.items():
        try:
            pending[name] = scalar(sql)
        except Exception:
            pending[name] = None
    audit["in_flight_tasks"] = pending
    try:
        proc = subprocess.run(
            ["docker", "ps", "-a", "--filter", f"label=dai.instance_id={manifest.get('instance_id', '')}",
             "--format", "{{.Names}}"], capture_output=True, text=True, timeout=5,
        )
        audit["old_containers"] = [line for line in proc.stdout.splitlines() if line] if proc.returncode == 0 else []
    except Exception:
        audit["old_containers"] = []
    audit["next_step"] = "保持消费者暂停；按 02.4 任务恢复逐类核对后，先开放读取再恢复消费与新写入"
    try:
        conn.close()
    except Exception:
        pass
    return audit


def run_restore(args) -> dict:
    started = time.monotonic()
    manifest_path = Path(args.manifest)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = Path(args.base_dir) if args.base_dir else manifest_path.parent
    errors = validate_target(args, manifest)
    if errors:
        return {"ok": False, "errors": errors, "target_dir": args.target_dir}
    key = _key_from_args(args)
    target_dir = Path(args.target_dir)
    report: dict = {"ok": False, "recovery_point_id": manifest.get("recovery_point_id"),
                    "target_dir": str(target_dir), "target_database": args.target_database_url,
                    "errors": []}
    if not args.audit_only:
        target_dir.mkdir(parents=True, exist_ok=True)
        files_report = restore_files(manifest, base_dir, target_dir, key)
        report["files"] = {"ok": files_report["ok"], "restored_count": len(files_report["restored"]),
                           "errors": files_report["errors"]}
        db_report = restore_database(manifest, target_dir, args.target_database_url)
        report["database"] = db_report
        report["errors"].extend(files_report["errors"])
        report["errors"].extend(db_report["errors"])
        if report["errors"]:
            report["elapsed_seconds"] = round(time.monotonic() - started, 2)
            return report
        report["ok"] = True
    else:
        report["ok"] = True
    # Redis: restore RDB if present and Redis data dir provided via env/flag
    if not args.audit_only and args.redis_data_dir and (manifest.get("redis") or {}).get("strategy") == "rdb_snapshot":
        rdb = target_dir / "files" / "redis" / "dump.rdb"
        if rdb.is_file():
            dest = Path(args.redis_data_dir)
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rdb, dest / "dump.rdb")
            report["redis"] = {"restored": True, "path": str(dest / "dump.rdb")}
    audit = post_restore_audit(
        args.target_database_url, manifest,
        invalidate_sessions=args.invalidate_sessions,
        keep_sessions=args.keep_sessions,
    )
    report["post_restore_audit"] = audit
    audit_path = target_dir / "post-restore-audit.json"
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        report["audit_file"] = str(audit_path)
    except OSError:
        pass
    report["elapsed_seconds"] = round(time.monotonic() - started, 2)
    report["elapsed_seconds_restore_audit"] = report["elapsed_seconds"]
    report["heartbeat"] = _record_heartbeat(
        args, manifest, kind="restore", status="ok" if report["ok"] else "failed",
        summary={"ok": report["ok"], "audit": audit.get("sessions")},
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--base-dir", default=None)
    parser.add_argument("--target-dir", required=True)
    parser.add_argument("--target-database-url", required=True)
    parser.add_argument("--key-file", default=None)
    parser.add_argument("--key-env", default=None)
    parser.add_argument("--confirm-isolated-target", action="store_true")
    parser.add_argument("--confirm-consumers-paused", action="store_true")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--invalidate-sessions", action="store_true")
    parser.add_argument("--keep-sessions", action="store_true")
    parser.add_argument("--redis-data-dir", default=None)
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--report-token-env", default="DAI_OPS_REPORT_TOKEN")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        report = run_restore(args)
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
