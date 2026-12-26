"""The industry codes, filled in bulk: the UK register's from what the BasicCompanyData
import stored, the SEC's from EDGAR for every filer without one.

`app.industry` says what a code is and stores the statement; this module asks the
sources for them, so it stands above the writers and the SEC reader, which use
`app.industry` themselves (findings item 409)."""
from datetime import date, datetime, timezone

from app.industry import TYPE, parse_uk_sic, principal, record, statement_props

CH_COMPANY_URL = "https://find-and-update.company-information.service.gov.uk/company/{number}"
SEC_COMPANY_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}"
_PAGE = 500


def ch_company_url(entity_id: str | None, companies_house_id: str | None) -> str | None:
    """The register's own page for a UK company: by its stored number, else the
    number in a `gb-coh:` id. None when neither is known — a link to
    `/company/` with nothing after it is a dead one."""
    number = (companies_house_id or "").strip()
    if not number and entity_id and entity_id.startswith("gb-coh:"):
        number = entity_id.split(":", 1)[1].strip()
    return CH_COMPANY_URL.format(number=number) if number else None


def _companies_house_source_id() -> str | None:
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.sources import KNOWN_SOURCES
    src = KNOWN_SOURCES["bods_uk_psc"]
    return _ensure_source(src["label"], src["url"], src["credibility"])


def sync_uk_sic(entity_ids: list[str] | None = None, snapshot_date: str | None = None,
                source_id: str | None = None) -> int:
    """Turn the `uk_sic_codes` the BasicCompanyData import stored on UK
    companies into statements — one per position, dated by the snapshot —
    and stamp each company's `nace_code`. All UK companies carrying codes, or
    only `entity_ids` (the curated subset). Returns the statements written."""
    from app.db.arcadedb import run_sql, run_sqlscript
    source_id = source_id or _companies_house_source_id()
    if not source_id:
        return 0
    written = 0
    offset = 0
    while True:
        params: dict = {"skip": offset, "page": _PAGE}
        scope = ""
        if entity_ids is not None:
            if not entity_ids:
                break
            scope, params["ids"] = " AND id IN :ids", entity_ids
        rows = run_sql("SELECT id, companies_house_id, uk_sic_codes FROM Entity "
                       f"WHERE uk_sic_codes IS NOT NULL AND uk_sic_codes.size() > 0{scope} "
                       "ORDER BY id SKIP :skip LIMIT :page", params)
        if not rows:
            break
        stmts, sparams = [], {}
        for n, r in enumerate(rows):
            statements = []
            for pos, text in enumerate(r.get("uk_sic_codes") or [], start=1):
                parsed = parse_uk_sic(text)
                if not parsed:
                    continue
                props = statement_props(
                    r["id"], "uk-sic", parsed[0], parsed[1], source_id=source_id, position=pos,
                    source_url=ch_company_url(r["id"], r.get("companies_house_id")),
                    source_date=snapshot_date)
                statements.append(props)
                k = f"{n}_{pos}"
                sets = ", ".join(f"{name} = :{name}__{k}" for name in props)
                sparams.update({f"{name}__{k}": v for name, v in props.items()})
                stmts.append(f"UPDATE {TYPE} SET {sets}, first_seen_at = COALESCE(first_seen_at, :last_seen_at__{k}) "
                             f"UPSERT WHERE key = :key__{k};")
            top = principal(statements)
            sparams[f"nace__{n}"], sparams[f"eid__{n}"] = (top["nace_code"] if top else None), r["id"]
            stmts.append(f"UPDATE Entity SET nace_code = :nace__{n} WHERE id = :eid__{n};")
            written += len(statements)
        run_sqlscript("\n".join(stmts), sparams)
        if len(rows) < _PAGE:
            break
        offset += _PAGE
    return written


def backfill(limit: int | None = None, fetch=None) -> dict:
    """Give every company a sector its sources already know: SEC filers
    (`sec_cik`) without a US SIC statement get one from EDGAR; UK companies
    whose `uk_sic_codes` were stored but never turned into statements get
    those. Fill-only: a statement already recorded is not re-fetched."""
    from app.db.arcadedb import run_sql
    from app.scraper.sec_filer import NoFilerRecord, fetch_filer_sic
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.sources import KNOWN_SOURCES

    sec = KNOWN_SOURCES["sec_edgar"]
    sec_source = _ensure_source(sec["label"], sec["url"], sec["credibility"])
    stated = {r["entity_id"] for r in run_sql(f"SELECT entity_id FROM {TYPE} WHERE scheme = 'us-sic'")}
    today = datetime.now(timezone.utc).date()
    rows, resting = [], 0
    for r in run_sql("SELECT id, name, sec_cik, sec_no_filer_record_at FROM Entity WHERE sec_cik IS NOT NULL"):
        if r["id"] in stated:
            continue
        if no_filer_record_rests(r.get("sec_no_filer_record_at"), today):
            resting += 1
            continue
        rows.append(r)
    if limit:
        rows = rows[:limit]
    filled: list[dict] = []
    no_record: list[str] = []
    for r in rows:
        try:
            sic = (fetch or (lambda cik: fetch_filer_sic(cik, raise_missing=True)))(r["sec_cik"])
        except NoFilerRecord:
            _mark_no_filer_record(r["id"], today.isoformat())
            no_record.append(r["name"])
            continue
        if r.get("sec_no_filer_record_at"):
            _mark_no_filer_record(r["id"], None)    # it files now: the mark is gone
        if not sic:
            continue
        props = record(r["id"], "us-sic", sic[0], sic[1], source_id=sec_source,
                       source_url=SEC_COMPANY_URL.format(cik=r["sec_cik"]),
                       source_date=datetime.now(timezone.utc).date().isoformat())
        if props:
            filled.append({"id": r["id"], "name": r["name"], "code": sic[0], "nace": props["nace_code"]})

    uk_stated = {r["entity_id"] for r in run_sql(f"SELECT entity_id FROM {TYPE} WHERE scheme = 'uk-sic'")}
    uk_rows = [r["id"] for r in run_sql("SELECT id FROM Entity WHERE uk_sic_codes IS NOT NULL "
                                         "AND uk_sic_codes.size() > 0")
               if r["id"] not in uk_stated]
    uk_written = sync_uk_sic(entity_ids=uk_rows) if uk_rows else 0
    return {"sec_candidates": len(rows), "sec_filled": len(filled), "sec_changes": filled,
            "sec_no_filer_record": len(no_record), "sec_no_filer_record_resting": resting,
            "uk_companies": len(uk_rows), "uk_statements": uk_written}


#: how long a CIK EDGAR keeps no filing list for is left alone by the fill
#: (findings item 210): such a vehicle can start filing — ValueAct's two 2025
#: CIKs had none either — so the mark expires and the CIK is asked again
NO_FILER_RECORD_RECHECK_DAYS = 90


def no_filer_record_rests(marked: str | None, today) -> bool:
    """True while a `sec_no_filer_record_at` mark is younger than the recheck
    interval. An unreadable mark rests nothing."""
    if not marked:
        return False
    try:
        day = date.fromisoformat(str(marked)[:10])
    except ValueError:
        return False
    return (today - day).days < NO_FILER_RECORD_RECHECK_DAYS


def _mark_no_filer_record(entity_id: str, day: str | None) -> None:
    from app.db.arcadedb import run_sql
    run_sql("UPDATE Entity SET sec_no_filer_record_at = :d WHERE id = :id", {"d": day, "id": entity_id})
