"""Host receipts, delivery records and the Stage 2 handoff carry accepted limits."""

import json
import unittest

import test_coverage_truncation as core_cases
from research_workspace_native.project_stage1 import ProjectStage1Service
from research_workspace_native.project_stage1_coverage import offers, prepare
from research_workspace_native.project_stage1_records import coverage_needs
from research_workspace_native.session_api import SessionApiError
from stage1_coverage.policy import evaluate
from stage1_coverage.rounds import LEGACY_RULE, PROVIDER_TOTAL_RULE
from stage1_ledger.journal import LedgerError
from stage2_workflow.import_stage1 import _unresolved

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
        self.core.setUp()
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

    def body(self, offer, **acknowledgment):
        value = dict(
            truncated_backends=core_cases.TRUNCATED, rationale=core_cases.REASON
        )
        value.update(acknowledgment)
        return dict(
            operation="receipt",
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            review=dict(
                truncated=True,
                note="Accepted top results",
                truncation_acknowledgment=value,
            ),
        )

    def accepted_ledger(self):
        ledger = self.core.make()
        ids = list(ledger.coverage_state().queries)
        cut = self.core.observe(ledger, ids[0], "total-truncated", truncated=True)
        for planned in ids[1:]:
            self.core.observe(ledger, planned, "total-complete")
        return ledger, ids, cut

    def test_offer_shows_facts_and_host_records_who_and_which_state(self):
        ledger, _, cut = self.accepted_ledger()
        offer, report = self.receipt_offer(ledger, cut)
        facts = offer["document"]["truncation"]
        self.assertEqual(facts["rule"], PROVIDER_TOTAL_RULE)
        self.assertEqual(facts["status"], "truncated")
        self.assertEqual(facts["known_truncated_backends"], core_cases.TRUNCATED)
        self.assertEqual(facts["rationale_min_chars"], 20)
        method, args, payload = prepare(
            ledger, BINDING, RUN, report, self.body(offer), "alice"
        )
        self.assertEqual(
            payload["truncation_acknowledgment"],
            dict(
                truncated_backends=core_cases.TRUNCATED,
                rationale=core_cases.REASON,
                acknowledged_by="alice",
                reviewed_state_sha256=report["state_sha256"],
            ),
        )
        getattr(ledger, method)(**args)
        self.assertEqual(
            self.receipt_offer(ledger, cut)[0]["document"]["truncation"]["status"],
            "acknowledged",
        )

    def test_wrong_numbers_and_request_supplied_identity_are_rejected(self):
        ledger, _, cut = self.accepted_ledger()
        offer, report = self.receipt_offer(ledger, cut)
        before = ledger.state_hash()
        wrong = [dict(core_cases.TRUNCATED[0], provider_total=6)]
        # Core replays the receipt before any write.
        with self.assertRaisesRegex(LedgerError, "acknowledgment-facts-mismatch"):
            prepare(
                ledger,
                BINDING,
                RUN,
                report,
                self.body(offer, truncated_backends=wrong),
                "alice",
            )
        with self.assertRaisesRegex(LedgerError, "acknowledgment-rationale-invalid"):
            prepare(
                ledger, BINDING, RUN, report, self.body(offer, rationale="TBD"), "a"
            )
        for changes in (dict(acknowledged_by="mallory"), dict(rationale=123)):
            with self.subTest(changes=changes), self.assertRaises(SessionApiError):
                prepare(ledger, BINDING, RUN, report, self.body(offer, **changes), "a")
        self.assertEqual(ledger.state_hash(), before)

    def test_delivery_records_and_stage2_handoff_state_the_accepted_limit(self):
        ledger, ids, cut = self.accepted_ledger()
        offer, report = self.receipt_offer(ledger, cut)
        method, args, _ = prepare(
            ledger, BINDING, RUN, report, self.body(offer), "alice"
        )
        getattr(ledger, method)(**args)
        ledger.close_round()
        coverage = evaluate(ledger.coverage_state())
        state = ledger.coverage_state()
        planned = state.queries[ids[0]]
        needs = coverage_needs(
            coverage,
            state.plan["proposal"]["clusters"],
            stop=False,
            reason="Core checkpoint e000001: continue",
        )
        [need] = [n for n in needs if n["need_id"] == planned["cluster_id"]]
        unresolved = json.loads(need["unresolved"])
        [limit] = unresolved["accepted_truncations"]
        self.assertEqual(limit["truncated_backends"], core_cases.TRUNCATED)
        self.assertEqual(limit["rationale"], core_cases.REASON)
        self.assertEqual(limit["acknowledged_by"], "alice")
        self.assertEqual(limit["limit"], 1)
        self.assertEqual(
            limit["statement"],
            "Read the first 1 of 7 results reported by openalex; "
            "the researcher accepted this limit",
        )
        self.assertEqual(unresolved["blockers"], coverage["blockers"])
        recent = json.loads(need["recent_sweep"])
        if planned["purpose"] == "recent":
            self.assertEqual(recent["status"], "passed-with-accepted-truncation")
            self.assertIs(recent["exhaustive"], False)
            self.assertNotIn("complete", recent)
        # Stage 2 copies the need text verbatim into its unresolved list.
        rows = _unresolved(
            dict(coverage=needs, claims=[], schema_version="1.2.0"), {}, set()
        )
        handoff = " ".join(rows)
        self.assertIn("Read the first 1 of 7 results reported by openalex", handoff)
        self.assertIn(core_cases.REASON, handoff)
        self.assertIn("alice", handoff)

    def test_legacy_binding_offer_and_records_are_unchanged(self):
        ledger = self.core.make(LEGACY_RULE)
        planned = list(ledger.coverage_state().queries)[0]
        query = self.core.observe(ledger, planned, "total-complete", truncated=False)
        offer, _ = self.receipt_offer(ledger, query)
        self.assertNotIn("truncation", offer["document"])
        coverage = evaluate(ledger.coverage_state())
        [need, *_] = coverage_needs(
            coverage,
            ledger.coverage_state().plan["proposal"]["clusters"],
            stop=False,
            reason="r",
        )
        self.assertEqual(
            json.loads(need["recent_sweep"]), {"complete": coverage["recent_complete"]}
        )
        self.assertEqual(json.loads(need["unresolved"]), coverage["blockers"])


class HostRuleSwitchTests(unittest.TestCase):
    def test_host_default_is_new_rule_and_old_rule_is_selectable(self):
        from research_workspace_native.project_intake import ProjectIntakeService

        intake = ProjectIntakeService.__new__(ProjectIntakeService)
        self.assertEqual(
            ProjectStage1Service(intake).truncation_rule, PROVIDER_TOTAL_RULE
        )
        self.assertEqual(
            ProjectStage1Service(intake, truncation_rule=LEGACY_RULE).truncation_rule,
            LEGACY_RULE,
        )
        with self.assertRaises(SessionApiError):
            ProjectStage1Service(intake, truncation_rule="no-cap")


if __name__ == "__main__":
    unittest.main()
