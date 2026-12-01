"""Source evidence level ranking for Host claim prechecks; never Core state."""

from .session_api import SessionApiError

SOURCE_LEVELS = ("metadata", "abstract", "full-text")
UNKNOWN_SOURCE_LEVEL = "unknown"
# Core claim enum. "unavailable" asserts no text-level reading, so it never
# exceeds a source. Spelling variants of full text rank with it.
CLAIM_RANK = {
    "unavailable": -1,
    "metadata": 0,
    "abstract": 1,
    "full-text": 2,
    "full_text": 2,
    "primary_data_or_table": 2,
}


def source_level(receipt):
    """Return the SDK receipt level, or an explicit unknown value."""
    value = receipt.get("evidence_level") if isinstance(receipt, dict) else None
    return value if value in SOURCE_LEVELS else UNKNOWN_SOURCE_LEVEL


def max_claim_level(level):
    """Highest claim level a source with this receipt level admits."""
    return level if level in SOURCE_LEVELS else "metadata"


def exceeds_detail(source_id, claim_level, level):
    """Plain refusal context: what the source has and what it allows."""
    return dict(
        source_id=source_id,
        claim_evidence_level=claim_level,
        source_evidence_level=level,
        max_claim_evidence_level=max_claim_level(level),
    )


def require_within_source(claim_level, level, source_id, code):
    """Refuse (409) a claim above its source, naming both levels."""
    if claim_exceeds_source(claim_level, level):
        raise SessionApiError(
            code, detail=exceeds_detail(source_id, claim_level, level)
        )


def claim_exceeds_source(claim_level, level):
    """True when a claim asserts more than the source actually provided.

    An unknown source level is treated as metadata (conservative): only
    metadata/unavailable claims pass. Unknown claim levels are left to the
    Core payload contract, which rejects them separately.
    """
    rank = CLAIM_RANK.get(claim_level) if isinstance(claim_level, str) else None
    if rank is None:
        return False
    limit = SOURCE_LEVELS.index(level) if level in SOURCE_LEVELS else 0
    return rank > limit
