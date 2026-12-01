"""Synthetic operator-attested Stage3 decisions; never a verified human."""

# ruff: noqa: E402 -- repository package and existing authored offline fixtures.
import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "cli"), str(HERE)]
from stage2_common import Stage2Error
from stage2_workflow.operator_message import OPERATOR_MESSAGE_FILE
from stage3_plan.__main__ import main
from stage3_plan.contracts import Stage3Error, canonical_bytes
from stage3_plan.decision import OPERATOR_NOTE


def sha(data):
    return hashlib.sha256(data).hexdigest()


def normalized_sha(data):
    """Label hashes by first occurrence; the plan manifest pins code bytes."""
    seen = {}

    def label(match):
        return seen.setdefault(match.group(0), b"<H%d>" % len(seen))

    return sha(re.sub(rb"[0-9a-f]{64}", label, data))


# Generated on origin/main 99b34a64 (before operator-user-message existed; the
# values are unchanged on d7d47bd0, the base this change was rebased onto) from
# the test_stage3_plan_decision fixture. The saved plan manifest binds the
# plugin code bytes, so hashes are replaced by first-occurrence labels; every
# key, text value, version and the equality pattern of hashes stay byte-exact.
NATIVE_DECISION_NORMALIZED_SHA256 = (
    "bfce619b7f01ee8dfada24a8ee3ea89383c5cd33594d9a516388d0db749ff471"
)


