"""An issuer's 13D/G statements, written: the holder nodes, the voting groups and joint
filings, and the OWNS edges, open or already ended.

`_write_ownership_filings` is the one way in: for the issuer's own scrape
(`runner_sec`), for the statements around its ownership table (`table_pass`) and for
the older ones of its groups (`group_history`). Whether a reporting person is a human
being or a company, and which node they are, is settled here."""
import logging
from datetime import datetime, timezone

from app import entity_resolution, industry, voting_groups
from app.accession import accession_of
from app.database import db
from app.scraper import graph_writer, group_members, mapper, sec_13dg, sec_13dg_text, sec_writer
from app.scraper.names import without_titles

log = logging.getLogger(__name__)


def group_ownership_type(bloc_pct: float | None, filed_type: str | None) -> str:
    """The kind of holding a voting group's or joint filing's edge is
    (findings item 204, option A of 2026-12-04): the bloc's percentage on
    the thresholds every holding uses — the edge states that figure and no
    stake. Where the issuer's own table states its votes, the type is theirs
    (`table_pass.write_table_voting_power`, item 378).
    The filing's own type is the FILER's percentage (or, with none,
    the form's): the Schwartz family's 97.2 % of Bio-Rad read 'minority',
    Embraer's 81.9 % of Eve 'controlling', Fairmount's 19.99 % of Jade
    'controlling'. With no bloc figure the filing's type stays."""
    if bloc_pct is not None:
        return mapper.derive_ownership_type(bloc_pct)
    return filed_type or "unknown"


def _vertex_holding_cik(cik: str | None) -> str | None:
    """"Person" or "Entity": which vertex type already carries this SEC CIK,
    None when neither does. A CIK is one filer, a human being or a company,
    never both."""
    cik = mapper.normalize_cik(cik)
    if not cik:
        return None
    with db.get_session() as session:
        if list(session.run("MATCH (p:Person {sec_cik: $cik}) RETURN p.id AS id LIMIT 1", cik=cik)):
            return "Person"
        return "Entity" if entity_resolution.resolve_entity_id(session, sec_cik=cik) else None


def _learn_stated_number(member: dict, name: str, cik: str) -> str:
    """A party that stands without a CIK takes the one an older statement of its
    group states beside its name; returns the node's id, the keyed one when it
    learned it. The newest statement may tick "no CIK" for everybody — Trian's
    of October 2026 on Wendy's, by another filing agent — where the two before
    it give each party its number (findings item 276: eleven people on dev, and
    Nelson Peltz one of them).

    Filers slip with the number, not with the name (`sec_writer.parties_the_group_has`),
    so EDGAR is asked whose it is, and the record has to bear the party's name:
    a person's words in any order, a company's whole legal name. Of the 21
    numbers such statements give on dev twelve are right, eight are somebody
    else's — EchoStar's trusts each with an earlier one's, the family's LLCs at
    W. R. Berkley with the father's own, SoftBank's SB Northstar LP with its
    general partner's — and one is no number of EDGAR's at all. Nor is it taken
    from a node that carries it already: that is another party, or a twin the
    duplicate check meets by the name. A record lost to the network counts as a
    request lost, and the statement is read again (`group_history`)."""
    cik = mapper.normalize_cik(cik)
    if not cik or _vertex_holding_cik(cik):
        return member["id"]
    from app.scraper.sec_filer import fetch_filer_name
    record, person = fetch_filer_name(cik), member["label"] == "Person"
    theirs = bool(record) and (
        sec_13dg_text._same_person(sec_13dg_text._person_words(name), sec_13dg_text._person_words(record)) if person
        else mapper.legal_name_key(name) == mapper.legal_name_key(record))
    if not theirs:
        log.info("SEC EDGAR: an older statement gives %r the CIK %s, which is %s — not taken",
                        name, cik, f"{record!r} at EDGAR" if record else "nobody's EDGAR answered for")
        return member["id"]
    with db.get_session() as session:
        if person:
            return graph_writer._record_touched(graph_writer._stamp_person_cik(session, member["id"], cik))
        session.run("MATCH (e:Entity {id: $id}) SET e.sec_cik = $cik", id=member["id"], cik=cik)
        return graph_writer._record_touched_entity(graph_writer.key_on_learning(session, "Entity", member["id"]))


