"""One active OWNS edge per (owner, owned) pair, whichever sources assert it.

A pair used to get one edge PER SOURCE: each writer looked only for the edge it
had written itself (SEC by ``source_id``, GLEIF by its direct/indirect marker,
UK PSC by its ``psc_self_link``), so the second source to state a relationship
drew a second edge beside the first. News Corp's timeline listed Dow Jones twice
(SEC's "since 2013 or earlier" and GLEIF's 2024), and the duplicate-edge cleanup
after every GLEIF import deleted the SEC edge, date and all, for the next SEC
scrape to draw again.

Now every writer takes over the pair's active edge, whoever drew it, and this
module is the rule for how two assertions share that edge:

* **The answer** — stake, type, share counts, source, link, credibility, filing
  type, end date (``ANSWER_FIELDS``) — belongs to ONE source and moves as a unit,
  so an edge never cites one source with another's link or number. The source
  that ranks higher (``answer_rank``: official tier, then a stated stake, then
  credibility) holds it; on a tie the source already holding it keeps it, so
  two sources re-asserting the same pair on alternate nights cannot flip the
  edge back and forth. Every source's own answer is kept in its Claim
  regardless.

  Between two statements of equal credibility, a holder's open 13D/G (beneficial)
  ranks above a Form 3/4 (of record) — ``statement_rank``, findings item 73.

  ONE source is a different matter: its newer statement replaces its older one
  (``supersedes``: same source, equal rank, a later ``source_date`` — then a
  later ``last_scraped_at``). The live writers do this by nature (a source
  updating the edge it holds), and the fold does it for the bulk case, where a
  re-import draws a second edge beside the old one and the dedup keeps
  whichever ``_losers`` prefers: on dev the UK register's 2016 edge, carrying
  GLEIF's ``direct`` marker, outlived the 2026 re-import's twin three times, and
  the edge kept citing a nine-year-old statement of the same source. A changed
  stake would have been kept old the same way.

  Among official sources a stated stake ranks first, because a subsidiary list
  is silent, not "undisclosed": SEC's Exhibit 21 (credibility 98) names a
  company without a number, and letting it displace the UK register's 75%
  (credibility 97) would make the edge know less than the evidence behind it.
  The tier comes before the stake so a community source's figure never
  displaces a register's "owns, amount not stated" (``app.claims.best_claim``
  ranks claims the same way).

* **The start date** is combined, not taken from the answer's source: the
  earliest date any source gives (``combine_since``). A date read off the
  annual lists keeps its label (``since_basis``): ``"first_listed"`` — the
  oldest Exhibit 21 naming the subsidiary, "since 2013 or earlier" — or
  ``"newly_listed"`` — the list before did not name it, "first listed 2025".
  A stated start on or before it replaces it.

* **Structure** one source contributes — GLEIF's direct/indirect marker and
  ultimate-parent fields, the PSC appointment link — stays on the edge whoever
  holds the answer (``STRUCTURAL_FIELDS``). A direct/indirect marker inferred
  from a filer's layout (SEC Exhibit 21) carries ``structure_basis``; a stated
  one has none, and is never replaced by an inferred one.
"""
from __future__ import annotations

import re

from app.scraper.edge_schema import STALE_CLEAR, read_rank

#: One source's answer about the pair. Moved together, never mixed across sources.
ANSWER_FIELDS: tuple = (
    "stake_percent", "voting_power_pct", "bloc_percent", "ownership_type",
    "share_class", "shares", "shares_outstanding", "denominator_date", "filed_stake_percent", "event_date", "cover_cusip", "co_filers", "voting_shares", "value_usd",
    # that count over every ordinary share of the issuer (edge_schema.COMPANY_SHARE):
    # computed from this answer's `shares`, so it goes where the answer goes, and with
    # it what the holder has of the classes it does not speak of (OTHER_CLASSES)
    "company_percent", "company_shares", "company_as_of", "company_partial", "other_classes",
    # the estimate across a share merger (edge_schema.MERGER_ESTIMATE): computed from this
    # answer's statement and total, so it goes where the answer goes
    "merger_percent", "merger_target_percent", "merger_target_name", "merger_day", "merger_source_url",
    # the holder's own list beside an older statement of its (edge_schema.OWN_LIST):
    # it stands for that statement, so it goes where the statement goes
    "own_list_day", "own_list_url", "own_list_shares", "own_list_percent", "own_list_class", "own_list_partial", "own_list_why",
    # the issued shares among that count (edge_schema.HELD): part of the same statement,
    # and whether it may hold others
    "held_shares", "held_percent", "held_day", "held_url", "filed_held_shares", "counts_unissued",
    # what that answer's percentage is of (item 239): read off its `share_class`
    "security_kind",
    # that answer's percent is a ceiling (item 291): the statement's word about its number
    "stake_is_upper_bound",
    # that answer's count contradicts its percent (item 289): a verdict on its numbers
    "count_contradicts_percent",
    "until", "until_reason", "until_source_url",
    "source_id", "credibility_score", "source_url", "source_date",
    "filing_type",
    # how reliably that source's values were read (edge_schema.READ_GRADES), and by which
    # model where one did
    "read_from", "read_by_model",
    # how far the register checked the record (edge_schema)
    "validation_sources", "validation_documents",
)

