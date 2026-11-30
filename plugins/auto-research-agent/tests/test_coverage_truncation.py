"""Truncation is decided from saved provider totals; acceptance is explicit.

Every total here comes from a saved (synthetic) provider response through the
real execution path; no test states a total itself.
"""

from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_coverage_rounds
from test_retrieval_execution import runtime
from test_stage1_coverage import proposal
from test_stage1_ledger import SYNTHETIC, rewrite_for_tamper_test
from stage1_coverage.plan import compile_plan
from stage1_coverage.policy import evaluate, query_complete
from stage1_coverage.rounds import LEGACY_RULE, PROVIDER_TOTAL_RULE
from stage1_coverage.run import CoverageLedger
from stage1_ledger.journal import LedgerError, canonical
from stage1_ledger.validation import validate_run
from stage1_retrieval.runner import execute

REASON = "Relevance-ranked results; the narrower planned queries cover the tail."
TRUNCATED = [dict(backend="openalex", provider_total=7, retrieved_count=1)]


class _FixedLedgerClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 9, 20, tzinfo=tz)


class TruncationRuleTests(unittest.TestCase):
    """limit=1 and one row per search: every search sits at the old cap."""

    def setUp(self):
        clock = patch("stage1_ledger.journal.datetime", _FixedLedgerClock)
        clock.start()
        self.addCleanup(clock.stop)

    def make(self, rule=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        value = proposal()
        value["clusters"] = value["clusters"][:1]
        compile_plan(value, self.root / "plan", as_of="2026-09-20", actor="synthetic")
        ledger = CoverageLedger.create(
            self.root / "run",
            run_id="synthetic",
            objective=value["topic"],
            research_hub_pin=runtime(self.root),
        )
        options = {} if rule is None else dict(truncation_rule=rule)
        ledger.bind_plan(self.root / "plan", backends=["openalex"], limit=1, **options)
        ledger.open_round()
        return ledger

    def observe(self, ledger, planned_id, mode, truncated="skip"):
        """mode: total-complete (1 of 1), total-truncated (1 of 7), rows
        (no total, 1 row), empty (no rows)."""
        (self.root / "mode.txt").write_text(mode)
        query = ledger.start_planned(planned_id)
        execute(ledger.root, query, "openalex")
        completed = ledger.complete_query(query)
        ledger.extract()
        if truncated != "skip":
            ledger.receipt(completed, truncated=truncated, note="Synthetic receipt")
        return completed

    def acknowledgment(self, ledger, **changes):
        value = dict(
            truncated_backends=TRUNCATED,
            rationale=REASON,
            acknowledged_by="synthetic-reviewer",
            reviewed_state_sha256=ledger.state_hash(),
        )
        value.update(changes)
        return value

    def acknowledge(self, ledger, query, **changes):
        return ledger.receipt(
            query,
            truncated=True,
            note="Accepted top results",
            truncation_acknowledgment=self.acknowledgment(ledger, **changes),
        )

    def test_default_binding_records_provider_total_rule(self):
        ledger = self.make()
        self.assertEqual(
            ledger.coverage_state().binding["truncation_rule"], PROVIDER_TOTAL_RULE
        )

    def test_proven_complete_search_needs_no_receipt_even_at_cap(self):
        ledger = self.make()
        for planned in ledger.coverage_state().queries:
            self.observe(ledger, planned, "total-complete")
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [])
        self.assertTrue(summary["complete"])
        self.assertTrue(validate_run(ledger.root)["valid"])

    def test_reviewer_can_still_mark_a_proven_complete_search_truncated(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        marked = self.observe(ledger, ids[0], "total-complete", truncated=True)
        for planned in ids[1:]:
            self.observe(ledger, planned, "total-complete")
        self.assertEqual(
            ledger.close_round()["summary"]["truncated_query_ids"], [marked]
        )

    def test_known_truncation_without_acknowledgment_blocks(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=False)
        for planned in ids[1:]:
            self.observe(ledger, planned, "total-complete")
        state = ledger.coverage_state()
        self.assertFalse(query_complete(state, state.completed[cut]))
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [cut])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [])
        self.assertFalse(summary["complete"])

    def test_acknowledged_truncation_passes_and_is_carried_verbatim(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        for planned in ids[1:]:
            self.observe(ledger, planned, "total-complete")
        reviewed = ledger.state_hash()
        self.acknowledge(ledger, cut)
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
        planned = ledger.coverage_state().queries[ids[0]]
        self.assertEqual(
            {
                k: carried[k]
                for k in carried
                if k not in {"receipt_event_id", "coverage", "acknowledged_at"}
            },
            dict(
                query_event_id=cut,
                cluster_id=planned["cluster_id"],
                purpose=planned["purpose"],
                query=planned["query"],
                operation="search",
                limit=1,
                truncated_backends=TRUNCATED,
                statement="Read the first 1 of 7 results reported by openalex; "
                "the researcher accepted this limit",
                rationale=REASON,
                acknowledged_by="synthetic-reviewer",
                reviewed_state_sha256=reviewed,
                note="Accepted top results",
            ),
        )
        receipt = ledger.event(carried["receipt_event_id"], "CoverageReceipt")
        self.assertEqual(carried["acknowledged_at"], receipt["created_at"])
        run = validate_run(ledger.root)
        self.assertTrue(run["valid"], run)
        self.assertEqual(run["coverage"], report)
        # The checkpoint view states the numbers and never says "complete".
        ledger.checkpoint()
        view = (ledger.root / "coverage_and_stop.md").read_text(encoding="utf-8")
        self.assertIn("## Accepted truncations", view)
        self.assertIn("Read the first 1 of 7 results reported by openalex", view)
        self.assertIn("synthetic-reviewer", view)
        if planned["purpose"] == "recent":
            self.assertIn("Recent sweep: not exhaustive", view)

    def test_acknowledgment_must_match_facts_reviewer_state_and_shape(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        unknown = self.observe(ledger, ids[1], "rows", truncated=True)
        exact = self.observe(ledger, ids[2], "total-complete", truncated=True)
        wrong = [dict(TRUNCATED[0], provider_total=6)]
        for query, changes, code in (
            (cut, dict(truncated_backends=wrong), "acknowledgment-facts-mismatch"),
            (unknown, {}, "acknowledgment-needs-known"),
            (exact, {}, "acknowledgment-needs-known"),
            (cut, dict(reviewed_state_sha256="0" * 64), "stale-acknowledgment"),
            (cut, dict(acknowledged_by=" "), "acknowledgment-invalid"),
            (cut, dict(rationale=123), "acknowledgment-invalid"),
            (cut, dict(extra=True), "acknowledgment-invalid"),
        ):
            with self.subTest(code=code, changes=changes):
                with self.assertRaisesRegex(LedgerError, code):
                    self.acknowledge(ledger, query, **changes)
        with self.assertRaisesRegex(LedgerError, "acknowledgment-requires-truncated"):
            ledger.receipt(
                cut,
                truncated=False,
                note="x",
                truncation_acknowledgment=self.acknowledgment(ledger),
            )
        for rationale in ("TBD", "x", "N/A.", "accepted!", "Too short reason"):
            with self.subTest(rationale=rationale):
                with self.assertRaisesRegex(
                    LedgerError, "acknowledgment-rationale-invalid"
                ):
                    self.acknowledge(ledger, cut, rationale=rationale)
        with self.assertRaisesRegex(LedgerError, "acknowledgment-invalid"):
            ledger.receipt(
                cut, truncated=True, note="x", truncation_acknowledgment="not a dict"
            )

    def test_acknowledgment_does_not_follow_a_rerun(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        first = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        self.acknowledge(ledger, first)
        rerun = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        state = ledger.coverage_state()
        self.assertEqual(state.truncation(state.completed[first]), "acknowledged")
        self.assertEqual(state.truncation(state.completed[rerun]), "truncated")

    def test_unknown_total_keeps_legacy_cap_judgment(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        at_cap = self.observe(ledger, ids[0], "rows", truncated=False)
        self.observe(ledger, ids[1], "empty", truncated=False)
        # Without a total, an empty search still needs the reviewer's receipt.
        unreviewed = self.observe(ledger, ids[2], "empty")
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [at_cap, unreviewed])
        self.assertFalse(summary["complete"])

    def test_offline_ledger_rows_have_no_trusted_total(self):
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
        ledger.bind_plan(root / "plan", backends=["synthetic"], limit=1)
        ledger.open_round()
        planned = next(iter(ledger.coverage_state().queries))
        query = ledger.start_planned(planned)
        attempt = ledger.start(
            "backend", {"variant": "base"}, backend="synthetic", parent_id=query
        )
        raw = ledger.save_bytes(canonical([SYNTHETIC]), producer=attempt)
        ledger.finish(
            attempt,
            outcome="success_nonempty",
            http_status=200,
            exit_code=0,
            stdout=raw,
            stderr=raw,
            records=raw,
        )
        completed = ledger.complete_query(query)
        ledger.receipt(completed, truncated=False, note="Caller says complete")
        state = ledger.coverage_state()
        self.assertEqual(state.truncation(state.completed[completed]), "truncated")

        def caller_total(rows):
            next(
                r["payload"] for r in rows if r["payload"]["kind"] == "ActionFinished"
            )["provider_total"] = dict(
                status="reported", count=1, source="caller-asserted-offline"
            )

        rewrite_for_tamper_test(ledger, caller_total)
        self.assertFalse(validate_run(ledger.root)["valid"])

    def test_explicit_legacy_rule_ignores_totals_and_acknowledgments(self):
        ledger = self.make(LEGACY_RULE)
        ids = list(ledger.coverage_state().queries)
        full = self.observe(ledger, ids[0], "total-complete", truncated=False)
        cut = self.observe(ledger, ids[1], "total-truncated", truncated=True)
        self.observe(ledger, ids[2], "empty", truncated=False)
        with self.assertRaisesRegex(LedgerError, "acknowledgment-needs-total-rule"):
            self.acknowledge(ledger, cut)
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [full, cut])
        self.assertNotIn("acknowledged_truncated_query_ids", summary)
        report = evaluate(ledger.coverage_state())
        self.assertNotIn("acknowledged_truncations", report)
        self.assertNotIn("truncation_rule", report)

    def test_agent_cannot_record_a_truncation_acknowledgment(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        before = ledger.state_hash()
        for agent in ("agent:runner", "ai:model"):
            with self.subTest(agent=agent):
                with self.assertRaisesRegex(
                    LedgerError, "truncation-acknowledgment-human-only"
                ):
                    self.acknowledge(ledger, cut, acknowledged_by=agent)
        self.assertEqual(ledger.state_hash(), before)
        # A named researcher still can.
        self.acknowledge(ledger, cut)
        state = ledger.coverage_state()
        self.assertEqual(state.truncation(state.completed[cut]), "acknowledged")

    def test_saved_agent_acknowledgment_replays_but_never_counts(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        for planned in ids[1:]:
            self.observe(ledger, planned, "total-complete")
        # A ledger written before the human-only rule: the receipt API now
        # refuses this, so append the old event through the raw journal path.
        value = self.acknowledgment(ledger, acknowledged_by="agent:runner")
        with ledger.writing():
            ledger._coverage_append(
                dict(
                    kind="CoverageReceipt",
                    query_event_id=cut,
                    truncated=True,
                    note="Agent receipt",
                    replaces_event_id=ledger.coverage_state().receipts[cut]["event_id"],
                    truncation_acknowledgment=value,
                )
            )
        state = ledger.coverage_state()
        self.assertEqual(state.truncation(state.completed[cut]), "agent-acknowledged")
        self.assertFalse(query_complete(state, state.completed[cut]))
        report = evaluate(state)
        self.assertEqual(report["acknowledged_truncations"], [])
        [shown] = report["agent_acknowledgments_not_counted"]
        self.assertEqual(shown["query_event_id"], cut)
        self.assertEqual(shown["acknowledged_by"], "agent:runner")
        self.assertIn("does not count", shown["statement"])
        run = validate_run(ledger.root)
        self.assertTrue(run["valid"], run)
        self.assertEqual(run["coverage"], report)
        summary = ledger.close_round()["summary"]
        self.assertEqual(summary["truncated_query_ids"], [cut])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [])
        self.assertFalse(summary["complete"])
        ledger.checkpoint()
        view = (ledger.root / "coverage_and_stop.md").read_text(encoding="utf-8")
        self.assertIn("## Agent-recorded acceptances (not counted)", view)
        self.assertIn("agent:runner", view)
        self.assertNotIn("## Accepted truncations", view)

    def test_round_closed_on_an_old_agent_acknowledgment_fails_closed(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        for planned in ids[1:]:
            self.observe(ledger, planned, "total-complete")
        # Old code: agent acceptances were written and counted, and the round
        # was closed as complete on one.
        never = lambda value: False  # noqa: E731
        with (
            patch("stage1_coverage.run.agent_assessor", never),
            patch("stage1_coverage.evidence.agent_assessor", never),
        ):
            self.acknowledge(ledger, cut, acknowledged_by="agent:runner")
            summary = ledger.close_round()["summary"]
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [cut])
        # Now: replay refuses with a dedicated code naming the cause.
        with self.assertRaises(LedgerError) as caught:
            ledger.coverage_state()
        message = str(caught.exception)
        self.assertTrue(
            message.startswith("coverage-legacy-agent-truncation-ack: round 1 "),
            message,
        )
        self.assertIn(cut, message)
        self.assertIn("re-accept or re-plan", message)
        run = validate_run(ledger.root)
        self.assertFalse(run["valid"])
        self.assertTrue(
            any(
                str(e).startswith("coverage-legacy-agent-truncation-ack")
                for e in run["errors"]
            ),
            run["errors"],
        )

    def test_reports_without_agent_acknowledgments_keep_their_shape(self):
        ledger = self.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.observe(ledger, ids[0], "total-truncated", truncated=True)
        self.acknowledge(ledger, cut)
        self.assertNotIn(
            "agent_acknowledgments_not_counted", evaluate(ledger.coverage_state())
        )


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
