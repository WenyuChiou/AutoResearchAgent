"""Build immutable private packages and replay all generated views."""

from copy import deepcopy
from pathlib import Path

from . import sources, views
from .common import (
    DeliverableError,
    canonical,
    inventory,
    private_output,
    read_json,
    reject_links,
    safe_path,
    sha,
    write_json,
)
from .core_records import extended
from .records import _keys, validate_records
from .review_provenance import annotate_manifests
from .screening_records import extended as screened

DOCX = {"status": "available", "reason": "python-docx present in declared runtime"}


def _jsonl(rows):
    return b"".join(canonical(row) + b"\n" for row in rows)


def _scan_input(records, original):
    """Only typed Core null fields are masked in a disposable scanner copy."""
    if not screened(records):
        sources.reject_secrets(original)
        return
    scanning = deepcopy(records)
    library = scanning["screening_library"]
    decisions = library["snapshots"][2]["rows"].copy()
    for row in library["rows"]:
        decisions.extend(row["decision_history"])
        if row["current_decision"] is not None:
            decisions.append(row["current_decision"])
    for event in decisions:
        if event["authorization"] is None:
            event["authorization"] = ""
    sources.reject_secrets(canonical(scanning))


def _scan_screening_artifact(records, artifact, raw):
    """Preserve original archives; only a validated exact DecisionSnapshot is typed.

    No arbitrary source, string authorization or literal string null is masked.
    """
    snapshot = records["screening_library"]["snapshots"][2]
    if artifact["source_ref"] not in snapshot["persisted_refs"]:
        sources.reject_secrets(raw)
        return
    original = {
        k: v
        for k, v in snapshot.items()
        if k not in {"sha256", "persisted_refs", "origin"}
    }
    from stage1_ledger.contracts import check

    check(original, "DecisionSnapshot")
    if raw != canonical(original):
        raise DeliverableError("screening snapshot bytes differ during scan")
    scanning = deepcopy(original)
    for event in scanning["rows"]:
        if event["authorization"] is None:
            event["authorization"] = ""
    sources.reject_secrets(canonical(scanning))


def _scan_journal(records, raw):
    from .screening_records import journal_rows

    scanning = deepcopy(journal_rows(records, raw))
    for row in scanning:
        event = row["payload"]
        if event["kind"] == "DecisionEvent" and event["authorization"] is None:
            event["authorization"] = ""
    sources.reject_secrets(canonical(scanning))


def derive(records, root, runtime, *, host_replay=None):
    """Reconstruct sources and claims from canonical records plus raw archives."""
    paper_by_id = {p["work_id"]: p for p in records["papers"]}
    source_by_id, manifests, paper_files = {}, [], {}
    levels = {"metadata": 0, "abstract": 1, "full-text": 2}
    for source in records["sources"]:
        archive = safe_path(root, "sources/" + source["source_id"])
        if sha((archive / "original.json").read_bytes()) != source["result_sha256"]:
            raise DeliverableError(
                "source archive differs from canonical input binding"
            )
        rows, result, mapping = sources.source_records(
            source,
            paper_by_id[source["work_id"]],
            archive,
            runtime,
            **({"host_replay": host_replay} if host_replay is not None else {}),
        )
        source_by_id[source["source_id"]] = (source, result, archive, mapping)
        manifests.extend(rows)
        for row in rows:
            if row["paper_path"]:
                if row["paper_path"] in paper_files:
                    raise DeliverableError("duplicate full source path")
                paper_files[row["paper_path"]] = safe_path(
                    root, row["archive_path"]
                ).read_bytes()
    for paper in records["papers"]:
        available = [
            source_by_id[x][1]
            for x in paper["source_ids"]
            if source_by_id[x][1]["status"] == "available"
        ]
        maximum = max([levels[s["evidence_level"]] for s in available], default=0)
        if levels[paper["evidence_level"]] > maximum:
            raise DeliverableError("abstract or metadata cannot become full text")
    if screened(records):
        from .screening_records import read_artifacts as read_screening

        read_screening(records, root)
    if extended(records):
        from .core_records import read_artifacts

        read_artifacts(records, root)
        return manifests, paper_files
    for claim in records["claims"]:
        _, result, archive, mapping = source_by_id[claim["source_id"]]
        if result["status"] != "available" or not result.get("extracted_text_path"):
            raise DeliverableError("claim requires accessible same-work source text")
        if levels[claim["evidence_level"]] > levels[result["evidence_level"]]:
            raise DeliverableError("claim evidence level exceeds actual source")
        raw = safe_path(archive, mapping[result["extracted_text_path"]]).read_bytes()
        if sha(raw) != result["extracted_text_sha256"]:
            raise DeliverableError("claim text bytes changed")
        text = raw.decode("utf-8")
        if (
            claim["end"] > len(text)
            or text[claim["start"] : claim["end"]] != claim["quote"]
        ):
            raise DeliverableError(
                "claim quote differs from exact version-bound source span"
            )
    return manifests, paper_files


