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
        # Counts are split by the current decision: include/exclude/pending/none.
        self.assertTrue(lines[1].startswith("include ("))
        self.assertIn("agent-screened, not reviewed by a human: 1", lines[1])
        self.assertTrue(lines[3].startswith("pending ("))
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
        from stage2_ideation.integration import _replacement_unresolved

        # An ideation replacement cannot drop the not-reviewed notice.
        replacement, _ = _replacement_unresolved(packet, ["Model-only unknown."])
        self.assertTrue(any("not reviewed by a human" in item for item in replacement))
        # A changed provenance is still refused, even when rehashed.
        changed = deepcopy(packet)
        for row in changed["literature"]:
            if row["origin"] == "stage1":
                row["review_provenance"]["screening_review"] = "human"
        upstream = changed["upstream"]
        upstream["stage1_literature_sha256"] = stage1_projection_hash(
            [row for row in changed["literature"] if row["origin"] == "stage1"]
        )
        upstream["binding_sha256"] = canonical_hash(
            {k: v for k, v in upstream.items() if k != "binding_sha256"}
        )
        with self.assertRaisesRegex(Stage2Error, "literature-projection-mismatch"):
            validate_packet(changed, root)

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
            self.assertIn("reviewer-unrecorded-legacy", limitations)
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
            # A self-declared human type cannot contradict an agent assessor name.
            paper = next(p for p in records["papers"] if p["work_id"] in included)
            ledger = fixture["ledger"]
            before = len(ledger.events())
            for assessor in ("agent:fixture", "Agent:fixture", "  AI:fixture"):
                with self.assertRaisesRegex(Exception, "assessor-type-conflict"):
                    ledger.review_work(
                        work_id=paper["work_id"],
                        version_id=paper["version_id"],
                        cluster_claims={},
                        identity_status="unverifiable",
                        identity_claims={},
                        closest=False,
                        assessor=assessor,
                        rationale="Conflicting fixture declaration.",
                        assessor_type="human",
                    )
            self.assertEqual(len(ledger.events()), before)


class MixedDecisionDeliveryTests(unittest.TestCase):
    def test_mixed_actors_are_reported_per_paper_and_counted_per_decision(self):
        with current_core_stage1_case(
            screened=True,
            human_only=True,
            extra_decisions=(("human",), ("agent",), ("agent", "human")),
            assessor_type="human",
            registered_by="human",
        ) as fixture:
            records = fixture["records"]
            included = {row["work_id"] for row in fixture["handoff"]["papers"]}
            self.assertEqual(_labelled_files(fixture["deliverable_dir"]), [])
            self.assertGreaterEqual(len(records["papers"]), 4)
            reviews = {
                p["work_id"]: (
                    p["reading_status"],
                    p["review_provenance"]["screening_review"],
                )
                for p in records["papers"]
            }
            # The base fixture saved an earlier agent decision for this paper,
            # so the person's include is an override, not a person-only screen.
            for work in included:
                self.assertEqual(
                    reviews[work],
                    ("agent-screened-human-overridden", "agent-human-overridden"),
                )
            excluded = sorted(
                review for work, (_, review) in reviews.items() if work not in included
            )
            self.assertEqual(
                excluded, ["agent-human-confirmed", "agent-unreviewed", "human"]
            )
            # Unread excluded papers stay discovery-only and still name a screener.
            self.assertTrue(
                all(
                    status == "discovery-only"
                    for work, (status, _) in reviews.items()
                    if work not in included
                )
            )
            readme = (fixture["deliverable_dir"] / "README.md").read_text("utf-8")
            lines = {line.split(" (")[0]: line for line in readme.splitlines()}
            self.assertIn(
                "agent-screened, then overridden by a human: 1", lines["include"]
            )
            self.assertTrue(
                lines["exclude"].startswith("exclude (3 papers): human-screened: 1")
            )
            for label in (
                "agent-screened, not reviewed by a human: 1",
                "agent-screened, then confirmed by a human: 1",
            ):
                self.assertIn(label, lines["exclude"])
            self.assertTrue(lines["pending"].startswith("pending (0 papers)"))
            library = (fixture["deliverable_dir"] / "screening_library.csv").read_text(
                encoding="utf-8-sig"
            )
            for value in (
                "human,human",
                "agent-unreviewed,agent",
                "agent-human-confirmed,human",
            ):
                self.assertIn(value, library)


