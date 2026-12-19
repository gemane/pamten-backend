import logging
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Depends, Query, Response
from app.auth.dependencies import require_contributor
from app.models.relationship import (
    OwnsRelationshipCreate,
    RoleRelationshipCreate,
    RelatedToCreate,
    DualListedCreate,
)
from app.database import db, public_props
from app.db.anchors import node_label
from app import suppressions
from app.suppressions import load_keys, is_suppressed, load_suppressed_nodes
from app.pins import load_pins, apply_pin
from app.claims import ACQUISITION_FILING_TYPES, KIND_OWNS, record_claim
from app.former_names import of_node, rename_events
from app import co_filers, legal_events, share_deals, stake_views
from app.routers.search import _NOT_A_SHORTCUT
from app.scraper.owns_merge import started_by_clause

log = logging.getLogger(__name__)

router = APIRouter(prefix="/relationships", tags=["Relationships"])

# These three read endpoints walk the graph and previously returned every row the
# query produced. On a hub node — a nominee custodian, a large holding — that is
# tens of thousands of rows, which is a slow query, a multi-megabyte response and
# an unusable payload on a phone. Each now has a bounded default that a caller can
# raise to a hard ceiling.
#
# Truncation is reported in the `X-Result-Truncated` response header rather than by
# changing the response body: these endpoints return bare JSON arrays, and wrapping
# them in an envelope would break the clients reading them as arrays. The header is listed in the CORS
# expose_headers, or browsers wouldn't be allowed to read it.
TRUNCATED_HEADER = "X-Result-Truncated"

TREE_DEFAULT_LIMIT, TREE_MAX_LIMIT = 500, 5_000
OWNERS_DEFAULT_LIMIT, OWNERS_MAX_LIMIT = 200, 1_000
HISTORY_DEFAULT_LIMIT, HISTORY_MAX_LIMIT = 500, 2_000


def _mark_truncated(response: Response, truncated: bool) -> None:
    response.headers[TRUNCATED_HEADER] = "true" if truncated else "false"


def _strip_meta(doc) -> dict:
    """Drop ArcadeDB's @rid/@type/@cat metadata keys from a returned document."""
    if not isinstance(doc, dict):
        return doc
    return public_props(doc)


def _now_iso() -> str:
    """UTC timestamp for last_scraped_at / last-recorded provenance."""
    return datetime.now(timezone.utc).isoformat()


@router.post("/owns")
def create_owns_relationship(data: OwnsRelationshipCreate, _: dict = Depends(require_contributor)):
    # Works for both Person->Entity and Entity->Entity — which is why the owner's
    # label is looked up first: an unlabelled anchor scans every vertex type
    # (minutes on the full import; see app/db/anchors.py).
    query = """
        MATCH (owner:{label} {{id: $owner_id}})
        MATCH (owned:Entity {{id: $owned_id}})
        CREATE (owner)-[r:OWNS {{
            stake_percent: $stake_percent,
            ownership_type: $ownership_type,
            since: $since,
            until: $until,
            value_usd: $value_usd,
            source_id: $source_id,
            credibility_score: $credibility_score,
            source_url: $source_url,
            source_date: $source_date,
            last_scraped_at: $last_scraped_at
        }}]->(owned)
        RETURN r
    """

    with db.get_session() as session:
        label = node_label(data.owner_id, session)
        if not label:
            raise HTTPException(status_code=404, detail="Owner or Entity not found")
        result = session.run(query.format(label=label),
                             last_scraped_at=_now_iso(), **data.model_dump())
        if not result.single():
            raise HTTPException(status_code=404, detail="Owner or Entity not found")
    # A manual assertion is still an assertion: without the claim, an edge
    # created here could never corroborate (or be contradicted by) a scraper's.
    # A claim is one source's statement, so it needs a source to speak for —
    # no source_id, no claim (the edge itself is still created above).
    if data.source_id:
        record_claim(kind=KIND_OWNS, from_id=data.owner_id, to_id=data.owned_id,
                     source_id=data.source_id, stake_percent=data.stake_percent,
                     ownership_type=data.ownership_type.value, since=data.since,
                     source_url=data.source_url, source_date=data.source_date,
                     credibility_score=data.credibility_score or 80)
    return {"message": "Ownership relationship created"}


