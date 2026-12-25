"""S04 / A03：练习判题 Worker 心跳、防重复派发、队列诊断与学生脱敏状态测试。"""
from __future__ import annotations

import json
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone

from app.models.practice import PracticeSubmission
from app.services import practice_queue, practice_service
from app.worker import practice_worker
from practice_test_support import as_admin, as_student, create_and_publish

CODE = "def solution(a, b):\n    return a + b\n"


def test_worker_heartbeat_lifecycle_and_expiry(redis_client):
    """上报在线心跳 → 识别健康 → 过期变为 stale → 正常退出标记 stopped。"""
    t0 = datetime(2026, 12, 23, 16, 30, 0, tzinfo=timezone.utc)
    assert practice_queue.publish_worker_heartbeat(
        redis_client,
        worker_id="practice:node1:1001",
        active_jobs=1,
        max_concurrent=2,
        queues=("practice:judge:queue", "practice:ai:queue"),
        now=t0,
        ttl_seconds=45,
    ) is True

    healthy = practice_queue.worker_health_snapshot(
        redis_client, now=t0 + timedelta(seconds=10), ttl_seconds=45,
    )
    assert healthy["status"] == "healthy"
    assert healthy["active_workers"] == 1
    assert healthy["heartbeat_age_seconds"] == 10
    assert healthy["last_heartbeat_at"] == t0.isoformat()

    expired = practice_queue.worker_health_snapshot(
        redis_client, now=t0 + timedelta(seconds=90), ttl_seconds=45,
    )
    assert expired["status"] == "stale"
    assert expired["active_workers"] == 0
    assert expired["last_heartbeat_at"] == t0.isoformat()
    assert expired["heartbeat_age_seconds"] == 90

    t_stop = t0 + timedelta(seconds=15)
    practice_queue.mark_worker_stopped(
        redis_client, worker_id="practice:node1:1001", max_concurrent=2, now=t_stop,
    )
    stopped = practice_queue.worker_health_snapshot(
        redis_client, now=t_stop + timedelta(seconds=2), ttl_seconds=45,
    )
    assert stopped["status"] == "stale"
    assert stopped["active_workers"] == 0
    assert stopped["workers"][0]["status"] == "stopped"
    assert stopped["last_heartbeat_at"] == t_stop.isoformat()


def test_worker_health_degrades_gracefully_when_redis_unavailable():
    class _BrokenRedis:
        def hgetall(self, *_a, **_kw):
            raise RuntimeError("redis down")

    snap = practice_queue.worker_health_snapshot(_BrokenRedis())
    assert snap["status"] == "unknown"
    assert snap["redis_available"] is False
    assert snap["active_workers"] == 0
    diagnosis = practice_queue.diagnose_queue(queued=0, running=1, max_concurrent=2, worker=snap)
    assert diagnosis["code"] == "REDIS_UNAVAILABLE"


def test_worker_heartbeats_are_local_to_database_and_queue_pair(monkeypatch, redis_client, test_settings):
    settings = test_settings.model_copy(update={
        "database_url": "mysql+pymysql://example@localhost:3306/practice_test",
    })
    monkeypatch.setattr(practice_queue, "get_settings", lambda: settings)
    judge, ai = practice_worker.worker_queue_names(settings)
    assert practice_queue.publish_worker_heartbeat(redis_client, worker_id="first", queues=(ai, judge))
    assert practice_queue.publish_worker_heartbeat(redis_client, worker_id="other", queues=("wrong", ai))
    assert all("practice_test" not in key and "example" not in key for key in redis_client.keys("*"))
    settings.database_url = "mysql+pymysql://api@127.0.0.1/practice_test"
    assert [w["worker_id"] for w in practice_queue.worker_health_snapshot(redis_client)["workers"]] == ["first"]
    settings.practice_ai_queue_name = "different:ai"
    assert practice_queue.worker_health_snapshot(redis_client)["active_workers"] == 0
    settings.practice_ai_queue_name = ai
    settings.database_url = "mysql+pymysql://qa@localhost/other_test"
    assert practice_queue.worker_health_snapshot(redis_client)["status"] == "offline"


def test_corrupt_heartbeat_does_not_hide_live_worker(redis_client):
    assert practice_queue.publish_worker_heartbeat(redis_client, worker_id="valid")
    key = practice_queue._worker_heartbeats_key()
    for index, payload in enumerate((
        {"updated_at": "NaN"}, {"updated_at": "inf"}, {"updated_at": {}},
        {"updated_at": datetime.now(timezone.utc).timestamp(), "max_concurrent": "invalid"},
    )):
        redis_client.hset(key, f"bad{index}", json.dumps(payload))
    snapshot = practice_queue.worker_health_snapshot(redis_client)
    assert snapshot["status"] == "healthy"
    assert [w["worker_id"] for w in snapshot["workers"]] == ["valid"]


