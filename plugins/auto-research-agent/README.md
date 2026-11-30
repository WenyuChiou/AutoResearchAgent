# AutoResearchAgent research plugin

The experimental [generic Stage 2 to Stage 3 planner](references/stage3-scientific-planning.md)
adds opt-in candidate scientific arguments and a no-tool planning callback after
a version-bound human selection. It maps each scientific question to evidence,
resources, design, analysis and result interpretation. Structural checks,
semantic review and human plan confirmation remain separate; all results are
unrun and `execution_authorized=false`. Synthetic tests establish implementation
behavior only. Live execution, scientific quality and the historical manual-v1
receiver remain unverified. HTML/UI integration is deferred.

Stage 2 now has an experimental [fixed-candidate checker](references/stage2-directions.md)
and the `stage2-directions` skill. Given a confirmed brief, sources and candidates,
it validates supplied assessments, preserves revisions and exports a prehuman
choice package. It does not generate directions autonomously or establish scientific
validity. The separate [P4-P6 evaluator](references/stage2-evaluation.md) remains
offline and implementation-only. Research-quality improvement is not yet demonstrated.
The historical `evals/stage-registry.v1.json` predates this separate v2 slice;
current Stage 2 capability status is recorded in `evals/capability-metric-map.stage2-v2.json`.
The [Stage 1 researcher deliverable](references/stage1-research-deliverable.md)
enters Stage 2 through an explicit hash-bound v2 handoff. It preserves structured
paper metadata, classifications, roles, findings, claims, source status and exact
source bytes in a private outside-Git seed. Importing evidence does not generate
candidates or authorize Stage 2 execution.

Native Codex search, browsing, reasoning and tool choice remain available.
The research-hub adapter is optional; a native search need not be repeated to
produce a CLI ledger. Saved native actions can establish execution while unseen
results remain unknown. Scientific quality is judged by the same rubric for both
conditions. The [v3.1 evaluator guide](evals/stage1/EVALUATOR_V3_1.zh-TW.md)
explains source acquisition, span-bound judging and verified recovery; these
implementation changes do not yet demonstrate A/B improvement.

The plugin can be discovered and its skill loaded by Codex. It now includes an
experimental [saved-observation ledger](references/stage1-ledger.md), with local
extraction, validation, decision history, conservative readiness and checkpoint.
The experimental [retrieval adapter](references/stage1-retrieval.md) wraps the
public research-hub CLI and preserves raw audit evidence, partial failures and
pre-merge discovery paths. Authenticated identity verification remains a separate
source review. An unmerged development dependency cannot pass the coverage gate.
The [source observation interface](references/stage1-source-evidence.md) records
caller-attested reads, raw/text lineage and explicit failures for a discovered
work/version. It reuses the ledger; acquisition remains the public reader's job.
Installation does not establish a complete
Stage 1 research run.

The experimental [coverage compiler](references/stage1-coverage.md) freezes an
authored question decomposition and its unexecuted query families before search.
Saved execution rounds bind exact queries to that plan and reject failed,
missing or truncated results as evidence of search completion. The operational
gate checks reviewed cluster evidence, recent search, verified closest-work
attestations, citation expansion and two complete rounds with no newly qualified
works. It preserves human requests and cannot turn missing evidence into verified
evidence when a human accepts stopping. A sufficient synthetic stop is not a
completed live run or evidence of scientific-quality improvement.

The [input exporter](references/stage1-export.md) freezes a validated run and
recomputable P1-P3 inputs for independent evaluation. It retains unknown audit,
usage and cost fields explicitly; it does not award scientific scores.
Its separate `replay-artifacts` command verifies saved evidence on another host
without asserting that host has the original pinned runtime. Normal validation,
execution and resume continue to require the exact runtime attestation.
An optional saved public execution capture adds replayable tool and token
observations with an explicit invocation scope.

