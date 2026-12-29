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
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from backup_consistent import decrypt_file, load_encryption_key, sha256_file  # noqa: E402
from backup_integrity import (  # noqa: E402
    load_manifest_file, resolved_under, safe_area, safe_relative_path, validate_manifest,
)
from backup_sync_and_verify import verify_files  # noqa: E402

SAFE_TARGET_MARKERS = (
    "isolated", "restore", "restored", "drill", "test", "testing",
    "disposable", "restore_drill", "recovery", "recover",
)


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _temp_sibling(dest: Path) -> Path:
    fd, name = tempfile.mkstemp(prefix=".dai-tmp-", suffix=".part", dir=str(dest.parent))
    os.close(fd)
    return Path(name)


def _key_from_args(args):
    if getattr(args, "key_file", None):
        return load_encryption_key(Path(args.key_file).read_text(encoding="utf-8"))
    if getattr(args, "key_env", None):
        value = os.environ.get(args.key_env, "")
        if not value:
            raise ValueError(f"环境变量 {args.key_env} 未设置")
        return load_encryption_key(value)
    return None


def _marker_tokens(value: str) -> set[str]:
    return {part for part in re.split(r"[^a-z0-9]+", str(value).lower()) if part}


def _nearest_existing(path: Path) -> Path:
    current = path
    while not current.exists():
        parent = current.parent
        if parent == current:
            break
        current = parent
    return current


def _sqlite_target_path(db_url: str) -> Path | None:
    if not db_url.lower().startswith("sqlite:///"):
        return None
    raw = db_url[len("sqlite:///"):].split("?", 1)[0]
    return Path(raw) if raw else None


