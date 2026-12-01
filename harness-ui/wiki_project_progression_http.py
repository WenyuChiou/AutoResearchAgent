"""Opt-in ordinary Host route for progression under an existing Stage 1 grant."""

import json
import re
import time

from research_workspace_native.project_model_recovery import retired
from research_workspace_native.project_stage1_run_grant import (
    ProjectStage1RunGrantService,
    saved_history_limit,
)
from research_workspace_native.session_api import SessionApiError, _check, _hash
from research_workspace_native.transport import _decode
from stage1_deliverable.common import canonical, sha

from wiki_project_progression import StageStep, WikiProjectProgression


ROUTE = re.compile(r"/api/projects/([A-Za-z0-9_-]{1,64})/progression(/stop)?")
RUN_ID = re.compile(r"auto-[0-9a-f]{64}-a[1-9][0-9]{0,3}")
# Inform only, never block: about 4-5 minutes of model reading plus a source
# fetch per paper (feasibility notes, 2026-11-29); not measured on real data.
PER_PAPER_SECONDS = 300
MAX_GRANT_SECONDS = 10800
MODEL_DONE = {"content-review-pending", "draft-review-pending"}
IN_FLIGHT = {"intent-recorded", "queued", "dispatching", "running"}
MODEL_UNKNOWN = IN_FLIGHT | {"execution-unknown", "failed-or-unknown"}
SOURCE_DONE = {"source-observation-saved", "failed-observed"}
GRANT_BLOCKERS = {
    "none": "stage1-run-grant-unavailable",
    "stale": "stage1-run-grant-stale",
    "expired": "stage1-run-grant-expired",
    "revoked": "stage1-run-grant-revoked",
    "clock-regressed": "stage1-run-clock-regressed",
}
AGENT_KINDS = {"stage1-agent-analysis", "stage1-agent-pending"}
CODE = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
UNTRACKED_STEPS = {
    "stage1-run-derive",
    "stage1-run-authorize",
    "stage-progression-dispatch",
}


def time_estimate(papers_to_process, available_seconds, *, basis):
    """A hint for the page; it never refuses or shortens anything."""
    estimated = (
        papers_to_process * PER_PAPER_SECONDS
        if type(papers_to_process) is int and papers_to_process >= 0
        else None
    )
    available = available_seconds if type(available_seconds) in (int, float) else None
    return dict(
        papers_to_process=papers_to_process,
        papers_basis=basis,
        per_paper_seconds=PER_PAPER_SECONDS,
        assumption="about 4-5 min model reading plus source fetch per paper; not measured on real data",
        estimated_seconds=estimated,
        available_seconds=available,
        max_grant_seconds=MAX_GRANT_SECONDS,
        exceeds_available=None
        if estimated is None or available is None
        else estimated > available,
        exceeds_max_grant=None if estimated is None else estimated > MAX_GRANT_SECONDS,
        blocks=False,
    )


def classify_job(lane, job, alive):
    """Read-only class of one model/source job, as the continuation loop sees it.

    ok: finished; running: a live worker in this process; known-unsent: provably
    never sent (retired never-admitted model job, refused-known-unsent source);
    failed: a known failed outcome; unknown: the result is not known.
    """
    status = job.get("status")
    if lane == "model":
        if status in MODEL_DONE:
            return "ok"
        if alive:
            return "running"
        if retired(job):
            return "known-unsent"
        return "unknown" if status in MODEL_UNKNOWN else "failed"
    if alive:
        return "running"
    followup = job.get("followup")
    if followup is not None and followup.get("status") != "source-core-registered":
        return "unknown"
    if status in SOURCE_DONE:
        return "ok"
    return "known-unsent" if status == "refused-known-unsent" else "unknown"


