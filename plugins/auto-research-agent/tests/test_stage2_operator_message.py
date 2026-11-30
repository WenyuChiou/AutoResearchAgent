"""Synthetic operator-message tests; fixtures never establish human identity.

An operator-user-message file is operator-attested: these tests check the
Harness rejects malformed, unbound or relabelled files, and that the two older
input origins keep producing byte-identical records.
"""

# ruff: noqa: E402 -- repository package and existing authored offline fixtures.
import contextlib
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "cli"), str(HERE)]
import test_stage2_delivery as fixtures
from stage2_common import Stage2Error, canonical_hash
from stage2_workflow import inspect_workflow
from stage2_workflow.__main__ import main
from stage2_workflow.interaction import OPERATOR_BOUNDARY, record_interaction
from stage2_workflow.operator_message import (
    OPERATOR_MESSAGE_FILE,
    STAGE3_KIND,
    operator_origin,
    read_operator_message,
)
from stage2_workflow.planning_handoff import (
    inspect_planning_handoff,
    prepare_planning_handoff,
)

QUOTE = "Select the displayed synthetic direction for planning; keep 16 weeks."


def sha(data):
    return hashlib.sha256(data).hexdigest()


def operator_message(manifest, decision=None, **changes):
    value = {
        "kind": "Stage2OperatorUserMessage",
        "schema_version": "1.0.0",
        "agent": {"kind": "claude-code", "version": "unknown"},
        "capture": {
            "method": "operator-transcribed",
            "captured_at": "2026-11-30T00:00:00+00:00",
        },
        "user_text": QUOTE,
        "decision": deepcopy({"user_text": QUOTE} if decision is None else decision),
        "report": {
            "delivery_manifest_sha256": manifest["manifest_sha256"],
            "workflow_head_sha256": manifest["workflow_head_sha256"],
        },
    }
    value.update(changes)
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class OperatorFixture:
    """One Stage 2 report with a selectable synthetic candidate."""

    def __init__(self, add_cleanup):
        self.f = fixtures.Stage2DeliveryTests()
        self.f.setUp()
        add_cleanup(self.f.doCleanups)
        self.delivery = self.f.root / "operator-delivery"
        reviews, resolutions = self.f._complete_inputs()
        self.manifest = self.f._build(self.delivery, reviews, resolutions)
        candidate = self.f.packet["candidates"][0]
        self.decision = dict(
            actor="synthetic-operator-relayed-user",
            kind="select",
            user_text=QUOTE,
            selected=[
                dict(
                    candidate_id=candidate["candidate_id"],
                    candidate_version=candidate["version"],
                )
            ],
            conditions=["16 weeks"],
            unresolved=[],
            rationale="Record the synthetic relayed choice.",
            scope_or_resource_change=False,
        )
        self.counter = 0

    def message(self, **changes):
        changes.setdefault("decision", self.decision)
        return operator_message(self.manifest, **changes)

    def write(self, value=None, raw=None):
        self.counter += 1
        path = self.f.root / f"operator-message-{self.counter}.json"
        path.write_bytes(encode(value) if raw is None else raw)
        return path

    def record(self, path, *, action_id="operator-choice", output=None, **options):
        options.setdefault("input_origin", "operator-user-message")
        if "expected_message_sha256" not in options:
            options["expected_message_sha256"] = sha(path.read_bytes())
        return record_interaction(
            self.f.workflow,
            self.delivery,
            self.manifest["manifest_sha256"],
            options.pop("decision", self.decision),
            path,
            options.pop("message_index", 0),
            action_id,
            output or self.f.root / action_id,
            inspect_workflow(self.f.workflow)["head_sha256"],
            **options,
        )