def _legacy_record_papers(records, registered_by):
    """The pre-provenance producer: every saved reading said human-reviewed."""
    for paper in records["papers"]:
        if paper["reading_status"] != "discovery-only":
            paper["reading_status"] = "human-reviewed"


def _legacy_literature(records, included):
    return [
        {"origin": "stage1", **deepcopy(row)}
        for row in sorted(records["papers"], key=lambda row: row["work_id"])
        if row["work_id"] in included
    ]


class LegacyActivatedStage2Tests(unittest.TestCase):
    def test_project_activated_before_markers_still_opens_and_never_shows_human(self):
        from unittest.mock import patch

        import stage2_common.core_source as core_source
        from research_workspace_native.project_stage2 import ProjectStage2Service
        from research_workspace_native.project_stage2_context import _work_review
        from stage1_deliverable.review_provenance import (
            LEGACY_DISPLAY,
            display_status,
            review_notices,
        )
        from stage2_check.report_html import render_selection_html
        from stage2_check.run import export_selection
        from stage2_common import validate_packet
        from stage2_ideation.integration import _replacement_unresolved
        from stage2_workflow import inspect_workflow

        current_claim = core_source.project_claim

        def legacy_claim(row):
            value = current_claim(row)
            value.pop("verified_by")
            return value

        # Produce, deliver and activate exactly as the code before this change
        # did; then read the same saved project with the upgraded code.
        legacy = [
            patch(
                "stage1_deliverable.review_provenance.record_papers",
                _legacy_record_papers,
            ),
            patch(
                "stage2_workflow.import_stage1._literature_projection",
                _legacy_literature,
            ),
            patch("stage2_common.core_source.stage2_literature", _legacy_literature),
            patch("stage2_common.core_source.project_claim", legacy_claim),
            patch(
                "stage1_deliverable.review_provenance.review_notices",
                lambda literature: [],
            ),
        ]
        for item in legacy:
            item.start()
        try:
            with current_core_stage1_case(screened=True) as fixture:
                try:
                    packet, root = _activate_stage2(fixture, "legacy-activate")
                finally:
                    for item in legacy:
                        item.stop()
                    legacy = []
                stage1 = [
                    row for row in packet["literature"] if row["origin"] == "stage1"
                ]
                self.assertEqual(
                    {row["reading_status"] for row in stage1}, {"human-reviewed"}
                )
                self.assertTrue(
                    all(
                        "verified_by" not in row
                        for row in packet["evidence"]
                        if row["origin"] == "stage1"
                    )
                )
                # Saved files are never rewritten.
                self.assertIn(
                    "papers.jsonl", _labelled_files(fixture["deliverable_dir"])
                )
                case, ref = fixture["case"], fixture["project_ref"]
                service = ProjectStage2Service(case.intake)
                # Before the follow-up fix this raised
                # legacy-human-review-label-reimport-required and the project was stuck.
                binding = service.binding(ref)
                self.assertEqual(read_json(binding["packet_path"]), packet)
                validate_packet(packet, root)
                public = service.read("alice-token", ref)
                self.assertEqual(
                    public["activation"]["stage2_status"],
                    "ready-for-explicit-stage2-run",
                )
                workflow = inspect_workflow(
                    binding["workflow_root"],
                    expected_head=binding["workflow_head_sha256"],
                )
                checker = workflow["latest_snapshot"]["checker"]
                export_selection(checker["root"])
                selection = read_json(checker["root"] / "selection.json")
                html = render_selection_html(selection, checker["packet"]["sources"])
                # Saved Stage 2 reports replay byte for byte; no new lines here.
                self.assertNotIn(b"Screened by", html)
                for row in stage1:
                    self.assertEqual(
                        display_status(row["reading_status"]), LEGACY_DISPLAY
                    )
                notices = review_notices(packet["literature"])
                self.assertEqual(len(notices), len(stage1))
                self.assertTrue(all(LEGACY_DISPLAY in item for item in notices))
                replacement, _ = _replacement_unresolved(packet, [])
                self.assertTrue(set(notices) <= set(replacement))
                # The first ideation after upgrade shows the model the legacy-label
                # notice without rewriting the saved packet or its file.
                from stage2_ideation.prompts import build_research_task

                saved = (
                    (root / "packet.json").read_bytes()
                    if (root / "packet.json").exists()
                    else None
                )
                before = deepcopy(packet)
                task = build_research_task(packet, "a" * 64)
                self.assertEqual(packet, before)
                if saved is not None:
                    self.assertEqual((root / "packet.json").read_bytes(), saved)
                for item in notices:
                    self.assertIn(item, task["prompt"])
                records = fixture["records"]
                for paper in records["papers"]:
                    if paper["reading_status"] != "human-reviewed":
                        continue
                    status, limitations = _work_review(paper, records)
                    self.assertEqual(
                        status["reading_status"], "agent-screened-unreviewed"
                    )
                    self.assertIn(LEGACY_DISPLAY, limitations)
        finally:
            for item in legacy:
                item.stop()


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
            # An earlier decision with no recorded actor is not guessed an agent.
            (
                [event(1, None, "include"), event(2, "human", "include")],
                ("human-after-unrecorded", None),
            ),
            (
                [
                    event(1, "agent", "include"),
                    event(2, None, "exclude"),
                    event(3, "human", "include"),
                ],
                ("human-after-unrecorded", None),
            ),
        ]
        for history, expected in cases:
            self.assertEqual(screening_review(history), expected)
        self.assertNotIn("human-reviewed", READING_STATUS.values())
        from stage1_coverage.evidence import agent_assessor
        from stage1_deliverable.review_provenance import display_status

        self.assertEqual(display_status("human-reviewed"), "reviewer-unrecorded-legacy")
        self.assertEqual(display_status("human-screened"), "human-screened")
        self.assertTrue(agent_assessor("agent:alice") and agent_assessor("ai:model"))
        self.assertFalse(agent_assessor("alice"))

    def test_agent_assessor_prefix_ignores_case_and_surrounding_space(self):
        from stage1_coverage.evidence import agent_assessor

        for name in ("Agent:x", "AI:model", " agent:x", "	ai:y ", "AGENT:Z"):
            self.assertTrue(agent_assessor(name), name)
        for name in ("model:x", "agents:x", "alice", "", None, 3):
            self.assertFalse(agent_assessor(name), repr(name))

    def test_legacy_label_notice_reaches_ideation_input_without_changing_packet(self):
        from stage1_deliverable.review_provenance import LEGACY_DISPLAY, review_notices
        from stage2_ideation.prompts import _payload

        literature = [
            dict(origin="stage1", work_id="w1", reading_status="human-reviewed"),
            dict(origin="stage1", work_id="w2", reading_status="human-reviewed"),
        ]
        packet = dict(
            brief={},
            resources=[],
            comparison="",
            literature=literature,
            sources=[],
            evidence=[],
            unresolved=["kept item"],
        )
        before = deepcopy(packet)
        payload = _payload(packet)
        self.assertEqual(packet, before)
        notices = review_notices(literature)
        self.assertEqual(len(notices), 2)
        self.assertEqual(payload["unresolved"], ["kept item", *notices])
        # An already present notice is not repeated.
        packet["unresolved"] = ["kept item", notices[0]]
        self.assertEqual(
            _payload(packet)["unresolved"], ["kept item", notices[0], notices[1]]
        )
        self.assertTrue(all(LEGACY_DISPLAY in item for item in notices))


if __name__ == "__main__":
    unittest.main()