@router.post("/owns/close")
def close_owns_relationship(owner_id: str, owned_id: str, until: str, _: dict = Depends(require_contributor)):
    # When ownership ends, set the until date (becomes historical)
    query = """
        MATCH (owner:{label} {{id: $owner_id}})-[r:OWNS]->(owned:Entity {{id: $owned_id}})
        WHERE r.until IS NULL
        SET r.until = $until
        RETURN r
    """

    with db.get_session() as session:
        label = node_label(owner_id, session)
        if not label:
            raise HTTPException(status_code=404, detail="Active relationship not found")
        result = session.run(query.format(label=label),
            owner_id=owner_id,
            owned_id=owned_id,
            until=until
        )
        if not result.single():
            raise HTTPException(status_code=404, detail="Active relationship not found")
        return {"message": "Ownership relationship closed"}


@router.post("/roles")
def create_role_relationship(data: RoleRelationshipCreate, _: dict = Depends(require_contributor)):
    query = """
        MATCH (p:Person {id: $person_id})
        MATCH (e:Entity {id: $entity_id})
        CREATE (p)-[r:HAS_ROLE {
            role: $role,
            since: $since,
            until: $until,
            source_id: $source_id,
            credibility_score: $credibility_score,
            source_url: $source_url,
            source_date: $source_date,
            last_scraped_at: $last_scraped_at
        }]->(e)
        RETURN r
    """

    with db.get_session() as session:
        result = session.run(query, last_scraped_at=_now_iso(), **data.model_dump())
        if not result.single():
            raise HTTPException(status_code=404, detail="Person or Entity not found")
        return {"message": "Role relationship created"}


@router.post("/roles/close")
def close_role_relationship(person_id: str, entity_id: str, until: str, _: dict = Depends(require_contributor)):
    query = """
        MATCH (p:Person {id: $person_id})-[r:HAS_ROLE]->(e:Entity {id: $entity_id})
        WHERE r.until IS NULL
        SET r.until = $until
        RETURN r
    """

    with db.get_session() as session:
        result = session.run(query,
            person_id=person_id,
            entity_id=entity_id,
            until=until
        )
        if not result.single():
            raise HTTPException(status_code=404, detail="Active role not found")
        return {"message": "Role relationship closed"}


@router.post("/related-to")
def create_related_to(data: RelatedToCreate, _: dict = Depends(require_contributor)):
    query = """
        MATCH (a:Person {id: $person_a_id})
        MATCH (b:Person {id: $person_b_id})
        MERGE (a)-[r:RELATED_TO {relation: $relation}]->(b)
        RETURN r
    """

    with db.get_session() as session:
        result = session.run(query, **data.model_dump())
        if not result.single():
            raise HTTPException(status_code=404, detail="One or both persons not found")
        return {"message": "Relationship created"}


@router.post("/dual-listed")
def create_dual_listed(data: DualListedCreate, _: dict = Depends(require_contributor)):
    """
    Link two entities as a dual-listed company (symmetric, non-ownership).
    MERGE so re-adding is idempotent; provenance is stamped on the edge.
    """
    # Store both directions so the relationship is symmetric and can be found
    # with a plain directed match (an undirected match returns a path that the
    # result layer can't iterate).
    query = """
        MATCH (a:Entity {id: $entity_a_id})
        MATCH (b:Entity {id: $entity_b_id})
        MERGE (a)-[r1:DUAL_LISTED_WITH]->(b)
        MERGE (b)-[r2:DUAL_LISTED_WITH]->(a)
        SET r1.source_id = $source_id, r1.source_url = $source_url,
            r1.source_date = $source_date, r1.last_scraped_at = $last_scraped_at,
            r2.source_id = $source_id, r2.source_url = $source_url,
            r2.source_date = $source_date, r2.last_scraped_at = $last_scraped_at
        RETURN r1
    """
    with db.get_session() as session:
        result = session.run(query, last_scraped_at=_now_iso(), **data.model_dump())
        if not result.single():
            raise HTTPException(status_code=404, detail="One or both entities not found")
        return {"message": "Dual-listed relationship created"}


