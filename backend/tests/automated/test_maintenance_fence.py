"""专项 08.2 维护停写后端完整性回归。

覆盖控制面冷启动故障、缓存中断/维护进程重启、代次与并发切换、
路径白名单边界、GET 会话自动交卷、GET 通知物化、后台扫描暂停、
任务恢复写入受限以及在考保存/交卷边界。
"""
from __future__ import annotations

import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from conftest import (
    auth_header, create_course_db, create_user, login, make_submission,
)
from app.models import (
    Announcement, ExamSubmission, Notification, OpsMaintenanceControl,
    OpsTaskRecoveryAudit, Submission, User,
)
from app.services import maintenance_service, task_recovery_service
from app.services.time_utils import utc_now
from teaching_test_support import grant_course_students

API = "/api/v1"


def test_control_plane_cold_start_failure_fails_closed_and_recovers(
    client, monkeypatch, db_session_factory, test_settings
):
    maintenance_service.reset_cache()

    def broken_session_factory():
        raise RuntimeError("control plane unavailable")

    monkeypatch.setattr("app.database.SessionLocal", broken_session_factory)
    status = maintenance_service.current_maintenance_state(test_settings)
    assert status["state"] == maintenance_service.UNKNOWN_STATE
    assert maintenance_service.consumption_paused(test_settings) is True
    blocked = maintenance_service.write_block_for_request(
        test_settings, "/api/v1/judge/submissions"
    )
    assert blocked is not None and blocked["state"] == maintenance_service.UNKNOWN_STATE
    # Even in-exam paths fail closed when the control plane has never been read.
    assert maintenance_service.write_block_for_request(
        test_settings, "/api/v1/exams/1/answers"
    ) is not None
    # Minimal control / auth / health paths stay available.
    for path in (
        "/api/v1/admin/maintenance/status",
        "/api/v1/admin/monitoring/overview",
        "/api/v1/auth/login",
        "/api/v1/health/live",
        "/api/v1/health/ready",
        "/health",
    ):
        assert maintenance_service.write_block_for_request(test_settings, path) is None, path
    # Fake settings used by hot-path worker unit tests still bypass the DB.
    fake = SimpleNamespace()
    assert maintenance_service.current_maintenance_state(fake)["state"] == "normal"
    assert maintenance_service.consumption_paused(fake) is False
    assert maintenance_service.write_block_for_request(fake, "/api/v1/judge/submissions") is None

    # HTTP middleware returns the recognizable maintenance receipt on failure.
    middleware_blocked = client.post(f"{API}/judge/submissions", json={})
    assert middleware_blocked.status_code == 503, middleware_blocked.text
    assert middleware_blocked.headers.get("Retry-After") == "30"
    assert middleware_blocked.json()["detail"]["code"] == "MAINTENANCE_IN_PROGRESS"
    assert middleware_blocked.json()["detail"]["fields"]["maintenance"]["state"] == "unknown"

    monkeypatch.undo()
    maintenance_service.reset_cache()
    assert maintenance_service.current_maintenance_state(test_settings)["state"] == "normal"
    assert maintenance_service.consumption_paused(test_settings) is False
    assert maintenance_service.write_block_for_request(
        test_settings, "/api/v1/judge/submissions"
    ) is None
    assert db_session_factory  # keeps fixture wiring explicit


