"""
Scraper runner — the SEC EDGAR scrape of one company and its seat holders.

`run_scrape_sec_edgar` (the registered `sec_edgar` scraper): the filer, its
13D/G holders, its insiders and their holdings, its own statements; then the
seat holders asked for their Form 4 holdings (`run_sec_seat_holders`).

Another module's functions are called through it (`graph_writer._upsert_role`), so a
test that replaces one where it is defined reaches this module too.
"""
import logging
from datetime import datetime, timezone

from app import entity_resolution, same_person, stake_history
from app.config import settings
from app.database import db
from app.db.edge_filters import not_ended
from app.scraper import country_match, edge_schema, graph_writer, mapper, ownership_filings, sec_writer, sources
from app.scraper.sec_insiders import holding_source, seats

log = logging.getLogger(__name__)


def _stamp_found_cik(person_id: str, cik: str) -> str:
    """Give a person the CIK their own Form 4 was filed under, which the
    person-centric lookup found by name (findings item 29). Only when no
    vertex holds that CIK yet — one CIK, one party — and returns the person's
    id, the keyed one when they were uuid-keyed."""
    if ownership_filings._vertex_holding_cik(cik):
        return person_id
    with db.get_session() as session:
        return graph_writer._stamp_person_cik(session, person_id, cik)


def _holder_of_found_cik(person_id: str, cik: str) -> str | None:
    """Whose holding a Form 4 is, found by a seat holder's name and filed under
    ``cik``: the person already keyed by that CIK when there is one — the
    Form 4's own reporting owner — else the seat holder, stamped with it
    (`_stamp_found_cik`). None when a company holds the CIK: a name that
    matched a company's filing is not this person's.

    Before, a CIK another person held left the seat holder unstamped AND took
    the holding: the 13D/G check asked the Wikidata twin, which held none,
    while the 13G sat on the EDGAR node — Galperin, Gracias and Tsai each got a
    Form 4 edge beside their 13G, and the person merge kept the Form 4
    (findings item 73, rebuild 2026-11-07). On the holder, the check sees the
    13D/G; the twin is left to the person dedup, which joins the two by the
    seat and the CIK as before."""
    held = ownership_filings._vertex_holding_cik(cik)
    if held == "Entity":
        return None
    if held == "Person":
        return _person_with_cik(cik) or person_id
    return _stamp_found_cik(person_id, cik)


def _person_with_cik(sec_cik: str | None) -> str | None:
    """The Person who carries this SEC CIK, or None."""
    cik = mapper.normalize_cik(sec_cik)
    if not cik:
        return None
    with db.get_session() as session:
        rows = list(session.run("MATCH (p:Person {sec_cik: $cik}) RETURN p.id AS id LIMIT 1", cik=cik))
        return rows[0]["id"] if rows else None


def _find_person(full_name: str, company_id: str, source_id: str, sec_cik: str | None = None) -> str | None:
    """The person a filing about ``company_id`` names, if the graph has them: by
    the SEC CIK, else the entry the SEC's filings already wrote under the name
    there (`same_person.own_entry`) — no creation, and no namesake from
    elsewhere (findings item 276)."""
    found = _person_with_cik(sec_cik)
    if found:
        return found
    with db.get_session() as session:
        own = same_person.own_entry(session, full_name, source_id=source_id, company_id=company_id,
                                    sec_cik=mapper.normalize_cik(sec_cik))
        return own["id"] if own else None


def _denominator_of(exec_rec: dict, data: dict) -> float | None:
    """The count a Form 4 holding was measured against. A record from
    `sec_insiders.stake_for` always carries `shares_outstanding` — the count of
    the holding's own class, or None when the issuer's classes did not match
    it, which must stay None (the issuer's total is another class's count).
    A record without the key predates the per-class stake: the total, as
    it always was."""
    if "shares_outstanding" in exec_rec:
        return exec_rec["shares_outstanding"]
    return data.get("shares_outstanding")


def _note_form4_yields(scraped: list[dict], holder: str, company: str) -> None:
    """The holder's Form 4 count is of record; their 13D/G statement is the
    stake (`sec_writer.stated_by_13dg`). Noted in the run, written nowhere."""
    scraped.append({"type": "owns", "name": holder, "role": "insider owner (13D/G states the holding)"})
    log.info("SEC EDGAR: %r → %r stated by a 13D/G; the Form 4 count is of record, not written",
             holder, company)


def _stored_entity(company_name: str, country: str | None = None) -> dict | None:
    """The node the database already holds for the company a query names, or
    None. The same resolver the Exhibit 21, acquisitions and 13F passes use
    before they read EDGAR by number — a credible match only, so a loose name
    cannot hand the scrape a neighbour's CIK. Best-effort: an unreachable
    database means the name search, as before."""
    try:
        from app.name_search import resolve_best_entity
        return resolve_best_entity(company_name, country)
    except Exception as exc:  # noqa: BLE001 — the lookup only saves a search
        log.warning("SEC EDGAR runner: stored-CIK lookup failed for %r: %s", company_name, exc)
        return None


#: the answers of a source that found nothing it would write
FOUND_NOTHING = ("no_results", "not_a_company")


def stored_hard_ids(query: str, country: str | None = None) -> tuple:
    """(LEI, CIK, QID) of the node the query resolves to; () for none."""
    stored = _stored_entity(query, country)
    return (stored.get("lei_id"), stored.get("sec_cik"), stored.get("wikidata_id")) if stored else ()


def rerun_for_new_ids(spec, result, ids_before: tuple | None, query: str,
                      country: str | None = None) -> bool:
    """Whether `spec` runs once more after the other sources: it reads the
    stored ids (`reads_stored_ids`), it found nothing, and the node the query
    names now holds an id it did not hold before the run. Toast, Inc. was new
    in the 10-31b replay: Wikidata searched "TOAST INC" by name and refused the
    two unrelated "Toast" items, then the SEC wrote the node with its CIK —
    the id Wikidata's Toast item states (findings item 27). Unchanged ids mean
    the same answer again, so no second ask."""
    if not spec.reads_stored_ids or ids_before is None:
        return False
    if not isinstance(result, dict) or result.get("status") not in FOUND_NOTHING:
        return False
    after = stored_hard_ids(query, country)
    return any(after) and after != ids_before


