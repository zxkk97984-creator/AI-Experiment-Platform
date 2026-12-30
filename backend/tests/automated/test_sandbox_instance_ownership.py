"""03.3 dynamic sandbox ownership: cross-instance isolation and lifecycle."""
from __future__ import annotations

import json
import re
import socket
import subprocess
import uuid
from dataclasses import dataclass, replace
from types import SimpleNamespace

import fakeredis
import pytest

from app.services import lab_runtime
from app.services import sandbox_ownership as sandbox
from app.services.kernel_manager import KernelManager, KernelSession
from app.services.lab_resources import reserve_resources
from app.models.lab import LabResourceLease
from app.worker import judge_worker

IMAGE = "sha256:" + "a" * 64


@dataclass
class _FakeContainer:
    container_id: str
    name: str
    labels: dict[str, str]
    running: bool = True
    started_at: str = "2026-06-01T00:00:00Z"


class FakeDocker:
    """Small stateful Docker CLI simulator that enforces object types/labels."""

    def __init__(self):
        self.containers: dict[str, _FakeContainer] = {}
        self.by_name: dict[str, str] = {}
        self.volumes: dict[str, dict[str, str]] = {}
        self.calls: list[list[str]] = []
        self._next = 0

    def add_container(self, name, labels, *, running=True, started_at="2026-06-01T00:00:00Z"):
        self._next += 1
        cid = f"cid-{self._next}"
        record = _FakeContainer(cid, name, dict(labels), running, started_at)
        self.containers[cid] = record
        self.by_name[name] = cid
        return cid

    def add_volume(self, name, labels):
        self.volumes[name] = dict(labels)
        return name

    def _find(self, ref):
        ref = str(ref).lstrip("/")
        if ref in self.containers:
            return self.containers[ref]
        cid = self.by_name.get(ref)
        return self.containers.get(cid) if cid else None

    def __call__(self, args, **kwargs):
        argv = list(args)
        assert argv and argv[0] == "docker", argv
        self.calls.append(argv)
        handlers = {
            "run": self._run,
            "ps": self._ps,
            "inspect": self._inspect,
            "rm": self._rm,
            "exec": self._exec,
            "pause": lambda _argv: subprocess.CompletedProcess(_argv, 0, "", ""),
            "volume": self._volume,
        }
        handler = handlers.get(argv[1])
        if handler is None:
            return subprocess.CompletedProcess(argv, 0, "", "")
        return handler(argv)

    def _run(self, argv):
        name = argv[argv.index("--name") + 1]
        if name in self.by_name:
            return subprocess.CompletedProcess(
                argv, 1, "", f'Conflict. The container name "/{name}" is already in use'
            )
        labels = {}
        for index, token in enumerate(argv):
            if token in {"--label", "-l"} and index + 1 < len(argv):
                key, value = argv[index + 1].split("=", 1)
                labels[key] = value
        cid = self.add_container(name, labels)
        return subprocess.CompletedProcess(argv, 0, cid + "\n", "")

    def _ps(self, argv):
        all_states = any(token in {"-a", "-aq", "-qa"} for token in argv[2:])
        filters = []
        index = 2
        while index < len(argv):
            if argv[index] in {"--filter", "-f"} and index + 1 < len(argv):
                filters.append(argv[index + 1])
                index += 2
            else:
                index += 1
        matched = []
        for record in self.containers.values():
            if not all_states and not record.running:
                continue
            ok = True
            for item in filters:
                if item.startswith("label="):
                    expr = item[len("label="):]
                    if "=" in expr:
                        key, value = expr.split("=", 1)
                        ok = ok and record.labels.get(key) == value
                    else:
                        ok = ok and expr in record.labels
                elif item.startswith("name="):
                    pattern = item[len("name="):]
                    ok = ok and re.search(pattern, "/" + record.name) is not None
                if not ok:
                    break
            if ok:
                matched.append(record.container_id)
        stdout = "\n".join(matched)
        if stdout:
            stdout += "\n"
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def _inspect(self, argv):
        target = argv[-1]
        record = self._find(target)
        if record is None:
            return subprocess.CompletedProcess(argv, 1, "", f"No such container: {target}")
        fmt = ""
        if "--format" in argv:
            fmt = argv[argv.index("--format") + 1]
        elif "-f" in argv:
            fmt = argv[argv.index("-f") + 1]
        payload = {
            "Id": record.container_id,
            "Name": "/" + record.name,
            "Config": {"Labels": record.labels},
            "State": {"Running": record.running, "StartedAt": record.started_at},
        }
        if fmt == "{{json .}}":
            return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")
        if fmt == "{{.State.Running}}":
            return subprocess.CompletedProcess(argv, 0, "true" if record.running else "false", "")
        if fmt == "{{.Name}}":
            return subprocess.CompletedProcess(argv, 0, "/" + record.name, "")
        if "dai." in fmt:
            match = re.search(r'dai\.[a-z_]+', fmt)
            key = match.group(0) if match else ""
            return subprocess.CompletedProcess(argv, 0, record.labels.get(key, ""), "")
        return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")

    def _rm(self, argv):
        target = argv[-1]
        record = self._find(target)
        if record is None:
            return subprocess.CompletedProcess(argv, 1, "", f"No such container: {target}")
        self.containers.pop(record.container_id, None)
        self.by_name.pop(record.name, None)
        return subprocess.CompletedProcess(argv, 0, record.name + "\n", "")

    def _exec(self, argv):
        rest = argv[2:]
        target = next((token for token in rest if self._find(token) is not None), None)
        if target is None:
            return subprocess.CompletedProcess(argv, 1, "", "No such container")
        if "cat" in rest and "/tmp/conn.json" in rest:
            return subprocess.CompletedProcess(
                argv, 0, json.dumps({"shell_port": 1, "ip": "127.0.0.1"}), ""
            )
        if any("kill" in str(token) for token in rest):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if "test" in rest:
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, '{"outputs":[]}', "")

    def _volume(self, argv):
        sub = argv[2]
        if sub == "inspect":
            name = argv[-1]
            if name not in self.volumes:
                return subprocess.CompletedProcess(argv, 1, "", "no such volume")
            payload = {"Name": name, "Driver": "local", "Labels": self.volumes[name]}
            return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")
        if sub == "create":
            labels = {}
            for index, token in enumerate(argv):
                if token == "--label" and index + 1 < len(argv):
                    key, value = argv[index + 1].split("=", 1)
                    labels[key] = value
            name = argv[-1]
            if name not in self.volumes:
                self.volumes[name] = labels
            return subprocess.CompletedProcess(argv, 0, name + "\n", "")
        if sub == "rm":
            name = argv[-1]
            if name not in self.volumes:
                return subprocess.CompletedProcess(argv, 1, "", "no such volume")
            del self.volumes[name]
            return subprocess.CompletedProcess(argv, 0, name + "\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")


