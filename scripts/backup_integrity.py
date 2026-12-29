"""Shared integrity helpers for recovery-point manifests and safe paths.

All backup/restore scripts use the same canonical manifest digest, structural
validation and relative-path rules so a tampered or truncated manifest can
never be accepted as a valid recovery point.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_AREA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def canonical_manifest_digest(manifest: dict) -> str:
    """Compute the manifest self digest with the digest field excluded."""
    payload = dict(manifest)
    payload.pop("manifest_self_sha256", None)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def safe_relative_path(value: object) -> str | None:
    """Return a normalized POSIX relative path or None if unsafe."""
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    if "\\" in value or value.startswith("/") or value.startswith("~") or _DRIVE_RE.match(value):
        return None
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return value


def safe_area(value: object) -> bool:
    return isinstance(value, str) and bool(_AREA_RE.match(value))


def resolved_under(base: Path, relative: object) -> Path | None:
    """Resolve a relative manifest path strictly inside ``base``."""
    rel = safe_relative_path(relative)
    if rel is None:
        return None
    base_resolved = Path(base).resolve()
    candidate = (base_resolved / rel).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError:
        return None
    return candidate


def validate_manifest(manifest: object, *, require_self_hash: bool = True) -> list[str]:
    """Validate structure, hashes and encryption policy of a recovery point manifest."""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["恢复点清单不是 JSON 对象"]

    point_id = manifest.get("recovery_point_id")
    if not isinstance(point_id, str) or not point_id.strip():
        errors.append("恢复点清单缺少 recovery_point_id")

    recorded = manifest.get("manifest_self_sha256")
    if recorded is not None:
        if not isinstance(recorded, str) or not _HEX64.match(recorded):
            errors.append("恢复点清单自校验摘要格式无效")
        elif recorded != canonical_manifest_digest(manifest):
            errors.append("恢复点清单自校验摘要不匹配")
    elif require_self_hash:
        errors.append("恢复点清单缺少自校验摘要")

    encryption = manifest.get("encryption")
    if encryption is not None and not isinstance(encryption, dict):
        errors.append("恢复点清单 encryption 字段格式无效")
        encryption = {}
    encryption = encryption or {}
    encryption_required = bool(encryption.get("required"))
    if encryption_required:
        if encryption.get("algorithm") != "AES-256-GCM":
            errors.append("清单要求加密但算法不是 AES-256-GCM")
        if not encryption.get("key_ref"):
            errors.append("清单要求加密但缺少密钥版本引用")

    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        errors.append("恢复点清单缺少文件条目")
        files = []

    seen_paths: set[str] = set()
    has_database = False
    for index, entry in enumerate(files, start=1):
        if not isinstance(entry, dict):
            errors.append(f"清单第 {index} 个条目格式无效")
            continue
        rel = safe_relative_path(entry.get("relative_path"))
        label = rel if rel is not None else repr(entry.get("relative_path"))
        if rel is None:
            errors.append(f"清单条目路径非法: {label}")
        elif rel in seen_paths:
            errors.append(f"清单条目路径重复: {rel}")
        else:
            seen_paths.add(rel)

        area = entry.get("area")
        if not safe_area(area):
            errors.append(f"清单条目 area 非法: {area!r}")
        if area == "database":
            has_database = True

        size = entry.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            errors.append(f"清单条目缺少有效 size: {label}")
        sha = entry.get("sha256")
        if not isinstance(sha, str) or not _HEX64.match(sha):
            errors.append(f"清单条目缺少有效 sha256: {label}")

        if entry.get("encrypted"):
            encrypted_sha = entry.get("encrypted_sha256")
            if not isinstance(encrypted_sha, str) or not _HEX64.match(encrypted_sha):
                errors.append(f"加密条目缺少有效 encrypted_sha256: {label}")
            encrypted_size = entry.get("encrypted_size")
            if not isinstance(encrypted_size, int) or isinstance(encrypted_size, bool) or encrypted_size <= 0:
                errors.append(f"加密条目缺少有效 encrypted_size: {label}")
        elif encryption_required:
            errors.append(f"清单要求加密但条目未加密: {label}")

        if "source_name" in entry and entry.get("source_name") not in (None, ""):
            if safe_relative_path(entry.get("source_name")) is None:
                errors.append(f"清单条目 source_name 非法: {entry.get('source_name')!r}")

    if not has_database:
        errors.append("恢复点清单缺少数据库条目")

    database = manifest.get("database")
    if not isinstance(database, dict) or database.get("engine") not in ("sqlite", "mysql"):
        errors.append("恢复点清单缺少有效数据库元数据")

    total = manifest.get("total_plaintext_bytes")
    if total is not None and (not isinstance(total, int) or isinstance(total, bool) or total < 0):
        errors.append("清单 total_plaintext_bytes 无效")

    return errors


def load_manifest_file(path: Path, *, require_self_hash: bool = True) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    errors = validate_manifest(data, require_self_hash=require_self_hash)
    if errors:
        raise ValueError("恢复点清单无效: " + "; ".join(errors))
    return data
