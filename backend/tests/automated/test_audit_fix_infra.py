"""Regression tests for backend infrastructure, security, worker, storage, and Alembic fixes.

Covers:
- BIZ-02: Signed media endpoints verify HMAC before user/account/authorization checks (no existence oracles)
- RT-12: Atomic login failure rate limiter and TTL=-1 repair
- RT-13: Refresh cookie max_age uses settings.refresh_token_expire_days; self-password change rate limiting & cookie clearing
- UI-30: PATCH /users/me/profile preserves administrative_class and classes
- RT-04: EnvironmentBuilderWorker background heartbeat, Redis socket timeouts, V2 fallback -> _fail_v2, stuck draft reconcile
- RT-10 / DB-18: Unique V2 container names, fresh completion timestamps, post-commit Redis wakeups
- DB-14(4): Legacy create_build_job / retry_build_job row lock & active-job guard
- UI-29: Per-job can_retry on _v2_build_read
- RT-08 / DB-16: Consistent deleted/failed StorageObjects in check_integrity/reconcile and STALE_FAILED GC -> deleted
- UI-33: Password reset preview persists selection scope on AdminBatch.scope
- RT-14: Empty settings.log_dir returns empty log list without reading CWD
- DB-19: Alembic 20261222_0001 MySQL downgrade uses OCTET_LENGTH (bytes)
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import time
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fakeredis
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import models
from app.config import Settings
from app.models import (
    AdministrativeClass,
    AdministrativeClassMembership,
    CourseMaterial,
    EnvironmentBuildJob,
    EnvironmentDraft,
    EnvironmentProfile,
    EnvironmentVersion,
    Major,
    StorageObject,
    StorageQuarantine,
    TeachingClass,
    TeachingClassStudent,
    User,
)
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services import auth_service
from app.services import environment_service
from app.services.environment_builder_health import read_heartbeat
from app.services.environment_builder_v2 import (
    V2BuildResult,
    _resolve_in_base_image,
    _validate_image,
    canonical_v2_manifest,
)
from app.services.environment_editor_service import create_or_get_draft, publish_version, save_draft, start_draft_build
from app.services.storage_gc import StorageGarbageCollector
from app.services.storage_object_service import StorageIntegrityStatus, StorageObjectService
from app.services.storage_reconcile import StorageFindingKind, StorageReconcileService
from app.services.time_utils import as_utc, utc_now
from app.storage import (
    LocalFilesystemStorage,
    StorageArea,
    StorageObjectStatus,
    StorageQuarantineStatus,
    StorageService,
)
from app.worker import environment_builder_worker as env_worker
from conftest import auth_header, create_course_db, create_user, grant_teaching_fixture, login
from material_test_files import minimal_pdf

API = "/api/v1"
PDF = minimal_pdf()


def _mp4_bytes(size: int = 200) -> bytes:
    head = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41"
    return head + b"x" * max(0, size - len(head))


# ═══════════════════════════════════════════════════════════════
# BIZ-02: Signed media endpoints — no unauthenticated oracles
# ═══════════════════════════════════════════════════════════════


def test_material_media_eliminates_unauthenticated_oracles(client, db_session_factory):
    owner = create_user(db_session_factory, "biz02-owner", "teacher")
    student = create_user(db_session_factory, "biz02-student", "student")
    outsider = create_user(db_session_factory, "biz02-outsider", "student")
    disabled = create_user(db_session_factory, "biz02-disabled", "student")
    temp_pw = create_user(db_session_factory, "biz02-temp", "student")

    owner_tok, _ = login(client, owner.username)
    student_tok, _ = login(client, student.username)

    cid = create_course_db(
        db_session_factory,
        teacher_username=owner.username,
        status="published",
        visibility="class",
    )
    with db_session_factory() as db:
        course = db.get(models.Course, cid)
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        chapter = models.Chapter(course_id=cid, title="Ch1")
        db.add(chapter)
        db.get(User, disabled.id).status = "disabled"
        db.get(User, temp_pw.id).must_change_password = True
        db.commit()
        offering_id, chapter_id = offering.id, chapter.id

    def _create_uploaded(title: str, publish_it: bool = False):
        r = client.post(
            f"{API}/courses/{cid}/materials",
            headers=auth_header(owner_tok),
            json={"title": title, "chapter_id": chapter_id, "source": "file"},
        )
        assert r.status_code == 201, r.text
        row = r.json()
        r = client.put(
            f"{API}/materials/{row['id']}/file",
            headers=auth_header(owner_tok),
            data={"version": row["version"]},
            files={"file": (f"{title}.pdf", PDF, "application/pdf")},
        )
        assert r.status_code == 200, r.text
        row = r.json()
        if publish_it:
            r = client.patch(
                f"{API}/materials/{row['id']}",
                headers=auth_header(owner_tok),
                json={"version": row["version"], "status": "published"},
            )
            assert r.status_code == 200, r.text
            row = r.json()
        return row

    pub_mat = _create_uploaded("published", publish_it=True)
    draft_mat = _create_uploaded("draft", publish_it=False)
    archived_mat = _create_uploaded("archived", publish_it=True)
    assert client.delete(
        f"{API}/materials/{archived_mat['id']}",
        headers=auth_header(owner_tok),
        params={"version": archived_mat["version"]},
    ).status_code == 204
    ext_mat = client.post(
        f"{API}/courses/{cid}/materials",
        headers=auth_header(owner_tok),
        json={"title": "ext", "chapter_id": chapter_id, "source": "external", "external_url": "https://example.org"},
    ).json()

    future_exp = int(time.time()) + 300
    bad_sig = "0" * 64
    probe_cases = [
        (999999, student.id, offering_id),
        (pub_mat["id"], 999999, offering_id),
        (pub_mat["id"], disabled.id, offering_id),
        (pub_mat["id"], temp_pw.id, offering_id),
        (pub_mat["id"], student.id, offering_id),
        (pub_mat["id"], outsider.id, offering_id),
        (pub_mat["id"], student.id, 999999),
        (draft_mat["id"], student.id, offering_id),
        (archived_mat["id"], student.id, offering_id),
        (ext_mat["id"], student.id, offering_id),
    ]
    for mat_id, uid, oid in probe_cases:
        url = (
            f"{API}/media/course-materials/{mat_id}"
            f"?uid={uid}&offering_id={oid}&expires={future_exp}&disposition=attachment&sig={bad_sig}"
        )
        for method in ("GET", "HEAD"):
            resp = client.request(method, url)
            assert resp.status_code == 401, f"{method} {url} -> {resp.status_code} {resp.text}"
            if method == "GET":
                assert resp.json()["detail"]["code"] == "MATERIAL_SIGNATURE_INVALID"

    # Valid signed URL works for GET & HEAD, and enrollment revocation still enforces 403
    access = client.get(
        f"{API}/materials/{pub_mat['id']}/access-url",
        headers=auth_header(student_tok),
        params={"offering_id": offering_id},
    )
    assert access.status_code == 200, access.text
    signed_url = access.json()["url"]
    assert client.get(signed_url).status_code == 200
    assert client.request("HEAD", signed_url).status_code == 200

    with db_session_factory() as db:
        enr = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == offering_id))
        enr.status = "removed"
        enr.active_scope_key = None
        db.commit()
    assert client.get(signed_url).status_code == 403


def test_lesson_video_media_eliminates_unauthenticated_oracles(client, db_session_factory):
    owner = create_user(db_session_factory, "biz02v-owner", "teacher")
    student = create_user(db_session_factory, "biz02v-student", "student")
    disabled = create_user(db_session_factory, "biz02v-disabled", "student")
    temp_pw = create_user(db_session_factory, "biz02v-temp", "student")
    owner_tok, _ = login(client, owner.username)
    student_tok, _ = login(client, student.username)

    cid = create_course_db(
        db_session_factory,
        teacher_username=owner.username,
        status="published",
        visibility="public",
    )
    with db_session_factory() as db:
        grant_teaching_fixture(db, db.get(models.Course, cid), student_ids=[student.id])
        db.get(User, disabled.id).status = "disabled"
        db.get(User, temp_pw.id).must_change_password = True
        db.commit()
    assert client.post(f"{API}/courses/{cid}/enroll", headers=auth_header(student_tok)).status_code == 201

    ch_id = client.post(
        f"{API}/courses/{cid}/chapters",
        headers=auth_header(owner_tok),
        json={"title": "Ch"},
    ).json()["id"]
    upload_lid = client.post(
        f"{API}/chapters/{ch_id}/lessons",
        headers=auth_header(owner_tok),
        json={"title": "V1", "content_type": "video", "status": "published"},
    ).json()["id"]
    ext_lid = client.post(
        f"{API}/chapters/{ch_id}/lessons",
        headers=auth_header(owner_tok),
        json={"title": "V2", "content_type": "video", "video_url": "https://example.org/v.mp4", "status": "published"},
    ).json()["id"]
    up = client.put(
        f"{API}/lessons/{upload_lid}/video-file",
        headers=auth_header(owner_tok),
        files={"file": ("demo.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert up.status_code == 200, up.text

    future_exp = int(time.time()) + 300
    bad_sig = "0" * 64
    for lid, uid in (
        (999999, student.id),
        (ext_lid, student.id),
        (upload_lid, 999999),
        (upload_lid, disabled.id),
        (upload_lid, temp_pw.id),
        (upload_lid, student.id),
    ):
        resp = client.get(f"{API}/media/lesson-videos/{lid}?uid={uid}&expires={future_exp}&sig={bad_sig}")
        assert resp.status_code == 401, f"lid={lid} uid={uid} -> {resp.status_code} {resp.text}"
        assert resp.json()["detail"]["code"] == "VIDEO_SIGNATURE_INVALID"

    # Expired timestamp returns uniform 401 regardless of lesson existence
    past_exp = int(time.time()) - 10
    for lid in (999999, upload_lid):
        resp = client.get(f"{API}/media/lesson-videos/{lid}?uid={student.id}&expires={past_exp}&sig={bad_sig}")
        assert resp.status_code == 401
        assert resp.json()["detail"]["code"] == "VIDEO_SIGNATURE_EXPIRED"

    # Valid signed URL still streams cleanly
    playback = client.get(f"{API}/lessons/{upload_lid}/video-playback-url", headers=auth_header(student_tok))
    assert playback.status_code == 200, playback.text
    assert client.get(playback.json()["url"]).status_code == 200


# ═══════════════════════════════════════════════════════════════
# RT-12: Atomic login rate limiter and TTL=-1 repair
# ═══════════════════════════════════════════════════════════════


def test_record_login_failure_uses_atomic_lua_script(test_settings):
    calls = []

    class LuaRedisStub:
        def eval(self, script, numkeys, key, window):
            calls.append((script, numkeys, key, window))
            return 1

    auth_service.record_login_failure(LuaRedisStub(), test_settings, "alice", "10.0.0.1")
    assert len(calls) == 2
    assert calls[0][1] == 1
    assert calls[0][2] == "rl:user:alice"
    assert calls[0][3] == test_settings.login_rate_limit_window_seconds
    assert calls[1][2] == "rl:ip:10.0.0.1"
    assert "INCR" in calls[0][0] and "TTL" in calls[0][0] and "EXPIRE" in calls[0][0]


def test_login_rate_limiter_repairs_ttl_minus_one_keys(test_settings):
    r = fakeredis.FakeRedis(decode_responses=True)
    # Simulate a key stuck with TTL=-1 from a crash between INCR and EXPIRE
    r.set("rl:user:stuck", "4")
    assert r.ttl("rl:user:stuck") == -1

    auth_service.record_login_failure(r, test_settings, "stuck", "10.0.0.2")
    assert int(r.get("rl:user:stuck")) == 5
    assert r.ttl("rl:user:stuck") > 0

    # Even if already at threshold with TTL=-1, check_login_rate_limits repairs TTL
    r.set("rl:user:locked", str(test_settings.login_rate_limit_user_max_failures))
    assert r.ttl("rl:user:locked") == -1
    with pytest.raises(HTTPException) as exc_info:
        auth_service.check_login_rate_limits(r, test_settings, "locked", "10.0.0.3")
    assert exc_info.value.status_code == 429
    assert int(exc_info.value.headers["Retry-After"]) == test_settings.login_rate_limit_window_seconds
    assert r.ttl("rl:user:locked") > 0


# ═══════════════════════════════════════════════════════════════
# RT-13: Refresh cookie max_age & password-change rate limiting
# ═══════════════════════════════════════════════════════════════


def test_refresh_cookie_max_age_matches_settings(client, db_session_factory, test_settings):
    test_settings.refresh_token_expire_days = 14
    expected_max_age = 14 * 86400
    create_user(db_session_factory, "rt13-user", "teacher")

    login_r = client.post(f"{API}/auth/login", json={"username": "rt13-user", "password": "Passw0rd!"})
    assert login_r.status_code == 200, login_r.text
    cookie = next(c for c in login_r.headers.get_list("set-cookie") if "dai_refresh_token=" in c)
    assert f"Max-Age={expected_max_age}" in cookie

    refresh_val = cookie.split("dai_refresh_token=")[1].split(";")[0]
    ref_r = client.post(f"{API}/auth/refresh", json={}, cookies={"dai_refresh_token": refresh_val})
    assert ref_r.status_code == 200, ref_r.text
    cookie2 = next(c for c in ref_r.headers.get_list("set-cookie") if "dai_refresh_token=" in c)
    assert f"Max-Age={expected_max_age}" in cookie2


def test_password_change_endpoints_rate_limit_and_clear_cookie(client, db_session_factory, test_settings):
    test_settings.login_rate_limit_user_max_failures = 3
    u1 = create_user(db_session_factory, "rt13-pw1", "student")
    u2 = create_user(db_session_factory, "rt13-pw2", "student")
    u3 = create_user(db_session_factory, "rt13-pw3", "student")

    tok1, _ = login(client, u1.username)
    for _ in range(3):
        r = client.patch(
            f"{API}/users/me/password",
            headers=auth_header(tok1),
            json={"current_password": "WrongPassword!1", "password": "NewPassword!123"},
        )
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "CURRENT_PASSWORD_INVALID"
    blocked = client.patch(
        f"{API}/users/me/password",
        headers=auth_header(tok1),
        json={"current_password": "Passw0rd!", "password": "NewPassword!123"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "RATE_LIMITED"
    assert "Retry-After" in blocked.headers

    tok2, _ = login(client, u2.username)
    for _ in range(3):
        r = client.patch(
            f"{API}/users/{u2.id}/password",
            headers=auth_header(tok2),
            json={"current_password": "WrongPassword!1", "password": "NewPassword!123"},
        )
        assert r.status_code == 422
    blocked2 = client.patch(
        f"{API}/users/{u2.id}/password",
        headers=auth_header(tok2),
        json={"current_password": "Passw0rd!", "password": "NewPassword!123"},
    )
    assert blocked2.status_code == 429

    # Successful PATCH /{user_id}/password clears refresh cookie
    tok3, _ = login(client, u3.username)
    ok = client.patch(
        f"{API}/users/{u3.id}/password",
        headers=auth_header(tok3),
        json={"current_password": "Passw0rd!", "password": "NewPassword!123"},
    )
    assert ok.status_code == 200, ok.text
    set_cookies = ok.headers.get_list("set-cookie")
    assert any("dai_refresh_token=" in c and ("Max-Age=0" in c or '""' in c) for c in set_cookies)


# ═══════════════════════════════════════════════════════════════
# UI-30: PATCH /users/me/profile preserves academic metadata
# ═══════════════════════════════════════════════════════════════


def test_patch_profile_returns_administrative_class_and_classes(client, db_session_factory):
    student = create_user(db_session_factory, "ui30-student", "student")
    with db_session_factory() as db:
        major = Major(code="CS", name="计算机科学")
        db.add(major)
        db.flush()
        admin_cls = AdministrativeClass(major_id=major.id, entry_year=2026, code="CS2601", name="计科2601")
        term = models.AcademicTerm(
            code="ui30-term",
            name="2026秋",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 1, 1),
            status="active",
        )
        db.add_all([admin_cls, term])
        db.flush()
        t_cls = TeachingClass(academic_term_id=term.id, code="TC-01", name="算法班", status="active")
        db.add(t_cls)
        db.flush()
        db.add(
            AdministrativeClassMembership(
                administrative_class_id=admin_cls.id,
                student_id=student.id,
                active_student_id=student.id,
                joined_at=utc_now(),
            )
        )
        db.add(
            TeachingClassStudent(
                teaching_class_id=t_cls.id,
                student_id=student.id,
                status="active",
            )
        )
        db.commit()

    tok, _ = login(client, student.username)
    before = client.get(f"{API}/users/me/profile", headers=auth_header(tok)).json()
    patched = client.patch(
        f"{API}/users/me/profile",
        headers=auth_header(tok),
        json={"nickname": "  测试昵称  "},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["nickname"] == "测试昵称"
    assert body["administrative_class"] == before["administrative_class"]
    assert body["administrative_class"]["code"] == "CS2601"
    assert body["classes"] == before["classes"]
    assert body["classes"][0]["code"] == "TC-01"


# ═══════════════════════════════════════════════════════════════
# RT-04, RT-10, DB-18: EnvironmentBuilderWorker & V2 builder
# ═══════════════════════════════════════════════════════════════


def _configure_v2_settings(test_settings):
    test_settings.environment_editor_v2_enabled = True
    test_settings.env_registry_repository = "registry.example/dai-env"
    test_settings.env_registry_allow_anonymous = True
    test_settings.env_python_base_images = {
        v: f"python:{v}-slim-bookworm@sha256:{'1' * 64}" for v in ("3.10", "3.11", "3.12")
    }
    test_settings.env_apt_snapshot_sources = {
        v: ["deb http://snapshot.debian.org/archive/debian/20260801T000000Z bookworm main"]
        for v in ("3.10", "3.11", "3.12")
    }
    return test_settings


def test_build_redis_client_sets_socket_timeouts(test_settings):
    client = env_worker.build_redis_client(test_settings)
    try:
        kwargs = client.connection_pool.connection_kwargs
        assert kwargs["socket_connect_timeout"] > 0
        assert kwargs["socket_timeout"] > 0
        assert kwargs["decode_responses"] is True
    finally:
        client.close()


def test_worker_heartbeat_guard_refreshes_during_slow_build(monkeypatch, test_settings):
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    test_settings.env_builder_heartbeat_ttl_seconds = 5
    test_settings.env_builder_heartbeat_interval_seconds = 1
    monkeypatch.setattr(env_worker, "_docker_daemon_ready", lambda _s: (True, "ok"))

    with env_worker.WorkerHeartbeatGuard(redis_client, test_settings, owner_id="hb-worker"):
        time.sleep(1.3)

    status = read_heartbeat(redis_client, test_settings)
    assert status["status"] == "healthy"
    assert status["ttl_seconds"] > 0


def test_v2_fallback_errors_and_reconcile_heal_stuck_building_drafts(
    db_session_factory, test_settings, monkeypatch
):
    settings = _configure_v2_settings(test_settings)
    redis_client = fakeredis.FakeRedis(decode_responses=True)

    with db_session_factory() as db:
        # Case 1: unhandled exception in run_once for V2 job must release EnvironmentDraft via _fail_v2
        p1 = EnvironmentProfile(slug="v2-fallback", display_name="V2 Fallback", status="active")
        db.add(p1)
        db.flush()
        db.add(
            EnvironmentDraft(
                profile_id=p1.id,
                revision=1,
                state="editing",
                python_version="3.12",
                minimum_memory_mb=256,
                requested_spec={"schema_version": 1, "python_packages": [], "system_packages": []},
            )
        )
        db.commit()
        ver1, job1 = start_draft_build(db, p1.id, actor_id=None, settings=settings)
        redis_client.rpush(settings.env_build_queue_name, json.dumps({"type": "env_build", "version_id": ver1.id}))

        def boom(*_a, **_kw):
            raise RuntimeError("unexpected boom")

        monkeypatch.setattr(env_worker, "process_build", boom)
        assert env_worker.run_once(db, redis_client, settings, "worker-err") is True
        db.expire_all()
        assert db.get(EnvironmentBuildJob, job1.id).status == "failed"
        assert db.get(EnvironmentVersion, ver1.id).status == "failed"
        d1 = db.get(EnvironmentDraft, p1.id)
        assert d1.state == "failed"
        assert d1.active_build_job_id is None

        # Case 2: reconcile_build_state heals stuck EnvironmentDraft(state="building") with terminal active_build_job
        p2 = EnvironmentProfile(slug="v2-stuck-fail", display_name="V2 Stuck Fail", status="active")
        p3 = EnvironmentProfile(slug="v2-stuck-ok", display_name="V2 Stuck OK", status="active")
        db.add_all([p2, p3])
        db.flush()
        for p in (p2, p3):
            db.add(
                EnvironmentDraft(
                    profile_id=p.id,
                    revision=1,
                    state="editing",
                    python_version="3.12",
                    minimum_memory_mb=256,
                    requested_spec={"schema_version": 1, "python_packages": [], "system_packages": []},
                )
            )
        db.commit()
        ver2, job2 = start_draft_build(db, p2.id, actor_id=None, settings=settings)
        ver3, job3 = start_draft_build(db, p3.id, actor_id=None, settings=settings)
        # Simulate version/job already terminal while draft remained stuck in "building"
        job2.status = "failed"
        ver2.status = "failed"
        job3.status = "succeeded"
        ver3.status = "available"
        ver3.image_digest = "registry.example/dai-env@sha256:" + "a" * 64
        db.commit()

        stats = env_worker.reconcile_build_state(db, settings, redis_client=redis_client)
        assert stats["drafts_healed"] == 2
        db.expire_all()
        d2 = db.get(EnvironmentDraft, p2.id)
        d3 = db.get(EnvironmentDraft, p3.id)
        assert d2.state == "failed" and d2.active_build_job_id is None
        assert d3.state == "ready" and d3.active_build_job_id is None


def test_v2_container_names_include_unique_suffix(monkeypatch, test_settings):
    settings = _configure_v2_settings(test_settings)
    manifest = canonical_v2_manifest(
        base_image_ref=settings.env_python_base_images["3.12"],
        python_version="3.12",
        minimum_memory_mb=256,
        requested_spec={"schema_version": 1, "python_packages": [], "system_packages": []},
        settings=settings,
    )
    prefix_sha = manifest["manifest_sha256"][:20]

    resolve_names = []
    report_b64 = __import__("base64").b64encode(json.dumps({"install": []}).encode()).decode()

    def fake_resolve_run(command, **kwargs):
        resolve_names.append(command[command.index("--name") + 1])
        return SimpleNamespace(returncode=0, stdout=f"DAI_PIP_REPORT_BASE64={report_b64}\n", stderr="")

    monkeypatch.setattr("app.services.environment_builder_v2._run_capture", fake_resolve_run)
    _resolve_in_base_image(manifest, settings, timeout=5)
    _resolve_in_base_image(manifest, settings, timeout=5)
    assert len(resolve_names) == 2
    assert resolve_names[0] != resolve_names[1]
    assert all(n.startswith(f"dai-v2-resolve-{prefix_sha}-") for n in resolve_names)

    validate_names = []
    val_b64 = __import__("base64").b64encode(
        json.dumps({"imports": ["ipykernel", "pytest"], "pip_check": {"ok": True}, "apt": []}).encode()
    ).decode()

    def fake_val_run(command, **kwargs):
        if command[1] == "run":
            validate_names.append(command[command.index("--name") + 1])
            return SimpleNamespace(returncode=0, stdout=f"DAI_VALIDATION_BASE64={val_b64}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"Id": "sha256:" + "a" * 64, "Size": 100}), stderr="")

    monkeypatch.setattr("app.services.environment_builder_v2._run_capture", fake_val_run)
    _validate_image("dai-env:test", manifest, settings, timeout=5)
    _validate_image("dai-env:test", manifest, settings, timeout=5)
    assert len(validate_names) == 2
    assert validate_names[0] != validate_names[1]
    assert all(n.startswith(f"dai-v2-validate-{prefix_sha}-") for n in validate_names)


def test_process_v2_build_captures_fresh_completion_time_and_recover_commits_before_wakeup(
    db_session_factory, test_settings, monkeypatch
):
    settings = _configure_v2_settings(test_settings)
    t_start = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
    t_end = t_start + timedelta(minutes=3)

    with db_session_factory() as db:
        p = EnvironmentProfile(slug="time-v2", display_name="Time V2", status="active")
        db.add(p)
        db.flush()
        db.add(
            EnvironmentDraft(
                profile_id=p.id,
                revision=1,
                state="editing",
                python_version="3.12",
                minimum_memory_mb=256,
                requested_spec={"schema_version": 1, "python_packages": [], "system_packages": []},
            )
        )
        db.commit()
        ver, job = start_draft_build(db, p.id, actor_id=None, settings=settings)
        assert env_worker.claim_build_job(db, job.id, "worker-t", t_start) is True

        clock = {"now": t_start}
        monkeypatch.setattr(env_worker, "utc_now", lambda: clock["now"])

        def fake_v2_build(*_a, **_kw):
            clock["now"] = t_end
            return V2BuildResult(
                image_digest="registry.example/dai-env@sha256:" + "c" * 64,
                image_size_bytes=512,
                resolved_spec={"schema_version": 1, "python_lock": [], "system_packages": []},
                result_summary={"image_size_bytes": 512},
                dockerfile_sha256="d" * 64,
            )

        monkeypatch.setattr(env_worker, "execute_v2_build", fake_v2_build)
        assert env_worker.process_build(db, settings, "worker-t", job.id) == "succeeded"
        db.expire_all()
        saved_job = db.get(EnvironmentBuildJob, job.id)
        saved_ver = db.get(EnvironmentVersion, ver.id)
        assert as_utc(saved_job.finished_at) == t_end
        assert as_utc(saved_ver.available_at) == t_end
        assert as_utc(saved_job.finished_at) > as_utc(saved_job.started_at)

    # DB-18: recover_stale_builds emits Redis wakeup AFTER db.commit()
    with db_session_factory() as db:
        p2 = EnvironmentProfile(slug="wakeup-order", display_name="Wakeup Order", status="active")
        db.add(p2)
        db.flush()
        v2 = EnvironmentVersion(
            profile_id=p2.id,
            version_number=1,
            status="building",
            base_image_ref="python:3.12-slim",
            minimum_memory_mb=256,
            manifest_sha256="x" * 64,
        )
        db.add(v2)
        db.flush()
        stale_job = EnvironmentBuildJob(
            environment_version_id=v2.id,
            status="building",
            attempt_number=1,
            worker_id="dead-w",
            lease_token="tok",
            started_at=t_start,
            lease_until=t_start + timedelta(seconds=10),
        )
        db.add(stale_job)
        db.commit()

        events: list[str] = []
        orig_commit = db.commit

        def tracked_commit():
            events.append("commit")
            return orig_commit()

        def tracked_wakeup(_redis, _settings, version_id):
            events.append(f"wakeup:{version_id}")
            return True

        monkeypatch.setattr(db, "commit", tracked_commit)
        monkeypatch.setattr(env_worker, "_enqueue_build_wakeup", tracked_wakeup)
        stats = env_worker.recover_stale_builds(
            db, settings, t_start + timedelta(seconds=60), redis_client=fakeredis.FakeRedis()
        )
        assert stats["requeued"] == 1
        assert events == ["commit", f"wakeup:{v2.id}"]


# ═══════════════════════════════════════════════════════════════
# DB-14(4): Legacy create_build_job / retry_build_job active guard
# ═══════════════════════════════════════════════════════════════


def test_legacy_retry_build_job_rejects_when_active_job_exists(db_session_factory, test_settings):
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    with db_session_factory() as db:
        p = EnvironmentProfile(slug="db14-prof", display_name="DB14", status="active")
        db.add(p)
        db.flush()
        v = EnvironmentVersion(
            profile_id=p.id,
            version_number=1,
            status="failed",
            base_image_ref="python:3.12-slim",
            minimum_memory_mb=256,
            manifest_sha256="z" * 64,
        )
        db.add(v)
        db.flush()
        failed_job = EnvironmentBuildJob(environment_version_id=v.id, status="failed", attempt_number=1)
        active_job = EnvironmentBuildJob(environment_version_id=v.id, status="queued", attempt_number=2)
        db.add_all([failed_job, active_job])
        db.commit()

        with pytest.raises(HTTPException) as exc_info:
            environment_service.retry_build_job(db, failed_job.id, actor_id=None, settings=test_settings, redis_client=redis_client)
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "BUILD_ALREADY_ACTIVE"

        # IntegrityError during commit translates cleanly to 409 BUILD_ALREADY_ACTIVE
        db.delete(active_job)
        db.commit()
        with patch.object(db, "commit", side_effect=IntegrityError("dup", {}, Exception("dup"))):
            with pytest.raises(HTTPException) as exc_info2:
                environment_service.create_build_job(db, v.id, actor_id=None)
            assert exc_info2.value.status_code == 409
            assert exc_info2.value.detail["code"] == "BUILD_ALREADY_ACTIVE"


# ═══════════════════════════════════════════════════════════════
# UI-29: Per-job can_retry on _v2_build_read
# ═══════════════════════════════════════════════════════════════


def test_v2_builds_list_computes_per_job_can_retry(client, db_session_factory, test_settings, redis_client):
    settings = _configure_v2_settings(test_settings)
    redis_client.set(
        settings.env_builder_heartbeat_key,
        '{"owner_id":"test","updated_at":1}',
        ex=30,
    )
    create_user(db_session_factory, "ui29-admin", "admin")
    tok, _ = login(client, "ui29-admin")
    headers = auth_header(tok)

    with db_session_factory() as db:
        p = EnvironmentProfile(slug="ui29-env", display_name="UI29 Env", status="active")
        db.add(p)
        db.flush()
        db.add(
            EnvironmentDraft(
                profile_id=p.id,
                revision=1,
                state="editing",
                python_version="3.12",
                minimum_memory_mb=256,
                requested_spec={"schema_version": 1, "python_packages": [], "system_packages": []},
            )
        )
        db.commit()
        # v1 succeeds and is published
        v1, j1 = start_draft_build(db, p.id, actor_id=None, settings=settings)
        j1.status = "succeeded"
        j1.phase = "done"
        v1.status = "available"
        v1.image_digest = "registry.example/dai-env@sha256:" + "1" * 64
        d = db.get(EnvironmentDraft, p.id)
        d.state = "ready"
        d.active_build_job_id = None
        db.commit()
        publish_version(db, p.id, version_id=v1.id, expected_current_version_id=None, actor_id=None)

        # Create a new draft with a change -> v2 fails twice (j2_old historical, j2_latest retryable)
        draft = create_or_get_draft(db, p.id, actor_id=None, settings=settings)
        save_draft(
            db,
            p.id,
            revision=draft.revision,
            python_version="3.11",
            minimum_memory_mb=256,
            requested_spec={"schema_version": 1, "python_packages": [], "system_packages": []},
            actor_id=None,
        )
        v2, j2_old = start_draft_build(db, p.id, actor_id=None, settings=settings)
        j2_old.status = "failed"
        j2_old.phase = "done"
        v2.status = "failed"
        d = db.get(EnvironmentDraft, p.id)
        d.state = "failed"
        d.active_build_job_id = None
        db.commit()

        _, j2_latest = start_draft_build(db, p.id, actor_id=None, settings=settings)
        j2_latest.status = "failed"
        j2_latest.phase = "done"
        v2.status = "failed"
        d = db.get(EnvironmentDraft, p.id)
        d.state = "failed"
        d.active_build_job_id = None
        db.commit()
        j1_id, j2_old_id, j2_latest_id = j1.id, j2_old.id, j2_latest.id

    resp = client.get(f"{API}/environments/builds", headers=headers)
    assert resp.status_code == 200, resp.text
    by_id = {item["id"]: item for item in resp.json()}
    assert by_id[j1_id]["capabilities"]["can_retry"] is False
    assert by_id[j2_old_id]["capabilities"]["can_retry"] is False
    assert by_id[j2_latest_id]["capabilities"]["can_retry"] is True


# ═══════════════════════════════════════════════════════════════
# RT-08 / DB-16: Storage reconcile, check_integrity, and GC
# ═══════════════════════════════════════════════════════════════


def test_storage_deleted_and_failed_objects_do_not_loop_or_flag_missing(db_session_factory, tmp_path):
    backend = LocalFilesystemStorage(tmp_path / "storage")
    storage = StorageService({StorageArea.COVERS: backend}, backend_name="local")
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    old_ts = now - timedelta(days=3)

    with db_session_factory() as db:
        # 1. Properly deleted StorageObject with physical file gone -> consistent OK, 0 reconcile findings
        deleted_obj = StorageObject(
            namespace="course-covers",
            object_key="covers/1/already-deleted.png",
            backend="local",
            status=StorageObjectStatus.DELETED.value,
            size_bytes=10,
            metadata_json={"storage_area": "covers"},
            deleted_at=old_ts,
        )
        # 2. Failed StorageObject with physical bytes ALREADY gone -> consistent OK, 0 reconcile findings
        failed_gone = StorageObject(
            namespace="course-covers",
            object_key="covers/2/failed-gone.png",
            backend="local",
            status=StorageObjectStatus.FAILED.value,
            size_bytes=10,
            metadata_json={"storage_area": "covers"},
        )
        # 3. Stale failed StorageObject WITH physical bytes -> STALE_FAILED -> GC deletes & marks deleted -> 0 findings after
        stale_key = "covers/3/stale-failed.png"
        storage.put(StorageArea.COVERS, stale_key, BytesIO(b"orphan-bytes"))
        stale_failed = StorageObject(
            namespace="course-covers",
            object_key=stale_key,
            backend="local",
            status=StorageObjectStatus.FAILED.value,
            size_bytes=12,
            sha256=hashlib.sha256(b"orphan-bytes").hexdigest(),
            metadata_json={"storage_area": "covers"},
        )
        db.add_all([deleted_obj, failed_gone, stale_failed])
        db.commit()
        failed_gone.updated_at = old_ts
        stale_failed.updated_at = old_ts
        db.commit()

        obj_svc = StorageObjectService(db, storage)
        rep_del = obj_svc.check_integrity(deleted_obj.id, area=StorageArea.COVERS)
        assert rep_del.status == StorageIntegrityStatus.OK.value
        assert rep_del.is_consistent is True
        assert rep_del.physical_exists is False

        rep_fail = obj_svc.check_integrity(failed_gone.id, area=StorageArea.COVERS)
        assert rep_fail.status == StorageIntegrityStatus.OK.value
        assert rep_fail.is_consistent is True
        assert rep_fail.physical_exists is False

        reconciler = StorageReconcileService(
            db, storage, quarantine_retention=timedelta(days=1), stale_failed_after=timedelta(days=1)
        )
        scan1 = reconciler.scan(now=now, dry_run=False)
        assert [(f.kind, f.object_key) for f in scan1.findings] == [
            (StorageFindingKind.STALE_FAILED.value, stale_key)
        ]

        q_row = db.scalar(select(StorageQuarantine))
        q_row.quarantine_until = now - timedelta(seconds=1)
        db.commit()

        gc_res = StorageGarbageCollector(db, storage).collect(now=now, dry_run=False)
        assert gc_res.deleted_count == 1
        assert gc_res.resolved_count == 1
        assert not storage.exists(StorageArea.COVERS, stale_key)
        db.refresh(stale_failed)
        db.refresh(q_row)
        assert stale_failed.status == StorageObjectStatus.DELETED.value
        assert stale_failed.deleted_at is not None
        assert q_row.status == StorageQuarantineStatus.RESOLVED.value

        # Subsequent reconcile produces 0 findings and never re-opens the resolved quarantine
        scan2 = reconciler.scan(now=now + timedelta(days=2), dry_run=False)
        assert scan2.findings == ()
        db.refresh(q_row)
        assert q_row.status == StorageQuarantineStatus.RESOLVED.value


# ═══════════════════════════════════════════════════════════════
# UI-33: Password reset preview persists selection scope
# ═══════════════════════════════════════════════════════════════


def test_reset_preview_persists_scope_fields(client, db_session_factory, test_settings):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    admin = create_user(db_session_factory, "ui33-admin", "admin")
    s1 = create_user(db_session_factory, "ui33-s1", "student", real_name="学生一")
    s2 = create_user(db_session_factory, "ui33-s2", "student", real_name="学生二")
    with db_session_factory() as db:
        major = Major(code="AI", name="人工智能")
        db.add(major)
        db.flush()
        klass = AdministrativeClass(major_id=major.id, entry_year=2026, code="AI2601", name="智科2601")
        db.add(klass)
        db.flush()
        db.add(
            AdministrativeClassMembership(
                administrative_class_id=klass.id,
                student_id=s1.id,
                active_student_id=s1.id,
                joined_at=utc_now(),
            )
        )
        db.commit()
        klass_id = klass.id

    headers = auth_header(login(client, admin.username)[0])

    by_ids = client.post(
        f"{API}/admin/password-resets/preview",
        headers=headers,
        json={"student_ids": [s2.id, s1.id]},
    )
    assert by_ids.status_code == 200, by_ids.text
    assert by_ids.json()["scope"] == {"student_ids": sorted([s1.id, s2.id])}

    by_class = client.post(
        f"{API}/admin/password-resets/preview",
        headers=headers,
        json={"administrative_class_id": klass_id},
    )
    assert by_class.status_code == 200, by_class.text
    assert by_class.json()["scope"] == {"administrative_class_id": klass_id}

    by_filter = client.post(
        f"{API}/admin/password-resets/preview",
        headers=headers,
        json={"all_matching": True, "q": "学生一", "status_filter": "active"},
    )
    assert by_filter.status_code == 200, by_filter.text
    assert by_filter.json()["scope"] == {"all_matching": True, "q": "学生一", "status_filter": "active"}

    detail = client.get(f"{API}/admin/batches/{by_filter.json()['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["scope"] == {"all_matching": True, "q": "学生一", "status_filter": "active"}


# ═══════════════════════════════════════════════════════════════
# RT-14: Empty settings.log_dir must not read CWD
# ═══════════════════════════════════════════════════════════════


def test_admin_logs_empty_log_dir_does_not_read_cwd(client, app, db_session_factory, tmp_path, monkeypatch):
    from app.config import get_settings

    admin = create_user(db_session_factory, "rt14-admin", "admin")
    headers = auth_header(login(client, admin.username)[0])

    # Place a fake dai-api.log directly in CWD
    (tmp_path / "dai-api.log").write_text(
        json.dumps({"ts": "2026-12-26T10:00:00+00:00", "level": "ERROR", "message": "cwd-leak"}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    base = app.dependency_overrides[get_settings]()
    for empty_val in ("", "   "):
        merged = Settings(**{**base.model_dump(), "log_dir": empty_val})
        app.dependency_overrides[get_settings] = lambda m=merged: m
        r = client.get(f"{API}/admin/logs", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body == {
            "items": [],
            "total": 0,
            "source": "api",
            "rotated": None,
            "file": None,
            "file_size": 0,
        }


# ═══════════════════════════════════════════════════════════════
# DB-19: Alembic 20261222_0001 downgrade checks OCTET_LENGTH
# ═══════════════════════════════════════════════════════════════


def test_alembic_20261222_downgrade_checks_octet_length_in_bytes(monkeypatch):
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "20261222_0001_production_audit_fixes.py"
    )
    spec = importlib.util.spec_from_file_location("mig_20261222", migration_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    executed_sql: list[str] = []

    class FakeBind:
        dialect = SimpleNamespace(name="mysql")

        def scalar(self, stmt):
            sql = str(stmt)
            executed_sql.append(sql)
            # The first candidate fits. The second contains a multibyte value
            # beyond the TEXT limit, so no column should have been altered.
            return 1 if "`oversized`" in sql else None

    class FakeInspector:
        def get_columns(self, table):
            accounting_columns = {
                "practice_submissions": ("ai_reserved_tokens", "ai_price_per_1k", "ai_actual_tokens", "ai_settled_at"),
                "code_grades": ("ai_token_usage",),
            }
            if table in accounting_columns:
                return [{"name": name} for name in accounting_columns[table]]
            assert table == "lessons"
            return [{"name": name, "type": mod.mysql.MEDIUMTEXT()} for name in ("fits", "oversized")]

    monkeypatch.setattr(mod, "_WIDE_TEXT_COLUMNS", (("lessons", "oversized", True), ("lessons", "fits", True)))
    monkeypatch.setattr(mod.op, "get_bind", lambda: FakeBind())
    monkeypatch.setattr(mod.op, "alter_column", lambda *a, **kw: pytest.fail("altered before preflight finished"))
    monkeypatch.setattr(mod.op, "drop_column", lambda *a, **kw: pytest.fail("dropped before preflight finished"))
    monkeypatch.setattr(mod.sa, "inspect", lambda _bind: FakeInspector())
    with pytest.raises(RuntimeError, match=r"lessons\.oversized.*65535 bytes"):
        mod.downgrade()
    # Both accounting checks must happen before the unchanged wide-text byte checks.
    assert len(executed_sql) == 4
    assert "FROM practice_submissions" in executed_sql[0]
    assert "FROM code_grades" in executed_sql[1]
    assert all("IS NOT NULL" in sql for sql in executed_sql[:2])
    text_checks = executed_sql[2:]
    assert "`fits`" in text_checks[0] and "`oversized`" in text_checks[1]
    assert all("> 65535" in sql for sql in text_checks)
    assert all("OCTET_LENGTH" in sql and "CHAR_LENGTH" not in sql for sql in text_checks)