#: The start date and how it is known — combined across sources.
SINCE_FIELDS: tuple = ("since", "since_basis", "since_source_url")

#: What one source adds to the shared edge and no other source states: kept from
#: whichever edge has it.
STRUCTURAL_FIELDS: tuple = (
    "interest_types", "direct_or_indirect", "psc_self_link",
    "also_ultimate", "ultimate_since", "ultimate_until",
    # GLEIF's archive refutes any start before this (gleif_rr_history): the
    # child was still the top of a tree then
    "since_not_before",
    # the issuer's table, or another holder's statement, counts this holder's
    # shares in another's (edge_schema.COUNTED_IN) — the table pass and the
    # statements pass set and clear it
    "counted_in", "counted_in_extent", "counted_in_basis", "counted_in_quote",
    "counted_in_via", "counted_in_model", "counted_in_source_url", "counted_in_read_from",
)

#: `since_basis` values and what they mean for time travel. Every basis is a
#: LOWER bound ("held at least since") except `newly_listed`, which the product
#: treats like a stated start: the list before was read and did not name it.
#:   first_listed  — the oldest Exhibit 21 naming the subsidiary
#:   amendment     — a 13D/G amendment's date: held by then, start not seen
#:   register_start — UK PSC notified on 2016-04-06, the day the register began
#:   register_first_year — UK PSC notified in the register's first year by a
#:                    company incorporated before it: declared on its first
#:                    confirmation statement, held by then (companies_house_psc)
#:   first_reported — the earliest 13F quarter a manager reported the holding in
#:   oldest_statement — on MEMBER_OF: the oldest statement read for a 13D group
#:                    names the party (`sec_writer._settle_group_membership`);
#:                    `newly_listed` there means an older one does not
#:   gleif_registration_day — a GLEIF start that is only the child's LEI
#:                    registration day (gleif_rr.REGISTRATION_DAY)
#:   gleif_first_seen — the oldest archived GLEIF golden copy listing the
#:                    relationship (the archive begins 2018-02-09)
#: The as-of clauses (edge_filters._active_clause, subsidiary_tree.subsidiary_tree_of)
#: and the client's asOf.startedAfter read this rule, never a single value.
STATED_BASES = frozenset({"newly_listed"})


def started_by_clause(rel: str, p: str = "$") -> str:
    """The as-of condition "this edge's start does not exclude it on as_of",
    one string for every Cypher and SQL clause that needs it. ``rel`` is the
    property prefix (``"r."``, or ``""`` in SQL over the edge type), ``p`` the
    parameter marker (``$`` Cypher, ``:`` SQL). Plain comparisons, no list
    literal — ArcadeDB's Cypher rejects those."""
    not_stated = " AND ".join(f"{rel}since_basis <> '{b}'" for b in sorted(STATED_BASES))
    return (f"({rel}since IS NULL OR ({rel}since_basis IS NOT NULL AND {not_stated}) "
            f"OR {rel}since <= {p}as_of)")

#: The credibility floor of the official tier. GLEIF (92), UK PSC (97) and SEC
#: EDGAR (98) sit above it; Wikidata (80) and OpenCorporates (85) below. Tier by
#: score rather than by source name, so a new source lands in the right tier by
#: setting its credibility honestly instead of by editing lists.
OFFICIAL_TIER_MIN_CREDIBILITY = 90


#: A person's insider report (Form 3, Form 4 and their amendments): what is
#: REGISTERED to them, beside a 13D/G's BENEFICIAL statement of the same holding.
_RECORD_ONLY_FORM = re.compile(r"^(FORM\s*)?[34](/A)?$")
_BENEFICIAL_FORM = re.compile(r"^(SCHEDULE\s+|SC\s+)?13[DG]\b")


def statement_rank(values: dict) -> int:
    """Of record versus beneficial, between two statements of equal credibility
    (`sec_writer.stated_by_13dg` is the writer's side of the same rule): a
    Form 3/4 counts what is registered to the insider, a 13D/G what they
    beneficially own, with the filer's disclaimers applied — where the holder
    has filed a 13D/G that has not ended, it is the stake. 0 for a Form 3/4 and
    for a 13D/G that reported an exit (`until`: it no longer speaks for the
    pair, so the later statement decides, as before); 1 for everything else.

    Without it the later date decided between two SEC statements of the same
    pair (`supersedes`): the person merge folded Marcos Galperin's 13G/A
    (1.7 %, 2012) under his Form 4 (0.0001 %, 2024) on MercadoLibre, likewise
    Gracias → SpaceX and Tsai → Alibaba (findings item 73, rebuild 2026-11-07)."""
    ft = str(values.get("filing_type") or "").strip().upper()
    if _RECORD_ONLY_FORM.match(ft):
        return 0
    if _BENEFICIAL_FORM.match(ft) and values.get("until"):
        return 0
    return 1


