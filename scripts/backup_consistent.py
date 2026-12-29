#!/usr/bin/env python3
"""Create a consistent, encrypted recovery point (plan 04.2).

Captures a MySQL consistent snapshot (or SQLite backup for disposable drills),
curriculum/submission/lab file roots, Redis snapshot policy, code/image
versions and a `recovery-point-manifest.json` with per-object checksums and
key-version references.  Secrets are never written into the manifest.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

MAGIC = b"DAIBK1"
CHUNK = 1024 * 1024


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def load_encryption_key(text: str) -> bytes:
    raw = (text or "").strip()
    if raw.startswith("hex:"):
        key = bytes.fromhex(raw[4:])
    elif raw.startswith("base64:"):
        key = base64.b64decode(raw[7:])
    else:
        try:
            key = base64.b64decode(raw, validate=True)
        except Exception:
            key = bytes.fromhex(raw)
    if len(key) != 32:
        raise ValueError("备份加密密钥必须是 32 字节（base64 或 hex）")
    return key


def resolve_key(args) -> tuple[bytes | None, str | None]:
    if args.encrypt_key_file:
        return load_encryption_key(Path(args.encrypt_key_file).read_text(encoding="utf-8")), args.key_version
    if args.encrypt_key_env:
        value = os.environ.get(args.encrypt_key_env, "")
        if not value:
            raise ValueError(f"环境变量 {args.encrypt_key_env} 未设置")
        return load_encryption_key(value), args.key_version or f"env:{args.encrypt_key_env}"
    return None, None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def encrypt_file(source: Path, dest: Path, key: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    aes = AESGCM(key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    plain_digest = hashlib.sha256()
    cipher_digest = hashlib.sha256()
    size = 0
    with source.open("rb") as reader, dest.open("wb") as writer:
        header = MAGIC + nonce
        writer.write(header)
        cipher_digest.update(header)
        seq = 0
        while True:
            block = reader.read(CHUNK)
            if not block:
                break
            plain_digest.update(block)
            size += len(block)
            # Each chunk is independently authenticated with a bound chunk index.
            chunk_nonce = hashlib.sha256(nonce + seq.to_bytes(8, "big")).digest()[:12]
            encrypted = aes.encrypt(chunk_nonce, block, b"dai-backup-v1")
            length = len(encrypted).to_bytes(4, "big")
            writer.write(length)
            writer.write(encrypted)
            cipher_digest.update(length)
            cipher_digest.update(encrypted)
            seq += 1
        # Trailing sentinel authenticates the end of stream.
        end_nonce = hashlib.sha256(nonce + seq.to_bytes(8, "big")).digest()[:12]
        end_marker = aes.encrypt(end_nonce, b"", b"dai-backup-end")
        sentinel = (0xFFFFFFFF).to_bytes(4, "big")
        writer.write(sentinel)
        writer.write(end_marker)
        cipher_digest.update(sentinel)
        cipher_digest.update(end_marker)
    return {"sha256": plain_digest.hexdigest(), "size": size,
            "encrypted_sha256": cipher_digest.hexdigest(), "encrypted_size": dest.stat().st_size}


def decrypt_file(source: Path, dest: Path, key: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    data = source.read_bytes()
    if not data.startswith(MAGIC) or len(data) < len(MAGIC) + 12 + 4:
        raise ValueError("加密文件头无效")
    nonce = data[len(MAGIC):len(MAGIC) + 12]
    aes = AESGCM(key)
    offset = len(MAGIC) + 12
    digest = hashlib.sha256()
    size = 0
    seq = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as writer:
        while offset + 4 <= len(data):
            length = int.from_bytes(data[offset:offset + 4], "big")
            offset += 4
            chunk_nonce = hashlib.sha256(nonce + seq.to_bytes(8, "big")).digest()[:12]
            if length == 0xFFFFFFFF:
                end_chunk = data[offset:offset + 16]
                aes.decrypt(chunk_nonce, end_chunk, b"dai-backup-end")
                break
            chunk = data[offset:offset + length]
            offset += length
            plain = aes.decrypt(chunk_nonce, chunk, b"dai-backup-v1")
            writer.write(plain)
            digest.update(plain)
            size += len(plain)
            seq += 1
        else:
            raise ValueError("加密文件缺少结束标记")
    return {"sha256": digest.hexdigest(), "size": size}


def _parse_mysql_url(url: str) -> dict:
    parsed = urlparse(url)
    database = parsed.path.lstrip("/")
    return {
        "host": parsed.hostname or "localhost", "port": parsed.port or 3306,
        "user": unquote(parsed.username or ""), "password": unquote(parsed.password or ""),
        "database": database,
    }


def _sqlite_path_from_url(url: str) -> Path | None:
    if not url.startswith("sqlite:///"):
        return None
    return Path(url[len("sqlite:///"):])


def dump_database(database_url: str, output_dir: Path) -> tuple[dict, list[dict]]:
    """Returns (db metadata, file entries)."""
    sqlite_path = _sqlite_path_from_url(database_url)
    if sqlite_path is not None:
        if not sqlite_path.exists():
            raise FileNotFoundError(f"SQLite 数据库不存在: {sqlite_path}")
        dest = output_dir / "database" / "database.sqlite"
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(sqlite_path))
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        revision = None
        conn = None
        try:
            conn = sqlite3.connect(str(dest))
            row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
            revision = row[0] if row else None
        except sqlite3.Error:
            pass
        finally:
            if conn is not None:
                conn.close()  # release Windows file handle before encryption/unlink
        return (
            {"engine": "sqlite", "source": str(sqlite_path), "alembic_revision": revision,
             "binlog_start": None, "binlog_end": None,
             "consistent_snapshot": "sqlite backup API"},
            [{"area": "database", "relative_path": "database/database.sqlite", "source": str(dest)}],
        )

    if not database_url.startswith("mysql"):
        raise ValueError("仅支持 mysql+pymysql 或 sqlite 数据库 URL")
    info = _parse_mysql_url(database_url)
    dest = output_dir / "database" / "mysql.sql"
    dest.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["MYSQL_PWD"] = info["password"]
    mysqldump = shutil.which("mysqldump")
    if not mysqldump:
        raise RuntimeError("未找到 mysqldump，无法创建 MySQL 一致快照")
    argv = [
        mysqldump, "--single-transaction", "--quick", "--routines", "--triggers",
        "--hex-blob", "--set-gtid-purged=OFF", "--source-data=2",
        "-h", info["host"], "-P", str(info["port"]), "-u", info["user"],
        "--databases", info["database"],
    ]
    proc = subprocess.run(argv, env=env, capture_output=True, timeout=3600)
    if proc.returncode != 0:
        # Older MariaDB/MySQL clients may not support --source-data; retry with --master-data.
        argv[argv.index("--source-data=2")] = "--master-data=2"
        proc = subprocess.run(argv, env=env, capture_output=True, timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError(f"mysqldump 失败: {proc.stderr.decode('utf-8', 'replace')[:300]}")
    dest.write_bytes(proc.stdout)
    text_head = proc.stdout[:200000].decode("utf-8", "replace")
    start_match = re.search(r"(CHANGE (?:REPLICATION SOURCE|MASTER) TO .*?LOG_FILE='([^']+)'.*?LOG_POS=(\d+))", text_head)
    binlog_start = {"file": start_match.group(2), "pos": int(start_match.group(3))} if start_match else None
    binlog_end = None
    try:
        import pymysql

        conn = pymysql.connect(host=info["host"], port=info["port"], user=info["user"],
                               password=info["password"], database=info["database"], connect_timeout=10)
        try:
            with conn.cursor() as cursor:
                try:
                    cursor.execute("SHOW BINARY LOG STATUS")
                except Exception:
                    cursor.execute("SHOW MASTER STATUS")
                row = cursor.fetchone()
                if row:
                    binlog_end = {"file": row[0], "pos": int(row[1])}
        finally:
            conn.close()
    except Exception:
        binlog_end = None
    return (
        {"engine": "mysql", "database": info["database"], "alembic_revision": _mysql_revision(info),
         "binlog_start": binlog_start, "binlog_end": binlog_end,
         "consistent_snapshot": "--single-transaction"},
        [{"area": "database", "relative_path": "database/mysql.sql", "source": str(dest)}],
    )


def _mysql_revision(info: dict) -> str | None:
    try:
        import pymysql

        conn = pymysql.connect(host=info["host"], port=info["port"], user=info["user"],
                               password=info["password"], database=info["database"], connect_timeout=10)
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT version_num FROM alembic_version LIMIT 1")
                row = cursor.fetchone()
                return row[0] if row else None
        finally:
            conn.close()
    except Exception:
        return None


def archive_redis(redis_url: str | None, output_dir: Path, *, skip: bool = False) -> dict:
    if skip or not redis_url:
        return {"strategy": "not_captured", "warning": "未采集 Redis 快照；恢复时需使旧会话整体失效"}
    target = output_dir / "redis" / "dump.rdb"
    target.parent.mkdir(parents=True, exist_ok=True)
    redis_cli = shutil.which("redis-cli")
    if not redis_cli:
        return {"strategy": "not_captured", "warning": "redis-cli 不可用"}
    parsed = urlparse(redis_url)
    env = os.environ.copy()
    if parsed.password:
        env["REDISCLI_AUTH"] = unquote(parsed.password)
    argv = [redis_cli, "-h", parsed.hostname or "127.0.0.1", "-p", str(parsed.port or 6379)]
    if parsed.path.strip("/").isdigit() and parsed.path.strip("/") != "0":
        argv += ["-n", parsed.path.strip("/")]
    argv += ["--rdb", str(target)]
    proc = subprocess.run(argv, env=env, capture_output=True, timeout=600)
    if proc.returncode != 0 or not target.exists():
        return {"strategy": "not_captured", "warning": (proc.stderr or b"").decode("utf-8", "replace")[:200]}
    return {"strategy": "rdb_snapshot", "config": "restore only after checking session revocation freshness"}


def collect_files(roots: list[tuple[str, Path]], output_dir: Path, key: bytes | None) -> list[dict]:
    entries: list[dict] = []
    for area, root in roots:
        if not root.exists():
            entries.append({"area": area, "relative_path": "", "missing_root": True, "root": str(root)})
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(root)
            entries.append(_store_one(area, rel.as_posix(), path, output_dir, key))
    return entries


def _store_one(area: str, relative_path: str, source: Path, output_dir: Path, key: bytes | None) -> dict:
    dest = output_dir / "files" / area / relative_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    if key is not None:
        enc = Path(str(dest) + ".enc")
        info = encrypt_file(source, enc, key)
        info["encrypted"] = True
        info["relative_path"] = enc.relative_to(output_dir).as_posix()
    else:
        shutil.copy2(source, dest)
        info = {"sha256": sha256_file(dest), "size": dest.stat().st_size, "encrypted": False,
                "relative_path": dest.relative_to(output_dir).as_posix()}
    info.update({"area": area, "source_name": relative_path})
    return info


def _git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10,
                              cwd=Path(__file__).resolve().parents[1]).stdout.strip() or os.environ.get("DAI_GIT_SHA", "unknown")
    except Exception:
        return os.environ.get("DAI_GIT_SHA", "unknown")


def create_recovery_point(args) -> dict:
    started = _now()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    key, key_ref = resolve_key(args)
    if args.require_encryption and key is None:
        raise ValueError("要求加密备份（--require-encryption），但未提供加密密钥")
    db_url = args.database_url or os.environ.get("DAI_DATABASE_URL", "")
    if not db_url:
        raise ValueError("未配置数据库 URL")
    db_meta, db_entries = dump_database(db_url, output_dir)
    entries: list[dict] = []
    for entry in db_entries:
        source = Path(entry["source"])
        rel = entry["relative_path"]
        if key is not None:
            info = encrypt_file(source, output_dir / (rel + ".enc"), key)
            info["encrypted"] = True
            entry = {"area": "database", "relative_path": rel + ".enc", **info}
            plain_path = output_dir / rel
            if plain_path.exists() and plain_path != output_dir / (rel + ".enc"):
                plain_path.unlink()  # never leave plaintext DB dump beside ciphertext
        else:
            info = {"sha256": sha256_file(source), "size": source.stat().st_size, "encrypted": False}
            entry = {"area": "database", "relative_path": rel, **info}
        entries.append(entry)
    roots: list[tuple[str, Path]] = []
    for item in args.files or []:
        if "=" in item:
            area, path = item.split("=", 1)
        else:
            area, path = Path(item).name, item
        roots.append((area, Path(path)))
    if roots:
        entries.extend(collect_files(roots, output_dir, key))
    redis_info = archive_redis(args.redis_url, output_dir, skip=args.skip_redis)
    if redis_info.get("strategy") == "rdb_snapshot" and key is not None:
        rdb = output_dir / "redis" / "dump.rdb"
        info = encrypt_file(rdb, output_dir / "redis" / "dump.rdb.enc", key)
        rdb.unlink()
        entries.append({"area": "redis", "relative_path": "redis/dump.rdb.enc", **info})
    elif redis_info.get("strategy") == "rdb_snapshot":
        rdb = output_dir / "redis" / "dump.rdb"
        entries.append({"area": "redis", "relative_path": "redis/dump.rdb",
                        "sha256": sha256_file(rdb), "size": rdb.stat().st_size, "encrypted": False})
    point_id = args.recovery_point_id or f"rp-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    finished = _now()
    manifest = {
        "apiVersion": "dai.recovery-point/v1",
        "recovery_point_id": point_id,
        "created_at": _iso(started),
        "finished_at": _iso(finished),
        "instance_id": args.instance_id or os.environ.get("DAI_INSTANCE_ID", "default"),
        "code": {"git_sha": _git_sha(), "app_version": os.environ.get("DAI_APP_VERSION", "unknown")},
        "images": {
            "backend": os.environ.get("DAI_BACKEND_IMAGE", ""),
            "frontend": os.environ.get("DAI_FRONTEND_IMAGE", ""),
            "judge": os.environ.get("DAI_JUDGE_IMAGE", ""),
            "kernel": os.environ.get("DAI_KERNEL_IMAGE", ""),
        },
        "database": db_meta,
        "redis": redis_info,
        "encryption": {
            "required": bool(args.require_encryption),
            "algorithm": "AES-256-GCM" if key is not None else "none",
            "key_ref": key_ref,
        },
        "files": entries,
        "reconciliation_baseline": args.baseline or None,
        "declared_rpo_minutes": args.rpo_minutes,
        "total_plaintext_bytes": sum(int(e.get("size") or 0) for e in entries),
    }
    manifest_path = Path(args.manifest_out) if args.manifest_out else output_dir / "recovery-point-manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest["manifest_self_sha256"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    heartbeat = _report_generate_heartbeat(args, manifest)
    return {"ok": True, "recovery_point_id": point_id, "manifest": str(manifest_path),
            "files": len(entries), "encrypted": key is not None,
            "database": db_meta, "redis": redis_info, "heartbeat": heartbeat,
            "elapsed_seconds": round((finished - started).total_seconds(), 2)}


def _report_generate_heartbeat(args, manifest: dict) -> dict:
    api_url = getattr(args, "api_url", None)
    if not api_url:
        return {"reported": False, "reason": "未配置 --api-url"}
    token = os.environ.get(getattr(args, "report_token_env", "") or "DAI_OPS_REPORT_TOKEN", "")
    if not token:
        return {"reported": False, "reason": "上报令牌环境变量未设置"}
    import urllib.request

    payload = {
        "batch_id": f"{manifest['recovery_point_id']}-generate",
        "kind": "generate", "recovery_point_id": manifest["recovery_point_id"],
        "status": "ok", "manifest_digest": manifest.get("manifest_self_sha256"),
        "summary": {"files": len(manifest.get("files") or []),
                    "encrypted": (manifest.get("encryption") or {}).get("algorithm") != "none"},
    }
    request = urllib.request.Request(
        f"{api_url.rstrip('/')}/api/v1/admin/monitoring/backup-heartbeats",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Ops-Report-Token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return {"reported": 200 <= response.status < 300, "status": response.status}
    except Exception as exc:  # noqa: BLE001
        return {"reported": False, "reason": type(exc).__name__}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--manifest-out", default=None)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--redis-url", default=None)
    parser.add_argument("--skip-redis", action="store_true")
    parser.add_argument("--files", action="append", default=[], metavar="AREA=PATH",
                        help="需要归档的文件目录（可重复，例如 studio=/srv/dai/studio）")
    parser.add_argument("--encrypt-key-file", default=None)
    parser.add_argument("--encrypt-key-env", default=None)
    parser.add_argument("--key-version", default="v1")
    parser.add_argument("--require-encryption", action="store_true")
    parser.add_argument("--instance-id", default=None)
    parser.add_argument("--recovery-point-id", default=None)
    parser.add_argument("--baseline", default=None, help="对账基准文件路径（随恢复点保存的引用）")
    parser.add_argument("--rpo-minutes", type=float, default=15)
    parser.add_argument("--api-url", default=None, help="上报生成心跳的 API 地址（可选）")
    parser.add_argument("--report-token-env", default="DAI_OPS_REPORT_TOKEN")
    args = parser.parse_args(argv)
    try:
        result = create_recovery_point(args)
        code = 0
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        code = 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