def _confirm_stored_lei(stored: dict | None, data: dict) -> None:
    """The stored node's LEI for the filer the name search found, when the
    filer's own filings state it (`sec_lei`) — so the write lands on that
    node instead of minting a twin keyed by the CIK (Unilever, 2026-10-27).

    Asked only in the one shape a name proposes and no id settles: the node
    the query resolved to has an LEI and no CIK, EDGAR states no LEI for the
    filer, and the two names key alike. On a confirmation `data` gains the
    LEI and the filing that states it; otherwise nothing changes."""
    if not stored or data.get("lei") or not data.get("cik"):
        return
    lei = stored.get("lei_id")
    if not lei or stored.get("sec_cik"):
        return
    stored_key = stored.get("name_normalized") or mapper.normalize_entity_name(stored.get("name") or "")
    if not stored_key or mapper.normalize_entity_name(data.get("name") or "") != stored_key:
        return
    from app.scraper.sec_lei import confirm_filer_lei
    hit = confirm_filer_lei(data["cik"], lei, [data.get("name"), stored.get("name")])
    if hit:
        data["lei"] = lei
        data["lei_source_url"] = hit["source_url"]


@graph_writer._with_autodedup
def run_scrape_sec_edgar(company_name: str, country: str | None = None) -> dict:
    """
    Scrape SEC EDGAR for ownership and executive data about one company.
    Requires SCRAPER_ENABLED=true AND SCRAPER_SEC_EDGAR_ENABLED=true.

    With `country`, a filer registered elsewhere is rejected before anything is
    written.

    Checked afterwards rather than asked for up front, unlike Wikidata and
    OpenCorporates, because EDGAR's search-side `State=` filter is the wrong
    field — it matches the *business address*, which for a foreign filer is
    usually its US filing office. Deutsche Bank AG lists New York and states no
    incorporation at all; Siemens AG states Germany and gives no address country.
    Filtering the search by that field would hide both from a German search. So
    the single match EDGAR returns is judged on `stateOfIncorporation`, which is
    the field that answers the question — and a filer that states none is not an
    answer to "in Germany".
    """
    if not settings.SCRAPER_ENABLED:
        raise PermissionError(
            "Scraper is disabled. Set SCRAPER_ENABLED=true in the environment to enable."
        )
    if not settings.SCRAPER_SEC_EDGAR_ENABLED:
        raise PermissionError(
            "SEC EDGAR scraper is disabled. "
            "Set SCRAPER_SEC_EDGAR_ENABLED=true in the environment to enable."
        )
    if not sources.get_source_enabled("sec_edgar"):
        raise PermissionError(
            "SEC EDGAR source is disabled. Enable it in the Scraper panel."
        )

    # Every SEC request the scrape and its writer lose to the network is counted
    # into the result (findings item 45): a lost Form 4 or 13D/G document is
    # dropped by its caller so the scrape goes on, and only the count tells a
    # rebuild that a company's numbers rest on a gap.
    from app.scraper.sec_client import collect_lost_requests, one_filer_record_per_scrape
    # … and a filer's record is requested once for the scrape and its writer
    # together (findings item 135: 57 % of a scrape's requests were re-reads)
    with collect_lost_requests() as lost, one_filer_record_per_scrape():
        out = _scrape_sec_edgar(company_name, country)
    if isinstance(out, dict):
        out["lost_requests"] = len(lost)
        if lost:
            log.error("SEC EDGAR runner: %r lost %d request(s) to the network",
                      company_name, len(lost))
    return out


def _scrape_sec_edgar(company_name: str, country: str | None) -> dict:
    # imported here to keep the cold start fast
    from app.scraper.sec_edgar import scrape_company
    from app.scraper.sec_filer import fetch_filer_country

    log.info("SEC EDGAR runner: starting scrape for %r", company_name)
    stored = _stored_entity(company_name, country)
    data = scrape_company(company_name, cik=(stored or {}).get("sec_cik") or None)

    if not data:
        return {
            "status":  "no_results",
            "company": company_name,
            "total":   0,
            "scraped": [],
        }

    # The submissions document was already fetched for former names and the LEI,
    # and is cached, so this costs nothing — and it settles the country question
    # before the first write.
    filer_country = fetch_filer_country(data["cik"]) if data.get("cik") else None
    if not country_match.matches_requested(filer_country, country):
        log.info("SEC EDGAR: %r is registered in %s, not %s — skipping",
                 data["name"], filer_country, country)
        return country_match.country_mismatch(company_name, filer_country, country)
    _confirm_stored_lei(stored, data)

    # One statement per claim per run: a holder's 13D/G figure and then their
    # Form 4 figure go into the one claim, and only the last is the answer —
    # without this every run recorded a stake flap (app.stake_history).
    with stake_history.one_statement_per_run():
        return _write_sec_edgar(company_name, data, filer_country)


def _keep_ads_cusips(entity_id: str | None, cusips: list[str] | None) -> None:
    """A foreign issuer's ADS CUSIP(s) from its F-6 filings (`sec_f6`, findings
    item 72), added to the node's `cusips` — the list `sec-13f` searches 13F
    tables with and the securities bridge derives US ISINs from — and filling
    `cusip` when it is empty, as a 13F scrape does. Added, never replacing:
    a 13D/G cover's or a 13F table's code stays."""
    if not entity_id or not cusips:
        return
    with db.get_session() as session:
        row = session.run("MATCH (e:Entity {id: $id}) RETURN e.cusips AS cs", id=entity_id).single()
        if row is None:
            return
        known = list(row.get("cs") or [])
        merged = list(dict.fromkeys([*known, *cusips]))
        if merged == known:
            return
        session.run("MATCH (e:Entity {id: $id}) SET e.cusips = $cs, e.cusip = COALESCE(e.cusip, $c)",
                    id=entity_id, cs=merged, c=cusips[0])


