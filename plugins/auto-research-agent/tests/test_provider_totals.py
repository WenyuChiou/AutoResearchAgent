"""Provider totals are recorded facts read from saved evidence, never guesses."""

from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_retrieval_execution import runtime, synthetic_audit
from test_stage1_ledger import SYNTHETIC, rewrite_for_tamper_test
from stage1_ledger.journal import canonical
from stage1_ledger.store import Ledger
from stage1_ledger.validation import validate_run
from stage1_retrieval.audit import read_audit
from stage1_retrieval.runner import execute
from stage1_retrieval.totals import provider_total


class ProviderTotalFactTests(unittest.TestCase):
    """The fact is recorded and replay-checked; no gate decision here."""

    def total(self, mode, backend="openalex", operation="search"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "audit"
            synthetic_audit(root, backend, mode, ["search"])
            return provider_total(
                read_audit(root)["files"], backend=backend, operation=operation
            )

    def test_openalex_total_is_read_and_everything_else_is_explicit_unknown(self):
        self.assertEqual(
            self.total("total-truncated"),
            dict(status="reported", count=7, source="openalex:meta.count"),
        )
        self.assertEqual(
            self.total("rows"),
            dict(status="unknown", reason="provider-total-not-readable"),
        )
        self.assertEqual(self.total("total-truncated", "crossref")["status"], "unknown")
        self.assertEqual(
            provider_total({}, backend="openalex", operation="references")["reason"],
            "operation-has-no-total-contract",
        )

    def test_inconsistent_or_sampled_total_is_unknown_not_complete(self):
        # meta.count=0 with one returned row is a data anomaly, never "complete".
        self.assertEqual(
            self.total("total-inconsistent"),
            dict(status="unknown", reason="provider-total-inconsistent"),
        )
        self.assertEqual(
            self.total("total-sampled"),
            dict(status="unknown", reason="provider-request-not-plain-search"),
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

    def test_offline_ledger_cannot_state_a_total(self):
        ledger = Ledger.create(
            self.root / "offline",
            run_id="synthetic",
            objective="Synthetic query",
            clock=lambda: "2026-09-20T00:00:00Z",
        )
        query = ledger.start("search", dict(query="synthetic query", limit=3))
        attempt = ledger.start(
            "backend", {"variant": "base"}, backend="openalex", parent_id=query
        )
        raw = ledger.save_bytes(canonical([SYNTHETIC]), producer=attempt)
        with self.assertRaises(TypeError):
            ledger.finish(
                attempt,
                outcome="success_nonempty",
                http_status=200,
                exit_code=0,
                stdout=raw,
                stderr=raw,
                records=raw,
                provider_total=dict(status="reported", count=1, source="x"),
            )
        ledger.finish(
            attempt,
            outcome="success_nonempty",
            http_status=200,
            exit_code=0,
            stdout=raw,
            stderr=raw,
            records=raw,
        )
        self.assertTrue(validate_run(ledger.root)["valid"])

        def assert_total(rows):
            next(
                r["payload"] for r in rows if r["payload"]["kind"] == "ActionFinished"
            )["provider_total"] = dict(
                status="reported", count=1, source="openalex:meta.count"
            )

        rewrite_for_tamper_test(ledger, assert_total)
        report = validate_run(ledger.root)
        self.assertFalse(report["valid"])
        self.assertIn("provider-total-without-execution", " ".join(report["errors"]))


if __name__ == "__main__":
    unittest.main()
