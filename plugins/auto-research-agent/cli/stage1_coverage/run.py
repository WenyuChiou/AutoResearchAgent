"""Append coverage actions to the existing ledger; never execute a network request."""

from contextlib import contextmanager

from stage1_ledger.store import Ledger
from stage1_ledger.journal import decode, mutation, contained
from .evidence import agent_assessor
from .plan import validate_bundle
from .rounds import PROVIDER_TOTAL_RULE, CoverageReplay, require
from .writer_lock import hold_writer_lock, owner_record


class CoverageLedger(Ledger):
    @contextmanager
    def writing(self, *, repair=True):
        from stage1_ledger.contracts import check_manifest

        owner = owner_record(self.root, self.clock)
        if owner is None:
            with super().writing(repair=repair):
                yield
            return
        check_manifest(self.manifest)
        with hold_writer_lock(self.root, owner):
            self.reconcile(repair=repair)
            yield

    def coverage_state(self):
        state = CoverageReplay(self.manifest, self.read_ref)
        for row in self.events():
            state.observe(row["payload"])
        return state

    def _coverage_append(self, payload):
        state = self.coverage_state()
        state.observe(payload)
        return self.append(payload)

    @mutation
    def bind_plan(
        self,
        directory,
        *,
        backends,
        limit,
        citation_backends=None,
        truncation_rule=PROVIDER_TOTAL_RULE,
    ):
        require(self.coverage_state().plan is None, "plan-already-bound")
        report = validate_bundle(directory)
        require(report["valid"], "invalid-plan-bundle: " + "; ".join(report["errors"]))
        raw = contained(directory.resolve(), "coverage_plan.json").read_bytes()
        plan = decode(raw, "coverage plan")
        require(
            plan["proposal"]["topic"] == self.manifest["research_run"]["objective"],
            "plan-topic-mismatch",
        )
        require(not self.coverage_state().starts, "plan-must-precede-search")
        ref = self._save(raw, producer="stage1-plan", artifact_type="coverage-input")
        payload = dict(
            kind="CoveragePlanBound",
            plan_ref=ref,
            backends=backends,
            limit=limit,
            # Always written so replay never depends on the code default.
            truncation_rule=truncation_rule,
        )
        if citation_backends is not None:
            payload["citation_backends"] = citation_backends
        return self._coverage_append(payload)

    @mutation
    def open_round(self):
        state = self.coverage_state()
        return self._coverage_append(
            dict(kind="CoverageRoundOpened", round_number=len(state.closed) + 1)
        )

    def start_planned(self, planned_id):
        return self.start("search", self.coverage_state().arguments(planned_id))

    def start_expansion(self, operation, work_id, version_id):
        return self.start(
            "search",
            self.coverage_state().expansion_arguments(operation, work_id, version_id),
        )

    @mutation
    def review_work(
        self,
        *,
        work_id,
        version_id,
        cluster_claims,
        identity_status,
        identity_claims,
        closest,
        assessor,
        rationale,
        assessor_type=None,
    ):
        evidence = self.coverage_state().evidence
        require(
            work_id in evidence.candidates and work_id in evidence.decisions,
            "coverage-review-missing-context",
        )
        # Structured actor; omission (historical callers) is read as unrecorded.
        require(
            assessor_type in {None, "agent", "human"}, "coverage-review-assessor-type"
        )
        require(
            not (assessor_type == "human" and agent_assessor(assessor)),
            "coverage-review-assessor-type-conflict",
        )
        previous = evidence.reviews.get(work_id)
        payload = dict(
            kind="CoverageWorkReview",
            work_id=work_id,
            version_id=version_id,
            candidate_event_id=evidence.candidates[work_id]["event_id"],
            decision_event_id=evidence.decisions[work_id]["event_id"],
            cluster_claims=cluster_claims,
            identity_status=identity_status,
            identity_claims=identity_claims,
            closest=closest,
            assessor=assessor,
            rationale=rationale,
            scope="reviewer-attestation",
            replaces_event_id=previous["event_id"] if previous else None,
        )
        if assessor_type is not None:
            payload["assessor_type"] = assessor_type
        return self._coverage_append(payload)

    @mutation
    def receipt(
        self, query_event_id, *, truncated, note, truncation_acknowledgment=None
    ):
        state = self.coverage_state()
        previous = state.receipts.get(query_event_id)
        payload = dict(
            kind="CoverageReceipt",
            query_event_id=query_event_id,
            truncated=truncated,
            note=note,
            replaces_event_id=previous["event_id"] if previous else None,
        )
        if truncation_acknowledgment is not None:
            # Accepting a truncation is the researcher's own decision. Core only
            # refuses a name that declares an automated actor ("agent:"/"ai:");
            # whether the caller is really a person is decided by the Host,
            # which sets the actor per route. Old saved agent acceptances
            # never count (see CoverageReplay.truncation).
            require(
                not (
                    type(truncation_acknowledgment) is dict
                    and agent_assessor(truncation_acknowledgment.get("acknowledged_by"))
                ),
                "truncation-acknowledgment-human-only",
            )
            payload["truncation_acknowledgment"] = truncation_acknowledgment
        return self._coverage_append(payload)

    @mutation
    def close_round(self):
        state = self.coverage_state()
        return self._coverage_append(
            dict(
                kind="CoverageRoundClosed",
                round_number=state.active,
                summary=state.summary(),
            )
        )

    @mutation
    def human_action(
        self, *, action, actor, user_input, reviewed_state_sha256, cluster_id=None
    ):
        from stage1_ledger.validation import validate_run

        require(validate_run(self.root)["valid"], "invalid-reviewed-state")
        return self._coverage_append(
            dict(
                kind="CoverageHumanAction",
                action=action,
                actor=actor,
                user_input=user_input,
                reviewed_state_sha256=reviewed_state_sha256,
                cluster_id=cluster_id,
            )
        )
