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
# Stops that say nothing about the paper being processed. A user stop is the
# researcher's own choice, never a sign that the paper is stuck.
NEUTRAL_STOPS = {
    "host-stopped",
    "host-restarted",
    "host-stopped-before-step-boundary",
    "user-stopped",
}
USER_STOPPED = "user-stopped"
STOP_MESSAGE = "stop-requested-at-next-step-boundary"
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


# Monotonic clock of the step timer (a seam for tests).
_clock = time.monotonic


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
        # When the researcher asked this attempt to stop (end record only; a
        # pending request is run.stop_request). Who asked is not sent.
        stop_requested_at=None,
        **{field: None for field in OUTCOME_FIELDS},
    )
    if ended is not None:
        out.update(
            ended_at=ended.get("ended_at"),
            elapsed_seconds=ended.get("elapsed_seconds"),
            stop_requested_at=ended.get("stop_requested_at"),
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
        # Researcher stop requests, in memory only, one per running attempt:
        # {ref: {run_id, attempt, principal, requested_at, requested_by,
        # repeats, step_started}}. Guarded by its own lock, held only for dict
        # reads and writes. Lock order: self._lock -> self._flag_lock, and only
        # in start() (registering the new attempt's entry). Never the reverse:
        # code holding _flag_lock must not take self._lock or intake._lock.
        # So a stop request (which takes _flag_lock alone) never waits for a
        # running step (which holds the intake lock), and waits for another
        # project's start() at most for that dict write. The request is written
        # into the attempt's end record (no separate durable write); a Host
        # crash before the next step boundary leaves no record of it.
        self._flag_lock = threading.Lock()
        self._flags = {}
        # The last attempt this process ended, per project: {run_id, attempt,
        # principal, reason, requested_at}. Lets a late or repeated stop click on
        # an attempt that already ended get a truthful answer.
        self._recent = {}
        # When Host shutdown began (close()), for the end record of an attempt
        # the researcher had already asked to stop.
        self._closed_at = None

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

    def _end(self, ref, key, row, outcome, elapsed, request=None):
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
        if request is not None and request.get("requested_at"):
            # Whatever ended the attempt, a stop request it received is kept.
            value.update(
                stop_requested_at=_short(request["requested_at"]),
                stop_requested_by=_short(request["requested_by"]),
                stop_request_repeats=request["repeats"],
            )
            if outcome.get("reason") == USER_STOPPED and self._closed_at is not None:
                # Both happened: the reason is the one that came first (a stop
                # request is refused once shutdown begins, so the researcher's
                # came first); the shutdown is kept beside it.
                value["host_stop_requested_at"] = self._closed_at
        self._append(ref, ENDED, value)

    def _request(self, ref, run_id):
        """A copy of the stop request of this running attempt, or None."""
        with self._flag_lock:
            flag = self._flags.get(ref)
            if flag is None or flag["run_id"] != run_id:
                return None
            return dict(flag)

    def stop_reason(self, ref, run_id):
        """``should_stop`` at a step boundary: None, user-stopped or host-stopped.

        Returning None means the next step starts now, so its start time is
        noted for the progress readback.
        """
        with self._flag_lock:
            flag = self._flags.get(ref)
            mine = flag is not None and flag["run_id"] == run_id
            # User first: once shutdown begins request_stop refuses, so a
            # pending user request always came before the host stop.
            if mine and flag["requested_at"] is not None:
                return USER_STOPPED
            if self._stop.is_set():
                return "host-stopped"
            if mine:
                flag["step_started"] = _clock()
        return None

    def pending(self, ref, key=None):
        """The researcher's stop request waiting for the next step boundary
        (of this slot's attempt, if ``key`` is given)."""
        with self._flag_lock:
            flag = self._flags.get(ref)
            if (
                flag is None
                or flag["requested_at"] is None
                or (key is not None and not flag["run_id"].startswith(key + "-a"))
            ):
                return None
            return dict(
                status="pending",
                requested_at=flag["requested_at"],
                run_id=flag["run_id"],
            )

    def step_elapsed(self, ref, key):
        """Seconds since the running attempt's current step started, or None."""
        with self._flag_lock:
            flag = self._flags.get(ref)
            if (
                flag is None
                or flag["step_started"] is None
                or not flag["run_id"].startswith(key + "-a")
            ):
                return None
            return round(max(0.0, _clock() - flag["step_started"]), 1)

    def request_stop(self, ref, run_id, principal):
        """Ask one running attempt to stop at its next step boundary.

        Memory only: no intake read, no intake lock, no SQLite write. Never
        interrupts the step in flight. The reply does not mean it has stopped.

        The run_id alone names the attempt (it embeds the slot key, a digest of
        project, input version and stage, plus the attempt number), so a click
        meant for an earlier attempt can never stop a later one. The project's
        current input version is not compared: if the researcher edits the
        scope while a batch runs, the running attempt must still be stoppable.

        Without any attempt known in this process the answer is 409
        no-attempt-running for every caller, while a known attempt of another
        principal is 404: another principal can tell whether something runs
        (one bit; the Host serves one local principal).
        """
        with self._flag_lock:
            if self.closed:
                raise refusal("stage-progression-host-stopping")
            flag = self._flags.get(ref)
            recent = self._recent.get(ref)
            known = flag if flag is not None else recent
            if known is None:
                raise refusal("stage-progression-no-attempt-running")
            if known["principal"] != principal:
                raise SessionApiError("project-unavailable", 404)
            out = dict(project_ref=ref, run_id=run_id, message=STOP_MESSAGE)
            if flag is not None and flag["run_id"] == run_id:
                already = flag["requested_at"] is not None
                if already:
                    flag["repeats"] += 1
                else:
                    flag.update(requested_at=_now(), requested_by=principal, repeats=1)
                return dict(
                    out,
                    attempt=flag["attempt"],
                    stop_status="pending",
                    requested_at=flag["requested_at"],
                    already_requested=already,
                )
            if recent is not None and recent["run_id"] == run_id:
                if recent["requested_at"] is None:
                    raise refusal(
                        "stage-progression-attempt-ended", reason=recent["reason"]
                    )
                return dict(
                    out,
                    attempt=recent["attempt"],
                    stop_status="honored"
                    if recent["reason"] == USER_STOPPED
                    else "superseded",
                    reason=recent["reason"],
                    requested_at=recent["requested_at"],
                    already_requested=True,
                )
            if flag is not None:
                raise refusal(
                    "stage-progression-attempt-differs", running_run_id=flag["run_id"]
                )
            raise refusal("stage-progression-no-attempt-running")

    def start(
        self,
        ref,
        key,
        attempts,
        run,
        *,
        stage,
        current_state=None,
        principal=None,
    ):
        """Record a new attempt and run ``run(run_id, should_stop)`` off-request.

        ``principal`` is who a later stop request must be. A resume after a user stop is a new
        attempt and counts toward MAX_ATTEMPTS like any other.
        """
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
            with self._flag_lock:
                self._recent.pop(ref, None)
                self._flags[ref] = dict(
                    run_id=row["run_id"],
                    attempt=number,
                    principal=principal,
                    requested_at=None,
                    requested_by=None,
                    repeats=0,
                    step_started=None,
                )
            thread.start()
            return number

    def _body(self, ref, key, row, run):
        begin = time.monotonic()
        run_id = row["run_id"]
        try:
            outcome = run(run_id, lambda: self.stop_reason(ref, run_id))
        except SessionApiError as error:
            outcome = dict(status="stopped", reason=error.code)
        except Exception as error:  # noqa: BLE001 -- the end record names it
            outcome = dict(
                status="stopped",
                reason="attempt-failed",
                error_code=type(error).__name__,
            )
        with self._flag_lock:
            flag = self._flags.get(ref)
            if flag is not None and flag["run_id"] == run_id:
                del self._flags[ref]
                self._recent[ref] = dict(
                    run_id=run_id,
                    attempt=flag["attempt"],
                    principal=flag["principal"],
                    reason=outcome.get("reason"),
                    requested_at=flag["requested_at"],
                )
            else:
                flag = None
        try:
            with self._lock:
                abandoned = row["run_id"] in self._abandoned
            if not abandoned:
                self._end(
                    ref,
                    key,
                    row,
                    outcome,
                    round(time.monotonic() - begin, 3),
                    request=flag,
                )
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
            self._closed_at = _now()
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
                    request=self._request(ref, row["run_id"]),
                )
            except Exception:  # noqa: BLE001,S110 -- intake already unusable
                pass
        return dict(threads_joined=active == 0, active_attempt_threads=active)
