"""One company's or person's page: what the panel and the graph show of a node,
read in one go, with the moderators' corrections applied.

`of_company` and `of_person` answer the API's two full-profile routes, the
spreadsheet export and a scrape on demand."""
import logging

from fastapi import HTTPException

from app import co_filers, industry, registered_address, stake_views, subsidiary_tree
from app.database import db
from app.db.arcadedb import run_sql
from app.db.edge_filters import _NOT_A_SHORTCUT, _active_clause, _as_of_params
from app.merged_ids import resolve_current_id
from app.ownership_summary import (_controls_among, _group_parties, _summary_with_views, _voting_groups_of, one_line_per_report,
                                   parties_of, with_rosters)
from app.pins import apply_pin, load_pins
from app.roles import canonical_role
from app.source_names import _source_names
from app.stake_history import figure_on
from app.suppressions import Guard, is_suppressed, load_keys, load_suppressed_nodes

logger = logging.getLogger(__name__)


def _succession_rows(rows: list, hidden: set) -> list[dict]:
    """Flatten collected {entity, rel} SUCCEEDED_BY maps into entity dicts with the
    succession date (`since`) attached. Drops empty rows and suppressed nodes."""
    out: list[dict] = []
    for r in rows:
        ent = r["entity"]
        if not ent:
            continue
        ent = dict(ent)
        if ent.get("id") in hidden:
            continue
        rel = dict(r["rel"]) if r["rel"] else {}
        ent["since"] = rel.get("since")
        out.append(ent)
    return out


def _claims_about(node_id: str) -> list[dict]:
    """What the sources assert about the relationships of a company or a person.

    One query for the whole profile rather than one per row: a profile shows up
    to ~200 relationships and this is on the panel-open path."""
    return run_sql(
        "SELECT from_id, to_id, kind, source_id, role, until, until_read_by_model FROM Claim "
        "WHERE from_id = :id OR to_id = :id", {"id": node_id})


def _corroborations_for(entity_id: str, rows: list[dict] | None = None) -> dict[tuple, list[str]]:
    """Which sources assert each relationship touching this entity.

    Read from `Claim`, which has recorded every source's assertion since claims
    shipped — the writers emit one per edge write — but which nothing ever read
    back. Keyed (from, to, kind), the claim's own identity minus the source, so
    the caller can look up any row it is rendering. ``rows``: `_claims_about`,
    where the caller has them.

    Returns source NAMES, resolved here, because the id is meaningless to the
    client and the edge's own source may not be in the node's source list at all
    (an edge is attributed to whoever created it — the #261 lesson).
    """

    rows = _claims_about(entity_id) if rows is None else rows
    if not rows:
        return {}
    names = {r["id"]: r["name"] for r in run_sql("SELECT id, name FROM Source")}
    out: dict[tuple, list[str]] = {}
    for r in rows:
        name = names.get(r["source_id"])
        if not name:
            continue
        key = (r["from_id"], r["to_id"], r["kind"])
        if r["kind"] == "role":
            # Per POSITION, not per pair: SEC's "Director" and Wikidata's
            # "CEO" for the same person are different facts and must not
            # corroborate each other. Canonical, so "Board Member" and
            # "Director" are one bucket.
            key = (*key, canonical_role(r.get("role") or ""))
        bucket = out.setdefault(key, [])
        if name not in bucket:      # one source asserting twice is one source
            bucket.append(name)
    return out


def _attach_corroboration(rel: dict, claims: dict[tuple, list[str]],
                          from_id: str, to_id: str, kind: str) -> dict:
    """Stamp the asserting sources onto a relationship dict, in place.

    `corroborations` counts distinct sources; `asserted_by` names them, sorted so
    the payload is stable. Rows with no claim rows (edges older than the claims
    table) get 0 and an empty list rather than nothing — absent and unknown are
    different things, and the UI should not have to guess which it is seeing.
    """
    key = (from_id, to_id, kind)
    if kind == "role":
        key = (*key, canonical_role(rel.get("role") or ""))
    sources = sorted(claims.get(key, []))
    rel["corroborations"] = len(sources)
    rel["asserted_by"] = sources
    return rel


