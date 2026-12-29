"""Deployment instance identity, process boot identity and public config digest.

Plan 01.1 / 08.1: the instance identifier is stable across restarts while each
process boot gets its own identity so replicas and restarted workers can be
distinguished.  The config digest only includes a whitelist of public fields;
secrets are never hashed or exposed.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

_BOOT_ID = uuid.uuid4().hex

# Public, non-secret configuration whitelist used for release manifests and
# config-drift detection.  Any field containing secret material is excluded.
PUBLIC_CONFIG_FIELDS = (
    "environment",
    "instance_id",
    "app_version",
    "git_sha",
    "build_time",
    "judge_queue_name",
    "ai_queue_name",
    "ai_setup_queue_name",
    "practice_judge_queue_name",
    "practice_ai_queue_name",
    "env_build_queue_name",
    "storage_backend",
    "storage_s3_bucket",
    "storage_s3_key_prefix",
    "environment_editor_v2_enabled",
    "env_image_repository",
    "env_registry_repository",
    "lab_enabled",
    "lab_worker_mode",
    "lab_total_cpus",
    "lab_total_memory_mb",
    "lab_interactive_reserved_memory_mb",
    "lab_max_kernels",
    "lab_training_concurrency",
    "lab_gpu_enabled",
    "lab_gpu_devices",
    "lab_min_free_disk_mb",
    "judge_use_docker",
    "ai_enabled",
    "ai_model",
    "ai_allowed_modules",
    "db_pool_size",
    "db_max_overflow",
    "monitoring_enabled",
    "alert_evaluator_enabled",
    "maintenance_enforce_writes",
    "trusted_proxy",
    "trusted_proxy_cidrs",
    "cors_origins",
)


@dataclass(frozen=True)
class InstanceIdentity:
    instance_id: str
    app_version: str
    git_sha: str
    build_time: str
    boot_id: str
    hostname: str
    pid: int

    @property
    def version_label(self) -> str:
        """Stable short version label used as metric/version tag."""
        sha = (self.git_sha or "").strip()
        if sha and sha != "unknown":
            return sha[:16]
        return (self.app_version or "unknown")[:64]

    @property
    def execution_instance(self) -> str:
        return f"{self.instance_id}:{self.boot_id[:8]}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "app_version": self.app_version,
            "git_sha": self.git_sha,
            "build_time": self.build_time,
            "boot_id": self.boot_id,
            "hostname": self.hostname,
            "pid": self.pid,
            "version_label": self.version_label,
            "execution_instance": self.execution_instance,
        }


def _stable_instance_id(settings) -> str:
    configured = getattr(settings, "instance_id", "")
    configured = configured.strip() if isinstance(configured, str) else ""
    if configured:
        return configured[:120]
    environment = getattr(settings, "environment", "")
    env = (environment.strip() if isinstance(environment, str) else "") or "development"
    host = socket.gethostname() or "unknown-host"
    return f"{host}-{env}"[:120]


@lru_cache(maxsize=8)
def _identity_for(key: tuple[str, str, str, str, str]) -> InstanceIdentity:
    instance_id, app_version, git_sha, build_time, hostname = key
    return InstanceIdentity(
        instance_id=instance_id,
        app_version=app_version,
        git_sha=git_sha,
        build_time=build_time,
        boot_id=_BOOT_ID,
        hostname=hostname,
        pid=os.getpid(),
    )


def get_instance_identity(settings=None) -> InstanceIdentity:
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    instance_id = _stable_instance_id(settings)
    key = (
        instance_id,
        str(getattr(settings, "app_version", "1.0.0") or "1.0.0"),
        str(getattr(settings, "git_sha", "unknown") or "unknown"),
        str(getattr(settings, "build_time", "") or ""),
        socket.gethostname() or "unknown-host",
    )
    return _identity_for(key)


def current_boot_id() -> str:
    return _BOOT_ID


def instance_scope(settings=None) -> str:
    """Stable short resource-name scope for this deployment instance.

    Dynamic sandbox names/volumes include this scope so two isolated
    deployments sharing a Docker daemon or work directory with the same
    database record ID never address each other's resources.  The full
    instance ID remains on every resource as a verification label.
    """
    identity = get_instance_identity(settings)
    material = identity.instance_id if isinstance(identity.instance_id, str) else str(identity.instance_id)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def public_config(settings) -> dict[str, Any]:
    identity = get_instance_identity(settings)
    data: dict[str, Any] = {"instance_id": identity.instance_id}
    for field in PUBLIC_CONFIG_FIELDS:
        value = getattr(settings, field, None)
        if isinstance(value, (str, int, float, bool, list, dict)) or value is None:
            data[field] = value
        else:
            data[field] = str(value)
    return data


def public_config_digest(settings) -> str:
    payload = json.dumps(public_config(settings), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def reset_identity_cache() -> None:
    _identity_for.cache_clear()
