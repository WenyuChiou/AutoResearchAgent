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
from stage3_plan.contracts import Stage3Error
from stage3_plan.decision import OPERATOR_NOTE


def sha(data):
    return hashlib.sha256(data).hexdigest()


def normalized_sha(data):
    """Label hashes by first occurrence; the plan manifest pins code bytes."""
    seen = {}

    def label(match):
        return seen.setdefault(match.group(0), b"<H%d>" % len(seen))

    return sha(re.sub(rb"[0-9a-f]{64}", label, data))


# Generated on origin/main 99b34a64 (before operator-user-message existed) from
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

    def test_missing_external_hash_is_rejected(self):
        self.reject("operator-message-receipt-mismatch", expected_message_sha256=None)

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


if __name__ == "__main__":
    unittest.main()
