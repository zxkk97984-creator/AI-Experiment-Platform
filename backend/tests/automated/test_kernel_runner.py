"""Kernel 第二轮返工 RED 测试 — 只测 Kernel"""
from __future__ import annotations

import io
import json
import subprocess
import threading
import time
from unittest.mock import ANY, MagicMock, call, patch

import pytest

from app.services import sandbox_ownership as sandbox
from app.services.kernel_manager import (
    KernelManager,
    KernelSession,
    get_kernel_manager,
)


def _kernel_inspect_payload(km, name, record_id, *, generation=1, extra_labels=None,
                            running=True):
    labels = {
        sandbox.LABEL_RECORD_ID: str(record_id),
        sandbox.LABEL_INSTANCE: sandbox.instance_id(km.settings),
        sandbox.LABEL_TASK_TYPE: sandbox.TASK_KERNEL,
        sandbox.LABEL_EXECUTION_ID: f"kernel-{record_id}-{generation}",
        sandbox.LABEL_GENERATION: str(generation),
        sandbox.LABEL_NODE_ID: km._node_identity(),
        "dai.device": "cpu",
        "dai.memory_mb": "256",
        "dai.cpus": "1",
    }
    labels.update(extra_labels or {})
    return json.dumps({
        "Id": "cid-" + name,
        "Name": "/" + name,
        "Config": {"Labels": labels},
        "State": {"Running": running, "StartedAt": "2026-01-01T00:00:00Z"},
    })


class RecordingStdin(io.StringIO):
    """记录写入内容的 stdin 替身：生产代码会主动 close()，之后仍要能读数。"""

    def __init__(self):
        super().__init__()
        self._snapshot = ""

    def write(self, data):
        self._snapshot += data
        return super().write(data)

    def getvalue(self):
        try:
            return super().getvalue()
        except ValueError:
            return self._snapshot


class FakeProcess:
    """subprocess.Popen 的最小替身：stdin 收代码，communicate 返回预设输出。"""

    def __init__(self, stdout="", stderr="", returncode=0, partial_stdout=None):
        self.stdin = RecordingStdin()
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.partial_stdout = partial_stdout
        self.killed = False
        self.interrupted = False
        self.communicate_calls = 0
        # 生产代码通过 communicate(input=payload) 写 stdin（不能先 close 再 communicate）
        self.stdin_payload = None

    def communicate(self, input=None, timeout=None):
        self.communicate_calls += 1
        if input is not None and self.stdin_payload is None:
            self.stdin_payload = input
        return self.stdout, self.stderr

    def kill(self):
        self.killed = True
        self.returncode = -9


class HangingProcess(FakeProcess):
    """超时替身：中断前 communicate 一直抛 TimeoutExpired，中断后返回部分输出。"""

    def communicate(self, input=None, timeout=None):
        self.communicate_calls += 1
        if input is not None and self.stdin_payload is None:
            self.stdin_payload = input
        if not self.interrupted:
            # 模拟真实等待：不空转，让 deadline 尽快到达
            time.sleep(min(timeout or 0, 0.02))
            raise subprocess.TimeoutExpired("docker", timeout)
        if self.partial_stdout is not None:
            return self.partial_stdout, self.stderr
        return self.stdout, self.stderr


def _live_session(record_id=1, **kwargs):
    km = KernelManager()
    session = KernelSession(record_id, f"dai-kernel-rec-{record_id}", {"ip": "127.0.0.1"}, **kwargs)
    km._sessions[record_id] = session
    return km, session


def _docker_run(*, exec_stdout="", exec_stderr="", exec_returncode=0, probe_returncode=0,
                on_exec=None, on_kill=None):
    """subprocess.run 替身：docker ps 视为存活，其余 docker 调用可定制。"""
    def _run(args, **kwargs):
        if isinstance(args, (list, tuple)) and len(args) > 2 and args[1] == "ps":
            return MagicMock(returncode=0, stdout="container-id\n")
        if isinstance(args, (list, tuple)) and len(args) > 2 and args[1] == "exec":
            if any("kill" in str(part) for part in args):
                if on_kill is not None:
                    on_kill()
                return MagicMock(returncode=0, stdout="")
            if on_exec is not None:
                return on_exec(args, kwargs)
            return MagicMock(returncode=probe_returncode, stdout=exec_stdout, stderr=exec_stderr)
        return MagicMock(returncode=0, stdout="")
    return _run


# ═══════════════════════════════════════════════════════════════
# 1. Runner 连接持久 ipykernel，代码走 stdin
# ═══════════════════════════════════════════════════════════════

def test_runner_argv_has_trusted_script_and_no_student_code():
    """docker exec argv 含 /.dai/kernel_runner.py，不含学生代码；代码走 stdin"""
    km, _session = _live_session(1)

    tricky_code = 'print("hello\\nworld")\nx = """quotes"""\n# backslash: \\'

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen') as mock_popen:
        proc = FakeProcess(stdout='{"outputs":[]}')
        mock_popen.return_value = proc
        km.execute(1, tricky_code)

    argv = mock_popen.call_args[0][0]
    argv_str = ' '.join(str(a) for a in argv)

    # trusted runner path (in argv)
    assert '/.dai/kernel_runner.py' in argv or 'kernel_runner.py' in argv_str
    # no student code in argv
    assert 'hello' not in argv_str
    assert '"""quotes"""' not in argv_str
    # stdin 传递的 JSON 包含代码（且代码不出现在 argv）
    decoded = json.loads(proc.stdin_payload)
    assert decoded['code'] == tricky_code


