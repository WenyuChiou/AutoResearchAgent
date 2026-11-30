"""Who made each screening decision and who verified each claim.

Every value is replayed from recorded ledger events. A missing actor is
reported as ``unrecorded``; it is never counted as a human review. The
historical canonical 1.2 label ``human-reviewed`` was written for every saved
reading regardless of actor, so readers recompute it from the same events.
"""

from copy import deepcopy

ACTOR_TYPES = ("agent", "human")
VERIFIER_KEYS = ("agent", "human", "unrecorded")
LEGACY_READING_STATUS = "human-reviewed"
# What every reader displays instead of the legacy label it cannot re-derive.
LEGACY_DISPLAY = "reviewer-unrecorded-legacy"
LEGACY_NOTICE = (
    "This Stage 1 delivery was generated before reviewers were recorded;"
    " its human-reviewed label does not mean a person reviewed the paper."
)
RECORDED = "recorded-at-delivery"
DERIVED = "derived-from-legacy-delivery-events"
# reading_status of a paper with a registered reading, keyed by screening review.
READING_STATUS = {
    "human": "human-screened",
    "agent-unreviewed": "agent-screened-unreviewed",
    "agent-human-confirmed": "agent-screened-human-confirmed",
    "agent-human-overridden": "agent-screened-human-overridden",
    "human-after-unrecorded": "human-screened-prior-actor-unrecorded",
    "unrecorded": "screening-actor-unrecorded",
}
LABELS = {
    "human": "human-screened",
    "agent-unreviewed": "agent-screened, not reviewed by a human",
    "agent-human-confirmed": "agent-screened, then confirmed by a human",
    "agent-human-overridden": "agent-screened, then overridden by a human",
    "human-after-unrecorded": "human-screened after a decision with no recorded actor",
    "unrecorded": "screening actor unrecorded",
    "not-screened": "not screened",
}
DECISIONS = ("include", "exclude", "pending", "not-screened")
REGISTERED_BY = (None, "agent", "human", "unrecorded")
# Screening reviews Stage 2 lists as unresolved: no person decided them.
UNREVIEWED = ("agent-unreviewed", "unrecorded")


def display_status(value):
    """The label shown to people; the legacy value is never shown as human."""
    return LEGACY_DISPLAY if value == LEGACY_READING_STATUS else value


def actor_type(value):
    return value if value in ACTOR_TYPES else "unrecorded"


def claim_verifier(event):
    verifier = event.get("verifier")
    return actor_type(verifier.get("actor_type") if type(verifier) is dict else None)


def screening_review(history):
    """Classify one work's ordered DecisionEvent history.

    Only the current decision counts. A current human decision that follows an
    earlier agent decision is a confirmation when it keeps that decision's
    value and an override when it changes it. When the latest earlier
    non-human decision has no recorded actor, it is not guessed to be an agent.
    """
    if not history:
        return "not-screened", None
    current = actor_type(history[-1].get("actor_type"))
    if current != "human":
        return ("agent-unreviewed" if current == "agent" else "unrecorded"), None
    earlier = [d for d in history[:-1] if actor_type(d.get("actor_type")) != "human"]
    if not earlier:
        return "human", None
    previous = earlier[-1]
    if actor_type(previous.get("actor_type")) != "agent":
        return "human-after-unrecorded", None
    confirmed = previous["new_decision"] == history[-1]["new_decision"]
    return (
        "agent-human-confirmed" if confirmed else "agent-human-overridden",
        previous["event_id"],
    )


def paper_provenance(row, claim_ids, reading_registered_by, basis):
    """Replay one screening-library row; the reading actor comes from its registry."""
    history = row["decision_history"]
    review, agent = screening_review(history)
    current = history[-1] if history else None
    counts = dict.fromkeys(VERIFIER_KEYS, 0)
    for claim in row["claims"]:
        if claim["event_id"] in claim_ids:
            counts[claim_verifier(claim)] += 1
    coverage = row["current_review"]
    return {
        "basis": basis,
        "screening_review": review,
        "screening_decision_event_id": None if current is None else current["event_id"],
        "screening_decision_actor_type": None
        if current is None
        else actor_type(current.get("actor_type")),
        "superseded_agent_decision_event_id": agent,
        "claim_verifier_counts": counts,
        "coverage_review_actor_type": None
        if coverage is None
        else actor_type(coverage.get("assessor_type")),
        "reading_registered_by": reading_registered_by,
    }


def recorded(records):
    """True for packages written with per-paper provenance (all-or-none)."""
    flags = {"review_provenance" in paper for paper in records["papers"]}
    if len(flags) > 1:
        from .common import DeliverableError

        raise DeliverableError("review provenance must cover every paper or none")
    return flags == {True}


