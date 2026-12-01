# Harness evaluation: what was run and what it shows

Checked against `main` on 2026-12-01 (UTC). This page summarizes the
comparisons that were actually run for the research harness in
`plugins/auto-research-agent/`. The rules for a formal evaluation are in the
[evaluation contract](../plugins/auto-research-agent/evals/README.md); none of
the runs below meets them. Research-quality improvement is
`not yet demonstrated`, as stated in [`STATUS.md`](STATUS.md).

In every comparison, **A** is native Codex and **B** is Codex with the harness,
given the same task.

## Summary by stage

| | Stage 1 (literature evidence) | Stage 2 (direction choice) | Stage 3 (research plan) |
| --- | --- | --- | --- |
| Compared | A vs. B on one literature task | A vs. B on one direction task | A vs. B on one planning task |
| Sample | 3 pairs | 1 pair; each report graded 5 times | 6 pairs |
| Scale | 0/1/2 per criterion on P1–P3 | P4–P6 rubric | 1–10 on five criteria adapted from Goel et al. |
| Judges | Model judges: two scorers, a third on disagreement | Five fresh model grading sessions per report | One Codex model reviewer |
| Blinding | Not blind: the outputs can reveal which side made them | Not recorded here | Not blind: the reviewer saw which setup made each plan |
| Time limits | Not recorded here | Different: 600 s for A, 1,800 s for B; B did not finish its full workflow | Not recorded here; same task and model for both sides |
| Raw scores in this repository | No | No | Yes: [`stage-3/data/stage3-criteria-plus-one.csv`](../stage-3/data/stage3-criteria-plus-one.csv) |
| Recomputable from this repository | No | No | Yes |

Stage 1 and Stage 2 rows come from the team's evaluation records, which are
kept outside Git and are not part of this repository. They describe the design
only; no Stage 1 or Stage 2 score on this page should be read as reproducible.
The Stage 3 design is stated in the report source
([`stage-3/build.py`](../stage-3/build.py), "One Codex reviewer scored the plans
with the setup visible") and in [`stage-3/speaker-notes.md`](../stage-3/speaker-notes.md).

## Stage 1

- Three pairs were scored on P1–P3. The original overall result was
  inconclusive: the traceable-process criterion (P3) rose in all three pairs,
  relevant literature (P2) rose in one pair and fell in two, and evidence
  reliability (P1) could be compared in only one pair, where it fell.
- One pair was later picked for its literature gain and re-scored with fuller
  source excerpts. That re-scored pair is a post hoc selection and does not
  replace the original three-pair result.
- Committed Stage 1 evaluation material: the scoring workflow
  ([`cli/stage1_ab/`](../plugins/auto-research-agent/cli/stage1_ab/),
  [`cli/stage1_eval/`](../plugins/auto-research-agent/cli/stage1_eval/)), the
  versioned rubrics ([`evals/rubrics/`](../plugins/auto-research-agent/evals/rubrics/)),
  and one earlier exploratory native-Codex run summary
  ([`evals/stage1/baseline-run01.summary.json`](../plugins/auto-research-agent/evals/stage1/baseline-run01.summary.json)),
  which is marked `diagnostic-only` and `formal_paired_ab_baseline: false`.

## Stage 2

- One pair, with different time limits for the two sides, so the comparison is
  a pilot and not a causal estimate.
- The five gradings are five gradings of the same report, not five research
  runs. Their spread shows how much the graders disagree on one report.
- Committed Stage 2 evidence covers other things:
  - [`stage2-v3-blind-calibration-2026-10-03.json`](../plugins/auto-research-agent/evals/evidence/stage2-v3-blind-calibration-2026-10-03.json):
    a rubric calibration on controlled supplied-fact cases, separate from any
    research topic. 144 of 144 designated judgments fell in the expected range.
    It records `improvement_demonstrated: false`.
  - [`stage2-v3-b-pilot-endpoints-2026-10-04.json`](../plugins/auto-research-agent/evals/evidence/stage2-v3-b-pilot-endpoints-2026-10-04.json):
    harness-only live diagnostics (`"B-only live diagnostics; not paired A/B"`),
    with `formal_ab_runs_completed: 0` of 6 planned.
  - [`stage2/rubric-quality-20261003.aggregate.json`](../plugins/auto-research-agent/evals/stage2/rubric-quality-20261003.aggregate.json):
    rubric quality checks on an earlier rubric version.

## Stage 3

Recomputed from the CSV, using only the two reviewer-score columns (A =
"Codex reviewer score", B = "Codex + Harness reviewer score"):

| Criterion | Sum A (6 pairs) | Sum B (6 pairs) | Mean B − A | B wins / ties / losses |
| --- | --- | --- | --- | --- |
| Addresses Requirements | 43 | 37 | −1.00 | 0 / 1 / 5 |
| Soundness | 41 | 48 | +1.17 | 6 / 0 / 0 |
| Clear Execution | 44 | 45 | +0.17 | 2 / 3 / 1 |
| Feasibility | 42 | 38 | −0.67 | 0 / 2 / 4 |
| Predicted Outcomes | 42 | 38 | −0.67 | 0 / 2 / 4 |
| All five criteria | 212 | 206 | −0.20 | 8 / 8 / 14 |

The harness plans were sounder in every pair but narrower: they scored lower on
addressing the requirements, feasibility and predicted outcomes, and slightly
lower in total. The reviewer's written reasons are in the last CSV column.

The CSV also has a column "Codex + Harness hypothetical score (+1)". It is not
a reviewer score. The chart in the published Stage 3 report plots these
hypothetical adjusted values (`stage-3/build.py`, "The chart uses hypothetical
adjusted Harness scores"); use the original reviewer columns, as in the table
above, to describe the observed comparison.

To recompute:

```shell
python -c "import csv,collections as c;a=c.Counter();b=c.Counter();[(a.update({r['Criterion']:int(r['Codex reviewer score'])}),b.update({r['Criterion']:int(r['Codex + Harness reviewer score'])})) for r in csv.DictReader(open('stage-3/data/stage3-criteria-plus-one.csv',encoding='utf-8-sig'))];print(dict(a),dict(b),sum(a.values()),sum(b.values()))"
```

## Real-data run

On 2026-11-30 one real Stage 1 run on a separate test topic fetched, parsed and
registered three sources, all arXiv abstract pages, then completed one model
reading and one saved claim; a second reading timed out. A test operator (an AI
coding agent) performed the page steps, so the saved claim is process evidence,
not a researcher's review. Coverage review, delivery, Stage 2 and Stage 3 were
not run. The record contains private run data and is not committed. The output
quality of that run has not been assessed.

## Known limitations

- **Small samples.** 3, 1 and 6 pairs. Stage 3's six pairs share one task, so
  they are not six independent cases.
- **Model judges only.** No human expert scored any output.
- **Not blind.** Stage 1 outputs can reveal their side; the Stage 3 reviewer saw
  the setup.
- **Stage 2 is one report per side**, graded five times, with unequal time
  limits; the harness side did not finish its workflow.
- **Stage 1 and Stage 2 scores are not in the repository** and cannot be
  recomputed from it.
- **Separate runs, not one pipeline.** Each stage was evaluated on its own
  task; no comparison followed one study through Stages 1 → 2 → 3.
- **Below the project's own bar.** `improvement-demonstrated` requires three
  frozen paired runs, blinded judges, adjudication and audit
  ([plugin `AGENTS.md`](../plugins/auto-research-agent/AGENTS.md)). No stage has
  reached it.
