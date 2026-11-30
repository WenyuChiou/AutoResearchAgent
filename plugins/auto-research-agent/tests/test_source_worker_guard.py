"""The source worker's owner check waits for the project lock; that wait is not the check's 2 s.

Real run, mainline 66a43916: an acquisition failed with ``TimeoutError`` about a
minute after it was started although the machine was healthy, and the worker
then refused every later acquisition until the Host process was restarted. The
owner check takes the project lock, which an ``/overview`` read holds for tens
of seconds; the guard allowed it 2 s and poisoned the runner for good.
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
from research_workspace_native import source_guard_wait, source_worker_runner
from research_workspace_native.atlas_local_source import LauncherError
from research_workspace_native.project_stage1_source_service import (
    KNOWN_UNSENT_CODES,
    failure_record,
    public_verification_code,
)
from research_workspace_native.source_guard_wait import guard_waited
from research_workspace_native.source_worker_runner import ContainedSourceJobRunner
from stage1_deliverable.common import canonical, sha
from stage1_retrieval import verification_clock


def make_runner(guard_timeout=0.3):
    """A runner with only what the guard and the recovery path touch."""
    runner = object.__new__(ContainedSourceJobRunner)
    runner.config = dict(
        guard_timeout_seconds=guard_timeout,
        cleanup_reserve_seconds=1,
        runtime_sha256="r" * 64,
        execution_source_sha256="e" * 64,
    )
    runner.config_sha256 = sha(canonical(runner.config))
    runner._lock = threading.Lock()
    runner._poisoned = False
    runner._observations = []
    runner._guard_thread = None
    runner._poison_kind = None
    runner._poison_reason = None
    runner._poison_mutex = threading.Lock()
    runner._poison_seq = 0
    runner._child_launched = False
    return runner


def identity(value):
    return value


class Holder:
    """Another request holding the shared project lock for a while."""

    def __init__(self, lock, seconds):
        self.entered = threading.Event()
        self.thread = threading.Thread(target=self._hold, args=(lock, seconds))

    def _hold(self, lock, seconds):
        with lock:
            self.entered.set()
            time.sleep(seconds)

    def __enter__(self):
        self.thread.start()
        assert self.entered.wait(5)
        return self

    def __exit__(self, *exc):
        self.thread.join(10)


class GuardLockWaitTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", identity
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_waiting_for_the_project_lock_is_not_charged_to_the_guard(self):
        runner = make_runner(guard_timeout=0.3)
        lock = threading.RLock()

        def owner_check():
            with guard_waited(lock):
                return None

        with Holder(lock, 0.9):
            started = time.monotonic()
            runner._guard(owner_check, time.monotonic() + 30)
            waited = time.monotonic() - started
        self.assertGreaterEqual(waited, 0.5)
        self.assertFalse(runner._poisoned)

    def test_a_check_that_hangs_on_its_own_still_times_out(self):
        runner = make_runner(guard_timeout=0.2)
        release = threading.Event()
        self.addCleanup(release.set)
        with self.assertRaises(TimeoutError) as caught:
            runner._guard(lambda: release.wait(5), time.monotonic() + 30)
        self.assertEqual(str(caught.exception), "source-worker-guard-deadline")
        self.assertTrue(runner._poisoned)
        self.assertEqual(runner._poison_kind, "uncertain")
        self.assertEqual(runner._poison_reason, "source-worker-guard-deadline")

    def test_the_lock_wait_credit_is_capped(self):
        runner = make_runner(guard_timeout=0.2)
        lock = threading.RLock()

        def owner_check():
            with guard_waited(lock):
                return None

        with mock.patch.object(source_guard_wait, "GUARD_LOCK_WAIT_CAP_SECONDS", 0.4):
            with Holder(lock, 3):
                started = time.monotonic()
                with self.assertRaises(TimeoutError):
                    runner._guard(owner_check, time.monotonic() + 30)
                spent = time.monotonic() - started
        self.assertLess(spent, 1.5)
        self.assertTrue(runner._poisoned)

    def test_the_credit_never_passes_the_jobs_own_cutoff(self):
        runner = make_runner(guard_timeout=0.2)
        lock = threading.RLock()

        def owner_check():
            with guard_waited(lock):
                return None

        with Holder(lock, 3):
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                runner._guard(owner_check, time.monotonic() + 0.4)
            spent = time.monotonic() - started
        self.assertLess(spent, 1.2)

    def test_a_plain_lock_outside_the_guard_is_untouched(self):
        lock = threading.RLock()
        with guard_waited(lock):
            self.assertTrue(lock.acquire(blocking=False))
            lock.release()


class PoisonRecoveryTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", identity
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def poisoned(self, kind, reason="test"):
        runner = make_runner()
        runner._poison(kind, reason)
        return runner

    def test_uncertain_poison_clears_after_a_clean_full_reverification(self):
        runner = self.poisoned("uncertain", "source-worker-guard-deadline")
        with mock.patch.object(runner, "_pins") as pins:
            self.assertTrue(runner._recover_if_possible())
        pins.assert_called_once()
        self.assertFalse(runner._poisoned)
        self.assertIsNone(runner._poison_kind)

    def test_uncertain_poison_stays_while_the_stuck_check_is_still_running(self):
        runner = self.poisoned("uncertain")
        release = threading.Event()
        self.addCleanup(release.set)
        runner._guard_thread = threading.Thread(target=release.wait, daemon=True)
        runner._guard_thread.start()
        with mock.patch.object(runner, "_pins") as pins:
            self.assertFalse(runner._recover_if_possible())
        pins.assert_not_called()
        self.assertTrue(runner._poisoned)

    def test_uncertain_poison_stays_when_the_reverification_fails(self):
        runner = self.poisoned("uncertain")
        with mock.patch.object(
            runner,
            "_pins",
            side_effect=LauncherError("source-worker-inventory-bytes-differ"),
        ):
            self.assertFalse(runner._recover_if_possible())
        self.assertTrue(runner._poisoned)

    def test_a_hard_poison_is_never_cleared(self):
        runner = self.poisoned("hard", "source-worker-cleanup-or-deadline-unobserved")
        with mock.patch.object(runner, "_pins") as pins:
            self.assertFalse(runner._recover_if_possible())
        pins.assert_not_called()
        self.assertTrue(runner._poisoned)

    def test_a_hard_poison_is_not_downgraded_by_a_later_uncertain_one(self):
        runner = self.poisoned("hard", "first")
        runner._poison("uncertain", "later")
        self.assertEqual(runner._poison_kind, "hard")
        self.assertEqual(runner._poison_reason, "first")

    def test_a_hard_poison_replaces_an_uncertain_one(self):
        runner = self.poisoned("uncertain", "first")
        runner._poison("hard", "tampered")
        self.assertEqual(runner._poison_kind, "hard")
        self.assertEqual(runner._poison_reason, "tampered")

    def verify(self, runner):
        service_config = dict(
            runtime_sha256="r" * 64,
            execution_source_sha256="e" * 64,
            caps=dict(timeout_seconds=10),
        )
        with (
            mock.patch.object(
                source_worker_runner, "source_configuration", lambda value: value
            ),
            mock.patch.object(source_worker_runner.os, "name", "nt"),
        ):
            return runner.verify_configuration(service_config)

    def test_verify_configuration_recovers_instead_of_refusing_forever(self):
        runner = self.poisoned("uncertain", "source-worker-guard-deadline")
        with mock.patch.object(runner, "_pins"):
            self.assertTrue(self.verify(runner))
        self.assertFalse(runner._poisoned)

    def test_the_two_refusals_have_different_codes(self):
        hard = self.poisoned("hard")
        with self.assertRaises(LauncherError) as caught:
            self.verify(hard)
        self.assertEqual(
            str(caught.exception), "source-worker-poisoned-restart-required"
        )

        stuck = self.poisoned("uncertain")
        with mock.patch.object(stuck, "_pins", side_effect=LauncherError("x")):
            with self.assertRaises(LauncherError) as caught:
                self.verify(stuck)
        self.assertEqual(
            str(caught.exception), "source-worker-retry-after-verification"
        )


class PoisonRaceAndKindTests(unittest.TestCase):
    """Review findings P1, P2-1, P2-2 and P2-3."""

    def setUp(self):
        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", identity
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_hard_poison_set_during_a_recovery_is_not_wiped(self):
        # Forced interleave: the recovery is inside its re-verification when a
        # job's cleanup sets a hard poison.
        runner = make_runner()
        runner._poison("uncertain", "source-worker-guard-deadline")
        verifying, resume = threading.Event(), threading.Event()

        def slow_pins():
            verifying.set()
            self.assertTrue(resume.wait(5))

        outcome = []
        with mock.patch.object(runner, "_pins", slow_pins):
            worker = threading.Thread(
                target=lambda: outcome.append(runner._recover_if_possible())
            )
            worker.start()
            self.assertTrue(verifying.wait(5))
            runner._poison("hard", "source-worker-cleanup-or-deadline-unobserved")
            resume.set()
            worker.join(10)
        self.assertEqual(outcome, [False])
        self.assertTrue(runner._poisoned)
        self.assertEqual(runner._poison_kind, "hard")

    def test_an_uncertain_poison_set_during_a_recovery_aborts_it_too(self):
        runner = make_runner()
        runner._poison("uncertain", "first")
        verifying, resume = threading.Event(), threading.Event()

        def slow_pins():
            verifying.set()
            resume.wait(5)

        outcome = []
        with mock.patch.object(runner, "_pins", slow_pins):
            worker = threading.Thread(
                target=lambda: outcome.append(runner._recover_if_possible())
            )
            worker.start()
            verifying.wait(5)
            runner._poison("uncertain", "again")
            resume.set()
            worker.join(10)
        self.assertEqual(outcome, [False])
        self.assertTrue(runner._poisoned)

    def test_a_guard_timeout_after_the_child_was_launched_is_hard(self):
        runner = make_runner(guard_timeout=0.2)
        runner._child_launched = True
        release = threading.Event()
        self.addCleanup(release.set)
        with self.assertRaises(TimeoutError):
            runner._guard(lambda: release.wait(5), time.monotonic() + 30)
        self.assertEqual(runner._poison_kind, "hard")

    def test_a_guard_timeout_before_any_child_is_uncertain(self):
        runner = make_runner(guard_timeout=0.2)
        runner._child_launched = False
        release = threading.Event()
        self.addCleanup(release.set)
        with self.assertRaises(TimeoutError):
            runner._guard(lambda: release.wait(5), time.monotonic() + 30)
        self.assertEqual(runner._poison_kind, "uncertain")

    def test_poison_for_classifies_each_ending_error(self):
        runner = make_runner()
        guard = TimeoutError("source-worker-guard-deadline")
        self.assertEqual(
            runner._poison_for(guard), ("uncertain", "source-worker-guard-deadline")
        )
        runner._child_launched = True
        self.assertEqual(runner._poison_for(guard)[0], "hard")
        runner._child_launched = False
        for error in (
            TimeoutError("source-worker-outcome-late"),
            LauncherError("source-worker-inventory-bytes-differ"),
            LauncherError("source-worker-config-changed"),
            ValueError("free text"),
            OSError("disk"),
        ):
            with self.subTest(error=repr(error)):
                self.assertEqual(runner._poison_for(error)[0], "hard")

    def test_no_call_site_may_poison_as_uncertain_except_the_guard_helpers(self):
        # Mutation guard: classifying every ending as "uncertain" must fail here.
        source = Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        uncertain_literals, hard_literals, helper_calls = [], [], []
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_poison"
            ):
                continue
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and first.value == "uncertain":
                uncertain_literals.append(node.lineno)
            elif isinstance(first, ast.Constant) and first.value == "hard":
                hard_literals.append(node.lineno)
            else:
                helper_calls.append(node.lineno)
        self.assertEqual(uncertain_literals, [], "an uncertain literal slipped in")
        # cleanup invalid, late outcome, observation not persisted
        self.assertGreaterEqual(len(hard_literals), 3)
        # two guard sites plus the _poison_for sites
        self.assertGreaterEqual(len(helper_calls), 5)

    def test_the_runner_never_clears_a_poison_outside_the_recovery(self):
        source = Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        clears = []
        for function in ast.walk(tree):
            if isinstance(function, ast.FunctionDef):
                for node in ast.walk(function):
                    if (
                        isinstance(node, ast.Assign)
                        and any(
                            isinstance(t, ast.Attribute) and t.attr == "_poisoned"
                            for t in node.targets
                        )
                        and isinstance(node.value, ast.Constant)
                        and node.value.value is False
                    ):
                        clears.append(function.name)
        self.assertEqual(sorted(set(clears)), ["_recover_if_possible"])

    def test_the_pre_dispatch_refusals_of_a_poisoned_runner_are_known_unsent(self):
        for code in (
            "source-worker-retry-after-verification",
            "source-worker-poisoned-restart-required",
        ):
            self.assertIn(code, KNOWN_UNSENT_CODES)
        self.assertIn("source-grant-expired", KNOWN_UNSENT_CODES)  # unchanged
        self.assertNotIn("source-worker-guard-deadline", KNOWN_UNSENT_CODES)


class GuardVerificationMeterTests(unittest.TestCase):
    """The check's local integrity passes (ledger replay, runtime hash) are not the 2 s.

    Offline timings on p20's saved ledger (8.05 MiB, 71 files) with the code of
    the failing Host: ledger replay 2.24-2.43 s, runtime identity 2.15 s, both
    together 4.39-4.44 s -- more than the 2 s guard, every time.
    """

    def setUp(self):
        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", identity
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_slow_local_verification_in_the_check_does_not_trip_the_guard(self):
        runner = make_runner(guard_timeout=0.3)

        def owner_check():
            with verification_clock.local_verification(71):
                time.sleep(0.9)  # a replay that takes longer than the guard's own 2 s

        started = time.monotonic()
        runner._guard(owner_check, time.monotonic() + 30)
        self.assertGreaterEqual(time.monotonic() - started, 0.8)
        self.assertFalse(runner._poisoned)

    def test_a_stall_outside_any_verification_span_still_times_out(self):
        runner = make_runner(guard_timeout=0.3)
        release = threading.Event()
        self.addCleanup(release.set)

        def owner_check():
            with verification_clock.local_verification(71):
                time.sleep(0.05)  # a short, honest pass first
            release.wait(5)  # then it hangs on something that is not verification

        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            runner._guard(owner_check, time.monotonic() + 30)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(runner._poisoned)

    def test_the_verification_credit_is_capped_by_the_meters_allowance(self):
        runner = make_runner(guard_timeout=0.2)

        def owner_check():
            with verification_clock.local_verification(1):
                time.sleep(3)

        with mock.patch.multiple(
            verification_clock,
            BASE_SECONDS=0.3,
            PASS_SECONDS=0.0,
            PER_FILE_SECONDS=0.0,
        ):
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                runner._guard(owner_check, time.monotonic() + 30)
            spent = time.monotonic() - started
        self.assertLess(spent, 1.5)
        self.assertTrue(runner._poisoned)

    def test_the_verification_credit_never_passes_the_jobs_own_cutoff(self):
        runner = make_runner(guard_timeout=0.2)

        def owner_check():
            with verification_clock.local_verification(71):
                time.sleep(3)

        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            runner._guard(owner_check, time.monotonic() + 0.4)
        self.assertLess(time.monotonic() - started, 1.2)

    def test_the_guard_never_reuses_a_replay_between_calls(self):
        runner = make_runner(guard_timeout=1)
        seen = []

        def owner_check():
            store = verification_clock.scope_store("guard-replay")
            self.assertIsNotNone(store, "the check must run under an active meter")
            seen.append(dict(store))
            store["marker"] = True

        runner._guard(owner_check, time.monotonic() + 30)
        runner._guard(owner_check, time.monotonic() + 30)
        self.assertEqual(seen, [{}, {}])

    def test_the_meter_never_raises_a_new_error_into_the_guard(self):
        runner = make_runner(guard_timeout=1)

        def owner_check():
            # More passes than the meter's pass bound: a measuring-only meter
            # must not turn that into a new failure of the owner check.
            for _ in range(verification_clock.MAX_PASSES + 3):
                with verification_clock.local_verification(1):
                    pass

        runner._guard(owner_check, time.monotonic() + 30)
        self.assertFalse(runner._poisoned)


class GuardSplitTests(unittest.TestCase):
    """Cheap owner check every loop turn; full verification only at gates."""

    def setUp(self):
        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", identity
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def counting_callback():
        calls = {"full": 0, "cheap": 0}

        def full():
            calls["full"] += 1

        def cheap():
            calls["cheap"] += 1

        full.cheap = cheap
        return full, calls

    def test_the_cheap_pass_runs_the_cheap_check_not_the_full_one(self):
        runner = make_runner(guard_timeout=1)
        callback, calls = self.counting_callback()
        runner._guard(callback, time.monotonic() + 30, full=False)
        self.assertEqual(calls, {"full": 0, "cheap": 1})

    def test_the_full_pass_runs_the_full_check(self):
        runner = make_runner(guard_timeout=1)
        callback, calls = self.counting_callback()
        runner._guard(callback, time.monotonic() + 30)
        self.assertEqual(calls, {"full": 1, "cheap": 0})

    def test_a_callback_without_a_cheap_form_is_still_checked_in_full(self):
        runner = make_runner(guard_timeout=1)
        seen = []
        runner._guard(lambda: seen.append(1), time.monotonic() + 30, full=False)
        self.assertEqual(seen, [1])

    def test_full_verifications_equal_the_gates_not_the_polls(self):
        runner = make_runner(guard_timeout=1)
        callback, calls = self.counting_callback()
        cutoff = time.monotonic() + 60
        runner._guard(callback, cutoff)  # before launch
        for _ in range(3):  # three gates
            for _ in range(40):  # many polls between gates
                runner._guard(callback, cutoff, full=False)
            runner._guard(callback, cutoff)
        self.assertEqual(calls, {"full": 4, "cheap": 120})

    def test_a_lost_owner_stops_within_one_cheap_pass(self):
        runner = make_runner(guard_timeout=1)

        def full():
            raise AssertionError("the cheap pass must not need the full check")

        def cheap():
            raise RuntimeError("source-owner-lost")

        full.cheap = cheap
        with self.assertRaisesRegex(RuntimeError, "source-owner-lost"):
            runner._guard(full, time.monotonic() + 30, full=False)

    def test_every_guard_in_a_loop_is_cheap_unless_it_is_a_gate(self):
        """Structure: polls never run the full check; gates and edges do."""
        source = Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        run = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_run"
        )
        parents = {}
        for node in ast.walk(run):
            for child in ast.iter_child_nodes(node):
                parents[child] = node

        def ancestors(node):
            while node in parents:
                node = parents[node]
                yield node

        full_in_loops = []
        cheap_in_loops = 0
        for node in ast.walk(run):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_guard"
            ):
                continue
            cheap = any(
                keyword.arg == "full"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is False
                for keyword in node.keywords
            )
            chain = list(ancestors(node))
            in_loop = any(isinstance(item, ast.While) for item in chain)
            in_gate = any(
                isinstance(item, ast.If)
                and "frame.get('kind') == 'gate'" in ast.unparse(item.test)
                for item in chain
            )
            if in_loop and cheap:
                cheap_in_loops += 1
            if in_loop and not cheap and not in_gate:
                full_in_loops.append(node.lineno)
        self.assertEqual(full_in_loops, [], "a poll runs the full verification")
        # the main loop, the wait for the child's exit, and the gate re-confirm
        self.assertEqual(cheap_in_loops, 3)

    def test_every_gate_runs_exactly_one_more_full_pass_than_cheap_passes(self):
        source = Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        run = next(
            node
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.FunctionDef) and node.name == "_run"
        )
        gate = next(
            node
            for node in ast.walk(run)
            if isinstance(node, ast.If)
            and "frame.get('kind') == 'gate'" in ast.unparse(node.test)
        )
        guards = [
            node
            for node in ast.walk(gate)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_guard"
        ]
        full = [
            g
            for g in guards
            if not any(
                k.arg == "full" and getattr(k.value, "value", True) is False
                for k in g.keywords
            )
        ]
        # sdk-parse branch: 2 full; transport branch: 1 full + 1 cheap
        self.assertEqual((len(guards), len(full)), (4, 3))


class CheapJobCheckTests(unittest.TestCase):
    """The service's cheap check still guards owner, state and the ledger bytes."""

    KEY = "k"

    def setUp(self):
        import json
        import tempfile

        from research_workspace_native import project_stage1_source_service as mod

        self.mod = mod
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.manifest = b'{"manifest": 1}'
        self.journal = b"event-one\nevent-two\n"
        (self.root / "run_manifest.json").write_bytes(self.manifest)
        (self.root / "stage_events.jsonl").write_bytes(self.journal)
        receipt = {"status": "saved"}
        job = dict(
            grant_ref="g",
            request_sha256="rq",
            binding=dict(
                owner="o",
                deadline_at=10**12,
                journal_sha256=sha(self.journal),
                ledger_state_sha256="s" * 64,
                reservation_seconds=5,
            ),
            transport_request=dict(resolver_sha256="x"),
        )
        self.row = dict(
            owner="o", jobs={self.KEY: job}, grants={"g": dict(expires_at=10**12)}
        )
        state = dict(
            stage1_active="r1",
            stage1_runs={"r1": dict(path="led", manifest_sha256=sha(self.manifest))},
            project_resource_reservations=dict(
                reservations={
                    "rq": dict(kind="stage1-source-execute", key=self.KEY, seconds=5)
                }
            ),
        )
        self.state = state

        def execute(sql, params=()):
            cursor = mock.Mock()
            cursor.fetchone.return_value = (json.dumps(receipt),)
            cursor.fetchall.return_value = [(json.dumps(receipt),)]
            return cursor

        service = object.__new__(mod.ProjectStage1SourceService)
        service.intake = mock.Mock()
        service.intake._load.return_value = state
        service.intake._path.return_value = self.root
        service.intake.db.execute.side_effect = execute
        service.clock = lambda: 0
        service._validate = mock.Mock(return_value=self.row)
        service._check_owner = mock.Mock()
        ledger = mock.Mock()
        ledger.root = self.root
        ledger.state_hash.return_value = "s" * 64
        service._current_scope = mock.Mock(return_value=(None, ledger))
        service._runner_guard = mock.Mock(return_value=mock.Mock(resolver_sha256="x"))
        self.service = service
        for target, value in (
            ("run_adapter", mock.Mock()),
            (
                "resource_view",
                mock.Mock(return_value=dict(remaining=dict(source_reads=1))),
            ),
        ):
            patcher = mock.patch.object(mod, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self, *, cheap):
        return self.service._saved_job_current("p", "ref", self.KEY, cheap=cheap)

    def test_the_cheap_check_skips_the_replay_but_the_full_check_runs_it(self):
        self.check(cheap=True)
        self.service._current_scope.assert_not_called()
        self.check(cheap=False)
        self.service._current_scope.assert_called_once()

    def test_the_cheap_check_still_checks_the_owner(self):
        self.service._check_owner.side_effect = RuntimeError("source-owner-lost")
        with self.assertRaisesRegex(RuntimeError, "source-owner-lost"):
            self.check(cheap=True)

    def test_a_same_size_journal_rewrite_is_refused_by_the_cheap_check(self):
        (self.root / "stage_events.jsonl").write_bytes(
            self.journal.replace(b"one", b"ONE")
        )
        with self.assertRaisesRegex(Exception, "source-job-ledger-frontier-changed"):
            self.check(cheap=True)

    def test_a_changed_manifest_is_refused_by_the_cheap_check(self):
        (self.root / "run_manifest.json").write_bytes(b'{"manifest": 2}')
        with self.assertRaisesRegex(Exception, "source-job-ledger-frontier-changed"):
            self.check(cheap=True)

    def test_the_full_check_still_refuses_a_changed_journal(self):
        (self.root / "stage_events.jsonl").write_bytes(b"other\n")
        with self.assertRaisesRegex(Exception, "source-job-ledger-frontier-changed"):
            self.check(cheap=False)