class OperatorMessageParserTests(unittest.TestCase):
    """Pure parser checks; no workflow is created or changed."""

    manifest = {"manifest_sha256": "a" * 64, "workflow_head_sha256": "b" * 64}

    def assertRejected(self, raw, reason, **options):
        with self.assertRaisesRegex(Stage2Error, f"^{re.escape(reason)}$"):
            read_operator_message(raw, **options)

    def test_valid_message_parses_into_honest_origin(self):
        value = read_operator_message(encode(operator_message(self.manifest)))
        self.assertEqual(
            operator_origin(value),
            {
                "kind": "operator-user-message",
                "agent_kind": "claude-code",
                "agent_version": "unknown",
                "capture_method": "operator-transcribed",
                "captured_at": "2026-11-30T00:00:00+00:00",
                "human_identity": "not-established",
                "message_authenticity": "operator-attested-not-verified",
            },
        )

    def test_extra_top_level_field_is_rejected(self):
        value = operator_message(self.manifest, session_id="synthetic")
        self.assertRejected(encode(value), "operator-message-shape")

    def test_missing_top_level_field_is_rejected(self):
        value = operator_message(self.manifest)
        del value["capture"]
        self.assertRejected(encode(value), "operator-message-shape")

    def test_extra_or_missing_nested_fields_are_rejected(self):
        cases = (
            ("agent", {"kind": "claude-code"}, "operator-message-agent-shape"),
            (
                "agent",
                {"kind": "claude-code", "version": "1", "model": "x"},
                "operator-message-agent-shape",
            ),
            ("capture", {"method": "host-hook"}, "operator-message-capture-shape"),
            ("report", {"delivery_manifest_sha256": "a" * 64}, "report-shape"),
        )
        for field, nested, reason in cases:
            with self.subTest(field=field, nested=nested):
                value = operator_message(self.manifest, **{field: nested})
                if not reason.startswith("operator-"):
                    reason = "operator-message-" + reason
                self.assertRejected(encode(value), reason)

    def test_unknown_agent_kind_is_rejected(self):
        value = operator_message(
            self.manifest, agent={"kind": "unlisted-agent", "version": "1"}
        )
        self.assertRejected(encode(value), "operator-message-agent-kind")

    def test_codex_agent_must_use_native_journal(self):
        value = operator_message(self.manifest, agent={"kind": "codex", "version": "1"})
        self.assertRejected(encode(value), "operator-message-codex-uses-native-journal")

    def test_blank_or_control_agent_version_is_rejected(self):
        for version in ("", " 1", "1\n", "x" * 129, 1):
            with self.subTest(version=version):
                value = operator_message(
                    self.manifest, agent={"kind": "other", "version": version}
                )
                self.assertRejected(encode(value), "operator-message-agent-version")

    def test_unknown_capture_method_is_rejected(self):
        value = operator_message(
            self.manifest,
            capture={"method": "screen-scrape", "captured_at": "2026-11-30T00:00:00Z"},
        )
        self.assertRejected(encode(value), "operator-message-capture-method")

    def test_capture_time_without_timezone_is_rejected(self):
        for stamp in (
            "2026-11-30T00:00:00",
            "yesterday",
            "",
            "20261130T000000Z",
            "2026-11-30 00:00:00Z",
            "2999-01-01T00:00:00Z",
        ):
            with self.subTest(stamp=stamp):
                value = operator_message(
                    self.manifest,
                    capture={"method": "operator-transcribed", "captured_at": stamp},
                )
                self.assertRejected(encode(value), "operator-message-captured-at")

    def test_blank_or_oversized_user_text_is_rejected(self):
        for text in ("", "  \n", None, "x" * 65537):
            with self.subTest(length=len(text or "")):
                value = operator_message(self.manifest, user_text=text)
                self.assertRejected(encode(value), "operator-message-user-text")

    def test_report_hash_format_is_rejected(self):
        value = operator_message(
            self.manifest,
            report={"delivery_manifest_sha256": "A" * 64, "workflow_head_sha256": "b"},
        )
        self.assertRejected(encode(value), "operator-message-report-hash")

    def test_stage_kinds_cannot_substitute_for_each_other(self):
        raw = encode(operator_message(self.manifest))
        self.assertRejected(raw, "operator-message-kind", kind=STAGE3_KIND)
        value = operator_message(self.manifest, schema_version="1.1.0")
        self.assertRejected(encode(value), "operator-message-kind")
        self.assertRejected(raw, "operator-message-kind", kind="native-codex")

    def test_binding_mismatch_is_rejected(self):
        raw = encode(operator_message(self.manifest))
        expected = {"report": {**operator_message(self.manifest)["report"]}}
        expected["report"]["workflow_head_sha256"] = "c" * 64
        self.assertRejected(raw, "operator-message-binding-mismatch", expected=expected)
        self.assertRejected(
            raw, "operator-message-binding-unsupported", expected={"other": 1}
        )

    def test_duplicate_keys_encoding_depth_and_size_are_rejected(self):
        valid = encode(operator_message(self.manifest))
        duplicate = valid[:-1] + b', "user_text": "other"}'
        self.assertRejected(duplicate, "operator-message-duplicate-key")
        self.assertRejected(b"\xef\xbb\xbf" + valid, "operator-message-encoding")
        self.assertRejected(b'{"user_text": "\xff"}', "operator-message-encoding")
        surrogate = json.dumps(operator_message(self.manifest, user_text="\ud800"))
        self.assertRejected(surrogate.encode("ascii"), "operator-message-encoding")
        self.assertRejected(b"[" * 100000 + b"]" * 100000, "operator-message-depth")
        self.assertRejected(b"{" + b" " * 262144 + b"}", "operator-message-size")
        self.assertRejected(b"", "operator-message-size")
        self.assertRejected(b"{nope", "operator-message-json-invalid")
        self.assertRejected(b'{"a": NaN}', "operator-message-json-invalid")
        self.assertRejected(valid.decode("utf-8"), "operator-message-bytes-required")

    def test_host_hook_is_reserved_until_a_hook_ships(self):
        value = operator_message(
            self.manifest,
            capture={"method": "host-hook", "captured_at": "2026-11-30T00:00:00Z"},
        )
        self.assertRejected(
            encode(value), "operator-message-capture-method-not-yet-supported"
        )

    def test_user_text_rejects_control_and_display_spoofing_characters(self):
        for char in ("\x00", "\x1b", "\x7f", "\x85", "\u202e", "\u2066", "\u2028"):
            with self.subTest(char=repr(char)):
                text = f"Select it{char} please."
                value = operator_message(
                    self.manifest, user_text=text, decision={"user_text": text}
                )
                self.assertRejected(
                    encode(value), "operator-message-user-text-control-character"
                )
        text = "Line one\r\nLine two\twith a tab"
        value = operator_message(
            self.manifest, user_text=text, decision={"user_text": text}
        )
        self.assertEqual(read_operator_message(encode(value))["user_text"], text)

    def test_agent_version_rejects_display_spoofing_characters(self):
        for version in ("1\u202e0", "1\u2028", "1\x85"):
            with self.subTest(version=repr(version)):
                value = operator_message(
                    self.manifest, agent={"kind": "other", "version": version}
                )
                self.assertRejected(encode(value), "operator-message-agent-version")

    def test_decision_field_is_required_and_must_quote_user_text(self):
        value = operator_message(self.manifest)
        del value["decision"]
        self.assertRejected(encode(value), "operator-message-shape")
        for decision in ("confirm", {"user_text": "other"}, None):
            with self.subTest(decision=decision):
                value = operator_message(self.manifest)
                value["decision"] = decision
                self.assertRejected(encode(value), "operator-message-decision")

    def test_decision_binding_is_type_strict(self):
        decision = {"user_text": QUOTE, "selected": [{"candidate_version": True}]}
        raw = encode(operator_message(self.manifest, decision=decision))
        expected = {"user_text": QUOTE, "selected": [{"candidate_version": 1}]}
        self.assertRejected(
            raw, "operator-message-decision-mismatch", expected={"decision": expected}
        )

    def test_external_hash_format_and_mismatch_are_explained(self):
        from stage2_workflow.operator_message import check_receipt

        raw = encode(operator_message(self.manifest))
        check_receipt(raw, sha(raw))
        for value in (sha(raw).upper(), sha(raw)[:63], None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    Stage2Error, "operator-message-receipt-format"
                ):
                    check_receipt(raw, value)
        with self.assertRaisesRegex(Stage2Error, "operator-message-receipt-mismatch"):
            check_receipt(b"\xef\xbb\xbf" + raw, sha(raw))

    def test_file_read_is_bounded_and_does_not_follow_symlinks(self):
        from stage2_workflow.operator_message import read_operator_file

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(Stage2Error, "file-not-regular"):
                read_operator_file(root)
            big = root / "big.json"
            big.write_bytes(b" " * 262145)
            with self.assertRaisesRegex(Stage2Error, "operator-message-size"):
                read_operator_file(big)
            target = root / "target.json"
            target.write_bytes(b"{}")
            link = root / "link.json"
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("symbolic links are not permitted on this host")
            with self.assertRaisesRegex(Stage2Error, "file-not-regular"):
                read_operator_file(link)

    def test_codex_shaped_journal_line_is_not_an_operator_file(self):
        line = {
            "type": "event_msg",
            "payload": {"type": "user_message", "message": QUOTE},
        }
        self.assertRejected(encode(line), "operator-message-shape")