def _install_redis(monkeypatch):
    clients: dict[str, fakeredis.FakeStrictRedis] = {}

    def from_url(url, **kwargs):
        if url not in clients:
            clients[url] = fakeredis.FakeStrictRedis(decode_responses=True)
        return clients[url]

    monkeypatch.setattr("redis.from_url", from_url)
    return clients


def _settings(test_settings, tmp_path, instance_id, *, work_dir=None):
    return test_settings.model_copy(update={
        "instance_id": instance_id,
        "environment": "development",
        "judge_work_dir": str(work_dir or (tmp_path / "judge-work")),
        "judge_host_work_dir": "",
        "redis_url": f"redis://{instance_id}",
        "lab_min_free_disk_mb": 64,
    })


def _install_kernel_docker(monkeypatch, docker):
    import app.services.kernel_manager as kernel_manager
    monkeypatch.setattr(kernel_manager.subprocess, "run", docker)
    monkeypatch.setattr(kernel_manager.time, "sleep", lambda *_: None)
    monkeypatch.setattr(
        "app.services.lab_node.require_interactive_node", lambda _settings: None
    )


def _kernel_labels(settings, manager, record_id, generation=1, **extra):
    return {
        sandbox.LABEL_RECORD_ID: str(record_id),
        sandbox.LABEL_INSTANCE: sandbox.instance_id(settings),
        sandbox.LABEL_TASK_TYPE: sandbox.TASK_KERNEL,
        sandbox.LABEL_EXECUTION_ID: f"kernel-{record_id}-{generation}",
        sandbox.LABEL_GENERATION: str(generation),
        sandbox.LABEL_NODE_ID: manager._node_identity(),
        "dai.device": "cpu",
        "dai.memory_mb": "256",
        "dai.cpus": "1",
        **extra,
    }