def test_worker_reports_unexpected_future_errors_without_raw_details(caplog):
    failed = Future()
    failed.set_exception(RuntimeError("internal-diagnostic-only"))
    cancelled = Future()
    cancelled.cancel()
    pending = Future()
    submissions, ai = {failed: 123, pending: 124}, {cancelled: 456}
    practice_worker._prune_futures(submissions, ai)
    assert submissions == {pending: 124} and not ai
    assert "submission=123" in caplog.text and "RuntimeError" in caplog.text
    assert "ai_grade=456" in caplog.text
    assert "internal-diagnostic-only" not in caplog.text


def test_dispatch_queued_submissions_prevents_duplicate_in_flight_dispatch(
    client, db_session_factory, test_settings, redis_client,
):
    """回归：1 条排队任务、并发上限 2 时不得重复派发同一 submission_id。"""
    _, admin_header = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin_header)
    _, student = as_student(client, db_session_factory, "dispatch-student")

    sub_ids = []
    for idx in range(3):
        res = client.post(
            f"/api/v1/practice/problems/{problem['id']}/submissions",
            json={"code": CODE, "client_request_id": f"dispatch-{idx}"},
            headers=student,
        )
        assert res.status_code == 202, res.text
        sub_ids.append(res.json()["id"])

    class _FakePool:
        def __init__(self):
            self.submitted: list[int] = []
            self.futures: list[Future] = []

        def submit(self, _fn, _sf, submission_id, _settings, _redis):
            self.submitted.append(submission_id)
            fut = Future()
            self.futures.append(fut)
            return fut

    pool = _FakePool()
    in_flight: dict[Future, int] = {}

    # 第一轮：上限 2，应只派发前 2 条不同提交
    first_count = practice_worker._dispatch_queued_submissions(
        db_session_factory, pool, in_flight,
        limit=2, active_other=0, settings=test_settings, redis_client=redis_client,
    )
    assert first_count == 2
    assert pool.submitted == sub_ids[:2]

    # 第二轮：前 2 条仍在途（尚未 claim），不得重复派发也不得超过上限
    second_count = practice_worker._dispatch_queued_submissions(
        db_session_factory, pool, in_flight,
        limit=2, active_other=0, settings=test_settings, redis_client=redis_client,
    )
    assert second_count == 0
    assert pool.submitted == sub_ids[:2]

    # 第 1 个 future 完成后清理在途集合，只派发第 3 条（且不会重派仍在途的第 2 条）
    pool.futures[0].set_result(None)
    practice_worker._prune_futures(in_flight, {})
    # 模拟第 1 条已认领/完成，避免留在 queued
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, sub_ids[0])
        row.grading_status = "completed"
        db.commit()

    third_count = practice_worker._dispatch_queued_submissions(
        db_session_factory, pool, in_flight,
        limit=2, active_other=0, settings=test_settings, redis_client=redis_client,
    )
    assert third_count == 1
    assert pool.submitted == sub_ids

    # 管理员显示截断时仍能追到整条队列最早创建的提交；补推时间不重置总等待时长。
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with db_session_factory() as db:
        retry = db.get(PracticeSubmission, sub_ids[1])
        retry.attempt_count = 1
        retry.last_error = "Docker 判题失败: internal-diagnostic-only"
        oldest = db.get(PracticeSubmission, sub_ids[2])
        oldest.created_at = now - timedelta(minutes=10)
        oldest.queued_at = now
        db.commit()
        info = practice_queue.queue_diagnostics(db, redis_client, max_concurrent=2, limit=1, now=now)
        assert info["oldest_waiting_seconds"] == 600
        assert info["oldest_waiting_submission_id"] == oldest.id
        assert f"#{oldest.id}" in info["diagnosis"]["message"]
        assert info["active_tasks"][0]["retry_count"] == 1
        assert info["active_tasks"][0]["last_error"] == "Docker 判题失败"
        assert "internal-diagnostic-only" not in str(info)
        retry.grading_status = "running"
        retry.started_at = now
        db.commit()
        info = practice_queue.queue_diagnostics(db, redis_client, max_concurrent=2, limit=2, now=now)
        assert info["active_tasks"][0]["retry_count"] == 0
        assert info["active_tasks"][1]["queue_position"] == 1