def test_maintenance_state_survives_cache_reset_and_control_plane_outage(
    monkeypatch, db_session_factory, test_settings
):
    maintenance_service.reset_cache()
    with db_session_factory() as db:
        created = maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="freeze_new", reason="升级演练",
        )
    assert created["state"] == "freeze_new" and created["generation"] == 1

    # Cache loss / process restart: DB remains authoritative.
    maintenance_service.reset_cache()
    restored = maintenance_service.current_maintenance_state(test_settings)
    assert restored["state"] == "freeze_new" and restored["generation"] == 1
    assert maintenance_service.write_block_for_request(
        test_settings, "/api/v1/judge/submissions"
    )["state"] == "freeze_new"

    # A control-plane outage after warm cache retains the last known freeze.
    def broken_session_factory():
        raise RuntimeError("control plane unavailable")

    monkeypatch.setattr("app.database.SessionLocal", broken_session_factory)
    maintenance_service._CACHE["at"] = 0.0
    retained = maintenance_service.current_maintenance_state(test_settings)
    assert retained["state"] == "freeze_new"

    monkeypatch.undo()
    maintenance_service.reset_cache()
    with db_session_factory() as db:
        resumed = maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="normal", reason="恢复业务",
        )
    assert resumed["state"] == "normal" and resumed["generation"] == 2
    maintenance_service.reset_cache()
    assert maintenance_service.write_block_for_request(
        test_settings, "/api/v1/judge/submissions"
    ) is None
    assert maintenance_service.consumption_paused(test_settings) is False


def test_maintenance_generation_and_concurrent_transitions(db_session_factory, test_settings):
    maintenance_service.reset_cache()

    with db_session_factory() as db:
        with pytest.raises(HTTPException) as invalid_skip:
            maintenance_service.transition(
                db, settings=test_settings, actor=None,
                target_state="migrating", reason="跳过状态",
            )
        assert invalid_skip.value.status_code == 409
        first = maintenance_service.transition(
            db, settings=test_settings, actor=None, target_state="freeze_new",
            reason="开始维护", expected_generation=0,
        )
    assert first["state"] == "freeze_new" and first["generation"] == 1

    with db_session_factory() as db:
        for target in ("quiesced", "migrating"):
            with pytest.raises(HTTPException) as invalid_jump:
                maintenance_service.transition(
                    db, settings=test_settings, actor=None,
                    target_state=target, reason="不合规跳转",
                )
            assert invalid_jump.value.status_code == 409
        with pytest.raises(HTTPException) as stale_confirm:
            maintenance_service.confirm_generation(
                db, settings=test_settings, role="api", expected_generation=99,
            )
        assert stale_confirm.value.status_code == 409
        confirmed = maintenance_service.confirm_generation(
            db, settings=test_settings, role="api", expected_generation=1,
        )
        assert confirmed["recorded"] is True and confirmed["generation"] == 1

    barrier = threading.Barrier(2, timeout=10)
    outcomes: list[tuple] = []

    def attempt_transition():
        with db_session_factory() as db:
            barrier.wait()
            try:
                result = maintenance_service.transition(
                    db, settings=test_settings, actor=None,
                    target_state="in_flight", reason="并发切换",
                    expected_generation=1,
                )
                outcomes.append(("ok", result["generation"], result["state"]))
            except HTTPException as exc:
                outcomes.append(("error", exc.status_code))
            except Exception as exc:  # pragma: no cover - failure diagnostics
                outcomes.append(("unexpected", type(exc).__name__, str(exc)))

    threads = [threading.Thread(target=attempt_transition) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert sum(1 for item in outcomes if item[0] == "ok") == 1, outcomes
    assert any(item[0] == "error" and item[1] == 409 for item in outcomes), outcomes

    with db_session_factory() as db:
        active = db.query(OpsMaintenanceControl).filter_by(state="in_flight").all()
        assert len(active) == 1 and active[0].generation == 2
        quiesced = maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="quiesced", reason="业务静止",
        )
        assert quiesced["generation"] == 3
        migrating = maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="migrating", reason="迁移切换",
        )
        assert migrating["generation"] == 4
        resumed = maintenance_service.transition(
            db, settings=test_settings, actor=None, target_state="normal",
            reason="恢复业务", expected_generation=4,
        )
        assert resumed["state"] == "normal" and resumed["generation"] == 5

    # New operations never reset generation; stale expectations are rejected.
    maintenance_service.reset_cache()
    normal_status = maintenance_service.current_maintenance_state(test_settings)
    assert normal_status["state"] == "normal" and normal_status["generation"] == 5
    with db_session_factory() as db:
        with pytest.raises(HTTPException) as stale_new:
            maintenance_service.transition(
                db, settings=test_settings, actor=None, target_state="freeze_new",
                reason="过期代次", expected_generation=1,
            )
        assert stale_new.value.status_code == 409
        renewed = maintenance_service.transition(
            db, settings=test_settings, actor=None, target_state="freeze_new",
            reason="下一轮维护", expected_generation=5,
        )
        assert renewed["state"] == "freeze_new" and renewed["generation"] == 6
        # Concurrent confirmations from different roles must not clobber note JSON.
        maintenance_service.confirm_generation(db, settings=test_settings, role="judge")
        maintenance_service.confirm_generation(db, settings=test_settings, role="ai")
        status = maintenance_service.get_maintenance_status(db, test_settings)
        assert {"judge", "ai"} <= {c["role"] for c in status["confirmations"]}


