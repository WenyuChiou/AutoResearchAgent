# Agent-neutral Harness: design summary

Status: design note. Only the operator entry (Claude Code manifests, the
[operator guide](operator-guide.md) and conditional skill sections) exists in
this release. Everything under "Engine adapter" and later is a plan, not code.
Nothing here claims that the Harness improves research for any agent other
than Codex; that is Unknown and has no evaluation evidence.

## 1. Two roles

- **Operator**: an agent that follows the skills and runs the offline commands
  to register literature, check directions and export reports. The commands
  record and verify; they never call a model and do not care who runs them.
- **Engine**: the model the Harness itself asks to read, think or write a plan,
  such as page model reading, Stage 3 planning or an independent judge. The
  Harness must hand it a task and keep proof of what it did.

| | Today | After the operator entry (this release) | After engine adapters (planned) |
|---|---|---|---|
| Codex as operator | works | works, unchanged | works, unchanged |
| Other agent as operator | can run commands; no install entry or guide; human decisions only readable from Codex logs | install entry and a guide; human decisions still need a Codex log line or the page | a source for human decisions that does not depend on any agent's log format |
| Codex as engine | works, the only engine | unchanged | one provider among several |
| Other model as engine | refused at start | refused | no-tool single calls first, tool-using runs later |
| Formal evaluation | defined only for Codex with a pinned model | unchanged | a new agent needs a new evaluation plan; results of different agents never share a comparison table |

## 2. Engine adapter: six capability surfaces

Existing Codex code is wrapped, not rewritten. New providers are added beside
it with their own receipt format and replay verifier. A provider may lack a
surface, but it must say so and the caller must fail closed.

1. **Process channel.** Start a subprocess, keep its raw output byte for byte
   with a hash, record exit status and clean up the process tree. Any failure
   is a failed unit; no retry, no repair of the saved bytes.
2. **Single no-tool call (`call_text`).** One prompt in, one answer out, with
   the full request and the raw response retained, proof that no tool was
   available, an identity record, usage and any remote request id. The final
   text is re-derived from the retained raw bytes, never trusted from a summary.
3. **Tool-using agent run (`run_agent`).** For Stage 2 live research and page
   conversation. The receipt holds the full event stream, a normalized trace,
   and the read-back tool list and permission mode. Where a provider cannot
   report sandbox state, the receipt says which weaker evidence was used
   (tool list plus before/after file diff) and is labelled differently.
4. **Human input.** A closed set of input origins, each with its own parser,
   retained file name, record version and a sentence naming what was and was
   not checked. Existing origins: native Codex log line, page submission.
   Planned: an operator-supplied message file whose hash is given separately on
   the command line, recorded as "operator-attested, not verified". No origin
   may imitate another, and none claims to authenticate a human.
5. **Identity, account and quota probe.** Each item is `known`, `unknown` or
   `unsupported` with evidence. `unknown` is never treated as "enough".
6. **Receipt and replay verification.** Verifiers are registered by receipt
   kind. An unknown kind is rejected. Replay re-derives results from retained
   raw bytes and checks request, response and identity hashes.

## 3. Runtime identity record

Frozen into every receipt and every evaluation plan.

| Field | Meaning |
|---|---|
| `provider_kind` | closed list, for example `codex`, `claude-code`, `anthropic-api`, `generic-cli`, `generic-http` |
| `adapter_version` | version of the adapter contract |
| `agent_version` | program version; operator-declared values are marked `self-declared` |
| `model` | the model actually used, from the provider's own report where it gives one, else `unknown` |
| `reasoning` | requested reasoning effort, or `unknown` |
| `locks` | pinned objects (executable, settings file, plugin manifest) with sha256 |
| `credential_source` | where the credential came from; never the credential |
| `identity_strength` | `pinned-executable`, `remote-declared` or `self-declared` |

