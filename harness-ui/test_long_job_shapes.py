"""The long-job shapes the V1 page tests use (fixtures/long_job_shapes.json) against the backend code that builds them.

Three times a test fixture invented a response shape the backend never sends, the tests passed and the real page misbehaved
(review-v1-refresh-policy-1129, R-P1). This test ties the fixture to the backend:
  * where the backend has a cheap static builder, it is called on an internal row and its key set must equal the fixture's
    (ProjectModelService._public_job / _public_offer, ProjectStage1SourceService._public_job, ProjectIntakeService._receipt);
  * elsewhere the construction code is parsed (ast) and the dict keys and status literals it builds must equal the fixture's
    (the work() results that become the POST answers, the read() views the overview carries, the follow-up dicts, the planned-query row);
  * the status lists in renderer/src/real-runtime.js are compared with the statuses the backend writes.
If the backend renames or drops a key the page relies on (status, model_status, job / job.status, dispatch.submitted, replayed,
query_status, operation, key, started_at, reservation_seconds, original_deadline_utc, followup.status, expires_at, active_jobs,
source_saved_pipeline_registered, stage1_status), a test here fails.
Backend code is found by class, function and content (ast), never by line number or by the exact text of a line: binding a value
to a local first, renaming a local, an f-string for a concatenation, an extra early return or a reformat does not fail here; a
changed key, field, status or path does. The page code is cut out by brace matching and compared with whitespace and comments
removed.
"""
# ruff: noqa: E402 -- the plugin modules are imported from the repository.
import ast
import inspect
import json
import re
import sys
import textwrap
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "auto-research-agent"
sys.path[:0] = [str(PLUGIN / name) for name in ("cli", "tests")]

from research_workspace_native import (
    planned_queries,
    project_intake,
    project_model,
    project_model_recovery,
    project_source_dispatcher,
    project_source_saved_pipeline,
    project_stage1,
    project_stage1_queries,
    project_stage1_source_http,
    project_stage1_source_service,
)

HERE = Path(__file__).resolve().parent
SHAPES = json.loads((HERE / "fixtures/long_job_shapes.json").read_text(encoding="utf-8"))["kinds"]
PAGE = (HERE / "renderer/src/real-runtime.js").read_text(encoding="utf-8")
Model = project_model.ProjectModelService
Source = project_stage1_source_service.ProjectStage1SourceService
Intake = project_intake.ProjectIntakeService


