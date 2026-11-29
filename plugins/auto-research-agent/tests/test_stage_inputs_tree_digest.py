"""Streaming ledger fingerprints equal the bounded snapshot digest, byte-free."""

import atlas_test_paths  # noqa: F401 -- standalone discovery needs the local CLI.

import io
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from research_workspace_native import planned_query_contract as contract
from research_workspace_native import stage_inputs as mod
from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import DeliverableError
from stage1_retrieval import verification_clock


class TreeDigestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "ledger"
        self.root.mkdir()

    def snapshot_digest(self):
        return mod.source_digest(
            mod.snapshot_inputs({1: {"ledger_root": str(self.root)}, 2: None})
        )

    def populate(self):
        (self.root / "raw").mkdir()
        (self.root / "captures/a/audit").mkdir(parents=True)
        (self.root / "run_manifest.json").write_bytes(b'{"run": 1}')
        (self.root / "empty.jsonl").touch()
        (self.root / "raw/blob.bin").write_bytes(bytes(range(256)) * 9000 + b"end")
        (self.root / "captures/a/audit/stdout.bin").write_bytes(b"line\n" * 300)

    def test_digest_equals_snapshot_digest_with_empty_nested_and_multi_chunk(self):
        self.populate()
        expected = self.snapshot_digest()
        with patch.object(mod, "TREE_CHUNK_BYTES", 4096):
            self.assertEqual(mod.tree_digest(self.root), expected)
        self.assertEqual(mod.tree_digest(str(self.root)), expected)
        self.assertEqual(contract.tree_sha(self.root), expected)

    def test_empty_directory_and_content_change_track_snapshot_digest(self):
        self.assertEqual(mod.tree_digest(self.root), self.snapshot_digest())
        self.populate()
        before = mod.tree_digest(self.root)
        (self.root / "raw/blob.bin").write_bytes(b"changed")
        after = mod.tree_digest(self.root)
        self.assertNotEqual(after, before)
        self.assertEqual(after, self.snapshot_digest())

    def test_total_above_old_snapshot_bound_is_hashed_within_new_bound(self):
        self.populate()
        total = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        files = sum(1 for p in self.root.rglob("*") if p.is_file())
        expected = self.snapshot_digest()
        with patch.object(mod, "MAX_BYTES", total - 1):
            with self.assertRaisesRegex(SessionApiError, "input-file-bound"):
                self.snapshot_digest()
            self.assertEqual(mod.tree_digest(self.root), expected)
        with patch.object(mod, "MAX_FILES", files - 1):
            with self.assertRaisesRegex(SessionApiError, "input-snapshot-bound"):
                self.snapshot_digest()
            self.assertEqual(mod.tree_digest(self.root), expected)

    def test_new_byte_file_and_entry_bounds_still_refuse(self):
        self.populate()
        total = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        with patch.object(mod, "TREE_MAX_BYTES", total):
            mod.tree_digest(self.root)
        with patch.object(mod, "TREE_MAX_BYTES", total - 1):
            with self.assertRaisesRegex(SessionApiError, "input-file-bound"):
                mod.tree_digest(self.root)
        with patch.object(mod, "TREE_MAX_FILES", 3):
            with self.assertRaisesRegex(SessionApiError, "input-snapshot-bound"):
                mod.tree_digest(self.root)
        directories = self.root.parent / "directories"
        for index in range(5):
            (directories / f"d{index}").mkdir(parents=True)
        with patch.object(mod, "TREE_MAX_FILES", 1):
            with self.assertRaisesRegex(SessionApiError, "input-entry-bound"):
                mod.tree_digest(directories)

    def test_usage_totals_and_one_query_reserve_boundary(self):
        self.populate()
        files = [p for p in self.root.rglob("*") if p.is_file()]
        usage = mod.tree_usage(self.root)
        self.assertEqual(
            usage,
            dict(
                sha256=self.snapshot_digest(),
                bytes=sum(p.stat().st_size for p in files),
                files=len(files),
                entries=len(list(self.root.rglob("*"))),
            ),
        )
        room = usage["bytes"] + mod.QUERY_LEDGER_RESERVE_BYTES
        with patch.object(mod, "TREE_MAX_BYTES", room):
            self.assertTrue(mod.query_ledger_has_room(usage))
        with patch.object(mod, "TREE_MAX_BYTES", room - 1):
            self.assertFalse(mod.query_ledger_has_room(usage))
        room = usage["files"] + mod.QUERY_LEDGER_RESERVE_FILES
        with patch.object(mod, "TREE_MAX_FILES", room):
            self.assertTrue(mod.query_ledger_has_room(usage))
        with patch.object(mod, "TREE_MAX_FILES", room - 1):
            self.assertFalse(mod.query_ledger_has_room(usage))

    def slow_open(self, delay):
        original = Path.open

        class Slow(io.BytesIO):
            def read(self, count=-1):
                time.sleep(delay)
                return super().read(count)

        def opened(value, *args, **kwargs):
            if value.is_relative_to(self.root):
                with original(value, "rb") as stream:
                    return Slow(stream.read())
            return original(value, *args, **kwargs)

        return patch.object(Path, "open", autospec=True, side_effect=opened)

    def test_large_walk_is_one_metered_pass_and_moves_business_clock(self):
        self.populate()
        usage = mod.tree_usage(self.root)
        meter = verification_clock.Meter()
        with (
            patch.object(mod, "VERIFY_MIN_METERED_BYTES", 0),
            verification_clock.metering(meter),
            self.slow_open(0.02),
        ):
            self.assertEqual(mod.tree_digest(self.root), usage["sha256"])
            excluded = verification_clock.excluded()
        snapshot = meter.snapshot()
        self.assertEqual(snapshot["passes"], 1)
        self.assertEqual(
            snapshot["files"], mod.verification_units(usage["files"], usage["bytes"])
        )
        self.assertGreaterEqual(excluded, 0.02 * usage["files"])

    def test_small_unmetered_and_meterless_walks_do_not_mark_passes(self):
        self.populate()
        expected = self.snapshot_digest()
        meter = verification_clock.Meter()
        with verification_clock.metering(meter):
            self.assertEqual(mod.tree_digest(self.root), expected)  # Below 8 MiB.
            with patch.object(mod, "VERIFY_MIN_METERED_BYTES", 0):
                self.assertEqual(mod.tree_digest(self.root, metered=False), expected)
        self.assertEqual(meter.snapshot()["passes"], 0)
        with patch.object(mod, "VERIFY_MIN_METERED_BYTES", 0):
            self.assertEqual(mod.tree_digest(self.root), expected)  # No meter.

    def test_budget_overrun_raises_only_under_enforcing_meter(self):
        self.populate()
        expected = self.snapshot_digest()
        tight = dict(base_seconds=0, pass_seconds=0, per_file_seconds=0)
        with (
            patch.object(mod, "VERIFY_MIN_METERED_BYTES", 0),
            self.slow_open(0.01),
        ):
            with verification_clock.metering(verification_clock.Meter(**tight)):
                with self.assertRaises(
                    verification_clock.LocalVerificationBudgetExceeded
                ):
                    mod.tree_digest(self.root)
            relaxed = verification_clock.Meter(enforce=False, **tight)
            with verification_clock.metering(relaxed):
                self.assertEqual(mod.tree_digest(self.root), expected)

    def test_size_change_during_hash_is_refused(self):
        self.populate()
        target = self.root / "run_manifest.json"
        original = Path.open

        for replacement in (b'{"run": 1}+grown', b'{"run'):

            def opened(value, *args, _raw=replacement, **kwargs):
                if value == target:
                    return io.BytesIO(_raw)
                return original(value, *args, **kwargs)

            with patch.object(Path, "open", autospec=True, side_effect=opened):
                with self.assertRaisesRegex(SessionApiError, "input-file-changed"):
                    mod.tree_digest(self.root)

    def test_growth_read_stops_one_byte_past_stat_size(self):
        target = self.root / "a.bin"
        target.write_bytes(b"12345")
        reads = []

        class Growing(io.BytesIO):
            def read(self, count=-1):
                reads.append(count)
                return super().read(count)

        original = Path.open

        def opened(value, *args, **kwargs):
            if value == target:
                return Growing(b"12345" + b"x" * 1000)
            return original(value, *args, **kwargs)

        with patch.object(Path, "open", autospec=True, side_effect=opened):
            with self.assertRaisesRegex(SessionApiError, "input-file-changed"):
                mod.tree_digest(self.root)
        self.assertEqual(reads, [6])

    def test_relative_and_missing_roots_still_refuse(self):
        with self.assertRaisesRegex(SessionApiError, "absolute-input-root-required"):
            mod.tree_digest("relative/ledger")
        with self.assertRaisesRegex(SessionApiError, "input-directory-required"):
            mod.tree_digest(self.root / "missing")

    def test_linked_file_outside_ledger_still_refuses(self):
        outside = self.root.parent / "outside.txt"
        outside.write_bytes(b"outside")
        try:
            os.symlink(outside, self.root / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable on this host")
        with self.assertRaises(DeliverableError):
            mod.tree_digest(self.root)
        with self.assertRaises(DeliverableError):
            self.snapshot_digest()


if __name__ == "__main__":
    unittest.main()
