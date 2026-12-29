#!/usr/bin/env python3
"""Sync recovery points off-host and verify readability/decryption/chain (plan 04.3).

Supports a local directory (for isolated drills), S3-compatible object storage
(boto3) and SFTP via scp/ssh (when available).  Verification checks the full
manifest, file digests, decryption, incremental log continuity, sample restore
and retention of the previous usable recovery point.  Pruning only touches
objects under this instance's verified prefix and never removes the current or
previous recovery point.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from backup_consistent import (  # noqa: E402
    decrypt_file, load_encryption_key, sha256_file,
)
from backup_integrity import (  # noqa: E402
    canonical_manifest_digest, load_manifest_file, resolved_under,
    safe_area, safe_relative_path, validate_manifest,
)


def _key_from_args(args) -> bytes | None:
    if getattr(args, "key_file", None):
        return load_encryption_key(Path(args.key_file).read_text(encoding="utf-8"))
    if getattr(args, "key_env", None):
        value = os.environ.get(args.key_env, "")
        if not value:
            raise ValueError(f"环境变量 {args.key_env} 未设置")
        return load_encryption_key(value)
    return None


def load_manifest(path: Path) -> dict:
    return load_manifest_file(path)


def manifest_files(manifest: dict) -> list[dict]:
    return [e for e in manifest.get("files", [])
            if isinstance(e, dict) and e.get("relative_path")]


def verify_files(manifest: dict, base_dir: Path, key: bytes | None, *, sample_restore: bool = True) -> dict:
    errors: list[str] = list(validate_manifest(manifest, require_self_hash=True))
    verified = 0
    restored_sample = None
    total_bytes = 0
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": errors, "verified_files": 0,
                "total_bytes": 0, "sample_restore": None}
    encryption = manifest.get("encryption") if isinstance(manifest.get("encryption"), dict) else {}
    if encryption.get("required") and key is None:
        errors.append("恢复点要求加密校验，但未提供解密密钥")
    for entry in manifest_files(manifest):
        rel = str(entry["relative_path"])
        path = resolved_under(base_dir, rel)
        if path is None:
            errors.append(f"非法路径: {rel}")
            continue
        if not path.is_file():
            errors.append(f"缺少文件: {rel}")
            continue
        total_bytes += path.stat().st_size
        encrypted = bool(entry.get("encrypted"))
        if encrypted:
            if key is None:
                errors.append(f"缺少解密密钥，无法校验加密文件: {rel}")
                continue
            if entry.get("encrypted_sha256") != sha256_file(path):
                errors.append(f"密文摘要不匹配: {rel}")
                continue
            if entry.get("encrypted_size") != path.stat().st_size:
                errors.append(f"密文大小不匹配: {rel}")
                continue
            with tempfile.TemporaryDirectory(prefix="dai-backup-verify-") as tmp:
                plain = Path(tmp) / "plain.bin"
                try:
                    info = decrypt_file(path, plain, key)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"解密失败 {rel}: {type(exc).__name__}")
                    continue
                if info["sha256"] != entry.get("sha256") or info["size"] != int(entry.get("size") or 0):
                    errors.append(f"解密后内容与清单不符: {rel}")
                    continue
                if sample_restore and restored_sample is None and entry.get("area") != "database":
                    restored_sample = {"relative_path": rel, "size": info["size"], "sha256": info["sha256"]}
        else:
            if sha256_file(path) != entry.get("sha256"):
                errors.append(f"文件摘要不匹配: {rel}")
                continue
            if path.stat().st_size != int(entry.get("size") or 0):
                errors.append(f"文件大小不匹配: {rel}")
                continue
            if sample_restore and restored_sample is None and entry.get("area") != "database":
                with tempfile.TemporaryDirectory(prefix="dai-sample-restore-") as tmp:
                    sample = Path(tmp) / "sample.bin"
                    shutil.copy2(path, sample)
                    if sha256_file(sample) != entry["sha256"] or sample.stat().st_size != path.stat().st_size:
                        errors.append(f"抽样恢复校验失败: {rel}")
                        continue
                    restored_sample = {"relative_path": rel, "size": sample.stat().st_size, "sha256": entry["sha256"]}
        verified += 1
    return {"ok": not errors, "errors": errors, "verified_files": verified,
            "total_bytes": total_bytes, "sample_restore": restored_sample}


def _binlog_coord(coord, label: str, errors: list[str]) -> tuple[str, int, int] | None:
    if not isinstance(coord, dict):
        errors.append(f"{label} 缺失")
        return None
    file_value = str(coord.get("file") or "")
    match = re.match(r"^(.+)\.(\d+)$", file_value)
    if not match:
        errors.append(f"{label} 文件名格式无效: {file_value!r}")
        return None
    try:
        pos = int(coord.get("pos"))
    except (TypeError, ValueError):
        pos = 0
    if pos <= 0:
        errors.append(f"{label} 位点无效: {coord.get('pos')!r}")
        return None
    return match.group(1), int(match.group(2)), pos


def _parse_iso(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def verify_chain(manifest: dict, previous: dict | None) -> dict:
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": ["当前恢复点清单格式无效"], "checked": True,
                "previous_recovery_point_id": None}
    current_db = manifest.get("database") if isinstance(manifest.get("database"), dict) else {}
    current_engine = current_db.get("engine")
    if previous is None:
        if current_engine == "mysql":
            start = current_db.get("binlog_start")
            if not start:
                errors.append("MySQL 恢复点缺少 Binlog 起始位点")
            else:
                _binlog_coord(start, "当前恢复点 Binlog 起始位点", errors)
        return {"ok": not errors, "errors": errors, "checked": False,
                "previous_recovery_point_id": None}
    if not isinstance(previous, dict):
        return {"ok": False, "errors": ["上一恢复点清单格式无效"], "checked": True,
                "previous_recovery_point_id": None}
    prev_db = previous.get("database") if isinstance(previous.get("database"), dict) else {}
    prev_engine = prev_db.get("engine")
    prev_id = previous.get("recovery_point_id")
    if current_engine not in ("sqlite", "mysql") or prev_engine not in ("sqlite", "mysql"):
        errors.append("恢复点数据库引擎元数据无效，无法证明增量链连续")
    elif current_engine != prev_engine:
        errors.append(f"数据库引擎不一致，无法证明增量链连续: {prev_engine} -> {current_engine}")
    elif current_engine == "mysql":
        start = current_db.get("binlog_start")
        end = prev_db.get("binlog_end")
        if not start or not end:
            errors.append("增量链缺少 Binlog 坐标（无法证明连续）")
        else:
            parsed_start = _binlog_coord(start, "当前恢复点 Binlog 起始位点", errors)
            parsed_end = _binlog_coord(end, "上一恢复点 Binlog 结束位点", errors)
            if parsed_start and parsed_end:
                start_prefix, start_num, start_pos = parsed_start
                end_prefix, end_num, end_pos = parsed_end
                if start_prefix != end_prefix:
                    errors.append(
                        f"Binlog 链前缀不一致: 上一恢复点 {end.get('file')}，当前 {start.get('file')}"
                    )
                elif start_num == end_num:
                    if start_pos < end_pos:
                        errors.append(f"Binlog 链不连续: 当前 {start} 早于上一恢复点 {end}")
                elif start_num != end_num + 1:
                    errors.append(
                        f"Binlog 链存在缺段: 上一恢复点结束于 {end.get('file')}，当前开始于 {start.get('file')}"
                    )
    current_created = _parse_iso(manifest.get("created_at"))
    prev_created = _parse_iso(previous.get("created_at"))
    if current_created and prev_created and current_created < prev_created:
        errors.append("恢复点创建时间早于上一恢复点，链顺序无效")
    return {"ok": not errors, "errors": errors, "checked": True, "previous_recovery_point_id": prev_id}


def sync_local(source_dir: Path, manifest: dict, target_dir: Path) -> dict:
    point_id = manifest["recovery_point_id"]
    errors: list[str] = []
    if safe_relative_path(point_id) is None or "/" in point_id:
        return {"target": str(target_dir / point_id), "errors": ["恢复点编号不适合作为目录名"], "ok": False}
    if source_dir.resolve() == target_dir.resolve():
        return {"target": str(target_dir / point_id), "errors": ["同步源目录与目标目录不能相同"], "ok": False}
    dest = target_dir / point_id
    dest.mkdir(parents=True, exist_ok=True)
    names = ["recovery-point-manifest.json", *[e["relative_path"] for e in manifest_files(manifest)]]
    seen: set[str] = set()
    for name in names:
        rel = safe_relative_path(name)
        if rel is None:
            errors.append(f"非法清单路径: {name!r}")
            continue
        if rel in seen:
            continue
        seen.add(rel)
        src = resolved_under(source_dir, rel)
        dst = resolved_under(dest, rel)
        if src is None or dst is None:
            errors.append(f"非法清单路径: {name}")
            continue
        if not src.is_file():
            errors.append(f"源文件缺失: {name}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(src, dst)
        except OSError as exc:
            errors.append(f"复制失败 {name}: {type(exc).__name__}")
    return {"target": str(dest), "errors": errors, "ok": not errors}


def _verify_prunable_point(point_dir: Path, key: bytes | None) -> tuple[bool, str]:
    manifest_path = point_dir / "recovery-point-manifest.json"
    try:
        manifest = load_manifest_file(manifest_path)
    except (ValueError, OSError, json.JSONDecodeError):
        return False, "invalid_manifest"
    if manifest.get("recovery_point_id") != point_dir.name:
        return False, "id_mismatch"
    report = verify_files(manifest, point_dir, key, sample_restore=False)
    if not report["ok"]:
        return False, "unverified_files"
    return True, "ok"


def prune_local(target_dir: Path, *, keep_point_ids: set[str], prefix: str | None = None,
                instance_id: str | None = None, retain: int = 2, key: bytes | None = None) -> dict:
    """Only delete verified recovery points for the same instance/prefix.

    Always keeps current/previous ids and the newest `retain` points; anything
    unverified or belonging to another instance is left untouched.
    """
    candidates = []
    kept_unverified: list[str] = []
    target_root = target_dir.resolve() if target_dir.exists() else None
    for child in sorted(target_dir.iterdir()) if target_dir.exists() else []:
        if child.is_symlink() or not child.is_dir() or child.name in keep_point_ids:
            continue
        if prefix and not child.name.startswith(prefix):
            continue
        manifest_path = child / "recovery-point-manifest.json"
        if not manifest_path.exists():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue  # unreadable manifest is never deleted automatically
        if not isinstance(data, dict):
            continue
        if instance_id and data.get("instance_id") != instance_id:
            continue
        if target_root is not None and child.resolve().parent != target_root:
            continue
        verified, reason = _verify_prunable_point(child, key)
        if not verified:
            kept_unverified.append(f"{child.name}:{reason}")
            continue
        candidates.append((child, data))
    candidates.sort(key=lambda item: str(item[1].get("created_at") or ""), reverse=True)
    keep_newest = {child.name for child, _data in candidates[:max(0, int(retain) - len(keep_point_ids))]}
    removed = []
    for child, data in candidates:
        if child.name in keep_newest:
            continue
        shutil.rmtree(child)
        removed.append(data.get("recovery_point_id") or child.name)
    return {"removed": removed, "kept_unverified": kept_unverified}


def _s3_client(args):
    import boto3
    from botocore.config import Config

    kwargs = {"config": Config(connect_timeout=5, read_timeout=60, retries={"max_attempts": 2})}
    if args.s3_endpoint_url:
        kwargs["endpoint_url"] = args.s3_endpoint_url
    if args.s3_region:
        kwargs["region_name"] = args.s3_region
    access = os.environ.get(args.s3_access_key_env or "", "")
    secret = os.environ.get(args.s3_secret_key_env or "", "")
    if access and secret:
        kwargs["aws_access_key_id"] = access
        kwargs["aws_secret_access_key"] = secret
    return boto3.client("s3", **kwargs)


def sync_s3(source_dir: Path, manifest: dict, args) -> dict:
    client = _s3_client(args)
    bucket = args.s3_bucket
    prefix = (args.s3_prefix or "").strip("/")
    point_id = manifest["recovery_point_id"]
    base_key = f"{prefix}/{point_id}" if prefix else point_id
    errors = []
    uploaded = []
    names = ["recovery-point-manifest.json", *[e["relative_path"] for e in manifest_files(manifest)]]
    for name in names:
        rel = safe_relative_path(name)
        if rel is None:
            errors.append(f"非法清单路径: {name!r}")
            continue
        path = resolved_under(source_dir, rel)
        if path is None:
            errors.append(f"非法清单路径: {name}")
            continue
        if not path.is_file():
            errors.append(f"源文件缺失: {name}")
            continue
        key = f"{base_key}/{rel}"
        local_digest = sha256_file(path)
        local_size = path.stat().st_size
        metadata = {"sha256": local_digest, "recovery-point": point_id}
        try:
            client.upload_file(str(path), bucket, key, ExtraArgs={"Metadata": metadata})
            head = client.head_object(Bucket=bucket, Key=key)
            if head.get("Metadata", {}).get("sha256") != local_digest:
                errors.append(f"异机摘要回读不一致: {name}")
            elif int(head.get("ContentLength", -1)) != local_size:
                errors.append(f"异机大小回读不一致: {name}")
            uploaded.append(key)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"上传失败 {name}: {type(exc).__name__}")
            break
    return {"ok": not errors, "errors": errors, "uploaded": uploaded, "bucket": bucket, "base_key": base_key}


def verify_s3(manifest: dict, args, *, key: bytes | None = None) -> dict:
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": ["恢复点清单格式无效"], "verified_files": 0}
    client = _s3_client(args)
    bucket = args.s3_bucket
    prefix = (args.s3_prefix or "").strip("/")
    point_id = manifest["recovery_point_id"]
    base_key = f"{prefix}/{point_id}" if prefix else point_id
    errors = list(validate_manifest(manifest, require_self_hash=True))
    encryption = manifest.get("encryption") if isinstance(manifest.get("encryption"), dict) else {}
    if encryption.get("required") and key is None:
        errors.append("恢复点要求加密校验，但未提供解密密钥")
    verified = 0

    def stream_hash(key_name: str) -> tuple[str, int]:
        resp = client.get_object(Bucket=bucket, Key=key_name)
        body = resp["Body"]
        digest = hashlib.sha256()
        size = 0
        for chunk in body.iter_chunks(chunk_size=1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
        return digest.hexdigest(), size

    try:
        raw = client.get_object(Bucket=bucket, Key=f"{base_key}/recovery-point-manifest.json")["Body"].read()
        remote_manifest = json.loads(raw.decode("utf-8"))
        if not isinstance(remote_manifest, dict):
            errors.append("异机清单格式无效")
        else:
            if remote_manifest.get("recovery_point_id") != point_id:
                errors.append("异机清单恢复点编号不一致")
            recorded = remote_manifest.get("manifest_self_sha256")
            if not recorded:
                errors.append("异机清单缺少自校验摘要")
            else:
                recomputed = canonical_manifest_digest(remote_manifest)
                if recorded != recomputed:
                    errors.append("异机清单自校验摘要不匹配")
                local_digest = manifest.get("manifest_self_sha256")
                if local_digest and recorded != local_digest:
                    errors.append("异机清单与本地清单摘要不一致")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"异机清单不可读: {type(exc).__name__}"], "verified_files": 0}
    for entry in manifest_files(manifest):
        rel = safe_relative_path(entry.get("relative_path"))
        if rel is None:
            errors.append(f"非法路径: {entry.get('relative_path')!r}")
            continue
        if entry.get("encrypted"):
            expected_digest = entry.get("encrypted_sha256")
            expected_size = entry.get("encrypted_size")
        else:
            expected_digest = entry.get("sha256")
            expected_size = entry.get("size")
        if not isinstance(expected_digest, str) or len(expected_digest) != 64:
            errors.append(f"异机文件清单缺少摘要: {rel}")
            continue
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size < 0:
            errors.append(f"异机文件清单缺少大小: {rel}")
            continue
        if entry.get("encrypted") and key is not None:
            with tempfile.TemporaryDirectory(prefix="dai-s3-verify-") as tmp:
                encrypted = Path(tmp) / "object.enc"
                plain = Path(tmp) / "object.bin"
                try:
                    body = client.get_object(Bucket=bucket, Key=f"{base_key}/{rel}")["Body"]
                    digest = hashlib.sha256()
                    size = 0
                    with encrypted.open("wb") as writer:
                        for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                            writer.write(chunk)
                            digest.update(chunk)
                            size += len(chunk)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"异机缺少文件 {rel}: {type(exc).__name__}")
                    continue
                if size != expected_size:
                    errors.append(f"异机文件大小不匹配: {rel}")
                    continue
                if digest.hexdigest() != expected_digest:
                    errors.append(f"异机文件摘要不匹配: {rel}")
                    continue
                try:
                    info = decrypt_file(encrypted, plain, key)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"异机解密失败 {rel}: {type(exc).__name__}")
                    continue
                if info["sha256"] != entry.get("sha256") or info["size"] != int(entry.get("size") or -1):
                    errors.append(f"异机解密内容不匹配: {rel}")
                    continue
        else:
            try:
                digest, size = stream_hash(f"{base_key}/{rel}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"异机缺少文件 {rel}: {type(exc).__name__}")
                continue
            if size != expected_size:
                errors.append(f"异机文件大小不匹配: {rel}")
                continue
            if digest != expected_digest:
                errors.append(f"异机文件摘要不匹配: {rel}")
                continue
            if entry.get("encrypted"):
                errors.append(f"缺少解密密钥，无法验证异机密文内容: {rel}")
                continue
        verified += 1
    return {"ok": not errors, "errors": errors, "verified_files": verified, "base_key": base_key}


def sha256_file_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_sftp_target(target: str) -> tuple[str, str] | None:
    if not isinstance(target, str) or ":" not in target:
        return None
    host, remote_path = target.split(":", 1)
    if not host or host.startswith("-") or any(ch.isspace() for ch in host):
        return None
    if not remote_path.startswith("/") or any(ch in remote_path for ch in ("\x00", "\n", "\r")):
        return None
    if any(ch.isspace() or ch in ";|&$`'\"<>(){}[]*?\\" for ch in remote_path):
        return None
    if any(part in ("", ".", "..") for part in remote_path.split("/")[1:]):
        return None
    return host, remote_path


def sync_sftp(source_dir: Path, manifest: dict, target: str) -> dict:
    parsed_target = _parse_sftp_target(target)
    if parsed_target is None:
        return {
            "ok": False,
            "errors": ["SFTP 目标格式应为 user@host:/absolute/path"],
            "method": "sftp",
        }
    host, remote_root = parsed_target
    point_id = manifest["recovery_point_id"]
    if safe_relative_path(point_id) is None or "/" in point_id:
        return {"ok": False, "errors": ["恢复点编号不适合作为远端目录名"], "method": "sftp"}
    ssh = shutil.which("ssh")
    scp = shutil.which("scp")
    if not ssh or not scp:
        return {"ok": False, "errors": ["ssh/scp 不可用"], "method": "sftp"}
    remote_base = f"{remote_root.rstrip('/')}/{point_id}"
    errors: list[str] = []
    verified_files = 0
    names = ["recovery-point-manifest.json", *[e["relative_path"] for e in manifest_files(manifest)]]
    try:
        subprocess.run(
            [ssh, host, f"mkdir -p {shlex.quote(remote_base)}"],
            check=True, timeout=60, capture_output=True,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "errors": [f"远端创建目录失败: {type(exc).__name__}"],
            "remote": f"{host}:{remote_base}",
            "method": "sftp",
        }
    uploaded_rel: list[str] = []
    for name in names:
        rel = safe_relative_path(name)
        if rel is None:
            errors.append(f"非法清单路径: {name!r}")
            continue
        src = resolved_under(source_dir, rel)
        if src is None or not src.is_file():
            errors.append(f"源文件缺失: {name}")
            continue
        remote_file = f"{remote_base}/{rel}"
        remote_dir = remote_file.rsplit("/", 1)[0]
        try:
            subprocess.run(
                [ssh, host, f"mkdir -p {shlex.quote(remote_dir)}"],
                check=True, timeout=60, capture_output=True,
            )
            subprocess.run(
                [scp, str(src), f"{host}:{remote_file}"],
                check=True, timeout=1800, capture_output=True,
            )
            uploaded_rel.append(rel)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"上传失败 {name}: {type(exc).__name__}")
            break
    if not errors:
        for rel in uploaded_rel:
            src = resolved_under(source_dir, rel)
            local_digest = sha256_file(src)
            remote_file = f"{remote_base}/{rel}"
            try:
                proc = subprocess.run(
                    [ssh, host, f"sha256sum -- {shlex.quote(remote_file)}"],
                    check=True, timeout=120, capture_output=True, text=True,
                )
                parts = proc.stdout.split()
                remote_digest = parts[0] if parts else ""
                if remote_digest != local_digest:
                    errors.append(f"远端摘要不一致: {rel}")
                    continue
            except Exception as exc:  # noqa: BLE001
                errors.append(f"远端校验失败 {rel}: {type(exc).__name__}")
                continue
            verified_files += 1
    return {
        "ok": not errors,
        "errors": errors,
        "remote": f"{host}:{remote_base}",
        "method": "sftp",
        "verified_files": verified_files,
    }


def report_heartbeat(args, *, kind: str, status: str, manifest: dict, summary: dict) -> dict:
    if not getattr(args, "api_url", None):
        return {"reported": False, "reason": "未配置 --api-url"}
    token = os.environ.get(getattr(args, "report_token_env", "") or "DAI_OPS_REPORT_TOKEN", "")
    if not token:
        return {"reported": False, "reason": "上报令牌环境变量未设置"}
    import urllib.request

    payload = {
        "batch_id": f"{manifest.get('recovery_point_id')}-{kind}",
        "kind": kind, "recovery_point_id": manifest.get("recovery_point_id"),
        "status": status, "manifest_digest": manifest.get("manifest_self_sha256"),
        "summary": summary,
    }
    request = urllib.request.Request(
        f"{args.api_url.rstrip('/')}/api/v1/admin/monitoring/backup-heartbeats",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Ops-Report-Token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return {"reported": 200 <= response.status < 300, "status": response.status}
    except Exception as exc:  # noqa: BLE001
        return {"reported": False, "reason": type(exc).__name__}


def run_verify(args) -> dict:
    manifest_path = Path(args.manifest)
    try:
        manifest = load_manifest(manifest_path)
    except Exception as exc:  # noqa: BLE001
        message = f"{type(exc).__name__}: {exc}"
        return {
            "ok": False,
            "recovery_point_id": None,
            "files": {"ok": False, "errors": [message], "verified_files": 0,
                      "total_bytes": 0, "sample_restore": None},
            "chain": {"ok": False, "errors": [message], "checked": False},
            "encryption_required": False,
            "errors": [message],
        }
    base_dir = Path(args.base_dir) if args.base_dir else manifest_path.parent
    key = _key_from_args(args)
    file_report = verify_files(manifest, base_dir, key, sample_restore=not args.no_sample_restore)
    try:
        previous = load_manifest(Path(args.previous_manifest)) if args.previous_manifest else None
    except Exception as exc:  # noqa: BLE001
        message = f"上一恢复点清单无效: {type(exc).__name__}: {exc}"
        chain_report = {"ok": False, "errors": [message], "checked": True,
                        "previous_recovery_point_id": None}
    else:
        chain_report = verify_chain(manifest, previous)
    errors = [*file_report["errors"], *chain_report["errors"]]
    report = {
        "ok": not errors,
        "recovery_point_id": manifest["recovery_point_id"],
        "files": file_report,
        "chain": chain_report,
        "encryption_required": bool((manifest.get("encryption") or {}).get("required")),
        "errors": errors,
    }
    return report


def _sync_preflight_errors(manifest: dict, base_dir: Path, key: bytes | None) -> list[str]:
    report = verify_files(manifest, base_dir, key, sample_restore=False)
    if report["ok"]:
        return []
    return [f"同步前恢复点校验失败: {error}" for error in report["errors"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("sync", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--manifest", required=True)
        p.add_argument("--base-dir", default=None, help="本地恢复点目录（默认清单所在目录）")
        p.add_argument("--target", choices=["local", "s3", "sftp"], default="local")
        p.add_argument("--target-dir", default=None)
        p.add_argument("--sftp-target", default=None, help="user@host:/path")
        p.add_argument("--s3-bucket", default=None)
        p.add_argument("--s3-prefix", default=None)
        p.add_argument("--s3-endpoint-url", default=None)
        p.add_argument("--s3-region", default=None)
        p.add_argument("--s3-access-key-env", default="DAI_BACKUP_S3_ACCESS_KEY_ID")
        p.add_argument("--s3-secret-key-env", default="DAI_BACKUP_S3_SECRET_ACCESS_KEY")
        p.add_argument("--key-file", default=None)
        p.add_argument("--key-env", default=None)
        p.add_argument("--previous-manifest", default=None)
        p.add_argument("--no-sample-restore", action="store_true")
        p.add_argument("--retain", type=int, default=2)
        p.add_argument("--prune", action="store_true", help="删除已验证过期恢复点（保留当前与上一恢复点）")
        p.add_argument("--api-url", default=None)
        p.add_argument("--report-token-env", default="DAI_OPS_REPORT_TOKEN")
        p.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(Path(args.manifest))
        base_dir = Path(args.base_dir) if args.base_dir else Path(args.manifest).parent
        key = _key_from_args(args)
        result: dict = {"command": args.command, "ok": True}
        if args.command == "sync":
            preflight_errors = _sync_preflight_errors(manifest, base_dir, key)
            if preflight_errors:
                result.update({"ok": False, "errors": preflight_errors})
            elif args.target == "local":
                if not args.target_dir:
                    raise ValueError("local 目标需要 --target-dir")
                sync = sync_local(base_dir, manifest, Path(args.target_dir))
                result.update(sync)
                if sync["ok"]:
                    verify_dir = Path(args.target_dir) / manifest["recovery_point_id"]
                    file_report = verify_files(manifest, verify_dir, key,
                                               sample_restore=not args.no_sample_restore)
                    result["verify"] = file_report
                    result["ok"] = file_report["ok"]
                    if args.prune and file_report["ok"]:
                        keep = {manifest["recovery_point_id"]}
                        if args.previous_manifest:
                            keep.add(load_manifest(Path(args.previous_manifest))["recovery_point_id"])
                        result["prune"] = prune_local(
                            Path(args.target_dir), keep_point_ids=keep,
                            instance_id=manifest.get("instance_id"), retain=args.retain,
                            key=key,
                        )
            elif args.target == "s3":
                if not args.s3_bucket:
                    raise ValueError("S3 目标需要 --s3-bucket")
                sync = sync_s3(base_dir, manifest, args)
                result.update(sync)
                if sync["ok"]:
                    verify = verify_s3(manifest, args, key=key)
                    result["verify"] = verify
                    result["ok"] = verify["ok"]
            else:
                if not args.sftp_target:
                    raise ValueError("SFTP 目标需要 --sftp-target")
                sync = sync_sftp(base_dir, manifest, args.sftp_target)
                result.update(sync)
            result["heartbeat"] = report_heartbeat(
                args, kind="offsite", status="ok" if result.get("ok") else "failed",
                manifest=manifest, summary={k: result.get(k) for k in ("ok", "target", "bucket", "remote")},
            )
        else:
            result.update(run_verify(args))
            result["heartbeat"] = report_heartbeat(
                args, kind="verify", status="ok" if result.get("ok") else "failed",
                manifest=manifest, summary={k: result.get(k) for k in ("ok", "errors")},
            )
        code = 0 if result.get("ok") else 1
    except Exception as exc:  # noqa: BLE001
        result = {"command": args.command, "ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
        code = 1
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