def test_environment_session_uses_canonical_runner_path():
    """绑定环境版本的 Kernel 必须调用环境镜像内的 canonical runner。"""
    km, _session = _live_session(
        1, image_ref="sha256:" + "a" * 64, environment_version_id=2)

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen') as mock_popen:
        mock_popen.return_value = FakeProcess(stdout='{"outputs":[]}')
        km.execute(1, "print(1)")

    argv = mock_popen.call_args[0][0]
    assert argv[0:2] == ["docker", "exec"] and argv[-2] == "python"
    assert argv[-1] == "/opt/dai/kernel_runner.py"


def test_two_executions_use_same_session():
    """连续两次 execute 针对同一 container/session"""
    km, _session = _live_session(1)

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen') as mock_popen:
        mock_popen.side_effect = [
            FakeProcess(stdout='{"outputs":[]}'),
            FakeProcess(stdout='{"outputs":[]}'),
        ]
        km.execute(1, "x = 1")
        km.execute(1, "print(x)")

    assert mock_popen.call_count == 2
    # 两次 exec 同一个容器
    containers = {c[0][0][3] for c in mock_popen.call_args_list}
    assert containers == {"dai-kernel-rec-1"}


# ═══════════════════════════════════════════════════════════════
# 2. 超时语义：先中断保留变量，只有内核无响应才重建
# ═══════════════════════════════════════════════════════════════

def test_timeout_with_responsive_kernel_preserves_variables_and_container():
    """超时 → 只中断当前执行：不 rm 容器、session 不变、state_lost=False。"""
    km, old_session = _live_session(1)

    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    fake_redis.eval.return_value = 1
    proc = HangingProcess(partial_stdout='{"outputs":[{"msg_type":"stream","content":{"text":"1/3"}}]}')

    with patch('redis.from_url', return_value=fake_redis), \
         patch('subprocess.run', side_effect=_docker_run(on_kill=lambda: setattr(proc, "interrupted", True))), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc):
        result = km.execute(1, "while True: pass", timeout_seconds=1)

    assert result["outcome"] == "timeout"
    assert result["state_lost"] is False
    assert "已保留" in result["message"]
    # 部分输出保留，且变量未被丢弃（没有销毁重建）
    assert result["outputs"][0]["content"]["text"] == "1/3"
    assert km._sessions[1] is old_session
    assert proc.interrupted is True, "超时必须中断当前执行"


def test_timeout_with_unresponsive_kernel_rebuilds_and_reports_state_lost():
    """内核无响应 → 销毁重建 + state_lost=True + 明确「请从头重跑」文案。"""
    km, old_session = _live_session(1)

    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    fake_redis.eval.return_value = 1
    proc = HangingProcess(partial_stdout='{"outputs":[]}')
    removed = []

    def fake_run(args, **kwargs):
        if isinstance(args, (list, tuple)) and args[1] == "rm":
            removed.append(args)
        if (isinstance(args, (list, tuple)) and args[1] == "exec"
                and any("kill" in str(part) for part in args)):
            proc.interrupted = True
        if isinstance(args, (list, tuple)) and args[1] == "exec":
            return MagicMock(returncode=1, stdout="", stderr="no reply")  # 探测无响应
        if isinstance(args, (list, tuple)) and args[1] == "inspect":
            return MagicMock(
                returncode=0,
                stdout=_kernel_inspect_payload(km, "dai-kernel-rec-1", 1),
                stderr="",
            )
        return MagicMock(returncode=0, stdout="container-id\n")

    with patch('redis.from_url', return_value=fake_redis), \
         patch('subprocess.run', side_effect=fake_run), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc), \
         patch.object(km, '_generate_conn_file', return_value=('/tmp/c.json', {
             'shell_port': 1, 'iopub_port': 2, 'stdin_port': 3,
             'control_port': 4, 'hb_port': 5, 'ip': '0.0.0.0'})), \
         patch('os.makedirs'), \
         patch('time.sleep'):

        result = km.execute(1, "while True: pass", timeout_seconds=1)

    assert result["outcome"] == "failed"
    assert result["state_lost"] is True
    assert "状态已丢失" in result["message"]
    assert "从头" in result["message"]
    assert removed, "内核无响应必须 rm 旧容器"
    assert km._sessions[1] is not old_session, "重建后的 session 必须替换旧 session"
    fake_redis.delete.assert_any_call("kernel:session:1")


def test_runner_infrastructure_failure_is_not_reported_as_cell_success():
    """A broken trusted runner must fail the request, not become a fake output."""
    km, _session = _live_session(1)
    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    fake_redis.eval.return_value = 1

    with patch("redis.from_url", return_value=fake_redis), \
         patch("subprocess.run", side_effect=_docker_run()), \
         patch("app.services.kernel_manager.subprocess.Popen",
               return_value=FakeProcess(returncode=1, stderr="runner crashed")):
        with pytest.raises(RuntimeError, match="runner crashed"):
            km.execute(1, "print(1)")


# ═══════════════════════════════════════════════════════════════
# 3. Docker argv 精确断言
# ═══════════════════════════════════════════════════════════════

