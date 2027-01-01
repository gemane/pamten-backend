"""A company's dated events: holdings and seats that began and ended, stakes that
crossed a mark, deals reported and closed, and what became of the company itself."""
import logging

from app import legal_events, share_deals, stake_views, suppressions
from app.claims import ACQUISITION_FILING_TYPES
from app.database import db, public_props
from app.db.edge_filters import has_ended
from app.former_names import of_node, rename_events
from app.ownership_summary import one_line_per_report

log = logging.getLogger(__name__)

HISTORY_DEFAULT_LIMIT, HISTORY_MAX_LIMIT = 500, 2_000


def _staleness(r) -> dict:
    """The dimming mark with its evidence, for the timeline: a dimmed holding
    gets a dated entry saying why it went grey (edge_schema.STALE_REASONS)."""
    if not r.get("stale"):
        return {}
    return {"stale": True, "stale_since": r.get("stale_since"),
            "stale_reason": r.get("stale_reason"), "stale_source_url": r.get("stale_source_url"),
            "filing_type": r.get("filing_type"), "source_date": r.get("source_date")}


def _start(r) -> dict:
    """How the holding began, where a source actually said so. The SEC
    acquisition reader writes the closing date of a business combination as
    a STATED start with the price paid; a subsidiary-list edge it enriched
    keeps its own filing type but gains the closing date and the XBRL
    instance as `since_source_url`. Either way the timeline may say
    "Acquired" — every other start is a date a holding existed by, which the
    timeline words as "Owns" / "Owned by" on purpose."""
    stated = r.get("since_basis") is None
    acquisition = (r.get("filing_type") in ACQUISITION_FILING_TYPES
                   or (stated and str(r.get("since_source_url") or "").endswith("_htm.xml")))
    if not acquisition:
        return {}
    return {"start_kind": "acquired", "value_usd": r.get("value_usd"),
            "since_source_url": r.get("since_source_url")}


def _end(r) -> dict:
    """How the holding ended, as the source states it — the timeline's end
    entry says why: `until_reason` (`gleif_inactive`, `gleif_dropped`,
    `ceased`, `withdrawn`) and, for a 13D/G amendment that reported the stake
    gone, the filing itself (`source_url`); where another record showed the end —
    the company's table, the holder's own list — that one (`until_source_url`).
    No source ever says "sold to X"; the entry words what was stated and nothing
    more."""
    if not r.get("until"):
        return {}
    return {"until_reason": r.get("until_reason"), "filing_type": r.get("filing_type"),
            "source_url": r.get("source_url"), "until_source_url": r.get("until_source_url")}


def nodes_by_id(ids: set[str]) -> dict[str, dict]:
    """The records of these ids — the counterparties of claims and stake rows,
    which carry ids only: companies, people and filing groups. An indexed lookup
    for each kind while there is one left to find, never an unlabelled scan."""
    from app.db.arcadedb import run_sql
    out: dict[str, dict] = {}
    for label in ("Entity", "Person", "VotingGroup"):
        left = sorted({i for i in ids if i} - out.keys())
        if not left:
            break
        for r in run_sql(f"SELECT FROM {label} WHERE id IN :ids", {"ids": left}):
            out[r["id"]] = public_props(r)
    return out


def _reported_deals(entity_id: str) -> list[str]:
    """The node's `sec_deals` entries (app.share_deals) — empty for a node
    without, and when the read fails: the timeline keeps its total."""
    from app.db.arcadedb import run_sql
    try:
        rows = run_sql("SELECT sec_deals FROM Entity WHERE id = :id", {"id": entity_id})
    except Exception as exc:  # noqa: BLE001
        log.warning("reported deals unreadable for %s, left out: %s", entity_id, exc)
        return []
    return list((rows[0].get("sec_deals") if rows else None) or [])


