"""Safety properties of the per-job reading snapshot cache (ProjectModelService).

Actual saved Core/source replay (the records fixture, not query-owned); no
provider runs. The guard is called directly, as a job's admission would.
Each test restores what it changes, so one fixture serves the class.
"""

from contextlib import ExitStack
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))

from research_workspace_native.project_model import ProjectModelService
from research_workspace_native.project_model_reading import saved_reading_snapshot
from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import canonical, sha
import test_project_stage1_delivery as delivery_fixture
from test_project_stage1_records import saved_stage1_case

JOB = ("job", "cache-job")


class SnapshotCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        original = delivery_fixture.submit_body

        def funded(view):
            body = original(view)
            body["budgets"].update(model_calls=4, seconds=600)
            return body

        try:
            cls.stack.enter_context(
                patch.object(delivery_fixture, "submit_body", side_effect=funded)
            )
            cls.case, cls.fixture = cls.stack.enter_context(saved_stage1_case())
            cls.ref = cls.fixture["ref"]
            work = cls.fixture["records"]["papers"][0]["work_id"]
            cls.model = ProjectModelService(
                cls.case.intake,
                provider_factory=lambda **kwargs: None,  # never executed here
                model="synthetic-reader",
                reading_records=cls.case.producer,
            )
            cls.stack.callback(cls.model.close)
            snapshot = saved_reading_snapshot(cls.case.producer, cls.ref, work)
            view = cls.case.intake.read("alice-token", cls.ref)
            authorized = cls.model.authorize(
                "alice-token",
                cls.ref,
                dict(
                    key="cache-authorization",
                    **{
                        k: view[k]
                        for k in ("revision", "input_version", "brief_sha256")
                    },
                    operation="read-paper",
                    work_ref=work,
                    snapshot_sha256=sha(canonical(snapshot)),
                    confirmed=True,
                    user_input="Read this saved synthetic source once.",
                ),
            )
            assert authorized.get("connected"), authorized
            state = cls.case.intake._load("alice", cls.ref)
            cls.offer = state["model_operations"]["offers"][
                authorized["offer"]["offer_ref"]
            ]
            cls.key = (cls.ref, cls.offer["offer_ref"], JOB)
            cls.ledger_root = Path(cls.fixture["ledger"].root)
            cls.materials = Path(cls.case.producer.root)
        except BaseException:
            cls.stack.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def setUp(self):
        self.model._snapshot_evidence_cache.clear()
        self.snapshots = 0
        original = ProjectModelService._operation_reading_snapshot

        def counted(service, *args, **kwargs):
            self.snapshots += 1
            return original(service, *args, **kwargs)

        spy = patch.object(ProjectModelService, "_operation_reading_snapshot", counted)
        spy.start()
        self.addCleanup(spy.stop)

    def guard(self, *, reuse, scope=JOB):
        before = self.snapshots
        self.model._guard(self.ref, self.offer, scope=scope, reuse=reuse)
        return "full" if self.snapshots > before else "reused"

    def seed(self):
        self.assertEqual(self.guard(reuse=False), "full")
        self.assertIn(self.key, self.model._snapshot_evidence_cache)
        self.assertEqual(self.guard(reuse=True), "reused")

    def restore_later(self, path):
        info = os.stat(path)
        raw = path.read_bytes()

        def restore():
            path.write_bytes(raw)
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

        self.addCleanup(restore)
        return raw, info

    def same_size_rewrite(self, path):
        raw, info = self.restore_later(path)
        changed = bytearray(raw)
        index = len(changed) // 2
        changed[index] = ord("x") if changed[index] != ord("x") else ord("y")
        path.write_bytes(bytes(changed))
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

    def test_ordinary_change_makes_the_next_reuse_point_take_a_full_snapshot(self):
        # Kills "reuse points do not consult the evidence".
        self.seed()
        extra = self.materials / "unrelated-cache-test-file.txt"
        extra.write_bytes(b"ordinary new file; the snapshot does not read it")
        self.addCleanup(extra.unlink)
        self.assertEqual(self.guard(reuse=True), "full")
        self.assertEqual(self.guard(reuse=True), "reused")

    def test_same_size_event_log_rewrite_is_not_reused(self):
        # Kills "the event log byte hash is left out of the evidence".
        self.seed()
        self.same_size_rewrite(self.ledger_root / "stage_events.jsonl")
        with self.assertRaises((ValueError, KeyError)):
            self.guard(reuse=True)
        self.assertNotIn(self.key, self.model._snapshot_evidence_cache)

    def test_same_size_manifest_rewrite_is_not_reused(self):
        # Kills "the manifest byte hash is left out of the evidence".
        self.seed()
        self.same_size_rewrite(self.ledger_root / "run_manifest.json")
        with self.assertRaises((ValueError, KeyError)):
            self.guard(reuse=True)
        self.assertNotIn(self.key, self.model._snapshot_evidence_cache)

    def test_reuse_point_still_refuses_changed_permit_bytes_and_expiry(self):
        # Kills "reuse points skip the permit checks".
        self.seed()
        registration = self.model._registrations[self.offer["offer_ref"]]
        path = Path(registration["path"])
        raw = path.read_bytes()
        path.write_bytes(raw + b" ")
        try:
            with self.assertRaises(SessionApiError) as refused:
                self.guard(reuse=True)
        finally:
            path.write_bytes(raw)
        self.assertEqual(refused.exception.code, "model-permit-changed")
        self.seed()
        with patch.object(
            self.model, "clock", return_value=registration["expires"] + 1
        ):
            with self.assertRaises(SessionApiError) as refused:
                self.guard(reuse=True)
        self.assertEqual(refused.exception.code, "model-permit-expired")

    def test_job_end_clears_its_key_and_another_job_never_hits_it(self):
        # Kills "the cache survives the job".
        self.seed()
        with patch.object(ProjectModelService, "_run_job", lambda *args: None):
            self.model._run("alice", self.ref, "cache-job", self.offer)
        self.assertNotIn(self.key, self.model._snapshot_evidence_cache)
        self.assertEqual(self.model._job_meters, {})
        self.assertEqual(self.guard(reuse=True), "full")
        self.assertEqual(self.guard(reuse=True, scope=("job", "other")), "full")

    def test_failed_or_unsteady_snapshot_is_not_kept(self):
        self.seed()
        with patch.object(
            ProjectModelService,
            "_operation_reading_snapshot",
            side_effect=ValueError("synthetic snapshot failure"),
        ):
            with self.assertRaises(ValueError):
                self.model._guard(self.ref, self.offer, scope=JOB, reuse=False)
        self.assertNotIn(self.key, self.model._snapshot_evidence_cache)
        values = iter(["before", "after"])
        with patch.object(
            self.model, "_snapshot_evidence", side_effect=lambda *a: next(values)
        ):
            self.assertEqual(self.guard(reuse=False), "full")
        self.assertNotIn(self.key, self.model._snapshot_evidence_cache)

    def test_unscoped_guard_is_always_full_and_keeps_nothing(self):
        self.assertEqual(self.guard(reuse=True, scope=None), "full")
        self.assertEqual(self.model._snapshot_evidence_cache, {})


if __name__ == "__main__":
    unittest.main()
