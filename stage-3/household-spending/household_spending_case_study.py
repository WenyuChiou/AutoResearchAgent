"""Play the U.S. household spending case study using Edtrace and the reviewed study results.

Run this file with Python 3.11 or newer. The companion folders contain the
player runtime, the study figures, and the recorded prompt. Use --export-pages
to rebuild the GitHub Pages entry, --trace-only to record the talk, or
--no-browser to print the local player address.
"""

import argparse
from collections.abc import Sequence
from dataclasses import asdict
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit
import webbrowser

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / "runtime"
WHEEL = RUNTIME / "edtrace-0.1.25-py3-none-any.whl"
sys.path.insert(0, str(WHEEL))

from edtrace import text
from edtrace.execute_util import pop_renderings

ENTRY = Path(__file__).stem
STUDY_TITLE = 'A Large Language Model Simulation of U.S. Household Spending under Population Aging and Gasoline Price Feedback'
PROMPT_PDF = "sources/recorded-spending-prompt.pdf"
SUPPLEMENT_PDF = "sources/supplementary-material.pdf"
TRACE_PATH = HERE / "var" / "traces" / f"{ENTRY}.json"
OBSERVED = "images/observed-bls.png"
WORKFLOW = "images/household-loop.png"
SQ1_COMPARISON = "images/sq1-quarterly-comparison.png"
AGING = "images/sq2-preset-five-runs-2x2.png"
FEEDBACK = "images/sq3-added-feedback-five-runs.png"
FEEDBACK_REGIONAL = "images/sq3-feedback-five-runs-2x2.png"
QUARTERLY_DATA = "data/sq2-sq3-five-run-bands.csv"
PAIRED_DATA = "data/2030-five-paired-runs.csv"

SQ1_SCORES = [
    ["Method", "Level error", "Correct rises or falls"],
    ["LLM", "14.61%", "51 / 80"],
    ["CPI basket", "15.99%", "48 / 80"],
    ["Seasonal ridge", "12.36%", "50 / 80"],
]
AGE_MIX_CAPTION = (
    "Table 4. U.S. spending gaps in 2030. Each price rule uses fixed 2025 age shares for comparison. "
    "The percentages use fixed-age spending with preset prices as their reference. "
    "Medians across five paired runs. The extra gap is calculated within each run."
)
AGE_MIX_SPENDING = [
    ["Age mix", "65+ share", "Preset price", "Price feedback", "Extra gap (pp)"],
    ["2025 fixed mix", "28.22%", "0.00%", "0.00%", "0.000"],
    ["+5 pp", "33.22%", "−1.71%", "−1.93%", "−0.220"],
    ["+10 pp", "38.22%", "−3.42%", "−3.69%", "−0.275"],
    ["+15 pp", "43.22%", "−5.13%", "−5.52%", "−0.402"],
]

Cell = str | tuple[tuple[str, str], ...]


def table_cell(cell: Cell) -> str:
    if isinstance(cell, str):
        return escape(cell)
    return "<br>".join(f'<a href="{escape(url)}">{escape(label)}</a>' for label, url in cell)


def table(caption: str, rows: Sequence[Sequence[Cell]], *, compact: bool = False) -> str:
    wrapper_class = "table-wrap table-wrap-compact" if compact else "table-wrap"
    headings, *body = rows
    head = "".join(f'<th scope="col">{table_cell(cell)}</th>' for cell in headings)
    entries = "".join(
        f'<tr><th scope="row">{table_cell(label)}</th>'
        + "".join(f"<td>{table_cell(cell)}</td>" for cell in cells) + "</tr>"
        for label, *cells in body
    )
    return (
        f'<div class="{wrapper_class}"><table><caption>' + escape(caption) + '</caption>'
        + f"<thead><tr>{head}</tr></thead><tbody>{entries}</tbody></table></div>"
    )


