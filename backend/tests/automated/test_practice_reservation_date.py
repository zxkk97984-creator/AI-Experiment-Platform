"""A late practice grade must settle its reservation, not another day's budget."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.practice import PracticeSubmission, PracticeUsageLog
from app.services import ai_client, practice_service
from app.worker import practice_worker
from test_practice_ai_recovery import _ai_submission
from test_practice_grading_flow import _FakeAIClient


@pytest.mark.parametrize("difference", [-100, 200])
def test_ai_worker_settles_the_admission_day(
        client, db_session_factory, test_settings, redis_client, monkeypatch, difference):
    accepted = datetime.now(timezone.utc).replace(hour=23, minute=59, second=59, microsecond=0)
    later = accepted + timedelta(minutes=10)
    monkeypatch.setattr(practice_service, "utcnow", lambda: accepted)
    _, sid = _ai_submission(client, db_session_factory, monkeypatch, test_settings, redis_client)
    reserved = test_settings.practice_ai_token_estimate
    actual = reserved + difference
    with db_session_factory() as db:
        row = db.get(PracticeSubmission, sid)
        grade_id = row.code_grade_id
        # Queue recovery can update queued_at. It is not the reservation instant.
        row.queued_at = later
        price = practice_service.settings_row(db).ai_amount_per_1k_tokens
        next_day = {"ai_tokens": 1234, "ai_amount": 0.75}
        for metric, amount in next_day.items():
            db.add(PracticeUsageLog(date=later.date(), scope="platform", student_id=0,
                                    metric=metric, amount=amount))
        db.commit()

    class MeteredClient(_FakeAIClient):
        def __init__(self, settings, *, metrics_sink):
            super().__init__(settings)
            self.sink = metrics_sink

        def chat_json(self, messages, operation=None, **kwargs):
            self.sink({"operation": operation, "prompt_tokens": actual - 10,
                       "completion_tokens": 10})
            return super().chat_json(messages, operation, **kwargs)

    monkeypatch.setattr(ai_client, "DeepSeekClient", MeteredClient)
    monkeypatch.setattr(practice_service, "utcnow", lambda: later)
    for _ in range(2):
        practice_worker.process_ai_grade_message(db_session_factory, test_settings, grade_id)
        with db_session_factory() as db:
            assert db.get(PracticeSubmission, sid).grading_status == "completed"
            ledger = {(r.date, r.metric): r.amount for r in db.scalars(select(PracticeUsageLog))}
            for metric, amount in next_day.items():
                assert ledger[later.date(), metric] == pytest.approx(amount)
            assert ledger[accepted.date(), "ai_tokens"] == actual
            assert ledger[accepted.date(), "ai_amount"] == pytest.approx(round(actual * price / 1000, 6))
            assert ledger[accepted.date(), "submissions"] == 1
