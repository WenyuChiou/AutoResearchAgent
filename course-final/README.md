# AutoResearchAgent final project

AutoResearchAgent helps researchers review the literature, choose a direction, and plan an experiment. The team used it to design a study of population aging and U.S. household spending.

| Material | Where to find it |
| --- | --- |
| Team presentation | [Open the interactive presentation](https://wenyuchiou.github.io/AutoResearchAgent/?v=1d0c0a5fa98a) |
| Final project paper | Open the team report, `Final_Project_Paper.pdf`, from the course submission. |
| Customized harness | [Download the harness source and design guides](auto-researchagent-harness-source.zip?raw=true) |
| Household-spending simulation | [Download the simulation and reproduction code](household-spending-project-code.zip?raw=true) |
| Prepared simulation inputs | [Download the historical and forecast inputs](household-spending-run-inputs.zip?raw=true) |

## Household-spending paper

Wenyu Chiou and Hongyu Deng. 2026. *Simulating U.S. Household Spending Under Population Aging Using Large Language Models*. Lehigh University. Released December 4, 2026. [alphaXiv preprint](https://www.alphaxiv.org/abs/2612.llm-household-spending-aging)

## Harness design and setup

Extract the harness ZIP and start with its `README.md`. The source covers the three stages, their shared records and checks, and the local project workspace. The README links to the stage designs and gives setup and offline CLI commands. [Browse the plugin at the implementation commit used for the report](https://github.com/WenyuChiou/AutoResearchAgent/tree/920a07a538a62e2b2a6835dacd23bc4e854c05cb/plugins/auto-research-agent)

## Reproduce the household-spending results

Extract the simulation ZIP and follow its `README.md` to rebuild the historical comparison and future-scenario summaries from the saved aggregate outputs. This workflow makes zero model calls.

Extract the prepared inputs ZIP alongside the study code. The inputs cover the 200 historical profiles, the 500 forecast starting states, quarterly price and income paths, population weights, and gasoline market data. Open the included RUN-INPUTS.md for sources, checksums, and the files needed by each runner.

Fresh model calls require the pinned Ollama environment. The original SQ2 launcher also verifies archived prompt and completion records. To resume a sealed SQ3 execution, use the original code and its matching run data. [Source commit cited in the preprint](https://github.com/WenyuChiou/AutoResearchAgent/tree/e77c1afd54089d83929d644088230e0eb6f48c8e/course-final)
