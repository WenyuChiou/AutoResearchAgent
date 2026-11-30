# Experimental Stage 1 researcher deliverable

`cli:stage1-deliverable` builds the private package defined in
[the contract](../../references/stage1-research-deliverable.md) from canonical
records and public-source receipts. It does not search, nominate papers,
assess scientific claims or replace `stage1_export`. Readiness remains
**implementation-only**; improvement is **not yet demonstrated**.

## Runtime and commands

Use Python 3.11 and the committed `requirements-test.txt` lock, including
openpyxl 3.1.5, python-docx 1.2.0 and research-hub-pipeline from merge
`496a70415859a15031cb5da55d4495cb1d0a8e7d`. DOCX is available in this declared
runtime. A missing dependency fails rather than silently omitting a view.
Install into a dedicated environment from the plugin directory:

```text
uv venv --python 3.11 PRIVATE_RUNTIME
uv pip install --python PRIVATE_RUNTIME/Scripts/python.exe -r requirements-test.txt
```

On Unix use `PRIVATE_RUNTIME/bin/python`. Set `PYTHONPATH` to the absolute
`plugins/auto-research-agent/cli` directory. Use the environment's interpreter:

```text
python -m research_hub source fetch --url PUBLIC_URL --title EXACT_TITLE --output-dir PRIVATE_INPUT/source-001 --json
python -m research_hub source validate PRIVATE_INPUT/source-001/source-fetch-result.json --json
python -m stage1_deliverable build PRIVATE_INPUT/records.json PRIVATE_OUTPUT --records-sha256 RECORDS_SHA256
python -m stage1_deliverable validate PRIVATE_OUTPUT --expected-sha256 MANIFEST_SHA256
```

`--doi` is optional on source fetch. Use ordinary publicly accessible URLs,
never credentials or signed links. Each fetch/export requires a new directory.
Preserve partial exports and failures. `build` prints a JSON validation receipt
containing `manifest_sha256`; retain it separately as the trusted validation
hash. A hash copied from the package itself cannot establish authenticity.

### Preflight when the home directory is a Git checkout

The exporter rejects every package or temporary source copy inside Git, even
if the checkout is the whole user home and the files are ignored. Desktop and
the default Windows TEMP may therefore be unsuitable. Do not disable this
guard or remove the home repository. Choose an existing, writable private
directory outside **all** Git checkouts and links, with appropriate access
permissions for the researcher. The preflight checks Git/link boundaries and
read/write access; it does not certify operating-system user isolation.

For example, from PowerShell, replace this path with your approved location:

```powershell
$stage1PrivateRoot = 'D:\Stage1Private'
$stage1TempRoot = Join-Path $stage1PrivateRoot 'temp'
New-Item -ItemType Directory -Force -Path $stage1PrivateRoot, $stage1TempRoot | Out-Null
$env:TEMP = $stage1TempRoot
$env:TMP = $stage1TempRoot
$env:TMPDIR = $stage1TempRoot
python -m stage1_deliverable preflight $stage1PrivateRoot
if ($LASTEXITCODE -ne 0) { throw 'Stage 1 private-root preflight failed' }
python -m unittest discover -s plugins/auto-research-agent/tests -p test_stage1_deliverable.py -v
```

Set these variables **before** starting Python; Python caches its temporary
directory. On Unix, set `TMPDIR` to the chosen physical temporary directory.
Store new inputs, packages and pilot workspaces under the approved private
root. Retain the successful JSON receipt and its SHA-256 with the pilot's
runtime bindings before launch. Both conditions must receive the same temporary
directory policy. Preflight does not create a package or launch a model.
Build and validation also reject temporary replay copies inside Git if the
preflight was omitted. Use a fresh output name for each export.

### Bibliography text and links