class GateStructureTests(unittest.TestCase):
    """Each gate the security argument names must run the FULL verification.

    A gate edited to ``full=False`` (cheap) would pass every behavior test, so
    these read the source: for each action, the nearest guard before it in
    ``_run`` must be a full pass.
    """

    @classmethod
    def setUpClass(cls):
        source = Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls.run_fn = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_run"
        )
        cls.guards = sorted(
            (
                node
                for node in ast.walk(cls.run_fn)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_guard"
            ),
            key=lambda node: node.lineno,
        )

    @staticmethod
    def is_cheap(call):
        return any(
            keyword.arg == "full"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value is False
            for keyword in call.keywords
        )

    def statement_line(self, text):
        lines = [
            node.lineno
            for node in ast.walk(self.run_fn)
            if isinstance(node, ast.stmt) and text in ast.unparse(node).split("\n")[0]
        ]
        self.assertTrue(lines, "no statement starting with " + text)
        return min(lines)

    def nearest_guard_before(self, line):
        before = [g for g in self.guards if g.lineno < line]
        self.assertTrue(before, "no guard before line %d" % line)
        return before[-1]

    def assert_full_before(self, text):
        guard = self.nearest_guard_before(self.statement_line(text))
        self.assertFalse(
            self.is_cheap(guard),
            "the guard before %r (line %d) must be a full verification"
            % (text, guard.lineno),
        )

    def test_the_child_is_launched_only_after_a_full_verification(self):
        self.assert_full_before("self._child_launched = True")

    def test_the_receipt_is_read_only_after_a_full_verification(self):
        self.assert_full_before("_acquisition(")

    def test_the_result_is_marked_complete_only_after_a_full_verification(self):
        self.assert_full_before("row.update(status='complete-observed'")

    def test_the_process_is_resumed_only_after_a_full_verification(self):
        self.assert_full_before("process.resume()")

    def test_the_final_guards_before_the_outcome_are_full(self):
        # The guards with the extended `end` deadline run after cleanup, right
        # before the observation is handed back and the outcome is written.
        final = [
            g
            for g in self.guards
            if len(g.args) > 1
            and isinstance(g.args[1], ast.Name)
            and g.args[1].id == "end"
        ]
        self.assertEqual(len(final), 2)
        self.assertFalse(any(self.is_cheap(g) for g in final))

    def test_the_launch_resume_and_receipt_gates_exist_in_order(self):
        order = [
            self.statement_line("self._child_launched = True"),
            self.statement_line("process.resume()"),
            self.statement_line("_acquisition("),
        ]
        self.assertEqual(order, sorted(order))

    def test_the_service_saves_the_job_only_after_a_full_verification(self):
        from research_workspace_native import project_stage1_source_service as mod

        source = Path(mod.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        dispatch = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "dispatch_pending"
        )
        finish = next(
            node
            for node in ast.walk(dispatch)
            if isinstance(node, ast.FunctionDef) and node.name == "finish"
        )
        full_calls = [
            node
            for node in ast.walk(finish)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "current"
        ]
        cheap_calls = [
            node
            for node in ast.walk(finish)
            if isinstance(node, ast.Attribute) and node.attr == "cheap"
        ]
        self.assertEqual((len(full_calls), len(cheap_calls)), (1, 0))
        # and the only cheap uses in the whole job are the two after the run
        cheap_uses = [
            node
            for node in ast.walk(dispatch)
            if isinstance(node, ast.Attribute) and node.attr == "cheap"
        ]
        self.assertEqual(len(cheap_uses), 3)  # definition + two post-run checks


