"""End to end with fixtures: an accepted truncation reaches the delivered files
and the Stage 2 packet, and nothing there calls the affected sweep complete.

No model, no network: the provider response is a saved synthetic file, the
public-source fetch is the existing deliverable fixture, and the Stage 2
import reuses the existing handoff fixture. This is test evidence only, not a
real-run delivery.
"""

import json
import unittest

from openpyxl import load_workbook

import test_coverage_truncation as core_cases
import test_stage1_deliverable as deliverable_cases
import test_stage1_stage2_handoff as handoff_cases
from research_workspace_native.project_stage1_coverage import offers
from research_workspace_native.project_stage1_coverage import prepare as _prepare
from research_workspace_native.project_stage1_records import coverage_needs
from stage1_coverage.policy import evaluate
from stage1_deliverable import package
from stage2_workflow import build_stage2_seed


def prepare(*args, **kwargs):
    """These tests drive the confirmed human review form (actor_type=human)."""
    return _prepare(*args, actor_type="human", **kwargs)


BINDING = dict(
    project_id="synthetic-project",
    input_version=1,
    brief_sha256="a" * 64,
    settings=dict(budgets=dict(rounds=3)),
)
STATEMENT = (
    "Read the first 1 of 7 results reported by openalex; "
    "the researcher accepted this limit"
)


class AcceptedTruncationDeliveryTests(unittest.TestCase):
    def fixture(self, case, name):
        instance = case(name)
        if hasattr(case, "setUpClass"):
            case.setUpClass()
        instance.setUp()
        self.addCleanup(instance.doCleanups)
        return instance

    def accepted_coverage(self):
        core = self.fixture(
            core_cases.TruncationRuleTests,
            "test_default_binding_records_provider_total_rule",
        )
        ledger = core.make()
        state = ledger.coverage_state()
        recent = next(
            q for q, row in state.queries.items() if row["purpose"] == "recent"
        )
        cut = core.observe(ledger, recent, "total-truncated", truncated=True)
        for planned in state.queries:
            if planned != recent:
                core.observe(ledger, planned, "total-complete")
        report = dict(state_sha256=ledger.state_hash())
        offer = next(
            row
            for row in offers(ledger, BINDING, dict(run_ref="r"), report)["offers"]
            if row["operation"] == "receipt"
            and row["document"]["query_event_id"] == cut
        )
        body = dict(
            operation="receipt",
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            review=dict(
                truncated=True,
                note="Accepted top results",
                truncation_acknowledgment=dict(
                    truncated_backends=core_cases.TRUNCATED,
                    rationale=core_cases.REASON,
                ),
            ),
        )
        method, args, _ = prepare(
            ledger, BINDING, dict(run_ref="r"), report, body, "alice"
        )
        getattr(ledger, method)(**args)
        summary = ledger.close_round()["summary"]
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["acknowledged_truncated_query_ids"], [cut])
        state = ledger.coverage_state()
        coverage = evaluate(state)
        self.assertTrue(coverage["recent_complete"])
        return coverage, state.plan["proposal"]["clusters"]

    def assert_limit_text(self, text):
        self.assertIn(STATEMENT, text)
        self.assertIn(core_cases.REASON, text)
        self.assertIn("alice", text)

    def test_delivered_files_and_stage2_packet_carry_the_accepted_limit(self):
        coverage, clusters = self.accepted_coverage()
        needs = coverage_needs(
            coverage, clusters, stop=False, reason="Core checkpoint: continue"
        )

        # Real Stage 1 delivery build and validation on the fixture records.
        delivery = self.fixture(
            deliverable_cases.ResearchDeliverableTests,
            "test_typed_claim_csv_and_workbook_keep_columns_without_claims",
        )
        records = delivery.make_records()
        for need in needs:
            need["work_ids"] = []
        records["coverage"] = needs
        receipt = delivery.build(records)
        self.assertEqual(receipt["status"], "passed", receipt)
        validation = package.validate(delivery.output, receipt["manifest_sha256"])
        self.assertEqual(validation["status"], "passed", validation)

        coverage_file = (delivery.output / "coverage_and_stop.md").read_text(
            encoding="utf-8"
        )
        self.assert_limit_text(coverage_file)
        self.assertIn("passed-with-accepted-truncation", coverage_file)
        self.assertNotIn('"complete":true', coverage_file.replace(" ", ""))
        book = load_workbook(
            delivery.output / "literature_catalog.xlsx", read_only=True
        )
        try:
            sheet = " ".join(
                str(value)
                for row in book["Coverage"].values
                for value in row
                if value is not None
            )
        finally:
            book.close()
        self.assert_limit_text(sheet)
        canonical = json.loads(
            (delivery.output / "provenance_manifest.json").read_text(encoding="utf-8")
        )["canonical_records"]
        for need in canonical["coverage"]:
            sweep = json.loads(need["recent_sweep"])
            self.assertNotIn("complete", sweep)
            self.assertIs(sweep["exhaustive"], False)

        # Stage 2 import from the built delivery (existing handoff fixture).
        handoff = self.fixture(
            handoff_cases.Stage1Stage2HandoffTests,
            "test_valid_handoff_initializes_stage2_with_bound_input_ref",
        )
        handoff.deliverable = delivery.output
        handoff.deliverable_manifest_sha256 = receipt["manifest_sha256"]
        paper = canonical["papers"][0]
        handoff.handoff["papers"][0].update(
            work_id=paper["work_id"],
            title=paper["title"],
            identifier=paper["work_id"],
            listed_version_id=paper["version_id"],
            reviewed_version_id=paper["version_id"],
        )
        handoff.handoff["manual_paper_list"] = (
            f'- "{paper["title"]}", {paper["work_id"]}'
        )
        handoff.output = handoff.root / "stage2-accepted-truncation"
        # Real import: the delivery is validated again and its saved source
        # archive is read; no import step is patched.
        build_stage2_seed(
            delivery.output,
            receipt["manifest_sha256"],
            handoff.handoff_path,
            handoff.write_handoff(),
            handoff.brief_path,
            handoff.resources_path,
            handoff.output,
        )
        packet = handoff.packet()
        unresolved = " ".join(packet["unresolved"])
        self.assert_limit_text(unresolved)
        coverage_rows = [r for r in packet["unresolved"] if r.startswith("Coverage")]
        self.assertTrue(coverage_rows)
        for row in coverage_rows:
            self.assertNotIn('"complete":true', row.replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
