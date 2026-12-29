"""GPU 持久内核准入、排他租约、续租、接管与释放（fake settings 单测）。

GPU 实机不可用：这里用 fake settings + 假 Docker/Redis 覆盖租约逻辑；实机验证
条件见交付报告（DAI_LAB_GPU_ENABLED / DAI_LAB_GPU_DEVICES / 带 CUDA 的已验证镜像）。

同时覆盖 Notebook 数据集只读 ``/course`` 挂载：清单校验、sha256 完整性、路径
冲突与 ``/work`` 可写产物目录。
"""
from __future__ import annotations

import hashlib
import io
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import func, select

from app.models.lab import LabResourceLease
from app.services import kernel_queue, lab_runtime
from app.services.kernel_manager import KernelManager, KernelSession
from app.services.lab_resources import (
    release_resources,
    reserve_resources,
    resource_key,
    touch_resources,
)


@pytest.fixture()
def gpu_settings(test_settings):
    return test_settings.model_copy(update={
        "lab_gpu_enabled": True,
        "lab_gpu_devices": "0,1",
        "lab_total_cpus": 4.0,
        "lab_total_memory_mb": 4096,
        "lab_interactive_reserved_memory_mb": 1024,
        "lab_max_kernels": 4,
        "lab_training_concurrency": 2,
        "lab_lease_seconds": 120,
    })


class FakeRedis:
    """kernel_manager 只用到 get/setex/delete/eval/pipeline 的 Redis 替身。"""

    def __init__(self):
        self.values = {}
        self.expires = {}
        self.eval_result = 1

    def get(self, key):
        return self.values.get(key)

    def setex(self, key, ttl, value):
        self.values[key] = value
        self.expires[key] = ttl
        return True

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        self.expires[key] = ex
        return True

    def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)
        return 1

    def eval(self, script, numkeys, key, *args):
        return self.eval_result

    def pipeline(self):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, client):
        self.client = client

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def watch(self, _key):
        return None

    def get(self, key):
        return self.client.values.get(key)

    def multi(self):
        return None

    def set(self, key, value, ex=None):
        self.client.set(key, value, ex=ex)

    def execute(self):
        return None


def _docker_run_stub(*, on_argv=None):
    """docker CLI 替身：容器创建/探测/检查/删除成功并保留标签。"""
    state = {"containers": {}, "order": []}

    def run(args, **kwargs):
        argv = list(args)
        if on_argv is not None:
            on_argv(argv)
        if len(argv) > 1 and argv[1] == "ps":
            label_filter = any(str(item) == "label=dai.record_id" for item in argv)
            if label_filter:
                stdout = "\n".join(name for name in state["order"] if name in state["containers"])
                stdout = stdout + ("\n" if stdout else "")
            else:
                stdout = "container-id\n"
            return MagicMock(returncode=0, stdout=stdout, stderr="")
        if len(argv) > 1 and argv[1] == "run":
            name = argv[argv.index("--name") + 1]
            labels = {}
            for index, token in enumerate(argv):
                if token in {"-l", "--label"} and index + 1 < len(argv):
                    key, value = argv[index + 1].split("=", 1)
                    labels[key] = value
            state["containers"][name] = labels
            if name not in state["order"]:
                state["order"].append(name)
            return MagicMock(returncode=0, stdout="container-id\n", stderr="")
        if len(argv) > 1 and argv[1] == "inspect":
            ref = argv[-1]
            names = [ref] if ref in state["containers"] else [
                name for name in state["order"] if name.startswith(ref)
            ]
            if names:
                name = names[0]
                payload = {
                    "Id": "container-id",
                    "Name": "/" + name,
                    "Config": {"Labels": state["containers"][name]},
                    "State": {"Running": True, "StartedAt": "2026-01-01T00:00:00Z"},
                }
                return MagicMock(returncode=0, stdout=json.dumps(payload), stderr="")
            return MagicMock(returncode=1, stdout="", stderr="No such container")
        if len(argv) > 1 and argv[1] == "rm":
            target = argv[-1]
            state["containers"].pop(target, None)
            if target in state["order"]:
                state["order"].remove(target)
            return MagicMock(returncode=0, stdout="", stderr="")
        if len(argv) > 1 and argv[1] == "exec":
            return MagicMock(returncode=0, stdout="", stderr="")
        return MagicMock(returncode=0, stdout="", stderr="")
    return run


