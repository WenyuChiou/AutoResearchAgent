"""Provider totals are recorded facts read from saved evidence, never guesses."""

from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_retrieval_execution import runtime, synthetic_audit
from test_stage1_ledger import rewrite_for_tamper_test
from stage1_ledger.journal import LedgerError
from stage1_ledger.store import Ledger
from stage1_ledger.validation import validate_run
from stage1_retrieval.audit import read_audit
from stage1_retrieval.runner import execute
from stage1_retrieval.totals import OFFLINE_SOURCE, provider_total


def offline(count):
    return dict(status="reported", count=count, source=OFFLINE_SOURCE)


class ProviderTotalFactTests(unittest.TestCase):
    """Step 1: the fact is recorded and replay-checked; no gate decision."""

    def audit_files(self, mode, backend="openalex"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "audit"
            synthetic_audit(root, backend, mode, ["search"])
            return read_audit(root)["files"]

    def test_openalex_total_is_read_and_everything_else_is_explicit_unknown(self):
        self.assertEqual(
            provider_total(
                self.audit_files("total-truncated"),
                backend="openalex",
                operation="search",
            ),
            dict(status="reported", count=7, source="openalex:meta.count"),
        )
        self.assertEqual(
            provider_total(
                self.audit_files("rows"), backend="openalex", operation="search"
            ),
            dict(status="unknown", reason="provider-total-not-readable"),
        )
        self.assertEqual(
            provider_total(
                self.audit_files("total-truncated", "crossref"),
                backend="crossref",
                operation="search",
            )["status"],
            "unknown",
        )
        self.assertEqual(
            provider_total({}, backend="openalex", operation="references")["reason"],
            "operation-has-no-total-contract",
        )


class _FixedLedgerClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 9, 20, tzinfo=tz)


class ExecutedTotalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        clock = patch("stage1_ledger.journal.datetime", _FixedLedgerClock)
        clock.start()
        self.addCleanup(clock.stop)

    def test_executed_total_is_derived_replayed_and_tamper_evident(self):
        ledger = Ledger.create(
            self.root / "run",
            run_id="synthetic",
            objective="Synthetic query",
            research_hub_pin=runtime(self.root, "total-truncated"),
        )
        query = ledger.start("search", dict(query="synthetic query", limit=3))
        completion = ledger.event(
            execute(ledger.root, query, "openalex"), "ActionFinished"
        )
        self.assertEqual(
            completion["provider_total"],
            dict(status="reported", count=7, source="openalex:meta.count"),
        )
        self.assertEqual(completion["result_count"], 1)
        ledger.complete_query(query)
        self.assertTrue(validate_run(ledger.root)["valid"])

        def forge(rows):
            next(
                r["payload"] for r in rows if r["payload"]["kind"] == "ActionFinished"
            )["provider_total"]["count"] = 1

        rewrite_for_tamper_test(ledger, forge)
        report = validate_run(ledger.root)
        self.assertFalse(report["valid"])
        self.assertIn("provider-total-mismatch", " ".join(report["errors"]))

        def legacy(rows):
            next(
                r["payload"] for r in rows if r["payload"]["kind"] == "ActionFinished"
            ).pop("provider_total")

        # A ledger written before totals were recorded stays valid (unknown).
        rewrite_for_tamper_test(ledger, legacy)
        self.assertTrue(validate_run(ledger.root)["valid"])

    def test_executed_runs_cannot_assert_a_total(self):
        ledger = Ledger.create(
            self.root / "run",
            run_id="synthetic",
            objective="Synthetic query",
            research_hub_pin=runtime(self.root, "rows"),
        )
        query = ledger.start("search", dict(query="synthetic query", limit=3))
        attempt = ledger.start(
            "backend", {"variant": "base"}, backend="openalex", parent_id=query
        )
        raw = ledger.save_bytes(b"[]", producer=attempt)
        with self.assertRaisesRegex(LedgerError, "provider-total-is-derived"):
            ledger.finish(
                attempt,
                outcome="success_empty",
                http_status=200,
                exit_code=0,
                stdout=raw,
                stderr=raw,
                records=raw,
                provider_total=offline(0),
            )


if __name__ == "__main__":
    unittest.main()
