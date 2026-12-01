"""Human review writes real Core claims from synthetic, saved model drafts."""

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))

import test_project_stage1_delivery as delivery_fixture
from test_project_model_reading import draft
from test_project_stage1_records import saved_stage1_case
from research_workspace_native.project_model import ProjectModelService, _output_ref
from research_workspace_native.project_model_reading import saved_reading_snapshot
from research_workspace_native.project_stage1_claims import ProjectStage1ClaimService
from research_workspace_native.session_api import SessionApiError
from stage1_coverage.run import CoverageLedger
from stage1_deliverable.common import canonical, read_json, sha
from stage1_ledger.journal import decode
import test_stage1_deliverable as source_fixture

ABSTRACT_HTML = (
    f"<html><head><title>{source_fixture.TITLE}</title></head><body>"
    '<div class="abstract">A synthetic abstract describes household consumption '
    "without full article content.</div></body></html>"
).encode()


def add_saved_source(case, fixture, raw, folder):
    """Save and register one more real SDK source for the first fixture work."""
    ledger = fixture["ledger"]
    paper = fixture["records"]["papers"][0]
    source = ledger.start_source(
        work_id=paper["work_id"],
        version_id=paper["version_id"],
        source_uri="https://example.org/study",
        tool="research_hub.source_fetch",
        request={"public_only": True},
        actor="fixture",
        reason="Authored HTTP fixture; no acquisition.",
    )
    case.inputs = case.fixture_root / folder
    case.inputs.mkdir()
    source_fixture.ResearchDeliverableTests.make_records(case, raw=raw)
    path = case.inputs / "source/source-fetch-result.json"
    receipt = read_json(path)
    raw_ref = ledger.save_bytes(Path(receipt["raw_path"]).read_bytes(), producer=source)
    text = ledger.save_bytes(
        Path(receipt["extracted_text_path"]).read_bytes(), producer=source
    )
    ledger.finish_source(
        attempt_id=source,
        outcome="available",
        observed_at=receipt["retrieved_at"].replace("+00:00", "Z"),
        http_status=200,
        resolved_uri=receipt["final_url"],
        raw_ref=raw_ref,
        text_ref=text,
        extraction={"method": "research_hub", "version": "fixture"},
        reason="Actual SDK parser on authored bytes.",
    )
    case.producer.register_source(
        fixture["ref"],
        source_id=source,
        result_path=path,
        expected_result_sha256=sha(path.read_bytes()),
        access_note="Synthetic response authored for offline testing; no real paper downloaded.",
        expected_ledger_state_sha256=ledger.state_hash(),
    )
    return source