def _is_individual(name: str, stated: bool | None, cik: str | None) -> bool:
    """Is a 13D/G reporting person a human being? Item 8's code when it says
    (``stated``), else the vertex that already holds the CIK, else the shape
    of the name. A legal-entity suffix vetoes a person classification the
    filing got wrong (a misread Item 8 code): "Berkshire Hathaway Inc" is a
    company however the type field parsed.

    The CIK check keeps one filer one vertex type. Dondero's HC code made an
    Entity "Dondero James D" with his CIK, and his Form 4 a Person with the
    same id (findings item 21).

    An entity's code is not believed over the filer's own record: Bruce
    Schanzer's 13D on UMH Properties types him "IA, OO" and the one of six days
    later on Empire State Realty "IN, HC", so he stood as a company and as a person under one id
    (`_person_by_record`, findings item 341). Nor is the veto: somebody called
    Bank or Trust is a person where EDGAR's record is one's (item 381)."""
    from app.scraper.sec_filer import is_a_human_being
    if stated is False and mapper.is_person_name(name) and _person_by_record(name, cik):
        stated = True
    if stated is None:
        held = _vertex_holding_cik(cik)
        stated = held == "Person" if held else mapper.is_person_name(name)
    return bool(stated) and (not mapper.has_entity_suffix(name) or is_a_human_being(cik, name))


def _person_by_record(name: str, cik: str | None) -> bool:
    """Is the filer of ``cik``, whose statement gives an entity's type code, a
    human being all the same? EDGAR writes a person's record surname first
    ("Schanzer Bruce J") and a company's as the company writes itself, so a
    name typed with the record's words in ANOTHER order is a person's. Of the
    99 companies on dev with a CIK and a name of a person's shape ("Morgan
    Stanley", "Link Co") three are told so, all three persons: Bruce Schanzer,
    John Fichthorn, Kenneth M Reed. Or the record gives nothing a company's
    would (`sec_filer.is_a_human_being`, findings item 381). Else the person
    already holding the CIK under these very words. Another name than the
    holder's stays what the code says: an estate files under the number of the
    one who died."""
    cik = mapper.normalize_cik(cik)
    if not cik:
        return False
    from app.scraper.sec_filer import fetch_filer_name, is_a_human_being
    if is_a_human_being(cik, name):
        return True
    typed, record = (sec_13dg_text._person_words(n) for n in (name, fetch_filer_name(cik) or ""))
    if sec_13dg_text._same_person(typed, record) and _full(typed) != _full(record):
        return True
    with db.get_session() as session:
        rows = list(session.run("MATCH (p:Person {sec_cik: $cik}) RETURN p.full_name AS n LIMIT 1", cik=cik))
    return bool(rows) and sec_13dg_text._same_person(typed, sec_13dg_text._person_words(rows[0]["n"]))


def write_manager(name: str, cik: str | None, source_id: str, *, signed: str | None = None,
                  company_id: str | None = None, **of_a_company) -> tuple[str | None, str]:
    """Who files a Form 13F, or stands on its cover as another manager, as what
    EDGAR's record shows: → (the node's id, its label).

    Mostly a company. But a trustee who decides over clients' money files in
    their own name: six of the 304 such holders of Berkshire on dev, each written
    as a company named surname first (findings item 368). Asked are the names
    without a legal form alone, and those of somebody called Bank or Trust.
    ``signed``: the name under the filing, which may spell the person's as it is
    spoken; ``company_id``: the company held; ``of_a_company``: what the caller
    knows besides, for the company's writer."""
    from app.scraper.sec_filer import fetch_filer_name, is_a_human_being
    if (mapper.has_entity_suffix(name) and not mapper.form_is_a_surname(name)) or not is_a_human_being(cik, name):
        return graph_writer._upsert_entity_by_name(name=name, entity_type="company", cik=cik, source_id=source_id,
                                                   **of_a_company), "Entity"
    record = without_titles(fetch_filer_name(cik) or name)
    written = [n for n in (without_titles(name), *sec_13dg_text.signed_names(signed))
               # the record's own words tell nothing of their order
               if sec_13dg_text._person_words(n) != sec_13dg_text._person_words(record)]
    full_name, basis = sec_13dg_text.name_from_record(record, written)
    return graph_writer._upsert_person_by_name(full_name, source_id=source_id, sec_cik=cik, name_basis=basis,
                                               company_id=company_id), "Person"


def _full(words: list[str]) -> list[str]:
    """A name's words without its initials, in their order."""
    return [w for w in words if len(w) > 1]