def test_docker_argv_exact_security_params():
    """精确匹配 --network none, --cap-drop ALL, no-new-privileges, read-only,
    tmpfs size=64m, cpus=1, memory=256m, pids=50, /work:rw, 无 -p"""
    km = KernelManager()
    with patch.object(km, '_generate_conn_file') as mock_gen, \
         patch('subprocess.run') as mock_run, \
         patch('os.makedirs'), \
         patch('time.sleep'):
        mock_gen.return_value = ('/tmp/c.json', {
            'shell_port': 1, 'iopub_port': 2, 'stdin_port': 3,
            'control_port': 4, 'hb_port': 5, 'ip': '0.0.0.0',
        })
        mock_run.side_effect = [
            MagicMock(returncode=0),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
            MagicMock(returncode=0, stdout='abc\n'),
        ]
        try:
            km.create_session(1, '')
        except Exception:
            pass

    run_calls = [c for c in mock_run.call_args_list
                 if len(c[0][0]) > 2 and c[0][0][1] == 'run']
    assert len(run_calls) >= 1
    argv = run_calls[0][0][0]

    # positional checks
    assert argv[0] == 'docker' and argv[1] == 'run'
    assert ['--network', 'none'] in _pairs(argv)
    assert ['--cap-drop', 'ALL'] in _pairs(argv)
    assert ['--security-opt', 'no-new-privileges'] in _pairs(argv)
    assert '--read-only' in argv
    assert any('size=64m' in a for a in argv), f"tmpfs must have size=64m: {argv}"
    assert ['--cpus', '1'] in _pairs(argv)
    assert ['--memory', '256m'] in _pairs(argv)
    assert ['--pids-limit', '50'] in _pairs(argv)
    # /work:rw
    assert any('/work:rw' in a for a in argv), f"missing /work:rw: {argv}"
    # no -p
    assert not any(a == '-p' for a in argv), f"must not have -p: {argv}"


def _pairs(lst):
    """将列表转换为相邻对"""
    return [list(lst[i:i+2]) for i in range(len(lst) - 1)]


# ═══════════════════════════════════════════════════════════════
# 4. Hidden init
# ═══════════════════════════════════════════════════════════════

def test_hidden_init_executes_in_order_and_skips_second_time():
    """两个 hidden cell 按 order 执行成功 → marker → 第二次 0 执行"""
    km = KernelManager()
    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    fake_redis.get.return_value = None  # not initialized yet

    record_id = 1
    version = type('V', (), {
        'cells': [
            {'id': 'h1', 'source': 'a=1', 'order': 1, 'type': 'code', 'source_hidden': True},
            {'id': 'h2', 'source': 'b=2', 'order': 0, 'type': 'code', 'source_hidden': True},
        ]
    })()

    exec_calls = []
    def fake_execute(rid, code, **kwargs):
        exec_calls.append((rid, code))
        return {"outputs": [], "execution_time_ms": 5}

    km.execute = fake_execute
    # mock get_or_create_session to succeed
    session = KernelSession(record_id, 'test-c', {'ip': '127.0.0.1'})
    km.get_or_create_session = lambda rid, d='': session
    km._sessions[record_id] = session

    with patch('redis.from_url', return_value=fake_redis), \
         patch('app.api.experiments.get_kernel_manager', return_value=km):
        from app.api.experiments import _init_hidden_cells_once
        _init_hidden_cells_once(
            type('R', (), {'id': record_id, 'cells_outputs': {}, 'template_version_id': 1})(),
            version,
            type('D', (), {})(),
        )

    assert len(exec_calls) == 2
    assert exec_calls[0][1] == 'b=2'  # order 0
    assert exec_calls[1][1] == 'a=1'  # order 1

    # Second init → 0 execute (标记已存在)
    fake_redis.get.return_value = str(1)  # version 1 already initialized
    exec_calls.clear()
    with patch('redis.from_url', return_value=fake_redis), \
         patch('app.api.experiments.get_kernel_manager', return_value=km):
        _init_hidden_cells_once(
            type('R2', (), {'id': record_id, 'cells_outputs': {}, 'template_version_id': 1})(),
            version,
            type('D2', (), {})(),
        )
    assert len(exec_calls) == 0


def test_hidden_init_second_cell_failure_destroys_and_no_marker():
    """第二个 hidden cell 失败 → destroy + KERNEL_INIT_FAILED + 无 marker"""
    km = KernelManager()
    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    fake_redis.get.return_value = None

    destroy_calls = []
    km.destroy = lambda rid: destroy_calls.append(rid)
    session = KernelSession(1, 'test-c', {'ip': '127.0.0.1'})
    km.get_or_create_session = lambda rid, d='': session
    km._sessions[1] = session

    version = type('V', (), {
        'cells': [
            {'id': 'h1', 'source': 'ok', 'order': 0, 'type': 'code', 'source_hidden': True},
            {'id': 'h2', 'source': 'fail', 'order': 1, 'type': 'code', 'source_hidden': True},
        ]
    })()

    def fake_execute(rid, code, **kwargs):
        if code == 'fail':
            raise RuntimeError("hidden init failed")
        return {"outputs": [], "execution_time_ms": 5}

    km.execute = fake_execute

    with patch('redis.from_url', return_value=fake_redis), \
         patch('app.api.experiments.get_kernel_manager', return_value=km):
        with pytest.raises(Exception) as exc_info:
            from app.api.experiments import _init_hidden_cells_once
            _init_hidden_cells_once(
                type('R', (), {'id': 1, 'cells_outputs': {}, 'template_version_id': 1})(),
                version,
                type('D', (), {})(),
            )

    assert len(destroy_calls) == 1
    assert 'KERNEL_INIT_FAILED' in str(exc_info.value)


def test_hidden_init_marker_persistence_failure_destroys_kernel():
    """A marker that cannot be persisted must not leave an ambiguous kernel."""
    km = KernelManager()
    session = KernelSession(1, "test-c", {"ip": "127.0.0.1"})
    km._sessions[1] = session
    km.get_or_create_session = lambda rid, d="": session
    km.execute = lambda rid, code, **kwargs: {"outputs": [], "execution_time_ms": 1}
    destroyed = []
    km.destroy = lambda rid: destroyed.append(rid)

    version = type("V", (), {
        "cells": [{
            "id": "hidden",
            "source": "seed = 1",
            "order": 0,
            "type": "code",
            "source_hidden": True,
        }],
    })()
    fake_redis = MagicMock()
    fake_redis.get.return_value = None
    fake_redis.setex.side_effect = ConnectionError("redis down")

    with patch("redis.from_url", return_value=fake_redis), \
         patch("app.api.experiments.get_kernel_manager", return_value=km):
        from app.api.experiments import _init_hidden_cells_once

        with pytest.raises(Exception) as exc_info:
            _init_hidden_cells_once(
                type("R", (), {"id": 1, "template_version_id": 7})(),
                version,
                type("D", (), {})(),
            )

    assert "KERNEL_INIT_FAILED" in str(exc_info.value)
    assert destroyed == [1]