def _jobs(host, state, binding):
    """Model and source jobs of the current input version, oldest first."""
    ref = binding["project_ref"]
    version = (binding["input_version"], binding["brief_sha256"])
    models = getattr(host, "project_models", None)
    dispatcher = getattr(host, "project_stage1_source_dispatcher", None)
    for lane, store in (
        ("model", state.get("model_operations") or {}),
        ("source", state.get("stage1_source_operations") or {}),
    ):
        for key, job in (store.get("jobs") or {}).items():
            if type(job) is not dict:
                continue
            if lane == "model":
                bound = (job.get("input_version"), job.get("brief_sha256"))
                work = job.get("work_ref")
                workers = getattr(models, "_workers", {})
            else:
                scope = job.get("binding") or {}
                bound = (scope.get("input_version"), scope.get("brief_sha256"))
                work = ((scope.get("scope") or {}).get("selected") or {}).get("work_id")
                workers = getattr(dispatcher, "_workers", {})
            if bound != version:
                continue
            worker = workers.get((ref, key)) if type(workers) is dict else None
            alive = worker is not None and worker.is_alive()
            yield dict(
                lane=lane,
                job_ref=key,
                work_ref=work,
                job_status=job.get("status"),
                outcome=classify_job(lane, job, alive),
            )


def _work_of(intake, principal, state, ref, key):
    for store, path in (
        ("model_operations", ("work_ref",)),
        ("stage1_source_operations", ("binding", "scope", "selected", "work_id")),
    ):
        value = ((state.get(store) or {}).get("jobs") or {}).get(key)
        for part in path:
            value = value.get(part) if type(value) is dict else None
        if type(value) is str:
            return value
    row = intake.db.execute(
        "SELECT receipt FROM intake_actions WHERE principal=? AND project=? AND key=?",
        (principal, ref, key),
    ).fetchone()
    if row is not None:
        work = (json.loads(row[0]).get("request") or {}).get("work_ref")
        if type(work) is str:
            return work
    return None


def _receipt_error(intake, principal, ref, key):
    """A failed receipt's own saved error code (e.g. a budget refusal), or None."""
    for candidate in (key, key + "-work"):
        row = intake.db.execute(
            "SELECT receipt FROM intake_actions WHERE principal=? AND project=? AND key=?",
            (principal, ref, candidate),
        ).fetchone()
        if row is not None:
            error = json.loads(row[0]).get("error")
            if type(error) is str and CODE.fullmatch(error):
                return error
    return None


def _failed_receipt(intake, principal, ref, binding, status):
    """The first tracked receipt of this version left in ``status`` (e.g. failed)."""
    for (raw,) in intake.db.execute(
        "SELECT receipt FROM intake_actions WHERE principal=? AND project=? ORDER BY rowid",
        (principal, ref),
    ).fetchall():
        row = json.loads(raw)
        if (
            row.get("status") == status
            and row.get("kind") not in UNTRACKED_STEPS
            and (row.get("request") or {}).get("input_version")
            == binding["input_version"]
        ):
            return row
    return None


def _job_work(lane, job):
    if lane == "model":
        return job.get("work_ref")
    scope = job.get("binding") or {}
    return ((scope.get("scope") or {}).get("selected") or {}).get("work_id")


def stop_fingerprint(state, work_ref, receipts, summary):
    """Digest of what can change a stop at ``work_ref``; read-only, pure.

    The stopped work's model/source jobs (status, retirement, reservation,
    follow-up) and its intake receipts (status), the project's saved budgets
    and current reservations, and the grant (ref, digest, status, bound). A
    resume that would meet the same stop with the same digest changes nothing.
    Reservations are project-wide, so another paper spending also changes the
    digest and lets one more attempt through; that attempt spends nothing
    when it meets the same stop, and the 32-attempt cap still bounds them.
    """
    jobs = []
    for lane, store in (
        ("model", "model_operations"),
        ("source", "stage1_source_operations"),
    ):
        for key, job in sorted(((state.get(store) or {}).get("jobs") or {}).items()):
            if type(job) is dict and _job_work(lane, job) == work_ref:
                jobs.append(
                    [
                        lane,
                        key,
                        job.get("status"),
                        retired(job) if lane == "model" else None,
                        job.get("provider_reserved"),
                        (job.get("followup") or {}).get("status"),
                    ]
                )
    resources = summary.get("resources") or {}
    return sha(
        canonical(
            dict(
                work_ref=work_ref,
                jobs=jobs,
                receipts=sorted(
                    [row["key"], row["kind"], row["status"]]
                    for row in receipts
                    if row["work_ref"] == work_ref
                ),
                budgets=(state.get("settings") or {}).get("budgets"),
                declared=resources.get("declared"),
                reserved=resources.get("reserved"),
                grant=[
                    summary.get(name)
                    for name in ("status", "grant_ref", "grant_sha256", "max_actions")
                ],
            )
        )
    )


