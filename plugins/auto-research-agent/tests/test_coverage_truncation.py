"""Truncation is decided from recorded provider totals; acceptance is explicit."""

from pathlib import Path
import tempfile
import unittest

import test_coverage_rounds
from test_stage1_coverage import proposal
from test_stage1_ledger import SYNTHETIC, rewrite_for_tamper_test
from stage1_coverage.plan import compile_plan
from stage1_coverage.policy import evaluate, query_complete
from stage1_coverage.rounds import LEGACY_RULE, PROVIDER_TOTAL_RULE
from stage1_coverage.run import CoverageLedger
from stage1_ledger.journal import LedgerError, canonical
from stage1_ledger.validation import validate_run
from stage1_retrieval.totals import OFFLINE_SOURCE


def offline(count):
    return dict(status="reported", count=count, source=OFFLINE_SOURCE)


def row(index):
    return dict(SYNTHETIC, title=f"Synthetic item {index}", doi=f"10.5555/t{index}")


class TruncationRuleTests(unittest.TestCase):
    """Steps 2-4 on an offline ledger whose totals are labelled caller-asserted."""

    def make(self, rule=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        value = proposal()
        value["clusters"] = value["clusters"][:1]
        compile_plan(value, root / "plan", as_of="2026-09-20", actor="synthetic")
        ledger = CoverageLedger.create(
            root / "run",
            run_id="synthetic",
            objective=value["topic"],
            clock=lambda: "2026-09-20T00:00:00Z",
        )
        options = {} if rule is None else dict(truncation_rule=rule)
        ledger.bind_plan(root / "plan", backends=["synthetic"], limit=3, **options)
        ledger.open_round()
        return ledger

    def observe(self, ledger, planned_id, count, total=None, truncated=False):
        query = ledger.start_planned(planned_id)
        attempt = ledger.start(
            "backend", {"variant": "base"}, backend="synthetic", parent_id=query
        )
        rows = [row(planned_id + str(i)) for i in range(count)]
        raw = ledger.save_bytes(canonical(rows), producer=attempt)
        stderr = ledger.save_bytes(b"", producer=attempt)
        ledger.finish(
            attempt,
            outcome="success_nonempty" if rows else "success_empty",
            http_status=200,
            exit_code=0,
            stdout=raw,
            stderr=stderr,
            records=raw,
            provider_total=total,
        )
        completed = ledger.complete_query(query)
        ledger.extract()
        ledger.receipt(completed, truncated=truncated, note="Synthetic receipt")
        return completed

    def acknowledgment(self, total, retrieved):
        return dict(
            truncated_backends=[
                dict(
                    backend="synthetic",
                    provider_total=total,
                    retrieved_count=retrieved,
                )
            ],
            rationale="Relevance-ranked; narrower planned queries cover the tail.",
        )

    def test_default_binding_records_provider_total_rule(self):
        ledger = self.make()
        self.assertEqual(
            ledger.coverage_state().binding["truncation_rule"], PROVIDER_TOTAL_RULE
        )

    def test_known_total_fully_retrieved_is_not_truncated_even_at_cap(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        for planned in ids:
            self.observe(ledger, planned, 3, offline(3))
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [])
        self.assertTrue(summary["complete"])
        self.assertTrue(validate_run(ledger.root)["valid"])

    def test_known_truncation_without_acknowledgment_blocks(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], 3, offline(71), truncated=False)
        for planned in ids[1:]:
            self.observe(ledger, planned, 1, offline(1))
        state = ledger.coverage_state()
        self.assertFalse(query_complete(state, state.completed[cut]))
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [cut])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [])
        self.assertFalse(summary["complete"])

    def test_acknowledged_truncation_passes_and_is_carried_verbatim(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], 3, offline(71), truncated=True)
        for planned in ids[1:]:
            self.observe(ledger, planned, 1, offline(1))
        before = ledger.coverage_state().receipts[cut]["event_id"]
        ledger.receipt(
            cut,
            truncated=True,
            note="Accepted top results",
            truncation_acknowledgment=self.acknowledgment(71, 3),
        )
        state = ledger.coverage_state()
        self.assertTrue(query_complete(state, state.completed[cut]))
        summary = ledger.close_round()["summary"]
        # Still listed as truncated; acceptance is a separate visible list.
        self.assertEqual(summary["truncated_query_ids"], [cut])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [cut])
        self.assertTrue(summary["complete"])
        report = evaluate(ledger.coverage_state())
        self.assertEqual(report["truncation_rule"], PROVIDER_TOTAL_RULE)
        [carried] = report["acknowledged_truncations"]
        self.assertEqual(carried["query_event_id"], cut)
        self.assertNotEqual(carried["receipt_event_id"], before)
        self.assertEqual(
            carried["truncated_backends"],
            self.acknowledgment(71, 3)["truncated_backends"],
        )
        self.assertEqual(carried["rationale"], self.acknowledgment(71, 3)["rationale"])
        self.assertEqual(carried["limit"], 3)
        report_run = validate_run(ledger.root)
        self.assertTrue(report_run["valid"], report_run)
        self.assertEqual(report_run["coverage"], report)

    def test_acknowledgment_must_match_facts_and_cannot_cover_unknown(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], 3, offline(71), truncated=True)
        unknown = self.observe(ledger, ids[1], 3, None, truncated=True)
        exact = self.observe(ledger, ids[2], 2, offline(2), truncated=True)
        for query, ack, code in (
            (cut, self.acknowledgment(70, 3), "acknowledgment-facts-mismatch"),
            (unknown, self.acknowledgment(71, 3), "acknowledgment-needs-known"),
            (exact, self.acknowledgment(71, 2), "acknowledgment-needs-known"),
        ):
            with self.assertRaisesRegex(LedgerError, code):
                ledger.receipt(
                    query, truncated=True, note="x", truncation_acknowledgment=ack
                )
        with self.assertRaisesRegex(LedgerError, "acknowledgment-requires-truncated"):
            ledger.receipt(
                cut,
                truncated=False,
                note="x",
                truncation_acknowledgment=self.acknowledgment(71, 3),
            )
        with self.assertRaisesRegex(LedgerError, "acknowledgment-rationale-invalid"):
            ledger.receipt(
                cut,
                truncated=True,
                note="x",
                truncation_acknowledgment=dict(
                    self.acknowledgment(71, 3), rationale="unknown"
                ),
            )

    def test_unknown_total_keeps_legacy_cap_judgment(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        at_cap = self.observe(ledger, ids[0], 3, None)
        below = self.observe(ledger, ids[1], 2, None)
        self.observe(ledger, ids[2], 0, None)
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [at_cap])
        self.assertNotIn(below, summary["truncated_query_ids"])
        self.assertFalse(summary["complete"])

    def test_explicit_legacy_rule_ignores_totals_and_acknowledgments(self):
        ledger = self.make(LEGACY_RULE)
        ids = list(ledger.coverage_state().queries)
        full = self.observe(ledger, ids[0], 3, offline(3))
        cut = self.observe(ledger, ids[1], 3, offline(71), truncated=True)
        self.observe(ledger, ids[2], 1, offline(1))
        with self.assertRaisesRegex(LedgerError, "acknowledgment-needs-total-rule"):
            ledger.receipt(
                cut,
                truncated=True,
                note="x",
                truncation_acknowledgment=self.acknowledgment(71, 3),
            )
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [full, cut])
        self.assertNotIn("acknowledged_truncated_query_ids", summary)
        report = evaluate(ledger.coverage_state())
        self.assertNotIn("acknowledged_truncations", report)
        self.assertNotIn("truncation_rule", report)


class LegacyLedgerTests(test_coverage_rounds.CoverageRoundTests):
    """Existing round tests rerun on a binding without truncation_rule."""

    def setUp(self):
        super().setUp()

        def strip(rows):
            next(
                r["payload"]
                for r in rows
                if r["payload"]["kind"] == "CoveragePlanBound"
            ).pop("truncation_rule")

        rewrite_for_tamper_test(self.ledger, strip)
        self.assertNotIn("truncation_rule", self.ledger.coverage_state().binding)


if __name__ == "__main__":
    unittest.main()
