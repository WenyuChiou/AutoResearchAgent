"""The query-result-limit acknowledgment shapes the V1 page tests use (fixtures/truncation_ack_shapes.json) against the backend.

A fixture that invents a field the backend never sends lets the page tests pass while the real page misbehaves
(review-v1-refresh-policy-1129, R-P1). This test builds a real synthetic ledger with the backend's own test helpers (no network,
no model call) and checks that the fixture's keys, status values, reason codes, request body and the facts its file:line notes
point at are the ones the backend produces. Backend code is located by name (module, class, function, via ast), never by line
number: the notes' line numbers are reading aids, so an edit that only moves lines does not fail here.
  * the offer cases (truncated, acknowledged, agent_acknowledged, not_truncated, unknown_total) have the key structure of the offers
    project_stage1_coverage.offers() builds for the same situations, and the values that are not placeholders equal;
  * the status values equal what CoverageReplay.truncation() can return and what the page's status table lists;
  * the request body is accepted by project_stage1_coverage.prepare() and has the keys the route accepts;
  * every reason code is raised in the file the fixture names (Core ones by CoverageReplay.check_acknowledgment), and the ones
    the Host raises carry the status named;
  * the record row has the keys and text of project_harness_record._stage1();
  * every file the fixture quotes exists, and the code each note points at (offers(), prepare(), FIELDS, BODY_FIELDS,
    _accepted_limits, MIN_RATIONALE_CHARS, the bind_plan callers, ...) says what the note says.
"""
import ast
import inspect
import json
import os
import re
import tempfile
import textwrap
import unittest
from copy import deepcopy
from pathlib import Path

import test_project_coverage_truncation as host_cases
from research_workspace_native import project_harness_record, project_stage1, project_stage1_coverage
from research_workspace_native.project_harness_record import _stage1
from research_workspace_native.project_stage1_coverage import offers
from research_workspace_native.project_stage1_coverage import prepare as _prepare
from research_workspace_native.session_api import SessionApiError
from stage1_coverage import rounds
from stage1_coverage.plan import compile_plan
from stage1_coverage.policy import evaluate
from stage1_coverage.run import CoverageLedger
from stage1_ledger.journal import LedgerError
from stage1_retrieval.runner import execute
from test_retrieval_execution import runtime
from test_stage1_coverage import proposal
import test_coverage_truncation as core_cases

HERE = Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "fixtures/truncation_ack_shapes.json").read_text(encoding="utf-8"))
# The backend sources the static checks read: plugins/auto-research-agent/cli, or another copy of it named by the test-only
# environment variable TRUNCATION_ACK_BACKEND_DIR (used to check the tests against other branches and mutated copies; the
# behavioural checks always use the imported modules).
BACKEND_ENV = "TRUNCATION_ACK_BACKEND_DIR"
CLI = Path(os.environ[BACKEND_ENV]).resolve() if os.environ.get(BACKEND_ENV) else Path(project_stage1_coverage.__file__).resolve().parents[1]
OPS = (HERE / "wiki-stage1-ops.js").read_text(encoding="utf-8")
BINDING, RUN = host_cases.BINDING, host_cases.RUN


def prepare(*args, **kwargs):
    """The Host route passes actor_type=human (project_stage1_coverage.py:380-403); the V1 page is that human form."""
    return _prepare(*args, actor_type="human", **kwargs)

# Values that are the backend's own words (compared literally); every other scalar is a placeholder (compared by type).
LITERAL = {"status", "rule", "limit", "rationale_min_chars", "unknown_total_result_count", "count", "source", "reason", "backend",
           "outcome", "result_count", "retrieved_count", "provider_total", "operation", "kind", "truncated", "schema_version",
           "recent_complete", "rounds", "rounds_with_accepted_truncation", "key", "label", "view", "path", "scientific_acceptance",
           "stage1_complete", "grants_external_permission", "budget_exhausted", "consecutive_zero_yield_rounds", "confirmed",
           "revision", "input_version"}


def skeleton(node, key=None):
    if isinstance(node, dict):
        return {k: skeleton(v, k) for k, v in node.items()}
    if isinstance(node, list):
        return [skeleton(v, key) for v in node]
    if key in LITERAL:
        return node
    return type(node).__name__


def function_node(obj):
    return ast.parse(textwrap.dedent(inspect.getsource(obj))).body[0]


def string_args(tree, call_name):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == call_name and node.args:
            if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                out.add(node.args[0].value)
    return out