def _keep_ads_ratio(entity_id: str | None, ratio: float | None) -> None:
    """How many shares one of a foreign issuer's depositary shares represents,
    as it states it now (`sec_ads`, findings item 173), on the node's
    `ads_ratio`. Replaced when the issuer states another — Embraer went from
    four to one — and left alone by a scrape that read none: a lost request is
    not a programme that ended."""
    if not entity_id or not ratio:
        return
    with db.get_session() as session:
        session.run("MATCH (e:Entity {id: $id}) SET e.ads_ratio = $r", id=entity_id, r=float(ratio))


def _write_group_history(target_id: str, data: dict, source_id: str) -> None:
    """The older statements of the 13D groups that hold the company, read for
    their parties (`group_history`, findings item 339). Not when this scrape
    lost the statements themselves; and the scrape stands without it."""
    if not data.get("cik") or _owners_were_lost(data):
        return
    from app.scraper import group_history
    from app.scraper.sec_client import _submissions
    try:
        if group_history.has_groups(target_id):
            group_history.write_group_history(target_id, data["name"], data["cik"], source_id, _submissions(data["cik"]))
    except Exception as exc:  # noqa: BLE001
        log.warning("SEC EDGAR: the older statements of the 13D groups over %r not read: %s", data["name"], exc)


def _is_company(exec_rec: dict) -> bool:
    """A 10% owner that files Form 4 is an ENTITY, not an officer — Berkshire
    Hathaway Inc files Form 4s about the companies it holds. A CIK an Entity
    already holds is a company too, whatever the name looks like. The reader's
    word first (``is_company``): it has asked EDGAR's record about a surname
    that reads as a legal form, which the name alone cannot tell (findings item
    381)."""
    told = exec_rec.get("is_company")
    return ((mapper.has_entity_suffix(exec_rec.get("name", "").strip()) if told is None else told)
            or ownership_filings._vertex_holding_cik(exec_rec.get("person_cik")) == "Entity")


def _insiders_read(data: dict) -> list[dict]:
    """The people whose seats this scrape is about to write, as the ownership
    table's rule asks for them (`table_pass.close_absent_from_table`):
    [{"name", "role", "until"}]. The table is applied first — its holders and a
    Form 4's take turns in that order — so the graph does not know them yet on
    a company's first scrape (findings item 386)."""
    return [{"name": rec["name"].strip(), "role": seat["role"], "until": rec.get("until")}
            for rec in data.get("executives") or []
            if rec.get("name", "").strip() and not _is_company(rec) and (rec.get("until") or not rec.get("former"))
            for seat in seats(rec)]


def _owners_were_lost(data: dict) -> bool:
    """Did this scrape lose the issuer's 13D/G owners to the network
    (`sec_client.SECTION_OWNERS` among its `failed_sections`, findings item
    41)? What it wrote of them is then incomplete, and a rule that reads "no
    statement names this holder" off the graph must wait (findings item 156)."""
    from app.scraper.sec_client import SECTION_OWNERS
    return SECTION_OWNERS in (data.get("failed_sections") or [])