def test_kernel_names_paths_labels_are_instance_scoped(test_settings, tmp_path, monkeypatch):
    settings_a = _settings(test_settings, tmp_path, "inst-a")
    settings_b = _settings(test_settings, tmp_path, "inst-b")
    km_a, km_b = KernelManager(settings_a), KernelManager(settings_b)
    assert km_a._make_container_name(5) != km_b._make_container_name(5)
    assert km_a._make_container_name(5).startswith("dai-kernel-")
    assert km_a._make_container_name(5) != sandbox.legacy_kernel_container_name(5)

    path_a, _ = km_a._generate_conn_file(5)
    path_b, _ = km_b._generate_conn_file(5)
    assert path_a != path_b
    assert sandbox.instance_scope(settings_a) in path_a
    assert sandbox.instance_scope(settings_b) in path_b

    docker = FakeDocker()
    _install_redis(monkeypatch)
    _install_kernel_docker(monkeypatch, docker)
    session_a = km_a.create_session(5, memory_mb=256, cpus=1.0)
    session_b = km_b.create_session(5, memory_mb=256, cpus=1.0)
    assert session_a.container_name != session_b.container_name
    run_a = next(argv for argv in docker.calls if argv[1] == "run")
    run_b = next(argv for argv in reversed(docker.calls) if argv[1] == "run")
    labels_a = docker.containers[docker.by_name[session_a.container_name]].labels
    labels_b = docker.containers[docker.by_name[session_b.container_name]].labels
    assert labels_a[sandbox.LABEL_INSTANCE] == "inst-a"
    assert labels_b[sandbox.LABEL_INSTANCE] == "inst-b"
    assert labels_a[sandbox.LABEL_TASK_TYPE] == sandbox.TASK_KERNEL
    assert labels_a[sandbox.LABEL_EXECUTION_ID] == "kernel-5-1"
    assert labels_a[sandbox.LABEL_NODE_ID]
    run_a_text = " ".join(run_a).replace("\\", "/")
    run_b_text = " ".join(run_b).replace("\\", "/")
    assert f"/workspaces/{sandbox.instance_scope(settings_a)}/student_5" in run_a_text
    assert f"/workspaces/{sandbox.instance_scope(settings_b)}/student_5" in run_b_text
    km_a.destroy(5)
    km_b.destroy(5)
    assert docker.containers == {}


def test_compose_worker_adopts_api_kernel_on_the_same_daemon(
    test_settings, tmp_path, db_session_factory, monkeypatch,
):
    """API admission and the worker have different hostnames but share a daemon."""
    from app.services import lab_node

    settings = _settings(test_settings, tmp_path, "deployment-a").model_copy(
        update={"sandbox_node_source": "docker-daemon", "lab_worker_node_id": ""}
    )
    _install_redis(monkeypatch)
    docker = FakeDocker()
    _install_kernel_docker(monkeypatch, docker)
    monkeypatch.setattr(lab_node, "docker_daemon_id", lambda: "engine-123")
    monkeypatch.setattr(socket, "gethostname", lambda: "api-container")
    api = KernelManager(settings)
    first = api.create_session(7, memory_mb=256, cpus=1.0, resource_factory=db_session_factory)
    original = docker.by_name[first.container_name]

    monkeypatch.setattr(socket, "gethostname", lambda: "kernel-worker-container")
    worker = KernelManager(settings)
    resumed = worker.get_or_create_session(7, memory_mb=256, cpus=1.0,
                                           resource_factory=db_session_factory)
    assert docker.by_name[resumed.container_name] == original
    assert resumed.kernel_generation == first.kernel_generation
    assert resumed.resource_token == first.resource_token
    assert [argv[1] for argv in docker.calls].count("run") == 1
    assert docker.containers[original].labels[sandbox.LABEL_NODE_ID] == "engine-123"
    metadata = sandbox.inspect_container(first.container_name)
    missing = dict(metadata.labels)
    del missing[sandbox.LABEL_NODE_ID]
    assert worker._kernel_ownership_problem(replace(metadata, labels=missing), 7) == "节点身份不匹配"
    # Another daemon is not the same node, even with identical instance settings.
    monkeypatch.setattr(lab_node, "docker_daemon_id", lambda: "engine-456")
    assert worker._kernel_ownership_problem(metadata, 7) == "节点身份不匹配"


