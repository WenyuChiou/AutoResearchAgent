# AutoResearchAgent: a research harness on top of Codex CLI

This repository is a fork of [openai/codex](https://github.com/openai/codex). It adds a research harness for the first three stages of a study: **Stage 1** finds and records literature evidence, **Stage 2** compares candidate directions and prepares a human choice, and **Stage 3** drafts a research plan. A local web page, the **Research Wiki (V1)**, lets a researcher start, authorize and review these steps. Stages 4–6 (experiment execution, analysis and figures, writing and submission) are defined in the [shared stage contracts](plugins/auto-research-agent/references/stage-contracts.md) but have no workflow here; the Wiki only shows previews for them ([`harness-ui/README.md`](harness-ui/README.md)).

| Looking for | Where |
| --- | --- |
| Harness plugin: skills, CLI tools, validators, gates, schemas, tests | [`plugins/auto-research-agent/`](plugins/auto-research-agent/) ([skills](plugins/auto-research-agent/skills/), [stage references](plugins/auto-research-agent/references/), [tests](plugins/auto-research-agent/tests/)) |
| Evaluation contract, rubrics and committed evidence | [`plugins/auto-research-agent/evals/`](plugins/auto-research-agent/evals/README.md) |
| What was actually evaluated, the numbers and their limits | [`docs/EVALUATION.md`](docs/EVALUATION.md) |
| Research Wiki (local page) | [`harness-ui/`](harness-ui/README.md), [quick start](harness-ui/QUICKSTART.md) |
| Stage 3 report and its A/B score data | [`stage-3/`](stage-3/speaker-notes.md), [score CSV](stage-3/data/stage3-criteria-plus-one.csv), [published report](https://wenyuchiou.github.io/AutoResearchAgent/stage-3/) |
| Status notes and known limits | [`docs/STATUS.md`](docs/STATUS.md) (last updated 2026-10-30; it describes one Stage 2 change from that time, not the current state), [plugin README](plugins/auto-research-agent/README.md), the table below |
| Contribution, PR and review rules | [plugin `AGENTS.md`](plugins/auto-research-agent/AGENTS.md), [`CONTRIBUTING.md`](plugins/auto-research-agent/CONTRIBUTING.md), [PR template](.github/pull_request_template.md) |

**What is and is not demonstrated**

| Item | Status |
| --- | --- |
| Stage 3 A/B (native Codex vs. Codex + Harness) | 6 pairs on one task, scored by one Codex model reviewer that could see which setup made each plan ([`stage-3/build.py`](stage-3/build.py)). Soundness was higher for the Harness in 6 of 6 pairs; summed over all five criteria the Harness plans scored 206 against 212. Recomputable from the [score CSV](stage-3/data/stage3-criteria-plus-one.csv). |
| Stage 1 A/B | 3 pairs; overall result inconclusive. Published in a [PR #62 comment](https://github.com/WenyuChiou/AutoResearchAgent/pull/62#issuecomment-5919124269) and the [results release](https://github.com/WenyuChiou/AutoResearchAgent/releases/tag/stage1-exploratory-results-2026-09-30); per-pair scores are not committed to this repository. See [`docs/EVALUATION.md`](docs/EVALUATION.md). |
| Stage 2 A/B | One pilot comparison shown in October review slides; the raw scores were not obtained and cannot be recomputed. See [`docs/EVALUATION.md`](docs/EVALUATION.md). |
| Stage-by-stage use | How it is used today: stage by stage. Each stage's package is saved and can be handed to the next, and each of the three stages has been run on a real research task. The A/B rows above are separate runs of each stage, not one package passed from Stage 1 to Stage 3. |
| Automated chained run in the Research Wiki (2026-11-30, a separate test topic) | Run to connect the steps automatically in the page; it reached Stage 1: three fetched sources (arXiv abstract pages only), one model reading and one saved claim. A second reading ended when its job time limit ran out before the model received the request. Coverage review, delivery, Stage 2 and Stage 3 were not reached in this chained run. A test operator (an AI coding agent), not a researcher, performed the page steps, so the saved claim is process evidence only. The run record holds private run data and is not committed. |
| Household-spending case study | Its [page](https://wenyuchiou.github.io/AutoResearchAgent/stage-3/household-spending/) says: "The research harness helped us turn one question into a study." Its stage packages are not committed to this repository. |
| Research-quality improvement | `not yet demonstrated` (same wording as [`docs/STATUS.md`](docs/STATUS.md)). Tests and CI establish implementation behavior only. |

**Without installing anything.** Read the [published Stage 3 report](https://wenyuchiou.github.io/AutoResearchAgent/stage-3/), the [household-spending case study page](https://wenyuchiou.github.io/AutoResearchAgent/stage-3/household-spending/), the Stage 1 [results release](https://github.com/WenyuChiou/AutoResearchAgent/releases/tag/stage1-exploratory-results-2026-09-30) (slides and report tables), or the October 2026 [Wiki acceptance screenshots](review-evidence/wiki-A-acceptance-20261011/screenshots/navigation-v6/) of an earlier Wiki version.

**How to run.** On Windows with Python 3.11+ and Git, the zero-quota Research Wiki needs no model, no Codex login and no search. Run these from the repository root after cloning; the [quick start](harness-ui/QUICKSTART.md) also has the long-path setting and a read-only self-check (`harness-ui\doctor.ps1`):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r harness-ui\requirements.txt
.\.venv\Scripts\python.exe harness-ui\setup_vendor.py
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Open
```

In this mode you can create a topic and write its scope, but you cannot get literature, and Stage 2 and Stage 3 stay off. On any OS, the plugin regression tests run with the command in the [plugin README](plugins/auto-research-agent/README.md#regression-checks); CI runs them on Ubuntu, Windows and macOS. A real run (`Start-Wiki.ps1 -Real`) goes online and spends model quota. It needs a Codex CLI with a dedicated `CODEX_HOME` that already holds its configuration and sign-in, a query runtime file and its SHA-256, a run-limits file and a model name; every step is then authorized in the page. The quick start lists these inputs but does not yet explain how to prepare the query runtime file, and the only documented launcher is the Windows PowerShell script.

**Development history.** As of 2026-12-01 (UTC; `gh pr list --state merged`), 430 pull requests were merged between 2026-09-17 and 2026-12-01. Pull requests are a better record than commit counts, because this fork also carries the upstream Codex history. The `pr-contract` check ([workflow](.github/workflows/research-pr-metadata.yml)) requires every PR body to follow the [PR template](.github/pull_request_template.md): observed problem, options considered, evaluation readiness and actual test results. Representative PRs: Stage 1 evidence ledger and stop gate (#14, #18), Stage 1 A/B workflow (#22, #46), Stage 2 contracts and rubric calibration (#33, #92), Stage 3 workflow (#353), and later safeguards such as warning before authorization that a scope cannot pass the coverage gate (#574), never treating agent screening as human review (#589) and refusing a claim stronger than its saved source (#617).

---

*Everything below this line is the original README of upstream Codex CLI.*

<p align="center"><strong>Codex CLI</strong> is a coding agent from OpenAI that runs locally on your computer.
<p align="center">
  <img src="https://github.com/openai/codex/blob/main/.github/codex-cli-splash.png" alt="Codex CLI splash" width="80%" />
</p>
</br>
If you want Codex in your code editor (VS Code, Cursor, Windsurf), <a href="https://developers.openai.com/codex/ide">install in your IDE.</a>
</br>If you want the desktop app experience, run <code>codex app</code> or visit <a href="https://chatgpt.com/codex?app-landing-page=true">the Codex App page</a>.
</br>If you are looking for the <em>cloud-based agent</em> from OpenAI, <strong>Codex Web</strong>, go to <a href="https://chatgpt.com/codex">chatgpt.com/codex</a>.</p>

---

## Quickstart

### Installing and running Codex CLI

Run the following on Mac or Linux to install Codex CLI:

```shell
curl -fsSL https://chatgpt.com/codex/install.sh | sh
```

Run the following on Windows to install Codex CLI:

```shell
powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"
```

The standalone installers download from `https://releases.openai.com/codex` by default and fall back to GitHub Releases if a metadata or asset download is unavailable. To force GitHub Releases, set `CODEX_INSTALLER_USE_RELEASES_OPENAI_COM` to `false` (`0` and `no` are also accepted):

```shell
curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_INSTALLER_USE_RELEASES_OPENAI_COM=false sh
```

```powershell
$env:CODEX_INSTALLER_USE_RELEASES_OPENAI_COM='false'; irm https://chatgpt.com/codex/install.ps1 | iex
```

Codex CLI can also be installed via the following package managers:

```shell
# Install using npm
npm install -g @openai/codex
```

```shell
# Install using Homebrew
brew install --cask codex
```

Then simply run `codex` to get started.

<details>
<summary>You can also go to the <a href="https://github.com/openai/codex/releases/latest">latest GitHub Release</a> and download the appropriate binary for your platform.</summary>

Each GitHub Release contains many executables, but in practice, you likely want one of these:

- macOS
  - Apple Silicon/arm64: `codex-aarch64-apple-darwin.tar.gz`
  - x86_64 (older Mac hardware): `codex-x86_64-apple-darwin.tar.gz`
- Linux
  - x86_64: `codex-x86_64-unknown-linux-musl.tar.gz`
  - arm64: `codex-aarch64-unknown-linux-musl.tar.gz`

Each archive contains a single entry with the platform baked into the name (e.g., `codex-x86_64-unknown-linux-musl`), so you likely want to rename it to `codex` after extracting it.

</details>

### Using Codex with your ChatGPT plan

Run `codex` and select **Sign in with ChatGPT**. We recommend signing into your ChatGPT account to use Codex as part of your Plus, Pro, Business, Edu, or Enterprise plan. [Learn more about what's included in your ChatGPT plan](https://help.openai.com/en/articles/11369540-codex-in-chatgpt).

You can also use Codex with an API key, but this requires [additional setup](https://developers.openai.com/codex/auth#sign-in-with-an-api-key).

## Docs

- [**Codex Documentation**](https://developers.openai.com/codex)
- [**Contributing**](./docs/contributing.md)
- [**Installing & building**](./docs/install.md)
- [**Open source fund**](./docs/open-source-fund.md)

This repository is licensed under the [Apache-2.0 License](LICENSE).
