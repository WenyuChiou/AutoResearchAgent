"""The full saved-job check verifies the source run grant once, not twice.

Offline profile of one full ``_saved_job_current`` on the run-grant fixture:
``saved_run_check`` ran 3 times (``check_job``: the authorize proof via
``check_grant`` and the execute proof; then ``_scope_snapshot`` ran
``check_grant`` again on the same grant). Only that repeat is removed: it ran
on the same grant object, in the same call, under the same project lock, with
only a clock comparison between the two. The execute proof is a different
check and stays.
"""

import ast
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "cli"))
# ruff: noqa: E402 -- load the repository CLI without installing it.
from project_source_run_cases import authorize, execute_body, setup_case
from research_workspace_native import project_source_run
from research_workspace_native import project_stage1_source_service as service_mod
from research_workspace_native.project_stage1_source_service import STORE
from research_workspace_native.session_api import SessionApiError

SERVICE = Path(service_mod.__file__)


def function(tree, name):
    found = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    assert len(found) == 1, (name, len(found))
    return found[0]


class Counter:
    """Count calls of the real run-grant checks without changing them."""

    def __init__(self):
        self.grant = self.proof = 0
        self._grant = project_source_run.check_grant
        self._proof = project_source_run.saved_run_check

    def __enter__(self):
        def grant(*args, **kwargs):
            self.grant += 1
            return self._grant(*args, **kwargs)

        def proof(*args, **kwargs):
            self.proof += 1
            return self._proof(*args, **kwargs)

        self.patches = [
            mock.patch.object(project_source_run, "check_grant", grant),
            mock.patch.object(project_source_run, "saved_run_check", proof),
        ]
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in self.patches:
            patch.stop()


class RunGrantJobTests(unittest.TestCase):
    def setUp(self):
        self.context = setup_case()
        (
            self.case,
            self.issuer,
            self.run_grant,
            _consent,
            self.derived,
            self.revoke,
        ) = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        _, _, receipt = authorize(self.case, self.derived)
        self.grant = receipt
        body, token = execute_body(self.derived, receipt)
        queued = self.case.sources.execute(
            self.case.token, self.case.ref, body, run_authorization=token
        )
        self.assertEqual(queued["job_status"], "queued")
        self.key = body["key"]

    def check(self, *, cheap):
        case = self.case
        with case.intake._lock:
            return case.sources._saved_job_current(
                case.principal, case.ref, self.key, cheap=cheap
            )

    def test_the_full_check_verifies_the_run_grant_once(self):
        with Counter() as count:
            self.check(cheap=False)
        # check_grant once (authorize proof) + the execute proof
        self.assertEqual((count.grant, count.proof), (1, 2))

    def test_the_cheap_check_is_unchanged(self):
        with Counter() as count:
            self.check(cheap=True)
        self.assertEqual((count.grant, count.proof), (1, 2))

    def test_other_scope_callers_still_verify_the_run_grant(self):
        case = self.case
        state = case.intake._load(case.principal, case.ref)
        grant = state[STORE]["grants"][self.grant["grant_ref"]]
        with Counter() as count, case.intake._lock:
            case.sources._current_scope(case.principal, case.ref, grant)
        self.assertEqual((count.grant, count.proof), (1, 1))

    def test_a_revoked_run_grant_is_refused_by_the_full_and_cheap_checks(self):
        self.revoke()
        for cheap in (False, True):
            with self.subTest(cheap=cheap):
                with self.assertRaises(SessionApiError):
                    self.check(cheap=cheap)

    def test_an_expired_run_grant_is_refused_by_the_full_check(self):
        self.case.now[0] += 3600
        with self.assertRaises(SessionApiError):
            self.check(cheap=False)

    def test_a_guard_timeout_ends_the_job_as_before_with_diagnostics_added(self):
        # The runner's guard timed out: the job's terminal state, code and
        # reason are the same as without diagnostics; `guard` is only added.
        def timed_out(request, output_dir, *, check_current):
            check_current()
            error = TimeoutError("source-worker-guard-deadline")
            error.guard = dict(kind="full", site="_run:1", elapsed_seconds=2.5)
            raise error

        self.case.transport.run = timed_out
        result = self.case.sources.dispatch_pending(
            self.case.token, self.case.ref, self.key
        )
        self.assertEqual(result["saved_status"], "execution-unknown")
        self.assertTrue(result["runner_invoked"])
        self.assertEqual(
            result["failure"],
            dict(
                code="source-job-failed-or-unobserved",
                error_type="TimeoutError",
                reason="source-worker-guard-deadline",
                guard=dict(kind="full", site="_run:1", elapsed_seconds=2.5),
            ),
        )

    def test_a_revoked_run_grant_stops_dispatch_before_the_worker_runs(self):
        self.revoke()
        before = len(self.case.transport.calls)
        result = self.case.sources.dispatch_pending(
            self.case.token, self.case.ref, self.key
        )
        self.assertEqual(len(self.case.transport.calls), before)
        self.assertIn(
            result["saved_status"], {"refused-known-unsent", "execution-unknown"}
        )
        self.assertFalse(result["runner_invoked"])
        self.assertEqual(result["invocation_observation"], "not-dispatched")


class RunGrantCheckStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(SERVICE.read_text(encoding="utf-8"))
        cls.saved = function(cls.tree, "_saved_job_current")

    @staticmethod
    def keyword_default(fn, name):
        args = fn.args
        return {
            arg.arg: ast.unparse(default) if default is not None else None
            for arg, default in zip(args.kwonlyargs, args.kw_defaults)
        }.get(name)

    def test_the_scope_checks_the_run_grant_by_default(self):
        for name in ("_current_scope", "_scope_snapshot"):
            self.assertEqual(
                self.keyword_default(function(self.tree, name), "run_grant_checked"),
                "False",
                name,
            )
        snapshot = function(self.tree, "_scope_snapshot")
        first = snapshot.body[0]
        self.assertEqual(
            ast.unparse(first),
            "if not run_grant_checked:\n"
            "    run_adapter.check_grant(self, principal, ref, grant)",
        )

    def test_only_the_saved_job_check_skips_the_repeat_right_after_check_job(self):
        callers = []
        for path in (PLUGIN / "cli").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and any(
                    keyword.arg == "run_grant_checked" for keyword in node.keywords
                ):
                    callers.append((path.name, ast.unparse(node)))
        self.assertEqual(
            sorted(callers),
            [
                (
                    "project_stage1_source_service.py",
                    "self._current_scope(principal, ref, grant, run_grant_checked=True)",
                ),
                (
                    "project_stage1_source_service.py",
                    "self._scope_snapshot(principal, ref, grant, "
                    "run_grant_checked=run_grant_checked)",
                ),
            ],
        )
        body = [ast.unparse(stmt).split("\n")[0] for stmt in self.saved.body]
        start = body.index("run_adapter.check_job(self, principal, ref, job, grant)")
        self.assertEqual(
            body[start + 1 : start + 3],
            [
                "_check(self.clock() < grant['expires_at'], 'source-grant-expired', 408)",
                "if cheap:",
            ],
        )
        branch = self.saved.body[start + 2]
        self.assertEqual(
            ast.unparse(branch.orelse[0]),
            "_, ledger = self._current_scope(principal, ref, grant, "
            "run_grant_checked=True)",
        )
        # the same `grant` object is bound once, before check_job
        assigned = [
            ast.unparse(stmt)
            for stmt in self.saved.body
            if isinstance(stmt, ast.Assign)
            and any(ast.unparse(t) == "grant" for t in stmt.targets)
        ]
        self.assertEqual(assigned, ["grant = row['grants'][job['grant_ref']]"])


class GuardTimeoutDiagnosticsTests(unittest.TestCase):
    """A 2 s guard timeout records which guard and where the time went.

    Diagnostics only: the error type, message and poison stay as before.
    """

    def setUp(self):
        from research_workspace_native import source_worker_runner

        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", lambda value: value
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        from test_source_worker_guard import make_runner

        self.runner = make_runner(guard_timeout=0.2)
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def timeout(self, callback, **kwargs):
        with self.assertRaises(TimeoutError) as caught:
            self.runner._guard(callback, time.monotonic() + 30, **kwargs)
        return caught.exception

    def test_a_hung_full_check_names_itself_and_its_timing(self):
        error = self.timeout(lambda: self.release.wait(5))
        self.assertEqual(str(error), "source-worker-guard-deadline")
        self.assertEqual(
            (self.runner._poison_kind, self.runner._poison_reason),
            ("uncertain", "source-worker-guard-deadline"),
        )
        guard = error.guard
        self.assertEqual(guard["kind"], "full")
        self.assertTrue(guard["site"].startswith("timeout:"), guard)
        self.assertEqual(guard["limit_seconds"], 0.2)
        self.assertGreaterEqual(guard["elapsed_seconds"], 0.2)
        self.assertFalse(guard["check_finished"])
        self.assertEqual(guard["lock_wait_seconds"], 0.0)
        self.assertEqual(guard["marked_seconds"], 0.0)
        self.assertGreaterEqual(guard["thread_start_delay_seconds"], 0.0)
        self.assertGreater(guard["cutoff_left_seconds"], 20)

    def test_cheap_kind_lock_wait_and_marked_time_are_recorded(self):
        from test_source_worker_guard import Holder

        lock = threading.RLock()

        def check():
            from research_workspace_native.source_guard_wait import guard_waited
            from stage1_retrieval import verification_clock

            with verification_clock.local_verification(3):
                time.sleep(0.05)
            with guard_waited(lock):
                pass
            self.release.wait(5)

        check.cheap = check
        with Holder(lock, 0.3):
            error = self.timeout(check, full=False)
        guard = error.guard
        self.assertEqual(guard["kind"], "cheap")
        self.assertGreater(guard["lock_wait_seconds"], 0.1)
        self.assertGreaterEqual(guard["marked_seconds"], 0.04)

    def test_the_failure_record_keeps_only_numbers_and_fixed_tokens(self):
        error = self.timeout(lambda: self.release.wait(5))
        record = service_mod.failure_record(error)
        # The diagnostics never rewrite the decision fields.
        self.assertEqual(
            {k: v for k, v in record.items() if k != "guard"},
            dict(
                code="source-job-failed-or-unobserved",
                error_type="TimeoutError",
                reason="source-worker-guard-deadline",
            ),
        )
        self.assertEqual(record["guard"], error.guard)
        error.guard = dict(
            kind="other",
            site="C:\\somewhere\\file.py:12",
            elapsed_seconds=float("nan"),
            lock_wait_seconds=0.5,
            extra="free text",
        )
        self.assertEqual(
            service_mod.failure_record(error)["guard"], {"lock_wait_seconds": 0.5}
        )
        self.assertNotIn("guard", service_mod.failure_record(OSError("disk")))


if __name__ == "__main__":
    unittest.main()
