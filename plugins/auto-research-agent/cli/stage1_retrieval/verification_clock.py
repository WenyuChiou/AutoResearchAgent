"""Keep bounded local integrity verification out of business deadlines.

A business deadline (the 30 second bootstrap probe, a handshake step) bounds
external actions and I/O. Pure local integrity passes -- reading and hashing
pinned files that the caller already knows -- are measured separately while a
``Meter`` is active in the current context. Business clocks then subtract the
measured time, but never more than the meter's own allowance, so a stuck or
oversized verification still exhausts the business deadline and a completed
pass that exceeded the allowance fails with its own reason.

Outside an active meter every function here equals the raw clock, so code paths
that do not opt in keep their exact previous timing. Hard limits (permit
expiry, owned process lifetime) must keep using the raw clock.

Allowance constants (2026-11-27 measurements on the Windows trial machine):
warm runtime passes took 4.3-4.9 s for 13,696 files (about 0.33 ms per file);
a cold 72,436 file prewarm took 191.7 s (about 2.6 ms per file); the earlier
analysis used 3.4 ms per file. ``PER_FILE_SECONDS`` = 5 ms leaves about 1.5x
over that figure and about 2x over the cold prewarm. Cold plugin-tree outliers
(23-28 s for about 1,515 files) exceed 5 ms per file, but the allowance is
cumulative across a scope's passes, so the slack of the warm runtime passes
absorbs them.

``MAX_PASSES`` = 64: observed 17-26 passes in the bootstrap worker (two runs
on a copied data root), 24 in the planned-query worker, and 21 in a real
codex.exe handshake up to account/read (thread/start not sent).

``MAX_SECONDS`` = 600 caps one scope's whole allowance. Without it the file
formula alone allows 10 + 64 x (1 + 0.005 x 13,696) = about 4,457 s (74 min)
for the 13,696-file runtime. The slowest observed scope was 202 s of
verification (bootstrap worker while the machine also ran two test suites),
so 600 s is about 3x that; worst wall time is the business budget + 600 s.

Do not run verification and an external action in parallel under one meter:
while any verification span is open the business clock is paused for every
thread sharing the meter (union time).

A source job additionally keeps one measure-only ``JobCredit`` (``job_scope``),
separate from the request/worker meter above. Every marked pass in a thread
where the job is bound counts into both. The source job adds the credit to its
own business deadline (see ``JobCredit``).
"""

from contextlib import contextmanager
import contextvars
import threading
import time

BASE_SECONDS = 10.0
PASS_SECONDS = 1.0
PER_FILE_SECONDS = 0.005
MAX_PASSES = 64
MAX_SECONDS = 600.0
BUDGET_CODE = "local-verification-budget-exceeded"

_METER = contextvars.ContextVar("local_verification_meter", default=None)
_JOB = contextvars.ContextVar("local_verification_job", default=None)


class LocalVerificationBudgetExceeded(RuntimeError):
    """Local verification itself overran its separate, file-count budget.

    Deliberately not a TimeoutError: read paths treat TimeoutError as an idle
    read (transport.poll, recording) and HTTP maps it to 408, which would hide
    this distinct reason.
    """

    code = BUDGET_CODE