def test_destroy_clears_all_session_and_initialization_metadata():
    km = KernelManager()
    km._sessions[1] = KernelSession(
        1,
        "test-c",
        {"ip": "127.0.0.1"},
        initialized_template_version_id=7,
    )
    fake_redis = MagicMock()

    def fake_run(args, **kwargs):
        if isinstance(args, (list, tuple)) and args[1] == "ps":
            return MagicMock(returncode=0, stdout="", stderr="")
        if isinstance(args, (list, tuple)) and args[1] == "inspect":
            return MagicMock(returncode=1, stdout="", stderr="No such container")
        return MagicMock(returncode=0, stdout="", stderr="")

    with patch("redis.from_url", return_value=fake_redis), \
         patch("subprocess.run", side_effect=fake_run):
        km.destroy(1)

    fake_redis.delete.assert_any_call("kernel:session:1")
    fake_redis.delete.assert_any_call("kernel:init:1")


def test_restart_preserves_existing_course_mount_by_default():
    km = KernelManager()
    km._sessions[1] = KernelSession(
        1,
        "test-c",
        {"ip": "127.0.0.1"},
        lesson_storage_dir="C:/course-assets",
    )

    with patch.object(km, "destroy"), \
         patch.object(km, "create_session", return_value=MagicMock()) as create:
        km.restart(1)

    # Phase 5：restart 沿用现有 session 的环境身份（digest/环境版本从 session 继承）；
    # 设备与数据集挂载也沿用现有 session，重启不得悄悄降级到 CPU 或丢掉 /course。
    create.assert_called_once_with(
        1, "C:/course-assets", image_ref=None, environment_version_id=None,
        memory_mb=256, cpus=1.0, resource_factory=None, device="cpu",
        dataset_files=None, dataset_dir="", dataset_digest="")


# ═══════════════════════════════════════════════════════════════
# 5. Recovery with empty Redis
# ═══════════════════════════════════════════════════════════════

def test_recover_empty_redis_via_label_and_conn_file():
    """Docker label 恢复 + conn file → 内存 session + Redis setex"""
    km = KernelManager()
    fake_redis = MagicMock()
    fake_redis.get.return_value = None  # Redis empty

    def mock_run(args, **kwargs):
        cmd_str = ' '.join(str(a) for a in args)
        if 'docker ps' in cmd_str:
            return MagicMock(returncode=0, stdout='abc123\n')
        if 'docker inspect' in cmd_str:
            return MagicMock(
                returncode=0,
                stdout=_kernel_inspect_payload(
                    km, "dai-kernel-rec-42", 42,
                    extra_labels={
                        "dai.environment_version_id": "7",
                        "dai.image_digest": "sha256:" + "b" * 64,
                    },
                ),
                stderr="",
            )
        if 'docker exec' in cmd_str and 'cat' in cmd_str:
            return MagicMock(returncode=0, stdout='{"shell_port":1,"ip":"127.0.0.1"}')
        return MagicMock(returncode=0, stdout='')

    with patch('subprocess.run', side_effect=mock_run), \
         patch('redis.from_url', return_value=fake_redis):
        km.recover_from_docker()

    assert 42 in km._sessions
    # Redis setex 被调用来重建元数据
    assert fake_redis.setex.called or fake_redis.set.called


# ═══════════════════════════════════════════════════════════════
# 6. Redis lock fail → docker exec never called
# ═══════════════════════════════════════════════════════════════

def test_redis_lock_failure_skips_docker_exec_and_fails_closed():
    """Redis 锁获取失败 → docker exec 从未调用 → RuntimeError"""
    km = KernelManager()
    session = KernelSession(1, 'test-container', {"ip": "127.0.0.1"})
    session._is_alive = True
    km._sessions[1] = session

    with patch('redis.from_url', side_effect=ConnectionError('redis down')), \
         patch('subprocess.run') as mock_run:
        with pytest.raises(RuntimeError, match='Redis'):
            km.execute(1, "print(1)")

    # docker exec 从未调用
    exec_calls = [c for c in mock_run.call_args_list
                  if len(c[0][0]) > 2 and 'exec' in c[0][0]]
    assert len(exec_calls) == 0, "Redis fail: docker exec must NOT be called"


def test_redis_lock_release_uses_token_safe_lua():
    """锁释放用 Lua eval token-safe，不是简单 del"""
    km, _session = _live_session(1, image_ref=None)

    fake_redis = MagicMock()
    fake_redis.set.return_value = True
    fake_redis.eval.return_value = 1

    with patch('redis.from_url', return_value=fake_redis), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen',
               return_value=FakeProcess(stdout='{"outputs":[]}')):
        km.execute(1, "print(1)")

    assert fake_redis.eval.call_count >= 1, "must use Lua eval for token-safe unlock"


# ═══════════════════════════════════════════════════════════════
# 7. Trusted runner 契约：输入/输出 JSON、msg_id 关联、统一截止时间
# ═══════════════════════════════════════════════════════════════

import importlib.util
from pathlib import Path
from queue import Empty