STAR_STAR_HELP = (
    "keyword arguments passed with ** expansion hide the full/cheap kind from "
    "this test; write an explicit full=False (or no full argument) instead"
)


def _refuse_star_star(call):
    for keyword in call.keywords:
        if keyword.arg is None:
            raise AssertionError(
                "line %d: %s: %s" % (call.lineno, ast.unparse(call), STAR_STAR_HELP)
            )


def _guard_kind(call):
    """'full' (default or full=True), 'cheap' (full=False) or 'other'."""
    _refuse_star_star(call)
    given = [keyword for keyword in call.keywords if keyword.arg == "full"]
    if not given:
        return "full"
    value = given[0].value
    if isinstance(value, ast.Constant) and value.value in (True, False):
        return "full" if value.value else "cheap"
    return "other"


def _is_guard_call(node):
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_guard"
    )


def _stage_label(stmts, index):
    """Stage of a guard: the next statement that is not a bare pins() call."""
    rest = [item for item in stmts[index + 1 :] if ast.unparse(item) != "pins()"]
    if rest:
        return "before " + " ".join(ast.unparse(rest[0]).splitlines()[0].split())[:88]
    return (
        "after " + " ".join(ast.unparse(stmts[index - 1]).splitlines()[0].split())[:88]
    )


def runner_guard_signature(function):
    """Ordered (stage, kind) of every ``_guard`` call in a runner function."""
    found = []
    for node in ast.walk(function):
        for field in ("body", "orelse", "finalbody"):
            stmts = getattr(node, field, None)
            if not isinstance(stmts, list):
                continue
            for index, stmt in enumerate(stmts):
                if isinstance(stmt, ast.Expr) and _is_guard_call(stmt.value):
                    found.append(
                        (
                            stmt.lineno,
                            _stage_label(stmts, index),
                            _guard_kind(stmt.value),
                        )
                    )
    every = sum(1 for node in ast.walk(function) if _is_guard_call(node))
    assert every == len(found), (
        "a _guard call outside a plain statement: " + function.name
    )
    return [(stage, kind) for _, stage, kind in sorted(found)]


