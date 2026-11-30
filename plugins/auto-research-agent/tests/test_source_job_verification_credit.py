"""A source job's measured local verification is credited to its own deadline.

Offline estimate after the merge-checks PR: a successful acquisition + parse +
Core registration still runs about 23 full verifications (ledger replay,
runtime-tree hash, pinned manifest hash; 7-11 s each), about 450 s, inside one
300 s job deadline. The job therefore keeps one measure-only credit: only marked
local verification counts, capped at min(600 s, margin to the grant's expiry),
never network or worker time, and nothing is persisted or loaded.
"""

import ast
import contextlib
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "cli"))
# ruff: noqa: E402 -- load the repository CLI without installing it.
import project_stage1_source_cases as fixture
from research_workspace_native import project_source_saved_pipeline as pipeline
from research_workspace_native import source_worker_runner
from research_workspace_native.atlas_local_source import LauncherError
from research_workspace_native.http import RequestDeadline
from research_workspace_native.project_source_dispatcher import (
    ProjectSourceDispatcher,
)
from research_workspace_native.project_stage1_execution import (
    ProjectStage1ExecutionService,
)
from research_workspace_native.project_stage1_source_service import (
    STORE,
    ProjectStage1SourceService,
)
from research_workspace_native.session_api import SessionApiError
from research_workspace_native.source_guard_wait import guard_waited
from stage1_deliverable.common import canonical, sha
from stage1_retrieval import verification_clock
from test_source_worker_guard import Holder, identity, make_runner


def bound_job(cap=600.0, budget=300.0, job="j" * 64):
    credit = verification_clock.JobCredit()
    credit.bind(job, cap_seconds=cap, budget_seconds=budget)
    return credit


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class JobCreditTests(unittest.TestCase):
    def test_only_marked_local_verification_is_credited(self):
        credit = bound_job()
        lock = threading.RLock()
        with verification_clock.job_scope(credit):
            time.sleep(0.1)  # plain work: not credited
            self.assertEqual(credit.seconds(), 0.0)
            with Holder(lock, 0.3):  # waiting for the project lock: not credited
                with guard_waited(lock):
                    pass
            self.assertEqual(credit.seconds(), 0.0)
            with verification_clock.local_verification(5):
                time.sleep(0.1)
        self.assertGreaterEqual(credit.seconds(), 0.09)
        self.assertLess(credit.seconds(), 0.3)
        # A marked pass in a thread where the job is not bound is not credited.
        before = credit.record()["passes"]
        other = threading.Thread(
            target=lambda: verification_clock.local_verification(5).__enter__()
        )
        other.start()
        other.join()
        with verification_clock.local_verification(5):
            pass  # nor one outside the job scope in this thread
        self.assertEqual(credit.record()["passes"], before)
        self.assertEqual(before, 1)

    def test_the_credit_is_capped(self):
        credit = bound_job(cap=0.05)
        with verification_clock.job_scope(credit):
            with verification_clock.local_verification(10_000):
                time.sleep(0.2)
        self.assertEqual(credit.seconds(), 0.05)
        self.assertEqual(
            credit.record(), dict(seconds_credited=0.05, passes=1, cap_seconds=0.05)
        )

    def test_the_hard_cap_is_600_seconds(self):
        self.assertEqual(bound_job(cap=10**9).cap_seconds, 600.0)
        self.assertEqual(bound_job(cap=-5).cap_seconds, 0.0)

    def test_the_job_meter_never_raises(self):
        credit = bound_job()
        with verification_clock.job_scope(credit):
            for _ in range(verification_clock.MAX_PASSES + 5):
                with verification_clock.local_verification(1):
                    pass
        self.assertEqual(credit.record()["passes"], verification_clock.MAX_PASSES + 5)

    def test_no_credit_for_another_job_or_an_unbound_credit(self):
        credit = bound_job(job="a" * 64)
        with verification_clock.job_scope(credit):
            with verification_clock.local_verification(5):
                time.sleep(0.05)
            self.assertGreater(verification_clock.credit_for("a" * 64), 0)
            self.assertEqual(verification_clock.credit_for("b" * 64), 0.0)
            self.assertEqual(verification_clock.credit_for(None), 0.0)
        self.assertEqual(verification_clock.credit_for("a" * 64), 0.0)
        unbound = verification_clock.JobCredit()
        with verification_clock.job_scope(unbound):
            with verification_clock.local_verification(5):
                time.sleep(0.02)
        self.assertEqual(unbound.seconds(), 0.0)
        with self.assertRaises(ValueError):
            credit.bind("c" * 64, cap_seconds=1, budget_seconds=1)

    def test_a_new_process_state_starts_at_zero(self):
        # Credit lives only in this object; nothing is persisted or loaded.
        old = bound_job()
        with verification_clock.job_scope(old):
            with verification_clock.local_verification(5):
                time.sleep(0.05)
        fresh = bound_job()
        self.assertLess(fresh.seconds(), 1)  # only what this check measured itself
        self.assertEqual(fresh.record()["passes"], 0)
        self.assertIsNone(verification_clock.current_job())


