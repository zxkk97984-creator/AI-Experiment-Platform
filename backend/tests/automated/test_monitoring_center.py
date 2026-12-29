"""运行监控中心（专项 01）自动化回归。"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
from conftest import auth_header, create_user, login

from app.config import Settings
from app.models import (
    LabResourceLease, OpsInfraSample, OpsMetricBatch, OpsMetricBucket,
    OpsWorkerHeartbeat, Submission,
)
from app.services import monitoring_service, op_metrics
from app.services.worker_heartbeat import (
    WorkerHeartbeat, classify_worker_health, latest_worker_heartbeats,
)

API = "/api/v1"


def _admin_token(client, factory):
    create_user(factory, "mon_admin", "admin")
    create_user(factory, "mon_teacher", "teacher")
    token, _ = login(client, "mon_admin")
    teacher_token, _ = login(client, "mon_teacher")
    return token, teacher_token


def test_trend_combines_histograms_per_window_and_counts_all_gaps(db_session_factory):
    base = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    with db_session_factory() as db:
        for group, version, histogram in (
            ("login", "v1", [99, 0]), ("exam_save_batch", "v2", [0, 1]),
        ):
            db.add(OpsMetricBucket(
                instance_id="test", window_start=base.replace(tzinfo=None),
                granularity="minute", endpoint_group=group, version=version,
                requests=sum(histogram), histogram=histogram,
            ))
        db.commit()
        end = base + timedelta(hours=6)
        result = monitoring_service.query_api_trends(
            db, window_from=base + timedelta(seconds=13), window_to=end, now=end,
        )
        assert len(result["series"]) == 2
        assert len(result["windows"]) == 1
        point = result["windows"][0]
        assert point["requests"] == 100
        assert point["latency_ms"]["p95"] == op_metrics.histogram_quantile([99, 1], 0.95)
        assert result["missing_intervals"]["count"] == 360
        assert len(result["missing_intervals"]["items"]) == 200
        filtered = monitoring_service.query_api_trends(
            db, window_from=base, window_to=end, now=end, version="v2",
        )
        assert filtered["windows"][0]["latency_ms"]["p95"] == 100


def test_metric_history_quantiles_and_cross_hour(client, app, db_session_factory, test_settings):
    base = datetime(2026, 12, 1, 10, 59, 30, tzinfo=timezone.utc)
    # 跨整点样本与不同版本
    for i in range(10):
        op_metrics.record_request_metric("login", 200, 80, version="v1", now=base)
    for i in range(5):
        op_metrics.record_request_metric("login", 500, 1500, version="v1", now=base)
    op_metrics.record_business_result("exam_save_batch", items=3, failed_items=1,
                                      request_failed=True, version="v1", now=base)
    op_metrics.record_request_metric("exam_save_batch", 200, 120, version="v1", now=base)
    op_metrics.record_request_metric("login", 200, 60, version="v2",
                                     now=base + timedelta(minutes=2))
    first = monitoring_service.flush_metrics_to_db(db_session_factory, test_settings)
    assert first["merged"] >= 2

    with db_session_factory() as db:
        minutes = db.query(OpsMetricBucket).filter(OpsMetricBucket.granularity == "minute").all()
        hours = db.query(OpsMetricBucket).filter(OpsMetricBucket.granularity == "hour").all()
        assert len(minutes) >= 3
        assert len(hours) >= 2  # 10 点与 11 点（不同分钟/版本）
        login_v1 = [r for r in minutes if r.version == "v1" and r.endpoint_group == "login"][0]
        assert login_v1.requests == 15 and login_v1.server_errors == 5
        assert sum(login_v1.histogram) == 15
        # 小时汇总等于该小时分钟合计
        hour_v1 = [r for r in db.query(OpsMetricBucket).filter_by(
            granularity="hour", version="v1", endpoint_group="login").all()
            if r.requests == 15]
        assert len(hour_v1) == 1
        batch = db.query(OpsMetricBatch).one()
        assert batch.state == "merged" and batch.merged_at is not None

        result = monitoring_service.query_api_trends(
            db, window_from=base - timedelta(minutes=2), window_to=base + timedelta(minutes=2),
            version="v1", granularity="minute", now=base + timedelta(minutes=3),
        )
        login_row = next(r for r in result["summary"] if r["endpoint_group"] == "login")
        assert login_row["requests"] == 15
        assert login_row["sample_count"] == 15
        assert login_row["error_rate"] == pytest.approx(5 / 15, abs=1e-4)
        assert login_row["latency_ms"]["p95"] is not None
        assert login_row["latency_ms"]["p95"] >= 50
        assert result["granularity"] == "minute"
        assert result["bucket_bounds_ms"] == list(op_metrics.LATENCY_BUCKET_BOUNDS_MS)
        save_row = next(r for r in result["summary"] if r["endpoint_group"] == "exam_save_batch")
        assert save_row["business_failed_requests"] == 1
        assert save_row["failed_item_count"] == 1
        assert save_row["item_count"] == 3

        # 零样本显示未知（None）而不是 0
        empty = monitoring_service.query_api_trends(db, endpoint_group="grade_query", granularity="minute")
        assert empty["summary"] == [] and empty["sample_count"] == 0
        assert empty["note"]
        # 缺失窗口可见
        assert result["missing_intervals"]["count"] >= 1
        # 小时粒度可查询跨小时总计
        hourly = monitoring_service.query_api_trends(
            db, window_from=base - timedelta(hours=1), window_to=base + timedelta(hours=2),
            version="v1", granularity="hour",
        )
        assert hourly["granularity"] == "hour"
        assert sum(r["requests"] for r in hourly["summary"]) == 16


def test_metric_batch_dedup_and_missing_storage(db_session_factory, test_settings, monkeypatch):
    op_metrics.record_request_metric("login", 200, 10, version="v1")
    monkeypatch.setattr(monitoring_service, "_next_batch_seq", lambda: 7)
    first = monitoring_service.flush_metrics_to_db(db_session_factory, test_settings, now=datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc))
    assert first["merged"] == 1
    op_metrics.record_request_metric("login", 200, 10, version="v1")
    second = monitoring_service.flush_metrics_to_db(db_session_factory, test_settings, now=datetime(2026, 12, 1, 1, 1, tzinfo=timezone.utc))
    assert second.get("duplicate") is True
    with db_session_factory() as db:
        row = db.query(OpsMetricBucket).filter_by(granularity="minute", version="v1", endpoint_group="login").one()
        assert row.requests == 1 and sum(row.histogram) == 1
        assert db.query(OpsMetricBatch).count() == 1


def test_flush_failure_does_not_raise(monkeypatch, test_settings):
    op_metrics.record_request_metric("login", 200, 10, version="v1")
    monitoring_service.reset_monitoring_runtime()

    def broken_factory():
        raise RuntimeError("db down")

    result = monitoring_service.flush_metrics_to_db(broken_factory, test_settings)
    assert result["error"] == "RuntimeError"
    status = monitoring_service.collector_status()
    assert status["flush_failures"] == 1 and status["dropped_rows"] == 1


def test_endpoint_classification_and_histogram():
    assert op_metrics.classify_endpoint("POST", "/api/v1/auth/login") == "login"
    assert op_metrics.classify_endpoint("PUT", "/api/v1/exams/{exam_id}/answers/{question_id}") == "exam_save_answer"
    assert op_metrics.classify_endpoint("PUT", "/api/v1/exams/{exam_id}/answers") == "exam_save_batch"
    assert op_metrics.classify_endpoint("POST", "/api/v1/exams/{exam_id}/submit") == "exam_submit"
    assert op_metrics.classify_endpoint("PUT", "/api/v1/experiments/records/{record_id}/cells") == "cell_execute"
    assert op_metrics.classify_endpoint("POST", "/api/v1/judge/submissions") == "formal_submit"
    assert op_metrics.classify_endpoint("GET", "/api/v1/exams/{exam_id}/my-grade") == "grade_query"
    assert op_metrics.classify_endpoint("GET", "/api/v1/unknown/path") == "other"
    # 分位插值
    hist = [0] * op_metrics.HISTOGRAM_BUCKET_COUNT
    hist[0] = 99  # <=50ms
    hist[1] = 1   # (50,100]
    assert op_metrics.histogram_quantile(hist, 0.95) <= 50
    assert 50 < op_metrics.histogram_quantile(hist, 0.995) <= 100
    assert op_metrics.histogram_quantile([0] * 10, 0.95) is None


def test_worker_heartbeat_lifecycle_and_classification(db_session_factory, test_settings):
    hb = WorkerHeartbeat(
        "judge", ["judge:queue"], settings=test_settings,
        session_factory=db_session_factory, interval_seconds=60,
    )
    assert hb.write_once() is True
    with db_session_factory() as db:
        row = db.query(OpsWorkerHeartbeat).one()
        assert row.role == "judge" and row.state == "idle"
        assert row.app_version == test_settings.app_version
    hb.mark_claim({"task_id": 1})
    hb.write_once()
    with db_session_factory() as db:
        row = db.query(OpsWorkerHeartbeat).one()
        info = classify_worker_health(row, now=datetime.now(timezone.utc), settings=test_settings)
        assert info["state"] == "busy" and info["active_tasks"] == 1
        now = datetime.now(timezone.utc)
        # 长任务无进展 → stalled
        row.last_progress_at = now - timedelta(seconds=120)
        stalled = classify_worker_health(row, now=now, settings=test_settings)
        assert stalled["state"] == "stalled"
        # 心跳过期 → offline
        row.heartbeat_at = now - timedelta(seconds=120)
        offline = classify_worker_health(row, now=now, settings=test_settings)
        assert offline["state"] == "offline" and offline["sample_state"] == "stale"
    hb.mark_complete()
    hb.write_once()
    hb.stop()
    with db_session_factory() as db:
        row = db.query(OpsWorkerHeartbeat).one()
        assert row.state == "stopped" and row.stopped_at is not None
        latest = latest_worker_heartbeats(db, test_settings)
        assert latest["judge"]["online_replicas"] == 0
        assert latest["ai"]["total_replicas"] == 0


def test_service_status_distinguishes_states(db_session_factory, test_settings):
    settings = Settings(**{**test_settings.model_dump(), "judge_use_docker": False,
                           "lab_enabled": False, "ai_enabled": False})
    with db_session_factory() as db:
        status = monitoring_service.build_service_status(
            db, redis_client=None, settings=settings,
            docker_probe={"available": False, "reason": "disabled"},
        )
        by_key = {s["key"]: s for s in status["services"]}
        assert by_key["api"]["state"] == "unavailable"  # redis_client=None -> readiness unavailable
        assert by_key["mysql"]["liveness"]["state"] == "alive"
        if test_settings.database_url.startswith("mysql"):
            assert by_key["mysql"]["data_status"] == "value"  # MySQL 有连接池利用率
        else:
            assert by_key["mysql"]["data_status"] == "unknown"  # SQLite 无利用率数值
        assert by_key["docker"]["state"] == "disabled"
        assert by_key["docker"]["sample_state"] == "disabled"
        assert by_key["ai"]["state"] == "disabled"
        assert by_key["ai"]["data_status"] == "disabled"
        assert by_key["worker:judge"]["state"] == "unavailable"
        assert by_key["worker:ai"]["state"] == "disabled"
        for role_key in ("judge", "ai", "kernel", "lab", "practice", "account", "environment_builder"):
            assert f"worker:{role_key}" in by_key
        assert sum(status["summary"].values()) == len(status["services"])
        assert status["identity"]["boot_id"]


def test_service_status_with_heartbeat_and_redis_stub(db_session_factory, test_settings):
    create_user(db_session_factory, "hb_admin", "admin")

    class StubRedis:
        def ping(self):
            return True

    hb = WorkerHeartbeat("judge", ["judge:queue"], settings=test_settings,
                         session_factory=db_session_factory, interval_seconds=60)
    hb.start()
    try:
        with db_session_factory() as db:
            status = monitoring_service.build_service_status(
                db, redis_client=StubRedis(), settings=test_settings,
                docker_probe={"available": True, "server_version": "27"},
            )
            by_key = {s["key"]: s for s in status["services"]}
            assert by_key["redis"]["state"] == "ok"
            assert by_key["api"]["state"] == "ok"
            assert by_key["worker:judge"]["state"] == "ok"
            assert by_key["worker:judge"]["executability"]["state"] == "executable"
            assert by_key["docker"]["state"] == "ok"
    finally:
        hb.stop()


def test_queue_overview_and_lab_resources(client, app, db_session_factory, redis_client, test_settings):
    from conftest import make_submission

    create_user(db_session_factory, "q_admin", "admin")
    create_user(db_session_factory, "q_teacher", "teacher")
    token, _ = login(client, "q_admin")
    old = datetime.now(timezone.utc) - timedelta(minutes=10)
    submission_id = make_submission(db_session_factory)
    with db_session_factory() as db:
        sub = db.get(Submission, submission_id)
        sub.grading_status = "queued"
        sub.queued_at = old.replace(tzinfo=None)
        db.commit()
        # 资源租约：有效内核 + 过期租约
        db.add(LabResourceLease(key="kernel:record:1", token="tok1", kind="kernel",
                                cpus=1, memory_mb=512, gpu=None,
                                expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).replace(tzinfo=None)))
        db.add(LabResourceLease(key="lab:run:2", token="tok2", kind="training",
                                cpus=2, memory_mb=1024, gpu=None,
                                expires_at=(datetime.now(timezone.utc) - timedelta(minutes=5)).replace(tzinfo=None)))
        db.commit()

    resp = client.get(f"{API}/admin/monitoring/queues", headers=auth_header(token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    workloads = {i["workload"]: i for i in body["items"]}
    assert workloads["assignment_judge"]["pending"] >= 1
    assert workloads["assignment_judge"]["oldest_wait_seconds"] >= 500
    assert workloads["assignment_judge"]["status"] in ("blocked", "stalled")
    assert workloads["assignment_judge"]["transport"] == "list"
    assert workloads["kernel"]["redis_depth_status"] == "not_applicable"
    assert "judge" in body["workers"]

    # 带容器归属的实验资源余量
    from app.services.monitoring_service import build_lab_resource_overview

    with db_session_factory() as db:
        overview = build_lab_resource_overview(
            db, test_settings,
            docker_probe={"available": True},
            containers=[
                {"name": "kernel:record:1", "state": "running", "status": "Up", "image": "img", "labels": ""},
                {"name": "dai-lab-orphan", "state": "running", "status": "Up", "image": "img", "labels": ""},
            ],
        )
        assert overview["counts"]["active"] >= 1
        assert overview["counts"]["pending_reclaim"] >= 1
        assert overview["counts"]["unknown_owner"] >= 1
        lease_states = {l["key"]: l for l in overview["leases"]}
        assert lease_states["kernel:record:1"]["container_state"] == "running"
        assert overview["capacity"]["free_cpus"] <= overview["capacity"]["total_cpus"]
        assert overview["capacity"]["gpu_enabled"] is False
        assert "quota_exhausted" in {a["cause"] for a in overview["attribution"]} or overview["capacity"]["free_cpus"] > 0

    assert client.get(f"{API}/admin/monitoring/lab-resources", headers=auth_header(token)).status_code == 200

    # 非管理员拒绝
    teacher_token, _ = login(client, "q_teacher")
    for path in ("/admin/monitoring/overview", "/admin/monitoring/services",
                 "/admin/monitoring/api-trends", "/admin/monitoring/queues",
                 "/admin/monitoring/lab-resources", "/admin/monitoring/trace?request_id=x"):
        denied = client.get(f"{API}{path}", headers=auth_header(teacher_token))
        assert denied.status_code == 403, path


def test_infra_collection_and_history(client, app, db_session_factory, test_settings, monkeypatch):
    create_user(db_session_factory, "infra_admin", "admin")
    token, _ = login(client, "infra_admin")
    base_time = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    results = monitoring_service.collect_and_store_infra(
        db_session_factory, test_settings, now=base_time,
        host_sampler=lambda: {"status": "ok", "payload": {
            "cpu_percent": 12.5, "memory_total_mb": 4096, "memory_available_mb": 2048,
            "memory_used_percent": 50.0, "disk_free_percent": 40.0,
            "disk_free_bytes": 40 * 1024 * 1024 * 1024}},
        container_sampler=lambda: {"status": "ok", "payload": {
            "items": [], "service_containers": 2, "sandbox_containers": 1, "residual_containers": 0}},
        mysql_sampler=lambda: {"status": "ok", "payload": {
            "pool": {"size": 20, "checked_out": 2, "utilization": 0.1, "checkout_timeouts": 0},
            "global": {"threads_connected": 3}}},
        redis_sampler=lambda: {"status": "failed", "payload": {}, "reason": "RedisError"},
    )
    assert results["stored"] == 5
    assert results["failed_sources"] == ["redis"]
    with db_session_factory() as db:
        overview = monitoring_service.latest_infra_overview(
            db, test_settings, now=base_time + timedelta(minutes=2))
        by_source = {i["source"]: i for i in overview["items"]}
        assert by_source["host"]["sample_state"] == "valid"
        assert by_source["host"]["payload"]["cpu_percent"] == 12.5
        assert by_source["redis"]["sample_state"] == "collection_failed"
        assert by_source["redis"]["reason"] == "RedisError"
        history = monitoring_service.query_infra_history(
            db, hours=1, settings=test_settings, now=base_time + timedelta(minutes=2))
        assert history["series"]["host"][0]["cpu_percent"] == 12.5
        assert history["series"]["mysql"][0]["checked_out"] == 2
        assert history["series"]["collector"][0]["sources_failed"] == ["redis"]
    resp = client.get(f"{API}/admin/monitoring/infra?hours=1", headers=auth_header(token))
    assert resp.status_code == 200
    assert "latest" in resp.json() and "history" in resp.json()

    # 采集失败保留最后有效样本并标出时间
    monitoring_service.collect_and_store_infra(
        db_session_factory, test_settings, now=base_time + timedelta(minutes=1),
        host_sampler=lambda: {"status": "failed", "payload": {}, "reason": "host采集失败"},
        container_sampler=lambda: {"status": "ok", "payload": {"items": [], "service_containers": 0, "sandbox_containers": 0, "residual_containers": 0}},
        mysql_sampler=lambda: {"status": "ok", "payload": {"pool": {}, "global": {}}},
        redis_sampler=lambda: {"status": "ok", "payload": {"latency_ms": 1.0}},
    )
    with db_session_factory() as db:
        overview = monitoring_service.latest_infra_overview(
            db, test_settings, now=base_time + timedelta(minutes=3))
        host = next(i for i in overview["items"] if i["source"] == "host")
        assert host["sample_state"] == "collection_failed"
        assert host["last_valid_at"] is not None
        assert host["payload"]["cpu_percent"] == 12.5  # 仍保留最后有效值
        assert host["reason"] == "host采集失败"


def test_host_and_mysql_collectors_run_locally(test_settings):
    from app.database import create_engine_from_url

    host = monitoring_service.collect_host_metrics()
    assert host["status"] in ("ok", "failed")
    assert "payload" in host
    engine = create_engine_from_url(test_settings.database_url)
    try:
        mysql = monitoring_service.collect_mysql_metrics(engine)
    finally:
        engine.dispose()
    assert mysql["status"] == "ok"
    assert "pool" in mysql["payload"] and "slow_queries" in mysql["payload"]
    assert "global" in mysql["payload"]
    blocked = monitoring_service.collect_container_metrics()
    assert blocked["status"] in ("ok", "failed")


def test_prometheus_endpoint_disabled_by_default(client, app, db_session_factory):
    create_user(db_session_factory, "prom_admin", "admin")
    token, _ = login(client, "prom_admin")
    resp = client.get(f"{API}/metrics/prometheus")
    assert resp.status_code == 404
    from app.config import Settings, get_settings
    base_settings = app.dependency_overrides[get_settings]()

    enabled = Settings(**{**base_settings.model_dump(),
                          "monitoring_prometheus_enabled": True,
                          "monitoring_prometheus_token": "prom-secret"})
    app.dependency_overrides[get_settings] = lambda: enabled
    assert client.get(f"{API}/metrics/prometheus").status_code == 403
    assert client.get(f"{API}/metrics/prometheus", headers={"Authorization": "Bearer wrong"}).status_code == 403
    ok = client.get(f"{API}/metrics/prometheus", headers={"Authorization": "Bearer prom-secret"})
    assert ok.status_code == 200
    assert "dai_worker_online_replicas" in ok.text


def test_log_sanitization_and_filters(client, app, db_session_factory, tmp_path):
    _admin, _ = _admin_token(client, db_session_factory)
    base = app.dependency_overrides[__import__("app.config", fromlist=["get_settings"]).get_settings]()
    log_dir = tmp_path / "logs"
    from app.config import Settings
    from app.config import get_settings as gs

    merged = Settings(**{**base.model_dump(), "log_dir": str(log_dir)})
    app.dependency_overrides[gs] = lambda: merged
    admin_token, _ = login(client, "mon_admin")
    records = [
        {"ts": "2026-12-01T10:00:00+00:00", "level": "INFO", "logger": "dai.main",
         "rid": "req_abc", "task_id": "assignment:9", "message": "ok"},
        {"ts": "2026-12-01T10:05:00+00:00", "level": "ERROR", "logger": "dai.worker",
         "rid": "req_def", "task_id": "assignment:10", "message": "failed"},
        {"ts": "2026-12-01T11:00:00+00:00", "level": "WARNING", "logger": "dai.worker",
         "rid": "req_ghi", "task_id": "exam:11", "message": "late"},
    ]
    log_dir.mkdir(parents=True)
    (log_dir / "dai-worker.log").write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    resp = client.get(f"{API}/admin/logs?source=worker&from=2026-12-01T10:01:00Z&to=2026-12-01T10:30:00Z",
                      headers=auth_header(admin_token))
    assert resp.status_code == 200
    assert [i["rid"] for i in resp.json()["items"]] == ["req_def"]
    by_rid = client.get(f"{API}/admin/logs?source=worker&request_id=req_abc", headers=auth_header(admin_token))
    assert by_rid.json()["total"] == 1
    by_task = client.get(f"{API}/admin/logs?source=worker&task_id=exam:11", headers=auth_header(admin_token))
    assert by_task.json()["total"] == 1
    bad = client.get(f"{API}/admin/logs?from=not-a-date", headers=auth_header(admin_token))
    assert bad.status_code == 422
    # 新角色来源可识别；非法来源拒绝
    assert client.get(f"{API}/admin/logs?source=kernel-worker", headers=auth_header(admin_token)).status_code == 200
    assert client.get(f"{API}/admin/logs?source=hack", headers=auth_header(admin_token)).status_code == 422

    from app.logging_config import JsonFormatter, sanitize_log_text

    scrubbed = sanitize_log_text("Authorization: Bearer super.secret.token sk-abcdef123456 password=hunter2")
    assert "super.secret.token" not in scrubbed and "sk-abcdef123456" not in scrubbed and "hunter2" not in scrubbed
    record = logging.LogRecord("dai.test", logging.ERROR, __file__, 1,
                               "failed with Bearer abc.def", (), None)
    record.request_id = "req_x"
    record.api_key = "secret-key"
    record.code_answer = "print('answer')"
    record.task_id = "assignment:1"
    rendered = json.loads(JsonFormatter().format(record))
    assert "abc.def" not in rendered["message"]
    assert "api_key" not in rendered and "code_answer" not in rendered
    assert rendered["task_id"] == "assignment:1"


def test_admin_logs_requires_monitoring_view_permission(client, app, db_session_factory, tmp_path):
    from app.config import get_settings as gs
    from app.services.ops_permissions import set_user_grants

    full_admin = create_user(db_session_factory, "logs_full_admin", "admin")
    limited = create_user(db_session_factory, "logs_limited_admin", "admin")
    create_user(db_session_factory, "logs_teacher", "teacher")
    with db_session_factory() as db:
        set_user_grants(db, user_id=limited.id,
                        permissions=["alerts:ack"], actor=full_admin)
    full_token, _ = login(client, "logs_full_admin")
    limited_token, _ = login(client, "logs_limited_admin")
    teacher_token, _ = login(client, "logs_teacher")
    base = app.dependency_overrides[gs]()
    merged = Settings(**{**base.model_dump(), "log_dir": str(tmp_path / "logs")})
    app.dependency_overrides[gs] = lambda: merged

    # 无显式授权记录的管理员保持默认全部运维权限
    assert client.get(f"{API}/admin/logs", headers=auth_header(full_token)).status_code == 200
    assert client.get(f"{API}/admin/logs/files", headers=auth_header(full_token)).status_code == 200
    # 仅持 alerts:ack 的受限管理员不得读取日志
    denied = client.get(f"{API}/admin/logs", headers=auth_header(limited_token))
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "OPS_PERMISSION_DENIED"
    denied_files = client.get(f"{API}/admin/logs/files", headers=auth_header(limited_token))
    assert denied_files.status_code == 403
    assert denied_files.json()["detail"]["code"] == "OPS_PERMISSION_DENIED"
    assert client.get(f"{API}/admin/logs", headers=auth_header(teacher_token)).status_code == 403
    # 授予 monitoring:view 后恢复访问
    with db_session_factory() as db:
        set_user_grants(db, user_id=limited.id,
                        permissions=["monitoring:view"], actor=full_admin)
    assert client.get(f"{API}/admin/logs", headers=auth_header(limited_token)).status_code == 200
    assert client.get(f"{API}/admin/logs/files", headers=auth_header(limited_token)).status_code == 200