def figure_caption(label: str, description: str) -> str:
    return f'<figcaption class="figure-caption"><strong>{escape(label)}</strong> {escape(description)}</figcaption>'


def with_note(note: str, visual: str) -> str:
    return f'<div class="paired-visual"><ul class="visual-note"><li>{note}</li></ul>{visual}</div>'


def study_figure(path: str, alt: str, label: str, description: str) -> str:
    image_path = escape(path)
    return (
        '<figure class="study-figure">'
        f'<a href="{image_path}" target="_blank" rel="noopener" title="Open the full-size figure">'
        f'<img src="{image_path}" alt="{escape(alt)}"></a>'
        f'{figure_caption(label, description)}</figure>'
    )


def spending_prompt_table() -> str:
    return f"""<div class="table-wrap prompt-example">
<table>
<caption>Table 2. Example prompt for quarterly household spending (excerpt).</caption>
<thead><tr><th scope="col">Prompt type</th><th scope="col">Example</th></tr></thead>
<tbody>
<tr><th scope="row">Household profile</th><td><em>Decide spending for this US consumer unit in <strong>2026 Q1</strong>. Use the information below. Fixed profile: <strong>South</strong>, reference age <strong>76</strong> at sampling, <strong>2</strong> people, <strong>0</strong> earners, <strong>owner with mortgage</strong>, <strong>4</strong> vehicles.</em></td></tr>
<tr><th scope="row">Income and prices</th><td><em>Maximum spending this quarter: <strong>31209</strong>. It is a separate hard limit.</em><br><em>Changes from prior quarter: general prices <strong>+0.761%</strong>, medical prices <strong>+0.858%</strong>, market wages <strong>+0.845%</strong>. Annual gasoline forecast: <strong>$3.07</strong> per gallon.</em></td></tr>
<tr><th scope="row">Spending history and reference</th><td><em>Nominal USD by category | previous four simulated quarters, oldest first | same-season price-adjusted reference</em><br><em>housing | <strong>2792.86</strong> | <strong>2824.63</strong> | <strong>2860.83</strong> | <strong>2869.41</strong> | <strong>2870.84</strong></em></td></tr>
<tr><th scope="row">Decision and output</th><td><em>Return only eight integer percentage adjustments from -100 to 150 in the table order. Their implied spending must total at most <strong>31209</strong>.</em></td></tr>
</tbody>
</table>
</div>
<p class="prompt-note">Fixed wording is <em>italic</em>. Values that change are <strong><em>bold italic</em></strong>. The housing row illustrates the spending history.</p>
<p><a href="{escape(PROMPT_PDF)}">Read the full recorded prompt (Table S3)</a> · <a href="{escape(SUPPLEMENT_PDF)}">Model settings and supplementary methods</a></p>"""


def fuel_example(title: str, arithmetic: str, detail: str) -> str:
    return (
        '<div class="fuel-example">'
        f'<strong>{escape(title)}</strong>'
        f'<div class="fuel-example-number">{arithmetic}</div>'
        f'<div class="fuel-example-key">{escape(detail)}</div>'
        '</div>'
    )


