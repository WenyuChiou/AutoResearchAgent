"""Replay references and derived records. This does not judge scientific truth."""

from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path

from .bindings import claim_binding, completion_binding, import_binding

from .contracts import check_manifest, check_payload, check_record
from .identity import candidate_revision, work_key
from .journal import (
    Journal,
    LedgerError,
    canonical,
    contained,
    decode,
    digest,
    is_state_event,
)
from .handoff import validate_outputs
from .readiness import readiness
from .coverage_view import render
from .semantics import SUCCESS, claim_check, completion_count, query_fields
from .verification import comparison
from .sources import SourceReads
from stage1_coverage.rounds import CoverageReplay
from stage1_coverage.policy import evaluate
from stage1_retrieval import runtime_identity, verification_clock


COUNT_NAMES = (
    "queries",
    "backend_attempts",
    "backend_failures",
    "success_empty",
    "discoveries",
    "works",
    "candidate_revisions",
    "decisions",
    "claims",
)
META = {"schema_version", "event_id", "created_at"}


def require(condition, reason):
    if not condition:
        raise LedgerError(reason)


def validate_run(root, *, verify_runtime=True, runtime_verified_pin=None):
    """Replay the ledger; only explicit artifact replay omits host runtime checks.

    The default remains the strict validation used by gates, checkpoints,
    exports, launch, and resume. ``verify_runtime=False`` can inspect saved
    evidence on a second host but cannot attest the original executable.

    ``runtime_verified_pin`` is only for a caller that, earlier in the SAME
    verification call, already passed this exact pin to ``verify_identity``
    (``planned_query_contract.inspect_registration`` does, for the same
    ``run_manifest.json``). The runtime tree is then not hashed a second time
    in that one call, but only when the manifest this replay reads carries a
    pin with the same canonical bytes; any other pin is verified here as
    before. Never pass a pin verified by an earlier call: nothing is cached.
    """
    journal = Journal(root)
    counts = dict.fromkeys(COUNT_NAMES, 0)
    starts, finishes, queries, stored, works, decisions = {}, {}, {}, {}, {}, {}
    seen, expected_discoveries, material = set(), set(), []
    failed_extractions = set()
    comparisons = {}
    imports = {}
    claims = {}
    sources = SourceReads()
    errors, pending = [], []
    state_sha256 = None
    coverage_report = None

    def state_hash():
        return digest(canonical({"manifest": manifest, "events": material}))

    def pending_ids():
        values = [i for i in starts if i not in finishes and i not in queries]
        values += [i for i in sources.starts if i not in sources.finishes]
        return sorted(values, key=lambda value: int(value[1:]))

    def read_ref(ref):
        require(
            stored.get(ref["artifact_id"]) == ref,
            f"unregistered-or-altered-artifact: {ref['path']}",
        )
        return journal.read_ref(ref)

    try:
        manifest = journal.manifest
        check_manifest(manifest)
        if manifest["mode"] == "research-hub-cli" and verify_runtime:
            from stage1_retrieval.runtime_identity import verify_identity

            pin = manifest["research_hub_pin"]
            if runtime_verified_pin is None or canonical(pin) != canonical(
                runtime_verified_pin
            ):
                verify_identity(pin)
        coverage = CoverageReplay(manifest, read_ref)
        events = journal.reconcile(repair=False)
        contained(journal.root, "coverage_and_stop.md").read_bytes()
        for row in events:
            p = row["payload"]
            check_payload(p)
            kind, event_id = p["kind"], p["event_id"]
            if kind == "ActionStarted":
                if p["operation"] == "backend":
                    parent = starts.get(p["parent_id"])
                    require(
                        parent
                        and parent["operation"] == "search"
                        and p["parent_id"] not in queries
                        and p["backend"],
                        "invalid-backend-parent",
                    )
                    counts["backend_attempts"] += 1
                else:
                    require(
                        p["parent_id"] is None and p["backend"] is None,
                        "search-has-backend-parent",
                    )
                starts[event_id] = p
            elif kind == "SourceImportStarted":
                import_binding(p, works)
                imports[event_id] = p
            elif kind == "ArtifactStored":
                ref = p["ref"]
                require(
                    ref["artifact_id"] not in stored, "duplicate-artifact-registration"
                )
                require(
                    ref["artifact_type"]
                    in {
                        "raw-output",
                        "validator-report",
                        "coverage-input",
                        "checkpoint-output",
                    },
                    "unknown-artifact-type",
                )
                require(
                    datetime.fromisoformat(ref["created_at"].replace("Z", "+00:00"))
                    <= datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")),
                    "artifact-time-order",
                )
                if ref["artifact_type"] == "raw-output":
                    require(
                        ref["producer"] in starts
                        or ref["producer"] in imports
                        or ref["producer"] in sources.starts,
                        "missing-artifact-producer",
                    )
                else:
                    require(
                        ref["producer"]
                        == (
                            "stage1-plan"
                            if ref["artifact_type"] == "coverage-input"
                            else "stage1-checkpoint"
                            if ref["artifact_type"] == "checkpoint-output"
                            else "stage1-validator"
                        ),
                        "unknown-validator-producer",
                    )
                require(
                    ref["path"] == f"raw/{ref['sha256']}.bin",
                    "artifact-content-address",
                )
                require(
                    ref["artifact_id"]
                    in {
                        "artifact-" + ref["sha256"],
                        "artifact-" + ref["sha256"] + "-" + ref["producer"],
                    },
                    "artifact-identity",
                )
                require(
                    0 <= p["bytes"] <= manifest["max_artifact_bytes"],
                    "artifact-size-limit",
                )
                data = journal.read_ref(ref)
                require(len(data) == p["bytes"], "artifact-byte-count")
                stored[ref["artifact_id"]] = ref
            elif kind == "ActionFinished":
                attempt = starts.get(p["attempt_id"])
                require(
                    attempt
                    and attempt["operation"] == "backend"
                    and p["attempt_id"] not in finishes,
                    "invalid-attempt-completion",
                )
                for ref in (p["stdout"], p["stderr"]):
                    read_ref(ref)
                completion_binding(p)
                require(
                    completion_count(p, read_ref) == p["result_count"],
                    "completion-count-mismatch",
                )
                if manifest["mode"] == "research-hub-cli" or "execution_ref" in p:
                    from stage1_retrieval.receipt import validate_execution
                    from stage1_retrieval.totals import execution_total

                    receipt = validate_execution(manifest, attempt, p, read_ref)
                    require(
                        attempt["arguments"]["input"]
                        == starts[attempt["parent_id"]]["arguments"],
                        "execution-query-mismatch",
                    )
                    # Older ledgers have no recorded total; it stays unknown.
                    require(
                        "provider_total" not in p
                        or p["provider_total"]
                        == execution_total(attempt, receipt, read_ref),
                        "provider-total-mismatch",
                    )
                else:
                    # A total is only ever derived from saved provider evidence.
                    require(
                        "provider_total" not in p, "provider-total-without-execution"
                    )
                finishes[p["attempt_id"]] = p
                if p["outcome"] not in SUCCESS:
                    counts["backend_failures"] += 1
                if p["outcome"] == "success_empty":
                    counts["success_empty"] += 1
            elif kind == "QueryEvent":
                query = starts.get(p["query_id"])
                require(
                    query
                    and query["operation"] == "search"
                    and p["query_id"] not in queries,
                    "invalid-query-completion",
                )
                children = [
                    s for s in starts.values() if s["parent_id"] == p["query_id"]
                ]
                require(
                    children and all(c["event_id"] in finishes for c in children),
                    "query-has-unfinished-backends",
                )
                child_ids = {c["event_id"] for c in children}
                completed = [
                    f for f in finishes.values() if f["attempt_id"] in child_ids
                ]
                expected = dict(
                    kind="QueryEvent", **query_fields(query, children, completed)
                )
                require(
                    {k: v for k, v in p.items() if k not in META} == expected,
                    "query-replay-mismatch",
                )
                for completion in completed:
                    expected_discoveries.update(
                        f"{completion['event_id']}:{index}"
                        for index in range(completion["result_count"])
                    )
                queries[p["query_id"]] = p
                counts["queries"] += 1
            elif kind == "ExtractionFailure":
                discovery_id = f"{p['completion_id']}:{p['record_index']}"
                require(
                    discovery_id in expected_discoveries
                    and discovery_id not in seen
                    and discovery_id not in failed_extractions,
                    "invalid-extraction-failure",
                )
                completion = next(
                    (
                        f
                        for f in finishes.values()
                        if f["event_id"] == p["completion_id"]
                    ),
                    None,
                )
                require(
                    completion and p["source_ref"] == completion["records"],
                    "extraction-failure-source",
                )
                record = decode(read_ref(p["source_ref"]), p["source_ref"]["path"])[
                    p["record_index"]
                ]
                actual_error = None
                try:
                    check_record(record)
                    work_key(record)
                except LedgerError as error:
                    actual_error = str(error)
                require(
                    actual_error == p["error"], "extraction-failure-replay-mismatch"
                )
                failed_extractions.add(discovery_id)
            elif kind == "CandidateRevision":
                discovery = p["discoveries"][-1]
                require(
                    discovery["discovery_id"] not in seen
                    and discovery["discovery_id"] in expected_discoveries,
                    "duplicate-or-unknown-discovery",
                )
                completion = finishes.get(discovery["attempt_id"])
                query = queries.get(discovery["query_id"])
                require(
                    completion
                    and query
                    and completion["event_id"] in query["completion_ids"],
                    "discovery-query-mismatch",
                )
                records = decode(
                    read_ref(completion["records"]), completion["records"]["path"]
                )
                require(discovery["record_index"] < len(records), "discovery-index")
                record = records[discovery["record_index"]]
                check_record(record)
                expected = candidate_revision(
                    works.get(p["work_id"]),
                    record=record,
                    completion=completion,
                    query_id=discovery["query_id"],
                    index=discovery["record_index"],
                )
                require(
                    {k: v for k, v in p.items() if k not in META} == expected,
                    "candidate-replay-mismatch",
                )
                seen.add(discovery["discovery_id"])
                works[p["work_id"]] = p
                counts["candidate_revisions"] += 1
            elif kind == "DecisionEvent":
                require(p["subject_id"] in works, "decision-unknown-work")
                require(
                    p["run_id"] == manifest["research_run"]["run_id"]
                    and p["stage_run_id"] == "stage1"
                    and p["sequence"] == row["sequence"],
                    "decision-run-sequence",
                )
                prior = decisions.get(p["subject_id"])
                require(
                    p["prior_decision"] == (prior["new_decision"] if prior else None)
                    and p["reverses_event_id"]
                    == (prior["event_id"] if prior else None),
                    "decision-history-mismatch",
                )
                for ref in p["evidence_refs"]:
                    read_ref(ref)
                if p["actor_type"] == "human":
                    require(
                        p["authorization"]["state_sha256"] == state_hash(),
                        "stale-human-authorization",
                    )
                decisions[p["subject_id"]] = p
                counts["decisions"] += 1
            elif kind == "ClaimEvidence":
                from .claim_structure import check_structure

                check_structure(p, claims)
                work = works.get(p["work_id"])
                require(
                    work and p["version_id"] in work["version_ids"],
                    "claim-unknown-version",
                )
                claim_check(p, read_ref)
                claim_binding(p, works, imports | sources.starts, sources.finishes)
                claims[event_id] = p
                counts["claims"] += 1
            elif kind == "IdentityComparison":
                expected = comparison(
                    works,
                    starts,
                    comparisons,
                    read_ref,
                    target_work_id=p["target_work_id"],
                    target_discovery_id=p["target_discovery_id"],
                    reference_discovery_id=p["reference_discovery_id"],
                    resolver_ref=p["resolver_ref"],
                    assessor=p["assessor"],
                )
                require(
                    {k: v for k, v in p.items() if k not in META} == expected,
                    "identity-comparison-replay-mismatch",
                )
                comparisons[(p["target_work_id"], p["target_version_id"])] = p
            elif kind == "Checkpoint":
                result = p["stage_result"]
                require(
                    result["stage_run_id"] == "stage1",
                    "checkpoint-stage-or-outputs",
                )
                report = decode(
                    read_ref(result["validator_report"]), "validator report"
                )
                require(
                    p["state_sha256"] == state_hash() == report["state_sha256"],
                    "checkpoint-state-mismatch",
                )
                current_counts = dict(counts, works=len(works), discoveries=len(seen))
                require(
                    report["counts"] == current_counts == result["metrics"],
                    "checkpoint-count-mismatch",
                )
                require(
                    report["pending_actions"] == pending_ids(),
                    "checkpoint-pending-mismatch",
                )
                require(
                    report["missing_discoveries"]
                    == sorted(expected_discoveries - seen),
                    "checkpoint-extraction-mismatch",
                )
                require(
                    report["valid"] is True and report["errors"] == [],
                    "checkpoint-invalid-report",
                )
                require(
                    report["schema_version"] == "1.0.0"
                    and report["scientific_truth"] == "not-evaluated",
                    "checkpoint-report-contract",
                )
                require(
                    report.get("coverage") == evaluate(coverage),
                    "checkpoint-coverage-mismatch",
                )
                require(
                    report.get("source_reads") == sources.report(),
                    "checkpoint-source-read-mismatch",
                )
                gate, action = readiness(report)
                require(
                    result["gate"] == gate and result["next_allowed_action"] == action,
                    "checkpoint-gate-mismatch",
                )
                require(
                    result["status"]
                    == (
                        "completed"
                        if action == "stop-sufficient"
                        else "human-review"
                        if action == "human-review"
                        else "running"
                    ),
                    "checkpoint-status-mismatch",
                )
                validate_outputs(manifest, state_hash(), material, result, read_ref)
            sources.observe(p, works, read_ref)
            coverage.observe(p)
            if is_state_event(p):
                material.append(p)
        counts.update(works=len(works), discoveries=len(seen))
        expected_view = render(manifest, [e["payload"] for e in events], read_ref)
        require(
            contained(journal.root, "coverage_and_stop.md").read_text(encoding="utf-8")
            == expected_view,
            "coverage-view-mismatch: use recover to rebuild derived view",
        )
        pending = pending_ids()
        state_sha256 = state_hash()
        coverage_report = evaluate(coverage)
    except (LedgerError, OSError, KeyError, TypeError, IndexError, ValueError) as error:
        errors.append(str(error))
        # Partial replay counts are not complete run denominators.
        counts = dict.fromkeys(COUNT_NAMES)
    report = dict(
        schema_version="1.0.0",
        valid=not errors,
        errors=errors,
        counts=counts,
        pending_actions=pending,
        missing_discoveries=sorted(expected_discoveries - seen),
        state_sha256=state_sha256,
        scientific_truth="not-evaluated",
    )
    if coverage_report is not None:
        report["coverage"] = coverage_report
    if sources.starts:
        report["source_reads"] = sources.report() if not errors else None
    return report


