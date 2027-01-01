"""AI 服务与成本（专项 07）：模块门禁、用量台账、计价预算、账单核对与降级。"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from conftest import auth_header, create_user, login

from app.config import Settings
from app.models import (
    AiBillReconciliation, AiBudgetConfig, AiPricingVersion, AiUsageLedger, AuditEvent,
    OpsAlertEvent,
)
from app.services import ai_accounting_service as accounting
from app.services import alert_engine
from app.services.ai_client import AIServiceError, DeepSeekClient
from app.services.time_utils import utc_now

API = "/api/v1"


def _settings(base, **overrides):
    return Settings(**{**base.model_dump(), **overrides})


def _engine_for(test_settings):
    from app.database import create_engine_from_url

    engine = create_engine_from_url(test_settings.database_url)
    accounting.bind_accounting_engine(engine)
    return engine


def _mock_transport(*responses):
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        if not queue:
            raise AssertionError("unexpected extra AI request")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        status, payload = item
        return httpx.Response(status, json=payload, headers={"x-request-id": payload.get("id", "req-ai")})

    return httpx.MockTransport(handler)


def _ok_response(content='{"ok": true}', tokens=(100, 50), request_id="prov-1"):
    return (200, {
        "id": request_id,
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
    })


def test_ai_disabled_blocks_every_module_without_outbound_and_records_policy_event(
    db_session_factory, test_settings, monkeypatch,
):
    engine = _engine_for(test_settings)
    try:
        disabled = _settings(test_settings, ai_enabled=False)
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={})

        client = DeepSeekClient(disabled, transport=httpx.MockTransport(handler))
        for module in ("assignment", "exam", "lab", "practice"):
            with pytest.raises(AIServiceError) as exc:
                client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading", module=module)
            assert exc.value.code == "module_disabled" and exc.value.retryable is False
        assert calls == []  # 零外呼
        client.close()
        with db_session_factory() as db:
            assert db.query(AiUsageLedger).count() == 0
            blocked = db.query(AuditEvent).filter_by(action="ai.policy_blocked").all()
            assert len(blocked) == 4
            assert {b.target_id for b in blocked} == {"assignment", "exam", "lab", "practice"}
        # 状态接口按角色说明受影响功能，配置就绪与真实调用成功分开
        status = accounting.ai_status_for_settings(None, disabled)
        assert status["enabled"] is False and status["ready"] is False
        assert status["modules"]["exam"]["affected"] is True
        assert status["affected_features"]
        assert status["verified_recent_success"] is False
    finally:
        engine.dispose()


def test_module_allowlist_and_success_ledger_pricing_and_retry_idempotency(
    db_session_factory, test_settings,
):
    engine = _engine_for(test_settings)
    try:
        settings = _settings(test_settings, ai_enabled=True, ai_api_key="test-key",
                             ai_allowed_modules="assignment,exam")
        with db_session_factory() as db:
            # 未允许模块：拦截且无网络调用
            client = DeepSeekClient(settings, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
            with pytest.raises(AIServiceError) as exc:
                client.chat_json([{"role": "user", "content": "x"}], operation="lab_grading", module="lab")
            assert exc.value.code == "module_disabled"
            client.close()

        # 计价版本 v1
        admin = create_user(db_session_factory, "ai_admin", "admin")
        with db_session_factory() as db:
            v1 = accounting.create_pricing_version(db, actor=admin, payload={
                "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                "currency": "CNY", "unit": "per_1k_tokens",
                "prompt_price": "0.002", "completion_price": "0.006", "version": "v1",
            })
            assert v1["version"] == "v1"
            with pytest.raises(Exception):
                accounting.create_pricing_version(db, actor=admin, payload={
                    "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                    "currency": "CNY", "unit": "per_1k_tokens",
                    "prompt_price": "-1", "completion_price": "0.006", "version": "v-bad",
                })
            db.rollback()

        transport = _mock_transport(_ok_response(tokens=(100, 50), request_id="prov-ok-1"))
        client = DeepSeekClient(settings, transport=transport)
        result = client.chat_json(
            [{"role": "user", "content": "x"}], operation="ai_grading",
            module="assignment", purpose="grading", task_type="submission",
            task_id="42", revision=3,
        )
        assert result == {"ok": True}
        client.close()
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).one()
            assert row.module == "assignment" and row.purpose == "grading"
            assert row.task_id == "42" and row.revision == 3
            assert row.prompt_tokens == 100 and row.completion_tokens == 50
            assert row.provider_request_id == "prov-ok-1"
            assert row.pricing_version_id == v1["id"]
            # 100/1000*0.002 + 50/1000*0.006 = 0.0002 + 0.0003
            assert row.estimated_cost == Decimal("0.000500")
            assert row.outcome == "success"
            first_id = row.id
            # 重复回放同一逻辑调用+尝试号不增加第二笔费用
            again = accounting.record_ai_attempt(
                settings=settings, logical_call_id=row.logical_call_id, attempt_no=1,
                operation="ai_grading", outcome="success", module="assignment",
                purpose="grading", prompt_tokens=100, completion_tokens=50,
            )
            assert again in (None, first_id)
            assert db.query(AiUsageLedger).count() == 1
            # 证据校验失败与业务未采用分别统计，但已返回用量仍计入成本
            assert accounting.mark_ledger_outcomes([first_id], "evidence_failed") == 1
            db.rollback()  # 结束当前事务快照，读取外部隔离写入的终态
            row = db.get(AiUsageLedger, first_id)
            assert row.outcome == "evidence_failed" and row.estimated_cost == Decimal("0.000500")

            # 变价新增版本，旧版本保留原值
            v2 = accounting.create_pricing_version(db, actor=admin, payload={
                "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                "currency": "CNY", "unit": "per_1k_tokens",
                "prompt_price": "0.004", "completion_price": "0.008", "version": "v2",
            })
            old_v1 = db.get(AiPricingVersion, v1["id"])
            assert float(old_v1.prompt_price) == 0.002
            assert old_v1.effective_to is not None
    finally:
        engine.dispose()


def test_missing_usage_pricing_and_write_failure_buffering(db_session_factory, test_settings):
    engine = _engine_for(test_settings)
    try:
        settings = _settings(test_settings, ai_enabled=True, ai_api_key="test-key")
        # 供应方未返回 usage（无计价版本）→ usage_missing + 待核对
        transport = _mock_transport((200, {
            "id": "prov-nousage",
            "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
        }))
        client = DeepSeekClient(settings, transport=transport)
        client.chat_json([{"role": "user", "content": "x"}], operation="rubric_generation",
                         module="assignment", purpose="rubric_generation")
        client.close()
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).one()
            assert row.usage_missing is True and row.estimated_cost is None
            assert row.pricing_version_id is None

        # 写入失败进入可恢复缓冲，恢复后补录且不重复计费
        def broken_factory():
            raise RuntimeError("db down")

        row_id = accounting.record_ai_attempt(
            settings=settings, logical_call_id="logical-buffer-1", attempt_no=1,
            operation="ai_grading", outcome="success", module="exam", purpose="grading",
            prompt_tokens=10, completion_tokens=5, session_factory=broken_factory,
        )
        assert row_id is None
        stats = accounting.accounting_write_stats()
        assert stats["pending"] == 1 and stats["failed"] >= 1
        flushed = accounting.flush_pending_ledger()
        assert flushed == 1
        assert accounting.accounting_write_stats()["pending"] == 0
        with db_session_factory() as db:
            buffered = db.query(AiUsageLedger).filter_by(logical_call_id="logical-buffer-1").one()
            assert buffered.module == "exam"
    finally:
        engine.dispose()


def test_timeout_rate_limit_degradation_and_overview_metrics(db_session_factory, test_settings):
    engine = _engine_for(test_settings)
    try:
        settings = _settings(test_settings, ai_enabled=True, ai_api_key="test-key",
                             ai_max_retries=1, ai_allowed_modules="assignment,exam,lab,practice")
        transport = _mock_transport(
            httpx.ReadTimeout("timeout"),
            (429, {"error": "rate limited"}),
        )
        client = DeepSeekClient(settings, transport=transport)
        with pytest.raises(AIServiceError) as exc:
            client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading",
                             module="assignment", purpose="grading")
        assert exc.value.code == "http_429"
        client.close()
        with db_session_factory() as db:
            rows = db.query(AiUsageLedger).order_by(AiUsageLedger.attempt_no).all()
            assert [r.outcome for r in rows] == ["timeout", "rate_limited"]
            assert rows[0].billed_unknown is True  # 超时且受理情况不明
            assert rows[1].billed_unknown is False and rows[1].usage_missing is True
            assert rows[0].logical_call_id == rows[1].logical_call_id
            assert rows[0].attempt_no == 1 and rows[1].attempt_no == 2
            overview = accounting.ai_overview(db, settings=settings, hours=24)
            assert overview["summary"]["attempts"] == 2
            assert overview["summary"]["failed"] == 2
            assert overview["summary"]["billed_unknown"] == 1
            assert overview["items"][0]["failure_rate"] == 1.0
            # 台账按实际尝试计入；学生最终分不受供应商失败影响由确定性判题保留
            assert overview["status"]["enabled"] is True
    finally:
        engine.dispose()


def test_budget_alert_and_bill_reconciliation(client, db_session_factory, test_settings):
    engine = _engine_for(test_settings)
    try:
        admin = create_user(db_session_factory, "gov_admin", "admin")
        create_user(db_session_factory, "gov_teacher", "teacher")
        admin_token, _ = login(client, "gov_admin")
        teacher_token, _ = login(client, "gov_teacher")
        # 非管理员不能访问治理配置
        assert client.get(f"{API}/ai-grading/governance/pricing",
                          headers=auth_header(teacher_token)).status_code == 403
        # 创建计价与预算
        pricing = client.post(f"{API}/ai-grading/governance/pricing", headers=auth_header(admin_token), json={
            "provider": "aihub.codingpython.cn", "model": test_settings.ai_model,
            "currency": "CNY", "unit": "per_1k_tokens", "prompt_price": "0.5",
            "completion_price": "1.0", "version": "budget-v1",
        })
        assert pricing.status_code == 201, pricing.text
        # 写入 0.8 元用量
        now = utc_now()
        with db_session_factory() as db:
            pricing_row = db.query(AiPricingVersion).filter_by(version="budget-v1").one()
            db.add(AiUsageLedger(
                instance_id="inst", logical_call_id="call-budget-1", attempt_no=1,
                task_type="submission", task_id="1", module="assignment",
                purpose="grading", operation="ai_grading",
                provider="aihub.codingpython.cn", model=test_settings.ai_model,
                pricing_version_id=pricing_row.id, prompt_tokens=1000,
                completion_tokens=300, latency_ms=10, outcome="success",
                estimated_cost=Decimal("0.800000"), billed_unknown=False, usage_missing=False,
                created_at=(now - timedelta(minutes=5)).replace(tzinfo=None),
            ))
            db.commit()
        budget = client.put(f"{API}/ai-grading/governance/budgets", headers=auth_header(admin_token), json={
            "scope": "global", "currency": "CNY", "period": "daily",
            "amount": 1.0, "alert_ratios": [0.8, 1.0],
        })
        assert budget.status_code == 200, budget.text
        
        budgets = client.get(f"{API}/ai-grading/governance/budgets", headers=auth_header(admin_token)).json()["items"]
        assert budgets[0]["used"] == 0.8 and budgets[0]["ratio"] == 0.8
        with db_session_factory() as db:
            stats = alert_engine.evaluate_alerts(
                db, _settings(test_settings, ai_enabled=True), now=now, rule_names=["ai_budget"])
            assert stats["event_created"] == 1
            event = db.query(OpsAlertEvent).filter_by(rule_name="ai_budget").one()
            assert "预算" in event.summary and event.scope_id == "global:daily"

        # 账单核对：平台估算与供应商账单有差 → 待核对；带上调整后匹配
        period_start = (now - timedelta(hours=1)).isoformat()
        period_end = (now + timedelta(hours=1)).isoformat()
        rec = client.post(f"{API}/ai-grading/governance/reconciliations", headers=auth_header(admin_token), json={
            "period_start": period_start, "period_end": period_end,
            "provider": "aihub.codingpython.cn", "model": test_settings.ai_model,
            "provider_usage": {"amount": 0.9, "tokens": 1300},
        })
        assert rec.status_code == 201, rec.text
        body = rec.json()
        assert body["platform_estimated"] == pytest.approx(0.8)
        assert body["status"] == "pending"
        assert body["difference"] == pytest.approx(0.1)
        matched = client.post(f"{API}/ai-grading/governance/reconciliations", headers=auth_header(admin_token), json={
            "period_start": period_start, "period_end": period_end,
            "provider": "aihub.codingpython.cn", "model": test_settings.ai_model,
            "provider_usage": {"amount": 0.9, "tokens": 1300},
            "adjustment": 0.1, "adjustment_reason": "供应商优惠调整",
        })
        assert matched.status_code == 201
        assert matched.json()["status"] == "matched" and matched.json()["difference"] == pytest.approx(0.0)
    finally:
        engine.dispose()


def test_governance_separates_currencies_in_budgets_alerts_and_bills(client, db_session_factory, test_settings):
    create_user(db_session_factory, "multi_cost", "admin")
    headers = auth_header(login(client, "multi_cost")[0])
    path = f"{API}/ai-grading/governance/reconciliations"
    now = utc_now().replace(hour=12, minute=0, second=0, microsecond=0)
    with db_session_factory.begin() as db:
        for currency, cost in (("USD", 2), ("CNY", 5)):
            price = AiPricingVersion(provider="p", model="m", version=currency, currency=currency,
                                     effective_from=(now - timedelta(hours=1)).replace(tzinfo=None))
            db.add(price)
            db.flush()
            db.add(AiUsageLedger(logical_call_id=f"multi-{currency}", outcome="success", module="assignment",
                                 provider="p", model="m", pricing_version_id=price.id, estimated_cost=cost,
                                 created_at=now.replace(tzinfo=None)))
            db.add(AiBudgetConfig(scope="global", period="daily", amount=4, currency=currency))
    with db_session_factory() as db:
        budgets = accounting.budget_status(db, test_settings, now=now)
        assert {b["currency"]: (b["used"], b["requests"]) for b in budgets} == {"USD": (2, 1), "CNY": (5, 1)}
        findings = accounting.budget_findings(db, settings=test_settings, now=now)
        assert len({f["scope_id"] for f in findings}) == 2
        assert {f["details"]["currency"]: f["triggered"] for f in findings} == {"CNY": True, "USD": False}
        summary = accounting.ai_overview(db, settings=test_settings, now=now)["summary"]
        assert summary["estimated_cost"] is None and summary["currency"] is None
        assert summary["cost_by_currency"] == {"CNY": 5, "USD": 2}
    payload = {"period_start": (now - timedelta(hours=1)).isoformat(),
               "period_end": (now + timedelta(hours=1)).isoformat(), "provider_usage": {"amount": 2}}
    rejected = client.post(path, headers=headers, json=payload)
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "RECONCILE_CURRENCY_REQUIRED"
    matched = client.post(path, headers=headers, json={**payload, "currency": "USD"})
    assert matched.status_code == 201, matched.text
    assert matched.json()["platform_estimated"] == 2 and matched.json()["status"] == "matched"
    saved = client.get(path, headers=headers).json()["items"]
    assert len(saved) == 1 and saved[0]["currency"] == "USD" and saved[0]["difference"] == 0
    for invalid in ({"adjustment": "NaN"}, {"adjustment": "1000000000000"},
                    {"provider_usage": {"amount": "Infinity"}}):
        assert client.post(path, headers=headers, json={**payload, "currency": "USD", **invalid}).status_code == 422
    assert len(client.get(path, headers=headers).json()["items"]) == 1
    for invalid in ({"amount": "100000000000000"}, {"amount": 20, "alert_ratios": 1}):
        assert client.put(f"{API}/ai-grading/governance/budgets", headers=headers, json=invalid).status_code == 422
    price = {"provider": "p", "model": "m", "version": "v3", "prompt_price": "10000000000"}
    assert client.post(f"{API}/ai-grading/governance/pricing", headers=headers, json=price).status_code == 422


def test_reconciliation_pending_on_difference_and_missing_usage(client, db_session_factory, test_settings):
    engine = _engine_for(test_settings)
    try:
        admin = create_user(db_session_factory, "rec_admin", "admin")
        token, _ = login(client, "rec_admin")
        now = utc_now()
        with db_session_factory() as db:
            db.add(AiUsageLedger(
                instance_id="inst", logical_call_id="rec-missing-1", attempt_no=1,
                module="exam", purpose="grading", operation="ai_grading",
                provider="p", model="m", prompt_tokens=0, completion_tokens=0,
                outcome="success", estimated_cost=None, billed_unknown=True,
                usage_missing=True, created_at=(now - timedelta(minutes=10)).replace(tzinfo=None),
            ))
            db.commit()
        resp = client.post(f"{API}/ai-grading/governance/reconciliations", headers=auth_header(token), json={
            "period_start": (now - timedelta(hours=1)).isoformat(),
            "period_end": (now + timedelta(hours=1)).isoformat(),
            "provider": "p", "model": "m", "provider_usage": {"amount": 2.0},
            "adjustment": 0.5, "adjustment_reason": "汇率与赠送额度调整",
        })
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["status"] == "pending"
        assert body["missing_usage_count"] == 1
        assert body["pending_items"] and body["pending_items"][0]["reason"] in ("计量缺失", "未知费用")
        assert body["adjustment"] == 0.5 and body["adjustment_reason"] == "汇率与赠送额度调整"
        assert body["difference"] == pytest.approx(1.5)
        # 审计记录保留调整依据
        with db_session_factory() as db:
            assert db.query(AuditEvent).filter_by(action="ai.bill.reconcile").count() == 1
            assert db.query(AiBillReconciliation).count() == 1
    finally:
        engine.dispose()


def test_ai_status_and_monitoring_overview_api(client, db_session_factory, test_settings):
    engine = _engine_for(test_settings)
    try:
        create_user(db_session_factory, "aiv_admin", "admin")
        token, _ = login(client, "aiv_admin")
        status = client.get(f"{API}/ai-grading/status", headers=auth_header(token))
        assert status.status_code == 200, status.text
        data = status.json()
        assert data["enabled"] is True and data["ready"] is True
        assert set(data["modules"]) == {"assignment", "exam", "lab", "practice"}
        assert data["checks"]["api_key_configured"] is True
        assert "formal_ai_queue" in data["queue_checks"]
        overview = client.get(f"{API}/admin/monitoring/ai-overview?hours=24", headers=auth_header(token))
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert "summary" in body and "status" in body and "items" in body
        assert {"ai_grading", "practice_ai", "ai_setup"} <= {b["workload"] for b in body["backlog"]}
        pressed = client.post(f"{API}/admin/alerts/evaluate", headers=auth_header(token),
                              json={"rule_names": ["ai_budget"]})
        assert pressed.status_code == 200
    finally:
        engine.dispose()


def test_pending_ledger_replay_keeps_pricing_and_400_fallback_counts_success_attempt(
    db_session_factory, test_settings,
):
    engine = _engine_for(test_settings)
    try:
        settings = _settings(test_settings, ai_enabled=True, ai_api_key="test-key",
                             ai_allowed_modules="assignment")
        admin = create_user(db_session_factory, "replay_admin", "admin")
        with db_session_factory() as db:
            pricing = accounting.create_pricing_version(db, actor=admin, payload={
                "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                "currency": "CNY", "unit": "per_1k_tokens",
                "prompt_price": "0.002", "completion_price": "0.006", "version": "replay-v1",
            })

        # 写库失败缓冲补录时仍按供应方/模型匹配计价版本并写入费用
        def broken_factory():
            raise RuntimeError("db down")

        accounting.record_ai_attempt(
            settings=settings, logical_call_id="logical-replay-pricing", attempt_no=1,
            operation="ai_grading", outcome="success", module="assignment", purpose="grading",
            prompt_tokens=100, completion_tokens=50, session_factory=broken_factory,
        )
        assert accounting.flush_pending_ledger() >= 1
        with db_session_factory() as db:
            replayed = db.query(AiUsageLedger).filter_by(
                logical_call_id="logical-replay-pricing").one()
            assert replayed.pricing_version_id == pricing["id"]
            assert replayed.estimated_cost == Decimal("0.000500")

        # 400 response_format 降级：第一次失败与第二次成功均按实际尝试入账
        transport = _mock_transport(
            (400, {"error": {"message": "response_format unsupported"}, "id": "prov-400"}),
            _ok_response(tokens=(10, 5), request_id="prov-fallback-ok"),
        )
        client = DeepSeekClient(settings, transport=transport)
        result = client.chat_json(
            [{"role": "user", "content": "x"}], operation="ai_grading",
            module="assignment", purpose="grading", logical_call_id="logical-format-fallback",
        )
        assert result == {"ok": True}
        client.close()
        with db_session_factory() as db:
            rows = db.query(AiUsageLedger).filter_by(
                logical_call_id="logical-format-fallback").order_by(AiUsageLedger.attempt_no).all()
            assert [r.attempt_no for r in rows] == [1, 2]
            assert [r.outcome for r in rows] == ["error", "success"]
            assert rows[1].provider_request_id == "prov-fallback-ok"
            assert rows[1].prompt_tokens == 10 and rows[1].completion_tokens == 5
            assert rows[1].pricing_version_id == pricing["id"]
            assert rows[1].estimated_cost == Decimal("0.000050")
    finally:
        engine.dispose()


def test_restricted_admin_cannot_configure_ai_governance_or_escalate(
    client, db_session_factory, test_settings,
):
    from app.models import User
    from app.services.ops_permissions import permissions_for, set_user_grants

    root = create_user(db_session_factory, "ops_root", "admin")
    create_user(db_session_factory, "ops_limited", "admin")
    create_user(db_session_factory, "ops_empty", "admin")
    with db_session_factory() as db:
        limited = db.query(User).filter_by(username="ops_limited").one()
        empty = db.query(User).filter_by(username="ops_empty").one()
        set_user_grants(db, user_id=limited.id, permissions=["monitoring:view"], actor=root)
        # 显式空授权不等于“未限制”，不能再回退为全部权限
        assert set_user_grants(db, user_id=empty.id, permissions=[], actor=root) == []
        assert permissions_for(empty, db) == set()
        # 只能授予自身具备的权限
        with pytest.raises(Exception) as exc:
            set_user_grants(db, user_id=limited.id,
                            permissions=["governance:configure", "recovery:execute"], actor=limited)
        assert getattr(exc.value, "status_code", None) == 403
        db.rollback()

    limited_token, _ = login(client, "ops_limited")
    empty_token, _ = login(client, "ops_empty")
    # 只有 monitoring:view 的运维管理员可读不可配置 AI 计价/预算/账单
    assert client.get(f"{API}/ai-grading/governance/pricing",
                      headers=auth_header(limited_token)).status_code == 200
    assert client.post(f"{API}/ai-grading/governance/pricing", headers=auth_header(limited_token), json={
        "provider": "p", "model": "m", "currency": "CNY", "unit": "per_1k_tokens",
        "prompt_price": "1", "completion_price": "1", "version": "nope",
    }).status_code == 403
    assert client.put(f"{API}/ai-grading/governance/budgets", headers=auth_header(limited_token), json={
        "scope": "global", "currency": "CNY", "period": "daily", "amount": 1.0,
    }).status_code == 403
    # 显式空授权的管理员没有运维读取权限
    assert client.get(f"{API}/ai-grading/governance/pricing",
                      headers=auth_header(empty_token)).status_code == 403
    assert client.get(f"{API}/admin/monitoring/overview",
                      headers=auth_header(empty_token)).status_code == 403