def _write_sec_edgar(company_name: str, data: dict, filer_country: str | None) -> dict:
    """The write phase of `run_scrape_sec_edgar`: the filer, its holders, its
    insiders and officers, from the scraped `data`."""
    from app.scraper.sec_filer import fetch_filer_headquarters, fetch_filer_website
    source_id = graph_writer._ensure_source(sources.SEC_EDGAR_SOURCE_NAME, sources.SEC_EDGAR_SOURCE_URL, sources.SEC_EDGAR_CREDIBILITY)
    scraped: list[dict] = []

    # Upsert the target company
    target_id = graph_writer._upsert_entity_by_name(
        name=data["name"],
        entity_type="company",
        cik=data.get("cik"),
        source_id=source_id,
        register_name=True,                 # EDGAR's own name for this CIK
        former_names=data.get("former_names"),
        lei=data.get("lei"),
        country=filer_country,
        # Where it is RUN, from the same cached document — kept apart from
        # `country`, which is where it is registered.
        headquarters=fetch_filer_headquarters(data["cik"]) if data.get("cik") else None,
        website=fetch_filer_website(data["cik"]) if data.get("cik") else None,
    )
    scraped.append({"type": "entity", "name": data["name"], "role": "target"})
    if data.get("lei_source_url"):
        # the filing that tied the CIK to the node's LEI (`_confirm_stored_lei`)
        with db.get_session() as session:
            session.run("MATCH (e:Entity {id: $id}) "
                        "SET e.lei_source_url = COALESCE(e.lei_source_url, $u)",
                        id=target_id, u=data["lei_source_url"])
    ownership_filings._record_sec_industry(target_id, data.get("cik"), source_id)

    # Ownership filings → investor nodes + OWNS edges. Each statement's CUSIP
    # goes on its edge and the node takes what they state together
    # (`_keep_cover_cusip`, in `_write_ownership_filings`) — this is what lets
    # `sec-13f` match info-table rows exactly instead of by name.
    _keep_ads_cusips(target_id, data.get("ads_cusips"))
    _keep_ads_ratio(target_id, data.get("ads_ratio"))

    # The holdings a rule has ended are opened by their statements, written
    # again below, and judged anew by the rules further down. What of it this
    # run cannot judge ends as it had (`settle_ends`, findings item 478).
    ended = sec_writer.ends_by_rule(target_id)
    judged = {*sec_writer.REPORTED_ELSEWHERE, sec_writer.HOLDER_IS_SUBSIDIARY}    # the graph is their evidence
    table: dict | None = None        # its ownership table, where all of it was read
    ownership_filings._write_ownership_filings(target_id, data["name"], data.get("ownership_filings", []), source_id, scraped)

    # Holdings → OWNS edges pointing OUT of this company.
    #
    # The mirror of the ownership_filings loop above. That one reads 13D/13G
    # filings naming this company as the subject (who owns it); this reads the
    # ones it FILES about others (what it owns). An asset manager has no filings
    # about itself — Vanguard is privately held and isn't a listed issuer — so
    # without this its node stays empty no matter how often it is scraped.
    held_subjects = ownership_filings.write_joint_statements(data.get("joint_statements") or [], source_id, scraped)
    restated = list(held_subjects)   # … of which another statement than before was written
    for holding in data.get("holdings", []):
        subject_name = (holding.get("subject_name") or "").strip()
        if not subject_name:
            continue
        subject_id = graph_writer._upsert_entity_by_name(
            name=subject_name,
            entity_type="company",
            cik=holding.get("subject_cik"),
            source_id=source_id,
        )
        scraped.append({"type": "entity", "name": subject_name, "role": "holding"})
        if subject_id:
            held_subjects.append(subject_id)
        if sec_writer.upsert_filer_holding(target_id, subject_id, source_id, holding):
            restated.append(subject_id)
        # after the edge: the statement's CUSIP is kept on it (findings item 178)
        ownership_filings._keep_cover_cusip(subject_id, holding.get("subject_cusip"), owner_id=target_id,
                          source_url=holding.get("source_url"))
        log.info("SEC EDGAR: wrote OWNS %r → %r (%s%%%s)",
                 data["name"], subject_name, holding.get("stake_percent"),
                 f", ended {holding['until']}" if holding.get("until") else "")

    # A subsidiary's 13D/G that its parent's newer one replaces ends here
    # (findings item 34), and one a newer joint report speaks for (item 385):
    # this company's owners, and the companies it reports — either statement
    # can be read last.
    from app.scraper.sec_writer import close_reported_by_parent
    for owned in dict.fromkeys([target_id, *held_subjects]):
        close_reported_by_parent(owned_id=owned)
    close_reported_by_parent(parent_id=target_id)

    _write_group_history(target_id, data, source_id)

    # The holdings in this company whose shares ceased to exist — a merger's
    # 25-NSE, a takeover's Form 15 — and those its own ownership table no
    # longer names (findings item 99). Its own list only: the companies it
    # reports are the whole-graph passes' (`close-ended-classes`,
    # `close-absent-from-table`).
    lost_here: list[str] = []        # the sections this phase lost to the network
    ends: list[dict] = []
    of_class: list[dict] = []        # the ends of one class of an issuer that is held on
    if data.get("cik"):
        from app.scraper import sec_client
        reading = sec_client.SECTION_CLASS_ENDS
        try:
            from app.scraper.sec_class_end import class_ends
            from app.scraper.table_pass import read_table_and_close
            subs = sec_client._submissions(data["cik"])
            refused: list[dict] = []
            with sec_client.collect_lost_requests() as lost:
                ends, of_class = class_ends(data["cik"], subs, refused), refused
            sec_writer.close_at_class_end(target_id, ends, of_class)
            if lost:                 # a form that was not read is left out of the ends
                lost_here.append(reading)
            else:
                judged.add(sec_writer.CLASS_ENDED)
            reading = sec_client.SECTION_TABLE
            # ...and writes the 5 % holders its table states that no
            # statement covers (findings item 86). Not when this scrape lost
            # its 13D/G owners to the network (findings item 156): the table
            # step takes "no statement covers this holder" from the statements
            # just written, and with none read every holder of the table looks
            # uncovered — Morgan Stanley's partial scrape wrote "BlackRock,
            # Inc." from the proxy beside the 13G/A the retry then read from
            # BlackRock Finance, SmartStop's three table holders left their
            # DEF 14A claims behind. The retry of the partial company, or the
            # whole-graph pass, which reads the statements itself, does it.
            if _owners_were_lost(data):
                log.warning("SEC EDGAR: %r's ownership table not applied — its 13D/G owners were lost "
                                   "to the network, so no holder could be told covered", data["name"])
            else:
                # the holders whose statements just read report no position
                # are not written from the table (findings item 159)
                with sec_client.collect_lost_requests() as lost:
                    read = read_table_and_close(target_id, data["cik"], subs, write=True, source_id=source_id,
                                                exited=data.get("ownership_exits"), insiders=_insiders_read(data))
                table = None if lost else read
                if read.get("written"):
                    log.info("SEC EDGAR: %r's ownership table: %s", data["name"], read["written"])
                # a holder's name search lost to the network: the holder is not
                # written, and the run says so instead of ending `ok` (item 155)
                if (read.get("written") or {}).get("lost"):
                    lost_here.append(reading)
        except Exception as exc:  # noqa: BLE001 — the scrape stands without it
            log.warning("SEC EDGAR: class ends / ownership table of %r not read: %s", data["name"], exc)
            if sec_client._section_failed(reading, exc):
                lost_here.append(reading)

    # Executives → Person nodes + HAS_ROLE edges
    role_holders: dict[str, str] = {}      # name → person id, for the departures below
    for exec_rec in data.get("executives", []):
        name = exec_rec.get("name", "").strip()
        if not name:
            continue
        roles = ", ".join(seat["role"] for seat in seats(exec_rec))

        # A company that files Form 4: record its holding as an entity owner;
        # never mint a Person or a director role for a company. (The role
        # writers below assume a natural person.)
        if _is_company(exec_rec):
            shares = exec_rec.get("shares_owned")
            if shares and shares > 0:
                ent_id = graph_writer._upsert_entity_by_name(name=name, entity_type="company",
                                                cik=exec_rec.get("person_cik"),
                                                source_id=source_id)
                if sec_writer.stated_by_13dg(ent_id, target_id, source_id):
                    _note_form4_yields(scraped, name, data["name"])
                    continue
                stake = exec_rec.get("stake_percent")
                sec_writer._upsert_owns_sec(
                    owner_id=ent_id, owned_id=target_id, source_id=source_id,
                    ownership_type=(mapper.derive_ownership_type(stake) if stake is not None
                                    else "minority"),
                    file_date=holding_source(exec_rec)[1], stake_percent=stake,
                    # the class the count is of, and the count of THAT class it
                    # was measured against (none when the classes did not match)
                    shares=shares, share_class=exec_rec.get("share_class"),
                    shares_outstanding=_denominator_of(exec_rec, data),
                    denominator_date=exec_rec.get("denominator_date"),
                    filing_type="Form 4", read_from=edge_schema.READ_FIELD,
                    # a Form 3/4 states what is held AS OF the report, not since
                    # when: its date written as a start hid an insider's older
                    # holding before their latest trade
                    filing_dates_the_stake=False, source_url=holding_source(exec_rec)[0],
                    owner_label="Entity")
                scraped.append({"type": "owns", "name": name, "role": "insider owner"})
            continue

        if exec_rec.get("former") and not exec_rec.get("until"):
            continue
        if exec_rec.get("until"):
            # The insider's newest filing says "Former …", or ticks the box "no
            # longer subject to Section 16" (`left`, findings item 472): close the
            # seat. When there is none to close — a database built after the departure —
            # write it closed: the person's own filing states the seat and its
            # end, their Form 3 its start (findings item 74, the user's option
            # (a) of 2026-11-07). Before, the rule was "never mint someone to
            # close", and Verra Mobility's CFO Craig Conti, whose "Former Chief
            # Financial Officer" Form 4 came a day before the rebuild, was in
            # the old database with a closed seat and absent from the new one.
            person_id = _find_person(name, target_id, source_id, sec_cik=exec_rec.get("person_cik"))
            for seat in seats(exec_rec):
                closed = sec_writer._close_role_sec(person_id, target_id, exec_rec["until"], role=seat["role"],
                                         source_id=source_id,
                                         source_url=exec_rec.get("source_url"),
                                         source_date=exec_rec.get("source_date"),
                                         filing_type=sec_writer.form_label(exec_rec.get("document_type")),
                                         read_from=edge_schema.READ_FIELD) if person_id else 0
                if not closed:
                    person_id = person_id or graph_writer._upsert_person_by_name(name, source_id=source_id,
                                                                    sec_cik=exec_rec.get("person_cik"),
                                                                    name_basis=exec_rec.get("name_basis"),
                                                                    company_id=target_id)
                    sec_writer._upsert_role_sec(person_id, target_id, seat["role"], source_id,
                                     source_url=exec_rec.get("source_url"),
                                     source_date=exec_rec.get("source_date"),
                                     since=seat.get("since"), until=exec_rec["until"],
                                     filing_type=sec_writer.form_label(exec_rec.get("document_type")),
                                     read_from=edge_schema.READ_FIELD)
                log.info("SEC EDGAR: %s HAS_ROLE %r → %r (%s, until %s)", "closed" if closed else "wrote closed",
                         name, data["name"], seat["role"], exec_rec["until"])
            scraped.append({"type": "person", "name": name, "role": f"former {roles}"})
            if exec_rec.get("former"):
                continue
            # The box names no office, it says the person is no insider there at
            # all: any other seat of theirs ends too. What they held on that day
            # is written below like any insider's.
            sec_writer._close_role_sec(person_id, target_id, exec_rec["until"], source_id=source_id,
                                       source_url=exec_rec.get("source_url"), source_date=exec_rec.get("source_date"),
                                       filing_type=sec_writer.form_label(exec_rec.get("document_type")),
                                       read_from=edge_schema.READ_FIELD)
        else:
            person_id = graph_writer._upsert_person_by_name(name, source_id=source_id,
                                               sec_cik=exec_rec.get("person_cik"),
                                               name_basis=exec_rec.get("name_basis"), company_id=target_id)
            for seat in seats(exec_rec):
                sec_writer._upsert_role_sec(person_id, target_id, seat["role"], source_id,
                                 source_url=exec_rec.get("source_url"),
                                 source_date=exec_rec.get("source_date"),
                                 since=seat.get("since"), held_on=exec_rec.get("period_of_report"),
                                 filing_type=sec_writer.form_label(exec_rec.get("document_type")),
                                 read_from=edge_schema.READ_FIELD)
                log.info("SEC EDGAR: wrote HAS_ROLE %r → %r (%s%s)", name, data["name"], seat["role"],
                         f", since {seat['since']}" if seat.get("since") else "")
            scraped.append({"type": "person", "name": name, "role": roles})
        role_holders[name] = person_id

        # Insider (Form 4) holding → OWNS edge, so a founder/exec who holds
        # shares also shows as an owner. stake_percent is set when the issuer's
        # shares outstanding were readable; else it's a minority holding.
        shares = exec_rec.get("shares_owned")
        if shares and shares > 0:
            if sec_writer.stated_by_13dg(person_id, target_id, source_id):
                _note_form4_yields(scraped, name, data["name"])
                continue
            stake = exec_rec.get("stake_percent")
            sec_writer._upsert_owns_sec(
                owner_id=person_id,
                owned_id=target_id,
                source_id=source_id,
                ownership_type=(mapper.derive_ownership_type(stake) if stake is not None else "minority"),
                # the filing that states the holding: an older one when the
                # newest is a grant of units only (findings item 160)
                file_date=holding_source(exec_rec)[1],
                stake_percent=stake, read_from=edge_schema.READ_FIELD,
                # Form 4 states the holding exactly; until now it decided
                # whether to write an edge and was then thrown away.
                shares=shares, share_class=exec_rec.get("share_class"),
                # Stamp the denominator too — the count of the holding's own
                # class — so a holding below the percentage precision floor (a
                # director's 1,139 shares → null stake) can still be sized and
                # filtered client-side rather than surfacing under every stake
                # filter as an unquantified owner.
                shares_outstanding=_denominator_of(exec_rec, data),
                denominator_date=exec_rec.get("denominator_date"),
                filing_type="Form 4",
                # a Form 3/4 states what is held AS OF the report, not since
                # when: its date written as a start hid an insider's older
                # holding before their latest trade
                filing_dates_the_stake=False,
                source_url=holding_source(exec_rec)[0],
                owner_label="Person",
            )
            scraped.append({"type": "owns", "name": name, "role": "insider owner"})
            log.info("SEC EDGAR: wrote insider OWNS %r → %r (%s shares)", name, data["name"], shares)

    _write_shared_vehicles(target_id, data, source_id, scraped, role_holders)

    # The seats' own filings: departures and personal Form 4s for the people
    # with a seat at the company — this scan's and the graph's.
    asked = _seat_holders_pass(target_id, data.get("cik"), data["name"],
                               # dated and per class; the bare total only for a scrape result that predates it
                               data.get("shares_outstanding_detail") or data.get("shares_outstanding"),
                               source_id, scraped, role_holders)
    # … and once more, since a Form 4 is written after the statements: it is all
    # there is of a dead person who had filed no 13D/G of their own, and it ends
    # with its class as they do
    ownership_filings._end_what_passed_to_an_estate(target_id, data.get("ownership_filings") or [])
    sec_writer.close_at_class_end(target_id, ends, of_class)
    # a holder this company's own list names as its subsidiary by now (findings item 99)
    sec_writer.close_held_by_subsidiary(issuer_id=target_id)
    sec_writer.settle_ends(target_id, ended, judged, table)
    _work_out_shares(target_id, restated)

    log.info(
        "SEC EDGAR runner: finished %r — %d nodes written",
        company_name, len(scraped),
    )
    # Mark the target company as on-demand scraped. SEC is depth-blind, so stamp depth 0
    # (the freshness stamp uses max(), so this never lowers a deeper Wikidata pass).
    # A section lost to the network (findings item 41) makes the run `partial`: what
    # did arrive is written, and the company is scraped again after the cooldown.
    failed = [*(data.get("failed_sections") or []), *lost_here]
    if failed:
        log.error("SEC EDGAR runner: %r is partial, lost to the network: %s",
                  company_name, ", ".join(failed))
        graph_writer.mark_scrape_incomplete(target_id, 0)
    elif target_id:
        graph_writer.set_scrape_target(target_id, 0)

    return {
        "status":    "partial" if failed else "ok",
        "failed_sections": failed,
        "company":   company_name,
        "cik":       data.get("cik"),
        "entity_id": target_id,
        "total":     len(scraped),
        "scraped":   scraped,
        "seats_asked": asked,       # the seat holders whose own Form 4s this run looked up (item 67)
    }