def _ends_a_model_read(rows: list[dict]) -> dict[tuple, str]:
    """(person, company, seat, day) → the language model that read this end of the
    seat out of a filing. The seat itself cites who drew it, its end stands in the
    claim (`claims.close_role_claim`)."""
    return {(r["from_id"], r["to_id"], canonical_role(r.get("role") or ""), r.get("until")): r["until_read_by_model"]
            for r in rows if r.get("until_read_by_model")}


def _say_who_read_the_end(role: dict, ends: dict[tuple, str], person_id: str, entity_id: str) -> None:
    """Stamp that model onto a seat, in place — while the seat ends on that very day."""
    role["until_read_by_model"] = ends.get((person_id, entity_id, canonical_role(role.get("role") or ""), role.get("until")))


# Per-section caps for the profile. Each section is its own query, so these bound
# the payload additively; before the split one entity's page could inline every
# subsidiary it had (236 of them, ~197 KB, measured on the dev database).
#
# TEMPORARY (2026-09-27): 900, up from 200, while the cut-off is being looked at.
# With no stated stakes the cap drops rows in storage order, so News Corp's panel
# and graph showed 200 of 300 subsidiaries and none of its 33 Dow Jones companies
# — with no sign anything was missing. The proper answer (a visible cut, a
# "show all", or paging) is still open; Tenet (1,160) exceeds even this.
PROFILE_SECTION_LIMIT = 900
PROFILE_SECTION_MAX = 1_000

#: the edge alias each dated section uses in `_NODE_EDGE_SECTIONS`
_SECTION_REL = {"owners": "owns_r", "subsidiaries": "sub_r", "executives": "role_r"}

# One query per section, each anchored on the indexed Entity id.
#
# This replaced a single MATCH with seven OPTIONAL MATCHes. That form is a
# cartesian product: the engine materialises owners x subsidiaries x executives x
# … rows and collect(DISTINCT) then discards all but one. Measured on the dev
# database, Microsoft (24 x 15 x 33) produced 11,880 intermediate rows for a
# single page view. It is multiplicative, so it degrades non-linearly as scraper
# coverage fills more than one dimension on the same company — 100 owners x 236
# subsidiaries x 50 executives would be 1.18M rows. Separate queries make the
# cost additive instead, and give each section its own LIMIT.
# Every section anchors on the indexed Entity id and follows the edge outward or
# inward. Writing an inbound section the natural-reading way — (owner)-[:OWNS]->(e
# {id}) — makes ArcadeDB scan instead of using the index: measured standalone on
# the dev database, that form took 589 ms against 15 ms for the anchored one. It
# was harmless inside the old OPTIONAL MATCH chain because `e` was already bound;
# as separate queries it is not. Same trap: `owners_of` in routers/relationships.py.
#
# `WITH <node>, collect(<edge>)` groups first, so LIMIT counts DISTINCT nodes
# rather than raw edges. That distinction is not cosmetic: a re-imported dump
# leaves duplicate OWNS edges (Johnson & Johnson has 236 edges to 160 distinct
# subsidiaries on the dev database), and limiting the edges let duplicates eat the
# budget — LIMIT 200 returned just 124 of the 160 companies. Grouping first makes
# the cap mean what a caller assumes it means.
_NODE_EDGE_SECTIONS = {
    # Ordered by stake BEFORE the cap: SpaceX has 240+ owner edges against a
    # 200-row section limit, and an unordered LIMIT sliced by storage order —
    # which dropped the biggest holders while keeping the tail. A 13D filing
    # group ranks by what its parties hold together; a holding without a figure
    # (below-floor 13F rows) after any stated one. The client still re-sorts
    # for display, the ORDER here only decides WHO survives the cap.
    "owners": (
        "MATCH (e:{label} {{id: $id}})<-[owns_r:OWNS]-(owner) WHERE {active} "
        "AND " + _NOT_A_SHORTCUT.format(rel="owns_r") + " "
        "WITH owner, owns_r ORDER BY coalesce(owns_r.stake_percent, owns_r.bloc_percent, -1) DESC LIMIT {limit} "
        "RETURN owner AS node, collect(owns_r) AS rels"),
    "subsidiaries": (
        "MATCH (e:{label} {{id: $id}})-[sub_r:OWNS]->(subsidiary) WHERE {active} "
        "AND " + _NOT_A_SHORTCUT.format(rel="sub_r") + " "
        "WITH subsidiary, sub_r ORDER BY coalesce(sub_r.stake_percent, -1) DESC LIMIT {limit} "
        "RETURN subsidiary AS node, collect(sub_r) AS rels"),
    "executives": (
        "MATCH (e:{label} {{id: $id}})<-[role_r:HAS_ROLE]-(p:Person) WHERE {active} "
        "WITH p, collect(role_r) AS rels RETURN p AS node, rels LIMIT {limit}"),
    "succeeded_by": (
        "MATCH (e:{label} {{id: $id}})-[succ_r:SUCCEEDED_BY]->(succ:Entity) "
        "WITH succ, collect(succ_r) AS rels RETURN succ AS node, rels LIMIT {limit}"),
    "replaces": (
        "MATCH (e:{label} {{id: $id}})<-[pred_r:SUCCEEDED_BY]-(pred:Entity) "
        "WITH pred, collect(pred_r) AS rels RETURN pred AS node, rels LIMIT {limit}"),
}

