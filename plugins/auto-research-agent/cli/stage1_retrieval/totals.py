"""Read a provider-reported total hit count from saved HTTP evidence.

The total is an observation copied from the provider response, never an
inference. Any ambiguity is recorded as an explicit ``unknown``; an unknown
total is never treated as zero and never establishes exhaustiveness.
"""

import json

from stage1_ledger.journal import LedgerError
from .audit import descendants, read_audit, require

OFFLINE_SOURCE = "caller-asserted-offline"
OPENALEX_SOURCE = "openalex:meta.count"


def unknown(reason):
    return dict(status="unknown", reason=reason)


def reported(count, source):
    return dict(status="reported", count=count, source=source)


def provider_total(files, *, backend, operation):
    """Return the provider total for one saved backend invocation."""
    if operation != "search":
        return unknown("operation-has-no-total-contract")
    if backend != "openalex":
        return unknown("backend-total-not-read")
    try:
        audit = read_audit(saved=files)
        searches = [
            e for e in audit["finishes"].values() if e["operation"] == "backend-search"
        ]
        require(len(searches) == 1, "one-backend-search")
        require(searches[0]["outcome"] in {"success", "success_empty"}, "search-ok")
        responses = [
            e
            for e in descendants(audit, searches[0]["attempt_id"])
            if e["operation"] == "http" and e["outcome"] == "success"
        ]
        # A single successful page is the only shape the OpenAlex search uses.
        require(len(responses) == 1, "one-successful-http-response")
        bodies = [r for r in responses[0]["artifacts"] if r["path"].endswith(".bin")]
        require(len(bodies) == 1, "one-response-body")
        body = json.loads(audit["files"][bodies[0]["path"]].decode("utf-8"))
        count = body["meta"]["count"]
        require(type(count) is int and count >= 0, "count-type")
        require(isinstance(body.get("results"), list), "results-array")
        return reported(count, OPENALEX_SOURCE)
    except (LedgerError, KeyError, TypeError, ValueError, UnicodeError):
        return unknown("provider-total-not-readable")


def execution_total(attempt, receipt, read_ref):
    """Derive the total from an already validated execution receipt."""
    files = {name: read_ref(ref) for name, ref in receipt["audit_files"].items()}
    return provider_total(
        files, backend=attempt["backend"], operation=attempt["arguments"]["operation"]
    )


def check_offline_total(value):
    if value not in (unknown(OFFLINE_SOURCE),) and not (
        type(value) is dict
        and set(value) == {"status", "count", "source"}
        and value["status"] == "reported"
        and value["source"] == OFFLINE_SOURCE
        and type(value["count"]) is int
        and value["count"] >= 0
    ):
        raise LedgerError("offline-provider-total-invalid")
