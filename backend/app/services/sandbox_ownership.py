"""Unified dynamic-sandbox identity, naming and strict Docker ownership (03.3).

Every dynamic container and temporary volume is named with the deployment
instance scope and carries ``dai.instance_id`` / ``dai.task_type`` /
``dai.execution_id`` / ``dai.node_id`` labels.  Operations that adopt, stop or
remove Docker resources re-inspect the exact object and fail closed when it is
not a real container/volume owned by the current instance and task.  Foreign
or unowned resources are never touched and never used to release a lease.
"""
from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping

from app.services.instance_identity import get_instance_identity, instance_scope

logger = logging.getLogger("sandbox_ownership")

PROCESS_TEXT_KWARGS = {"text": True, "encoding": "utf-8", "errors": "replace"}

LABEL_INSTANCE = "dai.instance_id"
LABEL_TASK_TYPE = "dai.task_type"
LABEL_EXECUTION_ID = "dai.execution_id"
LABEL_NODE_ID = "dai.node_id"
LABEL_MANAGED_BY = "dai.managed_by"
LABEL_RECORD_ID = "dai.record_id"
LABEL_GENERATION = "dai.kernel_generation"
LABEL_RESOURCE_TOKEN = "dai.lab_resource_token"
LABEL_ENVIRONMENT_VERSION = "dai.environment_version_id"
LABEL_IMAGE_DIGEST = "dai.image_digest"
LABEL_LAB = "dai.lab"

TASK_KERNEL = "kernel"
TASK_LAB = "lab"
TASK_JUDGE = "judge"


class SandboxDockerError(RuntimeError):
    """Docker could not establish the state of a sandbox resource."""


class SandboxOwnershipError(SandboxDockerError):
    """A resource exists, but does not prove ownership by this instance/task."""


@dataclass(frozen=True)
class ContainerRecord:
    container_id: str
    name: str
    labels: Mapping[str, str]
    running: bool
    started_at: str = ""

    @property
    def instance_id(self) -> str:
        return self.labels.get(LABEL_INSTANCE, "")

    @property
    def task_type(self) -> str:
        return self.labels.get(LABEL_TASK_TYPE, "")

    @property
    def execution_id(self) -> str:
        return self.labels.get(LABEL_EXECUTION_ID, "")


@dataclass(frozen=True)
class VolumeRecord:
    name: str
    driver: str
    labels: Mapping[str, str]

    @property
    def instance_id(self) -> str:
        return self.labels.get(LABEL_INSTANCE, "")

    @property
    def task_type(self) -> str:
        return self.labels.get(LABEL_TASK_TYPE, "")

    @property
    def execution_id(self) -> str:
        return self.labels.get(LABEL_EXECUTION_ID, "")


def instance_id(settings) -> str:
    identity = get_instance_identity(settings)
    value = identity.instance_id
    return value if isinstance(value, str) else str(value)


def node_id(settings) -> str:
    """Deployment node identity shared by Kernel, Lab and Judge sandboxes."""
    configured = getattr(settings, "lab_worker_node_id", "")
    if isinstance(configured, str) and configured.strip():
        # Settings accepts 128 characters. Truncation can merge distinct node IDs.
        return configured.strip()
    if getattr(settings, "sandbox_node_source", "hostname") == "docker-daemon":
        # A compose API and its worker see the same engine through the socket.
        # Recheck it rather than caching a possibly replaced daemon or silently
        # trusting a process hostname when the engine cannot be identified.
        from app.services.lab_node import docker_daemon_id

        return docker_daemon_id()
    identity = get_instance_identity(settings)
    hostname = identity.hostname if isinstance(identity.hostname, str) else str(identity.hostname)
    return hostname.strip()[:80]


def kernel_container_name(settings, record_id: int) -> str:
    return f"dai-kernel-{instance_scope(settings)}-rec-{int(record_id)}"


def legacy_kernel_container_name(record_id: int) -> str:
    return f"dai-kernel-rec-{int(record_id)}"


def lab_container_name(settings, run_id: int, token: str, phase: str) -> str:
    return f"dai-lab-{instance_scope(settings)}-{int(run_id)}-{token}-{phase}"


def legacy_lab_container_name(run_id: int, token: str, phase: str) -> str:
    return f"dai-lab-{int(run_id)}-{token}-{phase}"


def judge_container_name(settings, prefix: str, suffix: str) -> str:
    return f"{prefix}-{instance_scope(settings)}-{suffix}"


def sandbox_labels(settings, *, task_type: str, execution_id: str,
                   extra: Mapping[str, object] | None = None) -> dict[str, str]:
    labels = {
        LABEL_INSTANCE: instance_id(settings),
        LABEL_TASK_TYPE: task_type,
        LABEL_EXECUTION_ID: execution_id,
        LABEL_NODE_ID: node_id(settings),
    }
    for key, value in (extra or {}).items():
        labels[str(key)] = str(value)
    return labels


