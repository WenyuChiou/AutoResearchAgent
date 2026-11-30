"""Background progression over the real Stage 1 continuation and model owner.

Two saved papers (``saved_stage1_case``), the real ProjectModelService with a
scripted provider (no model, no network), the real run grant and the real
``ProjectHost.continue_stage1`` loop. Paper 1 is read normally; paper 2's
provider fails before reserve, so its job is ``failed-or-unknown`` (result not
known). Slow by design (each real step takes seconds of local validation).
"""

# ruff: noqa: E402 -- the plugin and Wiki use repository-local imports.
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import patch

# Lives with the plugin tests because its fixtures need the plugin's test
# dependencies (bibtexparser via test_project_stage1_records), which the
# harness-ui local-contracts job does not install; the Wiki code is imported
# from harness-ui, as test_project_harness_record does.
PLUGIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(PLUGIN / "cli"),
    str(PLUGIN / "tests"),
    str(Path(__file__).resolve().parents[3] / "harness-ui"),
]

from analysis_run_fixture import analysis_proposal
from research_workspace_native.model_input_profile import turn_input
from research_workspace_native.project_host import ProjectHost
from research_workspace_native.project_model import ProjectModelService
from research_workspace_native.project_model_recovery import snapshot as job_snapshot
from research_workspace_native.project_records_prepare import (
    ProjectRecordsPrepareService,
)
from research_workspace_native.project_stage1_run_grant import (
    SCOPE,
    ProjectStage1RunGrantService,
)
from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import canonical, sha
from test_project_stage1_records import saved_stage1_case
from test_workspace_project_intake import bound_body
import test_project_stage1_delivery as delivery_fixture

from wiki_project_progression import WikiProjectProgression
from wiki_project_progression_http import _stage1_step


TOKEN = "alice-token"
RUNTIME = "a" * 64
LIMITS = dict(
    model_calls=100, seconds=100000, search_calls=100, source_reads=100, rounds=100
)