def _keep_cover_cusip(entity_id: str | None, cusip: str | None, *, owner_id: str | None = None,
                      source_url: str | None = None) -> None:
    """The issuer's CUSIP as a 13D/G cover states it: kept on the holder's edge
    as the statement's own word (`cover_cusip`), and on the issuer's node —
    fill-if-missing, as ever, unless the statements show the node's code to be
    another company's (`settle_cover_cusip`). `sec-13f` then matches info-table
    rows exactly, and the securities bridge (findings item 71) reads it as the
    issuer's US ISIN. Every path that reads a cover keeps it: the issuer's own
    scrape, a filer's scrape for each company it holds, and the table pass's
    statements.

    Called AFTER the edge is written, with the holder and the statement's link:
    the edge takes the CUSIP only while it still cites that statement — a
    statement the writer let an older or stronger answer stand against leaves
    no word on it — and a statement without a CUSIP clears the one a
    predecessor left.

    Until 2026-12-06 nothing but the order of reading decided (findings item
    178): Brandes' 13G/A about Orion Group Holdings states Utah Medical
    Products' CUSIP, Brandes was read first, and both companies lost their LEI
    to the contradiction. Two more covers on dev state another company's CUSIP
    (Tempus AI ← Personalis', Achieve Life Sciences ← Yarrow's); a right cover
    happened to be read before them."""
    if not entity_id:
        return
    with db.get_session() as session:
        if owner_id and source_url:
            session.run("MATCH (e:Entity {id: $id})<-[r:OWNS]-(a) WHERE a.id = $oid AND r.source_url = $u "
                        "SET r.cover_cusip = $c", id=entity_id, oid=owner_id, u=source_url, c=cusip)
        elif cusip:
            # no statement to hang it on (a caller with the bare code): fill-if-missing
            session.run("MATCH (e:Entity {id: $id}) SET e.cusip = COALESCE(e.cusip, $c)", id=entity_id, c=cusip)
    settle_cover_cusip(entity_id)


def stated_cover_cusip(current: str | None, own: dict[str, tuple[int, str]],
                       elsewhere: dict[str, int]) -> str | None:
    """The CUSIP an issuer's node carries, from what it carries now and what
    the 13D/G statements say (findings item 178).

    ``own``: each CUSIP the statements about THIS issuer state → how many
    holders state it and the newest such statement's date. ``elsewhere``: a
    CUSIP → the most holders stating it for one OTHER company that carries it.

    The node keeps what it has — the first cover read, a 13F table's code —
    unless there is evidence against it: another company's statements name
    that CUSIP more often than this company's do, AND this company's own
    statements name another. Then it takes the one most of its own holders
    state (the newest between equals), another company's left out. Orion's
    917488108: one holder for Orion, five for Utah Medical, and two of Orion's
    holders state 68628V308.

    Nothing more is decided here on purpose. Which of a company's OWN codes is
    the current one (a new CUSIP after a split, a second class, a foreign
    share's code) the covers do not say: "most holders" changed 45 of dev's
    1,213 nodes and lost seven LEI links the bridge had, "the newest
    statement" kept Orion's typo — it IS the newest. Holders are counted, not
    statements: a joint filing is one cover, and one filer's amendments repeat
    its own typing."""
    def foreign(c: str) -> bool:
        return elsewhere.get(c, 0) > own.get(c, (0, ""))[0]
    mine = [c for c in own if not foreign(c)]
    if current and not (foreign(current) and any(c != current for c in mine)):
        return current
    if not own:
        return current
    return max(mine or own, key=lambda c: (own[c][0], own[c][1], c))


