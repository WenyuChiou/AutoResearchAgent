# Operator-attested Stage2 user message

This opt-in contract adds a third, agent-neutral source for a recorded human
decision: `input_origin=operator-user-message`. It produces
Stage2HumanInteraction1.2.0 and Stage2ToStage3PlanningPackage1.2.0. Records
written by the native Codex message1.0.0 and ProjectHost submission1.1.0 paths
remain byte-identical. Two checks on existing inputs became stricter; neither
rejects a package or record those paths can legitimately produce:

- planning package inspection now also requires the interaction record version
  to equal the package manifest version (for 1.0.0 and 1.1.0 packages too);
- the internal record builder rejects an origin dictionary whose `kind` is not a
  known origin, instead of labelling it 1.1.0.

Use it when the operating agent is not Codex (for example Claude Code, Gemini
CLI or Cursor) and no ProjectHost page submitted the choice. The agent writes the
user's exact words into a closed JSON file, computes the file's sha256, and passes
both to `human-record`. The Harness then knows only what the operator attested.

**Write this file only for words the user actually said in this session. Do not
draft, paraphrase, complete or correct them, and do not write a decision the user
did not state.**

## File: Stage2OperatorUserMessage1.0.0

The retained file is `operator-user-message.json`:

```json
{"kind": "Stage2OperatorUserMessage", "schema_version": "1.0.0",
 "agent": {"kind": "claude-code", "version": "unknown"},
 "capture": {"method": "operator-transcribed",
             "captured_at": "2026-11-30T00:00:00+00:00"},
 "user_text": "<the user's exact words>",
 "decision": {"<the exact decision object passed to --decision>": "..."},
 "report": {"delivery_manifest_sha256": "<64 hex>",
            "workflow_head_sha256": "<64 hex>"}}
```

| Field | Rule |
|---|---|
| top level, `agent`, `capture`, `report` | Closed field sets; extra or missing fields reject |
| `agent.kind` | One of `claude-code`, `gemini-cli`, `cursor`, `generic-cli`, `generic-http`, `other`. `codex` is rejected: Codex operators retain the native session journal instead |
| `agent.version` | Nonblank string up to 128 characters, no leading or trailing space, no control, bidirectional-control or Unicode line-separator characters; `unknown` is allowed |
| `capture.method` | `operator-transcribed` (the agent copied the words from its own conversation). `host-hook` is a reserved name and is rejected (`operator-message-capture-method-not-yet-supported`) until a hook implementation ships |
| `capture.captured_at` | `YYYY-MM-DDTHH:MM:SS[.ffffff]` followed by `Z` or `±HH:MM`; at most 10 minutes in the future |
| `user_text` | Nonblank, at most 65536 characters. Tab, line feed and carriage return are allowed; other C0/C1 controls (including NUL), DEL, bidirectional controls (U+061C, U+200E, U+200F, U+202A–U+202E, U+2066–U+2069) and U+2028/U+2029 reject |
| `decision` | The exact decision object given to `--decision` (type-strict JSON equality); its `user_text` must equal `user_text` |
| `report` | Lowercase sha256 values equal to the current delivery manifest and its workflow head |

The file must be a regular file (a symbolic link or directory rejects), strict
UTF-8 without a byte-order mark, at most 256 KiB, with no duplicate keys,
non-finite numbers, escaped lone surrogates or excessive nesting. This bounded,
no-symlink read applies only to the operator source; the native-codex and
ProjectHost reads are unchanged. Each failure has its own stable
`operator-message-*` reason.

## Command

```text
python -m stage2_workflow human-record --run <run> --delivery <delivery> \
  --manifest-sha256 <delivery manifest sha256> --decision <decision.json> \
  --message-log <operator-user-message file> --message-index 0 \
  --action-id <unique id> --output <new dir> --expected-head <head> \
  --input-origin operator-user-message --expected-message-sha256 <file sha256>
```

`--expected-message-sha256` is required for this origin. It must be the sha256 of
the exact file bytes written as 64 **lowercase** hexadecimal characters. A wrong
format reports `operator-message-receipt-format`; a different value reports
`operator-message-receipt-mismatch`. Compute it on the final file:

| Platform | Command |
|---|---|
| Linux | `sha256sum operator-user-message.json` |
| macOS | `shasum -a 256 operator-user-message.json` |
| Windows PowerShell 5.1 | `(Get-FileHash operator-user-message.json -Algorithm SHA256).Hash.ToLower()` |

`sha256sum` and `shasum` print the hash followed by the file name; pass only the
first column. `Get-FileHash` prints uppercase hexadecimal, so lowercase it. In Windows
PowerShell 5.1, `Out-File` and `>` write UTF-16 by default and
`Set-Content -Encoding UTF8` adds a byte-order mark; both change the bytes and
are rejected. Write the file with an editor or tool that writes UTF-8 without a
BOM, then hash that exact file.

`--message-index` must be 0. Without `--input-origin` the command behaves
exactly as before (`native-codex`). The CLI does not accept
`projecthost-ui-submission`; only the ProjectHost server library records that
origin. The existing decision, recommendation, current-version, scope-change and
source checks remain mandatory. An identical repeated request reuses the
retained record; different bytes for the same action ID reject.

