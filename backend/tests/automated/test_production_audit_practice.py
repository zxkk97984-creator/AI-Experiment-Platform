"""Regression tests for production audit practice settlement/privacy fixes."""
from __future__ import annotations

from collections import deque
from concurrent.futures import Future
import json

import pytest
import fakeredis
from sqlalchemy import select

from app.config import Settings
from app.models import CodeGrade, User
from app.models.practice import PracticeSubmission, PracticeUsageLog
from app.services import practice_service
from app.worker import practice_worker
from conftest import auth_header, login
from test_practice_ai_recovery import _ai_submission
from test_practice_grading_flow import CODE, _FakeAIClient


def _token_ledger(db, day):
    return db.scalar(select(PracticeUsageLog.amount).where(
        PracticeUsageLog.date == day, PracticeUsageLog.scope == "platform",
        PracticeUsageLog.student_id == 0, PracticeUsageLog.metric == "ai_tokens"))


def _amount_ledger(db, day):
    return db.scalar(select(PracticeUsageLog.amount).where(
        PracticeUsageLog.date == day, PracticeUsageLog.scope == "platform",
        PracticeUsageLog.student_id == 0, PracticeUsageLog.metric == "ai_amount"))


def test_disabled_ai_replay_settles_once_even_with_another_reservation(
        client, db_session_factory, test_settings, redis_client, monkeypatch):
    problem, first_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, first_id)
        username = db.get(User, row.student_id).username
        day = row.created_at.date()
        grade_id = row.code_grade_id
    token, _ = login(client, username)
    second = client.post(
        f"/api/v1/practice/problems/{problem['id']}/submissions",
        json={"code": CODE, "client_request_id": "second-reservation"},
        headers=auth_header(token),
    )
    assert second.status_code == 202, second.text
    with db_session_factory() as db:
        assert _token_ledger(db, day) == pytest.approx(12000.0)

    disabled = Settings(_env_file=None, ai_enabled=False, ai_api_key="",
                        practice_ai_token_estimate=6000)
    fake_redis = fakeredis.FakeStrictRedis(decode_responses=True)
    monkeypatch.setattr(practice_worker, "_get_redis", lambda: fake_redis)
    for _ in range(2):
        practice_worker.process_ai_grade_message(db_session_factory, disabled, grade_id)
    with db_session_factory() as db:
        assert _token_ledger(db, day) == pytest.approx(6000.0)
        first = db.get(PracticeSubmission, first_id)
        second_row = db.get(PracticeSubmission, second.json()["id"])
        assert first.ai_settled_at is not None and first.ai_actual_tokens == 0
        assert second_row.ai_settled_at is None


def test_ai_settlement_uses_admission_price_after_running_price_change(
        client, db_session_factory, test_settings, redis_client, monkeypatch):
    with db_session_factory() as db:
        settings_row = practice_service.settings_row(db)
        settings_row.ai_amount_per_1k_tokens = 0.02
        db.commit()
    _, submission_id = _ai_submission(
        client, db_session_factory, monkeypatch, test_settings, redis_client)
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        grade_id, day = row.code_grade_id, row.created_at.date()
        assert row.ai_price_per_1k == pytest.approx(0.02)
        settings_row = practice_service.settings_row(db)
        settings_row.ai_amount_per_1k_tokens = 0.03
        db.commit()

    class MeteredClient(_FakeAIClient):
        def __init__(self, settings=None, *args, **kwargs):
            super().__init__(settings, *args, **kwargs)
            self.sink = kwargs.get("metrics_sink")

        def chat_json(self, messages, operation=None, **kwargs):
            self.sink({"operation": operation, "prompt_tokens": 5000, "completion_tokens": 2000})
            return super().chat_json(messages, operation, **kwargs)

    monkeypatch.setattr("app.services.ai_client.DeepSeekClient",
                        lambda settings, **kw: MeteredClient(settings, **kw))
    practice_worker.process_ai_grade_message(db_session_factory, test_settings, grade_id)
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, submission_id)
        assert row.ai_actual_tokens == 7000 and row.ai_settled_at is not None
        assert _token_ledger(db, day) == pytest.approx(7000.0)
        assert _amount_ledger(db, day) == pytest.approx(round(7000 * 0.02 / 1000, 6))


def test_practice_worker_enforces_configured_limit_for_ai_messages(
        client, db_session_factory, test_settings, tmp_path, monkeypatch):
    from app.models.practice import PracticeSettings
    with db_session_factory() as db:
        row = db.get(PracticeSettings, 1)
        if row is None:
            row = PracticeSettings(id=1)
            db.add(row)
        row.max_concurrent_practice_jobs = 1
        db.commit()

    settings = test_settings.model_copy(update={
        "worker_role": "practice", "judge_work_dir": str(tmp_path / "judge-work"),
    })
    messages = deque([
        json.dumps({"type": "ai_grade", "id": 91}),
        json.dumps({"type": "ai_grade", "id": 92}),
    ])

    class FakeRedis:
        def blpop(self, queues, timeout=None):
            if not messages:
                raise KeyboardInterrupt
            return queues[0], messages.popleft()

        def close(self):
            pass

    class ControlledPool:
        def __init__(self, **kwargs):
            self.submitted = []
            self.active = 0
            self.peak = 0

        def submit(self, function, *args):
            future = Future()
            self.submitted.append(future)
            self.active += 1
            self.peak = max(self.peak, self.active)
            future.add_done_callback(lambda _f: setattr(self, "active", self.active - 1))
            return future

        def shutdown(self, **kwargs):
            pass

    pool = ControlledPool()
    fake_redis = FakeRedis()

    def release_one(seconds):
        for future in pool.submitted:
            if not future.done():
                future.set_result(None)
                return

    from app.services import ai_grading_setup_service, practice_queue
    monkeypatch.setattr(practice_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(practice_worker, "SessionLocal", db_session_factory)
    monkeypatch.setattr(practice_worker, "_get_redis", lambda: fake_redis)
    monkeypatch.setattr(practice_worker, "ThreadPoolExecutor", lambda **kwargs: pool)
    monkeypatch.setattr(practice_worker.time, "sleep", release_one)
    monkeypatch.setattr(practice_worker, "process_ai_grade_message", lambda *args: None)
    monkeypatch.setattr(practice_queue, "recover_stale_submissions", lambda *args, **kwargs: {})
    monkeypatch.setattr(ai_grading_setup_service, "recover_durable_setup_work", lambda *args, **kwargs: None)
    practice_worker.main()
    assert len(pool.submitted) == 2
    assert pool.peak == 1