def ownership_tree_of(
    entity_id: str, depth: int = 3, limit: int = TREE_DEFAULT_LIMIT,
    include_indirect: bool = True,
) -> tuple[list[dict], bool]:
    """Everything an entity owns, up to `depth` levels deep. Returns (paths, truncated).

    Path count grows exponentially with depth, so `limit` bounds it. Which paths
    survive the cut is the database's order, not a ranking — a truncated tree is a
    sample of the ownership graph, not its most important part. Callers that need
    completeness should narrow the depth rather than raise the limit.

    ``include_indirect`` defaults to **True**. It briefly defaulted to False, to
    drop GLEIF's "ultimate parent" shortcut edges on the grounds that they
    duplicate a path the tree already contains. That is true of most of them but
    not all: where GLEIF recorded the top of a chain and not its steps, the
    shortcut is the only ownership there is, and excluding it made 58 of 484
    owned entities unreachable. Whether a given shortcut is redundant is a global
    property, computed by ``maintenance.mark_ownership_shortcuts`` and stamped on
    the edge as ``shortcut`` — filter on that, not on the kind.

    Passing False still filters by kind. Useful for a caller that genuinely wants
    only directly-held subsidiaries, but it will omit companies whose sole link is
    an ultimate-parent edge.

    Edges with no ``direct_or_indirect`` at all (Wikidata, SEC — sources that
    never state the distinction) are always kept: absent is not the same as
    indirect, and dropping them would silently lose the only ownership those
    sources record.

    Kept separate from the route because the route takes a `Response` to set the
    truncation header, and FastAPI only injects that over HTTP — an in-process
    caller would have to invent one.
    """
    # depth must be interpolated as a literal — Cypher doesn't accept a parameter
    # for variable-length path bounds. limit is an int from a validated Query, so
    # it is safe to interpolate the same way.
    safe_depth = max(1, min(int(depth), 10))
    # `RETURN path` is NOT usable here: ArcadeDB hands a path back as its string
    # form — "(#1:3)-[#37:20725]->(#1:120)" — not an object with .nodes/.relationships,
    # so unpacking it raised AttributeError for every entity that actually had a
    # subsidiary. nodes()/relationships() return the real documents instead.
    # Fetch one extra row: if it comes back, there was more than `limit`.
    # When filtering is asked for, it must hold for EVERY hop — hence ALL() over
    # the bound edge list rather than a plain WHERE, which would test only the
    # last edge and let a shortcut back in halfway down a chain. Verified against
    # a real ArcadeDB: ALL() over a variable-length binding is supported.
    # Proven-redundant shortcuts are always dropped — the docstring above has
    # promised "filter on that, not on the kind" since the include_indirect
    # episode, and search.py's graph endpoints already do; a tree keeping them
    # repeats a company at every level of its group.
    #
    # COALESCE instead of `x IS NULL OR x <> v`: ArcadeDB's Cypher rejects any
    # PARENTHESIZED predicate inside ALL(...) with "Variable 'e' not defined"
    # (verified on 26.7.3), so _NOT_A_SHORTCUT — fine in a plain WHERE, used in
    # owners_of below — cannot be composed here. Same null semantics: an
    # unstamped edge is kept.
    only_direct = ("" if include_indirect else
                   " AND COALESCE(e.direct_or_indirect, 'direct') <> 'indirect'")
    edge_filter = ("WHERE ALL(e IN r WHERE "
                   f"COALESCE(e.shortcut, false) <> true{only_direct})")
    query = f"""
        MATCH path = (:{{root_label}} {{{{id: $entity_id}}}})-[r:OWNS*1..{safe_depth}]->(subsidiary)
        {edge_filter}
        RETURN nodes(path) AS path_nodes, relationships(path) AS path_rels
        LIMIT {limit + 1}
    """

    def _walk(session, root_label: str) -> list[dict]:
        result = session.run(query.format(root_label=root_label), entity_id=entity_id, depth=depth)
        return [{"nodes": [_strip_meta(n) for n in (record["path_nodes"] or [])],
                 "relationships": [_strip_meta(r) for r in (record["path_rels"] or [])]}
                for record in result]

    with db.get_session() as session:
        paths = _walk(session, "Entity")
        # the root may be a 13D filing group (its own vertex type since
        # 2026-10-26) whose tree is the company it holds — asked only when the
        # company walk found nothing, by one indexed point read
        if not paths and session.run("MATCH (g:VotingGroup {id: $id}) RETURN g.id AS id", id=entity_id).single():
            paths = _walk(session, "VotingGroup")
        shown = suppressions.guard(session)

    truncated = len(paths) > limit
    # a path through a suppressed company or holding is not shown — the root's
    # own tree is empty when the root is the suppressed one (findings item 130)
    paths = [p for p in paths[:limit] if not _path_hidden(shown, p)]
    return paths, truncated