# Real totals per section, independent of the row limit.
#
# The client cannot derive these: each section is capped at PROFILE_SECTION_LIMIT,
# so the length of a returned array is a lower bound, not a count. Barclays has 118
# subsidiaries and Unilever 112 in the *test subset* alone; a full import is larger
# still, and "Subsidiaries" with no number next to a truncated list tells the reader
# nothing.
#
# count(DISTINCT node), never count(edge): the section queries group with
# `WITH <node>, collect(<edge>)` precisely because duplicate edges exist — Johnson &
# Johnson has 236 edges to 160 distinct subsidiaries — so counting edges would print
# a number that disagrees with the list it labels.
#
# Same anchoring discipline as the sections: start from the indexed Entity id and
# follow the edge outward or inward. The unanchored inbound form measured 589 ms
# against 15 ms.
_SECTION_COUNTS = {
    "owners": ("MATCH (e:{label} {{id: $id}})<-[r:OWNS]-(owner) WHERE {active} "
               "AND " + _NOT_A_SHORTCUT.format(rel="r") + " "
               "RETURN count(DISTINCT owner) AS n"),
    "subsidiaries": ("MATCH (e:{label} {{id: $id}})-[r:OWNS]->(sub) WHERE {active} "
                     "AND " + _NOT_A_SHORTCUT.format(rel="r") + " "
                     "RETURN count(DISTINCT sub) AS n"),
    "executives": ("MATCH (e:{label} {{id: $id}})<-[r:HAS_ROLE]-(p:Person) WHERE {active} "
                   "RETURN count(DISTINCT p) AS n"),
    "dual_listed": ("MATCH (e:{label} {{id: $id}})-[:DUAL_LISTED_WITH]->(d:Entity) "
                    "RETURN count(DISTINCT d) AS n"),
    "succeeded_by": ("MATCH (e:{label} {{id: $id}})-[:SUCCEEDED_BY]->(s:Entity) "
                     "RETURN count(DISTINCT s) AS n"),
    "replaces": ("MATCH (e:{label} {{id: $id}})<-[:SUCCEEDED_BY]-(pr:Entity) "
                 "RETURN count(DISTINCT pr) AS n"),
}


