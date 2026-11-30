"""Saved-source claims through real Core/SQLite; all sources are authored."""

from contextlib import contextmanager
from http.client import HTTPConnection
import json
import threading
import unittest
from unittest.mock import patch

from test_project_stage1_records import saved_stage1_case
from test_project_stage1_claims import (
    ABSTRACT_HTML,
    add_saved_source,
    reading_case,
    body as draft_body,
)
import test_project_stage1_delivery as fixture_module
import test_stage1_deliverable as source_fixture
from research_workspace_native.project_saved_claims import ProjectSavedClaimService
from research_workspace_native.project_host import ProjectHost
from research_workspace_native.project_model_reading import (
    reading_prompt,
    saved_reading_snapshot,
)
from research_workspace_native.project_source_levels import (
    SOURCE_LEVELS,
    UNKNOWN_SOURCE_LEVEL,
    claim_exceeds_source,
    source_level,
)
from research_workspace_native import project_saved_claims as saved_claims_module
from research_workspace_native import project_source_levels as levels_module
from research_workspace_native import project_stage1_sources as sources_module
from research_workspace_native.session_api import SessionApiError
from stage1_deliverable.common import canonical
from stage1_coverage.run import CoverageLedger
from stage1_ledger.validation import validate_run


@contextmanager
def saved_case(long=False, source_raw=None):
    original = source_fixture.ResearchDeliverableTests.make_records

    def extended(case, *args, **kwargs):
        if source_raw is not None and not args and "raw" not in kwargs:
            kwargs["raw"] = source_raw  # First work's source only.
        if long:
            raw = kwargs.pop("raw", source_fixture.HTML)
            raw = raw.replace(
                b"</article>",
                (
                    "<p>"
                    + "Long authored source. " * 800
                    + "中文😀 exact late passage\r\nSecond raw line</p></article>"
                ).encode("utf8"),
            )
            kwargs["raw"] = raw
        return original(case, *args, **kwargs)

    with (
        patch.object(source_fixture.ResearchDeliverableTests, "make_records", extended),
        saved_stage1_case() as (case, fixture),
    ):
        service = ProjectSavedClaimService(case.stage1, case.producer)
        work = fixture["records"]["papers"][0]["work_id"]
        yield case, fixture, service, work


def request(
    service,
    ref,
    work,
    key="manual",
    assertion="Authored reviewed assertion",
    quote=None,
    source_ref=None,
):
    view = service.view("alice-token", ref, work, source_ref)
    source = view["selected_source"]
    text = view["page"]["text"]
    quote = quote or text[:30]
    offset = text.index(quote)
    return dict(
        key=key,
        confirmed=True,
        work_ref=work,
        source_ref=source["source_ref"],
        offer_sha256=source["offer_sha256"],
        start_byte=len(text[:offset].encode("utf8")),
        end_byte=len(text[: offset + len(quote)].encode("utf8")),
        quote=quote,
        review=dict(
            claim_text=assertion,
            relation="supports",
            evidence_level="full-text",
            section="Authored source",
        ),
        **{
            k: view[k]
            for k in (
                "revision",
                "input_version",
                "brief_sha256",
                "ledger_state_sha256",
            )
        },
    )


