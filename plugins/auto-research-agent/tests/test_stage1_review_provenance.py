"""Agent screening must never be delivered or imported as a human review.

The fixtures are authored offline engineering data. A fixture "human" decision
is an engineering stand-in for the real human screen path, not a real review.
"""

from copy import deepcopy
import unittest

from current_core_stage12_fixtures import current_core_stage1_case
from stage1_deliverable.common import read_json, sha

LEGACY_LABEL = b"human-reviewed"
TEXT_SUFFIXES = {".md", ".csv", ".json", ".jsonl", ".bib"}


def _labelled_files(root):
    """Return every text artifact that still says a person reviewed it."""
    return sorted(
        str(path.relative_to(root)).replace("\\", "/")
        for path in root.rglob("*")
        if path.is_file()
        and path.suffix in TEXT_SUFFIXES
        and LEGACY_LABEL in path.read_bytes()
    )


def _activate_stage2(fixture, key):
    from research_workspace_native.project_stage2 import ProjectStage2Service

    case, ref = fixture["case"], fixture["project_ref"]
    resources = fixture["root"] / "native-resources.txt"
    resources.write_text(
        case.intake.binding(ref)["settings"]["resource_envelope"], encoding="utf-8"
    )
    service = ProjectStage2Service(case.intake)
    offer = service.register(
        ref,
        deliverable_dir=fixture["deliverable_dir"],
        expected_manifest_sha256=fixture["manifest_sha256"],
        handoff_path=fixture["handoff_path"],
        expected_handoff_sha256=fixture["handoff_sha256"],
        resources_path=resources,
        expected_resources_sha256=sha(resources.read_bytes()),
        policy_ref={
            "route": "stage2-general-v3/daily_v3",
            "execution_authorized": False,
            "packet_profile": "scientific-v3",
        },
    )
    state = case.intake.read("alice-token", ref)
    service.activate(
        "alice-token",
        ref,
        dict(
            key=key,
            revision=state["revision"],
            input_version=state["input_version"],
            brief_sha256=state["brief_sha256"],
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            confirmed=True,
        ),
    )
    binding = service.binding(ref)
    return read_json(binding["packet_path"]), binding["source_root"]