def _section_counts(session, entity_id: str, as_of: str | None = None, label: str = "Entity") -> dict:
    """True size of each section, whatever the row limit returned — as of the
    same date as the sections, so "shown N of M" compares like with like."""
    out = {}
    for name, cypher in _SECTION_COUNTS.items():
        try:
            rec = session.run(cypher.format(active=_active_clause("r", as_of), label=label),
                              **_as_of_params(entity_id, as_of if name in _SECTION_REL else None)).single()
            out[name] = int(rec["n"]) if rec and rec["n"] is not None else 0
        except Exception:  # noqa: BLE001 — a missing count must not lose the profile
            out[name] = None
    return out


# Sections that are bare nodes with no edge properties to carry.
_NODE_ONLY_SECTIONS = {
    "dual_listed": (
        "MATCH (e:{label} {{id: $id}})-[:DUAL_LISTED_WITH]->(dlc:Entity) "
        "WITH DISTINCT dlc RETURN dlc AS node LIMIT {limit}"),
}


def _pairs(rows, node_key: str, rel_key: str) -> list[dict]:
    """Expand grouped (node, [edges]) rows back into one dict per edge.

    The post-processing downstream already collapses duplicates — picking the
    largest stake, the most recent tenure — so it is handed the same shape it
    always got, and that logic stays untouched by the split.
    """
    out = []
    for row in rows:
        node = row["node"]
        for rel in (row["rels"] or []):
            out.append({node_key: node, rel_key: rel})
    return out


