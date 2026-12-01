"""Opt-in Host orchestration with trusted adapters and existing intake receipts."""

from dataclasses import dataclass
import json
from datetime import datetime, timezone
from threading import Lock
from typing import Callable

from research_workspace_native.project_intake import ProjectIntakeService
from research_workspace_native.session_api import SessionApiError, _check, _hash
from stage1_deliverable.common import canonical, sha
from stage1_ledger.journal import LedgerError, decode

import wiki_progression_attempts as attempts_store


STAGES = ("stage1", "stage2", "stage3")
MAX_CONSENT_BYTES = 8192


@dataclass(frozen=True)
class StageStep:
    """Server-owned adapters, called with an authenticated project and one stage."""

    profile_sha256: str
    # Return a verified Stage 1 plan, Stage 2 delivery, or named Stage 2 selection.
    predecessor: Callable
    # Check the existing result against this project, predecessor and dispatch key.
    read_result: Callable
    # Register only. Each stage owns its existing validation and idempotency.
    connect: Callable
    # Load and validate the stage's separate grant and budget. None/False denies.
    spending_grant: Callable
    # Validate the grant again at execution and use the supplied idempotency key.
    submit: Callable
    # Optional background mode. ``attempt(credential, binding, upstream, key,
    # grant, *, run_id, should_stop)`` runs one attempt off-request and returns
    # its outcome; ``inspect(credential, binding, key, *, live)`` is read-only and
    # returns {"run": progress, "blocker": refusal dict or None}. Both or neither.
    attempt: Callable | None = None
    inspect: Callable | None = None


