"""Submission bursts wait outside the connection pool, independently per queue."""
import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import HTTPException

from app.dependencies import get_db
from app.services import maintenance_service
from app.services.submission_admission import SubmissionGate, submission_gates


def test_fifo_cancellation_and_failed_handler_do_not_leak_slots():
    async def exercise():
        gate = SubmissionGate(1)
        entered = []

        async def submit(number):
            async with gate.slot() as waited:
                assert waited
                entered.append(number)
                if number == 1:
                    raise ValueError("write failed")

        async with gate.slot():
            tasks = [asyncio.create_task(submit(i)) for i in range(3)]
            await asyncio.sleep(0)
            assert not entered
        # The first task now owns the permit, but has not resumed yet.
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        with pytest.raises(ValueError, match="write failed"):
            await tasks[1]
        await tasks[2]
        assert entered == [1, 2]
        async with gate.slot() as waited:
            assert not waited

    asyncio.run(asyncio.wait_for(exercise(), 3))


def test_wait_timeout_reclaims_queue_position_and_keeps_queues_separate():
    async def exercise():
        gates = submission_gates(4)
        async with gates["practice"].slot():
            async with gates["assignment"].slot() as waited:
                assert not waited
        practice = SubmissionGate(1, max_waiting=1, timeout=0.01)
        async with practice.slot():
            for _ in range(2):
                with pytest.raises(HTTPException) as failure:
                    async with practice.slot():
                        pytest.fail("exhausted gate admitted a submission")
                assert failure.value.status_code == 503
                assert failure.value.detail["retryable"]
        async with practice.slot() as waited:
            assert not waited

    asyncio.run(exercise())


@pytest.mark.parametrize(("kind", "path", "payload"), [
    ("assignment", "/api/v1/judge/submissions", {"question_id": 1, "code": "pass"}),
    ("practice", "/api/v1/practice/problems/1/submissions", {"code": "pass", "client_request_id": "test"}),
])
def test_full_queue_rejects_before_db_checkout(app, kind, path, payload):
    async def exercise():
        gate = SubmissionGate(1, max_waiting=0)
        app.state.submission_gates[kind] = gate
        app.dependency_overrides[get_db] = lambda: pytest.fail("unexpected database access")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async with gate.slot():
                response = await client.post(path, json=payload, headers={"Authorization": "Bearer test"})
                assert response.status_code == 503
                assert response.json()["detail"]["code"] == "SUBMISSION_BUSY"
                assert response.headers["retry-after"] == "2"

    asyncio.run(exercise())


def test_waiting_submission_rechecks_maintenance_before_authentication(app, monkeypatch):
    async def exercise():
        gate = SubmissionGate(1)
        app.state.submission_gates["assignment"] = gate
        app.dependency_overrides[get_db] = lambda: pytest.fail("maintenance must precede DB access")
        entering = asyncio.Event()
        paused = False
        checks = []

        def block_after_entry(*_):
            checks.append(paused)
            if paused:
                return {"state": "quiesced", "message": "暂停写入"}
            return None

        real_slot = gate.slot

        @asynccontextmanager
        async def observed_slot():
            # set() schedules the test to resume at the next yield, when the
            # real gate is blocked. The request must actually wait for a permit.
            entering.set()
            async with real_slot() as waited:
                assert waited
                yield waited

        monkeypatch.setattr(gate, "slot", observed_slot)
        monkeypatch.setattr(maintenance_service, "write_block_for_request", block_after_entry)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async with real_slot():
                pending = asyncio.create_task(client.post(
                    "/api/v1/judge/submissions", json={"question_id": 1, "code": "pass"},
                    headers={"Authorization": "Bearer test"}))
                await entering.wait()
                assert not pending.done()
                assert checks == [False]
                paused = True
            response = await pending
            assert checks == [False, True]
            assert response.status_code == 503
            assert response.json()["detail"]["code"] == "MAINTENANCE_IN_PROGRESS"

    asyncio.run(asyncio.wait_for(exercise(), 5))
