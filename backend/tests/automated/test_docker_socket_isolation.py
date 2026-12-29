"""TASK-031（F-19）：Docker Socket 持有者清单与学生容器隔离基线（静态断言）。

- Socket 只允许确需服务持有（api/worker/environment-builder），多挂少挂都失败
- 学生代码执行容器：--network none / --cap-drop ALL / no-new-privileges /
  --read-only / pids / cpu / 内存 / 非 root，且全仓无 --privileged 与 host 网络
"""
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE = REPO_ROOT / "docker-compose.prod.yml"

BACKEND_SERVICES = (
    "migrate", "api", "worker", "ai-worker", "environment-builder",
    "kernel-worker", "lab-worker", "practice-worker", "account-worker",
)
IDENTITY_ENV = {
    "DAI_INSTANCE_ID": "${DAI_INSTANCE_ID:-dai-platform}",
    "DAI_APP_VERSION": "${DAI_APP_VERSION:-1.0.0}",
    "DAI_GIT_SHA": "${DAI_GIT_SHA:-unknown}",
    "DAI_BUILD_TIME": "${DAI_BUILD_TIME:-}",
}
AI_ALLOWED_ENV = "${DAI_AI_ALLOWED_MODULES:-assignment,exam,lab,practice}"
STORAGE_ENV_KEYS = (
    "DAI_STORAGE_BACKEND",
    "DAI_STORAGE_S3_ENDPOINT_URL",
    "DAI_STORAGE_S3_BUCKET",
    "DAI_STORAGE_S3_REGION",
    "DAI_STORAGE_S3_ACCESS_KEY_ID",
    "DAI_STORAGE_S3_SECRET_ACCESS_KEY",
    "DAI_STORAGE_S3_SESSION_TOKEN",
    "DAI_STORAGE_S3_ADDRESSING_STYLE",
    "DAI_STORAGE_S3_KEY_PREFIX",
)
LOG_WRITER_SERVICES = (
    "api", "worker", "ai-worker", "kernel-worker", "lab-worker",
    "practice-worker", "account-worker", "environment-builder",
)


def _prod_services() -> dict[str, dict]:
    data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    return data["services"]

SOCKET_HOLDERS = {
    "api", "worker", "environment-builder", "lab-worker", "kernel-worker", "practice-worker",
}
NON_HOLDERS = {"frontend", "mysql", "redis", "migrate", "ai-worker", "account-worker"}


def _service_blocks() -> dict[str, str]:
    text = COMPOSE.read_text(encoding="utf-8")
    blocks: dict[str, str] = {}
    current = None
    for line in text.splitlines():
        m = re.match(r"^  ([a-z][a-z0-9-]*):\s*$", line)
        if m:
            current = m.group(1)
            blocks[current] = ""
        elif current is not None:
            blocks[current] += line + "\n"
    return blocks


def test_socket_holder_list_matches_compose():
    """Socket 持有者清单与 compose 一致：确需服务持有，其余一律不持有。"""
    blocks = _service_blocks()
    holders = {name for name, body in blocks.items() if "/var/run/docker.sock" in body}
    assert holders == SOCKET_HOLDERS, (
        f"Socket 持有者漂移：{holders} ≠ 预期 {SOCKET_HOLDERS}；"
        "修改持有者必须同步 docs/security/docker-socket-isolation.md §2"
    )


def test_socket_holders_subset_of_services():
    """持有者清单内的服务必须真实存在于 compose。"""
    blocks = _service_blocks()
    assert SOCKET_HOLDERS <= set(blocks)


def test_non_holders_have_no_socket():
    blocks = _service_blocks()
    for name in NON_HOLDERS:
        assert name in blocks, f"{name} 服务缺失"
        assert "/var/run/docker.sock" not in blocks[name], f"{name} 不应持有 Socket"


def test_ai_worker_has_no_judge_runtime_resources():
    """AI worker 只消费 AI 队列，不继承 Docker 判题运行时或 Registry Secret。"""
    blocks = _service_blocks()
    ai_worker = blocks["ai-worker"]
    assert "extends:" not in ai_worker
    for forbidden in (
        "/var/run/docker.sock",
        "/judge-work",
        "DAI_JUDGE_HOST_WORK_DIR",
        "DAI_JUDGE_WORK_DIR",
        "DOCKER_CONFIG",
        "config.json",
    ):
        assert forbidden not in ai_worker, f"ai-worker 不应包含 {forbidden}"