The [researcher-deliverable contract](references/stage1-research-deliverable.md)
now defines the separate editable literature report, bibliography, classified
metadata, provenance and lawfully accessible paper package required for a
completed Stage 1 run. The PR contract requires explicit report, source-binding,
access-state, lawful-access and Japan-pilot evidence. The experimental
[`stage1_deliverable` CLI](cli/stage1_deliverable/README.md) builds and replays
editable reports from canonical records and pinned public source receipts.
It preserves access failures, rejects edited views and keeps private packages
outside Git. It remains implementation-only; full Japan pilot acceptance and
scientific improvement are not yet demonstrated. `stage1_export` remains the
separate evaluator-input bundle.

At each checkpoint, `coverage_and_stop.md` shows the saved cluster counts,
reviewed candidates, recent status, round yields, failures and unresolved work.
Its bounded tables reuse the existing report; they do not make new judgments.

## Install from this checkout

From the repository root, use the public Codex CLI:

```shell
codex plugin marketplace add .
codex plugin add auto-research-agent@auto-research-agent-local
```

Start a new Codex session after installation. The skill is
`auto-research-agent:stage1-literature`. The marketplace source resolves relative
to the repository root. This plugin uses the root Agent Plugins v1 manifest
supported by this checkout, not the legacy `.codex-plugin` manifest layout.

### Claude Code and other agents

Claude Code can load this plugin directly from the checkout, or from the
repository's `.claude-plugin/marketplace.json`:

```shell
claude --plugin-dir plugins/auto-research-agent
```

```text
/plugin marketplace add .
/plugin install auto-research-agent@auto-research-agent-local
```

The skills are then `/auto-research-agent:stage1-literature` and
`/auto-research-agent:stage2-directions`. Agents that read `.agents/skills/`
can use the folders under `skills/` (untested on those agents). The offline
commands under `cli/` work from any agent that can run a shell. Read the
[operator guide](references/operator-guide.md) first: it lists each command,
which ones need the Codex runtime, which decisions only the user can make, and
the evidence limits for a non-Codex operator. A non-Codex operator's work is
offline registration-level evidence, not eligible for formal A/B, and the
Harness's effect for such an operator is Unknown. The
[design summary](references/agent-neutral-design.md) gives the background.

## Regression checks

The supported test runtime is Python 3.11 and Codex CLI 0.153.0. The loading test
uses actual `plugin/list` and `plugin/read` JSON-RPC calls against `codex
app-server`; it does not implement a substitute loader. It copies only this
plugin and marketplace into a disposable repository and isolates the Codex
home, without installing into the operator's profile or making model calls.

```shell
uv run --no-project --python 3.11 --with-requirements plugins/auto-research-agent/requirements-test.txt python -m unittest discover -s plugins/auto-research-agent/tests -v
```

Set `CODEX_TEST_BIN` to an alternate executable path when needed. Set
`STAGE1_TEST_EVIDENCE_DIR` to retain the RPC transcript and server stderr.
The CLI test version is recorded explicitly; passing it does not establish
that an arbitrary other Codex version can load the plugin.

The [shared contracts](references/stage-contracts.md) describe all six research
stages. Their tests exercise valid records, malformed references, missing
fields, version rejection, human authorization and blocked stop decisions.
The local ledger validator checks artifact integrity and replay consistency.
The readiness gate reports an operational decision from saved source reviews;
its validator does not judge scientific truth or establish exhaustive coverage.

The [evaluation contract](evals/README.md) freezes the primary P1-P9 scorecard
and operationalizes Stage 1 P1-P3 without committing benchmark answer keys.
Routine CI validates only schemas and synthetic examples. Paired live A/B runs
use the separately controlled frozen benchmark bundle.

All contributors must follow [CONTRIBUTING.md](CONTRIBUTING.md). Every new
skill, tool, validator or gate must declare its target metrics and tests in the
[capability metric map](evals/capability-metric-map.v1.json).

Codex contributors must also follow the plugin-scoped [AGENTS.md](AGENTS.md),
which fixes the required reading order and delivery responsibilities. The
[readiness and team workflow](evals/READINESS_AND_TEAM_WORKFLOW.zh-TW.md)
separates instruction readiness, evaluation readiness, an executable Stage
harness, and a demonstrated live A/B improvement.