class OperatorRejectionTests(unittest.TestCase):
    """Every rejection occurs before any workflow write; one shared report."""

    @classmethod
    def setUpClass(cls):
        cls.fx = OperatorFixture(cls.addClassCleanup)

    def setUp(self):
        self.head = inspect_workflow(self.fx.f.workflow)["head_sha256"]

    def tearDown(self):
        self.assertEqual(inspect_workflow(self.fx.f.workflow)["head_sha256"], self.head)

    def reject(self, reason, path=None, **options):
        path = path or self.fx.write(self.fx.message())
        output = self.fx.f.root / f"rejected-{self.fx.counter}"
        with self.assertRaisesRegex(Stage2Error, reason):
            self.fx.record(path, output=output, **options)
        self.assertFalse(output.exists())

    def test_external_hash_mismatch_is_rejected(self):
        self.reject(
            "operator-message-receipt-mismatch", expected_message_sha256="0" * 64
        )

    def test_missing_external_hash_is_rejected(self):
        self.reject("operator-message-receipt-format", expected_message_sha256=None)

    def test_nonzero_message_index_is_rejected(self):
        for index in (1, False, 0.0):
            with self.subTest(index=index):
                self.reject("operator-message-index", message_index=index)

    def test_host_context_is_not_accepted_for_operator_source(self):
        self.reject(
            "operator-message-host-context-unsupported",
            expected_project_ref="synthetic-project",
        )

    def test_user_text_must_equal_decision_quote(self):
        decision = deepcopy(self.fx.decision)
        decision["user_text"] = "A different paraphrase."
        self.reject("operator-message-decision-mismatch", decision=decision)

    def test_message_bound_to_another_report_is_rejected(self):
        for field in ("delivery_manifest_sha256", "workflow_head_sha256"):
            with self.subTest(field=field):
                value = self.fx.message()
                value["report"][field] = "f" * 64
                self.reject(
                    "operator-message-binding-mismatch", path=self.fx.write(value)
                )

    def test_codex_journal_line_through_operator_source_is_rejected(self):
        line = {
            "type": "event_msg",
            "payload": {"type": "user_message", "message": QUOTE},
        }
        self.reject("operator-message-shape", path=self.fx.write(line))

    def test_operator_file_through_native_source_is_rejected(self):
        self.reject(
            "unsupported-native-user-message",
            input_origin="native-codex",
            expected_message_sha256=None,
        )

    def test_unknown_origin_is_rejected(self):
        self.reject("human-input-origin-unsupported", input_origin="operator")

    def test_codex_agent_is_rejected_through_record(self):
        value = self.fx.message(agent={"kind": "codex", "version": "1"})
        self.reject(
            "operator-message-codex-uses-native-journal", path=self.fx.write(value)
        )

    def test_file_decision_must_equal_command_decision(self):
        changed = deepcopy(self.fx.decision)
        changed["conditions"] = ["A different condition"]
        value = self.fx.message(decision=changed)
        self.reject("operator-message-decision-mismatch", path=self.fx.write(value))

    def test_uppercase_external_hash_is_rejected_with_reason(self):
        path = self.fx.write(self.fx.message())
        self.reject(
            "operator-message-receipt-format",
            path=path,
            expected_message_sha256=sha(path.read_bytes()).upper(),
        )

    def test_directory_message_path_is_rejected(self):
        directory = self.fx.f.root / "message-directory"
        directory.mkdir(exist_ok=True)
        self.reject(
            "operator-message-file-not-regular",
            path=directory,
            expected_message_sha256="0" * 64,
        )

    def test_record_builder_rejects_unknown_origin_dictionary(self):
        from stage2_workflow.delivery import inspect_delivery
        from stage2_workflow.interaction import _record

        delivery = inspect_delivery(
            self.fx.delivery, self.fx.manifest["manifest_sha256"]
        )
        state = inspect_workflow(self.fx.f.workflow)
        for origin in ({"kind": "native-codex"}, {"agent_kind": "claude-code"}, "x"):
            with self.subTest(origin=origin):
                with self.assertRaisesRegex(
                    Stage2Error, "human-input-origin-unsupported"
                ):
                    _record(
                        state, delivery, self.fx.decision, b"{}", 0, input_origin=origin
                    )


