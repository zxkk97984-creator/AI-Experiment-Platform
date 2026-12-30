"""专项 07 生产化验收修复回归：门禁、台账绑定、业务结果回写、实践模块门禁与治理。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import fakeredis
import httpx
import pytest
from conftest import create_user, make_judge_question
from sqlalchemy import select

from app.config import Settings
from app.models import AiBudgetConfig, AiUsageLedger, AuditEvent, OpsWorkerHeartbeat
from app.services import ai_accounting_service as accounting
from app.services import ai_client
from app.services.ai_client import AIServiceError, DeepSeekClient
from app.services.time_utils import utc_now


def _settings(base, **overrides):
    return Settings(**{**base.model_dump(), **overrides})


def _bind_engine(test_settings):
    from app.database import create_engine_from_url

    engine = create_engine_from_url(test_settings.database_url)
    accounting.bind_accounting_engine(engine)
    return engine


def _ok_response(content='{"ok": true}', tokens=(100, 50), request_id="prov-ok"):
    return httpx.Response(
        200,
        json={
            "id": request_id,
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
        },
        headers={"x-request-id": request_id},
    )


def _transport(*responses):
    queue = list(responses)

    def handler(request):
        if not queue:
            raise AssertionError("unexpected extra AI request")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("configured", [None, "", "   "])
def test_credentials_alone_never_authorize_a_module(configured, test_settings, monkeypatch):
    monkeypatch.delenv("DAI_AI_ALLOWED_MODULES", raising=False)
    if configured is not None:
        monkeypatch.setenv("DAI_AI_ALLOWED_MODULES", configured)
    settings = Settings(_env_file=None, ai_enabled=True, ai_api_key="synthetic-test-only")
    assert not settings.ai_allowed_module_set
    status = accounting.ai_status_for_settings(None, settings)
    assert not status["ready"]
    assert all(not item["enabled"] for item in status["modules"].values())
    engine = _bind_engine(test_settings)
    calls = []
    transport = httpx.MockTransport(lambda request: calls.append(request) or _ok_response())
    client = DeepSeekClient(settings, transport=transport)
    try:
        for module in ("assignment", "exam", "lab", "practice"):
            with pytest.raises(AIServiceError) as exc:
                client.chat_json([{"role": "user", "content": "test"}],
                                 operation="ai_grading", module=module)
            assert exc.value.code == "module_disabled"
        assert not calls
    finally:
        client.close()
        engine.dispose()


def test_module_gate_fail_closed_when_disabled_missing_key_or_missing_module(
        db_session_factory, test_settings):
    engine = _bind_engine(test_settings)
    try:
        calls = []

        def handler(request):
            calls.append(request)
            return _ok_response()

        # 默认关闭：即使不传 module 也必须拦截且零外发；module_gate 同样 fail-closed
        disabled = _settings(test_settings, ai_enabled=False, ai_api_key="test-key")
        assert accounting.module_gate(disabled, None) == (False, "外部 AI 总开关关闭（DAI_AI_ENABLED=false）")
        client = DeepSeekClient(disabled, transport=httpx.MockTransport(handler))
        with pytest.raises(AIServiceError) as exc:
            client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading")
        assert exc.value.code == "module_disabled" and exc.value.retryable is False
        client.close()

        # 已开启但缺凭据：传不传 module 都拦截
        no_key = _settings(test_settings, ai_enabled=True, ai_api_key="")
        for kwargs in ({}, {"module": "assignment"}):
            client = DeepSeekClient(no_key, transport=httpx.MockTransport(handler))
            with pytest.raises(AIServiceError) as exc:
                client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading", **kwargs)
            assert exc.value.code == "module_disabled"
            client.close()

        # 已开启且有凭据：缺少/未登记/不在允许清单的模块一律 fail-closed
        enabled = _settings(
            test_settings, ai_enabled=True, ai_api_key="test-key",
            ai_allowed_modules="assignment",
        )
        for kwargs in ({}, {"module": "bogus"}, {"module": "lab"}):
            client = DeepSeekClient(enabled, transport=httpx.MockTransport(handler))
            with pytest.raises(AIServiceError) as exc:
                client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading", **kwargs)
            assert exc.value.code == "module_disabled"
            client.close()
        assert calls == []
        with db_session_factory() as db:
            assert db.query(AiUsageLedger).count() == 0
            blocked = db.query(AuditEvent).filter_by(action="ai.policy_blocked").all()
            assert len(blocked) == 6
            assert any(event.target_id == "unknown" for event in blocked)
            assert any(event.target_id == "practice" or event.target_id == "lab" for event in blocked)

        # 通过门禁后，即使未显式传 purpose，每次实际尝试也必须写台账
        allowed_client = DeepSeekClient(enabled, transport=httpx.MockTransport(handler))
        assert allowed_client.chat_json(
            [{"role": "user", "content": "x"}], operation="ai_grading", module="assignment") == {"ok": True}
        allowed_client.close()
        assert len(calls) == 1
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).one()
            assert row.module == "assignment" and row.purpose == "ai_grading"
            assert row.outcome == "success"
            assert row.prompt_tokens == 100 and row.completion_tokens == 50
    finally:
        engine.dispose()


def test_lab_grading_binds_engine_metrics_sink_and_marks_evidence_failed(
        db_session_factory, test_settings, monkeypatch):
    engine = _bind_engine(test_settings)
    try:
        from app.services import lab_grading

        captured: dict = {}
        responses = [
            # 引文与提交原文不一致：业务证据校验失败
            {"needs_review": False, "items": [{
                "criterion_id": "c1", "level_id": "l1", "reason": "理由",
                "evidence": [{"cell_id": "cell1", "line_start": 1, "line_end": 1, "quote": "不存在"}],
            }], "feedback": "bad"},
            {"needs_review": False, "items": [{
                "criterion_id": "c1", "level_id": "l1", "reason": "理由",
                "evidence": [{"cell_id": "cell1", "line_start": 1, "line_end": 1, "quote": "print(1)"}],
            }], "feedback": "good"},
        ]
        pending = list(responses)

        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "id": "prov-lab",
                "choices": [{"message": {"content": json.dumps(pending.pop(0))}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            })

        class WrappedClient(DeepSeekClient):
            def __init__(self, settings, **kwargs):
                captured["metrics_sink"] = kwargs.get("metrics_sink")
                super().__init__(settings, transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(lab_grading, "DeepSeekClient", WrappedClient)
        assessment = SimpleNamespace(id=77, config={
            "task_type": "notebook", "requirements": "要求",
            "criteria": [{
                "id": "c1", "name": "AI 项", "source": "ai", "max_score": 100,
                "levels": [{"id": "l1", "description": "达标", "points": 100}],
            }],
        })
        snapshot = {"cells": [{"id": "cell1", "type": "code", "source": "print(1)\nprint(2)"}]}
        with db_session_factory() as db:
            with pytest.raises(lab_grading.LabGradingNeedsReview):
                lab_grading.grade_evidence(db, assessment, snapshot, {}, {}, test_settings)
        assert callable(captured["metrics_sink"])
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).one()
            assert row.module == "lab" and row.operation == "lab_grading"
            assert row.outcome == "evidence_failed"
            # 业务结果回写不改 token 计量
            assert row.prompt_tokens == 100 and row.completion_tokens == 50

        with db_session_factory() as db:
            result = lab_grading.grade_evidence(db, assessment, snapshot, {}, {}, test_settings)
            assert result["total"] == 100
        with db_session_factory() as db:
            rows = db.query(AiUsageLedger).order_by(AiUsageLedger.id).all()
            assert [row.outcome for row in rows] == ["evidence_failed", "success"]
            assert rows[1].prompt_tokens == 100 and rows[1].completion_tokens == 50
    finally:
        engine.dispose()


def test_rubric_and_test_group_validation_write_back_evidence_failed(
        db_session_factory, test_settings, tmp_path, monkeypatch):
    engine = _bind_engine(test_settings)
    try:
        from app.services import rubric_service
        from app.services import test_group_generator
        from app.services.ai_prompts import build_test_group_snapshot

        question_id = make_judge_question(db_session_factory)
        snapshot = {
            "title": "题目", "description": "描述", "function_name": "solve",
            "teacher_constraints": {}, "test_groups": [], "reference_solution": None,
            "is_exam": False,
        }
        rubric_client = DeepSeekClient(test_settings, transport=_transport(_ok_response('{"bad": true}')))
        with db_session_factory() as db:
            with pytest.raises(rubric_service.RubricGenerationError):
                rubric_service.generate_rubric(
                    db, rubric_client, kind="assignment", question_id=question_id, snapshot=snapshot)
        rubric_client.close()
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).filter_by(operation="rubric_generation").one()
            assert row.outcome == "evidence_failed"
            assert (row.prompt_tokens, row.completion_tokens) == (100, 50)

        # 测试组首轮不合规、次轮仍不合规：两次模型返回均标记 evidence_failed
        tg_client = DeepSeekClient(
            test_settings,
            transport=_transport(
                _ok_response('{"test_groups": []}'),
                _ok_response('{"test_groups": []}'),
            ),
        )
        tg_snapshot = build_test_group_snapshot(title="两数相加", hidden_tests="def test_a(): pass")
        with pytest.raises(test_group_generator.TestGroupValidationError):
            test_group_generator.generate_test_groups(
                tg_client, tg_snapshot, test_settings, workdir=tmp_path,
                module="assignment", task_type="assignment", task_id="q1",
            )
        tg_client.close()
        with db_session_factory() as db:
            rows = db.query(AiUsageLedger).filter_by(
                operation="test_group_generation").order_by(AiUsageLedger.id).all()
            assert len(rows) == 2
            assert [row.outcome for row in rows] == ["evidence_failed", "evidence_failed"]
            assert all((row.prompt_tokens, row.completion_tokens) == (100, 50) for row in rows)
    finally:
        engine.dispose()


def test_lab_stage_checks_bind_engine_metrics_and_mark_invalid_output(
        db_session_factory, test_settings, monkeypatch):
    engine = _bind_engine(test_settings)
    try:
        from app.api import lab_progression
        from app.schemas.lab_progression import LabProgression

        captured: dict = {}

        def handler(request):
            return _ok_response('{"not_checks": true}')

        class WrappedClient(DeepSeekClient):
            def __init__(self, settings, **kwargs):
                captured["metrics_sink"] = kwargs.get("metrics_sink")
                super().__init__(settings, transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(ai_client, "DeepSeekClient", WrappedClient)
        progression = LabProgression.model_validate({
            "stages": [{
                "id": "s1", "title": "关1", "required": True,
                "cell_ids": ["c1"], "check_ids": ["chk1"],
            }],
            "checks": [{
                "id": "chk1", "stage_id": "s1", "cell_id": "c1",
                "kind": "shape", "variable": "X", "shape": [1], "required": True,
            }],
        })
        with db_session_factory() as db:
            checks, warnings, ok = lab_progression._ai_generate_stage_checks(
                settings=test_settings, requirements="要求",
                progression_config=progression,
                reference_cells=[{"id": "c1", "type": "code", "source": "X = []"}],
                student_cells=[{"id": "c1", "type": "code", "source": "X = []"}],
                data_summary=None, static_draft={"checks": []}, db=db,
            )
        assert (checks, warnings, ok) == ([], [], False)
        assert callable(captured["metrics_sink"])
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).one()
            assert row.module == "lab" and row.operation == "lab_stage_checks"
            assert row.outcome == "evidence_failed"
    finally:
        engine.dispose()


def _seed_practice_ai_grade(db_session_factory, *, username: str, reservation: float = 6000.0):
    from app.models import CodeGrade, QuestionRubric
    from app.models.practice import PracticeProblem, PracticeSubmission, PracticeUsageLog

    admin = create_user(db_session_factory, f"{username}_admin", "admin")
    student = create_user(db_session_factory, f"{username}_student", "student")
    today = datetime.now(timezone.utc).date()
    with db_session_factory() as db:
        problem = PracticeProblem(
            title=username, prompt="d", function_name="solution",
            status="published", grading_mode="ai", created_by_id=admin.id,
        )
        db.add(problem)
        db.flush()
        rubric = QuestionRubric(
            practice_problem_id=problem.id, version=1, status="locked",
            source_hash="h", source_snapshot={}, rubric_json={"criteria": []}, model_name="m",
        )
        db.add(rubric)
        db.flush()
        submission = PracticeSubmission(
            problem_id=problem.id, student_id=student.id,
            code="def solution(): return 1",
            client_request_id=f"req-{username}", request_digest=f"dig-{username}",
            grading_mode="ai", grading_status="running",
            functional_score=60.0, robustness_score=10.0, deterministic_score=70.0,
        )
        db.add(submission)
        db.flush()
        grade = CodeGrade(
            practice_submission_id=submission.id, rubric_id=rubric.id, mode="active",
            status="queued", functional_score=60.0, robustness_score=10.0,
        )
        db.add(grade)
        db.flush()
        submission.code_grade_id = grade.id
        if reservation:
            usage = db.scalar(select(PracticeUsageLog).where(
                PracticeUsageLog.date == today,
                PracticeUsageLog.scope == "platform",
                PracticeUsageLog.student_id == 0,
                PracticeUsageLog.metric == "ai_tokens",
            ))
            if usage is None:
                db.add(PracticeUsageLog(
                    date=today, scope="platform", student_id=0,
                    metric="ai_tokens", amount=reservation,
                ))
            else:
                usage.amount = float(usage.amount or 0.0) + reservation
        db.commit()
        return grade.id, submission.id, today


def test_practice_worker_module_gate_blocks_outbound_and_refunds_reservation(
        db_session_factory, test_settings, monkeypatch):
    from app.models import CodeGrade
    from app.models.practice import PracticeSubmission, PracticeUsageLog
    from app.worker import practice_worker

    cg_id, sub_id, today = _seed_practice_ai_grade(db_session_factory, username="gate_practice")
    settings = _settings(
        test_settings, ai_enabled=True, ai_api_key="test-key",
        ai_allowed_modules="assignment,exam,lab", practice_ai_token_estimate=6000,
    )
    allowed, reason = practice_worker.practice_ai_gate(settings)
    assert allowed is False and "practice" in reason

    constructed: list = []
    monkeypatch.setattr(
        ai_client, "DeepSeekClient",
        lambda *args, **kwargs: constructed.append((args, kwargs)) or pytest.fail("外呼客户端不得构造"),
    )
    fake_redis = fakeredis.FakeStrictRedis(decode_responses=True)
    practice_worker.process_ai_grade_message(
        db_session_factory, settings, cg_id, redis_client=fake_redis,
    )
    assert constructed == []
    with db_session_factory() as db:
        grade = db.get(CodeGrade, cg_id)
        submission = db.get(PracticeSubmission, sub_id)
        assert grade.status == "review_required"
        assert "练习 AI 模块未启用" in (grade.last_error or "")
        assert "practice" in (grade.last_error or "")
        assert submission.grading_status == "review_required"
        assert submission.score == 70.0
        usage = db.scalar(select(PracticeUsageLog.amount).where(
            PracticeUsageLog.date == today, PracticeUsageLog.metric == "ai_tokens",
        ))
        assert float(usage) == 0.0
        events = db.query(AuditEvent).filter_by(action="ai.policy_blocked").all()
        assert events and events[0].target_id == "practice"

    # 后台结算扫描在模块禁用时同样零外呼收口新排队任务
    cg_id2, _sub_id2, _ = _seed_practice_ai_grade(
        db_session_factory, username="gate_practice2", reservation=6000.0)
    settled = practice_worker.settle_disabled_practice_ai_grades(
        db_session_factory, fake_redis, settings)
    assert settled["settled"] >= 1
    with db_session_factory() as db:
        grade2 = db.get(CodeGrade, cg_id2)
        assert grade2.status == "review_required"
        assert constructed == []


def test_ai_status_queue_checks_follow_module_allowlist_and_real_heartbeats(
        db_session_factory, test_settings):
    from app.services.worker_heartbeat import write_worker_heartbeat

    settings = _settings(
        test_settings, ai_enabled=True, ai_api_key="test-key",
        ai_allowed_modules="assignment,exam,lab,practice",
    )
    with db_session_factory() as db:
        write_worker_heartbeat(
            db, role="ai",
            queues=[settings.ai_queue_name, settings.ai_setup_queue_name],
            settings=settings,
        )
        write_worker_heartbeat(
            db, role="practice",
            queues=[settings.practice_judge_queue_name, settings.practice_ai_queue_name],
            settings=settings,
        )
        db.commit()
    with db_session_factory() as db:
        status = accounting.ai_status_for_settings(db, settings)
    for key in ("formal_ai_queue", "practice_ai_queue", "setup_queue"):
        queue = status["queue_checks"][key]
        assert queue["enabled"] is True
        assert queue["consumer_configured"] is True
        assert queue["online_replicas"] == 1
        assert queue["heartbeat_verified"] is True

    practice_off = _settings(
        test_settings, ai_enabled=True, ai_api_key="test-key",
        ai_allowed_modules="assignment,exam,lab",
    )
    with db_session_factory() as db:
        status = accounting.ai_status_for_settings(db, practice_off)
    practice_queue = status["queue_checks"]["practice_ai_queue"]
    assert practice_queue["enabled"] is False
    assert practice_queue["module_enabled"] is False
    assert practice_queue["consumer_configured"] is False
    assert "practice" in practice_queue["reason"]
    assert status["queue_checks"]["formal_ai_queue"]["consumer_configured"] is True

    with db_session_factory() as db:
        db.query(OpsWorkerHeartbeat).delete()
        db.commit()
        status = accounting.ai_status_for_settings(db, settings)
    assert all(queue["consumer_configured"] is False for queue in status["queue_checks"].values())
    assert all("没有在线" in (queue["reason"] or "") for queue in status["queue_checks"].values())


def test_usage_missing_with_pricing_is_unknown_cost_and_pricing_change_keeps_history(
        db_session_factory, test_settings):
    engine = _bind_engine(test_settings)
    try:
        admin = create_user(db_session_factory, "hardening_billing_admin", "admin")
        settings = _settings(test_settings, ai_enabled=True, ai_api_key="test-key")
        with db_session_factory() as db:
            v1 = accounting.create_pricing_version(db, actor=admin, payload={
                "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                "currency": "CNY", "unit": "per_1k_tokens",
                "prompt_price": "0.002", "completion_price": "0.006", "version": "hard-v1",
            })
            with pytest.raises(Exception) as bad:
                accounting.create_pricing_version(db, actor=admin, payload={
                    "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                    "currency": "CNY", "unit": "per_1k_tokens",
                    "prompt_price": "NaN", "completion_price": "0.006", "version": "hard-bad",
                })
            assert getattr(bad.value, "status_code", None) == 422
            db.rollback()

        # 供应方缺失 usage 时，即使有计价版本也不得记成 0 元真实费用
        missing_usage = httpx.Response(200, json={
            "id": "prov-no-usage",
            "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
        })
        client = DeepSeekClient(settings, transport=_transport(missing_usage))
        client.chat_json([{"role": "user", "content": "x"}], operation="rubric_generation",
                         module="assignment", purpose="rubric_generation")
        client.close()
        with db_session_factory() as db:
            row = db.query(AiUsageLedger).one()
            assert row.usage_missing is True
            assert row.estimated_cost is None
            assert row.pricing_version_id == v1["id"]
            db.add(AiBudgetConfig(
                scope="global", currency="CNY", period="daily", timezone="UTC",
                amount=1.0, alert_ratios=[0.8, 1.0], version=1, active=True,
            ))
            db.commit()
            budgets = accounting.budget_status(db, settings)
            assert budgets[0]["used"] == 0.0
            assert budgets[0]["unknown_cost_rows"] == 1

        # 计价版本变更只影响新调用，历史费用与计价版本保持不变
        client = DeepSeekClient(settings, transport=_transport(
            _ok_response(tokens=(1000, 0), request_id="prov-v1")))
        client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading",
                         module="assignment", logical_call_id="hard-price-v1")
        client.close()
        with db_session_factory() as db:
            v2 = accounting.create_pricing_version(db, actor=admin, payload={
                "provider": "aihub.codingpython.cn", "model": settings.ai_model,
                "currency": "CNY", "unit": "per_1k_tokens",
                "prompt_price": "0.004", "completion_price": "0.008", "version": "hard-v2",
            })
            assert v2["id"] != v1["id"]
        client = DeepSeekClient(settings, transport=_transport(
            _ok_response(tokens=(1000, 0), request_id="prov-v2")))
        client.chat_json([{"role": "user", "content": "x"}], operation="ai_grading",
                         module="assignment", logical_call_id="hard-price-v2")
        client.close()
        with db_session_factory() as db:
            first = db.query(AiUsageLedger).filter_by(logical_call_id="hard-price-v1").one()
            second = db.query(AiUsageLedger).filter_by(logical_call_id="hard-price-v2").one()
            assert first.estimated_cost == Decimal("0.002000")
            assert first.pricing_version_id == v1["id"]
            assert second.estimated_cost == Decimal("0.004000")
            assert second.pricing_version_id == v2["id"]
    finally:
        engine.dispose()


def test_budget_window_timezone_and_reconciliation_missing_count(db_session_factory, test_settings):
    engine = _bind_engine(test_settings)
    try:
        plus8 = timezone(timedelta(hours=8))
        start, end = accounting.budget_window(
            "daily", "UTC", datetime(2026, 1, 2, 15, 30, tzinfo=plus8))
        assert start == datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)
        assert end == datetime(2026, 1, 3, 0, 0, tzinfo=timezone.utc)
        start, end = accounting.budget_window(
            "monthly", "UTC", datetime(2026, 2, 15, 12, 0, tzinfo=timezone.utc))
        assert start == datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
        assert end == datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
        # 上海时区（无夏令时）：本地日界对应 UTC 前一日 16:00 至当日 16:00
        start, end = accounting.budget_window(
            "daily", "Asia/Shanghai", datetime(2026, 1, 2, 15, 30, tzinfo=timezone.utc))
        assert start == datetime(2026, 1, 1, 16, 0, tzinfo=timezone.utc)
        assert end == datetime(2026, 1, 2, 16, 0, tzinfo=timezone.utc)
        # 未知时区按 UTC 处理，窗口仍是合法 UTC 区间
        start, end = accounting.budget_window(
            "daily", "Not/AZone", datetime(2026, 1, 2, 15, 30, tzinfo=timezone.utc))
        assert start == datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)
        assert end == datetime(2026, 1, 3, 0, 0, tzinfo=timezone.utc)
        assert accounting._resolve_timezone("UTC") == timezone.utc
        assert accounting._resolve_timezone("Not/AZone") is None

        admin = create_user(db_session_factory, "hardening_reconcile_admin", "admin")
        now = utc_now()
        with db_session_factory() as db:
            for index in range(205):
                db.add(AiUsageLedger(
                    instance_id="inst", logical_call_id=f"hard-missing-{index}", attempt_no=1,
                    module="exam", purpose="grading", operation="ai_grading",
                    provider="p", model="m", prompt_tokens=0, completion_tokens=0,
                    outcome="success", estimated_cost=None, billed_unknown=False,
                    usage_missing=True, created_at=(now - timedelta(minutes=5)).replace(tzinfo=None),
                ))
            db.commit()
            record = accounting.reconcile_bill(db, actor=admin, payload={
                "period_start": (now - timedelta(hours=1)).isoformat(),
                "period_end": (now + timedelta(hours=1)).isoformat(),
                "provider": "p", "model": "m",
                "provider_usage": {"amount": 0.0},
            })
            assert record["missing_usage_count"] == 205
            assert len(record["pending_items"]) == 50
    finally:
        engine.dispose()