class Stage3OperatorDecisionTests(unittest.TestCase):
    def setUp(self):
        import test_stage3_plan_decision as base

        self.base = base.Stage3DecisionTests(
            "test_structural_coverage_does_not_imply_semantic_acceptance"
        )
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.manifest = self.base.saved["manifest"]["manifest_sha256"]
        self.review = sha(self.base.review_path.read_bytes())
        self.text = self.base.user_text
        self.message = self.write(self.value())

    def value(self, **changes):
        value = {
            "kind": "Stage3OperatorUserMessage",
            "schema_version": "1.0.0",
            "agent": {"kind": "gemini-cli", "version": "0.0.0-synthetic"},
            "capture": {
                "method": "operator-transcribed",
                "captured_at": "2026-11-30T00:00:00Z",
            },
            "user_text": self.text,
            "decision": "confirm",
            "report": {
                "plan_manifest_sha256": self.manifest,
                "review_sha256": self.review,
            },
        }
        value.update(changes)
        return value

    def write(self, value, name="operator-message.json"):
        path = self.base.root / name
        path.write_bytes(json.dumps(value).encode("utf-8"))
        return path

    def decide(self, path=None, **overrides):
        path = path or self.message
        overrides.setdefault("message_origin", "operator-user-message")
        overrides.setdefault("expected_message_sha256", sha(path.read_bytes()))
        return self.base.decide(native_message=path, **overrides)

    def reject(self, reason, error=Stage3Error, **overrides):
        with self.assertRaisesRegex(error, reason):
            self.decide(**overrides)
        self.assertFalse(self.base.decision_output.exists())

    def test_native_decision_bytes_are_unchanged(self):
        self.base.decide()
        output = self.base.decision_output
        self.assertEqual(
            normalized_sha((output / "decision.json").read_bytes()),
            NATIVE_DECISION_NORMALIZED_SHA256,
        )
        self.assertEqual(
            sorted(p.name for p in output.iterdir()),
            ["decision.json", "native-user-message.jsonl", "semantic-review.json"],
        )

    def test_operator_decision_is_honest_and_never_host_verified(self):
        record = self.decide()
        self.assertEqual(record["kind"], "Stage3PlanDecision")
        self.assertEqual(record["schema_version"], "1.1.0")
        self.assertEqual(
            record["operator_message_sha256"], sha(self.message.read_bytes())
        )
        self.assertNotIn("native_user_message_sha256", record)
        self.assertEqual(
            record["input_origin"],
            {
                "kind": "operator-user-message",
                "agent_kind": "gemini-cli",
                "agent_version": "0.0.0-synthetic",
                "capture_method": "operator-transcribed",
                "captured_at": "2026-11-30T00:00:00Z",
                "human_identity": "not-established",
                "message_authenticity": "operator-attested-not-verified",
            },
        )
        self.assertEqual(
            record["decision_status"], "decision-recorded-operator-attested"
        )
        self.assertIsNone(record["host_verification"])
        self.assertIs(record["identity_authenticated"], False)
        self.assertIs(record["semantic_authorization_verified"], False)
        self.assertIs(record["execution_authorized"], False)
        self.assertEqual(record["authority_note"], OPERATOR_NOTE)
        self.assertIn("no native session journal was checked", OPERATOR_NOTE)
        output = self.base.decision_output
        self.assertEqual(
            sorted(p.name for p in output.iterdir()),
            ["decision.json", OPERATOR_MESSAGE_FILE, "semantic-review.json"],
        )
        self.assertEqual(
            (output / OPERATOR_MESSAGE_FILE).read_bytes(), self.message.read_bytes()
        )
        self.assertEqual(json.loads((output / "decision.json").read_bytes()), record)

    def test_host_verifier_is_rejected_for_operator_source(self):
        verifier = Mock(side_effect=AssertionError("must not be called"))
        self.reject("cannot use a trusted host verifier", verify_decision=verifier)
        verifier.assert_not_called()

    def test_user_text_must_match_operator_file(self):
        self.reject("operator-message-user-text-mismatch", user_text="Something else.")

    def test_external_hash_mismatch_is_rejected(self):
        self.reject(
            "operator-message-receipt-mismatch", expected_message_sha256="0" * 64
        )

    def test_missing_or_uppercase_external_hash_is_rejected(self):
        self.reject("operator-message-receipt-format", expected_message_sha256=None)
        self.reject(
            "operator-message-receipt-format",
            expected_message_sha256=sha(self.message.read_bytes()).upper(),
        )

    def test_file_decision_must_equal_command_decision(self):
        for recorded, requested in (("revise", "confirm"), ("confirm", "defer")):
            with self.subTest(recorded=recorded, requested=requested):
                path = self.write(self.value(decision=recorded), f"{recorded}.json")
                self.reject(
                    "operator-message-decision-mismatch", path=path, decision=requested
                )

    def test_needs_revision_blocks_confirm_but_records_revise_and_defer(self):
        from test_stage3_plan_decision import semantic_review

        review = semantic_review(
            self.base.plan, self.base.intake, status="needs-revision"
        )
        review_path = self.base.root / "needs-revision-review.json"
        review_path.write_bytes(canonical_bytes(review))
        self.review = sha(review_path.read_bytes())
        path = self.write(self.value(), "confirm-needs-revision.json")
        self.reject(
            "unresolved semantic/core blockers", path=path, review_path=review_path
        )
        for choice in ("revise", "defer"):
            with self.subTest(choice=choice):
                path = self.write(self.value(decision=choice), f"{choice}.json")
                output = self.base.root / f"decision-{choice}"
                record = self.decide(
                    path, review_path=review_path, decision=choice, output_dir=output
                )
                self.assertEqual(record["decision"], choice)
                self.assertEqual(record["plan_status"], "needs-revision")
                self.assertEqual(
                    record["decision_status"], "decision-recorded-operator-attested"
                )
                self.assertIsNone(record["host_verification"])

    def test_nonzero_message_index_is_rejected(self):
        for index in (1, False, 0.0):
            with self.subTest(index=index):
                self.reject("operator-message-index", message_index=index)

    def test_stage2_operator_file_is_rejected(self):
        value = self.value(kind="Stage2OperatorUserMessage")
        self.reject("operator-message-kind", path=self.write(value, "stage2.json"))

    def test_message_bound_to_another_plan_or_review_is_rejected(self):
        for field in ("plan_manifest_sha256", "review_sha256"):
            with self.subTest(field=field):
                value = self.value()
                value["report"][field] = "f" * 64
                path = self.write(value, f"{field}.json")
                self.reject("operator-message-binding-mismatch", path=path)

    def test_codex_agent_is_rejected(self):
        value = self.value(agent={"kind": "codex", "version": "1"})
        path = self.write(value, "codex.json")
        self.reject("operator-message-codex-uses-native-journal", path=path)

    def test_operator_file_through_native_source_is_rejected(self):
        self.reject(
            "unsupported-native-user-message",
            error=Stage2Error,
            message_origin="native-codex",
            expected_message_sha256=None,
        )

    def test_unknown_origin_is_rejected(self):
        self.reject("unsupported plan decision message origin", message_origin="other")

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = main(list(args))
            except SystemExit as error:
                code = error.code
        return code, stdout.getvalue(), stderr.getvalue()

    def cli(self, *extra):
        args = [
            "record-plan-decision",
            "--package",
            str(self.base.output),
            "--expected-manifest-sha256",
            self.manifest,
            "--planning-package",
            "synthetic-package",
            "--delivery",
            "synthetic-delivery",
            "--expected-source-manifest-sha256",
            self.base.plan["source_manifest_sha256"],
            "--review",
            str(self.base.review_path),
            "--expected-review-sha256",
            self.review,
            "--message",
            str(self.message),
            "--message-index",
            "0",
            "--user-text",
            self.text,
            "--decision",
            "confirm",
            "--output",
            str(self.base.decision_output),
            *extra,
        ]
        with patch("stage3_plan.intake.admit_intake", return_value=self.base.intake):
            return self.invoke(*args)

    def test_cli_help_and_operator_record(self):
        code, output, _ = self.invoke("record-plan-decision", "--help")
        self.assertEqual(code, 0)
        for flag in ("--message-origin", "--expected-message-sha256", "--message"):
            self.assertIn(flag, output)
        code, _, error = self.cli("--message-origin", "projecthost-ui-submission")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", error)
        code, _, error = self.cli("--message-origin", "operator-user-message")
        self.assertEqual(code, 1)
        self.assertIn("operator-message-receipt-required", error)
        self.assertFalse(self.base.decision_output.exists())
        digest = sha(self.message.read_bytes())
        code, output, error = self.cli(
            "--message-origin",
            "operator-user-message",
            "--expected-message-sha256",
            digest,
        )
        self.assertEqual((code, error), (0, ""))
        record = json.loads(output)
        self.assertEqual(record["schema_version"], "1.1.0")
        self.assertEqual(record["operator_message_sha256"], digest)
        self.assertTrue(
            re.fullmatch(r"[0-9a-f]{64}", record["operator_message_sha256"])
        )