def _stake_crossing_events(entity_id: str) -> list[dict]:
    """Timeline entries for every 5 % crossing about this entity: a holder
    reaching the line (`stake_reached`) or dropping below it (`stake_dropped`),
    inbound and outbound, dated by the statement (`since` = the row's `as_of`
    so the timeline sorts it with everything else) — between the holders' own
    statements. And the company's own entry for each new total of its shares
    its holders' stakes were recalculated against (`share_total`, findings
    item 213): one row for the total, none for the percentages that follow
    from it. A total a tenth or more above what those holders' statements
    divided by says so (`rise_percent`, `statements_from`) and names the
    deals the company reported as completed in between (`deals`, from
    `Entity.sec_deals` — app.share_deals, findings item 257): two dated facts
    side by side, no statement that one caused the other."""
    from app.stake_history import crossings, history_for_entity, share_totals
    try:
        history = history_for_entity(entity_id)
    except Exception as exc:  # noqa: BLE001 - the timeline must not fall with its garnish
        log.warning("stake history unreadable for %s, crossings left out: %s", entity_id, exc)
        return []
    totals = share_totals(history, entity_id)
    reported = _reported_deals(entity_id) if any(t.get("rise_percent") is not None for t in totals) else []
    events = [{
        "kind": "share_total",
        "direction": None,
        "party": None,
        "since": t["as_of"],
        "since_basis": None,
        "until": None,
        "active": None,
        "shares_outstanding": t["shares_outstanding"],
        "share_class": t.get("share_class"),
        "holders": t["holders"],
        "source_id": t.get("source_id"),
        "rise_percent": t.get("rise_percent"),
        "statements_from": t.get("statements_from"),
        # no window without a notable rise: `statements_from` is unset then
        "deals": share_deals.between(reported, t.get("statements_from"), t["as_of"]),
    } for t in totals]
    rows = crossings(history)
    if not rows:
        return events
    nodes = nodes_by_id({r["from_id"] for r in rows} | {r["to_id"] for r in rows})
    for r in rows:
        inbound = r["to_id"] == entity_id
        party_id = r["from_id"] if inbound else r["to_id"]
        events.append({
            "kind": "stake_reached" if r["crossing"] == "reached" else "stake_dropped",
            "direction": "in" if inbound else "out",
            "party": nodes.get(party_id) or {"id": party_id},
            "since": r.get("as_of"),
            "since_basis": None,
            "until": None,
            "active": None,
            "stake_percent": r.get("stake_percent"),
            # "dropped below 5 %" on a statement that says "Less than 5 %" (item 291)
            "stake_is_upper_bound": bool(r.get("stake_is_upper_bound")),
            "previous_percent": r.get("previous_percent"),
            "source_id": r.get("source_id"),
            "filing_type": r.get("filing_type"),
            "source_url": r.get("source_url"),
        })
    return events


def _once(lines: list[dict]) -> list[dict]:
    """The holdings in a company with every joint 13D once, as its page lists
    them (`one_line_per_report`) — among those in force and among those of the
    past, for one of the two lines may have ended without the other."""
    in_force: list[dict] = []
    past: list[dict] = []
    for line in lines:
        (past if has_ended(line["relationship"].get("until")) else in_force).append(line)
    return one_line_per_report(in_force) + one_line_per_report(past)


def _stated(rel: dict, group: bool) -> dict:
    """The percentage and the kind of holding a line shows; a 13D filing group's
    is what its parties hold together (findings item 394)."""
    return dict(zip(("stake_percent", "ownership_type"), stake_views.as_stated(rel, group)))