def test_compose_node_identity_refuses_unknown_daemon(test_settings, monkeypatch):
    from app.services import lab_node

    settings = test_settings.model_copy(update={"sandbox_node_source": "docker-daemon",
                                                "lab_worker_node_id": ""})

    def unavailable():
        raise RuntimeError("daemon unavailable")

    monkeypatch.setattr(lab_node, "docker_daemon_id", unavailable)
    with pytest.raises(RuntimeError, match="daemon unavailable"):
        KernelManager(settings)._node_identity()
    # An explicitly configured physical node remains authoritative.
    explicit = KernelManager(settings.model_copy(update={"lab_worker_node_id": "node-A"}))
    assert explicit._node_identity() == "node-A"
    for suffix in ("A", "B"):
        node = "shared-prefix-" + "1" * 80 + suffix
        assert sandbox.node_id(settings.model_copy(update={"lab_worker_node_id": node})) == node


def test_kernel_recovery_destroy_isolation_and_legacy_adoption(
    test_settings, tmp_path, monkeypatch
):
    settings_a = _settings(test_settings, tmp_path, "inst-a")
    settings_b = _settings(test_settings, tmp_path, "inst-b")
    clients = _install_redis(monkeypatch)
    docker = FakeDocker()
    _install_kernel_docker(monkeypatch, docker)
    km_a, km_b = KernelManager(settings_a), KernelManager(settings_b)
    session_a = km_a.create_session(
        7, memory_mb=256, cpus=1.0, image_ref=IMAGE, environment_version_id=5,
    )
    session_b = km_b.create_session(
        7, memory_mb=256, cpus=1.0, image_ref=IMAGE, environment_version_id=5,
    )

    # A legacy-name container of the same instance plus an unowned foreign one.
    legacy_labels = _kernel_labels(
        settings_a, km_a, 11, generation=1,
        **{
            sandbox.LABEL_ENVIRONMENT_VERSION: "5",
            sandbox.LABEL_IMAGE_DIGEST: IMAGE,
        },
    )
    legacy_name = sandbox.legacy_kernel_container_name(11)
    docker.add_container(legacy_name, legacy_labels)
    unowned_name = sandbox.legacy_kernel_container_name(12)
    docker.add_container(unowned_name, {
        sandbox.LABEL_RECORD_ID: "12",
        sandbox.LABEL_TASK_TYPE: sandbox.TASK_KERNEL,
        sandbox.LABEL_EXECUTION_ID: "kernel-12-1",
        sandbox.LABEL_GENERATION: "1",
    })

    clients[settings_a.redis_url].flushall()
    clients[settings_b.redis_url].flushall()
    recovered_a = KernelManager(settings_a)
    recovered_b = KernelManager(settings_b)
    recovered_a.recover_from_docker(record_id=7)
    recovered_b.recover_from_docker(record_id=7)
    assert recovered_a._sessions[7].container_name == session_a.container_name
    assert recovered_a._sessions[7].container_name != session_b.container_name
    assert recovered_b._sessions[7].container_name == session_b.container_name
    assert session_a.container_name in docker.by_name
    assert session_b.container_name in docker.by_name

    recovered_a.recover_from_docker(record_id=11)
    assert recovered_a._sessions[11].container_name == legacy_name
    recovered_a.recover_from_docker(record_id=12)
    assert 12 not in recovered_a._sessions
    assert unowned_name in docker.by_name
    assert recovered_a.destroy(11) is None
    assert legacy_name not in docker.by_name

    recovered_a.destroy(7)
    assert session_a.container_name not in docker.by_name
    assert session_b.container_name in docker.by_name
    recovered_b.destroy(7)
    assert session_b.container_name not in docker.by_name
    assert unowned_name in docker.by_name