class OperatorLineageChainTests(unittest.TestCase):
    """A real Stage2 operator choice through planning, admission and a plan.

    Only the planning callback is synthetic (no model is called); admission,
    package inspection and the decision re-admission all use real packages.
    """

    @classmethod
    def setUpClass(cls):
        import copy

        from stage2_common import canonical_hash
        from stage2_workflow import initialize_workflow, inspect_workflow
        from stage2_workflow.interaction import record_interaction
        from stage2_workflow.orchestration import prepare_review_batch
        from stage2_workflow.planning_handoff import prepare_planning_handoff
        from stage3_plan.intake import admit_intake
        from stage3_plan.planner import draft_plan
        from stage3_plan_fixtures import make_plan
        from test_stage2_delivery import Stage2DeliveryTests
        from test_stage2_scientific_argument import Stage2ScientificArgumentTests
        from test_stage3_plan_decision import semantic_review

        fixture = Stage2DeliveryTests(
            "test_full_cycle_binds_package_and_preserves_embedded_checker"
        )
        fixture.setUp()
        cls.addClassCleanup(fixture.doCleanups)
        structured = Stage2ScientificArgumentTests(
            "test_packet_2_5_is_opt_in_and_requires_a_core_closed_argument"
        )
        structured.setUp()
        cls.addClassCleanup(structured.doCleanups)
        fixture.packet = copy.deepcopy(structured.packet)
        fixture.sources = structured.fixture.source_root
        candidate = fixture.packet["candidates"][0]
        candidate["candidate_id"] = "candidate-1"
        for review in fixture.packet["prior_work_reviews"]:
            review["candidate_id"] = candidate["candidate_id"]
            review["candidate_sha256"] = canonical_hash(candidate)
        fixture.packet_path.write_bytes(canonical_bytes(fixture.packet))
        fixture.workflow = fixture.root / "structured-workflow"
        initialize_workflow(
            fixture.packet_path,
            fixture.sources,
            fixture.workflow,
            {"model": "synthetic", "reasoning": "medium"},
            {"path": "policy.json", "sha256": "a" * 64},
            canonical_hash(fixture.packet),
        )
        fixture.state = inspect_workflow(fixture.workflow)
        fixture.snapshot = fixture.state["latest_snapshot"]["event"]["payload"][
            "snapshot_sha256"
        ]
        fixture.batch = prepare_review_batch(
            fixture.packet,
            fixture.snapshot,
            [
                {
                    "candidate_id": candidate["candidate_id"],
                    "candidate_version": candidate["version"],
                    "included": True,
                    "distance": 0,
                    "reason": "Synthetic structured selection.",
                }
            ],
            "structured-seed",
        )
        root = fixture.root.resolve()
        delivery = root / "structured-delivery"
        reviews, resolutions = fixture._complete_inputs()
        evidence_id = fixture.packet["evidence"][0]["evidence_id"]
        for row in reviews:
            for finding in row["review"]["assessment"]["checks"].values():
                finding["evidence_ids"] = [evidence_id]
        resolution = resolutions["candidate_resolutions"][0]["resolution"]
        resolution["evidence_ids"] = [evidence_id]
        for finding in resolution["assessment"]["checks"].values():
            finding["evidence_ids"] = [evidence_id]
        resolution["review_sha256s"] = [
            canonical_hash(row["review"]) for row in reviews
        ]
        manifest = fixture._build(delivery, reviews, resolutions)
        quote = "Select candidate-1 version 1 for planning."
        decision = {
            "actor": "synthetic-relayed-user",
            "kind": "select",
            "user_text": quote,
            "selected": [
                {
                    "candidate_id": "candidate-1",
                    "candidate_version": candidate["version"],
                }
            ],
            "conditions": [],
            "unresolved": [],
            "rationale": "Synthetic operator-relayed choice.",
            "scope_or_resource_change": False,
        }
        message = root / "stage2-operator-message.json"
        message.write_bytes(
            json.dumps(
                {
                    "kind": "Stage2OperatorUserMessage",
                    "schema_version": "1.0.0",
                    "agent": {"kind": "claude-code", "version": "unknown"},
                    "capture": {
                        "method": "operator-transcribed",
                        "captured_at": "2026-11-30T00:00:00Z",
                    },
                    "user_text": quote,
                    "decision": decision,
                    "report": {
                        "delivery_manifest_sha256": manifest["manifest_sha256"],
                        "workflow_head_sha256": manifest["workflow_head_sha256"],
                    },
                }
            ).encode("utf-8")
        )
        interaction = root / "operator-interaction"
        record_interaction(
            fixture.workflow,
            delivery,
            manifest["manifest_sha256"],
            decision,
            message,
            0,
            "operator-choice",
            interaction,
            inspect_workflow(fixture.workflow)["head_sha256"],
            input_origin="operator-user-message",
            expected_message_sha256=sha(message.read_bytes()),
        )
        cls.package = root / "operator-planning"
        prepared = prepare_planning_handoff(
            delivery,
            interaction,
            expected_delivery_manifest_sha256=manifest["manifest_sha256"],
            expected_interaction_file_sha256=sha(
                (interaction / "interaction.json").read_bytes()
            ),
            output_dir=cls.package,
        )
        cls.delivery = delivery
        cls.pin = prepared["manifest"]["manifest_sha256"]
        cls.package_version = prepared["manifest"]["schema_version"]
        cls.intake = admit_intake(
            cls.package, delivery, expected_manifest_sha256=cls.pin
        )
        plan = make_plan()
        plan.update(
            plan_id="plan-operator-lineage",
            source_manifest_sha256=cls.pin,
            selected_candidates=copy.deepcopy(cls.intake["selected_candidates"]),
            questions=copy.deepcopy(cls.intake["questions"]),
        )
        ref = cls.intake["questions"][0]["question_ref"]
        plan["question_plans"][0]["question_ref"] = ref
        for row in plan["designs"] + plan["analyses"] + plan["results"]:
            row["question_refs"] = [ref]
        # The structured fixture admits no Stage2 resource; propose one instead.
        plan["resources"][0].update(
            origin="proposed",
            availability="unknown",
            uncertainties=["Access to this proposed material is not established."],
        )
        plan["question_plans"][0]["resource_uses"][0]["status"] = "unknown"
        plan["question_plans"][0]["blockers"] = [
            "Access to the proposed material is unknown."
        ]
        callback = Mock(
            return_value={
                "raw_response": canonical_bytes(plan),
                "provenance": {"kind": "synthetic"},
            }
        )
        callback.request_context = {"kind": "synthetic-operator-lineage"}
        cls.output = root / "operator-plan"
        cls.saved = draft_plan(
            cls.package,
            delivery,
            expected_manifest_sha256=cls.pin,
            output_dir=cls.output,
            callback=callback,
            configuration={"model": "synthetic-model", "reasoning": "medium"},
            plan_id=plan["plan_id"],
        )
        cls.root = root
        cls.review_path = root / "operator-plan-review.json"
        cls.review_path.write_bytes(
            canonical_bytes(
                semantic_review(cls.saved["artifacts"]["plan.json"], cls.intake)
            )
        )
        cls.native = root / "native-plan-message.jsonl"
        cls.text = "Confirm this displayed synthetic plan version 1 for planning only."
        cls.native.write_text(
            json.dumps(
                {
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": cls.text},
                }
            ),
            encoding="utf-8",
        )

    def decide(self, name, **extra):
        from stage3_plan.decision import record_plan_decision

        return record_plan_decision(
            self.output,
            expected_manifest_sha256=self.saved["manifest"]["manifest_sha256"],
            review_path=self.review_path,
            expected_review_sha256=sha(self.review_path.read_bytes()),
            native_message=self.native,
            message_index=0,
            user_text=self.text,
            decision="defer",
            output_dir=self.root / name,
            planning_package=self.package,
            delivery_dir=self.delivery,
            expected_source_manifest_sha256=self.pin,
            **extra,
        )

    def test_saved_plan_carries_the_operator_lineage(self):
        self.assertEqual(self.package_version, "1.2.0")
        request = self.saved["artifacts"]["request.json"]
        self.assertEqual(request["admission_scope"], "strict-selected")
        self.assertEqual(
            request["intake"]["input_origin"]["kind"], "operator-user-message"
        )

    def test_native_decision_with_host_verifier_is_rejected_for_operator_lineage(self):
        verifier = Mock(side_effect=AssertionError("must not be called"))
        with self.assertRaisesRegex(
            Stage3Error, "operator-attested Stage2 selection cannot use"
        ):
            self.decide("verified-decision", verify_decision=verifier)
        verifier.assert_not_called()
        self.assertFalse((self.root / "verified-decision").exists())

    def test_native_decision_without_verifier_stays_pending(self):
        record = self.decide("pending-decision")
        self.assertEqual(record["schema_version"], "1.0.0")
        self.assertEqual(
            record["decision_status"], "decision-recorded-pending-host-verification"
        )
        self.assertIsNone(record["host_verification"])
        self.assertIs(record["identity_authenticated"], False)


if __name__ == "__main__":
    unittest.main()
