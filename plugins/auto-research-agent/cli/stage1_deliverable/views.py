"""Deterministic editable views; these never become canonical input."""

import csv
import html
import io
import json
import zipfile
from datetime import datetime
from urllib.parse import quote

from docx import Document
from docx.shared import RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .common import DeliverableError, canonical
from .core_records import extended
from .review_details import LiteralLine, by_work
from .review_provenance import actor_type, claim_verifier, recorded, summary_lines
from .screening_records import extended as screened

PREVIOUS_REVIEW_FORMAT = "screening-and-sources-v1"
SOURCE_REVIEW_FORMAT = "screening-and-sources-v2"
REVIEW_FORMAT = "typed-claims-v3"
TYPED_CLAIM_COLUMNS = (
    "claim_type",
    "type_label",
    "basis_claim_ids",
    "split_hint",
    "atomicity_verified",
)
_MARKDOWN_ESCAPES = str.maketrans({char: "\\" + char for char in "\\`*_[]{}#+-!=|~"})


class _ClaimTypeHeading(str):
    """Generated claim type heading, distinct from authored paragraph text."""


def cell(value):
    if value is None:
        return "unknown"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _zip_bytes(raw):
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw)) as source,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for name in sorted(source.namelist()):
            info = zipfile.ZipInfo(name, (2000, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(info, source.read(name))
    return out.getvalue()


def tables(records, sources):
    papers, classification, findings = [], [], []
    for row in records["papers"]:
        attempts = [s for s in sources if s["work_id"] == row["work_id"]]
        identity = {
            k: row[k]
            for k in (
                "work_id",
                "version_id",
                "title",
                "authors",
                "year",
                "venue",
                "doi",
                "url",
                "evidence_level",
            )
        }
        papers.append(
            {
                **identity,
                "access_dates": [x["observed_at"] for x in attempts],
                "source_ids": row["source_ids"],
            }
        )
        key = {k: row[k] for k in ("work_id", "version_id")}
        classification.append({**key, **row["classification"], "roles": row["roles"]})
        findings.append({**key, **row["findings"], "claim_ids": row["claim_ids"]})
    claims = []
    for row in records["claims"]:
        if extended(records):
            matches = [
                x
                for x in sources
                if x["source_id"] == row["source_id"] and x["source_version"]
            ]
            source = matches[0] if matches else None
            claims.append(
                {
                    **row,
                    "source_sha256": row["core_event"]["payload"]["source_ref"][
                        "sha256"
                    ],
                    "source_version": source["source_version"] if source else None,
                }
            )
            continue
        source = next(
            x
            for x in sources
            if x["source_id"] == row["source_id"] and x["source_version"]
        )
        claims.append(
            {
                **row,
                "source_sha256": source["sha256"],
                "source_version": source["source_version"],
            }
        )
    result = {
        "Papers": papers,
        "Classification": classification,
        "Findings": findings,
        "Claims": claims,
        "Screening": records["screening"],
        "Coverage": records["coverage"],
    }
    if extended(records):
        result["Core claim history"] = records["core_claim_history"]
    if screened(records):
        papers_by_id = {p["work_id"]: p for p in records["papers"]}
        result["Screening library"] = [
            {
                "work_id": row["work_id"],
                "version_id": row["selected_version_id"],
                "title": row["metadata"]["title"],
                "reading_status": papers_by_id[row["work_id"]]["reading_status"],
                "screening_status": row["screening_status"],
                "first_discovery_order": row["first_candidate_discovery_order_in_run"],
                "discoveries": row["counts"]["discoveries"],
                "queries": row["counts"]["distinct_queries"],
                "decisions": row["counts"]["decisions"],
                "reversals": row["counts"]["reversals"],
                "reason": row["current_decision"]["rationale"]
                if row["current_decision"]
                else "Unknown: not screened",
            }
            for row in records["screening_library"]["rows"]
        ]
        if recorded(records):
            _provenance_columns(records, result)
    return result


def _provenance_columns(records, result):
    """Show who screened and verified in each researcher table (new packages only)."""
    papers = {p["work_id"]: p for p in records["papers"]}
    for row in result["Screening library"]:
        provenance = papers[row["work_id"]]["review_provenance"]
        counts = provenance["claim_verifier_counts"]
        row.update(
            screened_by=provenance["screening_review"],
            decision_actor=provenance["screening_decision_actor_type"],
            claims_by_agent=counts["agent"],
            claims_by_human=counts["human"],
            claims_actor_unrecorded=counts["unrecorded"],
            coverage_review_actor=provenance["coverage_review_actor_type"],
            reading_registered_by=provenance["reading_registered_by"],
        )
    decisions = {
        row["event_id"]: row
        for row in records["screening_library"]["snapshots"][2]["rows"]
    }
    result["Screening"] = [
        {**row, "decided_by": actor_type(decisions[row["decision_id"]]["actor_type"])}
        for row in result["Screening"]
    ]
    for row in result["Claims"]:
        row["verified_by"] = claim_verifier(row["core_event"]["payload"])


EMPTY_HEADERS = {
    "Screening": [
        "decision_id",
        "discovery_path",
        "observed_at",
        "query",
        "reason",
        "status",
        "version_id",
        "work_id",
    ],
    "Core claim history": [
        "schema_version",
        "sequence",
        "previous_sha256",
        "event_sha256",
        "payload",
    ],
    "Claims": [
        "claim_id",
        "work_id",
        "version_id",
        "text",
        "source_id",
        "relation",
        "evidence_level",
        "locator",
        "start",
        "end",
        "quote",
        "source_sha256",
        "source_version",
    ],
}


def grid(name, rows, *, empty_headers=EMPTY_HEADERS):
    headers = list(rows[0]) if rows else empty_headers[name]
    return [headers, *[[cell(row[key]) for key in headers] for row in rows]]


def csv_bytes(name, rows, *, empty_headers=EMPTY_HEADERS):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    for row in grid(name, rows, empty_headers=empty_headers):
        writer.writerow(
            [
                "'" + value
                if value.lstrip().startswith(("=", "+", "-", "@"))
                else value
                for value in row
            ]
        )
    return stream.getvalue().encode("utf-8-sig")


def workbook_bytes(all_tables, *, empty_headers=EMPTY_HEADERS):
    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.created = workbook.properties.modified = datetime(2000, 1, 1)
    for name, rows in all_tables.items():
        sheet = workbook.create_sheet(name)
        for row in grid(name, rows, empty_headers=empty_headers):
            if any(len(value.encode("utf-16-le")) // 2 > 32767 for value in row):
                raise DeliverableError("canonical value exceeds Excel cell limit")
            sheet.append(row)
        for row in sheet:
            for item in row:
                item.data_type = "s"  # Prevent external-data formula execution.
                item.alignment = Alignment(vertical="top", wrap_text=True)
        for item in sheet[1]:
            item.font = Font(bold=True, color="FFFFFF")
            item.fill = PatternFill("solid", fgColor="204A63")
        sheet.freeze_panes = "C2"
        sheet.auto_filter.ref = sheet.dimensions
        for number in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(number)].width = (
                24 if number <= 2 else 44
            )
    buffer = io.BytesIO()
    workbook.save(buffer)
    # openpyxl updates modified at save; remove wall-clock entropy explicitly.
    source = io.BytesIO(buffer.getvalue())
    out = io.BytesIO()
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(out, "w") as target:
        for name in z.namelist():
            raw = z.read(name)
            if name == "docProps/core.xml":
                import re

                raw = re.sub(
                    rb"(<dcterms:modified[^>]*>).*?(</dcterms:modified>)",
                    rb"\g<1>2000-01-01T00:00:00Z\2",
                    raw,
                )
            target.writestr(name, raw)
    return _zip_bytes(out.getvalue())


def review_lines(records, details=None, *, claim_details=True):
    lines = [
        "# Literature review",
        "",
        records["topic"],
        "",
        "As of: " + records["as_of"],
        "",
        "Experimental researcher package. Source and interpretation checks remain separate; no P1-P3 improvement is established.",
        "",
    ]
    if details is not None:
        lines.extend(
            [
                "Screening, source acquisition, and the evidence relation for each claim are recorded separately.",
                "",
            ]
        )
    for paper in records["papers"]:
        lines.extend(
            [
                "## " + paper["work_id"] + " — " + paper["title"],
                "",
                "Version: " + paper["version_id"],
                "Evidence level: " + paper["evidence_level"],
                "",
            ]
        )
        if details is not None:
            selected, historical = details[paper["work_id"]]
            lines.extend(selected)
        for key, value in paper["findings"].items():
            lines.extend([key.replace("_", " ").capitalize() + ": " + value, ""])
        lines.extend(
            [
                "Claims: " + ", ".join(paper["claim_ids"]),
                "Roles (authored judgments, not exporter endorsements): "
                + cell(paper["roles"]),
                "",
            ]
        )
        if details is not None:
            lines.extend(historical)
    lines.extend(["## Evidence and limitations", ""])
    history = {
        row["payload"]["event_id"]: row["payload"]
        for row in records.get("core_claim_history", [])
    }
    for claim in records["claims"]:
        if claim_details:
            from stage1_ledger.claim_structure import presentation

            display = presentation(
                claim["core_event"]["payload"] if extended(records) else claim
            )
            lines.extend(
                [
                    _ClaimTypeHeading("### " + display["type_label"]),
                    "Claim ID: " + claim["claim_id"],
                    "Basis source-statement IDs: " + cell(display["basis_claim_ids"]),
                    "Type and citation links do not establish scientific support.",
                ]
            )
            if display["split_hint"]:
                lines.append(display["split_hint"])
            for basis_id in display["basis_claim_ids"]:
                basis = history[basis_id]
                lines.extend(
                    [
                        LiteralLine("Basis " + basis_id + ": " + basis["claim_text"]),
                        LiteralLine(
                            "Basis original sentence and location: "
                            + cell(basis["locator"])
                        ),
                        "Basis source SHA-256: " + basis["source_ref"]["sha256"],
                        "Basis recorded relation (unchanged): " + basis["relation"],
                    ]
                )
        if extended(records):
            event = claim["core_event"]["payload"]
            location = (
                "Unknown: no locator recorded"
                if event["locator"] is None
                else cell(event["locator"])
            )
            lines.extend(
                [
                    f"{claim['claim_id']} [{claim['work_id']} / {claim['version_id']}]: {claim['text']}",
                    f"{claim['relation']}; {claim['evidence_level']}; {location}",
                    "Original Core event: " + cell(claim["core_event"]),
                    "",
                ]
            )
            continue
        lines.extend(
            [
                f"{claim['claim_id']} [{claim['work_id']} / {claim['version_id']}]: {claim['text']}",
                f"{claim['relation']}; {claim['evidence_level']}; {claim['locator']}; {claim['source_id']} characters {claim['start']}:{claim['end']}",
                (
                    "Exact source excerpt retained unchanged: workbook Claims sheet "
                    f"and canonical records, claim_id {claim['claim_id']}. "
                    "CSV cells use formula-safe escaping. Original extraction "
                    "spacing and character offsets are preserved for audit."
                ),
                "",
            ]
        )
    if extended(records):
        lines.extend(
            [
                "## Preserved Core claim history",
                "",
                "Original events include superseded versions; absence of a locator is not evidence or acceptance.",
                "",
                cell(records["core_claim_history"]),
                "",
            ]
        )
    return lines


def docx_bytes(lines):
    document = Document()
    document.core_properties.created = document.core_properties.modified = datetime(
        2000, 1, 1
    )
    document.core_properties.title = "Stage 1 literature review"
    for style_name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        document.styles[style_name].font.color.rgb = RGBColor(0, 0, 0)
    for line in lines:
        if line.startswith("# "):
            paragraph = document.add_heading(line[2:], 0)
        elif line.startswith("## "):
            paragraph = document.add_heading(line[3:], 1)
        elif isinstance(line, _ClaimTypeHeading):
            paragraph = document.add_heading(line[4:], 3)
        else:
            if isinstance(line, LiteralLine):
                # python-docx turns CR and LF into separate breaks.
                line = line.replace("\r\n", "\n")
            document.add_paragraph(line)
            continue
        for run in paragraph.runs:
            run.font.color.rgb = RGBColor(0, 0, 0)
    for element in (document.element, document.styles.element):
        for border in list(element.xpath(".//w:pBdr")):
            border.getparent().remove(border)
    output = io.BytesIO()
    document.save(output)
    return _zip_bytes(output.getvalue())


def bibtex(records):
    def escape(value):
        # Translate once: generated TeX syntax must never be escaped again.
        # Named brace glyphs keep even an unmatched input brace BibTeX-safe.
        replacements = {
            "\\": r"{\textbackslash}",
            "{": r"{\textbraceleft}",
            "}": r"{\textbraceright}",
            "%": r"\%",
            "&": r"\&",
            "_": r"\_",
            "#": r"\#",
            "$": r"\$",
            "~": r"{\textasciitilde}",
            "^": r"{\textasciicircum}",
            "\n": " ",
            "\r": " ",
            "\t": " ",
        }
        return "".join(replacements.get(char, char) for char in cell(value))

    entries = []
    for paper in records["papers"]:
        fields = {
            "title": paper["title"],
            "author": " and ".join(paper["authors"]),
            "year": paper["year"],
            "journal": paper["venue"],
            "doi": paper["doi"],
            "url": paper["url"],
            "note": "Version "
            + paper["version_id"]
            + "; evidence "
            + paper["evidence_level"],
        }
        lines = ["@misc{" + paper["work_id"] + ","]
        for key, value in fields.items():
            if value is None:
                continue
            # BibLaTeX URL/DOI fields are verbatim, not TeX text. Preserve URI
            # separators and existing percent escapes; encode unsafe braces.
            encoded = (
                quote(value, safe=":/?#[]@!$&'()*+,;=%-._~")
                if key in {"url", "doi"}
                else escape(value)
            )
            lines.append(f"  {key} = {{{encoded}}},")
        entries.append("\n".join([*lines, "}"]))
    return ("\n\n".join(entries) + "\n").encode("utf-8")


def _markdown_line(line):
    if isinstance(line, LiteralLine):
        if any(whitespace in line for whitespace in ("\n", "\r", "\t", "  ")):
            # Preserve authored spacing without letting continuation lines
            # become Markdown headings, lists, or indented code.
            return "<pre>" + html.escape(line, quote=False) + "</pre>"
        line = line.translate(_MARKDOWN_ESCAPES)
    return html.escape(line, quote=False)


def render(records, sources, *, review_format=REVIEW_FORMAT, journal=None):
    # JSON object order is not research data. Match the manifest's canonical
    # ordering while preserving authored array order and original input bytes.
    records = json.loads(canonical(records))
    all_tables = tables(records, sources)
    claim_projection = []
    empty_headers = EMPTY_HEADERS
    provenance = screened(records) and recorded(records)
    if provenance:
        empty_headers = {
            **EMPTY_HEADERS,
            "Screening": [*EMPTY_HEADERS["Screening"], "decided_by"],
            "Claims": [*EMPTY_HEADERS["Claims"], "verified_by"],
        }
    if review_format == REVIEW_FORMAT:
        from stage1_ledger.claim_structure import presentation

        empty_headers = {
            **empty_headers,
            "Claims": [*empty_headers["Claims"], *TYPED_CLAIM_COLUMNS],
        }
        for row in all_tables["Claims"]:
            event = row["core_event"]["payload"] if extended(records) else row
            display = presentation(event)
            row.update({key: display[key] for key in TYPED_CLAIM_COLUMNS})
            claim_projection.append(
                {
                    "claim_id": row["claim_id"],
                    "work_id": row["work_id"],
                    "version_id": row["version_id"],
                    "text": row["text"],
                    "quote": row["quote"],
                    "locator": row["locator"],
                    "source_sha256": row["source_sha256"],
                    **display,
                }
            )
    details = (
        by_work(
            records,
            sources,
            journal=journal
            if review_format in (REVIEW_FORMAT, SOURCE_REVIEW_FORMAT)
            else None,
        )
        if review_format is not None
        else None
    )
    lines = review_lines(records, details, claim_details=review_format == REVIEW_FORMAT)
    markdown = "\n".join(map(_markdown_line, lines)) + "\n"
    coverage = [
        "# Coverage and stopping record",
        "",
        "Recorded judgments; no automated scientific sufficiency claim.",
        "",
    ]
    for row in records["coverage"]:
        coverage.extend(
            [
                "## " + row["need_id"],
                *[
                    key + ": " + html.escape(cell(value), quote=False)
                    for key, value in row.items()
                ],
                "",
            ]
        )
    summary = summary_lines(records) if provenance else []
    if summary:
        coverage.extend(["## Who screened and verified", "", *summary, ""])
    readme = b"# Stage 1 researcher deliverable\n\nExperimental; quality improvement not yet demonstrated.\n\npapers.jsonl and provenance_manifest.json contain canonical records. Excel, Markdown, DOCX, BibTeX and CSV are editable derived views. Editing a view does not update canonical research records; regeneration and validation are required. Source archives preserve all attempts, including unavailable evidence. Papers contain only selected public full sources. Do not commit this private package to Git.\n\nWord and Markdown show authored findings, claim statements and source locators. Find each exact excerpt by claim_id in the workbook Claims sheet and canonical records. claims_and_evidence.csv protects formula-like values with a leading apostrophe, so its displayed quote may differ. Original quotes, extraction spacing and character offsets remain bound to the source; presentation does not establish claim support.\n\nValidate with: python -m stage1_deliverable validate PACKAGE --expected-sha256 MANIFEST_SHA256\nThe trusted manifest hash must come from the separately retained export receipt. Validation proves bindings and reproducible views, not scientific correctness. DOCX is supported by the declared runtime.\n"
    if summary:
        readme += (
            "\n## Who screened and verified\n\n"
            + "\n\n".join(summary)
            + "\n\nEach paper's reading_status and review_provenance, the screened_by"
            " and decision_actor columns of screening_library.csv, the decided_by"
            " column of search_and_screening.csv and the verified_by column of"
            " claims_and_evidence.csv show the recorded actor. An agent decision"
            " stays agent-screened until a person records a confirming or"
            " overriding screening decision.\n"
        ).encode("utf-8")
    result = {
        "literature_catalog.xlsx": workbook_bytes(
            all_tables, empty_headers=empty_headers
        ),
        "literature_review.md": markdown.encode("utf-8"),
        "literature_review.docx": docx_bytes(lines),
        "references.bib": bibtex(records),
        "claims_and_evidence.csv": csv_bytes(
            "Claims", all_tables["Claims"], empty_headers=empty_headers
        ),
        "search_and_screening.csv": csv_bytes(
            "Screening", all_tables["Screening"], empty_headers=empty_headers
        ),
        "coverage_and_stop.md": ("\n".join(coverage) + "\n").encode("utf-8"),
        "README.md": readme,
    }
    if review_format == REVIEW_FORMAT:
        result["claim_structure.json"] = (
            canonical(
                {
                    "kind": "Stage1ClaimStructureView",
                    "schema_version": "1.0.0",
                    "claims": claim_projection,
                    "basis_location": "provenance_manifest.json / canonical_records / core_claim_history",
                    "scope": "Authored types and structural hints only; not independent claim verification.",
                }
            )
            + b"\n"
        )
    if screened(records):
        result["screening_library.json"] = (
            canonical(records["screening_library"]) + b"\n"
        )
        result["screening_library.csv"] = csv_bytes(
            "Screening library", all_tables["Screening library"]
        )
        # screening_library.json stays the exact Core read model; the canonical
        # papers carry review_provenance beside it.
    return result
