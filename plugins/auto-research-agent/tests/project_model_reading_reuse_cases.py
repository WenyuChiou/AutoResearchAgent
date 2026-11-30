"""Query-owned saved-source reading job: local verification cost per model job.

Real project/compiler/Core/query receipts, the real query owner guard and a real
registered saved source (the SDK HTTP response is authored, as in the records
fixtures). The model provider below is a synthetic stand-in: it replays the
admission order of StageModel + BootstrapSession (reserve, spawn, new-session,
the five lifecycle admissions of ``BootstrapSession.open_thread`` inside its
enforcing verification meter, handoff, attach, then the ``turn/start`` action)
and returns a valid draft. No process, network or model call happens.

Pass-counting modes. Every real query-owned ledger has a ``research-hub-cli``
manifest, so each ledger replay costs two verification passes: the replay
itself plus ``verify_identity`` of the runtime pin. That is the native mode
here. The plain mode (an ``offline-import`` manifest: one pass per replay) is
emulated by making ``runtime_identity.local_verification`` a no-op, which
removes exactly the nested ``verify_identity`` pass and nothing else.

Each synthetic gate also opens one empty verification pass, standing in for
StageModel ``_check_source`` (``_gate`` -> ``_verify_source``); each lifecycle
admission opens one more for ``BootstrapContext._verify`` -> ``verify_binding``
-> ``verify_source``. That is the ~2 StageModel passes per handshake step.
"""

from contextlib import nullcontext
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch


from project_stage1_query_cases import ProjectQueryCases
from research_workspace_native.model_input_profile import turn_input
from research_workspace_native.project_model import ProjectModelService
from research_workspace_native.project_model_reading import saved_reading_snapshot
from research_workspace_native.project_stage1_delivery import (
    ProjectStage1DeliveryService,
)
from stage1_deliverable import sources as sdk_receipts
from stage1_deliverable.common import canonical, sha
from stage1_deliverable.records import CLASSIFICATION, FINDINGS
from stage1_ledger import validation
from stage1_retrieval import runtime_identity, verification_clock
from test_workspace_project_intake import bound_body, compile_body, submit_body

# BootstrapSession.open_thread: 4 x _send (each _allowed) + _allowed("thread/start").
HANDSHAKE = (
    "initialize",
    "initialized",
    "account/read",
    "thread/start",
    "thread/start",
)
# Measured warm runtime pass on the Windows trial machine (verification_clock
# docstring, 2026-11-27): 4.3-4.9 s per verify_identity of the 13,696-file
# runtime, which dominates one research-hub-cli ledger replay. The lower bound
# is used, so this window test is the optimistic case.
REPLAY_SECONDS = 4.3
TITLE = "Synthetic household research"
TEXT = (
    TITLE
    + " Introduction. "
    + "Synthetic research asks how a declared household scenario changes consumption. "
    * 6
    + " Results. "
    + "Synthetic households alter consumption under a declared scenario. " * 12
).encode()
HTML = (
    b"<html><head><title>"
    + TITLE.encode()
    + b"</title></head><body><article><p>"
    + TEXT
    + b"</p></article></body></html>"
)


def authored_receipt(output_dir):
    """A v1 public-source receipt with authored bytes; no HTTP or SDK runs.

    The raw-source child process has no research_hub/requests install, so the
    receipt the SDK would save is authored here in its exact v1 shape (checked
    by the unchanged ``stage1_deliverable.sources`` validators at registration).
    """
    output_dir.mkdir(parents=True)
    raw_path, text_path = output_dir / "raw-001.html", output_dir / "extracted.txt"
    raw_path.write_bytes(HTML)
    text_path.write_bytes(TEXT)
    now = datetime.now(timezone.utc).isoformat()
    url = "https://example.org/study"
    receipt = dict(
        schema_version="source-fetch-result/v1",
        request=dict(
            operation="source fetch",
            doi=None,
            url=url,
            title=TITLE,
            output_dir=str(output_dir),
            public_only=True,
        ),
        status="available",
        evidence_level="full_text",
        source_url=url,
        final_url=url,
        retrieved_at=now,
        expected_identity=dict(doi=None, title=TITLE),
        observed_identity=dict(doi=None, title=TITLE),
        identity_status="unverifiable",
        source_version=None,
        attempts=[
            dict(
                sequence=1,
                purpose="landing",
                url=url,
                final_url=url,
                requested_at=now,
                received_at=now,
                http_status=200,
                content_type="text/html",
                outcome="ok",
                response_bytes=len(HTML),
                response_truncated=False,
                raw_path=str(raw_path),
                raw_sha256=sha(HTML),
                error=None,
            )
        ],
        raw_path=str(raw_path),
        raw_sha256=sha(HTML),
        extracted_text_path=str(text_path),
        extracted_text_sha256=sha(TEXT),
        locators=[],
        errors=[],
        output_dir=str(output_dir),
    )
    receipt["receipt_sha256"] = sdk_receipts.receipt_digest(receipt)
    sdk_receipts.validate_receipt_shape(receipt)
    path = output_dir / "source-fetch-result.json"
    path.write_bytes(canonical(receipt))
    return path, receipt