def _path_hidden(shown, path: dict) -> bool:
    ids = [n.get("id") for n in path.get("nodes") or []]
    return (any(shown.node(i) for i in ids)
            or any(shown.edge("owns", a, b) for a, b in zip(ids, ids[1:])))


@router.get("/ownership-tree/{entity_id:path}")
def get_ownership_tree(
    entity_id: str,
    response: Response,
    depth: int = 3,
    limit: Annotated[int, Query(ge=1, le=TREE_MAX_LIMIT,
                                description="Max paths. X-Result-Truncated says whether more exist.")] = TREE_DEFAULT_LIMIT,
    include_indirect: Annotated[bool, Query(
        description="Include GLEIF 'ultimate parent' edges. On by default — most duplicate a "
                    "path the tree already contains, but some are the only link to a company, "
                    "so excluding them by kind loses entities.")] = True,
):
    paths, truncated = ownership_tree_of(entity_id, depth, limit, include_indirect)
    _mark_truncated(response, truncated)
    return paths


#: The whole tree below one company, as distinct nodes rather than paths. Tenet
#: Healthcare has 1,161 (two levels), Chubb 256 over nine; the cap is on NODES.
SUBTREE_DEFAULT_NODES, SUBTREE_MAX_NODES, SUBTREE_MAX_DEPTH = 2_000, 5_000, 12


