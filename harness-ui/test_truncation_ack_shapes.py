"""The query-result-limit acknowledgment shapes the V1 page tests use (fixtures/truncation_ack_shapes.json) against the backend.

A fixture that invents a field the backend never sends lets the page tests pass while the real page misbehaves
(review-v1-refresh-policy-1129, R-P1). This test builds a real synthetic ledger with the backend's own test helpers (no network,
no model call) and checks that the fixture's keys, status values, reason codes, request body and file:line notes are the ones
the backend produces:
  * the four offer cases (truncated, acknowledged, not_truncated, unknown_total) have the key structure of the offers
    project_stage1_coverage.offers() builds for the same situations, and the values that are not placeholders equal;
  * the status values equal what CoverageReplay.truncation() can return and what the page's status table lists;
  * the request body is accepted by project_stage1_coverage.prepare() and has the keys the route accepts;
  * every reason code sits on the file:line the fixture names, and the ones the Host raises carry the status named;
  * the record row has the keys and text of project_harness_record._stage1();
  * every file:line the fixture quotes exists and the anchor lines say what the note says.
"""
import ast
import inspect
import json
import re
import textwrap
import unittest
from copy import deepcopy
from pathlib import Path

import test_project_coverage_truncation as host_cases
from research_workspace_native import project_harness_record, project_stage1, project_stage1_coverage
from research_workspace_native.project_harness_record import _stage1
from research_workspace_native.project_stage1_coverage import offers, prepare
from research_workspace_native.session_api import SessionApiError
from stage1_coverage import rounds
from stage1_coverage.policy import evaluate
from stage1_ledger.journal import LedgerError

HERE = Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "fixtures/truncation_ack_shapes.json").read_text(encoding="utf-8"))
CLI = Path(project_stage1_coverage.__file__).resolve().parents[1]
OPS = (HERE / "wiki-stage1-ops.js").read_text(encoding="utf-8")
BINDING, RUN = host_cases.BINDING, host_cases.RUN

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


def line_of(path, number):
    return (CLI / path).read_text(encoding="utf-8").splitlines()[number - 1]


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


class Statics(unittest.TestCase):
    def test_the_fixture_statuses_are_what_the_backend_returns_and_the_page_lists(self):
        tree = function_node(rounds.CoverageReplay.truncation)
        backend = {n.value.value for n in ast.walk(tree) if isinstance(n, ast.Return) and isinstance(n.value, ast.Constant)}
        self.assertEqual(backend, set(FIXTURE["receipt_offer"]["status_values"]))
        used = {case["document"]["truncation"]["status"] for case in FIXTURE["receipt_offer"]["cases"].values()}
        self.assertEqual(used, backend, "the fixture shows every status the backend can return")
        table = re.search(r"const wsTruncationStatus = v1Lazy\(\{(.*?)\n\}\);", OPS, re.S)
        self.assertTrue(table, "the page has a status table (wiki-stage1-ops.js wsTruncationStatus)")
        self.assertEqual(set(re.findall(r"^ '([a-z-]+)':", table.group(1), re.M)), backend, "the page words every status, no other")

    def test_unknown_total_reasons_are_the_backend_ones(self):
        from stage1_retrieval import totals

        reasons = string_args(ast.parse(Path(totals.__file__).read_text(encoding="utf-8")), "unknown")
        reasons |= {n.value for n in ast.walk(function_node(rounds.CoverageReplay.provider_facts))
                    if isinstance(n, ast.Constant) and n.value == "not-recorded"}
        self.assertEqual(reasons, set(FIXTURE["receipt_offer"]["unknown_total_reasons"]))
        shown = FIXTURE["receipt_offer"]["cases"]["unknown_total"]["document"]["truncation"]["provider_facts"][0]["provider_total"]
        self.assertIn(shown["reason"], reasons)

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
        }
        self.assertEqual(set(cases), set(host))
        for code, changes in cases.items():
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

    def test_every_code_sits_on_the_named_line(self):
        for code, row in FIXTURE["errors"]["host"].items():
            path, number = row["at"].split(":")
            self.assertIn(f'"{code}"', line_of("research_workspace_native/" + path, int(number)), code)
        for code, where in FIXTURE["errors"]["core"].items():
            path, number = where.split(":")
            self.assertIn(f'"{code}"', line_of(path, int(number)), code)


class Notes(unittest.TestCase):
    ANCHORS = [
        ("research_workspace_native/project_stage1_coverage.py", 125, "receipt_offer = dict("),
        ("research_workspace_native/project_stage1_coverage.py", 134, 'receipt_offer["truncation"] = dict('),
        ("research_workspace_native/project_stage1_coverage.py", 14, "FIELDS = "),
        ("research_workspace_native/project_stage1_coverage.py", 19, "def meaningful_reason"),
        ("research_workspace_native/project_stage1_coverage.py", 283, 'elif operation == "receipt"'),
        ("research_workspace_native/project_stage1.py", 27, "BODY_FIELDS = "),
        ("research_workspace_native/project_harness_record.py", 153, "def _recent_status"),
        ("research_workspace_native/project_harness_record.py", 162, "def _accepted_limits"),
        ("research_workspace_native/project_harness_record.py", 272, "**_accepted_limits(coverage)"),
        ("stage1_coverage/rounds.py", 17, "MIN_RATIONALE_CHARS = 20"),
        ("stage1_coverage/rounds.py", 193, "def provider_facts"),
        ("stage1_coverage/rounds.py", 217, "def truncated_backends"),
        ("stage1_coverage/rounds.py", 234, "def truncation"),
        ("stage1_retrieval/totals.py", 17, "def unknown"),
    ]

    def test_anchor_lines_say_what_the_notes_say(self):
        for path, number, needle in self.ANCHORS:
            self.assertIn(needle, line_of(path, number), f"{path}:{number}")

    def test_every_file_line_the_fixture_quotes_exists(self):
        text = json.dumps(FIXTURE, ensure_ascii=False)
        found = re.findall(r"((?:[a-z_0-9]+/)*[a-z_0-9]+\.py):(\d+)(?:-(\d+))?", text)
        self.assertGreater(len(found), 15)
        for path, first, last in found:
            matches = [p for p in CLI.rglob(path.split("/")[-1]) if p.as_posix().endswith("/" + path)]
            self.assertEqual(len(matches), 1, path)
            length = len(matches[0].read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(int(last or first), length, f"{path}:{first}-{last}")


if __name__ == "__main__":
    unittest.main()