def _make_gpu_session(km, settings, db_session_factory, monkeypatch, *, record_id=1):
    fake_redis = FakeRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)
    argv_seen: list[list[str]] = []
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run",
                        _docker_run_stub(on_argv=argv_seen.append))
    monkeypatch.setattr(km, "_generate_conn_file",
                        lambda rid: ("/tmp/conn.json",
                                     {"shell_port": 1, "iopub_port": 2, "stdin_port": 3,
                                      "control_port": 4, "hb_port": 5, "ip": "0.0.0.0"}))
    monkeypatch.setattr("os.makedirs", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda *a, **k: None)
    session = km.create_session(record_id, "", device="gpu", memory_mb=512, cpus=1.0,
                                resource_factory=db_session_factory)
    return session, argv_seen, fake_redis


# ═══════════════════════════════════════════════════════════════
# 1. 资源准入：kernel + gpu 租约（删除旧的硬拒绝）
# ═══════════════════════════════════════════════════════════════

def test_gpu_kernel_lease_is_exclusive_renewable_and_released(db_session_factory,
                                                              gpu_settings):
    with db_session_factory() as db:
        first = reserve_resources(db, key="kernel:1", token="t1", kind="kernel",
                                  cpus=1.0, memory_mb=512, settings=gpu_settings,
                                  device="gpu")
        assert first is not None and first.gpu in {"0", "1"}
        second = reserve_resources(db, key="kernel:2", token="t2", kind="kernel",
                                   cpus=1.0, memory_mb=512, settings=gpu_settings,
                                   device="gpu")
        assert second is not None and second.gpu != first.gpu
        # 设备全部占用 → 第三个内核排队（返回 None），不会复用别人的 GPU
        third = reserve_resources(db, key="kernel:3", token="t3", kind="kernel",
                                  cpus=1.0, memory_mb=512, settings=gpu_settings,
                                  device="gpu")
        assert third is None
        # 同一 key/token 的接管幂等：仍返回同一设备
        again = reserve_resources(db, key="kernel:1", token="t1", kind="kernel",
                                  cpus=1.0, memory_mb=512, settings=gpu_settings,
                                  device="gpu")
        assert again is not None and again.gpu == first.gpu
        db.commit()

        # 续租：过期时间被推后（GPU 在整个内核存活期占用）
        lease = db.get(LabResourceLease, resource_key("kernel:1", gpu_settings))
        stale = db.scalar(select(func.now())) - timedelta(seconds=5)
        lease.expires_at = stale
        db.commit()
        assert touch_resources(db, "kernel:1", "t1", gpu_settings) is True
        db.commit()
        refreshed = db.get(LabResourceLease, resource_key("kernel:1", gpu_settings),
                           populate_existing=True)
        assert refreshed.expires_at > stale

        # 显式释放后设备可再次分配
        release_resources(db, "kernel:1", "t1")
        db.commit()
        replacement = reserve_resources(db, key="kernel:3", token="t3", kind="kernel",
                                        cpus=1.0, memory_mb=512, settings=gpu_settings,
                                        device="gpu")
        assert replacement is not None and replacement.gpu == first.gpu


def test_gpu_kernel_lease_requires_enabled_gpu_config(db_session_factory, test_settings):
    disabled = test_settings.model_copy(update={"lab_gpu_enabled": False,
                                                "lab_gpu_devices": ""})
    with db_session_factory() as db:
        with pytest.raises(ValueError):
            reserve_resources(db, key="kernel:1", token="t1", kind="kernel", cpus=1.0,
                              memory_mb=512, settings=disabled, device="gpu")
    no_devices = test_settings.model_copy(update={"lab_gpu_enabled": True,
                                                  "lab_gpu_devices": ""})
    with db_session_factory() as db:
        with pytest.raises(ValueError):
            reserve_resources(db, key="kernel:2", token="t2", kind="kernel", cpus=1.0,
                              memory_mb=512, settings=no_devices, device="gpu")