def _load_runner_module():
    path = Path(__file__).resolve().parents[2] / "docker" / "kernel" / "kernel_runner.py"
    spec = importlib.util.spec_from_file_location("dai_kernel_runner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load_runner_module()


def _message(msg_type, *, msg_id="msg-1", **content):
    return {"msg_type": msg_type, "parent_header": {"msg_id": msg_id}, "content": content}


def _reply(status="ok", *, msg_id="msg-1", user_expressions=None, ename=None, evalue=""):
    content = {"status": status}
    if user_expressions is not None:
        content["user_expressions"] = user_expressions
    if ename is not None:
        content.update(ename=ename, evalue=evalue)
    return _message("execute_reply", msg_id=msg_id, **content)


def _expression(value):
    """Simulate ipykernel's text/plain MIME payload for a JSON-string result."""
    return {"status": "ok", "data": {"text/plain": repr(json.dumps(value))}}


class FakeRunnerClient:
    """Minimal BlockingKernelClient stand-in driven by scripted messages."""

    def __init__(self, *, iopub=None, shell=None, ready_error=None, iopub_error=None,
                 shell_error=None):
        self.iopub = list(iopub or [])
        self.shell = list(shell or [])
        self.ready_error = ready_error
        self.iopub_error = iopub_error
        self.shell_error = shell_error
        self.interrupted = False
        self.stopped = False
        self.executed_code = None
        self.user_expressions = None

    def load_connection_info(self, info):
        self.connection_info = info

    def start_channels(self):
        self.started = True

    def stop_channels(self):
        self.stopped = True

    def wait_for_ready(self, timeout=None):
        if self.ready_error is not None:
            raise self.ready_error

    def execute(self, code, **kwargs):
        self.executed_code = code
        self.user_expressions = kwargs.get("user_expressions")
        return "msg-1"

    def get_iopub_msg(self, timeout=None):
        if self.iopub_error is not None:
            raise self.iopub_error
        if self.iopub:
            return self.iopub.pop(0)
        raise Empty

    def get_shell_msg(self, timeout=None):
        if self.shell_error is not None:
            raise self.shell_error
        if self.shell:
            return self.shell.pop(0)
        raise Empty

    def interrupt_kernel(self):
        self.interrupted = True


def _request(**overrides):
    request = {"code": "print('hi')", "cell_id": "c1", "timeout_seconds": 5,
               "observations": [], "kernel_generation": 4}
    request.update(overrides)
    return request


def test_runner_parses_contract_and_rejects_bad_requests():
    parsed = runner.parse_request(json.dumps({
        "code": "x = 1", "cell_id": "c2", "timeout_seconds": 45,
        "observations": [
            {"id": "k1", "variable": "X_pca", "kind": "shape"},
            {"id": "k2", "variable": None, "kind": "plot"},
        ],
        "kernel_generation": 7,
    }))
    assert parsed["cell_id"] == "c2"
    assert parsed["timeout_seconds"] == 45
    assert parsed["kernel_generation"] == 7
    assert parsed["observations"][0] == {"id": "k1", "variable": "X_pca", "kind": "shape"}

    for payload in (
        [], "not-an-object", {"code": 123}, {"code": "x", "timeout_seconds": 0},
        {"code": "x", "observations": [{"id": "k", "kind": "mystery"}]},
        {"code": "x", "observations": [{"id": "k", "variable": "a; b", "kind": "shape"}]},
        {"code": "x", "observations": [{"id": "k", "kind": "shape"},
                                       {"id": "k", "kind": "shape"}]},
    ):
        with pytest.raises(runner.InvalidRequest):
            runner.parse_request(json.dumps(payload))


def test_runner_returns_strict_contract_for_success(monkeypatch):
    client = FakeRunnerClient(
        iopub=[_message("status", execution_state="busy"),
               _message("stream", name="stdout", text="150\n"),
               _message("status", execution_state="idle")],
        shell=[_reply(user_expressions={})],
    )
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    result = runner.run(_request(), client_factory=lambda: client)

    assert set(result) == {
        "status", "outputs", "observations", "execution_time_ms",
        "kernel_generation", "truncated", "error_code", "error_message",
    }
    assert result["status"] == "succeeded"
    assert result["kernel_generation"] == 4
    assert result["outputs"][0]["content"]["text"] == "150\n"
    assert isinstance(result["execution_time_ms"], int) and result["execution_time_ms"] >= 0
    assert result["truncated"] is False and result["error_code"] is None
    assert client.stopped is True
    # Result must be strict JSON (no NaN/Infinity literals).
    json.dumps(result, allow_nan=False)


def test_runner_filters_iopub_and_replies_by_parent_msg_id(monkeypatch):
    """A10：其他请求的输出/idle/reply 不得影响当前执行的完成判定。"""
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    client = FakeRunnerClient(
        iopub=[
            _message("stream", msg_id="other", name="stdout", text="FOREIGN"),
            _message("status", msg_id="other", execution_state="idle"),
            _message("stream", name="stdout", text="mine"),
            _message("status", execution_state="idle"),
        ],
        shell=[
            _reply("ok", msg_id="other"),
            _reply("ok", msg_id="msg-1"),
        ],
    )
    result = runner.run(_request(), client_factory=lambda: client)
    assert result["status"] == "succeeded"
    texts = [o["content"].get("text") for o in result["outputs"]]
    assert "FOREIGN" not in texts
    assert "mine" in texts


def test_runner_collects_structured_observations(monkeypatch):
    expressions = {
        "k1": _expression({"ok": True, "value": 0.93}),
        "k2": _expression({"ok": True, "value": {"shape": [150, 2]}}),
        "k3": _expression({"ok": True, "value": {
            "columns": ["sepal", "petal"], "rows": 150,
            "dtypes": ["float64", "float64"]}}),
        "k4": _expression({"ok": True, "value": {
            "length": 150, "unique": ["0", "1", "2"], "unique_count": 3}}),
        "k5": {"status": "error", "ename": "NameError",
               "evalue": "name 'missing' is not defined"},
    }
    client = FakeRunnerClient(
        iopub=[_message("stream", name="stdout", text="done"),
               _message("display_data", data={"image/png": "aGVsbG8=",
                                               "text/plain": "<Figure>"}),
               _message("status", execution_state="idle")],
        shell=[_reply(user_expressions=expressions)],
    )
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    request = _request(observations=[
        {"id": "k1", "variable": "score", "kind": "numeric"},
        {"id": "k2", "variable": "X_pca", "kind": "shape"},
        {"id": "k3", "variable": "df", "kind": "table"},
        {"id": "k4", "variable": "labels", "kind": "array"},
        {"id": "k5", "variable": "missing", "kind": "numeric"},
        {"id": "k6", "variable": None, "kind": "plot"},
        {"id": "k7", "variable": None, "kind": "stdout"},
    ])
    result = runner.run(request, client_factory=lambda: client)
    observations = {item["id"]: item for item in result["observations"]}

    assert result["status"] == "succeeded"
    assert observations["k1"]["value"] == 0.93
    assert observations["k2"]["value"] == {"shape": [150, 2]}
    assert observations["k3"]["value"]["rows"] == 150
    assert observations["k4"]["value"]["unique"] == ["0", "1", "2"]
    assert observations["k5"]["ok"] is False
    assert "NameError" in observations["k5"]["error_type"]
    assert observations["k6"]["value"] == {"present": True, "count": 1,
                                           "formats": ["image/png"]}
    assert observations["k7"]["value"]["text"] == "done"
    # Only expression kinds are sent to ipykernel; plot/stdout come from IOPub.
    assert set(client.user_expressions) == {"k1", "k2", "k3", "k4", "k5"}


def test_runner_reports_code_error_without_parsing_printed_text(monkeypatch):
    """代码异常 → status=error；打印出来的“通过 JSON”永远不会变成控制结果。"""
    client = FakeRunnerClient(
        iopub=[_message("error", ename="ValueError", evalue="boom", traceback=[]),
               _message("status", execution_state="idle")],
        shell=[_reply("error", ename="ValueError", evalue="boom")],
    )
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    result = runner.run(_request(code="print('{\"passed\": true}'); raise ValueError('boom')"),
                        client_factory=lambda: client)
    assert result["status"] == "error"
    assert result["error_code"] == "CELL_ERROR"
    assert "ValueError" in result["error_message"]


def test_runner_reports_cancelled_for_interrupt_without_timeout(monkeypatch):
    client = FakeRunnerClient(
        iopub=[_message("error", ename="KeyboardInterrupt", evalue="", traceback=[]),
               _message("status", execution_state="idle")],
        shell=[_reply("error", ename="KeyboardInterrupt", evalue="")],
    )
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    result = runner.run(_request(), client_factory=lambda: client)
    assert result["status"] == "cancelled"
    assert result["error_code"] == "CELL_CANCELLED"


def test_runner_timeout_uses_unified_deadline_and_keeps_partial_output(monkeypatch):
    """A15：长时间无输出也必须等到 timeout_seconds 才判超时，并中断内核。"""
    monkeypatch.setattr(runner, "INTERRUPT_GRACE", 0.05)
    client = FakeRunnerClient(iopub=[_message("stream", name="stdout", text="1/3")])
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    started = time.monotonic()
    result = runner.run(_request(timeout_seconds=1), client_factory=lambda: client)
    elapsed = time.monotonic() - started

    assert result["status"] == "timeout"
    assert result["error_code"] == "CELL_TIMEOUT"
    assert "已保留" in result["error_message"]
    assert result["outputs"][0]["content"]["text"] == "1/3"
    assert client.interrupted is True
    assert elapsed >= 0.9, "安静的长执行不能被提前判超时"


def test_runner_reports_kernel_lost_when_channels_fail(monkeypatch):
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    result = runner.run(
        _request(),
        client_factory=lambda: FakeRunnerClient(ready_error=RuntimeError("no response")))
    assert result["status"] == "kernel_lost"
    assert result["error_code"] == "KERNEL_LOST"

    result = runner.run(
        _request(), client_factory=lambda: FakeRunnerClient(
            iopub_error=RuntimeError("ZMQ channel closed")))
    assert result["status"] == "kernel_lost"
    assert result["error_code"] == "KERNEL_LOST"


def test_runner_enforces_evidence_and_text_limits(monkeypatch):
    big_text = "x" * (runner.TEXT_OBSERVATION_LIMIT + 100)
    client = FakeRunnerClient(
        iopub=[_message("stream", name="stdout", text=big_text),
               _message("status", execution_state="idle")],
        shell=[_reply(user_expressions={})],
    )
    monkeypatch.setattr(runner, "_load_connection_info", lambda: {"ip": "127.0.0.1"})
    request = _request(observations=[{"id": "out", "variable": None, "kind": "stdout"}])
    result = runner.run(request, client_factory=lambda: client)
    observation = result["observations"][0]
    assert observation["value"]["truncated"] is True
    assert len(observation["value"]["text"]) == runner.TEXT_OBSERVATION_LIMIT

    # 1 MiB evidence bound: drop trailing observations and flag truncation.
    monkeypatch.setattr(runner, "EVIDENCE_LIMIT_BYTES", 120)
    client = FakeRunnerClient(
        iopub=[_message("status", execution_state="idle")],
        shell=[_reply(user_expressions={
            "a": _expression({"ok": True, "value": {"shape": [1, 2, 3, 4, 5]}}),
            "b": _expression({"ok": True, "value": {"shape": [6, 7, 8, 9, 10]}}),
        })],
    )
    request = _request(observations=[
        {"id": "a", "variable": "x", "kind": "shape"},
        {"id": "b", "variable": "y", "kind": "shape"},
    ])
    result = runner.run(request, client_factory=lambda: client)
    assert result["truncated"] is True
    assert result["error_code"] == "EVIDENCE_LIMIT"
    assert len(result["observations"]) == 1


# ═══════════════════════════════════════════════════════════════
# 8. Manager ↔ runner 接线：observations / generation / 状态映射
# ═══════════════════════════════════════════════════════════════

def _new_format_result(**overrides):
    result = {
        "status": "succeeded", "outputs": [], "observations": [], "execution_time_ms": 12,
        "kernel_generation": 3, "truncated": False, "error_code": None, "error_message": None,
    }
    result.update(overrides)
    return json.dumps(result)


def test_execute_sends_observations_cell_id_timeout_and_generation_on_stdin():
    km, session = _live_session(1, kernel_generation=3)
    proc = FakeProcess(stdout=_new_format_result(
        observations=[{"id": "k1", "kind": "shape", "ok": True,
                       "value": {"shape": [150, 2]}}]))

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc):
        result = km.execute(
            1, "X_pca = pca.fit_transform(X)", timeout_seconds=77, cell_id="c2",
            observations=[{"id": "k1", "variable": "X_pca", "kind": "shape"}])

    payload = json.loads(proc.stdin_payload)
    assert payload["cell_id"] == "c2"
    assert payload["timeout_seconds"] == 77
    assert payload["kernel_generation"] == 3
    assert payload["observations"] == [{"id": "k1", "variable": "X_pca", "kind": "shape"}]
    assert result["outcome"] == "succeeded"
    assert result["observations"][0]["value"] == {"shape": [150, 2]}
    assert result["kernel_generation"] == 3