# ---------------------------------------------------------------- locating backend code by content
# The fixture's file:line notes are reading aids. No assertion below uses a line number: code is found by module, class and
# function name (ast), so a backend edit that only moves lines never fails here, and an edit that changes a fact always does.
COVERAGE = "research_workspace_native/project_stage1_coverage.py"
STAGE1 = "research_workspace_native/project_stage1.py"
QUERIES = "research_workspace_native/project_stage1_queries.py"
RECORD = "research_workspace_native/project_harness_record.py"
INTAKE = "research_workspace_native/project_intake.py"
SESSION = "research_workspace_native/session_api.py"
ROUNDS = "stage1_coverage/rounds.py"
RUN_PY = "stage1_coverage/run.py"
TOTALS = "stage1_retrieval/totals.py"
_TREES = {}


def source_tree(path):
    """The parsed backend file, path relative to plugins/auto-research-agent/cli (or TRUNCATION_ACK_BACKEND_DIR)."""
    if path not in _TREES:
        _TREES[path] = ast.parse((CLI / path).read_text(encoding="utf-8"))
    return _TREES[path]


def scoped(tree):
    """(qualname, node) for every node under tree; qualname is the enclosing class/function chain, '' at module level."""
    out = []

    def visit(node, names):
        for child in ast.iter_child_nodes(node):
            out.append((".".join(names), child))
            visit(child, names + [child.name] if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else names)

    visit(tree, [])
    return out


def definition(path, qualname):
    """The one class or function called qualname (e.g. 'CoverageReplay.observe') in the file."""
    found = [node for scope, node in scoped(source_tree(path)) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
             and ".".join(filter(None, (scope, node.name))) == qualname]
    assert len(found) == 1, f"{path}: {qualname} defined {len(found)} times"
    return found[0]


def module_constant(path, name):
    """The literal value of the one module-level `name = ...` in the file."""
    values = [node.value for node in source_tree(path).body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)]
    assert len(values) == 1, f"{path}: {name} assigned {len(values)} times at module level"
    return ast.literal_eval(values[0])


def code_calls(node, callee):
    """callee(condition, "code", ...) calls under node, as (code, call)."""
    return [(n.args[1].value, n) for n in ast.walk(node) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == callee
            and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str)]


def raising_sites(path, callee, code):
    """The qualnames of the functions in the file that raise `code` through callee(condition, code, ...), with the calls."""
    return [(scope, node) for scope, node in scoped(source_tree(path)) if isinstance(node, ast.Call)
            and getattr(node.func, "id", None) == callee and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant) and node.args[1].value == code]


def truncation_statuses():
    """The status strings CoverageReplay.truncation() can return (its constant return values)."""
    tree = function_node(rounds.CoverageReplay.truncation)
    return {n.value.value for n in ast.walk(tree) if isinstance(n, ast.Return) and isinstance(n.value, ast.Constant)}


def dict_keys(node):
    """The literal keys of a dict(...) call or a {...} display (** spreads are not keys)."""
    if isinstance(node, ast.Dict):
        return {ast.literal_eval(k) for k in node.keys if k is not None}
    assert isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict", ast.dump(node)[:120]
    return {kw.arg for kw in node.keywords if kw.arg}


def branch(fn, name, value):
    """The body of the one `if name == "value":` (or elif) in fn, as a module node."""
    found = [n for n in ast.walk(fn) if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and len(n.test.ops) == 1
             and isinstance(n.test.ops[0], ast.Eq) and getattr(n.test.left, "id", None) == name
             and isinstance(n.test.comparators[0], ast.Constant) and n.test.comparators[0].value == value]
    assert len(found) == 1, f"{fn.name}: `if {name} == {value!r}` found {len(found)} times"
    return ast.Module(body=found[0].body, type_ignores=[])


def bind_plan_calls(path, tree=None):
    """(qualname, call) of every x.bind_plan(...) call in the file."""
    return [(scope, node) for scope, node in scoped(tree or source_tree(path))
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "bind_plan"]


def keyword(call, name):
    found = [kw.value for kw in call.keywords if kw.arg == name]
    assert len(found) == 1, f"keyword {name} passed {len(found)} times"
    return found[0]


def root_name(expr):
    """self.config["caps"]["max_results"] -> 'self'."""
    while isinstance(expr, (ast.Attribute, ast.Subscript)):
        expr = expr.value
    return getattr(expr, "id", None)


