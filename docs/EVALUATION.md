# Harness evaluation: what was run and what it shows

Checked against `main` on 2026-12-01 (UTC). This page summarizes the
comparisons that were actually run for the research harness in
`plugins/auto-research-agent/`. The rules for a formal evaluation are in the
[evaluation contract](../plugins/auto-research-agent/evals/README.md); none of
the runs below meets them. Research-quality improvement is
`not yet demonstrated`, the same wording as [`STATUS.md`](STATUS.md) (a page
last updated 2026-10-30 that describes one Stage 2 change from that time).

In every comparison, **A** is native Codex and **B** is Codex with the harness,
given the same task.

## Summary by stage

| | Stage 1 (literature evidence) | Stage 2 (direction choice) | Stage 3 (research plan) |
| --- | --- | --- | --- |
| Compared | A vs. B on one literature task | A vs. B on one direction task | A vs. B on one planning task |
| Sample | 3 pairs | One saved report per side (see the Stage 2 section for the two slide versions) | 6 pairs |
| Scale | 0/1/2 per criterion on P1–P3 | 1–10 per criterion on P4–P6 | 1–10 on five criteria adapted from Goel et al. |
| Judges | Two independent model raters plus an adjudicator | Not verified item by item (see below) | One Codex model reviewer |
| Blinding | Not blind: the outputs can reveal which side made them | Not verified | Not blind: the reviewer saw which setup made each plan |
| Time limits | Not recorded here | A 600 s; B 1,800 s plus supplementary steps (October slides; original records not obtained) | Not recorded here; same task and model for both sides |
| Where the results are | [PR #62 comment](https://github.com/WenyuChiou/AutoResearchAgent/pull/62#issuecomment-5919124269) and two GitHub releases (below) | October 2026 review slides, outside Git | [`stage-3/data/stage3-criteria-plus-one.csv`](../stage-3/data/stage3-criteria-plus-one.csv) |
| Raw scores in this repository | No | No | Yes |
| Recomputed on this page | No | No (raw scores not obtained) | Yes |

The Stage 3 design is stated in the report source
([`stage-3/build.py`](../stage-3/build.py), "One Codex reviewer scored the plans
with the setup visible") and in [`stage-3/speaker-notes.md`](../stage-3/speaker-notes.md).

## Stage 1

- **Public sources.** The three-pair result is published in
  [this PR #62 comment](https://github.com/WenyuChiou/AutoResearchAgent/pull/62#issuecomment-5919124269),
  in the release
  [`stage1-exploratory-results-2026-09-30`](https://github.com/WenyuChiou/AutoResearchAgent/releases/tag/stage1-exploratory-results-2026-09-30)
  (slides, report and paired/criterion tables as a ZIP), and in the closeout
  release [`stage1-freeze-2026-10-01`](https://github.com/WenyuChiou/AutoResearchAgent/releases/tag/stage1-freeze-2026-10-01).
  These files are not committed to this repository, and this page does not
  recompute them.
- **Result as published.** The overall comparison is inconclusive. P3
  (auditability) improved in 3 of 3 pairs; P2 (literature backbone) improved
  in 1 pair and regressed in 2; P1 (evidence reliability) regressed in 1 pair
  and was inconclusive in 2, because unknown evidence is kept as a range rather
  than scored as zero. The PR comment notes that formally frozen pairs remain
  0 of 3, so these are exploratory pairs.
- **Post hoc example.** One pair (R01) was later picked for its literature gain
  and re-scored with fuller source excerpts. The freeze release states that
  this example "is not the study average".
- **Committed Stage 1 evaluation material:** the scoring workflow
  ([`plugins/auto-research-agent/cli/stage1_ab/`](../plugins/auto-research-agent/cli/stage1_ab/),
  [`plugins/auto-research-agent/cli/stage1_eval/`](../plugins/auto-research-agent/cli/stage1_eval/)),
  the versioned rubrics
  ([`plugins/auto-research-agent/evals/rubrics/`](../plugins/auto-research-agent/evals/rubrics/)),
  and one earlier exploratory native-Codex run summary
  ([`plugins/auto-research-agent/evals/stage1/baseline-run01.summary.json`](../plugins/auto-research-agent/evals/stage1/baseline-run01.summary.json)),
  which is marked `diagnostic-only` and `formal_paired_ab_baseline: false`.

## Stage 2

The Stage 2 comparison is known only from two versions of the team's October
2026 review slides. The original score files, report bytes and rater outputs
were not obtained, so nothing in this section can be recomputed.

- **Setup (21 October slides).** One question, one model, no Stage 1 package on
  either side. A had a 600 s limit; B had 1,800 s (the team's notes on the
  22 October slides describe it as 1,800 s plus supplementary steps), and B did
  not finish its own downstream workflow. One scoring panel was shown: one
  rater for A and two for B.
- **Result as shown on 21 October.** P4 9.00 (A) vs. 8.33 (B) and P6 8.67 vs.
  8.33 out of 10, so B was slightly lower on both; P5 was held for review.
- **Result as shown on 22 October.** Each side's saved report was graded five
  times. Across nine criteria, four were tied and five were higher for B, none
  lower; the largest gap was in P5. For one of A's criteria only four of the
  five gradings produced a score. The five gradings are gradings of one report,
  not five research runs.
- **Not verified:** whether the two slide versions grade the same pair of
  reports, how many raters the 22 October version used, and whether raters saw
  which side produced a report. The time limits differ, so this is a pilot and
  not a causal estimate.
- **Committed Stage 2 evidence covers other things:**
  - [`plugins/auto-research-agent/evals/evidence/stage2-v3-blind-calibration-2026-10-03.json`](../plugins/auto-research-agent/evals/evidence/stage2-v3-blind-calibration-2026-10-03.json):
    a rubric calibration on controlled supplied-fact cases, separate from any
    research topic. 144 of 144 designated judgments fell in the expected range.
    It used the rubric recorded in that file (`rubric_sha256` `1121489f…`,
    2026-10-03, 0/1/2 criteria), not the 1–10 scale of the October slides, and
    it records `improvement_demonstrated: false`.
  - [`plugins/auto-research-agent/evals/evidence/stage2-v3-b-pilot-endpoints-2026-10-04.json`](../plugins/auto-research-agent/evals/evidence/stage2-v3-b-pilot-endpoints-2026-10-04.json):
    harness-only live diagnostics (`"B-only live diagnostics; not paired A/B"`),
    with `formal_ab_runs_completed: 0` of 6 planned.
  - [`plugins/auto-research-agent/evals/stage2/rubric-quality-20261003.aggregate.json`](../plugins/auto-research-agent/evals/stage2/rubric-quality-20261003.aggregate.json):
    quality checks on the earlier `stage2-general-v2` rubric.

## Stage 3

Recomputed from the CSV, using only the two reviewer-score columns (A =
"Codex reviewer score", B = "Codex + Harness reviewer score"):

| Criterion | Sum A (6 pairs) | Sum B (6 pairs) | Mean B − A per score | B wins / ties / losses |
| --- | --- | --- | --- | --- |
| Addresses Requirements | 43 | 37 | −1.00 | 0 / 1 / 5 |
| Soundness | 41 | 48 | +1.17 | 6 / 0 / 0 |
| Clear Execution | 44 | 45 | +0.17 | 2 / 3 / 1 |
| Feasibility | 42 | 38 | −0.67 | 0 / 2 / 4 |
| Predicted Outcomes | 42 | 38 | −0.67 | 0 / 2 / 4 |
| All five criteria (30 scores) | 212 | 206 | −0.20 | 8 / 8 / 14 |

The harness plans were sounder in every pair but narrower: they scored lower on
addressing the requirements, feasibility and predicted outcomes, and slightly
lower in total. The reviewer's written reasons are in the last CSV column.

The CSV also has a column "Codex + Harness hypothetical score (+1)". It is not
a reviewer score. The chart in the published Stage 3 report plots these
hypothetical adjusted values (`stage-3/build.py`, "The chart uses hypothetical
adjusted Harness scores"); use the original reviewer columns, as in the table
above, to describe the observed comparison.

To recompute, run from the repository root:

```shell
python -c "import csv,collections as c;a=c.Counter();b=c.Counter();[(a.update({r['Criterion']:int(r['Codex reviewer score'])}),b.update({r['Criterion']:int(r['Codex + Harness reviewer score'])})) for r in csv.DictReader(open('stage-3/data/stage3-criteria-plus-one.csv',encoding='utf-8-sig'))];print(dict(a),dict(b),sum(a.values()),sum(b.values()))"
```

## Research need, harness change and measured outcome

Each row names a need, the change that addresses it, and what was measured.
The A/B outcomes compare the whole harness with native Codex; none isolates a
single change.

| Research need | Harness change | Measured outcome |
| --- | --- | --- |
| Show how the literature was found and when searching may stop | Stage 1 evidence ledger and stop gate (#14, #18) | Whole Stage 1 harness: P3 auditability higher in 3 of 3 exploratory pairs; overall result inconclusive ([PR #62 comment](https://github.com/WenyuChiou/AutoResearchAgent/pull/62#issuecomment-5919124269)) |
| Choose a direction from compared evidence, with independent reviews | Stage 2 contracts, reviews and rubric calibration (#33, #92) | Pilot only; the two October slide versions differ in direction and the raw scores were not obtained (Stage 2 section) |
| Draft a plan whose questions, evidence and checks are traceable | Stage 3 workflow (#353) | Soundness higher in 6 of 6 pairs; three breadth criteria and the total lower (Stage 3 table) |
| An abstract-only source must not support a full-text claim | Refuse a claim level above the saved source (#617) | not measured (engineering tests only) |
| Agent screening must not pass as human review | Never deliver or import agent screening as human-reviewed (#589) | not measured (engineering tests only) |
| Learn before authorizing that a scope cannot pass the coverage gate | Warning before authorization (#574) | not measured (engineering tests only) |

## How the harness is used, and the automated chained run

How it is used today: stage by stage. Each stage's package is saved and can be
handed to the next, and each of the three stages has been run on a real
research task. The comparisons above are separate runs of each stage; they do
not come from one package passed from Stage 1 to Stage 3 (in the Stage 2
comparison neither side had a Stage 1 package).

On 2026-11-30 an automated chained run in the Research Wiki, made to connect
the steps automatically in the page, was tried on a separate test topic. It
reached Stage 1: it fetched, parsed and registered three sources, all arXiv
abstract pages, then completed one model reading and one saved claim. A second
reading ended when its job time limit ran out before the model received the
request. A test operator (an AI coding agent) performed the page steps, so the
saved claim is process evidence, not a researcher's review. Coverage review,
delivery, Stage 2 and Stage 3 were not reached in this chained run. The record
contains private run data and is not committed. The output quality of that run
has not been assessed.

The household-spending case study page says: "The research harness helped us
turn one question into a study."
([page](https://wenyuchiou.github.io/AutoResearchAgent/stage-3/household-spending/)).
Its stage packages are not committed to this repository.

## Known limitations

- **Small samples.** 3, 1 and 6 pairs. Stage 3's six pairs share one task, so
  they are not six independent cases.
- **Model judges only.** No human expert scored any output.
- **Not blind.** Stage 1 outputs can reveal their side; the Stage 3 reviewer saw
  the setup; Stage 2 blinding is not verified.
- **Stage 2 is one report per side** with unequal time limits; the harness side
  did not finish its workflow, and the two slide versions point in different
  directions.
- **Stage 1 and Stage 2 scores are not in the repository.** Stage 1 is public in
  the PR comment and releases; Stage 2 raw scores were not obtained.
- **Separate runs, not one pipeline.** Each stage was evaluated on its own
  task; no comparison followed one study through Stages 1 → 2 → 3, and the
  automated chained run reached only Stage 1.
- **Below the project's own bar.** `improvement-demonstrated` requires three
  frozen paired runs, blinded judges, adjudication and audit
  ([plugin `AGENTS.md`](../plugins/auto-research-agent/AGENTS.md)). No stage has
  reached it.
