"""The batch-reading status shapes the V1 page uses (fixtures/batch_reading_status_shapes.json) against the backend code.

The background continuation lives on cc/stage1-run-grant-background-20261129 (PR #599, head abfba9b9; the fixture names the commit),
not on main. This test parses the three backend files with ast and compares the dict keys and status literals they build with
the fixture, so a renamed or dropped key the page reads fails here first (the style of test_long_job_shapes.py).

Where the files are read from: BATCH_STATUS_BACKEND_DIR if set (a directory holding the three files, e.g. written there with
`git show origin/cc/stage1-run-grant-background-20261129:harness-ui/<file>`), else this harness-ui directory. If the background
version is not there (wiki_progression_attempts.py is missing), every test skips and says so; nothing is fetched or run.
"""
import ast
import json
import os
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "fixtures/batch_reading_status_shapes.json").read_text(encoding="utf-8"))
BACKEND = Path(os.environ.get("BATCH_STATUS_BACKEND_DIR") or HERE)
FILES = ("wiki_project_progression.py", "wiki_progression_attempts.py", "wiki_project_progression_http.py")
PRESENT = (BACKEND / "wiki_progression_attempts.py").is_file()
SKIP = (
    "background-continuation backend not in the tree: "
    f"{BACKEND / 'wiki_progression_attempts.py'} is missing (branch {FIXTURE['backend']['branch']}, "
    f"commit {FIXTURE['backend']['commit'][:8]}, not merged); set BATCH_STATUS_BACKEND_DIR to check it before the merge"
)
PAGE = (HERE / "wiki-stage1-ops.js").read_text(encoding="utf-8")


def shape(name):
    """A fixture shape with its base merged in (deep merge of dicts)."""
    entry = FIXTURE["shapes"][name]
    if "answer" in entry:
        return entry["answer"]

    def merge(base, extra):
        out = dict(base)
        for key, value in extra.items():
            out[key] = merge(base[key], value) if isinstance(value, dict) and isinstance(base.get(key), dict) else value
        return out

    return merge(shape(entry["base"]), entry["merge"])


def tree(name):
    return ast.parse((BACKEND / name).read_text(encoding="utf-8"))


def function(module, name):
    for node in ast.walk(module):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"no function {name}")


def call_keys(node):
    """Keyword names of a dict(...) call; ** expansions are returned separately as their source nodes."""
    assert isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict", ast.dump(node)[:80]
    return {kw.arg for kw in node.keywords if kw.arg}, [kw.value for kw in node.keywords if kw.arg is None]


def assigned_dict(fn, target):
    """The dict(...) call assigned to `target` inside fn (first one)."""
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == target for t in node.targets):
            if isinstance(node.value, ast.Call) and getattr(node.value.func, "id", None) == "dict":
                return node.value
    raise AssertionError(f"no {target} = dict(...)")


def kwarg(call, name):
    return next(kw.value for kw in call.keywords if kw.arg == name)


