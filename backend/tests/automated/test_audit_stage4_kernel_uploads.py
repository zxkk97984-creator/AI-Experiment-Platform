"""Stage 4 audit regression tests: P1-10, P2-13, P2-14, P2-15."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock
import zipfile

import pytest
from sqlalchemy import event, func, select

from app.models import Chapter, Course, ExperimentModule, ExperimentRecord, Lesson, NotebookTemplateVersion
from app.models.lab import LabResourceLease
from app.models.lab_data import LabArtifact, LabDatasetVersion, LabFile
from app.services import course_cover_service, lab_data_service, lesson_video_service
from app.services.kernel_manager import KernelManager, KernelSession, _container_is_running
from app.services.lab_data_service import (
    register_artifact_upload,
    register_dataset_upload,
    validate_artifact,
    validate_dataset,
)
from app.services.lab_resources import reserve_resources, resource_key
from app.storage import StorageArea, StorageService
from conftest import auth_header, create_user, login, make_template_version


class _MemoryRedis:
    def __init__(self):
        self.values: dict[str, str] = {}

    def get(self, key: str):
        return self.values.get(key)

    def setex(self, key: str, _ttl: int, value: str):
        self.values[key] = value
        return True

    def set(self, key: str, value: str, nx: bool = False, ex: int | None = None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        return True

    def delete(self, *keys: str):
        for k in keys:
            self.values.pop(k, None)
        return 1

    def pipeline(self):
        parent = self

        class _Pipe:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def watch(self, _key):
                return None

            def get(self, key):
                return parent.values.get(key)

            def multi(self):
                return None

            def set(self, key, value, ex=None):
                parent.values[key] = value

            def execute(self):
                return None

        return _Pipe()


def _make_record(db_session_factory, owner_id: int) -> int:
    version_id = make_template_version(db_session_factory)
    with db_session_factory() as db:
        version = db.get(NotebookTemplateVersion, version_id)
        version.kernel_idle_seconds = 300
        module = ExperimentModule(
            name="stage4-mod",
            owner_id=owner_id,
            status="published",
            template_id=version.template_id,
        )
        db.add(module)
        db.flush()
        record = ExperimentRecord(
            module_id=module.id,
            student_id=owner_id,
            template_version_id=version.id,
            environment_version_id=version.environment_version_id,
        )
        db.add(record)
        db.commit()
        return record.id


def _zip_bytes(files: dict[str, bytes | str]) -> BytesIO:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    buf.seek(0)
    return buf


# ─────────────────────────────────────────────────────────────────
# P2-15: Docker container name filter must use exact ^/name$ anchor
# ─────────────────────────────────────────────────────────────────


def test_p2_15_container_alive_check_uses_exact_name_anchor(monkeypatch):
    seen_args: list[list[str]] = []

    def fake_run(args, **kwargs):
        argv = list(args)
        seen_args.append(argv)
        # Simulate docker matching only anchored ^/dai-kernel-rec-10$ (not ^/dai-kernel-rec-1$)
        filt = argv[argv.index("-f") + 1] if "-f" in argv else ""
        if filt == "name=^/dai-kernel-rec-10$":
            return SimpleNamespace(returncode=0, stdout="cid-10\n", stderr="")
        if filt == "name=dai-kernel-rec-1":
            # Legacy buggy substring filter would match rec-10
            return SimpleNamespace(returncode=0, stdout="cid-10\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("app.services.kernel_manager.subprocess.run", fake_run)

    session1 = KernelSession(1, "dai-kernel-rec-1", {"ip": "127.0.0.1"})
    session10 = KernelSession(10, "dai-kernel-rec-10", {"ip": "127.0.0.1"})

    assert session1.is_alive is False
    assert _container_is_running("dai-kernel-rec-1") is False
    assert session10.is_alive is True
    assert any("name=^/dai-kernel-rec-1$" in argv for argv in seen_args)
    assert all("name=dai-kernel-rec-1" not in argv for argv in seen_args)


# ─────────────────────────────────────────────────────────────────
# P1-10: Kernel & resource lease recovery/cleanup after restart or Redis expiry
# ─────────────────────────────────────────────────────────────────


def test_p1_10_cleanup_idle_reclaims_session_after_redis_expiry(
    db_session_factory, test_settings, monkeypatch
):
    owner = create_user(db_session_factory, "s4-redis-owner", "student")
    record_id = _make_record(db_session_factory, owner.id)

    empty_redis = _MemoryRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: empty_redis)

    km = KernelManager(test_settings)
    session = KernelSession(
        record_id,
        f"dai-kernel-rec-{record_id}",
        {"ip": "127.0.0.1"},
        last_active_at=time.time() - 9000,
    )
    km._sessions[record_id] = session
    km._resource_factories[record_id] = db_session_factory

    destroyed: list[int] = []
    km.destroy = lambda rid: destroyed.append(rid)

    # Redis is reachable, but both kernel:activity and kernel:session keys expired (None)
    km.cleanup_idle(max_idle_seconds=300)
    assert destroyed == [record_id]


def test_p1_10_cleanup_idle_reaps_orphan_db_lease_and_recovered_idle_container(
    db_session_factory, test_settings, monkeypatch
):
    owner = create_user(db_session_factory, "s4-orphan-owner", "student")
    dead_rid = _make_record(db_session_factory, owner.id)
    live_rid = _make_record(db_session_factory, owner.id)

    with db_session_factory() as db:
        reserve_resources(
            db, key=f"kernel:{dead_rid}", token="dead-tok", kind="kernel",
            cpus=1.0, memory_mb=256, settings=test_settings, device="cpu",
        )
        reserve_resources(
            db, key=f"kernel:{live_rid}", token="live-tok", kind="kernel",
            cpus=1.0, memory_mb=256, settings=test_settings, device="cpu",
        )
        db.commit()

    fake_redis = _MemoryRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)

    old_started = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    removed_containers: list[str] = []

    def fake_docker(args, **kwargs):
        argv = list(args)
        if argv[1] == "ps" and "label=dai.record_id" in argv:
            return SimpleNamespace(returncode=0, stdout="cid-live\n", stderr="")
        if argv[1] == "inspect":
            fmt = argv[argv.index("-f") + 1]
            target = argv[-1]
            if target == f"dai-kernel-rec-{dead_rid}":
                return SimpleNamespace(returncode=1, stdout="", stderr="Error: No such object")
            if target in {f"dai-kernel-rec-{live_rid}", "cid-live"}:
                if fmt == "{{.State.Running}}":
                    return SimpleNamespace(returncode=0, stdout="true\n", stderr="")
                if fmt == "{{.State.StartedAt}}":
                    return SimpleNamespace(returncode=0, stdout=f"{old_started}\n", stderr="")
                if fmt == "{{.Name}}":
                    return SimpleNamespace(returncode=0, stdout=f"/dai-kernel-rec-{live_rid}\n", stderr="")
                labels = {
                    "dai.record_id": str(live_rid),
                    "dai.environment_version_id": "1",
                    "dai.image_digest": "sha256:" + "a" * 64,
                    "dai.lab_resource_token": "live-tok",
                    "dai.memory_mb": "256",
                    "dai.cpus": "1",
                    "dai.course_dir": "",
                    "dai.device": "cpu",
                    "dai.gpu_device": "",
                    "dai.kernel_generation": "1",
                    "dai.node_id": "",
                    "dai.dataset_dir": "",
                }
                for key, val in labels.items():
                    if f'"{key}"' in fmt:
                        return SimpleNamespace(returncode=0, stdout=f"{val}\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[1] == "exec" and "cat" in argv:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"ip": "127.0.0.1"}), stderr="")
        if argv[1] == "rm":
            removed_containers.append(argv[-1])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("app.services.kernel_manager.subprocess.run", fake_docker)

    # Fresh KernelManager after API restart (_sessions is empty!)
    km = KernelManager(test_settings)
    assert km._sessions == {}

    km.cleanup_idle(
        max_idle_seconds=300,
        resource_factory=db_session_factory,
        scan_orphans=True,
    )

    assert f"dai-kernel-rec-{live_rid}" in removed_containers
    with db_session_factory() as db:
        assert db.get(LabResourceLease, resource_key(f"kernel:{dead_rid}", test_settings)) is None
        assert db.get(LabResourceLease, resource_key(f"kernel:{live_rid}", test_settings)) is None


def test_p1_10_create_session_reclaims_dead_lease_but_reserve_stays_fail_closed(
    db_session_factory, test_settings, monkeypatch
):
    owner = create_user(db_session_factory, "s4-dead-lease-owner", "student")
    record_id = _make_record(db_session_factory, owner.id)

    with db_session_factory() as db:
        reserve_resources(
            db, key=f"kernel:{record_id}", token="old-token", kind="kernel",
            cpus=1.0, memory_mb=256, settings=test_settings, device="cpu",
        )
        db.commit()
        # Direct reserve_resources with mismatched token MUST still fail closed
        assert reserve_resources(
            db, key=f"kernel:{record_id}", token="new-token", kind="kernel",
            cpus=1.0, memory_mb=256, settings=test_settings, device="cpu",
        ) is None

    fake_redis = _MemoryRedis()
    import redis as redis_module
    monkeypatch.setattr(redis_module, "from_url", lambda *a, **k: fake_redis)

    def fake_docker(args, **kwargs):
        argv = list(args)
        if argv[1] == "inspect":
            return SimpleNamespace(returncode=1, stdout="", stderr="Error: No such container")
        if argv[1] in {"run", "ps", "exec", "rm"}:
            return SimpleNamespace(returncode=0, stdout="cid-new\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    km = KernelManager(test_settings)
    monkeypatch.setattr("app.services.kernel_manager.subprocess.run", fake_docker)
    monkeypatch.setattr(km, "_generate_conn_file", lambda rid: ("/tmp/conn.json", {"ip": "127.0.0.1"}))
    monkeypatch.setattr("os.makedirs", lambda *a, **k: None)
    monkeypatch.setattr("time.sleep", lambda *a, **k: None)

    session = km.create_session(record_id, "", memory_mb=256, cpus=1.0, resource_factory=db_session_factory)
    assert session.resource_token and session.resource_token != "old-token"
    with db_session_factory() as db:
        lease = db.get(LabResourceLease, resource_key(f"kernel:{record_id}", test_settings))
        assert lease is not None and lease.token == session.resource_token


# ─────────────────────────────────────────────────────────────────
# P2-13: Dataset & artifact validation must NOT hold FOR UPDATE locks during I/O
# ─────────────────────────────────────────────────────────────────


def test_p2_13_validate_dataset_and_artifact_do_io_outside_for_update_lock(
    db_session_factory, test_settings, monkeypatch
):
    owner = create_user(db_session_factory, "s4-data-owner", "teacher")
    csv_body = "sample_id,value,label\n" + "".join(f"r{i},{i},{i % 2}\n" for i in range(10))

    with db_session_factory() as db:
        dataset = register_dataset_upload(
            db, owner.id, "lock-test-ds", "tabular_classification", {}, "data.csv", BytesIO(csv_body.encode()), test_settings
        )
        artifact = register_artifact_upload(
            db, owner.id, "model.zip", _zip_bytes({"predict.py": "pass\n", "train.py": "pass\n"}), {}, test_settings
        )
        db.commit()

        events_log: list[str] = []

        def on_before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
            upper = statement.upper()
            if "FOR UPDATE" in upper:
                events_log.append("FOR_UPDATE")

        orig_put = lab_data_service._put_storage_file

        def spy_put(*args, **kwargs):
            assert not db.in_transaction(), "worker must release its read transaction before storage writes"
            events_log.append("STORAGE_PUT")
            return orig_put(*args, **kwargs)

        monkeypatch.setattr(lab_data_service, "_put_storage_file", spy_put)
        event.listen(db.get_bind(), "before_cursor_execute", on_before_cursor_execute)
        try:
            # Verify dataset validation uploads files BEFORE any FOR UPDATE lock
            events_log.clear()
            validate_dataset(db, dataset.id, test_settings, release_read_transaction=True)
            db.commit()
            assert dataset.status == "ready", dataset.error
            assert "STORAGE_PUT" in events_log
            if "FOR_UPDATE" in events_log:
                assert events_log.index("FOR_UPDATE") > max(
                    i for i, e in enumerate(events_log) if e == "STORAGE_PUT"
                ), f"Expected all storage.put calls before FOR UPDATE, got {events_log}"

            # Verify artifact validation uploads files BEFORE any FOR UPDATE lock
            events_log.clear()
            validate_artifact(db, artifact.id, test_settings, release_read_transaction=True)
            db.commit()
            assert artifact.status == "ready", artifact.error
            assert "STORAGE_PUT" in events_log
            if "FOR_UPDATE" in events_log:
                assert events_log.index("FOR_UPDATE") > max(
                    i for i, e in enumerate(events_log) if e == "STORAGE_PUT"
                ), f"Expected all storage.put calls before FOR UPDATE, got {events_log}"
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", on_before_cursor_execute)


def test_p2_13_validate_artifact_cleans_staged_objects_when_phase3_rejects_quota(
    db_session_factory, test_settings, monkeypatch
):
    owner = create_user(db_session_factory, "s4-quota-owner", "teacher")
    record_id = _make_record(db_session_factory, owner.id)
    raw = _zip_bytes({"predict.py": "pass\n", "train.py": "pass\n", "weights.bin": b"x" * 2048})
    raw_size = len(raw.getvalue())
    tight_settings = test_settings.model_copy(update={"lab_artifact_quota_bytes": raw_size + 512})

    created_keys: list[str] = []
    orig_put = lab_data_service._put_storage_file

    def capture_put(*args, **kwargs):
        res = orig_put(*args, **kwargs)
        created_keys.append(res.object_key)
        return res

    monkeypatch.setattr(lab_data_service, "_put_storage_file", capture_put)

    with db_session_factory() as db:
        artifact = register_artifact_upload(
            db, owner.id, "model.zip", raw, {}, tight_settings, record_id=record_id
        )
        db.commit()
        validate_artifact(db, artifact.id, tight_settings)
        db.commit()
        assert artifact.status == "failed"
        assert "剩余存储额度" in (artifact.error or "")
        assert not db.scalars(select(LabFile).where(LabFile.artifact_id == artifact.id)).all()

    assert created_keys, "Phase 2 should have staged files before Phase 3 quota check"
    storage = StorageService.from_settings(tight_settings)
    for key in created_keys:
        assert not storage.exists(StorageArea.ARTIFACTS, key), f"Orphan staged key leaked: {key}"


# ─────────────────────────────────────────────────────────────────
# P2-14: Cover & video upload TOCTOU guard + threadpool offload
# ─────────────────────────────────────────────────────────────────


def test_p2_14_cover_upload_toctou_rechecks_owner_and_cleans_orphan(
    client, db_session_factory, test_settings, monkeypatch
):
    teacher_a = create_user(db_session_factory, "s4-cover-ta", "teacher")
    teacher_b = create_user(db_session_factory, "s4-cover-tb", "teacher")
    with db_session_factory() as db:
        course = Course(title="Cover TOCTOU", teacher_id=teacher_a.id, status="draft")
        db.add(course)
        db.commit()
        course_id = course.id

    uploaded_keys: list[str] = []
    orig_store = course_cover_service.store_upload

    async def store_and_transfer(upload, cid, settings):
        stored = await orig_store(upload, cid, settings)
        uploaded_keys.append(stored.storage_key)
        # Simulate admin transferring course ownership while file upload was in flight
        with db_session_factory() as other_db:
            c = other_db.get(Course, cid)
            c.teacher_id = teacher_b.id
            other_db.commit()
        return stored

    monkeypatch.setattr("app.api.course_covers.store_upload", store_and_transfer)

    token, _ = login(client, "s4-cover-ta")
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    resp = client.put(
        f"/api/v1/courses/{course_id}/cover",
        headers=auth_header(token),
        files={"file": ("cover.png", png_bytes, "image/png")},
    )
    assert resp.status_code == 403, resp.text
    assert uploaded_keys
    storage = StorageService.from_settings(test_settings)
    assert not storage.exists(StorageArea.COVERS, uploaded_keys[0])
    with db_session_factory() as db:
        c = db.get(Course, course_id)
        assert c.cover is None and c.cover_object_id is None


def test_p2_14_lesson_video_upload_toctou_rechecks_owner_and_cleans_orphan(
    client, db_session_factory, test_settings, monkeypatch
):
    teacher_a = create_user(db_session_factory, "s4-video-ta", "teacher")
    teacher_b = create_user(db_session_factory, "s4-video-tb", "teacher")
    with db_session_factory() as db:
        course = Course(title="Video TOCTOU", teacher_id=teacher_a.id, status="draft")
        db.add(course)
        db.flush()
        chapter = Chapter(course_id=course.id, title="Ch1", order_index=1)
        db.add(chapter)
        db.flush()
        lesson = Lesson(chapter_id=chapter.id, title="Vid1", content_type="video", order_index=1)
        db.add(lesson)
        db.commit()
        course_id = course.id
        lesson_id = lesson.id

    uploaded_keys: list[str] = []
    orig_store = lesson_video_service.store_upload

    async def store_and_transfer(upload, lid, settings):
        stored = await orig_store(upload, lid, settings)
        uploaded_keys.append(stored.storage_key)
        # Simulate admin transferring course ownership while video upload was in flight
        with db_session_factory() as other_db:
            c = other_db.get(Course, course_id)
            c.teacher_id = teacher_b.id
            other_db.commit()
        return stored

    monkeypatch.setattr("app.api.lesson_videos.store_upload", store_and_transfer)

    token, _ = login(client, "s4-video-ta")
    mp4_bytes = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32
    resp = client.put(
        f"/api/v1/lessons/{lesson_id}/video-file",
        headers=auth_header(token),
        files={"file": ("clip.mp4", mp4_bytes, "video/mp4")},
    )
    assert resp.status_code == 403, resp.text
    assert uploaded_keys
    storage = StorageService.from_settings(test_settings)
    assert not storage.exists(StorageArea.VIDEOS, uploaded_keys[0])
    with db_session_factory() as db:
        les = db.get(Lesson, lesson_id)
        assert les.video_storage_key is None and les.video_object_id is None


def test_p2_14_store_upload_uses_threadpool_offload(test_settings, monkeypatch):
    import asyncio
    from fastapi import UploadFile

    calls: list[str] = []
    orig_run_sync = course_cover_service.anyio.to_thread.run_sync

    async def spy_run_sync(func, *args, **kwargs):
        calls.append(func.__name__)
        return await orig_run_sync(func, *args, **kwargs)

    monkeypatch.setattr(course_cover_service.anyio.to_thread, "run_sync", spy_run_sync)
    monkeypatch.setattr(lesson_video_service.anyio.to_thread, "run_sync", spy_run_sync)

    cover_file = UploadFile(
        file=BytesIO(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16),
        filename="a.png",
        headers={"content-type": "image/png"},
    )
    video_file = UploadFile(
        file=BytesIO(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 16),
        filename="b.mp4",
        headers={"content-type": "video/mp4"},
    )

    stored_cover = asyncio.run(course_cover_service.store_upload(cover_file, 1, test_settings))
    stored_video = asyncio.run(lesson_video_service.store_upload(video_file, 1, test_settings))

    assert calls == ["_store_upload_sync", "_store_upload_sync"]
    assert stored_cover.size > 0 and stored_video.size > 0