class Built(unittest.TestCase):
    """A synthetic ledger (backend test helper) with one query in each situation the page has to show."""

    def setUp(self):
        helper = host_cases.HostTruncationTests("test_offer_shows_facts_and_host_records_who_and_which_state")
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        self.helper, self.core = helper, helper.core
        self.ledger = self.core.make()
        self.ids = list(self.ledger.coverage_state().queries)
        self.cut = self.core.observe(self.ledger, self.ids[0], "total-truncated", truncated=True)
        self.full = self.core.observe(self.ledger, self.ids[1], "total-complete")
        self.unknown = self.core.observe(self.ledger, self.ids[2], "rows")

    def offer(self, query):
        report = dict(state_sha256=self.ledger.state_hash())
        return self.helper.receipt_offer(self.ledger, query)[0], report

    def acknowledge(self, reason=None):
        offer, report = self.offer(self.cut)
        body = self.helper.body(offer)
        if reason is not None:
            body["review"]["truncation_acknowledgment"]["rationale"] = reason
        method, args, _ = prepare(self.ledger, BINDING, RUN, report, body, "synthetic-reviewer")
        getattr(self.ledger, method)(**args)


class Offers(Built):
    def check_case(self, name, query):
        real, _ = self.offer(query)
        fixture = FIXTURE["receipt_offer"]["cases"][name]
        self.assertEqual(set(real), set(fixture), name + ": offer item keys")
        self.assertEqual(skeleton(real["document"]), skeleton(fixture["document"]), name + ": document structure and literal values")
        self.assertEqual(real["operation"], "receipt")
        return real

    def test_the_four_cases_equal_the_real_offers_before_and_after_the_acknowledgment(self):
        self.check_case("truncated", self.cut)
        self.check_case("not_truncated", self.full)
        self.check_case("unknown_total", self.unknown)
        self.acknowledge()
        real = self.check_case("acknowledged", self.cut)
        receipt = real["document"]["current_receipt"]
        self.assertEqual(sorted(receipt["truncation_acknowledgment"]),
                         ["acknowledged_by", "rationale", "reviewed_state_sha256", "truncated_backends"])
        self.assertEqual(real["document"]["truncation"]["status"], "acknowledged")

    def test_an_old_agent_acceptance_equals_the_real_offer_and_never_counts(self):
        if "agent-acknowledged" not in truncation_statuses():
            self.skipTest("the backend does not return agent-acknowledged yet (Core human-only rule, #603); the page already knows it")
        # A ledger written before the human-only rule: the receipt API refuses this, so the old event is appended through the
        # raw journal path (as plugins/auto-research-agent/tests/test_coverage_truncation.py does).
        value = self.core.acknowledgment(self.ledger, acknowledged_by="agent:synthetic")
        with self.ledger.writing():
            self.ledger._coverage_append(dict(
                kind="CoverageReceipt", query_event_id=self.cut, truncated=True, note="synthetic agent note",
                replaces_event_id=self.ledger.coverage_state().receipts[self.cut]["event_id"], truncation_acknowledgment=value))
        real = self.check_case("agent_acknowledged", self.cut)
        self.assertEqual(real["document"]["truncation"]["status"], "agent-acknowledged")
        self.assertEqual(evaluate(self.ledger.coverage_state())["acknowledged_truncations"], [])
        # the researcher can still confirm it on the same offer (the page offers the control: wsAckKnown)
        self.acknowledge()
        self.assertEqual(self.offer(self.cut)[0]["document"]["truncation"]["status"], "acknowledged")


