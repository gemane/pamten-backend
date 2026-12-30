"""
Scraper runner — the OpenCorporates scrape (`run_scrape_open_corporates`, the
registered `open_corporates` scraper).

Another module's functions are called through it (`graph_writer._upsert_role`), so a
test that replaces one where it is defined reaches this module too.
"""
import logging

from app import addresses, claims, roles
from app.config import settings
from app.database import db
from app.scraper import country_match, edge_schema, graph_writer, mapper, sources
from app.scraper.geocode import geocode_address
from app.searchable import COMPANY_COLUMNS, of_company

log = logging.getLogger(__name__)


# ── OpenCorporates helpers ────────────────────────────────────────────────────

#: a registered pin geocoded from a stated address: fill-only, its own parameter names
_REG_PIN_FILL = ",\n                ".join(
    f"e.{addresses.field(addresses.REGISTERED, p)} = COALESCE(e.{addresses.field(addresses.REGISTERED, p)}, ${v})"
    for p, v in (("lat", "lat"), ("lng", "lng"), ("precision", "prec")))


def _opencorporates_url(jurisdiction_code: str | None, company_number: str | None) -> str | None:
    """Verifiable per-record URL for an OpenCorporates company page."""
    if not jurisdiction_code or not company_number:
        return None
    return f"https://opencorporates.com/companies/{jurisdiction_code}/{company_number}"


def _stamp_registration(entity_id: str, jurisdiction_code: str | None,
                        company_number: str | None) -> None:
    """Record an OpenCorporates company number as identity, fill-if-missing.

    jurisdiction + number IS OpenCorporates' identity model, yet it used to be
    fetched and thrown away after building the source URL. `gb` becomes
    companies_house_id (the same convention GLEIF and PSC use); other national
    jurisdictions become register_id when the country maps to exactly one
    register, and sub-national codes ("us_de") through the curated place map —
    "us" alone names 64 registers, but the state names exactly one.

    COALESCE: this scraper resolves by name, so `entity_id` may be a node
    another source already stamped — a lookup must never overwrite a register's
    own statement of the same fact.
    """
    from app.scraper.gleif_reference import (make_register_id, register_for_place,
                                             sole_register_for_country)

    if not jurisdiction_code or not company_number:
        return
    number = company_number.strip()
    iso2 = jurisdiction_code[:2].upper() if len(jurisdiction_code) >= 2 else None
    sub_national = len(jurisdiction_code) > 2
    ch_id = number if iso2 == "GB" and not sub_national else None
    register_id = None
    if not ch_id and not sub_national:
        register_id = make_register_id(sole_register_for_country(iso2), number)
    elif not ch_id and sub_national:
        region = jurisdiction_code.split("_", 1)[1] if "_" in jurisdiction_code else ""
        register_id = make_register_id(register_for_place(iso2, region), number)
    with db.get_session() as session:
        held = session.run(f"MATCH (e:Entity {{id: $id}}) RETURN {COMPANY_COLUMNS}", id=entity_id).single() or {}
        session.run(
            "MATCH (e:Entity {id: $id}) "
            "SET e.registration_number = COALESCE(e.registration_number, $number), "
            "    e.companies_house_id = COALESCE(e.companies_house_id, $ch), "
            "    e.register_id = COALESCE(e.register_id, $rid), "
            "    e.search_text = $search_text",      # the number finds the company, as GLEIF's does
            id=entity_id, number=number, ch=ch_id, rid=register_id,
            search_text=of_company(held, registration_number=held.get("registration_number") or number))


def _geocode_registered_and_attach(entity_id: str, address: dict) -> None:
    """
    Best-effort: geocode a REGISTERED address and write it to the registered
    fields, so the map can place a pin without traversing edges. Keeps any values
    already present (COALESCE(existing, new)) so richer data is never clobbered.

    It used to write these coordinates into `hq_*`. That conflated two different
    places: a registered office is frequently an agent's door — 24 companies in
    the dev graph share one building in Wilmington — and calling it a headquarters
    put the company somewhere it has never traded. The map now draws one or the
    other from the Registered/Headquarters switch, so the distinction has to hold
    at the point of writing.
    """
    coord = geocode_address(address)
    lat, lng = coord if coord else (None, None)
    with db.get_session() as session:
        session.run(
            f"""
            MATCH (e:Entity {{id: $id}})
            SET e.country    = COALESCE(e.country, $country),
                {_REG_PIN_FILL}
            """,
            id=entity_id,
            country=address.get("country") or None,
            lat=lat, lng=lng,
            # geocode_address works from city/country, so town level at best.
            prec="approx" if coord else None,
        )