@contextmanager
def reading_case(*, pending=False, extra_source=None):
    original = delivery_fixture.submit_body

    def funded(view):
        body = original(view)
        body["budgets"].update(model_calls=2, seconds=60)
        return body

    with (
        patch.object(delivery_fixture, "submit_body", side_effect=funded),
        saved_stage1_case() as (case, fixture),
    ):
        ref = fixture["ref"]
        ledger = fixture["ledger"]
        work = fixture["records"]["papers"][0]["work_id"]
        extra = (
            add_saved_source(case, fixture, extra_source, "extra-source")
            if extra_source is not None
            else None
        )
        if pending:
            ledger.decide(
                work,
                "pending",
                reason="synthetic-human-review-pending",
                rationale="Unknown: retain this work pending researcher review.",
                evidence_refs=[
                    ledger.coverage_state().evidence.claims[
                        fixture["records"]["papers"][0]["claim_ids"][0]
                    ]["source_ref"]
                ],
            )
        called = []

        def factory(*, context, admit, output_root):
            called.append(deepcopy(context))

            class Reader:
                def run(self, key, prompt, deadline):
                    event = dict(
                        unit_key=key,
                        prompt_sha256=sha(prompt.encode("utf8")),
                        source_sha256=context["source_sha256"],
                        permit_sha256=context["permit_sha256"],
                        event={},
                    )
                    admit(dict(event, phase="reserve"))
                    admit(dict(event, phase="spawn"))
                    value = draft(context["saved_reading"])
                    value["evidence"][0]["claim_id"] = None
                    value["evidence"].append(deepcopy(value["evidence"][0]))
                    if extra is not None:
                        # The second span cites the added source instead.
                        other = next(
                            s
                            for s in context["saved_reading"]["sources"]
                            if s["source_id"] == extra
                        )
                        quote = other["excerpt"][:20]
                        value["evidence"][1] = dict(
                            source_id=extra,
                            text_sha256=other["text_sha256"],
                            start_byte=0,
                            end_byte=len(quote.encode("utf8")),
                            quote=quote,
                            claim_id=None,
                        )
                    return dict(
                        status="completed",
                        prompt_sha256=event["prompt_sha256"],
                        source_sha256=event["source_sha256"],
                        final_text=canonical(value).decode("utf8"),
                        synthetic=True,
                    )

                def verify_receipt(self, receipt, **expected):
                    return receipt

                def close(self):
                    pass

            return Reader()

        def new_models():
            return ProjectModelService(
                case.intake,
                provider_factory=factory,
                model="synthetic-reader",
                local_cap_seconds=5,
                clock=lambda: 1_900_000_000,
                monotonic=lambda: 0,
                reading_records=case.producer,
            )

        models = new_models()
        try:
            snapshot = saved_reading_snapshot(case.producer, ref, work)
            current = case.intake.read("alice-token", ref)
            authorized = models.authorize(
                "alice-token",
                ref,
                dict(
                    key="reading-authorization",
                    operation="read-paper",
                    work_ref=work,
                    snapshot_sha256=sha(canonical(snapshot)),
                    confirmed=True,
                    user_input="Read this saved synthetic source once; no real model.",
                    **{
                        k: current[k]
                        for k in ("revision", "input_version", "brief_sha256")
                    },
                ),
            )["offer"]
            current = case.intake.read("alice-token", ref)
            models.execute(
                "alice-token",
                ref,
                dict(
                    key="reading-job",
                    offer_ref=authorized["offer_ref"],
                    offer_sha256=authorized["offer_sha256"],
                    confirmed=True,
                    **{
                        k: current[k]
                        for k in ("revision", "input_version", "brief_sha256")
                    },
                ),
            )
            # The fake provider uses a fixed clock; bound host-side fixture I/O
            # separately without changing its permit or production deadline.
            models._workers[(ref, "reading-job")].join(60)
            case.assertFalse(models._workers[(ref, "reading-job")].is_alive())
            job = models._job(
                models.intake._principal("alice-token"), ref, "reading-job"
            )
            case.assertEqual(job["status"], "content-review-pending", job)
            case.assertEqual(job["reading_draft"]["evidence_count"], 2)
            yield dict(
                case=case,
                fixture=fixture,
                ref=ref,
                ledger=ledger,
                models=models,
                claims=ProjectStage1ClaimService(case.stage1, models, case.producer),
                output_ref=_output_ref(job),
                extra_source_id=extra,
                called=called,
                new_models=new_models,
            )
        finally:
            models.close()


def body(context, index=0, key="claim-0", *, relation="supports"):
    view = context["claims"].view("alice-token", context["ref"], context["output_ref"])
    offer = view["offers"][index]
    return dict(
        key=key,
        confirmed=True,
        evidence_index=index,
        offer_ref=offer["offer_ref"],
        offer_sha256=offer["offer_sha256"],
        review=dict(
            claim_text="Explicit human-reviewed synthetic assertion " + str(index),
            relation=relation,
            evidence_level="full-text",
            section="Synthetic results",
        ),
        **{
            k: view[k]
            for k in (
                "revision",
                "input_version",
                "brief_sha256",
                "ledger_state_sha256",
                "output_ref",
                "draft_sha256",
            )
        },
    )