def _render(records, manifests, root, review_format):
    journal = None
    if review_format in (views.REVIEW_FORMAT, views.SOURCE_REVIEW_FORMAT) and screened(
        records
    ):
        from .screening_records import journal_rows

        path = safe_path(root, records["screening_journal"]["path"])
        journal = journal_rows(records, path.read_bytes())
    return views.render(
        records, manifests, review_format=review_format, journal=journal
    )


def _counts(records, manifests):
    states = {
        state: sum(row["state"] == state for row in manifests)
        for state in sources.STATES
    }
    full = [row for row in manifests if row["paper_path"]]
    return {
        "papers": len(records["papers"]),
        "claims": len(records["claims"]),
        "screening": len(records["screening"]),
        "coverage": len(records["coverage"]),
        "source_attempts": len(manifests),
        "access_state_counts": states,
        "acquired_full_text": {
            kind: sum(row["paper_path"].endswith("." + suffix) for row in full)
            for kind, suffix in (("pdf", "pdf"), ("html", "html"), ("text", "txt"))
        },
        "source_bindings": {"total": len(full), "complete": len(full)},
        "full_text_acquisition_fraction": {
            "numerator": len({row["work_id"] for row in full}),
            "denominator": len(records["papers"]),
        },
        "not_exercised": [key for key, value in states.items() if not value],
    }