def settle_cover_cusip(entity_id: str) -> None:
    """Set the issuer's `cusip` from the statements on its incoming edges
    (`stated_cover_cusip`). Other companies are asked only when this one's
    statements name a CUSIP the node does not carry — one issuer in ten."""
    with db.get_session() as session:
        node = session.run("MATCH (e:Entity {id: $id}) RETURN e.cusip AS c", id=entity_id).single()
        if node is None:
            return
        current = node["c"]
        own: dict[str, tuple[int, str]] = {}
        holders: dict[str, set[str]] = {}
        for r in session.run("MATCH (e:Entity {id: $id})<-[r:OWNS]-(a) WHERE r.cover_cusip IS NOT NULL "
                             "RETURN a.id AS a, r.cover_cusip AS c, r.source_date AS d", id=entity_id):
            holders.setdefault(r["c"], set()).add(r["a"])
            own[r["c"]] = (len(holders[r["c"]]), max(own.get(r["c"], (0, ""))[1], str(r["d"] or "")[:10]))
        if not own or (current and set(own) <= {current}):
            return
        elsewhere: dict[str, int] = {}
        for cusip in {*own, *([current] if current else [])}:
            for r in session.run("MATCH (o:Entity {cusip: $c})<-[r:OWNS]-(a) WHERE r.cover_cusip = $c "
                                 "RETURN o.id AS o, count(DISTINCT a.id) AS n", c=cusip):
                # (this node's own count is among them: never more than itself)
                elsewhere[cusip] = max(elsewhere.get(cusip, 0), int(r["n"] or 0))
        best = stated_cover_cusip(current, own, elsewhere)
        if best and best != current:
            log.info("SEC EDGAR: %s takes CUSIP %s for %s — %s", entity_id, best, current,
                            "another company's statements name the old one more often" if current
                            else "its first statement")
            session.run("MATCH (e:Entity {id: $id}) SET e.cusip = $c", id=entity_id, c=best)


def _record_sec_industry(entity_id: str, cik: str | None, source_id: str) -> None:
    """EDGAR's SIC code for a filer, as the SEC's statement of its industry
    (app.industry). The submissions document is the one the name, country
    and address were read from. Nothing for an entity without a CIK."""
    if not cik:
        return
    from app.scraper.sec_filer import fetch_filer_sic
    sic = fetch_filer_sic(cik)
    if sic:
        industry.record(entity_id, "us-sic", sic[0], sic[1], source_id=source_id,
                        source_url=f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}",
                        source_date=datetime.now(timezone.utc).date().isoformat())


def _of_its_schedule(filing: dict) -> dict:
    """What a statement says of itself that its group is found by, beside its parties (`sec_writer._group_of_roster`)."""
    return {key: filing.get(key) for key in ("file_date", "continues", "share_class", "amendment_no")}


def _group_carrying_newer(target_id: str, investor_name: str, filing: dict) -> tuple[str, str] | None:
    """(id, day) of the group the filing belongs to when that group already
    carries a NEWER statement over the issuer (`sec_writer.newer_group_of`),
    for a 13D naming a group; None for every other filing and for the group's
    newest word. The roster is keyed as the filing gives it — a member matches
    on its CIK or its name, so the CIK a later step looks up (item 280) is not
    needed to find the group."""
    members = filing.get("group_members") or []
    if not members or not sec_writer._is_control_filing(filing.get("form_type")):
        return None
    roster = [group_members._member_key(investor_name, filing.get("investor_cik"))]
    roster += [group_members._member_key(m["name"], m.get("cik")) for m in members]
    return sec_writer.newer_group_of(target_id, roster, **_of_its_schedule(filing))


def _parties_the_group_knows(target_id: str, filing: dict) -> list[dict | None]:
    """For the filer and each member of a 13D naming a group, the party of that
    group it is (`sec_writer.parties_the_group_has`), None for one the group
    never had; all None for the first statement of a group and for a single
    filer.

    An older statement's parties have been looked for among the group's members
    since item 339, the newest one's were not: a scrape that met Lexicon's group
    as "Mr. Raymond Debbane" and later as "Raymond Debbane" wrote a second
    person, and the first had left the group (findings item 349). A rebuild
    reads the newest first and does not show it; a graph that is kept up does.
    Asked before any party is written, for the writers make the second entry."""
    members = filing.get("group_members") or []
    parties = [(filing["investor_name"].strip(), filing.get("investor_cik")), *((m["name"], m.get("cik")) for m in members)]
    if members and sec_writer._is_control_filing(filing.get("form_type")):
        with db.get_session() as session:
            group_id, _ = sec_writer._group_of_roster(session, target_id, [group_members._member_key(*p) for p in parties],
                                                      **_of_its_schedule(filing))
        if group_id:
            return sec_writer.parties_the_group_has(group_id, parties)
    return [None] * len(parties)


def _met(party: dict | None, label: str) -> str | None:
    """The node of a party the group knows, when it is of the kind the
    statement says: a person is not taken for a company's node."""
    return party["id"] if party and party["label"] == label else None