def draft(snapshot):
    source = snapshot["sources"][0]
    quote = source["excerpt"][:60]
    return dict(
        summary="Saved text shows the quoted passage; applicability Unknown.",
        classification={name: "Unknown" for name in CLASSIFICATION},
        findings={name: "Unknown" for name in FINDINGS},
        limitations=["Scientific support is unassessed."],
        open_questions=["Does this transfer to the confirmed project?"],
        evidence=[
            dict(
                source_id=source["source_id"],
                text_sha256=source["text_sha256"],
                start_byte=0,
                end_byte=len(quote.encode("utf8")),
                quote=quote,
                claim_id=None,
            )
        ],
    )


def same_size_rewrite(path, *, restore_mtime=True):
    """Rewrite one byte in place, keeping the size.

    ``restore_mtime=True`` also restores the mtime (adversarial: invisible to
    the change evidence). Otherwise the mtime moves forward one second, like
    any ordinary write (visible to the change evidence).
    """
    info = os.stat(path)
    raw = bytearray(path.read_bytes())
    index = len(raw) // 2
    raw[index] = ord("x") if raw[index] != ord("x") else ord("y")
    path.write_bytes(bytes(raw))
    mtime = info.st_mtime_ns + (0 if restore_mtime else 1_000_000_000)
    os.utime(path, ns=(info.st_atime_ns, mtime))
    after = os.stat(path)
    assert (after.st_size, after.st_mtime_ns) == (info.st_size, mtime)


