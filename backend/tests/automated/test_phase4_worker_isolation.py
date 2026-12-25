"""Phase 4 worker-role and queue-isolation regressions."""

from pathlib import Path

import yaml

from app.config import Settings


REPO_ROOT = Path(__file__).resolve().parents[3]


def test_worker_roles_consume_disjoint_queues():
    from app.worker.judge_worker import EXAM_JUDGE_QUEUE, _worker_queue_names

    judge = Settings(_env_file=None, worker_role="judge", ai_enabled=True, ai_api_key="test-only")
    ai = Settings(_env_file=None, worker_role="ai", ai_enabled=True)

    assert _worker_queue_names(judge) == (judge.judge_queue_name, EXAM_JUDGE_QUEUE)
    # 批次 2：AI worker 同时消费一键 AI 配置队列（草稿生成/试判），仍与判题队列完全隔离
    assert _worker_queue_names(ai) == (ai.ai_queue_name, ai.ai_setup_queue_name)
    assert ai.ai_queue_name not in _worker_queue_names(judge)
    assert ai.ai_setup_queue_name not in _worker_queue_names(judge)
    # 关闭 AI 时普通判题进程负责结清遗留评分，仍不消费 AI 配置任务。
    disabled = Settings(_env_file=None, worker_role="judge", ai_enabled=False)
    assert _worker_queue_names(disabled) == (disabled.judge_queue_name, EXAM_JUDGE_QUEUE, disabled.ai_queue_name)


def test_disabled_ai_worker_has_no_consumption_queues():
    from app.worker.judge_worker import _worker_queue_names

    settings = Settings(_env_file=None, worker_role="ai", ai_enabled=False)

    assert _worker_queue_names(settings) == ()


def test_production_compose_declares_optional_ai_worker():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    services = compose["services"]

    judge = services["worker"]
    assert "python -m app.worker.judge_worker" in judge["command"]
    assert judge["environment"]["DAI_WORKER_ROLE"] == "judge"

    ai = services["ai-worker"]
    assert "ai" in ai["profiles"]
    assert "python -m app.worker.judge_worker" in ai["command"]
    assert ai["environment"]["DAI_WORKER_ROLE"] == "ai"
    assert ai["environment"]["DAI_AI_ENABLED"] == "${DAI_AI_ENABLED:-false}"
    assert "extends" not in ai
    assert "secrets" not in ai
    ai_text = str(ai)
    assert "/var/run/docker.sock" not in ai_text
    assert "/judge-work" not in ai_text
    assert "DAI_JUDGE_HOST_WORK_DIR" not in ai_text


def test_production_compose_passes_judge_resource_settings():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    expected = {
        "DAI_JUDGE_TIMEOUT_SECONDS": "${DAI_JUDGE_TIMEOUT_SECONDS:-30}",
        "DAI_JUDGE_MEMORY_LIMIT_MB": "${DAI_JUDGE_MEMORY_LIMIT_MB:-256}",
        "DAI_JUDGE_CPU_LIMIT": "${DAI_JUDGE_CPU_LIMIT:-1.0}",
        "DAI_JUDGE_STALE_RUNNING_SECONDS": "${DAI_JUDGE_STALE_RUNNING_SECONDS:-1800}",
    }

    # 判题资源上限必须真正传到 API 与所有可能触发判题的 worker；
    # 缺任一项都会退回代码默认值（10s），与生产模板声称的 30s 不一致。
    for name in (
        "api",
        "worker",
        "ai-worker",
        "lab-worker",
        "kernel-worker",
        "practice-worker",
        "account-worker",
    ):
        environment = services[name]["environment"]
        assert {key: environment.get(key) for key in expected} == expected, name