class Meter:
    """Union wall time of local verification spans in one business scope."""

    def __init__(
        self,
        *,
        base_seconds=None,
        pass_seconds=None,
        per_file_seconds=None,
        max_passes=None,
        max_seconds=None,
        enforce=True,
    ):
        # Module constants are read at construction so one scope keeps one budget.
        self.base_seconds = BASE_SECONDS if base_seconds is None else base_seconds
        self.pass_seconds = PASS_SECONDS if pass_seconds is None else pass_seconds
        self.per_file_seconds = (
            PER_FILE_SECONDS if per_file_seconds is None else per_file_seconds
        )
        self.max_passes = MAX_PASSES if max_passes is None else max_passes
        self.max_seconds = MAX_SECONDS if max_seconds is None else max_seconds
        # enforce=False: the meter only measures and caps how far a deadline
        # may move; it never raises. Used where a new failure point would be
        # worse than the old timing (an HTTP write after its intent is saved).
        self.enforce = enforce
        self._lock = threading.Lock()
        self._closed, self._passes, self._files = 0.0, 0, 0
        self._active, self._since = 0, None

    def _allowance(self):
        return min(
            self.max_seconds,
            self.base_seconds
            + self.pass_seconds * self._passes
            + self.per_file_seconds * self._files,
        )

    def _total(self, now):
        return self._closed + (now - self._since if self._active else 0.0)

    def excluded(self):
        """Seconds a business clock may skip: measured, capped by allowance."""
        with self._lock:
            return min(self._total(time.monotonic()), self._allowance())

    def snapshot(self):
        with self._lock:
            return dict(
                seconds=self._total(time.monotonic()),
                passes=self._passes,
                files=self._files,
                allowance=self._allowance(),
            )

    def _begin(self, files):
        with self._lock:
            if self.enforce and self._passes >= self.max_passes:
                raise LocalVerificationBudgetExceeded(
                    BUDGET_CODE + ": pass bound exceeded"
                )
            self._passes += 1
            self._files += files
            if not self._active:
                self._since = time.monotonic()
            self._active += 1

    def _end(self):
        with self._lock:
            self._active -= 1
            if not self._active:
                self._closed += time.monotonic() - self._since
                self._since = None
            return self._total(time.monotonic()) > self._allowance()


@contextmanager
def metering(meter):
    """Activate ``meter`` for this context; helper threads must copy context."""
    if not isinstance(meter, Meter):
        raise TypeError("verification meter required")
    token = _METER.set(meter)
    try:
        yield meter
    finally:
        _METER.reset(token)


def current():
    return _METER.get()


class JobCredit:
    """One source job's measure-only verification credit (in-process only).

    Credited: only the union wall time of passes marked ``local_verification``
    (ledger replay, runtime-tree hash, the worker's pinned manifest hash) in a
    thread where this job is bound, capped by the meter's file/pass allowance
    and by ``cap_seconds``. Never credited, because they are never marked:
    network waits, waiting for a worker process, process start/stop, directory
    creation, database or ``intake._lock`` waits. The meter never raises.

    ``cap_seconds`` = min(MAX_SECONDS, margin from the job's deadline to its
    grant's expiry), so ``deadline + credit`` never passes the grant's expiry.
    ``budget_seconds`` is the job's original reservation; ``window`` keeps the
    sum of worker lifetimes inside it however much credit there is. Nothing
    here is persisted or loaded: a new process (or a new dispatch) starts at
    zero, and the saved ``record()`` is audit output, never input.
    """

    def __init__(self):
        self.meter = None
        self.job_binding_sha256 = None
        self.cap_seconds = 0.0
        self.budget_seconds = 0.0
        self._worker_seconds = 0.0
        self._lock = threading.Lock()

    def bind(self, job_binding_sha256, *, cap_seconds, budget_seconds):
        if (
            type(job_binding_sha256) is not str
            or not job_binding_sha256
            or type(cap_seconds) not in (int, float)
            or type(budget_seconds) not in (int, float)
            or not cap_seconds == cap_seconds  # NaN
            or not 0 <= budget_seconds < float("inf")
        ):
            raise ValueError("job verification credit binding invalid")
        with self._lock:
            if self.job_binding_sha256 is not None:
                raise ValueError("job verification credit already bound")
            self.cap_seconds = max(0.0, min(MAX_SECONDS, float(cap_seconds)))
            self.budget_seconds = float(budget_seconds)
            self.meter = Meter(enforce=False, max_seconds=self.cap_seconds)
            self.job_binding_sha256 = job_binding_sha256

    def seconds(self, job_binding_sha256=None):
        """Credited seconds; 0 unless bound (to ``job_binding_sha256`` if given)."""
        meter = self.meter
        if meter is None or (
            job_binding_sha256 is not None
            and job_binding_sha256 != self.job_binding_sha256
        ):
            return 0.0
        return min(meter.excluded(), self.cap_seconds)

    def worker_left(self):
        """Seconds of the original reservation not yet used by worker lifetimes."""
        with self._lock:
            return max(0.0, self.budget_seconds - self._worker_seconds)

    def add_worker(self, seconds):
        """Charge one worker's lifetime (launch to exit or reaping)."""
        if type(seconds) not in (int, float) or not seconds >= 0:
            raise ValueError("worker seconds required")
        with self._lock:
            self._worker_seconds += seconds

    def window(self, business_left):
        """Seconds a runner call starting now may use, fixed by the caller.

        ``business_left`` is the raw time left before the original deadline.
        The call gets that plus the credit so far, but never more than the
        unused worker budget, so credit cannot buy worker or network time:
        the sum of worker lifetimes stays within ``budget_seconds`` (300 s at
        most), and credit gained while a worker runs never lengthens it.
        """
        if self.meter is None:
            return business_left
        return min(business_left + self.seconds(), self.worker_left())

    def record(self):
        """Audit record for the saved job; never read back as input."""
        meter = self.meter
        passes = 0 if meter is None else meter.snapshot()["passes"]
        return dict(
            seconds_credited=round(self.seconds(), 3),
            passes=passes,
            cap_seconds=round(self.cap_seconds, 3),
        )