class OperatorRecordTests(unittest.TestCase):
    def setUp(self):
        self.fx = OperatorFixture(self.addCleanup)
        self.message = self.fx.write(self.fx.message())
        self.interaction = self.fx.f.root / "operator-choice"
        self.package = self.fx.f.root / "operator-planning"

    def prepare(self):
        self.fx.record(self.message, output=self.interaction)
        return prepare_planning_handoff(
            self.fx.delivery,
            self.interaction,
            expected_delivery_manifest_sha256=self.fx.manifest["manifest_sha256"],
            expected_interaction_file_sha256=sha(
                (self.interaction / "interaction.json").read_bytes()
            ),
            output_dir=self.package,
        )

    def inspect(self, digest, package=None):
        return inspect_planning_handoff(
            package or self.package, self.fx.delivery, expected_manifest_sha256=digest
        )

    def rehash(self, package):
        path = package / "planning_manifest.json"
        manifest = json.loads(path.read_bytes())
        for row in manifest["files"]:
            data = (package / row["path"]).read_bytes()
            row.update(sha256=sha(data), size=len(data))
        manifest["files"].sort(key=lambda row: row["path"])
        manifest["manifest_sha256"] = canonical_hash(
            {k: v for k, v in manifest.items() if k != "manifest_sha256"}
        )
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest["manifest_sha256"]

    def copy_package(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        package = Path(temp.name).resolve() / "private-planning-copy"
        shutil.copytree(self.package, package)
        return package

    def test_record_is_versioned_honest_and_never_authorizes(self):
        result = self.fx.record(self.message, output=self.interaction)
        record = result["record"]
        self.assertFalse(result["reuse"])
        self.assertEqual(record["schema_version"], "1.2.0")
        self.assertEqual(record["kind"], "Stage2HumanInteraction")
        self.assertEqual(
            record["input_origin"],
            operator_origin(read_operator_message(self.message.read_bytes())),
        )
        self.assertEqual(record["authority_boundary"], OPERATOR_BOUNDARY)
        self.assertIn("no native session journal was checked", OPERATOR_BOUNDARY)
        self.assertIs(record["identity_authenticated"], False)
        self.assertIs(record["execution_authorized"], False)
        self.assertIs(record["handoff"]["execution_authorized"], False)
        self.assertEqual(record["message_sha256"], sha(self.message.read_bytes()))
        self.assertEqual(
            record["record_sha256"],
            canonical_hash({k: v for k, v in record.items() if k != "record_sha256"}),
        )
        self.assertEqual(
            sorted(p.name for p in self.interaction.iterdir()),
            ["delivery_manifest.json", "interaction.json", OPERATOR_MESSAGE_FILE],
        )
        self.assertEqual(
            (self.interaction / OPERATOR_MESSAGE_FILE).read_bytes(),
            self.message.read_bytes(),
        )
        request = inspect_workflow(self.fx.f.workflow)["actions"]["operator-choice"][
            "request"
        ]
        self.assertEqual(
            request["settings"],
            {
                "contract": "stage2-human-interaction",
                "version": "1.2.0",
                "input_origin": "operator-user-message",
            },
        )
        self.assertEqual(request["inputs"]["input_origin"], record["input_origin"])

    def test_same_bytes_reuse_and_different_bytes_conflict(self):
        first = self.fx.record(self.message, output=self.interaction)
        before = len(inspect_workflow(self.fx.f.workflow)["events"])
        again = self.fx.record(self.message, output=self.fx.f.root / "unused")
        self.assertTrue(again["reuse"])
        self.assertEqual(again["record"], first["record"])
        self.assertEqual(len(inspect_workflow(self.fx.f.workflow)["events"]), before)
        changed = self.fx.message()
        changed["capture"]["captured_at"] = "2026-11-30T00:00:01+00:00"
        with self.assertRaisesRegex(Stage2Error, "input-conflict"):
            self.fx.record(self.fx.write(changed), output=self.fx.f.root / "unused2")
        self.assertEqual(len(inspect_workflow(self.fx.f.workflow)["events"]), before)

    def test_planning_roundtrip_and_stage3_intake_preserve_origin(self):
        from stage3_plan.intake import admit_intake

        prepared = self.prepare()
        pin = prepared["manifest"]["manifest_sha256"]
        self.assertEqual(prepared["manifest"]["schema_version"], "1.2.0")
        handoff = self.inspect(pin)["handoff"]
        self.assertEqual(handoff["schema_version"], "1.2.0")
        self.assertEqual(handoff["input_origin"]["kind"], "operator-user-message")
        self.assertEqual(
            handoff["input_origin"]["message_authenticity"],
            "operator-attested-not-verified",
        )
        self.assertEqual(
            handoff["operator_message_sha256"], sha(self.message.read_bytes())
        )
        self.assertNotIn("native_user_message_sha256", handoff)
        self.assertNotIn("user_submission_sha256", handoff)
        self.assertIs(handoff["execution_authorized"], False)
        self.assertEqual(
            sorted(p.name for p in self.package.iterdir()),
            sorted(
                [
                    "delivery_manifest.json",
                    "interaction.json",
                    OPERATOR_MESSAGE_FILE,
                    "planning_handoff.json",
                    "planning_manifest.json",
                ]
            ),
        )
        admitted = admit_intake(
            self.package, self.fx.delivery, expected_manifest_sha256=pin
        )
        self.assertEqual(admitted["input_origin"], handoff["input_origin"])
        self.assertIs(admitted["execution_authorized"], False)

    def test_rehashed_origin_tamper_is_rejected_by_inspection(self):
        self.prepare()
        package = self.copy_package()
        path = package / "interaction.json"
        record = json.loads(path.read_bytes())
        record["input_origin"]["agent_kind"] = "gemini-cli"
        record["record_sha256"] = canonical_hash(
            {k: v for k, v in record.items() if k != "record_sha256"}
        )
        path.write_bytes(json.dumps(record, sort_keys=True).encode("utf-8"))
        handoff_path = package / "planning_handoff.json"
        handoff = json.loads(handoff_path.read_bytes())
        handoff["input_origin"]["agent_kind"] = "gemini-cli"
        handoff["interaction_file_sha256"] = sha(path.read_bytes())
        handoff_path.write_bytes(json.dumps(handoff).encode("utf-8"))
        with self.assertRaisesRegex(Stage2Error, "reconstruction-mismatch"):
            self.inspect(self.rehash(package), package)

    def test_relabelled_version_is_rejected_by_inspection(self):
        self.prepare()
        for version in ("1.0.0", "1.1.0"):
            with self.subTest(version=version):
                package = self.copy_package()
                path = package / "interaction.json"
                record = json.loads(path.read_bytes())
                record["schema_version"] = version
                record["record_sha256"] = canonical_hash(
                    {k: v for k, v in record.items() if k != "record_sha256"}
                )
                path.write_bytes(json.dumps(record, sort_keys=True).encode("utf-8"))
                reason = {
                    "1.0.0": "unsupported-native-user-message",
                    "1.1.0": "projecthost-submission-shape",
                }[version]
                with self.assertRaisesRegex(Stage2Error, reason):
                    self.inspect(self.rehash(package), package)
                manifest_path = package / "planning_manifest.json"
                manifest = json.loads(manifest_path.read_bytes())
                manifest["schema_version"] = version
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(Stage2Error, "planning-package-file-set"):
                    self.inspect(self.rehash(package), package)

    def test_relabelled_interaction_cannot_be_prepared(self):
        self.fx.record(self.message, output=self.interaction)
        path = self.interaction / "interaction.json"
        record = json.loads(path.read_bytes())
        record["schema_version"] = "1.0.0"
        path.write_bytes(json.dumps(record, sort_keys=True).encode("utf-8"))
        with self.assertRaisesRegex(Stage2Error, "planning-interaction-inventory"):
            prepare_planning_handoff(
                self.fx.delivery,
                self.interaction,
                expected_delivery_manifest_sha256=self.fx.manifest["manifest_sha256"],
                expected_interaction_file_sha256=sha(path.read_bytes()),
                output_dir=self.package,
            )

    def test_replaced_message_file_is_rejected_by_inspection(self):
        self.prepare()
        package = self.copy_package()
        changed = self.fx.message()
        changed["capture"]["captured_at"] = "2026-11-30T00:00:02+00:00"
        (package / OPERATOR_MESSAGE_FILE).write_bytes(encode(changed))
        with self.assertRaisesRegex(Stage2Error, "reconstruction-mismatch"):
            self.inspect(self.rehash(package), package)

    def test_reinspection_rechecks_operator_file_decision(self):
        # Everything else stays self-consistent: the record, its hash, the
        # projected handoff and the outer manifest all carry the edited
        # decision; only the retained operator file still holds the original.
        self.prepare()
        package = self.copy_package()
        path = package / "interaction.json"
        record = json.loads(path.read_bytes())
        record["decision"]["rationale"] = "A rationale the user never relayed."
        record["record_sha256"] = canonical_hash(
            {k: v for k, v in record.items() if k != "record_sha256"}
        )
        path.write_bytes(json.dumps(record, sort_keys=True).encode("utf-8"))
        handoff_path = package / "planning_handoff.json"
        handoff = json.loads(handoff_path.read_bytes())
        handoff["decision"] = record["decision"]
        handoff["interaction_file_sha256"] = sha(path.read_bytes())
        handoff_path.write_bytes(json.dumps(handoff).encode("utf-8"))
        with self.assertRaisesRegex(Stage2Error, "operator-message-decision-mismatch"):
            self.inspect(self.rehash(package), package)

    def test_reinspection_rechecks_report_binding_and_message_index(self):
        self.prepare()
        package = self.copy_package()
        other = self.fx.message()
        other["report"]["delivery_manifest_sha256"] = "f" * 64
        (package / OPERATOR_MESSAGE_FILE).write_bytes(encode(other))
        with self.assertRaisesRegex(Stage2Error, "operator-message-binding-mismatch"):
            self.inspect(self.rehash(package), package)
        package = self.copy_package()
        path = package / "interaction.json"
        record = json.loads(path.read_bytes())
        record["message_index"] = 1
        record["record_sha256"] = canonical_hash(
            {k: v for k, v in record.items() if k != "record_sha256"}
        )
        path.write_bytes(json.dumps(record, sort_keys=True).encode("utf-8"))
        with self.assertRaisesRegex(Stage2Error, "operator-message-index"):
            self.inspect(self.rehash(package), package)

    def test_direction_intent_chain_still_requires_projecthost_origin(self):
        from stage3_plan.contracts import Stage3Error, digest
        from stage3_plan.direction_intent import _validate_intent

        intent = {
            "kind": "Stage2DirectionPlanningIntent",
            "schema_version": "1.0.0",
            "mode": "direction-advice",
            "key": "synthetic-key",
            "project_ref": "synthetic-project",
            "project_id": "synthetic-project-id",
            "input_version": 1,
            "brief_sha256": "b" * 64,
            "base_revision": 0,
            "request_sha256": "c" * 64,
            "submission_sha256": "d" * 64,
            "received_at": "2026-11-30T00:00:00Z",
            "principal": "synthetic-principal",
            "delivery_manifest_sha256": "e" * 64,
            "workflow_manifest_sha256": "f" * 64,
            "workflow_head_sha256": "1" * 64,
            "snapshot_sha256": "2" * 64,
            "preferred_directions": [
                {"candidate_id": "candidate-1", "candidate_version": 1}
            ],
            "user_input": QUOTE,
            "conditions": [],
            "unresolved": [],
            "advisory_manifest_sha256": "3" * 64,
            "selected_options": [],
            "human_selection": "pending",
            "input_origin": "projecthost-ui-submission",
            "identity_authenticated": False,
            "execution_authorized": False,
        }
        self.assertEqual(_validate_intent(intent, digest(intent)), [("candidate-1", 1)])
        intent["input_origin"] = "operator-user-message"
        with self.assertRaisesRegex(Stage3Error, "non-authorizing preference"):
            _validate_intent(intent, digest(intent))


class OperatorCliTests(unittest.TestCase):
    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = main(list(args))
            except SystemExit as error:
                code = error.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_help_lists_new_options(self):
        code, output, _ = self.invoke("human-record", "--help")
        self.assertEqual(code, 0)
        self.assertIn("--input-origin", output)
        self.assertIn("--expected-message-sha256", output)
        self.assertIn("operator-user-message", output)

    def base(self, fx, path, action_id):
        decision = fx.f.root / f"{action_id}-decision.json"
        decision.write_text(json.dumps(fx.decision), encoding="utf-8")
        return [
            "human-record",
            "--run",
            str(fx.f.workflow),
            "--delivery",
            str(fx.delivery),
            "--manifest-sha256",
            fx.manifest["manifest_sha256"],
            "--decision",
            str(decision),
            "--message-log",
            str(path),
            "--action-id",
            action_id,
            "--output",
            str(fx.f.root / action_id),
            "--expected-head",
            inspect_workflow(fx.f.workflow)["head_sha256"],
            "--message-index",
            "0",
        ]

    def test_cli_records_operator_message_and_rejects_server_only_origin(self):
        fx = OperatorFixture(self.addCleanup)
        path = fx.write(fx.message())
        digest = sha(path.read_bytes())
        head = inspect_workflow(fx.f.workflow)["head_sha256"]
        code, output, error = self.invoke(
            *self.base(fx, path, "cli-ui"),
            "--input-origin",
            "projecthost-ui-submission",
            "--expected-message-sha256",
            digest,
        )
        self.assertEqual((code, output), (2, ""))
        self.assertIn("invalid choice", error)
        code, output, error = self.invoke(
            *self.base(fx, path, "cli-missing"),
            "--input-origin",
            "operator-user-message",
        )
        self.assertEqual((code, output), (2, ""))
        self.assertIn("operator-message-receipt-required", error)
        code, output, error = self.invoke(
            *self.base(fx, path, "cli-native-hash"),
            "--expected-message-sha256",
            digest,
        )
        self.assertEqual((code, output), (2, ""))
        self.assertIn("requires-operator-user-message", error)
        self.assertEqual(inspect_workflow(fx.f.workflow)["head_sha256"], head)
        code, output, error = self.invoke(
            *self.base(fx, path, "cli-operator"),
            "--input-origin",
            "operator-user-message",
            "--expected-message-sha256",
            digest,
        )
        self.assertEqual((code, error), (0, ""))
        result = json.loads(output)
        self.assertFalse(result["reuse"])
        self.assertEqual(result["record"]["schema_version"], "1.2.0")
        self.assertTrue((fx.f.root / "cli-operator" / OPERATOR_MESSAGE_FILE).is_file())


def _normalized_sha(data):
    """Label run-dependent hashes and times by first occurrence, keep all else."""
    seen = {}

    def label(match):
        return seen.setdefault(match.group(0), b"<H%d>" % len(seen))

    data = re.sub(rb"[0-9a-f]{64}", label, data)
    data = re.sub(
        rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)", b"<T>", data
    )
    return sha(data)