# ---------------------------------------------------------------- ast helpers
def function(obj):
    """The ast node of a function or method."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(obj)))
    return tree.body[0]


def literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        return Ellipsis


def keys_of(node):
    """Keys built by a dict display or a dict(...) call (including ** dict displays inside), as a set."""
    out = set()
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is None:
                inner = v.body if isinstance(v, ast.IfExp) else v
                if isinstance(inner, (ast.Dict, ast.Call)):
                    out |= keys_of(inner)
            else:
                out.add(literal(k))
    elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict":
        for kw in node.keywords:
            if kw.arg is None:
                inner = kw.value.body if isinstance(kw.value, ast.IfExp) else kw.value
                if isinstance(inner, (ast.Dict, ast.Call)):
                    out |= keys_of(inner)
            else:
                out.add(kw.arg)
    else:
        raise AssertionError("not a dict construction: " + ast.dump(node)[:120])
    return out


def value_of(node, key):
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is not None and literal(k) == key:
                return literal(v)
    for kw in getattr(node, "keywords", []):
        if kw.arg == key:
            return literal(kw.value)
    return Ellipsis


def is_dict(node):
    return isinstance(node, ast.Dict) or (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict")


def own_nodes(fn):
    """The nodes of fn itself, not of the functions defined inside it."""
    out = []

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            out.append(child)
            visit(child)

    visit(fn)
    return out


def local_values(fn, name):
    """The values fn assigns to the local `name` (`name = ...`)."""
    return [n.value for n in own_nodes(fn) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]


def bound_name(fn, node):
    """The local name fn assigns the construction `node` to, or None."""
    for n in own_nodes(fn):
        if isinstance(n, ast.Assign) and n.value is node and isinstance(n.targets[0], ast.Name):
            return n.targets[0].id
    return None


def returned(fn):
    """The dict constructions a function returns (its own returns, not nested functions'): `return {...}` / `return dict(...)`
    and `return name` where name is a local bound to a dict construction (each construction once)."""
    out = []
    for node in own_nodes(fn):
        if isinstance(node, ast.Return) and isinstance(node.value, (ast.Dict, ast.Call)):
            out.append(node.value)
        elif isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
            out += [v for v in local_values(fn, node.value.id) if is_dict(v) and all(v is not o for o in out)]
    return out


def nested_returned(fn):
    """The dict constructions the functions defined inside fn return (any depth, not fn's own returns)."""
    out = []
    for node in ast.walk(fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not fn:
            out += returned(node)
    return out


def builders(nodes, key, **match):
    """The dict constructions among nodes that build `key` (and whose literal fields equal `match`). At least one must exist;
    the callers then require every one of them to have the fixture's keys, so an added early return of another shape (an
    error answer, a replay) does not matter, and a second construction of the same answer with other keys still fails."""
    dicts = [n for n in nodes if is_dict(n)]
    found = [n for n in dicts if key in keys_of(n) and all(value_of(n, k) == v for k, v in match.items())]
    assert found, f"no returned dict builds {key!r} {match or ''}"
    # A dict among the same returns that shares at least half of a selected construction's keys (and two or more) is the same
    # answer built another way, e.g. with `key` renamed: it is returned too and must have the same keys. An error or replay
    # answer of another shape shares few keys and is left out. A dict that spreads the same local (`{**receipt, ...}`, whose
    # spread keys keys_of cannot see) is the same answer as well (review-615 P2-1).
    spreads = set().union(*(spread_names(f) for f in found))
    similar = [n for n in dicts if all(n is not f for f in found)
               and (spread_names(n) & spreads or any(len(keys_of(n) & keys_of(f)) >= max(2, (len(keys_of(f)) + 1) // 2) for f in found))]
    return found + similar


def spread_names(node):
    """The locals a dict display spreads (`{**receipt, ...}` -> {"receipt"})."""
    if isinstance(node, ast.Dict):
        return {v.id for k, v in zip(node.keys, node.values) if k is None and isinstance(v, ast.Name)}
    return {kw.value.id for kw in getattr(node, "keywords", []) if kw.arg is None and isinstance(kw.value, ast.Name)}


def chain(node):
    """x["a"][-1]["b"] -> ("x", ("a", -1, "b")); anything that is not a subscript chain on a name -> None."""
    keys = []
    while isinstance(node, ast.Subscript):
        key = literal(node.slice)
        if key is Ellipsis:
            key = "*"  # a computed index (a variable): its name is not a fact
        keys.append(key)
        node = node.value
    return (node.id, tuple(reversed(keys))) if isinstance(node, ast.Name) and keys else None


def resolves(fn, node, test):
    """test(node), or node is a local name and every assignment to it inside fn passes test (a value bound to a local first)."""
    if test(node):
        return True
    if isinstance(node, ast.Name):
        bound = [n.value for n in ast.walk(fn) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets)]
        return bool(bound) and all(test(value) for value in bound)
    return False


def prefixed(node, prefix):
    """The expression of `prefix + X` or f"{prefix}{X}" (a string literal prefix and one expression after it), else None."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and isinstance(node.left, ast.Constant) and node.left.value == prefix:
        return node.right
    if isinstance(node, ast.JoinedStr) and len(node.values) == 2:
        head, tail = node.values
        if isinstance(head, ast.Constant) and head.value == prefix and isinstance(tail, ast.FormattedValue) and tail.format_spec is None:
            return tail.value
    return None


def field_test(node, key, op, value):
    """`r.get(key) == value` or `r[key] == value` (op ast.Eq / ast.Is) on a name r: returns r, else None."""
    if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], op)):
        return None
    left, right = node.left, node.comparators[0]
    if not (isinstance(right, ast.Constant) and type(right.value) is type(value) and right.value == value):
        return None
    if isinstance(left, ast.Call) and getattr(left.func, "attr", None) == "get" and left.args and literal(left.args[0]) == key:
        target = left.func.value
    elif isinstance(left, ast.Subscript) and literal(left.slice) == key:
        target = left.value
    else:
        return None
    return target.id if isinstance(target, ast.Name) else None


def dicts_with(fn, **match):
    """Every dict construction under fn whose literal fields equal `match` (e.g. status='processing-intent')."""
    found = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Dict) or (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict"):
            if all(value_of(node, k) == v for k, v in match.items()):
                found.append(node)
    return found


def updates_with(fn, **match):
    """x.update(status=...) calls whose literal keywords equal `match`; returns their keyword names."""
    found = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "update":
            kws = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            if all(k in kws and literal(kws[k]) == v for k, v in match.items()):
                found.append(set(kws))
    return found


def constants(node):
    """"x" -> {"x"}; "x" if c else "y" -> {"x", "y"}; anything else -> set()."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return constants(node.body) | constants(node.orelse)
    return set()


def status_literals(fn):
    """Every status a function writes: status="x" keywords, ["status"] = "x" assignments, "status": "x" displays, and
    `*_status = "x" if c else "y"` names (both branches)."""
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.keyword) and node.arg == "status":
            out |= constants(node.value)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and literal(target.slice) == "status":
                    out |= constants(node.value)
                if isinstance(target, ast.Name) and target.id.endswith("status"):
                    out |= constants(node.value)
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if k is not None and literal(k) == "status":
                    out |= constants(v)
    return out


def page_list(name):
    match = re.search(r"\bconst\s+" + name + r"\s*=\s*\[([^\]]*)\]", PAGE)
    assert match, "page constant missing: " + name
    return re.findall(r"""['"]([^'"]*)['"]""", match.group(1))


def js_mask(src, start=0):
    """Two copies of src[start:] the same length: `code` with comments and string/template text blanked (the ${...} code of a
    template is kept), and `bare` with only the comments blanked. A '/' after an operator or an opening bracket starts a
    regular expression literal (blanked in both); after a name or a closing bracket it is division. Limit: a regular
    expression right after `)` (`if(a) /x/.test(a)`) is read as division, so its text is scanned as code; a brace in it can
    only make the cut longer or shorter, which makes a needle check fail, not pass wrongly (none of the page functions
    read here has one)."""
    src = src[start:]
    code, bare = list(src), list(src)

    def blank(out, a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    def template(i):  # src[i] is the backtick; returns the index after the closing one
        k = i + 1
        while k < len(src):
            if src[k] == "\\":
                k += 2
                continue
            if src[k] == "`":
                blank(code, i + 1, k)
                return k + 1
            if src.startswith("${", k):
                blank(code, i + 1, k)
                k = scan(k + 2, "}")
                i = k - 1
                continue
            k += 1
        return k

    def quote(i):
        k = i + 1
        while k < len(src) and src[k] != src[i] and src[k] != "\n":
            k += 2 if src[k] == "\\" else 1
        blank(code, i + 1, k)
        return k + 1

    def scan(i, stop=None):  # from i to the `stop` that closes at depth 0 (returns the index after it), or to the end
        depth, prev = 0, ""
        while i < len(src):
            c, d = src[i], src[i + 1:i + 2]
            if c == "/" and d == "/":
                e = src.find("\n", i)
                e = len(src) if e < 0 else e
                blank(code, i, e), blank(bare, i, e)
                i = e
                continue
            if c == "/" and d == "*":
                e = src.find("*/", i + 2)
                e = len(src) if e < 0 else e + 2
                blank(code, i, e), blank(bare, i, e)
                i = e
                continue
            if c == "`":
                i, prev = template(i), "`"
                continue
            if c in "'\"":
                i, prev = quote(i), c
                continue
            if c == "/" and (prev == "" or prev in "(,=:[!&|?{};+-*%<>~^" or re.search(r"\b(?:return|typeof|case|in|of)\s*$", src[max(0, i - 8):i])):
                k, cls = i + 1, False
                while k < len(src) and src[k] != "\n":
                    if src[k] == "\\":
                        k += 1
                    elif src[k] == "[":
                        cls = True
                    elif src[k] == "]":
                        cls = False
                    elif src[k] == "/" and not cls:
                        break
                    k += 1
                if k < len(src) and src[k] == "/":
                    blank(code, i + 1, k), blank(bare, i + 1, k)
                    i, prev = k + 1, ")"
                    continue
            if c in "{([":
                depth += 1
            elif c in "})]":
                if c == stop and depth == 0:
                    return i + 1
                depth -= 1
            if not c.isspace():
                prev = c
            i += 1
        return i

    scan(0)
    return "".join(code), "".join(bare)


def page_function(name):
    """The page function `name` (from `function name(` to its matching closing brace) as (text, in_code): text is its source
    with comments removed and whitespace dropped (so a reformat, a comment or a closing brace at the start of a line does
    not change it), in_code[i] tells whether text[i] is code (False inside a string or template text). The declaration is
    found in the masked code, so the same words in a comment or a string elsewhere are not taken for it."""
    code, bare = js_mask(PAGE)
    found = re.search(r"\bfunction\s+" + re.escape(name) + r"\s*\(", code)
    assert found, "page function missing: " + name
    params = found.end() - 1
    depth = 0
    for k in range(params, len(code)):
        depth += code[k] == "("
        depth -= code[k] == ")"
        if depth == 0:
            break
    body = code.index("{", k)
    depth = 0
    for end in range(body, len(code)):
        depth += code[end] == "{"
        depth -= code[end] == "}"
        if depth == 0:
            break
    assert depth == 0, "unbalanced braces in " + name
    keep = [k for k in range(found.start(), end + 1) if not bare[k].isspace()]
    return "".join(bare[k] for k in keep), [not code[k].isspace() for k in keep]


def page_has(function_text, needle):
    """needle (whitespace dropped, quote style ignored) occurs in the function's code: some occurrence starts outside a string."""
    text, in_code = function_text
    text, needle = text.replace('"', "'"), compact(needle).replace('"', "'")
    at = text.find(needle)
    while at >= 0:
        if in_code[at]:
            return True
        at = text.find(needle, at + 1)
    return False


def compact(text):
    return re.sub(r"\s+", "", text)


def receipt_keys():
    """Keys of the intake receipt of a committed write as the POST answer carries it."""
    perform = function(Intake._perform)
    built = dicts_with(perform, status="intent-recorded")  # found by content, whatever the local is called
    # the receipt recorded with the intent (one construction: the answer's keys come from it)
    assert len(built) == 1, f"{len(built)} constructions of the intent-recorded receipt in ProjectIntakeService._perform"
    keys = keys_of(built[0])
    assert updates_with(perform, status="saved"), "receipt.update(status='saved', **result) after commit (project_intake.py:276)"
    row = {k: "x" for k in keys}
    row["status"] = "saved"
    public = Intake._receipt(row)  # drops request, adds replayed and execution_authorized
    return set(public)


class Reading(unittest.TestCase):
    kind = SHAPES["reading"]

    def internal_job(self, public):
        """An internal job row as execute() builds it (project_model.py:1813-1852), from the fixture's public row."""
        row = {k: v for k, v in public.items() if k not in {"kind", "output_ref", "retirement", "retirement_offer", "output_preview",
                                                             "output_truncated", "output_sha256", "output_bytes"}}
        row.update(project_id="p", permit_sha256="9" * 64, deadline_at=public["started_at"] + public["reservation_seconds"],
                   provider_reserved=public["status"] not in {"intent-recorded", "queued"}, owner="t", runtime_binding={}, runtime_dir="x")
        for name in ("raw_output", "verified_receipt"):
            if name in row:
                row[name] = dict(row[name], path=name + ".txt")
        if "output_preview" in public:
            row["output_preview"] = public["output_preview"]
        return row

    def test_dispatch_answer_is_receipt_plus_queued_result_plus_job(self):
        execute = function(Model.execute)
        # the result the queued model call's worker hands back (whatever the inner function is called)
        for queued in builders(nested_returned(execute), "model_status", model_status="queued"):
            self.assertEqual(keys_of(queued), {"model_status", "offer_ref", "calls_reserved"})
        # the answer: {**receipt, ..., "job": ...}
        for final in builders(returned(execute), "job"):  # with every other return that spreads the same receipt
            self.assertIsInstance(final, ast.Dict)
            self.assertIn(None, final.keys, "{**receipt, ...}")
            self.assertEqual(keys_of(final), {"job"}, "the answer is {**receipt, <the queued result>, 'job': ...}")
        answer = self.kind["dispatch"]["answer"]
        self.assertEqual(set(answer), (receipt_keys() - {"request"}) | {"model_status", "offer_ref", "calls_reserved", "job"})
        self.assertEqual(answer["status"], "saved")
        self.assertIs(answer["replayed"], False)
        self.assertEqual(answer["model_status"], "queued")

    def test_job_rows_equal_the_public_job_builder(self):
        execute = function(Model.execute)
        rows = [n for n in ast.walk(execute) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict"
                and value_of(n, "status") == "intent-recorded"]
        self.assertTrue(rows)
        self.assertTrue({"key", "status", "started_at", "reservation_seconds", "offer_ref"} <= keys_of(rows[0]))
        overview = self.kind["inflight"]["overview"]["models"]
        jobs = [self.kind["dispatch"]["answer"]["job"], overview["jobs"][0],
                self.kind["terminal"]["success"]["overview"]["models"]["jobs"][0], self.kind["terminal"]["failure"]["overview"]["models"]["jobs"][0]]
        for public in jobs:
            internal = self.internal_job(public)
            if "analysis_draft" in public:
                internal["analysis_draft"] = public["analysis_draft"]
            built = Model._public_job(internal, "p")
            self.assertEqual(set(built), set(public), public["status"])
            for key in ("key", "operation", "status", "started_at", "reservation_seconds"):
                self.assertEqual(built[key], public[key], key)
        self.assertEqual(Model._public_job(self.internal_job(jobs[3]), "p")["retirement_offer"]["blocked_reason"],
                         jobs[3]["retirement_offer"]["blocked_reason"])

    def test_models_view_keys_and_active_jobs_fields(self):
        read = function(Model.read)
        models = self.kind["inflight"]["overview"]["models"]
        for view in builders(returned(read), "active_jobs"):
            self.assertEqual(keys_of(view), set(models))
        tuples = [literal(n) for n in ast.walk(read) if isinstance(n, ast.Tuple) and literal(n) == ("key", "status", "input_version", "brief_sha256")]
        self.assertTrue(tuples, "active_jobs rows carry only key/status/input_version/brief_sha256 (project_model.py:1149-1156)")
        self.assertEqual(set(models["active_jobs"][0]), set(tuples[0]))

    def test_offer_keys(self):
        offer = self.kind["inflight"]["overview"]["model_offers"]["offers"][0]
        context = {k: offer[k] for k in ("operation", "input_version", "brief_sha256", "budget_sha256", "prompt_sha256", "max_calls", "max_seconds",
                                          "expires_at", "work_ref", "snapshot_sha256")}
        public = Model._public_offer({"context": context, "offer_ref": offer["offer_ref"], "offer_sha256": offer["offer_sha256"]})
        offers = function(Model.offers)
        added = {literal(n.targets[0].slice) for n in ast.walk(offers) if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Subscript)
                 and getattr(n.targets[0].value, "id", None) == "public"}
        self.assertEqual(set(public) | added, set(offer))
        self.assertEqual(public["scope"], offer["scope"])

    def test_page_status_and_operation_lists_are_the_backends(self):
        # the job body (and its status = "running") lives in _run_job; _run only sets up local-verification metering and calls it
        self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "_run_job"
                            and getattr(n.func.value, "id", None) == "self" for n in ast.walk(function(Model._run))))
        written = status_literals(function(Model.execute)) | status_literals(function(Model._run)) | status_literals(function(Model._run_job))
        self.assertTrue({"intent-recorded", "queued", "running"} <= written)
        self.assertEqual(set(page_list("REAL_MODEL_ACTIVE")), {"intent-recorded", "queued", "running"})
        self.assertFalse(set(page_list("REAL_MODEL_ACTIVE")) & project_model.TERMINAL)
        self.assertEqual(set(page_list("REAL_MODEL_OPERATIONS")), project_model.OPERATIONS)
        for phase in ("success", "failure"):
            self.assertIn(self.kind["terminal"][phase]["overview"]["models"]["jobs"][0]["status"], project_model.TERMINAL)
        self.assertEqual(project_model_recovery.UNKNOWN & {"failed-or-unknown"}, {"failed-or-unknown"})


class SourceFetch(unittest.TestCase):
    kind = SHAPES["source"]

    def test_dispatch_answer(self):
        execute = function(Source.execute)
        work = builders(nested_returned(execute), "job_status", job_status="queued")
        work_keys = keys_of(work[0])
        for result in work:
            self.assertEqual(keys_of(result), work_keys)
        # the route adds dispatch=<dispatcher>.submit_saved(...) only under `status == "saved" and job_status == "queued" and
        # replayed is False` (the page's answer.dispatch?.submitted check relies on that gate)
        http = function(project_stage1_source_http.handle_sources)
        wanted = (("status", ast.Eq, "saved"), ("job_status", ast.Eq, "queued"), ("replayed", ast.Is, False))
        gated = []
        for node in ast.walk(http):
            if isinstance(node, ast.If) and isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.And):
                objects = [{field_test(v, *w) for v in node.test.values} - {None} for w in wanted]
                if set.intersection(*objects):  # the three checks read the same answer
                    gated += [kw for n in node.body for kw in ast.walk(n) if isinstance(kw, ast.keyword) and kw.arg == "dispatch"
                              and isinstance(kw.value, ast.Call) and getattr(kw.value.func, "attr", None) == "submit_saved"]
        self.assertTrue(gated, "handle_sources: dispatch=...submit_saved(...) inside `if ... status == 'saved' and job_status == 'queued' and replayed is False`")
        answer = self.kind["dispatch"]["answer"]
        self.assertEqual(set(answer), (receipt_keys() - {"request"}) | work_keys | {"dispatch"})
        submit = function(project_source_dispatcher.ProjectSourceDispatcher.submit_saved)
        ok = dicts_with(submit, submitted=True)
        self.assertTrue(ok)
        for row in ok:
            self.assertEqual(keys_of(row), set(answer["dispatch"]))
            self.assertEqual({k: value_of(row, k) for k in answer["dispatch"]}, answer["dispatch"])
        failed = self.kind["dispatch"]["not_dispatched_answers"]["start_unobserved"]["dispatch"]
        self.assertTrue(any(keys_of(n) == set(failed) and value_of(n, "status") == failed["status"] for n in dicts_with(submit, submitted=False)))
        replayed = self.kind["dispatch"]["not_dispatched_answers"]["replayed"]["dispatch"]
        self.assertTrue(any(keys_of(n) == set(replayed) for n in dicts_with(submit, submitted=False)))

    def test_source_view_and_job_rows(self):
        se = self.kind["inflight"]["overview"]["stage1"]["source_execution"]
        read = function(Source.read)
        for view in builders(returned(read), "source_saved_pipeline_registered"):
            self.assertEqual(keys_of(view), set(se))
        grant_rows = [n for n in ast.walk(read) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict" and "grant_ref" in keys_of(n)]
        self.assertEqual(keys_of(grant_rows[0]), set(se["grants"]["grant-1"]))
        public = next(iter(se["jobs"].values()))
        internal = dict(key=public["key"], grant_ref=public["grant_ref"], job_binding_sha256=public["job_binding_sha256"],
                        binding=dict(input_version=1, brief_sha256="b" * 64, scope=dict(selected=dict(work_id=public["work_ref"]))),
                        status=public["saved_status"], runner_invoked=public["runner_invoked"], invocation_claimed=public["invocation_claimed"],
                        invocation_observation=public["invocation_observation"], result=public["result"], failure=public["failure"])
        owned = Source._public_job(dict(internal), owned=True)
        self.assertEqual(set(owned), set(public))
        self.assertEqual(owned["status"], "dispatching")
        self.assertEqual(Source._public_job(dict(internal), owned=False)["status"], "execution-unknown", "an unowned unsettled job reads execution-unknown")
        for phase in ("success", "failure"):
            patch = self.kind["terminal"][phase]["job_patch"]
            row = dict(internal)
            row.update({k: v for k, v in patch.items() if k != "saved_status"})
            row["status"] = patch["saved_status"]
            built = Source._public_job(row, owned=True)
            self.assertEqual(set(built), set(public), phase)
            self.assertEqual({k: built[k] for k in patch}, patch, phase)

    def test_page_status_list_is_the_backends(self):
        service = inspect.getsource(Source)
        written = status_literals(ast.parse(textwrap.dedent(service)))
        self.assertTrue({"intent-recorded", "queued", "dispatching", "source-observation-saved", "failed-observed", "execution-unknown"} <= written)
        self.assertEqual(set(page_list("REAL_SOURCE_ACTIVE")), project_stage1_source_service.UNSETTLED - {"execution-unknown"})
        self.assertTrue(builders(returned(function(Source.read)), "source_saved_pipeline_registered"))


class SourceFollowup(unittest.TestCase):
    kind = SHAPES["sourceFollowup"]
    pipeline = function(project_source_saved_pipeline.SourceSavedPipeline.run_saved)

    def test_followup_dicts(self):
        start = dicts_with(self.pipeline, status="processing-intent")
        self.assertEqual(len(start), 1)
        followup = self.kind["inflight"]["job_patch"]["followup"]
        self.assertEqual(keys_of(start[0]), set(followup))
        # the follow-up carries the source job's own deadline: original_deadline_utc=<job>["transport_request"]["deadline_utc"],
        # directly or through a local bound to it
        deadline = [kw.value for kw in start[0].keywords if kw.arg == "original_deadline_utc"] if isinstance(start[0], ast.Call) else \
            [v for k, v in zip(start[0].keys, start[0].values) if k is not None and literal(k) == "original_deadline_utc"]
        self.assertEqual(len(deadline), 1, "the processing-intent follow-up sets original_deadline_utc")
        # the job row is the name the function also reads ["job_binding_sha256"] from (only the source job carries it; an
        # offer or a grant does not), whatever the local is called
        job_rows = {chain(n)[0] for n in ast.walk(self.pipeline) if isinstance(n, ast.Subscript) and chain(n) and chain(n)[1][:1] == ("job_binding_sha256",)}
        self.assertTrue(job_rows, "run_saved reads the source job's job_binding_sha256")
        from_job = lambda n: bool(chain(n)) and chain(n)[1] == ("transport_request", "deadline_utc") and chain(n)[0] in job_rows  # noqa: E731
        self.assertTrue(resolves(self.pipeline, deadline[0], from_job),
                        "original_deadline_utc is the source job's transport_request.deadline_utc: " + ast.unparse(deadline[0]))
        self.assertEqual(updates_with(self.pipeline, status="parser-observation-saved"), [set(self.kind["inflight"]["parsed"]["followup_patch"])])
        self.assertEqual(updates_with(self.pipeline, status="source-core-registered"), [set(self.kind["terminal"]["success"]["followup_patch"])])
        failed = dicts_with(self.pipeline, status="execution-unknown")
        self.assertTrue(failed)
        patch = self.kind["terminal"]["failure"]["followup_patch"]
        self.assertTrue(set(patch) - {"failure"} <= keys_of(failed[0]) | {"status"})
        failure = [n for n in ast.walk(failed[0]) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict" and value_of(n, "code") == patch["failure"]["code"]]
        self.assertEqual(keys_of(failure[0]), set(patch["failure"]))
        # the job deadline the follow-up carries is written as isoformat (project_stage1_source_service.py:731-734)
        self.assertTrue(any(isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "isoformat" for n in ast.walk(function(Source.execute))))

    def test_page_followup_states(self):
        self.assertEqual(page_list("REAL_FOLLOWUP_ACTIVE"), ["processing-intent", "parser-observation-saved"])


class Bootstrap(unittest.TestCase):
    kind = SHAPES["bootstrap"]
    Service = project_stage1_queries.ProjectStage1QueryService

    def test_dispatch_answer(self):
        for work in builders(nested_returned(function(self.Service.bootstrap)), "query_status", query_status="bootstrap-queued"):
            self.assertEqual(set(self.kind["dispatch"]["answer"]), (receipt_keys() - {"request"}) | keys_of(work))

    def test_view_and_job_statuses(self):
        read = function(self.Service.read)
        # the returned view that carries the jobs (found by content, whatever the local is called) and what is added to it
        view = builders(returned(read), "jobs")[0]
        keys = keys_of(view)
        name = bound_name(read, view)
        added = set()
        for node in ast.walk(read):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "update" and getattr(node.func.value, "id", None) == name:
                added |= {kw.arg for kw in node.keywords if kw.arg}
        q = self.kind["inflight"]["overview"]["stage1"]["query_execution"]
        self.assertTrue(set(q) <= keys | added | {"query_history", "query_offer"}, set(q) - keys - added)
        job_fields = [literal(n) for n in ast.walk(read) if isinstance(n, ast.Tuple) and isinstance(literal(n), tuple) and "permit_sha256" in literal(n)]
        self.assertTrue(set(q["jobs"][0]) <= set(job_fields[0]))
        written = status_literals(function(self.Service.bootstrap)) | status_literals(function(self.Service._bootstrap_worker))
        self.assertIn("dispatch-unobserved", written)
        self.assertIn("dispatching", status_literals(ast.parse(textwrap.dedent(inspect.getsource(self.Service)))))
        self.assertEqual(set(page_list("REAL_BOOTSTRAP_ACTIVE")), {"dispatch-unobserved", "dispatching"})


class Query(unittest.TestCase):
    kind = SHAPES["query"]

    def test_dispatch_answer(self):
        for work in builders(nested_returned(function(project_stage1_queries.ProjectStage1QueryService.execute)), "query_action_key"):
            self.assertEqual(keys_of(work), {"query_status", "query_action_key", "query_request_sha256", "stage1_complete"})
            self.assertEqual(set(self.kind["dispatch"]["answer"]), (receipt_keys() - {"request"}) | keys_of(work))
        execute = function(planned_queries.PlannedQueryService.execute)
        rows = dicts_with(execute, status="dispatch-unobserved")
        self.assertTrue(rows)
        self.assertEqual(self.kind["dispatch"]["answer"]["query_status"], "dispatch-unobserved")
        for row in rows:
            self.assertEqual(keys_of(row), set(self.kind["inflight"]["overview"]["stage1"]["query_execution"]["query_history"]["history"][0]))

    def test_history_view_and_stage1_status(self):
        history = self.kind["inflight"]["overview"]["stage1"]["query_execution"]["query_history"]
        for view in builders(returned(function(planned_queries.PlannedQueryService.view)), "history"):
            self.assertEqual(keys_of(view) | {"project_id", "index_sha256", "input_version"}, set(history))
        # stage1_status = "query-action-" + <the last pending row>["status"] (concatenation or f-string, directly or via a local)
        read = function(project_stage1.ProjectStage1Service.read)
        last_status = lambda n: (chain(n) or ("", ()))[1] == (-1, "status")  # noqa: E731
        stage = [n.value for n in ast.walk(read) if isinstance(n, ast.Assign) and any(chain(t) and chain(t)[1] == ("stage1_status",) for t in n.targets)]
        self.assertTrue(any(resolves(read, value, lambda n: prefixed(n, "query-action-") is not None and resolves(read, prefixed(n, "query-action-"), last_status))
                            for value in stage), "ProjectStage1Service.read sets stage1_status to 'query-action-' + the last pending row's status")
        self.assertEqual(self.kind["inflight"]["overview"]["stage1"]["stage1_status"], "query-action-dispatching")
        # the worker marks the intent dispatching: <state>["intents"][<key>]["status"] = "dispatching"
        worker = function(planned_queries.PlannedQueryService._run_metered)
        intent = lambda n: (chain(n) or ("", ()))[1][:1] == ("intents",) and len(chain(n)[1]) == 2  # noqa: E731
        marks = [n for n in ast.walk(worker) if isinstance(n, ast.Assign) and constants(n.value) == {"dispatching"} and any(
            isinstance(t, ast.Subscript) and literal(t.slice) == "status" and resolves(worker, t.value, intent) for t in n.targets)]
        self.assertTrue(marks, "PlannedQueryService._run_metered sets the intent's status to 'dispatching'")
        self.assertEqual(set(page_list("REAL_QUERY_ACTIVE")), {"dispatch-unobserved", "dispatching"})
        ended = status_literals(function(planned_queries.PlannedQueryService._run_metered))
        self.assertTrue({"completed", "execution-unknown"} <= ended)


class PageFields(unittest.TestCase):
    def test_the_page_reads_these_fields(self):
        """The recognition code reads exactly the fields the tests above tie to the backend."""
        # each needle must appear in the code of the function (cut by brace matching, comments removed, not inside a string);
        # whitespace and the quote style do not matter, the names do
        dispatch = page_function("realDispatchStarted")
        for needle in ("answer.status!=='saved'", "answer.replayed!==false", "answer.job_status==='queued'", "answer.dispatch?.submitted===true",
                       "answer.model_status==='queued'", "answer.job.status", "answer.query_status==='bootstrap-queued'", "answer.query_status==='dispatch-unobserved'"):
            self.assertTrue(page_has(dispatch, needle), "realDispatchStarted reads " + needle)
        jobs = page_function("realLongJobs")
        for needle in ("f?.original_deadline_utc", "se.source_saved_pipeline_registered===true", "grants?.[j.grant_ref]?.expires_at", "m?.active_jobs",
                       "j.reservation_seconds", "j?.started_at", "j?.operation==='plan-search'", "q.query_history?.history", "s.stage1_status"):
            self.assertTrue(page_has(jobs, needle), "realLongJobs reads " + needle)


if __name__ == "__main__":
    unittest.main()