def test_checker_quota_survives_full_interactive_kernel_capacity(db_session_factory,
                                                                 test_settings):
    """A29：多个内核占满交互额度后，独立检查器仍有可用配额。"""
    settings = test_settings.model_copy(update={
        "lab_gpu_enabled": True, "lab_gpu_devices": "0,1",
        "lab_total_cpus": 4.0, "lab_total_memory_mb": 2048,
        "lab_interactive_reserved_memory_mb": 1024, "lab_max_kernels": 2,
        "lab_training_concurrency": 1,
    })
    with db_session_factory() as db:
        for index in (1, 2):
            assert reserve_resources(db, key=f"kernel:{index}", token=f"t{index}",
                                     kind="kernel", cpus=1.0, memory_mb=512,
                                     settings=settings, device="gpu") is not None
        db.commit()
        # GPU 已满 → 第三个内核排队
        assert reserve_resources(db, key="kernel:3", token="t3", kind="kernel",
                                 cpus=1.0, memory_mb=512, settings=settings,
                                 device="gpu") is None
        # 检查器（validation）不占后台训练池：仍有额度完成过关检查
        checker = reserve_resources(db, key="check:1", token="c1", kind="validation",
                                    cpus=1.0, memory_mb=256, settings=settings,
                                    device="cpu")
        assert checker is not None


# ═══════════════════════════════════════════════════════════════
# 2. 持久内核创建：GPU 设备独占 + Docker 参数 + 租约落库
# ═══════════════════════════════════════════════════════════════

def test_gpu_kernel_session_uses_exclusive_device_and_labels(db_session_factory,
                                                             gpu_settings, monkeypatch):
    km = KernelManager(gpu_settings)
    session, argv_seen, _fake_redis = _make_gpu_session(
        km, gpu_settings, db_session_factory, monkeypatch)

    run_argv = next(argv for argv in argv_seen if len(argv) > 1 and argv[1] == "run")
    pairs = [run_argv[i:i + 2] for i in range(len(run_argv) - 1)]
    assert ["--gpus", f"device={session.gpu}"] in pairs
    assert f"dai.device=gpu" in run_argv
    assert "DAI_KERNEL_CONTAINER=1" in run_argv
    assert session.device == "gpu" and session.gpu in {"0", "1"}
    assert session.kernel_generation >= 1

    with db_session_factory() as db:
        lease = db.get(LabResourceLease, resource_key("kernel:1", gpu_settings))
        assert lease is not None
        assert lease.kind == "kernel" and lease.gpu == session.gpu
        assert lease.token == session.resource_token

    # 释放：destroy 先确认容器停止，再删除租约（GPU 可被下一个内核使用）
    with patch("app.services.kernel_manager.subprocess.run",
               _docker_run_stub()):
        km.destroy(1)
    with db_session_factory() as db:
        assert db.get(LabResourceLease, resource_key("kernel:1", gpu_settings)) is None


def test_cpu_kernel_session_has_no_gpu_args_and_cpu_lease(db_session_factory,
                                                          test_settings, monkeypatch):
    km = KernelManager(test_settings)
    fake_redis = FakeRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)
    argv_seen: list[list[str]] = []
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run",
                        _docker_run_stub(on_argv=argv_seen.append))
    monkeypatch.setattr(km, "_generate_conn_file",
                        lambda rid: ("/tmp/conn.json",
                                     {"shell_port": 1, "iopub_port": 2, "stdin_port": 3,
                                      "control_port": 4, "hb_port": 5, "ip": "0.0.0.0"}))
    monkeypatch.setattr("os.makedirs", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda *a, **k: None)

    session = km.create_session(1, "", memory_mb=512, cpus=1.0,
                                resource_factory=db_session_factory)
    run_argv = next(argv for argv in argv_seen if len(argv) > 1 and argv[1] == "run")
    assert "--gpus" not in run_argv
    assert session.device == "cpu" and session.gpu is None
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, resource_key("kernel:1", test_settings))
        assert lease is not None and lease.gpu is None
    with patch("app.services.kernel_manager.subprocess.run", _docker_run_stub()):
        km.destroy(1)


