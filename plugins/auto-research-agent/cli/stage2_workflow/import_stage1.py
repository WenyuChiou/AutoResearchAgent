"""Build a source-bound Stage 2 seed from accepted Stage 1 artifacts."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil

from stage1_brief.brief import validate_brief
from stage1_deliverable import package as deliverable_package
from stage1_deliverable import sources as deliverable_sources
from stage1_deliverable.common import (
    DeliverableError,
    private_output,
    read_json,
    reject_links,
    safe_path,
)
from stage1_ledger.contracts import check as check_stage1_contract
from stage1_ledger.handoff import DIMENSIONS
from stage1_ledger.journal import LedgerError
from stage2_common import (
    Stage2Error,
    canonical_hash,
    stage1_projection_hash,
    validate_packet,
)


def _canonical_bytes(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _read_bound_json(path, expected_sha256, label):
    path = Path(path).resolve()
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise Stage2Error(f"{label}-read-failed: {error}") from error
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected_sha256:
        raise Stage2Error(f"{label}-sha256-mismatch")

    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise Stage2Error(f"{label}-duplicate-json-key: {key}")
            value[key] = item
        return value

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeDecodeError, ValueError) as error:
        raise Stage2Error(f"{label}-invalid-json: {error}") from error
    return value


def _metadata_snapshot(paper, source, result):
    value = {
        "kind": "Stage1MetadataSnapshot",
        "work_id": paper["work_id"],
        "version_id": paper["version_id"],
        "source_id": source["source_id"],
        "title": paper["title"],
        "authors": paper["authors"],
        "year": paper["year"],
        "venue": paper["venue"],
        "doi": paper["doi"],
        "url": paper["url"],
        "access_note": source["access_note"],
        "access_status": result["status"],
        "evidence_level": "metadata",
    }
    return _canonical_bytes(value) + b"\n"


def _source_bytes(root, source, paper, *, host_replay=None):
    archive = safe_path(root, "sources/" + source["source_id"])
    if host_replay is None:
        result, mapping, replay = deliverable_sources.validate_archive(archive)
        deliverable_sources.validate_observation(archive, result, mapping, replay)
    else:
        result, mapping, replay = host_replay.source(archive, source)
        deliverable_sources.validate_observation(
            archive, result, mapping, replay, saved_observation=replay
        )
    extracted = result.get("extracted_text_path")
    if result["status"] == "available" and extracted:
        relative = mapping.get(extracted)
        if relative is None:
            raise Stage2Error(
                f"stage1-source-extracted-text-unmapped: {source['source_id']}"
            )
        raw = safe_path(archive, relative).read_bytes()
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise Stage2Error(
                f"stage1-source-text-not-utf8: {source['source_id']}"
            ) from error
        return raw, result
    metadata_result = copy.deepcopy(result)
    metadata_result["evidence_level"] = "metadata"
    return _metadata_snapshot(paper, source, result), metadata_result


def _literature_projection(records, included):
    # Legacy "human-reviewed" labels are replaced by the recorded actor.
    from stage2_common.core_source import stage2_literature

    return stage2_literature(records, included)


def _comparison_text(handoff):
    return _comparison_for_papers(handoff["papers"])


def _comparison_for_papers(papers):
    titles = "; ".join(paper["title"] for paper in papers)
    dimensions = ", ".join(DIMENSIONS)
    return (
        f"Stage 1 supplied {len(papers)} included works ({titles}) for "
        f"comparison across: {dimensions}. Stage 2 has not yet compared these works, "
        "generated research directions, or selected a direction."
    )


def _unresolved(records, unavailable, included):
    rows = [
        (
            f"Coverage need {row['need_id']}: {row['unresolved']} "
            f"(Stage 1 decision={row['stop_decision']}; reason={row['reason']})"
        )
        for row in records["coverage"]
    ]
    rows.extend(
        f"Source {source_id} remained {status}; Stage 2 only receives metadata."
        for source_id, status in sorted(unavailable.items())
    )
    rows.extend(
        (
            f"Claim {claim['claim_id']} for {claim['work_id']} "
            f"version {claim['version_id']} remains {claim['relation']}: "
            f"{claim['text']} (source={claim['source_id']}; "
            f"evidence={claim['evidence_level']}; locator={claim['locator']}). "
            "Verify the unresolved assertion before using it as a confirmed premise."
        )
        for claim in records["claims"]
        if claim["work_id"] in included
        and (
            claim["relation"] in {"unverified", "partial", "contradicts"}
            or records["schema_version"] in {"1.1.0", "1.2.0"}
            and claim["relation"] in {"pending", "unclear", "unverifiable", "context"}
        )
    )
    from stage2_common.core_source import stage2_literature

    for paper in stage2_literature(records, included):
        provenance = paper.get("review_provenance")
        if provenance is None or provenance["screening_review"] in {
            "human",
            "agent-human-confirmed",
            "agent-human-overridden",
        }:
            continue
        counts = provenance["claim_verifier_counts"]
        note = (
            "not reviewed by a human"
            if provenance["screening_review"] == "agent-unreviewed"
            else "screening actor unrecorded"
        )
        rows.append(
            f"Paper {paper['work_id']}: the current screening decision "
            f"{provenance['screening_decision_event_id']} is "
            f"{paper.get('reading_status', provenance['screening_review'])} ({note});"
            " its evidence claims were verified by "
            f"agent={counts['agent']}, human={counts['human']}, "
            f"unrecorded={counts['unrecorded']}. Confirm or override the "
            "screening in Stage 1 before treating it as a human judgment."
        )
    return rows


def _project_stage1(deliverable_root, output, records, included, *, host_replay=None):
    """Copy the selected immutable Stage 1 projection into a Stage 2 seed."""

    papers = {row["work_id"]: row for row in records["papers"]}
    sources_dir = output / "sources"
    sources_dir.mkdir()
    stage2_sources = []
    unavailable = {}
    source_by_id = {row["source_id"]: row for row in records["sources"]}
    for work_id in sorted(included):
        paper = papers[work_id]
        for source_id in paper["source_ids"]:
            source = source_by_id[source_id]
            raw, result = _source_bytes(
                deliverable_root,
                source,
                paper,
                **({"host_replay": host_replay} if host_replay is not None else {}),
            )
            relative = f"sources/{source_id}.txt"
            (output / relative).write_bytes(raw)
            stage2_sources.append(
                {
                    "origin": "stage1",
                    "source_id": source_id,
                    "work_id": work_id,
                    "version_id": paper["version_id"],
                    "path": relative,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "evidence_level": result["evidence_level"],
                    "access_status": result["status"],
                    "retrieved_at": result["retrieved_at"],
                    "source_url": result["source_url"] or None,
                    "final_url": result["final_url"] or None,
                    "access_note": source["access_note"],
                }
            )
            if result["status"] != "available":
                unavailable[source_id] = result["status"]

    literature = _literature_projection(records, included)
    evidence = [
        {
            "origin": "stage1",
            "evidence_id": row["claim_id"],
            "source_id": row["source_id"],
            "work_id": row["work_id"],
            "version_id": row["version_id"],
            "claim_text": row["text"],
            "relation": row["relation"],
            "evidence_level": row["evidence_level"],
            "locator": row["locator"],
            "quote": row["quote"],
        }
        for row in records["claims"]
        if row["work_id"] in included
    ]
    if records["schema_version"] in {"1.1.0", "1.2.0"}:
        from stage2_common.core_source import project_claim

        evidence = [
            project_claim(row)
            for row in records["claims"]
            if row["work_id"] in included
        ]
    return literature, stage2_sources, evidence, unavailable


def _revalidate_deliverable(
    deliverable_root, deliverable_manifest_sha256, manifest, *, host_replay=None
):
    """Reject a deliverable that changed while source bytes were projected."""

    deliverable_package.validate(
        deliverable_root,
        deliverable_manifest_sha256,
        **({"host_replay": host_replay} if host_replay is not None else {}),
    )
    final_manifest = _read_bound_json(
        deliverable_root / "provenance_manifest.json",
        deliverable_manifest_sha256,
        "stage1-deliverable-manifest",
    )
    if final_manifest != manifest:
        raise Stage2Error("stage1-deliverable-changed-during-import")


def verify_stage1_handoff(
    handoff,
    manifest_sha256,
    brief_sha256,
    *,
    saved_source_root=None,
    saved_source_acceptance_sha256=None,
    host_replay_receipt=None,
    trusted_host_replay_sha256=None,
    historical_exporter_root=None,
    replayer_exporter_root=None,
    verified_host_replay=None,
):
    """Replay admission from host-owned trust inputs, without writing or approving."""
    replay_args = (
        host_replay_receipt,
        trusted_host_replay_sha256,
        historical_exporter_root,
        replayer_exporter_root,
    )
    if any(value is not None for value in replay_args) and not all(
        value is not None for value in replay_args
    ):
        raise Stage2Error("all-host-replay-inputs-required")
    if not isinstance(handoff, dict) or handoff.get("schema_version") != "2.0.0":
        if (
            saved_source_root is not None
            or saved_source_acceptance_sha256 is not None
            or any(value is not None for value in replay_args)
            or verified_host_replay is not None
        ):
            raise Stage2Error("saved-source-arguments-require-handoff-v2")
        check_stage1_contract(handoff, "Stage1Handoff")
        return None, None
    if saved_source_root is None or saved_source_acceptance_sha256 is None:
        raise Stage2Error("saved-source-handoff-needs-external-Core-acceptance")
    from research_workspace.saved_admission import (
        check_handoff,
        inspect_saved_admission,
    )
    from research_workspace.saved_admission_evidence import read_bound_json

    check_handoff(handoff)
    from research_workspace.host_replay import resolve_host_replay

    host_replay = resolve_host_replay(
        saved_source_root,
        handoff["snapshot_ref"],
        host_replay_receipt=host_replay_receipt,
        trusted_host_replay_sha256=trusted_host_replay_sha256,
        historical_exporter_root=historical_exporter_root,
        replayer_exporter_root=replayer_exporter_root,
        verified_host_replay=verified_host_replay,
    )
    replay = inspect_saved_admission(
        saved_source_root,
        handoff["snapshot_ref"],
        acceptance_ref=handoff["acceptance_ref"],
        trusted_acceptance_sha256=saved_source_acceptance_sha256,
        **({"verified_host_replay": host_replay} if host_replay is not None else {}),
    )
    if (
        replay != handoff
        or type(replay["input_version"]) is not type(handoff["input_version"])
        or handoff["deliverable_manifest_sha256"] != manifest_sha256
    ):
        raise Stage2Error("saved-source-handoff-replay-mismatch")
    if brief_sha256 != handoff["brief_sha256"]:
        raise Stage2Error("saved-source-handoff-brief-bytes-mismatch")
    return read_bound_json(saved_source_root, handoff["snapshot_ref"]), host_replay


def build_stage2_seed(
    deliverable_dir,
    deliverable_manifest_sha256,
    handoff_path,
    handoff_sha256,
    brief_path,
    resources_path,
    output_dir,
    *,
    saved_source_root=None,
    saved_source_acceptance_sha256=None,
    host_replay_receipt=None,
    trusted_host_replay_sha256=None,
    historical_exporter_root=None,
    replayer_exporter_root=None,
    verified_host_replay=None,
    allow_current_core=False,
):
    """Validate Stage 1, then create an unstarted Stage 2 v2 packet."""

    deliverable_root = Path(deliverable_dir).resolve()
    output = Path(output_dir).absolute()
    owned_output = False
    try:
        output = private_output(output)
        if output.exists():
            raise Stage2Error(f"stage1-stage2-output-exists: {output}")
        handoff = None
        host_replay = None
        if any(
            value is not None
            for value in (
                host_replay_receipt,
                trusted_host_replay_sha256,
                historical_exporter_root,
                replayer_exporter_root,
                verified_host_replay,
            )
        ):
            handoff = _read_bound_json(handoff_path, handoff_sha256, "stage1-handoff")
            if (
                not isinstance(handoff, dict)
                or handoff.get("schema_version") != "2.0.0"
            ):
                raise Stage2Error(
                    "host-replay-arguments-require-saved-source-handoff-v2"
                )
            if saved_source_root is None or saved_source_acceptance_sha256 is None:
                raise Stage2Error("saved-source-handoff-needs-external-Core-acceptance")
            from research_workspace.host_replay import resolve_host_replay
            from research_workspace.saved_admission import check_handoff

            check_handoff(handoff)
            host_replay = resolve_host_replay(
                saved_source_root,
                handoff["snapshot_ref"],
                host_replay_receipt=host_replay_receipt,
                trusted_host_replay_sha256=trusted_host_replay_sha256,
                historical_exporter_root=historical_exporter_root,
                replayer_exporter_root=replayer_exporter_root,
                verified_host_replay=verified_host_replay,
            )
        replay_args = {"host_replay": host_replay} if host_replay is not None else {}
        deliverable_package.validate(
            deliverable_root, deliverable_manifest_sha256, **replay_args
        )
        manifest = _read_bound_json(
            deliverable_root / "provenance_manifest.json",
            deliverable_manifest_sha256,
            "stage1-deliverable-manifest",
        )
        records = manifest["canonical_records"]
        current_core = records["schema_version"] in {"1.1.0", "1.2.0"}
        if records["schema_version"] != "1.0.0" and not (
            allow_current_core is True and current_core
        ):
            raise Stage2Error(
                "stage2-canonical-records-consumer-unconnected: "
                + records["schema_version"]
            )
        if handoff is None:
            handoff = _read_bound_json(handoff_path, handoff_sha256, "stage1-handoff")
        if current_core and handoff.get("schema_version") != "1.0.0":
            raise Stage2Error("stage2-current-core-requires-native-handoff")
        saved_snapshot, resolved_replay = verify_stage1_handoff(
            handoff,
            deliverable_manifest_sha256,
            hashlib.sha256(Path(brief_path).read_bytes()).hexdigest(),
            saved_source_root=saved_source_root,
            saved_source_acceptance_sha256=saved_source_acceptance_sha256,
            verified_host_replay=host_replay,
        )
        if resolved_replay is not host_replay:
            raise Stage2Error("saved-source-host-context-differs")
        if not handoff["eligible_for_stage2"]:
            raise Stage2Error("stage1-handoff-not-eligible-for-stage2")
        if handoff["stage2"] != {
            "status": "not-started",
            "execution_authorized": False,
        }:
            raise Stage2Error("stage1-handoff-stage2-boundary-invalid")
        brief = read_json(Path(brief_path).resolve())
        validate_brief(brief, require_confirmed=True)
        resources = Path(resources_path).resolve().read_text(encoding="utf-8").strip()
        if not resources:
            raise Stage2Error("stage1-stage2-resources-empty")

        papers = {row["work_id"]: row for row in records["papers"]}
        handoff_papers = {row["work_id"]: row for row in handoff["papers"]}
        if not handoff_papers or len(handoff_papers) != len(handoff["papers"]):
            raise Stage2Error("stage1-handoff-paper-set-invalid")
        for work_id, row in handoff_papers.items():
            paper = papers.get(work_id)
            expected_version = row["reviewed_version_id"] or row["listed_version_id"]
            if (
                paper is None
                or paper["version_id"] != expected_version
                or paper["title"] != row["title"]
            ):
                raise Stage2Error(f"stage1-handoff-paper-binding-mismatch: {work_id}")

        output.mkdir(parents=False)
        owned_output = True
        reject_links(output)
        included = set(handoff_papers)
        literature, stage2_sources, evidence, unavailable = _project_stage1(
            deliverable_root, output, records, included, **replay_args
        )
        note_inventory = {}
        if saved_snapshot is not None:
            from research_workspace.saved_admission_evidence import read_bound

            projected = {row["source_id"]: row for row in stage2_sources}
            for ordinal, row in enumerate(saved_snapshot["rows"], 1):
                if (
                    projected[row["source_id"]]["sha256"]
                    != row["extracted_text"]["sha256"]
                ):
                    raise Stage2Error("saved-source-projected-text-mismatch")
                raw_note = read_bound(saved_source_root, row["full_note"])
                name = f"notes/n{ordinal:06d}.json"
                safe_path(output, name).parent.mkdir(exist_ok=True)
                safe_path(output, name).write_bytes(raw_note)
                note_inventory[row["work_id"]] = {
                    "version_id": row["version_id"],
                    "path": name,
                    "sha256": hashlib.sha256(raw_note).hexdigest(),
                }
        upstream = {
            "kind": "Stage1Stage2Binding",
            "schema_version": "1.0.0",
            "source_run_id": handoff["source_run_id"],
            "source_state_sha256": handoff["source_state_sha256"],
            "stage1_handoff_sha256": handoff_sha256,
            "stage1_deliverable_manifest_sha256": deliverable_manifest_sha256,
            "stage1_records_sha256": manifest["original_input_sha256"],
            "research_brief_sha256": canonical_hash(brief),
            "resources_sha256": canonical_hash(resources),
            "stage1_literature_sha256": stage1_projection_hash(literature),
            "stage1_sources_sha256": stage1_projection_hash(
                stage2_sources, omit={"path"}
            ),
            "stage1_evidence_sha256": stage1_projection_hash(evidence),
            "included_work_ids": sorted(included),
            "eligible_for_stage2": True,
            "stage2": copy.deepcopy(handoff["stage2"]),
        }
        upstream["binding_sha256"] = canonical_hash(upstream)
        unresolved = _unresolved(records, unavailable, included)
        if saved_snapshot is not None:
            unresolved.extend(handoff["limitations"])
        packet = {
            "kind": "Stage2Packet",
            "schema_version": "2.0.0",
            "packet_id": f"stage2-seed-{upstream['binding_sha256'][:16]}",
            "brief": brief,
            "resources": resources,
            "comparison": _comparison_text(handoff),
            "literature": literature,
            "evidence": evidence,
            "sources": stage2_sources,
            "candidates": [],
            "unresolved": unresolved,
            "upstream": upstream,
        }
        if current_core:
            from stage2_common.core_source import retain_core_source

            packet.update(
                schema_version="2.7.0",
                supplemental_literature=[],
                research_tables=None,
                prior_work_reviews=[],
                core_source=retain_core_source(
                    deliverable_root, handoff_path, output, records
                ),
            )
        # Revalidate after source reads so the imported projection cannot mix
        # bytes from two deliverable states changed during this operation.
        _revalidate_deliverable(
            deliverable_root, deliverable_manifest_sha256, manifest, **replay_args
        )
        validate_packet(packet, output)
        (output / "packet.json").write_bytes(_canonical_bytes(packet))
        receipt = {
            "kind": "Stage1Stage2ImportReceipt",
            "schema_version": "1.0.0",
            "status": "ready-for-explicit-stage2-start",
            "packet_path": "packet.json",
            "packet_sha256": canonical_hash(packet),
            "binding_sha256": upstream["binding_sha256"],
            "source_count": len(stage2_sources),
            "evidence_count": len(evidence),
            "candidate_count": 0,
            "stage2_execution_authorized": False,
        }
        if saved_snapshot is not None:
            receipt.update(
                {
                    "schema_version": "2.0.0",
                    "source_mode": "saved-source-current-admission",
                    "saved_snapshot_sha256": handoff["snapshot_ref"]["sha256"],
                    "Core_acceptance_sha256": saved_source_acceptance_sha256,
                    "note_inventory": note_inventory,
                    "note_inventory_sha256": canonical_hash(note_inventory),
                    "resources_preserved": handoff["resources_preserved"],
                    "historical_discovery_trace": "missing",
                }
            )
        if host_replay is not None:
            receipt.update(
                {
                    "schema_version": "2.1.0",
                    "host_replay": host_replay.evidence(),
                    "source_canonical_records_version": records["schema_version"],
                }
            )
        return receipt
    except (DeliverableError, LedgerError, OSError, ValueError) as error:
        if owned_output and output.exists():
            reject_links(output)
            shutil.rmtree(output)
        if isinstance(error, Stage2Error):
            raise
        raise Stage2Error(f"stage1-stage2-import-failed: {error}") from error
    except Exception:
        if owned_output and output.exists():
            reject_links(output)
            shutil.rmtree(output)
        raise
