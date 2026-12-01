"""Replay frozen plans, exact query bindings and complete-round receipts."""

from stage1_ledger.journal import LedgerError, decode, canonical, digest, is_state_event
from stage1_ledger.semantics import SUCCESS
from .plan import derive

# Legacy: a query at the result cap is always truncated (no continuation record).
LEGACY_RULE = "result-count-cap-v1"
# Default for new bindings: provider totals decide; known truncation may be
# accepted only through an explicit, recorded researcher acknowledgment.
PROVIDER_TOTAL_RULE = "provider-total-acknowledged-v1"
TRUNCATION_RULES = (PROVIDER_TOTAL_RULE, LEGACY_RULE)
# Only totals copied from a saved provider response count as facts; anything a
# caller states (for example in an offline ledger) is treated as unknown.
TRUSTED_TOTAL_SOURCES = {"openalex:meta.count"}
# The reason must say why reading only the first N results is acceptable.
MIN_RATIONALE_CHARS = 20
PLACEHOLDERS = {
    "",
    "unknown",
    "pending",
    "unclear",
    "na",
    "none",
    "todo",
    "tbd",
    "tbc",
    "x",
    "ok",
    "okay",
    "yes",
    "fine",
    "accepted",
    "accept",
    "seenote",
    "asabove",
    "same",
}
ACKNOWLEDGMENT_FIELDS = {
    "truncated_backends",
    "rationale",
    "acknowledged_by",
    "reviewed_state_sha256",
}


def require(condition, message):
    if not condition:
        raise LedgerError(message)


