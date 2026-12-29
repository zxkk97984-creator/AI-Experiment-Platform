#!/usr/bin/env python3
"""Verify a DAI production deployment manifest (plan 03.1).

Checks required identity/network/image/storage/backup/secret fields, rejects
mutable image tags and placeholder digests, verifies resource and connection
budgets, detects shared path/port/volume/instance conflicts and produces an
effective-value report.  Never reads or prints secret values.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - environment dependent
    yaml = None

DIGEST_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._\-/:]*(?:@sha256:[0-9a-f]{64})$")
DIGEST_ONLY_RE = re.compile(r"^(?:[^\s@]+@)?sha256:[0-9a-f]{64}$")
PLACEHOLDER_DIGEST_RE = re.compile(r"sha256:(0{64}|1{64})$|sha256:0{12}|sha256:1{12}")
ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
REQUIRED_SECTIONS = ("identity", "network", "images", "resources", "storage", "backup", "services", "secret_refs", "compatibility")


class ManifestError(ValueError):
    pass


def expand_env(value: Any, env: dict[str, str], unresolved: set[str]) -> Any:
    if isinstance(value, str):
        def repl(match: re.Match) -> str:
            name, default = match.group(1), match.group(2)
            if name in env and env[name] != "":
                return env[name]
            if default is not None:
                return default
            unresolved.add(name)
            return match.group(0)
        return ENV_REF_RE.sub(repl, value)
    if isinstance(value, list):
        return [expand_env(item, env, unresolved) for item in value]
    if isinstance(value, dict):
        return {key: expand_env(item, env, unresolved) for key, item in value.items()}
    return value


def load_env_file(path: Path | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if path is None:
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def load_manifest(path: Path, env: dict[str, str] | None = None) -> tuple[dict, set[str]]:
    if yaml is None:
        raise ManifestError("缺少 PyYAML，无法解析部署清单")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ManifestError("部署清单根节点必须是对象")
    merged_env = {**os.environ, **(env or {})}
    unresolved: set[str] = set()
    data = expand_env(raw, merged_env, unresolved)
    return data, unresolved


def _host_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "linux/amd64"
    if machine in ("aarch64", "arm64"):
        return "linux/arm64"
    return machine


def _is_positive_number(value: Any) -> bool:
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def _is_placeholder(value: Any) -> bool:
    text = str(value or "")
    return bool(ENV_REF_RE.search(text)) or not text.strip()


def _check_digest(errors: list[str], warnings: list[str], label: str, value: Any, *,
                  digest_only: bool = False, strict: bool = True) -> None:
    text = str(value or "").strip()
    if not text or ENV_REF_RE.search(text):
        if strict:
            errors.append(f"{label} 未配置真实镜像摘要")
        else:
            warnings.append(f"{label} 仍为待填充占位符")
        return
    pattern = DIGEST_ONLY_RE if digest_only else DIGEST_REF_RE
    if not pattern.fullmatch(text):
        errors.append(f"{label} 必须是不可变仓库@sha256 摘要引用（当前: {text[:80]}）")
        return
    if PLACEHOLDER_DIGEST_RE.search(text):
        errors.append(f"{label} 使用了占位 digest，禁止用于发布")


def _paths_conflict(paths: list[tuple[str, str]]) -> list[str]:
    conflicts: list[str] = []
    normalized = []
    for label, raw in paths:
        text = str(raw or "").strip()
        if not text:
            continue
        if not text.startswith("/"):
            conflicts.append(f"{label} 必须是绝对路径: {text}")
            continue
        normalized.append((label, Path(text).resolve()))
    for i, (label_a, path_a) in enumerate(normalized):
        for label_b, path_b in normalized[i + 1:]:
            if path_a == path_b:
                conflicts.append(f"路径冲突：{label_a} 与 {label_b} 指向同一目录 {path_a}")
            elif path_a in path_b.parents or path_b in path_a.parents:
                conflicts.append(f"路径重叠：{label_a} 与 {label_b} 存在父子包含关系")
    return conflicts


def validate_manifest(
    data: dict,
    *,
    strict: bool = True,
    unresolved: set[str] | None = None,
    env: dict[str, str] | None = None,
    arch: str | None = None,
    other_manifest: dict | None = None,
) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    unresolved = unresolved or set()
    env = env or {}

    for section in REQUIRED_SECTIONS:
        if not isinstance(data.get(section), dict):
            errors.append(f"缺少必需配置段: {section}")
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}

    # identity
    identity = data["identity"]
    instance_id = str(identity.get("instance_id") or "").strip()
    if not instance_id or ENV_REF_RE.search(instance_id):
        (errors if strict else warnings).append("identity.instance_id 未配置")
    if len(instance_id) > 120:
        errors.append("identity.instance_id 超过 120 字符")
    purpose = str(identity.get("purpose") or "")
    if purpose not in ("production", "staging", "recovery-drill", "development"):
        errors.append(f"identity.purpose 不受支持: {purpose}")
    declared_arch = str(identity.get("architecture") or "")
    host_arch = arch or _host_arch()
    if declared_arch != host_arch:
        errors.append(f"架构不兼容：清单 {declared_arch} 与当前主机 {host_arch} 不一致")
    if purpose == "production":
        for field in ("app_version", "git_sha", "build_time"):
            value = str(identity.get(field) or "").strip()
            if not value or ENV_REF_RE.search(value) or value in ("unknown", "dev"):
                if strict:
                    errors.append(f"production 发布需要有效的 identity.{field}")
                else:
                    warnings.append(f"identity.{field} 仍为占位符（发布前必须填充）")

    # images
    images = data["images"]
    for key in ("backend", "frontend", "judge", "kernel", "mysql", "redis"):
        _check_digest(errors, warnings, f"images.{key}", images.get(key), strict=strict)
    _check_digest(errors, warnings, "images.basic_environment_digest",
                  images.get("basic_environment_digest"), digest_only=True, strict=strict)
    if (data.get("resources") or {}).get("lab", {}).get("gpu_enabled"):
        _check_digest(errors, warnings, "images.gpu_kernel", images.get("gpu_kernel"), strict=strict)

    # network
    network = data["network"]
    if not (0 < int(network.get("external_http_port") or 0) < 65536):
        errors.append("network.external_http_port 无效")
    if not str(network.get("external_bind") or "").strip():
        errors.append("network.external_bind 未配置")
    internal_only = set(network.get("internal_only_services") or [])
    if not {"mysql", "redis"} <= internal_only:
        errors.append("network.internal_only_services 必须包含 mysql 与 redis")
    if purpose == "production":
        cors = str(network.get("cors_origins") or "")
        if _is_placeholder(cors) and not strict:
            warnings.append("network.cors_origins 仍为待填充占位符")
        elif not cors or "localhost" in cors or "127.0.0.1" in cors or "*" in cors:
            errors.append("production 的 cors_origins 必须是真实域名且不含通配符/本地地址")
        trusted = str(network.get("trusted_proxy_cidrs") or "")
        if _is_placeholder(trusted) and not strict:
            warnings.append("network.trusted_proxy_cidrs 仍为待填充占位符")
        elif not trusted.strip():
            errors.append("production 必须配置 network.trusted_proxy_cidrs")
    if str(network.get("https_termination") or "") not in ("school-gateway", "container-proxy"):
        errors.append("network.https_termination 必须是 school-gateway 或 container-proxy")

    # resources budget
    resources = data["resources"]
    host_cpu = resources.get("host_cpus")
    host_mem = resources.get("host_memory_mb")
    host_disk = resources.get("host_disk_gb")
    for label, value in (("host_cpus", host_cpu), ("host_memory_mb", host_mem), ("host_disk_gb", host_disk)):
        if not _is_positive_number(value):
            errors.append(f"resources.{label} 必须为正数")
    cpu_limits = resources.get("service_cpu_limits") or {}
    mem_limits = resources.get("service_memory_limits_mb") or {}
    lab = resources.get("lab") or {}
    try:
        service_cpu = sum(float(v) for v in cpu_limits.values())
        service_mem = sum(float(v) for v in mem_limits.values())
        lab_cpu = float(lab.get("total_cpus") or 0)
        lab_mem = float(lab.get("total_memory_mb") or 0)
        reserved_mem = float(lab.get("interactive_reserved_memory_mb") or 0)
        if service_cpu + lab_cpu > float(host_cpu):
            errors.append(f"CPU 预算超限：服务 {service_cpu} + 实验 {lab_cpu} > 主机 {host_cpu}")
        if service_mem + lab_mem > float(host_mem):
            errors.append(f"内存预算超限：服务 {service_mem} + 实验 {lab_mem} > 主机 {host_mem}")
        if reserved_mem >= lab_mem:
            errors.append("实验交互预留内存必须小于实验总内存")
        if not _is_positive_number(lab.get("max_kernels")) or not _is_positive_number(lab.get("training_concurrency")):
            errors.append("resources.lab.max_kernels 与 training_concurrency 必须为正数")
        if lab.get("gpu_enabled") and not str(lab.get("gpu_devices") or "").strip():
            errors.append("启用 GPU 时必须配置 resources.lab.gpu_devices")
    except (TypeError, ValueError):
        errors.append("resources 数值字段格式无效")
    database = resources.get("database") or {}
    api_pool = int(database.get("api_pool_size") or 0)
    api_overflow = int(database.get("api_max_overflow") or 0)
    cap = int(database.get("total_connection_cap") or 0)
    if api_pool <= 0 or api_overflow < 0:
        errors.append("database 连接池参数无效")
    if cap <= api_pool + api_overflow:
        errors.append("total_connection_cap 必须大于单实例 API 连接上限并覆盖全部服务进程")

    # storage paths
    storage = data["storage"]
    volumes = storage.get("volumes") or {}
    work_dirs = storage.get("work_dirs") or {}
    path_entries = [(f"volumes.{k}", v) for k, v in volumes.items()] + [(f"work_dirs.{k}", v) for k, v in work_dirs.items()]
    errors.extend(_paths_conflict(path_entries))
    shared = storage.get("shared_with_other_instances") or []
    for label, value in path_entries:
        if value in shared:
            warnings.append(f"{label} 声明与其它实例共享 {value}，需评审确认")
    if not str(storage.get("compose_project") or "").strip():
        errors.append("storage.compose_project 未配置")

    # backup
    backup = data["backup"]
    destination = str(backup.get("destination") or "").strip()
    if purpose == "production" and (not destination or ENV_REF_RE.search(destination)):
        (errors if strict else warnings).append("production 必须配置异机备份 backup.destination")
    if str(backup.get("encryption") or "") != "required":
        errors.append("backup.encryption 必须为 required")
    key_ref = str(backup.get("key_ref") or "").strip()
    if not key_ref or ENV_REF_RE.search(key_ref):
        (errors if strict else warnings).append("backup.key_ref 未配置（只记录保管位置，不记录密钥内容）")
    try:
        rpo, rto = float(backup.get("rpo_minutes")), float(backup.get("rto_minutes"))
        exam_rpo, exam_rto = float(backup.get("exam_rpo_minutes")), float(backup.get("exam_rto_minutes"))
        grade_rpo, grade_rto = float(backup.get("grade_rpo_minutes")), float(backup.get("grade_rto_minutes"))
        if not (0 <= rpo <= rto and 0 <= exam_rpo <= exam_rto and 0 <= grade_rpo <= grade_rto):
            errors.append("备份 RPO/RTO 目标必须为非负数且 RPO ≤ RTO")
        if grade_rpo != 0:
            errors.append("已发布官方成绩设计目标要求 grade_rpo_minutes = 0")
    except (TypeError, ValueError):
        errors.append("backup RPO/RTO 字段无效")

    # services
    services = data["services"]
    ai_enabled = bool(services.get("ai_enabled"))
    ai_worker = services.get("ai-worker") or {}
    if not ai_enabled and (ai_worker.get("enabled") or int(ai_worker.get("replicas") or 0) > 0):
        errors.append("未启用外部 AI 时不允许启用 ai-worker（保持零外呼）")
    if ai_enabled:
        if not str(services.get("ai_allowed_modules") or "").strip():
            errors.append("启用外部 AI 时必须显式配置 ai_allowed_modules")
        if not ai_worker.get("enabled") or int(ai_worker.get("replicas") or 0) < 1:
            errors.append("启用外部 AI 时必须启动 ai-worker")
    for name in ("api", "worker", "kernel-worker", "lab-worker", "practice-worker", "account-worker", "environment-builder"):
        spec = services.get(name) or {}
        if spec.get("enabled") and int(spec.get("replicas") or 0) < 1:
            errors.append(f"服务 {name} 已启用但 replicas < 1")

    # secret references: only locations, never raw values
    secrets = data.get("secret_refs") or {}
    for key in ("DAI_SECRET_KEY", "DAI_ACCOUNT_SECURITY_KEYS", "DAI_DATABASE_URL"):
        if key not in secrets:
            errors.append(f"secret_refs 缺少 {key} 的保管位置引用")
    for key, ref in secrets.items():
        if not isinstance(ref, dict) or not ref.get("manager") or not ref.get("path"):
            errors.append(f"secret_refs.{key} 必须包含 manager 与 path（只记录保管位置）")
        if any(marker in key.lower() for marker in ("password", "secret_key")) and isinstance(ref, dict) and "value" in ref:
            errors.append(f"secret_refs.{key} 禁止写入明文值")

    # compatibility
    compat = data["compatibility"]
    revision = str(compat.get("min_database_revision") or "")
    if not re.fullmatch(r"[0-9]{8}_[0-9]{4}|[0-9a-f]{12}", revision):
        errors.append("compatibility.min_database_revision 格式无效")
    if int(compat.get("expected_alembic_heads") or 0) != 1:
        errors.append("expected_alembic_heads 必须为 1")
    if not compat.get("protocol_versions"):
        errors.append("compatibility.protocol_versions 未配置")

    # overlap with another deployment manifest
    if other_manifest:
        other_identity = other_manifest.get("identity") or {}
        if instance_id and instance_id == str(other_identity.get("instance_id") or ""):
            errors.append("实例标识与已有部署冲突")
        other_net = other_manifest.get("network") or {}
        if data["network"].get("external_http_port") == other_net.get("external_http_port"):
            errors.append("外部端口与已有部署冲突")
        other_storage = other_manifest.get("storage") or {}
        other_paths = {**{f"volumes.{k}": v for k, v in (other_storage.get("volumes") or {}).items()},
                       **{f"work_dirs.{k}": v for k, v in (other_storage.get("work_dirs") or {}).items()}}
        mine = dict(path_entries)
        for label_a, path_a in mine.items():
            for label_b, path_b in other_paths.items():
                if not path_a or not path_b:
                    continue
                pa, pb = Path(str(path_a)).resolve(), Path(str(path_b)).resolve()
                if pa == pb or pa in pb.parents or pb in pa.parents:
                    errors.append(f"与已有部署路径重叠：{label_a} 与 {label_b}")
        other_projects = {str(other_storage.get("compose_project") or "")}
        if str(storage.get("compose_project") or "") in other_projects:
            errors.append("Compose 项目名与已有部署冲突")

    if strict:
        for name in sorted(unresolved):
            errors.append(f"环境变量 {name} 未配置，清单仍含未解析占位符")
    elif unresolved:
        warnings.append("未解析占位符（模板模式）: " + ", ".join(sorted(unresolved)))

    effective = {
        "instance_id": instance_id,
        "purpose": purpose,
        "architecture": declared_arch,
        "external_entry": f"{network.get('external_bind')}:{network.get('external_http_port')}",
        "images": {k: images.get(k) for k in ("backend", "frontend", "judge", "kernel", "mysql", "redis")},
        "compose_project": storage.get("compose_project"),
        "volume_paths": volumes,
        "work_dirs": work_dirs,
        "resource_budget": {
            "host_cpus": host_cpu, "service_cpu_limits": service_cpu, "lab_cpus": lab_cpu,
            "host_memory_mb": host_mem, "service_memory_limits_mb": service_mem,
            "lab_memory_mb": lab_mem, "lab_interactive_reserved_mb": reserved_mem,
        },
        "database_connection_cap": cap,
        "ai_enabled": ai_enabled,
        "services_enabled": [name for name, spec in services.items() if isinstance(spec, dict) and spec.get("enabled")],
        "backup": {k: backup.get(k) for k in ("destination", "mode", "encryption", "key_ref", "rpo_minutes", "rto_minutes")},
    }
    return {"ok": not errors, "errors": errors, "warnings": warnings, "effective": effective}


def verify_compose_staging(path: Path, *, base_project: str = "dai-platform") -> list[str]:
    """Verify staging override isolates project, network, volumes, DB, Redis and prefixes."""
    if yaml is None:
        return ["缺少 PyYAML，无法解析 staging compose"]
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["staging compose 根节点必须是对象"]
    project = str(data.get("name") or "")
    if not project or project == base_project:
        errors.append("staging compose 必须使用独立 name（不能与生产同名）")
    networks = data.get("networks") or {}
    if not networks or any(name in ("default", "dai-net", "dai-network") for name in networks):
        errors.append("staging 必须定义独立网络，不能复用生产网络")
    volumes = data.get("volumes") or {}
    if not volumes and "volumes" not in data:
        errors.append("staging 必须定义独立持久卷")
    services = data.get("services") or {}
    for name, spec in services.items():
        if not isinstance(spec, dict):
            continue
        env = spec.get("environment") or {}
        if isinstance(env, list):
            env = dict(item.split("=", 1) for item in env if isinstance(item, str) and "=" in item)
        db_value = str(env.get("DAI_DATABASE_URL") or "")
        if db_value and not any(marker in db_value for marker in ("staging", "preview", f"{project}")):
            errors.append(f"staging 服务 {name} 的 DAI_DATABASE_URL 未使用独立 staging 资源")
        redis_value = str(env.get("DAI_REDIS_URL") or "")
        if redis_value:
            redis_db = redis_value.rsplit("/", 1)[-1]
            if not (redis_db.isdigit() and redis_db != "0") and "staging" not in redis_value:
                errors.append(f"staging 服务 {name} 的 DAI_REDIS_URL 未使用独立逻辑库或实例")
        if name == "mysql" and not env.get("MYSQL_DATABASE", "").lower().startswith(("dai_staging", "dai_preview", "staging")):
            errors.append("staging MySQL 必须使用独立数据库名")
        if name == "redis" and not any(str(env.get(k) or "").endswith(("/1", "/2", "/3", "/4", "/5", "/6", "/7", "/8", "/9")) for k in ("DAI_REDIS_URL",)):
            if "DAI_REDIS_URL" in env:
                errors.append("staging Redis 必须使用与生产不同的逻辑库或实例")
        storage_env = str(env.get("DAI_STORAGE_S3_KEY_PREFIX") or "")
        if name == "api" and "DAI_STORAGE_S3_KEY_PREFIX" in env and not storage_env.strip():
            errors.append("staging 对象存储必须设置独立前缀")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=None, help="部署环境变量文件（仅本地校验，不打印值）")
    parser.add_argument("--other-manifest", type=Path, default=None, help="已有实例清单，用于检测冲突")
    parser.add_argument("--staging-compose", type=Path, default=None)
    parser.add_argument("--arch", default=None)
    parser.add_argument("--allow-template", action="store_true", help="允许未解析占位符（仅模板自检）")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        env = load_env_file(args.env_file) if args.env_file else {}
        data, unresolved = load_manifest(args.manifest, env)
        other = None
        if args.other_manifest:
            other, _ = load_manifest(args.other_manifest, env)
        report = validate_manifest(data, strict=not args.allow_template, unresolved=unresolved,
                                   env=env, arch=args.arch, other_manifest=other)
        if args.staging_compose:
            base = str((data.get("storage") or {}).get("compose_project") or "dai-platform")
            errors = verify_compose_staging(args.staging_compose, base_project=base)
            report["staging_errors"] = errors
            if errors:
                report["ok"] = False
                report["errors"] = [*report["errors"], *errors]
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "warnings": []}
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