def subsidiary_tree_of(entity_id: str, max_nodes: int = SUBTREE_DEFAULT_NODES,
                       as_of: str | None = None) -> dict | None:
    """Every company below this one, level by level — the tree the graph draws
    and the panel indents. None when the entity does not exist.

    `{root_id, nodes: [{entity, parent_id, depth}], edges: [{from_id, to_id,
    depth, relationship}], truncated}`. Each edge's `relationship` also carries
    `descendants`, the companies below the company it reaches (`descendant_counts`). `nodes` names ONE parent per company
    so a list can indent it and a graph can place it: its DEEPEST holder in
    the tree between holders of equal stake, the largest holder otherwise
    (`_placing_parents`). `edges`
    carries every holding, so the graph can still draw a co-holder's line.

    A walk, not a path query: `ownership_tree_of` returns PATHS, whose number
    grows exponentially with depth and repeats every shared prefix. Here each
    level is one adjacency expansion from the previous level's vertices by rid
    (the shape the OWNS dedup uses — never a scan), so nine levels of Chubb
    are nine round-trips. Current edges only, proven shortcuts left out — the
    same rule as the profile, so the tree and the panel agree; suppressed
    nodes and edges are dropped and not walked through; pins apply. A company
    reached twice (two holders, or a cycle) is a node once.

    ``as_of`` (YYYY-MM-DD) walks the tree as it stood on that day — the same
    rule as the profile's (`search._active_clause`): a stated start after the
    day or an end on/before it excludes an edge, a `first_listed` lower bound
    never does.
    """
    from app.db.arcadedb import run_sql
    root = run_sql("SELECT @rid AS rid FROM Entity WHERE id = :id", {"id": entity_id})
    if not root:
        # a 13D filing group (its own vertex type since 2026-10-26): its tree is
        # the company it holds — one more indexed point read, never a scan
        root = run_sql("SELECT @rid AS rid FROM VotingGroup WHERE id = :id", {"id": entity_id})
    if not root:
        return None
    with db.get_session() as session:
        sup = load_keys(session)
        hidden = load_suppressed_nodes(session)
        pins = load_pins(session)
    if entity_id in hidden:        # a suppressed company has no tree to show: not found, as its profile (item 130)
        return None
    seen: dict[str, str] = {root[0]["rid"]: entity_id}      # vertex rid -> id
    frontier = [root[0]["rid"]]
    nodes: list[dict] = []
    edges: list[dict] = []
    truncated = False
    for depth in range(1, SUBTREE_MAX_DEPTH + 1):
        if not frontier:
            break
        in_force = ("until IS NULL" if as_of is None else
                    f"{started_by_clause('', ':')} AND (until IS NULL OR until > :as_of)")
        rows = run_sql(
            "SELECT *, @out AS o, @in AS i FROM "
            f"(SELECT expand(outE('OWNS')) FROM [{', '.join(frontier)}]) "
            f"WHERE {in_force} AND (shortcut IS NULL OR shortcut <> true)",
            {"as_of": as_of} if as_of else None)
        new_rids = sorted({r["i"] for r in rows} - set(seen))
        children = {r["@rid"]: r for r in run_sql(
            f"SELECT FROM [{', '.join(new_rids)}]")} if new_rids else {}
        # the largest stake first, so the parent a list shows is the main holder
        rows.sort(key=lambda r: -(r.get("stake_percent") or -1))
        frontier = []
        for r in rows:
            parent_id = seen.get(r["o"])
            child = children.get(r["i"])
            child_id = (child or {}).get("id") or seen.get(r["i"])
            if not parent_id or not child_id or child_id == parent_id:
                continue
            if child_id in hidden or is_suppressed(sup, "owns", parent_id, child_id):
                continue
            if r["i"] not in seen:
                if len(nodes) >= max_nodes:
                    truncated = True
                    continue
                seen[r["i"]] = child_id
                frontier.append(r["i"])
                nodes.append({"entity": _strip_meta(child), "parent_id": parent_id, "depth": depth})
            edges.append({"from_id": parent_id, "to_id": child_id, "depth": depth,
                          "relationship": apply_pin(pins, parent_id, child_id, _strip_meta(
                              {k: v for k, v in r.items() if k not in ("o", "i")}))})
    else:
        truncated = truncated or bool(frontier)
    _placing_parents(entity_id, nodes, edges)
    # Each holding says how many companies sit below the company it reaches —
    # the figure the panel row and the graph's line carry ("12 subsidiaries").
    below = descendant_counts(nodes, edges)
    for e in edges:
        if e["to_id"] in below:
            e["relationship"]["descendants"] = below[e["to_id"]]
    # … and the two readings of the holding (app.stake_views, item 176)
    issuers = {n["entity"].get("id"): n["entity"] for n in nodes}
    for e in edges:
        stake_views.attach(e["relationship"], stake_views.is_multi_class(issuers.get(e["to_id"]), [e["relationship"]]))
        co_filers.attach(e["relationship"])     # a joint 13G's other reporting persons, as a list (item 241)
    # The whole tree's size, even where the nodes were capped: a heading that
    # says "2,000" over a tree of 2,734 is the cap, not the count.
    total = (_count_subtree(root[0]["rid"], entity_id, as_of, sup, hidden)
             if truncated else len(nodes))
    return {"root_id": entity_id, "nodes": nodes, "edges": edges, "truncated": truncated, "total": total}


#: How far the count-only walk goes past the node cap before giving up.
SUBTREE_COUNT_MAX = 50_000


def _count_subtree(root_rid: str, root_id: str, as_of: str | None, sup, hidden) -> int | None:
    """How many distinct companies the whole tree holds — the same walk and the
    same rules as `subsidiary_tree_of` (in-force edges, no proven shortcuts,
    suppressed companies neither counted nor walked through, the root never,
    a company reached twice once), but rids and ids only, no payloads and no
    edges, so it can run on past the node cap. None when even this walk hits
    its own cap or the depth limit with companies still unvisited."""
    from app.db.arcadedb import run_sql
    in_force = ("until IS NULL" if as_of is None else
                f"{started_by_clause('', ':')} AND (until IS NULL OR until > :as_of)")
    seen: dict[str, str] = {root_rid: root_id}
    frontier = [root_rid]
    for _depth in range(1, SUBTREE_MAX_DEPTH + 1):
        if not frontier:
            return len(seen) - 1
        rows = run_sql(
            "SELECT @out AS o, @in AS i FROM "
            f"(SELECT expand(outE('OWNS')) FROM [{', '.join(frontier)}]) "
            f"WHERE {in_force} AND (shortcut IS NULL OR shortcut <> true)",
            {"as_of": as_of} if as_of else None)
        new_rids = sorted({r["i"] for r in rows} - set(seen))
        ids = {r["@rid"]: r.get("id") for r in run_sql(
            f"SELECT @rid, id FROM [{', '.join(new_rids)}]")} if new_rids else {}
        frontier = []
        for r in rows:
            parent_id, child_id = seen.get(r["o"]), ids.get(r["i"])
            if r["i"] in seen or not parent_id or not child_id or child_id == parent_id:
                continue
            if child_id in hidden or is_suppressed(sup, "owns", parent_id, child_id):
                continue
            seen[r["i"]] = child_id
            frontier.append(r["i"])
            if len(seen) - 1 >= SUBTREE_COUNT_MAX:
                return None
    return None if frontier else len(seen) - 1