def _derives_used(intake, principal, ref, grant_ref):
    used = 0
    for (raw,) in intake.db.execute(
        "SELECT receipt FROM intake_actions WHERE principal=? AND project=?",
        (principal, ref),
    ).fetchall():
        action = json.loads(raw)
        if (
            action.get("kind") == "stage1-run-derive"
            and (action.get("request") or {}).get("grant_ref") == grant_ref
        ):
            used += 1
    return used


def _stage1_step(host, issuer, limits, dispatch):
    def predecessor(credential, binding):
        ref = binding["project_ref"]
        with host.projects._lock:
            host.projects.read(credential, ref)
            current = host.projects.binding(ref)
        _check(
            all(
                current[field] == binding[field]
                for field in ("project_id", "input_version", "brief_sha256")
            )
            and sha(canonical(current["settings"])) == binding["settings_sha256"],
            "stage-progression-project-differs",
        )
        return current["plan_manifest_sha256"]

    def result(credential, binding, _upstream, _key):
        saved = host.project_stage1_delivery.read(credential, binding["project_ref"])[
            "canonical_package"
        ]
        if saved and saved["status"] == "saved-evidence-validated":
            return saved["manifest_sha256"]
        return None

    def authorized(credential, binding, upstream):
        _check(limits["seconds"] > 0, "stage-progression-budget-unavailable")
        ref = binding["project_ref"]
        pins = issuer.resolve_current(
            credential,
            ref,
            input_version=binding["input_version"],
            brief_sha256=binding["brief_sha256"],
        )
        document = issuer.inspect(
            credential, ref, pins["grant_ref"], pins["grant_sha256"]
        )
        _check(
            document["binding"]["project_id"] == binding["project_id"]
            and document["binding"]["plan_manifest_sha256"] == upstream
            and document["binding"]["settings_sha256"] == binding["settings_sha256"],
            "stage-progression-project-differs",
        )
        _check(
            all(document["budgets"][name] <= limit for name, limit in limits.items()),
            "stage-progression-budget-unavailable",
        )
        _check(dispatch is not None, "stage-progression-runtime-unconnected")
        return pins, document

    def connect(credential, binding, upstream, consent_pin):
        _check(
            _hash(consent_pin) and predecessor(credential, binding) == upstream,
            "stage-progression-predecessor-differs",
        )

    def grant(credential, binding, upstream, _key):
        return authorized(credential, binding, upstream)[0]

    def submit(credential, binding, upstream, key, pins, *, check_deadline):
        # Synchronous callers only; the Wiki route runs ``attempt`` instead.
        current, document = authorized(credential, binding, upstream)
        _check(current == pins, "stage-progression-grant-differs")
        remaining = min(check_deadline(), document["expires_at"] - issuer._now())
        _check(remaining > 0, "stage1-run-grant-expired")
        dispatch(
            credential,
            binding["project_ref"],
            run_id=key,
            deadline=time.monotonic() + remaining,
            max_actions=document["max_actions"],
            run_grants=issuer,
            grant_ref=pins["grant_ref"],
            grant_sha256=pins["grant_sha256"],
        )

    totals = {}

    def paper_total(credential, ref, revision):
        """Known works from the saved ledger; cached per project revision."""
        cached = totals.get(ref)
        if cached is not None and cached[0] == revision:
            return cached[1]
        count = None
        stage1 = getattr(host, "project_stage1", None)
        if stage1 is not None:
            try:
                ledger = stage1.read(credential, ref).get("ledger") or {}
                works = (ledger.get("counts") or {}).get("works")
                count = works if type(works) is int and works >= 0 else None
            except (SessionApiError, OSError, ValueError, KeyError, TypeError):
                count = None
        totals[ref] = (revision, count)
        return count

    def refresh_total(credential, ref):
        with host.projects._lock:
            revision = host.projects._load(host.projects._principal(credential), ref)[
                "revision"
            ]
        paper_total(credential, ref, revision)

    def stop_place(credential, binding, reason, last):
        ref = binding["project_ref"]
        intake = host.projects
        principal = intake._principal(credential)
        place = dict(work_ref=None, operation=None, error_code=None, job_ref=None)
        with intake._lock:
            state = intake._load(principal, ref)
            if reason.startswith("durable-action-"):
                job = next(
                    (
                        row
                        for row in _jobs(host, state, binding)
                        if row["outcome"] not in ("ok", "running")
                        and not (
                            row["lane"] == "source" and row["outcome"] == "known-unsent"
                        )
                    ),
                    None,
                )
                if job is not None:
                    place.update(
                        work_ref=job["work_ref"],
                        job_ref=job["job_ref"],
                        operation="model-operation"
                        if job["lane"] == "model"
                        else "stage1-source-execute",
                    )
                    return place
                # No job: an intake action itself stayed failed/unknown (for
                # example a model execution refused by the project budget).
                row = _failed_receipt(
                    intake, principal, ref, binding, reason[len("durable-action-") :]
                )
                if row is not None:
                    error = row.get("error")
                    place.update(
                        work_ref=_work_of(intake, principal, state, ref, row["key"]),
                        job_ref=row["key"],
                        operation=row.get("kind"),
                        error_code=error
                        if type(error) is str and CODE.fullmatch(error)
                        else None,
                    )
                return place
            if last is not None:
                error = last.get("error_code")
                if error in (None, "intake-operation-failed"):
                    # The generic wrapper hides the recorded reason; use the
                    # failed receipt's own saved code when there is one.
                    error = _receipt_error(intake, principal, ref, last["key"]) or error
                place.update(
                    work_ref=_work_of(intake, principal, state, ref, last["key"]),
                    operation=last.get("kind"),
                    error_code=error,
                    job_ref=last["key"],
                )
        return place

    def attempt(credential, binding, upstream, key, pins, *, run_id, should_stop):
        """One attempt: one-action slices until a real stop, at step boundaries.

        Deadline is the grant's own expiry (as run_requested_stage1). The grant's
        action bound counts every derive under it, so it holds across attempts.
        """
        current, document = authorized(credential, binding, upstream)
        _check(current == pins, "stage-progression-grant-differs")
        ref = binding["project_ref"]
        principal = host.projects._principal(credential)
        refresh_total(credential, ref)
        count, slices, last = 0, 0, None

        def stop(reason, status="held"):
            out = dict(
                reason=reason,
                loop_status=status,
                action_count=count,
                slices=slices,
                **stop_place(credential, binding, reason, last),
            )
            out.pop("job_ref")
            # Same digest the read-only resume check recomputes (P1-1).
            out["state_sha256"] = inspect(credential, binding, key, live=True)[
                "stop_state"
            ](out["work_ref"])
            return out

        while True:
            # The only stop check, before each one-action step: a step in
            # flight is never interrupted. should_stop returns None,
            # "user-stopped" or "host-stopped" (a plain True means host-stopped).
            reason = should_stop()
            if reason:
                return stop(reason if type(reason) is str else "host-stopped")
            with host.projects._lock:
                used = _derives_used(host.projects, principal, ref, pins["grant_ref"])
            if used >= document["max_actions"]:
                return stop("grant-action-limit-exhausted")
            remaining = document["expires_at"] - issuer._now()
            if remaining <= 0:
                return stop("deadline-exhausted")
            result = dispatch(
                credential,
                ref,
                run_id=run_id,
                deadline=time.monotonic() + remaining,
                max_actions=1,
                run_grants=issuer,
                grant_ref=pins["grant_ref"],
                grant_sha256=pins["grant_sha256"],
            )
            _check(type(result) is dict, "stage1-run-result-invalid")
            slices += 1
            done = result.get("action_count")
            count += done if type(done) is int and done >= 0 else 0
            records = result.get("actions") or []
            if records:
                last = records[-1]
                if last.get("kind") == "query":
                    refresh_total(credential, ref)
            if (
                result.get("status") == "held"
                and result.get("reason") == "administrative-limit-exhausted"
            ):
                continue  # One-action slice boundary, not a stop.
            return stop(str(result.get("reason")), str(result.get("status")))

    grant_api = []

    def inspect(credential, binding, key, *, live):
        """Read-only progress and resume blockers; safe to poll, never writes.

        No ledger replay while an attempt runs; when idle, the known-works count
        is read again only after the project revision changed (P2-a).

        The pre-resume outcome check covers model and source jobs only (the
        lanes that spend external quota). Any other intake action left failed
        or unknown is not checked here: the native loop stops at it before
        dispatching its first step (project_stage1_continuation.py, unsafe
        tracked receipt), so the attempt ends with action_count 0 and nothing
        is resent (P2-c).
        """
        if not grant_api:
            from wiki_stage1_run_grant_http import Stage1RunGrantApi

            grant_api.append(
                Stage1RunGrantApi(
                    host, limits=limits, runtime_sha256=issuer.runtime_sha256
                )
            )
        api = grant_api[0]
        ref = binding["project_ref"]
        intake = host.projects
        principal = intake._principal(credential)
        with intake._lock:
            state = intake._load(principal, ref)
            try:
                summary = api._grant_summary(principal, ref, state)
            except (SessionApiError, ValueError, KeyError, TypeError) as error:
                summary = dict(
                    status="invalid", reason=getattr(error, "code", "unreadable")
                )
            jobs = list(_jobs(host, state, binding))
            done = {
                entry["payload"].get("work_id")
                for ref_, entry in (state.get("stage1_saved_registries") or {}).items()
                if ref_.startswith("stage1-reading-registry-")
                and type(entry) is dict
                and type(entry.get("payload")) is dict
                and (entry.get("basis") or {}).get("binding", {}).get("input_version")
                == binding["input_version"]
            }
            # Papers whose model reading finished under this grant (this batch).
            read = {
                job.get("work_ref")
                for job in (
                    (state.get("model_operations") or {}).get("jobs") or {}
                ).values()
                if type(job) is dict
                and job.get("status") in MODEL_DONE
                and job.get("input_version") == binding["input_version"]
                and ((job.get("run_request") or {}).get("run_authority") or {}).get(
                    "grant_ref"
                )
                == summary.get("grant_ref")
            }
            history_used, agent = 0, dict(decisions=0, pending=0, claims=0)
            job_work = {
                key: _job_work(lane, job)
                for lane, store in (
                    ("model", "model_operations"),
                    ("source", "stage1_source_operations"),
                )
                for key, job in ((state.get(store) or {}).get("jobs") or {}).items()
                if type(job) is dict
            }
            receipts = []
            for (raw,) in intake.db.execute(
                "SELECT receipt FROM intake_actions WHERE principal=? AND project=?",
                (principal, ref),
            ).fetchall():
                history_used += 1
                row = json.loads(raw)
                request = row.get("request") or {}
                if (
                    row.get("kind") not in UNTRACKED_STEPS
                    and request.get("input_version") == binding["input_version"]
                ):
                    receipts.append(
                        dict(
                            key=row.get("key"),
                            kind=row.get("kind"),
                            status=row.get("status"),
                            work_ref=job_work.get(row.get("key"))
                            or request.get("work_ref"),
                        )
                    )
                if row.get("kind") not in AGENT_KINDS or row.get("status") != "saved":
                    continue
                request = row.get("request") or {}
                if (
                    row.get("actor_type") != "agent"
                    or request.get("input_version") != binding["input_version"]
                    or (request.get("run_authority") or {}).get("grant_ref")
                    != summary.get("grant_ref")
                ):
                    continue
                agent["pending"] += len(row.get("work_decision_events") or {})
                agent["decisions"] += row.get("decision_event_id") is not None
                agent["claims"] += len(row.get("claim_event_ids") or {})
            try:
                history_max = saved_history_limit(intake, principal, ref)
            except (SessionApiError, ValueError, KeyError, TypeError):
                history_max = None
            step_now = None
            for (raw,) in intake.db.execute(
                "SELECT receipt FROM intake_actions WHERE principal=? AND project=? ORDER BY rowid DESC LIMIT 4",
                (principal, ref),
            ).fetchall():
                row = json.loads(raw)
                request = row.get("request") or {}
                if row.get("kind") in UNTRACKED_STEPS:
                    continue
                if request.get("input_version") == binding["input_version"]:
                    job = next((j for j in jobs if j["job_ref"] == row["key"]), None)
                    step_now = dict(
                        operation=row.get("kind"),
                        key=row["key"],
                        status=row.get("status") if job is None else job["job_status"],
                        work_ref=_work_of(intake, principal, state, ref, row["key"]),
                    )
                break
            revision = state["revision"]
        cached = totals.get(ref)
        total = (
            (None if cached is None else cached[1])
            if live
            else paper_total(credential, ref, revision)
        )
        resources = summary.get("resources") or {}
        reserved = resources.get("reserved") or {}
        declared = resources.get("declared") or {}
        issued, expires = summary.get("issued_at"), summary.get("expires_at")
        now = issuer._now()
        budget = dict(
            actions=dict(
                used=summary.get("actions_used"), max=summary.get("max_actions")
            ),
            **{
                name: dict(used=reserved.get(name), max=declared.get(name))
                for name in ("model_calls", "source_reads", "search_calls", "seconds")
            },
            grant=dict(
                status=summary.get("status"),
                grant_ref=summary.get("grant_ref"),
                issued_at=issued,
                expires_at=expires,
                remaining_seconds=summary.get("remaining_seconds"),
                elapsed_seconds=None if issued is None else max(0, now - issued),
                max_seconds=None if issued is None else expires - issued,
            ),
            history_actions=dict(used=history_used, max=history_max),
        )
        papers = dict(
            done=len(read),
            readings_registered=len(done),
            total_known=total,
            # Saved agent adoptions under this grant and input version only.
            agent_screening_decisions=agent["decisions"],
            agent_pending_decisions=agent["pending"],
            agent_evidence_claims=agent["claims"],
        )
        blocker = None
        unknown = next((j for j in jobs if j["outcome"] == "unknown"), None)
        if summary["status"] != "active":
            blocker = dict(
                code=GRANT_BLOCKERS.get(summary["status"])
                or summary.get("reason")
                or "stage1-run-grant-verification-required"
            )
        elif summary["actions_used"] >= summary["max_actions"]:
            blocker = dict(
                code="stage1-run-grant-actions-exhausted",
                actions_used=summary["actions_used"],
                max_actions=summary["max_actions"],
            )
        elif unknown is not None:
            # Never resent: the job must be reconciled (or retired) first.
            blocker = dict(code="stage1-run-resume-outcome-unknown", **unknown)
        return dict(
            run=dict(
                papers=papers,
                current_step=step_now,
                budget=budget,
                time_estimate=time_estimate(
                    None if total is None else max(0, total - len(done)),
                    summary.get("remaining_seconds"),
                    basis="known-works-minus-registered-readings",
                ),
            ),
            blocker=blocker,
            stop_state=lambda work_ref: stop_fingerprint(
                state, work_ref, receipts, summary
            ),
        )

    return StageStep(
        issuer.runtime_sha256,
        predecessor,
        result,
        connect,
        grant,
        submit,
        attempt=attempt,
        inspect=inspect,
    )


