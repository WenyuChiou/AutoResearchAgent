"""A query-owned full verification replays the saved ledger once, bound to its bytes."""

# ruff: noqa: E402 -- exercise the CLI package from the tests directory.
import ast
from contextlib import ExitStack
from functools import partial
import json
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
from stage1_retrieval import runtime_identity

REF = "project-x"


class Replay:
    def __init__(self):
        self.calls = 0
        self.pins = []

    def __call__(self, root, *, verify_runtime=True, runtime_verified_pin=None):
        self.calls += 1
        self.pins.append(runtime_verified_pin)
        return {"valid": True, "state_sha256": "s" * 64}


PIN = {"code_identity": {"files_sha256": "f" * 64}, "argv_prefix": ["py", "-I", "-B"]}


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
                lambda *a, **k: ({"ledger_root": str(self.root)}, None, None, PIN),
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

    def test_the_replay_gets_the_pin_this_call_just_verified(self):
        # inspect_registration (mocked here) hashed the runtime tree of PIN in
        # this same call; the replay is told so, and only for that one call.
        self.full_check()
        self.full_check()
        self.assertEqual(len(self.replay.pins), 2)
        self.assertTrue(all(pin is PIN for pin in self.replay.pins))


class FakeJournal:
    pin = None

    def __init__(self, root):
        self.root = root

    @property
    def manifest(self):
        return {"mode": "research-hub-cli", "research_hub_pin": self.pin}

    def reconcile(self, repair=False):
        raise validation.LedgerError("stop-after-runtime-check")


class RuntimeTreeHashedOncePerCallTests(unittest.TestCase):
    """validate_run hashes the runtime tree unless this call already did."""

    def run_replay(self, manifest_pin, **options):
        hashed = []
        FakeJournal.pin = manifest_pin
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(validation, "Journal", FakeJournal))
            stack.enter_context(
                mock.patch.object(validation, "check_manifest", lambda manifest: None)
            )
            stack.enter_context(
                mock.patch.object(validation, "CoverageReplay", lambda *a: None)
            )
            stack.enter_context(
                mock.patch.object(
                    runtime_identity, "verify_identity", lambda pin: hashed.append(pin)
                )
            )
            report = validation.validate_run(Path("unused"), **options)
        self.assertFalse(report["valid"])
        self.assertIn("stop-after-runtime-check", str(report["errors"]))
        return hashed

    def test_without_a_verified_pin_the_tree_is_hashed(self):
        self.assertEqual(self.run_replay(PIN), [PIN])

    def test_the_same_pin_verified_in_this_call_is_not_hashed_again(self):
        same = json.loads(json.dumps(PIN))
        self.assertEqual(self.run_replay(PIN, runtime_verified_pin=same), [])

    def test_a_different_manifest_pin_is_still_hashed(self):
        other = dict(PIN, argv_prefix=["other", "-I", "-B"])
        self.assertEqual(self.run_replay(other, runtime_verified_pin=PIN), [other])

    def test_verify_runtime_false_still_skips_everything(self):
        self.assertEqual(self.run_replay(PIN, verify_runtime=False), [])


class SealRuntimeHashedOnceTests(unittest.TestCase):
    """inspect_seal hashes the configured runtime once (inside proposal)."""

    def test_inspect_seal_compares_the_pin_proposal_verified(self):
        from research_workspace_native import project_query_permit

        tree = ast.parse(
            Path(project_query_permit.__file__).read_text(encoding="utf-8")
        )
        functions = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
        }

        def calls(name, callee):
            return [
                node
                for node in ast.walk(functions[name])
                if isinstance(node, ast.Call) and ast.unparse(node.func) == callee
            ]

        self.assertEqual(len(calls("proposal", "configured_pin")), 1)
        self.assertEqual(len(calls("inspect_seal", "proposal")), 1)
        self.assertEqual(calls("inspect_seal", "configured_pin"), [])
        self.assertIn(
            "sha(canonical(config['pin'])) == offered['runtime_sha256'] == "
            "permit['binding']['runtime_sha256']",
            ast.unparse(functions["inspect_seal"]),
        )


if __name__ == "__main__":
    unittest.main()
