# U.S. household spending case study

The Python source builds a 71-step report.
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

[Figure 4 data](data/sq2-quarterly-growth-by-seed.csv) give the growth rates for each of five runs on one price and income path at temperature 0.7. SQ2 reruns all eight categories.

[Figure 5 data](data/sq3-regional-quarterly-paired-effects.csv) give the median and full range of the feedback effect within paired runs by quarter, region, and age scenario. The two price rules share the archived non-gasoline spending.