def descendant_counts(nodes: list[dict], edges: list[dict]) -> dict[str, int]:
    """How many of the tree's companies sit below each one, at any level.

    A company reached through two holders (a co-holder, a flat list naming a
    sub-group's companies beside the sub-group) is counted once; a company
    never counts itself, and the root — not a node of its own tree — never
    counts at all: a cross-holding back up the tree is a real edge, not a
    subsidiary. Within a truncated walk
    the figures are lower bounds, which is what the caller's `truncated` says.

    Bitsets over the tree's companies, OR-ed to a fixpoint from the deepest
    holders up: one pass per level of the longest chain, each a few thousand
    big-int ORs. A set union per company would have been quadratic over
    Berkshire's 2,000.
    """
    bit = {n["entity"]["id"]: 1 << i for i, n in enumerate(nodes)}
    depth = {n["entity"]["id"]: n["depth"] for n in nodes}
    held_by: dict[str, list[str]] = {}
    for e in edges:
        if e["from_id"] in bit and e["to_id"] in bit:
            held_by.setdefault(e["from_id"], []).append(e["to_id"])
    holders = sorted(held_by, key=lambda h: -depth[h])
    below = dict.fromkeys(bit, 0)
    changed = True
    while changed:
        changed = False
        for holder in holders:
            acc = below[holder]
            for held in held_by[holder]:
                acc |= bit[held] | below[held]
            if acc != below[holder]:
                below[holder], changed = acc, True
    return {cid: (below[cid] & ~bit[cid]).bit_count() for cid in bit}


def _placing_parents(root_id: str, nodes: list[dict], edges: list[dict]) -> None:
    """Name the ONE holder that places each company: its largest and, between
    equals, its deepest. In place.

    The walk finds a company at its SHALLOWEST level. But a filer's flat
    subsidiary list names everything it controls at any depth: Microsoft's
    Exhibit 21 lists Activision's subsidiaries beside Activision, while GLEIF
    says they sit under Activision. Shallowest-first hung them off Microsoft,
    and Activision's own lines to them ran across the whole picture. The more
    specific statement is the deeper one, so a company goes under the holder
    furthest from the root — its depth is the longest path to it.

    That holds between EQUALS — neither of those two states a stake. Where
    stakes are stated the largest holder places the company: Chubb's 99.9 %
    holding company, not the affiliate with 0.1 % that happens to sit deeper
    (which left the company without a visible line under the ≥1 % filter).
    A holder is never chosen if it is the company's own descendant, so a
    cross-holding cannot detach a branch from the root. Edge depths follow
    their holder.
    (The frontend's tree layout applies the same rule: `utils/treeLayout.ts`.)
    """
    parent = {n["entity"]["id"]: n["parent_id"] for n in nodes}
    depth = {root_id: 0, **{n["entity"]["id"]: n["depth"] for n in nodes}}

    def pct(e: dict) -> float:
        # No stated percentage (a consolidation parent, a filer's subsidiary
        # list) counts as control when holders compete to place a company.
        v = (e.get("relationship") or {}).get("stake_percent")
        return float(v) if isinstance(v, (int, float)) else 50.0

    stake = {e["to_id"]: pct(e) for e in edges if parent.get(e["to_id"]) == e["from_id"]}

    def is_ancestor(candidate: str, of: str) -> bool:
        seen = set()
        while of in parent and of not in seen:
            seen.add(of)
            of = parent[of]
            if of == candidate:
                return True
        return False

    changed, rounds = True, 0
    while changed and rounds <= len(nodes) + 1:
        changed, rounds = False, rounds + 1
        for e in edges:
            holder, held = e["from_id"], e["to_id"]
            if held == root_id or held not in parent or holder not in depth:
                continue
            d = depth[holder] + 1
            if parent[held] == holder:          # its parent moved down: it follows
                if d != depth[held]:
                    depth[held], changed = d, True
                continue
            cur = stake.get(held, 50.0)
            better = pct(e) > cur or (pct(e) == cur and d > depth[held])
            if better and not is_ancestor(held, holder):
                parent[held], depth[held], stake[held] = holder, d, pct(e)
                changed = True
    for n in nodes:
        n["parent_id"], n["depth"] = parent[n["entity"]["id"]], depth[n["entity"]["id"]]
    for e in edges:
        e["depth"] = depth.get(e["from_id"], 0) + 1