## Record and trust boundary

The interaction record has `schema_version` 1.2.0 and
`input_origin = {kind: operator-user-message, agent_kind, agent_version,
capture_method, captured_at, human_identity: not-established,
message_authenticity: operator-attested-not-verified}`. The action settings are
`{contract: stage2-human-interaction, version: 1.2.0, input_origin:
operator-user-message}`. `identity_authenticated` and `execution_authorized`
remain false. `human_selection` is still `recorded`; the origin field, not that
flag, says the selection is operator-attested.

The Harness checks the file bytes, the externally supplied hash, the closed
structure, the exact quote, the decision and the report binding. It checks no
native session journal. Whether the words came from the user, whether a person
wrote them, and what they mean are not established; the operator attests them.

**Never wrap a user's words in a Codex-shaped journal line.** That would claim a
native journal check that never happened. Use this origin instead; a
Codex-shaped line is rejected by this parser, and an operator file is rejected by
the native parser.

Planning1.2 retains `operator-user-message.json` and `input_origin`, and uses
`operator_message_sha256` instead of `native_user_message_sha256`. The inspector
reparses the retained file (including its report and decision binding and
`message_index` 0), rebuilds the origin and the record, and rejects relabelled
versions, edited origins or replaced files even when the outer package manifest
is rehashed. The Stage3 receiver carries `input_origin` unchanged. The
ProjectHost-only Stage3 direction-intent route still rejects this origin.

## Comparison of sources

| Source | Who uses it | Checked by the Harness | Not established | Record |
|---|---|---|---|---|
| `native-codex` | Codex operator | Journal row role is user, exact text, file bytes | Actual person | 1.0.0 |
| `projecthost-ui-submission` | ProjectHost page (server library only) | Request bytes, project, input version and report bindings | Actual person | 1.1.0 |
| `operator-user-message` | Any other agent operator | File bytes and external hash, closed structure, exact text and decision, report binding | That the user said it; actual person | 1.2.0 |

Trust ordering: `projecthost-ui-submission` ≈ `native-codex` >
`operator-user-message`. All three keep `identity_authenticated=false`.
Operator-attested decisions are not subject artifacts for any formal evaluation.

## Why Claude Code session files are not parsed

Claude Code documents its local session transcripts as an internal format that
can change between versions, not a stable interface
(https://code.claude.com/docs/en/sessions.md, checked 2026-11-30). Parsing it
would bind audit records to an unstable format. This contract therefore uses an
explicit operator file with an external hash.

## Stage3 plan decisions

`python -m stage3_plan record-plan-decision` accepts the same source with
`--message-origin operator-user-message --expected-message-sha256 <sha256>`
(`--message` is an alias of `--native-message`; `--message-index` must be 0).
The file uses the same rules with `kind = Stage3OperatorUserMessage`,
`decision` equal to the `--decision` value (`confirm`, `revise` or `defer`), and
`report = {plan_manifest_sha256, review_sha256}` equal to the plan package and
semantic review being decided. The two stage kinds have different binding
fields, so a file written for one stage cannot satisfy the other.

The record is Stage3PlanDecision1.1.0 with `input_origin`,
`operator_message_sha256` instead of `native_user_message_sha256`, the retained
`operator-user-message.json`, and `decision_status =
decision-recorded-operator-attested`. Its `authority_note` states that no native
session journal was checked. A trusted host verifier callback is rejected for
this source. Native Stage3PlanDecision1.0.0 records are unchanged.

Lineage is also enforced: when the saved plan's admitted intake carries an
operator-attested Stage2 selection (`input_origin.kind = operator-user-message`),
`record_plan_decision` rejects a trusted host verifier even for a native decision
message. Such a plan therefore never reaches `host-verified` or `plan-confirmed`
through this API; a native decision on it without a verifier is still recorded as
`decision-recorded-pending-host-verification`.

## Known limitations

- `host-hook` is only a reserved name and is rejected until a hook ships.
- Hebrew or Arabic original text that contains bidirectional control marks such
  as U+200E (LRM), U+200F (RLM) or U+061C (ALM) is rejected as written; the
  parser does not distinguish legitimate directional marks from spoofing.
- `captured_at` must use an uppercase `T` and an uppercase `Z` or a `±HH:MM`
  offset, for example `2026-11-30T00:00:00Z`; a lowercase `z` (allowed by
  RFC 3339) is rejected. Whether to relax either rule is a separate decision.
- The bundled Stage3 plan-review readback page reads only native
  Stage3PlanDecision1.0.0 records; it fails closed for operator-attested
  decisions.
- A native Stage3PlanDecision1.0.0 record on an operator-lineage plan does not
  itself name that lineage; it is visible in the plan package's `request.json`
  intake. The plan report does not display the origin either.
- Stage3 evaluation request builders do not yet check or bind the origin.
- The contract grants no execution authority. Transport authorization and actual
  agent operation require their own acceptance evidence.