def _work_out_shares(target_id: str, restated: list[str]) -> None:
    """What is worked out from the statements a scrape has just written, for the
    companies it wrote them about — as the finishing steps do for the whole
    graph (`mark-company-shares`, `mark-merger-estimates`), which on a server
    where a company is read on demand run days later or never (findings item
    478): the holdings in ``target_id`` as shares of the whole company, and the
    estimates across a share merger; and its own holding in each company of
    ``restated``, where that is known to have several classes."""
    from app.scraper import company_share, merger_share
    try:
        company_share.mark_all(only=target_id)
        merger_share.mark_all(only=target_id)
        company_share.mark_restated(restated)
    except Exception as exc:  # noqa: BLE001 — what was written stands without it
        log.warning("SEC EDGAR: the shares in %s not worked out: %s", target_id, exc)


def _form4_vehicles(target_id: str) -> list[dict]:
    """The vehicles written for this issuer from its insiders' Form 3/4s
    (`_write_shared_vehicles`): {id, name, shares, share_class} of each open
    Form 4 edge an Entity without a register id holds into it."""
    with db.get_session() as session:
        return [{k: r.get(k) for k in ("id", "name", "shares", "share_class")} for r in session.run(
            """MATCH (v:Entity)-[r:OWNS]->(t:Entity {id: $id})
               WHERE r.until IS NULL AND r.filing_type = 'Form 4' AND v.sec_cik IS NULL AND v.lei_id IS NULL
               RETURN v.id AS id, v.name AS name, r.shares AS shares, r.share_class AS share_class""",
            id=target_id)]