@router.get("/subsidiary-tree/{entity_id:path}")
def get_subsidiary_tree(
    entity_id: str,
    response: Response,
    max_nodes: Annotated[int, Query(ge=1, le=SUBTREE_MAX_NODES,
                                    description="Max companies in the tree. X-Result-Truncated "
                                                "says whether more exist.")] = SUBTREE_DEFAULT_NODES,
    as_of: Annotated[str | None, Query(
        pattern=r"^\d{4}-\d{2}-\d{2}$", max_length=10,
        description="The tree as it stood on this date (ISO, inclusive). Omitted: the present.")] = None,
):
    """Every company below this one, all levels: distinct nodes (each with one
    parent and its depth) and every holding between them."""
    tree = subsidiary_tree_of(entity_id, max_nodes, as_of)
    if tree is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    _mark_truncated(response, tree["truncated"])
    return tree


def owners_of(entity_id: str, limit: int = OWNERS_DEFAULT_LIMIT) -> tuple[list[dict], bool]:
    """Who owns this entity right now. Returns (owners, truncated).

    `limit` bounds the rows read from the database. Suppressed owners and nodes
    are filtered out afterwards, in Python, so a truncated result can contain
    *fewer* than `limit` entries — the flag, not the length, tells you whether
    anything was cut.
    """
    # Anchor on the indexed Entity and follow the edge inward — the unanchored
    # (owner)-[:OWNS]->(e {id}) form makes ArcadeDB scan every node at scale.
    # Same shortcut rule as search.py's node sections: a redundant
    # ultimate-parent edge would list the same owner twice here while the
    # graph view (which filters) shows it once.
    query = f"""
        MATCH (e:Entity {{id: $entity_id}})<-[r:OWNS]-(owner)
        WHERE r.until IS NULL AND {_NOT_A_SHORTCUT.format(rel="r")}
        RETURN owner, r
        LIMIT {limit + 1}
    """

    with db.get_session() as session:
        rows = list(session.run(query, entity_id=entity_id))
        truncated = len(rows) > limit
        rows = rows[:limit]
        sup = load_keys(session)                  # suppressed owner edges
        hidden = load_suppressed_nodes(session)   # suppressed owner nodes
        if entity_id in hidden:                   # a suppressed company's owners are not listed either (item 130)
            return [], False
        pins = load_pins(session)                 # pinned corrections
        out = []
        for record in rows:
            owner = dict(record["owner"])
            if owner.get("id") in hidden or is_suppressed(sup, "owns", owner.get("id"), entity_id):
                continue
            rel = apply_pin(pins, owner.get("id"), entity_id, dict(record["r"]))
            out.append({"owner": owner, "relationship": rel})
        return out, truncated