def _upsert_role_oc(person_id: str, entity_id: str, role: str,
                    start_date: str | None, end_date: str | None,
                    source_id: str, source_url: str | None = None, credibility_score: int = 85):
    """Create a HAS_ROLE edge attributed to OpenCorporates if not already present.

    Stamps per-entry provenance: source_url = the OpenCorporates company page,
    source_date = the officer's start date, last_scraped_at = now (refreshed on
    re-scrape).
    """
    graph_writer._record_edge_parties(entity_id)
    now = graph_writer._now_iso()
    claims.record_claim(kind=claims.KIND_ROLE, from_id=person_id, to_id=entity_id, source_id=source_id,
                 role=role, since=start_date, until=end_date, source_url=source_url,
                 source_date=now[:10],
                 credibility_score=credibility_score, read_from=edge_schema.READ_FIELD)
    with db.get_session() as session:
        # The same position over a touching period (graph_writer._same_seat);
        # an open one, or a closed spell this entry re-states.
        existing = graph_writer._same_seat(session, person_id, entity_id, role, start_date, end_date)
        if existing:
            # OpenCorporates' resignation date reaches the open seat — it was
            # ignored here, so a resigned officer stayed current. Only a seat
            # that began by then. The start: the earlier of the two.
            label = graph_writer._take_over_if_more_credible(session, person_id, entity_id, existing, role,
                                                             credibility_score, source_id, source_url,
                                                             start_date or now[:10], edge_schema.READ_FIELD)
            session.run(
                """
                MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                WHERE r.role = $role
                  AND (($stored_until IS NULL AND r.until IS NULL) OR r.until = $stored_until)
                SET r.last_scraped_at = $now,
                    r.source_url = COALESCE(r.source_url, $surl),
                    r.since = $start,
                    r.until = CASE WHEN r.until IS NULL AND $until IS NOT NULL
                                    AND ($start IS NULL OR $start <= $until)
                               THEN $until ELSE r.until END
                """,
                pid=person_id, eid=entity_id, role=label, now=now,
                stored_until=existing.get("until"), surl=source_url, until=end_date,
                start=roles.combined_start(existing.get("since"), start_date),
            )
            return
        session.run(
            """
            MATCH (p:Person {id: $pid}), (e:Entity {id: $eid})
            CREATE (p)-[:HAS_ROLE {
                role: $role, since: $since, until: $until,
                source_id: $sid, credibility_score: $score,
                source_url: $surl, source_date: $sdate, last_scraped_at: $now,
                read_from: $rfrom
            }]->(e)
            """,
            pid=person_id, eid=entity_id, role=role, rfrom=edge_schema.READ_FIELD,
            since=start_date, until=end_date,
            sid=source_id, score=credibility_score,
            # undated: listed as of today (the evidence date), not "no date"
            sdate=start_date or now[:10],
            surl=source_url, now=now,
        )


# ── OpenCorporates public entry point ─────────────────────────────────────────