class ProjectStage1ClaimTests(unittest.TestCase):
    def history(self, context):
        return context["case"].intake.history("alice-token", context["ref"])["actions"]

    def test_two_human_reviews_preserve_old_claims_unknown_and_pending(self):
        with reading_case(pending=True) as c:
            ledger, claims = c["ledger"], c["claims"]
            before = ledger.events()
            view = claims.view("alice-token", c["ref"], c["output_ref"])
            self.assertEqual(view["draft"]["findings"]["main_findings"], "Unknown")
            self.assertEqual(ledger.events(), before)
            self.assertFalse(view["scientific_acceptance"])
            self.assertEqual(len(view["offers"]), 2)
            first = claims.claim("alice-token", c["ref"], body(c, relation="pending"))
            second = claims.claim("alice-token", c["ref"], body(c, 1, "claim-1"))
            after = ledger.events()
            self.assertEqual(after[: len(before)], before)
            self.assertEqual(len(after), len(before) + 2)
            for result, relation in ((first, "pending"), (second, "supports")):
                self.assertEqual(result["status"], "saved")
                self.assertFalse(result["reading_registration_complete"])
                self.assertFalse(result["stage1_complete"])
                self.assertFalse(result["scientific_acceptance"])
                event = ledger.event(result["claim_event_id"], "ClaimEvidence")
                self.assertEqual(event["relation"], relation)
                self.assertEqual(
                    event["verifier"],
                    dict(
                        actor="alice",
                        actor_type="human",
                        method="explicit-saved-draft-review",
                    ),
                )
                location = result["reading_locator"]
                text = ledger.read_ref(event["source_ref"]).decode("utf8")
                self.assertEqual(
                    text[location["start"] : location["end"]], location["quote"]
                )
            self.assertEqual(
                ledger.coverage_state().evidence.decisions[view["work_id"]][
                    "new_decision"
                ],
                "pending",
            )
            self.assertEqual(
                c["models"].read("alice-token", c["ref"])["calls_reserved"], 1
            )
            self.assertEqual(len(c["called"]), 1)
            c["case"].runner.assert_not_called()

    def test_same_key_history_only_changed_payload_and_new_key_duplicate_refused(self):
        with reading_case() as c:
            request = body(c)
            result = c["claims"].claim("alice-token", c["ref"], request)
            saved = c["ledger"].events()
            with patch.object(
                CoverageLedger, "claim", side_effect=AssertionError("repeat")
            ):
                replay = c["claims"].claim(
                    "alice-token",
                    c["ref"],
                    {**request, "revision": 999},
                )
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["claim_event_id"], result["claim_event_id"])
                changed = deepcopy(request)
                changed["review"]["claim_text"] += " changed"
                with self.assertRaisesRegex(SessionApiError, "idempotency"):
                    c["claims"].claim("alice-token", c["ref"], changed)
                with self.assertRaisesRegex(
                    SessionApiError, "evidence-already-reviewed"
                ):
                    c["claims"].claim("alice-token", c["ref"], body(c, key="new-key"))
            self.assertEqual(c["ledger"].events(), saved)

    def test_claim_level_above_source_receipt_refused_before_intent(self):
        from research_workspace_native import project_stage1_sources as sources
        from test_project_saved_claims import _relabel

        with reading_case() as c:
            original = sources.source_record
            for level in ("abstract", "metadata", "scored", None):
                good = body(c, key="high-" + str(level))
                before, history = c["ledger"].events(), self.history(c)
                with (
                    self.subTest(level=level),
                    patch.object(sources, "source_record", _relabel(original, level)),
                    self.assertRaises(SessionApiError) as refused,
                ):
                    c["claims"].claim("alice-token", c["ref"], good)
                self.assertEqual(
                    refused.exception.code,
                    "stage1-claim-evidence-level-exceeds-source",
                )
                self.assertEqual(refused.exception.status, 409)
                self.assertEqual(
                    refused.exception.detail["max_claim_evidence_level"],
                    level if level in ("abstract", "metadata") else "metadata",
                )
                self.assertEqual(c["ledger"].events(), before)
                self.assertEqual(self.history(c), history)
            # Equal and lower claim levels pass against an abstract receipt.
            # Core admits metadata claims only with a non-supporting relation.
            for index, (level, relation) in enumerate(
                (("abstract", "supports"), ("metadata", "unclear"))
            ):
                request = body(c, index, "ok-" + level, relation=relation)
                request["review"]["evidence_level"] = level
                with patch.object(
                    sources, "source_record", _relabel(original, "abstract")
                ):
                    result = c["claims"].claim("alice-token", c["ref"], request)
                self.assertEqual(result["status"], "saved")
                self.assertEqual(
                    c["ledger"].event(result["claim_event_id"])["evidence_level"],
                    level,
                )

    def test_each_draft_span_is_judged_by_its_own_source_level(self):
        with reading_case(extra_source=ABSTRACT_HTML) as c:
            view = c["claims"].view("alice-token", c["ref"], c["output_ref"])
            extra = c["extra_source_id"]
            self.assertNotEqual(view["offers"][0]["source_id"], extra)
            self.assertEqual(view["offers"][1]["source_id"], extra)
            before, history = c["ledger"].events(), self.history(c)
            with self.assertRaises(SessionApiError) as refused:
                c["claims"].claim("alice-token", c["ref"], body(c, 1, "abstract-high"))
            self.assertEqual(
                refused.exception.code, "stage1-claim-evidence-level-exceeds-source"
            )
            self.assertEqual(
                refused.exception.detail,
                dict(
                    source_id=extra,
                    claim_evidence_level="full-text",
                    source_evidence_level="abstract",
                    max_claim_evidence_level="abstract",
                ),
            )
            self.assertEqual(c["ledger"].events(), before)
            self.assertEqual(self.history(c), history)
            # The full-text source admits a full-text claim on its own span.
            self.assertEqual(
                c["claims"].claim("alice-token", c["ref"], body(c, 0, "full-ok"))[
                    "status"
                ],
                "saved",
            )
            within = body(c, 1, "abstract-ok")
            within["review"]["evidence_level"] = "abstract"
            result = c["claims"].claim("alice-token", c["ref"], within)
            self.assertEqual(result["status"], "saved")
            self.assertEqual(
                c["ledger"].event(result["claim_event_id"])["evidence_level"],
                "abstract",
            )

    def test_reused_snapshot_without_levels_fails_loudly(self):
        with reading_case() as c:
            request = body(c)
            actor = c["case"].intake._principal("alice-token")
            state = c["case"].intake._load(actor, c["ref"])
            snapshot = c["claims"]._prepare(
                actor, c["ref"], state, c["ledger"], request, None
            )[2]
            with self.assertRaises(SessionApiError) as refused:
                c["claims"]._prepare(
                    actor, c["ref"], state, c["ledger"], request, None, snapshot
                )
            self.assertEqual(
                refused.exception.code, "stage1-claim-source-levels-missing"
            )

    def test_invalid_envelopes_offers_and_review_refuse_before_intent(self):
        with reading_case() as c:
            good = body(c)
            before, history = c["ledger"].events(), self.history(c)
            changes = (
                {"output_ref": "0" * 64},
                {"draft_sha256": "0" * 64},
                {"offer_ref": "foreign"},
                {"offer_sha256": "0" * 64},
                {"ledger_state_sha256": "0" * 64},
                {"input_version": 999},
                {"evidence_index": True},
                {"evidence_index": 2},
                {"confirmed": False},
                {"root": "caller"},
                {"review": {**good["review"], "quote": "caller"}},
                {"review": {**good["review"], "relation": "unverified"}},
                {"review": {**good["review"], "evidence_level": "scored"}},
                {"review": {**good["review"], "claim_text": "\ud800"}},
            )
            for change in changes:
                with (
                    self.subTest(change=change),
                    self.assertRaises((ValueError, TypeError)),
                ):
                    c["claims"].claim("alice-token", c["ref"], {**good, **change})
                self.assertEqual(c["ledger"].events(), before)
                self.assertEqual(self.history(c), history)
            with self.assertRaises(SessionApiError):
                c["claims"].claim("bob-token", c["ref"], good)
            self.assertEqual(self.history(c), history)

    def test_artifact_tamper_and_rehashed_illegal_span_refuse_before_intent(self):
        with reading_case() as c:
            models, case = c["models"], c["case"]
            request = body(c)
            job = models._job("alice", c["ref"], "reading-job")
            folder = models._runtime_folder("alice", c["ref"], job)
            history, events = self.history(c), c["ledger"].events()
            for name in ("output.txt", "reading-draft.json"):
                path = folder / name
                original = path.read_bytes()
                try:
                    path.write_bytes(original + b" ")
                    with (
                        self.subTest(artifact=name),
                        self.assertRaisesRegex(
                            SessionApiError,
                            "artifact-differs",
                        ),
                    ):
                        c["claims"].claim("alice-token", c["ref"], request)
                finally:
                    path.write_bytes(original)
                self.assertEqual(self.history(c), history)
                self.assertEqual(c["ledger"].events(), events)
            path = folder / "output.txt"
            raw = path.read_bytes()
            changed = decode(raw, "synthetic reading output")
            changed["evidence"][0]["start_byte"] += 1
            bad_raw = canonical(changed)
            path.write_bytes(bad_raw)
            with case.intake._lock:
                state = case.intake._load("alice", c["ref"])
                state["model_operations"]["jobs"]["reading-job"]["raw_output"].update(
                    sha256=sha(bad_raw),
                    bytes=len(bad_raw),
                )
                bad_job = state["model_operations"]["jobs"]["reading-job"]
                bad_ref = _output_ref(bad_job)
                case.intake._save(state, "synthetic-output-tamper", {})
            with self.assertRaisesRegex(SessionApiError, "reading-draft-quote-differs"):
                c["claims"].claim(
                    "alice-token",
                    c["ref"],
                    {**request, "output_ref": bad_ref},
                )
            self.assertEqual(self.history(c), history)
            self.assertEqual(c["ledger"].events(), events)

    def test_deadline_before_intent_and_after_prepare_never_append(self):
        with reading_case() as c:
            request = body(c)
            before, history = c["ledger"].events(), self.history(c)

            def expired():
                raise TimeoutError("synthetic expired HTTP deadline")

            with patch.object(
                CoverageLedger, "claim", side_effect=AssertionError("write")
            ):
                with self.assertRaises(TimeoutError):
                    c["claims"].claim(
                        "alice-token",
                        c["ref"],
                        request,
                        check_deadline=expired,
                    )
                self.assertEqual(self.history(c), history)
                prepared, late = [], []
                original = c["claims"]._prepare

                def prepare(*args, **kwargs):
                    result = original(*args, **kwargs)
                    prepared.append(True)
                    if len(prepared) == 2:
                        late.append(True)
                    return result

                def deadline():
                    if late:
                        expired()

                with patch.object(c["claims"], "_prepare", side_effect=prepare):
                    with self.assertRaises(SessionApiError) as failed:
                        c["claims"].claim(
                            "alice-token",
                            c["ref"],
                            request,
                            check_deadline=deadline,
                        )
                self.assertEqual(
                    failed.exception.receipt["status"], "execution-unknown"
                )
            self.assertEqual(c["ledger"].events(), before)

    def test_after_append_unknown_blocks_new_keys_and_survives_sqlite_reopen(self):
        with reading_case() as c:
            request = body(c)
            before = c["ledger"].events()
            original = CoverageLedger.claim

            def append_then_fail(ledger, **kwargs):
                original(ledger, **kwargs)
                raise OSError("synthetic failure after durable Core claim")

            with patch.object(CoverageLedger, "claim", append_then_fail):
                with self.assertRaises(SessionApiError) as failed:
                    c["claims"].claim("alice-token", c["ref"], request)
            receipt = failed.exception.receipt
            self.assertEqual(receipt["status"], "execution-unknown")
            self.assertEqual(receipt["failure_phase"], "core-write-outcome-unobserved")
            saved = c["ledger"].events()
            self.assertEqual(saved[: len(before)], before)
            self.assertEqual(len(saved), len(before) + 1)
            self.assertEqual(saved[-1]["payload"]["kind"], "ClaimEvidence")
            c["models"].close()
            c["case"].reopen()
            reopened = c["new_models"]()
            try:
                c["claims"] = ProjectStage1ClaimService(
                    c["case"].stage1,
                    reopened,
                    c["case"].producer,
                )
                with patch.object(
                    CoverageLedger, "claim", side_effect=AssertionError("resend")
                ):
                    replay = c["claims"].claim(
                        "alice-token",
                        c["ref"],
                        {**request, "revision": 999},
                    )
                    self.assertTrue(replay["replayed"])
                    self.assertEqual(replay["status"], "execution-unknown")
                    self.assertEqual(
                        replay["request_sha256"], receipt["request_sha256"]
                    )
                    with self.assertRaisesRegex(
                        SessionApiError, "write-outcome-unobserved"
                    ):
                        c["claims"].claim(
                            "alice-token",
                            c["ref"],
                            body(c, 1, "new-key-after-reopen"),
                        )
                self.assertEqual(c["ledger"].events(), saved)
                self.assertEqual(len(c["called"]), 1)
                self.assertEqual(
                    reopened.read("alice-token", c["ref"])["calls_reserved"],
                    1,
                )
            finally:
                reopened.close()


if __name__ == "__main__":
    unittest.main()