def test_maintenance_whitelist_is_exact_and_exam_continuation_is_scoped(
    db_session_factory, test_settings
):
    maintenance_service.reset_cache()
    with db_session_factory() as db:
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="freeze_new", reason="白名单测试",
        )

    exempt_paths = (
        "/api/v1/admin/maintenance/status",
        "/api/v1/admin/maintenance/transition",
        "/api/v1/admin/monitoring/overview",
        "/api/v1/admin/alerts/rules",
        "/api/v1/admin/task-recovery/preview",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/health/live",
        "/api/v1/health/ready",
        "/health",
    )
    for path in exempt_paths:
        assert maintenance_service.write_block_for_request(test_settings, path) is None, path

    blocked_paths = (
        "/api/v1/admin/maintenance-evil/status",
        "/api/v1/admin/monitoringx/overview",
        "/api/v1/admin/alerts-evil",
        "/api/v1/admin/task-recovery/execute",
        "/api/v1/auth/register",
        "/api/v1/auth/other",
        "/api/v1/health/live-extra",
    )
    for path in blocked_paths:
        assert maintenance_service.write_block_for_request(test_settings, path) is not None, path

    continuation_paths = (
        "/api/v1/exams/12/answers",
        "/api/v1/exams/12/answers/34",
        "/api/v1/exams/12/submit",
        "/api/v1/exams/12/takeover",
        "/api/v1/exams/12/review-release",
        "/api/v1/exams/12/submissions/34/extend",
        "/api/v1/exams/12/submissions/34/force-submit",
    )
    for path in continuation_paths:
        assert maintenance_service.write_block_for_request(test_settings, path) is None, path

    blocked_exam_paths = (
        "/api/v1/exams/12/grades/34/answers/56/score",
        "/api/v1/exams/12/submissions/34/retry",
        "/api/v1/exams/12/questions",
        "/api/v1/exams/12/start",
        "/api/v1/exams/12",
        "/api/v1/exams/12/answers/not-a-number",
    )
    for path in blocked_exam_paths:
        assert maintenance_service.write_block_for_request(test_settings, path) is not None, path

    with db_session_factory() as db:
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="in_flight", reason="在途",
        )
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="quiesced", reason="静止",
        )
    for path in continuation_paths:
        assert maintenance_service.write_block_for_request(test_settings, path) is not None, path