def _write_shared_vehicles(target_id: str, data: dict, source_id: str, scraped: list[dict],
                           role_holders: dict[str, str]) -> None:
    """The positions several insiders report alike (`sec_insiders.split_shared_blocks`),
    each written once, from a node of the holder the filers name, to the
    issuer (findings item 111, the user's choice of 2026-11-12: the vehicle is
    the owner). The node is found among this issuer's vehicles only, never by
    its name elsewhere: "GFI" is how the Slim family's Form 3s name Grupo
    Financiero Inbursa, and a name search would hand it any GFI. An insider
    whose filing held nothing else keeps no Form 4 edge of their own — the
    vehicle's edge carries what it said."""
    from app.scraper.sec_writer import detach_owns_sec
    vehicles = data.get("shared_vehicles") or []
    if not vehicles:
        return
    known = {(v.get("name") or "").casefold(): v["id"] for v in _form4_vehicles(target_id)}
    for v in vehicles:
        vid = graph_writer._upsert_entity_by_name(name=v["name"], entity_type="company", source_id=source_id,
                                     candidates=[known[k]] if (k := v["name"].casefold()) in known else None,
                                     by_name=False)
        stake = v.get("stake_percent")
        sec_writer._upsert_owns_sec(
            owner_id=vid, owned_id=target_id, source_id=source_id,
            ownership_type=(mapper.derive_ownership_type(stake) if stake is not None else "minority"),
            file_date=v.get("source_date"), stake_percent=stake,
            shares=v.get("shares_owned") or v["shares"], share_class=v.get("share_class") or v.get("title"),
            shares_outstanding=v.get("shares_outstanding"), denominator_date=v.get("denominator_date"),
            filing_type="Form 4", read_from=edge_schema.READ_FIELD, filing_dates_the_stake=False,
            source_url=v.get("source_url"), owner_label="Entity")
        scraped.append({"type": "owns", "name": v["name"], "role": "insiders' shared vehicle"})
        log.info("SEC EDGAR: wrote OWNS %r → %r (%s shares, reported by %s)", v["name"], data["name"],
                 v["shares"], ", ".join(v.get("reporters") or []))
    for ex in data.get("executives") or []:
        if ex.get("shares_owned") or not ex.get("blocks"):
            continue
        # a company that reports a fund of its group (Innovex's Amberjack funds)
        # by its CIK; a person by the seat this run wrote
        if ownership_filings._vertex_holding_cik(ex.get("person_cik")) == "Entity":
            with db.get_session() as session:
                owner = entity_resolution.resolve_entity_id(session, sec_cik=mapper.normalize_cik(ex["person_cik"]))
            label = "Entity"
        else:
            owner, label = role_holders.get((ex.get("name") or "").strip()), "Person"
        if owner:
            detach_owns_sec(owner, target_id, source_id, filing_type="Form 4", owner_label=label)


