"""Kernel admission and public teaching materials, with real DB/storage."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace

import boto3
from fakeredis import FakeStrictRedis
from moto import mock_aws
import pytest
from sqlalchemy import select

from app.models import (EnvironmentVersion, ExperimentModule, ExperimentRecord, LabAssessment,
                        LabRecord, LabResourceLease, NotebookTemplate, NotebookTemplateVersion,
                        StudioAssetManifest, StudioAssetManifestEntry)
from app.services.kernel_manager import KernelManager, KernelSession
from app.services.lab_data_service import register_dataset_upload, validate_dataset
from app.services.lab_workspace import ensure_preview_kernel, ensure_record_kernel, prepare_course_workspace
from app.services.storage_object_binding_service import register_active_object
from app.storage import StorageArea, StorageService, S3CompatibleStorage
from conftest import auth_header, create_user, login
from teaching_test_support import grant_experiment


@pytest.fixture
def kernel_settings(test_settings, tmp_path):
    return test_settings.model_copy(update={"judge_work_dir": str(tmp_path / "judge-work"),
        "judge_host_work_dir": "/host/dai/judge-work", "lab_min_free_disk_mb": 64})


@pytest.fixture
def docker(monkeypatch):
    state = SimpleNamespace(containers={}, labels={}, calls=[], fail_remove=False, fail_run=False)
    def run(cmd, **kwargs):
        state.calls.append(cmd)
        stdout, stderr, code = "", "", 0
        if cmd[1] == "rm":
            if state.fail_remove:
                return subprocess.CompletedProcess(cmd, 1, "", "daemon unavailable")
            state.containers.pop(cmd[-1], None)
            state.labels.pop(cmd[-1], None)
        elif cmd[1] == "run":
            if state.fail_run:
                return subprocess.CompletedProcess(cmd, 1, "", "image unavailable")
            name = cmd[cmd.index("--name") + 1]
            labels = {}
            for index, token in enumerate(cmd):
                if token in {"--label", "-l"} and index + 1 < len(cmd):
                    key, value = cmd[index + 1].split("=", 1)
                    labels[key] = value
            state.containers[name] = cmd
            state.labels[name] = labels
            stdout = name
        elif cmd[1] == "ps":
            filters = [p for p in cmd if p.startswith("name=")]
            label_filter = any(p == "label=dai.record_id" for p in cmd)
            if filters:
                # Docker matches a name pattern against the slash-prefixed container name.
                pattern = filters[0].removeprefix("name=")
                stdout = "\n".join(name for name in state.containers if re.search(pattern, "/" + name))
            elif label_filter:
                stdout = "\n".join(
                    name for name, labels in state.labels.items()
                    if "dai.record_id" in labels
                )
            else:
                stdout = "\n".join(state.containers)
        elif cmd[1] == "inspect":
            ref = cmd[-1]
            if ref in state.labels:
                payload = {
                    "Id": "cid-" + ref,
                    "Name": "/" + ref,
                    "Config": {"Labels": state.labels[ref]},
                    "State": {"Running": True, "StartedAt": "2026-01-01T00:00:00Z"},
                }
                stdout = json.dumps(payload)
            else:
                code, stderr = 1, f"No such container: {ref}"
        elif cmd[1] == "exec":
            stdout = '{"outputs": []}'
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run", run)
    monkeypatch.setattr("app.services.kernel_manager.time.sleep", lambda _: None)
    redis = FakeStrictRedis()
    monkeypatch.setattr("redis.from_url", lambda *args, **kwargs: redis)
    state.redis = redis
    return state


def test_only_the_matching_kernel_is_alive(docker):
    current = KernelSession(1, "dai-kernel-rec-1", {})
    other = KernelSession(10, "dai-kernel-rec-10", {})
    docker.containers[other.container_name] = []

    assert other.is_alive
    assert not current.is_alive

    docker.containers[current.container_name] = []
    assert current.is_alive


def _template(db, owner_id):
    env = db.scalar(select(EnvironmentVersion))
    template = NotebookTemplate(name="教材", owner_id=owner_id, status="published",
        draft_cells=[{"id": "code", "type": "code", "source": "print(1)", "order": 0}],
        draft_environment_version_id=env.id, draft_revision=1)
    db.add(template)
    db.flush()
    version = NotebookTemplateVersion(template_id=template.id, version_number=1, sha256="a" * 64,
        cells=template.draft_cells, cell_order=["code"], published_by_id=owner_id, environment_version_id=env.id)
    db.add(version)
    db.flush()
    return template, version


def _asset(db, settings, owner_id, version, *, legacy=False):
    storage = StorageService.from_settings(settings)
    key = f"templates/{version.template_id}/versions/{version.version_number}/assets/lesson.csv"
    storage.put(StorageArea.STUDIO, key, BytesIO(b"feature,label\n1,a\n"))
    if legacy:
        version.assets_dir = key.rsplit("/assets/", 1)[0]
        return
    obj = register_active_object(db, storage, area=StorageArea.STUDIO, namespace="studio-assets",
        object_key=key, original_filename="lesson.csv", content_type="text/csv", created_by_id=owner_id,
        size_bytes=len(b"feature,label\n1,a\n"))
    manifest = StudioAssetManifest(version_id=version.id)
    db.add(manifest)
    db.flush()
    db.add(StudioAssetManifestEntry(manifest_id=manifest.id, storage_object_id=obj.id, relative_path="assets/lesson.csv"))
    db.flush()


def _dataset(db, settings, owner_id):
    row = register_dataset_upload(db, owner_id, "data", "tabular_classification", {}, "data.csv",
        BytesIO(("sample_id,value,label\n" + "".join(f"s{i},{i},{i % 2}\n" for i in range(20))).encode()), settings)
    db.commit()
    validate_dataset(db, row.id, settings)
    assert row.status == "ready", row.error
    return row


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("backend", ["local", "s3"])
def test_course_cache_materializes_versioned_assets_and_only_public_dataset(db_session_factory, kernel_settings, monkeypatch, legacy, backend):
    owner = create_user(db_session_factory, "workspace-owner", "teacher")
    with mock_aws():
        if backend == "s3":
            client = boto3.client("s3", region_name="us-east-1")
            client.create_bucket(Bucket="course-workspace")
            storage = StorageService({area: S3CompatibleStorage(client, bucket="course-workspace") for area in StorageArea}, backend_name="s3")
            monkeypatch.setattr(StorageService, "from_settings", classmethod(lambda cls, _: storage))
        with db_session_factory() as db:
            _, version = _template(db, owner.id)
            _asset(db, kernel_settings, owner.id, version, legacy=legacy)
            dataset = _dataset(db, kernel_settings, owner.id)
            db.commit()
            path = prepare_course_workspace(db, kernel_settings, version=version, dataset_id=dataset.id)
            assert (path / "assets/lesson.csv").read_bytes() == b"feature,label\n1,a\n"
            for split in ("train", "validation"):
                assert (path / split / "samples.csv").is_file()
                assert (path / split / "labels.csv").is_file()
            assert not (path / "test").exists()
            assert path == prepare_course_workspace(db, kernel_settings, version=version, dataset_id=dataset.id)
            assert not list(path.parent.glob(".pending-*"))
            assert (path.stat().st_mode & 0o005) == 0o005


def test_workspace_refuses_low_disk(db_session_factory, kernel_settings, monkeypatch):
    owner = create_user(db_session_factory, "disk-owner", "teacher")
    with db_session_factory() as db:
        _, version = _template(db, owner.id)
        db.commit()
        monkeypatch.setattr("app.services.lab_workspace.shutil.disk_usage", lambda _: SimpleNamespace(free=1))
        with pytest.raises(RuntimeError, match="磁盘"):
            prepare_course_workspace(db, kernel_settings, version=version)


def test_kernel_memory_budget_host_mount_and_release(db_session_factory, kernel_settings, docker):
    owner = create_user(db_session_factory, "kernel-owner", "teacher")
    manager = KernelManager(kernel_settings)
    with db_session_factory() as db:
        template, version = _template(db, owner.id)
        env = db.get(EnvironmentVersion, version.environment_version_id)
        env.minimum_memory_mb = 768
        module = ExperimentModule(name="实验", owner_id=owner.id, status="published", template_id=template.id)
        db.add(module)
        db.flush()
        record = ExperimentRecord(module_id=module.id, student_id=owner.id, template_version_id=version.id,
            environment_version_id=env.id)
        db.add(record)
        db.flush()
        assessment = LabAssessment(entry_key=f"module:{module.id}", owner_id=owner.id, status="published", version=1,
            config={"resources": {"memory_mb": 1024, "cpus": 1.5}}, template_version_id=version.id)
        db.add(assessment)
        db.flush()
        db.add(LabRecord(record_id=record.id, assessment_id=assessment.id))
        db.commit()
        session = ensure_record_kernel(manager, record, version, db, image_ref=env.image_digest, environment_version_id=env.id)
        command = docker.containers[session.container_name]
        assert command[command.index("--memory") + 1] == "1024m"
        assert command[command.index("--cpus") + 1] == "1.5"
        assert any(value.startswith("/host/dai/judge-work/labs/course-cache/") and value.endswith(":/course:ro") for value in command)
        with db_session_factory() as resources:
            lease = resources.get(LabResourceLease, f"kernel:{record.id}")
            assert lease.memory_mb == 1024 and lease.kind == "kernel"
            token = lease.token
        assert ensure_record_kernel(manager, record, version, db, image_ref=env.image_digest, environment_version_id=env.id) is session
        assert len([cmd for cmd in docker.calls if cmd[1] == "run"]) == 1
        manager.destroy(record.id)
        with db_session_factory() as resources:
            assert resources.get(LabResourceLease, f"kernel:{record.id}") is None
        assert not docker.containers


def test_preview_uses_profile_minimum_and_same_budget(db_session_factory, kernel_settings, docker):
    owner = create_user(db_session_factory, "preview-owner", "teacher")
    manager = KernelManager(kernel_settings)
    with db_session_factory() as db:
        template, version = _template(db, owner.id)
        env = db.get(EnvironmentVersion, version.environment_version_id)
        env.minimum_memory_mb = 1536
        db.commit()
        session = ensure_preview_kernel(manager, template, -20, db, image_ref=env.image_digest, environment_version_id=env.id)
        assert session.memory_mb == 1536
        with db_session_factory() as resources:
            assert resources.get(LabResourceLease, "kernel:-20").kind == "kernel"
        session.last_active_at = 0
        # cleanup reads the shared cross-process activity key as authority; move
        # both the local and shared clocks past the cutoff for this idle fixture.
        docker.redis.set(manager._activity_key(-20), "0")
        manager.cleanup_idle(1)
        with db_session_factory() as resources:
            assert resources.get(LabResourceLease, "kernel:-20") is None


def test_failed_stop_retains_lease_and_successful_retry_releases(db_session_factory, kernel_settings, docker):
    manager = KernelManager(kernel_settings)
    manager.create_session(42, memory_mb=512, resource_factory=db_session_factory)
    docker.fail_remove = True
    with pytest.raises(RuntimeError, match="暂不释放"):
        manager.destroy(42)
    with db_session_factory() as db:
        assert db.get(LabResourceLease, "kernel:42") is not None
    assert 42 in manager._sessions
    docker.fail_remove = False
    manager.destroy(42)
    with db_session_factory() as db:
        assert db.get(LabResourceLease, "kernel:42") is None


def test_kernel_launch_failure_releases_only_after_stop(db_session_factory, kernel_settings, docker):
    manager = KernelManager(kernel_settings)
    docker.fail_run = True
    with pytest.raises(RuntimeError, match="启动失败"):
        manager.create_session(43, memory_mb=512, resource_factory=db_session_factory)
    with db_session_factory() as db:
        assert db.get(LabResourceLease, "kernel:43") is None


def test_redis_recovery_touches_lease_and_restart_preserves_resource_profile(db_session_factory, kernel_settings, docker):
    manager = KernelManager(kernel_settings)
    old = manager.create_session(44, memory_mb=1024, cpus=1.5, resource_factory=db_session_factory)
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, "kernel:44")
        lease.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    recovered = KernelManager(kernel_settings)
    session = recovered.get_or_create_session(44, memory_mb=1024, cpus=1.5, resource_factory=db_session_factory)
    assert session.resource_token == old.resource_token
    with db_session_factory() as db:
        assert db.get(LabResourceLease, "kernel:44").expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
    restarted = recovered.restart(44)
    assert restarted.memory_mb == 1024 and restarted.cpus == 1.5
    assert restarted.resource_token != old.resource_token
    recovered.destroy(44)


def test_admission_refuses_second_kernel_without_starting_docker(db_session_factory, kernel_settings, docker):
    settings = kernel_settings.model_copy(update={"lab_max_kernels": 1})
    manager = KernelManager(settings)
    manager.create_session(45, resource_factory=db_session_factory)
    with pytest.raises(RuntimeError, match="占满"):
        manager.create_session(46, resource_factory=db_session_factory)
    assert len(docker.containers) == 1
    manager.destroy(45)


def test_restart_api_after_manager_process_replacement_binds_request_database(client, db_session_factory, kernel_settings, docker, monkeypatch):
    student = create_user(db_session_factory, "restart-student", "student")
    teacher = create_user(db_session_factory, 'restart-teacher', 'teacher')
    token, _ = login(client, student.username)
    manager = KernelManager(kernel_settings)
    with db_session_factory() as db:
        template, version = _template(db, teacher.id)
        module = ExperimentModule(name="公开实验", owner_id=teacher.id, status="published", template_id=template.id)
        db.add(module)
        db.flush()
        record = ExperimentRecord(module_id=module.id, student_id=student.id, template_version_id=version.id,
            environment_version_id=version.environment_version_id)
        db.add(record)
        db.commit()
        env = db.get(EnvironmentVersion, version.environment_version_id)
        old = ensure_record_kernel(manager, record, version, db, image_ref=env.image_digest, environment_version_id=env.id)
        record_id = record.id
        module_id, version_id = module.id, version.id
    offering_id = grant_experiment(db_session_factory, 'module', module_id, [student.username],
                                   template_version_id=version_id)
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, record_id)
        record.offering_id, record.scope_key = offering_id, f'offering:{offering_id}'
        db.commit()
    replacement = KernelManager(kernel_settings)
    monkeypatch.setattr("app.api.experiments.get_kernel_manager", lambda: replacement)
    response = client.post(f"/api/v1/experiments/records/{record_id}/restart", headers=auth_header(token))
    assert response.status_code == 200, response.text
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, f"kernel:{record_id}")
        assert lease is not None and lease.token != old.resource_token
    assert record_id in replacement._resource_factories
    replacement.destroy(record_id)


def test_notebook_preview_and_training_mount_same_uploaded_csv(
        db_session_factory, kernel_settings, docker, monkeypatch, tmp_path):
    from app.services import lab_processing, lab_runtime
    from app.models.lab import LabWizardDraft

    owner = create_user(db_session_factory, "csv-owner", "teacher")
    manager = KernelManager(kernel_settings)
    content = b"length,width,species\n5.1,3.5,0\n4.9,3.0,0\n"
    with db_session_factory() as db:
        template, version = _template(db, owner.id)
        module = ExperimentModule(name="Iris", owner_id=owner.id, status="draft", template_id=template.id)
        db.add(module)
        db.flush()
        data = register_dataset_upload(db, owner.id, "Iris", "notebook", {}, "iris.csv", BytesIO(content), kernel_settings)
        db.commit()
        validate_dataset(db, data.id, kernel_settings)
        assert data.status == "ready", data.error
        key = f"module:{module.id}"
        config = {"task_type": "notebook", "dataset_id": data.id}
        db.add(LabAssessment(entry_key=key, owner_id=owner.id, status="draft", version=1,
                             config=config, template_version_id=version.id))
        db.commit()
        env = db.get(EnvironmentVersion, version.environment_version_id)
        args = dict(image_ref=env.image_digest, environment_version_id=env.id)
        preview = ensure_preview_kernel(manager, template, -35, db, **args)
        assert preview.dataset_dir
        assert (Path(preview.dataset_dir) / "iris.csv").read_bytes() == content
        assert any(arg.endswith(":/course:ro") and "/notebook-course/" in arg
                   for arg in docker.containers[preview.container_name])
        # Unbinding in the wizard must not leave the previous dataset mounted.
        db.add(LabWizardDraft(owner_id=owner.id, entry_key=key, revision=1,
                              state={"mode": "auto", "config": {"task_type": "notebook", "dataset_id": None}}))
        db.commit()
        replaced = ensure_preview_kernel(manager, template, -35, db, **args)
        assert replaced is not preview and not replaced.dataset_dir
        manager.destroy(-35)
        run = SimpleNamespace(id=1, lease_token="lease", device="cpu", resources={}, dataset_id=data.id,
                              snapshot={"image_ref": env.image_digest, "template_version_id": version.id})

    def train(**kwargs):
        path = lab_runtime.prepare_notebook_course(kwargs["dataset_files"], settings=kernel_settings,
                                                   assets_dir=kwargs["course_dir"])
        assert (path / "iris.csv").read_bytes() == content
        return SimpleNamespace(exit_code=0)

    monkeypatch.setattr(lab_processing, "execute_training", train)
    guard = SimpleNamespace(assert_owned=lambda: None)
    lab_processing._training(db_session_factory, run, config, [], tmp_path, kernel_settings, guard, None, None)


def test_reset_preview_after_api_restart_releases_lease(db_session_factory, kernel_settings, docker, monkeypatch):
    from app.api import studio
    from app.services.studio_service import preview_session_key

    owner = create_user(db_session_factory, "restart-owner", "teacher")
    original = KernelManager(kernel_settings)
    replacement = KernelManager(kernel_settings)
    monkeypatch.setattr(studio, "get_kernel_manager", lambda: replacement)
    with db_session_factory() as db:
        template, version = _template(db, owner.id)
        db.commit()
        key = preview_session_key(template.id, owner.id)
        args = dict(environment_version_id=version.environment_version_id)
        ensure_preview_kernel(original, template, key, db, **args)
        assert docker.containers
        studio.reset_preview(template.id, db, owner)
        assert not docker.containers
        with db_session_factory() as leases:
            assert leases.get(LabResourceLease, f"kernel:{key}") is None
        ensure_preview_kernel(replacement, template, key, db, **args)
        replacement.destroy(key)


def test_invalid_mount_releases_kernel_lease(db_session_factory, kernel_settings, docker):
    from app.services.lab_runtime import RuntimeFailure

    manager = KernelManager(kernel_settings)
    with pytest.raises(RuntimeFailure):
        manager.create_session(-39, resource_factory=db_session_factory, dataset_files=[("../bad", "k", "")])
    with db_session_factory() as db:
        assert db.get(LabResourceLease, "kernel:-39") is None
