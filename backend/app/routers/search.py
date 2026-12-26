from typing import Annotated

from fastapi import APIRouter, Query, HTTPException
from app.database import db
from app.db.arcadedb import run_sql
from app.scraper.mapper import normalize_entity_name
from app.suppressions import load_suppressed_nodes
from app.searchable import asked_for
from app import registered_address
from app.name_search import (_clean, _entity_candidate_rows, _parent_before_subsidiary, _rank,
                             _register_before_twin)
from app.profile import PROFILE_SECTION_LIMIT, PROFILE_SECTION_MAX, of_company, of_person

router = APIRouter(prefix="/search", tags=["Search"])


SEARCH_DEFAULT_LIMIT, SEARCH_MAX_LIMIT = 20, 50


@router.get("/")
def search(
    q: Annotated[str, Query(min_length=2)],
    country: Annotated[str | None, Query()] = None,
    # Annotated form, so the default is a real int rather than a Query object.
    # This function is also called directly (integration tests, and any future
    # in-process caller), where FastAPI never resolves the default — with
    # `limit: int = Query(20)` that path got a Query instance and blew up on the
    # first comparison.
    limit: Annotated[int, Query(ge=1, le=SEARCH_MAX_LIMIT,
                                description="Max results after ranking (default 20).")] = SEARCH_DEFAULT_LIMIT,
):
    """
    Full-text search for entities and persons.

    Backed by a FULL_TEXT index on `search_text` (Entity: name + description +
    aliases; Person: full_name + aliases), queried with `CONTAINSTEXT`. Matching
    is by whole word/token and position-independent — "busch" finds "Anheuser-
    Busch InBev", and an alias finds the node it was merged into — but it does
    NOT match arbitrary mid-word substrings ("ovarti" won't find "Novartis").
    Multi-word queries require ALL words (AND), so "carlsberg group" won't match
    every unrelated "* GROUP" company. Populate `search_text` with
    `manage.py backfill-search`.

    Results are ranked by match quality against the name:
    1. **Exact name match** — query equals the full name
    2. **Starts-with** — name begins with the query; shorter names rank higher within this tier
    3. **Contains** — query appears anywhere in the name

    Candidates are gathered per type and then trimmed to `limit` after ranking, so
    a smaller limit still returns the *best* matches rather than the first ones the
    database happened to emit. There is no paging beyond the limit: this is a
    type-ahead, and anything past the top results is noise.
    """
    q_lower = q.lower()
    tokens = q_lower.split()
    nn = normalize_entity_name(q)   # for the exact-name lookup + ranking

    # Index-backed full-text search via the FULL_TEXT index on `search_text`
    # (see db/schema.py). `CONTAINSTEXT` uses the index — an un-indexable
    # `toLower(name) CONTAINS` scan of every Entity took ~12s on 3M rows.
    # ArcadeDB's FULL_TEXT is OR-only over tokens (no phrase/`+` operators) but
    # returns rows already ranked by relevance; we re-rank by NAME token coverage
    # below. Entity and Person run separately — ArcadeDB UNION + LIMIT is unreliable.
    # (CONTAINSTEXT composes with an extra AND filter on ArcadeDB 26.7.2+.)
    # Entity candidates (exact-name, notable/wikidata, FULL_TEXT) come from the shared
    # helper so /search and the on-demand resolver rank the same set.
    results = [{"node": node, "score": 1.0, "type": "Entity"}
               for node in _entity_candidate_rows(q_lower, nn, country)]

    person_sql = "SELECT FROM Person WHERE search_text CONTAINSTEXT :q LIMIT 15"
    # A 13D filing group ("anheuser voting") — its own vertex type since
    # 2026-10-26, reported as an Entity result whose node `type` is
    # `voting_group`, the shape the client has always drawn it in
    group_sql = "SELECT FROM VotingGroup WHERE search_text CONTAINSTEXT :q LIMIT 10"
    if not country:
        for row in run_sql(person_sql, {"q": asked_for(q_lower)}):
            results.append({"node": _clean(row), "score": 1.0, "type": "Person"})
        for row in run_sql(group_sql, {"q": asked_for(q_lower)}):
            results.append({"node": _clean(row), "score": 1.0, "type": "Entity"})

    # Hide moderator-suppressed nodes from search.
    with db.get_session() as session:
        hidden = load_suppressed_nodes(session)

    results = [r for r in results if r["node"].get("id") not in hidden]
    # Rank: entities whose NAME contains more of the query words first (so
    # "carlsberg group" beats a bare "* GROUP"), then exact/starts-with, then the
    # DB's own relevance order (index position) — never name length, which used
    # to float short unrelated names like "BLG GROUP" to the top.
    results = [{**r, "_i": i} for i, r in enumerate(results)]
    results.sort(key=lambda r: _rank(r["node"], q_lower, tokens, r["_i"], nn))
    order = _parent_before_subsidiary(_register_before_twin([r["node"] for r in results]), q_lower, tokens, nn)
    pos = {id(n): i for i, n in enumerate(order)}
    results.sort(key=lambda r: pos[id(r["node"])])
    # De-dupe by node id (CONTAINSTEXT can return a row per index bucket), keeping
    # the highest-ranked instance, and cap at 20.
    out: list[dict] = []
    seen: set = set()
    for r in results:
        nid = r["node"].get("id")
        if nid in seen:
            continue
        seen.add(nid)
        out.append({k: v for k, v in r.items() if k != "_i"})
        if len(out) >= limit:
            break
    return out


