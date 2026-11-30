"""Host receipts, delivery records and the Stage 2 handoff carry accepted limits."""

import json
import unittest

import test_coverage_truncation as core_cases
from research_workspace_native.project_harness_record import _stage1
from research_workspace_native.project_stage1 import ProjectStage1Service
from research_workspace_native.project_stage1_coverage import offers
from research_workspace_native.project_stage1_coverage import prepare as _prepare
from research_workspace_native.project_stage1_records import coverage_needs
from research_workspace_native.session_api import SessionApiError
from stage1_coverage.policy import evaluate
from stage1_coverage.rounds import LEGACY_RULE, PROVIDER_TOTAL_RULE
from stage1_ledger.coverage_view import round_complete_cell
from stage1_ledger.journal import LedgerError
from stage2_workflow.import_stage1 import _unresolved


def prepare(*args, **kwargs):
    """These tests drive the confirmed human review form (actor_type=human)."""
    return _prepare(*args, actor_type="human", **kwargs)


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
        # Padding is refused by the Host before Core sees it.
        with self.assertRaises(SessionApiError):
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

    def acknowledge_recent(self):
        ledger = self.core.make()
        state = ledger.coverage_state()
        recent = next(q for q, r in state.queries.items() if r["purpose"] == "recent")
        cut = self.core.observe(ledger, recent, "total-truncated", truncated=True)
        for planned in state.queries:
            if planned != recent:
                self.core.observe(ledger, planned, "total-complete")
        offer, report = self.receipt_offer(ledger, cut)
        method, args, _ = prepare(
            ledger, BINDING, RUN, report, self.body(offer), "alice"
        )
        getattr(ledger, method)(**args)
        ledger.close_round()
        return ledger

    def test_wiki_record_and_checkpoint_view_never_call_it_complete(self):
        ledger = self.acknowledge_recent()
        coverage = evaluate(ledger.coverage_state())
        self.assertTrue(coverage["recent_complete"])
        stage = _stage1(
            dict(ledger=dict(coverage=coverage, counts={}, state_sha256="0" * 64))
        )
        [row] = [r for r in stage["rows"] if r["key"] == "coverage-stop"]
        value = row["value"]
        self.assertEqual(value["recent_complete"], "否：靠研究者确认的截断通过，不完整")
        self.assertEqual(value["rounds_with_accepted_truncation"], 1)
        [line] = value["accepted_truncations"]
        for part in ("openalex 共 7 条，只读了前 1 条", core_cases.REASON, "alice"):
            self.assertIn(part, line)
        ledger.checkpoint()
        view = (ledger.root / "coverage_and_stop.md").read_text(encoding="utf-8")
        self.assertIn("Recent sweep: not exhaustive", view)
        self.assertNotIn("Recent sweep complete: true", view)
        self.assertEqual(
            round_complete_cell(dict(round_number=1, complete=True), {1}),
            "passed only with accepted truncation; not complete",
        )
        self.assertIs(
            round_complete_cell(dict(round_number=2, complete=True), {1}), True
        )

    def test_padded_reasons_are_rejected_by_the_host(self):
        ledger, _, cut = self.accepted_ledger()
        offer, report = self.receipt_offer(ledger, cut)
        for reason in (
            "aaaaaaaaaaaaaaaaaaaaaaaa",
            "ok ok ok ok ok ok ok ok",
            "理由理由理由理由理由理由理由理由理由理由",
        ):
            with self.subTest(reason=reason), self.assertRaises(SessionApiError):
                prepare(
                    ledger,
                    BINDING,
                    RUN,
                    report,
                    self.body(offer, rationale=reason),
                    "a",
                )
        chinese = "按相关性排序的前四十条已覆盖核心文献，较窄的计划检索补上了其余部分。"
        method, args, payload = prepare(
            ledger, BINDING, RUN, report, self.body(offer, rationale=chinese), "a"
        )
        self.assertEqual(payload["truncation_acknowledgment"]["rationale"], chinese)

    def test_agent_path_cannot_submit_a_truncation_acknowledgment(self):
        ledger, _, cut = self.accepted_ledger()
        offer, report = self.receipt_offer(ledger, cut)
        before = ledger.state_hash()
        # record_round (project_agent_rounds.py) calls prepare exactly so.
        with self.assertRaises(SessionApiError) as caught:
            _prepare(
                ledger,
                BINDING,
                RUN,
                report,
                self.body(offer),
                "agent:runner",
                actor_type="agent",
            )
        self.assertEqual(caught.exception.code, "truncation-acknowledgment-human-only")
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(ledger.state_hash(), before)
        # The agent's fixed bookkeeping receipt (no acknowledgment) still works.
        _prepare(
            ledger,
            BINDING,
            RUN,
            report,
            dict(
                operation="receipt",
                offer_ref=offer["offer_ref"],
                offer_sha256=offer["offer_sha256"],
                review=dict(truncated=None, note="Not attested by the agent."),
            ),
            "agent:runner",
            actor_type="agent",
        )
        # The researcher's own confirmation still passes.
        prepare(ledger, BINDING, RUN, report, self.body(offer), "alice")

    def test_saved_agent_acknowledgment_is_shown_as_not_counted(self):
        ledger, _, cut = self.accepted_ledger()
        # A ledger written before the human-only rule (raw journal path).
        value = self.core.acknowledgment(ledger, acknowledged_by="agent:runner")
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
        offer, report = self.receipt_offer(ledger, cut)
        self.assertEqual(
            offer["document"]["truncation"]["status"], "agent-acknowledged"
        )
        coverage = evaluate(ledger.coverage_state())
        stage = _stage1(
            dict(ledger=dict(coverage=coverage, counts={}, state_sha256="0" * 64))
        )
        [row] = [r for r in stage["rows"] if r["key"] == "coverage-stop"]
        self.assertNotIn("accepted_truncations", row["value"])
        [line] = row["value"]["agent_acknowledgments_not_counted"]
        for part in ("代理写的确认，不算数", "agent:runner", "共 7 条，只读了前 1 条"):
            self.assertIn(part, line)
        # The researcher can still accept it on the same offer.
        method, args, _ = prepare(
            ledger, BINDING, RUN, report, self.body(offer), "alice"
        )
        getattr(ledger, method)(**args)
        self.assertEqual(
            self.receipt_offer(ledger, cut)[0]["document"]["truncation"]["status"],
            "acknowledged",
        )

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
