"""Opt-in real Docker smoke tests for the fail-closed Judge sandbox."""
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from app.config import Settings
from app.worker.judge_worker import _run_docker_pytest


pytestmark = pytest.mark.skipif(
    os.environ.get("DAI_RUN_DOCKER_SMOKE") != "1",
    reason="set DAI_RUN_DOCKER_SMOKE=1 to run real Docker Judge smoke tests",
)


def test_real_judge_container_runs_hidden_test():
    settings = Settings()
    with tempfile.TemporaryDirectory(prefix="dai-judge-smoke-") as temp_dir:
        workdir = Path(temp_dir)
        (workdir / "user_code.py").write_text(
            "def add(a, b):\n    return a + b\n",
            encoding="utf-8",
        )
        (workdir / "test_user_code.py").write_text(
            "from user_code import add\n\n"
            "def test_add():\n"
            "    assert add(20, 22) == 42\n",
            encoding="utf-8",
        )

        stdout, stderr, returncode, _elapsed = _run_docker_pytest(
            workdir,
            settings,
            timeout_seconds=5,
            memory_limit_mb=128,
        )

    assert returncode == 0, f"{stdout}\n{stderr}"
    assert "passed" in stdout


def test_real_judge_timeout_leaves_no_container():
    from app.services import sandbox_ownership as sandbox

    settings = Settings()
    container_name = sandbox.judge_container_name(settings, "dai-judge", "smoke-timeout")

    with tempfile.TemporaryDirectory(prefix="dai-judge-timeout-") as temp_dir:
        workdir = Path(temp_dir)
        (workdir / "test_user_code.py").write_text(
            "while True:\n    pass\n",
            encoding="utf-8",
        )

        with patch("app.worker.judge_worker.secrets.token_hex", return_value="smoke-timeout"):
            _stdout, _stderr, returncode, _elapsed = _run_docker_pytest(
                workdir,
                settings,
                timeout_seconds=1,
                memory_limit_mb=128,
            )

    assert returncode == 124
    inspect = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"name=^{container_name}$"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    assert inspect.stdout.strip() == ""


def test_real_teacher_sample_pass_does_not_activate_private_assignment_rules(client, db_session_factory):
    from sqlalchemy import func, select

    from app.models import Assignment, EnvironmentVersion, JudgeQuestion, Submission
    from test_assignment_publish_preflight import _add_question, _create_assignment, _preflight, _setup

    image = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", Settings().judge_image],
        capture_output=True, text=True, check=True, timeout=15,
    ).stdout.strip()
    ctx = _setup(client, db_session_factory, prefix="real_teacher_sample")
    header = ctx["headers"]
    task = _create_assignment(client, header, ctx)
    _add_question(client, header, task["id"], title="前一道题")
    target = _add_question(client, header, task["id"], title="公开样例与正式评分规则")
    with db_session_factory.begin() as db:
        assignment = db.get(Assignment, task["id"])
        db.get(EnvironmentVersion, assignment.environment_version_id).image_digest = image
        db.get(JudgeQuestion, target).public_cases = [{"args": [20, 22], "expected": 42}]

    run = client.post(f"/api/v1/judge/questions/{target}/sample-run", headers=header,
                      json={"question_id": target, "code": "def add(a, b):\n    return a + b\n"})
    assert run.status_code == 200 and run.json()["status"] == "accepted", run.text
    assert run.json()["cases"][0]["actual"] == "42"
    assert run.json()["tests_passed"] == 1
    wrong = client.post(f"/api/v1/judge/questions/{target}/sample-run", headers=header,
                        json={"question_id": target, "code": "def add(a, b):\n    return a - b\n"})
    assert wrong.status_code == 200 and wrong.json()["status"] == "wrong_answer", wrong.text
    case = wrong.json()["cases"][0]
    assert (case["input"], case["expected"], case["actual"]) == ("20, 22", "42", "-2")
    assert "__DAI_SAMPLE_REPORT_" not in wrong.json()["output"]
    preflight = _preflight(client, header, task["id"])
    blocker = next(b for b in preflight["blockers"] if b.get("question_id") == target)
    assert (blocker["question_index"], blocker["reason_code"]) == (2, "GRADING_VERSION_MISSING")
    denied = client.post(f"/api/v1/assignments/{task['id']}/publish/confirm", headers=header,
                         json={"expected_revision": preflight["revision"], "expected_digest": preflight["digest"]})
    assert denied.status_code == 409 and denied.json()["detail"]["code"] == "ASSIGNMENT_PUBLISH_BLOCKED"
    with db_session_factory() as db:
        assert db.get(Assignment, task["id"]).status == "draft"
        assert db.scalar(select(func.count()).select_from(Submission)) == 0
