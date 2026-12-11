"""Regression coverage for the worker/container and Redis decoding boundaries."""
from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import textwrap
import uuid
from concurrent.futures import Future
from pathlib import Path

import fakeredis
import pytest

from app.models.practice import PracticeSubmission
from app.services import data_grading
from app.services.grading_runner import build_case_stream
from app.worker import judge_worker, practice_worker
from practice_test_support import (
    as_admin, as_student, create_and_publish, expected_value_map, fake_docker_runner,
)
from test_data_grading import _FakeVersion, _version_payload


def test_case_input_permissions_allow_sandbox_uid_with_restrictive_umask(
        tmp_path, test_settings, monkeypatch):
    payload, _ = data_grading.plan_cases(_FakeVersion(_version_payload(r_cases=0)))
    data_grading.write_runner_files(
        tmp_path, entry_function="solve", container_payload=payload,
        student_code="def solve(values):\n    return values[0] * 2\n")
    observed = []

    class Process:
        returncode = 0

        def __init__(self, command, **kwargs):
            mounted = command[command.index("-v") + 1]
            directory = Path(mounted.removesuffix(":/work:ro"))
            observed.append((
                directory, stat.S_IMODE(directory.stat().st_mode),
                {file.name: stat.S_IMODE(file.stat().st_mode)
                 for file in directory.iterdir()}, command,
            ))
            self.stdout, self.stderr = io.BytesIO(), io.BytesIO()

        def wait(self, **kwargs):
            return 0

    monkeypatch.setattr(judge_worker.subprocess, "Popen", Process)
    previous_umask = os.umask(0o077)
    try:
        result = judge_worker._run_docker_data_runner(
            tmp_path, test_settings, 5, cases=build_case_stream(payload))
    finally:
        os.umask(previous_umask)

    assert result[2] == 0
    assert observed
    for directory, directory_mode, modes, command in observed:
        assert set(modes) == {data_grading.RUNNER_FILENAME, "user_code.py", "dai_cases.json"}
        if os.name == "posix":
            assert directory_mode == 0o755
            assert set(modes.values()) == {0o644}
        assert command[command.index("--user") + 1] == "1000:1000"
        assert command[command.index("--network") + 1] == "none"
        assert command[command.index("-v") + 1].endswith(":/work:ro")
        assert not directory.exists()


def _queued_submission(client, db_session_factory, *, suffix="runtime"):
    _, admin = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin)
    _, student = as_student(client, db_session_factory, f"student-{suffix}")
    response = client.post(
        f"/api/v1/practice/problems/{problem['id']}/submissions",
        json={"code": "def solution(a, b):\n    return a + b\n",
              "client_request_id": suffix}, headers=student)
    assert response.status_code == 202, response.text
    return response.json()["id"], problem["id"]


@pytest.mark.parametrize("mapped_host,runner_failure", [
    (False, False), (True, False), (True, True),
])
def test_practice_uses_shared_workspace_and_cleans_after_success_or_error(
        client, db_session_factory, test_settings, tmp_path, redis_client, monkeypatch,
        mapped_host, runner_failure):
    submission_id, problem_id = _queued_submission(client, db_session_factory)
    worker_root = tmp_path / "worker-judge-work"
    host_root = tmp_path / "host-judge-work"
    settings = test_settings.model_copy(update={
        "judge_work_dir": str(worker_root),
        "judge_host_work_dir": str(host_root) if mapped_host else "",
    })
    expected = expected_value_map(db_session_factory, problem_id)
    fake_runner = fake_docker_runner(expected)
    observed = []

    def run(workdir, *args, **kwargs):
        observed.append((workdir, kwargs["host_workdir"], workdir.is_dir()))
        if runner_failure:
            raise RuntimeError("isolated test runner unavailable")
        return fake_runner(workdir, *args, **kwargs)

    monkeypatch.setattr(practice_worker, "_docker_runner", lambda: run)
    practice_worker.grade_submission(
        db_session_factory, submission_id, settings, redis_client)

    assert len(observed) == 1
    workdir, host_workdir, existed = observed[0]
    assert existed
    assert workdir.parent == worker_root / "practice"
    expected_host = ((host_root / workdir.relative_to(worker_root))
                     if mapped_host else workdir)
    assert host_workdir == expected_host
    assert not workdir.exists(), "temporary inputs must be removed on every exit"
    with db_session_factory() as db:
        submission = db.get(PracticeSubmission, submission_id)
        assert submission.grading_status == ("queued" if runner_failure else "completed")
        assert submission.score == (None if runner_failure else 100.0)
        if runner_failure:
            assert "isolated test runner unavailable" in submission.last_error