def test_gpu_lease_keeper_renews_while_kernel_is_alive(db_session_factory,
                                                       gpu_settings, monkeypatch):
    km = KernelManager(gpu_settings)
    session, _argv, _redis = _make_gpu_session(
        km, gpu_settings, db_session_factory, monkeypatch)
    assert 1 in km._lease_keeper_threads, "GPU 内核必须启动租约续租线程"

    # 模拟租约即将过期 → 续租线程使用的方法把 expirce 推后
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, resource_key("kernel:1", gpu_settings))
        lease.expires_at = db.scalar(select(func.now())) - timedelta(seconds=1)
        db.commit()
    assert km._renew_session_lease(1) is True
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, resource_key("kernel:1", gpu_settings),
                       populate_existing=True)
        assert lease.expires_at > db.scalar(select(func.now()))

    with patch("app.services.kernel_manager.subprocess.run", _docker_run_stub()):
        km.destroy(1)
    assert 1 not in km._lease_keeper_threads
    assert 1 not in km._lease_keeper_stops


def test_cpu_session_does_not_start_lease_keeper(db_session_factory, test_settings,
                                                 monkeypatch):
    km = KernelManager(test_settings)
    fake_redis = FakeRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run",
                        _docker_run_stub())
    monkeypatch.setattr(km, "_generate_conn_file",
                        lambda rid: ("/tmp/conn.json", {"ip": "127.0.0.1"}))
    monkeypatch.setattr("os.makedirs", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda *a, **k: None)
    km.create_session(1, "", memory_mb=512, cpus=1.0,
                      resource_factory=db_session_factory)
    assert km._lease_keeper_threads == {}
    with patch("app.services.kernel_manager.subprocess.run", _docker_run_stub()):
        km.destroy(1)


# ═══════════════════════════════════════════════════════════════
# 3. 接管核对：记录 / 镜像 / 节点 / 设备 / 租约
# ═══════════════════════════════════════════════════════════════

def test_recovered_container_device_and_lease_are_verified(gpu_settings,
                                                           db_session_factory,
                                                           test_settings):
    km = KernelManager(gpu_settings)
    assert km._recoverable_device(1, "gpu", "0") is True
    assert km._recoverable_device(1, "gpu", None) is False
    assert km._recoverable_device(1, "gpu", "9") is False
    assert km._recoverable_device(1, "cpu", None) is True
    assert km._recoverable_device(1, "tpu", None) is False
    disabled = KernelManager(test_settings.model_copy(update={"lab_gpu_enabled": False}))
    assert disabled._recoverable_device(1, "gpu", "0") is False

    with db_session_factory() as db:
        reserve_resources(db, key="kernel:9", token="lease-token", kind="kernel",
                          cpus=1.0, memory_mb=512, settings=gpu_settings, device="cpu")
        db.commit()
    assert km._verify_recovered_lease(9, "lease-token", db_session_factory) is True
    assert km._verify_recovered_lease(9, "other-token", db_session_factory) is False
    assert km._verify_recovered_lease(9, None, db_session_factory) is False
    assert km._verify_recovered_lease(10, "lease-token", db_session_factory) is False
    # 无数据库上下文（教师预览/旧调用点）不做租约核对
    assert km._verify_recovered_lease(9, None, None) is True


def test_device_change_forces_kernel_rebuild(gpu_settings, monkeypatch):
    km = KernelManager(gpu_settings)
    km._sessions[1] = KernelSession(1, "dai-kernel-rec-1", {"ip": "127.0.0.1"},
                                    device="cpu")
    fake_redis = FakeRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run",
                        _docker_run_stub())
    rebuilt = KernelSession(1, "dai-kernel-rec-1", {"ip": "127.0.0.1"}, device="gpu",
                            gpu="0")
    with patch.object(km, "destroy") as destroy, \
            patch.object(km, "create_session", return_value=rebuilt) as create:
        session = km.get_or_create_session(1, "", device="gpu")

    destroy.assert_called_once_with(1)
    assert create.call_args.kwargs["device"] == "gpu"
    assert session is rebuilt


# ═══════════════════════════════════════════════════════════════
# 4. Notebook 数据集只读 /course + 可写 /work
# ═══════════════════════════════════════════════════════════════

class FakeDatasetStorage:
    def __init__(self, objects):
        self.objects = objects
        self.read_areas = []

    def open_read(self, area, key, **kwargs):
        self.read_areas.append(area)
        return io.BytesIO(self.objects[key])


def _runtime_settings(tmp_path, *, expanded=1024):
    return SimpleNamespace(lab_expanded_max_bytes=expanded, lab_work_path=tmp_path)


