"""Play the U.S. household spending case study using Edtrace and the reviewed study results.

Run this file with Python 3.11 or newer. The companion folders contain the
player runtime, the study figures, and the recorded prompt. Use --export-pages
to rebuild the GitHub Pages entry, --trace-only to record the talk, or
--no-browser to print the local player address.
"""

import argparse
from collections.abc import Sequence
from dataclasses import asdict
from hashlib import sha256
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
STUDY_TITLE = 'Simulating U.S. Household Spending Under Population Aging Using Large Language Models'
PROMPT_PDF = "sources/recorded-spending-prompt.pdf"
SUPPLEMENT_PDF = "sources/supplementary-material.pdf"
TRACE_PATH = HERE / "var" / "traces" / f"{ENTRY}.json"
OBSERVED = "images/observed-bls.png"
WORKFLOW = "images/household-loop.png"
SQ1_COMPARISON = "images/sq1-quarterly-comparison.png"
SQ1_TABLE = "images/sq1-table-3.png"
AGING = "images/sq2-quarterly-four-scenarios.png"
FEEDBACK = "images/sq3-regional-total-spending-feedback-effect.png"
AGING_DATA = "data/sq2-quarterly-growth-by-seed.csv"
FEEDBACK_DATA = "data/sq3-regional-quarterly-paired-effects.csv"

SQ2_GROWTH = [
    ["Year", "Fixed", "+5 pp", "+10 pp", "+15 pp"],
    ["2026", "2.71%", "2.36%", "2.01%", "1.65%"],
    ["2027", "2.48%", "2.13%", "1.77%", "1.41%"],
    ["2028", "2.35%", "2.00%", "1.64%", "1.28%"],
    ["2029", "2.32%", "1.97%", "1.61%", "1.24%"],
    ["2030", "2.32%", "1.97%", "1.61%", "1.24%"],
]