def _kind_met(stated: bool | None, party: dict | None) -> bool | None:
    """Item 8's answer to "is this a human being" — and for a party the group
    knows, what it was met as: another code in the next statement is a slip, not
    another party. NET Power's 13D/A of 2025-11-04 types Cynda Beauchamp "OO",
    the one of a week before "IN". Of 1,615 parties in dev's groups five are
    typed both ways, and what they were met as is right for all five."""
    return party["label"] == "Person" if party else stated


def _not_a_persons(cik: str | None) -> str | None:
    """A number a 13D gives beside a company's name, unless a human being
    carries it: the filer put it on the wrong block. W. R. Berkley's 13D/A of
    2025-12-11 has the father's own number on "WR Berkley & Others LLC"."""
    return cik if cik and _vertex_holding_cik(cik) != "Person" else None


def write_older_group_statement(group_id: str, owned_id: str, filing: dict, source_id: str,
                                scraped: list[dict] | None = None, rosters: list[list[str]] | None = None) -> None:
    """The parties of an older statement of a group over ``owned_id``, as members of its day, and
    nothing else of it (findings item 339): the roster, the name and the holding
    are the newer statement's. A party the group has under another spelling is
    that member (`sec_writer.parties_the_group_has`) and keeps its name: a slip
    in an old signature ("s/ Samuel H. Altman") is no better one. Its number it
    takes when it has none (`_learn_stated_number`). One the group never had is
    written like any filer or member — a company the statement gives no CIK for
    takes the one of the registrant of exactly its name (item 280)."""
    day = filing.get("file_date")
    parties = [{"name": filing["investor_name"], "cik": filing.get("investor_cik"),
                "stated": filing.get("is_individual"), "basis": filing.get("investor_name_basis"), "role": "investor"}]
    parties += [{"name": m["name"], "cik": m.get("cik"), "stated": sec_13dg_text._individual_by_code(m.get("type_code")),
                 "basis": m.get("name_basis"), "role": "group member", "former_names": m.get("former_names")}
                for m in filing.get("group_members") or []]
    known = sec_writer.parties_the_group_has(group_id, [(p["name"], p["cik"]) for p in parties], rosters)
    for party, member in zip(parties, known):
        name = party["name"]
        if member:
            node_id, label = member["id"], member["label"]
            if party["cik"] and not member["cik"]:
                node_id = _learn_stated_number(member, name, party["cik"])
        elif _is_individual(name, party["stated"], party["cik"]):
            node_id, label = graph_writer._upsert_person_by_name(
                name, source_id=source_id, sec_cik=party["cik"], name_basis=party["basis"],
                company_id=owned_id), "Person"
        else:
            node_id, label = graph_writer._upsert_entity_by_name(
                name=name, entity_type="company", cik=_not_a_persons(party["cik"]) or sec_writer._group_member_cik(name),
                source_id=source_id, former_names=party.get("former_names")), "Entity"
        sec_writer._upsert_group_membership(node_id, group_id, label, source_id, day)
        if scraped is not None:
            scraped.append({"type": label.lower(), "name": name, "role": party["role"]})
    sec_writer._settle_group_membership(group_id, day)


def _group_figure(filing: dict) -> dict:
    """The percentage of its class a filing group holds, as its holding carries
    it: with the total it is of and, where the statement's count was divided
    again by a newer one, what was filed. The group around QXO's chairman read
    27.5 % beside a statement that says 35.7, and nothing told why (findings
    item 391).

    What the parties hold together, where the statement tells
    (`sec_13d_group`, findings item 376): the filer's row is one party's. A
    voting agreement's figure stands as every party states it, never divided
    again. Else the filer's own."""
    if filing.get("group_percent"):
        said = "group_percent", "group_filed_percent", "group_total", "group_total_date"
    elif filing.get("bloc_percent"):
        return {"bloc_percent": filing["bloc_percent"]}
    else:
        said = "stake_percent", "filed_stake_percent", "shares_outstanding", "denominator_date"
    return dict(zip(("bloc_percent", "filed_stake_percent", "shares_outstanding", "denominator_date"),
                    map(filing.get, said)))