class MultiBackend(unittest.TestCase):
    """Real two-backend ledgers: the backend reads a provider total only from openalex (totals.py:28,30), so a query that
    ran on more than one backend always has a source with no total next to the one that has it."""

    CASES = {
        "multi_backend": (["openalex", "semantic-scholar"], 2, [("openalex", "total-truncated"), ("semantic-scholar", "rows")]),
        "known_and_capped": (["openalex", "semantic-scholar"], 1, [("openalex", "total-truncated"), ("semantic-scholar", "rows")]),
        "unknown_below_cap": (["semantic-scholar"], 2, [("semantic-scholar", "rows")]),
    }

    def build(self, name):
        backends, limit, modes = self.CASES[name]
        core = core_cases.TruncationRuleTests("test_default_binding_records_provider_total_rule")
        core.setUp()  # the fixed ledger clock
        self.addCleanup(core.doCleanups)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        value = proposal()
        value["clusters"] = value["clusters"][:1]
        compile_plan(value, root / "plan", as_of="2026-09-20", actor="synthetic")
        ledger = CoverageLedger.create(root / "run", run_id="synthetic", objective=value["topic"], research_hub_pin=runtime(root))
        ledger.bind_plan(root / "plan", backends=backends, limit=limit)
        ledger.open_round()
        query = ledger.start_planned(list(ledger.coverage_state().queries)[0])
        for backend, mode in modes:
            (root / "mode.txt").write_text(mode)
            execute(ledger.root, query, backend)
        done = ledger.complete_query(query)
        ledger.extract()
        return ledger, done

    def offer(self, ledger, query):
        report = dict(state_sha256=ledger.state_hash())
        row = next(r for r in offers(ledger, BINDING, RUN, report)["offers"] if r["operation"] == "receipt" and r["document"]["query_event_id"] == query)
        return row, report

    def review(self, row, **changes):
        review = dict(truncated=True, note="synthetic note", truncation_acknowledgment=dict(
            truncated_backends=row["document"]["truncation"]["known_truncated_backends"], rationale="synthetic reason with several different words"))
        review.update(changes)
        return dict(operation="receipt", offer_ref=row["offer_ref"], offer_sha256=row["offer_sha256"], review=review)

    def test_the_cases_equal_the_real_offers_and_the_page_rules_are_the_backend_ones(self):
        outcomes = {}
        for name in self.CASES:
            ledger, query = self.build(name)
            row, report = self.offer(ledger, query)
            fixture = FIXTURE["receipt_offer"]["cases"][name]
            self.assertEqual(skeleton(row["document"]), skeleton(fixture["document"]), name)
            facts = row["document"]["truncation"]
            self.assertEqual(facts["status"], "truncated", name)
            if name == "multi_backend":
                # a source with a total that was cut off and a source with none below the cap: Core accepts the confirmation
                _, args, payload = prepare(ledger, BINDING, RUN, report, self.review(row), "synthetic-reviewer")
                self.assertEqual([r["backend"] for r in payload["truncation_acknowledgment"]["truncated_backends"]], ["openalex"])
                outcomes[name] = "accepted"
                continue
            # the page offers no confirmation here; the backend refuses it too (rounds.py:297)
            with self.assertRaises(LedgerError) as caught:
                prepare(ledger, BINDING, RUN, report, self.review(row), "synthetic-reviewer")
            self.assertEqual(str(caught.exception), "acknowledgment-needs-known-truncation", name)
            ledger.receipt(query, truncated=False, note="synthetic note")
            after, _ = self.offer(ledger, query)
            outcomes[name] = after["document"]["truncation"]["status"]
        # what the page says: a receipt saying "no" resolves a query with no evidence of a cut (rounds.py:268-270) and does
        # nothing for one where a source with no total filled the cap (rounds.py:249-252); for that one the page names no way out,
        # because the bound plan cannot be revised (see the test below)
        self.assertEqual(outcomes, {"multi_backend": "accepted", "known_and_capped": "truncated", "unknown_below_cap": "not-truncated"})


class Statics(unittest.TestCase):
    def test_the_page_and_fixture_know_every_status_the_backend_returns(self):
        # Direction of the check: the page must be able to show every status CoverageReplay.truncation() can return, so a
        # status the backend adds and the page does not know fails here. The page knowing one more status than the backend
        # sends today is safe (that branch just never runs) and lets the page land before the backend change.
        backend = truncation_statuses()
        known = set(FIXTURE["receipt_offer"]["status_values"])
        self.assertLessEqual(backend, known, "every status the backend can return is a known status of the fixture and page")
        used = {case["document"]["truncation"]["status"] for case in FIXTURE["receipt_offer"]["cases"].values()}
        self.assertLessEqual(backend, used, "the fixture shows every status the backend can return")
        self.assertLessEqual(used, known, "every case shows a known status")
        table = re.search(r"const wsTruncationStatus = v1Lazy\(\{(.*?)\n\}\);", OPS, re.S)
        self.assertTrue(table, "the page has a status table (wiki-stage1-ops.js wsTruncationStatus)")
        self.assertEqual(set(re.findall(r"^ '([a-z-]+)':", table.group(1), re.M)), known, "the page words exactly the known statuses")

    def test_unknown_total_reasons_are_the_backend_ones(self):
        from stage1_retrieval import totals

        reasons = string_args(ast.parse(Path(totals.__file__).read_text(encoding="utf-8")), "unknown")
        reasons |= {n.value for n in ast.walk(function_node(rounds.CoverageReplay.provider_facts))
                    if isinstance(n, ast.Constant) and n.value == "not-recorded"}
        self.assertEqual(reasons, set(FIXTURE["receipt_offer"]["unknown_total_reasons"]))
        shown = FIXTURE["receipt_offer"]["cases"]["unknown_total"]["document"]["truncation"]["provider_facts"][0]["provider_total"]
        self.assertIn(shown["reason"], reasons)

    def test_the_trusted_sources_and_placeholder_words_in_the_page_are_the_backend_ones(self):
        trusted = re.search(r"const wsTrustedTotalSources = \[(.*?)\];", OPS, re.S)
        self.assertTrue(trusted, "the page lists the sources whose totals the backend trusts")
        self.assertEqual(set(re.findall(r"'([^']*)'", trusted.group(1))), set(rounds.TRUSTED_TOTAL_SOURCES))
        words = re.search(r"const wsAckPlaceholders = \[(.*?)\];", OPS, re.S)
        self.assertTrue(words, "the page lists the placeholder words Core refuses")
        self.assertEqual(set(re.findall(r"'([^']*)'", words.group(1))), set(rounds.PLACEHOLDERS))

    def test_the_minimum_length_is_the_backend_constant(self):
        for case in FIXTURE["receipt_offer"]["cases"].values():
            self.assertEqual(case["document"]["truncation"]["rationale_min_chars"], rounds.MIN_RATIONALE_CHARS)


