"""Durable, explicitly resumed background attempts under one progression slot.

The slot is still the single ``stage-progression-dispatch`` receipt. Each attempt
is two immutable intake events beside it (started, ended). Events are not intake
actions, so they never use action-history capacity, and they do not bump the
project revision, so a running continuation never sees a stale frontier from
them. They are written only before an attempt starts and after it ends, never
while a slice runs. Nothing here resumes automatically or grants authority.
"""

from datetime import datetime, timezone
import json
import threading
import time

from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import canonical


STARTED = "stage-progression-attempt-started"
ENDED = "stage-progression-attempt-ended"
MAX_ATTEMPTS = 32
SAME_STOP_LIMIT = 3
JOIN_SECONDS = 10
# Stops that say nothing about the paper being processed.
NEUTRAL_STOPS = {"host-stopped", "host-restarted", "host-stopped-before-step-boundary"}
OUTCOME_FIELDS = (
    "status",
    "reason",
    "work_ref",
    "operation",
    "error_code",
    "action_count",
    "slices",
    # Digest of what decides whether the stop can change: the stopped work's
    # jobs and receipts, the project budgets and reservations, and the grant.
    "state_sha256",
)
SAME_STOP_NEXT = (
    "nothing changed since the last attempt; handle this paper first: reconcile "
    "or retire its job, change the budget (a new settings version), or start a "
    "new input version"
)


def refusal(code, **extra):
    error = SessionApiError(code, 409)
    error.extra = extra
    return error


def _now():
    return datetime.now(timezone.utc).isoformat()


def _short(value, limit=256):
    return value[:limit] if type(value) is str else None


def load(intake, ref, key):
    """Attempts of one slot, oldest first; read-only."""
    with intake._lock:
        rows = intake.db.execute(
            "SELECT kind,payload FROM intake_events WHERE project=? AND kind IN (?,?) ORDER BY id",
            (ref, STARTED, ENDED),
        ).fetchall()
    attempts = {}
    for kind, payload in rows:
        value = json.loads(payload)
        if type(value) is not dict or value.get("dispatch_key") != key:
            continue
        number = value.get("attempt")
        if kind == STARTED and type(number) is int and number not in attempts:
            attempts[number] = dict(value, ended=None)
        elif kind == ENDED and number in attempts and attempts[number]["ended"] is None:
            attempts[number]["ended"] = value
    return [attempts[number] for number in sorted(attempts)]


def same_stop(attempts, current_state=None):
    """The last SAME_STOP_LIMIT resumes stopped at once at the same place, and
    nothing material changed since: ``current_state(work_ref)`` (the same digest,
    computed now) still equals the digest saved at each of those stops. Any
    change (the job was handled, the budget or the grant changed) allows one
    more attempt; a stop without a digest never blocks. Only the latest stop's
    digest is compared.
    """
    tail = attempts[-SAME_STOP_LIMIT:]
    if len(tail) < SAME_STOP_LIMIT or any(
        row["attempt"] < 2
        or row["ended"] is None
        or row["ended"].get("action_count") != 0
        or row["ended"].get("status") != "stopped"
        or row["ended"].get("reason") in NEUTRAL_STOPS
        for row in tail
    ):
        return None
    places = {
        (row["ended"].get("reason"), row["ended"].get("work_ref")) for row in tail
    }
    if len(places) != 1:
        return None
    reason, work_ref = places.pop()
    # Compare with the latest stop only: a change since then allows exactly one
    # more attempt, after which an unchanged state blocks again.
    digest = tail[-1]["ended"].get("state_sha256")
    if digest is None or (
        current_state is not None and current_state(work_ref) != digest
    ):
        return None
    return dict(reason=reason, work_ref=work_ref, message=SAME_STOP_NEXT)


def rule_blocker(attempts, current_state=None):
    """Generic resume rules; returns a refusal-shaped dict or None. Read-only."""
    if len(attempts) >= MAX_ATTEMPTS:
        return dict(
            code="stage1-run-resume-attempts-exhausted",
            attempts_used=len(attempts),
            attempts_max=MAX_ATTEMPTS,
        )
    place = same_stop(attempts, current_state)
    if place is not None:
        return dict(code="stage1-run-resume-blocked-same-stop", **place)
    return None


def public(row, *, live):
    """One attempt for the page; ``live`` means this process runs it now."""
    ended = row["ended"]
    out = dict(
        number=row["attempt"],
        run_id=row["run_id"],
        started_at=row["started_at"],
        ended_at=None,
        elapsed_seconds=None,
        **{field: None for field in OUTCOME_FIELDS},
    )
    if ended is not None:
        out.update(
            ended_at=ended.get("ended_at"),
            elapsed_seconds=ended.get("elapsed_seconds"),
            **{field: ended.get(field) for field in OUTCOME_FIELDS},
        )
    elif live:
        out["status"] = "running"
    else:
        # A started record without an end and without a thread in this process.
        out.update(status="stopped", reason="host-restarted")
    return out