REPLAY_STORE = "stage1-ledger-replay"


def _replay_evidence(root, verify_runtime):
    """Change evidence for everything ``validate_run`` reads under ``root``.

    Replay reads only files inside the ledger root (manifest, stage_events.jsonl,
    record streams, artifacts, coverage view); the runtime pin it may verify is
    embedded in the manifest, whose bytes are hashed here, as are the bytes of
    ``stage_events.jsonl`` (the event log), so a same-size rewrite that restores
    its mtime still changes the key. Every other file contributes its relative
    path, size and mtime, which catches an append, rewrite, addition or removal
    under normal writes but not a deliberate same-size rewrite with a restored
    mtime. Runtime tree bytes outside the ledger are not re-read.
    Returns (key, file count); key is None if the evidence is unreadable.
    """
    root = Path(root).resolve()
    files = []
    try:
        for base, directories, names in os.walk(root):
            directories.sort()
            for name in sorted(names):
                info = os.lstat(os.path.join(base, name))
                relative = Path(base, name).relative_to(root).as_posix()
                files.append((relative, info.st_size, info.st_mtime_ns))
        manifest = digest((root / "run_manifest.json").read_bytes())
        events = digest((root / "stage_events.jsonl").read_bytes())
    except OSError:
        return None, len(files)
    key = (str(root), bool(verify_runtime), manifest, events, tuple(files))
    return key, len(files)


