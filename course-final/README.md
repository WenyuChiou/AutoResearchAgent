# AutoResearchAgent final project

AutoResearchAgent connects literature review, direction selection, and experiment planning to a household-spending study.

| Material | Start here |
| --- | --- |
| Presentation | [Interactive team presentation](https://wenyuchiou.github.io/AutoResearchAgent/?v=1d0c0a5fa98a) |
| Final project paper | Use the team PDF supplied with the course submission. |
| Project code | [Download the simulation and reproduction source](household-spending-project-code.zip). |
| Customized harness | [Exact repository revision used for the course report](https://github.com/WenyuChiou/AutoResearchAgent/tree/920a07a538a62e2b2a6835dacd23bc4e854c05cb). |

## Reproduce the case-study results

Extract the project code and run the commands in its README. The quick-start workflow rebuilds the historical comparison and the forward summary tables from the saved aggregates. It makes zero model calls.

The archive also contains the original simulation routines, prompts and recorded model settings. A fresh run uses the archived household starting states, the matching input data and a local Ollama environment. The archive README identifies the three entry points and their input requirements.

## Inspect the customized harness

Start with the [plugin documentation at the course revision](https://github.com/WenyuChiou/AutoResearchAgent/tree/920a07a538a62e2b2a6835dacd23bc4e854c05cb/plugins/auto-research-agent). The same revision contains the [Stage 1 and Stage 2 skills](https://github.com/WenyuChiou/AutoResearchAgent/tree/920a07a538a62e2b2a6835dacd23bc4e854c05cb/plugins/auto-research-agent/skills) and the [Stage 3 planning CLI](https://github.com/WenyuChiou/AutoResearchAgent/tree/920a07a538a62e2b2a6835dacd23bc4e854c05cb/plugins/auto-research-agent/cli/stage3_plan).
