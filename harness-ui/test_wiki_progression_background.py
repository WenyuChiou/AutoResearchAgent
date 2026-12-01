"""Background Stage 1 progression: real intake, grant, HTTP and attempt records.

The continuation slice is a stub (no model, no search, no network). Each stub
slice may perform a real ``derive`` under the real grant, so the grant's own
action bound is exercised across attempts.
"""

# ruff: noqa: E402 -- the plugin and Wiki use repository-local imports.
import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch

from test_wiki_stage1_run_grant_http import LIMITS, TOKEN, Fixture
from research_workspace_native.project_resource_budget import reserve_resource
from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import canonical, sha
from test_workspace_project_intake import bound_body

import wiki_progression_attempts as attempts_store
from wiki_project_progression import WikiProjectProgression
from wiki_project_progression_http import _stage1_step, classify_job
from wiki_stage1_run_grant_http import derived_history_actions


ADMIN = dict(status="held", reason="administrative-limit-exhausted")


class Slices:
    """A scripted continuation: each call is one slice of ``host.continue_stage1``."""

    def __init__(self, test, script=None):
        self.test, self.script = test, list(script or [])
        self.calls, self.lock = [], threading.Lock()
        self.gate = None  # threading.Event: block inside the next slice
        # Set once a slice has started, before it blocks on the gate: tests that
        # act while "a step is in flight" wait for it instead of racing the
        # background thread's start (it could otherwise see the stop flag first).
        self.entered = threading.Event()
        # Hold the intake lock while blocked on the gate, as a real step does
        # (its snapshot and dispatch run inside intake transactions).
        # The test sets ``grab`` once its POST has been answered (the POST's own
        # readback needs the lock); the slice then takes it.
        self.hold_intake = False
        self.grab = threading.Event()
        self.holding = threading.Event()

    def __call__(self, credential, ref, **kwargs):
        with self.lock:
            self.calls.append(kwargs)
            step = self.script.pop(0) if self.script else "partial"
        self.entered.set()
        if self.gate is not None and self.hold_intake:
            self.grab.wait(30)
            with self.test.intake._lock:
                self.holding.set()
                self.gate.wait(30)
        elif self.gate is not None:
            self.gate.wait(30)
        if step == "derive":
            # A real derived action token under the real grant.
            self.test.issuer.derive(
                credential,
                ref,
                grant_ref=kwargs["grant_ref"],
                grant_sha256=kwargs["grant_sha256"],
                operation="records",
                identity=sha(("slice-" + str(len(self.calls))).encode()),
            )
            return dict(ADMIN, action_count=1, actions=[])
        if step == "source":
            # One public-source fetch reserved through the real project budget
            # ledger (reserve_resource), as the source lane does; nothing fetched.
            # A refused reservation surfaces like the real loop's handler-failed.
            key = "fake-source-" + str(len(self.calls))
            try:
                self.test.reserve_source(credential, ref, key)
            except SessionApiError as error:
                return dict(
                    status="held",
                    reason="handler-failed",
                    action_count=1,
                    actions=[dict(key=key, kind="source", error_code=error.code)],
                )
            self.test.fetches += 1
            return dict(ADMIN, action_count=1, actions=[dict(key=key, kind="source")])
        if step == "partial":
            return dict(status="partial", reason="no-next-action", action_count=0)
        if step == "idle":
            # A slice boundary that spends nothing (no grant use).
            return dict(ADMIN, action_count=0, actions=[])
        status, reason = step
        return dict(status=status, reason=reason, action_count=0, actions=[])