WORKFLOW_NOTES = (
    ("Household initialization", (
        ("survey", "The <strong>BLS survey</strong> supplies this household’s profile. "
                   "The spending history in its prompt comes from the four quarters we simulated in 2025."),
    )),
    ("Quarterly household spending", (
        ("household-inputs", "The <strong>household inputs</strong> are the same fields we just saw in the prompt: profile, prices, income, and recent spending. "
                             "It also sees a starting dollar amount for each category and how much it can spend in total."),
        ("model-decision", "The <strong>large language model</strong> suggests a percentage change from the starting amount for each of eight categories. "
                           "We ran <a href=\"https://gemma.ai/models/gemma-4/model-card/\">Gemma 4 12B</a> locally with "
                           "<a href=\"https://docs.ollama.com/api/chat\">Ollama</a>."),
        ("spending-categories", "The eight categories are <strong>housing, food at home, food away from home, transportation, health care, personal insurance and pensions, entertainment, and other spending</strong>."),
        ("convert-spending", "The program <strong>converts each change to dollars</strong>. "
                             "If the total is over the limit, it reduces all eight amounts by the same proportion."),
        ("save-spending", "The final amounts become <strong>spending history for the next quarter</strong>."),
    )),
    ("Gasoline price feedback", (
        # Central simulation, +10 percentage points by 2030.
        ("fuel-purchases", fuel_example(
            "2026 Q1 · Simulated household purchases",
            "24.549 billion gal",
            "One household buys 132.4 gal. We weight 500 decisions to get the U.S. total.",
        )),
        ("gasoline-stocks", fuel_example(
            "2026 Q1 · Gasoline left in storage",
            "34.296 − 24.549 = 9.747",
            "Available gas (opening stock + net supply − other uses) − household purchases. Billion gal.",
        )),
        ("price-rule", fuel_example(
            "Price multiplier from Q1 stocks",
            "(9.521 ÷ 9.747)<sup>0.1853</sup> ≈ 0.9957",
            "Reference stock ÷ simulated stock. The exponent comes from historical data.",
        )),
        ("return-price", fuel_example(
            "2026 Q3 · Pump price two quarters later",
            "$3.066 × 0.9957 ≈ $3.053",
            "Projected price × multiplier, in dollars per gallon.",
        )),
    )),
)


def workflow_cue(block: str) -> str:
    return f'<span class="workflow-step" data-block="{block}" hidden></span>'


def workflow_figure() -> str:
    first_note = workflow_cue(WORKFLOW_NOTES[0][1][0][0])
    notes = "".join(
        f'<ul class="workflow-cue" aria-label="{escape(title)}" hidden>'
        + "".join(f'<li data-cue="{block}">{words}</li>' for block, words in bullets)
        + "</ul>"
        for title, bullets in WORKFLOW_NOTES
    )
    return (
        '<div class="workflow-panel">'
        + notes
        + f'<figure class="workflow-figure" data-block="">{first_note}'
        f'<a class="workflow-art" href="{WORKFLOW}" target="_blank" rel="noopener" '
        'title="Open the full-size workflow figure">'
        '<span class="workflow-focus" aria-hidden="true"></span></a>'
        + figure_caption(
            "Figure 1. Quarterly spending and gasoline prices.",
            "The solid arrow saves spending for next quarter. The dashed arrow returns the updated pump price "
            "to Fuel price two quarters later.",
        )
        + "</figure></div>"
    )