def test_backend_services_forward_deployment_identity():
    """所有后端服务（含 migrate 与独立 Worker）必须继承实例身份与版本标识。"""
    services = _prod_services()
    for name in BACKEND_SERVICES:
        environment = services[name].get("environment") or {}
        assert {key: environment.get(key) for key in IDENTITY_ENV} == IDENTITY_ENV, name


def test_worker_ai_scope_and_object_storage_inheritance():
    """judge/ai worker 透传 AI 允许模块；judge worker 与 API 使用同一套对象存储配置。"""
    services = _prod_services()
    for name in ("worker", "ai-worker", "api", "kernel-worker", "lab-worker",
                 "practice-worker", "account-worker"):
        environment = services[name].get("environment") or {}
        assert environment.get("DAI_AI_ALLOWED_MODULES") == AI_ALLOWED_ENV, name

    api_env = services["api"].get("environment") or {}
    worker_env = services["worker"].get("environment") or {}
    for key in STORAGE_ENV_KEYS:
        assert key in api_env, f"api 缺少对象存储配置 {key}"
        assert worker_env.get(key) == api_env[key], f"worker 未继承对象存储配置 {key}"

    ai = services["ai-worker"]
    assert "secrets" not in ai
    assert ai.get("volumes") == ["app_logs:/app/logs"]
    ai_text = str(ai)
    for forbidden in (
        "/var/run/docker.sock",
        "/judge-work",
        "DAI_JUDGE_HOST_WORK_DIR",
        "DAI_JUDGE_WORK_DIR",
        "DOCKER_CONFIG",
        "config.json",
    ):
        assert forbidden not in ai_text, f"ai-worker 不应包含 {forbidden}"


def test_log_writers_have_log_dir_and_shared_log_volume():
    """所有写文件日志的进程都要有 DAI_LOG_DIR=/app/logs 和 app_logs 卷挂载。"""
    services = _prod_services()
    for name in LOG_WRITER_SERVICES:
        environment = services[name].get("environment") or {}
        assert environment.get("DAI_LOG_DIR") == "/app/logs", name
        assert "app_logs:/app/logs" in (services[name].get("volumes") or []), name
    account_worker = services["account-worker"]
    assert account_worker.get("read_only") is True
    assert "/var/run/docker.sock" not in str(account_worker)
    builder = services["environment-builder"]
    assert "app_logs:/app/logs" in (builder.get("volumes") or [])
    assert "/var/run/docker.sock:/var/run/docker.sock" in (builder.get("volumes") or [])


def _read_app_files() -> list[str]:
    app_dir = REPO_ROOT / "backend" / "app"
    return [
        p.read_text(encoding="utf-8")
        for p in app_dir.rglob("*.py")
        if "__pycache__" not in str(p)
    ]


def test_no_privileged_or_host_network_in_repo():
    """全仓代码不得使用 --privileged 或 host 网络模式启动学生容器。"""
    for text in _read_app_files():
        assert "--privileged" not in text
        assert re.search(r'"--network"\s*,\s*"host"', text) is None


def test_judge_container_isolation_flags():
    """判题容器隔离基线（judge_worker）。"""
    text = (REPO_ROOT / "backend/app/worker/judge_worker.py").read_text(encoding="utf-8")
    for flag in (
        '"--network", "none"',
        '"--cap-drop", "ALL"',
        '"--security-opt", "no-new-privileges"',
        '"--read-only"',
        '"--pids-limit"',
        '"--user", "1000:1000"',
        '"--cpus"',
        '"--memory"',
    ):
        assert flag in text, f"判题容器缺失隔离参数: {flag}"


def test_kernel_container_isolation_flags():
    """内核（Notebook）容器隔离基线（kernel_manager）。"""
    text = (REPO_ROOT / "backend/app/services/kernel_manager.py").read_text(encoding="utf-8")
    for flag in (
        '"--network", "none"',
        '"--cap-drop", "ALL"',
        '"--pids-limit"',
    ):
        assert flag in text, f"内核容器缺失隔离参数: {flag}"