class SavedClaimTests(unittest.TestCase):
    def test_six_manual_claims_reach_existing_coverage_without_model(self):
        with saved_case() as (case, f, service, work):
            ledger, ref = f["ledger"], f["ref"]
            old = ledger.events()
            claims = {}
            for field in (
                "title",
                "authors",
                "year",
                "identifier",
                "version",
                "relevance",
            ):
                result = service.claim(
                    "alice-token",
                    ref,
                    request(service, ref, work, field, "Authored review of " + field),
                )
                self.assertEqual(result["status"], "saved")
                self.assertFalse(result["stage1_complete"])
                claims[field] = result["claim_event_id"]
            snapshot = saved_reading_snapshot(case.producer, ref, work, excerpt_bytes=0)
            self.assertTrue(
                set(claims.values())
                <= {row["event_id"] for row in snapshot["existing_claims"]}
            )
            self.assertTrue(all(row["excerpt"] == "" for row in snapshot["sources"]))
            self.assertEqual(service.view("alice-token", ref, work)["model_calls"], 0)
            with self.assertRaises(SessionApiError) as refused:
                reading_prompt(snapshot)
            self.assertEqual(
                refused.exception.code,
                "reading-prompt-too-large-segmentation-unavailable",
            )
            coverage = case.stage1.read("alice-token", ref)["coverage_actions"]
            offer = next(
                o
                for o in coverage["offers"]
                if o["operation"] == "review-work" and o["document"]["work_ref"] == work
            )
            self.assertTrue(
                set(claims.values())
                <= {v["claim_ref"] for v in offer["document"]["claims"]}
            )
            bound = case.intake.read("alice-token", ref)
            review = dict(
                cluster_claims={
                    offer["document"]["clusters"][0]["cluster_id"]: claims["relevance"]
                },
                identity_status="verified",
                identity_claims={k: claims[k] for k in claims if k != "relevance"},
                closest=False,
                rationale="Explicit authored review; not a real identity attestation",
            )
            case.stage1.coverage(
                "alice-token",
                ref,
                dict(
                    key="review",
                    confirmed=True,
                    operation="review-work",
                    offer_ref=offer["offer_ref"],
                    offer_sha256=offer["offer_sha256"],
                    review=review,
                    ledger_state_sha256=ledger.state_hash(),
                    **{
                        k: bound[k]
                        for k in ("revision", "input_version", "brief_sha256")
                    },
                ),
            )
            self.assertEqual(
                len(
                    set(
                        ledger.coverage_state()
                        .evidence.current()[work]["identity_claims"]
                        .values()
                    )
                ),
                5,
            )
            self.assertEqual(ledger.events()[: len(old)], old)
            self.assertTrue(validate_run(ledger.root)["valid"])
            case.runner.assert_not_called()

    def test_replay_and_duplicate_payload_refusal(self):
        with saved_case() as (case, f, service, work):
            body = request(service, f["ref"], work)
            result = service.claim("alice-token", f["ref"], body)
            events = f["ledger"].events()
            with patch.object(
                CoverageLedger, "claim", side_effect=AssertionError("duplicate")
            ):
                replay = service.claim(
                    "alice-token", f["ref"], {**body, "revision": 999}
                )
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["claim_event_id"], result["claim_event_id"])
                with self.assertRaisesRegex(SessionApiError, "idempotency"):
                    service.claim("alice-token", f["ref"], {**body, "quote": "changed"})
                with self.assertRaisesRegex(SessionApiError, "already-recorded"):
                    service.claim(
                        "alice-token", f["ref"], request(service, f["ref"], work, "new")
                    )
            self.assertEqual(events, f["ledger"].events())

    def test_invalid_stale_foreign_and_tampered_source_before_intent(self):
        with saved_case() as (case, f, service, work):
            ref = f["ref"]
            good = request(service, ref, work)
            history = case.intake.history("alice-token", ref)
            for change in (
                {"start_byte": True},
                {"end_byte": -1},
                {"source_ref": "foreign"},
                {"offer_sha256": "0" * 64},
                {"quote": "wrong"},
                {"root": "caller"},
                {"review": {**good["review"], "section": "\ud800"}},
            ):
                with (
                    self.subTest(change=change),
                    self.assertRaises((ValueError, TypeError)),
                ):
                    service.claim("alice-token", ref, {**good, **change})
                self.assertEqual(case.intake.history("alice-token", ref), history)
            with self.assertRaises(SessionApiError):
                service.view("bob-token", ref, work)
            snapshot = service._context(ref, work, None)
            entry = snapshot["source_registry_entries"][
                snapshot["sources"][0]["source_id"]
            ]
            path = case.producer.root / entry["result_path"]
            original = path.read_bytes()
            try:
                path.write_bytes(original + b" ")
                with self.assertRaises(SessionApiError):
                    service.claim("alice-token", ref, good)
            finally:
                path.write_bytes(original)
            self.assertEqual(case.intake.history("alice-token", ref), history)

    def test_post_append_unknown_survives_true_sqlite_reopen(self):
        with saved_case() as (case, f, service, work):
            body = request(service, f["ref"], work)
            append = CoverageLedger.claim

            def fail(ledger, **kwargs):
                append(ledger, **kwargs)
                raise OSError("Authored after-append failure")

            with (
                patch.object(CoverageLedger, "claim", fail),
                self.assertRaises(SessionApiError) as error,
            ):
                service.claim("alice-token", f["ref"], body)
            self.assertEqual(error.exception.receipt["status"], "execution-unknown")
            saved = f["ledger"].events()
            case.reopen()
            reopened = ProjectSavedClaimService(case.stage1, case.producer)
            with patch.object(
                CoverageLedger, "claim", side_effect=AssertionError("resend")
            ):
                self.assertEqual(
                    reopened.claim("alice-token", f["ref"], body)["status"],
                    "execution-unknown",
                )
                with self.assertRaises(SessionApiError):
                    reopened.claim("alice-token", f["ref"], {**body, "key": "new"})
            self.assertEqual(f["ledger"].events(), saved)

    def test_pagination_past_model_excerpt_and_multibyte_quote(self):
        with saved_case(long=True) as (case, f, service, work):
            view = service.view("alice-token", f["ref"], work)
            before = case.intake.history("alice-token", f["ref"])
            while "中文😀" not in view["page"]["text"]:
                view = service.view(
                    "alice-token",
                    f["ref"],
                    work,
                    view["selected_source"]["source_ref"],
                    view["page"]["next_byte"],
                )
            self.assertGreater(view["page"]["start_byte"], 12000)
            quote = "中文😀 exact late passage"
            offset = view["page"]["start_byte"] + len(
                view["page"]["text"].split(quote)[0].encode("utf8")
            )
            body = request(service, f["ref"], work)
            body.update(
                start_byte=offset,
                end_byte=offset + len(quote.encode("utf8")),
                quote=quote,
            )
            with self.assertRaises((ValueError, UnicodeError)):
                service.claim(
                    "alice-token", f["ref"], {**body, "start_byte": offset + 1}
                )
            self.assertEqual(case.intake.history("alice-token", f["ref"]), before)
            self.assertEqual(
                service.claim("alice-token", f["ref"], body)["reading_locator"][
                    "quote"
                ],
                quote,
            )

    def test_manual_receipt_does_not_block_model_draft_claims(self):
        with reading_case() as c:
            work = c["fixture"]["records"]["papers"][0]["work_id"]
            service = ProjectSavedClaimService(
                c["case"].stage1, c["case"].producer, c["models"]
            )
            service.claim("alice-token", c["ref"], request(service, c["ref"], work))
            self.assertEqual(
                c["claims"].claim("alice-token", c["ref"], draft_body(c))["status"],
                "saved",
            )

    def test_real_http_routes_auth_and_durable_refusal(self):
        token = "authored-local-token-at-least-32-characters"
        with (
            patch.object(
                fixture_module,
                "authenticate",
                lambda t: "local-viewer" if t in {token, "alice-token"} else None,
            ),
            saved_case() as (case, f, service, work),
        ):
            host = ProjectHost(
                projects=case.intake,
                credential=token,
                stage1=case.stage1,
                files={},
                views=[],
                port=0,
            )
            host.project_saved_claims = service  # Offline fixture has no live owner.
            worker = threading.Thread(
                target=host.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
            )
            worker.start()

            def http(tail, body=None, credential=token):
                client = HTTPConnection("127.0.0.1", host.server_port, timeout=30)
                headers = {
                    "Authorization": "Bearer " + credential,
                    "Origin": host.expected_origin,
                    "Content-Type": "application/json",
                }
                try:
                    client.request(
                        "POST" if body else "GET",
                        "/api/projects/" + f["ref"] + "/stage1/" + tail,
                        json.dumps(body).encode() if body else None,
                        headers,
                    )
                    response = client.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    client.close()

            try:
                status, page = http("source-claims/" + work)
                self.assertEqual(status, 200)
                self.assertEqual(page["selected_source"]["evidence_level"], "full-text")
                self.assertEqual(
                    http("source-claims/" + work, credential="foreign")[0], 401
                )
                bad = request(service, f["ref"], work)
                bad["offer_sha256"] = "0" * 64
                status, result = http("source-claim", bad)
                self.assertEqual(status, 409)
                self.assertEqual(result["receipt"]["status"], "known-unsent")
                good = request(service, f["ref"], work, "http-good")
                good["review"]["assessment"] = dict(
                    reason_code="located-source-support",
                    rationale="The authored passage explicitly states this assertion within the reviewed scope.",
                )
                saved = http("source-claim", good)[1]
                self.assertEqual(saved["status"], "saved")
                event = f["ledger"].event(saved["claim_event_id"])
                self.assertEqual(event["schema_version"], "1.1.0")
                self.assertEqual(event["assessment"], good["review"]["assessment"])
                self.assertTrue(http("source-claim", good)[1]["replayed"])
                high = request(service, f["ref"], work, "http-high", "Too high")
                relabel = _relabel(saved_claims_module.source_record, "abstract")
                with patch.object(saved_claims_module, "source_record", relabel):
                    status, result = http("source-claim", high)
                self.assertEqual(status, 409)
                self.assertEqual(
                    result["error"], "saved-claim-evidence-level-exceeds-source"
                )
                self.assertEqual(
                    {
                        k: result["detail"][k]
                        for k in (
                            "claim_evidence_level",
                            "source_evidence_level",
                            "max_claim_evidence_level",
                        )
                    },
                    dict(
                        claim_evidence_level="full-text",
                        source_evidence_level="abstract",
                        max_claim_evidence_level="abstract",
                    ),
                )
                self.assertEqual(result["receipt"]["status"], "known-unsent")
            finally:
                host.shutdown()
                host.server_close()
                worker.join(5)
                self.assertFalse(worker.is_alive())
            case.reopen()
            self.assertEqual(f["ledger"].event(saved["claim_event_id"]), event)
            from test_stage1_core_records import produced
            from research_workspace.delivery_review import derive_delivery_review
            from research_workspace.canonical_delivery import project_canonical_atlas
            from research_workspace_native.project_stage1_delivery import _io_root
            from stage1_deliverable.package import build
            from stage1_deliverable.common import sha

            f["checkpoint"] = f["ledger"].checkpoint()
            for records, _ in f["pairs"]:
                paper = records["papers"][0]
                reading = case.producer.derive_reading_payload(
                    f["ref"],
                    paper["work_id"],
                    classification=paper["classification"],
                    findings=paper["findings"],
                    roles=[],
                    expected_ledger_state_sha256=f["ledger"].state_hash(),
                )
                case.producer.register_reading(
                    f["ref"],
                    reading=reading,
                    expected_ledger_state_sha256=f["ledger"].state_hash(),
                )
            _, records_path, records = produced(case, f)
            self.assertEqual(records["schema_version"], "1.2.0")
            self.assertEqual(
                records["screening_library"]["counts"]["total_candidates"],
                len(f["ledger"].candidates()),
            )
            claim = next(
                c for c in records["claims"] if c["claim_id"] == event["event_id"]
            )
            self.assertEqual(claim["core_event"]["payload"], event)
            delivery_root = _io_root(case.fixture_root / "reason-package")
            receipt = build(records_path, delivery_root, sha(records_path.read_bytes()))
            index, files = project_canonical_atlas(
                delivery_root, "authored", receipt["manifest_sha256"]
            )
            self.assertIn("literature/claim_verification.json", files)
            row = next(
                c
                for c in derive_delivery_review(index)["claims"]
                if c["claim_id"] == event["event_id"]
            )
            self.assertEqual(row["assessment"], event["assessment"])
            case.runner.assert_not_called()


