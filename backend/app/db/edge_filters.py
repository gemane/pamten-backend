"""Which edges a read takes: those in force today or on a given day, and none that
only repeats a path of direct edges. Conditions for a Cypher WHERE, shared by
the profile, the ownership totals and the lists of owners."""
from datetime import datetime, timezone


def today() -> str:
    """The day an end is measured against: UTC, as every date the app writes."""
    return datetime.now(timezone.utc).date().isoformat()


def has_ended(until) -> bool:
    """Whether an edge with this `until` is over. An end that lies ahead is an
    announcement: a company reports in December that its CFO leaves in
    February, and until then that is still its CFO (findings item 415). On the
    day itself it is over, as `until <= as_of` is in a past view."""
    return bool(until) and str(until) <= today()


def not_ended(rel: str = "") -> str:
    """`has_ended`'s counterpart as a condition, in Cypher (``rel`` = the edge's
    name) and in SQL over an edge type (no ``rel``): no end, or one that lies
    ahead. Whoever reads "what holds today" asks this, never `until IS NULL`,
    which means only that no end is known. The day stands in the text, not in a
    parameter, so that no caller can forget to bind it."""
    until = f"{rel}.until" if rel else "until"
    return f"({until} IS NULL OR {until} > '{today()}')"


def ended(rel: str) -> str:
    """The other half of `not_ended`, for a list of what is over."""
    return f"({rel}.until IS NOT NULL AND {rel}.until <= '{today()}')"


# Redundant ultimate-parent edges are excluded from BOTH the lists and the counts,
# so the panel and the graph describe the same company the same way. Two views
# disagreeing about who owns what is worse than either answer alone.
#
# GLEIF often states a pair twice — "X is the direct parent of Y" AND "X is the
# ultimate parent of Y" — which showed the same owner twice in the owners list and
# repeated a company at every level of a group's tree. `shortcut` is set by
# maintenance.mark_ownership_shortcuts on edges proven to duplicate a path of
# direct edges; NULL means unproven and is always kept.
_NOT_A_SHORTCUT = "({rel}.shortcut IS NULL OR {rel}.shortcut <> true)"


def _active_clause(rel: str, as_of: str | None) -> str:
    """Which edges count as "in force": in the present those that have not ended
    (`not_ended`); as of a date, the ones started by it and not ended by it.

    A stated start (`since` with no `since_basis`) after the date excludes the
    edge. A `first_listed` `since` is a LOWER bound — the oldest subsidiary list
    naming the company, which may well have held it earlier — so it never
    excludes; the client shows such an edge dimmed before that date rather than
    hiding what may have existed. A `newly_listed` one excludes like a stated
    start: the list for the year before was read and does not name the company,
    nor any older one ("first listed 2025") — not proof of a start, but the
    filings' own answer, and the product decision is to hide it before then. `until <= as_of` means ended by the date
    (`until_reason` 'withdrawn' always comes with an `until`). ISO strings
    compare as dates; a partial "2023-04-00" sorts where April 2023 belongs."""
    if as_of is None:
        return not_ended(rel)
    from app.scraper.owns_merge import started_by_clause
    return (f"{started_by_clause(rel + '.')} "
            f"AND ({rel}.until IS NULL OR {rel}.until > $as_of)")


def _as_of_params(entity_id: str, as_of: str | None) -> dict:
    """`$as_of` is bound only when a date was asked for — the present-day
    queries do not mention it, and an unused bound parameter is not something
    to hand ArcadeDB on every profile read."""
    return {"id": entity_id, **({"as_of": as_of} if as_of else {})}