class ExternalWaitFakeClockTests(unittest.TestCase):
    """Credit never buys worker or network time (fake monotonic clock).

    Rule: a runner call fixes its end when it starts, at
    min(raw time left + credit so far, original budget - worker time used).
    So credit gained while a worker runs never lengthens that worker, and the
    sum of worker lifetimes (which contain every DNS/connect/read and every
    wait for the worker) never exceeds the original 300 s budget.
    """

    def setUp(self):
        self.clock = FakeClock()
        patcher = mock.patch.object(
            verification_clock, "time", SimpleNamespace(monotonic=self.clock)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.credit = bound_job(cap=600, budget=300)
        self.deadline = 300.0  # raw end of the job's business time

    def verify(self, seconds, files=100_000):
        with verification_clock.job_scope(self.credit):
            with verification_clock.local_verification(files):
                self.clock.advance(seconds)

    def worker(self, verify_while_running=0.0, files=100_000):
        """Start a worker now; a slow network uses its whole window."""
        started = self.clock.now
        window = self.credit.window(self.deadline - started)
        end = started + max(0.0, window)
        if verify_while_running:
            # Verification in parallel with the worker (the parent checking a
            # gate while the child waits, or pins while it parses).
            span = verification_clock.local_verification(files)
            with verification_clock.job_scope(self.credit):
                span.__enter__()
                self.clock.advance(min(verify_while_running, end - started))
                span.__exit__(None, None, None)
        self.clock.now = max(self.clock.now, end)  # waits until its fixed end
        self.credit.add_worker(end - started)
        return started, end

    def test_credit_never_lengthens_a_running_worker_or_the_worker_total(self):
        self.verify(200)
        started, end = self.worker(verify_while_running=250)
        self.assertEqual(end - started, 300)  # 100 s left + 200 s credit, fixed
        self.assertEqual(self.credit.seconds(), 450)
        # Plain "deadline + credit" would now give 300 - 500 + 450 = 250 s more.
        self.assertEqual(self.deadline - self.clock.now + self.credit.seconds(), 250)
        started2, end2 = self.worker()
        self.assertEqual(end2 - started2, 0.0)
        self.assertLessEqual((end - started) + (end2 - started2), 300)

    def test_overlap_of_worker_and_verification_is_not_credited_twice(self):
        started, end = self.worker(verify_while_running=100)
        self.assertEqual(end - started, 300)
        # This worker ended early at 100 s in reality; charge what it used.
        self.credit._worker_seconds = 100.0
        self.clock.now = 100.0
        # deadline + credit alone: 200 s left + 100 s credit = 300 s, which
        # would make 400 s of worker time; the worker budget allows 200 s.
        self.assertEqual(self.credit.window(self.deadline - self.clock.now), 200)

    def test_the_total_external_wait_stays_within_300_seconds(self):
        total = 0.0
        for _ in range(6):
            self.verify(120)
            started, end = self.worker(verify_while_running=90)
            total += end - started
        self.assertLessEqual(total, 300.0)
        self.assertEqual(self.credit.worker_left(), max(0.0, 300.0 - total))

    def test_the_runner_window_uses_the_bound_job_only(self):
        runner = make_runner()
        request = dict(job_binding_sha256="j" * 64, total_timeout_seconds=300)
        self.verify(50)
        with verification_clock.job_scope(self.credit):
            self.assertEqual(runner._window(request, 100), 150)
            self.credit.add_worker(280)
            self.assertEqual(runner._window(request, 100), 20)
            other = dict(request, job_binding_sha256="o" * 64)
            self.assertEqual(runner._window(other, 100), 100)
        self.assertEqual(runner._window(request, 100), 100)


class MarkedPassTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            source_worker_runner, "worker_configuration", identity
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_pinned_manifest_hash_in_pins_is_marked(self):
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory) / "plugins/auto-research-agent/cli"
            cli.mkdir(parents=True)
            files = {}
            for name in ("a.py", "b.py", "c.txt"):
                (cli / name).write_bytes(name.encode())
                files["cli/" + name] = sha(name.encode())
            runner = make_runner()
            runner.config.update(repo=directory, files=files)
            runner.config_sha256 = sha(canonical(runner.config))
            credit = bound_job()
            with verification_clock.job_scope(credit):
                # Fails later (no pinned module tree in a test process); the
                # manifest pass before that must already be one marked pass.
                with self.assertRaises(LauncherError):
                    runner._pins()
        self.assertEqual(credit.meter.snapshot()["passes"], 1)
        self.assertEqual(credit.meter.snapshot()["files"], 3)

    def test_the_guard_thread_credits_the_callers_job(self):
        runner = make_runner(guard_timeout=1)

        def owner_check():
            with verification_clock.local_verification(9):
                time.sleep(0.1)

        credit = bound_job()
        with verification_clock.job_scope(credit):
            runner._guard(owner_check, time.monotonic() + 30)
        self.assertGreaterEqual(credit.seconds(), 0.09)
        runner._guard(owner_check, time.monotonic() + 30)  # no job: no error
        self.assertEqual(credit.record()["passes"], 1)

    def test_the_guard_thread_credits_only_the_marked_part_once(self):
        runner = make_runner(guard_timeout=2)

        def owner_check():
            time.sleep(0.3)  # unmarked work of the check
            with verification_clock.local_verification(9):
                time.sleep(0.1)

        credit = bound_job()
        with verification_clock.job_scope(credit):
            runner._guard(owner_check, time.monotonic() + 30)
        self.assertGreaterEqual(credit.seconds(), 0.09)
        self.assertLess(credit.seconds(), 0.2)
        self.assertEqual(credit.record()["passes"], 1)

    def test_the_core_guard_replay_is_marked(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("run_manifest.json", "stage_events.jsonl", "x.jsonl"):
                (Path(directory) / name).write_bytes(b"{}")
            guard = object.__new__(pipeline._OwnedPipelineGuard)
            guard.ledger = SimpleNamespace(root=Path(directory), events=lambda: [])
            guard.expected = []

            def replay(root):
                time.sleep(0.05)
                return dict(valid=True)

            credit = bound_job()
            with mock.patch.object(pipeline, "validate_run", replay):
                with verification_clock.job_scope(credit):
                    guard._observe(full_validation=True)
        self.assertEqual(credit.meter.snapshot()["passes"], 1)
        self.assertEqual(credit.meter.snapshot()["files"], 3)
        self.assertGreaterEqual(credit.seconds(), 0.04)


class DeadlineCheckTests(unittest.TestCase):
    """deadline + credit, same codes, never past the grant's expiry."""

    def setUp(self):
        self.clock = FakeClock()
        patcher = mock.patch.object(
            verification_clock, "time", SimpleNamespace(monotonic=self.clock)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        (Path(self.dir.name) / "stage_events.jsonl").write_bytes(b"x")

    def test_cap_is_min_of_600_seconds_and_the_grant_margin(self):
        for expires, cap in ((930, 30), (900, 0), (10**6, 600)):
            with self.subTest(expires=expires):
                row = dict(
                    jobs=dict(
                        k=dict(
                            job_binding_sha256="j" * 64,
                            grant_ref="g",
                            binding=dict(deadline_at=900, reservation_seconds=300),
                        )
                    ),
                    grants=dict(g=dict(expires_at=expires)),
                )
                credit = verification_clock.JobCredit()
                with verification_clock.job_scope(credit):
                    ProjectStage1SourceService._bind_credit(row, "k")
                self.assertEqual(credit.cap_seconds, cap)
                self.assertEqual(credit.budget_seconds, 300)

    def service_check(self, now, credit):
        import json

        from research_workspace_native import project_stage1_source_service as mod

        job = dict(
            job_binding_sha256="j" * 64,
            grant_ref="g",
            request_sha256="rq",
            binding=dict(
                owner="o",
                deadline_at=900,
                journal_sha256="x",
                ledger_state_sha256="s",
                reservation_seconds=5,
            ),
            transport_request=dict(resolver_sha256="r"),
        )
        row = dict(owner="o", jobs=dict(k=job), grants=dict(g=dict(expires_at=1000)))
        state = dict(
            project_resource_reservations=dict(
                reservations=dict(
                    rq=dict(kind="stage1-source-execute", key="k", seconds=5)
                )
            )
        )
        receipt = json.dumps({"status": "saved"})
        service = object.__new__(mod.ProjectStage1SourceService)
        service.intake = mock.Mock()
        service.intake._load.return_value = state
        service.intake.db.execute.return_value = mock.Mock(
            fetchone=mock.Mock(return_value=(receipt,)),
            fetchall=mock.Mock(return_value=[(receipt,)]),
        )
        service.clock = lambda: now
        service._validate = mock.Mock(return_value=row)
        service._check_owner = mock.Mock()
        ledger = mock.Mock(
            state_hash=mock.Mock(return_value="s"), root=Path(self.dir.name)
        )
        service._current_scope = mock.Mock(return_value=(None, ledger))
        service._runner_guard = mock.Mock(return_value=mock.Mock(resolver_sha256="r"))
        with (
            mock.patch.object(mod, "run_adapter", mock.Mock()),
            mock.patch.object(
                mod,
                "resource_view",
                mock.Mock(return_value=dict(remaining=dict(source_reads=1))),
            ),
            mock.patch.object(mod, "sha", mock.Mock(return_value="x")),
        ):
            with verification_clock.job_scope(credit):
                return service._saved_job_current("p", "ref", "k")

    def test_the_service_deadline_moves_by_the_credit_but_never_past_expiry(self):
        credit = bound_job(cap=100)  # margin 1000 - 900
        with verification_clock.job_scope(credit):
            with verification_clock.local_verification(100_000):
                self.clock.advance(500)  # measured 500 s, capped at 100 s
        self.assertEqual(credit.seconds(), 100)
        for now in (950, 999.9):
            self.service_check(now, credit)
        with self.assertRaises(SessionApiError) as caught:
            self.service_check(1000, credit)  # deadline + credit == expiry
        self.assertEqual(caught.exception.code, "source-job-deadline-expired")
        with self.assertRaises(SessionApiError) as caught:
            self.service_check(950, bound_job(cap=100))  # no credit measured
        self.assertEqual(caught.exception.code, "source-job-deadline-expired")

    def test_the_pipeline_deadline_moves_by_the_credit_with_the_same_code(self):
        now = [time.time()]
        service = SimpleNamespace(clock=lambda: now[0])
        from datetime import datetime, timezone

        job = dict(
            job_binding_sha256="j" * 64,
            binding=dict(deadline_at=now[0] + 5),
            transport_request=dict(
                deadline_utc=datetime.fromtimestamp(
                    now[0] + 5, timezone.utc
                ).isoformat(),
                total_timeout_seconds=300,
            ),
        )
        credit = bound_job()
        with verification_clock.job_scope(credit):
            deadline = pipeline.SourceJobDeadline(service, job)
            end = deadline.end
            with verification_clock.local_verification(100_000):
                self.clock.advance(60)
            # Real wall/UTC clocks are still before the end; move only the
            # dispatch-local monotonic clock past `end` but within the credit.
            self.clock.now = end + 30
            with mock.patch.object(pipeline.time, "monotonic", self.clock):
                deadline.check()
                self.assertEqual(deadline.end, end)  # never moved
                self.clock.now = end + 61
                with self.assertRaises(SessionApiError) as caught:
                    deadline.check()
        self.assertEqual(
            caught.exception.code, "source-pipeline-original-deadline-expired"
        )
        self.assertEqual(caught.exception.status, 408)


class CreditProbeRunner(fixture.AuthoredReceiptRunner):
    """Authored receipt runner that does one marked local pass first."""

    def __init__(self, case, *, mark=0.3, advance=0.0):
        super().__init__(case)
        self.mark, self.advance, self.seen = mark, advance, []

    def run(self, request, output_dir, *, check_current):
        job = request["job_binding_sha256"]
        before = verification_clock.credit_for(job)
        with verification_clock.local_verification(7):
            time.sleep(self.mark)
        self.seen.append(
            dict(
                credit=verification_clock.current_job(),
                gained=verification_clock.credit_for(job) - before,
                request_meter=verification_clock.current(),
            )
        )
        result = super().run(request, output_dir, check_current=check_current)
        # The fake wall clock moves only after the receipt is written.
        self.case.now[0] += self.advance
        return result


class DispatchCreditTests(unittest.TestCase):
    """The credit is installed by dispatch_pending on every entry thread."""

    def setUp(self):
        self.case = fixture.SourceServiceTests(methodName="runTest")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def use(self, runner):
        self.case.sources.close()
        self.case.transport = runner
        self.case.sources = self.case.service(runner)
        return runner

    def saved(self, key):
        case = self.case
        return case.intake._load(case.principal, case.ref)[STORE]["jobs"][key]

    def assert_credited(self, runner, key):
        seen = runner.seen[-1]
        self.assertIsNotNone(seen["credit"])
        self.assertGreaterEqual(seen["gained"], 0.29)
        record = self.saved(key)["verification_credit"]
        self.assertEqual(set(record), {"seconds_credited", "passes", "cap_seconds"})
        self.assertGreaterEqual(record["seconds_credited"], 0.29)
        self.assertGreaterEqual(record["passes"], 1)
        self.assertEqual(record["cap_seconds"], 570)  # validity 600 - timeout 30
        # A pass outside the job, after it ended, is not credited to it.
        passes = seen["credit"].record()["passes"]
        with verification_clock.local_verification(7):
            pass
        self.assertEqual(seen["credit"].record()["passes"], passes)
        self.assertIsNone(verification_clock.current_job())

    def test_dispatcher_thread(self):
        runner = self.use(CreditProbeRunner(self.case))
        grant, _ = self.case.authorize()
        body = self.case.execute_body(grant)
        receipt = self.case.sources.execute(self.case.token, self.case.ref, body)
        dispatcher = ProjectSourceDispatcher(self.case.sources)
        try:
            dispatcher.submit_saved(
                self.case.token, self.case.ref, body["key"], receipt
            )
            worker = dispatcher._workers[(self.case.ref, body["key"])]
            worker.join(60)
            self.assertFalse(worker.is_alive())
        finally:
            dispatcher.close()
        self.assertEqual(self.saved(body["key"])["status"], "source-observation-saved")
        self.assert_credited(runner, body["key"])
        self.assertIsNone(runner.seen[-1]["request_meter"])

    def execute(self, body):
        execution = SimpleNamespace(
            _permit=lambda ref: None,
            permit={"allow_source_acquisition": True},
            _source_service=self.case.sources,
        )
        return ProjectStage1ExecutionService.execute_source(
            execution, self.case.token, self.case.ref, body
        )

    def test_cli_continue_stage1_execute_source_on_the_callers_thread(self):
        # The CLI's continue_stage1 runs execute_source on its own (main)
        # thread: no request meter, no job until dispatch_pending binds one.
        runner = self.use(CreditProbeRunner(self.case))
        grant, _ = self.case.authorize()
        body = self.case.execute_body(grant)
        self.assertIsNone(verification_clock.current())
        self.execute(body)
        self.assertEqual(self.saved(body["key"])["status"], "source-observation-saved")
        self.assert_credited(runner, body["key"])

    def test_http_request_thread(self):
        # SessionHttpServer.process_request_thread runs each request under its
        # own RequestDeadline meter; no socket server is started here.
        runner = self.use(CreditProbeRunner(self.case))
        grant, _ = self.case.authorize()
        body = self.case.execute_body(grant)
        request = RequestDeadline(30)
        failure = []

        def handle():
            try:
                with verification_clock.metering(request.meter):
                    self.execute(body)
            except BaseException as error:  # reported below
                failure.append(error)

        thread = threading.Thread(target=handle)
        thread.start()
        thread.join(60)
        self.assertEqual(failure, [])
        self.assertEqual(self.saved(body["key"])["status"], "source-observation-saved")
        self.assert_credited(runner, body["key"])
        # The request meter keeps measuring this thread's passes as before.
        self.assertIs(runner.seen[-1]["request_meter"], request.meter)
        self.assertGreaterEqual(request.meter.snapshot()["passes"], 1)

    def queued_late(self, overrun):
        # The probe moves the fake wall clock past the deadline by `overrun`
        # after its marked 0.3 s pass and after the receipt is written.
        runner = self.use(CreditProbeRunner(self.case))
        grant, _ = self.case.authorize()
        body = self.case.execute_body(grant)
        self.case.sources.execute(self.case.token, self.case.ref, body)
        job = self.saved(body["key"])
        runner.advance = job["binding"]["deadline_at"] - self.case.now[0] + overrun
        return runner, body

    def test_overrun_within_the_credit_is_saved(self):
        runner, body = self.queued_late(0.05)
        self.case.sources.dispatch_pending(self.case.token, self.case.ref, body["key"])
        self.assertEqual(self.saved(body["key"])["status"], "source-observation-saved")
        self.assert_credited(runner, body["key"])

    def test_overrun_beyond_the_credit_is_execution_unknown_with_the_same_code(self):
        _runner, body = self.queued_late(120)
        self.case.sources.dispatch_pending(self.case.token, self.case.ref, body["key"])
        saved = self.saved(body["key"])
        self.assertEqual(saved["status"], "execution-unknown")
        self.assertEqual(saved["failure"]["reason"], "source-job-deadline-expired")
        self.assertIs(saved["result"], None)  # the late result is not adopted
        self.assertLess(saved["verification_credit"]["seconds_credited"], 120)

    def test_the_saved_record_is_never_read_and_a_restart_starts_at_zero(self):
        runner = self.use(CreditProbeRunner(self.case))
        grant, _ = self.case.authorize()
        body = self.case.execute_body(grant)
        self.case.sources.execute(self.case.token, self.case.ref, body)
        self.case.sources.dispatch_pending(self.case.token, self.case.ref, body["key"])
        self.assertGreater(
            self.saved(body["key"])["verification_credit"]["seconds_credited"], 0
        )
        self.assertTrue(runner.calls)
        # Overstate the saved record through the normal write path.
        self.case.sources._change_job(
            self.case.principal,
            self.case.ref,
            body["key"],
            "test-overstated-credit",
            lambda job, _state: job.update(
                verification_credit=dict(
                    seconds_credited=10**6, passes=10**6, cap_seconds=600
                )
            ),
            require_owner=False,
        )
        job = self.saved(body["key"])
        self.assertEqual(job["verification_credit"]["seconds_credited"], 10**6)
        self.case.now[0] = job["binding"]["deadline_at"] + 1
        # A restarted process has only a fresh credit (or none at all); the
        # saved record does not move the deadline in either case.
        fresh = verification_clock.JobCredit()
        fresh.bind(
            job["job_binding_sha256"],
            cap_seconds=600,
            budget_seconds=job["binding"]["reservation_seconds"],
        )
        for scope in (verification_clock.job_scope(fresh), contextlib.nullcontext()):
            with scope, self.assertRaises(SessionApiError) as caught:
                with self.case.intake._lock:
                    self.case.sources._saved_job_current(
                        self.case.principal, self.case.ref, body["key"]
                    )
            self.assertEqual(caught.exception.code, "source-job-deadline-expired")
        self.assertLess(fresh.seconds(), 1)  # only what this check measured itself

    def test_malformed_grant_data_keeps_the_original_terminal_refusal(self):
        # Before the credit change a grant whose expiry is not a number made
        # the pre-dispatch check raise TypeError: the job ended
        # execution-unknown with the generic pre-dispatch code. Binding the
        # credit must not turn that into an exception that leaves it queued.
        runner = self.use(CreditProbeRunner(self.case))
        grant, _ = self.case.authorize()
        body = self.case.execute_body(grant)
        self.case.sources.execute(self.case.token, self.case.ref, body)

        def corrupt(job, state):
            state[STORE]["grants"][job["grant_ref"]]["expires_at"] = "not-a-time"

        self.case.sources._change_job(
            self.case.principal,
            self.case.ref,
            body["key"],
            "test-corrupt-grant",
            corrupt,
            require_owner=False,
        )
        result = self.case.sources.dispatch_pending(
            self.case.token, self.case.ref, body["key"]
        )
        self.assertEqual(result["saved_status"], "execution-unknown")
        self.assertEqual(result["failure"], {"code": "source-pre-dispatch-refused"})
        self.assertEqual(runner.calls, [])
        self.assertNotIn("verification_credit", self.saved(body["key"]))

    def test_only_the_audit_write_names_the_saved_field(self):
        cli = PLUGIN / "cli"
        uses = []
        for path in cli.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for number, line in enumerate(text.splitlines(), 1):
                if "verification_credit" in line:
                    uses.append((path.relative_to(cli).as_posix(), line.strip()))
        self.assertEqual(
            uses,
            [
                (
                    "research_workspace_native/project_stage1_source_service.py",
                    'job["verification_credit"] = credit.record()',
                )
            ],
        )


class RunnerWorkerChargeStructureTests(unittest.TestCase):
    """The worker lifetime is charged from launch to exit (or reaping)."""

    @classmethod
    def setUpClass(cls):
        tree = ast.parse(
            Path(source_worker_runner.__file__).read_text(encoding="utf-8")
        )
        cls.run_fn = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_run"
        )
        cls.lines = [
            (ast.unparse(node).split("\n")[0], node.lineno)
            for node in ast.walk(cls.run_fn)
            if isinstance(node, ast.stmt)
        ]

    def line(self, text):
        found = [n for t, n in self.lines if t.startswith(text)]
        self.assertTrue(found, text)
        return found

    def test_a_worker_that_fails_to_start_still_uses_the_worker_budget(self):
        runner = make_runner(guard_timeout=1)
        with tempfile.TemporaryDirectory() as directory:
            runner.config.update(
                repo=directory,
                git_executable=str(Path(directory) / "git.exe"),
                interpreter=str(Path(directory) / "python.exe"),
            )
            runner.config_sha256 = sha(canonical(runner.config))
            runner._pins = lambda: None
            control = Path(directory) / "w-control"
            control.mkdir()
            request = dict(
                job_binding_sha256="j" * 64,
                deadline_utc="2099-01-01T00:00:00+00:00",
            )

            def slow_failed_launch(*args, **kwargs):
                time.sleep(0.2)
                raise OSError("launch refused")

            credit = bound_job(budget=300)
            with (
                mock.patch.object(
                    source_worker_runner, "worker_configuration", identity
                ),
                mock.patch.dict(source_worker_runner.os.environ, SystemRoot=directory),
                mock.patch.object(
                    source_worker_runner.WindowsJobProcess,
                    "launch",
                    slow_failed_launch,
                ),
                verification_clock.job_scope(credit),
            ):
                end = time.monotonic() + 60
                with self.assertRaises(OSError):
                    runner._run(
                        request,
                        Path(directory) / "out",
                        control,
                        lambda: None,
                        end - 1,
                        end,
                    )
        used = 300 - credit.worker_left()
        self.assertGreaterEqual(used, 0.15)  # Windows clock tick is ~15.6 ms
        self.assertLess(used, 5)
        self.assertEqual(credit.seconds(), 0.0)  # worker time is never credit

    def test_launch_exit_and_cleanup_order(self):
        started = self.line("worker_started.append(time.monotonic())")[0]
        launch = self.line("process = WindowsJobProcess.launch(")[0]
        charges = sorted(self.line("charge_worker()"))
        exit_failed = self.line(
            "require(process.poll() == 0, 'source-worker-terminal-exit-failed')"
        )[0]
        cleanup = self.line("row['cleanup'] = process.cleanup(end)")[0]
        self.assertLess(started, launch)
        self.assertEqual(len(charges), 2)
        self.assertLess(charges[0], exit_failed)
        self.assertGreater(charges[1], cleanup)


if __name__ == "__main__":
    unittest.main()