def test_execute_maps_runner_code_error_to_failed_outcome():
    km, _session = _live_session(1)
    proc = FakeProcess(stdout=_new_format_result(
        status="error", error_code="CELL_ERROR", error_message="ValueError: boom"))

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc):
        result = km.execute(1, "raise ValueError('boom')")

    assert result["outcome"] == "failed"
    assert result["error_code"] == "CELL_ERROR"
    assert "ValueError" in result["error_message"]
    assert result["state_lost"] is False


def test_execute_uses_runner_timeout_result_after_liveness_probe():
    """runner 报告超时后仍探测内核：响应正常才保留变量，不重建。"""
    km, old_session = _live_session(1)
    proc = FakeProcess(stdout=_new_format_result(
        status="timeout", error_code="CELL_TIMEOUT",
        error_message="单元格执行超过 5 秒，已中断本次执行：内核与内存变量已保留"))

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()) as fake_run, \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc), \
         patch.object(km, "_probe_kernel", return_value=True) as probe:
        result = km.execute(1, "while True: pass", timeout_seconds=5)

    assert result["outcome"] == "timeout"
    assert result["state_lost"] is False
    probe.assert_called_once()
    assert km._sessions[1] is old_session
    assert not any("rm" in str(invocation.args[0][:2])
                   for invocation in fake_run.call_args_list)