def test_get_exam_session_auto_submit_respects_maintenance(client, db_session_factory):
    create_user(db_session_factory, "mf_exam_admin", "admin")
    create_user(db_session_factory, "mf_exam_teacher", "teacher")
    create_user(db_session_factory, "mf_exam_student", "student")
    admin_token, _ = login(client, "mf_exam_admin")
    teacher_token, _ = login(client, "mf_exam_teacher")
    student_token, _ = login(client, "mf_exam_student")
    admin_headers = auth_header(admin_token)
    teacher_headers = auth_header(teacher_token)
    student_headers = auth_header(student_token)

    course_id = create_course_db(
        db_session_factory, teacher_username="mf_exam_teacher",
        title="维护会话课程", status="published", visibility="public",
    )
    now = utc_now()
    created = client.post(f"{API}/exams", headers=teacher_headers, json={
        "course_id": course_id,
        "title": "维护期间到期考试",
        "duration_minutes": 30,
        "start_at": (now - timedelta(minutes=5)).isoformat(),
        "end_at": (now + timedelta(minutes=30)).isoformat(),
        "timing_mode": "unified",
    })
    assert created.status_code == 201, created.text
    exam_id = created.json()["id"]
    grant_course_students(db_session_factory, course_id, ["mf_exam_student"])
    question = client.post(f"{API}/exams/{exam_id}/questions", headers=teacher_headers, json={
        "question_type": "single_choice", "prompt": "2 + 2 = ?",
        "options": {"A": "4", "B": "5"}, "correct_answer": {"correct": ["A"]}, "points": 10,
    })
    assert question.status_code == 201, question.text
    published = client.patch(
        f"{API}/exams/{exam_id}", headers=teacher_headers, json={"status": "published"},
    )
    assert published.status_code == 200, published.text

    started = client.post(f"{API}/exams/{exam_id}/start", headers=student_headers)
    assert started.status_code == 201, started.text
    with db_session_factory() as db:
        submission = db.query(ExamSubmission).filter_by(exam_id=exam_id).one()
        submission_id = submission.id
        submission.expires_at = utc_now() - timedelta(minutes=1)
        db.commit()

    for target in ("freeze_new", "in_flight", "quiesced"):
        transition = client.post(f"{API}/admin/maintenance/transition", headers=admin_headers, json={
            "target_state": target, "reason": "维护演练",
        })
        assert transition.status_code == 200, transition.text

    blocked_save = client.put(f"{API}/exams/{exam_id}/answers", headers=student_headers, json={
        "expected_write_generation": 1, "answers": [],
    })
    assert blocked_save.status_code == 503, blocked_save.text
    blocked_submit = client.post(f"{API}/exams/{exam_id}/submit", headers=student_headers, json={
        "expected_write_generation": 1,
    })
    assert blocked_submit.status_code == 503, blocked_submit.text

    # GET session remains readable but must not trigger auto-submit while frozen.
    frozen_session = client.get(f"{API}/exams/{exam_id}/session", headers=student_headers)
    assert frozen_session.status_code == 200, frozen_session.text
    with db_session_factory() as db:
        assert db.get(ExamSubmission, submission_id).status == "started"

    resumed = client.post(f"{API}/admin/maintenance/transition", headers=admin_headers, json={
        "target_state": "normal", "reason": "恢复业务",
    })
    assert resumed.status_code == 200, resumed.text
    live_session = client.get(f"{API}/exams/{exam_id}/session", headers=student_headers)
    assert live_session.status_code == 200, live_session.text
    with db_session_factory() as db:
        assert db.get(ExamSubmission, submission_id).status in (
            "grading", "graded", "review_required", "submitted",
        )


def test_get_notifications_skips_materialization_while_maintenance_active(
    client, db_session_factory
):
    admin = create_user(db_session_factory, "mf_notice_admin", "admin")
    teacher = create_user(db_session_factory, "mf_notice_teacher", "teacher")
    admin_token, _ = login(client, "mf_notice_admin")
    teacher_token, _ = login(client, "mf_notice_teacher")
    with db_session_factory() as db:
        db.add(Announcement(
            title="维护通知", content="维护期间的公告", scope="global",
            author_id=admin.id, published_at=utc_now() - timedelta(seconds=1),
        ))
        db.commit()

    maintenance_service.reset_cache()
    freeze = client.post(f"{API}/admin/maintenance/transition", headers=auth_header(admin_token), json={
        "target_state": "freeze_new", "reason": "通知物化检查",
    })
    assert freeze.status_code == 200, freeze.text

    frozen = client.get(f"{API}/notifications", headers=auth_header(teacher_token))
    assert frozen.status_code == 200, frozen.text
    with db_session_factory() as db:
        assert db.query(Notification).filter_by(recipient_id=teacher.id).count() == 0

    resume = client.post(f"{API}/admin/maintenance/transition", headers=auth_header(admin_token), json={
        "target_state": "normal", "reason": "恢复业务",
    })
    assert resume.status_code == 200, resume.text
    live = client.get(f"{API}/notifications", headers=auth_header(teacher_token))
    assert live.status_code == 200, live.text
    assert live.json()["total"] >= 1
    with db_session_factory() as db:
        assert db.query(Notification).filter_by(recipient_id=teacher.id).count() >= 1