@router.get("/entity/{entity_id:path}/full-profile")
def get_full_profile(
    entity_id: str,
    limit: Annotated[int, Query(ge=1, le=PROFILE_SECTION_MAX,
                                description="Max rows per section (owners, subsidiaries, …).")] = PROFILE_SECTION_LIMIT,
    as_of: Annotated[str | None, Query(
        pattern=r"^\d{4}-\d{2}-\d{2}$", max_length=10,
        description="Show owners, subsidiaries and executives as they stood on this date "
                    "(ISO, inclusive) — the time-travel view. Omitted: the present.")] = None,
):
    return of_company(entity_id, limit, as_of)


@router.get("/address")
def companies_at_address(
    key: Annotated[str, Query(min_length=1, max_length=500,
                              description="The registered office: its matching key as the profile's "
                                          "`registered_address.key` gives it, or the readable address.")],
    limit: Annotated[int, Query(ge=1, le=registered_address.PAGE_MAX)] = PROFILE_SECTION_LIMIT,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    """Every company registered at one address, by name, paged — the
    address node of the letterbox view. 404 when none is registered there."""
    with db.get_session() as session:
        found = registered_address.companies_at(session, key, load_suppressed_nodes(session),
                                                limit, offset)
    if not found:
        raise HTTPException(status_code=404, detail="No company is registered at this address")
    return found


@router.get("/person/{person_id:path}/full-profile")
def get_person_profile(person_id: str):
    """
    Everything about a person in one call: the positions they have held (HAS_ROLE
    → entity) and the entities they own (OWNS → entity). Both already in the graph
    from scraping — the entity full-profile surfaces them from the company side;
    this surfaces them from the person side.

    **Ended roles are included.** They were filtered out here, which made the
    payload answer "what does this person do now" and nothing else: Steve Jobs
    came back with three positions out of six, missing both of his spells on
    Apple's board and his run as its CEO. A caller that wants only current
    positions has `until` to filter on; a caller that wants a career — the
    timeline — cannot invent what was never sent.
    """
    return of_person(person_id)


@router.get("/geographic")
def search_by_country(country: str, region: str = None):
    # Find all entities in a country or region
    query = """
        MATCH (e:Entity)
        WHERE e.country = $country
        RETURN e
        ORDER BY e.name
    """

    with db.get_session() as session:
        hidden = load_suppressed_nodes(session)
        result = [r for r in session.run(query, country=country)
                  if dict(r["e"]).get("id") not in hidden]
        return [
            {
                "entity": dict(record["e"]),
                "location": dict(record["l"])
            }
            for record in result
        ]