def of_company(entity_id: str, limit: int = PROFILE_SECTION_LIMIT, as_of: str | None = None) -> dict:
    """One company's page, or a 13D filing group's: the node, who holds it, what it holds, who runs it, what it was
    and became, each section capped at `limit` with its true count beside it, and the totals of both readings.
    `as_of` (an ISO date): as it stood on that day. 404 for an id nobody has, and for a suppressed one."""
    # HQ lives on the Entity itself (hq_locations / hq_city / hq_country /
    # hq_lat / hq_lng). The Location vertex it used to be read from was a
    # parallel representation of the same fact, and the client never used it.
    # The id names an Entity — or a 13D filing group, its own vertex type
    # since 2026-10-26, which the client opens through this same route: the
    # payload shape is one, the node's `type` says which it is. Two indexed
    # point reads, never an unlabelled scan (app/db/anchors.py).
    head_query = "MATCH (e:{label} {{id: $id}}) RETURN e LIMIT 1"
    label = "Entity"
    with db.get_session() as session:
        head = session.run(head_query.format(label=label), id=entity_id).single()
        if not head:
            label = "VotingGroup"
            head = session.run(head_query.format(label=label), id=entity_id).single()
        if not head:
            label = "Entity"
            # A merge may have folded this id away — follow the forwarding
            # address so a shared link to the old node still opens the company.
            # Only on a miss; the section queries below then use the survivor's id.
            merged_into = resolve_current_id(session, entity_id)
            if merged_into:
                head = session.run(head_query.format(label=label), id=merged_into).single()
                if head:
                    entity_id = merged_into
        if not head:
            raise HTTPException(status_code=404, detail="Entity not found")

        grouped = {
            name: list(session.run(
                sql.format(limit=limit, active=_active_clause(_SECTION_REL.get(name, "r"), as_of), label=label),
                **_as_of_params(entity_id, as_of if name in _SECTION_REL else None)))
            for name, sql in _NODE_EDGE_SECTIONS.items()
        }
        plain = {
            name: [r["node"] for r in session.run(sql.format(limit=limit, label=label), id=entity_id)]
            for name, sql in _NODE_ONLY_SECTIONS.items()
        }

        counts = _section_counts(session, entity_id, as_of, label)

        # Same keys the single-query version produced, so the post-processing
        # below is unchanged.
        record = {
            "e": head["e"],
            "dual_listed": plain["dual_listed"],
            "owners": _pairs(grouped["owners"], "owner", "rel"),
            "subsidiaries": _pairs(grouped["subsidiaries"], "entity", "rel"),
            "executives": _pairs(grouped["executives"], "person", "role"),
            "succeeded_by": _pairs(grouped["succeeded_by"], "entity", "rel"),
            "replaces": _pairs(grouped["replaces"], "entity", "rel"),
        }

        # Read-time overlays: suppressed edges/nodes dropped, pinned values applied.
        sup = load_keys(session)
        hidden = load_suppressed_nodes(session)
        pins = load_pins(session)

        # A suppressed entity is hidden entirely.
        if entity_id in hidden:
            raise HTTPException(status_code=404, detail="Entity not found")

        # Collapse duplicate OWNS/HAS_ROLE edges (a re-imported BODS dump can
        # create a second identical edge to the same node — CREATE EDGE isn't
        # idempotent), keeping the largest stake so the row isn't shown twice.
        owners_by: dict[str, dict] = {}
        for o in record["owners"]:
            if not o["owner"]:
                continue
            owner = dict(o["owner"])
            oid = owner.get("id")
            # Drop a self-loop (A owns A — treasury shares or a data error): it's
            # not a real owner and would inflate the disclosed % / free-float.
            if oid == entity_id or oid in hidden or is_suppressed(sup, "owns", oid, entity_id):
                continue
            rel = apply_pin(pins, oid, entity_id, dict(o["rel"]))
            cur = owners_by.get(oid)
            if cur is None or (rel.get("stake_percent") or -1) > (cur["relationship"].get("stake_percent") or -1):
                owners_by[oid] = {"owner": owner, "relationship": rel}
        owners = list(owners_by.values())
        asserted = _claims_about(entity_id)
        claims, ends = _corroborations_for(entity_id, asserted), _ends_a_model_read(asserted)
        for o in owners:
            _attach_corroboration(o["relationship"], claims,
                                  o["owner"].get("id"), entity_id, "owns")

        subs_by: dict[str, dict] = {}
        for s in record["subsidiaries"]:
            if not s["entity"]:
                continue
            sub = dict(s["entity"])
            sid = sub.get("id")
            if sid == entity_id or sid in hidden or is_suppressed(sup, "owns", entity_id, sid):
                continue
            rel = apply_pin(pins, entity_id, sid, dict(s["rel"]))
            cur = subs_by.get(sid)
            if cur is None or (rel.get("stake_percent") or -1) > (cur["relationship"].get("stake_percent") or -1):
                subs_by[sid] = {"entity": sub, "relationship": rel}
        subsidiaries = list(subs_by.values())
        for sub in subsidiaries:
            _attach_corroboration(sub["relationship"], claims,
                                  entity_id, sub["entity"].get("id"), "owns")
        # Which holdings have stake history (the row offers it), and — on a
        # date — the stake the source stated that day (app.stake_history).
        # Before the summary below, which must add up the numbers the rows show.
        _attach_stake_history(entity_id, owners, subsidiaries, as_of)
        for x in (*owners, *subsidiaries):
            stake_views.on_day(x["relationship"], as_of)
        groups_lines = [o["relationship"] for o in owners if stake_views.is_group(o)]
        groups_lines += [sub["relationship"] for sub in subsidiaries] if label == "VotingGroup" else []
        for rel in groups_lines if as_of else ():
            rel.update(figure_on(rel, as_of))
        # … and the two readings of every holding — what it owns of the
        # company, what it controls of the vote (app.stake_views, item 176).
        # After the history: on a past date the filed number is that day's.
        multi_class, counted = stake_views.classes_of(dict(record["e"]), [o["relationship"] for o in owners])
        for o in owners:
            stake_views.attach(o["relationship"], multi_class, counted, group=stake_views.is_group(o))
            # a joint 13G's other reporting persons, as a list (findings item 241)
            co_filers.attach(o["relationship"])
        for sub in subsidiaries:
            stake_views.attach(sub["relationship"],
                               *stake_views.classes_of(sub["entity"], [sub["relationship"]]), group=label == "VotingGroup")
            co_filers.attach(sub["relationship"])
        descendants_truncated = _attach_descendants(entity_id, subsidiaries, as_of)

        execs_by: dict[tuple, dict] = {}
        for ex in record["executives"]:
            if not ex["person"]:
                continue
            person, role = dict(ex["person"]), dict(ex["role"])
            if person.get("id") in hidden or is_suppressed(sup, "role", person.get("id"), entity_id, role.get("role")):
                continue
            execs_by.setdefault((person.get("id"), role.get("role")), {"person": person, "role": role})
        executives = list(execs_by.values())
        for ex in executives:
            _attach_corroboration(ex["role"], claims,
                                  ex["person"].get("id"), entity_id, "role")
            _say_who_read_the_end(ex["role"], ends, ex["person"].get("id"), entity_id)

        # Circular ownership: an entity that is BOTH an owner and a subsidiary of
        # this one (A↔B reciprocal holding). Surface it as a data-quality signal.
        sub_ids = {s["entity"]["id"] for s in subsidiaries}
        cross_holdings = [o["owner"] for o in owners if o["owner"].get("id") in sub_ids]

        # The parties to a filing group. They join by MEMBER_OF, not OWNS —
        # membership is not ownership — so nothing in the owners query above can
        # see them, and the group's panel would otherwise list nobody.
        group_members, former_members = [], []
        if label == "VotingGroup":
            group_members, former_members = _group_parties(session, entity_id, hidden, as_of)

        # …and the groups this entity is a party TO. The mirror of the above:
        # without it a member's profile has no idea it belongs to a bloc, so
        # centring Altria could never draw the agreement it votes in — the
        # payload simply lacked the fact.
        shown = Guard(hidden, sup)
        voting_groups = _voting_groups_of(session, entity_id, shown, label, as_of)

        # The owners as the page lists them, and their sums: every joint filing
        # once, and who signed it counted in it (findings item 394).
        listed = one_line_per_report(owners)
        if counts["owners"] is not None:
            counts["owners"] -= len(owners) - len(listed)
        parties = parties_of(session, stake_views.filing_groups(owners), as_of)
        controlled = _controls_among([o["owner"].get("id") for o in owners], set().union(*parties.values()))

        return shown.clean({
            "entity": dict(record["e"]),
            # The sector tree and the statements behind it (app.industry)
            "industry": industry.profile_for(entity_id, dict(record["e"]).get("nace_code"),
                                             _source_names()),
            "group_members": group_members,
            "former_members": former_members,
            "voting_groups": voting_groups,
            # True totals, independent of the per-section row limit above.
            "counts": counts,
            "owners": listed,
            "ownership": _summary_with_views(with_rosters(owners), controlled, multi_class, parties, counted),
            "cross_holdings": cross_holdings,
            "subsidiaries": subsidiaries,
            # True when the walk behind each subsidiary's `descendants` hit its
            # cap, so every such figure is a lower bound.
            "descendants_truncated": descendants_truncated,
            "executives": executives,
            "dual_listed": [dict(d) for d in record["dual_listed"] if d],
            "succeeded_by": _succession_rows(record["succeeded_by"], hidden),
            "replaces": _succession_rows(record["replaces"], hidden),
            # The others registered at its registered office — the letterbox
            # network (app.registered_address); None without an address.
            # Present-day only: an address carries no dates to travel by.
            "registered_address": (registered_address.co_registered(
                session, dict(record["e"]), hidden, limit) if label == "Entity" else None),
        })