def _write_ownership_filings(target_id: str, target_name: str, filings: list[dict], source_id: str,
                              scraped: list[dict]) -> None:
    """Write an issuer's 13D/G statements (`sec_13dg.fetch_ownership_filings`):
    the holder nodes, the voting groups and joint filings, and the OWNS edges,
    open or already ended. One function for the issuer's own scrape and for
    the statements the whole-graph table pass reads for a company nobody
    scraped (`table_pass.write_statements_since`, findings item 116)."""
    for filing in filings:
        investor_name = filing.get("investor_name", "").strip()
        if not investor_name:
            continue
        # an older statement of a group whose newer one is written (findings
        # item 304): the group's roster, name and holding stay the newer one's,
        # and this one's parties are the members they were on its day (item 339)
        older = _group_carrying_newer(target_id, investor_name, filing)
        if older:
            write_older_group_statement(older[0], target_id, filing, source_id, scraped)
            log.info("SEC EDGAR: %r's %s of %s on %r is an older statement of its group, which carries "
                            "the one of %s — its parties written as members of that day, nothing else",
                            investor_name, filing.get("filing_type"), filing.get("file_date"), target_name, older[1])
            continue

        # Prefer the explicit Item 8 "Type of Reporting Person" field parsed
        # from the SC 13D/13G filing (is_individual=True → IN code).
        # Fall back to the name heuristic only when the document wasn't fetched.
        # ``known``: whom the group has already met, in whatever spelling (item 349)
        known = _parties_the_group_knows(target_id, filing)
        is_individual = _is_individual(investor_name, _kind_met(filing.get("is_individual"), known[0]),
                                       filing.get("investor_cik"))
        investor_cik = filing.get("investor_cik")
        if filing.get("group_members") and not is_individual:
            investor_cik = _not_a_persons(investor_cik)

        if is_individual:
            investor_node_id = graph_writer._upsert_person_by_name(investor_name, source_id=source_id,
                                                      sec_cik=investor_cik,
                                                      name_basis=filing.get("investor_name_basis"),
                                                      company_id=target_id, party_id=_met(known[0], "Person"))
            scraped.append({"type": "person", "name": investor_name, "role": "investor"})
        else:
            investor_node_id = graph_writer._upsert_entity_by_name(
                name=investor_name,
                entity_type="company",
                cik=investor_cik,
                source_id=source_id,
            )
            scraped.append({"type": "entity", "name": investor_name, "role": "investor"})
            _record_sec_industry(investor_node_id, investor_cik, source_id)

        # A group of parties acting together, filed on one schedule. The bloc
        # belongs to the group, not to whoever submitted the form — hanging
        # 52.3% off BRC said BRC votes it, when in truth nine parties do and BRC
        # merely filed. Only Schedule 13D: a 13G reporting "shared voting power"
        # is an asset manager aggregating across its own subsidiaries (State
        # Street, Morgan Stanley), which is not a governance bloc at all.
        members = filing.get("group_members") or []
        if members and sec_writer._is_control_filing(filing.get("form_type")):
            # A voting pact or a joint filing (findings item 103, the user's
            # choice of 2026-11-11): a statement naming an agreement over the
            # votes is a "Voting group"; every other joint 13D is one holder
            # with its affiliates filing together — Berkshire, Buffett, National
            # Indemnity, GEICO on DaVita — a "Joint filing".
            pact = bool(filing.get("voting_pact"))
            # Whether a member is a person is decided by what the filing gives
            # for it; a company it names without a CIK (an SGML header's GROUP
            # MEMBERS line) takes the CIK of the registrant of exactly its name,
            # before the roster is keyed, so the member is written by its hard
            # id (findings item 280)
            members = [dict(m, individual=_is_individual(
                m["name"], _kind_met(sec_13dg_text._individual_by_code(m.get("type_code")), party), m.get("cik")))
                for m, party in zip(members, known[1:])]
            members = [m if m["individual"] else dict(m, cik=_not_a_persons(m.get("cik")) or sec_writer._group_member_cik(m["name"]))
                       for m in members]
            roster = [group_members._member_key(investor_name, investor_cik)]
            roster += [group_members._member_key(m["name"], m.get("cik")) for m in members]
            group_id = sec_writer._upsert_voting_group(
                subject_id=target_id, subject_name=target_name, roster=roster,
                source_id=source_id, kind=voting_groups.VOTING_PACT if pact else voting_groups.JOINT_FILING, filer=investor_name,
                **_of_its_schedule(filing))
            day = filing.get("file_date")

            # The filer joins as a member like everybody else; it gets no edge
            # of its own, or the company would list both it and the group.
            sec_writer._upsert_group_membership(investor_node_id, group_id,
                                     "Person" if is_individual else "Entity", source_id, day)
            joined = {investor_node_id}
            # a person two blocks of the cover name, himself and as a trustee, is one
            # party; the group holds the company only once all are written, so the
            # writer cannot meet him there yet
            named = {investor_name.casefold(): investor_node_id} if is_individual else {}
            for m, party in zip(members, known[1:]):
                m_individual = m["individual"]
                if m_individual:
                    mid = None if m.get("cik") else named.get(m["name"].casefold())
                    mid = mid or graph_writer._upsert_person_by_name(m["name"], source_id=source_id,
                                                                     sec_cik=m.get("cik"), company_id=target_id,
                                                                     name_basis=m.get("name_basis"),
                                                                     party_id=_met(party, "Person"))
                    named[m["name"].casefold()] = mid
                    scraped.append({"type": "person", "name": m["name"], "role": "group member"})
                else:
                    mid = graph_writer._upsert_entity_by_name(name=m["name"], entity_type="company",
                                                 cik=m.get("cik"), source_id=source_id,
                                                 former_names=m.get("former_names"),
                                                 candidates=[met] if (met := _met(party, "Entity")) else None)
                    scraped.append({"type": "entity", "name": m["name"], "role": "group member"})
                sec_writer._upsert_group_membership(mid, group_id,
                                         "Person" if m_individual else "Entity", source_id, day)
                joined.add(mid)
            # the roster is this filing's now: who it no longer names has left, on its day
            sec_writer._settle_group_membership(group_id, day, joined)

            figure = _group_figure(filing)
            bloc = filing.get("group_shares") or filing.get("voting_shares")
            sec_writer._upsert_owns_sec(
                owner_id=group_id, owned_id=target_id, source_id=source_id,
                owner_label="VotingGroup",
                read_from=filing.get("read_from"),
                ownership_type=group_ownership_type(figure["bloc_percent"], filing.get("ownership_type")),
                file_date=filing.get("file_date"),
                # No stake, which is one holder's: what the parties report
                # together is the bloc's, and a sum has to know it from theirs.
                # The ownership reading shows it and counts its parties' own
                # holdings in it (`stake_views._count_blocs_once`, findings
                # item 394). Until then the group's line had votes only (item
                # 107): added to its parties' it made 119 % of Lennar.
                stake_percent=None,
                # … and it is a percentage of ONE share class: what the group
                # votes at a company with several is the issuer's to state
                # (`table_pass.write_table_voting_power`, findings item 378)
                **figure,
                # The bloc's count belongs on the group's edge above all: this
                # is the one place it is not a number repeated by nine parties.
                voting_shares=bloc,
                # … and how many of them are the parties' own, as a holder's is
                # what it can dispose of: 769,576,631 of the 1,031,561,286
                # AB InBev's nine vote. All of them, where the statement does not
                # tell. Always beside the bloc's: a count left out keeps the last one
                shares=filing.get("group_owned") or bloc,
                # … and how many of them are issued: CD&R's 42.5 % of Columbus McKinnon
                # are preferred stock that has still to be converted (findings item 491)
                held_shares=filing.get("group_held_shares"), held_percent=filing.get("group_held_percent"),
                counts_unissued=bool(filing.get("group_counts_unissued")),
                share_class=filing.get("share_class"),
                filing_type=filing.get("filing_type"),
                source_url=filing.get("source_url"),
                event_date=filing.get("event_date"),
                since_date=filing.get("since"), since_basis=filing.get("since_basis"),
                # A newer statement of the group reported no position: its
                # holding is history, as a single holder's is below. Left out
                # here, six groups that had filed their exit stood open on dev
                # — 5AM Ventures on Avenzo (exit of 2026-05-06), American
                # Industrial Partners on V2X, Viking Cake on Black Rock Coffee,
                # JLL and Warburg Pincus on Builders FirstSource since 2017 and
                # 2016 (findings item 307).
                until=filing.get("until"),
                final_report=filing.get("final_report"),   # the group's last report
            )
            # Retire the edge an earlier filing used to produce. Before groups
            # existed the bloc was written straight onto the filer, and leaving
            # that row would show the company both its group and BRC each voting
            # 52.3%. Scoped hard: same source, same filer, no stake of its own, so
            # a member's genuine holding is untouched — and not what the filer's
            # own scrape has read off this very statement.
            _keep_cover_cusip(target_id, filing.get("issuer_cusip"), owner_id=group_id,
                              source_url=filing.get("source_url"))
            sec_writer._retire_superseded_bloc_edge(investor_node_id, target_id, source_id,
                                         "Person" if is_individual else "Entity", filing.get("source_url"))
            log.info("SEC EDGAR: wrote voting group of %d over %r (filed by %r)",
                     len(roster), target_name, investor_name)
            continue

        sec_writer._upsert_owns_sec(
            owner_id=investor_node_id,
            owned_id=target_id,
            source_id=source_id,
            read_from=filing.get("read_from"),
            ownership_type=filing.get("ownership_type", "unknown"),
            file_date=filing.get("file_date"),
            stake_percent=filing.get("stake_percent"),
            bloc_percent=filing.get("bloc_percent"),
            share_class=filing.get("share_class"),
            shares=filing.get("shares"),
            shares_outstanding=filing.get("shares_outstanding"),
            denominator_date=filing.get("denominator_date"),
            event_date=filing.get("event_date"),
            filed_stake_percent=filing.get("filed_stake_percent"),
            held_shares=filing.get("held_shares"), held_percent=filing.get("held_percent"),
            counts_unissued=bool(filing.get("counts_unissued")),      # … or may hold others (item 252)
            since_date=filing.get("since"), since_basis=filing.get("since_basis"),
            voting_shares=filing.get("voting_shares"),
            source_url=filing.get("source_url"),
            filing_type=filing.get("filing_type"),
            # A newer filing reported no position — the holding is history.
            # The holdings path below has always done this; this one did not.
            # One that passed to the holder's estate is ended by that rule
            # (`_end_what_passed_to_an_estate`): their statement stands as made
            until=None if filing.get("until_reason") else filing.get("until"),
            # Item 5 ticked: the filer's last report — dimmed, not closed (item 35)
            final_report=filing.get("final_report"),
            # a joint 13G's other reporting persons, on the one holding (item 241)
            co_filers=filing.get("co_filers"),
            # "Less than 5%": the stake is a ceiling (item 291)
            stake_is_upper_bound=bool(filing.get("stake_is_upper_bound")),
            # the count and the percent cannot both be true (item 289)
            count_contradicts_percent=bool(filing.get("count_contradicts_percent")),
            owner_label="Person" if is_individual else "Entity",
        )
        _keep_cover_cusip(target_id, filing.get("issuer_cusip"), owner_id=investor_node_id,
                          source_url=filing.get("source_url"))
        log.info(
            "SEC EDGAR: wrote OWNS %r → %r (%s)",
            investor_name, target_name, filing.get("form_type"),
        )
    _end_what_passed_to_an_estate(target_id, filings)