@graph_writer._with_autodedup
def run_scrape_open_corporates(company_name: str, country: str | None = None) -> dict:
    """
    Scrape OpenCorporates for registration details and officers for one company.
    Requires SCRAPER_ENABLED=true AND SCRAPER_OPENCORPORATES_ENABLED=true.

    `country` is passed to the API as `jurisdiction_code`, so the search runs
    inside that country. The returned code is still checked — one line, no extra
    call — because a filter that silently stops working is the kind of thing that
    is only noticed once wrong data is in the graph.
    """
    if not settings.SCRAPER_ENABLED:
        raise PermissionError(
            "Scraper is disabled. Set SCRAPER_ENABLED=true in the environment to enable."
        )
    if not settings.SCRAPER_OPENCORPORATES_ENABLED:
        raise PermissionError(
            "OpenCorporates scraper is disabled. "
            "Set SCRAPER_OPENCORPORATES_ENABLED=true in the environment to enable."
        )
    if not sources.get_source_enabled("open_corporates"):
        raise PermissionError(
            "OpenCorporates source is disabled. Enable it in the Scraper panel."
        )

    from app.scraper.open_corporates import scrape_company

    log.info("OpenCorporates runner: starting scrape for %r", company_name)
    data = scrape_company(company_name, country)

    if not data:
        return {
            "status":  "no_results",
            "company": company_name,
            "total":   0,
            "scraped": [],
        }

    oc_country = (data.get("jurisdiction_code") or "")[:2].upper() or None
    if not country_match.matches_requested(oc_country, country):
        log.info("OpenCorporates: %r is registered in %s, not %s — skipping",
                 data.get("name"), oc_country, country)
        return country_match.country_mismatch(company_name, oc_country, country)

    source_id = graph_writer._ensure_source(sources.OPENCORPORATES_SOURCE_NAME, sources.OPENCORPORATES_SOURCE_URL, sources.OPENCORPORATES_CREDIBILITY)
    scraped: list[dict] = []

    # Verifiable per-record URL for this company on OpenCorporates
    company_url = _opencorporates_url(
        data.get("jurisdiction_code"), data.get("company_number"),
    )

    # Upsert the target company
    target_id = graph_writer._upsert_entity_by_name(
        name=data["name"],
        entity_type="company",
        source_id=source_id,
    )
    _stamp_registration(target_id, data.get("jurisdiction_code"), data.get("company_number"))
    scraped.append({"type": "entity", "name": data["name"], "role": "target"})
    # The register's incorporation date was fetched and thrown away, so time
    # travel never knew when the company began. It only moves EARLIER (the
    # same rule as the bulk importers) and it is the legal entity's start,
    # not the business's: `founded` (the year of origin) is left to Wikidata.
    inc = (data.get("incorporation_date") or "")[:10]
    if len(inc) == 10 and inc[4] == "-" and inc[7] == "-":
        with db.get_session() as session:
            session.run(
                "MATCH (e:Entity {id: $id}) "
                "SET e.incorporated_on = CASE WHEN e.incorporated_on IS NULL OR $d < e.incorporated_on "
                "THEN $d ELSE e.incorporated_on END",
                id=target_id, d=inc)

    # Registered address → geocoded onto the entity itself.
    address = data.get("registered_address") or {}
    if address.get("city") or address.get("country"):
        _geocode_registered_and_attach(target_id, address)
        city    = address.get("city", "")
        country = address.get("country", "")
        scraped.append({"type": "location", "city": city, "country": country,
                        "role": "registered_address"})

    # Officers → Person or Entity nodes + HAS_ROLE edges
    for officer in data.get("officers", []):
        name = officer.get("name", "").strip()
        role = officer.get("role", "Officer")
        if not name:
            continue

        if mapper.is_person_name(name):
            person_id = graph_writer._upsert_person_by_name(name, source_id=source_id, company_id=target_id)
            _upsert_role_oc(
                person_id, target_id, role,
                officer.get("start_date"), officer.get("end_date"),
                source_id, source_url=company_url,
            )
            scraped.append({"type": "person", "name": name, "role": role})
        else:
            graph_writer._upsert_entity_by_name(name=name, entity_type="company", source_id=source_id)
            scraped.append({"type": "entity", "name": name, "role": role})

        log.info("OpenCorporates: wrote %r → %r (%s)", name, data["name"], role)

    log.info(
        "OpenCorporates runner: finished %r — %d nodes written",
        company_name, len(scraped),
    )
    return {
        "status":             "ok",
        "company":            company_name,
        "jurisdiction_code":  data.get("jurisdiction_code"),
        "company_number":     data.get("company_number"),
        "total":              len(scraped),
        "scraped":            scraped,
    }