CHECK_NAMES = {
    "verify",
    "current",
    "_job_current",
    "_saved_job_current",
    "_runner_guard",
}


def service_check_signature(function):
    """Ordered (scope, call) of every verification call in a service function.

    The scope is the innermost enclosing function (or ``lambda``); the call is
    its source text, so ``verify(False)`` -> ``verify(True)`` or ``cheap=True``
    anywhere shows up.
    """
    found = []

    def visit(node, scope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = node.name
        elif isinstance(node, ast.Lambda):
            scope = "lambda"
        if isinstance(node, ast.Call):
            func = node.func
            text = None
            if isinstance(func, ast.Name) and func.id in CHECK_NAMES:
                text = ast.unparse(node)
            elif isinstance(func, ast.Attribute) and func.attr in CHECK_NAMES:
                text = ast.unparse(node)
            elif ast.unparse(func) == "current.cheap":
                text = "current.cheap()"
            elif ast.unparse(func) == "runner.run":
                keywords = ",".join(
                    keyword.arg + "=" + ast.unparse(keyword.value)
                    for keyword in node.keywords
                )
                text = "runner.run(" + keywords + ")"
            if text is not None:
                _refuse_star_star(node)
                found.append((node.lineno, node.col_offset, scope, text))
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(function, function.name)
    return [(scope, text) for _, _, scope, text in sorted(found)]


SIGNATURE_HELP = (
    "The order and the full/cheap kind of the source worker guards changed. "
    "Changing the guard order or a full/cheap attribute must update this "
    "signature in the same commit, and the PR must state the security reason."
)

RUN_SIGNATURE = [
    # before the control directory is created
    (
        "before control = private_output(output.parent / ('w' + sha(canonical(request))[:20]))",
        "full",
    ),
]
RUN_SDK_SIGNATURE = [
    ("before deadline.check()", "full"),
]
RUN_LOOP_SIGNATURE = [
    # before the child is launched
    (
        "before require(time.monotonic() < cutoff, 'source-worker-startup-deadline')",
        "full",
    ),
    # before process.resume()
    (
        "before require(time.monotonic() < cutoff, 'source-worker-resume-deadline')",
        "full",
    ),
    # every loop turn
    ("before try:", "cheap"),
    # sdk-parse gate: two full passes around the pins
    ("before self._guard(callback, cutoff)", "full"),
    ("before event('gate-admitted', sequence=sequence, phase=frame['phase'])", "full"),
    # transport gate (before-transport, before-dns, after-dns): full, then cheap
    (
        "before require(time.monotonic() < cutoff, 'source-worker-admission-late')",
        "full",
    ),
    ("after event('gate-admitted', sequence=sequence, phase=frame['phase'])", "cheap"),
    # waiting for the child to exit
    ("before time.sleep(min(0.01, max(0, cutoff - time.monotonic())))", "cheap"),
    # after the child exited, before its receipt is read
    ("before if sdk_parse:", "full"),
    # after the receipt was validated, before the result is marked complete
    (
        "before row.update(status='complete-observed', source_acquisition_observed=not sdk_parse, sdk_pa",
        "full",
    ),
    # after cleanup, before the outcome is written (two final passes)
    ("before if sdk_parse:", "full"),
    ("after verify_sdk(parse_saved_manifest['runtime'])", "full"),
]
SERVICE_DISPATCH_SIGNATURE = [
    # before dispatch: full (twice inside _job_current)
    ("dispatch_pending", "self._job_current(principal, ref, key, verify=True)"),
    # the claim
    ("claim", "self._job_current(principal, ref, key)"),
    # the owner callback: current() is the full pass, current.cheap the cheap one
    ("verify", "self._saved_job_current(principal, ref, key, cheap=cheap)"),
    ("current", "verify(False)"),
    ("lambda", "verify(True)"),
    # before runner.run
    ("dispatch_pending", "current()"),
    ("dispatch_pending", "self._runner_guard(verify=False)"),
    ("dispatch_pending", "runner.run(check_current=current)"),
    # after runner.run: two cheap confirmations (its last guard was full)
    ("dispatch_pending", "current.cheap()"),
    ("dispatch_pending", "current.cheap()"),
    # the durable write: finish verifies in full, saved_current is the commit check
    ("finish", "current()"),
    ("saved_current", "self._job_current(principal, ref, key)"),
]
SERVICE_JOB_CURRENT_SIGNATURE = [
    ("_job_current", "self._saved_job_current(principal, ref, key)"),
    ("_job_current", "self._runner_guard()"),
    ("_job_current", "self._saved_job_current(principal, ref, key)"),
]


class GuardSignatureTests(unittest.TestCase):
    """Lock the whole guard order with one literal signature per function."""

    @classmethod
    def setUpClass(cls):
        cls.runner_tree = ast.parse(
            Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        )
        from research_workspace_native import project_stage1_source_service as mod

        cls.service_tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))

    @staticmethod
    def function(tree, name):
        found = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == name
        ]
        assert len(found) == 1, (name, len(found))
        return found[0]

    def assert_signature(self, actual, expected, what):
        self.assertEqual(
            [list(row) for row in actual],
            [list(row) for row in expected],
            what + ": " + SIGNATURE_HELP,
        )

    def test_run_guard_signature(self):
        self.assert_signature(
            runner_guard_signature(self.function(self.runner_tree, "run")),
            RUN_SIGNATURE,
            "run()",
        )

    def test_run_sdk_guard_signature(self):
        self.assert_signature(
            runner_guard_signature(self.function(self.runner_tree, "run_sdk")),
            RUN_SDK_SIGNATURE,
            "run_sdk()",
        )

    def test_run_loop_guard_signature(self):
        self.assert_signature(
            runner_guard_signature(self.function(self.runner_tree, "_run")),
            RUN_LOOP_SIGNATURE,
            "_run()",
        )

    def test_service_dispatch_check_signature(self):
        self.assert_signature(
            service_check_signature(
                self.function(self.service_tree, "dispatch_pending")
            ),
            SERVICE_DISPATCH_SIGNATURE,
            "dispatch_pending(): current(), saved_current, finish",
        )

    def test_service_job_current_signature(self):
        self.assert_signature(
            service_check_signature(self.function(self.service_tree, "_job_current")),
            SERVICE_JOB_CURRENT_SIGNATURE,
            "_job_current()",
        )

    def keyword_defaults(self, name):
        args = self.function(self.service_tree, name).args
        return {
            arg.arg: ast.unparse(default) if default is not None else None
            for arg, default in zip(args.kwonlyargs, args.kw_defaults)
        }

    def test_the_saved_job_check_is_full_by_default(self):
        # Every caller that does not say cheap=True (before dispatch, the claim,
        # saved_current) relies on this default being False.
        self.assertEqual(
            self.keyword_defaults("_saved_job_current").get("cheap"),
            "False",
            "_saved_job_current must default to the full verification",
        )

    def test_the_job_check_does_not_change_its_defaults(self):
        self.assertEqual(self.keyword_defaults("_job_current"), {"verify": "False"})
        self.assertEqual(
            self.keyword_defaults("_saved_job_current"), {"cheap": "False"}
        )

    def test_star_star_keywords_are_refused(self):
        guard = ast.parse('self._guard(cb, cutoff, **{"full": False})').body[0].value
        with self.assertRaises(AssertionError) as caught:
            _guard_kind(guard)
        self.assertIn("explicit full=False", str(caught.exception))
        func = ast.parse("def f(): self._saved_job_current(a, b, c, **kw)").body[0]
        with self.assertRaises(AssertionError):
            service_check_signature(func)
        func = ast.parse("def f(): self._guard(cb, cutoff, **kw)").body[0]
        with self.assertRaises(AssertionError):
            runner_guard_signature(func)

    def test_only_the_cheap_form_of_current_is_cheap(self):
        # Structural cross-check of the signature: `current` calls verify with
        # False, only the `current.cheap` lambda calls it with True, and
        # saved_current / finish never use a cheap form.
        rows = service_check_signature(
            self.function(self.service_tree, "dispatch_pending")
        )
        self.assertIn(("current", "verify(False)"), rows)
        self.assertEqual(
            [scope for scope, text in rows if text == "verify(True)"], ["lambda"]
        )
        for scope in ("saved_current", "finish"):
            texts = [text for name, text in rows if name == scope]
            self.assertEqual(len(texts), 1, scope)
            self.assertNotIn("cheap", texts[0])
            self.assertNotIn("True", texts[0])