class BackgroundAttempts:
    """At most one attempt thread per project in this process."""

    def __init__(self, intake):
        self.intake = intake
        self._lock = threading.Lock()
        self._threads = {}
        self._abandoned = set()
        self._stop = threading.Event()
        self.closed = False

    def alive(self, ref, key=None):
        """A live attempt thread for the project (and this slot, if given)."""
        with self._lock:
            entry = self._threads.get(ref)
            return (
                entry is not None
                and entry[1].is_alive()
                and (key is None or entry[0] == key)
            )

    def _append(self, ref, kind, value):
        raw = canonical(value).decode()
        with self.intake._lock:
            self.intake.db.execute("BEGIN IMMEDIATE")
            try:
                self.intake.db.execute(
                    "INSERT INTO intake_events(project,kind,payload) VALUES(?,?,?)",
                    (ref, kind, raw),
                )
                self.intake.db.commit()
            except BaseException:
                self.intake.db.rollback()
                raise

    def _end(self, ref, key, row, outcome, elapsed):
        value = dict(
            kind="StageProgressionAttemptEnd",
            schema_version="1.0.0",
            dispatch_key=key,
            attempt=row["attempt"],
            run_id=row["run_id"],
            ended_at=_now(),
            elapsed_seconds=elapsed,
        )
        for field in OUTCOME_FIELDS:
            item = outcome.get(field)
            value[field] = (
                (item if type(item) is int and item >= 0 else None)
                if field in ("action_count", "slices")
                else _short(item)
            )
        if outcome.get("recorded_by"):
            value["recorded_by"] = _short(outcome["recorded_by"])
        self._append(ref, ENDED, value)

    def start(self, ref, key, attempts, run, *, stage, current_state=None):
        """Record a new attempt and run ``run(run_id, should_stop)`` off-request."""
        with self._lock:
            if self.closed:
                raise refusal("stage-progression-host-stopping")
            entry = self._threads.get(ref)
            if entry is not None and entry[1].is_alive():
                raise refusal("stage-progression-attempt-running")
            blocked = rule_blocker(attempts, current_state)
            if blocked is not None:
                raise refusal(**blocked)
            last = attempts[-1] if attempts else None
            if last is not None and last["ended"] is None:
                # Seen only after a restart: close the orphan before a new attempt.
                self._end(
                    ref,
                    key,
                    last,
                    dict(
                        status="stopped",
                        reason="host-restarted",
                        recorded_by="explicit-resume",
                    ),
                    None,
                )
            number = len(attempts) + 1
            row = dict(
                kind="StageProgressionAttempt",
                schema_version="1.0.0",
                dispatch_key=key,
                stage=stage,
                attempt=number,
                run_id=key + "-a" + str(number),
                started_at=_now(),
                trigger="explicit-post",
                automatic_resend=False,
            )
            self._append(ref, STARTED, row)
            thread = threading.Thread(
                target=self._body,
                args=(ref, key, dict(row, ended=None), run),
                name="stage-progression-" + ref,
                daemon=True,
            )
            self._threads[ref] = (key, thread, dict(row, ended=None))
            thread.start()
            return number

    def _body(self, ref, key, row, run):
        begin = time.monotonic()
        try:
            outcome = run(row["run_id"], self._stop.is_set)
        except SessionApiError as error:
            outcome = dict(status="stopped", reason=error.code)
        except Exception as error:  # noqa: BLE001 -- the end record names it
            outcome = dict(
                status="stopped",
                reason="attempt-failed",
                error_code=type(error).__name__,
            )
        try:
            with self._lock:
                abandoned = row["run_id"] in self._abandoned
            if not abandoned:
                self._end(ref, key, row, outcome, round(time.monotonic() - begin, 3))
        except Exception:  # noqa: BLE001,S110 -- e.g. intake closed at shutdown
            # Without an end record the readback reports host-restarted.
            pass
        finally:
            with self._lock:
                entry = self._threads.get(ref)
                if entry is not None and entry[1] is threading.current_thread():
                    del self._threads[ref]

    def close(self, timeout=JOIN_SECONDS):
        """Stop at the next step boundary; wait a bounded time, never kill.

        Called before the Host closes intake. A thread still inside a step after
        the wait gets a truthful end record now (its current step's outcome is
        not observed here: that step may still complete, since the Host goes on
        closing other services without waiting further; resume checks it first),
        and its own later end record is suppressed. It starts no
        further step (stop flag); every native write it may still attempt is a
        single SQLite transaction, so nothing is half-written, and a step cut
        short is left to the existing unknown-outcome rules (never resent).
        """
        with self._lock:
            self.closed = True
            self._stop.set()
            entries = list(self._threads.items())
        deadline = time.monotonic() + timeout
        for _, (_, thread, _) in entries:
            thread.join(max(0, deadline - time.monotonic()))
        active = 0
        for ref, (key, thread, row) in entries:
            if not thread.is_alive():
                continue
            active += 1
            with self._lock:
                self._abandoned.add(row["run_id"])
            try:
                self._end(
                    ref,
                    key,
                    row,
                    dict(
                        status="stopped",
                        reason="host-stopped-before-step-boundary",
                        recorded_by="host-shutdown",
                    ),
                    None,
                )
            except Exception:  # noqa: BLE001,S110 -- intake already unusable
                pass
        return dict(threads_joined=active == 0, active_attempt_threads=active)