class ReadingReuseCases(ProjectQueryCases):
    def setUp(self):
        super().setUp()
        body = submit_body(self.intake.read("alice-token", self.ref))
        body["key"] = "reading-reuse-submit"
        body["budgets"].update(model_calls=2, seconds=1000, search_calls=2, rounds=1)
        body["consent"]["external_search"] = True
        self.intake.submit("alice-token", self.ref, body)
        plan = compile_body(self.intake.read("alice-token", self.ref))
        plan["key"] = "reading-reuse-compile"
        self.intake.compile("alice-token", self.ref, plan)
        self.authorize()
        self.bootstrap()
        with self.fake_runner(), self.no_probe():
            queued = self.queries.execute(
                "alice-token", self.ref, self.body("query_offer", "reading-query")
            )
            self.queries.services[self.ref]._workers[self.ref].join(30)
        action = self.queries.services[self.ref].get_action(
            "alice-token", self.ref, queued["query_action_key"]
        )
        self.assertEqual(action["status"], "completed", action)
        _, ledger, _ = self.project_ledger()
        candidate = next(iter(ledger.candidates().values()))
        self.work = candidate["work_id"]
        version = candidate["version_ids"][0]
        self.stage1.screen(
            "alice-token",
            self.ref,
            dict(
                bound_body(self.intake.read("alice-token", self.ref), "reading-screen"),
                ledger_state_sha256=ledger.state_hash(),
                confirmed=True,
                work_ref=self.work,
                decision="pending",
                rationale="Authored fixture; no scientific review.",
            ),
        )
        self.materials = self.root / "reading-materials"
        self.materials.mkdir()
        self.records = self.queries.create_records_service(
            ProjectStage1DeliveryService(self.stage1), materials_root=self.materials
        )
        self.add_source(version)

    def project_ledger(self):
        state = self.intake._load("alice", self.ref)
        return self.stage1._ledger(state, self.intake.binding(self.ref))

    def add_source(self, version):
        """One available saved source through the query owner (import-saved)."""
        inputs = self.materials / "reading-source"
        inputs.mkdir()
        _, _, report = self.project_ledger()
        created = []

        def producer(_state, _run, owned, _request_hash, _actor):
            source = owned.start_source(
                work_id=self.work,
                version_id=version,
                source_uri="https://example.org/study",
                tool="research_hub.source_fetch",
                request={"public_only": True},
                actor="fixture",
                reason="Authored HTTP fixture; no acquisition.",
            )
            created.append(source)
            _, receipt = authored_receipt(inputs / "source")
            raw = owned.save_bytes(
                Path(receipt["raw_path"]).read_bytes(), producer=source
            )
            text = owned.save_bytes(
                Path(receipt["extracted_text_path"]).read_bytes(), producer=source
            )
            owned.finish_source(
                attempt_id=source,
                outcome="available",
                observed_at=receipt["retrieved_at"].replace("+00:00", "Z"),
                http_status=200,
                resolved_uri=receipt["final_url"],
                raw_ref=raw,
                text_ref=text,
                extraction={"method": "research_hub", "version": "fixture"},
                reason="Actual SDK parser on authored bytes.",
            )
            return {"source_id": source}

        saved = self.stage1._mutate(
            "alice-token",
            self.ref,
            dict(
                bound_body(self.intake.read("alice-token", self.ref), "reading-source"),
                ledger_state_sha256=report["state_sha256"],
                confirmed=True,
            ),
            "stage1-import-saved",
            producer,
        )
        self.assertEqual(saved["status"], "saved", saved)
        _, _, report = self.project_ledger()
        path = inputs / "source/source-fetch-result.json"
        self.receipt_path = path
        self.records.register_source(
            self.ref,
            source_id=created[0],
            result_path=path,
            expected_result_sha256=sha(path.read_bytes()),
            access_note="Synthetic response authored for offline testing.",
            expected_ledger_state_sha256=report["state_sha256"],
        )

    def run_job(
        self,
        *,
        plain=False,
        enforce_handshake=True,
        clock=time.time,
        replay_hook=None,
        tamper=None,
        guards=None,
    ):
        """Authorize + execute one read-paper job; returns (job, observations)."""
        seen = dict(
            handshake_passes=None,
            lifecycle_admitted=0,
            replays=0,
            after_turn_start=False,
        )

        def factory(*, context, admit, output_root):
            seen["run_folder"] = Path(output_root).parent

            class Provider:
                def run(inner, unit_key, prompt, deadline):
                    base = dict(
                        unit_key=unit_key,
                        prompt_sha256=sha(prompt.encode("utf8")),
                        source_sha256=context["source_sha256"],
                        permit_sha256=context["permit_sha256"],
                    )

                    def gate(phase, action=None):
                        # StageModel._gate -> _verify_source -> _check_source.
                        with verification_clock.local_verification(0):
                            pass
                        event = {} if action is None else {"action": action}
                        if admit(dict(base, phase=phase, event=event)) is not True:
                            raise AssertionError("admission refused")

                    def lifecycle(method):
                        # BootstrapContext._verify -> verify_binding -> verify_source.
                        with verification_clock.local_verification(0):
                            pass
                        gate("lifecycle", dict(method=method))
                        seen["lifecycle_admitted"] += 1

                    gate("reserve")
                    # OwnedProcessChannel admits spawn twice: before recording
                    # the dispatch intent (process_channel.py:102) and again
                    # under the store lock right before Popen (:128).
                    gate("spawn")
                    gate("spawn")
                    if tamper == "ledger-after-spawn":
                        same_size_rewrite(self.text_artifact(context))
                    elif tamper == "ledger-after-spawn-ordinary":
                        same_size_rewrite(
                            self.text_artifact(context), restore_mtime=False
                        )
                    lifecycle("new-session")
                    meter = verification_clock.Meter() if enforce_handshake else None
                    with (
                        verification_clock.metering(meter)
                        if meter is not None
                        else nullcontext()
                    ):
                        try:
                            for method in HANDSHAKE:
                                lifecycle(method)
                        finally:
                            if meter is not None:
                                seen["handshake_passes"] = meter.snapshot()["passes"]
                    lifecycle("handoff")
                    gate("attach")
                    payload = dict(
                        threadId="synthetic-thread",
                        cwd="/synthetic-source-root",
                        model=context["model"],
                        **turn_input(prompt, context.get("input_profile")),
                    )
                    gate("action", dict(method="turn/start", payload=payload))
                    seen["after_turn_start"] = True
                    if tamper == "materials-after-turn-start":
                        same_size_rewrite(self.receipt_path)
                    return dict(
                        status="completed",
                        prompt_sha256=base["prompt_sha256"],
                        source_sha256=base["source_sha256"],
                        final_text=canonical(draft(context["saved_reading"])).decode(
                            "utf8"
                        ),
                        synthetic=True,
                    )

                def verify_receipt(inner, receipt, **expected):
                    return receipt

            return Provider()

        replay = validation.validate_run

        def counted(*args, **kwargs):
            seen["replays"] += 1
            if replay_hook is not None:
                replay_hook()
            return replay(*args, **kwargs)

        model = ProjectModelService(
            self.intake,
            provider_factory=factory,
            model="synthetic-reader",
            local_cap_seconds=600,
            clock=clock,
            reading_records=self.records,
        )
        try:
            with (
                patch.object(validation, "validate_run", side_effect=counted),
                patch.object(
                    runtime_identity,
                    "local_verification",
                    side_effect=lambda files: nullcontext(),
                )
                if plain
                else nullcontext(),
                self.guard_spy(guards) if guards is not None else nullcontext(),
            ):
                snapshot = saved_reading_snapshot(self.records, self.ref, self.work)
                view = self.intake.read("alice-token", self.ref)
                authorized = model.authorize(
                    "alice-token",
                    self.ref,
                    dict(
                        bound_body(view, "reuse-reading-authorization"),
                        operation="read-paper",
                        work_ref=self.work,
                        snapshot_sha256=sha(canonical(snapshot)),
                        confirmed=True,
                        user_input="Read this saved synthetic source once.",
                    ),
                )
                self.assertTrue(authorized.get("connected"), authorized)
                seen["permit_seconds"] = authorized["max_seconds"]
                seen["replays_at_authorization"] = seen["replays"]
                offer = authorized["offer"]
                body = dict(
                    bound_body(self.intake.read("alice-token", self.ref), "reuse-read"),
                    offer_ref=offer["offer_ref"],
                    offer_sha256=offer["offer_sha256"],
                    confirmed=True,
                )
                model.execute("alice-token", self.ref, body)
                worker = model._workers[(self.ref, body["key"])]
                worker.join(180)
                self.assertFalse(worker.is_alive(), "reading worker did not finish")
            job = model.history("alice-token", self.ref)["actions"][-1]
            print(
                "OBSERVED",
                "plain" if plain else "research-hub-cli",
                dict(seen, status=job["status"], failure=job.get("failure")),
                file=sys.stderr,
            )
            return job, seen
        finally:
            model.close()

    def text_artifact(self, context):
        _, ledger, _ = self.project_ledger()
        ref = context["saved_reading"]["sources"][0]["text_ref"]
        return ledger.root / ref["path"]

    def guard_spy(self, record):
        """Record every snapshot site: (label, 'full' | 'reused')."""
        snapshots = []
        original_snapshot = ProjectModelService._operation_reading_snapshot
        original_guard = ProjectModelService._guard

        def snapshot(service, *args, **kwargs):
            caller = sys._getframe(1).f_code.co_name
            snapshots.append(caller)
            if caller in {"work", "register"}:
                record.append((caller, "full"))
            return original_snapshot(service, *args, **kwargs)

        def guard(service, ref, offer, *args, **kwargs):
            frame = sys._getframe(1)
            label = frame.f_code.co_name
            if label == "_admit":
                event = frame.f_locals["event"]
                label += ":" + event["phase"]
                if event["phase"] == "action":
                    label += ":" + event["event"]["action"]["method"]
            before = len(snapshots)
            result = original_guard(service, ref, offer, *args, **kwargs)
            record.append((label, "full" if len(snapshots) > before else "reused"))
            return result

        class Spy:
            def __enter__(inner):
                inner.patches = [
                    patch.object(
                        ProjectModelService, "_operation_reading_snapshot", snapshot
                    ),
                    patch.object(ProjectModelService, "_guard", guard),
                ]
                for item in inner.patches:
                    item.start()

            def __exit__(inner, *exc):
                for item in reversed(inner.patches):
                    item.stop()

        return Spy()

    def assert_review_pending(self, job, seen):
        self.assertEqual(job["status"], "content-review-pending", (job, seen))
        self.assertTrue(job["reading_draft"]["sha256"], job)

    def test_research_hub_cli_job_fits_half_the_pass_bound_with_kept_full_points(
        self,
    ):
        record = []
        job, seen = self.run_job(guards=record)
        self.assert_review_pending(job, seen)
        self.assertEqual(seen["lifecycle_admitted"], len(HANDSHAKE) + 2)
        self.assertLessEqual(
            seen["handshake_passes"], verification_clock.MAX_PASSES // 2, seen
        )
        # Every snapshot site, in order. Turning any full point into a reuse
        # point (or dropping it) changes this list.
        lifecycle = [("_admit:lifecycle", "reused")] * (len(HANDSHAKE) + 2)
        self.assertEqual(
            record,
            [
                ("work", "full"),  # authorize; its registration step reuses
                ("reserve", "full"),  # execute reservation
                ("_run_job", "full"),  # background job start
                ("_run_job", "reused"),
                ("_admit:reserve", "reused"),
                ("_admit:spawn", "full"),  # before the native spawn intent
                ("_admit:spawn", "full"),  # right before Popen; codex may reach
                *lifecycle,
                ("_admit:attach", "reused"),
                ("_admit:action:turn/start", "full"),  # prompt to the model
                ("_run_job", "full"),  # before output/draft files are written
                ("finish", "full"),  # persistent result registration
            ],
        )

    def test_plain_manifest_handshake_fits_half_the_pass_bound(self):
        job, seen = self.run_job(plain=True)
        self.assert_review_pending(job, seen)
        self.assertLessEqual(
            seen["handshake_passes"], verification_clock.MAX_PASSES // 2, seen
        )

    def test_measured_replay_cost_leaves_the_600_second_permit_window(self):
        now = [time.time()]

        def replay_cost():
            now[0] += REPLAY_SECONDS

        job, seen = self.run_job(
            enforce_handshake=False, clock=lambda: now[0], replay_hook=replay_cost
        )
        self.assertEqual(seen["permit_seconds"], 600, seen)
        self.assert_review_pending(job, seen)
        # Replays after the permit was minted all spend the permit window.
        spent = (seen["replays"] - seen["replays_at_authorization"]) * REPLAY_SECONDS
        print("WINDOW", dict(spent_after_permit=spent), file=sys.stderr)
        self.assertLess(spent, 600, seen)

    def test_same_size_ledger_rewrite_is_refused_at_turn_start(self):
        record = []
        job, seen = self.run_job(tamper="ledger-after-spawn", guards=record)
        self.assertEqual(job["status"], "failed-or-unknown", (job, seen))
        self.assertIn("query-saved-ledger-invalid", job["failure"])
        # Adversarial (restored mtime): every reuse point after the full spawn
        # snapshot misses it and the next full point, turn/start, refuses.
        # Main refused at the first lifecycle admission instead.
        self.assertEqual(seen["lifecycle_admitted"], len(HANDSHAKE) + 2)
        self.assertEqual(record[-1], ("_admit:attach", "reused"))
        self.assertNotIn("_admit:action:turn/start", [row[0] for row in record])
        self.assertFalse(seen["after_turn_start"])
        self.assertNotIn("reading_draft", job)

    def test_ordinary_ledger_rewrite_is_refused_at_the_next_reuse_point(self):
        record = []
        job, seen = self.run_job(tamper="ledger-after-spawn-ordinary", guards=record)
        self.assertEqual(job["status"], "failed-or-unknown", (job, seen))
        self.assertIn("query-saved-ledger-invalid", job["failure"])
        # Ordinary write (mtime moves): the change evidence differs, so the
        # first reuse point after it (new-session lifecycle) takes a full
        # snapshot and refuses; no lifecycle admission passes.
        self.assertEqual(seen["lifecycle_admitted"], 0)
        self.assertEqual(record[-1], ("_admit:spawn", "full"))
        self.assertFalse(seen["after_turn_start"])

    def test_same_size_materials_rewrite_is_refused_before_draft_files(self):
        record = []
        job, seen = self.run_job(tamper="materials-after-turn-start", guards=record)
        self.assertEqual(job["status"], "failed-or-unknown", (job, seen))
        self.assertIn("stage1-records-bytes-differ", job["failure"])
        # The full guard after the model returned refuses before output.txt
        # or the draft is written; finish never runs.
        self.assertEqual(record[-1], ("_admit:action:turn/start", "full"))
        self.assertTrue((seen["run_folder"] / "provider-receipt.json").is_file())
        for name in ("output.txt", "reading-draft.json"):
            self.assertFalse((seen["run_folder"] / name).exists(), name)
        self.assertNotIn("reading_draft", job)


def load_tests(loader, tests, pattern):
    # Parent supplies setup helpers; don't rerun its distinct scenarios.
    return __import__("unittest").TestSuite(
        ReadingReuseCases(name)
        for name in ReadingReuseCases.__dict__
        if name.startswith("test_")
    )