def _rows(records):
    return {row["work_id"]: row for row in records["screening_library"]["rows"]}


def record_papers(records, registered_by):
    """Producer: write provenance and the matching reading_status in place."""
    rows = _rows(records)
    for paper in records["papers"]:
        read = paper["reading_status"] != "discovery-only"
        provenance = paper_provenance(
            rows[paper["work_id"]],
            paper["claim_ids"],
            registered_by.get(paper["work_id"], "unrecorded") if read else None,
            RECORDED,
        )
        paper["review_provenance"] = provenance
        if read:
            paper["reading_status"] = READING_STATUS[provenance["screening_review"]]


def normalized_paper(paper, records):
    """Return the paper as researchers may read it; never trust a legacy label."""
    paper = deepcopy(paper)
    if "review_provenance" in paper or "reading_status" not in paper:
        return paper
    read = paper["reading_status"] != "discovery-only"
    provenance = paper_provenance(
        _rows(records)[paper["work_id"]],
        paper["claim_ids"],
        "unrecorded" if read else None,
        DERIVED,
    )
    paper["review_provenance"] = provenance
    if read:
        paper["reading_status"] = READING_STATUS[provenance["screening_review"]]
    return paper


def summary_lines(records):
    """Plain counts shown in the README and coverage record."""
    papers = [normalized_paper(paper, records) for paper in records["papers"]]
    rows = _rows(records)
    verifiers = [
        claim_verifier(claim["core_event"]["payload"])
        if "core_event" in claim
        else "unrecorded"
        for claim in records["claims"]
    ]
    lines = [
        "Screening provenance for "
        + str(len(papers))
        + " papers, split by the current screening decision (who made that"
        " decision, replayed from the recorded ledger events; an unrecorded"
        " actor is never counted as a human):",
    ]
    for decision in DECISIONS:
        reviews = [
            paper["review_provenance"]["screening_review"]
            for paper in papers
            if rows[paper["work_id"]]["screening_status"] == decision
        ]
        lines.append(
            f"{decision} ({len(reviews)} papers): "
            + "; ".join(f"{LABELS[key]}: {reviews.count(key)}" for key in LABELS)
        )
    lines.append(
        "Evidence claims by verifier: "
        + "; ".join(f"{key}: {verifiers.count(key)}" for key in VERIFIER_KEYS)
    )
    # Only recorded packages reach this function (views.py), so there is no
    # legacy branch here; legacy packages are flagged by review_notices.
    return lines


def screened_by_text(paper):
    """One report line: who made the current screening decision, or None.

    Stage 2 delivery reports are replayed byte for byte, so rows without
    review_provenance (every packet activated before this field) render as
    before; their legacy label is flagged through review_notices instead.
    """
    provenance = paper.get("review_provenance")
    if provenance is None:
        return None
    return (
        f"{LABELS[provenance['screening_review']]} (decision "
        f"{provenance['screening_decision_event_id'] or 'none'}, actor "
        f"{provenance['screening_decision_actor_type'] or 'none'}; reading "
        f"registered by {provenance['reading_registered_by'] or 'none'})"
    )


def review_notices(literature):
    """Stage 2 unresolved notices recomputed from the packet's own literature."""
    notices = []
    for paper in literature:
        if paper.get("origin") != "stage1":
            continue
        provenance = paper.get("review_provenance")
        if provenance is None:
            if paper.get("reading_status") == LEGACY_READING_STATUS:
                notices.append(
                    f"Paper {paper['work_id']}: reading status {LEGACY_DISPLAY}. "
                    + LEGACY_NOTICE
                )
            continue
        if provenance["screening_review"] not in UNREVIEWED:
            continue
        counts = provenance["claim_verifier_counts"]
        note = (
            "not reviewed by a human"
            if provenance["screening_review"] == "agent-unreviewed"
            else "screening actor unrecorded"
        )
        notices.append(
            f"Paper {paper['work_id']}: the current screening decision "
            f"{provenance['screening_decision_event_id']} is "
            f"{paper.get('reading_status', provenance['screening_review'])} ({note});"
            " its evidence claims were verified by "
            f"agent={counts['agent']}, human={counts['human']}, "
            f"unrecorded={counts['unrecorded']}. Confirm or override the "
            "screening in Stage 1 before treating it as a human judgment."
        )
    return notices


def annotate_manifests(records, manifests):
    """Add each attempt's paper screening provenance to paper_manifest rows."""
    if not recorded(records):
        return manifests
    papers = {paper["work_id"]: paper for paper in records["papers"]}
    return [
        {
            **row,
            "reading_status": papers[row["work_id"]]["reading_status"],
            "screening_review": papers[row["work_id"]]["review_provenance"][
                "screening_review"
            ],
        }
        for row in manifests
    ]