class Request(Built):
    def raised(self, **changes):
        offer, report = self.offer(self.cut)
        body = self.helper.body(offer)
        review = body["review"]
        for key, value in changes.items():
            if key == "rationale":
                review["truncation_acknowledgment"]["rationale"] = value
            elif key == "extra":
                review["truncation_acknowledgment"]["acknowledged_by"] = value
            elif key == "drop_note":
                del review["note"]
            elif key == "truncated":
                review["truncated"] = value
            elif key == "sha":
                body["offer_sha256"] = value
        with self.assertRaises((SessionApiError, LedgerError)) as caught:
            if changes.get("agent"):
                # the agent round route (project_agent_rounds.py) passes actor_type=agent; the server sets it, not the body
                _prepare(self.ledger, BINDING, RUN, report, body, "agent:synthetic", actor_type="agent")
            else:
                prepare(self.ledger, BINDING, RUN, report, body, "synthetic-reviewer")
        return caught.exception

    def test_the_body_is_accepted_and_the_refusals_carry_the_named_codes_and_statuses(self):
        body = FIXTURE["request"]["body"]
        allowed = project_stage1.BODY_FIELDS | {"ledger_state_sha256"} | project_stage1_coverage.FIELDS
        self.assertEqual(set(body) | {"key"}, allowed, "exactly the fields project_stage1._mutate accepts (key is added when the page sends)")
        self.assertIs(body["confirmed"], True)
        offer, report = self.offer(self.cut)
        real = self.helper.body(offer)
        self.assertEqual(skeleton(body["review"]), skeleton(real["review"]), "review has the keys the Host page sends")
        self.assertEqual(set(body["review"]["truncation_acknowledgment"]), {"truncated_backends", "rationale"})
        # The fixture's review, on the real offer of the same situation, is accepted and records who acknowledged.
        ours = dict(operation=body["operation"], offer_ref=offer["offer_ref"], offer_sha256=offer["offer_sha256"], review=deepcopy(body["review"]))
        _, args, payload = prepare(self.ledger, BINDING, RUN, report, ours, "synthetic-reviewer")
        self.assertEqual(payload["truncation_acknowledgment"]["acknowledged_by"], "synthetic-reviewer")
        self.assertEqual(payload["truncation_acknowledgment"]["truncated_backends"], body["review"]["truncation_acknowledgment"]["truncated_backends"])
        self.assertEqual(args["truncation_acknowledgment"]["reviewed_state_sha256"], report["state_sha256"])
        # the Host's refusals
        host = FIXTURE["errors"]["host"]
        cases = {
            "stage1-coverage-acknowledgment-reason-invalid": dict(rationale="aaaaaaaaaaaaaaaaaaaaaaaa"),
            "stage1-coverage-acknowledgment-invalid": dict(extra="mallory"),
            "stage1-coverage-review-fields": dict(drop_note=True),
            "stage1-coverage-truncated-invalid": dict(truncated="yes"),
            "stage1-coverage-offer-stale": dict(sha="0" * 64),
            "truncation-acknowledgment-human-only": dict(agent=True),
        }
        self.assertEqual(set(cases), set(host))
        for code, changes in cases.items():
            if "since" in host[code] and not raising_sites("research_workspace_native/" + host[code]["at"].split(":")[0], "_check", code):
                continue  # known to the page ahead of the backend (see errors.about); checked once the backend raises it
            error = self.raised(**changes)
            self.assertIsInstance(error, SessionApiError, code)
            self.assertEqual(error.code, code)
            self.assertEqual(error.status, host[code]["status"], code)
        # a Core refusal: passes the Host's floor, refused by Core (20 characters)
        error = self.raised(rationale="too short here")
        self.assertIsInstance(error, LedgerError)
        self.assertEqual(str(error), "acknowledgment-rationale-invalid")
        self.assertIn("acknowledgment-rationale-invalid", FIXTURE["errors"]["core"])

