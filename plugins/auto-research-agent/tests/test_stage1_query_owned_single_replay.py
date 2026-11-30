"""A query-owned full verification replays the saved ledger once, bound to its bytes."""

# ruff: noqa: E402 -- exercise the CLI package from the tests directory.
from contextlib import ExitStack
from functools import partial
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "cli")]
from research_workspace_native import (
    planned_queries,
    project_stage1,
    project_stage1_queries,
)
from research_workspace_native.planned_query_contract import tree_sha
from research_workspace_native.session_api import SessionApiError
from stage1_ledger import validation

REF = "project-x"


class Replay:
    def __init__(self):
        self.calls = 0

    def __call__(self, root, *, verify_runtime=True):
        self.calls += 1
        return {"valid": True, "state_sha256": "s" * 64}


class QueryOwnedSingleReplayTests(unittest.TestCase):
    def setUp(self):
        raw = tempfile.TemporaryDirectory()
        self.addCleanup(raw.cleanup)
        self.base = Path(raw.name).resolve()  # macOS temp is a symlink
        self.root = self.base / "ledger"
        self.root.mkdir()
        self.manifest = b'{"manifest": true}'
        (self.root / "run_manifest.json").write_bytes(self.manifest)
        (self.root / "events.jsonl").write_bytes(b'{"e": 1}\n')
        self.replay = Replay()
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (validation, project_stage1, planned_queries):
            stack.enter_context(mock.patch.object(module, "validate_run", self.replay))
        ledger = SimpleNamespace(
            root=self.root, pending=lambda: [], events=lambda: [], event=None
        )
        for module in (project_stage1, planned_queries):
            stack.enter_context(
                mock.patch.object(module, "CoverageLedger", lambda path: ledger)
            )
        stack.enter_context(
            mock.patch.object(
                planned_queries,
                "inspect_registration",
                lambda *a, **k: ({"ledger_root": str(self.root)}, None, None, None),
            )
        )
        stack.enter_context(
            mock.patch.object(project_stage1, "bound_run", lambda *a: None)
        )
        saved = {"intents": {}, "query_ledger_sha256": tree_sha(self.root)}
        owner = SimpleNamespace(
            _check_storage=lambda: None, _saved_owner=lambda p, s: None
        )
        service = SimpleNamespace(
            _lock=threading.RLock(),
            _projects={REF: {"pid": "p", "item": {}}},
            store=SimpleNamespace(snapshot=lambda pid: saved),
            _saved_frontier=partial(
                planned_queries.PlannedQueryService._saved_frontier, owner
            ),
        )
        self.queries = SimpleNamespace(closing=False, services={REF: service})
        self.queries.stage1 = SimpleNamespace(query_service=self.queries)
        # Real service methods, whichever of them this code version has.
        for name in ("saved_frontier", "saved_frontier_with_report"):
            method = getattr(
                project_stage1_queries.ProjectStage1QueryService, name, None
            )
            if method is not None:
                setattr(self.queries, name, types.MethodType(method, self.queries))

    def full_check(self, queries=None):
        binding = {name: name + "-value" for name in project_stage1.BINDING_FIELDS}
        binding["settings"] = {"authored": "settings"}
        run = {
            "binding": project_stage1._basis(binding),
            "path": "ledger",
            "manifest_sha256": project_stage1.sha(self.manifest),
            "query_owned": True,
            "last_checkpoint": None,
        }
        state = {
            "stage1_active": "r1",
            "stage1_runs": {"r1": run},
            "project_ref": REF,
        }
        service = SimpleNamespace(
            intake=SimpleNamespace(_path=lambda ref, rel: self.base / rel),
            query_service=queries or self.queries,
        )
        return project_stage1.ProjectStage1Service._ledger(service, state, binding)

    def test_one_full_verification_replays_the_ledger_once(self):
        self.full_check()
        self.assertEqual(self.replay.calls, 1)

    def test_nothing_is_cached_across_calls(self):
        self.full_check()
        self.full_check()
        self.assertEqual(self.replay.calls, 2)

    def test_ledger_change_between_frontier_and_check_is_refused(self):
        def change_after(original):
            def inner(ref):
                result = original(ref)
                (self.root / "events.jsonl").write_bytes(b'{"e": 2}\n')
                return result

            return inner

        queries = SimpleNamespace(
            **{
                name: change_after(getattr(self.queries, name))
                for name in ("saved_frontier", "saved_frontier_with_report")
                if hasattr(self.queries, name)
            }
        )
        with self.assertRaises(SessionApiError) as caught:
            self.full_check(queries)
        self.assertEqual(
            caught.exception.args[0], "stage1-ledger-changed-after-frontier"
        )
        self.assertEqual(self.replay.calls, 1)

    def test_ledger_changed_before_frontier_is_still_refused_by_the_frontier(self):
        (self.root / "events.jsonl").write_bytes(b'{"e": 2}\n')
        with self.assertRaises(Exception) as caught:
            self.full_check()
        self.assertIn("query-ledger-changed", str(caught.exception.args))


if __name__ == "__main__":
    unittest.main()
