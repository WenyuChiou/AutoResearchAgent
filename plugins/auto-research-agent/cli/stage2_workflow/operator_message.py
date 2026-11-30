"""Operator-attested user text from any agent host; never a native journal line.

The operating agent writes the user's words into a closed JSON file and supplies
that file's sha256 separately. The Harness checks file bytes, structure, the
external hash and the report binding. It does not and cannot establish that the
words came from the user, that a person typed them, or what they mean.
"""

from datetime import datetime
import json

from stage2_check.contracts import decode_json
from stage2_common import Stage2Error

OPERATOR_ORIGIN = "operator-user-message"
OPERATOR_VERSION = "1.2.0"
OPERATOR_MESSAGE_FILE = "operator-user-message.json"
STAGE2_KIND = "Stage2OperatorUserMessage"
STAGE3_KIND = "Stage3OperatorUserMessage"
MESSAGE_SCHEMA_VERSION = "1.0.0"
# Each stage binds the words to a different reviewed object; a file written for
# one stage cannot satisfy the other because both kind and binding fields differ.
REPORT_FIELDS = {
    STAGE2_KIND: frozenset({"delivery_manifest_sha256", "workflow_head_sha256"}),
    STAGE3_KIND: frozenset({"plan_manifest_sha256", "review_sha256"}),
}
FIELDS = frozenset(
    {"kind", "schema_version", "agent", "capture", "user_text", "report"}
)
AGENT_FIELDS = frozenset({"kind", "version"})
CAPTURE_FIELDS = frozenset({"method", "captured_at"})
# Codex operators retain the native session journal instead (native-codex).
AGENT_KINDS = frozenset(
    {"claude-code", "gemini-cli", "cursor", "generic-cli", "generic-http", "other"}
)
CAPTURE_METHODS = frozenset({"operator-transcribed", "host-hook"})
MAX_FILE_BYTES = 262144
MAX_USER_TEXT_CHARS = 65536
MAX_LABEL_CHARS = 128
MAX_TIMESTAMP_CHARS = 64
HEX = frozenset("0123456789abcdef")


def _require(condition, reason):
    if not condition:
        raise Stage2Error(reason)


def _label(value, limit):
    return (
        type(value) is str
        and 0 < len(value) <= limit
        and value == value.strip()
        and all(ord(c) >= 32 and ord(c) != 127 for c in value)
    )


def _hash(value):
    return type(value) is str and len(value) == 64 and all(c in HEX for c in value)


def _decode(raw):
    _require(isinstance(raw, bytes), "operator-message-bytes-required")
    _require(0 < len(raw) <= MAX_FILE_BYTES, "operator-message-size")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Stage2Error("operator-message-encoding") from error
    _require(not text.startswith("﻿"), "operator-message-encoding")
    try:
        value = decode_json(text, "operator user message")
    except RecursionError as error:
        raise Stage2Error("operator-message-depth") from error
    except Stage2Error as error:
        reason = str(error)
        if reason.startswith("duplicate-json-key"):
            raise Stage2Error("operator-message-duplicate-key") from error
        raise Stage2Error("operator-message-json-invalid") from error
    try:
        # Escaped lone surrogates decode but cannot be retained as UTF-8 text.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as error:
        raise Stage2Error("operator-message-encoding") from error
    except RecursionError as error:
        raise Stage2Error("operator-message-depth") from error
    return value


def read_operator_message(raw, *, kind=STAGE2_KIND, expected=None):
    """Strictly parse retained operator bytes; parsing grants no authority."""
    _require(kind in REPORT_FIELDS, "operator-message-kind")
    value = _decode(raw)
    _require(type(value) is dict and set(value) == FIELDS, "operator-message-shape")
    _require(
        value["kind"] == kind and value["schema_version"] == MESSAGE_SCHEMA_VERSION,
        "operator-message-kind",
    )
    agent = value["agent"]
    _require(
        type(agent) is dict and set(agent) == AGENT_FIELDS,
        "operator-message-agent-shape",
    )
    _require(agent["kind"] != "codex", "operator-message-codex-uses-native-journal")
    _require(
        type(agent["kind"]) is str and agent["kind"] in AGENT_KINDS,
        "operator-message-agent-kind",
    )
    _require(
        _label(agent["version"], MAX_LABEL_CHARS), "operator-message-agent-version"
    )
    capture = value["capture"]
    _require(
        type(capture) is dict and set(capture) == CAPTURE_FIELDS,
        "operator-message-capture-shape",
    )
    _require(
        type(capture["method"]) is str and capture["method"] in CAPTURE_METHODS,
        "operator-message-capture-method",
    )
    stamp = capture["captured_at"]
    _require(_label(stamp, MAX_TIMESTAMP_CHARS), "operator-message-captured-at")
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise Stage2Error("operator-message-captured-at") from error
    _require(parsed.utcoffset() is not None, "operator-message-captured-at")
    user_text = value["user_text"]
    _require(
        type(user_text) is str
        and bool(user_text.strip())
        and len(user_text) <= MAX_USER_TEXT_CHARS,
        "operator-message-user-text",
    )
    report = value["report"]
    _require(
        type(report) is dict and set(report) == REPORT_FIELDS[kind],
        "operator-message-report-shape",
    )
    _require(
        all(_hash(item) for item in report.values()), "operator-message-report-hash"
    )
    if expected is not None:
        _require(
            type(expected) is dict and set(expected).issubset(FIELDS),
            "operator-message-binding-unsupported",
        )
        _require(
            all(value[key] == item for key, item in expected.items()),
            "operator-message-binding-mismatch",
        )
    return value


def operator_origin(value):
    """Record what was checked about the source, and what was not."""
    return {
        "kind": OPERATOR_ORIGIN,
        "agent_kind": value["agent"]["kind"],
        "agent_version": value["agent"]["version"],
        "capture_method": value["capture"]["method"],
        "captured_at": value["capture"]["captured_at"],
        "human_identity": "not-established",
        "message_authenticity": "operator-attested-not-verified",
    }