def validate_run_scoped(root, *, verify_runtime=True, runtime_verified_pin=None):
    """``validate_run`` that replays one unchanged ledger once per READ request.

    ``runtime_verified_pin`` is passed through to ``validate_run``; see there.
    It never selects or keys a cached report. Inside a read request a valid
    report produced with it can still be stored in that request's store and
    reused by a later caller of the same request, as any report can; the read
    scope reuses runtime identity within the request anyway.

    The replay is always marked as local verification when a meter is active
    (deterministic local computation: no callbacks, subprocess, network or
    durable write), so it never counts against a request deadline. Its budget
    is sized by file count, although its time also grows with the event count.

    Reuse additionally needs the read-only request scope
    (``runtime_identity.request_scope``, opened only around a GET). Writes and
    workers therefore replay in full every time, including the runtime
    verification that must run again right before a write. A cached report is
    reused only when the ledger's change evidence still equals the evidence
    taken before and after the replay that produced it, and only valid reports
    are kept. Callers get a deep copy. Computing the key walks and lstat's every
    file and hashes the manifest and event log: about 3-4 ms for 8-25 files
    (2.5-8 MB), but 96-116 ms for an 814-file ledger (mostly the lstat calls).
    """
    options = dict(verify_runtime=verify_runtime)
    if runtime_verified_pin is not None:
        options["runtime_verified_pin"] = runtime_verified_pin
    if not runtime_identity.in_read_scope():
        files = sum(len(names) for _, _, names in os.walk(root))
        with verification_clock.local_verification(files):
            return validate_run(root, **options)
    store = verification_clock.scope_store(REPLAY_STORE)
    if store is None:
        return validate_run(root, **options)
    key, files = _replay_evidence(root, verify_runtime)
    if key is not None and key in store:
        return deepcopy(store[key])
    with verification_clock.local_verification(files):
        report = validate_run(root, **options)
    if (
        key is not None
        and report.get("valid") is True
        and _replay_evidence(root, verify_runtime)[0] == key
    ):
        store[key] = deepcopy(report)
    return report


def replay_artifacts(root):
    """Read-only content replay, with no claim about the original host runtime."""
    report = validate_run(root, verify_runtime=False)
    return dict(
        kind="Stage1SavedArtifactReplay",
        schema_version="1.0.0",
        scope="saved-artifacts-only",
        artifact_valid=report["valid"],
        errors=report["errors"],
        counts=report["counts"],
        state_sha256=report["state_sha256"],
        runtime_attestation="not-rechecked",
        scientific_truth="not-evaluated",
    )