def validate_target(args, manifest: dict) -> list[str]:
    errors = []
    db_url = (args.target_database_url or "").strip()
    target_dir = Path(args.target_dir)
    base_dir = Path(args.base_dir) if getattr(args, "base_dir", None) else None
    audit_only = bool(getattr(args, "audit_only", False))
    target_db_path: Path | None = None
    if not db_url:
        errors.append("必须显式指定 --target-database-url")
    elif db_url.lower().startswith("sqlite:///"):
        target_db_path = _sqlite_target_path(db_url)
        if target_db_path is None:
            errors.append("SQLite 目标数据库路径不能为空")
        else:
            db_name = target_db_path.stem or target_db_path.name
            if not (_marker_tokens(db_name) & set(SAFE_TARGET_MARKERS)):
                errors.append("目标数据库名必须包含 isolated/restore/drill/test/disposable 标记")
            source_path = (manifest.get("database") or {}).get("source")
            if source_path:
                try:
                    if target_db_path.resolve() == Path(str(source_path)).resolve():
                        errors.append("目标数据库不能指向被恢复的源数据库文件")
                except OSError:
                    pass
            if target_db_path.exists():
                if target_db_path.is_dir():
                    errors.append("目标 SQLite 数据库路径是目录")
                elif target_db_path.stat().st_size > 0:
                    if audit_only:
                        pass
                    else:
                        errors.append("目标 SQLite 数据库已存在且非空，拒绝覆盖")
                elif audit_only:
                    errors.append("audit-only 目标 SQLite 数据库为空")
            elif audit_only:
                errors.append("audit-only 目标 SQLite 数据库文件不存在")
    elif db_url.lower().startswith("mysql"):
        parsed = urlparse(db_url)
        target_db = parsed.path.lstrip("/")
        if not target_db or "/" in target_db:
            errors.append("目标 MySQL 数据库名不能为空或包含路径分隔符")
        else:
            if not (_marker_tokens(target_db) & set(SAFE_TARGET_MARKERS)):
                errors.append("目标数据库名必须包含 isolated/restore/drill/test/disposable 标记")
            source_db = str((manifest.get("database") or {}).get("database") or "")
            if source_db and target_db.lower() == source_db.lower():
                errors.append("目标数据库不能与被恢复源数据库同名")
    else:
        errors.append("目标数据库 URL 仅支持 sqlite:/// 或 mysql+pymysql://")

    if target_dir.exists():
        if not target_dir.is_dir():
            errors.append("目标目录路径不是目录")
        elif not audit_only and any(target_dir.iterdir()):
            errors.append("目标目录必须为空或不存在，避免覆盖既有环境")
    if base_dir is not None:
        try:
            base_resolved = base_dir.resolve()
            dir_resolved = target_dir.resolve()
            if (dir_resolved == base_resolved
                    or base_resolved in dir_resolved.parents
                    or dir_resolved in base_resolved.parents):
                errors.append("目标目录不能与恢复点目录重叠")
            if target_db_path is not None:
                tgt_db_resolved = target_db_path.resolve()
                if tgt_db_resolved == base_resolved or base_resolved in tgt_db_resolved.parents:
                    errors.append("目标数据库路径不能位于恢复点目录内")
            redis_dir = getattr(args, "redis_data_dir", None)
            if redis_dir:
                redis_resolved = Path(redis_dir).resolve()
                if (redis_resolved == base_resolved
                        or base_resolved in redis_resolved.parents
                        or redis_resolved in base_resolved.parents):
                    errors.append("Redis 目标数据目录不能与恢复点目录重叠")
        except OSError:
            pass
    try:
        total = int(manifest.get("total_plaintext_bytes") or 0)
        if total <= 0:
            total = sum(int(e.get("size") or 0) for e in (manifest.get("files") or [])
                        if isinstance(e, dict))
        required = total * 2 + 512 * 1024 * 1024
        disk_paths = [target_dir]
        if target_db_path is not None:
            disk_paths.append(target_db_path)
        checked_roots: set[Path] = set()
        for disk_path in disk_paths:
            anchor = _nearest_existing(disk_path)
            if anchor in checked_roots:
                continue
            checked_roots.add(anchor)
            try:
                free = shutil.disk_usage(anchor).free
            except OSError:
                errors.append("无法检查目标磁盘空间")
                break
            if free < required:
                errors.append(f"目标磁盘可用空间不足（需要约 {required // (1024 * 1024)} MiB）")
                break
    except (OSError, ValueError, TypeError):
        errors.append("无法检查目标磁盘空间")
    if not audit_only:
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
        if not isinstance(entry, dict):
            errors.append("清单条目格式无效")
            continue
        rel = safe_relative_path(entry.get("relative_path"))
        if rel is None:
            errors.append(f"非法清单位置: {entry.get('relative_path')!r}")
            continue
        source = resolved_under(base_dir, rel)
        if source is None:
            errors.append(f"非法清单位置: {rel}")
            continue
        if not source.is_file():
            errors.append(f"恢复点缺少文件: {rel}")
            continue
        area = str(entry.get("area") or "files")
        if not safe_area(area):
            errors.append(f"不安全的归档区域: {area!r}")
            continue
        raw_source_name = entry.get("source_name")
        if raw_source_name:
            source_name = str(raw_source_name).replace("\\", "/")
        else:
            source_name = Path(rel).name
            if entry.get("encrypted") and source_name.endswith(".enc"):
                source_name = source_name[:-4]
        if safe_relative_path(source_name) is None:
            errors.append(f"不安全的对象路径: {source_name!r}")
            continue
        if area == "database":
            if "/" in source_name:
                errors.append(f"数据库恢复路径非法: {source_name}")
                continue
            dest_rel = f"database/{source_name}"
        else:
            dest_rel = f"files/{area}/{source_name}"
        dest = resolved_under(target_dir, dest_rel)
        if dest is None:
            errors.append(f"不安全的恢复目标路径: {dest_rel}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = _temp_sibling(dest)
        try:
            if entry.get("encrypted"):
                if key is None:
                    errors.append(f"缺少解密密钥: {rel}")
                    continue
                if not entry.get("encrypted_sha256"):
                    errors.append(f"缺少密文摘要: {rel}")
                    continue
                if sha256_file(source) != entry["encrypted_sha256"]:
                    errors.append(f"密文摘要不匹配: {rel}")
                    continue
                info = decrypt_file(source, tmp, key)
                if (info["sha256"] != entry.get("sha256")
                        or info["size"] != int(entry.get("size") or 0)):
                    errors.append(f"解密内容与清单不符: {rel}")
                    continue
            else:
                shutil.copy2(source, tmp)
                if sha256_file(tmp) != entry.get("sha256") or tmp.stat().st_size != int(entry.get("size") or 0):
                    errors.append(f"文件摘要不匹配: {rel}")
                    continue
            os.replace(tmp, dest)
            restored.append({"area": area, "path": str(dest), "sha256": entry.get("sha256"),
                             "size": entry.get("size")})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"恢复失败 {rel}: {type(exc).__name__}")
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    return {"ok": not errors, "errors": errors, "restored": restored}