class CoverageReplay:
    def __init__(self, manifest, read_ref):
        from .evidence import EvidenceReplay

        self.manifest, self.read_ref = manifest, read_ref
        self.plan = self.plan_ref = self.binding = self.active = None
        self.queries, self.starts, self.completed, self.receipts = {}, {}, {}, {}
        self.finishes = {}
        self.works, self.baseline = set(), set()
        self.closed = []
        self.evidence = EvidenceReplay()
        self.round_yields, self.human_actions, self.material = [], [], []

    def expansion_arguments(self, operation, work_id, version_id):
        require(self.active is not None, "coverage-round-not-open")
        require(
            operation in {"references", "cited-by", "enrich", "verify"},
            "unknown-expansion-operation",
        )
        work = self.evidence.candidates.get(work_id)
        require(
            work and version_id in work["version_ids"],
            "expansion-needs-discovered-version",
        )
        return dict(
            operation=operation,
            limit=self.binding["limit"],
            coverage=dict(
                plan_event_id=self.binding["event_id"],
                round_number=self.active,
                seed_work_id=work_id,
                seed_version_id=version_id,
            ),
        )

    def arguments(self, planned_id):
        require(self.active is not None, "coverage-round-not-open")
        require(planned_id in self.queries, "unknown-planned-query")
        query = self.queries[planned_id]
        return dict(
            query=query["query"],
            year=query["year"],
            rank_by=query["rank_by"],
            limit=self.binding["limit"],
            coverage=dict(
                plan_event_id=self.binding["event_id"],
                round_number=self.active,
                planned_query_id=planned_id,
            ),
        )

    def check_start(self, payload):
        if self.plan is None:
            return
        if payload["operation"] == "search":
            arguments = payload["arguments"]
            require(
                isinstance(arguments.get("coverage"), dict), "coverage-query-binding"
            )
            if "seed_work_id" in arguments.get("coverage", {}):
                seed = arguments["coverage"]
                require(
                    arguments
                    == self.expansion_arguments(
                        arguments.get("operation"),
                        seed["seed_work_id"],
                        seed.get("seed_version_id"),
                    ),
                    "coverage-expansion-binding",
                )
                return
            planned = arguments.get("coverage", {}).get("planned_query_id")
            require(planned in self.queries, "coverage-query-binding")
            require(arguments == self.arguments(planned), "coverage-query-binding")
        else:
            parent = self.starts.get(payload.get("parent_id"), {})
            expected = self.backends_for(parent.get("arguments", {}))
            require(payload["backend"] in expected, "unplanned-backend")

    def backends_for(self, arguments):
        if arguments.get("operation") == "enrich":
            return [
                name
                for name in self.binding["backends"]
                if name in {"openalex", "arxiv", "semantic-scholar"}
            ]
        if arguments.get("operation") == "verify":
            seed = arguments.get("coverage", {})
            work = self.evidence.candidates.get(seed.get("seed_work_id"), {})
            records = [
                d["record"]
                for d in work.get("discoveries", [])
                if d["version_id"] == seed.get("seed_version_id")
            ]
            return ["doi.org"] if any(r.get("doi") for r in records) else ["arxiv.org"]
        if arguments.get("operation") in {"references", "cited-by"}:
            return self.binding.get("citation_backends", self.binding["backends"])
        return self.binding["backends"]

    def summary(self):
        require(self.active is not None, "coverage-round-not-open")
        starts = {
            i: p
            for i, p in self.starts.items()
            if p["operation"] == "search"
            and p["arguments"].get("coverage", {}).get("round_number") == self.active
        }
        results = [p for p in self.completed.values() if p["query_id"] in starts]
        require(len(results) == len(starts), "round-has-pending-actions")
        attempted = {
            p["arguments"]["coverage"].get("planned_query_id") for p in results
        }
        missing = [i for i in self.queries if i not in attempted]
        failed, truncated, acknowledged = [], [], []
        for result in results:
            event_id = result["event_id"]
            if result["outcome"] not in SUCCESS or set(
                result["attempted_backends"]
            ) != set(self.backends_for(result["arguments"])):
                failed.append(event_id)
            status = self.truncation(result)
            if status != "not-truncated":
                truncated.append(event_id)
            if status == "acknowledged":
                acknowledged.append(event_id)
        summary = dict(
            complete=not (missing or failed or set(truncated) - set(acknowledged)),
            query_event_ids=[p["event_id"] for p in results],
            missing_planned_ids=missing,
            failed_query_ids=failed,
            truncated_query_ids=truncated,
            new_discovered_work_ids=sorted(self.works - self.baseline),
        )
        if self.rule() == PROVIDER_TOTAL_RULE:
            # Acknowledged queries stay listed as truncated; never relabelled.
            summary["acknowledged_truncated_query_ids"] = acknowledged
        return summary

    def rule(self):
        return self.binding.get("truncation_rule", LEGACY_RULE)

    def provider_facts(self, result):
        """Per-backend provider totals; a missing record is an explicit unknown."""
        facts = []
        for completion_id in result["completion_ids"]:
            finish = self.finishes[completion_id]
            total = finish.get("provider_total") or dict(
                status="unknown", reason="not-recorded"
            )
            facts.append(
                dict(
                    backend=self.starts[finish["attempt_id"]]["backend"],
                    retrieved_count=finish["result_count"],
                    provider_total=total,
                )
            )
        return facts

    @staticmethod
    def trusted(total):
        return (
            total["status"] == "reported"
            and total.get("source") in TRUSTED_TOTAL_SOURCES
        )

    def truncated_backends(self, result):
        """Return (known truncations, count of results with no usable total)."""
        known, unknown_count = [], 0
        for fact in self.provider_facts(result):
            total = fact["provider_total"]
            if not self.trusted(total):
                unknown_count += fact["retrieved_count"]
            elif total["count"] > fact["retrieved_count"]:
                known.append(
                    dict(
                        backend=fact["backend"],
                        provider_total=total["count"],
                        retrieved_count=fact["retrieved_count"],
                    )
                )
        return sorted(known, key=lambda row: row["backend"]), unknown_count

    def truncation(self, result):
        """Classify one query as not-truncated, truncated, acknowledged or
        agent-acknowledged (an automated acceptance that never counts)."""
        receipt = self.receipts.get(result["event_id"])
        if self.rule() == LEGACY_RULE:
            # At the cap, absence of an explicit provider continuation record
            # cannot establish exhaustiveness. Even a false caller flag cannot
            # bypass it.
            if (
                receipt is None
                or receipt["truncated"] is not False
                or result["result_count"] >= self.binding["limit"]
            ):
                return "truncated"
            return "not-truncated"
        known, unknown_count = self.truncated_backends(result)
        if unknown_count >= self.binding["limit"]:
            # Without a provider total the legacy cap rule still applies to the
            # backends that reported nothing; that case cannot be acknowledged.
            return "truncated"
        if known:
            if (
                receipt is not None
                and receipt["truncated"] is True
                and "truncation_acknowledgment" in receipt
            ):
                from .evidence import agent_assessor

                value = receipt["truncation_acknowledgment"]
                if agent_assessor(value["acknowledged_by"]):
                    # Saved before the human-only rule: replayed and shown,
                    # never counted as the researcher's acceptance.
                    return "agent-acknowledged"
                return "acknowledged"
            return "truncated"
        if all(self.trusted(f["provider_total"]) for f in self.provider_facts(result)):
            # Every backend has a saved total proving it was read in full:
            # decided from facts, no receipt needed. A reviewer may still mark
            # it truncated; that is honoured.
            if receipt is not None and receipt["truncated"] is True:
                return "truncated"
            return "not-truncated"
        if receipt is None or receipt["truncated"] is not False:
            return "truncated"
        return "not-truncated"

    def check_acknowledgment(self, payload, result):
        value = payload.get("truncation_acknowledgment")
        if value is None:
            return
        require(self.rule() == PROVIDER_TOTAL_RULE, "acknowledgment-needs-total-rule")
        require(
            type(value) is dict
            and set(value) == ACKNOWLEDGMENT_FIELDS
            and isinstance(value["truncated_backends"], list)
            and isinstance(value["rationale"], str)
            and isinstance(value["acknowledged_by"], str)
            and value["acknowledged_by"].strip()
            and isinstance(value["reviewed_state_sha256"], str),
            "acknowledgment-invalid",
        )
        require(payload["truncated"] is True, "acknowledgment-requires-truncated")
        # Bind the decision to the exact ledger state the person reviewed.
        require(
            value["reviewed_state_sha256"]
            == digest(canonical(dict(manifest=self.manifest, events=self.material))),
            "stale-acknowledgment",
        )
        known, unknown_count = self.truncated_backends(result)
        require(
            known and unknown_count < self.binding["limit"],
            "acknowledgment-needs-known-truncation",
        )
        require(value["truncated_backends"] == known, "acknowledgment-facts-mismatch")
        rationale = value["rationale"].strip()
        normalized = "".join(ch for ch in rationale.casefold() if ch.isalnum())
        require(
            normalized not in PLACEHOLDERS
            and len(rationale) >= MIN_RATIONALE_CHARS
            and len(rationale.encode("utf8")) <= 1024,
            "acknowledgment-rationale-invalid",
        )

    def observe(self, payload):
        kind = payload["kind"]
        if kind == "CoveragePlanBound":
            require(self.plan is None, "plan-already-bound")
            require(not self.starts, "plan-must-precede-search")
            plan = decode(self.read_ref(payload["plan_ref"]), "bound plan")
            expected, queries = derive(
                plan["proposal"], as_of=plan["as_of"], actor=plan["actor"]
            )
            require(plan == expected, "bound-plan-replay")
            require(
                plan["proposal"]["topic"] == self.manifest["research_run"]["objective"],
                "plan-topic-mismatch",
            )
            require(
                payload.get("truncation_rule", LEGACY_RULE) in TRUNCATION_RULES,
                "unknown-truncation-rule",
            )
            self.plan, self.binding, self.plan_ref = plan, payload, payload["plan_ref"]
            self.queries = {q["query_id"]: q for q in queries}
        elif kind == "CoverageRoundOpened":
            require(self.plan is not None, "coverage-plan-required")
            require(self.active is None, "round-already-open")
            number = len(self.closed) + 1
            require(
                number <= self.plan["proposal"]["stop_policy"]["max_rounds"],
                "round-budget-exhausted",
            )
            require(payload["round_number"] == number, "round-sequence")
            self.active, self.baseline = number, self.works.copy()
        elif kind == "ActionStarted":
            self.check_start(payload)
            self.starts[payload["event_id"]] = payload
        elif kind == "ActionFinished":
            self.finishes[payload["event_id"]] = payload
        elif kind == "QueryEvent":
            self.completed[payload["event_id"]] = payload
        elif kind == "CandidateRevision":
            self.works.add(payload["work_id"])
        elif kind == "CoverageReceipt":
            result = self.completed.get(payload["query_event_id"])
            require(
                self.active is not None
                and result
                and result["arguments"].get("coverage", {}).get("round_number")
                == self.active,
                "receipt-requires-current-query",
            )
            previous = self.receipts.get(payload["query_event_id"])
            require(
                payload["replaces_event_id"]
                == (previous["event_id"] if previous else None),
                "receipt-history-mismatch",
            )
            self.check_acknowledgment(payload, result)
            self.receipts[payload["query_event_id"]] = payload
        elif kind == "CoverageRoundClosed":
            from .policy import record_round

            require(payload["round_number"] == self.active, "round-sequence")
            summary = self.summary()
            if payload["summary"] != summary:
                legacy = [
                    event_id
                    for event_id in payload["summary"].get(
                        "acknowledged_truncated_query_ids", []
                    )
                    if event_id in self.completed
                    and self.truncation(self.completed[event_id])
                    == "agent-acknowledged"
                ]
                if legacy:
                    # Fail closed: this round was closed counting an automated
                    # acceptance, which no longer counts. Never pass silently.
                    raise LedgerError(
                        "coverage-legacy-agent-truncation-ack: round "
                        f"{payload['round_number']} was closed counting a "
                        "truncation acceptance recorded by an automated actor "
                        f"({', '.join(legacy)}); only the researcher can accept a "
                        "truncation. Have the researcher re-accept or re-plan "
                        "these searches in a new run."
                    )
            require(payload["summary"] == summary, "coverage-round-replay")
            self.closed.append(payload)
            record_round(self, payload)
            self.active = None
        elif kind == "CoverageHumanAction":
            require(self.plan is not None, "coverage-plan-required")
            expected_hash = digest(
                canonical(dict(manifest=self.manifest, events=self.material))
            )
            require(
                payload["reviewed_state_sha256"] == expected_hash,
                "stale-human-authorization",
            )
            clusters = {c["cluster_id"] for c in self.plan["proposal"]["clusters"]}
            require(
                (
                    payload["action"] == "request-cluster"
                    and payload["cluster_id"] in clusters
                )
                or (
                    payload["action"] == "accept-stop" and payload["cluster_id"] is None
                ),
                "human-action-cluster",
            )
            self.human_actions.append(payload)
        self.evidence.observe(payload, self.plan)
        if is_state_event(payload):
            self.material.append(payload)