def _attach_stake_history(entity_id: str, owners: list[dict], subsidiaries: list[dict],
                          as_of: str | None) -> None:
    """Mark each holding that has stake history (`stake_history: true` — the
    client offers the series behind the row) and, on a date, replace its stake
    with the one its source stated on `as_of` (`stake_as_of` = that statement's
    date). A holding without rows keeps the edge's number: its source never
    changed it. So does one whose own statement is the newer one of that day, for
    the first of another kind has no row: State Street's list of September 2026
    gives 5.5 % of Berkshire, and the last row was its 13G/A of January. Best-effort
    — the profile stands without its garnish."""
    from app.stake_history import history_for_entity, stakes_as_of, statement_date
    try:
        rows = history_for_entity(entity_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("stake history unreadable for %s: %s", entity_id, exc)
        return
    if not rows:
        return
    pairs = {(r.get("from_id"), r.get("to_id")) for r in rows}
    in_force = stakes_as_of(rows, as_of) if as_of else {}
    for items, pair_of in ((owners, lambda i: (i["owner"].get("id"), entity_id)),
                           (subsidiaries, lambda i: (entity_id, i["entity"].get("id")))):
        for item in items:
            rel, pair = item["relationship"], pair_of(item)
            if pair in pairs:
                rel["stake_history"] = True
            hit = in_force.get((*pair, rel.get("source_id")))
            if hit and not (hit["as_of"] or "") < (statement_date(rel) or "") <= as_of:
                rel["stake_percent"], rel["stake_as_of"] = hit["stake_percent"], hit["as_of"]
                if hit.get("share_class"):
                    rel["share_class"] = hit["share_class"]


def _attach_descendants(entity_id: str, subsidiaries: list[dict], as_of: str | None) -> bool:
    """Stamp `descendants` — the companies below it, at any level — on each
    subsidiary's relationship. Returns whether the figures are lower bounds.

    The same walk the tree view makes (`subsidiary_tree.subsidiary_tree_of`, as
    of the same day), so the flat list and the tree never disagree about a
    company's size; measured 0.1–0.7 s on dev's largest groups (DaVita's 735
    direct, Berkshire's capped 2,000) and skipped when there is nothing below.
    A failed walk loses the figures, not the profile.
    """
    if not subsidiaries:
        return False
    try:
        tree = subsidiary_tree.subsidiary_tree_of(entity_id, as_of=as_of)
    except Exception:  # noqa: BLE001 — a missing count must not lose the profile
        logger.warning("descendant walk failed for %s", entity_id, exc_info=True)
        return False
    if not tree:
        return False
    below = {e["to_id"]: e["relationship"].get("descendants")
             for e in tree["edges"] if e["from_id"] == entity_id}
    for sub in subsidiaries:
        sub["relationship"]["descendants"] = below.get(sub["entity"].get("id"), 0)
    return bool(tree["truncated"])


def _dedupe_positions(rows: list) -> list:
    """
    Collapse to one entry per (entity, role, since) — one *spell*, not one job.

    Two sources describing the same appointment must not become two rows; two
    genuine spells of the same appointment must not become one. Where the same
    spell arrives twice, keep the entry with the later end date, since the one
    that knows the tenure ended later is the better-informed of the two. Sorted
    for a stable display order.
    """
    best: dict[tuple, dict] = {}
    for x in rows:
        if not x["entity"]:
            continue
        entity, role = dict(x["entity"]), dict(x["rel"])
        # Keyed on the start date as well as the company and the role, because
        # holding the same post twice is a real thing and the second spell is
        # often the interesting one: Steve Jobs sat on Apple's board from 1977,
        # left in 1985 and returned in 1997. Collapsing on (company, role) threw
        # one of those away — and with it the fact the timeline exists to show.
        key = (entity["id"], role.get("role"), role.get("since"))
        cur = best.get(key)
        if cur is None or (role.get("until") or "") > (cur["role"].get("until") or ""):
            best[key] = {"entity": entity, "role": role}
    return sorted(best.values(),
                  key=lambda e: ((e["entity"].get("name") or "").lower(),
                                 e["role"].get("role") or "",
                                 e["role"].get("since") or ""))


def _dedupe_holdings(rows: list) -> list:
    """One entry per owned entity — keep the largest stake if it appears twice."""
    best: dict[str, dict] = {}
    for x in rows:
        if not x["entity"]:
            continue
        entity, rel = dict(x["entity"]), dict(x["rel"])
        key = entity["id"]
        cur = best.get(key)
        if cur is None or (rel.get("stake_percent") or -1) > (cur["relationship"].get("stake_percent") or -1):
            best[key] = {"entity": entity, "relationship": rel}
    return sorted(best.values(), key=lambda e: (e["entity"].get("name") or "").lower())


def of_person(person_id: str) -> dict:
    """One person's page: every position they have held, ended ones included, what they own, the filing groups they are
    a party of, and which entries the person was made of. 404 for an id nobody has, and for a suppressed one."""
    query = """
        MATCH (p:Person {id: $id})
        OPTIONAL MATCH (p)-[role_r:HAS_ROLE]->(org:Entity)
        OPTIONAL MATCH (p)-[owns_r:OWNS]->(owned:Entity)
        RETURN p,
               collect(DISTINCT {entity: org,   rel: role_r}) as positions,
               collect(DISTINCT {entity: owned, rel: owns_r}) as holdings
    """

    with db.get_session() as session:
        record = session.run(query, id=person_id).single()
        if not record:
            # Person dedup merges aggressively (auto-merge on scrape), so a
            # person id folded away is the common case, not a rare one.
            merged_into = resolve_current_id(session, person_id)
            if merged_into:
                record = session.run(query, id=merged_into).single()
                if record:
                    person_id = merged_into
        if not record:
            raise HTTPException(status_code=404, detail="Person not found")

        sup = load_keys(session)
        hidden = load_suppressed_nodes(session)
        if person_id in hidden:
            raise HTTPException(status_code=404, detail="Person not found")

        # Drop suppressed edges and edges to suppressed entities before collapsing.
        positions = [x for x in record["positions"] if x["entity"]
                     and dict(x["entity"]).get("id") not in hidden
                     and not is_suppressed(sup, "role", person_id, dict(x["entity"]).get("id"), dict(x["rel"]).get("role"))]
        holdings = [x for x in record["holdings"] if x["entity"]
                    and dict(x["entity"]).get("id") not in hidden
                    and not is_suppressed(sup, "owns", person_id, dict(x["entity"]).get("id"))]

        # Apply pinned OWNS corrections to the collapsed holdings.
        pins = load_pins(session)
        holdings_out = _dedupe_holdings(holdings)
        for h in holdings_out:
            h["relationship"] = apply_pin(pins, person_id, h["entity"].get("id"), h["relationship"])

        asserted = _claims_about(person_id)
        claims, ends = _corroborations_for(person_id, asserted), _ends_a_model_read(asserted)
        positions_out = _dedupe_positions(positions)
        for pos in positions_out:
            _attach_corroboration(pos["role"], claims,
                                  person_id, pos["entity"].get("id"), "role")
            _say_who_read_the_end(pos["role"], ends, person_id, pos["entity"].get("id"))
        for h in holdings_out:
            _attach_corroboration(h["relationship"], claims,
                                  person_id, h["entity"].get("id"), "owns")
            # the two readings of the holding (app.stake_views, item 176)
            stake_views.attach(h["relationship"], *stake_views.classes_of(h["entity"], [h["relationship"]]))
            co_filers.attach(h["relationship"])     # a joint 13G's other reporting persons (item 241)

        from app import person_identity
        shown = Guard(hidden, sup)
        return shown.clean({
            "person": dict(record["p"]),
            "positions": positions_out,
            "holdings": holdings_out,
            "voting_groups": _voting_groups_of(session, person_id, shown, "Person"),
            # which entries this person was made of and how sure each merge is,
            # and who else carries the name and birth month (findings item 124)
            "identity": person_identity.identity(session, dict(record["p"]), shown),
        })