def _relabel(original, level):
    """Wrap source_record so the returned receipt reports another level."""

    def wrapped(*args, **kwargs):
        row, receipt = original(*args, **kwargs)
        receipt = dict(receipt)
        if level is None:
            receipt.pop("evidence_level")
        else:
            receipt["evidence_level"] = level
        return row, receipt

    return wrapped


class SourceEvidenceLevelTests(unittest.TestCase):
    def assertRefusedBeforeIntent(self, case, f, service, body, code, detail=None):
        history = case.intake.history("alice-token", f["ref"])
        events, state = f["ledger"].events(), f["ledger"].state_hash()
        with self.assertRaises(SessionApiError) as refused:
            service.claim("alice-token", f["ref"], body)
        self.assertEqual(refused.exception.code, code)
        self.assertEqual(refused.exception.status, 409)
        if detail is not None:
            self.assertEqual({k: refused.exception.detail[k] for k in detail}, detail)
        self.assertEqual(case.intake.history("alice-token", f["ref"]), history)
        self.assertEqual(f["ledger"].events(), events)
        self.assertEqual(f["ledger"].state_hash(), state)

    def test_get_reports_receipt_level_read_only_outside_offer_digest(self):
        with saved_case() as (case, f, service, work):
            ref = f["ref"]
            history = case.intake.history("alice-token", ref)
            events = f["ledger"].events()
            plain = saved_reading_snapshot(case.producer, ref, work, excerpt_bytes=0)
            levels = {}
            seen = saved_reading_snapshot(
                case.producer, ref, work, excerpt_bytes=0, levels_out=levels
            )
            self.assertEqual(canonical(seen), canonical(plain))
            self.assertEqual(set(levels), {s["source_id"] for s in seen["sources"]})
            view = service.view("alice-token", ref, work)
            self.assertEqual(view["selected_source"]["evidence_level"], "full-text")
            self.assertTrue(
                all(v["evidence_level"] in SOURCE_LEVELS for v in view["sources"])
            )
            # Offers computed without levels (the pre-change shape) keep digests.
            old = service._offers(service._context(ref, work, None))
            self.assertEqual(
                [
                    {k: v for k, v in o.items() if k != "evidence_level"}
                    for o in view["sources"]
                ],
                old,
            )
            self.assertEqual(case.intake.history("alice-token", ref), history)
            self.assertEqual(f["ledger"].events(), events)
            for level, expected in (
                ("metadata", "metadata"),
                ("abstract", "abstract"),
                ("scored", UNKNOWN_SOURCE_LEVEL),
                (None, UNKNOWN_SOURCE_LEVEL),
            ):
                with (
                    self.subTest(level=level),
                    patch.object(
                        sources_module,
                        "source_record",
                        _relabel(sources_module.source_record, level),
                    ),
                ):
                    relabeled = service.view("alice-token", ref, work)
                    self.assertEqual(
                        relabeled["selected_source"]["evidence_level"], expected
                    )
                    self.assertEqual(
                        relabeled["selected_source"]["offer_sha256"],
                        view["selected_source"]["offer_sha256"],
                    )

    def test_abstract_source_refuses_higher_claims_before_intent(self):
        with saved_case(source_raw=ABSTRACT_HTML) as (case, f, service, work):
            ref = f["ref"]
            view = service.view("alice-token", ref, work)
            self.assertEqual(view["selected_source"]["evidence_level"], "abstract")
            for level in ("full-text", "full_text", "primary_data_or_table"):
                with self.subTest(level=level):
                    body = request(service, ref, work, "high-" + level)
                    body["review"]["evidence_level"] = level
                    self.assertRefusedBeforeIntent(
                        case,
                        f,
                        service,
                        body,
                        "saved-claim-evidence-level-exceeds-source",
                        dict(
                            claim_evidence_level=level,
                            source_evidence_level="abstract",
                            max_claim_evidence_level="abstract",
                        ),
                    )
            # Core admits metadata claims only with a non-supporting relation.
            for level, relation in (("abstract", "supports"), ("metadata", "unclear")):
                with self.subTest(level=level):
                    body = request(
                        service, ref, work, "ok-" + level, "Within source " + level
                    )
                    body["review"].update(evidence_level=level, relation=relation)
                    result = service.claim("alice-token", ref, body)
                    self.assertEqual(result["status"], "saved")
                    self.assertEqual(
                        f["ledger"].event(result["claim_event_id"])["evidence_level"],
                        level,
                    )
            self.assertTrue(validate_run(f["ledger"].root)["valid"])

    def test_full_text_source_accepts_equal_rank_claims(self):
        with saved_case() as (case, f, service, work):
            for level in ("full-text", "primary_data_or_table"):
                body = request(service, f["ref"], work, level, "Equal " + level)
                body["review"]["evidence_level"] = level
                with self.subTest(level=level):
                    self.assertEqual(
                        service.claim("alice-token", f["ref"], body)["status"],
                        "saved",
                    )

    def test_unknown_source_level_admits_only_metadata(self):
        with saved_case() as (case, f, service, work):
            ref = f["ref"]
            relabel = _relabel(saved_claims_module.source_record, "scored")
            with patch.object(saved_claims_module, "source_record", relabel):
                body = request(service, ref, work, "unknown-high")
                body["review"]["evidence_level"] = "abstract"
                self.assertRefusedBeforeIntent(
                    case,
                    f,
                    service,
                    body,
                    "saved-claim-evidence-level-exceeds-source",
                    dict(
                        source_evidence_level=UNKNOWN_SOURCE_LEVEL,
                        max_claim_evidence_level="metadata",
                    ),
                )
                body = request(service, ref, work, "unknown-low", "Metadata only")
                body["review"].update(evidence_level="metadata", relation="unclear")
                self.assertEqual(
                    service.claim("alice-token", ref, body)["status"], "saved"
                )

    def test_each_source_is_judged_by_its_own_receipt_level(self):
        with saved_case() as (case, f, service, work):
            ref = f["ref"]
            extra = add_saved_source(case, f, ABSTRACT_HTML, "extra-source")
            view = service.view("alice-token", ref, work)
            levels = {v["source_id"]: v["evidence_level"] for v in view["sources"]}
            self.assertEqual(levels.pop(extra), "abstract")
            self.assertEqual(set(levels.values()), {"full-text"})
            full_id = next(
                v["source_id"] for v in view["sources"] if v["source_id"] != extra
            )

            def offer(source_id):
                # Offers bind the ledger state, so resolve them after each write.
                return next(
                    v["source_ref"]
                    for v in service.view("alice-token", ref, work)["sources"]
                    if v["source_id"] == source_id
                )

            # The abstract source is not the first offer, so a check that read
            # the first source would wrongly admit this claim.
            self.assertNotEqual(view["sources"][0]["source_id"], extra)
            high = request(service, ref, work, "abstract-high", source_ref=offer(extra))
            self.assertRefusedBeforeIntent(
                case,
                f,
                service,
                high,
                "saved-claim-evidence-level-exceeds-source",
                dict(
                    source_id=extra,
                    claim_evidence_level="full-text",
                    source_evidence_level="abstract",
                    max_claim_evidence_level="abstract",
                ),
            )
            ok = request(
                service,
                ref,
                work,
                "full-ok",
                "Full text",
                source_ref=offer(full_id),
            )
            self.assertEqual(service.claim("alice-token", ref, ok)["status"], "saved")
            within = request(
                service,
                ref,
                work,
                "abstract-ok",
                "Abstract level",
                source_ref=offer(extra),
            )
            within["review"]["evidence_level"] = "abstract"
            result = service.claim("alice-token", ref, within)
            self.assertEqual(result["status"], "saved")
            self.assertEqual(
                f["ledger"].event(result["claim_event_id"])["source_ref"],
                next(
                    s["text_ref"]
                    for s in service._context(ref, work, None)["sources"]
                    if s["source_id"] == extra
                ),
            )

    def test_existing_exceeding_claim_replays_without_error(self):
        with saved_case(source_raw=ABSTRACT_HTML) as (case, f, service, work):
            ref = f["ref"]
            body = request(service, ref, work, "legacy")
            self.assertEqual(body["review"]["evidence_level"], "full-text")
            # Simulate a ledger written before this check existed.
            with patch.object(
                levels_module, "claim_exceeds_source", return_value=False
            ):
                legacy = service.claim("alice-token", ref, body)
            event = f["ledger"].event(legacy["claim_event_id"])
            self.assertEqual(event["evidence_level"], "full-text")
            events = f["ledger"].events()
            with patch.object(
                CoverageLedger, "claim", side_effect=AssertionError("resend")
            ):
                replay = service.claim("alice-token", ref, {**body, "revision": 999})
            self.assertTrue(replay["replayed"])
            self.assertEqual(replay["claim_event_id"], legacy["claim_event_id"])
            self.assertEqual(f["ledger"].events(), events)
            self.assertTrue(validate_run(f["ledger"].root)["valid"])
            case.reopen()
            reopened = ProjectSavedClaimService(case.stage1, case.producer)
            view = reopened.view("alice-token", ref, work)
            self.assertEqual(view["selected_source"]["evidence_level"], "abstract")
            snapshot = saved_reading_snapshot(case.producer, ref, work, excerpt_bytes=0)
            self.assertIn(
                legacy["claim_event_id"],
                {row["event_id"] for row in snapshot["existing_claims"]},
            )
            case.stage1.read("alice-token", ref)
            within = request(reopened, ref, work, "after", "Abstract after legacy")
            within["review"]["evidence_level"] = "abstract"
            self.assertEqual(
                reopened.claim("alice-token", ref, within)["status"], "saved"
            )


class SourceLevelRankTests(unittest.TestCase):
    def test_rank_table(self):
        self.assertEqual(source_level({"evidence_level": "abstract"}), "abstract")
        self.assertEqual(source_level({}), UNKNOWN_SOURCE_LEVEL)
        self.assertEqual(source_level(None), UNKNOWN_SOURCE_LEVEL)
        cases = (
            ("full-text", "abstract", True),
            ("abstract", "metadata", True),
            ("abstract", UNKNOWN_SOURCE_LEVEL, True),
            ("metadata", UNKNOWN_SOURCE_LEVEL, False),
            ("unavailable", "metadata", False),
            ("abstract", "abstract", False),
            ("primary_data_or_table", "full-text", False),
            ("scored", "metadata", False),
            (["full-text"], "metadata", False),
        )
        for claim, source, expected in cases:
            with self.subTest(claim=claim, source=source):
                self.assertIs(claim_exceeds_source(claim, source), expected)


if __name__ == "__main__":
    unittest.main()
