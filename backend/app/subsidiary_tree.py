"""Every company below another one, level by level, and how many there are."""
from app import co_filers, stake_views
from app.database import db, public_props
from app.db.edge_filters import not_ended
from app.pins import apply_pin, load_pins
from app.scraper.owns_merge import started_by_clause
from app.suppressions import Guard, is_suppressed, load_keys, load_suppressed_nodes


def _strip_meta(doc) -> dict:
    """Drop ArcadeDB's @rid/@type/@cat metadata keys from a returned document."""
    if not isinstance(doc, dict):
        return doc
    return public_props(doc)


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

    A walk, not a path query: the number of PATHS grows exponentially with
    depth, and each repeats every shared prefix. Here each
    level is one adjacency expansion from the previous level's vertices by rid
    (the shape the OWNS dedup uses — never a scan), so nine levels of Chubb
    are nine round-trips. Current edges only, proven shortcuts left out — the
    same rule as the profile, so the tree and the panel agree; suppressed
    nodes and edges are dropped and not walked through; pins apply. A company
    reached twice (two holders, or a cycle) is a node once.

    ``as_of`` (YYYY-MM-DD) walks the tree as it stood on that day — the same
    rule as the profile's (`edge_filters._active_clause`): a stated start after the
    day or an end on/before it excludes an edge, a `first_listed` lower bound
    never does.
    """
    from app.db.arcadedb import run_sql
    root = run_sql("SELECT @rid AS rid FROM Entity WHERE id = :id", {"id": entity_id})
    from_a_group = not root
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
        in_force = (not_ended() if as_of is None else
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
        stake_views.on_day(e["relationship"], as_of)
        stake_views.attach(e["relationship"], *stake_views.classes_of(issuers.get(e["to_id"]), [e["relationship"]]),
                           group=from_a_group and e["from_id"] == entity_id)
        co_filers.attach(e["relationship"])     # a joint 13G's other reporting persons, as a list (item 241)
    # The whole tree's size, even where the nodes were capped: a heading that
    # says "2,000" over a tree of 2,734 is the cap, not the count.
    total = (_count_subtree(root[0]["rid"], entity_id, as_of, sup, hidden)
             if truncated else len(nodes))
    return Guard(hidden, sup).clean(
        {"root_id": entity_id, "nodes": nodes, "edges": edges, "truncated": truncated, "total": total})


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
    in_force = (not_ended() if as_of is None else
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