def test_execute_rebuilds_after_runner_timeout_when_kernel_unresponsive():
    """runner 超时但内核无响应（忽略 SIGINT）→ 重建 + state_lost。"""
    km, old_session = _live_session(1)
    proc = FakeProcess(stdout=_new_format_result(
        status="timeout", error_code="CELL_TIMEOUT",
        error_message="单元格执行超过 3 秒，已中断本次执行"))
    removed = []

    def fake_run(args, **kwargs):
        if isinstance(args, (list, tuple)) and args[1] == "rm":
            removed.append(args)
        if isinstance(args, (list, tuple)) and args[1] == "ps":
            return MagicMock(returncode=0, stdout="container-id\n")
        if isinstance(args, (list, tuple)) and args[1] == "inspect":
            return MagicMock(
                returncode=0,
                stdout=_kernel_inspect_payload(km, "dai-kernel-rec-1", 1),
                stderr="",
            )
        return MagicMock(returncode=0, stdout="")

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=fake_run), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc), \
         patch.object(km, "_probe_kernel", return_value=False), \
         patch.object(km, '_generate_conn_file', return_value=('/tmp/c.json', {
             'shell_port': 1, 'iopub_port': 2, 'stdin_port': 3,
             'control_port': 4, 'hb_port': 5, 'ip': '0.0.0.0'})), \
         patch('os.makedirs'), \
         patch('time.sleep'):
        result = km.execute(1, "while True: pass", timeout_seconds=3)

    assert result["outcome"] == "failed"
    assert result["state_lost"] is True
    assert "状态已丢失" in result["message"]
    assert removed, "无响应内核必须重建"
    assert km._sessions[1] is not old_session


