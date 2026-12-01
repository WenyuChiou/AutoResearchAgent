# Research Wiki quick start (Windows, zero quota)

中文：[QUICKSTART.zh-CN.md](QUICKSTART.zh-CN.md)

Three steps from nothing to an open Wiki. **This is zero-quota mode: it connects no model and no Codex, runs no search, and never starts a research run on its own**, so it spends no quota. You need Windows PowerShell 5.1 (built in), Git and Python 3.11 or newer.

## 1. Clone and install the dependencies

```powershell
git config --global core.longpaths true
git clone https://github.com/WenyuChiou/AutoResearchAgent.git
cd AutoResearchAgent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r harness-ui\requirements.txt
.\.venv\Scripts\python.exe harness-ui\setup_vendor.py
```

The last line downloads the frontend dependency `three.core.js` and checks its pinned hash. Git ignores that file, so a fresh clone does not have it, and the Wiki cannot start without it. With no network, add `--from-file <an existing three.core.js>`.

## 2. Self-check (read-only)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\doctor.ps1
```

Each line says "passed", or "not passed: reason; how to fix". While any required check fails, follow its fix and run the check again until the last line says all required checks passed. The check installs nothing and changes no system setting. Items marked frontend-test-only, real-run-only or advisory do not stop the Wiki from starting. The Codex item runs `codex --version` and `codex login status` (local state only: no model call, no search); add `-SkipCodex` to doctor to skip it. `Start-Wiki.ps1` already passes that switch when it calls doctor.

## 3. Start

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Open
```

The script creates the data directory (default `C:/ara`; use `-DataDir` for another short path), picks a free port, starts the Wiki and opens the browser. The first start takes roughly twenty to thirty seconds. Running it again never starts a second Wiki: if the same data directory already has one, the existing one is used.

- Dry run, starting nothing: add `-CheckOnly`.
- Stop: `powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop` (add the same `-DataDir` if you did not use the default).
- When the default port is busy the next free one is used and the program holding it is left alone. The script only stops the process that it started itself and can confirm is this project's Wiki.

Once it is open, type a title under "New research topic" on the home page and click "Create project".

## Real run (goes online, calls a model, spends quota)

`Start-Wiki.ps1 -Real` passes everything a real run needs to `run_v9.py`. Every item below must be given explicitly; a missing one stops the script with an error before anything starts, and there are no defaults:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Real `
  -DataDir D:\ara-real `
  -QueryRuntime <query runtime config file> -QueryRuntimeSha256 <its sha256> `
  -Codex <path of the codex executable> -CodexHome <dedicated CODEX_HOME directory> `
  -RunLimits <run limits json file> -Model <model name>
```

By default it only registers the query runtime, public sources and the model, and you authorize step by step in the page. To let the page create a whole-run permit, add `-EnableRunGrant` on its own (off by default). When it is on, the confirmation lists a separate line "the page will be able to create a whole-run permit", because one permit can cover several steps (for example searching, fetching sources and model reading of full papers).

- `-QueryRuntime` is the backend's `--stage1-query-runtime` config file (aliases `-ConfigFile` and `-ConfigSha256`). The script only computes its sha256 and compares it with your value; a different hash is refused.
- `-CodexHome` must already hold `config.toml`. `-MaterialsRoot` is optional, defaults to `<data directory>\materials`, and must already exist; the script does not create it.
- `-SourceCapSeconds` (1 to 300, default 300) is the deadline of one source acquisition. A real run needs 300 s because fetching, parsing and registration share that one deadline and each full verification takes seconds; the script passes `--source-cap-seconds 300` explicitly.
- `-ModelCapSeconds` (1 to 600, default 600) is the per-call deadline of one model job (planning, reading). The launcher's own default is only 120 s, and one reading job spends minutes on local verification alone, so the script passes `--model-cap-seconds 600` explicitly. 600 is the upper limit, and roughly half of it goes to local verification, so the time left for model generation is limited. Values outside 1..600 (or `-SourceCapSeconds` outside 1..300) are refused with a message; the launcher's upper limits are unchanged.
- **Size the `seconds` of the run limits file for the whole run.** It is one shared reservation, never refunded. Rule of thumb: `seconds` >= planning (`-ModelCapSeconds`, 600) + N papers x (model reading 600 + source acquisition `-SourceCapSeconds`, 300), with N = `source_reads`. For example `source_reads` 5 needs 600 + 5 x 900 = 5100 s. When the file is smaller, the confirmation prints the formula, the needed value and the current value (a hint only; it never blocks the start).
- The script only passes paths on. It never reads, writes or prints the content of those files (the exceptions: the sha256 above, and the five numbers it reads from the run limits file to show in the confirmation). Credentials stay in your own `CODEX_HOME`; none are in the script.
- Before starting it prints that the Wiki will go online, call a model and the quota limits, and asks for the confirmation word `START-REAL`; non-interactive runs use `-ConfirmReal START-REAL`. A wrong or missing word starts nothing. To see the command line first, add `-PrintCommand` (prints only; nothing is started or created).
- These options only register things; every step is still authorized in the page.
- `-Real` never reuses a Wiki that is already running (its limits and model may differ from what you just confirmed): if one is running for the data directory it exits and asks you to `-Stop` it first.
- **`-Real` alone is not enough to use a whole-run grant.** A grant only really runs when the Wiki is started through `run_v9_progression.py` with a consent file (`--stage-progression-consent <consent path> --stage-progression-consent-sha256 <its sha256>`). The consent is bound to the topic and its version, so the order is: create the topic and confirm its scope, write the consent, then restart with `run_v9_progression.py`. These steps are manual for now; the script neither writes the consent nor switches the entry point.

## Limits

- The one-click script defaults to zero-quota mode; use `-Real` for a real run, see the section "Real run" above (including the extra steps a whole-run grant needs). The command-line `--stage1-run-request` is no longer supported and is refused at start-up.
- At zero quota you can create a topic, write the scope and import an existing search plan, but you **cannot get literature**: without a search the ledger has no sources, and the "import a saved source package" entry does not exist yet.
- The script passes none of the Stage 2 or Stage 3 run configuration, so those stay off by default.
- The single entry point is `run_v9.py` (`Start-Wiki.ps1` is its one-click zero-quota start). The old launcher `run-project-workspace.py` is kept for compatibility only and is no longer recommended; options `run_v9.py` does not support are refused at start-up with an explanation.
- All project data lives in the data directory, outside the Git checkout. The path must stay short: `<data directory>/projects` may not exceed 60 characters, and the self-check tells you when it does.
- `Start-Wiki.ps1` uses `.venv` automatically when it exists; `-Python <path>` or the environment variable `ARA_PYTHON` selects another Python.
- Tested only on an existing Windows account, not on a clean new Windows account.