class PureAgentDeliveryTests(unittest.TestCase):
    def test_pure_agent_screening_is_never_delivered_or_imported_as_human(self):
        with current_core_stage1_case(screened=True) as fixture:
            records = fixture["records"]
            included = {row["work_id"] for row in fixture["handoff"]["papers"]}
            decisions = [
                row["payload"]
                for row in fixture["ledger"].events()
                if row["payload"]["kind"] == "DecisionEvent"
            ]
            self.assertTrue(decisions)
            self.assertEqual({row["actor_type"] for row in decisions}, {"agent"})
            labelled = _labelled_files(fixture["deliverable_dir"])
            packet, root = _activate_stage2(fixture, "agent-provenance-activate")
            labelled += ["stage2/" + name for name in _labelled_files(root)]
            # Before this fix papers.jsonl, screening_library.csv and the Stage 2
            # packet all asserted a human review for this pure agent decision.
            self.assertEqual(labelled, [])
            papers = {p["work_id"]: p for p in records["papers"]}
            for work in included:
                self.assertEqual(
                    papers[work]["reading_status"], "agent-screened-unreviewed"
                )
            self._check_visible_views(fixture, records, included)
            self._check_stage2(packet, root, records, included)
            self._check_legacy_records(records, included)

    def _check_visible_views(self, fixture, records, included):
        from stage1_deliverable.review_provenance import summary_lines

        root = fixture["deliverable_dir"]
        papers = {p["work_id"]: p for p in records["papers"]}
        for work in included:
            provenance = papers[work]["review_provenance"]
            self.assertEqual(provenance["screening_review"], "agent-unreviewed")
            self.assertEqual(provenance["screening_decision_actor_type"], "agent")
            self.assertEqual(provenance["basis"], "recorded-at-delivery")
            counts = provenance["claim_verifier_counts"]
            self.assertGreater(counts["agent"], 0)
            self.assertEqual((counts["human"], counts["unrecorded"]), (0, 0))
            # The default fixture predates the structured fields: unrecorded.
            self.assertEqual(provenance["coverage_review_actor_type"], "unrecorded")
            self.assertEqual(provenance["reading_registered_by"], "unrecorded")
        lines = summary_lines(records)
        self.assertIn("agent-screened, not reviewed by a human: ", lines[1])
        for name in ("README.md", "coverage_and_stop.md"):
            text = (root / name).read_text(encoding="utf-8")
            for line in lines:
                self.assertIn(line, text)
        library = (root / "screening_library.csv").read_text(encoding="utf-8-sig")
        self.assertIn("screened_by", library.splitlines()[0])
        self.assertIn("agent-screened-unreviewed", library)
        screening = (root / "search_and_screening.csv").read_text(encoding="utf-8-sig")
        self.assertIn("decided_by", screening.splitlines()[0])
        self.assertIn(",agent", screening)
        claims = (root / "claims_and_evidence.csv").read_text(encoding="utf-8-sig")
        self.assertIn("verified_by", claims.splitlines()[0])
        manifest = [
            __import__("json").loads(line)
            for line in (root / "paper_manifest.jsonl").read_text("utf-8").splitlines()
        ]
        self.assertTrue(manifest)
        self.assertTrue(
            all(
                row["screening_review"]
                == papers[row["work_id"]]["review_provenance"]["screening_review"]
                for row in manifest
            )
        )

    def _check_stage2(self, packet, root, records, included):
        from stage2_common import Stage2Error, canonical_hash, stage1_projection_hash
        from stage2_common import validate_packet

        papers = {p["work_id"]: p for p in records["papers"]}
        literature = [row for row in packet["literature"] if row["origin"] == "stage1"]
        self.assertEqual({row["work_id"] for row in literature}, included)
        for row in literature:
            self.assertEqual(row["reading_status"], "agent-screened-unreviewed")
            self.assertEqual(
                row["review_provenance"], papers[row["work_id"]]["review_provenance"]
            )
        evidence = [row for row in packet["evidence"] if row["origin"] == "stage1"]
        self.assertTrue(evidence)
        self.assertEqual({row["verified_by"] for row in evidence}, {"agent"})
        self.assertTrue(
            any(
                work in item and "not reviewed by a human" in item
                for work in included
                for item in packet["unresolved"]
            )
        )
        validate_packet(packet, root)
        # A packet that kept the historical label is refused, even when rehashed.
        legacy = deepcopy(packet)
        for row in legacy["literature"]:
            if row["origin"] == "stage1":
                row.pop("review_provenance")
                row["reading_status"] = "human-reviewed"
        upstream = legacy["upstream"]
        upstream["stage1_literature_sha256"] = stage1_projection_hash(
            [row for row in legacy["literature"] if row["origin"] == "stage1"]
        )
        upstream["binding_sha256"] = canonical_hash(
            {k: v for k, v in upstream.items() if k != "binding_sha256"}
        )
        with self.assertRaisesRegex(Stage2Error, "legacy-human-review-label"):
            validate_packet(legacy, root)

    def _check_legacy_records(self, records, included):
        from research_workspace_native.project_stage2_context import _work_review
        from stage1_deliverable.common import DeliverableError
        from stage1_deliverable.records import validate_records
        from stage1_deliverable.review_provenance import normalized_paper

        validate_records(deepcopy(records))
        legacy = deepcopy(records)
        for paper in legacy["papers"]:
            paper.pop("review_provenance")
            if paper["reading_status"] != "discovery-only":
                paper["reading_status"] = "human-reviewed"
        # Historical packages stay readable, but readers never trust the label.
        validate_records(deepcopy(legacy))
        for paper in legacy["papers"]:
            if paper["work_id"] not in included:
                continue
            value = normalized_paper(paper, legacy)
            self.assertEqual(value["reading_status"], "agent-screened-unreviewed")
            provenance = value["review_provenance"]
            self.assertEqual(provenance["basis"], "derived-from-legacy-delivery-events")
            self.assertEqual(provenance["reading_registered_by"], "unrecorded")
            self.assertEqual(provenance["screening_review"], "agent-unreviewed")
            status, limitations = _work_review(paper, legacy)
            self.assertEqual(status["reading_status"], "agent-screened-unreviewed")
            self.assertIn("screening-agent-unreviewed", limitations)
        for change in (
            # A current package can no longer state a human review at all.
            lambda r: r["papers"][0].update(reading_status="human-reviewed"),
            lambda r: r["papers"][0]["review_provenance"].update(
                screening_review="human"
            ),
            lambda r: r["papers"][0]["review_provenance"].update(
                screening_decision_actor_type="human"
            ),
            lambda r: r["papers"][0]["review_provenance"][
                "claim_verifier_counts"
            ].update(human=1),
            lambda r: r["papers"][0]["review_provenance"].update(
                reading_registered_by="robot"
            ),
            # Provenance cannot be dropped from only part of a current package.
            lambda r: (
                r["papers"][0].pop("review_provenance")
                if len(r["papers"]) > 1
                else r["papers"][0]["review_provenance"].update(basis="unknown")
            ),
        ):
            changed = deepcopy(records)
            change(changed)
            with self.assertRaises(DeliverableError):
                validate_records(changed)