def test_materialize_dataset_files_is_read_only_and_digest_checked(tmp_path):
    payload = b"sepal_length,sepal_width\n5.1,3.5\n"
    digest = hashlib.sha256(payload).hexdigest()
    storage = FakeDatasetStorage({"datasets/notebook/iris.csv": payload})
    destination = tmp_path / "course"

    lab_runtime.materialize_dataset_files(
        [("iris.csv", "datasets/notebook/iris.csv", digest), ("sub/notes.txt", "datasets/notebook/notes.txt", "")],
        destination, settings=_runtime_settings(tmp_path),
        storage=FakeDatasetStorage({
            "datasets/notebook/iris.csv": payload,
            "datasets/notebook/notes.txt": b"hello",
        }))
    target = destination / "iris.csv"
    assert target.read_bytes() == payload
    assert (target.stat().st_mode & 0o777) == 0o444
    assert (destination / "sub").is_dir()
    assert (destination / "sub" / "notes.txt").read_bytes() == b"hello"


def test_materialize_dataset_files_rejects_unsafe_or_inconsistent_manifests(tmp_path):
    payload = b"data"
    digest = hashlib.sha256(payload).hexdigest()
    storage = FakeDatasetStorage({"k": payload})
    settings = _runtime_settings(tmp_path)

    for files, code in (
        ([("../escape.csv", "k", digest)], "INVALID_DATASET_MANIFEST"),
        ([("/abs.csv", "k", digest)], "INVALID_DATASET_MANIFEST"),
        ([("same.csv", "k", digest), ("same.csv", "k", digest)], "INVALID_DATASET_MANIFEST"),
        ([("iris.csv", "k", "0" * 64)], "DATASET_INTEGRITY"),
        ([("iris.csv", "k", digest)], "DATASET_LIMIT"),
    ):
        with pytest.raises(lab_runtime.RuntimeFailure) as exc_info:
            lab_runtime.materialize_dataset_files(
                files, tmp_path / f"bad-{code}-{files[0][0].count('..')}",
                settings=_runtime_settings(tmp_path, expanded=2 if code == "DATASET_LIMIT" else 1024),
                storage=storage)
        assert exc_info.value.code == code


def test_prepare_notebook_course_caches_and_detects_asset_conflicts(tmp_path):
    payload = b"iris"
    digest = hashlib.sha256(payload).hexdigest()
    files = [("iris.csv", "datasets/notebook/iris.csv", digest)]
    settings = _runtime_settings(tmp_path)
    storage = FakeDatasetStorage({"datasets/notebook/iris.csv": payload})

    first = lab_runtime.prepare_notebook_course(files, settings=settings, storage=storage)
    second = lab_runtime.prepare_notebook_course(files, settings=settings, storage=storage)
    assert first == second, "同一数据集清单必须复用只读 /course 缓存目录"
    assert (first / "iris.csv").read_bytes() == payload

    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "iris.csv").write_text("conflict", encoding="utf-8")
    with pytest.raises(lab_runtime.RuntimeFailure) as exc_info:
        lab_runtime.prepare_notebook_course(files, settings=settings, assets_dir=assets,
                                            storage=storage)
    assert exc_info.value.code == "DATASET_PATH_CONFLICT"


def test_execute_training_mounts_dataset_course_readonly_and_work_writable(tmp_path,
                                                                          monkeypatch):
    payload = b"iris"
    digest = hashlib.sha256(payload).hexdigest()
    settings = _runtime_settings(tmp_path)
    captured = {}

    def fake_execute(**kwargs):
        captured.update(kwargs)
        return lab_runtime.RuntimeResult(exit_code=0, logs="", elapsed_seconds=0.1,
                                         output_dir=kwargs["output_dir"],
                                         program_elapsed_seconds=0.1)

    monkeypatch.setattr(lab_runtime, "_execute", fake_execute)
    monkeypatch.setattr(
        "app.storage.service.StorageService.from_settings",
        classmethod(lambda _cls, _settings: FakeDatasetStorage({"k": payload})))
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    lab_runtime.execute_training(
        run_id=1, lease_token="a" * 16, image_ref="sha256:" + "b" * 64, cells=[],
        course_dir="", work_dir=work_dir, resources={"cpus": 1, "memory_mb": 256},
        settings=settings, dataset_files=[("iris.csv", "k", digest)])

    mounts = captured["mounts"]
    course_targets = [target for _source, target in mounts if target == "/course"]
    assert course_targets == ["/course"], "数据集必须挂载到只读 /course"
    assert captured["output_mount"] == "/work", "学生产物写入可写 /work"
    course_source = dict((target, source) for source, target in mounts)["/course"]
    assert (course_source / "iris.csv").read_bytes() == payload


