"""
Entity resolution by identifier — sequential single-field indexed lookups.

An OR across identifier fields (`WHERE e.wikidata_id=$w OR e.sec_cik=$c OR
e.lei_id=$l`) forces ArcadeDB to **full-scan** the Entity type: ~11s
on 3M entities, because its query planner does not index-union OR branches (even
when every branch is an indexed equality). Resolving each field in priority
order with its own indexed equality lookup is ~0.1s — the branches short-circuit
on the first hit.

By an id only, which names one node. A name may be several companies', and
which of them is meant takes more than the name: `graph_writer._resolve_by_name`
for a register's or a filing's company, `register_pointer.companies_of_label` for
a Wikidata item. This module took the first the database answered with until
2026-12-30 (findings item 430).
"""

# All of these are indexed on Entity (see db/schema.py).
_RESOLVE_FIELDS: tuple[str, ...] = (
    "wikidata_id", "sec_cik", "lei_id", "companies_house_id", "register_id",
)


def resolve_entity_id(session, *, label: str = "Entity", **ids) -> str | None:
    """Return the id of an existing `label` node matching any of the given
    identifiers, checked in priority order via single indexed lookups. Unknown
    or falsy identifier values are skipped. Returns None if nothing matches."""
    for field in _RESOLVE_FIELDS:
        value = ids.get(field)
        if field == "sec_cik" and value:
            from app.scraper.mapper import normalize_cik
            value = normalize_cik(value)          # a bare CIK finds its padded node (2026-10-26)
        if not value:
            continue
        rec = session.run(
            f"MATCH (e:{label}) WHERE e.{field} = $v RETURN e.id AS id LIMIT 1",
            v=value,
        ).single()
        if rec:
            return rec["id"]
    return None