def test_kernel_refuses_foreign_lease_and_occupied_name(
    test_settings, tmp_path, db_session_factory, monkeypatch
):
    settings_a = _settings(test_settings, tmp_path, "inst-a")
    settings_b = _settings(test_settings, tmp_path, "inst-b")
    _install_redis(monkeypatch)
    docker = FakeDocker()
    _install_kernel_docker(monkeypatch, docker)
    km_a = KernelManager(settings_a)
    with db_session_factory() as db:
        reserve_resources(
            db, key="kernel:9", token="token-a", kind="kernel",
            cpus=1.0, memory_mb=256, settings=settings_a, device="cpu",
        )
        db.commit()
    a_name = km_a._make_container_name(9)
    docker.add_container(a_name, _kernel_labels(
        settings_a, km_a, 9, generation=1,
        **{sandbox.LABEL_RESOURCE_TOKEN: "token-a"},
    ))

    km_b = KernelManager(settings_b)
    km_b.destroy(9, resource_factory=db_session_factory)
    assert a_name in docker.by_name
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, "kernel:9")
        assert lease is not None and lease.token == "token-a"
    with db_session_factory() as db:
        km_b._reap_orphan_db_leases(db, resource_factory=db_session_factory)
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, "kernel:9")
        assert lease is not None and lease.token == "token-a"
    assert a_name in docker.by_name

    # An unowned/foreign container already using B's scoped name blocks launch
    # and must never be removed.
    b_name = km_b._make_container_name(12)
    docker.add_container(b_name, {
        sandbox.LABEL_RECORD_ID: "12",
        sandbox.LABEL_TASK_TYPE: sandbox.TASK_KERNEL,
        sandbox.LABEL_EXECUTION_ID: "kernel-12-1",
        sandbox.LABEL_GENERATION: "1",
    })
    with pytest.raises(RuntimeError, match="启动失败"):
        km_b.create_session(12, memory_mb=256, cpus=1.0)
    assert b_name in docker.by_name


def test_lab_stop_containers_verifies_owner_and_legacy_volume_labels(
    test_settings, tmp_path, monkeypatch
):
    settings_a = _settings(test_settings, tmp_path, "inst-a")
    settings_b = _settings(test_settings, tmp_path, "inst-b")
    docker = FakeDocker()
    monkeypatch.setattr(lab_runtime.subprocess, "run", docker)
    token = str(uuid.uuid4())
    name_a = lab_runtime.container_name(5, token, "train", settings_a)
    name_b = lab_runtime.container_name(5, token, "train", settings_b)
    assert name_a != name_b
    labels_b = sandbox.sandbox_labels(settings_b, task_type="lab", execution_id=name_b)
    docker.add_container(name_b, labels_b)
    docker.add_volume(name_b + "-output", labels_b)
    # A foreign container at the same scoped name / volume must fail closed.
    foreign_name = lab_runtime.container_name(6, token, "train", settings_b)
    docker.add_container(foreign_name, sandbox.sandbox_labels(
        settings_a, task_type="lab", execution_id=foreign_name,
    ))
    docker.add_volume(foreign_name + "-output", sandbox.sandbox_labels(
        settings_a, task_type="lab", execution_id=foreign_name,
    ))
    assert lab_runtime.stop_run_containers(6, token, settings_b) is False
    assert foreign_name in docker.by_name
    assert foreign_name + "-output" in docker.volumes
    assert lab_runtime.stop_run_containers(5, token, settings_b) is True
    assert name_b not in docker.by_name
    assert name_b + "-output" not in docker.volumes

    # Same-instance legacy unscoped container/volume (legacy volume lacked
    # task_type but carried dai.lab=true) are still cleaned safely.
    legacy_name = sandbox.legacy_lab_container_name(8, token, "train")
    legacy_labels = sandbox.sandbox_labels(settings_a, task_type="lab", execution_id=legacy_name)
    docker.add_container(legacy_name, legacy_labels)
    docker.add_volume(legacy_name + "-output", {
        sandbox.LABEL_LAB: "true",
        sandbox.LABEL_INSTANCE: sandbox.instance_id(settings_a),
        sandbox.LABEL_EXECUTION_ID: legacy_name,
    })
    assert lab_runtime.stop_run_containers(8, token, settings_a) is True
    assert legacy_name not in docker.by_name
    assert legacy_name + "-output" not in docker.volumes

    # A foreign instance's unscoped legacy resource is never deleted by B.
    foreign_legacy = sandbox.legacy_lab_container_name(9, token, "train")
    docker.add_container(foreign_legacy, sandbox.sandbox_labels(
        settings_a, task_type="lab", execution_id=foreign_legacy,
    ))
    docker.add_volume(foreign_legacy + "-output", {
        sandbox.LABEL_LAB: "true",
        sandbox.LABEL_INSTANCE: sandbox.instance_id(settings_a),
        sandbox.LABEL_EXECUTION_ID: foreign_legacy,
    })
    assert lab_runtime.stop_run_containers(9, token, settings_b) is False
    assert foreign_legacy in docker.by_name
    assert foreign_legacy + "-output" in docker.volumes