def branches(node):
    """The constant results of an expression: a constant, or each branch of a conditional expression."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return branches(node.body) | branches(node.orelse)
    return set()


def status_literals(fn):
    """String values given to a `status` keyword, assigned to a `status` name, or under a "status" dict key."""
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.keyword) and node.arg == "status":
            out |= branches(node.value)
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "status" for t in node.targets):
            out |= branches(node.value)
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "status" and isinstance(value, ast.Constant):
                    out.add(value.value)
    return out


@unittest.skipUnless(PRESENT, SKIP)
class BatchStatusShapes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prog = tree(FILES[0])
        cls.attempts = tree(FILES[1])
        cls.http = tree(FILES[2])

    def test_attempt_keys(self):
        public = function(self.attempts, "public")
        keys, spread = call_keys(assigned_dict(public, "out"))
        outcome = next(
            n.value for n in self.attempts.body
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "OUTCOME_FIELDS"
        )
        self.assertEqual(len(spread), 1)
        keys |= {ast.literal_eval(e) for e in outcome.elts}
        for name in ("running", "stopped_blocked", "stopped_resumable"):
            self.assertEqual(set(shape(name)["run"]["attempt"]), keys, name)

    def test_run_keys(self):
        view = function(self.prog, "_view")
        run_keys, spread = call_keys(assigned_dict(view, "run"))
        self.assertEqual(len(spread), 1, "**inspected['run'] in _view")
        inspect = function(self.http, "inspect")
        ret = next(n for n in ast.walk(inspect) if isinstance(n, ast.Return) and isinstance(n.value, ast.Call)
                   and any(kw.arg == "run" for kw in n.value.keywords))
        inspected, _ = call_keys(kwarg(ret.value, "run"))
        for name in ("running", "stopped_blocked", "stopped_resumable"):
            self.assertEqual(set(shape(name)["run"]), run_keys | inspected, name)

    def test_stop_keys(self):
        view = function(self.prog, "_view")
        comp = next(n for n in ast.walk(view) if isinstance(n, ast.DictComp))
        keys = {ast.literal_eval(e) for e in comp.generators[0].iter.elts}
        missing, _ = call_keys(next(n for n in ast.walk(view) if isinstance(n, ast.Call)
                                    and getattr(n.func, "id", None) == "dict"
                                    and any(kw.arg == "reason" for kw in n.keywords)))
        self.assertEqual(keys, missing, "both stop forms carry the same keys")
        for name in ("stopped_blocked", "stopped_resumable"):
            self.assertEqual(set(shape(name)["run"]["stop"]), keys, name)

    def test_papers_budget_step_estimate_keys(self):
        inspect = function(self.http, "inspect")
        run = shape("running")["run"]
        papers, _ = call_keys(assigned_dict(inspect, "papers"))
        self.assertEqual(set(run["papers"]), papers)
        budget_call = assigned_dict(inspect, "budget")
        budget, spread = call_keys(budget_call)
        self.assertEqual(len(spread), 1, "**{name: ... for model_calls, source_reads, search_calls, seconds}")
        comp = spread[0]
        budget |= {ast.literal_eval(e) for e in comp.generators[0].iter.elts}
        self.assertEqual(set(run["budget"]), budget)
        grant, _ = call_keys(kwarg(budget_call, "grant"))
        self.assertEqual(set(run["budget"]["grant"]), grant)
        step, _ = call_keys(assigned_dict(inspect, "step_now"))
        self.assertEqual(set(run["current_step"]), step)
        estimate = function(self.http, "time_estimate")
        ret = next(n for n in ast.walk(estimate) if isinstance(n, ast.Return))
        keys, _ = call_keys(ret.value)
        self.assertEqual(set(run["time_estimate"]), keys)

    def test_top_level_keys(self):
        view = function(self.prog, "_view")
        ret = next(n for n in ast.walk(view) if isinstance(n, ast.Return))
        added, _ = call_keys(ret.value)
        progress = function(self.prog, "_progress")
        output = next(n.value for n in ast.walk(progress) if isinstance(n, ast.Assign)
                      and getattr(n.targets[0], "id", None) == "output" and isinstance(n.value, ast.Dict))
        base = {ast.literal_eval(k) for k in output.keys} | {"input_version", "stage", "key"}
        self.assertEqual(set(shape("running")), base | added | {"started"})
        background = function(self.prog, "_background")
        started = next(n for n in ast.walk(background) if isinstance(n, ast.Return) and isinstance(n.value, ast.Call)
                       and any(kw.arg == "attempt_number" for kw in n.value.keywords))
        keys, _ = call_keys(started.value)
        self.assertEqual(set(shape("started")) - set(shape("running")), keys - {"status", "started"} - set(shape("running")))
        self.assertEqual(kwarg(started.value, "message").value, shape("started")["message"])

    def test_status_values(self):
        statuses = FIXTURE["statuses"]
        written = set()
        for name in ("_view", "_background", "_progress", "advance"):
            written |= status_literals(function(self.prog, name))
        listed = set(statuses["background"]) | set(statuses["precondition"]) | set(statuses["other"])
        self.assertEqual(listed, written, "every status the route returns is listed, and no other")
        for name in ("running", "stopped_blocked", "stopped_resumable", "saved", "in_progress"):
            self.assertIn(shape(name)["status"], listed, name)

    def test_codes_and_reasons_are_written_by_the_backend(self):
        source = "\n".join((BACKEND / name).read_text(encoding="utf-8") for name in FILES)
        for code, where in FIXTURE["resume_blocked_codes"].items():
            if code == "about":
                continue
            self.assertIn(f'"{code}"', source, f"{code} ({where})")
        for reason in FIXTURE["stop_reasons"]:
            if reason in ("about", "no-next-action"):
                continue  # no-next-action is written by the native continuation, passed through
            self.assertIn(f'"{reason}"', source, reason)


class NativeStopReasons(unittest.TestCase):
    """Runs on main: the native loop's stop reasons the page names are written by project_stage1_continuation.py."""

    def test_native_reasons(self):
        from research_workspace_native import project_stage1_continuation

        source = Path(project_stage1_continuation.__file__).read_text(encoding="utf-8")
        for reason in FIXTURE["native_stop_reasons"]:
            if reason != "about":
                self.assertIn(f'"{reason}"', source, reason)
                self.assertIn(f"'{reason}'", PAGE, f"the page names {reason}")


class PageAcceptsFixtureStatuses(unittest.TestCase):
    """Runs without the backend: the page recognises every status the fixture lists."""

    def test_page_set(self):
        accepted = set(re.findall(r"'([a-z-]+)'", re.search(r"const wsAllowedProgress = new Set\(\[([^\]]*)\]", PAGE).group(1)))
        statuses = FIXTURE["statuses"]
        for status in statuses["background"] + statuses["precondition"] + statuses["other"]:
            self.assertIn(status, accepted, status)


if __name__ == "__main__":
    unittest.main()