class BackgroundE2ETests(unittest.TestCase):
    def build(self, *, model_calls=4, fail_second=True, on_call=None):
        stack = ExitStack()
        self.addCleanup(stack.close)
        original = delivery_fixture.submit_body

        def funded(view):
            body = original(view)
            body["budgets"].update(model_calls=model_calls, seconds=600)
            return body

        stack.enter_context(
            patch.object(delivery_fixture, "submit_body", side_effect=funded)
        )
        self.case, fx = stack.enter_context(saved_stage1_case())
        self.fx = fx
        self.ref = fx["ref"]
        self.clock = SimpleNamespace(now=1_900_000_000)
        self.issuer = ProjectStage1RunGrantService(
            self.case.intake, runtime_sha256=RUNTIME, clock=lambda: self.clock.now
        )
        self.calls = []

        def factory(*, context, admit, output_root):
            index = len(self.calls)
            self.calls.append(context)

            class Reader:
                def run(self, key, prompt, deadline):
                    if on_call is not None:
                        on_call(index)
                    if index == 1 and fail_second:
                        raise RuntimeError("scripted provider failure before reserve")
                    event = dict(
                        unit_key=key,
                        prompt_sha256=sha(prompt.encode()),
                        source_sha256=context["source_sha256"],
                        permit_sha256=context["permit_sha256"],
                        event={},
                    )
                    admit(dict(event, phase="reserve"))
                    admit(dict(event, phase="spawn"))
                    payload = dict(
                        model=context["model"],
                        **turn_input(prompt, context["input_profile"]),
                    )
                    admit(
                        dict(
                            event,
                            phase="action",
                            event=dict(
                                action=dict(method="turn/start", payload=payload)
                            ),
                        )
                    )
                    return dict(
                        status="completed",
                        prompt_sha256=event["prompt_sha256"],
                        source_sha256=event["source_sha256"],
                        final_text=canonical(analysis_proposal(context)).decode(),
                        synthetic=True,
                    )

                def verify_receipt(self, receipt, **expected):
                    return receipt

            return Reader()

        self.model = ProjectModelService(
            self.case.intake,
            provider_factory=factory,
            model="synthetic-analysis",
            local_cap_seconds=60,
            clock=lambda: self.clock.now,
            reading_records=self.case.producer,
            run_grants=self.issuer,
        )
        stack.callback(self.model.close)
        host = SimpleNamespace(
            projects=self.case.intake,
            project_stage1=self.case.delivery.stage1,
            project_models=self.model,
            project_stage2=None,
            project_stage1_delivery=self.case.delivery,
            project_records_prepare=ProjectRecordsPrepareService(self.case.producer),
            project_stage1_records=self.case.producer,
            project_stage1_sources=None,
            project_expansions=None,
            project_stage1_source_dispatcher=None,
        )
        for name in ("overview", "stage1_view", "continue_stage1"):
            setattr(host, name, MethodType(getattr(ProjectHost, name), host))
        self.host = host
        project = self.case.intake.read(TOKEN, self.ref)
        self.grant = self.issuer.authorize(
            TOKEN,
            self.ref,
            dict(
                bound_body(project, "e2e-run-consent"),
                confirmed=True,
                user_input="Synthetic background run; stop before science acceptance.",
                scope=SCOPE,
                operations=["analyze-full-paper", "agent-adoption", "records"],
                max_seconds=500,
                max_actions=64,
            ),
        )
        consent = dict(
            kind="ProjectStageProgressionConsent",
            schema_version="1.0.0",
            confirmed=True,
            expires_at=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            **{
                k: project[k]
                for k in ("project_ref", "project_id", "input_version", "brief_sha256")
            },
            settings_sha256=sha(canonical(project["settings"])),
            stages={"stage1": {"profile_sha256": RUNTIME, "max_dispatches": 1}},
        )
        raw = canonical(consent)

        def make_service():
            # A new service object on the same data = a restarted Host process.
            service = WikiProjectProgression(
                host,
                read_consent=lambda _, __: (raw, sha(raw)),
                steps={
                    "stage1": _stage1_step(
                        host, self.issuer, LIMITS, host.continue_stage1
                    )
                },
            )
            stack.callback(service.close, 30)
            return service

        self.make_service = make_service
        self.service = make_service()
        self.expected = (project["input_version"], project["brief_sha256"])

    def advance(self):
        return self.service.advance(TOKEN, self.ref, expected=self.expected)

    def settle(self):
        deadline = time.monotonic() + 1200
        while self.service._runs.alive(self.ref):
            self.assertLess(time.monotonic(), deadline, "attempt did not finish")
            time.sleep(0.5)
        return self.service.read(TOKEN, self.ref)

    def job(self):
        state = self.case.intake._load("alice", self.ref)
        jobs = list(state["model_operations"]["jobs"].values())
        return next(j for j in jobs if j["status"] == "failed-or-unknown")

    def test_unknown_blocks_resume_until_known_unsent_then_same_stop_blocks(self):
        self.build()
        begin = time.monotonic()
        started = self.advance()
        self.assertEqual((started["status"], started["started"]), ("running", True))
        first = self.settle()
        print("E2E attempt-1 seconds", round(time.monotonic() - begin, 1))
        run = first["run"]
        unknown = self.job()
        self.assertEqual(first["status"], "stopped")
        self.assertEqual(run["stop"]["reason"], "durable-action-failed-or-unknown")
        self.assertEqual(run["stop"]["work_ref"], unknown["work_ref"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(run["papers"]["done"], 1)  # read by the model in this batch
        self.assertEqual(run["papers"]["readings_registered"], 2)  # incl. fixture's own
        self.assertEqual(run["papers"]["total_known"], 2)
        self.assertEqual(run["papers"]["agent_screening_decisions"], 1)
        self.assertGreaterEqual(run["papers"]["agent_evidence_claims"], 1)
        self.assertEqual(run["budget"]["model_calls"]["used"], 2)
        blocked = run["resume_blocked"]
        self.assertEqual(blocked["code"], "stage1-run-resume-outcome-unknown")
        self.assertEqual(
            (blocked["work_ref"], blocked["job_ref"], blocked["lane"]),
            (unknown["work_ref"], unknown["key"], "model"),
        )
        # Resume on an unknown outcome: refused, nothing resent or started.
        with self.assertRaises(SessionApiError) as refused:
            self.advance()
        self.assertEqual(refused.exception.code, "stage1-run-resume-outcome-unknown")
        self.assertEqual(refused.exception.extra["work_ref"], unknown["work_ref"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.service.read(TOKEN, self.ref)["run"]["attempts_used"], 1)
        # Proven never sent (retired, never admitted): resume may proceed.
        body = dict(
            bound_body(self.case.intake.read(TOKEN, self.ref), "e2e-retire"),
            job_ref=unknown["key"],
            job_request_sha256=unknown["request_sha256"],
            job_snapshot_sha256=job_snapshot(unknown),
            confirmed=True,
            user_input="Retire this never-admitted job; do not resend.",
        )
        self.assertEqual(self.model.retire(TOKEN, self.ref, body)["status"], "saved")
        for number in (2, 3, 4):
            resumed = self.advance()
            self.assertEqual(resumed["attempt_number"], number)
            view = self.settle()["run"]
            self.assertEqual(view["attempt"]["action_count"], 0)
            self.assertEqual(view["stop"]["work_ref"], unknown["work_ref"])
            self.assertEqual(len(self.calls), 2)  # never resent
        self.assertEqual(
            view["resume_blocked"]["code"], "stage1-run-resume-blocked-same-stop"
        )
        with self.assertRaises(SessionApiError) as same:
            self.advance()
        self.assertEqual(same.exception.code, "stage1-run-resume-blocked-same-stop")
        self.assertEqual(same.exception.extra["work_ref"], unknown["work_ref"])
        print("E2E total seconds", round(time.monotonic() - begin, 1))

    def test_model_call_budget_holds_across_resumed_attempts(self):
        # Project budget: one model call for two papers. Both readers would succeed.
        self.build(model_calls=1, fail_second=False)
        begin = time.monotonic()
        self.assertTrue(self.advance()["started"])
        first = self.settle()["run"]
        print("E2E budget attempt-1 seconds", round(time.monotonic() - begin, 1))
        print("E2E budget attempt-1 stop", first["stop"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(first["budget"]["model_calls"], dict(used=1, max=1))
        self.assertEqual(first["papers"]["done"], 1)
        # The second paper's model execution is refused by the model owner's own
        # call budget (checked before the shared project reservation) and kept as
        # a failed action; the loop stops at it.
        budget_code = first["stop"]["error_code"]
        self.assertEqual(first["stop"]["reason"], "handler-failed")
        self.assertIn(
            budget_code, {"model-budget-exhausted", "project-resource-budget-exhausted"}
        )
        second_paper = first["stop"]["work_ref"]
        for number in (2, 3, 4):
            self.assertEqual(self.advance()["attempt_number"], number)
            view = self.settle()["run"]
            print("E2E budget attempt-" + str(number) + " stop", view["stop"])
            self.assertEqual(
                (view["stop"]["reason"], view["stop"]["error_code"]),
                ("durable-action-failed", budget_code),
            )
            self.assertEqual(view["stop"]["work_ref"], second_paper)
            self.assertEqual(view["attempt"]["action_count"], 0)
            self.assertEqual(len(self.calls), 1)  # the fake model is never called again
            self.assertEqual(view["budget"]["model_calls"], dict(used=1, max=1))
        self.assertEqual(
            view["resume_blocked"]["code"], "stage1-run-resume-blocked-same-stop"
        )
        print("E2E budget total seconds", round(time.monotonic() - begin, 1))

    def test_second_attempt_really_spends_again_up_to_the_budget(self):
        # Project budget: two model calls for two papers. Attempt 1 is stopped
        # (Host shutdown) right after the first call; attempt 2, on a restarted
        # service, really makes the second call; the total equals the budget.
        def stop_after_first(index):
            if index == 0:
                self.service._runs._stop.set()

        self.build(model_calls=2, fail_second=False, on_call=stop_after_first)
        self.assertTrue(self.advance()["started"])
        first = self.settle()["run"]
        self.assertEqual(first["stop"]["reason"], "host-stopped")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(first["budget"]["model_calls"], dict(used=1, max=2))
        self.service = self.make_service()
        resumed = self.advance()
        self.assertEqual(resumed["attempt_number"], 2)
        second = self.settle()["run"]
        print(
            "E2E spend-again attempt-2 stop",
            second["stop"],
            second["attempt"]["action_count"],
        )
        self.assertEqual(len(self.calls), 2)  # the second call happened in attempt 2
        self.assertEqual(second["budget"]["model_calls"], dict(used=2, max=2))
        self.assertGreater(second["attempt"]["action_count"], 0)
        self.assertEqual(second["papers"]["done"], 2)

    def test_background_adoption_is_recorded_as_agent_never_human(self):
        """#589 intersection: what the background run writes is agent work.

        The harness stops at coverage (the grant has no query/delivery lane), so
        this asserts at the deepest step it reaches: the saved ledger events,
        the reading registry and the #589 classifier on the replayed history.
        """
        from stage1_deliverable.review_provenance import (
            READING_STATUS,
            claim_verifier,
            screening_review,
        )

        self.build(fail_second=False)
        self.assertTrue(self.advance()["started"])
        run = self.settle()["run"]
        print("E2E agent-marker stop", run["stop"])
        self.assertEqual(run["papers"]["done"], 2)
        state = self.case.intake._load("alice", self.ref)
        adopted = {}
        for (raw,) in self.case.intake.db.execute(
            "SELECT receipt FROM intake_actions WHERE project=?", (self.ref,)
        ).fetchall():
            row = __import__("json").loads(raw)
            if row["kind"] == "stage1-agent-analysis" and row["status"] == "saved":
                adopted[row["reading"]["work_id"]] = row
        self.assertEqual(len(adopted), 2)
        events = {
            row["payload"]["event_id"]: row["payload"]
            for row in self.fx["ledger"].events()
        }
        for work, receipt in adopted.items():
            self.assertEqual(receipt["actor_type"], "agent")
            decision = events[receipt["decision_event_id"]]
            self.assertEqual(
                (decision["kind"], decision["actor_type"]), ("DecisionEvent", "agent")
            )
            claims = [events[e] for e in receipt["claim_event_ids"].values()]
            self.assertTrue(claims)
            self.assertEqual({claim_verifier(c) for c in claims}, {"agent"})
            history = [
                e
                for e in events.values()
                if e["kind"] == "DecisionEvent" and e["subject_id"] == work
            ]
            history.sort(key=lambda e: int(e["event_id"].lstrip("e")))
            review, _ = screening_review(history)
            # What a delivery would record for this paper: never human-reviewed.
            self.assertEqual(review, "agent-unreviewed")
            self.assertEqual(READING_STATUS[review], "agent-screened-unreviewed")
            registered = [
                entry["payload"]
                for name, entry in state["stage1_saved_registries"].items()
                if name.startswith("stage1-reading-registry-")
                and entry["payload"].get("work_id") == work
                and entry["payload"].get("registered_by") is not None
            ]
            self.assertEqual({r["registered_by"] for r in registered}, {"agent"})

    def test_overview_read_time_with_a_real_ledger_and_about_2048_rows(self):
        """Measurement only: real Stage 1 ledger (2 papers) plus ~2048 action rows."""
        import json

        self.build()
        timings = {}

        def measure(tag):
            rows = self.case.intake.db.execute(
                "SELECT COUNT(*) FROM intake_actions WHERE project=?", (self.ref,)
            ).fetchone()[0]
            for name, read in (
                ("host.overview", lambda: self.host.overview(TOKEN, self.ref)),
                ("intake.history", lambda: self.case.intake.history(TOKEN, self.ref)),
                ("progression read", lambda: self.service.read(TOKEN, self.ref)),
            ):
                samples = []
                for _ in range(3):
                    began = time.perf_counter()
                    read()
                    samples.append(time.perf_counter() - began)
                timings[tag + " rows=" + str(rows) + " " + name] = (
                    round(min(samples), 3),
                    round(max(samples), 3),
                )
            return rows

        measure("baseline")
        derive = self.issuer.derive(
            TOKEN,
            self.ref,
            grant_ref=self.grant["grant_ref"],
            grant_sha256=self.grant["grant_sha256"],
            operation="records",
            identity="d" * 64,
        )
        (raw,) = self.case.intake.db.execute(
            "SELECT receipt FROM intake_actions WHERE key=?", (derive.key,)
        ).fetchone()
        template = json.loads(raw)
        count = self.case.intake.db.execute(
            "SELECT COUNT(*) FROM intake_actions WHERE project=?", (self.ref,)
        ).fetchone()[0]
        db = self.case.intake.db
        db.execute("BEGIN IMMEDIATE")
        for index in range(2048 - count):
            key = "stage1-run-action-timing-" + str(index)
            row = json.loads(json.dumps(template))
            row["key"] = row["request"]["key"] = key
            row["request"]["identity"] = sha(key.encode())
            row["request_sha256"] = sha(
                canonical({"kind": row["kind"], "body": row["request"]})
            )
            db.execute(
                "INSERT INTO intake_actions VALUES(?,?,?,?,?)",
                (
                    "alice",
                    self.ref,
                    key,
                    row["request_sha256"],
                    canonical(row).decode(),
                ),
            )
        db.commit()
        self.assertEqual(measure("filled"), 2048)
        print("OVERVIEW-LEDGER-TIMING", json.dumps(timings))

        # Intake lock held by one status read: cold (fresh service, the old
        # behaviour on every poll) versus a repeated poll on an idle slot.
        import threading

        class TimedLock:
            def __init__(self, inner):
                self.inner, self.local, self.held = inner, threading.local(), 0.0

            def acquire(self, *args, **kwargs):
                got = self.inner.acquire(*args, **kwargs)
                if got:
                    depth = getattr(self.local, "depth", 0)
                    if depth == 0:
                        self.local.began = time.perf_counter()
                    self.local.depth = depth + 1
                return got

            def release(self):
                self.local.depth -= 1
                if self.local.depth == 0:
                    self.held += time.perf_counter() - self.local.began
                self.inner.release()

            __enter__ = acquire

            def __exit__(self, *_):
                self.release()

        intake = self.case.intake
        original = intake._lock
        held = {}
        try:
            for name, read in (
                (
                    "status cold (= every poll before)",
                    lambda s: s.read(TOKEN, self.ref),
                ),
                ("status warm (idle poll now)", lambda s: s.read(TOKEN, self.ref)),
                (
                    "saved-result check alone (repeated on every poll before)",
                    lambda s: self.case.delivery.read(TOKEN, self.ref),
                ),
                ("host.overview", lambda s: self.host.overview(TOKEN, self.ref)),
            ):
                if name.startswith("status cold"):
                    service = self.make_service()
                intake._lock = TimedLock(original)
                read(service)
                held[name] = round(intake._lock.held, 3)
                intake._lock = original
        finally:
            intake._lock = original
        print("STATUS-LOCK-HOLD rows=2048", json.dumps(held))


if __name__ == "__main__":
    unittest.main()