def main() -> None:
    text("## 01 · Introduction")

    text("### 1.1 Population Aging and Spending\n\nThe research harness helped us turn one question into a study. **How might an older U.S. population change what households spend?**")
    text("- The U.S. population is **getting older**. The share of residents aged 65 or older rose from 12.4% in 2004 to 18.0% in 2024. [U.S. Census Bureau](https://www.census.gov/newsroom/press-releases/2025/older-adults-outnumber-children.html)")
    text("- A change in the age mix can change **what the country buys**. Cravino et al. estimate that aging explained about one fifth of the rise in the U.S. spending share devoted to services from 1982 to 2016. [Cravino et al., 2022](https://doi.org/10.1257/mac.20200371)")
    text("- One approach combines **spending by age** with population projections. The U.S. Council of Economic Advisers used this approach to estimate what households will buy. [CEA, 2013, Box 2-4](https://www.govinfo.gov/content/pkg/ERP-2013/pdf/ERP-2013.pdf)")
    text("- **Demand systems** estimate how households divide a changing budget. Lührmann projected spending across eight categories in Germany. [Lührmann, 2005](https://www.mpisoc.mpg.de/fileadmin/user_upload/datapool/publications/gtyzs5eximf4u8v9_95-2005.pdf)")
    text("- Over a lifetime, spending also depends on saving. Faruqee used a **life-cycle simulation** to study how those choices shape the effects of aging. [Faruqee, 2002](https://www.imf.org/en/publications/wp/issues/2016/12/30/population-aging-and-its-macroeconomic-implications-a-framework-for-analysis-15590)")

    text("- These forecasts depend on **assumptions about how households spend**. Reweighting keeps each age group’s spending profile fixed. A **large language model (LLM)** can use a household’s current prices, income, and recent spending when it suggests what to spend next.")

    text("### 1.2 Language Models in Simulation")
    text("- **Past events can guide the next decision.** Park et al. demonstrated this with agents in a simulated town. [Park et al., 2023](https://arxiv.org/abs/2304.03442)")
    text("- **Human surveys can check model responses.** Argyle et al. compared simulated political answers with patterns among U.S. respondents. [Argyle et al., 2023](https://doi.org/10.1017/PAN.2023.2)")
    text("- For **household spending**, *HouseholdBench* compares model predictions by category with U.S. survey records and statistical forecasts. [HouseholdBench, 2026](https://arxiv.org/html/2610.07563v1)")
    text("- **Spending decisions can also affect prices.** In *EconAgent*, prices adjust as demand and inventories diverge. [EconAgent, 2024](https://aclanthology.org/2024.acl-long.829/)")

    text("- In *HouseholdBench*, a **statistical model** performed best on most tasks. The usefulness of LLMs for studying spending under population aging still needs evidence. [HouseholdBench, 2026](https://arxiv.org/html/2610.07563v1)")

    text("### 1.3 Research Gap")
    text("- Evidence is limited on whether LLM simulations reproduce **quarterly U.S. spending by age and region**. A national total can hide errors in the age groups that receive more weight as the population ages.")
    text("- It is also unclear how much **gasoline price feedback changes the spending gap** between an older and a fixed age mix.")

    text("### 1.4 Scientific Questions")
    text("- **SQ1.** How well does the LLM simulation reproduce historical spending levels and quarterly changes by region and age?")
    text("- **SQ2.** How does a higher share of older households change spending on the same price and income path?")
    text("- **SQ3.** How much does the aging-related spending gap change when household fuel purchases affect gasoline prices?")

    text("### 1.5 Study Goal")
    text("This study uses a **large language model** to estimate how an older U.S. age mix could change household spending. We start by checking the simulation against **observed spending**.")

    text("## 02 · Data and Methods")
    text("### 2.1 Data Sources")
    text("- The **BLS Consumer Expenditure Interview Survey** supplies both the household profiles we simulate and the spending we compare them with. [BLS survey microdata](https://www.bls.gov/cex/pumd.htm)")
    text(with_note('These are the <strong>BLS survey values</strong> we use to check the simulation.', study_figure(OBSERVED, "Observed quarterly spending by region and age group", "Figure 2.", "Typical spending per household in four U.S. regions, based on BLS survey medians for 2023 Q1–2025 Q2. Panel (a) shows ages 45–54. Panel (b) shows ages 65+.")))  # @stepover

    text("- The **Consumer Price Index (CPI)** tracks changes in prices. It tells us how much the same purchases would cost in each historical quarter. [BLS Consumer Price Index](https://www.bls.gov/cpi/)")
    text("- The **Congressional Budget Office (CBO)** outlook provides inflation and wage projections. We use them to build the same **price and income path** for each age mix. [CBO outlook](https://www.cbo.gov/publication/61882)")
    text("- The **U.S. Energy Information Administration (EIA)** projects the price drivers pay at the pump. Its records of prices and gasoline in storage help us estimate how changes in storage affect prices. [Gasoline price projections](https://www.eia.gov/outlooks/aeo/) · [Storage records](https://www.eia.gov/petroleum/supply/weekly/archive/)")

    text("### 2.2 Study Setup")
    text("- We group households by the age of the person identified in the survey. We compare **ages 45–54 and 65+** in the historical check because their spending differs. [BLS age table](https://www.bls.gov/opub/reports/consumer-expenditures/2023/)")

    text("- The historical check uses **200 households** across four U.S. regions. Each region has 25 households in the 45–54 age group and 25 in the 65+ group.")
    text("- Each historical group starts with its **late-2019 spending**. Four simulated quarters in **2020** give the households a recent spending history.")
    text("- The future scenarios use **500 households across six age groups**, 125 per region. They start 2026 with their saved 2025 spending history and year-end budgets.")

    text("### 2.3 Quarterly Simulation Workflow")
    text(with_note('This is what one household sees in <strong>2026 Q1</strong>. The prompt asks for one percentage change per spending category.', spending_prompt_table()))  # @stepover
    text(workflow_figure())  # @stepover
    text(workflow_cue("household-inputs"))  # @stepover
    text(workflow_cue("model-decision"))  # @stepover
    text(workflow_cue("spending-categories"))  # @stepover
    text(workflow_cue("convert-spending"))  # @stepover
    text(workflow_cue("save-spending"))  # @stepover
    text(workflow_cue("fuel-purchases"))  # @stepover
    text(workflow_cue("gasoline-stocks"))  # @stepover
    text(workflow_cue("price-rule"))  # @stepover
    text(workflow_cue("return-price"))  # @stepover
    text(workflow_cue("overview"))  # @stepover

    text("- Both simulations carry forward **spending history**. The **two-way simulation** also feeds back gasoline prices. We simulate aging by giving older households more weight.")
    text("- The **CPI basket** updates spending for prices. **Seasonal ridge** uses earlier BLS spending to adjust that estimate by region, age, and season. Ridge regression shrinks the fitted coefficients to limit overfitting. [BLS Consumer Price Index](https://www.bls.gov/cpi/) · [Hoerl and Kennard, 1970](https://doi.org/10.1080/00401706.1970.10488634)")

    text("## 03 · Results")
    text("### SQ1 · Historical Spending")
    text("- We compare **quarterly spending medians** with BLS for **2023 Q1–2025 Q2**. We chose the LLM replay rules after seeing the scored period. The two forecasts use data available at each forecast date.")
    text(with_note('The LLM fits spending levels best for <strong>South 65+</strong> (6.42% error). It shows smaller quarterly swings in all eight groups.', study_figure(SQ1_COMPARISON, "Historical LLM, CPI basket and seasonal ridge spending against BLS by region and age", "Figure 3.", "Quarterly median spending per consumer unit by region and age, 2023 Q1–2025 Q2. The LLM shows a replay informed by the scored BLS period. Shading shows the middle half of simulated spending.")))  # @stepover
    text(with_note('The LLM gets <strong>51 of 80 directions right</strong> and has a <strong>14.61% level error</strong>. Seasonal ridge has the lowest level error at 12.36%.', table("Table 3. For each group, level error divides the sum of absolute errors by total BLS spending over the scored quarters. We average those ratios. Correct rises or falls counts matching quarterly directions out of 80.", SQ1_SCORES)))  # @stepover
    text("- The replay captures **typical spending in some groups**. It **understates quarterly swings** in all eight groups. These scores describe fit to the historical period.")
    text("The historical comparison looks at typical spending. To estimate **total spending** in the next section, we multiply each group’s average by the number of households it represents.")

    text("### SQ2 · Spending under Population Aging")
    text(with_note('The bottom panel shows the <strong>U.S. total</strong>. <strong>Below zero</strong> means less spending than in the <strong>same quarter</strong> with 2025 age shares held fixed.', study_figure(AGING, "Quarterly spending gaps in four regions and the United States with preset gasoline prices", "Figure 4.", "Quarterly spending gaps with preset gasoline prices. Age shares change once a year. Lines and shading show the median and full range across five runs at temperature 0.7 on one price and income path.")))  # @stepover
    text("- We raise the **65+ share by 5, 10, or 15 percentage points** by 2030. With **preset gasoline prices**, the +15-point case spends **5.13% less** than the 2030 fixed-age case.")
    text("- From 2026 to 2030, annual spending grows **10.01% with fixed age shares** and **5.45% in the +15-point case**. A larger aging shift slows growth on this path.")

    text("### SQ3 · Spending with Gasoline Feedback")
    text(with_note(f'We compare the <strong>aging-versus-fixed gap</strong> under each price rule. Spending outside gasoline is shared between them. <strong>Below zero</strong> means feedback widens that gap. <a href="{FEEDBACK_REGIONAL}" target="_blank" rel="noopener">Manuscript Figure 5</a> · <a href="{QUARTERLY_DATA}">Quarterly data (CSV)</a>.', study_figure(FEEDBACK, "Quarterly change in the U.S. spending gap due to gasoline feedback, with ranges across five paired runs", "Gasoline feedback effect.", "U.S. gap with feedback minus the gap at preset prices. Both use fixed-age spending at preset prices as the denominator. Lines and shading show the median and full range across five paired runs on one economic path.")))  # @stepover
    text("- In the **+15-point case**, feedback widens the 2030 gap by **0.40 percentage points** on the chart’s common scale. Inventories in this case exceed the historical range.")
    text("- Feedback **widens the 2030 spending gap in all five runs** for each aging scenario. The change in age shares accounts for most of the gap.")

    text("## 04 · Discussion")
    text("### What Gasoline Feedback Adds")
    text("- Each row compares an aging case with the **fixed 2025 age mix**. The last column shows what gasoline feedback adds.")
    text(with_note(f'Most of the spending gap is already present with preset prices. Gasoline makes up <strong>about 3.6%</strong> of spending under fixed age shares. <a href="{PAIRED_DATA}">Table data (CSV)</a>.', table(AGE_MIX_CAPTION, AGE_MIX_SPENDING, compact=True)))  # @stepover
    text("- For the **+10-point case**, lower pump prices widen the spending gap. The two age mixes buy more similar amounts of gasoline, which **partly offsets** the price effect.")

    text("## 05 · Conclusion")
    text("- The historical replay **fits typical spending in some groups**. It understates quarterly swings across regions and ages.")
    text("- On the same price and income path, aging **slows spending growth**. Annual spending still rises in every scenario.")
    text("- **Gasoline price feedback** slightly widens the aging-related spending gap in the five matched runs. The **change in age shares** accounts for most of the gap.")


