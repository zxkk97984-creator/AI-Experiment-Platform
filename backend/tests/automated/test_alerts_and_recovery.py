"""告警与任务恢复（专项 02）自动化回归。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import (
    auth_header, create_user, login, make_submission, make_exam_chain,
)

from app.models import (
    AuditEvent, OpsAlertEvent, OpsAlertRule, OpsMetricBucket, OpsNotificationChannel,
    OpsNotificationDelivery, OpsTaskExecution, OpsTaskRecoveryAudit, Submission, User,
)
from app.services import alert_engine, alert_notifier, maintenance_service, task_recovery_service
from app.services.time_utils import as_utc, utc_now

API = "/api/v1"


def _setup(client, factory, prefix="al"):
    create_user(factory, f"{prefix}_admin", "admin")
    create_user(factory, f"{prefix}_teacher", "teacher")
    admin_token, _ = login(client, f"{prefix}_admin")
    teacher_token, _ = login(client, f"{prefix}_teacher")
    return admin_token, teacher_token


def _add_metric(db, group, *, requests, server_errors=0, window=None, version="v1"):
    window = (window or utc_now().replace(second=0, microsecond=0, tzinfo=None))
    db.add(OpsMetricBucket(
        instance_id="inst", window_start=window, granularity="minute",
        version=version, endpoint_group=group, requests=requests,
        server_errors=server_errors, client_errors=0,
        business_failed_requests=0, item_count=0, failed_item_count=0,
        latency_ms_sum=requests * 10, histogram=[0] * 9 + [requests],
    ))
    db.commit()


def test_login_outage_event_lifecycle_and_recovery(client, db_session_factory, test_settings):
    now = utc_now()
    with db_session_factory() as db:
        _add_metric(db, "login", requests=120, server_errors=10, window=now - timedelta(minutes=1))
        stats = alert_engine.evaluate_alerts(db, test_settings, now=now, rule_names=["login_outage"])
        assert stats["event_created"] == 1
        event = db.query(OpsAlertEvent).filter_by(rule_name="login_outage").one()
        assert event.status == "firing" and event.severity == "P1"
        assert event.scope_id == "login"
        assert "登录" in event.summary
        # 重复评估：同一事件累加，不新建
        stats2 = alert_engine.evaluate_alerts(
            db, test_settings, now=now + timedelta(seconds=30), rule_names=["login_outage"])
        assert stats2["event_created"] == 0
        db.expire_all()
        assert db.query(OpsAlertEvent).count() == 1
        assert db.get(OpsAlertEvent, event.id).occurrence_count == 2

    admin_token, teacher_token = _setup(client, db_session_factory)
    # 非管理员无法确认/查看
    assert client.post(f"{API}/admin/alerts/{event.id}/acknowledge", json={"reason": "x"},
                       headers=auth_header(teacher_token)).status_code == 403
    assert client.get(f"{API}/admin/alerts", headers=auth_header(teacher_token)).status_code == 403
    listed = client.get(f"{API}/admin/alerts?status=firing", headers=auth_header(admin_token))
    assert listed.status_code == 200 and len(listed.json()["items"]) == 1

    ack = client.post(f"{API}/admin/alerts/{event.id}/acknowledge", json={"reason": "正在排查"},
                      headers=auth_header(admin_token))
    assert ack.status_code == 200, ack.text
    assert ack.json()["status"] == "acknowledged"
    assert ack.json()["acknowledged_by_id"] is not None

    # 恢复：窗口内全部成功
    with db_session_factory() as db:
        recovery_time = now + timedelta(minutes=10)
        _add_metric(db, "login", requests=50, server_errors=0,
                    window=recovery_time - timedelta(minutes=1))
        stats3 = alert_engine.evaluate_alerts(
            db, test_settings, now=recovery_time, rule_names=["login_outage"])
        assert stats3["resolved"] == 1
        db.expire_all()
        resolved = db.get(OpsAlertEvent, event.id)
        assert resolved.status == "resolved" and resolved.resolved_at is not None
        # 已解决事件不可再次确认
        assert client.post(f"{API}/admin/alerts/{event.id}/acknowledge", json={},
                           headers=auth_header(admin_token)).status_code == 409
    audits = db_session_factory  # noqa: F841
    with db_session_factory() as db:
        assert db.query(AuditEvent).filter_by(action="ops.alert.acknowledge").count() == 1


def test_per_exam_save_failure_rule_and_manual_resolve(client, db_session_factory, test_settings):
    now = utc_now()
    with db_session_factory() as db:
        from app.models import OpsExamSaveEvent

        for i in range(5):
            db.add(OpsExamSaveEvent(
                instance_id="inst", exam_id=42, submission_id=100, question_id=1,
                request_id=f"req_{i}", item_seq=0, entry="save_answer",
                error_code="ANSWER_VERSION_CONFLICT", detail={},
                occurred_at=(now - timedelta(seconds=30)).replace(tzinfo=None),
                outcome="failed",
            ))
        db.commit()
        stats = alert_engine.evaluate_alerts(db, test_settings, now=now,
                                             rule_names=["exam_save_failures"])
        assert stats["event_created"] == 1
        event = db.query(OpsAlertEvent).filter_by(rule_name="exam_save_failures").one()
        assert event.scope_type == "exam" and event.scope_id == "42"
        assert event.details["failure_count"] == 5

    admin_token, _ = _setup(client, db_session_factory)
    resolved = client.post(f"{API}/admin/alerts/{event.id}/resolve",
                           json={"reason": "已人工核对 5 笔异常保存"}, headers=auth_header(admin_token))
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    # 缺少原因拒绝
    assert client.post(f"{API}/admin/alerts/{event.id}/resolve", json={"reason": ""},
                       headers=auth_header(admin_token)).status_code == 422


def test_silence_suppresses_then_notifies_and_escalation(client, db_session_factory, test_settings):
    admin_token, _ = _setup(client, db_session_factory, "sil")
    channel = client.post(f"{API}/admin/alerts/channels", json={
        "name": "值班 Webhook", "kind": "webhook", "min_severity": "P2",
        "config": {"url": "http://127.0.0.1:9/hook"},
    }, headers=auth_header(admin_token))
    assert channel.status_code == 201, channel.text
    channel_id = channel.json()["id"]

    silence = client.post(f"{API}/admin/alerts/silences", json={
        "rule_name": "login_outage", "duration_minutes": 10, "reason": "计划维护窗口",
    }, headers=auth_header(admin_token))
    assert silence.status_code == 201, silence.text
    assert silence.json()["active"] is True, silence.json()
    now = utc_now()

    with db_session_factory() as db:
        _add_metric(db, "login", requests=120, server_errors=10, window=now - timedelta(minutes=1))
        alert_engine.evaluate_alerts(db, test_settings, now=now, rule_names=["login_outage"])
        event = db.query(OpsAlertEvent).filter_by(rule_name="login_outage").one()
        assert event.status == "firing"
        assert event.silent_until is not None
        assert db.query(OpsNotificationDelivery).count() == 0  # 静默期间不发送

    # 静默结束且仍在触发 → 补发首次通知（去重）
    later = now + timedelta(minutes=11)
    with db_session_factory() as db:
        _add_metric(db, "login", requests=120, server_errors=10, window=later - timedelta(minutes=1))
        alert_engine.evaluate_alerts(db, test_settings, now=later, rule_names=["login_outage"])
        deliveries = db.query(OpsNotificationDelivery).all()
        assert len(deliveries) == 1 and deliveries[0].phase == "trigger"
        assert deliveries[0].channel_id == channel_id

    # P1 未确认满 15 分钟 → 升级
    escalate_at = later + timedelta(minutes=16)
    with db_session_factory() as db:
        _add_metric(db, "login", requests=120, server_errors=10, window=escalate_at - timedelta(minutes=1))
        alert_engine.evaluate_alerts(db, test_settings, now=escalate_at, rule_names=["login_outage"])
        event = db.query(OpsAlertEvent).filter_by(rule_name="login_outage").one()
        assert event.escalation_level == 1 and event.escalated_at is not None
        phases = sorted(d.phase for d in db.query(OpsNotificationDelivery).all())
        assert phases == ["escalation", "trigger"]
        # 再次评估不重复创建
        alert_engine.evaluate_alerts(db, test_settings, now=escalate_at + timedelta(seconds=30),
                                     rule_names=["login_outage"])
        assert db.query(OpsNotificationDelivery).count() == 2

    # 列出静默与取消
    listed = client.get(f"{API}/admin/alerts/silences", headers=auth_header(admin_token))
    assert listed.status_code == 200 and len(listed.json()["items"]) == 1
    cancel = client.delete(f"{API}/admin/alerts/silences/{listed.json()['items'][0]['id']}",
                           headers=auth_header(admin_token))
    assert cancel.status_code == 200 and cancel.json()["cancelled_at"] is not None


def test_channel_validation_adapters_and_delivery_retries(client, db_session_factory, test_settings, monkeypatch):
    admin_token, teacher_token = _setup(client, db_session_factory, "ch")
    monkeypatch.setenv("DAI_TEST_HOOK_URL", "https://hooks.example.invalid/alert")
    monkeypatch.setenv("DAI_TEST_HOOK_SECRET", "s3cret")
    # 非管理员不能配置渠道
    assert client.post(f"{API}/admin/alerts/channels", json={
        "name": "x", "kind": "webhook", "config": {"url": "http://127.0.0.1:9/x"},
    }, headers=auth_header(teacher_token)).status_code == 403
    # 明文密钥拒绝
    bad = client.post(f"{API}/admin/alerts/channels", json={
        "name": "bad", "kind": "webhook",
        "config": {"url": "http://127.0.0.1:9/x", "secret": "plain-secret"},
    }, headers=auth_header(admin_token))
    assert bad.status_code == 422
    # 无效 URL / 类型
    assert client.post(f"{API}/admin/alerts/channels", json={
        "name": "bad2", "kind": "webhook", "config": {"url": "ftp://example.com"},
    }, headers=auth_header(admin_token)).status_code == 422
    assert client.post(f"{API}/admin/alerts/channels", json={
        "name": "bad3", "kind": "telegram", "config": {"url": "https://example.com"},
    }, headers=auth_header(admin_token)).status_code == 422
    # env 引用合法
    ok = client.post(f"{API}/admin/alerts/channels", json={
        "name": "env-hook", "kind": "webhook",
        "config": {"url_env": "DAI_TEST_HOOK_URL", "secret_env": "DAI_TEST_HOOK_SECRET"},
    }, headers=auth_header(admin_token))
    assert ok.status_code == 201, ok.text
    assert client.post(f"{API}/admin/alerts/channels", json={
        "name": "env-hook", "kind": "webhook", "config": {"url": "http://127.0.0.1:9/x"},
    }, headers=auth_header(admin_token)).status_code == 409

    channel = OpsNotificationChannel(
        id=99, name="hook", kind="webhook", enabled=True, min_severity="P2",
        config={"url_env": "DAI_TEST_HOOK_URL", "secret_env": "DAI_TEST_HOOK_SECRET"},
        version=1,
    )
    captured = {}

    def fake_post(url, body, headers, timeout):
        captured.update({"url": url, "body": body, "headers": headers, "timeout": timeout})
        return 200

    payload = {"event_id": 1, "phase": "trigger", "rule_name": "x", "title": "t",
               "severity": "P1", "status": "firing", "scope_type": "global",
               "scope_id": "", "summary": "s", "occurrence_count": 1,
               "first_seen_at": None, "last_seen_at": None, "resolved_at": None,
               "link": "/admin/alerts?event=1", "generated_at": None}
    alert_notifier.send_channel_notification(channel, payload, test_settings, http_post=fake_post)
    assert captured["url"] == "https://hooks.example.invalid/alert"
    expected_sig = "sha256=" + hmac.new(b"s3cret", captured["body"].encode("utf-8"), hashlib.sha256).hexdigest()
    assert captured["headers"]["X-DAI-Signature"] == expected_sig
    assert captured["headers"]["X-DAI-Event"] == "1"
    assert json.loads(captured["body"])["event_id"] == 1

    for kind, expected_key in (("wecom", "markdown"), ("dingtalk", "text"),
                               ("feishu", "msg_type")):
        body_holder = {}

        def capture_post(url, body, headers, timeout, _h=body_holder):
            _h["body"] = body
            return 200
        ch = OpsNotificationChannel(id=1, name=kind, kind=kind, enabled=True,
                                    min_severity="P2", config={"url": "https://example.invalid/hook"},
                                    version=1)
        alert_notifier.send_channel_notification(ch, payload, test_settings, http_post=capture_post)
        assert expected_key in body_holder["body"]

    class FakeSMTP:
        def __init__(self):
            self.sent = None
            self.quit_called = False

        def starttls(self):
            pass

        def login(self, user, password):
            self.credentials = (user, password)

        def send_message(self, msg):
            self.sent = msg

        def quit(self):
            self.quit_called = True

    smtp_server = FakeSMTP()
    smtp_channel = OpsNotificationChannel(
        id=2, name="mail", kind="smtp", enabled=True, min_severity="P2",
        config={"host": "smtp.example.invalid", "port": 25, "from_addr": "dai@example.invalid",
                "to_addrs": ["ops@example.invalid"], "starttls": True},
        version=1,
    )
    alert_notifier.send_channel_notification(
        smtp_channel, payload, test_settings, smtp_factory=lambda host, port, timeout: smtp_server)
    assert smtp_server.sent is not None and "ops@example.invalid" in smtp_server.sent["To"]
    assert smtp_server.quit_called

    # 投递重试、退避与耗尽
    with db_session_factory() as db:
        rule = db.query(OpsAlertRule).filter_by(name="login_outage").first()
        if rule is None:
            alert_engine.ensure_default_rules(db)
        event = OpsAlertEvent(
            fingerprint="fp-delivery", rule_name="login_outage", instance_id="inst",
            scope_type="global", scope_id="delivery", severity="P1", status="firing",
            title="投递测试", summary="摘要", details={}, impact={}, occurrence_count=1,
            first_seen_at=utc_now(), last_seen_at=utc_now(),
        )
        db.add(event)
        db.flush()
        db_channel = OpsNotificationChannel(name="retry-hook", kind="webhook", enabled=True,
                                            min_severity="P2", config={"url": "http://127.0.0.1:9/x"},
                                            version=1)
        db.add(db_channel)
        db.flush()
        delivery = OpsNotificationDelivery(event_id=event.id, phase="trigger",
                                           channel_id=db_channel.id, status="pending",
                                           attempts=0, payload_summary={})
        db.add(delivery)
        db.commit()
        event_id, delivery_id = event.id, delivery.id

        def failing_transport(ch, pl):
            raise RuntimeError("connect refused")

        stats = alert_notifier.deliver_pending_notifications(
            db, test_settings, now=utc_now(), transport=failing_transport)
        assert stats["failed"] == 1 and stats["retried"] == 1
        d = db.get(OpsNotificationDelivery, delivery_id)
        assert d.status == "pending" and d.attempts == 1 and d.next_attempt_at is not None

        # 推进时间并持续失败直到达到上限
        current = utc_now()
        for attempt in range(2, 6):
            current = current + timedelta(hours=2)
            alert_notifier.deliver_pending_notifications(
                db, test_settings, now=current, transport=failing_transport)
            db.refresh(d)
            if d.attempts >= test_settings.alert_notify_max_attempts:
                break
        assert d.status == "failed" and d.attempts == test_settings.alert_notify_max_attempts

        # 新事件成功投递；重复处理不再发送
        event2 = OpsAlertEvent(
            fingerprint="fp-delivery-2", rule_name="login_outage", instance_id="inst",
            scope_type="global", scope_id="delivery2", severity="P1", status="firing",
            title="投递成功", summary="摘要", details={}, impact={}, occurrence_count=1,
            first_seen_at=utc_now(), last_seen_at=utc_now(),
        )
        db.add(event2)
        db.flush()
        delivery2 = OpsNotificationDelivery(event_id=event2.id, phase="trigger",
                                            channel_id=db_channel.id, status="pending",
                                            attempts=0, payload_summary={})
        db.add(delivery2)
        db.commit()
        sent_payloads = []
        stats_ok = alert_notifier.deliver_pending_notifications(
            db, test_settings, now=current, transport=lambda ch, pl: sent_payloads.append(pl))
        assert stats_ok["sent"] >= 1
        assert any(p["event_id"] == event2.id for p in sent_payloads)
        db.refresh(delivery2)
        assert delivery2.status == "sent" and delivery2.sent_at is not None
        again = alert_notifier.deliver_pending_notifications(
            db, test_settings, now=current, transport=lambda ch, pl: sent_payloads.append(pl))
        assert again["sent"] == 0
        # 通知摘要不包含学生或源码字段
        for p in sent_payloads:
            rendered = json.dumps(p, ensure_ascii=False)
            assert "code_answer" not in rendered and "password" not in rendered


def _sample_payload():
    return {
        "event_id": 1, "phase": "trigger", "rule_name": "x", "title": "t",
        "severity": "P1", "status": "firing", "scope_type": "global",
        "scope_id": "", "summary": "s", "occurrence_count": 1,
        "first_seen_at": None, "last_seen_at": None, "resolved_at": None,
        "link": "/admin/alerts?event=1", "generated_at": None,
    }


def test_feishu_channel_signs_body_with_secret_env(monkeypatch, test_settings):
    monkeypatch.setenv("DAI_TEST_FEISHU_URL", "https://open.feishu.cn/open-apis/bot/v2/hook/test")
    monkeypatch.setenv("DAI_TEST_FEISHU_SECRET", "feishu-test-secret")
    channel = OpsNotificationChannel(
        id=1, name="feishu", kind="feishu", enabled=True, min_severity="P2",
        config={"url_env": "DAI_TEST_FEISHU_URL", "secret_env": "DAI_TEST_FEISHU_SECRET"},
        version=1,
    )
    captured = {}

    def fake_post(url, body, headers, timeout):
        captured.update({"url": url, "body": body, "headers": headers})
        return 200

    alert_notifier.send_channel_notification(
        channel, _sample_payload(), test_settings, http_post=fake_post)
    assert captured["url"] == "https://open.feishu.cn/open-apis/bot/v2/hook/test"
    body = captured["body"]
    assert body["msg_type"] == "text" and body["content"]["text"]
    timestamp = str(body["timestamp"])
    assert timestamp.isdigit()
    string_to_sign = f"{timestamp}\nfeishu-test-secret".encode("utf-8")
    expected = base64.b64encode(
        hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    ).decode("ascii")
    assert body["sign"] == expected
    assert "feishu-test-secret" not in json.dumps(body, ensure_ascii=False)

    # 未配置 secret 时不附加 sign / timestamp
    channel.config = {"url": "https://example.invalid/hook"}
    captured.clear()
    alert_notifier.send_channel_notification(
        channel, _sample_payload(), test_settings, http_post=fake_post)
    assert "timestamp" not in captured["body"] and "sign" not in captured["body"]


def test_alert_http_post_disables_environment_proxy(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 204

    class FakeClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def post(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse()

    monkeypatch.setattr(alert_notifier.httpx, "Client", FakeClient)
    status = alert_notifier._post(
        "http://127.0.0.1:9/hook", {"msg": "告警"}, {"Content-Type": "application/json"}, 2.5)
    assert status == 204
    assert captured["client_kwargs"]["trust_env"] is False
    assert captured["client_kwargs"]["timeout"] == 2.5
    assert captured["url"] == "http://127.0.0.1:9/hook"
    assert captured["json"] == {"msg": "告警"}


def test_delivery_rechecks_live_silence_before_sending(
    client, db_session_factory, test_settings
):
    admin_token, _ = _setup(client, db_session_factory, "live")
    now = utc_now().replace(microsecond=0)
    with db_session_factory() as db:
        channel = OpsNotificationChannel(
            name="live-silence-hook", kind="webhook", enabled=True, min_severity="P2",
            config={"url": "http://127.0.0.1:9/x"}, version=1,
        )
        event = OpsAlertEvent(
            fingerprint="fp-live-silence", rule_name="login_outage", instance_id="inst",
            scope_type="global", scope_id="login", severity="P1", status="resolved",
            title="恢复通知", summary="摘要", details={}, impact={}, occurrence_count=1,
            first_seen_at=now, last_seen_at=now, resolved_at=now,
        )
        db.add_all([channel, event])
        db.flush()
        delivery = OpsNotificationDelivery(
            event_id=event.id, phase="recovery", channel_id=channel.id,
            status="pending", attempts=0, next_attempt_at=now, payload_summary={},
        )
        db.add(delivery)
        db.commit()
        event_id, delivery_id = event.id, delivery.id

    silence = client.post(
        f"{API}/admin/alerts/silences",
        json={"rule_name": "login_outage", "scope_type": "global",
              "scope_id": "login", "duration_minutes": 10, "reason": "临时维护窗口"},
        headers=auth_header(admin_token),
    )
    assert silence.status_code == 201, silence.text

    with db_session_factory() as db:
        sent = []
        stats = alert_notifier.deliver_pending_notifications(
            db, test_settings, now=now + timedelta(seconds=5),
            transport=lambda ch, payload: sent.append(payload),
        )
        assert stats["sent"] == 0 and stats["skipped"] == 1
        assert sent == []
        delivery = db.get(OpsNotificationDelivery, delivery_id)
        assert delivery.status == "pending" and delivery.attempts == 0
        assert as_utc(delivery.next_attempt_at) > now + timedelta(seconds=5)
        event = db.get(OpsAlertEvent, event_id)
        assert event.silent_until is not None
        deliver_at = as_utc(delivery.next_attempt_at) + timedelta(seconds=1)
        stats_after = alert_notifier.deliver_pending_notifications(
            db, test_settings, now=deliver_at,
            transport=lambda ch, payload: sent.append(payload),
        )
        assert stats_after["sent"] == 1 and len(sent) == 1


def test_judge_stall_rule_detects_missing_worker(db_session_factory, test_settings):
    from conftest import make_submission

    sub_id = make_submission(db_session_factory)
    old = (utc_now() - timedelta(minutes=5)).replace(tzinfo=None)
    with db_session_factory() as db:
        sub = db.get(Submission, sub_id)
        sub.grading_status = "queued"
        sub.queued_at = old
        db.commit()
        stats = alert_engine.evaluate_alerts(db, test_settings, rule_names=["judge_stall"])
        assert stats["event_created"] >= 1
        events = db.query(OpsAlertEvent).filter_by(rule_name="judge_stall").all()
        assert any(e.scope_id == "assignment_judge" for e in events)
        assignment_event = next(e for e in events if e.scope_id == "assignment_judge")
        assert "无在线 judge Worker" in assignment_event.summary or "最久等待" in assignment_event.summary


def test_mysql_pool_and_backup_rules(db_session_factory, test_settings):
    from app.models import OpsBackupHeartbeat, OpsInfraSample

    now = utc_now()
    with db_session_factory() as db:
        for i in range(2):
            db.add(OpsInfraSample(
                instance_id=test_settings.instance_id or "test-instance",
                node="host", sampled_at=(now - timedelta(seconds=30 * (i + 1))).replace(tzinfo=None),
                source="mysql", status="ok",
                payload={"pool": {"utilization": 0.92, "checkout_timeouts": 1}, "global": {}},
            ))
        db.commit()
    # instance_id 由 instance_identity 派生；使用其真实值构造样本最稳妥
    from app.services.instance_identity import get_instance_identity

    inst = get_instance_identity(test_settings).instance_id
    with db_session_factory() as db:
        db.query(OpsInfraSample).delete()
        db.add(OpsInfraSample(instance_id=inst, node="host",
                              sampled_at=(now - timedelta(minutes=1)).replace(tzinfo=None),
                              source="mysql", status="ok",
                              payload={"pool": {"utilization": 0.92, "checkout_timeouts": 2}, "global": {}}))
        db.add(OpsBackupHeartbeat(instance_id=inst, batch_id="b1", kind="generate",
                                  status="ok", reported_at=(now - timedelta(hours=2)).replace(tzinfo=None),
                                  summary={}))
        db.commit()
        stats = alert_engine.evaluate_alerts(
            db, test_settings, now=now, rule_names=["mysql_pool_exhausted", "backup_gap"])
        assert stats["event_created"] >= 2
        rule_names = {e.rule_name for e in db.query(OpsAlertEvent).all()}
        assert {"mysql_pool_exhausted", "backup_gap"} <= rule_names


def _set_grants(db_factory, username, permissions):
    from app.services.ops_permissions import set_user_grants

    with db_factory() as db:
        user = db.query(User).filter_by(username=username).one()
        admin = db.query(User).filter_by(role="admin").order_by(User.id).first()
        set_user_grants(db, user_id=user.id, permissions=permissions, actor=admin)


def test_task_recovery_categories_actions_and_idempotency(client, db_session_factory, test_settings):
    admin_token, teacher_token = _setup(client, db_session_factory, "rec")
    old = (utc_now() - timedelta(hours=1)).replace(tzinfo=None)
    sub_id = make_submission(db_session_factory)
    with db_session_factory() as db:
        sub = db.get(Submission, sub_id)
        sub.grading_status = "running"
        sub.status = "running"
        sub.claim_token = "old-token"
        sub.started_at = old
        sub.heartbeat_at = old
        sub.attempt_count = 1
        db.commit()

    listed = client.get(f"{API}/admin/task-recovery/tasks?task_type=judge_assignment",
                        headers=auth_header(admin_token))
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    target = next(i for i in items if i["task_id"] == sub_id)
    assert target["category"] == "interrupted"
    assert "requeue" in target["allowed_actions"]
    state_version = target["state_version"]

    preview = client.post(f"{API}/admin/task-recovery/preview", json={
        "task_type": "judge_assignment", "task_id": sub_id, "action": "requeue"},
        headers=auth_header(admin_token))
    assert preview.status_code == 200 and preview.json()["allowed"] is True

    # 教师无权执行
    denied = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub_id, "action": "requeue",
        "reason": "worker crashed", "idempotency_key": "k-deny", "expected_state": state_version,
    }, headers=auth_header(teacher_token))
    assert denied.status_code == 403

    # 状态不匹配拒绝
    stale = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub_id, "action": "requeue",
        "reason": "worker crashed", "idempotency_key": "k-stale", "expected_state": "bogus",
    }, headers=auth_header(admin_token))
    assert stale.status_code == 409

    executed = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub_id, "action": "requeue",
        "reason": "worker 崩溃后恢复", "idempotency_key": "k-1", "expected_state": state_version,
    }, headers=auth_header(admin_token))
    assert executed.status_code == 200, executed.text
    body = executed.json()
    assert body["idempotent_replay"] is False
    assert body["after"]["grading_status"] == "queued"
    assert body["after"]["has_claim"] is False
    assert body["audit"]["action"] == "requeue" and body["audit"]["actor_id"] is not None
    with db_session_factory() as db:
        sub = db.get(Submission, sub_id)
        assert sub.grading_status == "queued" and sub.claim_token is None
        assert sub.attempt_count == 1  # 认领次数未增加
        assert db.query(OpsTaskRecoveryAudit).count() == 1
        assert db.query(AuditEvent).filter_by(action="ops.task_recovery.execute").count() == 1

    # 幂等重放
    replay = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub_id, "action": "requeue",
        "reason": "重复提交", "idempotency_key": "k-1",
    }, headers=auth_header(admin_token))
    assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True
    assert replay.json()["audit"]["id"] == body["audit"]["id"]

    # 重建回执
    sub2 = make_submission(db_session_factory, question_id=None)
    with db_session_factory() as db:
        sub = db.get(Submission, sub2)
        sub.grading_status = "completed"
        sub.score = 77.0
        sub.status = "queued"
        sub.finished_at = old
        db.commit()
    rebuilt = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub2, "action": "rebuild_receipt",
        "reason": "结果已写但状态未同步", "idempotency_key": "k-2",
    }, headers=auth_header(admin_token))
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["after"]["status"] == "graded"

    # 人工最终分：拒绝覆盖/重试，只允许 preserve
    sub3 = make_submission(db_session_factory)
    with db_session_factory() as db:
        sub = db.get(Submission, sub3)
        sub.grading_status = "completed"
        sub.status = "graded"
        sub.score = 88.0
        sub.result_details = {"manual_review": {"score": 88.0, "reason": "人工核对"}}
        db.commit()
    conflict = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub3, "action": "requeue",
        "reason": "尝试重跑", "idempotency_key": "k-3",
    }, headers=auth_header(admin_token))
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "MANUAL_FINAL_CONFLICT"
    preserved = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub3, "action": "preserve",
        "reason": "核对人工分", "idempotency_key": "k-4",
    }, headers=auth_header(admin_token))
    assert preserved.status_code == 200
    assert preserved.json()["audit"]["category"] == "manual_finalized"
    with db_session_factory() as db:
        assert db.get(Submission, sub3).score == 88.0

    # 转人工复核
    sub4 = make_submission(db_session_factory)
    with db_session_factory() as db:
        sub = db.get(Submission, sub4)
        sub.grading_status = "running"
        sub.status = "running"
        sub.claim_token = "tok4"
        sub.started_at = old
        sub.heartbeat_at = old
        db.commit()
    reviewed = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub4, "action": "to_review",
        "reason": "结果未知转复核", "idempotency_key": "k-5",
    }, headers=auth_header(admin_token))
    assert reviewed.status_code == 200
    assert reviewed.json()["after"]["status"] == "review_required"

    # 操作权限细分：只授予 monitoring:view 的管理员可查看不可恢复
    create_user(db_session_factory, "limited_admin", "admin")
    _set_grants(db_session_factory, "limited_admin", ["monitoring:view"])
    limited_token, _ = login(client, "limited_admin")
    assert client.get(f"{API}/admin/task-recovery/tasks",
                      headers=auth_header(limited_token)).status_code == 200
    forbidden = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_assignment", "task_id": sub_id, "action": "freeze",
        "reason": "无权限", "idempotency_key": "k-6",
    }, headers=auth_header(limited_token))
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"]["code"] == "OPS_PERMISSION_DENIED"
    # 管理员可调整授权
    target = None
    with db_session_factory() as db:
        target = db.query(User).filter_by(username="limited_admin").one()
    updated = client.put(f"{API}/admin/monitoring/permissions/{target.id}", json={
        "permissions": ["monitoring:view", "recovery:execute"],
    }, headers=auth_header(admin_token))
    assert updated.status_code == 200
    assert "recovery:execute" in updated.json()["permissions"]


def test_exam_task_recovery_requeue_and_rebuild(client, db_session_factory, test_settings):
    admin_token, _ = _setup(client, db_session_factory, "erec")
    old = (utc_now() - timedelta(hours=2)).replace(tzinfo=None)
    chain = make_exam_chain(db_session_factory, student_username="erec_student")
    with db_session_factory() as db:
        from app.models import ExamAnswer, ExamSubmission

        sub = db.get(ExamSubmission, chain["submission_id"])
        sub.status = "grading"
        sub.submitted_at = old
        ans = db.get(ExamAnswer, chain["answer_id"])
        ans.grading_status = "running"
        ans.claim_token = "exam-tok"
        ans.started_at = old
        ans.heartbeat_at = old
        ans.result_details = {"deterministic": {}}
        db.commit()
    result = client.post(f"{API}/admin/task-recovery/execute", json={
        "task_type": "judge_exam", "task_id": chain["answer_id"], "action": "requeue",
        "reason": "考试判题中断", "idempotency_key": "exam-req-1",
    }, headers=auth_header(admin_token))
    assert result.status_code == 200, result.text
    assert result.json()["after"]["grading_status"] == "queued"


def test_maintenance_control_state_machine_and_write_freeze(client, app, db_session_factory, test_settings):
    admin_token, teacher_token = _setup(client, db_session_factory, "mnt")
    status = client.get(f"{API}/admin/maintenance/status", headers=auth_header(admin_token))
    assert status.status_code == 200 and status.json()["state"] == "normal"

    def transition(state, **extra):
        return client.post(f"{API}/admin/maintenance/transition", json={
            "target_state": state, "reason": "发布切换演练", **extra,
        }, headers=auth_header(admin_token))

    # 非法跳转
    assert transition("migrating").status_code == 409
    # 教师无权
    assert client.post(f"{API}/admin/maintenance/transition", json={
        "target_state": "freeze_new", "reason": "x"}, headers=auth_header(teacher_token)).status_code == 403

    freeze = transition("freeze_new", target_version="v2")
    assert freeze.status_code == 200, freeze.text
    freeze_body = freeze.json()
    assert freeze_body["state"] == "freeze_new" and freeze_body["generation"] == 1
    assert freeze_body["operation_id"]
    # 停写状态生效：新任务写入被 503 拒绝（可识别维护回执），在考答卷保存/交卷路径仍放行
    blocked = client.post(f"{API}/judge/submissions", json={}, headers=auth_header(admin_token))
    assert blocked.status_code == 503, blocked.text
    assert blocked.json()["detail"]["code"] == "MAINTENANCE_IN_PROGRESS"
    assert blocked.json()["detail"]["retryable"] is True
    exam_path = client.put(f"{API}/exams/1/answers", json={}, headers=auth_header(admin_token))
    assert exam_path.status_code != 503
    # 健康检查不受影响
    assert client.get(f"{API}/health/live").status_code == 200

    confirm = client.post(f"{API}/admin/maintenance/confirm", json={"role": "api"},
                          headers=auth_header(admin_token))
    assert confirm.status_code == 200 and confirm.json()["recorded"] is True
    cur = client.get(f"{API}/admin/maintenance/status", headers=auth_header(admin_token)).json()
    assert "api" in {c["role"] for c in cur["confirmations"]}
    assert "worker:judge" not in cur["unconfirmed_roles"]

    inflight = transition("in_flight")
    assert inflight.status_code == 200 and inflight.json()["generation"] == 2
    quiesced = transition("quiesced")
    assert quiesced.status_code == 200 and quiesced.json()["state"] == "quiesced"
    # 静止状态：在考答卷写入也停止，Worker 与后台调度暂停消费
    assert maintenance_service.consumption_paused(test_settings) is True
    frozen_exam = client.put(f"{API}/exams/1/answers", json={}, headers=auth_header(admin_token))
    assert frozen_exam.status_code == 503
    assert transition("quiesced").status_code == 409  # 不能原地重复
    migrating = transition("migrating", target_version="v2")
    assert migrating.status_code == 200
    # 并发代次保护
    stale = transition("normal", expected_generation=1)
    assert stale.status_code == 409
    resume = transition("normal", expected_generation=migrating.json()["generation"])
    assert resume.status_code == 200 and resume.json()["state"] == "normal"
    assert maintenance_service.consumption_paused(test_settings) is False
    # 恢复后写路径不再被维护拦截
    after = client.post(f"{API}/judge/submissions", json={}, headers=auth_header(admin_token))
    assert after.status_code != 503
    # 状态转移审计记录
    with db_session_factory() as db:
        assert db.query(AuditEvent).filter_by(action="ops.maintenance.transition").count() >= 4


def test_request_trace_links_request_task_and_attempt(client, db_session_factory, test_settings, redis_client):
    from app.services import judge_queue
    from app.services.task_trace import record_execution_result, record_task_link
    from app.logging_config import set_request_id

    admin_token, _ = _setup(client, db_session_factory, "trace")
    rid = "req_trace_001"
    token = set_request_id(rid)
    try:
        with db_session_factory() as db:
            assert record_task_link(db, task_type="judge_assignment", task_id=999,
                                    idempotency_key="idem-1", detail={"attempt": 1})
            db.commit()
    finally:
        from app.logging_config import _request_id_var
        _request_id_var.reset(token)

    class LocalSessionFactory:
        def __call__(self):
            return db_session_factory()

    exec_inst = "inst:boot1"
    record_task_service = __import__("app.services.task_trace", fromlist=["record_execution_attempt"])
    record_task_service.record_execution_attempt(
        LocalSessionFactory(), task_type="judge_assignment", task_id="999",
        worker_role="judge", execution_instance=exec_inst, payload={"attempt": 1},
        request_id=rid,
    )
    record_execution_result(
        LocalSessionFactory(), task_type="judge_assignment", task_id="999",
        execution_instance=exec_inst, outcome="completed", result_revision=3,
    )
    resp = client.get(f"{API}/admin/monitoring/trace?request_id={rid}", headers=auth_header(admin_token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["found"] is True
    chain = next(t for t in body["tasks"] if t["task_id"] == "999")
    assert chain["client_idempotency_key"] == "idem-1"
    attempts = chain["all_attempts"]
    outcomes = [a["outcome"] for a in attempts]
    assert "completed" in outcomes
    assert any(a["worker_role"] == "judge" for a in attempts)
    assert any(a["result_revision"] == 3 for a in attempts)

    # enqueue_job 在请求上下文中写入追踪关联并附带请求编号
    sub_id = make_submission(db_session_factory)
    token = set_request_id("req_enqueue_001")
    try:
        with db_session_factory() as db:
            assert judge_queue.enqueue_job(db, job_type="assignment", object_id=sub_id) is True
    finally:
        from app.logging_config import _request_id_var
        _request_id_var.reset(token)
    with db_session_factory() as db:
        links = db.query(OpsTaskExecution).filter_by(
            task_type="judge_assignment", task_id=str(sub_id), request_id="req_enqueue_001").all()
        assert len(links) == 1 and links[0].outcome == "enqueued"
    raw = redis_client.lindex(test_settings.judge_queue_name, 0)
    assert raw is not None
    payload = json.loads(raw)
    assert payload["id"] == sub_id and payload.get("request_id") == "req_enqueue_001"


def test_backup_heartbeats_persist_instance_identity_and_satisfy_rule(
    client, db_session_factory, test_settings,
):
    from app.models import OpsBackupHeartbeat
    from app.services.instance_identity import get_instance_identity

    admin = create_user(db_session_factory, "hb_admin", "admin")
    token, _ = login(client, "hb_admin")
    instance_id = get_instance_identity(test_settings).instance_id
    now = utc_now()
    for kind in ("generate", "offsite", "verify"):
        resp = client.post(f"{API}/admin/monitoring/backup-heartbeats", headers=auth_header(token), json={
            "batch_id": f"rp-hb-{kind}", "kind": kind, "recovery_point_id": "rp-hb",
            "status": "ok", "reported_at": now.isoformat(),
            "summary": {"kind": kind},
        })
        assert resp.status_code in (200, 201), resp.text
        assert resp.json()["instance_id"] == instance_id
    with db_session_factory() as db:
        rows = db.query(OpsBackupHeartbeat).all()
        assert {r.kind for r in rows} == {"generate", "offsite", "verify"}
        assert {r.instance_id for r in rows} == {instance_id}
        stats = alert_engine.evaluate_alerts(
            db, test_settings, now=now, rule_names=["backup_gap"])
        assert stats["event_created"] == 0
        refreshed = stats.get("recovered", 0)
        assert refreshed == 0 or isinstance(refreshed, int)


def test_worker_heartbeat_config_keys_and_instance_filter(db_session_factory, test_settings):
    from app.models import OpsWorkerHeartbeat
    from app.services import worker_heartbeat
    from app.services.instance_identity import get_instance_identity

    assert worker_heartbeat.heartbeat_interval_seconds(test_settings) == 10
    assert worker_heartbeat.heartbeat_ttl_seconds(test_settings) == test_settings.monitoring_worker_ttl_seconds
    inst = get_instance_identity(test_settings).instance_id
    now = utc_now().replace(tzinfo=None)
    with db_session_factory() as db:
        db.add(OpsWorkerHeartbeat(
            instance_id=inst, role="judge", boot_id="this-1",
            state="idle", heartbeat_at=now,
            app_version="1.0.0", queues=["judge"],
        ))
        db.add(OpsWorkerHeartbeat(
            instance_id="other-instance", role="judge", boot_id="other-1",
            state="idle", heartbeat_at=now,
            app_version="1.0.0", queues=["judge"],
        ))
        db.commit()
        latest = worker_heartbeat.latest_worker_heartbeats(db, test_settings)
        assert {r["boot_id"] for r in latest["judge"]["replicas"]} == {"this-1"}


def test_task_recovery_uuid_batch_and_normal_submission_regression(
    client, db_session_factory, test_settings,
):
    from uuid import uuid4
    from app.models import AdminBatch

    admin_token, _ = _setup(client, db_session_factory, "rec_uuid")
    headers = auth_header(admin_token)
    now = utc_now()
    old = (now - timedelta(hours=1)).replace(tzinfo=None)
    batch_id = str(uuid4())
    accepted_sub_id = make_submission(db_session_factory)
    with db_session_factory() as db:
        admin = db.query(User).filter_by(username="rec_uuid_admin").one()
        db.add(AdminBatch(
            id=batch_id, actor_id=admin.id, kind="students", status="applying",
            scope={}, summary={}, preview_digest="digest-1", policy_version=1,
            expires_at=(now + timedelta(hours=6)).replace(tzinfo=None),
            lease_token="tok-ab", lease_until=old, attempts=1,
        ))
        sub = db.get(Submission, accepted_sub_id)
        sub.grading_status = "completed"
        sub.status = "accepted"
        sub.score = 100.0
        sub.finished_at = old
        db.commit()

    listed = client.get(f"{API}/admin/task-recovery/tasks", headers=headers)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert any(i["task_type"] == "account_batch" and i["task_id"] == batch_id for i in items)
    assert not any(i["task_type"] == "judge_assignment" and i["task_id"] == accepted_sub_id for i in items)

    preview = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
        "task_type": "account_batch", "task_id": batch_id, "action": "requeue",
    })
    assert preview.status_code == 200 and preview.json()["allowed"] is True
    executed = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "account_batch", "task_id": batch_id, "action": "requeue",
        "reason": "租约过期重排", "idempotency_key": "rec-uuid-1",
    })
    assert executed.status_code == 200 and executed.json()["audit"]["task_id"] == batch_id
    audits = client.get(
        f"{API}/admin/task-recovery/audits?task_type=account_batch&task_id={batch_id}",
        headers=headers,
    )
    assert audits.status_code == 200 and len(audits.json()["items"]) == 1