def build(records_path, output, expected_records_sha256):
    records_path = Path(records_path).resolve()
    original = records_path.read_bytes()
    if sha(original) != expected_records_sha256:
        raise DeliverableError("canonical input SHA-256 differs from supplied binding")
    records = validate_records(read_json(records_path))
    _scan_input(records, original)
    runtime = sources.runtime_binding()
    output = private_output(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "papers").mkdir()
    (output / "records.original.json").write_bytes(original)
    # Partial exports remain visible and cannot be silently overwritten.
    for source in records["sources"]:
        sources.stage_source(
            source,
            records_path.parent,
            safe_path(output, "sources/" + source["source_id"]),
        )
    if extended(records):
        from .core_records import read_artifacts

        read_artifacts(records, records_path.parent)
        if screened(records):
            from .screening_records import read_artifacts as read_screening

            read_screening(records, records_path.parent)
        for artifact in [
            *records["core_artifacts"],
            *(records["screening_artifacts"] if screened(records) else []),
        ]:
            target = safe_path(output, artifact["artifact_path"])
            target.parent.mkdir(exist_ok=True)
            raw = safe_path(records_path.parent, artifact["artifact_path"]).read_bytes()
            if artifact in records["core_artifacts"]:
                sources.reject_secrets(raw)
            elif artifact in records.get("screening_artifacts", []):
                _scan_screening_artifact(records, artifact, raw)
            if target.exists():
                if target.read_bytes() != raw:
                    raise DeliverableError("Core source archive collision")
            else:
                with target.open("xb") as stream:
                    stream.write(raw)
        if screened(records):
            journal = records["screening_journal"]
            raw = safe_path(records_path.parent, journal["path"]).read_bytes()
            _scan_journal(records, raw)
            with safe_path(output, journal["path"]).open("xb") as stream:
                stream.write(raw)
    manifests, paper_files = derive(records, output, runtime)
    generated = _render(records, manifests, output, views.REVIEW_FORMAT)
    generated.update(paper_files)
    generated["papers.jsonl"] = _jsonl(records["papers"])
    generated["paper_manifest.jsonl"] = _jsonl(annotate_manifests(records, manifests))
    for name, data in generated.items():
        target = safe_path(output, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
    manifest = {
        "kind": "Stage1ResearchDeliverable",
        "schema_version": records["schema_version"],
        "experimental": True,
        "improvement": "not yet demonstrated",
        "canonical_records": records,
        "original_input_sha256": expected_records_sha256,
        "runtime": runtime,
        "docx": DOCX,
        "review_format": views.REVIEW_FORMAT,
        "counts": _counts(records, manifests),
        "files": inventory(output),
    }
    write_json(output / "provenance_manifest.json", manifest)
    digest = sha((output / "provenance_manifest.json").read_bytes())
    report = validate(output, digest)
    return {
        **report,
        "manifest_sha256": digest,
        "records_sha256": expected_records_sha256,
    }


def validate(root, expected_sha256, *, host_replay=None):
    reject_links(root)
    root = Path(root).resolve()
    manifest_path = root / "provenance_manifest.json"
    if sha(manifest_path.read_bytes()) != expected_sha256:
        raise DeliverableError("package manifest differs from trusted external SHA-256")
    manifest = read_json(manifest_path)
    _keys(
        manifest,
        (
            "kind",
            "schema_version",
            "experimental",
            "improvement",
            "canonical_records",
            "original_input_sha256",
            "runtime",
            "docx",
            *(("review_format",) if "review_format" in manifest else ()),
            "counts",
            "files",
        ),
        "package manifest",
    )
    if (
        manifest.get("kind") != "Stage1ResearchDeliverable"
        or manifest.get("schema_version") not in {"1.0.0", "1.1.0", "1.2.0"}
        or manifest["experimental"] is not True
        or manifest["improvement"] != "not yet demonstrated"
        or manifest["docx"] != DOCX
        or manifest.get("review_format", views.REVIEW_FORMAT)
        not in (
            views.REVIEW_FORMAT,
            views.SOURCE_REVIEW_FORMAT,
            views.PREVIOUS_REVIEW_FORMAT,
        )
    ):
        raise DeliverableError("unsupported package contract")
    review_format = manifest.get("review_format")
    records = validate_records(manifest["canonical_records"])
    if manifest["schema_version"] != records["schema_version"]:
        raise DeliverableError("package and canonical record versions differ")
    original = (root / "records.original.json").read_bytes()
    if (
        sha(original) != manifest["original_input_sha256"]
        or read_json(root / "records.original.json") != records
    ):
        raise DeliverableError("canonical records differ from original input artifact")
    runtime = sources.runtime_binding()
    if host_replay is not None:
        host_replay.package(root, expected_sha256, manifest, runtime)
        if review_format != views.REVIEW_FORMAT and (
            manifest["runtime"]["exporter_sha256"] == runtime["exporter_sha256"]
        ):
            raise DeliverableError("current exporter requires a bound review format")
        # Historical metadata is only used to reconstruct historical view bytes.
        # The receipt separately verifies the complete current validator runtime.
        runtime = manifest["runtime"]
    elif manifest["runtime"] != runtime:
        raise DeliverableError("exporter or dependency runtime bytes changed")
    elif review_format != views.REVIEW_FORMAT:
        raise DeliverableError("current exporter requires a bound review format")
    if inventory(root) != manifest["files"]:
        raise DeliverableError("package file inventory or bytes differ")
    manifests, paper_files = derive(
        records,
        root,
        runtime,
        **({"host_replay": host_replay} if host_replay is not None else {}),
    )
    generated = _render(records, manifests, root, review_format)
    generated.update(paper_files)
    generated["papers.jsonl"] = _jsonl(records["papers"])
    generated["paper_manifest.jsonl"] = _jsonl(annotate_manifests(records, manifests))
    for name, data in generated.items():
        if safe_path(root, name).read_bytes() != data:
            raise DeliverableError("canonical-to-view semantic replay differs: " + name)
    allowed = {*generated, "records.original.json"}
    if extended(records):
        allowed.update(row["artifact_path"] for row in records["core_artifacts"])
    if screened(records):
        allowed.update(row["artifact_path"] for row in records["screening_artifacts"])
        allowed.add(records["screening_journal"]["path"])
    for source in records["sources"]:
        archive = safe_path(root, "sources/" + source["source_id"])
        original = read_json(archive / "original.json")
        allowed.update(
            "sources/" + source["source_id"] + "/" + name
            for name in (
                *set(sources.artifact_map(original).values()),
                "original.json",
                "validation.json",
            )
        )
    if set(manifest["files"]) != allowed:
        raise DeliverableError("unrecognized files cannot enter a research package")
    counts = _counts(records, manifests)
    if manifest["counts"] != counts:
        raise DeliverableError("rehashed package counts differ from canonical records")
    return {
        "kind": "Stage1DeliverableValidation",
        "status": "passed",
        "cross_format_reconciled": True,
        "source_semantic_replay": True,
        "manifest_sha256": expected_sha256,
        "counts": counts,
        "scientific_quality_scored": False,
    }