def answer_rank(values: dict) -> tuple:
    """Which source's answer the shared edge carries: the official tier, then a
    stated stake, then credibility, then beneficial over of-record
    (`statement_rank`), then how reliably the values were read
    (`read_from`). The reading grade sits BELOW credibility on purpose: it
    orders what equally credible sources say (a 13G read from its XML over one
    read off a text cover page, an Exhibit 21 table over a paragraph) and
    never lifts a source over a more credible one — a register's field is
    not more true than a filing's sentence, only more surely ours.
    Deliberately no date tie-break between SOURCES — see ``outranks``; within
    one source the later statement wins (``supersedes``)."""
    credibility = int(values.get("credibility_score") or 0)
    return (credibility >= OFFICIAL_TIER_MIN_CREDIBILITY,
            values.get("stake_percent") is not None,
            credibility,
            statement_rank(values),
            read_rank(values.get("read_from")))


def outranks(incoming: dict, current: dict) -> bool:
    """Whether ``incoming`` takes the answer from the edge holding ``current``.
    Strictly higher only: on a tie the incumbent keeps it."""
    return answer_rank(incoming) > answer_rank(current)


def said_at(values: dict) -> tuple[str, str]:
    """When a source made this statement: its ``source_date`` (the filing or
    snapshot day), then ``last_scraped_at`` for statements the source does not
    date. Strings compare as ISO dates; a missing date sorts first."""
    return (str(values.get("source_date") or ""), str(values.get("last_scraped_at") or ""))


def supersedes(incoming: dict, current: dict) -> bool:
    """Whether ``incoming`` is the SAME source's later statement of an answer of
    equal rank, and so replaces ``current`` — a register re-read in 2026 says
    what the register says now, not what it said in 2016. Never across sources:
    there the tie rule of ``outranks`` holds. A statement without a source id
    cannot be matched to one and never supersedes."""
    return (bool(incoming.get("source_id"))
            and incoming.get("source_id") == current.get("source_id")
            and answer_rank(incoming) == answer_rank(current)
            and said_at(incoming) > said_at(current))


def combine_since(*candidates: dict | None, not_before: str | None = None) -> dict:
    """The combined start date: the earliest one any candidate gives — none
    before ``not_before`` (``since_not_before``, a start the evidence refutes).

    Each candidate is a dict with ``since`` / ``since_basis`` /
    ``since_source_url`` (missing keys are None). On the same day a stated start
    beats a lower bound — it says more. Returns all three fields, None when no
    candidate is dated.
    """
    dated = [c for c in candidates if c and c.get("since")
             and not (not_before and str(c["since"]) < not_before)]
    if not dated:
        return {"since": None, "since_basis": None, "since_source_url": None}
    best = min(dated, key=lambda c: (str(c["since"]), c.get("since_basis") is not None))
    return {"since": best["since"], "since_basis": best.get("since_basis"),
            "since_source_url": best.get("since_source_url")}


def fold(edges: list[dict], survivor: dict) -> dict:
    """The properties to set on ``survivor`` so it carries what ``edges`` (every
    edge of one pair that is active, or every one closed on the same day — the
    survivor included) said between them.

    The answer comes from the highest-ranked edge (the survivor on a tie
    between sources; the same source's NEWEST statement, ``supersedes``); the
    start date is combined; structural fields the survivor lacks come from
    whichever other edge has them; freshness is the most recent confirmation.
    ``shortcut`` is left alone — it is a statement about the survivor's own
    position in a path, and copying it could hide a holding.
    """
    top = survivor
    for e in edges:
        if outranks(e, top) or supersedes(e, top):
            top = e
    out: dict = {}
    if top is not survivor:
        out.update({f: top.get(f) for f in ANSWER_FIELDS})
    floors = [e["since_not_before"] for e in edges if e.get("since_not_before")]
    since = combine_since(*edges, not_before=max(floors) if floors else None)
    if any(since[f] != survivor.get(f) for f in SINCE_FIELDS):
        out.update(since)
    for f in STRUCTURAL_FIELDS:
        if survivor.get(f) is None:
            donor = next((e for e in edges if e.get(f) is not None), None)
            if donor is not None:
                out[f] = donor[f]
                if f == "direct_or_indirect":
                    # a marker inferred from a filer's layout carries its
                    # basis; a stated one (GLEIF) has none — keep them paired
                    out["structure_basis"] = donor.get("structure_basis")
    seen = [e.get("last_scraped_at") for e in edges if e.get("last_scraped_at")]
    if seen and max(seen) != survivor.get("last_scraped_at"):
        out["last_scraped_at"] = max(seen)
    if survivor.get("stale") and any(not e.get("stale") for e in edges):
        out.update(STALE_CLEAR)
    return out