def test_lab_execute_refuses_foreign_volume_and_labels_temp_volume(
    test_settings, tmp_path, monkeypatch
):
    settings_a = _settings(test_settings, tmp_path, "inst-a")
    settings_b = _settings(test_settings, tmp_path, "inst-b")
    docker = FakeDocker()
    monkeypatch.setattr(lab_runtime.subprocess, "run", docker)
    token = str(uuid.uuid4())
    name = lab_runtime.container_name(10, token, "train", settings_a)
    volume_name = name + "-output"
    docker.add_volume(volume_name, sandbox.sandbox_labels(
        settings_b, task_type="lab", execution_id=name,
    ))
    output_dir = tmp_path / "out-for-foreign"
    with pytest.raises(lab_runtime.RuntimeFailure) as raised:
        lab_runtime._execute(
            run_id=10, lease_token=token, phase="train", image_ref=IMAGE,
            mounts=[], command=["unused"], output_mount="/work",
            output_dir=output_dir,
            resources={"disk_mb": 16, "timeout_seconds": 10}, settings=settings_a,
        )
    assert raised.value.code == "SANDBOX_UNAVAILABLE"
    assert volume_name in docker.volumes
    assert name not in docker.by_name

    # Creating a fresh volume writes full ownership labels (instance/node/task/execution).
    output_dir.mkdir(exist_ok=True)
    docker.volumes.clear()
    popen = subprocess.Popen

    # Avoid a real python executable dependency on Windows by returning an
    # immediate pipe process through the real interpreter running this test.
    import sys
    monkeypatch.setattr(subprocess, "Popen", lambda _args, **kwargs: popen(
        [sys.executable, "-c", "print('ok')"], **kwargs
    ))
    monkeypatch.setattr(lab_runtime, "_copy_outputs", lambda *_: None)
    result = lab_runtime._execute(
        run_id=10, lease_token=token, phase="train", image_ref=IMAGE,
        mounts=[], command=["unused"], output_mount="/work",
        output_dir=output_dir,
        resources={"disk_mb": 16, "timeout_seconds": 10}, settings=settings_a,
    )
    assert result.exit_code == 0
    assert volume_name not in docker.volumes
    create_calls = [argv for argv in docker.calls if argv[1:3] == ["volume", "create"]]
    assert create_calls and "dai.task_type=lab" in create_calls[0]
    assert f"dai.instance_id={sandbox.instance_id(settings_a)}" in create_calls[0]
    assert f"dai.node_id={sandbox.node_id(settings_a)}" in create_calls[0]
    assert f"dai.execution_id={name}" in create_calls[0]


def test_judge_container_identity_labels_and_cleanup_ownership(
    test_settings, tmp_path, monkeypatch
):
    settings = _settings(test_settings, tmp_path, "judge-inst")
    labels = judge_worker._sandbox_labels(settings, "dai-judge-x", "judge")
    assert f"dai.instance_id={sandbox.instance_id(settings)}" in labels
    assert f"dai.node_id={sandbox.node_id(settings)}" in labels
    assert "dai.task_type=judge" in labels
    assert "dai.execution_id=dai-judge-x" in labels

    docker = FakeDocker()
    monkeypatch.setattr(judge_worker.subprocess, "run", docker)
    result = judge_worker._run_docker_argv(
        tmp_path, settings, 5, ["python", "-c", "pass"],
    )
    assert result[2] == 0
    assert docker.calls and docker.calls[-1][1] == "run"
    argv = docker.calls[-1]
    container_name = argv[argv.index("--name") + 1]
    assert container_name.startswith("dai-judge-")
    assert f"dai.instance_id={sandbox.instance_id(settings)}" in argv
    assert f"dai.node_id={sandbox.node_id(settings)}" in argv
    assert f"dai.execution_id={container_name}" in argv
    assert sandbox.instance_scope(settings) in container_name

    # Foreign container at the expected judge name is never deleted.
    foreign_name = sandbox.judge_container_name(settings, "dai-judge", "foreign")
    docker.add_container(foreign_name, sandbox.sandbox_labels(
        _settings(test_settings, tmp_path, "other"), task_type="judge",
        execution_id=foreign_name,
    ))
    assert judge_worker._cleanup_judge_container(settings, foreign_name) is False
    assert foreign_name in docker.by_name
    own_name = sandbox.judge_container_name(settings, "dai-judge", "own")
    docker.add_container(own_name, sandbox.sandbox_labels(
        settings, task_type="judge", execution_id=own_name,
    ))
    assert judge_worker._cleanup_judge_container(settings, own_name) is True
    assert own_name not in docker.by_name