@contextmanager
def job_scope(job):
    """Bind ``job`` for this context; threads start empty and must rebind it."""
    if not isinstance(job, JobCredit):
        raise TypeError("job verification credit required")
    token = _JOB.set(job)
    try:
        yield job
    finally:
        _JOB.reset(token)


def current_job():
    return _JOB.get()


def credit_for(job_binding_sha256):
    """Credited seconds of the bound job if it is ``job_binding_sha256``, else 0."""
    job = _JOB.get()
    if job is None or type(job_binding_sha256) is not str or not job_binding_sha256:
        return 0.0
    return job.seconds(job_binding_sha256)


@contextmanager
def local_verification(files):
    """Mark one pure local read/hash pass over ``files`` pinned files.

    Use only around code that reads and compares local bytes or metadata: no
    callbacks, subprocesses, network or durable writes. Without an active meter
    or bound job this is a no-op. A failing pass keeps its own error; a
    successful pass that pushed the scope past its allowance fails with
    ``BUDGET_CODE``. A bound job's meter only measures and never raises.
    """
    if type(files) is not int or files < 0:
        raise ValueError("verification file count required")
    meter = _METER.get()
    job = _JOB.get()
    job_meter = None if job is None else job.meter
    if job_meter is meter:
        job_meter = None
    if meter is None and job_meter is None:
        yield
        return
    if meter is not None:
        meter._begin(files)
    if job_meter is not None:
        job_meter._begin(files)
    try:
        yield
    except BaseException:
        if job_meter is not None:
            job_meter._end()
        if meter is not None:
            meter._end()
        raise
    if job_meter is not None:
        job_meter._end()
    if meter is not None and meter._end() and meter.enforce:
        raise LocalVerificationBudgetExceeded(BUDGET_CODE)


def excluded():
    """Seconds the active meter lets a business clock skip (0 without one)."""
    meter = _METER.get()
    return 0.0 if meter is None else meter.excluded()


def scope_store(name):
    """A dict that lives exactly as long as the active meter, or None.

    The HTTP server activates one meter per request (one request per
    connection), so this is request-scoped memory: it is never shared with
    another request and disappears with the meter. Without an active meter it
    returns None and callers must not reuse anything. Callers keep only
    results of pure local reads here and must re-check their own change
    evidence before reusing one.
    """
    if type(name) is not str or not name:
        raise ValueError("scope store name required")
    meter = _METER.get()
    if meter is None:
        return None
    with meter._lock:
        stores = meter.__dict__.setdefault("_scope_stores", {})
        return stores.setdefault(name, {})