def test_task_recovery_writes_blocked_during_maintenance(
    client, db_session_factory, test_settings
):
    create_user(db_session_factory, "mf_rec_admin", "admin")
    admin_token, _ = login(client, "mf_rec_admin")
    admin_headers = auth_header(admin_token)
    old = (utc_now() - timedelta(hours=1)).replace(tzinfo=None)
    submission_id = make_submission(db_session_factory)
    with db_session_factory() as db:
        submission = db.get(Submission, submission_id)
        submission.grading_status = "running"
        submission.status = "running"
        submission.claim_token = "old-token"
        submission.started_at = old
        submission.heartbeat_at = old
        submission.attempt_count = 1
        db.commit()

    maintenance_service.reset_cache()
    freeze = client.post(f"{API}/admin/maintenance/transition", headers=admin_headers, json={
        "target_state": "freeze_new", "reason": "恢复任务写入检查",
    })
    assert freeze.status_code == 200, freeze.text

    rejected = client.post(f"{API}/admin/task-recovery/execute", headers=admin_headers, json={
        "task_type": "judge_assignment", "task_id": submission_id, "action": "requeue",
        "reason": "维护期间尝试重排", "idempotency_key": "mf-maint-1",
    })
    assert rejected.status_code == 503, rejected.text
    assert rejected.json()["detail"]["code"] == "MAINTENANCE_IN_PROGRESS"
    assert rejected.json()["detail"]["fields"]["maintenance"]["state"] == "freeze_new"
    # Read-only preview remains available for diagnostics.
    preview = client.post(f"{API}/admin/task-recovery/preview", headers=admin_headers, json={
        "task_type": "judge_assignment", "task_id": submission_id, "action": "requeue",
    })
    assert preview.status_code == 200, preview.text

    with db_session_factory() as db:
        assert db.get(Submission, submission_id).grading_status == "running"
        assert db.query(OpsTaskRecoveryAudit).count() == 0
        actor = db.query(User).filter_by(username="mf_rec_admin").one()
        with pytest.raises(HTTPException) as direct_blocked:
            task_recovery_service.execute_recovery(
                db, task_type="judge_assignment", task_id=submission_id,
                action="requeue", actor=actor, reason="服务层直接调用",
                idempotency_key="mf-maint-direct", settings=test_settings,
            )
        assert direct_blocked.value.status_code == 503
        assert db.query(OpsTaskRecoveryAudit).count() == 0

    resume = client.post(f"{API}/admin/maintenance/transition", headers=admin_headers, json={
        "target_state": "normal", "reason": "恢复业务",
    })
    assert resume.status_code == 200, resume.text
    executed = client.post(f"{API}/admin/task-recovery/execute", headers=admin_headers, json={
        "task_type": "judge_assignment", "task_id": submission_id, "action": "requeue",
        "reason": "恢复后重排", "idempotency_key": "mf-maint-2",
    })
    assert executed.status_code == 200, executed.text
    assert executed.json()["after"]["grading_status"] == "queued"