def test_admin_usage_diagnostics_distinguishes_offline_worker_vs_capacity_vs_backlog(
    client, db_session_factory, redis_client,
):
    """A03 端到端：区分无活跃 Worker 心跳 / 超过并发上限排队 / 空闲并发未认领。"""
    _, admin_header = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin_header, title="统计大于 0 的元素个数")
    _, student = as_student(client, db_session_factory, "diag-student")

    # 1) 模拟 #62128 场景：queued=1, running=0, max_concurrent=2，无任何 Worker 心跳
    created = client.post(
        f"/api/v1/practice/problems/{problem['id']}/submissions",
        json={"code": CODE, "client_request_id": "diag-1"},
        headers=student,
    )
    assert created.status_code == 202
    sub1_id = created.json()["id"]
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, sub1_id)
        row.created_at = datetime.now(timezone.utc) - timedelta(seconds=95)
        row.queued_at = row.created_at
        db.commit()

    resp = client.get("/api/v1/admin/practice/usage", headers=admin_header)
    assert resp.status_code == 200, resp.text
    q = resp.json()["queue"]
    assert q["queued"] == 1 and q["running"] == 0 and q["max_concurrent"] == 2
    assert q["worker"]["status"] == "offline"
    assert q["worker"]["active_workers"] == 0
    assert q["worker"]["last_heartbeat_at"] is None
    assert q["oldest_waiting_seconds"] >= 90
    assert q["diagnosis"]["code"] == "NO_ACTIVE_WORKER"
    assert "无活跃判题 Worker 心跳" in q["diagnosis"]["title"]
    assert len(q["active_tasks"]) == 1
    task = q["active_tasks"][0]
    assert task["submission_id"] == sub1_id
    assert task["problem_id"] == problem["id"]
    assert task["problem_title"] == "统计大于 0 的元素个数"
    assert task["queue_position"] == 1
    assert task["wait_seconds"] >= 90
    assert task["attempt_count"] == 0

    # 2) Worker 上报活跃心跳但尚未认领（waiting >= 15s）→ WORKER_IDLE_WITH_BACKLOG
    practice_queue.publish_worker_heartbeat(
        redis_client, worker_id="practice:host:2001", active_jobs=0, max_concurrent=2,
    )
    resp_idle = client.get("/api/v1/admin/practice/usage", headers=admin_header)
    q_idle = resp_idle.json()["queue"]
    assert q_idle["worker"]["status"] == "healthy"
    assert q_idle["worker"]["active_workers"] == 1
    assert q_idle["worker"]["last_heartbeat_at"] is not None
    assert q_idle["diagnosis"]["code"] == "WORKER_IDLE_WITH_BACKLOG"

    # 3) 再建两条并置为 running=2（达到并发上限 2），保留 1 条 queued → AT_CAPACITY
    for idx in (2, 3):
        sub_id = client.post(
            f"/api/v1/practice/problems/{problem['id']}/submissions",
            json={"code": CODE, "client_request_id": f"diag-{idx}"},
            headers=student,
        ).json()["id"]
        with db_session_factory() as db:
            row = db.get(PracticeSubmission, sub_id)
            row.grading_status = "running"
            row.started_at = datetime.now(timezone.utc) - timedelta(seconds=12)
            db.commit()

    resp_cap = client.get("/api/v1/admin/practice/usage", headers=admin_header)
    q_cap = resp_cap.json()["queue"]
    assert q_cap["queued"] == 1 and q_cap["running"] == 2
    assert q_cap["diagnosis"]["code"] == "AT_CAPACITY"
    assert "超过并发上限排队" in q_cap["diagnosis"]["title"]


def test_student_submission_and_mine_expose_safe_queue_health_and_failure_reason(
    client, db_session_factory, redis_client,
):
    """S04 端到端：学生接口返回等待锚点、脱敏队列健康与安全失败原因，不泄漏内部节点信息。"""
    _, admin_header = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin_header)
    _, student = as_student(client, db_session_factory, "s04-student")

    created = client.post(
        f"/api/v1/practice/problems/{problem['id']}/submissions",
        json={"code": CODE, "client_request_id": "s04-1"},
        headers=student,
    )
    assert created.status_code == 202
    body = created.json()
    assert body["queued_at"] is not None
    assert body["server_time"] is not None
    assert body["queue_health"]["worker_online"] is False
    assert body["queue_health"]["diagnostic_code"] == "NO_ACTIVE_WORKER"
    assert "暂未响应" in (body["queue_health"]["diagnostic_message"] or "")
    # 不向学生泄漏 worker_id/主机名
    assert "workers" not in body["queue_health"]

    mine = client.get("/api/v1/practice/me", headers=student).json()
    assert mine["meta"]["queue"]["worker_online"] is False
    assert mine["items"][0]["queue_position"] == 1
    assert mine["items"][0]["queued_at"] is not None

    # 模拟内部路径错误 → 学生只看到脱敏失败原因
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, body["id"])
        row.grading_status = "failed"
        row.last_error = "Docker 判题失败: C:\\secret\\path\\boom"
        db.commit()

    failed_body = client.get(f"/api/v1/practice/submissions/{body['id']}", headers=student).json()
    assert failed_body["failure_reason"] is not None
    assert "C:\\secret" not in failed_body["failure_reason"]
    assert "判题运行环境暂时异常" in failed_body["failure_reason"]
    assert practice_service.student_safe_failure_reason(
        "C:\\internal\\traceback.py line 10", grading_status="failed",
    ) == "判题服务处理异常，本次不计分，请稍后重试。"