class BackgroundProgressionTests(Fixture, unittest.TestCase):
    def start(self, script=None, **build):
        self.slices = Slices(self, script)
        self.build(dispatch=self.slices, **build)
        self.service = self.host.wiki_project_progression
        project = self.intake.read(TOKEN, self.ref)
        self.advance_body = {
            "input_version": project["input_version"],
            "brief_sha256": project["brief_sha256"],
            "confirmed": True,
        }

    def post(self):
        return self.call("POST", self.url(tail="progression"), self.advance_body)

    def get(self):
        status, body = self.call("GET", self.url(tail="progression"))
        self.assertEqual(status, 200, body)
        return body

    def settle(self):
        for _ in range(400):
            if not self.service._runs.alive(self.ref):
                return
            time.sleep(0.025)
        self.fail("background attempt did not finish")

    def rows(self, kind=None, status=None):
        out = []
        for (raw,) in self.intake.db.execute(
            "SELECT receipt FROM intake_actions WHERE project=?", (self.ref,)
        ).fetchall():
            row = json.loads(raw)
            if (kind is None or row["kind"] == kind) and (
                status is None or row["status"] == status
            ):
                out.append(row)
        return out

    def test_post_returns_at_once_and_only_one_attempt_runs(self):
        # Before: POST ran the slice inside the request, so it waited for the
        # slice (and lost the reply when the 30 s socket timer closed it).
        self.start(["derive", "derive"])
        self.create(max_actions=8)
        self.slices.gate = threading.Event()
        begin = time.monotonic()
        status, body = self.post()
        self.assertLess(time.monotonic() - begin, 5)
        self.assertEqual(status, 200, body)
        self.assertEqual(
            (body["status"], body["started"], body["message"]),
            ("running", True, "started-running-in-background"),
        )
        self.assertEqual(body["attempt_number"], 1)
        for _ in range(2):
            status, again = self.post()
            self.assertEqual(
                (status, again["status"], again["started"]), (200, "running", False)
            )
            self.assertEqual(
                again["run"]["resume_blocked"]["code"],
                "stage-progression-attempt-running",
            )
        # The one attempt's first slice has started (it may not have yet when
        # the POSTs return: the attempt runs on a background thread).
        self.assertTrue(self.slices.entered.wait(10), "slice did not start")
        self.assertEqual(len(self.slices.calls), 1)
        self.slices.gate.set()
        self.settle()
        body = self.get()
        self.assertEqual(body["status"], "stopped")
        self.assertEqual(body["run"]["attempt"]["action_count"], 2)
        self.assertEqual(body["run"]["attempt"]["slices"], 3)
        self.assertEqual(body["run"]["stop"]["reason"], "no-next-action")
        self.assertEqual(len(self.rows("stage-progression-dispatch")), 1)
        run_ids = {call["run_id"] for call in self.slices.calls}
        self.assertEqual(run_ids, {body["key"] + "-a1"})

    def test_status_readback_is_read_only_and_lists_every_field(self):
        self.start(["derive", ("held", "stale-frontier")])
        status, grant = self.create(max_actions=8)
        before = self.state()
        first = self.get()
        self.assertEqual(first["status"], "not-started")
        self.assertTrue(first["run"]["resumable"], first["run"])
        self.assertEqual(self.state(), before)
        self.post()
        self.settle()
        before = self.state()
        body = self.get()
        self.assertEqual(self.get(), body)
        self.assertEqual(self.state(), before)  # polling writes nothing
        run = body["run"]
        self.assertEqual(
            set(run),
            {
                "attempt",
                "attempts_used",
                "attempts_max",
                "stop",
                "resumable",
                "resume_blocked",
                "papers",
                "current_step",
                "budget",
                "time_estimate",
                "stop_request",
                "step_elapsed_seconds",
            },
        )
        self.assertEqual(
            (run["stop_request"], run["step_elapsed_seconds"]), (None, None)
        )
        self.assertEqual(
            set(run["attempt"]),
            {
                "number",
                "run_id",
                "started_at",
                "ended_at",
                "elapsed_seconds",
                "stop_requested_at",
                "status",
                "reason",
                "work_ref",
                "operation",
                "error_code",
                "action_count",
                "slices",
                "state_sha256",
            },
        )
        self.assertEqual(type(body["status_version"]), str)
        self.assertEqual(
            (run["attempts_used"], run["attempts_max"], run["resumable"]),
            (1, 32, True),
        )
        self.assertEqual(run["stop"]["reason"], "stale-frontier")
        self.assertEqual(
            run["papers"],
            dict(
                done=0,
                readings_registered=0,
                total_known=None,
                agent_screening_decisions=0,
                agent_pending_decisions=0,
                agent_evidence_claims=0,
            ),
        )
        budget = run["budget"]
        self.assertEqual(budget["actions"], dict(used=1, max=8))
        self.assertEqual(budget["model_calls"], dict(used=0, max=3))
        self.assertEqual(budget["source_reads"], dict(used=0, max=4))
        self.assertEqual(budget["seconds"], dict(used=0, max=120))
        self.assertEqual(budget["grant"]["expires_at"], grant["expires_at"])
        self.assertEqual(budget["grant"]["status"], "active")
        self.assertEqual(budget["grant"]["max_seconds"], 100)
        self.assertEqual(budget["history_actions"]["max"], 256)
        self.assertFalse(run["time_estimate"]["blocks"])
        self.assertEqual(run["time_estimate"]["per_paper_seconds"], 300)

    def test_grant_action_bound_holds_exactly_across_three_attempts(self):
        self.start(
            ["derive", "derive", ("held", "stale-frontier")]
            + ["derive", "derive", ("held", "stale-frontier")]
            + ["derive", "derive", "derive"]
        )
        self.create(max_actions=5)
        for number, expected in ((1, 2), (2, 4), (3, 5)):
            status, body = self.post()
            self.assertEqual((status, body["started"]), (200, True), body)
            self.settle()
            self.assertEqual(len(self.rows("stage1-run-derive")), expected)
        body = self.get()
        self.assertEqual(body["run"]["stop"]["reason"], "grant-action-limit-exhausted")
        self.assertEqual(body["run"]["budget"]["actions"], dict(used=5, max=5))
        # Stopped before the next derive: no refused (failed) derive row was spent.
        self.assertEqual(self.rows("stage1-run-derive", "failed"), [])
        self.assertFalse(body["run"]["resumable"])
        before = (self.state(), len(self.slices.calls))
        status, refused = self.post()
        self.assertEqual(
            (status, refused["error"]), (409, "stage1-run-grant-actions-exhausted")
        )
        self.assertEqual((self.state(), len(self.slices.calls)), before)

    def reserve_source(self, credential, ref, key):
        def reserve(state, digest, principal):
            reserve_resource(
                self.intake,
                state,
                principal,
                lane="source",
                kind="stage1-source-execute",
                key=key,
                request_sha256=digest,
                seconds=10,
            )

        self.intake._perform(
            self.intake._principal(credential),
            ref,
            "stage1-source-execute",
            bound_body(self.intake.read(credential, ref), key),
            lambda *_: dict(source_status="fixture-reserved", source_executed=False),
            reserve=reserve,
        )

    def test_source_read_budget_holds_across_resumed_attempts(self):
        # Project budget: one source read. Each attempt tries one more fetch.
        self.fetches = 0
        budgets = dict(
            model_calls=3, seconds=120, search_calls=3, source_reads=1, rounds=2
        )
        self.start(
            ["source", ("held", "stale-frontier")] + ["source"] * 3, budgets=budgets
        )
        self.create(max_actions=8)
        for _ in range(3):
            self.assertTrue(self.post()[1]["started"])
            self.settle()
        run = self.get()["run"]
        self.assertEqual(self.fetches, 1)
        self.assertEqual(run["budget"]["source_reads"], dict(used=1, max=1))
        self.assertEqual(run["attempts_used"], 3)
        self.assertEqual(
            (run["stop"]["reason"], run["stop"]["error_code"]),
            ("handler-failed", "project-resource-budget-exhausted"),
        )
        self.assertEqual(len(self.rows("stage1-source-execute", "saved")), 1)

    def test_grant_seconds_bound_every_attempt_and_end_at_expiry(self):
        self.start([("held", "stale-frontier")] * 4)
        status, grant = self.create(max_actions=8)  # max_seconds=100
        for elapsed in (0, 40, 40):
            self.now[0] += elapsed
            left = grant["expires_at"] - self.now[0]
            self.assertTrue(self.post()[1]["started"])
            self.settle()
            call = self.slices.calls[-1]
            self.assertLessEqual(call["deadline"] - time.monotonic(), left)
            self.assertGreater(call["deadline"] - time.monotonic(), left - 5)
        self.assertEqual(self.get()["run"]["budget"]["grant"]["remaining_seconds"], 20)
        self.now[0] += 21  # 101 s after issue: the grant has expired
        status, refused = self.post()
        self.assertEqual((status, refused["error"]), (409, "stage1-run-grant-expired"))
        self.assertEqual(len(self.slices.calls), 3)

    def test_three_identical_immediate_stops_block_resume(self):
        stop = ("held", "durable-action-validation-failed")
        self.start([stop] * 8)
        self.create(max_actions=8)
        for _ in range(4):  # attempt 1 + three resumes
            self.assertEqual(self.post()[1]["started"], True)
            self.settle()
        body = self.get()
        self.assertEqual(
            body["run"]["resume_blocked"],
            dict(
                code="stage1-run-resume-blocked-same-stop",
                reason="durable-action-validation-failed",
                work_ref=None,
                message=attempts_store.SAME_STOP_NEXT,
            ),
        )
        calls = len(self.slices.calls)
        status, refused = self.post()
        self.assertEqual(
            (status, refused["error"]), (409, "stage1-run-resume-blocked-same-stop")
        )
        self.assertEqual(refused["reason"], "durable-action-validation-failed")
        self.assertIn("nothing changed since the last attempt", refused["message"])
        self.assertEqual(len(self.slices.calls), calls)
        # Something material changed (one more project source reservation):
        # exactly one more attempt is allowed, then unchanged blocks again.
        self.fetches = 0
        self.reserve_source(TOKEN, self.ref, "changed-reservation")
        self.assertTrue(self.get()["run"]["resumable"])
        status, resumed = self.post()
        self.assertEqual((status, resumed["attempt_number"]), (200, 5))
        self.settle()
        status, refused = self.post()
        self.assertEqual(
            (status, refused["error"]), (409, "stage1-run-resume-blocked-same-stop")
        )
        self.assertEqual(len(self.slices.calls), calls + 1)

    def test_handled_paper_unblocks_same_stop_once(self):
        # The stop names a real failed intake action of one paper; handling
        # it (its saved status changes) allows one more attempt.
        self.start([("held", "durable-action-failed")] * 8)
        self.create(max_actions=8)
        project = self.intake.read(TOKEN, self.ref)
        failed = dict(
            bound_body(project, "paper-x-step"),
            work_ref="work-paper-x",
        )

        def broken(*_):
            raise ValueError("authored failure")

        with self.assertRaises(SessionApiError):
            self.intake._perform(
                "local-viewer", self.ref, "model-authorization", failed, broken
            )
        for _ in range(4):
            self.assertTrue(self.post()[1]["started"])
            self.settle()
        body = self.get()
        self.assertEqual(body["run"]["stop"]["work_ref"], "work-paper-x")
        self.assertEqual(body["run"]["resume_blocked"]["work_ref"], "work-paper-x")
        self.assertEqual(self.post()[0], 409)
        # Simulated reconciliation of that paper's action (status changes).
        (raw,) = self.intake.db.execute(
            "SELECT receipt FROM intake_actions WHERE key='paper-x-step'"
        ).fetchone()
        row = dict(json.loads(raw), status="reconciled-fixture")
        self.intake.db.execute(
            "UPDATE intake_actions SET receipt=? WHERE key='paper-x-step'",
            (canonical(row).decode(),),
        )
        self.assertTrue(self.get()["run"]["resumable"])
        self.assertEqual(self.post()[1]["attempt_number"], 5)

    def test_attempt_cap_per_slot(self):
        reasons = [("held", "stale-frontier"), ("held", "handler-failed")] * 4
        self.start(reasons)
        self.create(max_actions=8)
        with patch.object(attempts_store, "MAX_ATTEMPTS", 3):
            for _ in range(3):
                self.assertTrue(self.post()[1]["started"])
                self.settle()
            status, refused = self.post()
        self.assertEqual(
            (status, refused["error"]), (409, "stage1-run-resume-attempts-exhausted")
        )
        self.assertEqual(len(self.slices.calls), 3)

    def test_expired_grant_refuses_resume(self):
        self.start([("held", "stale-frontier")] * 3)
        self.create(max_actions=8)
        self.post()
        self.settle()
        self.now[0] += 101
        status, refused = self.post()
        self.assertEqual((status, refused["error"]), (409, "stage1-run-grant-expired"))
        self.assertEqual(
            self.get()["run"]["resume_blocked"]["code"], "stage1-run-grant-expired"
        )
        self.assertEqual(len(self.slices.calls), 1)

    def test_revoked_grant_refuses_resume(self):
        self.start([("held", "stale-frontier")] * 3)
        status, grant = self.create(max_actions=8)
        self.post()
        self.settle()
        project = self.intake.read(TOKEN, self.ref)
        self.issuer.revoke(
            TOKEN,
            self.ref,
            dict(
                key="revoke-1",
                revision=project["revision"],
                input_version=project["input_version"],
                brief_sha256=project["brief_sha256"],
                grant_ref=grant["grant_ref"],
                grant_sha256=grant["grant_sha256"],
            ),
        )
        status, refused = self.post()
        self.assertEqual((status, refused["error"]), (409, "stage1-run-grant-revoked"))
        self.assertFalse(self.get()["run"]["resumable"])
        self.assertEqual(len(self.slices.calls), 1)

    def test_shutdown_stops_at_the_next_step_boundary(self):
        self.start(["derive", "derive", "derive"])
        self.create(max_actions=8)
        self.slices.gate = threading.Event()
        self.post()
        self.assertTrue(self.slices.entered.wait(10), "slice did not start")
        result = {}
        closer = threading.Thread(target=lambda: result.update(self.service.close(10)))
        closer.start()
        # Release the step only after close has raised the stop flag.
        self.assertTrue(self.service._runs._stop.wait(10), "close did not start")
        self.slices.gate.set()  # the step in flight finishes; no new step starts
        closer.join(15)
        self.assertEqual(result, dict(threads_joined=True, active_attempt_threads=0))
        body = self.get()
        self.assertEqual(body["run"]["stop"]["reason"], "host-stopped")
        self.assertEqual(body["run"]["attempt"]["action_count"], 1)
        self.assertEqual(len(self.slices.calls), 1)
        self.assertEqual(self.post()[1]["error"], "stage-progression-host-stopping")

    def test_shutdown_wait_timeout_is_recorded_truthfully_once(self):
        self.start(["derive", "derive", "derive"])
        self.create(max_actions=8)
        self.slices.gate = threading.Event()
        key = self.post()[1]["key"]
        # The step is in flight (blocked on the gate) before close starts waiting.
        self.assertTrue(self.slices.entered.wait(10), "slice did not start")
        shutdown = self.service.close(0.2)  # a step is in flight: not killed
        self.assertEqual(shutdown, dict(threads_joined=False, active_attempt_threads=1))
        (row,) = attempts_store.load(self.intake, self.ref, key)
        self.assertEqual(
            (row["ended"]["reason"], row["ended"]["recorded_by"]),
            ("host-stopped-before-step-boundary", "host-shutdown"),
        )
        self.slices.gate.set()
        self.settle()
        ends = self.intake.db.execute(
            "SELECT COUNT(*) FROM intake_events WHERE project=? AND kind=?",
            (self.ref, attempts_store.ENDED),
        ).fetchone()[0]
        self.assertEqual(ends, 1)  # the thread's own late end record is suppressed
        self.assertEqual(len(self.slices.calls), 1)  # no further step started
        self.assertEqual(
            self.get()["run"]["stop"]["reason"], "host-stopped-before-step-boundary"
        )

    def test_second_attempt_spends_again_until_the_cap_refuses(self):
        # Project budget two source reads: attempt 1 spends one and stops;
        # attempt 2 really spends the second, then its next fetch is refused.
        self.fetches = 0
        budgets = dict(
            model_calls=3, seconds=120, search_calls=3, source_reads=2, rounds=2
        )
        self.start(
            ["source", ("held", "stale-frontier"), "source", "source"], budgets=budgets
        )
        self.create(max_actions=8)
        self.post()
        self.settle()
        first = self.get()["run"]
        self.assertEqual(
            (self.fetches, first["budget"]["source_reads"]["used"]), (1, 1)
        )
        self.post()
        self.settle()
        second = self.get()["run"]
        self.assertEqual(self.fetches, 2)
        self.assertEqual(second["attempt"]["action_count"], 2)
        self.assertEqual(second["budget"]["source_reads"], dict(used=2, max=2))
        self.assertEqual(
            (second["stop"]["reason"], second["stop"]["error_code"]),
            ("handler-failed", "project-resource-budget-exhausted"),
        )

    def test_unsettled_claim_is_not_a_usable_slot(self):
        self.start()
        self.create(max_actions=8)
        key = self.get()["key"]
        project = self.intake.read(TOKEN, self.ref)
        row = dict(
            project_ref=self.ref,
            key=key,
            kind="stage-progression-dispatch",
            request_sha256=sha(key.encode()),
            request=dict(key=key, input_version=project["input_version"]),
            status="failed",
        )
        self.intake.db.execute(
            "INSERT INTO intake_actions VALUES(?,?,?,?,?)",
            (
                "local-viewer",
                self.ref,
                key,
                row["request_sha256"],
                canonical(row).decode(),
            ),
        )
        body = self.get()
        self.assertEqual(
            (body["status"], body["run"]["stop"]["reason"]),
            ("stopped", "dispatch-claim-failed"),
        )
        self.assertEqual(
            body["run"]["resume_blocked"]["code"], "stage-progression-claim-unsettled"
        )
        status, refused = self.post()
        self.assertEqual(
            (status, refused["error"]), (409, "stage-progression-claim-unsettled")
        )
        self.assertEqual(self.slices.calls, [])

    def test_restart_reads_host_restarted_and_waits_for_an_explicit_post(self):
        self.start([("held", "stale-frontier")] * 3)
        self.create(max_actions=8)
        key = self.post()[1]["key"]
        self.settle()
        # The process died during attempt 2: a start record and no end record.
        rows = attempts_store.load(self.intake, self.ref, key)
        self.service._runs._append(
            self.ref,
            attempts_store.STARTED,
            dict(
                kind="StageProgressionAttempt",
                schema_version="1.0.0",
                dispatch_key=key,
                stage="stage1",
                attempt=2,
                run_id=key + "-a2",
                started_at=rows[0]["started_at"],
                trigger="explicit-post",
                automatic_resend=False,
            ),
        )
        later = Slices(self, [("held", "stale-frontier")])
        fresh = WikiProjectProgression(
            self.host,
            read_consent=lambda _, ref: self.consent.get(ref),
            steps={"stage1": _stage1_step(self.host, self.issuer, LIMITS, later)},
        )
        before = self.state()
        for _ in range(2):
            body = fresh.read(TOKEN, self.ref)
            self.assertEqual(body["status"], "stopped")
            self.assertEqual(body["run"]["stop"]["reason"], "host-restarted")
            self.assertEqual(body["run"]["attempt"]["number"], 2)
        self.assertEqual(self.state(), before)  # never auto-resumes
        self.assertEqual(later.calls, [])
        expected = (
            self.advance_body["input_version"],
            self.advance_body["brief_sha256"],
        )
        resumed = fresh.advance(TOKEN, self.ref, expected=expected)
        self.assertEqual((resumed["started"], resumed["attempt_number"]), (True, 3))
        for _ in range(400):
            if not fresh._runs.alive(self.ref):
                break
            time.sleep(0.025)
        ended = attempts_store.load(self.intake, self.ref, key)
        self.assertEqual(ended[1]["ended"]["reason"], "host-restarted")
        self.assertEqual(ended[1]["ended"]["recorded_by"], "explicit-resume")
        self.assertEqual([call["run_id"] for call in later.calls], [key + "-a3"])

    def test_agent_written_decisions_and_claims_are_counted_for_this_grant(self):
        self.start()
        status, grant = self.create(max_actions=8)
        project = self.intake.read(TOKEN, self.ref)

        def receipt(key, grant_ref, **fields):
            request = dict(
                key=key,
                input_version=project["input_version"],
                brief_sha256=project["brief_sha256"],
                run_authority=dict(grant_ref=grant_ref),
            )
            row = dict(
                project_ref=self.ref,
                key=key,
                kind=fields.pop("kind"),
                request_sha256=sha(key.encode()),
                request=request,
                status="saved",
                actor_type="agent",
                **fields,
            )
            self.intake.db.execute(
                "INSERT INTO intake_actions VALUES(?,?,?,?,?)",
                (
                    "local-viewer",
                    self.ref,
                    key,
                    row["request_sha256"],
                    canonical(row).decode(),
                ),
            )

        mine = grant["grant_ref"]
        receipt(
            "a1",
            mine,
            kind="stage1-agent-analysis",
            decision_event_id="e7",
            claim_event_ids={"c1": "e8", "c2": "e9"},
        )
        receipt(
            "a2",
            mine,
            kind="stage1-agent-analysis",
            decision_event_id="e10",
            claim_event_ids={},
        )
        receipt(
            "p1",
            mine,
            kind="stage1-agent-pending",
            work_decision_events={"w1": "e3", "w2": "e4"},
        )
        receipt(
            "x1",
            "other-grant",
            kind="stage1-agent-analysis",
            decision_event_id="e11",
            claim_event_ids={"c": "e12"},
        )
        papers = self.get()["run"]["papers"]
        self.assertEqual(
            (
                papers["agent_screening_decisions"],
                papers["agent_pending_decisions"],
                papers["agent_evidence_claims"],
            ),
            (2, 2, 2),
        )

    # ---------- the researcher's stop (POST .../progression/stop) ----------

    def stop(self, run_id, headers=None, **changes):
        body = dict(self.advance_body, run_id=run_id, **changes)
        return self.raw("POST", self.url(tail="progression/stop"), body, headers)

    def raw(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.host.server_address[1], timeout=40
        )
        sent = {"Authorization": "Bearer " + TOKEN, "Origin": self.host.expected_origin}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            sent["Content-Type"] = "application/json"
        sent.update(headers or {})
        try:
            connection.request(method, path, raw, sent)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def running(self, script, *, hold_intake=False, prepared=False):
        """Start an attempt whose first step is in flight (blocked on a gate)."""
        if not prepared:
            self.start(script)
            self.create(max_actions=8)
        self.slices.gate = threading.Event()
        self.slices.hold_intake = hold_intake
        self.addCleanup(self.slices.gate.set)
        status, body = self.post()
        self.assertEqual((status, body["started"]), (200, True), body)
        self.assertTrue(self.slices.entered.wait(10), "slice did not start")
        if hold_intake:
            self.addCleanup(self.slices.grab.set)
            self.slices.grab.set()
            self.assertTrue(self.slices.holding.wait(10), "slice holds no lock")
        return body["key"]

    def ended(self, key):
        return [row["ended"] for row in attempts_store.load(self.intake, self.ref, key)]

    def events(self):
        return self.intake.db.execute(
            "SELECT COUNT(*) FROM intake_events WHERE project=?", (self.ref,)
        ).fetchone()[0]

    def test_stop_answers_at_once_while_a_step_holds_the_intake_lock(self):
        # The step in flight holds the intake lock, and another project's
        # start() would hold the attempts lock while waiting for it: the stop
        # request takes neither, so it answers before the step is released.
        key = self.running(["derive", "derive", "derive"], hold_intake=True)
        held, release_start = threading.Event(), threading.Event()

        def other_start():
            with self.service._runs._lock:
                held.set()
                release_start.wait(30)

        blocker = threading.Thread(target=other_start)
        blocker.start()
        self.addCleanup(release_start.set)
        self.assertTrue(held.wait(10))
        # Safety valve: release everything after 20 s, so a stop request that
        # does wait for a lock fails the assertion below instead of hanging.
        valve = threading.Timer(
            20, lambda: (self.slices.gate.set(), release_start.set())
        )
        valve.start()
        self.addCleanup(valve.cancel)
        status, body = self.stop(key + "-a1")
        answered_while_held = (
            not self.slices.gate.is_set() and not release_start.is_set()
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(answered_while_held, "the stop request waited for a lock")
        self.assertEqual(
            (body["stop_status"], body["already_requested"], body["attempt"]),
            ("pending", False, 1),
        )
        self.assertEqual(body["message"], "stop-requested-at-next-step-boundary")
        release_start.set()
        blocker.join(10)
        self.slices.gate.set()  # the step in flight finishes; no new step starts
        self.settle()
        out = self.get()
        self.assertEqual(out["status"], "stopped")
        self.assertEqual(out["run"]["stop"]["reason"], "user-stopped")
        self.assertEqual(out["run"]["attempt"]["reason"], "user-stopped")
        # The step that was running completed (one derive), and only that one.
        self.assertEqual(out["run"]["attempt"]["action_count"], 1)
        self.assertEqual(len(self.slices.calls), 1)
        self.assertEqual(len(self.rows("stage1-run-derive", "saved")), 1)
        self.assertEqual(
            out["run"]["attempt"]["stop_requested_at"], body["requested_at"]
        )
        self.assertTrue(out["run"]["resumable"], out["run"])
        (end,) = self.ended(key)
        self.assertEqual(
            (end["stop_requested_by"], end["stop_request_repeats"]), ("local-viewer", 1)
        )
        self.assertNotIn(
            "stop_requested_by", json.dumps(out)
        )  # who asked stays server-side

    def test_repeated_stop_is_idempotent_and_answers_after_the_end(self):
        key = self.running(["derive", "derive", "derive"])
        status, first = self.stop(key + "-a1")
        status2, second = self.stop(key + "-a1")
        self.assertEqual((status, status2), (200, 200))
        self.assertEqual(
            (first["already_requested"], second["already_requested"]), (False, True)
        )
        self.assertEqual(second["requested_at"], first["requested_at"])
        self.assertEqual(second["stop_status"], "pending")
        self.slices.gate.set()
        self.settle()
        (end,) = self.ended(key)
        self.assertEqual(
            (end["reason"], end["stop_request_repeats"]), ("user-stopped", 2)
        )
        self.assertEqual(end["stop_requested_at"], first["requested_at"])
        before = self.state()
        status, late = self.stop(key + "-a1")
        self.assertEqual(
            (status, late["stop_status"], late["reason"]),
            (200, "honored", "user-stopped"),
        )
        self.assertEqual(self.state(), before)

    def test_stop_refusals_write_nothing_and_leave_no_request(self):
        self.start(["derive", "derive"])
        self.create(max_actions=8)
        key = self.get()["key"]
        status, body = self.stop(key + "-a1")
        self.assertEqual(
            (status, body["error"]), (409, "stage-progression-no-attempt-running")
        )
        self.running(None, prepared=True)
        before = self.events()
        good = self.advance_body
        for changes, expected in (
            (dict(run_id=key + "-a2"), (409, "stage-progression-attempt-differs")),
            # Agent-shaped or extra fields: the stop is a human page route.
            (
                dict(run_authority={"grant_ref": "g"}),
                (400, "stage-progression-explicit-intent-required"),
            ),
            (
                dict(actor_type="agent"),
                (400, "stage-progression-explicit-intent-required"),
            ),
            (
                dict(confirmed=False),
                (400, "stage-progression-explicit-intent-required"),
            ),
            (
                dict(run_id="not-a-run"),
                (400, "stage-progression-explicit-intent-required"),
            ),
        ):
            run_id = changes.pop("run_id", key + "-a1")
            status, body = self.stop(run_id, **changes)
            self.assertEqual((status, body.get("error")), expected, changes)
        status, body = self.stop(key + "-a1", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((status, body["error"]), (403, "cross-site-rejected"))
        status, body = self.raw("GET", self.url(tail="progression/stop"))
        self.assertEqual((status, body["error"]), (405, "method-rejected"))
        status, body = self.raw(
            "POST",
            self.url(tail="progression/stop"),
            None,
            {"Content-Type": "application/json", "Content-Length": "0"},
        )
        self.assertEqual(status, 413, body)
        # Another principal (the HTTP layer has one token per principal; there
        # is no separate agent identity) cannot see or stop this attempt.
        with patch.object(
            self.intake, "authenticate", lambda _credential: "someone-else"
        ):
            with self.assertRaises(SessionApiError) as caught:
                self.service.stop(
                    TOKEN,
                    self.ref,
                    expected=(good["input_version"], good["brief_sha256"]),
                    run_id=key + "-a1",
                )
        self.assertEqual(
            (caught.exception.code, caught.exception.status),
            ("project-unavailable", 404),
        )
        self.assertIsNone(self.service._runs.pending(self.ref))
        self.assertEqual(self.events(), before)
        self.slices.gate.set()
        self.settle()
        self.assertEqual(self.get()["run"]["stop"]["reason"], "no-next-action")
        status, body = self.stop(key + "-a1")
        self.assertEqual(
            (status, body["error"], body["reason"]),
            (409, "stage-progression-attempt-ended", "no-next-action"),
        )

    def test_a_scope_edit_during_the_batch_does_not_make_it_unstoppable(self):
        # The body's version fields are format-checked only: the run_id names
        # the attempt. A page that read a newer input version or brief after
        # the researcher edited the scope can still stop the running attempt.
        key = self.running(["idle", "idle"])
        status, body = self.stop(
            key + "-a1",
            input_version=self.advance_body["input_version"] + 1,
            brief_sha256="0" * 64,
        )
        self.assertEqual((status, body["stop_status"]), (200, "pending"), body)
        self.slices.gate.set()
        self.settle()
        self.assertEqual(self.ended(key)[0]["reason"], "user-stopped")

    def test_stop_still_works_after_consent_and_grant_expire(self):
        key = self.running(["idle", "idle"])
        self.consent.clear()
        self.now[0] += 101  # the grant (100 s) has expired
        status, body = self.stop(key + "-a1")
        self.assertEqual((status, body["stop_status"]), (200, "pending"), body)
        self.slices.gate.set()
        self.settle()
        self.assertEqual(self.ended(key)[0]["reason"], "user-stopped")

    def test_a_step_that_stops_by_itself_supersedes_the_request(self):
        key = self.running([("held", "stale-frontier")])
        self.stop(key + "-a1")
        self.slices.gate.set()
        self.settle()
        (end,) = self.ended(key)
        self.assertEqual(end["reason"], "stale-frontier")  # the true reason stays
        self.assertIsNotNone(end["stop_requested_at"])
        status, body = self.stop(key + "-a1")
        self.assertEqual(
            (status, body["stop_status"], body["reason"]),
            (200, "superseded", "stale-frontier"),
        )

    def test_shutdown_after_a_stop_request_records_it_once(self):
        key = self.running(["derive", "derive"])
        self.stop(key + "-a1")
        self.assertEqual(
            self.service.close(0.2),
            dict(threads_joined=False, active_attempt_threads=1),
        )
        status, body = self.stop(key + "-a1")
        self.assertEqual(
            (status, body["error"]), (409, "stage-progression-host-stopping")
        )
        self.slices.gate.set()
        self.settle()
        (end,) = self.ended(key)
        self.assertEqual(end["reason"], "host-stopped-before-step-boundary")
        self.assertEqual(end["stop_request_repeats"], 1)
        ends = self.intake.db.execute(
            "SELECT COUNT(*) FROM intake_events WHERE project=? AND kind=?",
            (self.ref, attempts_store.ENDED),
        ).fetchone()[0]
        self.assertEqual(ends, 1)

    def test_stop_then_shutdown_at_the_boundary_records_the_first_and_keeps_both(self):
        # The researcher asked first (a request is refused once shutdown has
        # begun), then the Host closes and waits long enough for the boundary.
        key = self.running(["derive", "derive"])
        status, body = self.stop(key + "-a1")
        self.assertEqual(status, 200, body)
        result = {}
        closer = threading.Thread(target=lambda: result.update(self.service.close(10)))
        closer.start()
        self.assertTrue(self.service._runs._stop.wait(10), "close did not start")
        self.slices.gate.set()
        closer.join(15)
        self.assertEqual(result, dict(threads_joined=True, active_attempt_threads=0))
        (end,) = self.ended(key)
        self.assertEqual(end["reason"], "user-stopped")  # the one that came first
        self.assertEqual(end["stop_requested_at"], body["requested_at"])
        self.assertIsInstance(end["host_stop_requested_at"], str)  # kept beside it
        self.assertEqual(end["action_count"], 1)
        self.assertEqual(len(self.slices.calls), 1)

    def test_resume_after_a_user_stop_is_a_new_attempt_that_counts_toward_the_cap(self):
        with patch.object(attempts_store, "MAX_ATTEMPTS", 2):
            key = self.running(["derive"] * 4)
            self.stop(key + "-a1")
            self.slices.gate.set()
            self.settle()
            self.slices.gate = threading.Event()
            self.addCleanup(self.slices.gate.set)
            self.slices.entered.clear()
            status, resumed = self.post()
            self.assertEqual((status, resumed["attempt_number"]), (200, 2), resumed)
            self.assertTrue(self.slices.entered.wait(10))
            status, old = self.stop(key + "-a1")  # the earlier attempt's id
            self.assertEqual(
                (status, old["error"], old["running_run_id"]),
                (409, "stage-progression-attempt-differs", key + "-a2"),
            )
            status, body = self.stop(key + "-a2")
            self.assertEqual((status, body["attempt"]), (200, 2))
            self.slices.gate.set()
            self.settle()
            out = self.get()
            self.assertEqual(
                [end["reason"] for end in self.ended(key)],
                ["user-stopped", "user-stopped"],
            )
            self.assertEqual(out["run"]["attempts_used"], 2)
            self.assertEqual(
                out["run"]["resume_blocked"]["code"],
                "stage1-run-resume-attempts-exhausted",
            )
            status, refused = self.post()
        self.assertEqual(
            (status, refused["error"]), (409, "stage1-run-resume-attempts-exhausted")
        )

    def test_progress_shows_the_pending_request_and_the_step_elapsed_time(self):
        clock = [5000.0]  # the step timer's clock, moved by hand (no sleeping)
        self.enterContext(patch.object(attempts_store, "_clock", lambda: clock[0]))
        key = self.running(["derive", "derive"])
        first = self.get()
        self.assertEqual(first["status"], "running")
        self.assertIsNone(first["run"]["stop_request"])
        self.assertEqual(first["run"]["step_elapsed_seconds"], 0.0)
        clock[0] += 7.5
        self.assertEqual(self.get()["run"]["step_elapsed_seconds"], 7.5)
        status, body = self.stop(key + "-a1")
        pending = self.get()
        self.assertEqual(
            pending["run"]["stop_request"],
            dict(
                status="pending", requested_at=body["requested_at"], run_id=key + "-a1"
            ),
        )
        self.assertNotEqual(pending["status_version"], first["status_version"])
        self.slices.gate.set()
        self.settle()
        done = self.get()["run"]
        self.assertEqual(
            (done["stop_request"], done["step_elapsed_seconds"]), (None, None)
        )
        self.assertEqual(done["attempt"]["stop_requested_at"], body["requested_at"])


class DerivedHistoryAndHelpersTests(Fixture, unittest.TestCase):
    def test_a_user_stop_never_counts_toward_the_same_stop_block(self):
        rows = [
            dict(
                attempt=number,
                ended=dict(
                    status="stopped",
                    reason="user-stopped",
                    work_ref=None,
                    action_count=0,
                    state_sha256="a" * 64,
                ),
            )
            for number in (1, 2, 3, 4)
        ]
        self.assertIn("user-stopped", attempts_store.NEUTRAL_STOPS)
        self.assertIsNone(attempts_store.same_stop(rows, lambda _work: "a" * 64))

    def test_history_capacity_is_derived_at_grant_creation(self):
        self.assertEqual(derived_history_actions(3, 4), 256)
        self.assertEqual(derived_history_actions(10, 512), 1066)
        self.assertEqual(derived_history_actions(200, 100), 432)
        self.assertEqual(derived_history_actions(1900, 512), 2048)
        self.build()
        count = self.intake.db.execute(
            "SELECT COUNT(*) FROM intake_actions WHERE project=?", (self.ref,)
        ).fetchone()[0]
        status, body = self.create(max_actions=200)
        self.assertEqual(status, 201, body)
        expected = derived_history_actions(count, 200)
        self.assertEqual(body["max_history_actions"], expected)
        document = self.issuer.inspect(
            TOKEN, self.ref, body["grant_ref"], body["grant_sha256"]
        )
        self.assertEqual(
            (document["schema_version"], document["max_history_actions"]),
            ("1.1.0", expected),
        )
        self.assertFalse(body["time_estimate"]["blocks"])
        before = self.state()
        status, again = self.create(max_actions=200)  # replay resends the saved value
        self.assertEqual((status, again["max_history_actions"]), (200, expected))
        self.assertEqual(self.state(), before)

    def test_stop_digest_changes_only_with_material_state(self):
        from wiki_project_progression_http import stop_fingerprint

        state = {
            "settings": {"budgets": {"model_calls": 1}},
            "model_operations": {
                "jobs": {"j1": {"status": "failed-or-unknown", "work_ref": "w1"}}
            },
        }
        receipts = [
            dict(key="r1", kind="model-authorization", status="failed", work_ref="w1")
        ]
        summary = dict(
            status="active",
            grant_ref="g",
            grant_sha256="a" * 64,
            max_actions=8,
            resources=dict(declared={"model_calls": 1}, reserved={"model_calls": 1}),
        )
        base = stop_fingerprint(state, "w1", receipts, summary)
        self.assertEqual(
            base,
            stop_fingerprint(
                json.loads(json.dumps(state)), "w1", list(receipts), dict(summary)
            ),
        )
        raised = json.loads(json.dumps(state))
        raised["settings"]["budgets"]["model_calls"] = 2
        handled = json.loads(json.dumps(state))
        handled["model_operations"]["jobs"]["j1"]["status"] = "content-review-pending"
        for changed in (
            stop_fingerprint(raised, "w1", receipts, summary),  # budget limit raised
            stop_fingerprint(handled, "w1", receipts, summary),  # job handled
            stop_fingerprint(state, "w1", [dict(receipts[0], status="saved")], summary),
            stop_fingerprint(
                state,
                "w1",
                receipts,
                dict(
                    summary,
                    resources=dict(
                        declared={"model_calls": 2}, reserved={"model_calls": 1}
                    ),
                ),
            ),  # declared budget
            stop_fingerprint(
                state,
                "w1",
                receipts,
                dict(
                    summary,
                    resources=dict(
                        declared={"model_calls": 1}, reserved={"model_calls": 0}
                    ),
                ),
            ),  # budget used
            stop_fingerprint(
                state, "w1", receipts, dict(summary, status="revoked")
            ),  # grant
        ):
            self.assertNotEqual(changed, base)
        # Another paper's job or receipt status alone does not change this digest.
        # (Project-wide reservations are in the digest, so another paper actually
        # spending does change it and allows one more, non-spending attempt.)
        other = json.loads(json.dumps(state))
        other["model_operations"]["jobs"]["j2"] = {
            "status": "running",
            "work_ref": "w2",
        }
        self.assertEqual(stop_fingerprint(other, "w1", receipts, summary), base)

    def test_job_classes(self):
        self.assertEqual(
            classify_job("model", {"status": "content-review-pending"}, False), "ok"
        )
        self.assertEqual(classify_job("model", {"status": "running"}, True), "running")
        for status in ("running", "queued", "execution-unknown", "failed-or-unknown"):
            self.assertEqual(
                classify_job("model", {"status": status}, False), "unknown"
            )
        self.assertEqual(
            classify_job("model", {"status": "validation-failed"}, False), "failed"
        )
        self.assertEqual(
            classify_job("source", {"status": "refused-known-unsent"}, False),
            "known-unsent",
        )
        self.assertEqual(
            classify_job("source", {"status": "failed-observed"}, False), "ok"
        )
        self.assertEqual(
            classify_job("source", {"status": "running"}, False), "unknown"
        )
        self.assertEqual(
            classify_job(
                "source",
                {
                    "status": "source-observation-saved",
                    "followup": {"status": "execution-unknown"},
                },
                False,
            ),
            "unknown",
        )


class HistoryReadTimingTests(Fixture, unittest.TestCase):
    """Measurement only (no assertion on time): read-back cost at ~2048 rows."""

    def overview(self):
        # The fixture's stub model owner has no read(); the real overview needs none.
        models, self.host.project_models = self.host.project_models, None
        try:
            return self.host.overview(TOKEN, self.ref)
        finally:
            self.host.project_models = models

    def test_readback_cost_with_about_2048_action_rows(self):
        from research_workspace_native.project_stage1_run_grant import SCOPE
        from test_workspace_project_intake import bound_body

        self.build()
        body = dict(
            bound_body(self.intake.read(TOKEN, self.ref), "timing-grant"),
            confirmed=True,
            user_input="timing fixture",
            scope=SCOPE,
            operations=["records"],
            max_seconds=100,
            max_actions=512,
            max_history_actions=2048,
        )
        grant = self.issuer.authorize(TOKEN, self.ref, body)
        self.issuer.derive(
            TOKEN,
            self.ref,
            grant_ref=grant["grant_ref"],
            grant_sha256=grant["grant_sha256"],
            operation="records",
            identity="c" * 64,
        )
        (template,) = [
            json.loads(raw)
            for (raw,) in self.intake.db.execute(
                "SELECT receipt FROM intake_actions"
            ).fetchall()
            if json.loads(raw)["kind"] == "stage1-run-derive"
        ]
        count = self.intake.db.execute(
            "SELECT COUNT(*) FROM intake_actions"
        ).fetchone()[0]
        self.intake.db.execute("BEGIN IMMEDIATE")
        for index in range(2048 - count):
            key = "stage1-run-action-timing-" + str(index)
            row = json.loads(json.dumps(template))
            row["key"] = row["request"]["key"] = key
            row["request"]["identity"] = sha(key.encode())
            row["request_sha256"] = sha(
                canonical({"kind": row["kind"], "body": row["request"]})
            )
            self.intake.db.execute(
                "INSERT INTO intake_actions VALUES(?,?,?,?,?)",
                (
                    "local-viewer",
                    self.ref,
                    key,
                    row["request_sha256"],
                    canonical(row).decode(),
                ),
            )
        self.intake.db.commit()
        rows = self.intake.db.execute("SELECT COUNT(*) FROM intake_actions").fetchone()[
            0
        ]
        timings = {}
        for name, read in (
            ("intake.history", lambda: self.intake.history(TOKEN, self.ref)),
            ("host.overview", self.overview),
            ("GET stage1-run-grant", lambda: self.call("GET", self.url())),
            ("GET progression", lambda: self.call("GET", self.url(tail="progression"))),
        ):
            samples = []
            for _ in range(3):
                begin = time.perf_counter()
                read()
                samples.append(time.perf_counter() - begin)
            timings[name] = round(min(samples), 4), round(max(samples), 4)
        print("READBACK-TIMING rows=" + str(rows), json.dumps(timings))
        self.assertEqual(rows, 2048)


if __name__ == "__main__":
    unittest.main()