def record() -> bytes:
    """Record each displayed line of this text-only report for the Edtrace player."""
    source_path = Path(__file__)
    source = source_path.read_text(encoding="utf-8")
    lines = source.splitlines()
    first_line = main.__code__.co_firstlineno

    def frame(line: int, renderings: list) -> dict:
        return {
            "stack": [{
                "path": source_path.name,
                "line_number": line,
                "function_name": "main",
                "code": lines[line - 1].strip(),
            }],
            "env": {},
            "renderings": [asdict(rendering) for rendering in renderings],
        }

    frames = [frame(first_line, [])]
    line = first_line

    def trace_main(current_frame, event, _arg):
        nonlocal line
        if current_frame.f_code is not main.__code__:
            return None
        if event in ("line", "return"):
            renderings = pop_renderings()
            if renderings:
                frames.append(frame(line, renderings))
            line = current_frame.f_lineno
        return trace_main

    # Keep the renderer while avoiding the generic recorder's tensor imports.
    pop_renderings()
    prior_trace = sys.gettrace()
    sys.settrace(trace_main)
    try:
        main()
    finally:
        sys.settrace(prior_trace)
        pop_renderings()

    last_line = frames[-1]["stack"][0]["line_number"]
    hidden = [n for n in range(1, len(lines) + 1) if not first_line <= n <= last_line]
    recorded = {
        "files": {source_path.name: source},
        "hidden_line_numbers": {source_path.name: hidden},
        "steps": frames,
    }
    data = (json.dumps(recorded, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=TRACE_PATH.parent) as folder:
        generated = Path(folder) / TRACE_PATH.name
        generated.write_bytes(data)
        generated.replace(TRACE_PATH)
    print(f"Recorded {len(frames)} steps to {TRACE_PATH}", flush=True)
    return data


PLAYER = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Case Study · {{TITLE}}</title>
<script>
    const pageURL = new URL(location.href);
    if (pageURL.pathname.endsWith("/index.html")) {
        pageURL.pathname = pageURL.pathname.slice(0, -"index.html".length);
    }
    if (!pageURL.pathname.endsWith("/")) pageURL.pathname += "/";
    pageURL.searchParams.set("trace", "{{ENTRY}}");
    if (!pageURL.searchParams.has("animate")) pageURL.searchParams.set("animate", "1");
    if (pageURL.href !== location.href) history.replaceState(history.state, "", pageURL);

    // Keep report assets in this directory when the viewer updates the URL.
    const reportBase = document.createElement("base");
    reportBase.href = new URL("./", pageURL).href;
    document.head.append(reportBase);
</script>
<link rel="icon" href="data:,">
<link rel="stylesheet" href="runtime/player.css">
<link rel="stylesheet" href="presentation.css">
<script type="module" src="runtime/viewer-pages.js"></script>
</head>
<body>
<header class="report-header">
    <div class="study-heading">
        <p class="report-kind">Case Study</p>
        <h1>{{TITLE}}</h1>
        <p class="controls-help">Use <kbd>←</kbd> and <kbd>→</kbd> or the toolbar to move one step at a time. Select a figure to enlarge it.</p>
    </div>
    <nav class="chapters" aria-label="Chapters">{{CHAPTERS}}</nav>
</header>
<main id="root" aria-label="Report playback"></main>
<script>
    const titleElement = document.querySelector("title");
    const studyTitle = titleElement.textContent;
    const keepStudyTitle = new MutationObserver(() => {
        if (titleElement.textContent !== studyTitle) {
            titleElement.textContent = studyTitle;
        }
    });
    keepStudyTitle.observe(titleElement, {childList: true, characterData: true, subtree: true});

    const root = document.getElementById("root");
    const workflowImage = document.createElement("img");
    workflowImage.alt = "BLS household initialization, the quarterly spending loop, and a dashed arrow returning the pump price to Fuel price in Household inputs.";
    const activeWorkflowCue = () => root.querySelector(".line.current-line .workflow-step");
    const syncWorkflow = () => {
        const figure = root.querySelector(".workflow-figure");
        if (!figure) return;
        const art = figure.querySelector(".workflow-art");
        if (!workflowImage.hasAttribute("src")) workflowImage.src = art.getAttribute("href");
        if (workflowImage.parentElement !== art) art.prepend(workflowImage);
        const cue = activeWorkflowCue();
        const block = cue?.dataset.block ?? "";
        if (figure.dataset.block === block) return;
        figure.dataset.block = block;
        for (const list of figure.parentElement.querySelectorAll(".workflow-cue")) {
            const active = Array.from(list.children).find(item => item.dataset.cue === block);
            list.hidden = !active;
            if (!active) continue;
            for (const item of list.children) {
                if (item === active) item.setAttribute("aria-current", "step");
                else item.removeAttribute("aria-current");
            }
        }
        if (!cue) return;
        workflowImage.decode().catch(() => {}).then(() => {
            requestAnimationFrame(() => {
                if (activeWorkflowCue()?.dataset.block === block && figure.isConnected) {
                    const panel = figure.parentElement;
                    const toolbar = root.querySelector(".header");
                    const padding = (toolbar?.offsetHeight ?? 0) + 12;
                    window.scrollBy({top: panel.getBoundingClientRect().top - padding, behavior: "instant"});
                }
            });
        });
    };
    const workflowObserver = new MutationObserver(syncWorkflow);
    workflowObserver.observe(root, {childList: true, subtree: true, attributes: true, attributeFilter: ["class"]});

    const requestedStep = new URLSearchParams(location.search).get("step");
    const opensChapter = [...document.querySelectorAll(".chapters a")].some(
        link => new URL(link.href).searchParams.get("step") === requestedStep
    );
    if (opensChapter) {
        const locateChapter = new MutationObserver(() => {
            const chapter = root.querySelector(".line.current-line:has(h2)");
            if (!chapter) return;
            locateChapter.disconnect();
            const images = [...root.querySelectorAll(".renderings img")];
            Promise.allSettled(images.map(image => image.decode())).then(() => {
                requestAnimationFrame(() => {
                    if (chapter.matches(".current-line")) {
                        chapter.scrollIntoView({block: "start", behavior: "instant"});
                    }
                });
            });
        });
        locateChapter.observe(root, {childList: true, subtree: true});
    }
</script>
</body>
</html>"""


def player_path(step: int | None = None) -> str:
    query = {"trace": ENTRY, "animate": "1"}
    if step is not None:
        query["step"] = str(step)
    return "?" + urlencode(query)


def player_document(trace: bytes) -> bytes:
    chapters = []
    for index, step in enumerate(json.loads(trace)["steps"]):
        for rendering in step["renderings"]:
            if rendering["type"] == "markdown" and rendering["data"].startswith("## "):
                label = rendering["data"][3:].split(" · ", 1)[-1]
                chapters.append(f'<a href="{escape(player_path(index))}">{escape(label)}</a>')
    document = PLAYER.replace("{{TITLE}}", escape(STUDY_TITLE))
    document = document.replace("{{CHAPTERS}}", "\n".join(chapters))
    return document.replace("{{ENTRY}}", ENTRY).encode("utf-8")


def play(trace: bytes, open_browser: bool) -> None:
    routes = {
        "/": ("text/html; charset=utf-8", player_document(trace)),
        "/runtime/player.css": ("text/css; charset=utf-8", RUNTIME / "player.css"),
        "/presentation.css": ("text/css; charset=utf-8", HERE / "presentation.css"),
        "/runtime/viewer-pages.js": ("text/javascript; charset=utf-8", RUNTIME / "viewer-pages.js"),
        f"/var/traces/{TRACE_PATH.name}": ("application/json", trace),
        f"/{PROMPT_PDF}": ("application/pdf", HERE / PROMPT_PDF),
        f"/{SUPPLEMENT_PDF}": ("application/pdf", HERE / SUPPLEMENT_PDF),
        f"/{QUARTERLY_DATA}": ("text/csv; charset=utf-8", HERE / QUARTERLY_DATA),
        f"/{PAIRED_DATA}": ("text/csv; charset=utf-8", HERE / PAIRED_DATA),
    }
    for name in (OBSERVED, WORKFLOW, SQ1_COMPARISON, AGING, FEEDBACK, FEEDBACK_REGIONAL):
        routes["/" + name] = ("image/png", HERE / name)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            route = routes.get(urlsplit(self.path).path)
            if route is None:
                self.send_error(404)
                return
            content_type, item = route
            try:
                data = item.read_bytes() if isinstance(item, Path) else item
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/{player_path()}"
        print(f"Presentation: {url}", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--trace-only", action="store_true")
    output.add_argument("--export-pages", action="store_true", help="Write the static page and playback trace.")
    parser.add_argument("--no-browser", action="store_true", help="Print the local playback URL.")
    args = parser.parse_args()
    trace = record()
    if args.export_pages:
        (HERE / "index.html").write_bytes(player_document(trace))
    elif not args.trace_only:
        play(trace, open_browser=not args.no_browser)