def test_practice_main_consumes_all_three_work_types_with_configured_redis_decoding(
        client, db_session_factory, test_settings, tmp_path, monkeypatch):
    submission_id, problem_id = _queued_submission(client, db_session_factory)
    settings = test_settings.model_copy(update={
        "worker_role": "practice", "judge_work_dir": str(tmp_path / "judge-work"),
    })
    assert settings.ai_ready
    expected = expected_value_map(db_session_factory, problem_id)
    monkeypatch.setattr(practice_worker, "_docker_runner", lambda: fake_docker_runner(expected))
    monkeypatch.setattr(practice_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(practice_worker, "SessionLocal", db_session_factory)
    monkeypatch.setattr(practice_worker.time, "sleep", lambda seconds: None)
    from app.services import ai_grading_setup_service

    monkeypatch.setattr(ai_grading_setup_service, "recover_durable_setup_work",
                        lambda *args, **kwargs: None)
    events, configured = [], []

    class Redis(fakeredis.FakeRedis):
        def blpop(self, *args, **kwargs):
            if sum(self.llen(queue) for queue in practice_worker.worker_queue_names(settings)) == 0:
                raise KeyboardInterrupt
            return super().blpop(*args, **kwargs)

    def from_url(url, **kwargs):
        configured.append(kwargs)
        connection = Redis(decode_responses=kwargs["decode_responses"])
        connection.rpush(settings.practice_judge_queue_name,
                         json.dumps({"type": "practice_judge", "id": submission_id}),
                         json.dumps({"type": "trial_deterministic", "id": 81}))
        connection.rpush(settings.practice_ai_queue_name,
                         json.dumps({"type": "ai_grade", "id": 91}))
        return connection

    class ImmediatePool:
        def __init__(self, **kwargs):
            pass

        def submit(self, function, *args):
            result = Future()
            result.set_result(function(*args))
            return result

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr(practice_worker.redis.Redis, "from_url", from_url)
    monkeypatch.setattr(practice_worker, "ThreadPoolExecutor", ImmediatePool)
    monkeypatch.setattr(practice_worker, "process_ai_grade_message",
                        lambda factory, config, grade_id: events.append(("ai", grade_id)))
    monkeypatch.setattr(ai_grading_setup_service, "run_trial_deterministic",
                        lambda db, redis, config, trial_id: events.append(("trial", trial_id)))

    practice_worker.main()

    assert configured[0]["decode_responses"] is True
    assert set(events) == {("ai", 91), ("trial", 81)}
    with db_session_factory() as db:
        submission = db.get(PracticeSubmission, submission_id)
        assert submission.grading_status == "completed"
        assert submission.score == 100.0
        assert submission.attempt_count == 1


@pytest.mark.skipif(os.environ.get("DAI_RUN_DOCKER_SMOKE") != "1",
                    reason="requires real Docker and a backend worker image")
def test_root_practice_worker_runs_real_uid1000_sandbox_with_host_mapping(
        client, db_session_factory, test_settings, tmp_path):
    """Compose-style root worker and sibling containers use different paths."""
    good_id, problem_id = _queued_submission(client, db_session_factory, suffix="root-docker")
    with db_session_factory() as db:
        student_id = db.get(PracticeSubmission, good_id).student_id
        version_id = db.get(PracticeSubmission, good_id).grading_version_id
        bad = PracticeSubmission(
            problem_id=problem_id, student_id=student_id, grading_version_id=version_id,
            grading_mode="deterministic", code="def solution(a, b):\n    return a - b\n",
            grading_status="queued", client_request_id="root-docker-wrong",
            request_digest="0" * 64)
        db.add(bad)
        db.commit()
        bad_id = bad.id

    root = tmp_path / "shared-judge-work"
    root.mkdir()
    # Model a volume writable by the worker. Root has no DAC_OVERRIDE when
    # Compose drops all capabilities, so a UID 1000-owned fixture needs this.
    root.chmod(0o777)
    shutil.copyfile(test_settings.database_url.removeprefix("sqlite:///"), root / "test.db")
    source = Path(__file__).resolve().parents[2] / "app"
    worker_image = os.environ.get("DAI_DOCKER_WORKER_IMAGE", "dai-campus/backend:20261014")
    judge_image = os.environ.get("DAI_JUDGE_IMAGE", "dai-judge-python:latest")
    name = f"dai-runtime-worker-test-{uuid.uuid4().hex[:12]}"
    script = textwrap.dedent("""
        import json, os, shutil
        from pathlib import Path
        from app.config import get_settings
        from app.database import create_engine_from_url, sessionmaker_for_engine
        from app.models.practice import PracticeSubmission
        from app.worker.practice_worker import grade_submission

        assert os.getuid() == 0
        os.umask(0o077)
        shutil.copyfile('/judge-work/test.db', '/tmp/test.db')
        settings = get_settings()
        engine = create_engine_from_url(settings.database_url)
        factory = sessionmaker_for_engine(engine)
        results = []
        for submission_id in json.loads(os.environ['DAI_RUNTIME_TEST_IDS']):
            grade_submission(factory, submission_id, settings, None)
            with factory() as db:
                row = db.get(PracticeSubmission, submission_id)
                assert row.grading_status == 'completed', row.last_error
                results.append(row.score)
        assert results == [100.0, 0.0], results
        assert list(Path('/judge-work/practice').iterdir()) == []
        Path('/judge-work/practice').rmdir()
        print(json.dumps({'worker_uid': os.getuid(), 'scores': results,
                          'host_mapping': True, 'inputs_cleaned': True}))
    """)
    command = [
        "docker", "run", "--rm", "--name", name, "--network", "none",
        "--read-only", "--tmpfs", "/tmp:size=128m", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--user", "0:0",
        "--cpus", "1", "--memory", "512m", "--pids-limit", "100",
        "-v", "/var/run/docker.sock:/var/run/docker.sock",
        "-v", f"{source}:/app/app:ro", "-v", f"{root}:/judge-work",
    ]
    for key, value in {
        "DAI_ENV_FILE": "", "DAI_LOG_DIR": "", "DAI_ENVIRONMENT": "development",
        "DAI_DATABASE_URL": "sqlite:////tmp/test.db", "DAI_JUDGE_WORK_DIR": "/judge-work",
        "DAI_JUDGE_HOST_WORK_DIR": str(root), "DAI_ENVIRONMENT_EDITOR_V2_ENABLED": "false",
        "DAI_AI_ENABLED": "false", "DAI_JUDGE_IMAGE": judge_image,
        "DAI_RUNTIME_TEST_IDS": json.dumps([good_id, bad_id]),
    }.items():
        command.extend(["-e", f"{key}={value}"])
    command.extend([worker_image, "python", "-c", script])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=90)
        assert result.returncode == 0, result.stdout + result.stderr
        evidence = json.loads(result.stdout.strip().splitlines()[-1])
        assert evidence == {"worker_uid": 0, "scores": [100.0, 0.0],
                            "host_mapping": True, "inputs_cleaned": True}
        assert list(root.iterdir()) == [root / "test.db"]
        assert subprocess.run(["docker", "ps", "-aq", "--filter", f"name=^{name}$"],
                              capture_output=True, text=True, check=True).stdout.strip() == ""
    finally:
        # Only this test's uniquely named worker, never any service container.
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)