class WikiProjectProgression:
    """A fixed Host instance can advance explicitly; ordinary GET never advances."""

    def __init__(self, host, *, read_consent, steps, clock=None):
        if not isinstance(host.projects, ProjectIntakeService):
            raise ValueError("trusted project intake required")
        self._stages = STAGES[: len(steps)]
        if (
            not steps
            or set(steps) != set(self._stages)
            or any(
                type(step) is not StageStep
                or not _hash(step.profile_sha256)
                or (step.attempt is None) != (step.inspect is None)
                for step in steps.values()
            )
        ):
            raise ValueError("exact trusted stage adapters required")
        self.intake = host.projects
        # Return (raw bytes, a trusted saved receipt's pin), or None. The page
        # never provides raw consent, profiles, paths or grants to this service.
        self._read_consent = read_consent
        self._steps = dict(steps)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._active = set()
        self._lock = Lock()
        self._runs = attempts_store.BackgroundAttempts(self.intake)
        # Saved-result checks replay the Stage 1 ledger under the intake lock.
        # A background slot's polling GET reuses the last answer while the
        # project revision is unchanged (any intake write, including a saved
        # delivery, bumps it) and skips the check while its attempt runs.
        self._results = {}

    @staticmethod
    def _binding(project):
        return {
            "project_ref": project["project_ref"],
            "project_id": project["project_id"],
            "input_version": project["input_version"],
            "brief_sha256": project["brief_sha256"],
            "settings_sha256": sha(canonical(project["settings"])),
        }

    def _consent(self, credential, binding, stage, profile_sha256):
        source = self._read_consent(credential, binding["project_ref"])
        _check(source is not None, "stage-progression-consent-required")
        raw, pin = source
        _check(
            type(raw) is bytes
            and len(raw) <= MAX_CONSENT_BYTES
            and _hash(pin)
            and sha(raw) == pin,
            "stage-progression-consent-digest-differs",
        )
        try:
            consent = decode(raw, "saved stage progression consent")
            expires = datetime.fromisoformat(consent["expires_at"])
        except (LedgerError, KeyError, TypeError, ValueError):
            raise SessionApiError("stage-progression-consent-invalid") from None
        _check(
            type(consent) is dict
            and set(consent)
            == set(binding)
            | {"kind", "schema_version", "confirmed", "expires_at", "stages"}
            and consent["kind"] == "ProjectStageProgressionConsent"
            and consent["schema_version"] == "1.0.0"
            and consent["confirmed"] is True
            and expires.utcoffset() is not None
            and type(consent["stages"]) is dict
            and set(consent["stages"]) <= set(STAGES),
            "stage-progression-consent-invalid",
        )
        _check(
            canonical({key: consent[key] for key in binding}) == canonical(binding),
            "stage-progression-consent-binding-differs",
        )
        _check(self._clock() < expires, "stage-progression-consent-expired")
        limit = consent["stages"].get(stage)
        _check(
            type(limit) is dict
            and set(limit) == {"profile_sha256", "max_dispatches"}
            and limit["profile_sha256"] == profile_sha256
            and type(limit["max_dispatches"]) is int
            and limit["max_dispatches"] == 1,
            "stage-progression-consent-stage-not-covered",
        )
        return pin

    def _claim(
        self,
        credential,
        key,
        binding,
        stage,
        upstream,
        consent_pin,
        profile,
        check_deadline,
    ):
        project = self.intake.read(credential, binding["project_ref"])
        _check(self._binding(project) == binding, "stage-progression-project-differs")
        body = {
            "key": key,
            "revision": project["revision"],
            "input_version": binding["input_version"],
            "brief_sha256": binding["brief_sha256"],
            "stage": stage,
            "predecessor_sha256": upstream,
            "profile_sha256": profile,
            "consent_receipt_sha256": consent_pin,
            "settings_sha256": binding["settings_sha256"],
        }

        def reserve(state, _request_hash, _principal):
            _check(
                sha(canonical(state["settings"])) == binding["settings_sha256"],
                "stage-progression-project-differs",
            )

        # Reserve a durable attempt before handing off. The actual stage must run
        # outside the intake transaction because it owns its own transaction.
        return self.intake._perform(
            self.intake._principal(credential),
            binding["project_ref"],
            "stage-progression-dispatch",
            body,
            lambda *_: {
                "stage": stage,
                "dispatch_status": "reserved",
                "predecessor_sha256": upstream,
            },
            reserve=reserve,
            check_deadline=check_deadline,
        )

    def _receipt(self, credential, ref, key):
        try:
            return self.intake.action(credential, key, project_ref=ref)
        except SessionApiError as error:
            if error.code != "intake-action-unavailable":
                raise
            return None

    def _progress(
        self, credential, ref, *, advance, expected=None, check_deadline=None
    ):
        project = self.intake.read(credential, ref)
        if expected is not None:
            _check(
                type(project.get("input_version")) is int
                and (project["input_version"], project["brief_sha256"]) == expected,
                "stage-progression-project-differs",
            )
        output = {"project_ref": ref, "execution_authorized": False, "stages": {}}
        if (
            type(project.get("input_version")) is not int
            or project.get("settings") is None
            or project.get("stage1_intake_ready") is not True
        ):
            return dict(output, status="waiting-for-project-scope")
        binding = self._binding(project)
        output["input_version"] = binding["input_version"]
        for stage in self._stages:
            step = self._steps[stage]
            upstream = step.predecessor(credential, binding.copy())
            if upstream is None:
                return dict(output, status="waiting-for-predecessor", stage=stage)
            _check(_hash(upstream), "stage-progression-predecessor-invalid")
            # One dispatch slot per project, integer input version and stage.
            # Consent reissue, a changed profile, or a new upstream hash cannot
            # create a second slot. The tracker still records the exact binding.
            key = "auto-" + sha(canonical([ref, binding["input_version"], stage]))
            if step.attempt is not None and not advance:
                result = self._saved_result(
                    credential, binding, step, upstream, key, project["revision"]
                )
            else:
                result = step.read_result(credential, binding.copy(), upstream, key)
            if result is not None:
                _check(_hash(result), "stage-progression-result-invalid")
                output["stages"][stage] = {"status": "saved", "result_sha256": result}
                continue
            if step.attempt is not None:
                return self._background(
                    credential,
                    dict(output, stage=stage, key=key),
                    binding,
                    stage,
                    step,
                    upstream,
                    advance=advance,
                    check_deadline=check_deadline,
                )
            if self._receipt(credential, ref, key) is not None:
                return dict(output, status="execution-unknown", stage=stage, key=key)
            if not advance:
                return dict(output, status="not-started", stage=stage)

            if check_deadline is not None:
                check_deadline()
            consent_pin = self._consent(credential, binding, stage, step.profile_sha256)
            step.connect(credential, binding.copy(), upstream, consent_pin)
            grant = step.spending_grant(credential, binding.copy(), upstream, key)
            if grant is None or grant is False:
                return dict(output, status="waiting-for-spending-grant", stage=stage)
            _check(
                self._consent(credential, binding, stage, step.profile_sha256)
                == consent_pin,
                "stage-progression-consent-differs",
            )
            receipt = self._claim(
                credential,
                key,
                binding,
                stage,
                upstream,
                consent_pin,
                step.profile_sha256,
                check_deadline,
            )
            if receipt["replayed"]:
                return dict(output, status="execution-unknown", stage=stage, key=key)
            current = self.intake.read(credential, ref)
            _check(
                self._binding(current) == binding, "stage-progression-project-differs"
            )
            _check(
                step.predecessor(credential, binding.copy()) == upstream,
                "stage-progression-predecessor-differs",
            )
            _check(
                self._consent(credential, binding, stage, step.profile_sha256)
                == consent_pin,
                "stage-progression-consent-differs",
            )
            if check_deadline is None:
                step.submit(credential, binding.copy(), upstream, key, grant)
            else:
                check_deadline()
                step.submit(
                    credential,
                    binding.copy(),
                    upstream,
                    key,
                    grant,
                    check_deadline=check_deadline,
                )
            result = step.read_result(credential, binding.copy(), upstream, key)
            if result is None:
                return dict(output, status="execution-unknown", stage=stage, key=key)
            _check(_hash(result), "stage-progression-result-invalid")
            output["stages"][stage] = {"status": "saved", "result_sha256": result}
        if len(self._stages) != len(STAGES):
            return dict(
                output,
                status="waiting-for-predecessor",
                stage=STAGES[len(self._stages)],
            )
        return dict(output, status="saved")

    def _saved_result(self, credential, binding, step, upstream, key, revision):
        ref = binding["project_ref"]
        if self._runs.alive(ref, key):
            return None  # The attempt checks the result itself when it ends.
        cached = self._results.get((ref, key))
        if cached is not None and cached[0] == revision:
            return cached[1]
        result = step.read_result(credential, binding.copy(), upstream, key)
        self._results[(ref, key)] = (revision, result)
        return result

    def _status_version(self, ref):
        """Opaque marker that changes on every intake write (each step), every
        attempt start or end, and when this process starts or stops a thread."""
        with self.intake._lock:
            row = self.intake.db.execute(
                "SELECT state FROM intake_projects WHERE ref=?", (ref,)
            ).fetchone()
            revision = None if row is None else json.loads(row[0]).get("revision")
            event = self.intake.db.execute(
                "SELECT MAX(id) FROM intake_events WHERE project=?", (ref,)
            ).fetchone()[0]
            action = self.intake.db.execute(
                "SELECT MAX(rowid) FROM intake_actions WHERE project=?", (ref,)
            ).fetchone()[0]
        return "-".join(
            str(part)
            for part in (
                revision,
                event or 0,
                action or 0,
                int(self._runs.alive(ref)),
                # A pending researcher stop request (memory only) also counts.
                int(self._runs.pending(ref) is not None),
            )
        )

    def _view(self, credential, output, binding, stage, step, *, live):
        """Read-only status of a background slot; never starts or writes."""
        ref, key = binding["project_ref"], output["key"]
        claimed = self._receipt(credential, ref, key)
        # P3-1: a claim that failed or is unknown is not a usable slot.
        unsettled = claimed is not None and claimed.get("status") != "saved"
        other = not live and self._runs.alive(ref)
        rows = attempts_store.load(self.intake, ref, key)
        last = attempts_store.public(rows[-1], live=live) if rows else None
        if live:
            status = "running"
        elif last is not None:
            status = "saved" if last["status"] == "saved" else "stopped"
        else:
            status = "stopped" if claimed else "not-started"
        stop = None
        if status == "stopped":
            stop = (
                {k: last[k] for k in ("reason", "work_ref", "operation", "error_code")}
                if last is not None
                # A slot claimed before attempts were recorded (synchronous route).
                else dict(
                    reason="attempt-record-missing",
                    work_ref=None,
                    operation=None,
                    error_code=None,
                )
            )
        inspected = step.inspect(credential, binding.copy(), key, live=live)
        if unsettled and not rows:
            status = "stopped"
            stop = dict(
                reason="dispatch-claim-" + str(claimed.get("status")),
                work_ref=None,
                operation=None,
                error_code=None,
            )
        if live or other:
            blocker = dict(code="stage-progression-attempt-running")
        elif unsettled:
            blocker = dict(
                code="stage-progression-claim-unsettled",
                claim_status=claimed.get("status"),
            )
        else:
            blocker = (
                attempts_store.rule_blocker(rows, inspected["stop_state"])
                or inspected["blocker"]
            )
            if blocker is None:
                try:
                    self._consent(credential, binding, stage, step.profile_sha256)
                except SessionApiError as error:
                    blocker = dict(code=error.code)
        run = dict(
            attempt=last,
            attempts_used=len(rows),
            attempts_max=attempts_store.MAX_ATTEMPTS,
            stop=stop,
            resumable=blocker is None,
            resume_blocked=blocker,
            # Memory only, no lock wait: a researcher stop request not yet
            # honored, and how long the step in flight has run (for the page;
            # it decides nothing).
            stop_request=self._runs.pending(ref, key),
            step_elapsed_seconds=self._runs.step_elapsed(ref, key) if live else None,
            **inspected["run"],
        )
        return dict(
            output, status=status, status_version=self._status_version(ref), run=run
        )

    def _background(
        self,
        credential,
        output,
        binding,
        stage,
        step,
        upstream,
        *,
        advance,
        check_deadline,
    ):
        ref, key = binding["project_ref"], output["key"]
        live = self._runs.alive(ref, key)
        if live or not advance or self._runs.alive(ref):
            view = self._view(credential, output, binding, stage, step, live=live)
            return dict(view, started=False)
        # An explicit POST with nothing running: the first attempt and every
        # resume pass the same consent, grant and launch-limit checks.
        if check_deadline is not None:
            check_deadline()
        consent_pin = self._consent(credential, binding, stage, step.profile_sha256)
        step.connect(credential, binding.copy(), upstream, consent_pin)
        grant = step.spending_grant(credential, binding.copy(), upstream, key)
        if grant is None or grant is False:
            return dict(output, status="waiting-for-spending-grant")
        _check(
            self._consent(credential, binding, stage, step.profile_sha256)
            == consent_pin,
            "stage-progression-consent-differs",
        )
        rows = attempts_store.load(self.intake, ref, key)
        inspected = step.inspect(credential, binding.copy(), key, live=False)
        blocked = (
            attempts_store.rule_blocker(rows, inspected["stop_state"])
            or inspected["blocker"]
        )
        if blocked is not None:
            raise attempts_store.refusal(**blocked)
        claimed = self._receipt(credential, ref, key)
        if claimed is not None and claimed.get("status") != "saved":
            raise attempts_store.refusal(
                "stage-progression-claim-unsettled", claim_status=claimed.get("status")
            )
        if claimed is None:
            self._claim(
                credential,
                key,
                binding,
                stage,
                upstream,
                consent_pin,
                step.profile_sha256,
                check_deadline,
            )
        current = self.intake.read(credential, ref)
        _check(self._binding(current) == binding, "stage-progression-project-differs")
        _check(
            step.predecessor(credential, binding.copy()) == upstream,
            "stage-progression-predecessor-differs",
        )
        if check_deadline is not None:
            check_deadline()

        def run(run_id, should_stop):
            outcome = dict(
                step.attempt(
                    credential,
                    binding.copy(),
                    upstream,
                    key,
                    grant,
                    run_id=run_id,
                    should_stop=should_stop,
                )
            )
            saved = step.read_result(credential, binding.copy(), upstream, key)
            outcome["status"] = "saved" if saved is not None else "stopped"
            return outcome

        number = self._runs.start(
            ref,
            key,
            rows,
            run,
            stage=stage,
            current_state=inspected["stop_state"],
            principal=self.intake._principal(credential),
        )
        view = self._view(credential, output, binding, stage, step, live=True)
        return dict(
            view,
            status="running",
            started=True,
            attempt_number=number,
            message="started-running-in-background",
        )

    def stop(self, credential, ref, *, expected, run_id):
        """The researcher asks the running attempt to stop at its next step
        boundary. Reads and writes memory only: it never takes the intake lock
        (a running step holds it), never writes SQLite, and checks no consent
        or grant (stopping only reduces what runs, so it works after they
        expire). The request is recorded in the attempt's end record.

        Human page route only: it is in no agent or native action set. The
        HTTP layer has no separate agent identity, so a process holding the
        Host's local token could call it too; the worst case is that a batch
        reading stops early (it can be resumed).
        """
        principal = self.intake._principal(credential)
        # ``expected`` (input_version, brief_sha256) is the same explicit
        # intent shape as an advance and is format-checked by the route, but
        # not compared: the run_id names the attempt (see request_stop), and
        # a scope edit during the batch must not make it unstoppable.
        del expected
        return self._runs.request_stop(ref, run_id, principal)

    def close(self, timeout=attempts_store.JOIN_SECONDS):
        """Host shutdown: attempts stop at their next step boundary."""
        return self._runs.close(timeout)

    def consent_summary(self, credential, ref):
        """Pure readback of the launch consent; never advances and never writes."""
        project = self.intake.read(credential, ref)
        out = {
            "present": False,
            "valid": False,
            "reason": "consent-not-provided",
            "expires_at": None,
            "expired": None,
            "consent_sha256": None,
            "stages": {
                stage: {
                    "covered": False,
                    "max_dispatches": None,
                    "reason": "stage-not-connected",
                }
                for stage in STAGES
            },
        }
        try:
            source = self._read_consent(credential, ref)
        except (SessionApiError, OSError, ValueError):
            return dict(out, reason="consent-unreadable")
        if source is None:
            return out
        raw, pin = source
        out.update(present=True, reason="stage-progression-consent-invalid")
        if type(raw) is not bytes or not _hash(pin) or sha(raw) != pin:
            return dict(out, reason="stage-progression-consent-digest-differs")
        out["consent_sha256"] = pin
        try:
            consent = decode(raw, "saved stage progression consent")
            expires = datetime.fromisoformat(consent["expires_at"])
            limits = consent["stages"]
        except (LedgerError, KeyError, TypeError, ValueError):
            return out
        if expires.utcoffset() is None or type(limits) is not dict:
            return out
        out.update(expires_at=expires.isoformat(), expired=self._clock() >= expires)
        if (
            type(project.get("input_version")) is not int
            or project.get("settings") is None
        ):
            return dict(out, reason="waiting-for-project-scope")
        binding = self._binding(project)
        for stage in self._stages:
            try:
                self._consent(
                    credential, binding, stage, self._steps[stage].profile_sha256
                )
            except SessionApiError as error:
                out["stages"][stage]["reason"] = error.code
            else:
                out["stages"][stage] = {
                    "covered": True,
                    "max_dispatches": limits[stage]["max_dispatches"],
                    "reason": None,
                }
        covered = out["stages"]["stage1"]
        return dict(out, valid=covered["covered"], reason=covered["reason"])

    def read(self, credential, ref):
        """Pure readback of current verified artifacts and any pending attempt."""
        return self._progress(credential, ref, advance=False)

    def advance(self, credential, ref, *, expected=None, check_deadline=None):
        """Called after a normal authorized Host write or a verified completion."""
        self.intake.read(credential, ref)
        with self._lock:
            if ref in self._active:
                return {
                    "project_ref": ref,
                    "status": "in-progress",
                    "execution_authorized": False,
                }
            self._active.add(ref)
        try:
            return self._progress(
                credential,
                ref,
                advance=True,
                expected=expected,
                check_deadline=check_deadline,
            )
        finally:
            with self._lock:
                self._active.remove(ref)
