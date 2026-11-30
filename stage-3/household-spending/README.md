# U.S. household spending case study

The Python source builds a 75-step report.
The [published report](https://wenyuchiou.github.io/AutoResearchAgent/stage-3/household-spending/)
is hosted on GitHub Pages. Use the left and right arrow keys or
the toolbar. Use the chapter links to jump to a section. During Figure 1, each step highlights the part of the diagram being explained. Select the figure to open it at full size.

Run the Python report locally with Python 3.11 or newer.

```sh
python household_spending_case_study.py
```

Rebuild the static page and playback trace after changing the report.

```sh
python household_spending_case_study.py --export-pages
```

The report bundles the Edtrace player, the case-study figures, and the
recorded prompt from Table S3. The build uses the saved study outputs.

[Quarterly data for the aging and feedback figures](data/sq2-sq3-five-run-bands.csv) show medians and ranges across five runs with the same central price and income path and a temperature of 0.7. SQ2 reruns all eight spending categories. SQ3 reruns gasoline decisions and uses the archived non-gasoline spending for both price rules. The feedback difference is calculated within each matched run.

[Table 4 results](data/2030-five-paired-runs.csv) give the 2030 medians and range of the added feedback gap.
