"""Phase 4 worker-role and queue-isolation regressions."""

from pathlib import Path

import pytest
import redis
import yaml

from app.config import Settings
from app.models import CodeGrade
from app.worker import judge_worker as worker
from conftest import make_rubric, make_submission


REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(("enabled", "key", "ready"), [
    pytest.param(False, "unused", False, id="off-with-key"),
    pytest.param(True, "", False, id="on-without-key"),
    pytest.param(True, "   ", False, id="on-with-blank-key"),
    pytest.param(True, "test-only", True, id="ready"),
])
def test_worker_roles_consume_disjoint_queues(enabled, key, ready):
    # Give both roles the *same* deployment settings. Use custom names to
    # verify ownership of the actual configured queues, not default literals.
    judge = Settings(_env_file=None, worker_role="judge", ai_enabled=enabled, ai_api_key=key,
                     judge_queue_name="school:judge", ai_queue_name="school:grades",
                     ai_setup_queue_name="school:setup")
    ai = judge.model_copy(update={"worker_role": "ai"})
    assert judge.ai_ready is ready
    deterministic = (judge.judge_queue_name, worker.EXAM_JUDGE_QUEUE)
    judge_queues = worker._worker_queue_names(judge)
    ai_queues = worker._worker_queue_names(ai)
    assert judge_queues == (deterministic if ready else (*deterministic, judge.ai_queue_name))
    assert ai_queues == ((ai.ai_queue_name, ai.ai_setup_queue_name) if ready else ())
    assert set(judge_queues).isdisjoint(ai_queues)


def test_missing_key_leaves_setup_queued_and_judge_settles_formal_grade(
    monkeypatch, db_session_factory,
):
    from app.services import ai_client
    from test_judge_worker_fifo import _message, _redis_loop

    # Model a transient credential loss with both services explicitly enabled.
    # Neither Redis nor the model provider is external: only the real consumer,
    # durable grading path and isolated test database are exercised here.
    ai = Settings(_env_file=None, worker_role="ai", ai_enabled=True, ai_api_key="")
    monkeypatch.setattr(worker, "get_settings", lambda: ai)
    monkeypatch.setattr(redis.Redis, "from_url", lambda *a, **k: pytest.fail("AI worker connected"))
    monkeypatch.setattr(ai_client, "DeepSeekClient", lambda *a, **k: pytest.fail("model client created"))
    worker.run_worker_loop()

    submission_id = make_submission(db_session_factory, status="queued", grading_status="queued")
    rubric_id = make_rubric(db_session_factory)
    with db_session_factory() as db:
        grade = CodeGrade(submission_id=submission_id, rubric_id=rubric_id,
                          mode="active", status="queued")
        db.add(grade)
        db.commit()
        grade_id = grade.id

    real_process_ai_grade = worker.process_ai_grade
    loop, client, popped = _redis_loop(monkeypatch)
    loop.settings = ai.model_copy(update={"worker_role": "judge"})
    monkeypatch.setattr(worker, "SessionLocal", db_session_factory)
    monkeypatch.setattr(worker, "process_ai_grade", real_process_ai_grade)
    setup = _message(3, "ai_setup")
    client.rpush(ai.ai_setup_queue_name, setup)
    client.rpush(ai.ai_queue_name, _message(grade_id, "ai_grade"))
    loop.run()

    assert [result[0] for _method, _queues, result in popped] == [ai.ai_queue_name]
    assert client.lrange(ai.ai_setup_queue_name, 0, -1) == [setup]
    assert client.llen(ai.ai_queue_name) == 0
    with db_session_factory() as db:
        saved = db.get(CodeGrade, grade_id)
        assert saved.status == "review_required"
        assert "AI 服务未启用" in saved.last_error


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


def test_compose_sandbox_clients_use_shared_daemon_node_identity():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    for name in ("api", "kernel-worker", "lab-worker", "practice-worker", "worker"):
        service = compose["services"][name]
        assert "/var/run/docker.sock:/var/run/docker.sock" in service["volumes"]
        assert service["environment"]["DAI_SANDBOX_NODE_SOURCE"] == "docker-daemon"
        assert service["environment"]["DAI_LAB_WORKER_NODE_ID"] == "${DAI_LAB_WORKER_NODE_ID:-}"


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
