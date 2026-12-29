from fastapi import APIRouter, HTTPException, Depends, Query
from app.models.source import SourceCreate, SourceResponse
from app.auth.dependencies import require_contributor
from app.database import db
from app import suppressions

router = APIRouter(prefix="/sources", tags=["Sources"])


@router.post("/", response_model=SourceResponse)
def create_source(source: SourceCreate, _: dict = Depends(require_contributor)):
    """A source keyed by the slug of its name — stable across instances, like
    the catalogue's; a second source of the same name is a 409, not a twin."""
    from app.scraper.sources import source_id_for
    source_id = source_id_for(source.name, getattr(source.type, "value", str(source.type)))

    query = """
        CREATE (s:Source {
            id: $id,
            name: $name,
            url: $url,
            credibility_score: $credibility_score,
            type: $type
        })
        RETURN s
    """

    with db.get_session() as session:
        try:
            result = session.run(query,
                id=source_id,
                **source.model_dump()
            )
        except Exception as exc:  # noqa: BLE001 - the UNIQUE id index says "exists"
            if "duplicate" in str(exc).lower() or "unique" in str(exc).lower():
                raise HTTPException(status_code=409, detail=f"Source {source_id} already exists")
            raise
        record = result.single()
        if not record:
            raise HTTPException(status_code=500, detail="Failed to create source")
        return {**dict(record["s"]), "id": source_id}


@router.get("/{source_id}", response_model=SourceResponse)
def get_source(source_id: str):
    query = """
        MATCH (s:Source {id: $id})
        RETURN s
    """
    with db.get_session() as session:
        result = session.run(query, id=source_id)
        record = result.single()
        if not record:
            raise HTTPException(status_code=404, detail="Source not found")
        return dict(record["s"])


def _fact_hidden(shown, rec) -> bool:
    """Is the fact this provenance row cites a suppressed holding or seat (or
    one whose other end is suppressed)? A row about the node itself has no
    fact columns and stays."""
    kind = rec.get("fact_kind")
    if kind not in ("owns", "role"):
        return False
    return shown.edge(kind, rec.get("fact_from"), rec.get("fact_to"), rec.get("fact_role") or "")


# Per-entry provenance for an entity is where *its own* information came from:
# who owns it, its executives, and the entity record itself. We deliberately do
# NOT include the entity's outbound ownership edges (its subsidiaries) — those
# would add one source row per subsidiary (each a distinct record URL), which
# floods the panel; a subsidiary's own source is shown when you select it.
#
# We run one simple MATCH/RETURN per source — the same query shape as get_owners
# — and merge in Python, rather than one big Cypher with list literals / UNWIND
# / COALESCE, which ArcadeDB's Cypher engine does not support.
_PROVENANCE_QUERIES = (
    # Everything asserted *about* this entity by a relationship — who owns it and
    # who holds a role in it — read from the Claim rows rather than from the edges.
    #
    # The edges carry a single source_id each, so this used to report one source
    # per relationship: when GLEIF and Companies House both asserted an ownership,
    # whichever wrote second overwrote the first's link and the earlier source
    # simply disappeared from the provenance list. A claim is recorded per source,
    # so both now show, each deep-linked to its own record.
    #
    # One query covers owners and roles because a claim knows its `kind`, and
    # to_id is indexed — no traversal, and no per-edge-type anchoring trick.
    """
    MATCH (c:Claim {to_id: $entity_id})
    MATCH (s:Source {id: c.source_id})
    RETURN s.id AS id, s.name AS name, s.type AS type,
           s.credibility_score AS credibility_score, s.url AS source_home_url,
           c.source_url AS source_url, c.source_date AS source_date,
           c.last_seen_at AS last_scraped_at, c.filing_type AS filing_type,
           c.read_from AS read_from, c.read_by_model AS read_by_model, c.validation_sources AS validation_sources,
           c.validation_documents AS validation_documents,
           c.kind AS fact_kind, c.from_id AS fact_from, c.to_id AS fact_to, c.role AS fact_role
    """,
    # NOTE: the entity's OWN record provenance is a different question, answered by
    # _entity_own_source_rows from its hard identifiers — claims describe relationships,
    # not the node itself, so that path stays.
)

