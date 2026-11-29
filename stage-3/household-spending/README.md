# U.S. household spending case study

The Python source in this directory follows manuscript v96 and builds a 77-step report.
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
recorded prompt from Table S11. The build uses the saved study outputs.

[Quarterly data for Figures 4 and 5](data/sq2-sq3-five-path-gaps.csv).
Both figures use the temperature-0 results and show medians and ranges across five paired economic paths.