def _seat_holders_pass(target_id: str, cik: str | None, company_name: str, shares_out,
                       source_id: str, scraped: list[dict], role_holders: dict[str, str] | None = None) -> list[str]:
    """What the seats at ``target_id`` say for themselves on EDGAR — the people
    with an open HAS_ROLE to the company, this scan's (``role_holders``) and the
    graph's (founders, executives, directors a knowledge base wrote). Returns
    the ids of the persons whose own Form 4s were looked up (``seats_asked`` in
    the SEC result), so a dispatcher can see which seats arrived after.

    Person-centric insider ownership: for those who don't yet have an ownership
    edge, read THEIR own Form 4s. This reaches insiders the issuer-side scan
    misses, e.g. a founder-CEO whose filings are flooded out of the company's
    recent window (Larry Fink at BlackRock). Departures — the seats EDGAR never
    closes on its own: a departing insider files nothing; the company announces
    it in an 8-K, Item 5.02, read for the people we list, never to mint anyone
    (`sec_insiders.fetch_departures`).

    Run by `_write_sec_edgar` at the end of a SEC scrape, and once more by
    `run_scrape_all` when a source after the SEC's added seats (findings item
    67): with the registers running before the knowledge bases (item 60) the
    SEC part met no Wikidata officers yet, and 22 of them lost their Form 4
    lookups, their CIKs and their item ids in the 2026-11-06 rebuild."""
    from app.scraper.sec_insiders import fetch_departures, fetch_insider_holding, without_vehicles
    known = dict(role_holders or {})
    with db.get_session() as session:
        for r in session.run(
                f"""MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {{id: $id}})
                   WHERE {not_ended("r")} RETURN DISTINCT p.id AS id, p.full_name AS name""",
                id=target_id):
            if r.get("name"):
                known.setdefault(r["name"], r["id"])
    if cik and known:
        for dep in fetch_departures(cik, list(known)):
            closed = sec_writer._close_role_sec(known[dep["name"]], target_id, dep["until"],
                                     role=dep.get("role"), source_id=source_id,
                                     source_url=dep.get("source_url"),
                                     source_date=dep.get("source_date"),
                                     filing_type="8-K", newer=dep.get("newer") or (),
                                     later=dep.get("later") or (), keeps=dep.get("keeps") or (),
                                     read_from=edge_schema.READ_NARRATIVE,  # Item 5.02's sentences
                                     read_by_model=dep.get("read_by_model"))
            if closed:
                scraped.append({"type": "person", "name": dep["name"],
                                "role": f"departed {dep.get('role') or ''}".strip()})
                log.info("SEC EDGAR: 8-K Item 5.02 closed %d seat(s) of %r at %r (until %s)",
                         closed, dep["name"], company_name, dep["until"])

    asked: list[str] = []
    if cik:
        known = _seats_to_ask(target_id)
        vehicles: list[dict] | None = None
        for row in known:
            pname, pid = row["name"], row["id"]
            if not pname or not pid:
                continue
            asked.append(pid)
            holding = fetch_insider_holding(pname, cik, shares_out, person_cik=row.get("cik"))
            _mark_seat_asked(pid, target_id)
            if holding and (vehicles := vehicles if vehicles is not None else _form4_vehicles(target_id)):
                # a shared vehicle is the vehicle's, not this person's (item 111)
                holding = without_vehicles(holding, vehicles, shares_out)
            if not holding:
                continue
            if holding.get("cik") and not row.get("cik"):
                pid = _holder_of_found_cik(pid, holding["cik"])
                if pid is None:          # a company's CIK: not this person's filing
                    continue
            if sec_writer.stated_by_13dg(pid, target_id, source_id):
                _note_form4_yields(scraped, pname, company_name)
                continue
            stake = holding.get("stake_percent")
            sec_writer._upsert_owns_sec(
                owner_id=pid, owned_id=target_id, source_id=source_id,
                ownership_type=(mapper.derive_ownership_type(stake) if stake is not None else "minority"),
                file_date=holding.get("source_date"),
                stake_percent=stake,
                shares=holding.get("shares_owned"), share_class=holding.get("share_class"),
                shares_outstanding=holding.get("shares_outstanding"),
                denominator_date=holding.get("denominator_date"),
                filing_type="Form 4", read_from=edge_schema.READ_FIELD,
                # a Form 3/4 states what is held AS OF the report, not since
                # when: its date written as a start hid an insider's older
                # holding before their latest trade
                filing_dates_the_stake=False,
                source_url=holding.get("source_url"),
                owner_label="Person",
            )
            scraped.append({"type": "owns", "name": pname, "role": "insider owner"})
            log.info("SEC EDGAR: person-centric insider OWNS %r → %r (%s shares)",
                     pname, company_name, holding.get("shares_owned"))
    return asked


MAX_INSIDER_LOOKUPS = 15   # known people to look up personal Form-4 holdings for


def _seats_to_ask(target_id: str) -> list[dict]:
    """The seat holders `_seat_holders_pass` asks EDGAR about on this run:
    [{id, name, cik}], `MAX_INSIDER_LOOKUPS` at most.

    Each person once, only seats still held: a person with two seats took two
    of the slots, and the cap cut a different set on every run (findings item
    29). Only the living: a founder's role stays open after the death
    (`roles.end_seats_at_death`), and the newest Form 4 of a dead person is not
    what they hold — Steve Jobs († 2011) got his Form 4 of 2007 as an open
    Apple stake once his name resolved to a CIK (findings item 149).

    In turn (findings item 154): those never asked first, then those asked
    longest ago (`form4_asked_at` on the seat, `_mark_seat_asked`), by id within
    a tie. Ordered by id alone, a person asked with nothing found — no Form 4
    of their own, as most directors a knowledge base names — kept the slot on
    every run, and at a company with more than fifteen such seats whoever
    sorted behind them was never asked: 11 of 54 passes of the 2026-11-23
    rebuild asked exactly fifteen, Bank of America's and Morgan Stanley's among
    them. Sorted here, not by the database: a missing property has no place in
    its order that every version agrees on."""
    seats: dict[str, dict] = {}
    with db.get_session() as session:
        for r in session.run(
                f"""
                MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {{id: $id}})
                WHERE {not_ended("r")} AND p.death_date IS NULL AND NOT (p)-[:OWNS]->(e)
                RETURN p.id AS id, p.full_name AS name, p.sec_cik AS cik, r.form4_asked_at AS asked
                """,
                id=target_id):
            if not r.get("id"):
                continue
            seat = seats.setdefault(r["id"], {"id": r["id"], "name": r.get("name"), "cik": r.get("cik"), "asked": ""})
            # asked on any of the person's seats here is asked: the newest counts
            seat["asked"] = max(seat["asked"], str(r.get("asked") or ""))
    turn = sorted(seats.values(), key=lambda s: (s["asked"], s["id"]))[:MAX_INSIDER_LOOKUPS]
    return [{"id": s["id"], "name": s["name"], "cik": s["cik"]} for s in turn]


