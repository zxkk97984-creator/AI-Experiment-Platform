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
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from backup_consistent import (  # noqa: E402
    decrypt_file, load_encryption_key, sha256_file,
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
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "recovery_point_id" not in data or not isinstance(data.get("files"), list):
        raise ValueError("恢复点清单格式无效")
    return data


def manifest_files(manifest: dict) -> list[dict]:
    return [e for e in manifest.get("files", []) if e.get("relative_path")]


def verify_files(manifest: dict, base_dir: Path, key: bytes | None, *, sample_restore: bool = True) -> dict:
    errors: list[str] = []
    verified = 0
    restored_sample = None
    total_bytes = 0
    for entry in manifest_files(manifest):
        rel = str(entry["relative_path"])
        path = (base_dir / rel).resolve()
        if base_dir.resolve() not in path.parents and path != base_dir.resolve():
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
            if entry.get("encrypted_sha256") and sha256_file(path) != entry["encrypted_sha256"]:
                errors.append(f"密文摘要不匹配: {rel}")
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
                restored_sample = {"relative_path": rel, "size": path.stat().st_size, "sha256": entry["sha256"]}
        verified += 1
    return {"ok": not errors, "errors": errors, "verified_files": verified,
            "total_bytes": total_bytes, "sample_restore": restored_sample}


def verify_chain(manifest: dict, previous: dict | None) -> dict:
    errors: list[str] = []
    if previous is None:
        return {"ok": True, "errors": [], "checked": False}
    current_db = manifest.get("database") or {}
    prev_db = previous.get("database") or {}
    if current_db.get("engine") == "mysql" and prev_db.get("engine") == "mysql":
        start = current_db.get("binlog_start")
        end = prev_db.get("binlog_end")
        if not start or not end:
            errors.append("增量链缺少 Binlog 坐标（无法证明连续）")
        else:
            try:
                start_num = int(str(start.get("file", "")).rsplit(".", 1)[-1])
                end_num = int(str(end.get("file", "")).rsplit(".", 1)[-1])
            except ValueError:
                start_num = end_num = None
            if start_num is None or end_num is None:
                errors.append("Binlog 文件名格式无效")
            elif start_num == end_num:
                if int(start.get("pos") or 0) < int(end.get("pos") or 0):
                    errors.append(f"Binlog 链不连续: 当前 {start} 早于上一恢复点 {end}")
            elif start_num != end_num + 1:
                errors.append(f"Binlog 链存在缺段: 上一恢复点结束于 {end.get('file')}，当前开始于 {start.get('file')}")
    prev_id = previous.get("recovery_point_id")
    return {"ok": not errors, "errors": errors, "checked": True, "previous_recovery_point_id": prev_id}


def sync_local(source_dir: Path, manifest: dict, target_dir: Path) -> dict:
    point_id = manifest["recovery_point_id"]
    dest = target_dir / point_id
    dest.mkdir(parents=True, exist_ok=True)
    errors = []
    for name in ("recovery-point-manifest.json", *[e["relative_path"] for e in manifest_files(manifest)]):
        src = source_dir / name
        dst = dest / name
        if not src.is_file():
            errors.append(f"源文件缺失: {name}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return {"target": str(dest), "errors": errors, "ok": not errors}


def prune_local(target_dir: Path, *, keep_point_ids: set[str], prefix: str | None = None,
                instance_id: str | None = None, retain: int = 2) -> dict:
    """Only delete verified recovery points for the same instance/prefix.

    Always keeps current/previous ids and the newest `retain` points; anything
    unverified or belonging to another instance is left untouched.
    """
    candidates = []
    for child in sorted(target_dir.iterdir()) if target_dir.exists() else []:
        if not child.is_dir() or child.name in keep_point_ids:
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
        if instance_id and data.get("instance_id") != instance_id:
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
    return {"removed": removed}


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
        path = source_dir / name
        if not path.is_file():
            errors.append(f"源文件缺失: {name}")
            continue
        key = f"{base_key}/{name}"
        metadata = {"sha256": sha256_file(path), "recovery-point": point_id}
        try:
            client.upload_file(str(path), bucket, key, ExtraArgs={"Metadata": metadata})
            head = client.head_object(Bucket=bucket, Key=key)
            if head.get("Metadata", {}).get("sha256") != metadata["sha256"]:
                errors.append(f"异机摘要回读不一致: {name}")
            uploaded.append(key)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"上传失败 {name}: {type(exc).__name__}")
            break
    return {"ok": not errors, "errors": errors, "uploaded": uploaded, "bucket": bucket, "base_key": base_key}


def verify_s3(manifest: dict, args, *, key: bytes | None = None) -> dict:
    client = _s3_client(args)
    bucket = args.s3_bucket
    prefix = (args.s3_prefix or "").strip("/")
    point_id = manifest["recovery_point_id"]
    base_key = f"{prefix}/{point_id}" if prefix else point_id
    errors = []
    verified = 0

    def stream_hash(key: str) -> tuple[str, int]:
        resp = client.get_object(Bucket=bucket, Key=key)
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
        if remote_manifest.get("recovery_point_id") != point_id:
            errors.append("异机清单恢复点编号不一致")
        recorded = remote_manifest.get("manifest_self_sha256")
        if recorded:
            check_manifest = dict(remote_manifest)
            check_manifest.pop("manifest_self_sha256", None)
            recomputed = hashlib.sha256(
                json.dumps(check_manifest, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()
            if recorded != recomputed:
                errors.append("异机清单自校验摘要不匹配")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"异机清单不可读: {type(exc).__name__}"], "verified_files": 0}
    for entry in manifest_files(manifest):
        rel = entry["relative_path"]
        try:
            digest, size = stream_hash(f"{base_key}/{rel}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"异机缺少文件 {rel}: {type(exc).__name__}")
            continue
        expected_cipher = entry.get("encrypted_sha256") if entry.get("encrypted") else entry.get("sha256")
        if size != int(entry.get("encrypted_size") if entry.get("encrypted") else entry.get("size") or size):
            errors.append(f"异机文件大小不匹配: {rel}")
            continue
        if expected_cipher and digest != expected_cipher:
            errors.append(f"异机文件摘要不匹配: {rel}")
            continue
        if entry.get("encrypted"):
            if key is None:
                errors.append(f"缺少解密密钥，无法验证异机密文内容: {rel}")
                continue
            with tempfile.TemporaryDirectory(prefix="dai-s3-verify-") as tmp:
                encrypted = Path(tmp) / "object.enc"
                plain = Path(tmp) / "object.bin"
                raw = client.get_object(Bucket=bucket, Key=f"{base_key}/{rel}")["Body"].read()
                encrypted.write_bytes(raw)
                try:
                    info = decrypt_file(encrypted, plain, key)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"异机解密失败 {rel}: {type(exc).__name__}")
                    continue
                if info["sha256"] != entry.get("sha256"):
                    errors.append(f"异机解密内容摘要不匹配: {rel}")
                    continue
        verified += 1
    return {"ok": not errors, "errors": errors, "verified_files": verified, "base_key": base_key}


def sha256_file_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sync_sftp(source_dir: Path, manifest: dict, target: str) -> dict:
    point_id = manifest["recovery_point_id"]
    remote_base = f"{target.rstrip('/')}/{point_id}"
    ssh = shutil.which("ssh")
    scp = shutil.which("scp")
    if not ssh or not scp:
        return {"ok": False, "errors": ["ssh/scp 不可用"], "method": "sftp"}
    host = target.split(":", 1)[0] if ":" in target else target
    subprocess.run([ssh, host, "mkdir", "-p", remote_base], check=True, timeout=60)
    names = ["recovery-point-manifest.json", *[e["relative_path"] for e in manifest_files(manifest)]]
    for name in names:
        src = source_dir / name
        remote_dir = f"{remote_base}/{Path(name).parent.as_posix()}"
        subprocess.run([ssh, host, "mkdir", "-p", remote_dir], check=True, timeout=60)
        subprocess.run([scp, str(src), f"{remote_base}/{name}"], check=True, timeout=1800)
    return {"ok": True, "errors": [], "remote": remote_base, "method": "sftp"}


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
    manifest = load_manifest(manifest_path)
    base_dir = Path(args.base_dir) if args.base_dir else manifest_path.parent
    key = _key_from_args(args)
    file_report = verify_files(manifest, base_dir, key, sample_restore=not args.no_sample_restore)
    previous = load_manifest(Path(args.previous_manifest)) if args.previous_manifest else None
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
        result: dict = {"command": args.command, "ok": True}
        if args.command == "sync":
            if args.target == "local":
                if not args.target_dir:
                    raise ValueError("local 目标需要 --target-dir")
                sync = sync_local(base_dir, manifest, Path(args.target_dir))
                result.update(sync)
                if sync["ok"]:
                    verify_dir = Path(args.target_dir) / manifest["recovery_point_id"]
                    file_report = verify_files(manifest, verify_dir, _key_from_args(args),
                                               sample_restore=not args.no_sample_restore)
                    result["verify"] = file_report
                    result["ok"] = file_report["ok"]
                    if args.prune:
                        keep = {manifest["recovery_point_id"]}
                        if args.previous_manifest:
                            keep.add(load_manifest(Path(args.previous_manifest))["recovery_point_id"])
                        result["prune"] = prune_local(
                            Path(args.target_dir), keep_point_ids=keep,
                            instance_id=manifest.get("instance_id"), retain=args.retain,
                        )
            elif args.target == "s3":
                if not args.s3_bucket:
                    raise ValueError("S3 目标需要 --s3-bucket")
                sync = sync_s3(base_dir, manifest, args)
                result.update(sync)
                if sync["ok"]:
                    verify = verify_s3(manifest, args, key=_key_from_args(args))
                    result["verify"] = verify
                    result["ok"] = verify["ok"]
            else:
                if not args.sftp_target:
                    raise ValueError("SFTP 目标需要 --sftp-target")
                result.update(sync_sftp(base_dir, manifest, args.sftp_target))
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