def _history_pass(session, label: str, entity_id: str, limit: int, shown) -> tuple[list[dict], bool, bool]:
    """The timeline of one node under one label: (events, truncated, found) —
    `found` says the node itself answered (the rename/dissolution read).
    ``shown``: what is suppressed, for the line a hidden one would stand for."""
    events: list[dict] = []
    truncated = False
    # Who owns / owned this entity
    rows = list(session.run(
        f"""
        MATCH (e:{label} {{id: $id}})<-[r:OWNS]-(owner)
        RETURN owner, r, 'ownership_in' AS kind
        LIMIT {limit + 1}
        """,
        id=entity_id,
    ))
    truncated = truncated or len(rows) > limit
    lines = [{"owner": dict(rec["owner"]), "relationship": dict(rec["r"])} for rec in rows[:limit]]
    for line in _once([x for x in lines if not shown.edge("owns", x["owner"].get("id"), entity_id)]):
        rel = line["relationship"]
        events.append({
            "kind":          "ownership_in",
            "party":         line["owner"],
            "since":         rel.get("since"),
            # "first_listed": since is a LOWER bound (oldest annual subsidiary
            # list naming it), not the start of the holding
            "since_basis":   rel.get("since_basis"),
            "until":         rel.get("until"),
            "active":        not has_ended(rel.get("until")),
            **_stated(rel, stake_views.is_group(line)),
            **_staleness(rel),
            **_start(rel),
            **_end(rel),
        })

    # What this entity owns / owned
    rows = list(session.run(
        f"""
        MATCH (e:{label} {{id: $id}})-[r:OWNS]->(owned)
        RETURN owned, r, 'ownership_out' AS kind
        LIMIT {limit + 1}
        """,
        id=entity_id,
    ))
    truncated = truncated or len(rows) > limit
    for rec in rows[:limit]:
        events.append({
            "kind":          "ownership_out",
            "party":         dict(rec["owned"]),
            "since":         rec["r"].get("since"),
            # "first_listed": since is a LOWER bound (oldest annual subsidiary
            # list naming it), not the start of the holding
            "since_basis":   rec["r"].get("since_basis"),
            "until":         rec["r"].get("until"),
            "active":        not has_ended(rec["r"].get("until")),
            **_stated(rec["r"], label == "VotingGroup"),
            **_staleness(rec["r"]),
            **_start(rec["r"]),
            **_end(rec["r"]),
        })

    # Executive roles at this entity
    rows = list(session.run(
        f"""
        MATCH (e:{label} {{id: $id}})<-[r:HAS_ROLE]-(p:Person)
        RETURN p, r, 'role' AS kind
        LIMIT {limit + 1}
        """,
        id=entity_id,
    ))
    truncated = truncated or len(rows) > limit
    for rec in rows[:limit]:
        events.append({
            "kind":   "role",
            "party":  dict(rec["p"]),
            "since":  rec["r"].get("since"),
            "until":  rec["r"].get("until"),
            "active": not has_ended(rec["r"].get("until")),
            "role":   rec["r"].get("role"),
            # why it ended when no source said so (`death`), and the
            # record that stated the end when it is not the seat's own
            "until_reason": rec["r"].get("until_reason"),
            "until_source_url": rec["r"].get("until_source_url"),
        })

    # The company's own renames — the one event here that is not an edge.
    # `former_names` carries each old name with the last day it applied
    # (Companies House's change-of-name date, EDGAR's `to`); the event
    # names what came after it, so the entry reads "X → Y". Not capped:
    # a company rarely has more than a handful.
    rec = session.run(
        f"MATCH (e:{label} {{id: $id}}) RETURN e.name AS name, e.former_names AS former_names, "
        "e.gleif_former_names AS gleif_former_names, e.dissolved_on AS dissolved_on, e.end_kind AS end_kind, "
        "e.gleif_events AS gleif_events, e.founded AS founded, e.incorporated_on AS incorporated_on",
        id=entity_id,
    ).single()
    if rec:
        events.extend(_beginning_events(rec.get("founded"), rec.get("incorporated_on")))
        events.extend({**ev, "party": None}
                      for ev in rename_events(rec.get("name"), of_node(
                          {p: rec.get(p) for p in ("former_names", "gleif_former_names")})))
        # The company's own proceedings (app.legal_events, item 85d): a
        # liquidation, bankruptcy, insolvency or arrangement the register
        # recorded — dated states of a company that exists, not its end
        events.extend({**ev, "party": None} for ev in legal_events.timeline_events(rec.get("gleif_events")))
        # The company's own end (app.dissolution): the last event of its
        # timeline, dated as the source states it. How it ended is the
        # event's kind (`end_kind`, findings item 85c): `merged` / `split`
        # name the successors GLEIF links (SUCCEEDED_BY) — "Merged into X" —
        # and a company whose end has no stated kind was `dissolved`.
        if rec.get("dissolved_on"):
            kind = rec.get("end_kind") if rec.get("end_kind") in ("merged", "split") else "dissolved"
            end = {"kind": kind, "since": str(rec["dissolved_on"]), "until": None, "active": False, "party": None}
            if kind != "dissolved":
                end["successors"] = [
                    {"id": s.get("id"), "name": s.get("name"), "type": s.get("type")}
                    for s in (dict(r["s"]) for r in session.run(
                        f"MATCH (e:{label} {{id: $id}})-[:SUCCEEDED_BY]->(s:Entity) RETURN s ORDER BY s.name",
                        id=entity_id))]
            events.append(end)
    return events, truncated, rec is not None