def _mark_seat_asked(person_id: str, target_id: str) -> None:
    """EDGAR was asked for this person's own Form 4s at the company: the time
    goes on their open seats there, so the next run asks somebody else first
    (`_seats_to_ask`, findings item 154). On the seat, not the person — it is
    about this company's filings. A holding found is an OWNS edge and takes
    the person out of the pass by itself; one not found is asked again when
    its turn comes round, since a director may file a first Form 4 later."""
    with db.get_session() as session:
        session.run(
            f"""MATCH (p:Person {{id: $p}})-[r:HAS_ROLE]->(e:Entity {{id: $e}})
               WHERE {not_ended("r")} SET r.form4_asked_at = $now""",
            p=person_id, e=target_id, now=datetime.now(timezone.utc).isoformat())


def seat_holders_without_holdings(entity_id: str | None) -> frozenset[str]:
    """The living people holding an open seat at ``entity_id`` with no OWNS edge
    to it — the ones `_seat_holders_pass` looks up on EDGAR; empty for no node."""
    if not entity_id:
        return frozenset()
    with db.get_session() as session:
        return frozenset(r["id"] for r in session.run(
            f"""MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {{id: $id}})
               WHERE {not_ended("r")} AND p.death_date IS NULL AND NOT (p)-[:OWNS]->(e)
               RETURN DISTINCT p.id AS id""",
            id=entity_id) if r.get("id"))


def _node_id_now(entity_id: str) -> str:
    """The id ``entity_id`` lives under now: itself while the node exists, else
    the id its forwarding row names (`MergedId`). A run-all's SEC result keeps
    the id its own run wrote; a later source in the same run-all can re-key that
    node — Wikidata states the filer's LEI and `node_ids` renames `sec:{CIK}` to
    `lei:{LEI}` (rebuild 2026-11-07b: BofA, NYT, Wells Fargo, Morgan Stanley) —
    and the old id then reads as a node with no seats. Read uncached: the rename
    happened seconds ago in this process."""
    from app.merged_ids import resolve_current_id
    with db.get_session() as session:
        if session.run("MATCH (e:Entity {id: $id}) RETURN e.id AS id LIMIT 1", id=entity_id).single():
            return entity_id
        return resolve_current_id(session, entity_id) or entity_id


def seat_rerun_target(result) -> str | None:
    """The filer node the SEC's seat-holders pass runs on once more after the
    other sources, or None: its run wrote a filer with a CIK, and that filer —
    under the id it has NOW (`_node_id_now`, findings item 67 b) — has seat
    holders without a holding the run did not look up (``seats_asked``):
    officers a knowledge base wrote after it (findings item 67). The same seats
    mean the same lookups again, so no second ask; a result without
    ``seats_asked`` (an older shape) asks nothing."""
    if not isinstance(result, dict) or result.get("status") not in ("ok", "partial"):
        return None
    if not (result.get("cik") and result.get("entity_id")) or not isinstance(result.get("seats_asked"), list):
        return None
    current = _node_id_now(result["entity_id"])
    return current if seat_holders_without_holdings(current) - set(result["seats_asked"]) else None


def _end_with_their_class(entity_id: str, cik: str, company_name: str) -> set[str]:
    """End what the seat holders just written hold, where the company's shares
    have ceased since (`sec_writer.close_at_class_end`): the founder of a company
    taken over years ago is found by their last Form 4 before the takeover.
    Returns the rules it could judge by, for `settle_ends`."""
    from app.scraper.sec_class_end import class_ends
    from app.scraper.sec_client import _submissions, collect_lost_requests
    of_class: list[dict] = []
    try:
        with collect_lost_requests() as lost:
            ends = class_ends(cik, _submissions(cik), of_class)
    except Exception as exc:  # noqa: BLE001 — what was written stands without it
        log.warning("SEC EDGAR: class ends of %r not read: %s", company_name, exc)
        return set()
    sec_writer.close_at_class_end(entity_id, ends, of_class)
    return set() if lost else {sec_writer.CLASS_ENDED}


@graph_writer._with_autodedup
def run_sec_seat_holders(entity_id: str, cik: str, company_name: str) -> dict:
    """The seat-holders pass on its own (`_seat_holders_pass`), for a filer the
    SEC scrape already wrote: the issuer's share count comes from the cached
    XBRL fetch, no filing is re-read. Returns what it wrote."""
    from dataclasses import asdict

    from app.scraper.sec_shares import fetch_shares_outstanding_detail
    source_id = graph_writer._ensure_source(sources.SEC_EDGAR_SOURCE_NAME, sources.SEC_EDGAR_SOURCE_URL, sources.SEC_EDGAR_CREDIBILITY)
    detail = fetch_shares_outstanding_detail(cik)
    scraped: list[dict] = []
    ended = sec_writer.ends_by_rule(entity_id)
    asked = _seat_holders_pass(entity_id, cik, company_name, asdict(detail) if detail else None, source_id, scraped)
    if scraped:
        sec_writer.settle_ends(entity_id, ended, _end_with_their_class(entity_id, cik, company_name))
        _work_out_shares(entity_id, [])
    log.info("SEC EDGAR: seat holders of %r looked up once more after the other sources — %d written",
             company_name, len(scraped))
    return {"status": "ok", "company": company_name, "entity_id": entity_id, "total": len(scraped),
            "scraped": scraped, "seats_asked": asked}
