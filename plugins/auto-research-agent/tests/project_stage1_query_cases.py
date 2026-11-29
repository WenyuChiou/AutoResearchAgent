"""Real project/compiler/Core/query receipts; SDK probe/backend are mocked."""

from copy import deepcopy
import json
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

from planned_query_fixture import QueryCase, get_source_proof
from research_workspace_native.project_intake import ProjectIntakeService
from research_workspace_native.project_stage1 import ProjectStage1Service
from research_workspace_native.project_stage1_queries import ProjectStage1QueryService
from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import canonical, sha
from stage1_ledger.validation import validate_run
from stage1_retrieval.runtime_identity import verify_identity
from research_workspace_native.project_contract import project_view
from test_workspace_project_intake import (
    authenticate,
    bound_body,
    compile_body,
    submit_body,
)


class ProjectQueryCases(QueryCase):
    def setUp(self):
        super().setUp()
        self.intake = ProjectIntakeService(self.root / "p", authenticate=authenticate)
        self.addCleanup(self.intake.close)
        self.stage1 = ProjectStage1Service(self.intake, limit=3)
        self.queries = self.bridge()
        view = self.intake.create(
            "alice-token",
            dict(key="create", topic="RL traffic control with robust validation"),
        )
        self.ref = view["project_ref"]
        current = self.intake.read("alice-token", self.ref)
        body = submit_body(current)
        body["budgets"].update(seconds=100, search_calls=2, rounds=1)
        body["consent"]["external_search"] = True
        self.intake.submit("alice-token", self.ref, body)
        self.intake.compile(
            "alice-token",
            self.ref,
            compile_body(self.intake.read("alice-token", self.ref)),
        )

    def bridge(self, *, admit=lambda event: True):
        proof = get_source_proof()
        service = ProjectStage1QueryService(
            self.stage1,
            runtime_pin=self.pin,
            execution_source_root=proof["repo"],
            execution_source_sha256=sha(canonical(proof["files"])),
            verify_source=lambda _: get_source_proof(),
            admit=admit,
            caps=dict(
                max_attempts=2,
                max_reserved_seconds=100,
                max_results=3,
                validity_seconds=600,
            ),
            backends=["openalex"],
        )
        self.addCleanup(service.close)
        return service

    def body(self, field, key, *, authorize=False):
        offer = self.queries.read("alice-token", self.ref)[field]
        result = dict(
            bound_body(self.intake.read("alice-token", self.ref), key),
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            confirmed=True,
        )
        if authorize:
            result["user_input"] = (
                "Authorize two OpenAlex attempts, no source or model calls."
            )
        return result

    def authorize(self):
        body = self.body("authorization_offer", "authorization", authorize=True)
        receipt = self.queries.authorize("alice-token", self.ref, body)
        return body, receipt

    def bootstrap(self):
        body = self.body("bootstrap_offer", "bootstrap")
        with patch(
            "stage1_retrieval.runtime_identity.verify_identity",
            side_effect=lambda pin, **kw: verify_identity(pin),
        ) as probe:
            receipt = self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
            self.assertFalse(self.queries.workers[self.ref].is_alive())
        view = self.queries.read("alice-token", self.ref)
        self.assertEqual(view["jobs"][0]["status"], "completed", view)
        self.assertTrue(
            any(call.kwargs.get("probe") is True for call in probe.call_args_list)
        )
        return body, receipt, view

    def test_authorization_and_all_gets_never_probe_create_or_search(self):
        with (
            patch(
                "stage1_retrieval.runtime_identity.capture_identity",
                side_effect=AssertionError("probe"),
            ),
            patch.object(
                type(self.stage1),
                "initialize",
                side_effect=AssertionError("initialize"),
            ),
            patch(
                "stage1_retrieval.runner.execute", side_effect=AssertionError("execute")
            ),
        ):
            view = self.queries.read("alice-token", self.ref)
            self.assertEqual(view["status"], "permission-required")
            body, receipt = self.authorize()
            repeated = self.queries.authorize("alice-token", self.ref, body)
            self.assertEqual(repeated["permit_sha256"], receipt["permit_sha256"])
            self.assertTrue(repeated["replayed"])
            self.assertEqual(
                self.queries.read("alice-token", self.ref)["budget"],
                dict(attempts=0, probes=0, seconds=0),
            )
            self.assertFalse(view["source_acquisition"])
            self.assertFalse(view["model_execution"])

    def test_live_bootstrap_preserves_offline_and_uses_original_integer_brief(self):
        offer = self.stage1.read("alice-token", self.ref)["initialization_offer"]
        body = dict(
            bound_body(self.intake.read("alice-token", self.ref), "offline"),
            offer_ref=offer["offer_ref"],
            offer_sha256=offer["offer_sha256"],
            confirmed=True,
        )
        old = self.stage1.initialize("alice-token", self.ref, body)
        self.authorize()
        bootstrap_body, _, view = self.bootstrap()
        state = self.intake._load("alice", self.ref)
        self.assertIn(old["run_ref"], state["stage1_runs"])
        self.assertNotIn("registration", view["jobs"][0])
        job = next(iter(state["stage1_query_jobs"].values()))
        self.assertEqual(
            job["registration"]["input_version"],
            self.intake.binding(self.ref)["brief_sha256"],
        )
        self.assertEqual(job["registration"]["project_input_version"], 1)
        run = state["stage1_runs"][state["stage1_active"]]
        self.assertTrue(validate_run(self.intake._path(self.ref, run["path"]))["valid"])
        self.assertEqual(
            self.stage1.read("alice-token", self.ref)["stage1_status"],
            "query-ledger-active",
        )
        with patch(
            "stage1_retrieval.runtime_identity.capture_identity",
            side_effect=AssertionError("reprobe"),
        ):
            replay = self.queries.bootstrap("alice-token", self.ref, bootstrap_body)
            self.assertTrue(replay["replayed"])
        self.assertEqual(view["budget"], dict(probes=1, attempts=0, seconds=30))

    def test_real_runner_capture_import_extract_then_owned_checkpoint_and_reopen(self):
        self.authorize()
        self.bootstrap()
        request = self.body("query_offer", "query")
        with self.fake_runner(), self.no_probe():
            queued = self.queries.execute("alice-token", self.ref, request)
            self.queries.services[self.ref]._workers[self.ref].join(30)
        service = self.queries.services[self.ref]
        action = service.get_action("alice-token", self.ref, queued["query_action_key"])
        self.assertEqual(action["status"], "completed", action)
        self.assertTrue(action["result"]["execution_ref"])
        self.assertEqual(len(self.children), 1)
        stage_view = self.stage1.read("alice-token", self.ref)
        self.assertGreater(stage_view["ledger"]["counts"]["works"], 0)
        checkpoint_body = dict(
            bound_body(self.intake.read("alice-token", self.ref), "checkpoint"),
            ledger_state_sha256=stage_view["ledger"]["state_sha256"],
            confirmed=True,
        )
        self.stage1.checkpoint("alice-token", self.ref, checkpoint_body)
        self.assertIsNotNone(self.queries.read("alice-token", self.ref)["query_offer"])
        self.queries.close()
        self.stage1.query_service = None
        self.intake.close()
        self.intake = ProjectIntakeService(self.root / "p", authenticate=authenticate)
        self.addCleanup(self.intake.close)
        self.stage1 = ProjectStage1Service(self.intake, limit=3)
        self.queries = self.bridge()
        with (
            patch(
                "stage1_retrieval.runtime_identity.capture_identity",
                side_effect=AssertionError("reprobe"),
            ),
            patch(
                "stage1_retrieval.runner.execute", side_effect=AssertionError("rerun")
            ),
        ):
            self.assertEqual(
                self.queries.read("alice-token", self.ref)["status"],
                "owner-reopen-required",
            )
            self.queries.restore_owner(
                "alice-token", self.ref, self.body("owner_offer", "restore")
            )
            replay = self.queries.execute("alice-token", self.ref, request)
            self.assertTrue(replay["replayed"])
            self.assertEqual(
                self.queries.read("alice-token", self.ref)["budget"],
                dict(probes=1, attempts=1, seconds=62),
            )
        self.assertEqual(len(self.children), 1)

    def test_fractional_runtime_timeout_keeps_exact_reservation_history(self):
        self.pin["timeout_seconds"] = 2.5
        self.queries.config["pin"]["timeout_seconds"] = 2.5
        self.authorize()
        self.bootstrap()
        state = self.intake._load("alice", self.ref)
        registration = next(iter(state["stage1_query_jobs"].values()))["registration"]
        derived = json.loads(Path(registration["permit_path"]).read_bytes())
        self.assertEqual(derived["timeout_seconds"], 3)
        self.assertEqual(self.queries.config["pin"]["timeout_seconds"], 2.5)
        request = self.body("query_offer", "fractional-timeout")
        with self.fake_runner(), self.no_probe():
            queued = self.queries.execute("alice-token", self.ref, request)
            self.queries.services[self.ref]._workers[self.ref].join(30)
        action = self.queries.services[self.ref].get_action(
            "alice-token", self.ref, queued["query_action_key"]
        )
        self.assertEqual(action["status"], "completed", action)
        self.assertEqual(
            self.queries.read("alice-token", self.ref)["budget"],
            dict(probes=1, attempts=1, seconds=62.5),
        )
        with self.no_probe():
            self.assertTrue(
                self.queries.execute("alice-token", self.ref, request)["replayed"]
            )
        self.assertEqual(len(self.children), 1)

    def test_unknown_bootstrap_retains_budget_and_same_key_no_second_probe(self):
        self.authorize()
        body = self.body("bootstrap_offer", "bootstrap")
        with patch(
            "stage1_retrieval.runtime_identity.verify_identity",
            side_effect=RuntimeError("probe result unobserved"),
        ) as probe:
            self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
        view = self.queries.read("alice-token", self.ref)
        self.assertEqual(view["jobs"][0]["status"], "execution-unknown", view)
        self.assertEqual(probe.call_count, 1)
        with patch(
            "stage1_retrieval.runtime_identity.verify_identity",
            side_effect=AssertionError("repeat"),
        ):
            self.assertTrue(
                self.queries.bootstrap("alice-token", self.ref, body)["replayed"]
            )
        self.assertEqual(view["budget"]["seconds"], 30)
        self.assertIsNone(view["bootstrap_offer"])

    def test_admission_settings_drift_prevents_probe_and_retains_reserved_attempt(self):
        self.authorize()
        body = self.body("bootstrap_offer", "bootstrap")

        def drift(event):
            with self.intake._lock:
                state = self.intake._load("alice", self.ref)
                state["settings"]["resource_envelope"] += " changed"
                self.intake._save(state, "test-settings-drift", event)
            return True

        self.queries.admit = drift
        with patch(
            "stage1_retrieval.runtime_identity.capture_identity",
            side_effect=AssertionError("probe"),
        ):
            self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
        view = self.queries.read("alice-token", self.ref)
        self.assertEqual(view["jobs"][0]["status"], "refused-known-unsent", view)
        self.assertEqual(view["budget"]["seconds"], 30)

    def test_caller_paths_changed_payload_and_other_project_are_rejected(self):
        body = self.body("authorization_offer", "authorization", authorize=True)
        with self.assertRaises(SessionApiError):
            self.queries.authorize(
                "alice-token", self.ref, dict(body, permit_path="C:/fake")
            )
        self.queries.authorize("alice-token", self.ref, body)
        changed = deepcopy(body)
        changed["user_input"] += " changed"
        with self.assertRaisesRegex(SessionApiError, "idempotency"):
            self.queries.authorize("alice-token", self.ref, changed)
        with self.assertRaises(SessionApiError):
            self.queries.read("bob-token", self.ref)

    def test_expired_seal_restores_history_owner_but_refuses_new_search(self):
        self.authorize()
        self.bootstrap()
        expires = self.intake._load("alice", self.ref)["stage1_query_authorization"][
            "permit"
        ]["expires_at_unix"]
        self.queries.close()
        self.stage1.query_service = None
        self.intake.close()
        self.intake = ProjectIntakeService(self.root / "p", authenticate=authenticate)
        self.addCleanup(self.intake.close)
        self.stage1 = ProjectStage1Service(self.intake, limit=3)
        self.queries = self.bridge()
        with (
            patch(
                "research_workspace_native.project_query_permit.time.time",
                return_value=expires + 1,
            ),
            self.no_probe(),
        ):
            view = self.queries.read("alice-token", self.ref)
            self.assertFalse(view["execution_authorized"])
            self.assertIsNotNone(view["owner_offer"])
            self.queries.restore_owner(
                "alice-token", self.ref, self.body("owner_offer", "restore-expired")
            )
            view = self.queries.read("alice-token", self.ref)
            self.assertIsNone(view["query_offer"])
            stage = self.stage1.read("alice-token", self.ref)
            self.stage1.checkpoint(
                "alice-token",
                self.ref,
                dict(
                    bound_body(
                        self.intake.read("alice-token", self.ref), "expired-checkpoint"
                    ),
                    ledger_state_sha256=stage["ledger"]["state_sha256"],
                    confirmed=True,
                ),
            )
        self.assertEqual(
            self.queries.read("alice-token", self.ref)["budget"]["attempts"], 0
        )

    def test_runtime_config_drift_in_admission_is_refused_before_probe(self):
        self.authorize()
        body = self.body("bootstrap_offer", "config-drift")

        def drift(event):
            config = Path(self.pin["config"]["path"])
            config.write_bytes(config.read_bytes() + b" ")
            return True

        self.queries.admit = drift
        with patch(
            "stage1_retrieval.runtime_identity.capture_identity",
            side_effect=AssertionError("probe"),
        ):
            self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
        self.assertEqual(
            self.queries.read("alice-token", self.ref)["jobs"][0]["status"],
            "refused-known-unsent",
        )

    def test_unobserved_bootstrap_after_true_store_reopen_remains_unknown(self):
        self.authorize()
        body = self.body("bootstrap_offer", "lost-dispatch")

        class DormantThread:
            def __init__(self, **kwargs):
                pass

            def start(self):
                pass

            def is_alive(self):
                return False

            def join(self, timeout):
                pass

        with patch(
            "research_workspace_native.project_stage1_queries.threading",
            SimpleNamespace(Thread=DormantThread),
        ):
            self.queries.bootstrap("alice-token", self.ref, body)
        self.queries.workers.clear()
        self.queries.close()
        self.stage1.query_service = None
        self.intake.close()
        self.intake = ProjectIntakeService(self.root / "p", authenticate=authenticate)
        self.addCleanup(self.intake.close)
        self.stage1 = ProjectStage1Service(self.intake, limit=3)
        self.queries = self.bridge()
        with self.no_probe():
            view = self.queries.read("alice-token", self.ref)
            self.assertEqual(view["jobs"][0]["saved_status"], "dispatch-unobserved")
            self.assertEqual(view["jobs"][0]["status"], "execution-unknown")
            self.assertIsNone(view["bootstrap_offer"])
            self.assertTrue(
                self.queries.bootstrap("alice-token", self.ref, body)["replayed"]
            )
            projection = project_view(
                self.intake, "alice-token", self.ref, stage1=self.stage1
            )
            self.assertFalse(projection["stages"]["1"]["accepted"])
            self.assertIsNone(
                projection["stages"]["1"]["metrics"]["actual_search_calls"]["value"]
            )
            self.assertEqual(
                projection["stages"]["1"]["metrics"]["search_seconds_reserved"][
                    "value"
                ],
                30,
            )

    def test_last_source_callback_cannot_widen_caps_before_probe(self):
        self.authorize()
        body = self.body("bootstrap_offer", "source-caps-drift")
        calls = []

        def drift(event):
            calls.append(event)
            if len(calls) == 2:
                self.queries.config["caps"]["max_attempts"] += 1
            return get_source_proof()

        self.queries.verify_source = drift
        with patch(
            "stage1_retrieval.runtime_identity.capture_identity",
            side_effect=AssertionError("probe"),
        ):
            self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            self.queries.read("alice-token", self.ref)["jobs"][0]["status"],
            "refused-known-unsent",
        )

    def test_saved_package_production_keeps_ledger_frontier_without_inner_mutation(
        self,
    ):
        self.authorize()
        self.bootstrap()
        state = self.intake._load("alice", self.ref)
        run, ledger, _ = self.stage1._ledger(state, self.intake.binding(self.ref))
        before = self.queries.saved_frontier(self.ref)
        output = self.root / "saved-only-package-marker.txt"
        with self.no_probe():
            result = self.queries.produce_saved(
                self.ref,
                state,
                run,
                ledger,
                lambda owned: (
                    output.write_text(owned.root.as_posix(), encoding="utf8"),
                    {"saved": True},
                )[1],
            )
        self.assertEqual(result, {"saved": True})
        self.assertEqual(self.queries.saved_frontier(self.ref), before)
        self.assertEqual(
            self.queries.services[self.ref].view("alice-token", self.ref)["history"], []
        )

    # Saved probe deadline counts external actions only; local verification
    # has its own file-count budget (stage1_retrieval.verification_clock).
    def _timed_bootstrap(
        self,
        key,
        *,
        verify_seconds=0,
        admit_seconds=0,
        limits=None,
        on_verify=None,
        lock_wait=0,
        lock_waits=None,
        replay_seconds=0,
    ):
        from contextlib import ExitStack
        from time import time as wall_time

        from stage1_retrieval import runtime_identity
        from stage1_retrieval import verification_clock

        self.authorize()
        body = self.body("bootstrap_offer", key)
        clock = SimpleNamespace(now=wall_time(), phases=[], body=body)
        fake = SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now)
        # The fixture runtime has 2 files, the real one about 13,696; scale the
        # per-file allowance so a 4 s fake pass matches a real pass's ratio.
        limits = dict(dict(PER_FILE_SECONDS=2.0), **(limits or {}))
        original_tree = runtime_identity.tree_files

        def slow_tree(*args, **kwargs):
            clock.now += verify_seconds  # inside a metered verification pass
            if on_verify is not None:
                on_verify(clock)
            return original_tree(*args, **kwargs)

        def admit(event):
            clock.phases.append(event["phase"])
            if event["phase"] == "after-bootstrap-probe":
                clock.now += admit_seconds  # an external, unmetered action
            return True

        self.queries.admit = admit
        with ExitStack() as stack:
            stack.enter_context(
                patch("research_workspace_native.project_stage1_queries.time", fake)
            )
            stack.enter_context(patch.object(verification_clock, "time", fake))
            for name, value in limits.items():
                stack.enter_context(patch.object(verification_clock, name, value))
            stack.enter_context(patch.object(runtime_identity, "tree_files", slow_tree))
            if lock_wait or lock_waits:
                # Worker lock acquisitions wait behind the queuing request and
                # project reads (each holding the lock through its own
                # verification). Keys are the worker's acquisition order.
                stack.enter_context(
                    patch.object(
                        self.intake,
                        "_lock",
                        _SlowLock(
                            self.intake._lock, clock, lock_waits or {0: lock_wait}
                        ),
                    )
                )
            if replay_seconds:
                from research_workspace_native import project_stage1_queries as psq

                real_replay = psq.validate_run

                def slow_replay(root):
                    clock.now += replay_seconds  # a slow local ledger replay
                    return real_replay(root)

                stack.enter_context(patch.object(psq, "validate_run", slow_replay))
            stack.enter_context(
                patch(
                    "stage1_retrieval.runtime_identity.verify_identity",
                    side_effect=lambda pin, **kw: verify_identity(pin),
                )
            )
            start = clock.now
            self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
            self.assertFalse(self.queries.workers[self.ref].is_alive())
            elapsed = clock.now - start
        state = self.intake._load("alice", self.ref)
        job = next(iter(state["stage1_query_jobs"].values()))
        return job, state, elapsed, clock

    def assert_not_activated(self, state):
        self.assertIsNone(state.get("stage1_active"))
        self.assertEqual(state.get("stage1_runs", {}), {})
        self.assertNotIn(self.ref, self.queries.services)

    def test_bootstrap_long_local_verification_does_not_spend_probe_deadline(self):
        job, state, elapsed, clock = self._timed_bootstrap(
            "slow-verification", verify_seconds=4
        )
        self.assertEqual(job["status"], "completed", job)
        self.assertGreater(elapsed, 40)  # > the 30 s saved probe deadline
        self.assertEqual(
            clock.phases,
            [
                "before-bootstrap-probe",
                "after-bootstrap-probe",
                "before-bootstrap-commit",
            ],
        )
        self.assertEqual(
            state["stage1_active"], "stage1-live-" + job["request_sha256"][:24]
        )

    def test_bootstrap_slow_external_action_still_expires(self):
        job, state, _, _ = self._timed_bootstrap("slow-action", admit_seconds=31)
        self.assertEqual(job["status"], "execution-unknown")
        self.assertEqual(
            job["error"]["code"], "project-query-bootstrap-replay-or-deadline"
        )
        self.assert_not_activated(state)

    def test_bootstrap_verification_over_its_own_budget_fails_distinctly(self):
        job, state, _, clock = self._timed_bootstrap(
            "verification-budget",
            verify_seconds=1,
            limits=dict(BASE_SECONDS=0, PASS_SECONDS=0, PER_FILE_SECONDS=0),
        )
        self.assertEqual(job["status"], "refused-known-unsent")
        self.assertEqual(job["error"]["code"], "local-verification-budget-exceeded")
        self.assert_not_activated(state)
        self.assertTrue(
            self.queries.bootstrap("alice-token", self.ref, clock.body)["replayed"]
        )

    def test_bootstrap_runtime_change_during_callback_is_refused_by_next_pass(self):
        entry = Path(self.pin["code_identity"]["entry"])

        def change_runtime(clock):
            if clock.phases == ["before-bootstrap-probe", "after-bootstrap-probe"]:
                entry.write_bytes(b"raise RuntimeError('changed after admission')\n")

        job, state, _, _ = self._timed_bootstrap(
            "runtime-change", verify_seconds=4, on_verify=change_runtime
        )
        self.assertEqual(job["status"], "execution-unknown")
        self.assertEqual(job["error"]["type"], "LedgerError")
        self.assert_not_activated(state)

    def test_bootstrap_permit_expiry_stays_hard_during_verification(self):
        def jump_past_expiry(clock):
            if clock.phases == ["before-bootstrap-probe", "after-bootstrap-probe"]:
                saved = self.intake._load("alice", self.ref)
                permit = saved["stage1_query_authorization"]["permit"]
                clock.now = max(clock.now, permit["expires_at_unix"] + 1)

        job, state, _, _ = self._timed_bootstrap(
            "hard-expiry",
            limits=dict(
                PER_FILE_SECONDS=10.0, MAX_SECONDS=100000.0
            ),  # allowance > jump
            on_verify=jump_past_expiry,
        )
        self.assertEqual(job["status"], "execution-unknown")
        self.assertIn(
            job["error"]["code"],
            {
                "project-query-bootstrap-replay-or-deadline",
                "project-query-bootstrap-expired",
            },
        )
        self.assert_not_activated(state)

    def test_bootstrap_waiting_for_the_project_lock_does_not_spend_probe_deadline(
        self,
    ):
        job, state, elapsed, _ = self._timed_bootstrap("lock-wait", lock_wait=35)
        self.assertEqual(job["status"], "completed", job)
        self.assertGreaterEqual(elapsed, 35)  # > the 30 s saved probe deadline
        self.assertEqual(
            state["stage1_active"], "stage1-live-" + job["request_sha256"][:24]
        )

    def test_bootstrap_lock_wait_excluded_at_most_one_probe_window(self):
        job, state, _, _ = self._timed_bootstrap("lock-wait-cap", lock_wait=61)
        self.assertEqual(job["status"], "refused-known-unsent")
        self.assertEqual(job["error"]["code"], "project-query-bootstrap-expired")
        self.assert_not_activated(state)

    def test_bootstrap_lock_waits_accumulate_across_acquisitions(self):
        # 5 s at the first acquisition plus 32 s at the first lock of the
        # after-probe guard (outermost acquisition 7): 37 s in all; counting
        # only the first wait would still expire.
        job, state, elapsed, _ = self._timed_bootstrap(
            "lock-wait-accumulates", lock_waits={0: 5, 7: 32}
        )
        self.assertEqual(job["status"], "completed", job)
        self.assertGreaterEqual(elapsed, 37)
        self.assertEqual(
            state["stage1_active"], "stage1-live-" + job["request_sha256"][:24]
        )

    def test_bootstrap_repeated_lock_waits_stop_counting_at_the_cap(self):
        # 35 s + 30 s of waits: only 30 s is skipped, 35 s stays on the clock.
        job, state, _, _ = self._timed_bootstrap(
            "lock-wait-repeated-cap", lock_waits={0: 35, 7: 30}
        )
        self.assertEqual(job["status"], "execution-unknown")
        self.assertEqual(
            job["error"]["code"], "project-query-bootstrap-replay-or-deadline"
        )
        self.assert_not_activated(state)

    def test_bootstrap_lock_wait_never_crosses_permit_expiry(self):
        from research_workspace_native import project_stage1_queries as psq

        def past_expiry(clock):
            saved = self.intake._load("alice", self.ref)
            permit = saved["stage1_query_authorization"]["permit"]
            return max(0.0, permit["expires_at_unix"] + 1 - clock.now)

        # Every wait is skipped (cap lifted), so only the hard permit expiry
        # can refuse this job.
        with patch.object(psq, "BOOTSTRAP_LOCK_WAIT_CAP_SECONDS", 10.0**9):
            job, state, _, _ = self._timed_bootstrap(
                "lock-wait-permit-expiry", lock_waits={7: past_expiry}
            )
        self.assertEqual(job["status"], "execution-unknown")
        self.assertIn(
            job["error"]["code"],
            {
                "project-query-bootstrap-replay-or-deadline",
                "project-query-bootstrap-expired",
            },
        )
        self.assert_not_activated(state)

    def test_bootstrap_slow_ledger_replay_is_local_verification(self):
        job, state, elapsed, _ = self._timed_bootstrap(
            "slow-replay",
            replay_seconds=31,
            limits=dict(PER_FILE_SECONDS=10.0),
        )
        self.assertEqual(job["status"], "completed", job)
        self.assertGreaterEqual(elapsed, 31)
        self.assertEqual(
            state["stage1_active"], "stage1-live-" + job["request_sha256"][:24]
        )

    def test_bootstrap_last_callback_deadline_is_unknown_and_does_not_activate(self):
        self._late_bootstrap("callback")

    def test_bootstrap_late_sqlite_write_rolls_back_activation(self):
        self._late_bootstrap("sqlite")

    def _late_bootstrap(self, phase):
        from time import time as wall_time

        self.authorize()
        body = self.body("bootstrap_offer", "late-bootstrap-commit")
        clock = SimpleNamespace(now=wall_time())

        def late_commit(event):
            if phase == "callback" and event["phase"] == "before-bootstrap-commit":
                state = self.intake._load("alice", self.ref)
                job = next(iter(state["stage1_query_jobs"].values()))
                clock.now = job["deadline_unix"] + 1
            return True

        original_save = self.intake._save

        def late_save(state, kind, payload):
            if (
                phase == "sqlite"
                and kind == "stage1-query-bootstrap-observation"
                and payload.get("status") == "completed"
            ):
                job = next(iter(state["stage1_query_jobs"].values()))
                clock.now = job["deadline_unix"] + 1
            return original_save(state, kind, payload)

        self.queries.admit = late_commit
        with (
            patch(
                "research_workspace_native.project_stage1_queries.time",
                SimpleNamespace(time=lambda: clock.now),
            ),
            # One controlled clock: real verification time must not offset the
            # 1 s overrun this test injects through a callback or a write.
            patch(
                "stage1_retrieval.verification_clock.time",
                SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now),
            ),
            patch(
                "stage1_retrieval.runtime_identity.verify_identity",
                side_effect=lambda pin, **kw: verify_identity(pin),
            ) as probe,
            patch.object(self.intake, "_save", side_effect=late_save),
        ):
            self.queries.bootstrap("alice-token", self.ref, body)
            self.queries.workers[self.ref].join(30)
            self.assertFalse(self.queries.workers[self.ref].is_alive())
            view = self.queries.read("alice-token", self.ref)
            self.assertEqual(view["jobs"][0]["status"], "execution-unknown")
            self.assertEqual(
                view["jobs"][0]["error"]["code"], "project-query-bootstrap-expired"
            )
            self.assertIsNone(view["query_offer"])
            state = self.intake._load("alice", self.ref)
            self.assertIsNone(state.get("stage1_active"))
            self.assertEqual(state.get("stage1_runs", {}), {})
            self.assertNotIn(self.ref, self.queries.services)
            calls_before_replay = probe.call_count
            self.assertTrue(
                self.queries.bootstrap("alice-token", self.ref, body)["replayed"]
            )
            self.assertEqual(probe.call_count, calls_before_replay)
            self.assertEqual(
                sum(call.kwargs.get("probe") is True for call in probe.call_args_list),
                1,
            )
            self.assertEqual(view["budget"], dict(probes=1, attempts=0, seconds=30))

    def test_delivery_context_refuses_unknown_owned_writer_before_records_read(self):
        from research_workspace_native.project_stage1_delivery import (
            ProjectStage1DeliveryService,
        )

        self.authorize()
        self.bootstrap()
        service = self.queries.services[self.ref]
        pid = service._projects[self.ref]["pid"]
        with service.store._edit(
            pid,
            service._projects[self.ref]["owner"],
            service.store.snapshot(pid)["revision"],
            "test-retained-unknown",
            {"key": "unknown"},
        ) as saved:
            saved["intents"]["unknown"] = {
                "status": "execution-unknown",
                "principal": "alice",
            }
        self.assertEqual(
            self.stage1.read("alice-token", self.ref)["stage1_status"],
            "query-action-execution-unknown",
        )
        with self.assertRaisesRegex(SessionApiError, "query-unreconciled-action"):
            ProjectStage1DeliveryService(self.stage1).register_records(
                self.ref,
                records_path=self.root / "must-not-be-read",
                expected_records_sha256="0" * 64,
                expected_ledger_state_sha256="0" * 64,
            )


class _SlowLock:
    """Project lock whose N-th outermost worker-thread acquisition takes waits[N] s.

    Re-entrant acquisitions (the lock is an RLock already held by the worker)
    never wait, so they are neither counted nor delayed. A value may be a
    callable of the fake clock returning the seconds.
    """

    def __init__(self, inner, clock, waits):
        self.inner, self.clock, self.waits = inner, clock, waits
        self.count, self.depth = 0, 0

    def __enter__(self):
        import threading

        worker = threading.current_thread() is not threading.main_thread()
        if worker and self.depth == 0:
            seconds = self.waits.get(self.count, 0)
            self.count += 1
            self.clock.now += seconds(self.clock) if callable(seconds) else seconds
        entered = self.inner.__enter__()
        if worker:
            self.depth += 1
        return entered

    def __exit__(self, *exc):
        import threading

        if threading.current_thread() is not threading.main_thread():
            self.depth -= 1
        return self.inner.__exit__(*exc)

    def acquire(self, *args, **kwargs):
        return self.inner.acquire(*args, **kwargs)

    def release(self):
        return self.inner.release()