def test_exam_service_writes_respect_maintenance_guard(
    db_session_factory, test_settings,
):
    from app.services import exam_service

    maintenance_service.reset_cache()
    with db_session_factory() as db:
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="freeze_new", reason="服务层检查",
        )
        with pytest.raises(HTTPException) as start_blocked:
            exam_service.start_exam(None, None, db, settings=test_settings)
        assert start_blocked.value.status_code == 503
        assert start_blocked.value.detail["code"] == "MAINTENANCE_IN_PROGRESS"
        # In-exam continuation remains allowed during freeze_new.
        with pytest.raises(HTTPException) as missing_exam:
            exam_service.save_answer(
                db, 0, 0, None, {}, expected_write_generation=1, settings=test_settings,
            )
        assert missing_exam.value.status_code == 404

        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="in_flight", reason="在途",
        )
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="quiesced", reason="静止",
        )
        for call in (
            lambda: exam_service.save_answer(
                db, 0, 0, None, {}, expected_write_generation=1, settings=test_settings,
            ),
            lambda: exam_service.save_answers_batch(
                db, None, None, [], expected_write_generation=1, settings=test_settings,
            ),
            lambda: exam_service.submit_exam(
                None, None, db, expected_write_generation=1, settings=test_settings,
            ),
            lambda: exam_service.takeover_exam_session(
                db, None, None, expected_write_generation=1, settings=test_settings,
            ),
            lambda: exam_service.extend_exam_submission(
                None, 5, None, db, settings=test_settings,
            ),
            lambda: exam_service.force_submit_exam_submission(
                None, None, db, settings=test_settings,
            ),
            lambda: exam_service.release_exam_review(None, None, db, settings=test_settings),
            lambda: exam_service.retry_exam_submission(
                0, [1], None, db, settings=test_settings,
            ),
        ):
            with pytest.raises(HTTPException) as blocked:
                call()
            assert blocked.value.status_code == 503
            assert blocked.value.detail["code"] == "MAINTENANCE_IN_PROGRESS"
        scan = exam_service.scan_expired_exams(db, utc_now(), settings=test_settings)
        assert scan["auto_submitted"] == 0 and scan["graded"] == 0


def test_background_scanner_pauses_while_quiesced(
    monkeypatch, db_session_factory, test_settings
):
    from app import main as app_main

    maintenance_service.reset_cache()
    with db_session_factory() as db:
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="freeze_new", reason="后台暂停检查",
        )
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="in_flight", reason="在途",
        )
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="quiesced", reason="静止",
        )
    monkeypatch.setattr(app_main, "SessionLocal", db_session_factory)
    scanned: list[int] = []
    monkeypatch.setattr(
        app_main, "scan_expired_exams",
        lambda db, now, **kwargs: scanned.append(1) or {},
    )
    assert app_main._scan_expired_exams_once("mf-owner", test_settings) is None
    assert scanned == []

    with db_session_factory() as db:
        maintenance_service.transition(
            db, settings=test_settings, actor=None,
            target_state="normal", reason="恢复业务",
        )
    assert app_main._scan_expired_exams_once("mf-owner", test_settings) == {}
    assert scanned == [1]


def test_consumption_paused_uses_worker_session_factory(db_session_factory):
    from app.config import Settings

    maintenance_service.reset_cache()
    unreachable = Settings(
        _env_file=None,
        database_url="mysql+pymysql://invalid:invalid@127.0.0.1:1/unreachable",
    )
    assert maintenance_service.consumption_paused(
        unreachable, session_factory=db_session_factory,
    ) is False

    with db_session_factory() as db:
        for state in ("freeze_new", "in_flight", "quiesced"):
            maintenance_service.transition(
                db, settings=unreachable, actor=None,
                target_state=state, reason="worker session_factory 检查",
            )
    maintenance_service.reset_cache()
    assert maintenance_service.consumption_paused(
        unreachable, session_factory=db_session_factory,
    ) is True

    def broken():
        raise RuntimeError("worker db down")

    assert maintenance_service.consumption_paused(
        unreachable, session_factory=broken,
    ) is True

