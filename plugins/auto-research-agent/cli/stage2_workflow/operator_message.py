"""Operator-attested user text from any agent host; never a native journal line.

The operating agent writes the user's words into a closed JSON file and supplies
that file's sha256 separately. The Harness checks file bytes, structure, the
external hash and the report binding. It does not and cannot establish that the
words came from the user, that a person typed them, or what they mean.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re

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
    {"kind", "schema_version", "agent", "capture", "user_text", "decision", "report"}
)
STAGE3_DECISIONS = frozenset({"confirm", "revise", "defer"})
AGENT_FIELDS = frozenset({"kind", "version"})
CAPTURE_FIELDS = frozenset({"method", "captured_at"})
# Codex operators retain the native session journal instead (native-codex).
AGENT_KINDS = frozenset(
    {"claude-code", "gemini-cli", "cursor", "generic-cli", "generic-http", "other"}
)
CAPTURE_METHODS = frozenset({"operator-transcribed", "host-hook"})
# host-hook stays a reserved name; no hook ships yet, so a file claiming it is
# still operator-written and is rejected rather than ranked above transcription.
SUPPORTED_CAPTURE_METHODS = frozenset({"operator-transcribed"})
MAX_FILE_BYTES = 262144
MAX_USER_TEXT_CHARS = 65536
MAX_LABEL_CHARS = 128
MAX_TIMESTAMP_CHARS = 64
HEX = frozenset("0123456789abcdef")
SHA256 = re.compile(r"[0-9a-f]{64}")
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})"
)
MAX_FUTURE = timedelta(minutes=10)
# Display-spoofing characters: bidirectional controls and Unicode line breaks.
INVISIBLE = frozenset(
    "\u061c\u200e\u200f\u2028\u2029"
    + "".join(chr(c) for c in range(0x202A, 0x202F))
    + "".join(chr(c) for c in range(0x2066, 0x206A))
)
TEXT_WHITESPACE = frozenset("\t\n\r")


def _visible(c, allowed=frozenset()):
    code = ord(c)
    return c in allowed or not (code < 32 or 127 <= code <= 159 or c in INVISIBLE)


def _require(condition, reason):
    if not condition:
        raise Stage2Error(reason)


def _label(value, limit):
    return (
        type(value) is str
        and 0 < len(value) <= limit
        and value == value.strip()
        and all(_visible(c) for c in value)
    )


def _hash(value):
    return type(value) is str and len(value) == 64 and all(c in HEX for c in value)


def read_operator_file(path):
    """Read a bounded regular file without following a final symbolic link."""
    path = Path(path)
    _require(
        not path.is_symlink() and path.is_file(), "operator-message-file-not-regular"
    )
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    _require(0 < len(raw) <= MAX_FILE_BYTES, "operator-message-size")
    return raw


def check_receipt(raw, expected_message_sha256):
    """Explain a wrong external hash; uppercase or other formats never match."""
    _require(
        isinstance(expected_message_sha256, str)
        and SHA256.fullmatch(expected_message_sha256) is not None,
        "operator-message-receipt-format: expected 64 lowercase hexadecimal "
        "characters (a Windows Get-FileHash value must be lowercased)",
    )
    _require(
        hashlib.sha256(raw).hexdigest() == expected_message_sha256,
        "operator-message-receipt-mismatch: the file sha256 differs from "
        "--expected-message-sha256 (were the file bytes changed, e.g. a BOM?)",
    )


def _decode(raw):
    _require(isinstance(raw, bytes), "operator-message-bytes-required")
    _require(0 < len(raw) <= MAX_FILE_BYTES, "operator-message-size")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Stage2Error("operator-message-encoding") from error
    _require(not text.startswith("\ufeff"), "operator-message-encoding")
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


def _strict(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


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
    _require(
        capture["method"] in SUPPORTED_CAPTURE_METHODS,
        "operator-message-capture-method-not-yet-supported",
    )
    stamp = capture["captured_at"]
    _require(
        type(stamp) is str
        and len(stamp) <= MAX_TIMESTAMP_CHARS
        and TIMESTAMP.fullmatch(stamp) is not None,
        "operator-message-captured-at",
    )
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise Stage2Error("operator-message-captured-at") from error
    _require(
        parsed.utcoffset() is not None
        and parsed <= datetime.now(timezone.utc) + MAX_FUTURE,
        "operator-message-captured-at",
    )
    user_text = value["user_text"]
    _require(
        type(user_text) is str
        and bool(user_text.strip())
        and len(user_text) <= MAX_USER_TEXT_CHARS,
        "operator-message-user-text",
    )
    _require(
        all(_visible(c, TEXT_WHITESPACE) for c in user_text),
        "operator-message-user-text-control-character",
    )
    decision = value["decision"]
    if kind == STAGE2_KIND:
        _require(
            type(decision) is dict and decision.get("user_text") == user_text,
            "operator-message-decision",
        )
    else:
        _require(
            type(decision) is str and decision in STAGE3_DECISIONS,
            "operator-message-decision",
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
        for key, item in expected.items():
            # Type-strict comparison: JSON true must not stand in for 1.
            _require(
                _strict(value[key]) == _strict(item),
                "operator-message-decision-mismatch"
                if key == "decision"
                else "operator-message-binding-mismatch",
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
