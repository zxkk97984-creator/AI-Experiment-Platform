#!/usr/bin/env python3
"""Verify pinned image supply, platform architecture and runtime availability (plan 03.4).

Checks the deployment manifest's digest-pinned references, compares local image
IDs / registry digests with the expected platform, optionally pulls and runs a
small command inside each image, and verifies the previous known-good version
remains pullable for rollback.  Missing image, wrong architecture, registry
failure and previous-version rollback are reported separately.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

DIGEST_REF_RE = re.compile(r"^(?P<repo>[^\s@]+)@sha256:(?P<digest>[0-9a-f]{64})$")
PLACEHOLDER_RE = re.compile(r"^(?:0{64}|1{64})$")


def parse_ref(ref: str) -> dict:
    match = DIGEST_REF_RE.fullmatch(str(ref or "").strip())
    if not match:
        return {"valid": False, "error": "not a pinned repository@sha256 reference"}
    digest = match.group("digest")
    if PLACEHOLDER_RE.fullmatch(digest) or digest.startswith("0000") or digest.startswith("1111"):
        return {"valid": False, "error": "placeholder digest"}
    return {"valid": True, "repository": match.group("repo"), "digest": f"sha256:{digest}"}


def _run_json(argv: list[str], timeout: float = 60.0) -> tuple[bool, Any, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, None, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        return False, None, (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
    return True, proc.stdout, ""


def docker_image_inspect(ref: str) -> dict:
    ok, out, err = _run_json(["docker", "image", "inspect", ref])
    if not ok:
        return {"available": False, "error": err}
    try:
        data = json.loads(out)
    except ValueError:
        return {"available": False, "error": "invalid docker inspect output"}
    if not isinstance(data, list) or not data:
        return {"available": False, "error": "empty inspect result"}
    info = data[0]
    repo_digests = list(info.get("RepoDigests") or [])
    return {
        "available": True,
        "id": info.get("Id"),
        "os": info.get("Os"),
        "architecture": info.get("Architecture"),
        "platform": f"{info.get('Os')}/{info.get('Architecture')}",
        "repo_digests": repo_digests,
    }


def docker_pull(ref: str) -> tuple[bool, str]:
    ok, _out, err = _run_json(["docker", "pull", ref], timeout=900.0)
    return ok, err


def docker_manifest_digest(ref: str) -> dict:
    ok, out, err = _run_json(["docker", "manifest", "inspect", ref], timeout=120.0)
    if not ok:
        return {"available": False, "error": err}
    try:
        data = json.loads(out)
    except ValueError:
        return {"available": False, "error": "invalid manifest inspect output"}
    descriptor = data.get("Descriptor") if isinstance(data, dict) else None
    if isinstance(descriptor, dict):
        return {"available": True, "digest": descriptor.get("digest"), "platforms": []}
    if isinstance(data, dict) and data.get("manifests"):
        platforms = [f"{m.get('platform', {}).get('os')}/{m.get('platform', {}).get('architecture')}" for m in data["manifests"]]
        return {"available": True, "digest": None, "platforms": platforms}
    return {"available": True, "digest": data.get("digest") if isinstance(data, dict) else None, "platforms": []}


def evaluate_supply(
    manifest: dict,
    inspections: dict[str, dict],
    *,
    expected_platform: str | None = None,
    expected_digests: dict[str, str] | None = None,
    previous_refs: dict[str, str] | None = None,
    previous_available: dict[str, bool] | None = None,
) -> dict:
    """Pure evaluation over collected inspection data (unit-testable)."""
    errors: list[str] = []
    warnings: list[str] = []
    results: list[dict] = []
    expected_platform = expected_platform or str((manifest.get("identity") or {}).get("architecture") or "linux/amd64")
    images = manifest.get("images") or {}
    required = ("backend", "frontend", "judge", "kernel", "mysql", "redis")
    if (manifest.get("resources") or {}).get("lab", {}).get("gpu_enabled"):
        required = (*required, "gpu_kernel")
    checked_roles = []
    for role in required:
        ref = str(images.get(role) or "").strip()
        parsed = parse_ref(ref)
        if not parsed["valid"]:
            errors.append(f"{role}: {parsed['error']} ({ref[:60] or '<empty>'})")
            results.append({"role": role, "ref": ref, "ok": False, "category": "invalid_reference"})
            continue
        checked_roles.append(role)
        info = (inspections or {}).get(role) or {"available": False, "error": "未检查"}
        if not info.get("available"):
            category = "repository_unavailable" if "pull" in str(info.get("error", "")).lower() or "manifest" in str(info.get("error", "")).lower() else "missing_image"
            errors.append(f"{role}: 镜像不可用（{category}）: {info.get('error', '')[:160]}")
            results.append({"role": role, "ref": ref, "ok": False, "category": category})
            continue
        platform = info.get("platform") or f"{info.get('os')}/{info.get('architecture')}"
        if platform and platform != expected_platform:
            errors.append(f"{role}: 平台架构不符（{platform} != {expected_platform}）")
            results.append({"role": role, "ref": ref, "ok": False, "category": "wrong_architecture", "platform": platform})
            continue
        expected_digest = (expected_digests or {}).get(role) or parsed["digest"]
        repo_digests = [str(x) for x in (info.get("repo_digests") or [])]
        digest_ok = (not repo_digests) or any(expected_digest in item for item in repo_digests) or (info.get("digest") == expected_digest)
        if repo_digests and not digest_ok:
            errors.append(f"{role}: 摘要不匹配（期望 {expected_digest}）")
            results.append({"role": role, "ref": ref, "ok": False, "category": "digest_mismatch", "repo_digests": repo_digests})
            continue
        results.append({"role": role, "ref": ref, "ok": True, "platform": platform,
                        "image_id": info.get("id"), "repo_digests": repo_digests})

    # Legacy basic local ID vs registry digest for V2 environment versions.
    basic_digest = str(images.get("basic_environment_digest") or "").strip()
    basic_check = {"ok": False, "mode": "legacy_local_id", "digest": basic_digest}
    local_id = (inspections or {}).get("basic_local", {}).get("id")
    registry_digest = (inspections or {}).get("basic_registry", {}).get("digest")
    if basic_digest.startswith("sha256:") and re.fullmatch(r"sha256:[0-9a-f]{64}", basic_digest):
        if local_id and local_id == basic_digest:
            basic_check = {"ok": True, "mode": "legacy_local_id", "digest": basic_digest}
        elif registry_digest and registry_digest == basic_digest:
            basic_check = {"ok": True, "mode": "registry_digest", "digest": basic_digest}
        else:
            warnings.append("basic 环境镜像摘要未与当前本机 ID 或 Registry 摘要对照（需在目标 daemon 现场执行）")
    else:
        errors.append("basic_environment_digest 不是合法摘要或为占位值")

    # Previous known-good versions must remain pullable for rollback.
    rollback = []
    for role, prev_ref in (previous_refs or {}).items():
        parsed = parse_ref(prev_ref)
        if not parsed["valid"]:
            errors.append(f"回退版本 {role} 引用无效: {prev_ref[:60]}")
            continue
        available = bool((previous_available or {}).get(role, False))
        rollback.append({"role": role, "ref": prev_ref, "available": available})
        if not available:
            errors.append(f"上一可用版本不可回拉: {role} {prev_ref[:60]}")
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "results": results,
        "basic_environment": basic_check,
        "rollback": rollback,
        "checked_roles": checked_roles,
    }


def check_environment_versions(versions: list[dict], *, local_basic_id: str | None = None,
                               registry_digests: dict[str, str] | None = None) -> dict:
    """Check environment version image digests: legacy basic local ID vs V2 registry digest."""
    errors: list[str] = []
    items = []
    for version in versions:
        profile = str(version.get("profile_slug") or version.get("profile") or "")
        digest = str(version.get("image_digest") or "")
        build_mode = str(version.get("build_mode") or "legacy")
        is_v2 = profile != "basic" or build_mode == "v2"
        if not digest:
            errors.append(f"环境 {profile} v{version.get('version_number')} 缺少 image_digest")
            continue
        if is_v2:
            parsed = parse_ref(digest)
            if not parsed["valid"]:
                errors.append(f"V2 环境 {profile} v{version.get('version_number')} 必须使用仓库摘要: {digest[:60]}")
                continue
            expected = (registry_digests or {}).get(profile)
            if expected and expected != parsed["digest"]:
                errors.append(f"V2 环境 {profile} 仓库摘要不匹配（期望 {expected}）")
                continue
            items.append({"profile": profile, "version": version.get("version_number"), "mode": "registry_digest", "ok": True})
        else:
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                errors.append(f"Legacy basic 环境 image_digest 必须是目标 daemon 本机镜像 ID: {digest[:60]}")
                continue
            if local_basic_id and local_basic_id != digest:
                errors.append(f"Legacy basic 本机镜像 ID 不匹配（{local_basic_id} != {digest[:24]}…）")
                continue
            items.append({"profile": profile, "version": version.get("version_number"), "mode": "local_image_id", "ok": True})
    return {"ok": not errors, "errors": errors, "items": items}


def run_live_checks(manifest: dict, *, pull: bool, smoke: bool, previous_refs: dict[str, str] | None) -> dict:
    images = manifest.get("images") or {}
    inspections: dict[str, dict] = {}
    errors: list[str] = []
    roles = ["backend", "frontend", "judge", "kernel", "mysql", "redis"]
    if (manifest.get("resources") or {}).get("lab", {}).get("gpu_enabled"):
        roles.append("gpu_kernel")
    for role in roles:
        ref = str(images.get(role) or "").strip()
        if not parse_ref(ref)["valid"]:
            continue
        if pull:
            ok, err = docker_pull(ref)
            if not ok:
                inspections[role] = {"available": False, "error": f"pull failed: {err}"}
                continue
        inspections[role] = docker_image_inspect(ref)
        if smoke and inspections[role].get("available"):
            argv = ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python", ref, "--version"] \
                if role in ("backend", "judge", "kernel", "gpu_kernel") else \
                ["docker", "run", "--rm", "--network", "none", "--entrypoint", "nginx", ref, "-v"]
            ok, out, err = _run_json(argv, timeout=120.0)
            inspections[role]["smoke_ok"] = ok
            if not ok:
                errors.append(f"{role}: 运行 smoke 失败: {err[:160]}")
    # basic environment: legacy local image ID vs registry digest if local tag provided
    basic_local_tag = str((manifest.get("verification") or {}).get("basic_local_tag") or "dai-env-basic:ci")
    basic = docker_image_inspect(basic_local_tag)
    if basic.get("available"):
        inspections["basic_local"] = {"id": basic.get("id")}
    previous_available = {}
    for role, ref in (previous_refs or {}).items():
        if pull:
            ok, _err = docker_pull(ref)
            previous_available[role] = ok
        else:
            previous_available[role] = docker_image_inspect(ref).get("available", False)
    report = evaluate_supply(manifest, inspections, previous_refs=previous_refs,
                             previous_available=previous_available)
    report["errors"] = [*errors, *report["errors"]]
    report["ok"] = not report["errors"]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--pull", action="store_true", help="实际拉取并核对仓库摘要")
    parser.add_argument("--smoke", action="store_true", help="拉取后运行最小 smoke 命令")
    parser.add_argument("--previous-ref", action="append", default=[], metavar="ROLE=REF",
                        help="上一可用版本引用（验证回退可回拉）")
    parser.add_argument("--offline-inspections", type=Path, default=None,
                        help="离线检查结果 JSON（测试/无 Docker 主机使用）")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    if yaml is None:
        print(json.dumps({"ok": False, "errors": ["缺少 PyYAML"]}, ensure_ascii=False))
        return 1
    manifest = yaml.safe_load(args.manifest.read_text(encoding="utf-8")) or {}
    previous_refs = {}
    for item in args.previous_ref:
        if "=" in item:
            role, ref = item.split("=", 1)
            previous_refs[role.strip()] = ref.strip()
    if args.offline_inspections:
        data = json.loads(args.offline_inspections.read_text(encoding="utf-8"))
        report = evaluate_supply(
            manifest, data.get("inspections") or {},
            expected_digests=data.get("expected_digests") or {},
            previous_refs=previous_refs,
            previous_available=data.get("previous_available") or {},
        )
    else:
        report = run_live_checks(manifest, pull=args.pull, smoke=args.smoke, previous_refs=previous_refs)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