def _canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


# Generated on origin/main 99b34a64 (before operator-user-message existed; the
# values are unchanged on d7d47bd0, the base this change was rebased onto) from
# the same fixtures. Workflow events carry timestamps, so hashes and times are
# replaced by first-occurrence labels; key order, text, versions, file names and
# the equality pattern of hashes remain byte-exact.
LEGACY_GOLDEN = {
    "native": {
        "handoff_bytes": "bfee726339c1d6e97d250e74454d13aaa0d1c6f1293c7059043e328c72f545e5",
        "inputs": "75fdf04f85727cb34fa951639eb99ce07acedce1316a9733bd1870344a84c2f6",
        "interaction_bytes": "6acb41dfdf1bebc1a1b3d24e47f74c5627342acc85d857f50c32f80135606a78",
        "interaction_files": [
            "delivery_manifest.json",
            "interaction.json",
            "native-user-message.jsonl",
        ],
        "manifest_bytes": "765021aaef4ef13dfd939d6288d00f122fa7dfa9b6886e972cb7e81ec6b54452",
        "package_files": [
            "delivery_manifest.json",
            "interaction.json",
            "native-user-message.jsonl",
            "planning_handoff.json",
            "planning_manifest.json",
        ],
        "settings": "4c9abd109539175643f2010d2d374fd25427ebc4c1203cc88e7dfea41d50f553",
    },
    "projecthost": {
        "handoff_bytes": "64788238748233ad225f0a2cfd2b6e821e5dfc2c8471c0319d5564865746dc37",
        "inputs": "b967169e10f3488add2187b9bd5a38d7d6c4f3724c4a15df1356ab278d14721c",
        "interaction_bytes": "0b430886ac5ea528e5cd31c6789e3bcab3a9d4a977db408bfd386057d11a2b9e",
        "interaction_files": [
            "delivery_manifest.json",
            "interaction.json",
            "projecthost-user-submission.json",
        ],
        "manifest_bytes": "9ce9b6aba9f1ed44f64483fd0e928679670e4bdb57397bec230cba2292e380fe",
        "package_files": [
            "delivery_manifest.json",
            "interaction.json",
            "planning_handoff.json",
            "planning_manifest.json",
            "projecthost-user-submission.json",
        ],
        "settings": "2c916661a16faabe3d7b210f30d81b13e3d9d24461cbdf86d7833d478c375b3f",
    },
}