def docker_label_args(labels: Mapping[str, str], flag: str = "--label") -> list[str]:
    args: list[str] = []
    for key, value in labels.items():
        args.extend([flag, f"{key}={value}"])
    return args


def _run_docker(args: list[str], *, timeout: float = 10):
    try:
        return subprocess.run(
            ["docker", *args], capture_output=True, timeout=timeout, **PROCESS_TEXT_KWARGS
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxDockerError(f"Docker 调用失败: {exc}") from exc


def _is_missing_error(stderr: str) -> bool:
    text = (stderr or "").lower()
    return ("no such container" in text or "no such object" in text
            or "no such volume" in text)


def _parse_inspect_object(stdout: str, *, kind: str) -> dict:
    text = (stdout or "").strip()
    if not text:
        raise SandboxDockerError(f"{kind} inspect 未返回对象")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SandboxDockerError(f"{kind} inspect 输出无法解析") from exc
    if isinstance(data, list):
        if len(data) != 1:
            raise SandboxDockerError(f"{kind} inspect 返回数量异常")
        data = data[0]
    if not isinstance(data, dict):
        raise SandboxDockerError(f"{kind} inspect 结果类型异常")
    return data


def _parse_labels(raw) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise SandboxDockerError("资源标签格式异常")
    labels: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise SandboxDockerError("资源标签格式异常")
        labels[key] = value
    return labels


def inspect_container(ref: str, *, timeout: float = 10) -> ContainerRecord | None:
    """Inspect a real Docker container by exact name/id.

    Returns ``None`` only when Docker confirms the container does not exist.
    Any transport/parse error raises so callers fail closed.
    """
    proc = _run_docker(
        ["inspect", "--type", "container", "--format", "{{json .}}", ref], timeout=timeout
    )
    if proc.returncode != 0:
        if _is_missing_error(proc.stderr or ""):
            return None
        detail = (proc.stderr or proc.stdout or "").strip()
        raise SandboxDockerError(f"无法核实容器状态 {ref}: {detail[:200]}")
    data = _parse_inspect_object(proc.stdout, kind="container")
    config = data.get("Config")
    state = data.get("State")
    if not isinstance(config, dict) or not isinstance(state, dict):
        raise SandboxDockerError(f"inspect 结果不是容器对象: {ref}")
    labels = _parse_labels(config.get("Labels"))
    raw_name = data.get("Name")
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else ref
    name = name.strip().lstrip("/")
    if not name:
        raise SandboxDockerError(f"容器名称缺失: {ref}")
    raw_running = state.get("Running")
    running = raw_running if isinstance(raw_running, bool) else str(raw_running).lower() == "true"
    started_at = state.get("StartedAt") if isinstance(state.get("StartedAt"), str) else ""
    container_id = data.get("Id") if isinstance(data.get("Id"), str) else ""
    return ContainerRecord(container_id, name, labels, running, started_at)


def inspect_volume(ref: str, *, timeout: float = 10) -> VolumeRecord | None:
    """Inspect a real Docker volume by exact name."""
    proc = _run_docker(
        ["volume", "inspect", "--format", "{{json .}}", ref], timeout=timeout
    )
    if proc.returncode != 0:
        if _is_missing_error(proc.stderr or ""):
            return None
        detail = (proc.stderr or proc.stdout or "").strip()
        raise SandboxDockerError(f"无法核实卷状态 {ref}: {detail[:200]}")
    data = _parse_inspect_object(proc.stdout, kind="volume")
    raw_name = data.get("Name")
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else ref
    name = name.strip().lstrip("/")
    if not name:
        raise SandboxDockerError(f"卷名称缺失: {ref}")
    labels = _parse_labels(data.get("Labels"))
    driver = data.get("Driver") if isinstance(data.get("Driver"), str) else ""
    return VolumeRecord(name, driver, labels)


def list_container_ids(*, all_states: bool = False, filters: Iterable[str] = (),
                       timeout: float = 10) -> list[str]:
    args = ["ps", "-aq" if all_states else "-q"]
    for item in filters:
        args.extend(["--filter", item])
    proc = _run_docker(args, timeout=timeout)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise SandboxDockerError(f"Docker ps 失败: {detail[:200]}")
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def list_record_containers(record_id: int | None = None, *, all_states: bool = True,
                           timeout: float = 10) -> list[ContainerRecord]:
    """List containers carrying a ``dai.record_id`` label, inspected strictly.

    This intentionally does not filter by instance in Docker so callers can
    detect conflicting foreign/unowned resources for the same record and fail
    closed instead of silently ignoring them.
    """
    containers: list[ContainerRecord] = []
    for cid in list_container_ids(
        all_states=all_states, filters=("label=dai.record_id",), timeout=timeout
    ):
        record = inspect_container(cid, timeout=timeout)
        if record is None:
            continue
        raw_record = record.labels.get(LABEL_RECORD_ID)
        if raw_record is None:
            continue
        try:
            value = int(str(raw_record).strip())
        except ValueError:
            continue
        if record_id is not None and value != int(record_id):
            continue
        containers.append(record)
    return containers


def require_container_owner(record: ContainerRecord, *, expected_instance_id: str,
                            task_type: str, expected_name: str | None = None,
                            expected_execution_id: str | None = None,
                            expected_labels: Mapping[str, str] | None = None) -> None:
    if expected_name is not None and record.name != expected_name.lstrip("/"):
        raise SandboxOwnershipError(
            f"容器名称与预期不符: {record.name} != {expected_name.lstrip('/')}"
        )
    labels = record.labels
    if not expected_instance_id or labels.get(LABEL_INSTANCE) != expected_instance_id:
        raise SandboxOwnershipError(
            f"容器 {record.name} 属于其他实例或归属不明"
        )
    if labels.get(LABEL_TASK_TYPE) != task_type:
        raise SandboxOwnershipError(
            f"容器 {record.name} 任务类型不匹配: {labels.get(LABEL_TASK_TYPE)!r}"
        )
    execution_id = labels.get(LABEL_EXECUTION_ID)
    if expected_execution_id is not None:
        if execution_id != expected_execution_id:
            raise SandboxOwnershipError(
                f"容器 {record.name} 执行标识不匹配: {execution_id!r}"
            )
    elif not execution_id:
        raise SandboxOwnershipError(f"容器 {record.name} 缺少执行标识")
    for key, value in (expected_labels or {}).items():
        if labels.get(key) != str(value):
            raise SandboxOwnershipError(
                f"容器 {record.name} 标签 {key} 不匹配: {labels.get(key)!r}"
            )


def require_volume_owner(record: VolumeRecord, *, expected_instance_id: str,
                         expected_name: str, expected_execution_id: str,
                         task_type: str = TASK_LAB,
                         allow_missing_task_type_with_label: str | None = None) -> None:
    if record.name != expected_name.lstrip("/"):
        raise SandboxOwnershipError(f"卷名称与预期不符: {record.name}")
    labels = record.labels
    if not expected_instance_id or labels.get(LABEL_INSTANCE) != expected_instance_id:
        raise SandboxOwnershipError(f"卷 {record.name} 属于其他实例或归属不明")
    if labels.get(LABEL_EXECUTION_ID) != expected_execution_id:
        raise SandboxOwnershipError(f"卷 {record.name} 执行标识不匹配")
    actual_task = labels.get(LABEL_TASK_TYPE)
    if actual_task is None and allow_missing_task_type_with_label:
        if labels.get(allow_missing_task_type_with_label) != "true":
            raise SandboxOwnershipError(f"卷 {record.name} 缺少任务类型标签")
    elif actual_task != task_type:
        raise SandboxOwnershipError(
            f"卷 {record.name} 任务类型不匹配: {actual_task!r}"
        )


def remove_container_record(record: ContainerRecord, *, timeout: float = 20) -> None:
    """Remove a container already proven to be a real owned container."""
    proc = _run_docker(["rm", "-f", record.name], timeout=timeout)
    if proc.returncode == 0:
        return
    if _is_missing_error(proc.stderr or ""):
        return
    detail = (proc.stderr or proc.stdout or "").strip()
    raise SandboxDockerError(f"无法停止容器 {record.name}: {detail[:200]}")


def remove_volume_record(record: VolumeRecord, *, timeout: float = 20) -> None:
    """Remove a volume already proven to be a real owned volume."""
    proc = _run_docker(["volume", "rm", record.name], timeout=timeout)
    if proc.returncode == 0:
        return
    if _is_missing_error(proc.stderr or ""):
        return
    detail = (proc.stderr or proc.stdout or "").strip()
    raise SandboxDockerError(f"无法删除卷 {record.name}: {detail[:200]}")


def remove_owned_container(name: str, *, expected_instance_id: str,
                           task_type: str, expected_execution_id: str | None = None,
                           expected_labels: Mapping[str, str] | None = None,
                           timeout: float = 20) -> bool:
    """Verify and remove one container; returns False when already absent."""
    record = inspect_container(name, timeout=min(10, timeout))
    if record is None:
        return False
    require_container_owner(
        record,
        expected_instance_id=expected_instance_id,
        task_type=task_type,
        expected_name=name,
        expected_execution_id=expected_execution_id,
        expected_labels=expected_labels,
    )
    remove_container_record(record, timeout=timeout)
    return True


def parse_started_at(value: str | None) -> float | None:
    raw = (value or "").strip()
    if not raw or raw.startswith("0001-01-01"):
        return None
    try:
        cleaned = raw.rstrip("Z")
        if "." in cleaned:
            head, frac = cleaned.split(".", 1)
            frac = frac[:6].ljust(6, "0")
            cleaned = f"{head}.{frac}"
        parsed = datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None