A provider weaker than `pinned-executable` may be used day to day. It may not
enter a formal evaluation that requires a pinned subject unless the plan
explicitly accepts that strength.

## 4. Trust and evaluation rules

1. Record honestly: every model call receipt names `provider_kind`, `model`,
   `reasoning` and the identity hash. No Codex field names for other providers.
2. No mixing: an evaluation plan freezes provider, agent version, model and
   reasoning. Any run that differs is rejected, and a comparison across two
   plans with different values refuses to produce a table.
3. Existing conclusions stay as they are: the Codex evaluation code, its fixed
   model constants and committed evidence are not edited. A new agent gets a new
   plan version and a new runner entry.
4. Operator-level evidence has a ceiling: a non-Codex operator's searches and
   readings have no native receipt, and an operator-attested human message is
   weaker than a native or page-submitted one. Neither is a valid subject of a
   formal A/B.
5. Effect claims: until an evaluation for a given agent has run, the only
   allowed statement is "this agent can operate the Harness".
6. Plugin bytes are part of the treatment: adding files under the plugin
   directory changes its tree hash, which evaluation locks pin. This holds for
   every plugin change, including the operator entry.

## 5. Roadmap

- **Step 1, operator entry** (this release): Claude Code plugin manifest and
  marketplace entry, operator guide, conditional "other hosts" sections in the
  two skills, static and smoke tests. Next in this step: an operator-message
  human-input origin for Stage 2, then Stage 3.
- **Step 2, no-tool engine calls**: adapter skeleton and a registry that rejects
  unknown receipt kinds; a Claude Code headless provider and an API provider;
  Stage 3 and Stage 1 page wiring; one real smoke run needing credentials and
  an explicit spending decision.
- **Step 3, tool-using engines and evaluation**: `run_agent`, page conversation,
  and an evaluation plan for any new agent, which is a research-design decision.

## 6. Sources checked on 2026-11-30

These were read through a document-fetch tool that rewrites page content, so
re-check exact field spellings against the page before relying on them. "Not
found" means not found that day, not that it does not exist.

- Claude Code plugin manifest and layout: https://code.claude.com/docs/en/plugins-reference.md
- Claude Code marketplace file: https://code.claude.com/docs/en/plugin-marketplaces.md
- Claude Code skills and plugin skill naming: https://code.claude.com/docs/en/skills.md
- Claude Code CLI flags and headless mode: https://code.claude.com/docs/en/cli-reference.md , https://code.claude.com/docs/en/headless.md
- Claude Agent SDK event fields: https://code.claude.com/docs/en/agent-sdk/typescript.md
- Claude Code hooks (`UserPromptSubmit`): https://code.claude.com/docs/en/hooks.md
- Claude Code sessions and config directory; the session log line format is stated to be internal and not a stable contract: https://code.claude.com/docs/en/sessions.md
- Claude Code authentication and `claude auth status`: https://code.claude.com/docs/en/authentication.md
- Claude Code sandboxing (no headless read-back of sandbox state found): https://code.claude.com/docs/en/sandboxing.md
- Anthropic Messages API: https://platform.claude.com/docs/en/api/messages/create.md
- Gemini CLI reference, configuration, skills: https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/cli-reference.md , https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/skills.md
- Cursor CLI headless mode and output format: https://cursor.com/docs/cli/headless , https://cursor.com/docs/cli/reference/output-format
- Cursor skills: https://cursor.com/docs/context/skills
- Agent Skills open format: https://agentskills.io/home
- OpenAI-compatible chat API reference: https://developers.openai.com/api/reference/resources/chat

Facts relied on: Claude Code needs only `name` in the plugin manifest; a
marketplace lists plugins with a relative `source` and no `..`; `claude plugin
validate` and `--plugin-dir` exist; skills called from a plugin are prefixed
with the plugin name. Not found: a stable user-message log format for Claude
Code, a headless read-back of sandbox state, a quota query for subscription
accounts.
