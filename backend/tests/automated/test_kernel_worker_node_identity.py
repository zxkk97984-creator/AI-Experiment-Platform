"""Production Compose Notebook 运行链路回归：API 与 kernel-worker 共享节点身份。

生产 Compose（含 GitHub E2E 的 prod+build 组合）里 API 与 kernel-worker 是两个
独立容器、hostname 不同，但共享同一 Docker daemon 与 judge-work 目录。内核在
POST 准入阶段由 API 创建，随后由 kernel-worker 认领执行。若 ``dai.node_id``
回退到各自的容器 hostname，kernel-worker 会因“节点身份不匹配”拒绝接管 API
拥有的内核容器，执行最终卡在 ``recovering`` / ``KERNEL_RECOVERY_BLOCKED``。
"""
from __future__ import annotations

import json
import re
import socket
import uuid
from pathlib import Path

import yaml

from app.models import ExperimentRecord, NotebookTemplateVersion
from app.models.kernel_exec import KernelExecution
from app.services import lab_node, sandbox_ownership as sandbox
from app.services.kernel_manager import KernelManager
from test_sandbox_instance_ownership import (
    FakeDocker,
    _install_kernel_docker,
    _install_redis,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE = REPO_ROOT / "docker-compose.prod.yml"
_NODE_ID_EXPRESSION = re.compile(r"^\$\{DAI_LAB_WORKER_NODE_ID:-([^}]*)\}$")


def _compose_services() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def _node_id_default(value) -> str:
    match = _NODE_ID_EXPRESSION.fullmatch(str(value or "").strip())
    assert match, (
        "DAI_LAB_WORKER_NODE_ID 必须以 ${DAI_LAB_WORKER_NODE_ID:-<默认值>} "
        f"形式透传，实际为 {value!r}"
    )
    return match.group(1).strip()


def _compose_node_defaults() -> dict:
    services = _compose_services()
    api = services["api"]["environment"]
    worker = services["kernel-worker"]["environment"]
    for key in ("DAI_LAB_WORKER_NODE_ID", "DAI_SANDBOX_NODE_SOURCE"):
        assert api[key] == worker[key], f"API 与 kernel-worker 的 {key} 必须一致"
    return {
        "lab_worker_node_id": _node_id_default(api["DAI_LAB_WORKER_NODE_ID"]),
        "sandbox_node_source": api["DAI_SANDBOX_NODE_SOURCE"],
    }


def test_prod_compose_api_and_kernel_worker_share_non_empty_node_identity(test_settings, monkeypatch):
    settings = test_settings.model_copy(update=_compose_node_defaults())
    monkeypatch.setattr(lab_node, "docker_daemon_id", lambda: "shared-engine")
    for hostname in ("api-container", "worker-container"):
        monkeypatch.setattr(socket, "gethostname", lambda name=hostname: name)
        assert sandbox.node_id(settings) == "shared-engine"


def _compose_node_settings(test_settings, tmp_path, monkeypatch):
    monkeypatch.setattr(lab_node, "docker_daemon_id", lambda: "shared-engine")
    return test_settings.model_copy(update={
        "instance_id": "dai-platform",
        "environment": "development",
        "judge_work_dir": str(tmp_path / "judge-work"),
        "judge_host_work_dir": "",
        "redis_url": "redis://kernel-node-identity-test",
        "lab_min_free_disk_mb": 64,
        **_compose_node_defaults(),
        "kernel_image": "dai-kernel-python:ci",
    })


def test_kernel_worker_adopts_api_kernel_and_confirms_stop_across_container_hostnames(
        test_settings, tmp_path, monkeypatch):
    """compose 默认节点身份下，跨容器接管/停止内核必须成功且不重建同名容器。"""
    hostname = {"value": "e2e-api-1"}
    monkeypatch.setattr(socket, "gethostname", lambda: hostname["value"])
    _install_redis(monkeypatch)
    docker = FakeDocker()
    _install_kernel_docker(monkeypatch, docker)
    settings = _compose_node_settings(test_settings, tmp_path, monkeypatch)
    record_id = 42

    # API 容器在 POST 准入阶段创建内核并登记 Redis 会话。
    api_manager = KernelManager(settings)
    api_session = api_manager.get_or_create_session(record_id)
    container_name = api_session.container_name
    labels = docker.containers[docker.by_name[container_name]].labels
    assert labels[sandbox.LABEL_NODE_ID] == sandbox.node_id(settings)

    # kernel-worker 位于另一容器（hostname 不同），必须接管同一内核而不是重建。
    hostname["value"] = "e2e-kernel-worker-1"
    worker_manager = KernelManager(settings)
    adopted = worker_manager.get_or_create_session(record_id)
    assert adopted.container_name == container_name
    assert len([argv for argv in docker.calls if argv[1] == "run"]) == 1, (
        "kernel-worker 不得因节点身份不一致而尝试重建同名内核容器"
    )

    # 恢复器判定旧内核是否可控时同样依赖节点归属；共享节点身份下应确认可控，
    # 而非返回 (False, False) 并写入 KERNEL_RECOVERY_BLOCKED。
    assert worker_manager.stop_execution_after_worker_loss(record_id) == (True, False)
    worker_manager.destroy(record_id)


class _FakeRunnerProcess:
    returncode = 0

    def __init__(self, payload: str):
        self.payload = payload
        self.stdin_payload = None

    def communicate(self, input=None, timeout=None):
        if input is not None:
            self.stdin_payload = input
        return self.payload, ""

    def kill(self):
        self.returncode = -9


def test_kernel_worker_completes_student_cell_with_compose_node_identity(
        db_session_factory, test_settings, tmp_path, monkeypatch):
    """复现 E2E 学生运行链路：API 准入创建内核 → kernel-worker 认领并落库输出。"""
    from app.services import kernel_queue
    from app.services.environment_service import resolve_run_image_ref
    from app.services.lab_workspace import ensure_record_kernel
    from app.worker import kernel_worker
    from lab_test_support import make_case

    hostname = {"value": "e2e-api-1"}
    monkeypatch.setattr(socket, "gethostname", lambda: hostname["value"])
    _install_redis(monkeypatch)
    docker = FakeDocker()
    _install_kernel_docker(monkeypatch, docker)
    settings = _compose_node_settings(test_settings, tmp_path, monkeypatch)
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        record = ExperimentRecord(
            module_id=case.module_id,
            template_version_id=case.version_id,
            student_id=case.student.id,
            cells_sources={"code": "print('hello e2e')"},
            record_revision=1,
        )
        db.add(record)
        db.commit()
        record_id = record.id
        env_id = record.environment_version_id
        version = db.get(NotebookTemplateVersion, record.template_version_id)
        image_ref = resolve_run_image_ref(db, env_id)
        assert image_ref
        # API 容器的 POST 准入阶段：解析环境、创建内核容器与资源租约。
        api_manager = KernelManager(settings)
        api_session = ensure_record_kernel(
            api_manager, record, version, db,
            image_ref=image_ref, environment_version_id=env_id,
        )
    container_name = api_session.container_name

    runner_result = json.dumps({
        "status": "succeeded",
        "outputs": [{"msg_type": "stream",
                     "content": {"name": "stdout", "text": "hello e2e\n"}}],
        "observations": [],
        "execution_time_ms": 12,
        "kernel_generation": api_session.kernel_generation,
        "truncated": False,
        "error_code": None,
        "error_message": None,
    })
    runner = _FakeRunnerProcess(runner_result)
    monkeypatch.setattr(
        "app.services.kernel_manager.subprocess.Popen",
        lambda *args, **kwargs: runner,
    )

    with db_session_factory() as db:
        execution, created = kernel_queue.enqueue_execution(
            db,
            record_id=record_id,
            cell_id="code",
            code="print('hello e2e')",
            timeout_seconds=version.cell_timeout_seconds,
            client_request_id=str(uuid.uuid4()),
            context={
                "record_revision": 1,
                "offering_id": None,
                "student_id": case.student.id,
                "template_version_id": case.version_id,
                "environment_version_id": env_id,
            },
        )
        assert created
        claimed = kernel_queue.claim_execution(db, settings)
        assert claimed is not None and claimed[0] == execution.id
        execution_id, token = claimed

    hostname["value"] = "e2e-kernel-worker-1"
    worker_manager = KernelManager(settings)
    monkeypatch.setattr(
        "app.services.kernel_manager.get_kernel_manager", lambda: worker_manager
    )
    kernel_worker.process_execution(db_session_factory, execution_id, token, settings)

    assert runner.stdin_payload is not None
    assert "hello e2e" in runner.stdin_payload
    assert len([argv for argv in docker.calls if argv[1] == "run"]) == 1, (
        "worker 必须接管 API 创建的内核容器，不得重建同名容器"
    )
    with db_session_factory() as db:
        row = db.get(KernelExecution, execution_id)
        assert row.status == "succeeded"
        assert row.error_code is None
        assert row.execution_count == 1
        assert any(
            "hello e2e" in ((output.get("content") or {}).get("text") or "")
            for output in (row.outputs or [])
        )
        saved = db.get(ExperimentRecord, record_id)
        cell = (saved.cells_outputs or {})["code"]
        assert cell["execution_count"] == 1
        assert cell["status"] == "succeeded"
    assert container_name in docker.by_name
    worker_manager.destroy(record_id, resource_factory=db_session_factory)
