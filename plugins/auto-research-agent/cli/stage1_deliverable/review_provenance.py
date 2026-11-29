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
RECORDED = "recorded-at-delivery"
DERIVED = "derived-from-legacy-delivery-events"
# reading_status of a paper with a registered reading, keyed by screening review.
READING_STATUS = {
    "human": "human-screened",
    "agent-unreviewed": "agent-screened-unreviewed",
    "agent-human-confirmed": "agent-screened-human-confirmed",
    "agent-human-overridden": "agent-screened-human-overridden",
    "unrecorded": "screening-actor-unrecorded",
}
LABELS = {
    "human": "human-screened",
    "agent-unreviewed": "agent-screened, not reviewed by a human",
    "agent-human-confirmed": "agent-screened, then confirmed by a human",
    "agent-human-overridden": "agent-screened, then overridden by a human",
    "unrecorded": "screening actor unrecorded",
    "not-screened": "not screened",
}
REGISTERED_BY = (None, "agent", "human", "unrecorded")


def actor_type(value):
    return value if value in ACTOR_TYPES else "unrecorded"


def claim_verifier(event):
    verifier = event.get("verifier")
    return actor_type(verifier.get("actor_type") if type(verifier) is dict else None)


def screening_review(history):
    """Classify one work's ordered DecisionEvent history.

    Only the current decision counts. A current human decision that follows an
    earlier non-human decision is a confirmation when it keeps the latest such
    decision's value and an override when it changes it.
    """
    if not history:
        return "not-screened", None
    current = actor_type(history[-1].get("actor_type"))
    if current != "human":
        return ("agent-unreviewed" if current == "agent" else "unrecorded"), None
    earlier = [d for d in history[:-1] if actor_type(d.get("actor_type")) != "human"]
    if not earlier:
        return "human", None
    agent = earlier[-1]
    confirmed = agent["new_decision"] == history[-1]["new_decision"]
    return (
        "agent-human-confirmed" if confirmed else "agent-human-overridden",
        agent["event_id"],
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
    reviews = [
        paper["review_provenance"]["screening_review"]
        for paper in papers
        if "review_provenance" in paper
    ]
    verifiers = [
        claim_verifier(claim["core_event"]["payload"])
        if "core_event" in claim
        else "unrecorded"
        for claim in records["claims"]
    ]
    return [
        "Screening provenance for "
        + str(len(papers))
        + " papers (who made the current screening decision, replayed from"
        " the recorded ledger events; an unrecorded actor is never counted as"
        " a human):",
        "; ".join(f"{LABELS[key]}: {reviews.count(key)}" for key in LABELS),
        "Evidence claims by verifier: "
        + "; ".join(f"{key}: {verifiers.count(key)}" for key in VERIFIER_KEYS),
    ]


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
