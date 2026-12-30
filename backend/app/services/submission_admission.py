"""Bound concurrent submission requests before authentication borrows a DB connection."""
import asyncio
from collections import deque
from concurrent.futures import Future
from contextlib import asynccontextmanager
from threading import Lock

from app.errors import api_error


def _busy():
    return api_error(503, "SUBMISSION_BUSY", "提交请求较多，请稍后重试",
                     headers={"Retry-After": "2"}, retryable=True)


class SubmissionGate:
    """FIFO permits shared by all event loops serving the same application."""

    def __init__(self, slots: int, *, max_waiting: int = 256, timeout: float = 20):
        self._free = slots
        self._lock = Lock()
        self._waiters: deque[Future] = deque()
        self._max_waiting = max_waiting
        self._timeout = timeout

    def _release_locked(self):
        if self._waiters:
            self._waiters.popleft().set_result(None)
        else:
            self._free += 1

    @asynccontextmanager
    async def slot(self):
        waiter = None
        with self._lock:
            if self._free:
                self._free -= 1
            elif len(self._waiters) >= self._max_waiting:
                raise _busy()
            else:
                waiter = Future()
                self._waiters.append(waiter)
        if waiter is not None:
            try:
                # Only the lock owner settles the ticket. A cancellation racing
                # with handoff must forward the permit rather than consume it.
                await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(waiter)), self._timeout)
            except (asyncio.CancelledError, TimeoutError) as exc:
                with self._lock:
                    if waiter.done():
                        self._release_locked()
                    else:
                        self._waiters.remove(waiter)
                if isinstance(exc, TimeoutError):
                    raise _busy() from exc
                raise
        try:
            yield waiter is not None
        finally:
            with self._lock:
                self._release_locked()


def submission_gates(pool_size: int) -> dict[str, SubmissionGate]:
    # Practice writes serialize on the quota ledger. Reserve most of the
    # steady-state pool for assignments and leave overflow for other traffic.
    practice = max(1, pool_size // 4)
    return {"practice": SubmissionGate(practice),
            "assignment": SubmissionGate(max(1, pool_size - practice))}