class RecordRow(unittest.TestCase):
    def test_the_coverage_stop_row_has_the_fields_and_text_the_backend_writes(self):
        # an accepted truncation in the recent sweep, the round closed: the situation the page's record shows
        helper = host_cases.HostTruncationTests("test_wiki_record_and_checkpoint_view_never_call_it_complete")
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        ledger = helper.acknowledge_recent()
        coverage = evaluate(ledger.coverage_state())
        stage = _stage1(dict(ledger=dict(coverage=coverage, counts={}, state_sha256="0" * 64)))
        [real] = [row for row in stage["rows"] if row["key"] == "coverage-stop"]
        fixture = FIXTURE["record_row"]["row"]
        self.assertEqual(set(real), set(fixture))
        self.assertEqual(set(real["value"]), set(fixture["value"]), "the two new fields and the old ones, nothing else")
        self.assertEqual(real["value"]["recent_complete"], fixture["value"]["recent_complete"])
        self.assertEqual(real["value"]["rounds_with_accepted_truncation"], fixture["value"]["rounds_with_accepted_truncation"])
        sentence = r"第 \d+ 轮检索「.*」：\S+ 共 \d+ 条，只读了前 \d+ 条；理由：.*；确认者：.*"
        [real_line] = real["value"]["accepted_truncations"]
        [fixture_line] = fixture["value"]["accepted_truncations"]
        self.assertRegex(real_line, sentence)
        self.assertRegex(fixture_line, sentence)
        self.assertIn("不完整", project_harness_record._recent_status(dict(recent_complete=True, acknowledged_truncations=[dict(purpose="recent")])))


class Producer(unittest.TestCase):
    def test_the_result_keys_are_the_ones_the_producer_returns(self):
        execute = function_node(project_stage1_coverage.execute)
        producer = next(n for n in ast.walk(execute) if isinstance(n, ast.FunctionDef) and n.name == "producer")
        built = [n.value for n in ast.walk(producer) if isinstance(n, ast.Return) and isinstance(n.value, ast.Call)]
        self.assertEqual(len(built), 1)
        self.assertEqual({k.arg for k in built[0].keywords}, set(FIXTURE["answer"]["result"]))
        self.assertIs(FIXTURE["answer"]["result"]["stage1_complete"], False)

    def test_every_code_is_raised_in_the_named_file_with_the_named_status(self):
        # The fixture's "at" keeps a line number as a reading aid; only the file name takes part here.
        check = definition(SESSION, "_check").args
        defaults = dict(zip([a.arg for a in check.args][-len(check.defaults):], [ast.literal_eval(d) for d in check.defaults]))
        for code, row in FIXTURE["errors"]["host"].items():
            path = "research_workspace_native/" + row["at"].split(":")[0]
            sites = raising_sites(path, "_check", code)
            if not sites and "since" in row:
                continue  # the page knows it ahead of the backend; once raised, the status below must match
            self.assertTrue(sites, f"{code}: _check(..., {code!r}) in {path}")
            for _, call in sites:  # every place that raises it answers with the status the page expects
                given = call.args[2:3] or [kw.value for kw in call.keywords if kw.arg == "status"]
                status = ast.literal_eval(given[0]) if given else defaults["status"]
                self.assertEqual(status, row["status"], code)
        # The other direction is strict: every code the receipt branch of prepare() raises is one the page knows.
        receipt = branch(definition(COVERAGE, "prepare"), "operation", "receipt")
        raised = {code for code, _ in code_calls(receipt, "_check")}
        self.assertLessEqual(raised, set(FIXTURE["errors"]["host"]), "the page knows every code the receipt branch raises")
        for code, where in FIXTURE["errors"]["core"].items():
            sites = raising_sites(where.split(":")[0], "require", code)
            self.assertEqual([scope for scope, _ in sites], ["CoverageReplay.check_acknowledgment"],
                             f"{code}: raised once, by the replay's acknowledgment check")