@router.get("/owners/{entity_id:path}")
def get_owners(
    entity_id: str,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=OWNERS_MAX_LIMIT,
                                description="Max owner rows read. X-Result-Truncated says whether more exist.")] = OWNERS_DEFAULT_LIMIT,
):
    owners, truncated = owners_of(entity_id, limit)
    _mark_truncated(response, truncated)
    return owners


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
    gone, the filing itself (`source_url`). No source ever says "sold to X";
    the entry words what was stated and nothing more."""
    if not r.get("until"):
        return {}
    return {"until_reason": r.get("until_reason"), "filing_type": r.get("filing_type"),
            "source_url": r.get("source_url")}


def _nodes_by_id(ids: set[str]) -> dict[str, dict]:
    """Entity or Person records for these ids — the counterparties of stake
    rows, which carry ids only. Two indexed lookups, never an unlabelled scan."""
    from app.db.arcadedb import run_sql
    out: dict[str, dict] = {}
    ids = {i for i in ids if i}
    if not ids:
        return out
    for label in ("Entity", "Person"):
        for r in run_sql(f"SELECT FROM {label} WHERE id IN :ids", {"ids": sorted(ids)}):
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
    from it. A total a quarter or more above what those holders' statements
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
    nodes = _nodes_by_id({r["from_id"] for r in rows} | {r["to_id"] for r in rows})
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


def _history_pass(session, label: str, entity_id: str, limit: int) -> tuple[list[dict], bool, bool]:
    """The timeline of one node under one label: (events, truncated, found) —
    `found` says the node itself answered (the rename/dissolution read)."""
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
    for rec in rows[:limit]:
        events.append({
            "kind":          "ownership_in",
            "party":         dict(rec["owner"]),
            "since":         rec["r"].get("since"),
            # "first_listed": since is a LOWER bound (oldest annual subsidiary
            # list naming it), not the start of the holding
            "since_basis":   rec["r"].get("since_basis"),
            "until":         rec["r"].get("until"),
            "active":        rec["r"].get("until") is None,
            "stake_percent": rec["r"].get("stake_percent"),
            "ownership_type": rec["r"].get("ownership_type"),
            **_staleness(rec["r"]),
            **_start(rec["r"]),
            **_end(rec["r"]),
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
            "active":        rec["r"].get("until") is None,
            "stake_percent": rec["r"].get("stake_percent"),
            "ownership_type": rec["r"].get("ownership_type"),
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
            "active": rec["r"].get("until") is None,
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
        events, truncated, found = _history_pass(session, "Entity", entity_id, limit)
        if not found and not events:
            events2, truncated2, found2 = _history_pass(session, "VotingGroup", entity_id, limit)
            if found2:
                events, truncated = events2, truncated2

    # A holding crossing the 5 % line — reached, or dropped below — the only
    # stake movement the timeline tells; the quarterly drift between stays in
    # the holding's own history (app.stake_history), where it cannot flood this.
    events.extend(_stake_crossing_events(entity_id))
    with db.get_session() as session:
        shown = suppressions.guard(session)
    # the timeline is a public read like the profile: nothing of a suppressed
    # company, and no event that names a suppressed person, company, holding
    # or seat (findings item 130 — it showed all four)
    if shown.node(entity_id):
        return [], False
    events = [e for e in events if not _event_hidden(shown, entity_id, e)]

    # Dated events first (desc), undated at bottom
    def sort_key(e):
        return e["since"] or ""

    return sorted(events, key=sort_key, reverse=True), truncated


@router.get("/stake-history")
def get_stake_history(
    from_id: Annotated[str, Query(min_length=1, description="The holder (entity or person id)")],
    to_id: Annotated[str, Query(min_length=1, description="The company held")],
):
    """Every dated stake statement kept for one holding, every source, newest
    first — what sits behind the holding's row when the reader opens it. Empty
    when no source ever changed its number for the pair (the edge holds the one
    statement). Only holdings at or above 5 % are kept (app.stake_history)."""
    from app.stake_history import history_for_pair
    from app.merged_ids import canonical_id
    sources = _source_names()
    holder, held = canonical_id(from_id), canonical_id(to_id)
    with db.get_session() as session:
        # the series behind a suppressed holding, holder or company is not served (findings item 130)
        if suppressions.guard(session).edge("owns", holder, held):
            return []
    rows = history_for_pair(holder, held)
    return [{**r, "source_name": sources.get(r.get("source_id"))} for r in rows]


def _source_names() -> dict[str, str]:
    from app.db.arcadedb import run_sql
    try:
        return {r["id"]: r.get("name") for r in run_sql("SELECT id, name FROM Source")}
    except Exception:  # noqa: BLE001 - a name is a nicety, the id is the fact
        return {}


@router.get("/history/{entity_id:path}")
def get_ownership_history(
    entity_id: str,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=HISTORY_MAX_LIMIT,
                                description="Max events per category (owners in, owned out, roles).")] = HISTORY_DEFAULT_LIMIT,
):
    events, truncated = ownership_history_of(entity_id, limit)
    _mark_truncated(response, truncated)
    return events
