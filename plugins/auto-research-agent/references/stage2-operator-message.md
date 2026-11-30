# Operator-attested Stage2 user message

This opt-in contract adds a third, agent-neutral source for a recorded human
decision: `input_origin=operator-user-message`. It produces
Stage2HumanInteraction1.2.0 and Stage2ToStage3PlanningPackage1.2.0. Native Codex
message1.0.0 and ProjectHost submission1.1.0 remain unchanged, byte for byte.

Use it when the operating agent is not Codex (for example Claude Code, Gemini
CLI or Cursor) and no ProjectHost page submitted the choice. The agent writes the
user's exact words into a closed JSON file, computes the file's sha256, and passes
both to `human-record`. The Harness then knows only what the operator attested.

## File: Stage2OperatorUserMessage1.0.0

The retained file is `operator-user-message.json`:

```json
{"kind": "Stage2OperatorUserMessage", "schema_version": "1.0.0",
 "agent": {"kind": "claude-code", "version": "unknown"},
 "capture": {"method": "operator-transcribed",
             "captured_at": "2026-11-30T00:00:00+00:00"},
 "user_text": "<the user's exact words>",
 "report": {"delivery_manifest_sha256": "<64 hex>",
            "workflow_head_sha256": "<64 hex>"}}
```

| Field | Rule |
|---|---|
| top level, `agent`, `capture`, `report` | Closed field sets; extra or missing fields reject |
| `agent.kind` | One of `claude-code`, `gemini-cli`, `cursor`, `generic-cli`, `generic-http`, `other`. `codex` is rejected: Codex operators retain the native session journal instead |
| `agent.version` | Nonblank printable string up to 128 characters; `unknown` is allowed |
| `capture.method` | `operator-transcribed` (the agent copied the words from its own conversation) or `host-hook` (a host hook wrote them at submission) |
| `capture.captured_at` | ISO 8601 time with a timezone |
| `user_text` | Nonblank, at most 65536 characters; must equal the decision's `user_text` exactly |
| `report` | Lowercase sha256 values equal to the current delivery manifest and its workflow head |

The file must be strict UTF-8 without a byte-order mark, at most 256 KiB, with no
duplicate keys, non-finite numbers, escaped lone surrogates or excessive nesting.
Each failure has its own stable `operator-message-*` reason.

## Command

```text
python -m stage2_workflow human-record --run <run> --delivery <delivery> \
  --manifest-sha256 <delivery manifest sha256> --decision <decision.json> \
  --message-log <operator-user-message file> --message-index 0 \
  --action-id <unique id> --output <new dir> --expected-head <head> \
  --input-origin operator-user-message --expected-message-sha256 <file sha256>
```

`--expected-message-sha256` is required for this origin and must equal the file
bytes. `--message-index` must be 0. Without `--input-origin` the command behaves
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
remain false.

The Harness checks the file bytes, the externally supplied hash, the closed
structure, the exact quote and the report binding. It checks no native session
journal. Whether the words came from the user, whether a person wrote them, and
what they mean are not established; the operator attests them.

**Never wrap a user's words in a Codex-shaped journal line.** That would claim a
native journal check that never happened. Use this origin instead; a
Codex-shaped line is rejected by this parser, and an operator file is rejected by
the native parser.

Planning1.2 retains `operator-user-message.json` and `input_origin`, and uses
`operator_message_sha256` instead of `native_user_message_sha256`. The inspector
reparses the retained file, rebuilds the origin and the record, and rejects
relabelled versions, edited origins or replaced files even when the outer package
manifest is rehashed. The Stage3 receiver carries `input_origin` unchanged. The
ProjectHost-only Stage3 direction-intent route still rejects this origin.

## Comparison of sources

| Source | Who uses it | Checked by the Harness | Not established | Record |
|---|---|---|---|---|
| `native-codex` | Codex operator | Journal row role is user, exact text, file bytes | Actual person | 1.0.0 |
| `projecthost-ui-submission` | ProjectHost page (server library only) | Request bytes, project, input version and report bindings | Actual person | 1.1.0 |
| `operator-user-message` | Any other agent operator | File bytes and external hash, closed structure, exact text, report binding | That the user said it; actual person | 1.2.0 |

Trust ordering: `projecthost-ui-submission` ≈ `native-codex` >
`operator-user-message` with `host-hook` > `operator-user-message` with
`operator-transcribed`. All three keep `identity_authenticated=false`.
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
The file uses the same rules with `kind = Stage3OperatorUserMessage` and
`report = {plan_manifest_sha256, review_sha256}` equal to the plan package and
semantic review being decided. The two stage kinds have different binding
fields, so a file written for one stage cannot satisfy the other.

The record is Stage3PlanDecision1.1.0 with `input_origin`,
`operator_message_sha256` instead of `native_user_message_sha256`, the retained
`operator-user-message.json`, and `decision_status =
decision-recorded-operator-attested`. Its `authority_note` states that no native
session journal was checked. A trusted host verifier callback is rejected for
this source, so it can never reach `host-verified` or `plan-confirmed`. Native
Stage3PlanDecision1.0.0 records are unchanged.

## Known limitations

- `host-hook` is only an enumerated value. No hook implementation ships with the
  plugin; a file labelled `host-hook` is still operator-supplied bytes.
- The bundled Stage3 plan-review readback page reads only native
  Stage3PlanDecision1.0.0 records; it fails closed for operator-attested
  decisions.
- The contract grants no execution authority. Transport authorization and actual
  agent operation require their own acceptance evidence.