def write_joint_statements(joint: list[dict], source_id: str, scraped: list[dict]) -> list[str]:
    """Write the joint 13Ds a filer's own scrape has met that say more than the
    filer's line (`sec_holdings.fetch_filer_holdings`): each is read as the
    company's own scrape reads it, and written with all its parties. Cascade
    Investment's scrape knew of its 6.5 % of Deere, and nobody was told that
    William H. Gates III signs for 7.8 % (findings item 394). Returns the
    companies, by their nodes' ids, of which one was written. The filer's own
    holding is written beside the group's as ever, for the filer's page.

    Not where a group of the company has the statement: then the company's side
    has read it, beside the other holders', whose totals its count is judged by."""
    written = []
    for stated in joint:
        name, cik, entry = stated["subject_name"], stated["subject_cik"], stated["entry"]
        company_id = graph_writer._upsert_entity_by_name(name=name, entity_type="company", cik=cik, source_id=source_id)
        with db.get_session() as session:
            known = {accession_of(row["url"]) for row in session.run(
                "MATCH (e:Entity {id: $id})<-[r:OWNS]-(g:VotingGroup) RETURN r.source_url AS url", id=company_id)}
        if entry["accession"] not in known:
            _write_ownership_filings(company_id, name, sec_13dg.fetch_ownership_filings(name, cik, entries=[entry]),
                                     source_id, scraped)
            written.append(company_id)
    return written


def _end_what_passed_to_an_estate(target_id: str, filings: list[dict]) -> None:
    """What a dead person holds in the issuer ends where their estate's
    statement, filed under their number, takes it over (findings item 341)."""
    for filing in filings:
        if filing.get("took_over"):
            sec_writer.close_passed_to_estate(target_id, filing["investor_cik"], filing["took_over"])