def test_execute_rebuilds_kernel_and_reports_state_lost_on_kernel_lost():
    km, old_session = _live_session(1)
    proc = FakeProcess(stdout=_new_format_result(
        status="kernel_lost", error_code="KERNEL_LOST",
        error_message="内核连接中断: ZMQError: channel closed"))
    removed = []

    def fake_run(args, **kwargs):
        if isinstance(args, (list, tuple)) and args[1] == "rm":
            removed.append(args)
        if isinstance(args, (list, tuple)) and args[1] == "ps":
            return MagicMock(returncode=0, stdout="container-id\n")
        if isinstance(args, (list, tuple)) and args[1] == "inspect":
            return MagicMock(
                returncode=0,
                stdout=_kernel_inspect_payload(km, "dai-kernel-rec-1", 1),
                stderr="",
            )
        return MagicMock(returncode=0, stdout="")

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=fake_run), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc), \
         patch.object(km, '_generate_conn_file', return_value=('/tmp/c.json', {
             'shell_port': 1, 'iopub_port': 2, 'stdin_port': 3,
             'control_port': 4, 'hb_port': 5, 'ip': '0.0.0.0'})), \
         patch('os.makedirs'), \
         patch('time.sleep'):
        result = km.execute(1, "state = 1", timeout_seconds=30)

    assert result["outcome"] == "failed"
    assert result["state_lost"] is True
    assert "状态已丢失" in result["message"]
    assert removed, "内核丢失必须重建"
    assert km._sessions[1] is not old_session


def test_kernel_generation_is_monotonic_across_rebuilds(monkeypatch):
    km = KernelManager()
    redis_state = {}

    class FakeRedis:
        def get(self, key):
            return redis_state.get(key)

        def setex(self, key, ttl, value):
            redis_state[key] = value

    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: FakeRedis())

    first = km._next_kernel_generation(7)
    second = km._next_kernel_generation(7)
    assert (first, second) == (1, 2)
    assert redis_state["kernel:generation:7"] == "2"


def test_kernel_session_redis_metadata_roundtrips_device_and_generation():
    session = KernelSession(1, "dai-kernel-rec-1", {"ip": "127.0.0.1"},
                            device="gpu", gpu="0", kernel_generation=5,
                            dataset_dir="/tmp/course", dataset_digest="d" * 64)
    restored = KernelSession.from_redis_dict(1, session.to_redis_dict())
    assert restored.device == "gpu" and restored.gpu == "0"
    assert restored.kernel_generation == 5
    assert restored.dataset_dir == "/tmp/course"
    assert restored.dataset_digest == "d" * 64


def test_restart_preserves_gpu_device_and_dataset_mount():
    """重启 GPU 持久内核时沿用设备与只读数据集挂载（不降级、不丢 /course）。"""
    km = KernelManager()
    km._sessions[1] = KernelSession(
        1, "test-c", {"ip": "127.0.0.1"}, device="gpu", gpu="0",
        kernel_generation=4, dataset_dir="/cache/course-1", dataset_digest="d" * 64)

    with patch.object(km, "destroy"), \
         patch.object(km, "create_session", return_value=MagicMock()) as create:
        km.restart(1)

    kwargs = create.call_args.kwargs
    assert kwargs["device"] == "gpu"
    assert kwargs["dataset_dir"] == "/cache/course-1"
    assert kwargs["dataset_digest"] == "d" * 64
    assert kwargs["dataset_files"] is None


# ═══════════════════════════════════════════════════════════════
# 9. A17 取消：容器内 SIGINT 必须真正发出，失败不得静默当成功
# ═══════════════════════════════════════════════════════════════

def test_send_interrupt_uses_shell_builtin_kill_and_checks_returncode():
    """docker exec 不走 shell builtin：必须用 sh -c 'kill -INT 1' 并校验返回码。"""
    session = KernelSession(1, "dai-kernel-rec-1", {"ip": "127.0.0.1"})
    calls = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return MagicMock(returncode=0, stdout="", stderr="")

    with patch('app.services.kernel_manager.subprocess.run', side_effect=fake_run):
        assert KernelManager._send_interrupt(session) is True

    assert calls[0][:4] == ["docker", "exec", "dai-kernel-rec-1", "sh"]
    assert calls[0][4:] == ["-c", "kill -INT 1"]


def test_send_interrupt_falls_back_to_python_when_kill_binary_missing():
    session = KernelSession(2, "dai-kernel-rec-2", {"ip": "127.0.0.1"})
    calls = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if len(command) > 3 and command[3] == "sh":
            return MagicMock(returncode=127, stdout="", stderr="kill: not found")
        return MagicMock(returncode=0, stdout="")

    with patch('app.services.kernel_manager.subprocess.run', side_effect=fake_run):
        assert KernelManager._send_interrupt(session) is True

    assert len(calls) == 2 and calls[1][3] == "python"
    assert "os.kill(1, signal.SIGINT)" in calls[1][-1]


def test_send_interrupt_failure_is_reported_not_swallowed():
    session = KernelSession(3, "dai-kernel-rec-3", {"ip": "127.0.0.1"})

    with patch('app.services.kernel_manager.subprocess.run',
               return_value=MagicMock(returncode=127, stdout="", stderr="missing")), \
         patch('app.services.kernel_manager.logger') as logger:
        assert KernelManager._send_interrupt(session) is False
    logger.warning.assert_called_once()


def test_execute_reports_cancel_unconfirmed_when_interrupt_cannot_be_sent():
    """取消信号发不出去时：不得静默当取消成功，也不得等到执行 deadline。"""
    km, _session = _live_session(1)
    proc = HangingProcess(partial_stdout='{"outputs":[]}')
    event = threading.Event()
    timer = threading.Timer(0.3, event.set)
    timer.start()

    with patch('redis.from_url'), \
         patch('subprocess.run', side_effect=_docker_run()), \
         patch('app.services.kernel_manager.subprocess.Popen', return_value=proc), \
         patch.object(km, "_send_interrupt", return_value=False) as send:
        result = km.execute(1, "while True: pass", timeout_seconds=120,
                            interrupt_event=event)
    timer.cancel()

    send.assert_called_once()
    assert result["outcome"] == "cancelled"
    assert result["error_code"] == "CANCEL_UNCONFIRMED"
    assert "无法确认内核已停止" in result["message"]
