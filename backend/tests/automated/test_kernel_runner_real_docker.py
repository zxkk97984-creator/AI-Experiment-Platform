"""Opt-in real-Docker acceptance for the staged-learning kernel runtime (P2/P5).

These tests run against a **real persistent ipykernel container** and verify the
new trusted-runner contract and the recovery/long-task semantics that unit tests
can only simulate:

- variable continuity across cells in one persistent kernel;
- structured observations for all six kinds (numeric/shape/table/array/plot/stdout)
  collected through ``user_expressions`` on a real ipykernel;
- a cell that stays silent for 35 seconds (regression for the old 30s IOPub wait
  bug that dropped the output of long cells);
- the unified 5-second deadline: timeout reported, kernel and variables preserved;
- cancellation through ``KernelManager.interrupt``;
- ``/course`` mounted read-only and ``/work`` writable inside the real container.

Run explicitly (requires Docker + a kernel image carrying the current runner):

    DAI_RUN_DOCKER_SMOKE=1 \
    DAI_KERNEL_IMAGE=dai-kernel-python:staged-local \
    DAI_REDIS_URL=redis://127.0.0.1:6379/0 \
    .venv/bin/python -m pytest -q tests/automated/test_kernel_runner_real_docker.py

The image can be built offline from an existing kernel image with the current
``docker/kernel/kernel_runner.py`` copied to ``/opt/dai/kernel_runner.py`` and
``/.dai/kernel_runner.py`` (see the P2/P5 acceptance report). ``>1800s`` long
training is intentionally not executed here (time cost); see the report for the
dedicated long-task preparation.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services.kernel_manager import KernelManager


pytestmark = pytest.mark.skipif(
    os.environ.get("DAI_RUN_DOCKER_SMOKE") != "1",
    reason="set DAI_RUN_DOCKER_SMOKE=1 to run real Docker kernel acceptance tests",
)

DEFAULT_IMAGE = "dai-kernel-python:staged-local"
DEFAULT_REDIS = "redis://127.0.0.1:6379/0"

OBSERVATION_CODE = '''
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

score = 0.93
X = np.zeros((150, 4))
df = pd.DataFrame({"a": [1, 2, 3], "b": [4.0, 5.0, 6.0]})
labels = np.array([0, 1, 2] * 50)

plt.figure()
plt.plot([1, 2], [3, 4])
plt.savefig("/work/observation-plot.png")
from IPython.display import Image, display
display(Image(filename="/work/observation-plot.png"))
print("stdout-marker-123")
'''

OBSERVATIONS = [
    {"id": "k_numeric", "variable": "score", "kind": "numeric"},
    {"id": "k_shape", "variable": "X", "kind": "shape"},
    {"id": "k_table", "variable": "df", "kind": "table"},
    {"id": "k_array", "variable": "labels", "kind": "array"},
    {"id": "k_plot", "variable": None, "kind": "plot"},
    {"id": "k_stdout", "variable": None, "kind": "stdout"},
]


def _settings(tmp_path) -> Settings:
    """Real-docker settings whose work dir is a host-visible workspace path."""
    work = Path(tmp_path) / "judge-work"
    work.mkdir(parents=True, exist_ok=True)
    return Settings(
        environment="development",
        kernel_image=os.environ.get("DAI_KERNEL_IMAGE", DEFAULT_IMAGE),
        redis_url=os.environ.get("DAI_REDIS_URL", DEFAULT_REDIS),
        judge_work_dir=str(work),
        judge_host_work_dir=str(work),
    )


def _stream_text(result) -> str:
    return "".join(
        (output.get("content") or {}).get("text", "")
        for output in (result.get("outputs") or [])
        if output.get("msg_type") == "stream"
    )


def _container_id(name: str) -> str:
    completed = subprocess.run(["docker", "ps", "-q", "-f", f"name={name}"],
                               capture_output=True, text=True, timeout=10)
    return completed.stdout.strip()


@pytest.fixture()
def kernel(tmp_path):
    """One real persistent kernel per test; always destroyed in the fixture teardown."""
    settings = _settings(tmp_path)
    manager = KernelManager(settings)
    record_id = 970_000_000 + secrets.randbelow(19_000_000)
    # The fixed image runs as student (UID 1000); hosted runners use a different UID.
    # Grant that UID access only to this disposable student /work bind mount.
    from app.services import sandbox_ownership as sandbox
    workdir = (Path(settings.judge_work_dir) / "workspaces"
               / sandbox.instance_scope(settings) / f"student_{record_id}")
    if os.name == "posix" and os.getuid() != 1000:
        workdir.mkdir(parents=True, mode=0o700)
        subprocess.run(["setfacl", "-m", "u:1000:rwx", str(workdir)], check=True, timeout=10)
    state = SimpleNamespace(manager=manager, record_id=record_id, settings=settings, workdir=workdir,
                            container_name=sandbox.kernel_container_name(settings, record_id),
                            session=None, started=False)
    try:
        yield state
    finally:
        manager.destroy(record_id)
        # Fail-safe cleanup: the acceptance tests must never leave a live kernel.
        subprocess.run(["docker", "rm", "-f", state.container_name],
                       capture_output=True, text=True, timeout=20)
        assert _container_id(state.container_name) == ""


def _start(kernel, lesson_storage_dir=""):
    kernel.session = kernel.manager.create_session(
        kernel.record_id, str(lesson_storage_dir) if lesson_storage_dir else "")
    kernel.started = True
    return kernel.session


def _execute(kernel, code, **kwargs):
    return kernel.manager.execute(kernel.record_id, code, **kwargs)


# ═══════════════════════════════════════════════════════════════
# 1. 持久内核：变量连续 + 成功/异常状态区分
# ═══════════════════════════════════════════════════════════════

def test_persistent_kernel_keeps_variables_and_separates_error(kernel):
    session = _start(kernel)
    assert session.container_name == kernel.container_name
    container_id = _container_id(kernel.container_name)
    assert container_id, "真实内核容器必须存活"
    assert session.kernel_generation >= 1

    first = _execute(kernel, "x = 40", timeout_seconds=120)
    assert first["outcome"] == "succeeded"
    assert first["state_lost"] is False

    second = _execute(kernel, "print(x + 2)", timeout_seconds=120)
    assert second["outcome"] == "succeeded"
    assert _stream_text(second).strip() == "42", "同一持久内核第二个 cell 必须看到变量 x"

    # 代码异常是 failed/CELL_ERROR，不是成功；内核与变量仍可继续使用
    failed = _execute(kernel, "1 / 0", timeout_seconds=120)
    assert failed["outcome"] == "failed"
    assert failed["error_code"] == "CELL_ERROR"
    assert "ZeroDivisionError" in (failed["error_message"] or "")
    assert failed["state_lost"] is False

    after = _execute(kernel, "print(x)", timeout_seconds=120)
    assert after["outcome"] == "succeeded"
    assert _stream_text(after).strip() == "40"
    assert _container_id(kernel.container_name) == container_id, "普通执行不得重建内核"


# ═══════════════════════════════════════════════════════════════
# 2. 六种结构化观察（真实 ipykernel user_expressions + IOPub）
# ═══════════════════════════════════════════════════════════════

def test_observations_six_kinds_real_kernel(kernel):
    _start(kernel)
    result = _execute(kernel, OBSERVATION_CODE, timeout_seconds=180,
                      observations=OBSERVATIONS)

    assert result["outcome"] == "succeeded", result.get("error_message")
    assert result["truncated"] is False
    observations = {item["id"]: item for item in result["observations"]}
    assert set(observations) == {item["id"] for item in OBSERVATIONS}
    assert all(item["ok"] for item in observations.values()), observations

    numeric = observations["k_numeric"]
    assert numeric["kind"] == "numeric" and isinstance(numeric["value"], float)
    assert numeric["value"] == pytest.approx(0.93)

    shape = observations["k_shape"]
    assert shape["value"] == {"shape": [150, 4]}

    table = observations["k_table"]["value"]
    assert table["columns"] == ["a", "b"]
    assert table["rows"] == 3
    assert len(table["dtypes"]) == 2 and all(isinstance(item, str) for item in table["dtypes"])

    array = observations["k_array"]["value"]
    assert array["length"] == 150
    assert array["unique"] == ["0", "1", "2"]
    assert array["unique_count"] == 3

    plot = observations["k_plot"]["value"]
    assert plot["present"] is True and plot["count"] == 1
    assert "image/png" in plot["formats"]

    stdout = observations["k_stdout"]["value"]
    assert "stdout-marker-123" in stdout["text"]
    assert stdout["truncated"] is False

    # 文本观察超过 32 KiB 时显式截断并标记 truncated
    truncated = _execute(
        kernel, 'print("y" * 40000)', timeout_seconds=120,
        observations=[{"id": "k_long", "variable": None, "kind": "stdout"}])
    long_value = truncated["observations"][0]["value"]
    assert truncated["outcome"] == "succeeded"
    assert long_value["truncated"] is True
    assert len(long_value["text"]) == 32 * 1024
    # Stream outputs are clipped to the same 32 KiB bound before the observation
    # is built, so "length" is the retained text length; truncation is explicit.
    assert long_value["length"] == len(long_value["text"])
    assert truncated["truncated"] is True


# ═══════════════════════════════════════════════════════════════
# 3. P5 长时无输出：35 秒静默执行（旧 runner 30s IOPub 等待的回归）
# ═══════════════════════════════════════════════════════════════

def test_silent_cell_longer_than_30_seconds_succeeds(kernel):
    _start(kernel)
    started = time.monotonic()
    result = _execute(kernel, "import time; time.sleep(35); print('silent-done')",
                      timeout_seconds=120)
    elapsed = time.monotonic() - started

    assert result["outcome"] == "succeeded"
    assert result["state_lost"] is False
    assert _stream_text(result).strip() == "silent-done"
    assert result["execution_time_ms"] > 30_000
    assert elapsed > 30


# ═══════════════════════════════════════════════════════════════
# 4. P5 统一截止时间：5 秒超时只中断当前执行，内核与变量保留
# ═══════════════════════════════════════════════════════════════

def test_five_second_timeout_preserves_kernel_and_variables(kernel):
    session = _start(kernel)
    generation = session.kernel_generation
    assert _execute(kernel, "keep = 41", timeout_seconds=120)["outcome"] == "succeeded"
    container_before = _container_id(kernel.container_name)

    result = _execute(kernel, "import time; time.sleep(30)", timeout_seconds=5)
    assert result["outcome"] == "timeout", result
    assert result["state_lost"] is False
    assert "已保留" in result["message"]
    assert 4_500 <= result["execution_time_ms"] <= 15_000, result["execution_time_ms"]
    assert _container_id(kernel.container_name) == container_before, "超时不得重建内核"

    after = _execute(kernel, "print(keep)", timeout_seconds=120)
    assert after["outcome"] == "succeeded"
    assert _stream_text(after).strip() == "41"
    assert kernel.manager._sessions[kernel.record_id].kernel_generation == generation


# ═══════════════════════════════════════════════════════════════
# 5. 取消/中断：运行中单元格被 interrupt，变量保留
# ═══════════════════════════════════════════════════════════════

def test_interrupt_cancels_running_cell_and_keeps_kernel(kernel):
    _start(kernel)
    assert _execute(kernel, "counter = 7", timeout_seconds=120)["outcome"] == "succeeded"
    container_before = _container_id(kernel.container_name)
    outcome: dict = {}

    def run_cell():
        try:
            outcome["result"] = _execute(kernel, "import time; time.sleep(20)",
                                         timeout_seconds=120)
        except Exception as exc:  # noqa: BLE001 - 异常也要回传给断言
            outcome["error"] = exc

    worker = threading.Thread(target=run_cell, daemon=True)
    worker.start()
    time.sleep(3)
    kernel.manager.interrupt(kernel.record_id)
    worker.join(timeout=12)
    assert not worker.is_alive(), "中断后执行必须在宽限期内结束"

    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"]["outcome"] == "cancelled", outcome["result"]["message"]
    assert outcome["result"]["state_lost"] is False
    assert _container_id(kernel.container_name) == container_before

    after = _execute(kernel, "print(counter)", timeout_seconds=120)
    assert after["outcome"] == "succeeded"
    assert _stream_text(after).strip() == "7"


# ═══════════════════════════════════════════════════════════════
# 6. 真实容器挂载：/course 只读、/work 可写
# ═══════════════════════════════════════════════════════════════

def test_course_is_read_only_and_work_is_writable(kernel, tmp_path):
    course = Path(tmp_path) / "course-assets"
    course.mkdir()
    (course / "data.txt").write_text("hello-course\n", encoding="utf-8")
    os.chmod(course, 0o755)
    os.chmod(course / "data.txt", 0o644)

    _start(kernel, lesson_storage_dir=course)

    read = _execute(kernel, "print(open('/course/data.txt').read().strip())",
                    timeout_seconds=120)
    assert read["outcome"] == "succeeded"
    assert _stream_text(read).strip() == "hello-course"

    write_course = _execute(kernel, "open('/course/forbidden.txt', 'w').write('no')",
                            timeout_seconds=120)
    assert write_course["outcome"] == "failed"
    assert "Read-only file system" in (write_course["error_message"] or "")

    write_work = _execute(
        kernel,
        "from pathlib import Path; Path('/work/student-output.txt').write_text('ok'); "
        "print('wrote')",
        timeout_seconds=120)
    assert write_work["outcome"] == "succeeded", write_work.get("error_message")
    assert _stream_text(write_work).strip() == "wrote"
    host_work = kernel.workdir / "student-output.txt"
    assert host_work.read_text(encoding="utf-8") == "ok"
    unscoped = Path(kernel.settings.judge_work_dir) / "workspaces" / f"student_{kernel.record_id}"
    assert not (unscoped / "student-output.txt").exists()

    inspect = subprocess.run(["docker", "inspect", kernel.container_name],
                             capture_output=True, text=True, check=True, timeout=15)
    config = json.loads(inspect.stdout)[0]
    mounts = {mount["Destination"]: mount for mount in config["Mounts"]}
    assert mounts["/course"]["RW"] is False, "/course 必须只读挂载"
    assert mounts["/work"]["Type"] == "bind"
    assert Path(mounts["/work"]["Source"]).samefile(kernel.workdir)
    assert mounts["/work"]["RW"] is True, "/work 必须可写"
    assert config["HostConfig"]["ReadonlyRootfs"] is True