def _expected(handler, length):
    body = _body(handler, length)
    _check(
        type(body) is dict
        and set(body) == {"input_version", "brief_sha256", "confirmed"}
        and type(body["input_version"]) is int
        and body["input_version"] > 0
        and _hash(body["brief_sha256"])
        and body["confirmed"] is True,
        "stage-progression-explicit-intent-required",
        400,
    )
    return body["input_version"], body["brief_sha256"]


def _stop_expected(handler, length):
    """The stop request: exactly the advance fields plus the attempt's run_id.

    Any other field (an agent's run_authority, actor_type, ...) is refused: the
    stop is a human page route, never part of an agent or native action set.
    """
    body = _body(handler, length)
    _check(
        type(body) is dict
        and set(body) == {"input_version", "brief_sha256", "confirmed", "run_id"}
        and type(body["input_version"]) is int
        and body["input_version"] > 0
        and _hash(body["brief_sha256"])
        and body["confirmed"] is True
        and type(body["run_id"]) is str
        and RUN_ID.fullmatch(body["run_id"]) is not None,
        "stage-progression-explicit-intent-required",
        400,
    )
    return (body["input_version"], body["brief_sha256"]), body["run_id"]


def _body(handler, length):
    _check(
        handler.headers.get("Content-Type", "").lower() == "application/json",
        "json-content-type-required",
        415,
    )
    _check(0 < length <= 1024, "stage-progression-body-bound-exceeded", 413)
    raw = handler.rfile.read(length)
    _check(len(raw) == length, "partial-body", 400)
    try:
        body = _decode(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise SessionApiError("invalid-json", 400) from None
    return body


def run_grant_issuer(host, runtime_sha256):
    """Return (issuer, trusted). Trusted means the Host's own run-capable issuer."""
    issuer = getattr(host.project_models, "run_grants", None)
    if issuer is None:
        # A local Host can observe existing grants while runtime lanes are offline.
        return (
            ProjectStage1RunGrantService(host.projects, runtime_sha256=runtime_sha256),
            False,
        )
    if (
        type(issuer) is ProjectStage1RunGrantService
        and issuer.intake is host.projects
        and issuer.runtime_sha256 == runtime_sha256
    ):
        return issuer, True
    raise ValueError("trusted Stage 1 run issuer binding differs")


def install_project_progression(
    host, *, read_consent, limits, runtime_sha256, dispatch=None
):
    issuer, trusted = run_grant_issuer(host, runtime_sha256)
    if trusted and dispatch is None:
        dispatch = host.continue_stage1
    step = _stage1_step(host, issuer, limits, dispatch)
    service = WikiProjectProgression(
        host, read_consent=read_consent, steps={"stage1": step}
    )
    # Read-only summaries (consent coverage) use this same checked service.
    host.wiki_project_progression = service
    inherited = host.RequestHandlerClass

    class ProgressionHandler(inherited):
        def do_GET(self):
            match = ROUTE.fullmatch(self.path)
            if match and match[2]:
                return self._reply(405, {"error": "method-rejected"})
            return self._progression("GET", match[1]) if match else super().do_GET()

        def do_POST(self):
            match = ROUTE.fullmatch(self.path)
            if not match:
                return super().do_POST()
            return self._progression("POST", match[1], stop=bool(match[2]))

        def _progression(self, method, ref, stop=False):
            try:
                credential, length = self._headers(method)
                _check(
                    self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin"),
                    "cross-site-rejected",
                    403,
                )
                _check(
                    host.authenticate(credential) is not None,
                    "credential-rejected",
                    401,
                )
                if method == "GET":
                    _check(not length, "invalid-project-read", 400)
                    result = service.read(credential, ref)
                elif stop:
                    # Never waits for the intake lock (memory only).
                    version, run_id = _stop_expected(self, length)
                    result = service.stop(
                        credential, ref, expected=version, run_id=run_id
                    )
                else:
                    result = service.advance(
                        credential,
                        ref,
                        expected=_expected(self, length),
                        check_deadline=self._remaining,
                    )
                self._remaining()
                return self._reply(200, result)
            except SessionApiError as error:
                body = {"error": error.code}
                body.update(getattr(error, "extra", {}))
                return self._reply(error.status, body)
            except (OSError, TimeoutError):
                self.close_connection = True
            except (ValueError, TypeError, KeyError):
                return self._reply(
                    409, {"error": "stage-progression-verification-required"}
                )

    host.RequestHandlerClass = ProgressionHandler
    host.daemon_threads = False
    host.block_on_close = True
    closing = host.server_close

    def server_close():
        # Background attempts stop at their next step boundary (bounded wait),
        # before the Host closes its own services.
        try:
            host.progression_shutdown = service.close()
        finally:
            closing()

    host.server_close = server_close