# Each hard identifier an entity carries → the source that assigns it + a deep link to the
# specific record (not the source's home page). Order = display priority within a source.
_ID_SOURCES = (
    ("wikidata_id",        "wikidata",  "Wikidata",  "https://www.wikidata.org/wiki/{}"),
    ("sec_cik",            "sec-edgar", "SEC EDGAR", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={}"),
    ("lei_id",             "gleif",     "GLEIF",     "https://search.gleif.org/#/record/{}"),
    ("companies_house_id", "uk-psc",    "UK PSC",    "https://find-and-update.company-information.service.gov.uk/company/{}"),
)


def _entity_own_source_rows(session, entity_id: str) -> list[dict]:
    """The entity record's OWN provenance: one deep-linked row per hard identifier it
    carries (Wikidata QID / SEC CIK / LEI / Companies House number), joined to that
    source. A cross-source entity (both a QID and a CIK, e.g. after a merge) thus shows
    BOTH sources. Falls back to the single stamped `source_id` when the node has no such
    identifier (or its source has no Source node)."""
    rec = session.run(
        "MATCH (e:Entity {id: $id}) RETURN e.wikidata_id AS wikidata_id, e.sec_cik AS sec_cik, "
        "e.lei_id AS lei_id, e.companies_house_id AS companies_house_id, e.source_id AS source_id, "
        "e.source_url AS source_url, e.source_date AS source_date, e.last_scraped_at AS last_scraped_at",
        id=entity_id).single()
    if not rec:
        # a 13D filing group (its own vertex type since 2026-10-26) carries the
        # one source that derived it — the filings' register
        rec = session.run(
            "MATCH (g:VotingGroup {id: $id}) RETURN g.source_id AS source_id, g.last_scraped_at AS last_scraped_at",
            id=entity_id).single()
    if not rec:
        return []
    date, lsa = rec.get("source_date"), rec.get("last_scraped_at")

    rows: list[dict] = []
    for field, sid, sname, tmpl in _ID_SOURCES:
        val = rec.get(field)
        if not val:
            continue
        # by its stable id; by name on a database the heal has not re-keyed yet
        s = (session.run("MATCH (s:Source {id: $i}) RETURN s.id AS id, s.type AS type, "
                         "s.credibility_score AS cred, s.url AS home", i=sid).single()
             or session.run("MATCH (s:Source {name: $n}) RETURN s.id AS id, s.type AS type, "
                            "s.credibility_score AS cred, s.url AS home", n=sname).single())
        if not s:
            continue
        rows.append({"id": s.get("id"), "name": sname, "type": s.get("type"),
                     "credibility_score": s.get("cred"), "source_home_url": s.get("home"),
                     "source_url": tmpl.format(val), "source_date": date, "last_scraped_at": lsa})

    if rows:
        return rows
    # Fallback: the single stamped source_id (no hard identifier to deep-link from).
    if rec.get("source_id"):
        s = session.run(
            "MATCH (s:Source {id: $id}) RETURN s.id AS id, s.name AS name, s.type AS type, "
            "s.credibility_score AS cred, s.url AS home", id=rec.get("source_id")).single()
        if s:
            rows.append({"id": s.get("id"), "name": s.get("name"), "type": s.get("type"),
                         "credibility_score": s.get("cred"), "source_home_url": s.get("home"),
                         "source_url": rec.get("source_url"), "source_date": date, "last_scraped_at": lsa})
    return rows


def _dedupe_source_rows(rows: list[dict]) -> list[dict]:
    """Collapse raw provenance rows to ONE per (source, link). The same source/URL often
    backs many facts — every Wikidata owner edge links to the company's Wikidata page, or
    one SEC filing backs several holdings — and should show a single link, not one per
    fact. Keeps the most recently recorded/scraped instance; sorted by credibility desc."""
    best: dict[tuple, dict] = {}
    for r in rows:
        url = r.get("source_url") or r.get("source_home_url")
        key = (r.get("id"), url)
        row = {
            "id":                r.get("id"),
            "name":              r.get("name"),
            "type":              r.get("type"),
            "credibility_score": r.get("credibility_score"),
            "url":               url,
            "source_date":       r.get("source_date"),
            "last_scraped_at":   r.get("last_scraped_at"),
            # One row is one (source, link) and one link is one filing, so the
            # kind ("13F", "13G/A", "RR") aggregates without conflict.
            "filing_type":       r.get("filing_type"),
            # how surely the record was read (edge_schema.READ_GRADES); unset
            # for the node's own provenance rows and facts from before the grade
            "read_from":         r.get("read_from"),
            # the language model that read some of the record's facts: one table's
            # rows are read by our own reader, the odd one by the model
            "read_by_model":     r.get("read_by_model"),
            # how far the register checked the record (GLEIF's corroboration
            # level and the document it was checked against); unset elsewhere
            "validation_sources":   r.get("validation_sources"),
            "validation_documents": r.get("validation_documents"),
        }
        cur = best.get(key)
        by_model = row["read_by_model"] or (cur or {}).get("read_by_model")
        if cur is None or (row["source_date"] or "", row["last_scraped_at"] or "") \
                > (cur["source_date"] or "", cur["last_scraped_at"] or ""):
            best[key] = row
        best[key]["read_by_model"] = by_model
    return sorted(best.values(), key=lambda x: -(x["credibility_score"] or 0))


@router.get("/entity/{entity_id:path}")
def get_sources_for_entity(entity_id: str):
    """
    Return per-entry provenance for this entity: one row per source reference
    behind who owns it, its executive roles, and the entity record itself
    (NOT its subsidiaries — see the query note above), joined to the Source node
    for display metadata.

    Each row carries the specific record URL (falling back to the source's home
    URL), the date the fact was recorded in the source, and when we last scraped
    it — so a reader (e.g. a journalist) can verify the exact record. Shaped to
    stay backward-compatible with the old Source response
    (id/name/type/credibility_score/url) plus source_date + last_scraped_at.
    """
    # Read columns explicitly with rec.get(): the ArcadeDB result-record type
    # supports __getitem__/get but not dict(rec) on a whole multi-column row.
    _COLS = ("id", "name", "type", "credibility_score", "source_home_url",
             "source_url", "source_date", "last_scraped_at", "filing_type", "read_from",
             "read_by_model", "validation_sources", "validation_documents")
    rows: list[dict] = []
    with db.get_session() as session:
        # nothing is cited for a suppressed node, and the record behind a
        # suppressed holding or seat is not linked either (findings item 130)
        shown = suppressions.guard(session)
        if shown.node(entity_id):
            return []
        for query in _PROVENANCE_QUERIES:            # owners + roles (edge provenance)
            for rec in session.run(query, entity_id=entity_id):
                if _fact_hidden(shown, rec):
                    continue
                rows.append({c: rec.get(c) for c in _COLS})
        rows.extend(_entity_own_source_rows(session, entity_id))   # the record's own sources

    return _dedupe_source_rows(rows)


# Per-entry provenance for a person: where their information came from — the
# entities they own (OWNS), the roles they hold (HAS_ROLE), and the person
# record itself.
_PERSON_PROVENANCE_QUERIES = (
    # Entities this person owns
    """
    MATCH (p:Person {id: $person_id})-[r:OWNS]->(x)
    WHERE r.source_id IS NOT NULL
    MATCH (s:Source {id: r.source_id})
    RETURN s.id AS id, s.name AS name, s.type AS type,
           s.credibility_score AS credibility_score, s.url AS source_home_url,
           r.source_url AS source_url, r.source_date AS source_date,
           r.last_scraped_at AS last_scraped_at, r.filing_type AS filing_type,
           r.read_from AS read_from, r.read_by_model AS read_by_model,
           'owns' AS fact_kind, p.id AS fact_from, x.id AS fact_to, '' AS fact_role
    """,
    # Roles this person holds
    """
    MATCH (p:Person {id: $person_id})-[r:HAS_ROLE]->(x)
    WHERE r.source_id IS NOT NULL
    MATCH (s:Source {id: r.source_id})
    RETURN s.id AS id, s.name AS name, s.type AS type,
           s.credibility_score AS credibility_score, s.url AS source_home_url,
           r.source_url AS source_url, r.source_date AS source_date,
           r.last_scraped_at AS last_scraped_at, r.read_from AS read_from,
           'role' AS fact_kind, p.id AS fact_from, x.id AS fact_to, r.role AS fact_role
    """,
    # Provenance stamped directly on the person record
    """
    MATCH (p:Person {id: $person_id})
    WHERE p.source_id IS NOT NULL
    MATCH (s:Source {id: p.source_id})
    RETURN s.id AS id, s.name AS name, s.type AS type,
           s.credibility_score AS credibility_score, s.url AS source_home_url,
           p.source_url AS source_url, p.source_date AS source_date,
           p.last_scraped_at AS last_scraped_at
    """,
)


@router.get("/person/{person_id:path}")
def get_sources_for_person(person_id: str):
    """
    Return per-entry provenance for this person: one source row per ownership /
    role fact and the person record itself. Same shape as /sources/entity.
    """
    _COLS = ("id", "name", "type", "credibility_score", "source_home_url",
             "source_url", "source_date", "last_scraped_at", "filing_type", "read_from",
             "read_by_model", "validation_sources", "validation_documents")
    rows: list[dict] = []
    with db.get_session() as session:
        # as for a company: nothing for a suppressed person, no link to the
        # record behind a suppressed holding or seat (findings item 130)
        shown = suppressions.guard(session)
        if shown.node(person_id):
            return []
        for query in _PERSON_PROVENANCE_QUERIES:
            for rec in session.run(query, person_id=person_id):
                if _fact_hidden(shown, rec):
                    continue
                rows.append({c: rec.get(c) for c in _COLS})

    return _dedupe_source_rows(rows)


@router.get("/")
def list_sources(skip: int = Query(0, ge=0, le=100_000), limit: int = Query(20, ge=1, le=100)):
    query = """
        MATCH (s:Source)
        RETURN s
        ORDER BY s.credibility_score DESC
        SKIP $skip LIMIT $limit
    """
    with db.get_session() as session:
        result = session.run(query, skip=skip, limit=limit)
        return [dict(record["s"]) for record in result]
