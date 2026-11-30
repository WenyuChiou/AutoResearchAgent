"""Lock-wait metering for the source worker's per-step owner check.

The contained source worker calls a read-only owner check before each step and
gives that check ``guard_timeout_seconds`` (2 s). The check takes the shared
project lock, which every read of the project (``/overview``) and every
queued write holds through its own full verification, often for many seconds.
Waiting behind other requests is queueing, not the check's own work, so the
guard clock must not charge it; otherwise any concurrent read makes the worker
refuse and poison itself.

A check that wants this grace takes the lock with ``guard_waited(lock)``. Only
the guard thread of one call has a meter bound (``bind``); anywhere else
``guard_waited`` is a plain ``with lock``. The credit is capped per call and the
runner never lets it push the guard past the job's own cutoff, so the
authorization's real expiry is not extended.
"""

from contextlib import contextmanager
import contextvars
import threading
import time

# The longest wait for the project lock that ONE owner check may leave out of
# its guard clock. A grace for queueing behind other requests; it is not part of
# the 2 s that bound the check's own work.
GUARD_LOCK_WAIT_CAP_SECONDS = 30.0

_CURRENT = contextvars.ContextVar("source_guard_wait", default=None)


class GuardWait:
    """Seconds one owner check has spent waiting for a lock, in progress included."""

    def __init__(self, cap=None):
        self._mutex = threading.Lock()
        self._done = 0.0
        self._since = None
        self._cap = GUARD_LOCK_WAIT_CAP_SECONDS if cap is None else cap

    def begin(self):
        with self._mutex:
            self._since = time.monotonic()

    def end(self):
        with self._mutex:
            if self._since is not None:
                self._done += max(0.0, time.monotonic() - self._since)
                self._since = None

    def seconds(self):
        """Wait seconds the guard clock may skip so far (capped)."""
        with self._mutex:
            running = (
                0.0 if self._since is None else max(0.0, time.monotonic() - self._since)
            )
            return min(self._done + running, self._cap)


def bind(wait):
    """Attach ``wait`` to the calling thread's context (the guard thread only)."""
    return _CURRENT.set(wait)


@contextmanager
def guard_waited(lock):
    """Take ``lock``; inside a metered guard thread, record how long the wait took."""
    wait = _CURRENT.get()
    if wait is None:
        with lock:
            yield
        return
    wait.begin()
    try:
        lock.acquire()
    finally:
        wait.end()
    try:
        yield
    finally:
        lock.release()