SQ3_GAP = [
    ["Increase in 65+ share", "Added spending gap"],
    ["+5 pp", "−0.25 pp"],
    ["+10 pp", "−0.32 pp"],
    ["+15 pp", "−0.47 pp"],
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


def figure_caption(label: str, description: str, *, data_path: str | None = None) -> str:
    data_link = f' <a href="{escape(data_path)}">Plot data (CSV)</a>' if data_path else ""
    return (
        f'<figcaption class="figure-caption"><strong>{escape(label)}</strong> '
        f'{escape(description)}{data_link}</figcaption>'
    )


def with_note(note: str, visual: str) -> str:
    return f'<div class="paired-visual"><ul class="visual-note"><li>{note}</li></ul>{visual}</div>'


def study_figure(
    path: str, alt: str, label: str, description: str, *, data_path: str | None = None,
    css_class: str = "study-figure",
) -> str:
    image_path = escape(path)
    return (
        f'<figure class="{escape(css_class)}">'
        f'<a href="{image_path}" target="_blank" rel="noopener" title="Open the full-size image">'
        f'<img src="{image_path}" alt="{escape(alt)}"></a>'
        f'{figure_caption(label, description, data_path=data_path)}</figure>'
    )


def spending_prompt_table() -> str:
    history = (
        ("housing", "2792.86", "2824.63", "2860.83", "2869.41", "2870.84"),
        ("groceries", "1177.63", "1190.30", "1202.75", "1206.41", "1210.51"),
        ("food away", "550.60", "555.71", "556.80", "562.11", "565.97"),
        ("transportation", "1565.69", "1583.50", "1603.79", "1608.60", "1609.41"),
        ("healthcare", "1397.19", "1408.36", "1433.41", "1435.82", "1449.92"),
        ("insurance pensions", "459.43", "464.65", "470.61", "472.02", "472.26"),
        ("entertainment", "465.42", "470.72", "476.75", "478.19", "478.42"),
        ("other", "1920.44", "1942.28", "1967.18", "1973.07", "1974.06"),
    )
    history_rows = "".join(
        f'<tr><th scope="row"><em>{category}</em></th>'
        + "".join(f"<td><strong><em>{amount}</em></strong></td>" for amount in amounts)
        + "</tr>"
        for category, *amounts in history
    )
    return f"""<div class="table-wrap prompt-example">
<table class="prompt-blocks">
<caption>Table 2. Household spending prompt adapted from Table S3.</caption>
<thead><tr><th scope="col">Prompt block</th><th scope="col">Example</th></tr></thead>
<tbody>
<tr><th scope="row">Household profile</th><td><em>Decide spending for this US consumer unit in <strong>2026 Q1</strong>. Use the information below. Fixed profile: <strong>South</strong>, reference age <strong>76</strong> at sampling, <strong>2</strong> people, <strong>0</strong> earners, <strong>owner with mortgage</strong>, <strong>4</strong> vehicles.</em></td></tr>
<tr><th scope="row">Income and prices</th><td>
<p><em>Your estimated annual income before taxes is <strong>$125,185.71</strong>. Of that, <strong>$69,054.96</strong> comes from retirement or Supplemental Security Income linked to inflation, and <strong>$56,130.75</strong> comes from other sources. You have <strong>$0.00</strong> in wages. Your starting annual income was <strong>$123,304.84</strong>. You can spend up to <strong>$31,209</strong> this quarter.</em></p>
<p><em>Since last quarter, overall prices rose by <strong>0.761%</strong> and health care prices rose by <strong>0.858%</strong>. Wages in the broader economy rose by <strong>0.845%</strong>. The gasoline price forecast for this year is <strong>$3.07 per gallon</strong>.</em></p>
</td></tr>
<tr><td colspan="2">
<p><strong>Spending history and reference</strong></p>
<p><em>Nominal USD by category | previous four simulated quarters, oldest first | same-season price-adjusted reference</em></p>
<div class="table-wrap prompt-history" role="region" aria-label="Spending history in dollars" tabindex="0">
<table aria-label="Spending history and reference in dollars">
<thead><tr><th scope="col">Category</th><th scope="col"><strong><em>2025 Q1</em></strong></th><th scope="col"><strong><em>2025 Q2</em></strong></th><th scope="col"><strong><em>2025 Q3</em></strong></th><th scope="col"><strong><em>2025 Q4</em></strong></th><th scope="col">Reference</th></tr></thead>
<tbody>{history_rows}</tbody>
</table>
</div>
</td></tr>
<tr><th scope="row">Decision and output</th><td><em>The reference already reflects price changes. Consider how purchasing power, housing and routine obligations affect the budget. Change categories where the household would cut back, substitute, or defer a purchase. Keep a category at zero adjustment when the information supports its reference. Return only eight integer percentage adjustments from -100 to 150 in the table order. Their implied spending must total at most <strong>31209</strong>.</em></td></tr>
</tbody>
</table>
</div>
<p class="prompt-note">Income and prices are written out from the recorded inputs. Values that vary are <strong><em>bold italic</em></strong>.</p>
<p><a href="{escape(PROMPT_PDF)}">Original prompt (Table S3 PDF)</a> · <a href="{escape(SUPPLEMENT_PDF)}">Model settings and supplementary methods</a></p>"""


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
        ("survey", "We start with a <strong>survey-based profile, a spending basket, and a budget</strong>. "
                   "This household enters 2026 with spending from its four simulated quarters of 2025."),
    )),
    ("Quarterly household spending", (
        ("household-inputs", "Each quarter, the <strong>prompt</strong> gives the model the household’s profile, prices, income, and recent spending. "
                             "It also gives a reference amount for each category and a budget for the quarter."),
        ("model-decision", "The <strong>large language model</strong> proposes how much to raise or lower each of the eight reference amounts, as a percentage. "
                           "We ran <a href=\"https://gemma.ai/models/gemma-4/model-card/\">Gemma 4 12B</a> locally with "
                           "<a href=\"https://docs.ollama.com/api/chat\">Ollama</a>."),
        ("spending-categories", "The eight categories are <strong>housing, food at home, food away from home, transportation, health care, personal insurance and pensions, entertainment, and other spending</strong>."),
        ("convert-spending", "The program <strong>converts those percentages to dollars</strong>. "
                             "If the total exceeds the budget, it reduces all eight amounts by the same proportion."),
        ("save-spending", "The program saves the final amounts so the household sees them in <strong>next quarter’s spending history</strong>."),
    )),
    ("Gasoline price feedback", (
        # Central simulation, +10 percentage points by 2030.
        ("fuel-purchases", fuel_example(
            "2026 Q1 · Simulated household purchases",
            "24.549 billion gal",
            "One household buys 132.4 gal. We combine purchases from all 500 households using survey-based weights to estimate the U.S. total.",
        )),
        ("gasoline-stocks", fuel_example(
            "2026 Q1 · Gasoline left in storage",
            "34.296 − 24.549 = 9.747",
            "Add net supply to opening stock, then subtract other uses and household purchases. All amounts are in billion gallons.",
        )),
        ("price-rule", fuel_example(
            "Price multiplier from Q1 stocks",
            "(9.521 ÷ 9.747)<sup>0.1853</sup> ≈ 0.9957",
            "Stock ends above the 9.521 reference, so the multiplier is below 1. The exponent comes from historical data.",
        )),
        ("return-price", fuel_example(
            "2026 Q3 · Pump price two quarters later",
            "$3.066 × 0.9957 ≈ $3.053",
            "Apply the multiplier to the projected Q3 price. Households see the new price in dollars per gallon.",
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
            "The solid return arrow carries forward spending history. The dashed return arrow feeds the updated pump price "
            "back to the household two quarters later.",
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
    text("- **SQ3.** How much does gasoline price feedback change the spending gap between an aging and a fixed age mix across U.S. regions and nationwide?")

    text("### 1.5 Study Goal")
    text("This study uses a **large language model** to estimate how an older U.S. age mix could change household spending. We start by checking the simulation against **observed spending**.")

    text("## 02 · Data and Methods")
    text("### 2.1 Data Sources")
    text("- We use the **Consumer Expenditure Interview Survey** from the Bureau of Labor Statistics (BLS) to build household profiles and check the simulation against what households reported spending. [BLS survey microdata](https://www.bls.gov/cex/pumd.htm)")
    text(with_note('The <strong>survey medians</strong> show the spending levels we aim to reproduce for <strong>ages 45–54 (left)</strong> and <strong>65+ (right)</strong>.', study_figure(f"{OBSERVED}?v=age-labels", "Observed quarterly spending by region for ages 45–54 (a) and 65+ (b)", "Figure 2.", "Typical spending per household in four U.S. regions, based on BLS survey medians for 2023 Q1–2025 Q2. Panel (a) shows ages 45–54. Panel (b) shows ages 65+.")))  # @stepover

    text("- We use the **Consumer Price Index (CPI)** to work out what the same basket of purchases would cost in each historical quarter. [BLS Consumer Price Index](https://www.bls.gov/cpi/)")
    text("- We use **Congressional Budget Office (CBO)** inflation and wage projections to update prices and incomes through 2030. We compare different age mixes under the same price and income assumptions. [CBO outlook](https://www.cbo.gov/publication/61882)")
    text("- We use **U.S. Energy Information Administration (EIA)** projections as the starting path for pump prices. Its records of past prices and gasoline stocks help us estimate how storage affects later prices. [Gasoline price projections](https://www.eia.gov/outlooks/aeo/) · [Storage records](https://www.eia.gov/petroleum/supply/weekly/archive/)")

    text("### 2.2 Study Setup")
    text("- We group households by the **age of the survey’s reference person**. For the historical check, we focus on **45–54 and 65+**, two groups with different spending patterns. [BLS age table](https://www.bls.gov/opub/reports/consumer-expenditures/2023/)")

    text("- We simulate **200 household profiles** for the historical comparison, with 25 households in each age group in each of the four regions.")
    text("- Each historical group starts at its **late-2019 spending level**. We simulate four quarters in 2020 to build a spending history. We compare with BLS for **2023 Q1–2025 Q2**.")
    text("- For the **2026–2030 aging scenarios**, we use 500 households across six age groups, with 125 per region. Each starts from its saved 2025 spending history and year-end budget.")

    text("### 2.3 Quarterly Simulation Workflow")
    text(with_note('This <strong>prompt example</strong> gives a South household in <strong>2026 Q1</strong> its last four simulated quarters of spending, current prices, income, and a budget. The model returns one percentage change per category.', spending_prompt_table()))  # @stepover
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

    text("- We model aging by giving **households aged 65+** more weight. With **preset prices**, households follow the projected pump price. With **price feedback**, their purchases can change the price they see later.")
    text("- For the **historical check**, we compare the LLM and two other methods against the same BLS spending data. The **CPI basket** adjusts a starting basket for price changes. **Seasonal ridge** also adjusts for region, age, and season using earlier BLS spending. [BLS Consumer Price Index](https://www.bls.gov/cpi/) · [Hoerl and Kennard, 1970](https://doi.org/10.1080/00401706.1970.10488634)")

    text("## 03 · Results")
    text("### SQ1 · Historical Spending")
    text(study_figure(
        SQ1_COMPARISON,
        "Historical LLM, CPI basket and seasonal ridge spending against BLS by region and age",
        "Figure 3.",
        "Quarterly spending medians by region and age, 2023 Q1–2025 Q2. "
        "The LLM replay uses rules chosen after seeing the scored BLS period. "
        "Shading spans the middle half of simulated spending.",
        css_class="study-figure results-figure",
    ))  # @stepover
    text(study_figure(
        SQ1_TABLE,
        "LLM, 14.61% scaled error and 51 of 80 directions. CPI basket, 15.99% and 48 of 80. "
        "Seasonal ridge, 12.36% and 50 of 80.",
        "Table 3.",
        "Scaled error measures the total absolute gap as a share of BLS spending, averaged across groups. "
        "The last column counts matching quarterly rises or falls out of 80.",
        css_class="study-figure table-image",
    ))  # @stepover
    text("- The LLM has a **14.61% level error** across groups. Its best fit is **South 65+ (6.42%)**. "
         "Seasonal ridge has the lowest error overall (12.36%).")
    text("- The LLM matches **51 of 80 quarterly rises or falls** but **understates the swings** in all eight groups. "
         "The replay is more useful for typical spending than individual quarters.")
    text("The historical comparison looks at typical spending. To estimate **total spending** in the next section, we multiply each group’s average by the number of households it represents.")

    text("### SQ2 · Spending under Population Aging")
    text(study_figure(
        AGING,
        "Quarterly spending growth under four age mixes in four U.S. regions and nationwide",
        "Figure 4.",
        "Growth in total spending per household with preset gasoline prices, 2026–2030. "
        "Lines show medians and bands span five runs on the same price and income path.",
        data_path=AGING_DATA,
        css_class="study-figure results-figure",
    ))  # @stepover
    text(table(
        "U.S. Q4 spending growth from the previous year’s Q4. Medians across five runs. "
        "Fixed keeps 2025 age shares. pp denotes percentage points added to the 65+ share by 2030.",
        SQ2_GROWTH,
        compact=True,
    ))  # @stepover
    text("- U.S. spending **continues to rise at a slower rate**. In 2030 Q4, year-over-year growth is "
         "**2.32%** with fixed age shares and **1.24%** in the +15-point scenario.")
    text("- Older households **spend less on average** in the simulation, so their rising share slows spending growth.")

    text("### SQ3 · What Gasoline Price Feedback Adds")
    text(study_figure(
        FEEDBACK,
        "Quarterly effect of gasoline price feedback on the spending gap in four U.S. regions and nationwide",
        "Figure 5.",
        "Effect of gasoline price feedback on the aging-related spending gap, 2026–2030. "
        "Both gaps use the fixed age mix with preset prices. Lines and bands show medians and ranges across five paired runs. "
        "Gasoline stocks exceed their historical range in the +15-point scenario.",
        data_path=FEEDBACK_DATA,
        css_class="study-figure results-figure",
    ))  # @stepover
    text(with_note(
        'The U.S. spending gap <strong>widens modestly</strong> with gasoline price feedback. '
        'The +10-point scenario adds <strong>0.32 percentage points</strong> to the gap by 2030 Q4.',
        table(
            "U.S. spending gap added by gasoline price feedback in 2030 Q4. "
            "Negative values indicate a wider gap. Medians across five paired runs.",
            SQ3_GAP,
            compact=True,
        ),
    ))  # @stepover
    text("- In the simulation, the older age mix **uses less gasoline**. "
         "More fuel stays in storage, lowering later pump prices and **reducing fuel spending further**.")

    text("## 04 · Conclusion")
    text("- The LLM replay **captures typical spending for some groups**. Its smaller quarterly swings limit what it tells us about short-term changes.")
    text("- U.S. spending per household **rises across all four scenarios** from 2025 Q4 to 2030 Q4. A larger share of older households slows that growth.")
    text("- Gasoline price feedback **slightly widens the gap from the fixed age mix** through lower pump prices. The age shift accounts for most of the gap.")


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

    playback_lines = {step["stack"][0]["line_number"] for step in frames}
    hidden = [n for n in range(1, len(lines) + 1) if n not in playback_lines]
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
<link rel="stylesheet" href="presentation.css?v={{STYLE_REVISION}}">
<script type="module" src="runtime/viewer-pages.js"></script>
</head>
<body>
<header class="report-header">
    <div class="study-heading">
        <p class="report-kind">Case Study</p>
        <h1>{{TITLE}}</h1>
        <p class="controls-help">Use <kbd>←</kbd> and <kbd>→</kbd> or the toolbar to move one step at a time. Select an image to enlarge it.</p>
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
    let activePrompt;
    const reportObserver = new MutationObserver(() => {
        syncWorkflow();
        const prompt = root.querySelector(".line.current-line:has(.prompt-example)");
        if (prompt === activePrompt) return;
        activePrompt = prompt;
        if (!prompt) return;
        requestAnimationFrame(() => {
            if (prompt === activePrompt && prompt.isConnected) {
                prompt.scrollIntoView({block: "start", behavior: "instant"});
            }
        });
    });
    reportObserver.observe(root, {childList: true, subtree: true, attributes: true, attributeFilter: ["class"]});
    root.addEventListener("keydown", event => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        const history = event.target.closest(".prompt-history");
        if (history && history.scrollWidth > history.clientWidth) event.stopPropagation();
    });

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


def player_path(step: int | None = None, *, version: str | None = None) -> str:
    query = {"trace": ENTRY, "animate": "1"}
    if version is not None:
        query["v"] = version
    if step is not None:
        query["step"] = str(step)
    return "?" + urlencode(query)


def player_document(trace: bytes) -> bytes:
    style_revision = sha256((HERE / "presentation.css").read_bytes()).hexdigest()[:12]
    page_version = sha256(trace + style_revision.encode("ascii")).hexdigest()[:12]
    chapters = []
    for index, step in enumerate(json.loads(trace)["steps"]):
        for rendering in step["renderings"]:
            if rendering["type"] == "markdown" and rendering["data"].startswith("## "):
                label = rendering["data"][3:].split(" · ", 1)[-1]
                url = player_path(index, version=page_version)
                chapters.append(f'<a href="{escape(url)}">{escape(label)}</a>')
    document = PLAYER.replace("{{TITLE}}", escape(STUDY_TITLE))
    document = document.replace("{{CHAPTERS}}", "\n".join(chapters))
    document = document.replace("{{STYLE_REVISION}}", style_revision)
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
        f"/{AGING_DATA}": ("text/csv; charset=utf-8", HERE / AGING_DATA),
        f"/{FEEDBACK_DATA}": ("text/csv; charset=utf-8", HERE / FEEDBACK_DATA),
    }
    for name in (OBSERVED, WORKFLOW, SQ1_COMPARISON, SQ1_TABLE, AGING, FEEDBACK):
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