def _sqlite_integrity_check(path: Path) -> dict:
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        row = conn.execute("PRAGMA integrity_check").fetchone()
        if not row or str(row[0]).lower() != "ok":
            detail = str(row[0]) if row else "empty"
            return {"ok": False, "errors": [f"SQLite 完整性检查失败: {detail[:120]}"]}
        users = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if users is None:
            return {"ok": False, "errors": ["恢复点数据库缺少核心表 users"]}
    except sqlite3.Error as exc:
        return {"ok": False, "errors": [f"SQLite 完整性检查失败: {type(exc).__name__}"]}
    finally:
        if conn is not None:
            conn.close()
    return {"ok": True, "errors": []}


def _sqlite_entry_name(manifest: dict) -> str | None:
    for entry in manifest.get("files") or []:
        if not isinstance(entry, dict) or entry.get("area") != "database":
            continue
        rel = entry.get("relative_path")
        if not isinstance(rel, str) or not rel:
            continue
        raw_name = entry.get("source_name")
        if raw_name:
            name = str(raw_name).replace("\\", "/")
        else:
            name = Path(rel).name
            if entry.get("encrypted") and name.endswith(".enc"):
                name = name[:-4]
        if safe_relative_path(name) is not None and "/" not in name:
            return name
    return None


def restore_database(manifest: dict, target_dir: Path, target_url: str) -> dict:
    db_meta = manifest.get("database") or {}
    engine = db_meta.get("engine")
    if engine == "sqlite":
        entry_name = _sqlite_entry_name(manifest)
        candidate = target_dir / "database" / (entry_name or "database.sqlite")
        if not candidate.is_file():
            matches = sorted((target_dir / "database").glob("*.sqlite*")) if (target_dir / "database").is_dir() else []
            candidate = matches[0] if matches else candidate
        if not candidate.is_file():
            return {"ok": False, "errors": ["恢复点缺少 SQLite 数据库文件"]}
        if not target_url.lower().startswith("sqlite:///"):
            return {"ok": False, "errors": ["SQLite 恢复点只能恢复到 sqlite 目标"]}
        target_path = _sqlite_target_path(target_url)
        if target_path is None:
            return {"ok": False, "errors": ["SQLite 目标数据库路径不能为空"]}
        if target_path.resolve() == candidate.resolve():
            integrity = _sqlite_integrity_check(target_path)
            if not integrity["ok"]:
                return {"ok": False, "errors": integrity["errors"]}
            return {"ok": True, "errors": [], "target": str(target_path),
                    "bytes": target_path.stat().st_size}
        if target_path.exists() and target_path.stat().st_size > 0:
            return {"ok": False, "errors": ["目标 SQLite 数据库已存在且非空，拒绝覆盖"]}
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _temp_sibling(target_path)
        try:
            shutil.copy2(candidate, tmp)
            integrity = _sqlite_integrity_check(tmp)
            if not integrity["ok"]:
                return {"ok": False, "errors": integrity["errors"]}
            os.replace(tmp, target_path)
        except OSError as exc:
            return {"ok": False, "errors": [f"SQLite 数据库恢复失败: {type(exc).__name__}"]}
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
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
        if not target_db:
            return {"ok": False, "errors": ["目标 MySQL 数据库名不能为空"]}
        source_db = str(db_meta.get("database") or "")
        try:
            import pymysql

            server = pymysql.connect(
                host=parsed.hostname or "localhost", port=parsed.port or 3306,
                user=unquote(parsed.username or "root"),
                password=unquote(parsed.password or ""),
                connect_timeout=10,
            )
            try:
                with server.cursor() as cursor:
                    cursor.execute(
                        "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
                        (target_db,),
                    )
                    exists = cursor.fetchone() is not None
                    table_count = 0
                    if exists:
                        cursor.execute(
                            "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s",
                            (target_db,),
                        )
                        row = cursor.fetchone()
                        table_count = int(row[0]) if row else 0
            finally:
                server.close()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "errors": [f"无法检查目标 MySQL 数据库: {type(exc).__name__}"]}
        if not exists:
            return {"ok": False, "errors": [f"目标 MySQL 数据库不存在，拒绝恢复: {target_db}"]}
        if table_count:
            return {"ok": False, "errors": [f"目标 MySQL 数据库不是空库（已有 {table_count} 张表），拒绝覆盖"]}
        sql = dump.read_text(encoding="utf-8", errors="replace")
        if source_db and source_db != target_db:
            sql = re.sub(rf"(?i)(CREATE DATABASE[^;]*?)`?{re.escape(source_db)}`?", rf"\1`{target_db}`", sql, count=1)
            sql = re.sub(rf"(?i)(USE\s+)`?{re.escape(source_db)}`?", rf"\1`{target_db}`", sql, count=1)
        env = os.environ.copy()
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
                       keep_sessions: bool, redis_restored: bool | None = None,
                       allow_auto_invalidate: bool = True) -> dict:
    errors: list[str] = []
    try:
        dialect, conn = _connect(target_url)
    except Exception as exc:  # noqa: BLE001
        return {"checked_at": _iso(), "dialect": "unknown", "ok": False,
                "errors": [f"无法连接恢复目标数据库: {type(exc).__name__}"],
                "sessions": {"old_sessions_revoked": False}}
    audit: dict = {"checked_at": _iso(), "dialect": dialect, "ok": True, "errors": errors}

    def query(sql: str, params=None):
        if dialect == "sqlite":
            cur = conn.execute(sql, params) if params else conn.execute(sql)
            return [dict(r) for r in cur.fetchall()]
        with conn.cursor() as cur:
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            return list(cur.fetchall())

    def scalar(sql: str) -> int:
        rows = query(sql)
        if not rows:
            return 0
        return int(list(rows[0].values())[0] or 0)

    # sessions / revocation freshness
    users_table_ok = True
    try:
        user_count = scalar("SELECT COUNT(*) AS n FROM users")
    except Exception as exc:  # noqa: BLE001
        user_count = None
        users_table_ok = False
        errors.append(f"恢复后数据库缺少可读的 users 表: {type(exc).__name__}")
    redis_info = manifest.get("redis") or {}
    if redis_restored is None:
        redis_restored_flag = (
            redis_info.get("strategy") == "rdb_snapshot"
            and not manifest.get("redis_freshness_unknown", False)
        )
    else:
        redis_restored_flag = bool(redis_restored) and not manifest.get("redis_freshness_unknown", False)
    should_invalidate = bool(invalidate_sessions) or (
        bool(allow_auto_invalidate) and not keep_sessions and not redis_restored_flag
    )
    invalidated = 0
    invalidation_ok = False
    if should_invalidate:
        if not users_table_ok:
            errors.append("无法使旧会话失效: users 表不可读")
        else:
            try:
                if dialect == "sqlite":
                    cur = conn.execute("UPDATE users SET session_version = session_version + 1")
                    invalidated = cur.rowcount
                    conn.commit()
                else:
                    with conn.cursor() as cur:
                        invalidated = cur.execute("UPDATE users SET session_version = session_version + 1")
                    conn.commit()
                invalidation_ok = True
            except Exception as exc:  # noqa: BLE001
                audit["session_error"] = type(exc).__name__
                errors.append(f"旧会话失效写入失败: {type(exc).__name__}")
    if should_invalidate:
        reason = ("Redis 撤销记录新鲜度无法证明，已使旧会话整体失效" if invalidation_ok
                  else "旧会话失效失败，需人工确认")
    elif not allow_auto_invalidate:
        reason = "audit-only 未修改会话状态"
    elif keep_sessions:
        reason = "按操作员要求保留恢复点会话状态"
    else:
        reason = "Redis 快照已恢复，保留恢复点会话状态"
    audit["sessions"] = {
        "users": user_count,
        "redis_strategy": redis_info.get("strategy"),
        "redis_restored": bool(redis_restored_flag),
        "invalidated_users": int(invalidated or 0),
        "old_sessions_revoked": bool(invalidation_ok),
        "reason": reason,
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
    audit["ok"] = not errors
    audit["next_step"] = "保持消费者暂停；按 02.4 任务恢复逐类核对后，先开放读取再恢复消费与新写入"
    try:
        conn.close()
    except Exception:
        pass
    return audit


def run_restore(args) -> dict:
    started = time.monotonic()
    manifest_path = Path(args.manifest)
    try:
        manifest = load_manifest_file(manifest_path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"],
                "target_dir": args.target_dir, "target_database": args.target_database_url}
    base_dir = Path(args.base_dir) if args.base_dir else manifest_path.parent
    errors = validate_target(args, manifest)
    if errors:
        return {"ok": False, "errors": errors, "target_dir": args.target_dir}
    try:
        key = _key_from_args(args)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "target_dir": args.target_dir}
    target_dir = Path(args.target_dir)
    report: dict = {"ok": False, "recovery_point_id": manifest.get("recovery_point_id"),
                    "target_dir": str(target_dir), "target_database": args.target_database_url,
                    "errors": []}
    if not args.audit_only:
        preflight = verify_files(manifest, base_dir, key, sample_restore=False)
        if not preflight["ok"]:
            report["files"] = {"ok": False, "restored_count": 0, "errors": preflight["errors"]}
            report["preflight"] = preflight
            report["errors"].extend(preflight["errors"])
            report["elapsed_seconds"] = round(time.monotonic() - started, 2)
            return report
        if target_dir.exists() and (not target_dir.is_dir() or any(target_dir.iterdir())):
            report["errors"].append("目标目录必须为空或不存在，避免覆盖既有环境")
            return report
        target_dir.mkdir(parents=True, exist_ok=True)
        files_report = restore_files(manifest, base_dir, target_dir, key)
        report["files"] = {"ok": files_report["ok"], "restored_count": len(files_report["restored"]),
                           "errors": files_report["errors"]}
        if files_report["ok"]:
            db_report = restore_database(manifest, target_dir, args.target_database_url)
        else:
            db_report = {"ok": False, "errors": ["文件恢复未通过，未恢复数据库"]}
        report["database"] = db_report
        report["errors"].extend(files_report["errors"])
        report["errors"].extend(db_report["errors"])
        if report["errors"]:
            report["elapsed_seconds"] = round(time.monotonic() - started, 2)
            return report
        report["ok"] = True
    else:
        report["ok"] = True
    # Redis: restore RDB only when a valid snapshot object and target data dir are provided.
    redis_restored = False
    redis_strategy = (manifest.get("redis") or {}).get("strategy")
    if not args.audit_only and redis_strategy == "rdb_snapshot":
        rdb = target_dir / "files" / "redis" / "dump.rdb"
        if not args.redis_data_dir:
            report["redis"] = {"restored": False, "reason": "未指定 --redis-data-dir，旧会话将整体失效"}
        elif not rdb.is_file():
            report["redis"] = {"restored": False, "reason": "恢复点缺少 Redis RDB 对象，旧会话将整体失效"}
        else:
            try:
                dest = Path(args.redis_data_dir)
                dest.mkdir(parents=True, exist_ok=True)
                target_rdb = dest / "dump.rdb"
                tmp = _temp_sibling(target_rdb)
                shutil.copy2(rdb, tmp)
                os.replace(tmp, target_rdb)
                redis_restored = True
                report["redis"] = {"restored": True, "path": str(target_rdb)}
            except OSError as exc:
                report["redis"] = {"restored": False, "error": type(exc).__name__}
                report["errors"].append(f"Redis RDB 恢复失败: {type(exc).__name__}")
                report["ok"] = False
    try:
        audit = post_restore_audit(
            args.target_database_url, manifest,
            invalidate_sessions=bool(args.invalidate_sessions),
            keep_sessions=bool(args.keep_sessions),
            redis_restored=(redis_restored if not args.audit_only else None),
            allow_auto_invalidate=not args.audit_only,
        )
    except Exception as exc:  # noqa: BLE001
        audit = {"checked_at": _iso(), "dialect": "unknown", "ok": False,
                 "errors": [f"恢复后审计失败: {type(exc).__name__}"],
                 "sessions": {"old_sessions_revoked": False}}
    report["post_restore_audit"] = audit
    if audit.get("errors"):
        report["errors"].extend(str(e) for e in audit["errors"])
        report["ok"] = False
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