BibTeX text fields escape literal TeX special characters in one pass and retain
Unicode as UTF-8. The `url` and `doi` fields follow BibLaTeX's verbatim field
convention: URI separators and existing percent escapes are preserved, while
unsafe URI characters such as braces are percent-encoded. Use a Unicode-aware
consumer such as BibLaTeX/Biber. The tests use pinned bibtexparser 1.4.4 for
independent parsing and round-trip checks; they do not certify every legacy
BibTeX style. See the [BibLaTeX manual, field types](https://tug.ctan.org/macros/latex2e/contrib/biblatex/doc/biblatex.pdf).

## Canonical records

`records.json` has exactly these fields. Collections contain objects, not
keyed dictionaries; `records.py` implements the strict field validation.

| Collection | Required fields |
| --- | --- |
| Root | `kind: Stage1ResearchRecords`, `schema_version: 1.0.0`, `topic`, timezone-aware `as_of`, `papers`, `sources`, `claims`, `screening`, `coverage` |
| Paper | `work_id`, `version_id`, `title`, `authors` list, `year` integer or null, `venue`, normalized `doi` or null, public `url`, `evidence_level`, `source_ids`, `classification`, `roles`, `findings`, `claim_ids` |
| Classification | `topic_cluster`, `method`, `geography`, `population`, `data_type`, `domain` |
| Findings | `question`, `data`, `method`, `main_findings`, `limitations`, `relevance`, `transferability` |
| Role | `role` (classic/topic-core/closest-work/comparator), `reason`, same-work `claim_ids` |
| Source | `source_id`, `work_id`, `version_id`, relative `result_path`, receipt-file `result_sha256`, `access_note` |
| Claim | `claim_id`, `work_id`, `version_id`, `text`, `source_id`, `relation` (supports/partial/contradicts/unverified), `evidence_level`, `locator`, `start`, `end`, `quote` |
| Screening | `decision_id`, `work_id`, `version_id`, `status` (include/exclude/pending), `reason`, `query`, `discovery_path`, timezone-aware `observed_at` |
| Coverage | `need_id`, `description`, `work_ids`, `recent_sweep`, `closest_work_check`, `unresolved`, `stop_decision` (stop/continue), `reason` |

IDs start with an ASCII letter/digit and contain only letters, digits, dots,
underscores and hyphens. Every paper needs a source attempt and screening
history. References must belong to the same work/version. Claims and roles
may be empty when evidence is unavailable. Use explicit unknowns in unassessed
text fields, never invented findings.

`version_id` is an authored publication/version label, distinct from the
dependency's `source_version: sha256:...` binding downloaded bytes. Receipt
expected title/DOI must match the canonical paper. Authored authors, venue,
year, findings, roles and stopping judgments are not independently fact-checked.
Identity retains the parser's verified/consistent/unverified/mismatch status.

Evidence levels are `metadata`, `abstract`, `full-text`; paper/claim levels
cannot exceed actual accessible evidence. Claims use zero-based Unicode
character offsets in exact UTF-8 extracted text, with exclusive `end`.
`locator` must be exactly `characters START:END`; `quote` must equal that
bounded substring. For example, start 0/end 20 requires `characters 0:20` and
the first 20 source characters. Original PDF/HTML locators remain in receipts.
A matching quote establishes binding, not the truth of the authored claim.

## Package and replay

### Typed claims and split hints (C1/C2)

The ordinary `stage1_ledger --run RUN claim --request REQUEST.json` command
accepts optional `claim_type` and `basis_claim_ids` together. This emits
ClaimEvidence 1.2; 1.0/1.1 records remain unchanged and display **Unclassified**.
Use `source_statement` with an empty basis list and a real located source, or
`project_interpretation` with at least one earlier source-statement event ID.
Each basis must belong to the same ledger, work and version and retain its
original source location. This slice does not support cross-work synthesis.
Untyped records cannot silently become source statements. Interpretations cannot
cite another interpretation as their source. These checks run on creation,
ledger replay and canonical package admission. Source identity, evidence
relation, human review and downstream eligibility retain their existing rules.

Normal canonical production preserves the original typed Core events. New
`typed-claims-v3` packages display the type, basis IDs/locations and an advisory
split hint in Word/Markdown and the Claims tables, plus `claim_structure.json`
for a UI consumer. Older frozen report formats keep their original bytes under
the existing externally hash-bound HostReplay contract. No new format is silently
added to an old frozen package. Host/UI submission wiring is a separate owner
integration; this CLI/export change does not claim browser acceptance.

The split hint recognizes multiple punctuation-delimited clauses and a bounded
set of coordinated predicates. It never rejects a claim, automatically splits
text, awards support, or certifies atomicity when no hint appears. Counting
numbers alone is not a trigger: a date and a value can describe one fact. A
reviewer still must separate substantive claims and attach each to its own
exact source sentence. Declaring a source statement or linking an interpretation
does not establish that the text supports it. Unknown relations remain Unknown.

Outputs include README, six-sheet Excel, Markdown/DOCX reviews, BibTeX,
canonical papers JSONL, claim/screening CSVs, coverage Markdown, paper/provenance
manifests and `papers/` selected lawful full sources. `records.original.json`
preserves exact input. `sources/<source_id>/` preserves original receipts,
every declared raw attempt, extracted text and public-validator observations.

Markdown and DOCX group saved decisions and source access by work and version.
The Core screening library stores decisions at work scope. A version-specific
review is shown only when it explicitly names a saved decision. Source
receipts and archived observations appear under their bound versions, including
historical failures and unfinished attempts. Missing reasons or source records
display as Unknown. The existing claim section preserves the recorded evidence
relations independently of access and screening.

Canonical 1.2 papers record who screened them in `reading_status` and
`review_provenance` (see the table in
`references/research-workspace/PROJECT_STAGE_CONTRACT.md`); the screening and
claims CSVs, `paper_manifest.jsonl`, README and coverage record show the actor
and per-decision counts. A 1.2 package generated before these fields still
says `human-reviewed` in its files: that delivery predates reviewer markers,
and the label does not mean a person reviewed the paper. Its files are never
rewritten; readers display `reviewer-unrecorded-legacy` or replay the actor
from the archived decision events.

The provenance manifest binds canonical records, input, inventory, exporter,
interpreter, installed dependencies and counts. Replay uses the public offline
validator on a disposable relocated copy, checks historical validator evidence
and rebuilds every view. Rehashing edited views or extracted text does not
bypass semantic replay. Package directories can move within the same declared
runtime; different runtime bytes are rejected. Build/replay never acquire new
sources.

New manifests bind the `screening-and-sources-v2` review format. Core reports
use the verified journal to retain explicit historical version bindings for
screening decisions and show Unknown when a decision has no unique binding.
Validate an older package with the exporter and dependencies originally pinned to it.
An existing independently bound HostReplay receipt can also replay the older
review format, with the original view bytes and inventory checked in full.

Each attempt records URI, time, MIME, byte count/hash, access note and parser.
No parser invocation is represented by null parser/version and
`parser_attempted: false`. Ten access states remain distinct: available,
abstract-only, metadata-only, paywalled, not-found, rate-limited, network-error,
parse-error, login-page, identity-mismatch. Bare HTTP 403 is an access/network
failure, not evidence of a subscription. Labels use recorded outcomes and
conservative markers; they do not independently audit licenses. The pinned
fetcher supports PDF/HTML; unsupported plain-text MIME remains a parse error.

Packages must stay outside Git. Unsafe paths, reparse points, duplicate IDs,
unknown receipt fields and recognizable credentials are rejected. Credential
screening is conservative and cannot prove arbitrary content has no secret;
use credential-free public acquisition. Excel formulas remain literal; CSV
formula prefixes are escaped. Excel oversized cells fail rather than truncate.
Editable views never become canonical: update records and export a new package.

## Tests and evidence limits

Prerequisite for every command below: the actual Python temporary directory
must be writable and outside **all** Git checkouts. A home Git checkout may
contain the default TEMP. Follow the [private-root preflight](#preflight-when-the-home-directory-is-a-git-checkout)
above and set `TEMP`, `TMP` and `TMPDIR` to the approved external root **before**
starting Python. The suite checks this prerequisite once before creating any
fixtures and fails with setup instructions if it is unmet; it does not skip
the no-Git regression or weaken the production guard.

From the repository root with the declared interpreter and that environment:

```text
python -m unittest discover -s plugins/auto-research-agent/tests -p test_stage1_deliverable.py -v
```

Fixtures are authored synthetic PDF/HTML and synthetic failures, using the real
pinned extractor and public offline validator. They exercise source/view
tampering, false full-text labels, identity/version errors, credentials,
runtime drift, unsafe paths, historical validation evidence and no overwrite.
They are not live Japan observations.

The real unscored Japan pilot must retain a complete treatment package, native
A/B captures and complete evaluator/replay evidence. Report actual access
counts and every zero-count state in `not_exercised`; never synthesize pilot
failures. Package conformance does not establish P1-P3 improvement or authorize
formal subjects.