class HumanConfirmationDeliveryTests(unittest.TestCase):
    def test_human_confirmation_after_agent_screening_is_reported_as_such(self):
        with current_core_stage1_case(
            screened=True,
            human_confirmation=True,
            assessor_type="agent",
            registered_by="human",
        ) as fixture:
            records = fixture["records"]
            included = {row["work_id"] for row in fixture["handoff"]["papers"]}
            decisions = {}
            for row in fixture["ledger"].events():
                payload = row["payload"]
                if payload["kind"] == "DecisionEvent":
                    decisions.setdefault(payload["subject_id"], []).append(payload)
            self.assertEqual(_labelled_files(fixture["deliverable_dir"]), [])
            for paper in records["papers"]:
                if paper["work_id"] not in included:
                    continue
                history = decisions[paper["work_id"]]
                agent = [d for d in history if d["actor_type"] == "agent"][-1]
                self.assertEqual(history[-1]["actor_type"], "human")
                self.assertEqual(
                    paper["reading_status"], "agent-screened-human-confirmed"
                )
                provenance = paper["review_provenance"]
                self.assertEqual(
                    provenance["screening_review"], "agent-human-confirmed"
                )
                self.assertEqual(
                    provenance["superseded_agent_decision_event_id"], agent["event_id"]
                )
                self.assertEqual(provenance["coverage_review_actor_type"], "agent")
                self.assertEqual(provenance["reading_registered_by"], "human")
            readme = (fixture["deliverable_dir"] / "README.md").read_text("utf-8")
            self.assertIn("agent-screened, then confirmed by a human: 1", readme)


class ScreeningReviewRuleTests(unittest.TestCase):
    def test_current_decision_and_superseded_agent_decision_select_the_value(self):
        from stage1_deliverable.review_provenance import (
            READING_STATUS,
            screening_review,
        )

        def event(number, actor_type, decision):
            return dict(
                event_id=f"e{number:06d}", actor_type=actor_type, new_decision=decision
            )

        cases = [
            ([], ("not-screened", None)),
            ([event(1, "agent", "include")], ("agent-unreviewed", None)),
            ([event(1, "human", "include")], ("human", None)),
            (
                [event(1, "human", "exclude"), event(2, "agent", "include")],
                ("agent-unreviewed", None),
            ),
            (
                [event(1, "agent", "include"), event(2, "human", "include")],
                ("agent-human-confirmed", "e000001"),
            ),
            (
                [event(1, "agent", "include"), event(2, "human", "exclude")],
                ("agent-human-overridden", "e000001"),
            ),
            (
                [
                    event(1, "agent", "exclude"),
                    event(2, "agent", "include"),
                    event(3, "human", "exclude"),
                    event(4, "human", "include"),
                ],
                ("agent-human-confirmed", "e000002"),
            ),
            ([event(1, None, "include")], ("unrecorded", None)),
        ]
        for history, expected in cases:
            self.assertEqual(screening_review(history), expected)
        self.assertNotIn("human-reviewed", READING_STATUS.values())


if __name__ == "__main__":
    unittest.main()