# Saved pipeline (parse + Core registration). Each list is the literal order of
# full verifications (check-like calls) and the writes/actions around them.
# Changes made by the merge-checks PR, all with only reads and no external
# action or durable write between the removed check and the kept one (the
# in-process project lock is held from begin_core to the final _save, not
# around the parser; other processes are not blocked by it):
#   _save: the check before the transaction and the one in write() are gone;
#     _change_job's check_commit (right before and right after the commit)
#     stays. The row update before the commit is uncommitted.
#   run_saved: the check after the parser is gone (the _save commit check
#     follows); the check after _mutate is gone (register_source's first
#     check_current follows); the check after register_source is gone
#     (check.frontier() verifies first thing).
#   produce: the check before prepare_saved_sdk_import is gone (prepare checks
#     right before returning); the check after start_source moved into
#     complete_saved_sdk_import, right before its writer lock file.
#   prepare_saved_sdk_import: one check, after the read-only _inspect.
#   complete_saved_sdk_import: the check at the top of the writer lock moved
#     before the lock (the lock file is a write); every write keeps its check.
#   register_source: the entry check and the check before each original check
#     are gone; check_current is original check then the caller's check, and
#     the first context read uses the original check only.
# begin_core keeps its own check: it runs before intent_key is set, so it is a
# stricter check (no new query intent at all) than the next one.
PIPELINE_CHECKS = {
    "check",
    "self",
    "check_current",
    "extra_check",
    "original_check",
    "check_commit",
}
PIPELINE_ANCHORS = {
    "check.begin_core",
    "check.frontier",
    "self._save",
    "service._change_job",
    "owned.start_source",
    "ledger.writing",
    "ledger.save_bytes.__wrapped__",
    "ledger.finish_source.__wrapped__",
    "self.records.register_source",
    "self.stage1._mutate",
    "prepare_saved_sdk_import",
    "complete_saved_sdk_import",
    "parse_acquired_source",
    "self.intake.db.commit",
    "self._register",
    "self.intake._perform",
    "self._observe",
    "validate_run",
    "change",
}
# Wiring: which check an anchor is handed. Removing a full check upstream made
# several of these the only full check before a write, so swapping the passed
# callable (for example check_current=lambda: None) must fail the signature.
PIPELINE_WIRING_KEYWORDS = {
    "check_current",
    "check_deadline",
    "check_commit",
    "full_validation",
}