class LegacyGoldenBytesTests(unittest.TestCase):
    def capture(self, workflow, action_id, interaction, delivery, manifest, output):
        request = inspect_workflow(workflow)["actions"][action_id]["request"]
        prepare_planning_handoff(
            delivery,
            interaction,
            expected_delivery_manifest_sha256=manifest,
            expected_interaction_file_sha256=sha(
                (interaction / "interaction.json").read_bytes()
            ),
            output_dir=output,
        )
        return {
            "interaction_bytes": _normalized_sha(
                (interaction / "interaction.json").read_bytes()
            ),
            "interaction_files": sorted(p.name for p in interaction.iterdir()),
            "inputs": _normalized_sha(_canonical(request["inputs"])),
            "settings": canonical_hash(request["settings"]),
            "handoff_bytes": _normalized_sha(
                (output / "planning_handoff.json").read_bytes()
            ),
            "manifest_bytes": _normalized_sha(
                (output / "planning_manifest.json").read_bytes()
            ),
            "package_files": sorted(p.name for p in output.iterdir()),
        }

    def test_native_codex_record_and_handoff_bytes_are_unchanged(self):
        import test_stage2_interaction as native

        case = native.Stage2InteractionTests(
            "test_selected_version_and_native_text_bound_without_execution_grant"
        )
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.invoke()
        root = case.fixture.root
        actual = self.capture(
            case.fixture.workflow,
            "choose-1",
            root / "choose-1",
            case.delivery,
            case.manifest["manifest_sha256"],
            root / "plan-out",
        )
        self.assertEqual(actual, LEGACY_GOLDEN["native"])

    def test_projecthost_record_and_handoff_bytes_are_unchanged(self):
        import test_stage2_ui_submission as ui

        case = ui.UISubmissionTests(
            "test_ui_roundtrip_is_honest_versioned_and_execution_false"
        )
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.record()
        actual = self.capture(
            case.f.workflow,
            "ui-choice",
            case.interaction,
            case.delivery,
            case.manifest["manifest_sha256"],
            case.package,
        )
        self.assertEqual(actual, LEGACY_GOLDEN["projecthost"])


if __name__ == "__main__":
    unittest.main()