class Notes(unittest.TestCase):
    """The facts the fixture's file:line notes point at, found by name in the backend source (never by line)."""

    def test_the_offer_is_built_by_offers_with_the_fixture_keys(self):
        # project_stage1_coverage.py offers(): receipt_offer = dict(...), receipt_offer["truncation"] = dict(...), add("receipt", ...)
        fn = definition(COVERAGE, "offers")
        assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and len(n.targets) == 1]
        item = [n.value for n in assigns if getattr(n.targets[0], "id", None) == "receipt_offer"]
        truncation = [n.value for n in assigns if isinstance(n.targets[0], ast.Subscript)
                      and getattr(n.targets[0].value, "id", None) == "receipt_offer" and ast.literal_eval(n.targets[0].slice) == "truncation"]
        self.assertEqual((len(item), len(truncation)), (1, 1), "one receipt_offer and one receipt_offer['truncation'] built in offers()")
        document = FIXTURE["receipt_offer"]["cases"]["truncated"]["document"]
        self.assertEqual(dict_keys(item[0]), set(document) - {"truncation"})
        self.assertEqual(dict_keys(truncation[0]), set(document["truncation"]))
        added = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "add" and len(n.args) == 2
                 and isinstance(n.args[0], ast.Constant) and n.args[0].value == "receipt"]
        self.assertEqual([getattr(n.args[1], "id", None) for n in added], ["receipt_offer"], "offered once, as operation 'receipt'")

    def test_the_request_fields_are_the_backend_field_sets(self):
        # project_stage1_coverage.py FIELDS; project_stage1.py BODY_FIELDS and the _fields(...) check in ProjectStage1Service._mutate
        fields = module_constant(COVERAGE, "FIELDS")
        body_fields = module_constant(STAGE1, "BODY_FIELDS")
        self.assertEqual(fields, {"operation", "offer_ref", "offer_sha256", "review"})
        self.assertEqual(body_fields, {"key", "revision", "input_version", "brief_sha256", "confirmed"})
        self.assertEqual(set(FIXTURE["request"]["body"]) | {"key"}, body_fields | {"ledger_state_sha256"} | fields)
        mutate = definition(STAGE1, "ProjectStage1Service._mutate")
        checks = [n for n in ast.walk(mutate) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_fields"]
        self.assertEqual([ast.unparse(n.args[1]) for n in checks], ["BODY_FIELDS | {'ledger_state_sha256'} | set(fields)"])

    def test_the_receipt_review_is_checked_by_prepare(self):
        # project_stage1_coverage.py prepare(), branch `elif operation == "receipt"`; meaningful_reason is the reason floor
        definition(COVERAGE, "meaningful_reason")
        receipt = branch(definition(COVERAGE, "prepare"), "operation", "receipt")
        codes = dict(code_calls(receipt, "_check"))
        for code in ("stage1-coverage-truncated-invalid", "stage1-coverage-acknowledgment-invalid", "stage1-coverage-acknowledgment-reason-invalid"):
            self.assertIn(code, codes, "checked in the receipt branch")
        reason = codes["stage1-coverage-acknowledgment-reason-invalid"].args[0]
        self.assertEqual(getattr(getattr(reason, "func", None), "id", None), "meaningful_reason")
        sets = [{ast.literal_eval(e) for e in n.elts} for n in ast.walk(receipt) if isinstance(n, ast.Set)]
        self.assertIn({"truncated_backends", "rationale"}, sets, "the acknowledgment carries exactly these two keys")
        self.assertIn({"truncated", "note"}, sets, "the review carries truncated and note (plus the acknowledgment)")
        called = {getattr(n.func, "id", None) for n in ast.walk(receipt) if isinstance(n, ast.Call)}
        self.assertIn("_review_fields", called, "the review keys are checked by _review_fields")
        self.assertIn("stage1-coverage-review-fields", dict(code_calls(definition(COVERAGE, "_review_fields"), "_check")))

    def test_the_record_row_is_built_by_stage1_with_the_fixture_keys(self):
        # project_harness_record.py _stage1(): the coverage-stop row, recent_complete from _recent_status, **_accepted_limits(...)
        definition(RECORD, "_recent_status")
        limits = definition(RECORD, "_accepted_limits")
        returned = [dict_keys(n.value) for n in ast.walk(limits) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict) and n.value.keys]
        self.assertEqual(returned, [{"rounds_with_accepted_truncation", "accepted_truncations"}])
        rows = [n for n in ast.walk(definition(RECORD, "_stage1")) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_row"
                and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "coverage-stop"]
        self.assertEqual(len(rows), 1)
        fixture = FIXTURE["record_row"]["row"]
        self.assertEqual(ast.literal_eval(rows[0].args[1]), fixture["label"])
        value = rows[0].args[2]
        self.assertIsInstance(value, ast.Dict)
        spreads = [getattr(v.func, "id", None) for k, v in zip(value.keys, value.values) if k is None and isinstance(v, ast.Call)]
        self.assertIn("_accepted_limits", spreads)
        self.assertEqual(dict_keys(value) | returned[0], set(fixture["value"]), "the row's keys and the two _accepted_limits adds")
        recent = dict(zip([k and ast.literal_eval(k) for k in value.keys], value.values))["recent_complete"]
        self.assertEqual(getattr(recent.func, "id", None), "_recent_status")

    def test_the_core_constant_and_methods_are_the_named_ones(self):
        # rounds.py MIN_RATIONALE_CHARS, CoverageReplay.provider_facts/truncated_backends/truncation; totals.py unknown(reason)
        self.assertEqual(module_constant(ROUNDS, "MIN_RATIONALE_CHARS"), 20)
        self.assertEqual({c["document"]["truncation"]["rationale_min_chars"] for c in FIXTURE["receipt_offer"]["cases"].values()}, {20})
        for name in ("provider_facts", "truncated_backends", "truncation"):
            definition(ROUNDS, "CoverageReplay." + name)
        unknown = definition(TOTALS, "unknown")
        self.assertEqual([a.arg for a in unknown.args.args], ["reason"])
        built = [n.value for n in ast.walk(unknown) if isinstance(n, ast.Return)]
        shown = FIXTURE["receipt_offer"]["cases"]["unknown_total"]["document"]["truncation"]["provider_facts"][0]["provider_total"]
        self.assertEqual([dict_keys(n) for n in built], [set(shown)])

    def test_every_file_the_fixture_quotes_exists(self):
        # The line numbers in the notes are reading aids and are not checked; the file each note names must exist, once.
        text = json.dumps(FIXTURE, ensure_ascii=False)
        found = re.findall(r"((?:[a-z_0-9]+/)*[a-z_0-9]+\.py):\d+", text)
        self.assertGreater(len(found), 15)
        for path in set(found):
            matches = [p for p in CLI.rglob(path.split("/")[-1]) if p.as_posix().endswith("/" + path)]
            self.assertEqual(len(matches), 1, path)

    def test_the_bound_plan_cannot_be_revised_so_the_page_names_no_rerun_or_next_round(self):
        # The page says a cap-filled query has no way through inside this plan. That rests on these facts of the backend:
        # binding a plan twice, or after a search started, is refused by the ledger and by the replay
        bind = dict(code_calls(definition(RUN_PY, "CoverageLedger.bind_plan"), "require"))
        replay = dict(code_calls(branch(definition(ROUNDS, "CoverageReplay.observe"), "kind", "CoveragePlanBound"), "require"))
        for code in ("plan-already-bound", "plan-must-precede-search"):
            self.assertIn(code, bind, "CoverageLedger.bind_plan")
            self.assertIn(code, replay, "CoverageReplay.observe, CoveragePlanBound")
        # bind_plan is only called where a ledger is created
        callers = sorted((str(p.relative_to(CLI)).replace("\\", "/"), scope) for p in CLI.rglob("*.py")
                         for scope, _ in bind_plan_calls(None, ast.parse(p.read_text(encoding="utf-8"))))
        self.assertEqual(callers, [("research_workspace_native/project_stage1.py", "ProjectStage1Service.initialize.work"),
                                   ("research_workspace_native/project_stage1_queries.py", "ProjectStage1QueryService._bootstrap_attempt"),
                                   ("stage1_coverage/__main__.py", "main")],
                         "bind_plan is only called when a ledger is created: a new call here means the page's wording must be revisited")
        # the only route that changes a query is a new input version
        definition(INTAKE, "ProjectIntakeService.revise")
        # the cap is the service's, not per query: the Host binds self.limit, set only from the service's constructor
        [(_, call)] = bind_plan_calls(STAGE1)
        self.assertEqual(ast.unparse(keyword(call, "limit")), "self.limit")
        writers = {scope for scope, node in scoped(source_tree(STAGE1)) if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign))
                   for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                   for leaf in (target.elts if isinstance(target, ast.Tuple) else [target])
                   if isinstance(leaf, ast.Attribute) and leaf.attr == "limit" and getattr(leaf.value, "id", None) == "self"}
        self.assertEqual(writers, {"ProjectStage1Service.__init__"})
        self.assertIn("limit", [a.arg for a in definition(STAGE1, "ProjectStage1Service.__init__").args.kwonlyargs])
        [(_, seed)] = bind_plan_calls(QUERIES)
        self.assertEqual(root_name(keyword(seed, "limit")), "self", "the query service binds its own configured cap")
        self.assertTrue(ast.unparse(keyword(seed, "limit")).startswith("self.config["))
        cap = FIXTURE["receipt_offer"]["cases"]["known_and_capped"]["document"]["truncation"]
        self.assertGreaterEqual(cap["unknown_total_result_count"], cap["limit"])


if __name__ == "__main__":
    unittest.main()