def _beginning_events(founded, incorporated_on) -> list[dict]:
    """The company's own beginning, as the first entries of its timeline —
    the two facts the panel shows as "Founded" and "Incorporated", and they
    are two: the year the business began (`founded`, Wikidata's — Apple, 1976)
    and the day the register entered the legal entity (`incorporated_on` —
    Apple Inc., 1977-01-03). Each is told when it is recorded, also when both
    fall in one year: the register's day does not say when the business began.

    `founded` is a year and stays one: `since` is "1976", never a made-up
    1 January — the timeline files an entry under the first four characters,
    and a year sorts before every day in it, so "Founded" is the older entry."""
    out = []
    if incorporated_on:
        out.append({"kind": "incorporated", "since": str(incorporated_on)[:10], "until": None,
                    "active": False, "party": None})
    year = _year(founded)
    if year:
        out.append({"kind": "founded", "since": year, "until": None, "active": False, "party": None})
    return out


def _year(value) -> str | None:
    """A founding year as four digits, or nothing: the property is an integer,
    and a value that is no plausible year (0, a negative one for a house
    founded before the common era, a text) tells no entry."""
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return f"{year:04d}" if 1 <= year <= 9999 else None


def _event_hidden(shown, entity_id: str, event: dict) -> bool:
    """Does a timeline event name something suppressed? Events without a party
    (a rename, a dissolution) are the company's own and stay."""
    party = (event.get("party") or {}).get("id")
    if not party:
        return False
    kind = event.get("kind")
    if kind == "role":
        return shown.edge("role", party, entity_id, event.get("role") or "")
    outward = kind == "ownership_out" or event.get("direction") == "out"
    return shown.edge("owns", entity_id, party) if outward else shown.edge("owns", party, entity_id)


def ownership_history_of(
    entity_id: str, limit: int = HISTORY_DEFAULT_LIMIT,
) -> tuple[list[dict], bool]:
    """The full ownership + role timeline for an entity. Returns (events, truncated).

    Unlike the other two, `limit` applies **per category** — inbound ownership,
    outbound ownership and roles are three separate queries — so the result can
    hold up to 3 × `limit` events. Limiting the merged total would mean one noisy
    category could crowd the others out of the timeline entirely.

    The id names an Entity — or a 13D filing group, its own vertex type since
    2026-10-26, whose timeline is the bloc it holds: read as an Entity first,
    and only when nothing answers, as a VotingGroup (no extra round trip for
    the common case, no unlabelled scan ever — app/db/anchors.py).
    """
    with db.get_session() as session:
        # the timeline is a public read like the profile: nothing of a suppressed
        # company, and no event that names a suppressed person, company, holding
        # or seat (findings item 130 — it showed all four)
        shown = suppressions.guard(session)
        if shown.node(entity_id):
            return [], False
        events, truncated, found = _history_pass(session, "Entity", entity_id, limit, shown)
        if not found and not events:
            events2, truncated2, found2 = _history_pass(session, "VotingGroup", entity_id, limit, shown)
            if found2:
                events, truncated = events2, truncated2

    # A holding crossing the 5 % line — reached, or dropped below — the only
    # stake movement the timeline tells; the quarterly drift between stays in
    # the holding's own history (app.stake_history), where it cannot flood this.
    events.extend(_stake_crossing_events(entity_id))
    events = [e for e in events if not _event_hidden(shown, entity_id, e)]

    # Dated events first (desc), undated at bottom
    def sort_key(e):
        return e["since"] or ""

    return shown.clean(sorted(events, key=sort_key, reverse=True)), truncated