def test_kernel_container_mounts_dataset_course_readonly(tmp_path, test_settings,
                                                         db_session_factory, monkeypatch):
    """持久内核容器创建时一次性挂载只读 /course，/work 保持可写；同清单复用。"""
    payload = b"iris"
    digest = hashlib.sha256(payload).hexdigest()
    settings = test_settings.model_copy(update={"judge_work_dir": str(tmp_path)})
    monkeypatch.setattr(
        "app.storage.service.StorageService.from_settings",
        classmethod(lambda _cls, _settings: FakeDatasetStorage({"k": payload})))

    km = KernelManager(settings)
    fake_redis = FakeRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)
    argv_seen: list[list[str]] = []
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run",
                        _docker_run_stub(on_argv=argv_seen.append))
    monkeypatch.setattr(km, "_generate_conn_file",
                        lambda rid: ("/tmp/conn.json", {"ip": "127.0.0.1"}))
    monkeypatch.setattr("os.makedirs", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda *a, **k: None)

    files = [("iris.csv", "k", digest)]
    session = km.create_session(1, "", memory_mb=512, cpus=1.0,
                                resource_factory=db_session_factory,
                                dataset_files=files)
    run_calls = [argv for argv in argv_seen if len(argv) > 1 and argv[1] == "run"]
    assert len(run_calls) == 1
    argv = run_calls[0]
    assert any(str(item).endswith(":/course:ro") for item in argv), "数据集必须只读挂载 /course"
    assert any(str(item).endswith(":/work:rw") for item in argv), "学生写 /work"
    assert session.dataset_dir and session.dataset_digest
    assert (plain_course := lab_runtime.Path(session.dataset_dir) / "iris.csv").read_bytes() == payload

    # 同一清单再次确保内核：复用现有 session，不重建容器
    again = km.get_or_create_session(1, "", resource_factory=db_session_factory,
                                     dataset_files=files)
    assert again is session
    assert len([argv for argv in argv_seen if len(argv) > 1 and argv[1] == "run"]) == 1

    with patch("app.services.kernel_manager.subprocess.run", _docker_run_stub()):
        km.destroy(1)


def test_course_workspace_keeps_notebook_dataset_raw_files(tmp_path, monkeypatch):
    """Notebook 数据集不参与 train/validation 物化；原始文件由 /course 清单挂载。"""
    from app.services import lab_workspace

    notebook = SimpleNamespace(id=7, status="ready", task_type="notebook",
                               sha256="s" * 64)
    db = MagicMock()
    db.get.return_value = notebook
    db.scalar.return_value = 0
    settings = SimpleNamespace(lab_work_path=tmp_path, lab_min_free_disk_mb=0,
                               lab_file_max_bytes=1024)
    monkeypatch.setattr(lab_workspace, "StorageService",
                        SimpleNamespace(from_settings=lambda _settings: MagicMock()))
    monkeypatch.setattr(lab_workspace, "StudioAssetManifestService",
                        lambda _storage: SimpleNamespace(
                            version_assets=lambda *_a, **_k: (None, [])))
    monkeypatch.setattr(lab_workspace, "materialize_dataset",
                        lambda *_a, **_k: pytest.fail(
                            "Notebook 数据集不得走 train/validation 物化"))

    version = SimpleNamespace(id=1, sha256="v" * 64, assets_dir="")
    destination = lab_workspace.prepare_course_workspace(
        db, settings, version=version, dataset_id=7)
    assert destination.is_dir()


def test_notebook_dataset_files_ignores_non_notebook_datasets():
    """模型类数据集继续走 train/validation 物化，不按原始文件清单挂载。"""
    from app.services import lab_workspace

    db = MagicMock()
    db.get.return_value = SimpleNamespace(task_type="tabular_regression", status="ready")
    assert lab_workspace._notebook_dataset_files(db, {"dataset_id": 5}) is None
    db.get.return_value = None
    assert lab_workspace._notebook_dataset_files(db, {"dataset_id": 6}) is None
    assert lab_workspace._notebook_dataset_files(db, {}) is None
