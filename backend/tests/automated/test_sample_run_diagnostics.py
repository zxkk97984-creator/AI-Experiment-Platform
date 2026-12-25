"""S06 验收：作业公开样例自测诊断（输入/预期/实际、语法/运行/超时分类、隐藏测试隔离）。"""
from __future__ import annotations

import subprocess
import sys
from unittest.mock import patch

from sqlalchemy import func, select

from app.models import Submission
from app.services.public_case_assertions import parse_sample_run_result, render_sample_run_suite
from tests.automated.test_judge_worker import _setup_course
from tests.automated.conftest import auth_header


def _run_generated_suite_locally(workdir, *_args, **_kwargs):
    """用本地 pytest 真实执行 test_sample.py（模拟容器内 pytest 行为）。"""
    test_file = workdir / "test_sample.py"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(test_file), "-q", "-p", "no:cacheprovider",
         *(_kwargs.get("extra_args") or [])],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return proc.stdout, proc.stderr, proc.returncode, 25


def test_sample_run_wrong_answer_returns_failed_case_input_expected_actual(client, db_session_factory):
    _, s_tok, _, _, qid = _setup_course(client, db_session_factory)
    with patch("app.api.judge._run_docker_pytest", side_effect=_run_generated_suite_locally):
        res = client.post(
            f"/api/v1/judge/questions/{qid}/sample-run",
            headers=auth_header(s_tok),
            json={"question_id": qid, "code": "def add(a, b):\n    return a - b"},
        )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "wrong_answer"
    assert data["error_category"] == "wrong_answer"
    assert data["tests_passed"] == 0
    assert data["tests_total"] == 1
    assert len(data["cases"]) == 1
    case = data["cases"][0]
    assert case["passed"] is False
    assert case["input"] == "1, 2"
    assert case["expected"] == "3"
    assert case["actual"] == "-1"
    assert "HIDDEN_SENTINEL" not in data["output"]
    assert "__DAI_SAMPLE_REPORT_" not in data["output"]
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Submission)) == 0


def test_sample_run_syntax_error_classifies_compile_error_without_docker(client, db_session_factory):
    _, s_tok, _, _, qid = _setup_course(client, db_session_factory)
    called = []

    def fail_if_called(*args, **kwargs):
        called.append(args)
        return ("", "", 0, 1)

    with patch("app.api.judge._run_docker_pytest", side_effect=fail_if_called):
        res = client.post(
            f"/api/v1/judge/questions/{qid}/sample-run",
            headers=auth_header(s_tok),
            json={"question_id": qid, "code": "def add(a, b)\n    return a + b"},
        )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "compile_error"
    assert data["error_category"] == "compile_error"
    assert "第 1 行" in (data["error_message"] or "")
    assert called == []


def test_sample_run_runtime_error_and_missing_entry_function(client, db_session_factory):
    _, s_tok, _, _, qid = _setup_course(client, db_session_factory)
    with patch("app.api.judge._run_docker_pytest", side_effect=_run_generated_suite_locally):
        res = client.post(
            f"/api/v1/judge/questions/{qid}/sample-run",
            headers=auth_header(s_tok),
            json={"question_id": qid, "code": "def add(a, b):\n    return a / 0"},
        )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "runtime_error"
    assert data["error_category"] == "runtime_error"
    assert len(data["cases"]) == 1
    assert data["cases"][0]["error_type"] == "ZeroDivisionError"
    assert "division by zero" in (data["cases"][0]["error_message"] or "")

    with patch("app.api.judge._run_docker_pytest", side_effect=_run_generated_suite_locally):
        missing = client.post(
            f"/api/v1/judge/questions/{qid}/sample-run",
            headers=auth_header(s_tok),
            json={"question_id": qid, "code": "def other_fn(a, b):\n    return a + b"},
        )
    assert missing.status_code == 200, missing.text
    mdata = missing.json()
    assert mdata["status"] == "runtime_error"
    assert "add" in (mdata["error_message"] or "")


def test_sample_run_timeout_and_accepted_cases(client, db_session_factory):
    _, s_tok, _, _, qid = _setup_course(client, db_session_factory)
    with patch("app.api.judge._run_docker_pytest", return_value=("", "Execution timed out", 124, 5000)):
        timed = client.post(
            f"/api/v1/judge/questions/{qid}/sample-run",
            headers=auth_header(s_tok),
            json={"question_id": qid, "code": "def add(a, b):\n    while True: pass"},
        )
    assert timed.status_code == 200, timed.text
    tdata = timed.json()
    assert tdata["status"] == "time_limit_exceeded"
    assert tdata["error_category"] == "time_limit_exceeded"
    assert "时间限制" in (tdata["error_message"] or "")

    with patch("app.api.judge._run_docker_pytest", side_effect=_run_generated_suite_locally):
        ok = client.post(
            f"/api/v1/judge/questions/{qid}/sample-run",
            headers=auth_header(s_tok),
            json={"question_id": qid, "code": "def add(a, b):\n    return a + b"},
        )
    assert ok.status_code == 200, ok.text
    odata = ok.json()
    assert odata["status"] == "accepted"
    assert odata["tests_passed"] == 1
    assert odata["tests_total"] == 1
    assert odata["cases"][0]["passed"] is True
    assert odata["cases"][0]["actual"] == "3"


def test_parse_sample_run_strips_internal_marker_and_sanitizes_host_paths():
    marker = "__DAI_SAMPLE_REPORT_abc123__:"
    suite = render_sample_run_suite(
        "def solve(x):\n    return x * 2",
        "solve",
        [{"args": [3], "expected": 6, "compare": {"kind": "float", "abs_tol": 1e-6}}],
        marker=marker,
    )
    assert "def solve(x):" in suite
    parsed = parse_sample_run_result(
        'E   File "/work/test_sample.py", line 2\nE   ZeroDivisionError: division by zero',
        "",
        2,
        marker=marker,
        public_cases=[{"args": [3], "expected": 6}],
        timeout_seconds=5,
        fallback_status="system_error",
    )
    assert parsed["status"] == "runtime_error"
    assert parsed["error_category"] == "runtime_error"
    assert "/work/test_sample.py" not in (parsed["error_message"] or "")
    assert "/work/test_sample.py" not in parsed["output"]
    assert "ZeroDivisionError" in (parsed["error_message"] or "")