def _anchor_wiring(node):
    items = []
    for argument in node.args:
        text = ast.unparse(argument)
        if text in PIPELINE_CHECKS:
            items.append(text)
    for keyword in node.keywords:
        if keyword.arg is None:
            items.append("**" + ast.unparse(keyword.value))
        elif keyword.arg in PIPELINE_WIRING_KEYWORDS:
            items.append(keyword.arg + "=" + ast.unparse(keyword.value))
    return "[" + ",".join(items) + "]" if items else ""


def pipeline_check_signature(function):
    """Ordered (scope, call) of checks and anchors in one function.

    An anchor also records the check it is handed (positional check names and
    the PIPELINE_WIRING_KEYWORDS), so a changed wiring changes the signature.
    """
    found = []

    def visit(node, scope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = node.name
        elif isinstance(node, ast.Lambda):
            scope = "lambda"
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if name in PIPELINE_CHECKS:
                keywords = ",".join(
                    (keyword.arg or "**") + "=" + ast.unparse(keyword.value)
                    for keyword in node.keywords
                )
                found.append(
                    (node.lineno, node.col_offset, scope, name + "(" + keywords + ")")
                )
            elif name in PIPELINE_ANCHORS:
                found.append(
                    (node.lineno, node.col_offset, scope, name + _anchor_wiring(node))
                )
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(function, function.name)
    return [(scope, text) for _, _, scope, text in sorted(found)]


PIPELINE_RUN_SAVED_SIGNATURE = [
    ("run_saved", "self._save[check]"),  # processing-intent
    ("lambda", "check(worker_gate=True)"),  # parser worker gates (light)
    (
        "run_saved",
        "parse_acquired_source[check_current=lambda: check(worker_gate=True)]",
    ),
    ("lambda", "check(worker_gate=True)"),
    ("run_saved", "self._save[check]"),  # parser-observation-saved
    ("run_saved", "check.begin_core"),
    # the only full check before start_source is inside prepare
    ("produce", "prepare_saved_sdk_import[check_current=check]"),
    ("produce", "owned.start_source[**args]"),
    # the only full check before the writer lock file is inside complete
    ("produce", "complete_saved_sdk_import[check_current=check]"),
    ("run_saved", "self.stage1._mutate[check_deadline=check]"),
    # the only pipeline checks before the registry commits are inside
    ("run_saved", "self.records.register_source[check_current=check]"),
    ("run_saved", "check.frontier"),
    ("run_saved", "self._save[check]"),  # source-core-registered
    ("run_saved", "service._change_job"),  # failure path: execution-unknown
]
PIPELINE_SAVE_SIGNATURE = [("_save", "service._change_job[check_commit=check]")]
PIPELINE_CALL_SIGNATURE = [
    ("__call__", "self._observe[full_validation=not worker_gate]"),
]
PIPELINE_OBSERVE_SIGNATURE = [("_observe", "validate_run")]
PIPELINE_BEGIN_CORE_SIGNATURE = [("begin_core", "self()")]
PIPELINE_FRONTIER_SIGNATURE = [("frontier", "self()")]
PREPARE_IMPORT_SIGNATURE = [("prepare_saved_sdk_import", "check_current()")]
COMPLETE_IMPORT_SIGNATURE = [
    ("complete_saved_sdk_import", "check_current()"),
    ("complete_saved_sdk_import", "ledger.writing"),
    ("complete_saved_sdk_import", "check_current()"),
    ("complete_saved_sdk_import", "ledger.save_bytes.__wrapped__"),
    ("complete_saved_sdk_import", "check_current()"),
    ("complete_saved_sdk_import", "ledger.save_bytes.__wrapped__"),
    ("complete_saved_sdk_import", "check_current()"),
    ("complete_saved_sdk_import", "ledger.finish_source.__wrapped__"),
    ("complete_saved_sdk_import", "check_current()"),
]
REGISTER_SOURCE_SIGNATURE = [
    ("check_current", "original_check()"),
    ("check_current", "extra_check()"),
    ("register_source", "original_check()"),
    ("register_source", "self._register[check_current]"),
]
REGISTER_SIGNATURE = [
    ("reserve", "check_current()"),
    (
        "_register",
        "self.intake._perform[check_deadline=check_current,"
        "**{'reserve': reserve} if action_body is not None else {}]",
    ),
]
CHANGE_JOB_SIGNATURE = [
    ("_change_job", "change"),
    ("_change_job", "check_commit()"),
    ("_change_job", "self.intake.db.commit"),
    ("_change_job", "check_commit()"),
]


class PipelineGuardSignatureTests(unittest.TestCase):
    """Lock the saved pipeline's full-check order around each write."""

    @staticmethod
    def function(module, name):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        found = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == name
        ]
        assert len(found) == 1, (name, len(found))
        return found[0]

    def assert_signature(self, module, name, expected):
        self.assertEqual(
            [
                list(row)
                for row in pipeline_check_signature(self.function(module, name))
            ],
            [list(row) for row in expected],
            name + "(): " + SIGNATURE_HELP,
        )

    def test_run_saved_signature(self):
        from research_workspace_native import project_source_saved_pipeline as mod

        self.assert_signature(mod, "run_saved", PIPELINE_RUN_SAVED_SIGNATURE)

    def test_save_signature(self):
        from research_workspace_native import project_source_saved_pipeline as mod

        self.assert_signature(mod, "_save", PIPELINE_SAVE_SIGNATURE)

    def test_save_passes_the_full_check_as_the_commit_check(self):
        from research_workspace_native import project_source_saved_pipeline as mod

        call = next(
            node
            for node in ast.walk(self.function(mod, "_save"))
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "service._change_job"
        )
        self.assertEqual(
            {k.arg: ast.unparse(k.value) for k in call.keywords},
            {"check_commit": "check"},
        )

    def test_begin_core_and_frontier_verify_first(self):
        from research_workspace_native import project_source_saved_pipeline as mod

        self.assert_signature(mod, "begin_core", PIPELINE_BEGIN_CORE_SIGNATURE)
        self.assert_signature(mod, "frontier", PIPELINE_FRONTIER_SIGNATURE)
        for name in ("begin_core", "frontier"):
            first = self.function(mod, name).body[0]
            self.assertEqual(ast.unparse(first), "self()", name)

    def test_saved_import_signatures(self):
        from research_workspace_native import project_stage1_saved_import as mod

        self.assert_signature(mod, "prepare_saved_sdk_import", PREPARE_IMPORT_SIGNATURE)
        self.assert_signature(
            mod, "complete_saved_sdk_import", COMPLETE_IMPORT_SIGNATURE
        )

    def test_register_source_signature(self):
        from research_workspace_native import project_stage1_records as mod

        self.assert_signature(mod, "register_source", REGISTER_SOURCE_SIGNATURE)
        self.assert_signature(mod, "_register", REGISTER_SIGNATURE)

    def test_the_guard_replays_the_ledger_unless_it_is_a_worker_gate(self):
        from research_workspace_native import project_source_saved_pipeline as mod

        self.assert_signature(mod, "__call__", PIPELINE_CALL_SIGNATURE)
        self.assert_signature(mod, "_observe", PIPELINE_OBSERVE_SIGNATURE)
        observe = self.function(mod, "_observe")
        gate = next(
            node
            for node in ast.walk(observe)
            if isinstance(node, ast.If) and "validate_run" in ast.unparse(node)
        )
        self.assertEqual(ast.unparse(gate.test), "full_validation")

    def test_change_job_checks_right_before_and_after_the_commit(self):
        from research_workspace_native import project_stage1_source_service as mod

        self.assert_signature(mod, "_change_job", CHANGE_JOB_SIGNATURE)


class PublicCodeTests(unittest.TestCase):
    def test_the_poison_codes_reach_the_page(self):
        for code in (
            "source-worker-poisoned-restart-required",
            "source-worker-retry-after-verification",
        ):
            self.assertEqual(public_verification_code(LauncherError(code)), code)

    def test_other_verification_errors_stay_generic(self):
        self.assertEqual(
            public_verification_code(LauncherError("source-worker-config-changed")),
            "source-worker-configuration-unverified",
        )
        self.assertEqual(
            public_verification_code(OSError("disk")),
            "source-worker-configuration-unverified",
        )

    def test_a_failed_job_keeps_the_specific_reason(self):
        record = failure_record(TimeoutError("source-worker-guard-deadline"))
        self.assertEqual(record["code"], "source-job-failed-or-unobserved")
        self.assertEqual(record["error_type"], "TimeoutError")
        self.assertEqual(record["reason"], "source-worker-guard-deadline")

    def test_free_text_errors_are_not_copied_into_the_record(self):
        record = failure_record(ValueError("C:\\Users\\someone\\secret path failed"))
        self.assertNotIn("reason", record)


if __name__ == "__main__":
    unittest.main()
