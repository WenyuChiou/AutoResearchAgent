"""Host receipt offers show truncation facts; Core checks any acknowledgment."""

import unittest

import test_coverage_truncation as core_cases
from research_workspace_native.project_stage1_coverage import offers, prepare
from research_workspace_native.session_api import SessionApiError
from stage1_coverage.rounds import LEGACY_RULE, PROVIDER_TOTAL_RULE
from stage1_ledger.journal import LedgerError

BINDING = dict(
    project_id="synthetic-project",
    input_version=1,
    brief_sha256="a" * 64,
    settings=dict(budgets=dict(rounds=3)),
)
RUN = dict(run_ref="synthetic-run")


class HostTruncationTests(unittest.TestCase):
    def setUp(self):
        self.core = core_cases.TruncationRuleTests(
            "test_default_binding_records_provider_total_rule"
        )
        self.addCleanup(self.core.doCleanups)

    def receipt_offer(self, ledger, query):
        report = dict(state_sha256=ledger.state_hash())
        offer = next(
            row
            for row in offers(ledger, BINDING, RUN, report)["offers"]
            if row["operation"] == "receipt"
            and row["document"]["query_event_id"] == query
        )
        return offer, report

    def test_offer_shows_facts_and_acknowledgment_reaches_core(self):
        ledger = self.core.make()
        planned = list(ledger.coverage_state().queries)[0]
        query = self.core.observe(
            ledger, planned, 3, core_cases.offline(71), truncated=True
        )
        offer, report = self.receipt_offer(ledger, query)
        facts = offer["document"]["truncation"]
        self.assertEqual(facts["rule"], PROVIDER_TOTAL_RULE)
        self.assertEqual(facts["status"], "truncated")
        self.assertEqual(
            facts["known_truncated_backends"],
            self.core.acknowledgment(71, 3)["truncated_backends"],
        )
        body = dict(
            operation="receipt",
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            review=dict(
                truncated=True,
                note="Accepted top results",
                truncation_acknowledgment=self.core.acknowledgment(71, 3),
            ),
        )
        method, args, payload = prepare(ledger, BINDING, RUN, report, body, "alice")
        self.assertEqual(method, "receipt")
        self.assertEqual(
            payload["truncation_acknowledgment"], self.core.acknowledgment(71, 3)
        )
        getattr(ledger, method)(**args)
        self.assertEqual(
            self.receipt_offer(ledger, query)[0]["document"]["truncation"]["status"],
            "acknowledged",
        )

        offer, report = self.receipt_offer(ledger, query)
        wrong = dict(
            body,
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            review=dict(
                body["review"],
                truncation_acknowledgment=self.core.acknowledgment(70, 3),
            ),
        )
        # The Host replays the receipt through Core before any write.
        before = ledger.state_hash()
        with self.assertRaisesRegex(LedgerError, "acknowledgment-facts-mismatch"):
            prepare(ledger, BINDING, RUN, report, wrong, "alice")
        self.assertEqual(ledger.state_hash(), before)
        with self.assertRaises(SessionApiError):
            prepare(
                ledger,
                BINDING,
                RUN,
                report,
                dict(wrong, review=dict(wrong["review"], extra=True)),
                "alice",
            )

    def test_legacy_binding_offer_has_no_truncation_facts(self):
        ledger = self.core.make(LEGACY_RULE)
        planned = list(ledger.coverage_state().queries)[0]
        query = self.core.observe(ledger, planned, 1, core_cases.offline(1))
        offer, _ = self.receipt_offer(ledger, query)
        self.assertNotIn("truncation", offer["document"])


if __name__ == "__main__":
    unittest.main()
