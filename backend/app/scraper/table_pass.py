"""The issuer's own ownership table against the graph.

A proxy statement (DEF 14A or DEFC14A, or a 10-K/A in its place) lists who holds 5 % or more. For
one company (`read_table_and_close`) or for every company with open SEC holdings
(`write_table_statements`, `close_absent_from_tables`), this module

* reads and writes the 13D/G statements filed since the table, and the newest older one
  of each holder it names (`write_statements_since`, `write_older_statements`); where the
  company has no table, those that speak for today (`write_statements_in_force`);
* ends the 13D/G holdings the table no longer names (`close_absent_from_table`);
* writes the holders no statement covers (`write_table_holders`);
* puts the votes the table states (`write_table_voting_power`) and the shares its
  footnotes count twice (`mark_counted_in`) on the holders' edges."""
import logging
import re
from collections.abc import Iterable
from datetime import date, datetime, timezone
from typing import NamedTuple

from app import same_person
from app.claims import KIND_OWNS, claims_for, record_claim
from app.database import db
from app.db.anchors import edges_sql, label_or_entity
from app.scraper import sec_writer
from app.scraper.edge_schema import FINAL_REPORT
from app.scraper.mapper import normalize_entity_name
from app.scraper.names import without_affiliates
from app.scraper.proxy_statement import TABLE_HOLDER_MIN_PCT, votes_by_class
from app.voting_groups import JOINT_FILING

log = logging.getLogger(__name__)


def close_absent_from_tables(limit: int | None = None) -> dict:
    """`read_table_and_close` for every company of `_table_issuers` — the
    whole graph (see `close_ended_classes` for why) — writing each table's
    holders as well as closing those it no longer names (findings item 113):
    a table's holder is found among the nodes the graph holds, so the issuer's
    own scrape misses one whose node a later scrape writes (Security Benefit
    Life, 100 % of Franklin BSP's Series H, written 21 minutes after Franklin
    BSP), and a company known only as some holder's 13D/G issuer never had its
    table written at all (user, 2026-11-13: every company with a table).
    For each, the 13D/G statements filed since its table are read and
    written first, and a holder that reported no position since is not written
    from the table (findings item 116, `write_statements_since`).
    A table with a holder whose name search was lost to the network is read
    once more when the pass is through (findings item 155): minutes later, when
    a stall of EDGAR's is usually over. What is still lost then is counted
    (`lost`) and said in a line — a holder nobody looked up is not a holder
    EDGAR does not know.
    So is the newest statement, filed BEFORE the table, of each holder it
    names (findings item 157, `write_older_statements`): counted `older`.
    The holders a table's footnotes count in another holder's row are marked
    on the way (`mark_counted_in`; counted `counted_in`) — from the answers a
    model gave earlier (`manage.py proxy-footnotes`); nobody is asked here.
    A subsidiary's statement its parent's newer one replaces is closed on the
    way (`close_reported_by_parent`, findings item 211), as is one a newer joint
    report speaks for (item 385): counted `by_parent`.
    Where `write_table_statements` read an issuer's statements earlier in the
    same finishing run — before the securities bridge, which links through
    their covers (findings item 249) — they are not read again
    (`kept_table_statements`); run on its own, the pass reads them itself.
    A row that names a holder's parent by the name the holder's older
    statement was filed under is the parent's (findings item 469): counted
    `taken_over`, among the `written` ones. So is one written over a 13D/G that
    speaks for today no more (`overtaken`, findings item 481).
    A company without a table gets the statements that speak for today, where
    the statement pass did not read them (`write_statements_in_force`, findings
    item 492): counted `in_force`, and `unasked` the companies whose index of
    filers did not answer.
    Returns {companies, tables, read, failed, closed, written, taken_over, overtaken, statements, older, in_force,
    unasked, by_parent, exited, lost, counted_in, voting, lines}."""
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.sources import SEC_EDGAR_CREDIBILITY, SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL
    source_id = _ensure_source(SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL, SEC_EDGAR_CREDIBILITY)
    issuers = _table_issuers(limit)
    # what the statement pass read before the identity steps (item 249)
    kept = kept_table_statements()
    out: dict = {"companies": len(issuers), "tables": 0, "read": 0, "failed": 0, "closed": 0, "written": 0,
                 "taken_over": 0, "overtaken": 0, "statements": 0, "older": 0, "in_force": 0, "unasked": 0, "by_parent": 0,
                 "exited": 0, "lost": 0, "counted_in": 0, "voting": 0, "lines": []}
    again: list[tuple] = []          # (issuer, its first result): a holder's name search was lost
    # the same holders stand at company after company: their records stay at
    # hand for the run (`filer_records_for_a_pass`, findings item 135)
    from app.scraper.sec_client import filer_records_for_a_pass
    with filer_records_for_a_pass():
        for eid, cik, name in issuers:
            try:
                res = read_table_and_close(eid, cik, write=True, source_id=source_id, statements_for=name,
                                           read=kept.get(str(cik)))
            except Exception as exc:  # noqa: BLE001 — one company's filing lost is not the run's
                out["failed"] += 1
                log.warning("SEC: ownership table of %s (CIK %s) not read: %s", name, cik, exc)
                continue
            out["read"] += 1
            if res["filing"]:
                out["tables"] += 1
            out["unasked"] += _say_in_force(out, name, res.get("in_force"))
            since = res.get("statements") or {}
            if since.get("written"):
                out["statements"] += since["written"]
                out["lines"].append(f"{name}: {since['written']} statement holders written — 13D/G filed since its "
                                    f"{res['filing']['form']} of {res['filing']['date']}")
            before = (res.get("older") or {}).get("written") or 0
            if before:
                out["older"] += before
                out["lines"].append(f"{name}: {before} statement holders written — their newest 13D/G, filed before "
                                    f"its {res['filing']['form']} of {res['filing']['date']}")
            replaced = res.get("by_parent") or 0
            if replaced:
                out["by_parent"] += replaced
                out["lines"].append(f"{name}: {replaced} closed — reported by the holder's parent, or in a joint report, in a "
                                    "newer 13D/G")
            left = (res.get("written") or {}).get("exited") or 0
            if left:
                out["exited"] += left
                out["lines"].append(f"{name}: {left} not written — in its {res['filing']['form']} of "
                                    f"{res['filing']['date']}, no position reported since")
            inside = (res.get("written") or {}).get("counted_in") or 0
            if inside:
                out["counted_in"] += inside
                out["lines"].append(f"{name}: {inside} holder(s) counted in another's row — the footnotes of its "
                                    f"{res['filing']['form']} of {res['filing']['date']}, as a model read them")
            voting = (res.get("written") or {}).get("voting") or 0
            if voting:
                out["voting"] += voting
                out["lines"].append(f"{name}: {voting} holder(s) of a 13D/G carry the voting power its "
                                    f"{res['filing']['form']} of {res['filing']['date']} states")
            written = (res.get("written") or {}).get("written") or 0
            if written:
                out["written"] += written
                out["lines"].append(f"{name}: {written} written — named in its {res['filing']['form']} "
                                    f"of {res['filing']['date']}, in no 13D/G")
            other = (res.get("written") or {}).get("other_security") or 0
            if other:
                out["lines"].append(f"{name}: {other} not written — its {res['filing']['form']} of {res['filing']['date']} "
                                    "gives their part of another security than its own shares")
            over = (res.get("written") or {}).get("taken_over") or 0
            if over:
                out["taken_over"] += over
                out["lines"].append(f"{name}: {over} of them by the name an older 13D/G was filed under — its "
                                    "filer is their subsidiary now, and its holding is closed")
            past = (res.get("written") or {}).get("overtaken") or 0
            if past:
                out["overtaken"] += past
                out["lines"].append(f"{name}: {past} of them stood by a 13D/G that speaks for today no more, or is on another class")
            if res["closed"]:
                out["closed"] += res["closed"]
                out["lines"].append(f"{name}: {res['closed']} closed — not in its {res['filing']['form']} "
                                    f"of {res['filing']['date']} ({res['rows']} holders listed)")
            if (res.get("written") or {}).get("lost"):
                again.append(((eid, cik, name), res))
        for (eid, cik, name), first in again:
            lost = first["written"]["lost"]
            try:
                res = read_table_and_close(eid, cik, write=True, source_id=source_id, statements_for=name,
                                           read=kept.get(str(cik)))
            except Exception as exc:  # noqa: BLE001 — still not readable: the loss stands and is said
                log.warning("SEC: ownership table of %s (CIK %s) not read again: %s", name, cik, exc)
                res = first
            still = (res.get("written") or {}).get("lost") or 0
            # the holders the first reading wrote are written again by the second (one edge,
            # re-read): only what it adds is new
            added = max(0, ((res.get("written") or {}).get("written") or 0) - (first["written"].get("written") or 0))
            out["written"] += added
            out["counted_in"] += max(0, ((res.get("written") or {}).get("counted_in") or 0)
                                     - (first["written"].get("counted_in") or 0))
            out["voting"] += max(0, ((res.get("written") or {}).get("voting") or 0)
                                 - (first["written"].get("voting") or 0))
            out["taken_over"] += max(0, ((res.get("written") or {}).get("taken_over") or 0)
                                     - (first["written"].get("taken_over") or 0))
            # … save the step from an older statement, which is made once: the second has those the first has not
            out["overtaken"] += (res.get("written") or {}).get("overtaken") or 0 if res is not first else 0
            out["lost"] += still
            # … and the statements it could read now that the index answered (item 157)
            before = (res.get("older") or {}).get("written") or 0
            out["older"] += before
            form, day = first["filing"]["form"], first["filing"]["date"]
            out["lines"].append(
                f"{name}: {lost} holder(s) of its {form} of {day} not looked up — the name search was lost to "
                f"the network; read again: {added} written, " + (f"{still} STILL NOT LOOKED UP" if still else "none lost")
                + (f"; {before} statement holders written" if before else ""))
    return out


#: words that say nothing about WHICH holder a name is
_NAME_STOP = frozenset({"the", "and", "of", "inc", "llc", "lp", "llp", "ltd", "plc", "corp", "co", "company",
                        "corporation", "group", "holdings", "holding", "trust", "fund", "funds", "capital",
                        "management", "investors", "investment", "investments", "partners", "advisors",
                        "advisers", "associates", "global", "international", "sa", "nv", "ag", "se",
                        "na", "us", "usa", "ii", "iii", "iv", "jr", "sr", "entities", "affiliated",
                        # how a fund is built: "YA Global Master SPV" is not Sabby's "Master Fund" (findings item 479)
                        "master", "feeder", "spv", "spc"})
#: how long before the table's filing a statement must have been filed to be
#: judged by it — the table speaks as of its record date, weeks earlier
TABLE_LEAD_DAYS = 60


def _name_tokens(name: str | None) -> frozenset:
    """A name's distinctive words."""
    from app.scraper.mapper import normalize_entity_name
    return frozenset(t for t in normalize_entity_name(name or "").split()
                     if len(t) > 1 and t not in _NAME_STOP)


def named_in_table(aliases: list[str], table_names: list[str], since: list[str] | tuple = ()) -> bool:
    """True when any of a holder's names shares a distinctive word with a name
    the issuer's table lists ("Warren E. Buffett" ~ "BUFFETT WARREN E"; "The
    Vanguard Group" ~ "VANGUARD GROUP INC"; Lennar's Miller family group —
    MP Alpha, the Miller Charitable Fund — ~ "Stuart Miller"). Generous on
    purpose: a wrong match only keeps a statement open, a missed one would end
    a true holding.

    A name of common words only — "M Partners Fund LP", "Capital International
    Investors" — has no such word, and counts as a whole, wherever it stands in
    the other ("Capital International Investors, a division of Capital Research
    and Management Company"). Without that no table ever named such a holder:
    Compass Minerals' proxy lists M Partners Fund with 5.47 %, and ended its
    holding (findings item 467).

    So does a name the holder took only after its statement (``since``,
    `_HolderNames`): a word of it says who owns the company today, not whose
    report it was."""
    held = frozenset().union(*map(_name_tokens, table_names)) if table_names else frozenset()
    if any(_name_tokens(alias) & held for alias in aliases):
        return True
    return _named_as_a_whole([*aliases, *since], table_names)


def _named_as_a_whole(names: list[str] | tuple, table_names: list[str]) -> bool:
    """True when one of ``names`` stands in a name of the table word for word,
    or that one in it (`_in_the_other`)."""
    rows = [normalize_entity_name(row or "") for row in table_names]
    return any(_in_the_other(normalize_entity_name(name or ""), row) for name in names for row in rows)


def _in_the_other(a: str, b: str) -> bool:
    """True when one of two names (`normalize_entity_name`) stands in the other
    word for word. A single word does only when it is the whole of both: a cell
    that says no more than "Fund" names nobody."""
    short, long = sorted((a, b), key=len)
    return bool(short) and (short == long or " " in short and f" {short} " in f" {long} ")


def _name_words(name: str | None) -> list[str]:
    """A name's distinctive words, in the order written."""
    from app.scraper.mapper import normalize_entity_name
    return [t for t in normalize_entity_name(name or "").split() if len(t) > 1 and t not in _NAME_STOP]


def _same_lead(a: str, b: str) -> bool:
    """True when two names agree in the word that says who the holder is: a
    company's leading word, a person's surname (the last word; EDGAR writes it
    first — "BUFFETT WARREN E" — so either name's may sit anywhere in the
    other). A person and a company meet in the surname or the leading word:
    "Stuart Miller" ~ "THE MILLER CHARITABLE FUND". A name of common words only
    has no such word: the whole name says it ("Capital International
    Investors", findings item 467)."""
    from app.scraper.mapper import is_person_name
    wa, wb = _name_words(a), _name_words(b)
    if not wa or not wb:
        return _same_holder(a, b)
    pa, pb = is_person_name(a), is_person_name(b)
    if pa and pb:
        return wa[-1] in wb or wb[-1] in wa
    if pa:
        return wa[-1] in wb or wb[0] in wa
    if pb:
        return wb[-1] in wa or wa[0] in wb
    return wa[0] in wb or wb[0] in wa


def covers_row(aliases: list[str], table_names: list[str], since: list[str] | tuple = ()) -> bool:
    """True when a statement's holder — one of its names or reporting persons —
    is the holder a table row names, for the WRITING side (findings item 214):
    a row a statement covers is not written from the table.

    Narrower than `named_in_table`, which keeps a statement open on any shared
    word and is generous on purpose. Here the generous match loses a holder: 26
    rows on dev were "covered" by a word that says nothing about who holds —
    "ML Acquisition Company, LLC" (82.6 % of Camping World's Class B) by
    Crestview's reporting person "CVRV Acquisition LLC", River Road Asset
    Management (5.6 % of Embecta) by another "Asset" manager, Migdal Insurance
    (5.3 % of Teva) by "insurance". The word that names the holder decides
    (`_same_lead`): "Vanguard Group" stays covered by "Vanguard Capital
    Management", which a whole-name match would have written a second time at
    180 companies. A row left uncovered is written only when a node or an EDGAR
    registrant bears exactly its name (`_table_holder_node`), so a wrong
    spelling ends unresolved, not as a new holder.

    A name the holder took only after its statement (``since``,
    `_HolderNames`) speaks as a whole: the 13G/A Barclays Global Investors
    filed on Apple in 2007 answered for the row "BlackRock, Inc." of 2026,
    because the trust company it came from is called BlackRock Institutional
    Trust since BlackRock bought it, and BlackRock's 7.1 % was not written
    (findings item 479)."""
    return any(_same_lead(a, n) for a in aliases for n in table_names) or _named_as_a_whole(since, table_names)


def _role_holders(owned_id: str) -> list[dict]:
    """The people who hold or held a role at the issuer: [{"name", "role", "until", "source"}]."""
    from app.db.arcadedb import run_query
    return [r for r in run_query("MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {id: $id}) "
                                 "RETURN p.full_name AS name, r.role AS role, r.until AS until, r.source_id AS source", {"id": owned_id}) or []
            if r.get("name")]


class _HolderNames(NamedTuple):
    """What a holder is called, beside a statement of its own: ``then``, the
    names it may have signed that with, and ``since``, those it took only
    afterwards (`former_names.taken_after`, findings item 479). The pass asks
    of a table which of its rows a statement stands for, and a company that has
    changed hands bears its new owner's name: any word of that matched the
    owner's own row. A name it had given up before counts as ever; the paper of
    a later year writes "MUFG … Tokyo …" for Mitsubishi UFJ, once Mitsubishi
    Tokyo Financial Group."""
    then: list[str]
    since: list[str]

    @property
    def all(self) -> list[str]:
        return [*self.then, *self.since]


def _names_beside(filed: str, name: str | None, aliases: list[str] | None, former: list[str] | None,
                  parents: list[str] | tuple = ()) -> _HolderNames:
    """The names of a node, and those of its ``parents``, beside its statement
    of the day ``filed``. ``former``: EDGAR's dated ones, under which a filer
    signs. GLEIF's (`gleif_former_names`) are left out: they say of Wells Fargo
    that it was the Norwest Corporation, not until when, and Norwest Venture
    Partners is a holder of its own."""
    from app import former_names
    later = former_names.taken_after(former, name, filed)
    own = [n for n in dict.fromkeys([name, *(aliases or []), *former_names.names(former)]) if n]
    since = [n for n in own if normalize_entity_name(n) in later]
    return _HolderNames([n for n in dict.fromkeys([*(n for n in own if n not in since), *parents]) if n], since)


def _holder_names(owner_id: str, owner_label: str | None = "Entity", filed: str = "") -> _HolderNames:
    """A holder's own names — name, aliases, former names — beside its
    statement of the day ``filed``, and those of its controlling parents
    (BlackRock, Inc. for BlackRock Finance)."""
    from app.db.arcadedb import run_query
    for r in run_query(
            f"""MATCH (o:{label_or_entity(owner_label)} {{id: $id}})
               OPTIONAL MATCH (g)-[k:OWNS]->(o) WHERE k.until IS NULL AND k.ownership_type = 'controlling'
               RETURN coalesce(o.name, o.full_name) AS n, o.aliases AS al, o.former_names AS fn,
                      collect(DISTINCT coalesce(g.name, g.full_name)) AS parents""", {"id": owner_id}) or []:
        return _names_beside(filed, r.get("n"), r.get("al"), r.get("fn"), r.get("parents") or ())
    return _HolderNames([], [])


def statement_persons(source_url: str | None) -> list[str]:
    """The reporting persons a 13D/G statement names on its cover pages — the
    group a proxy table lists by its controlling person (Berkshire's 13G/A on
    Occidental names Warren E. Buffett; the table lists "Warren E. Buffett and
    affiliated entities"). From the filing's `primary_doc.xml` (since December
    2024), else its full text (`sec_13dg_text._cover_page_names`, findings item 93).
    [] when the filing cannot be read — the caller keeps the holding then."""
    from app.scraper import sec_13dg_text, sec_13dg_xml, sec_client
    if not source_url or not source_url.endswith("-index.htm"):
        return []
    folder, index = source_url.rsplit("/", 1)
    try:
        xml = sec_13dg_xml._parse_13dg_xml(sec_client._get_text(f"{folder}/primary_doc.xml"))
    except Exception:  # noqa: BLE001 — no XML before December 2024
        xml = None
    if xml:
        return [p["name"] for p in xml.get("persons") or [] if p.get("name")]
    try:
        return sec_13dg_text._cover_page_names(sec_client._get_text(f"{folder}/{index.replace('-index.htm', '.txt')}"))
    except Exception as exc:  # noqa: BLE001
        log.warning("SEC: reporting persons of %s not read: %s", source_url, exc)
        return []


def _in_office(seat: dict, day: str) -> bool:
    """Whether a seat at the issuer puts its holder among the directors and
    officers its table of ``day`` lists. A founder as such is not one of them,
    nor is somebody who had left: Pierre Omidyar's 5 % of eBay, reported in
    2019, is no longer in a proxy he has no office in."""
    from app.roles import is_founder_role, periods_overlap
    return not is_founder_role(seat.get("role")) and periods_overlap(None, seat.get("until"), day, None)


def _own_people_read(rows: list[dict], big: list[str]) -> bool:
    """Whether the table's part with the company's own people was read: a row
    under 5 %, or with no figure ("*"), of somebody it does not also list with
    5 % (``big``). A holder of 5 % the second reader named (``of_five``) is none."""
    return any(not named_in_table([r["name"]], big) for r in rows
               if not r.get("of_five") and not any(p >= 5 for p in r.get("percents") or []))


def close_absent_from_table(owned_id: str, filing: dict, rows: list[dict], insiders: list[dict] | None = None,
                            heard: dict[str, bool] | None = None) -> int:
    """End the 13D/G holdings of `owned_id` its own ownership table no longer
    names (findings item 99): every open SEC statement that FILED 5 % or more (or no
    percent) and was filed at least TABLE_LEAD_DAYS before the table's filing,
    whose holder the table lists under none of its names (`_holder_names`),
    closes on the filing's date — `until_reason` NOT_IN_TABLE, `until_source_url`
    the filing, no stale mark. The table lists every holder of more than 5 %:
    one it leaves out is no longer one — Sirius XM's 2026 proxy names Berkshire
    (37.1 %), John C. Malone and Vanguard, not Apollo (16.2 %, 2003), Loral or
    the 2009/2012 Liberty statements. The end is an upper bound: the holder
    may have dropped below 5 % long before.

    Only when the table lists a 5 % holder who holds no role at the issuer:
    a filing whose 5 % section the reader did not find, or a table of the
    company's own directors and officers only (Berkshire's), is no evidence. A holder is looked for under its own names, its controlling
    parents' and — read only for a holding about to close — every reporting
    person its statement names; a statement that cannot be read is kept, and
    so is an insider's (a holder named like a person in office at the
    issuer on the table's day, `_in_office`).

    The people of the company are asked for twice, because the officers' rows
    can sit in a table the reader missed (findings item 386):

    - by their seats: those in the graph, and ``insiders``, [{"name", "role",
      "until"}], the ones the issuer's own scrape has just read. It writes
      them after the table, so on a company's first scrape the graph knows
      nobody, and Berkshire's own table ended State Street's and BlackRock's
      statements there, which the second scrape opened again;
    - by the rows (`_own_people_read`): a table read without a single row under
      5 % says nothing about a PERSON or a family's group, unless the issuer's
      people are known from their own filings. Duolingo's proxy lists its
      founders on the page after the funds; only the funds were read, nobody
      had scraped the company, and a founder with 47.7 % of the Class B ended
      there. The New York Times' is read the same way, but its board is known,
      and Carlos Slim Helú, 9.87 % in 2019, is none of it.

    Kept too: one whose holder's own quarterly list names the shares since
    (`own_lists`): under 5 % by then, it has no place in the table and is there
    all the same — beside a statement in force the list has to say so, or to be
    the later word (findings item 493); a statement filed later, one under 5 % as filed or as its
    count stands against the newest share total (the table cannot
    contradict it) — a filing group's percentage likewise —, a 13F, and a
    holding of a class the table's heading calls
    non-voting — or of one its statement does not name, where the table has
    such a class (findings item 384): the rule that asks for the table
    (Regulation S-K, Item 403) asks for the holders of the VOTING classes.
    News Corp's and Fox's tables list who holds the Class B stock; Vanguard's
    8.35 and 7.19 % and Dodge & Cox's 5.4 % are of the non-voting Class A, and
    their absence says nothing. The claim stays. Returns how many closed.

    ``heard``, where given, takes what came out about the holders left open, by
    id: True for one the table names or who is in office, False for one whose
    statement could not be read (`sec_writer.settle_ends`, findings item 478)."""
    from datetime import date as _date, timedelta
    from app.db.arcadedb import run_sql
    from app.scraper.maintenance import restatement_family
    from app.scraper.proxy_statement import _share_class
    heard = {} if heard is None else heard
    big = [r["name"] for r in rows if any(p >= 5 for p in r.get("percents") or [])]
    seats = [*_role_holders(owned_id), *({**s, "source": "sec-edgar"} for s in insiders or [])]
    own_people = [s["name"] for s in seats]
    if not big or all(named_in_table([n], own_people) for n in big):
        # no 5 % holder, or only the issuer's own directors and officers —
        # Berkshire's proxy lists Buffett and its board, not the funds that
        # hold its Class B stock: no list of 5 % holders, no evidence
        return 0
    table_day = str(filing["date"])[:10]
    cutoff = (_date.fromisoformat(table_day) - timedelta(days=TABLE_LEAD_DAYS)).isoformat()
    names = [r["name"] for r in rows]
    in_office = [s["name"] for s in seats if _in_office(s, table_day)]
    people_known = _own_people_read(rows, big) or any(s["source"] == "sec-edgar" and _in_office(s, table_day) for s in seats)
    # the classes this table owes no list of holders for, and the holding whose
    # class nobody named among them
    unlisted = {c for r in rows for c in r.get("no_vote") or []}
    unlisted |= {None} if unlisted else set()

    def is_named(of: _HolderNames) -> bool:
        """In the table, or in office at the issuer on its day."""
        return any(named_in_table(of.then, there, of.since) for there in (names, in_office))

    closed = 0
    for e in run_sql("SELECT @rid AS rid, @out.id AS owner, @out.@type AS olabel, filing_type, source_date, "
                     "since, stake_percent, filed_stake_percent, bloc_percent, stake_is_upper_bound, share_class, source_url, "
                     f"stale_reason, own_list_day, own_list_percent, own_list_why FROM {edges_sql('OWNS', 'in')} "
                     "WHERE until IS NULL AND source_id = 'sec-edgar'", {"id": owned_id}) or []:
        if e.get("own_list_why") or (e.get("own_list_day") or "") >= table_day or _share_class(e.get("share_class")) in unlisted:
            continue
        if not people_known and e.get("olabel") != "Entity":
            continue
        if sec_writer.is_table_filing(e.get("filing_type")):
            # a holding an earlier table stated (findings item 86): a newer
            # table that no longer names it ends it — no statement to read
            earlier = str(e.get("source_date") or "")[:10]
            if earlier < table_day and not is_named(_holder_names(e["owner"], e.get("olabel"), earlier)):
                sec_writer.end_holding(e["rid"], table_day, sec_writer.NOT_IN_TABLE, filing["url"])
                log.info("SEC: %s's table holding of %s ends %s — not in the newer table", e["owner"], owned_id, table_day)
                closed += 1
            continue
        if not restatement_family(e.get("filing_type")):
            continue
        # The table lists who holds more than 5 %, as the issuer knew it
        # then; a holding is contradicted by it only when it is over 5 % by
        # BOTH figures we have. What the statement FILED: a count re-divided
        # by a total of months later says nothing about what was reported —
        # Morgan Stanley's 4.9 % of Teleflex reads 5.45 % against November's
        # total, and the table of April was closing it (findings item 250).
        # And the count against the newer total: Dimensional filed 5.1 % of
        # CNB Financial and holds 3.63 % of the shares there are now — a
        # table need not name it, and judging the filed figure alone closed
        # it (findings item 265). A 13D group states no stake, its percentage
        # is the bloc's: JAB's last report of 4.4 % of Keurig Dr Pepper and 37
        # more groups under 5 % stood as ended by a table that owed them no
        # row (findings item 397). And what the holder's own list says since.
        if any(isinstance(p, (int, float)) and p < 5
               for p in (e.get("filed_stake_percent"), e.get("stake_percent"), e.get("bloc_percent"), e.get("own_list_percent"))):
            continue
        if e.get("stake_is_upper_bound") and (e.get("stake_percent") or 0) <= 5 or e.get("stale_reason") == FINAL_REPORT:
            # "Less than 5 %" is under 5 % as filed (findings item 291), and a last
            # report says "5 percent or less", also of a holding of 5.0
            continue
        day = sec_writer._day_filed(e)
        if not day or day >= cutoff:
            continue
        # an insider is never judged: the directors' and officers' rows sit in
        # a table of their own that the reader can miss — Dick's 2026 proxy
        # read as its four funds, and Edward W. Stack (chairman, 19.69 %)
        # would have closed
        if is_named(_holder_names(e["owner"], e.get("olabel"), day)):
            heard[e["owner"]] = True
            continue
        # the group the statement reports — read only for a holding that
        # would close, one request each
        persons = statement_persons(e.get("source_url"))
        if not persons or is_named(_HolderNames(persons, [])):
            heard[e["owner"]] = bool(persons)
            continue
        sec_writer.end_holding(e["rid"], table_day, sec_writer.NOT_IN_TABLE, filing["url"])
        log.info("SEC: %s's 13D/G holding of %s ends %s — not in the issuer's table", e["owner"], owned_id, table_day)
        closed += 1
    return closed


#: `ImportState` key under which `write_table_statements` leaves what
#: `close_absent_from_tables` needs of its reading (findings item 249)
TABLE_STATEMENTS_KEY = "table-statements"
#: … and for how long it stands: the two are steps of one finishing run, an
#: identity round apart. A table pass run by hand days later reads the
#: statements itself — some were filed since
TABLE_STATEMENTS_HOURS = 12


def _write_statements_around(owned_id: str, name: str, cik: str, filing: dict, table: dict,
                             source_id: str, submissions: dict | None) -> tuple[dict, dict, list[dict]]:
    """The 13D/G statements filed since the issuer's table read and written
    (`write_statements_since`, findings item 116), then the newest statement,
    filed before it, of each holder it names (`write_older_statements`, item
    157) — restated beside the newer ones, not among themselves (item 248).
    (since, older, ended): as the two return them, and the ends that had stood
    on the company's holdings.

    Written again, a statement whose holding a rule has ended opens it. The
    parent's report and the table are looked at next, by `read_table_and_close`,
    which is handed those ends; the end of a class and the issuer's subsidiary
    list are other steps' and stand (`sec_writer.settle_ends`)."""
    day = str(filing["date"])[:10]
    newer: list[dict] = []
    left: list = []
    ended = sec_writer.ends_by_rule(owned_id)
    since = write_statements_since(owned_id, name, cik, min(day, table.get("as_of") or day),
                                   source_id, submissions, as_filed=newer, left=left)
    older = write_older_statements(owned_id, name, cik, filing, table, source_id, beside=newer, left_before=left)
    sec_writer.settle_ends(owned_id, ended, {sec_writer.NOT_IN_TABLE, *sec_writer.REPORTED_ELSEWHERE})
    return since, older, ended


def _last_table(cik: str, submissions: dict) -> tuple[dict, str] | None:
    """The filing that carries the issuer's ownership table in force, with its
    document (`proxy_statement.latest_table`), or None.

    In force is a table of the last TABLE_MAX_AGE_DAYS. For a company that is
    gone, those days count back from the one it left on (`left_on`, findings
    item 444; the user, 2026-12-31): Twitter's last proxy is of April 2022 and
    its shares ended that October. Judged by today it said nothing, and the page
    knew one former holder of the company, a fund that had been scraped for
    itself. What the table states is written as it was then: the end of the
    class ends it, and a holding nothing ends is dimmed by its age
    (`maintenance.outlived`)."""
    from app.scraper.proxy_statement import TABLE_FORMS, latest_table
    from app.scraper.sec_class_end import left_on
    found = latest_table(submissions)
    listed = ((submissions.get("filings") or {}).get("recent") or {}).get("form") or []
    if found or not any(form in TABLE_FORMS for form in listed):
        return found
    left = left_on(cik, submissions)
    return latest_table(submissions, date.fromisoformat(left)) if left else None


def _table_issuers(limit: int | None = None) -> list[tuple]:
    """(id, CIK, name) of every company with an SEC CIK whose ownership table
    the whole-graph passes read: each that a 13D/G or table holding points at,
    open or ended.

    Until 2026-12-31 the open ones alone (findings item 483). A company the
    graph knows from a holder that has left was never asked then, and showed
    nobody else: Microsoft was Comcast's one shareholder, until 2008.

    Not asked is a company with no holding left open where the end of the class
    ended one. It is gone, its last table has been read (`_last_table`), and
    what that states ended with the class too."""
    from app.db.arcadedb import run_sql
    from app.scraper.maintenance import restatement_family
    rows = [r for r in run_sql("SELECT @in.id AS id, @in.sec_cik AS cik, @in.name AS name, filing_type, until, until_reason "
                               "FROM OWNS WHERE source_id = 'sec-edgar' AND @in.sec_cik IS NOT NULL") or []
            if restatement_family(r.get("filing_type")) or sec_writer.is_table_filing(r.get("filing_type"))]
    held = {r["id"] for r in rows if not r.get("until")}
    gone = {r["id"] for r in rows if r.get("until_reason") == sec_writer.CLASS_ENDED} - held
    issuers = sorted({(r["id"], r["cik"], r.get("name")) for r in rows if r["id"] not in gone})
    return issuers[:limit] if limit else issuers


def keep_table_statements(by_cik: dict[str, dict]) -> None:
    """Leave what the statement pass read, per issuer CIK, for the table pass
    that follows it: {"table": the table filing's URL, "exited": the reporting
    persons of the statements that report no position, "ended": the ends that
    had stood on the issuer's holdings (`_write_statements_around`)}."""
    import json
    from app.db.arcadedb import run_sql
    run_sql("UPDATE ImportState SET key = :k, payload = :p, last_run_at = :now UPSERT WHERE key = :k",
            {"k": TABLE_STATEMENTS_KEY, "p": json.dumps(by_cik), "now": datetime.now(timezone.utc).isoformat()})


def kept_table_statements() -> dict[str, dict]:
    """What `keep_table_statements` left, when it is at most
    `TABLE_STATEMENTS_HOURS` old; else nothing — and the table pass reads the
    statements itself, as it does where the statement pass never ran."""
    import json
    from datetime import timedelta
    from app.db.arcadedb import run_sql
    rows = run_sql("SELECT payload, last_run_at FROM ImportState WHERE key = :k", {"k": TABLE_STATEMENTS_KEY}) or []
    if not rows or not rows[0].get("payload"):
        return {}
    try:
        at = datetime.fromisoformat(str(rows[0].get("last_run_at")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - at > timedelta(hours=TABLE_STATEMENTS_HOURS):
            return {}
        kept = json.loads(rows[0]["payload"])
    except (TypeError, ValueError):
        return {}
    return kept if isinstance(kept, dict) else {}


def write_table_statements(limit: int | None = None) -> dict:
    """The statements half of the table pass, for the whole graph: for every
    company `close_absent_from_tables` reads, its table's filing, the 13D/G
    statements filed since it and the newest older one of each holder it
    names — read and written, nothing closed, no table row written.

    It runs BEFORE the identity steps (findings item 249). The statements
    carry their covers' CUSIPs, and the securities bridge links an issuer to
    its LEI through them (item 228): as one pass after the bridge, the table
    pass wrote 3,300 statement holders the bridge never saw, and 20 issuers
    the rebuild of 2026-12-16 could have joined stayed without their LEI
    (Lam Research, Annaly, Lamar, Chesapeake, Priceline …). The entity dedup,
    the person dedup and the geocoder then see the filers it writes, too.

    What the table pass needs of this reading is kept for it
    (`keep_table_statements`): the table it was read against and who reported
    no position. An issuer whose index of filers did not answer is left out —
    the table pass asks again, minutes later (item 155).

    A company without an ownership table that goes on gets the statements that
    speak for today (`write_statements_in_force`, findings item 492): counted
    `no_table`, and `in_force` the holders written there.

    ``nobody``: the companies whose table names no holder of
    TABLE_HOLDER_MIN_PCT or more, by name (findings item 384). Few have none
    (Digital Ally: "5% or Greater Stockholders: None"); the others' table has a
    layout the reader does not know. Seventy such tables were silent for
    months: a table read as holding nobody looks like one that does.
    Returns {companies, tables, read, failed, statements, older, no_table, in_force, nobody, lines}."""
    from app.scraper import sec_client, second_reader
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.proxy_statement import read_holder_table
    from app.scraper.sources import SEC_EDGAR_CREDIBILITY, SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL
    from app.scraper.sec_client import filer_records_for_a_pass
    source_id = _ensure_source(SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL, SEC_EDGAR_CREDIBILITY)
    issuers = _table_issuers(limit)
    out: dict = {"companies": len(issuers), "tables": 0, "read": 0, "failed": 0, "statements": 0, "older": 0,
                 "no_table": 0, "in_force": 0, "nobody": [], "lines": []}
    kept: dict[str, dict] = {}
    with filer_records_for_a_pass():
        for eid, cik, name in issuers:
            try:
                subs = sec_client._submissions(cik)
                found = None if is_registered_fund(subs) else _last_table(cik, subs)
                if not found:
                    lost = not subs
                    if _goes_on_without_a_table(cik, subs):
                        out["no_table"] += 1
                        lost = _say_in_force(out, name, write_statements_in_force(eid, name, cik, source_id))
                    if not lost:
                        kept[str(cik)] = {"table": None, "exited": [], "ended": []}
                    out["read"] += 1
                    continue
                filing, html = found
                _keep_footnotes(filing, html)
                table = second_reader.read(read_holder_table(html, str(filing["date"])[:10]), second_reader.in_force(filing))
                if not any(max(r.get("stake_pct") or 0, r.get("voting_power_pct") or 0) >= TABLE_HOLDER_MIN_PCT
                           for r in table["rows"]):
                    out["nobody"].append(name)
                since, older, ended = _write_statements_around(eid, name, cik, filing, table, source_id, subs)
            except Exception as exc:  # noqa: BLE001 — one company's filing lost is not the run's
                out["failed"] += 1
                log.warning("SEC: statements around the ownership table of %s (CIK %s) not read: %s", name, cik, exc)
                continue
            out["read"] += 1
            out["tables"] += 1
            if since.get("written"):
                out["statements"] += since["written"]
                out["lines"].append(f"{name}: {since['written']} statement holders written — 13D/G filed since its "
                                    f"{filing['form']} of {filing['date']}")
            if older.get("written"):
                out["older"] += older["written"]
                out["lines"].append(f"{name}: {older['written']} statement holders written — their newest 13D/G, "
                                    f"filed before its {filing['form']} of {filing['date']}")
            if not older.get("lost"):
                kept[str(cik)] = {"table": filing["url"],
                                  "exited": list(dict.fromkeys([*(since.get("exited") or []),
                                                                *(older.get("exited") or [])])),
                                  "ended": ended}
    if not limit:                    # a trial run of some companies leaves the whole pass's record alone
        keep_table_statements(kept)
    return out


def _say_in_force(out: dict, name: str, got: dict | None) -> bool:
    """Count what `write_statements_in_force` wrote for one company into a run's
    ``out``, with its line. Whether the index of its filers was lost."""
    written = (got or {}).get("written") or 0
    if written:
        out["in_force"] += written
        out["lines"].append(f"{name}: {written} statement holders written — it has no ownership table, and their 13D/G "
                            "speak for today")
    return bool((got or {}).get("lost"))


def read_table_and_close(owned_id: str, cik: str, submissions: dict | None = None,
                         write: bool = False, source_id: str | None = None,
                         statements_for: str | None = None, exited: list[str] | None = None,
                         read: dict | None = None, insiders: list[dict] | None = None) -> dict:
    """The issuer's ownership table in force (`_last_table`) read and applied:
    {"filing", "rows", "closed", "written", "statements"}; no table filing →
    {"filing": None, "closed": 0}. Two requests (the submissions, unless given,
    and the filing).

    ``write``: also write the 5 % holders no statement covers
    (`write_table_holders`, findings item 86) — the issuer's own scrape does,
    and the whole-graph pass (`close_absent_from_tables`, item 113).

    ``statements_for``: the issuer's name — first read and write the 13D/G
    statements filed since the table (`write_statements_since`, findings item
    116), and keep a holder that reported no position since out of the
    table's rows; then the newest statement, filed before the table, of each
    holder it names (`write_older_statements`, findings item 157); then the
    parent rule for the issuer (`close_reported_by_parent`, counted
    ``by_parent``, findings item 211). The whole-graph pass asks for it: it reads the tables of
    companies nobody scraped, whose statements the graph does not hold. The
    issuer's own scrape has just read them all. Not for a registered fund,
    whose table is not written either. Without a table: those that speak for
    today (`write_statements_in_force`, findings item 492), returned as
    ``in_force``.

    ``exited``: the statements the caller read that report no position, as
    (reporting person, filing date) — the issuer's own scrape, findings item
    159; those of the year before the table (`recent_exits`) are not written
    from it, as those of the statements read here are not.

    ``read``: what `write_table_statements` kept about this issuer when it
    read and wrote those statements before the identity steps (findings item
    249) — {"table", "exited", "ended"}, "table" None for a company without
    one. Where it is of this very table the statements are not read a second
    time; the parent rule and everything after it run as they did.

    ``insiders``: the people the issuer's own scrape has just read, whose seats
    it writes after the table (`close_absent_from_table`, findings item 386).

    The result's ``heard`` is what the table said of the holders it left open,
    for whoever wrote the statements before: the scrape hands it to
    `sec_writer.settle_ends`, a pass that wrote them itself does so here."""
    from app.scraper import sec_client, second_reader
    from app.scraper.proxy_statement import read_holder_rows, read_holder_table
    subs = submissions if submissions is not None else sec_client._submissions(cik)
    found = _last_table(cik, subs)
    if not found:
        in_force = None
        if write and source_id and statements_for and read is None and _goes_on_without_a_table(cik, subs):
            in_force = write_statements_in_force(owned_id, statements_for, cik, source_id)
        if subs and write:                            # what it said is over; a lost record says nothing
            note_votes_by_class(owned_id, False)
            _put_votes(owned_id, _own_statements(owned_id), {})
        return {"filing": None, "rows": 0, "closed": 0, "written": None, "statements": None, "older": None,
                "in_force": in_force, "by_parent": 0, "heard": {}}
    filing, html = found
    rows = read_holder_rows(html)
    second = None if is_registered_fund(subs) else second_reader.in_force(filing)
    written = since = older = None
    ended: list[dict] = []
    by_parent = 0
    _keep_footnotes(filing, html)
    if write and source_id:
        day = str(filing["date"])[:10]
        table = second_reader.read(read_holder_table(html, day), second)
        if statements_for and not is_registered_fund(subs):
            if read and read.get("table") == filing["url"]:
                # read and written before the securities bridge (item 249)
                since = {"written": 0, "exited": list(read.get("exited") or [])}
                older = {"written": 0, "asked": False, "lost": False, "exited": []}
                ended = list(read.get("ended") or [])
            else:
                since, older, ended = _write_statements_around(owned_id, statements_for, cik, filing, table, source_id, subs)
            # … and a subsidiary's statement its parent's newer one replaces
            # ends, as after the issuer's own scrape (findings item 211): the
            # index names the old BlackRock (CIK 1364742, "BlackRock Inc." in
            # it, since renamed BlackRock Finance) beside the new parent, so
            # both statements were written here — after the finishing step of
            # the parent rule had run — and BlackRock counted twice at 146
            # companies. Before the table's rows are pinned to their holders.
            by_parent = sec_writer.close_reported_by_parent(owned_id=owned_id)
        left = [*recent_exits(exited, day), *((since or {}).get("exited") or []), *((older or {}).get("exited") or [])]
        holders: dict[str, str] = {}
        written = write_table_holders(owned_id, filing, table, source_id, subs,
                                      exited=list(dict.fromkeys(left)),
                                      unasked=bool((older or {}).get("lost")), holders=holders)
        if written["taken_over"]:
            # … and the older statement whose filer's name the row bears ends
            # with it (findings item 469)
            sec_writer.close_reported_by_parent(owned_id=owned_id)
        if not written["fund"]:
            # … and what the table's footnotes say about its rows, where a model was asked
            written["counted_in"] = mark_counted_in(owned_id, filing, holders)
            # … and the voting power it states for the holders a statement of
            # their own covers (findings item 176)
            written["voting"] = write_table_voting_power(owned_id, filing, table, holders, source_id)
            note_votes_by_class(owned_id, votes_by_class(table))
    heard: dict[str, bool] = {}
    out = {"filing": filing, "rows": len(rows), "written": written, "statements": since, "older": older,
           "by_parent": by_parent, "heard": heard,
           "closed": close_absent_from_table(owned_id, filing, rows + second_reader.named(second), insiders, heard)}
    sec_writer.settle_ends(owned_id, ended, sec_writer.REPORTED_ELSEWHERE, out)
    return out


def _keep_footnotes(filing: dict, html: str) -> None:
    """Every table read leaves its text and footnotes in the bucket
    (`proxy_footnotes.keep`) — never at the cost of the pass that read it."""
    try:
        from app.scraper import proxy_footnotes
        proxy_footnotes.keep(filing, html)
    except Exception as exc:  # noqa: BLE001 - keeping a copy must not fail a scrape
        log.warning("SEC: the footnotes of %s were not kept: %s", filing.get("url"), exc)


def write_table_voting_power(owned_id: str, filing: dict, table: dict, holders: dict[str, str],
                             source_id: str) -> int:
    """The voting power the issuer's table states for a holder whose holding a
    statement of the holder's own covers (findings item 176): a table claim of
    the voting power alone, and the figure on the open holding. Returns the
    holdings that carry it now.

    Until then such a row was counted `covered` and thrown away whole — right
    for the stake, which the holder's own 13D/G states with its count and
    date, and a loss for the one number only the issuer states. A founder's
    13G gives a percentage of one class and no voting power at all: Thomas
    Bradbury's says 81.2 % of Smith Douglas Homes' Class A, the proxy's
    "Combined Voting Power" column 88 %. On dev 9 of the 380 large holders of
    the 95 companies with several share classes had a voting power; the tables
    state one for about 115.

    Only a row the pass could pin to ONE owner (``holders``, as
    `mark_counted_in` uses it), and only its open SEC holding with a figure of
    its own — a stake, or a bloc's percentage of its class. A holding written
    FROM the table has the column already (`write_table_holders`).

    A 13D filing group has no row; its votes are those the table states on the
    row of the party that speaks for it (`_group_votes`, findings item 378).
    What its own statement reports is a percentage of one class: the holding
    said "votes 54 %" of TPG for 54 % of the Class A stock, and the table
    states 93.7 % of the votes. The kind of holding follows the votes.

    Where the table calls every other class non-voting (`voting_class`), a
    holder's or a group's own percentage of the class that is left is its share
    of the votes, with or without a row: Fox's table names LGC Holdco, LLC, the
    13D of the same 38.7 % of Class B is Cruden 2, LLC's.

    The claim is `proxy_write`'s (item 46): the table's form as its filing
    type, so it shares no key with the pair's 13D/G claim, and no stake, so no
    reader takes it for a table holding (`stated_by_13dg`).

    This step alone knows what the table in force says of the votes, so it
    puts them on and takes them off: a figure on a holding the table states
    none for any more is an older table's. The SEC writer leaves the figure
    where it is: Exor's own scrape took off the 12.2 % of the votes Via's proxy
    gives it, FMR's the 5.42 % Galaxy Digital's does (findings item 478).

    Never at the cost of the pass: a failure is logged and nothing is set."""
    from app.scraper.edge_schema import READ_TABLE
    from app.scraper.maintenance import restatement_family
    from app.scraper.proxy_statement import _share_class
    from app.scraper.sources import SEC_EDGAR_CREDIBILITY
    try:
        stated = {holders[r["name"]]: r for r in table.get("rows") or []
                  if r.get("voting_power_pct") is not None and holders.get(r.get("name"))}
        groups = _group_votes(owned_id, table, source_id)
        votes_alone = table.get("voting_class")
        votes: dict[str, float] = {}
        day = str(filing["date"])[:10]
        rows = _own_statements(owned_id)
        for e in rows:
            group = e.get("olabel") == "VotingGroup"
            of_class = e["bloc_percent"] if e.get("bloc_percent") is not None else e.get("stake_percent")
            row = (groups if group else stated).get(e.get("owner")) or {}
            pct = row.get("voting_power_pct")
            if (pct is None and votes_alone and restatement_family(e.get("filing_type"))
                    and _share_class(e.get("share_class")) == votes_alone):
                pct = of_class
            if pct is None or of_class is None:
                continue
            record_claim(kind=KIND_OWNS, from_id=e["owner"], to_id=owned_id, source_id=source_id,
                         voting_power_pct=pct, source_url=filing["url"], source_date=day,
                         filing_type=filing["form"], read_from=READ_TABLE, read_by_model=row.get("read_by_model"),
                         credibility_score=SEC_EDGAR_CREDIBILITY)
            votes[e["rid"]] = pct
        _put_votes(owned_id, rows, votes, f"its {filing['form']} of {filing['date']}")
        return len(votes)
    except Exception as exc:  # noqa: BLE001 — the voting figure must not fail the table pass
        log.warning("SEC: the voting power in %s's table was not written: %s", owned_id, exc)
        return 0


def _own_statements(owned_id: str) -> list[dict]:
    """The open SEC holdings of a company that a statement of the holder's own
    states. One written FROM the issuer's table has the votes with its row."""
    from app.db.arcadedb import run_sql
    return [e for e in run_sql(
        "SELECT @rid AS rid, @out.id AS owner, @out.@type AS olabel, stake_percent, bloc_percent, voting_power_pct, "
        f"ownership_type, share_class, filing_type FROM {edges_sql('OWNS', 'in')} "
        "WHERE until IS NULL AND source_id = 'sec-edgar'", {"id": owned_id}) or []
        if not sec_writer.is_table_filing(e.get("filing_type"))]


def _put_votes(owned_id: str, rows: list[dict], votes: dict[str, float], said_by: str = "no table in force") -> None:
    """The voting power the issuer's table states on the holdings of the holders'
    own statements (``rows``, `_own_statements`): ``votes`` by the holding's
    record id, and none on the others.

    The holding of a filing group states no stake. What it is goes by its votes
    (findings item 204), and by its part of the class where none are stated."""
    from app.db.arcadedb import run_sql
    from app.scraper.mapper import derive_ownership_type
    for e in rows:
        pct, kind = votes.get(e["rid"]), e.get("ownership_type")
        said = pct if pct is not None else e.get("bloc_percent")
        if e.get("olabel") == "VotingGroup" and said is not None:
            kind = derive_ownership_type(said)
        if (pct, kind) == (e.get("voting_power_pct"), e.get("ownership_type")):
            continue
        run_sql(f"UPDATE {e['rid']} SET voting_power_pct = :pct, ownership_type = :kind", {"pct": pct, "kind": kind})
        log.info("SEC: %s votes %s %% of %s (%s; the stake stays the holder's own statement's)",
                 e["owner"], pct, owned_id, said_by)


#: how much of a class a party's row must state, against what the group's own
#: statement reports of its class, to speak for the group and not for itself
SPEAKS_FOR_THE_GROUP = 0.9


def note_votes_by_class(owned_id: str, by_class: bool) -> None:
    """Whether the issuer's newest table says that a percentage of a class is
    not a share of the votes (`proxy_statement.votes_by_class`), on its node:
    `votes_by_class`, unset where it does not. The reading of the votes asks
    for it (`app.stake_views.is_multi_class`)."""
    from app.db.arcadedb import run_sql
    run_sql("UPDATE Entity SET votes_by_class = :said WHERE id = :id AND votes_by_class IS "
            + ("NULL" if by_class else "NOT NULL"), {"said": by_class or None, "id": owned_id})


def _group_votes(owned_id: str, table: dict, source_id: str) -> dict[str, dict]:
    """What the issuer's own table says of the votes of each 13D filing group
    over it: group id → the row of one of its parties with the largest voting
    power (findings item 378).

    The table names persons and companies, not groups. The party that controls
    the group's shares has them all on its row: TPG GP A, LLC 93.7 %, Dagmar
    Dolby 83.4 %, Norman Schwartz 72.3 % (for both statements of the Bio-Rad
    family). A party with a part of its own says nothing of the others, so a row
    speaks for the group only when it states about as much of a class as the
    group's statement does (`SPEAKS_FOR_THE_GROUP`): Olivia Holding's 17.8 % of
    First Citizens' Class B, and with it her 14.04 % of the votes, are not the
    family's 66.87 %. No row that does: the group's votes are not stated.

    A row is pinned to a party as one is to a statement's holder
    (`_pin_to_statement`): the same name, or a person's under another spelling."""
    from app.db.arcadedb import run_query
    rows = [r for r in table.get("rows") or [] if r.get("voting_power_pct") is not None]
    if not rows:
        return {}
    bloc: dict[str, float] = {}
    parties: dict[str, set[str]] = {}
    label: dict[str, str] = {}
    for p in run_query("MATCH (e:Entity {id: $id})<-[o:OWNS]-(g:VotingGroup)<-[m:MEMBER_OF]-(x) "
                       "WHERE o.until IS NULL AND o.source_id = $sid AND m.until IS NULL "
                       "RETURN g.id AS g, o.bloc_percent AS bloc, x.id AS party, labels(x)[0] AS label",
                       {"id": owned_id, "sid": source_id}) or []:
        bloc[p["g"]] = p.get("bloc") or 0
        parties.setdefault(p["g"], set()).add(p["party"])
        label[p["party"]] = p["label"]
    names_of = {i: _holder_names(i, kind).all for i, kind in label.items()}
    pinned: dict[str, str] = {}
    for r in rows:
        _pin_to_statement(r, names_of, pinned, {i for i, kind in label.items() if kind == "Person"})
    out: dict[str, dict] = {}
    for g, members in parties.items():
        speak = [r for r in rows if pinned.get(r["name"]) in members
                 and max(r.get("percents") or [r.get("stake_pct") or 0]) >= SPEAKS_FOR_THE_GROUP * bloc[g]]
        if speak:
            out[g] = max(speak, key=lambda r: r["voting_power_pct"])
    return out


def mark_counted_in(owned_id: str, filing: dict, holders: dict[str, str]) -> int:
    """Put what the table's footnotes say on the holders' edges: an open OWNS
    edge of a holder whose shares the table counts in another holder's row
    gets the `counted_in` mark (`edge_schema.COUNTED_IN`,
    `proxy_footnotes.counted_in`), and a mark no longer true is taken off —
    one from an older table always; one from this table only when its record
    was read (a bucket that did not answer says nothing). No model is asked
    here: the answers are in the bucket (`manage.py proxy-footnotes`), and a
    table nobody asked about marks nothing. Returns the edges marked now.

    Never at the cost of the pass: a failure is logged and the marks stay."""
    from app.db.arcadedb import run_sql
    from app.scraper import proxy_footnotes, statement_overlaps
    from app.scraper.edge_schema import COUNTED_IN
    try:
        record = proxy_footnotes.load(filing["url"]) if proxy_footnotes.objectstore.enabled() else None
        want = proxy_footnotes.counted_in(record, holders) if record else {}
        marked = 0
        for e in run_sql(f"SELECT @rid AS rid, @out.id AS owner, {', '.join(COUNTED_IN)} "
                         f"FROM {edges_sql('OWNS', 'in')} WHERE until IS NULL", {"id": owned_id}) or []:
            new = want.get(e.get("owner")) or dict.fromkeys(COUNTED_IN)
            if record is None and e.get("counted_in_source_url") == filing["url"]:
                continue                  # this table's mark, and nobody could read its record
            if not new["counted_in"] and e.get("counted_in_read_from") == statement_overlaps.READ_FROM:
                continue                  # another holder's statement says it, not a table: not this pass's to clear
            if new["counted_in"]:
                marked += 1
            if all(e.get(k) == new[k] for k in COUNTED_IN):
                continue
            run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{k} = :{k}" for k in COUNTED_IN), new)
            if new["counted_in"]:
                log.info("SEC: %s's holding of %s is counted in %s's (%s, %s — its %s of %s)", e["owner"], owned_id,
                         new["counted_in"], new["counted_in_extent"], new["counted_in_basis"], filing["form"], filing["date"])
        return marked
    except Exception as exc:  # noqa: BLE001 - a mark must not fail the table pass
        log.warning("SEC: the footnote relations of %s were not applied: %s", filing.get("url"), exc)
        return 0


# ── The holders the issuer's table adds (findings item 86) ──────────────────
#
# A controlling holder that files no Schedule 13D/G appears in the issuer's own
# ownership table only: Harbor Lights Entertainment's 100 % of Skydance's Class
# A stock (10-K/A, 2026-04-24). The table's 5 % holders are written where no
# statement speaks for the pair — a holder linked to a node the graph already
# has, or to an EDGAR registrant of exactly that name; a person is never minted
# from a proxy's spelling (user, 2026-11-10).

#: forms only a registered fund files — its proxy lists who holds each share
#: class of record (IRAs, pension plans, "Individual Investor"), not owners
#: (Europacific Growth Fund, 2025)
FUND_FORMS = frozenset({"N-CSR", "N-CSRS", "485BPOS", "485APOS", "NPORT-P"})


def is_registered_fund(submissions: dict | None) -> bool:
    """Whether the filer is a registered investment company (it files fund
    reports or prospectus updates)."""
    forms = ((submissions or {}).get("filings") or {}).get("recent", {}).get("form") or []
    return any(f in FUND_FORMS for f in forms)


class _TableHolder(NamedTuple):
    """Whom a table's row names (`_table_holder_node`): a node of the graph, or,
    with no ``id``, the EDGAR registrant ``cik`` the graph does not hold yet."""
    id: str | None
    label: str
    name: str = ""
    cik: str = ""


def _table_holder_node(name: str, source_id: str, entity_only: bool, owned_id: str) -> _TableHolder | None:
    """Whom a table's holder name stands for — strictly, since a proxy
    names holders loosely ("MUFG" is not "Morgan Stanley MUFG Securities Co.,
    Ltd.", which a fuzzy resolver picked): one Entity of exactly that name or
    name key, else (a name with no legal form) one Person of exactly that
    name whom the graph ties to the issuer ``owned_id`` — a seat, a holding, a
    filing group's member (`same_person.named_at`; until 2026-12-23 the only
    bearer of the name anywhere, findings item 276: in the UK register that is
    a stranger), or who files beside the issuer on another company
    (`same_person.named_beside`, item 367) — else an EDGAR registrant of
    exactly that name: the node of its CIK, or, when the graph has none, the
    registrant itself, to be written with its holding. Written here, before
    anybody had asked whether the row is drawn at all, it stayed behind when
    the row was not: 21 companies on dev that nobody is tied to (findings item
    369). None when none, or more than one, is found.

    The one Entity found may be a node somebody wrote by its name alone — a
    13D group's member whose cover gives no CIK, an Exhibit 21 row. It is then
    asked at EDGAR under its own name like a holder the graph does not know,
    and takes the CIK of the registrant of exactly that name (findings item
    275): which node a row lands on must not depend on what was written
    before the table was read. Leonard Green & Partners, L.P. on Clarivate
    stood on sec:0001175523 while Clarivate's table was read before Life
    Time's 13D, whose group names it, and on a nameless-id node once every
    statement was written first (rebuild 2026-12-16b).

    A founder bears the company's name: "Ralph Lauren" has the name key of
    RALPH LAUREN CORP, and the row of the man who holds 85.5 % of its votes was
    taken for the company's own and passed over (findings item 384). A name
    with no legal form is never the issuer's."""
    from app.db.arcadedb import run_query
    from app.entity_resolution import resolve_entity_id
    from app.node_ids import is_uuid
    from app.scraper import sec_lookup
    from app.scraper.graph_writer import _upsert_entity_by_name
    from app.scraper.mapper import has_entity_suffix
    found = run_query("MATCH (e:Entity) WHERE e.name = $n OR e.name_normalized = $k "
                      "RETURN DISTINCT e.id AS id, e.name AS name, e.sec_cik AS cik, e.lei_id AS lei LIMIT 3",
                      {"n": name, "k": normalize_entity_name(name)}) or []
    if not has_entity_suffix(name):
        found = [f for f in found if f["id"] != owned_id]
    if len(found) == 1:
        node = found[0]
        if is_uuid(node["id"]) and not node.get("cik") and not node.get("lei") \
                and has_entity_suffix(node.get("name") or ""):
            # by the node's own name, not the row's: "Entities affiliated with
            # KKR" finds KKR & Co. Inc. by its name key, and "KKR" is no name
            # a registrant is told by
            known = sec_lookup._exact_name_registrant(node["name"])
            if known:
                return _TableHolder(_upsert_entity_by_name(node["name"], cik=known["cik"], source_id=source_id), "Entity")
        return _TableHolder(node["id"], "Entity")
    if found:
        return None
    if not has_entity_suffix(name):
        if entity_only:
            return None
        with db.get_session() as session:
            people = (same_person.named_at(session, name, owned_id)
                      or same_person.named_beside(session, name, owned_id))
        return _TableHolder(people[0]["id"], "Person") if len(people) == 1 else None
    # the bulk name list when there is one, else the live index (item 135)
    match = sec_lookup._exact_name_registrant(name)
    if not match:
        return None
    with db.get_session() as session:
        return _TableHolder(resolve_entity_id(session, sec_cik=match["cik"]), "Entity", name, match["cik"])


def _same_holder(a: str | None, b: str | None) -> bool:
    """Two spellings of one holder's name — strictly: the same name key, in
    any word order ("Medtronic plc" ~ "MEDTRONIC PLC"; "Warren E. Buffett" ~
    "BUFFETT WARREN E"; "The Vanguard Group" ~ "VANGUARD GROUP INC"). Not one
    shared word, as `named_in_table`: "Vanguard Capital Management" is another
    filer than The Vanguard Group, whose exit it follows."""
    ka = sorted(w for w in normalize_entity_name(without_affiliates(a)).split() if w != "the")
    kb = sorted(w for w in normalize_entity_name(without_affiliates(b)).split() if w != "the")
    return bool(ka) and ka == kb


def _statements_since(cik: str, day: str, submissions: dict | None) -> list[dict]:
    """The Schedule 13D/G filings about the issuer filed after `day`, newest
    first, as the 13D/G feed lists them ({index_url, form_type, file_date,
    accession}). From the submissions document the caller already holds — it
    lists the filings a company is the subject of beside its own — when its
    recent list reaches back to `day`; else from the feed (a bank's thousand
    newest filings span a few days). The issuer's own filings about others are
    left out in both, by the file number (`sec_client.statements_about`)."""
    from app.scraper import sec_13dg, sec_client
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    dates = [str(d)[:10] for d in recent.get("filingDate") or []]
    if dates and min(dates) <= day:
        rows = [{"index_url": sec_client._filing_index_url(cik, s["accession"]), "form_type": s["form"],
                 "file_date": s["date"], "accession": s["accession"]}
                for s in sec_client.statements_about(submissions) if s["date"] > day]
        return sorted(rows, key=lambda r: r["file_date"], reverse=True)
    out = []
    for entry in sec_13dg._ownership_feed_entries(cik):
        if str(entry.get("file_date") or "")[:10] <= day:
            break
        out.append(entry)
    return out


def write_statements_since(owned_id: str, name: str, cik: str, day: str, source_id: str,
                           submissions: dict | None = None, as_filed: list | None = None,
                           left: list | None = None) -> dict:
    """Read and write the Schedule 13D/G statements filed on the issuer after
    `day`, as its own scrape would (`sec_13dg.fetch_ownership_filings`,
    `ownership_filings._write_ownership_filings`) — for a company nobody scraped, whose
    statements the graph does not hold (findings item 116, the user's choice of
    2026-11-14: who left since the table is not written from it, and who
    reported since is). Charter's proxy of 2026-03-12 lists Liberty Broadband
    (29.07 %) and The Vanguard Group (7.26 %); since then Liberty Broadband's
    13D/A states 0 %, The Vanguard Group's 13G/A states 0 %, Vanguard Capital
    Management reports 7.31 % and Cox Enterprises 28.7 %. One request per
    statement filed since. Returns {"written", "exited"} — the holders
    written, and the reporting persons of the statements that report no
    position. ``as_filed`` receives the holders as read, for
    `write_older_statements` to restate its own beside (findings item 248),
    ``left`` the exits, for it to end what they end (item 328)."""
    from app.scraper import sec_13dg
    from app.scraper.ownership_filings import _write_ownership_filings
    exits: list[str] = []
    filings = sec_13dg.fetch_ownership_filings(name, cik, entries=_statements_since(cik, day, submissions),
                                                exits=exits, as_filed=as_filed, left=left)
    _write_ownership_filings(owned_id, name, filings, source_id, [])
    return {"written": len(filings), "exited": list(dict.fromkeys(exits))}


def _statements_held(owned_id: str, day: str) -> list[dict]:
    """The Schedule 13D/G statements the graph holds about the issuer that
    speak for a holder as of `day`: the open ones, and those that ended on or
    after it — Berkshire's 13G/A on Pool closed 2026-03-31, after the table's
    2026-03-26 filing. One that ended before says nothing about the table's
    holders — save one the holder's own quarterly lists ended (`own_lists`): that
    one has nothing, whenever the table was written.
    [{owner, olabel, ocik, filing_type, source_url, source_date, until, share_class, last_report, past, divided}]."""
    from app.db.arcadedb import run_sql
    return [{**e, "last_report": FINAL_REPORT in (e.get("stale_reason"), e.get("own_list_why")),
             "past": bool(e.get("until") or e.get("stale_reason") or e.get("own_list_why")), "divided": e.get("denominator_date") is not None}
            for e in run_sql(
        "SELECT @out.id AS owner, @out.@type AS olabel, @out.sec_cik AS ocik, filing_type, source_url, source_date, until, until_reason, "
        "share_class, stale_reason, own_list_why, denominator_date, @out.kind AS kind "
        f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = 'sec-edgar'", {"id": owned_id}) or []
        if sec_writer.is_beneficial_ownership_filing(e.get("filing_type"))
        and (not e.get("until") or str(e["until"])[:10] >= day or e.get("until_reason") == sec_writer.NOT_IN_OWN_LIST)]


_FOLDER = re.compile(r"/data/0*(\d+)/")


def _as_its_holder_read_it(e: dict, cik: str) -> bool:
    """Whether a statement the graph holds (`_statements_held`) was read by its
    holder's own scrape, out of the holder's folder at EDGAR, and stands as filed.
    That scrape reads the statement and not the issuer's share counts, so beside
    the others, which the issuer's side divides by the newest, it stood at another
    day's percentage: Berkshire at 26.5 % of Kraft Heinz, 27.5 of today's shares
    (findings item 480)."""
    folder = _FOLDER.search(e.get("source_url") or "")
    return bool(folder) and int(folder[1]) != int(cik) and e.get("olabel") != "VotingGroup" and not (e["past"] or e["divided"])


def _rows_held(owned_id: str) -> list[dict]:
    """The holders whose holding is a row of the issuer's table (`is_table_filing`):
    [{owner, olabel, ocik, source_date}], "source_date" the day of the older 13D/G
    of theirs it stands in the place of (`_overtaken`), else None. The holding says
    nothing of that statement any more, its claim does, and the pass need not look
    for it at EDGAR each time."""
    from app.db.arcadedb import run_sql
    rows = [e for e in run_sql(
        "SELECT @out.id AS owner, @out.@type AS olabel, @out.sec_cik AS ocik, filing_type "
        f"FROM {edges_sql('OWNS', 'in')} WHERE until IS NULL AND source_id = 'sec-edgar'", {"id": owned_id}) or []
        if sec_writer.is_table_filing(e.get("filing_type"))]
    filed = {c["from_id"]: c.get("source_date") for c in (claims_for(to_id=owned_id, kind=KIND_OWNS) if rows else [])
             if c.get("source_id") == "sec-edgar" and sec_writer.is_beneficial_ownership_filing(c.get("filing_type"))}
    return [{**e, "source_date": filed.get(e["owner"])} for e in rows]


def _another_class(title: str | None, row_class: str | None, classes: set[str | None]) -> bool:
    """Whether a statement is about another class than a table's row is, in a table
    that names ``classes`` (their letters). A statement about "Common Stock" means
    the one without a letter where the table has such a one: Barry Diller's last
    report on Expedia's says nothing of the Class B."""
    from app.share_class import class_letter, of_another_class
    return of_another_class(title, row_class) or (
        class_letter(title) == "" and "" in classes and class_letter(row_class) not in (None, ""))


def _overtaken(e: dict, row: dict, day: str, classes: set[str | None]) -> bool:
    """Whether the issuer's table, which speaks as of ``day``, has the newer word on
    a holding than the 13D/G ``e`` the graph holds, so that the row is written
    (findings item 481).

    A statement answers for its holder's row as long as it speaks for today: it is
    the holder's own word, with the count behind it. Once its form's window has
    passed (`maintenance.restated`) it does not, and the table is newer: Exor's
    26.9 % of CNH is of 2016, the company's own table says 29.6 % in 2026.

    A last report ("5 percent or less") stays the last word on its class however
    old it is. Where the table has more, it quotes an earlier statement: FMR had
    reported 4.5 % of Bancorp three weeks before the proxy of May 2026 gave it
    11.3 %. But it is no word on another class: Todd McKinnon's last report, of
    2024, is on Okta's Class A, and the proxy of 2026 gives them 84.7 % of
    Class B."""
    from app.scraper.maintenance import restated
    if e.get("until") or str(e.get("source_date") or "")[:10] >= day:
        return False
    if e.get("last_report"):
        return _another_class(e.get("share_class"), row.get("share_class"), classes)
    return restated(e.get("filing_type"), e.get("source_date"), sec_writer.today()) is False


def _filed_last(statements: list[dict]) -> dict[str, str]:
    """{holder: the day of its newest statement} among ``statements`` (`_statements_held`)."""
    days: dict[str, str] = {}
    for e in statements:
        days[e["owner"]] = max(days.get(e["owner"], ""), str(e.get("source_date") or "")[:10])
    return days


def _names_held(statements: list[dict]) -> dict[str, _HolderNames]:
    """{holder: its names beside its newest statement} among ``statements``."""
    label = {e["owner"]: e.get("olabel") for e in statements}
    return {o: _holder_names(o, label[o], day) for o, day in _filed_last(statements).items()}


def _passed_on(statements: list[dict], table_day: str) -> dict[str, dict]:
    """The holders among ``statements`` whose name is their parent's by the day
    of the table (`sec_writer.names_passed_on`): {holder: the parent}."""
    return sec_writer.names_passed_on(_filed_last(statements), table_day)


def _answered(row: dict, named: list[_HolderNames]) -> bool:
    """Whether one of the holders held, ``named``, is the one a table's row
    names, so that its statement stands for the row (`covers_row`)."""
    return any(covers_row(of.then, row["names"], of.since) for of in named)


def _heir_named(row_names: list[str], heirs: dict[str, dict]) -> tuple[str | None, set[str]]:
    """(The parent a table's row names by the name a holder passed on to it,
    the holders that did) — strictly, by the whole name (`_same_holder`);
    (None, nobody) for every other row. ``heirs``: `_passed_on`."""
    for parent in heirs.values():
        if any(_same_holder(parent["name"], n) for n in row_names):
            return parent["id"], {h for h, p in heirs.items() if p["id"] == parent["id"]}
    return None, set()


def _parties_held(statements: list[dict], day: str) -> list[dict]:
    """The parties of the 13D filing groups among ``statements``
    (`_statements_held`), those in force and those that left on ``day`` or
    later: [{id, label, group, names, cik, day}], "names" beside the group's
    statement, "day" the one up to which the group speaks for them, its
    statement's or that of their leaving (findings item 395).

    A joint schedule is each party's own word, and the graph holds it on a node
    of the group's: "Voting group · 12 parties" bears nobody's name and no CIK.
    Asked by those two alone, the table pass took Nelson Peltz's row in Wendy's
    table for uncovered and fetched the 13D/A he had filed in 2011: 26.02 %
    beside the group's of 2026, which names him.

    ``day`` is the table's, as it is for a statement that ended since: Mid
    Penn's table of March 2026 names General American Capital, LLC, a party
    until the group's amendment of May. Asked for the parties of today, the
    pass wrote its 9.6 % beside the group's 10.1 % of the same shares
    (findings item 383)."""
    from app.db.arcadedb import run_sql
    days = _filed_last([e for e in statements if e.get("olabel") == "VotingGroup"])
    if not days:
        return []
    return [{"id": r["id"], "label": r["label"], "group": r["g"],
             "names": _names_beside(days[r["g"]], r.get("n"), r.get("al"), r.get("fn")),
             "cik": r.get("cik"), "day": str(r.get("until") or days[r["g"]])[:10]}
            for r in run_sql("SELECT @in.id AS g, @out.id AS id, @out.@type AS label, @out.sec_cik AS cik, "
                             "COALESCE(@out.name, @out.full_name) AS n, until, "
                             "@out.aliases AS al, @out.former_names AS fn "
                             f"FROM {edges_sql('MEMBER_OF', 'in', 'VotingGroup', 'id IN :ids')}",
                             {"ids": sorted(days)}) or []
            if not r.get("until") or str(r["until"])[:10] >= day]


def _last_word(said: Iterable[tuple[str | None, str | None]]) -> dict[str, str]:
    """{filer's CIK: the newest of its days} of (CIK, day) pairs; one without a
    CIK says nothing about a filer."""
    from app.scraper.sec_client import _cik10
    out: dict[str, str] = {}
    for cik, day in said:
        if cik:
            out[_cik10(cik)] = max(out.get(_cik10(cik), ""), str(day or "")[:10])
    return out


#: statements ABOUT one issuer the index is read for, at most (100 hits a page)
STATEMENT_INDEX_MAX = 300
#: hits looked through for them, at most: an issuer that files statements
#: itself (a bank, an asset manager) has them listed between the statements
#: about it — 30 requests at the most, and a warning when that was not enough
STATEMENT_INDEX_SCAN = 3000


def _statement_filers(cik: str) -> list[dict] | None:
    """Who filed a Schedule 13D/G about the issuer, each with its newest one:
    [{cik, name, file_date, form_type, accession, index_url}], newest first —
    from EDGAR's full-text index, which lists a filing with every party's CIK
    and name: one request for an issuer's whole list (a page per 100 filings),
    where the 13D/G feed names no filer and each filing would have to be
    opened. Only the statements about the issuer count (`sec_client._hits_about`), up to
    `STATEMENT_INDEX_MAX` of them among `STATEMENT_INDEX_SCAN` hits. ``before``
    has the filer's older ones, in the same shape. None when the index did not
    answer — not "nobody filed"."""
    import httpx
    from app.scraper import sec_client
    own = sec_client._cik10(cik)
    hits: list[dict] = []
    about: list[dict] = []
    total = 0
    try:
        while len(about) < STATEMENT_INDEX_MAX and len(hits) < STATEMENT_INDEX_SCAN:
            res = sec_client.search({"ciks": own, "forms": sec_client.STATEMENT_FORMS, "from": len(hits)})
            page = (res.get("hits") or {}).get("hits") or []
            hits += page
            about = sec_client._hits_about(hits, own)
            total = ((res.get("hits") or {}).get("total") or {}).get("value") or 0
            if not page or len(hits) >= total:
                break
        else:
            if len(about) < STATEMENT_INDEX_MAX:
                log.warning("SEC: the index of 13D/G filers of CIK %s was read for %d of its %d filings — "
                            "%d are about the issuer, older ones were not reached", cik, len(hits), total, len(about))
    except httpx.HTTPError as exc:
        log.warning("SEC: the index of 13D/G filers of CIK %s did not answer: %s", cik, exc)
        return None
    filed: dict[str, dict[str, dict]] = {}          # filer → its statements, by accession
    for hit in about[:STATEMENT_INDEX_MAX]:
        src = hit.get("_source") or {}
        accession, day = src.get("adsh"), str(src.get("file_date") or "")[:10]
        if not accession or not day:
            continue
        for party, shown in zip(src.get("ciks") or [], src.get("display_names") or []):
            party = sec_client._cik10(party)
            if party != own:
                filed.setdefault(party, {}).setdefault(accession, {
                    "cik": party, "name": str(shown).split("  (")[0].strip(), "file_date": day,
                    "form_type": src.get("form") or src.get("file_type") or "", "accession": accession,
                    "index_url": sec_client._filing_index_url(cik, accession)})
    filers = []
    for mine in filed.values():
        newest, *before = sorted(mine.values(), key=lambda f: f["file_date"], reverse=True)
        filers.append({**newest, "before": before})
    return sorted(filers, key=lambda f: f["file_date"], reverse=True)


#: how long before a table an exit is still its holder's last word: a holder
#: of 5 % amends its statement within 45 days after each calendar year's end
#: (Rule 13d-2(b)), so a holder a table rightly names has a statement of the
#: last year and some weeks
EXIT_WEIGHT_DAYS = 410


def recent_exits(exits, table_day: str) -> list[str]:
    """The reporting persons of the statements reporting no position, as
    (name, filing date), filed in the `EXIT_WEIGHT_DAYS` before the table's
    `table_day` — or after it (findings item 159). The Vanguard Group's exits
    of 2026-03-26 stand against tables of April; Anson Funds' exit of
    2021-02-10 on Genius Brands does not against its proxy of 2026, which
    quotes Anson's 13G of 2026-02-17 that EDGAR's index of the issuer's filers
    does not list."""
    from datetime import date, timedelta
    try:
        since = (date.fromisoformat(table_day) - timedelta(days=EXIT_WEIGHT_DAYS)).isoformat()
    except ValueError:
        return []
    return list(dict.fromkeys(n for n, day in exits or [] if n and str(day)[:10] >= since))


def _older_entries(filers: list[dict], known: set, open_names: list[str], table_day: str) -> tuple[list[dict], set]:
    """Which of an issuer's 13D/G filers (`_statement_filers`) the pass reads
    the newest statement of, filed up to the table's day and not held (``known``,
    the filers' CIKs): (entries, by_cover).

    - One of the `EXIT_WEIGHT_DAYS` before the table — every one, whatever the
      table calls its holder, as one filed since the table is read.
    - An older one whose filer EDGAR's index names as an uncovered row of the
      table does (``open_names``, `_same_holder`).
    - An older Schedule 13D while a row is uncovered, `OLDER_13D_MAX` at the
      most: a 13D is amended on a material change, not every year, and the
      index names ONE of its reporting persons. ``by_cover`` holds their
      CIKs — what they report is written only when the cover names the row's
      holder (`_older_statements_to_write`)."""
    from datetime import date, timedelta
    try:
        recent_from = (date.fromisoformat(table_day) - timedelta(days=EXIT_WEIGHT_DAYS)).isoformat()
    except ValueError:
        recent_from = table_day
    entries: list[dict] = []
    by_cover: set = set()
    for f in filers:
        if f["file_date"] > table_day or f["cik"] in known:
            continue
        if f["file_date"] >= recent_from or any(_same_holder(f["name"], n) for n in open_names):
            entries.append(f)
        elif open_names and "13D" in str(f.get("form_type") or "") and len(by_cover) < OLDER_13D_MAX:
            by_cover.add(f["cik"])
            entries.append(f)
    return entries, by_cover


def write_older_statements(owned_id: str, name: str, cik: str, filing: dict, table: dict,
                           source_id: str, beside: list | None = None, left_before: list | None = None) -> dict:
    """Read and write the newest Schedule 13D/G, filed before the issuer's
    table, of the holders the graph holds no statement of (findings item 157)
    — for a company nobody scraped. `write_statements_since` reads what was filed
    AFTER the table; but a holder's yearly 13G/A is due in February and the
    proxy follows in March or April, so its newest statement is as a rule a
    few weeks OLDER than the table: of 521 holdings the pass had written from
    tables on dev (2026-11-26), 372 were of a holder with a statement of its
    own on that issuer. They were written "named in its DEF 14A, in no 13D/G"
    — the weaker reading, without the statement's date, class and co-filers:
    Newmark's table rows for Cantor Fitzgerald, L.P. (99.1 % of Class B) and CF
    Group Management (100 %) stood side by side, 199 % of the class, where
    Cantor's 13D/A names CF Group Management as its co-filer.

    One request to the index of the issuer's 13D/G filers (`_statement_filers`),
    then one or two per statement read. Which filers' newest statement is read
    is `_older_entries`' to say, what of it is written
    `_older_statements_to_write`'s (findings item 296): the index names ONE
    party of a joint filing and a table names whom it likes, so a match of the
    two names alone dropped the Dolby family's 13D/A — indexed under "Dolby
    Dagmar", her row 1.2 %, the block on her trust's row — the day Dolby's next
    proxy made it the older document. A statement filed after the table is
    `write_statements_since`'s, and one the graph holds (by the filer's CIK)
    is not read again — nor one of a party to a filing group the graph holds,
    unless it is newer than the group's (`_parties_held`, findings item 395).
    Save one the graph has as its holder's own scrape read it
    (`_as_its_holder_read_it`): it is divided here like the others. A joint 13D
    among them stays its filer's line, for that scrape writes the group where the
    group says more (findings item 394).

    An exit among them is the holder's last word, though filed before the
    table (findings item 159): a proxy's 5 % row quotes the holder's own
    statement, so a table that names a holder whose newest statement reports
    no position quotes an older one. The Vanguard Group's 13G/As of 2026-03-26
    and -27 report 0 % (its holdings went to Vanguard Capital Management and
    Vanguard Portfolio Management); Lexeo's proxy of 2026-04-15 still lists it
    at 5 % "based on … a Schedule 13G filed … on January 30, 2026", Dave's
    from one of July 2025, QuantumScape's from one of February 2024 — 24
    tables in the rebuild of 2026-11-26. Their reporting persons are returned
    (``exited``) and not written from the table — an exit of the year before
    the table only (`recent_exits`): an older one is not the holder's last
    word, the index missed a newer statement.

    ``beside``: the statements filed since the table, as read
    (`write_statements_since`'s ``as_filed``) — the class's newest total is
    as a rule among them, and the older counts are divided by it as the
    issuer's own scrape would (findings item 248).

    ``left_before``: the exits filed since the table, as read
    (`write_statements_since`'s ``left``). They end an older statement of a
    filer they name, under whatever number either was filed (item 328).

    Returns {"written", "asked", "lost", "exited"} — the holders written,
    whether the index was asked, whether it did not answer, and the reporting
    persons of the statements read that report no position."""
    from app.scraper import sec_13dg, sec_client
    from app.scraper.ownership_filings import _write_ownership_filings
    out = {"written": 0, "asked": False, "lost": False, "exited": []}
    rows = [r for r in table.get("rows") or [] if (r.get("stake_pct") or 0) >= TABLE_HOLDER_MIN_PCT]
    table_day = str(filing["date"])[:10]
    day = min(table_day, table.get("as_of") or table_day)
    held = _statements_held(owned_id, day)
    heirs = {sec_client._cik10(h["cik"]) for h in _passed_on(held, table_day).values() if h["cik"]}
    parties = _parties_held(held, day)
    # the rows the table writer will find uncovered (`_answered`, item 214) —
    # the same rule, or a row it writes "in no 13D/G" was never looked up here
    # … as is one whose older statement the graph holds behind its row
    behind = [e for e in _rows_held(owned_id) if e["source_date"]]
    named = [*_names_held([*held, *behind]).values(), *(p["names"] for p in parties)]
    open_rows = [r for r in rows if not _answered(r, named)]
    out["asked"] = True
    filers = _statement_filers(cik)
    if filers is None:
        out["lost"] = True
        return out
    known = {sec_client._cik10(e["ocik"]) for e in (*held, *behind) if e.get("ocik")}
    spoken_for = _last_word((p["cik"], p["day"]) for p in parties)
    filers = [f for f in filers if f["file_date"] > spoken_for.get(f["cik"], "")]
    entries, by_cover = _older_entries(filers, known, [n for r in open_rows for n in r["names"]], table_day)
    # … and the newest of a parent that bears the name a held statement was
    # filed under, however old: that statement does not answer for its row
    # (`_passed_on`, findings item 469)
    entries += [f for f in filers if f["cik"] in heirs - known and f["file_date"] <= table_day and f not in entries]
    as_filed = {sec_writer.statement_accession(e["source_url"]) for e in held if _as_its_holder_read_it(e, cik)}
    entries += [f for f in filers if f["accession"] in as_filed and f not in entries]
    if not entries:
        return out
    exits: list[tuple[str, str]] = []
    filings = sec_13dg.fetch_ownership_filings(name, cik, limit=max(20, len(entries)),
                                                entries=[{**f, "own_line": f["accession"] in as_filed} for f in entries],
                                                exit_days=exits, beside=beside, left_before=left_before)
    filings = _older_statements_to_write(filings, by_cover, [r["names"] for r in open_rows])
    _write_ownership_filings(owned_id, name, filings, source_id, [])
    out["written"] = len(filings)
    out["exited"] = recent_exits(exits, table_day)
    for f in filings:
        log.info("SEC: %r's %s of %s on %s written — filed before its %s of %s",
                 f.get("investor_name"), f.get("filing_type"), f.get("file_date"), owned_id,
                 filing["form"], filing["date"])
    return out


#: older Schedule 13Ds of one issuer read for their covers, at most: the index
#: lists every filer the issuer ever had, and a cover is one or two requests
OLDER_13D_MAX = 10


def _statement_names(f: dict) -> list[str]:
    """Every reporting person of a statement as read: the filer, the members
    of its group, the co-filers of a joint 13G."""
    names = [f.get("investor_name")]
    for key in ("group_members", "co_filers"):
        names += [m.get("name") if isinstance(m, dict) else m for m in f.get(key) or []]
    return [n for n in dict.fromkeys(names) if n]


def _names_the_holder(cover: list[str], row: list[str]) -> bool:
    """Whether a statement's cover names the holder of a table row — closer
    than `covers_row`, for a statement that is WRITTEN because it does
    (findings item 395): a person's row by the person's own name, never by a
    surname alone. "Kevin T. Keane 2016 GRAT", a trust of ten years ago,
    answered Robert S. Keane's row at Astronics and stood there as a holder of
    16 % of the Class B stock.

    More than the surname in common ("William H. Miller III Living Trust", "P.
    Austin Singleton" ~ "Philip Austin Singleton, Jr"), or the same person by a
    nickname ("Jeff T. Green" ~ "Jeffrey T. Green"). A company's row as
    `covers_row` has it — and one that only looks like a person's name, "KKR
    Stockholder", meets its holder in its first word."""
    from app.scraper.mapper import is_person_name
    from app.scraper.sec_roster import match_owner
    for name in row:
        if not is_person_name(name):
            if covers_row(cover, [name]):
                return True
            continue
        surname = _name_words(name)[-1:]
        for a in cover:
            if _same_lead(a, name) and (set(_name_words(name)) & set(_name_words(a)) - set(surname)
                                        or match_owner(name, [{"name": a}])):
                return True
    return False


def _older_statements_to_write(filings: list[dict], by_cover: set, open_rows: list[list[str]]) -> list[dict]:
    """Of the statements `write_older_statements` read, those to write. One
    read for its cover (``by_cover``, the filers' CIKs — an older Schedule
    13D EDGAR's index lists under a name the table does not bear) is written
    only when one of its reporting persons is the holder of a row no statement
    covers (``open_rows``, each row's names; `_names_the_holder`) — and no newer
    statement of the call covers that row already: Ray Dolby's 13D/A of 2013
    answers Dolby's family rows too, which Dagmar Dolby's of 2026 speaks for
    now (findings item 296)."""
    left = list(open_rows)
    kept: list[dict] = []
    for f in sorted(filings, key=lambda f: str(f.get("file_date") or ""), reverse=True):
        names = _statement_names(f)
        mine = [r for r in left if _names_the_holder(names, r)]
        if f.get("investor_cik") in by_cover and not mine:
            log.info("SEC: %r's %s of %s names no holder of a table row still uncovered — not written",
                     f.get("investor_name"), f.get("filing_type"), f.get("file_date"))
            continue
        left = [r for r in left if not any(r is m for m in mine)]
        kept.append(f)
    return [f for f in filings if any(f is k for k in kept)]


#: the registration of a company's shares, for an exchange or as the successor of another number
_SHARES_REGISTERED = re.compile(r"^(8-A|8-K|10-|20FR|40FR)12[BG]")


def _reports_itself(submissions: dict) -> bool:
    """Whether the company reports to the SEC under this number: a periodic report,
    or, in its first weeks, the registration of its shares. A number that has
    neither is an old one of the company or its manager's, and who states a holding
    of it has put down the wrong number: Vanguard's 13G of April 2026 on Liberty
    Media stands under 0000869614, a number of the early nineties."""
    from app.scraper.sec_class_end import _PERIODIC
    forms = ((submissions.get("filings") or {}).get("recent") or {}).get("form") or []
    return any(_PERIODIC.match(f) or _SHARES_REGISTERED.match(f) for f in forms)


def _goes_on_without_a_table(cik: str, submissions: dict | None) -> bool:
    """Whether a company whose ownership table in force was not found
    (`_last_table`) has holders who report on it today: EDGAR's record was read,
    the company reports itself and is no registered fund, and it has not left
    (`left_on`)."""
    from app.scraper.sec_class_end import left_on
    today = date.fromisoformat(sec_writer.today())
    return bool(submissions) and _reports_itself(submissions) and not is_registered_fund(submissions) and not left_on(cik, submissions, today)


def write_statements_in_force(owned_id: str, name: str, cik: str, source_id: str) -> dict:
    """Read and write the Schedule 13D/G statements that speak for today about a
    company without an ownership table (findings item 492; the user, 2027-01-02).

    The table pass looks for the statements around a table: those filed since,
    and the newest older one of each holder it names. A foreign company states
    its holders in its 20-F, a partnership in its 10-K, and a young one has
    stated none yet, so for 195 companies of the graph nothing was read, and 178
    of them showed one holder or none: the one that had been scraped for itself.
    What the holders filed is at EDGAR all the same. In force is a statement
    within its form's window (`maintenance.restated`): a 13D and a 13G filed
    since 2024 for five years, an older 13G for fifteen months.

    One request to the index of the company's filers (`_statement_filers`), and
    nothing more where the graph has what they filed. Else all that are in force
    are read in ONE call, those the graph has among them, as the company's own
    scrape would: their counts are divided by one total (findings item 248), and
    the parties of a joint report are not taken for holders of their own (item
    93). A statement of a group's party from before the group's is not read
    (`_parties_held`).

    The statement the graph has is read beside a newer one of its filer: an exit
    ends what is read in the same call, and here no table asks who is left.

    Returns {"written", "lost"}: how many statements the graph did not have, and
    whether the index did not answer."""
    from app.scraper import sec_13dg, sec_client
    from app.scraper.maintenance import restated
    from app.scraper.ownership_filings import _write_ownership_filings
    accession = sec_writer.statement_accession
    filers = _statement_filers(cik)
    if filers is None:
        return {"written": 0, "lost": True}
    held = _statements_held(owned_id, "")                    # also what has ended: the graph knows it
    known = {accession(e["source_url"]) for e in held}
    said = _last_word([*((e.get("ocik"), e.get("source_date")) for e in held),
                       *((p["cik"], p["day"]) for p in _parties_held(held, ""))])
    in_force = [f for f in filers if restated(sec_client._short_form(f["form_type"]), f["file_date"], sec_writer.today())]
    new = [f for f in in_force if f["accession"] not in known and f["file_date"] > said.get(f["cik"], "")]
    as_filed = {accession(e["source_url"]) for e in held if _as_its_holder_read_it(e, cik)}
    again = [f for f in in_force if f["accession"] in known]
    if not new and not any(f["accession"] in as_filed for f in again):
        return {"written": 0, "lost": False}
    still_open = {accession(e["source_url"]) for e in held if not e["until"]}
    followed = [b for f in new for b in f["before"] if b["accession"] in still_open]
    entries = sorted({f["accession"]: f for f in [*new, *again, *followed]}.values(),
                     key=lambda f: f["file_date"], reverse=True)
    filings = sec_13dg.fetch_ownership_filings(name, cik, limit=max(20, len(entries)),
                                                entries=[{**f, "own_line": f["accession"] in as_filed} for f in entries])
    ended = sec_writer.ends_by_rule(owned_id)
    _write_ownership_filings(owned_id, name, filings, source_id, [])
    sec_writer.settle_ends(owned_id, ended, ())              # nothing a rule goes by was looked at
    return {"written": len({accession(e["source_url"]) for e in _statements_held(owned_id, "")} - known), "lost": False}


def write_table_holders(owned_id: str, filing: dict, table: dict, source_id: str,
                        submissions: dict | None = None, exited: list[str] | None = None,
                        unasked: bool = False, holders: dict[str, str] | None = None) -> dict:
    """Write the issuer's 5 % holders its own ownership table states and no
    Schedule 13D/G covers (findings item 86): an SEC OWNS edge per holder —
    `filing_type` the table's form (`TABLE_FORMS`), `read_from` table, the
    largest stated class percent as the stake with its class, a voting-power
    column as the voting power, the table's record date as "held since at
    least" (`since_basis` first_reported) and as the event date.

    Not written: a registered fund's table (`is_registered_fund`); a row under
    TABLE_HOLDER_MIN_PCT; a block several rows share (`proxy_statement._shared_blocks`); a
    holder no strict lookup finds (`_table_holder_node`) — a group row ("Entities
    affiliated with X") only as the company X, never as the person; a pair a
    13D/G statement holds, open OR closed (Berkshire's 13G/A on Pool closed
    2026-03-31; the table, as of an earlier record date, would reopen it); a
    holder whose name, or its statement's reporting persons, the issuer's
    13D/G holders bear ("Warren E. Buffett" is Berkshire's). A statement that
    speaks for today no more covers no row of a newer table (`_overtaken`, findings
    item 481): the row is written onto the same holding, counted ``overtaken``,
    and the statement stays behind it as its claim. Over a Form 4
    count the table wins — beneficial, not of record (user, 2026-11-10); the
    Form 4 reader then yields to it (`stated_by_13dg`).

    A statement does not cover the row of the parent its filer's name passed
    on to (`_passed_on`, findings item 469): "BlackRock, Inc." in a proxy of
    2026 is the BlackRock of today, and the old one's 13G of January 2024, filed
    under that name, stood for it at 91 companies with the figure of then —
    14.6 % of Bancorp where the table says 18.7. The row is written for the
    parent, whose node the link names, and the old statement ends with it
    (`sec_writer.close_reported_by_parent`); counted ``taken_over``.

    A holder that left is not written either (``exited``, findings items 116
    and 159): the reporting persons of the statements that report no position
    — filed since the table, as the whole-graph pass reads them for a company
    nobody scraped (`write_statements_since`), or the holder's newest one
    filed before it (`write_older_statements`; the issuer's own scrape gives
    those it read): the table then quotes an older statement. MiniMed's proxy of 2026-08-21
    names Medtronic with 89.86 %; the split-off closed on 2026-10-15 and
    Medtronic's 13G/A of 2026-10-16 states 0 % — a statement no scrape had
    read, so the table's row was written beside FMR's 13.5 % and Capital
    Ventures' 7.8 %, 111 % together. Matched by the whole name
    (`_same_holder`).

    ``unasked``: the index of the issuer's 13D/G filers did not answer
    (`write_older_statements`), so a holder no statement in the graph covers
    may still have one — counted ``lost`` and not written.

    A holder whose name search EDGAR did not answer is counted apart
    (``lost``, findings item 155): "no registrant of that name" is an answer,
    a read timeout is not, and the caller reads the table again.

    ``holders``: filled with table row → the owner it is in the graph (written
    here, or the holder of the statement that covers it, by its node or its
    whole name — `_same_holder`, not the generous `named_in_table`: this map
    decides whose stake a sum leaves out, `mark_counted_in`).

    Returns {"written", "taken_over", "overtaken", "covered", "unresolved", "lost", "shared", "exited",
    "other_security", "fund"}."""
    from app.scraper import sec_client
    from app.share_class import class_letter
    from app.scraper.edge_schema import READ_TABLE
    from app.scraper.graph_writer import _upsert_entity_by_name
    from app.scraper.mapper import derive_ownership_type
    from app.scraper.proxy_statement import _shared_blocks
    out = {"written": 0, "taken_over": 0, "overtaken": 0, "covered": 0, "unresolved": 0, "lost": 0, "shared": 0,
           "exited": 0, "other_security": 0, "fund": False}
    holders = {} if holders is None else holders
    if is_registered_fund(submissions):
        out["fund"] = True
        return out
    rows = [r for r in table.get("rows") or [] if (r.get("stake_pct") or 0) >= TABLE_HOLDER_MIN_PCT]
    if not rows:
        return out
    shared = _shared_blocks(rows)
    as_of = table.get("as_of")
    # The statements that speak for a holder as of the table: the open ones,
    # and those that ended on or after its date — Berkshire's 13G/A on Pool
    # closed 2026-03-31, after the table's 2026-03-26 filing. One that ended
    # before it says nothing about the table's holders.
    table_day = str(filing["date"])[:10]
    day = min(table_day, as_of or table_day)
    statements = _statements_held(owned_id, day)
    stated_owners = {e["owner"] for e in statements}
    names_of = _names_held(statements)
    parties = _parties_held(statements, day)
    party_names = [n for p in parties for n in p["names"].all]
    people = {e["owner"] for e in statements if e.get("olabel") == "Person"}
    heirs = _passed_on(statements, table_day)
    persons: dict[str, list[str]] | None = None   # by holder; read once, only when needed
    there_were: list[float] | None = None         # the issuer's shares, for a row that names no class: the same
    past = _overtaken_by(filing, rows, statements, day)
    # … and those whose row has stood in its place since a table before this one, or an earlier reading
    rows_held = _rows_held(owned_id)
    behind = [e for e in rows_held if e["source_date"]]
    older = {**_names_held(behind), **names_of}
    people |= {e["owner"] for e in behind if e.get("olabel") == "Person"}
    inside = _inside_another(rows, parties, {e["owner"] for e in statements if e.get("kind") == JOINT_FILING})

    def speaks_for(owner_id: str, row: str) -> bool:
        """The row is the issuer's own, or its holder's statement stands for it."""
        stated = owner_id in stated_owners and owner_id not in past[row]
        if owner_id != owned_id and stated:
            out["covered"] += 1
            holders[row] = owner_id
        return owner_id == owned_id or stated

    for r in rows:
        # the row of a parent, and the holders whose old statement bears its
        # name: they do not speak for it
        heir, left = _heir_named(r["names"], heirs)
        speak = {o: names.all for o, names in names_of.items() if o not in left}
        if r["name"] in shared:
            out["shared"] += 1
            # not written — but a row whose holder has a statement of its own is
            # still that holder's row, so the voting power the table states for
            # it reaches the holding (findings item 199: Thomas Bradbury's 88 %
            # of Smith Douglas Homes beside Founder Fund's row, David Duffield's
            # 69 % of Workday beside Aneel Bhusri's)
            _pin_to_statement(r, speak, holders, people, party_names)
            continue
        # … nor do those whose statement is older than the table and speaks for
        # today no more
        now = {o: names for o, names in speak.items() if o not in past[r["name"]]}
        if _answered(r, [*(names_of[o] for o in now), *(p["names"] for p in parties if p["group"] not in past[r["name"]])]):
            out["covered"] += 1
            _pin_to_statement(r, now, holders, people, party_names)
            continue
        if r["name"] in inside:
            out["shared"] += 1
            continue
        before = _the_one_of_before(r, (past[r["name"]] | {e["owner"] for e in behind}) - left, older, people, parties)
        with sec_client.collect_lost_requests() as lost:
            node = _TableHolder(heir, "Entity") if heir else before or next(
                (n for n in (_table_holder_node(x, source_id, r.get("group"), owned_id) for x in r["names"]) if n), None)
        if node is None and lost:
            # Wu-Wallace Family Trust on Figma, SailingStone on Compass Minerals
            # (rebuild 2026-11-24): the name search timed out, the holder was
            # counted "unresolved" like a name EDGAR does not know, and nothing
            # said that one of the table's holders had not been looked up
            out["lost"] += 1
            log.warning("SEC: %r (%s %% of %s) in %s's table — not looked up, the name search was lost to the "
                        "network; not written", r["name"], r["stake_pct"], owned_id, filing["form"])
            continue
        if node is None:
            out["unresolved"] += 1
            log.info("SEC: %r (%s %% of %s) in %s's table — no node of exactly that name, not written",
                     r["name"], r["stake_pct"], owned_id, filing["form"])
            continue
        if node.id and speaks_for(node.id, r["name"]):
            continue
        if persons is None:
            # the open statements' cover pages only: one request each, and a
            # closed statement's holder is matched by its node and names above
            persons = {}
            for e in statements:
                if not e.get("until"):
                    persons.setdefault(e["owner"], []).extend(statement_persons(e.get("source_url")))
        if covers_row([p for o, named in persons.items() if o not in left | past[r["name"]] for p in named], r["names"]):
            out["covered"] += 1
            continue
        if r.get("count") and not class_letter(r.get("share_class")):
            if there_were is None:
                with sec_client.collect_lost_requests() as lost:
                    counted = _shares_there_were((submissions or {}).get("cik"), day)
                if lost:
                    out["lost"] += 1
                    log.warning("SEC: %r (%s %% of %s) in %s's table — the share count was lost to the network; not written",
                                r["name"], r["stake_pct"], owned_id, filing["form"])
                    continue
                there_were = counted
            if not _is_part_of(r, there_were):
                out["other_security"] += 1
                log.info("SEC: %r in %s's %s of %s: %s are no %s %% of its shares — of another security, not written",
                         r["name"], owned_id, filing["form"], filing["date"], f"{r['count']:,.0f}", r["stake_pct"])
                continue
        if any(_same_holder(x, n) for x in exited or [] for n in r["names"]):
            out["exited"] += 1
            log.info("SEC: %r (%s %% of %s in its %s of %s) reported no position since — not written",
                     r["name"], r["stake_pct"], owned_id, filing["form"], filing["date"])
            continue
        if unasked:
            # nobody could say whether this holder has a statement of its own
            # (the index of the issuer's 13D/G filers did not answer): not
            # "in no 13D/G" — the caller reads the table again (items 155, 157)
            out["lost"] += 1
            log.warning("SEC: %r (%s %% of %s) in %s's table — not written, the index of the issuer's "
                        "13D/G filers was lost to the network", r["name"], r["stake_pct"], owned_id, filing["form"])
            continue
        # a registrant the graph does not hold: a company of its own from here on,
        # or a node that bears its name otherwise
        owner_id = node.id or _upsert_entity_by_name(node.name, cik=node.cik, source_id=source_id)
        if not node.id and speaks_for(owner_id, r["name"]):
            continue
        sec_writer._upsert_owns_sec(
            owner_id, owned_id, source_id, owner_label=node.label,
            ownership_type=derive_ownership_type(r["stake_pct"]),
            file_date=str(filing["date"])[:10], stake_percent=r["stake_pct"],
            voting_power_pct=r.get("voting_power_pct"), share_class=r.get("share_class"),
            source_url=filing["url"], filing_type=filing["form"], read_from=READ_TABLE,
            read_by_model=r.get("read_by_model"), filing_dates_the_stake=False, event_date=as_of,
            since_date=as_of, since_basis="first_reported" if as_of else None)
        out["written"] += 1
        out["taken_over"] += bool(heir)
        if (owner_id in stated_owners or before is not None) and owner_id not in {e["owner"] for e in rows_held}:
            out["overtaken"] += 1
            _keep_the_step(owner_id, owned_id, rows)
        holders[r["name"]] = owner_id
        log.info("SEC: %r holds %s %% of %s (%s, its %s of %s)", r["name"], r["stake_pct"], owned_id,
                 r.get("share_class") or "the class", filing["form"], filing["date"])
    return out


def _shares_there_were(cik: str | None, day: str) -> list[float]:
    """How many shares the issuer counted last before ``day`` and first after it: a
    split lies between the two sometimes, and a table is set in the new shares
    (Booking's of April 2026: one became 25). [] where it states none."""
    from app.scraper import sec_client, sec_shares
    counts = sec_shares.SharesOverTime(sec_client._cik10(cik)) if cik else None
    return [d.total for d in (counts.at(day), counts.first_from(day)) if d is not None] if counts else []


def _is_part_of(row: dict, there_were: list[float]) -> bool:
    """Whether the percentage of a row can be one of the issuer's shares. The row
    states how many they are, and so of how many: no more than about the issuer's
    own total. AllianceBernstein Holding L.P., 92 million units on the exchange,
    prints who holds the units of the partnership it has a third of: Equitable with
    202,370,757, "68.3 %". The smallest number of the row decides, for the larger
    ones may be of another class."""
    from app.scraper import company_share
    return not there_were or row["count"] / row["stake_pct"] * 100 <= company_share.DRIFT * max(there_were)


def _keep_the_step(owner_id: str, owned_id: str, rows: list[dict]) -> None:
    """One of the table's ``rows`` stands where a 13D/G of the holder's did: the step
    from one to the other goes into the stake's history (`stake_history.takes_over`).
    A party of a filing group reported with it, and has no percentage of before."""
    from app.share_class import class_letter
    from app.stake_history import takes_over
    mine = claims_for(from_id=owner_id, to_id=owned_id, kind=KIND_OWNS)
    statement = next((c for c in mine if sec_writer.is_beneficial_ownership_filing(c.get("filing_type"))), None)
    row = next((c for c in mine if sec_writer.is_table_filing(c.get("filing_type"))), None)
    if statement and row:
        takes_over(statement, row, _another_class(statement.get("share_class"), row.get("share_class"),
                                                  {class_letter(r.get("share_class")) for r in rows}))


def _overtaken_by(filing: dict, rows: list[dict], statements: list[dict], day: str) -> dict[str, set[str]]:
    """Per row of the issuer's table: the holders among ``statements`` whose 13D/G
    does not speak beside it (`_overtaken`). Nobody where the table itself is too
    old to speak for today, that of a company that is gone (`_last_table`)."""
    from app.scraper.maintenance import restated
    from app.share_class import class_letter
    if not restated(filing["form"], filing["date"], sec_writer.today()):
        return {r["name"]: set() for r in rows}
    classes = {class_letter(r.get("share_class")) for r in rows}
    return {r["name"]: {e["owner"] for e in statements if _overtaken(e, r, day, classes)} for r in rows}


def _inside_another(rows: list[dict], parties: list[dict], joint: set[str]) -> set[str]:
    """The rows whose shares another row has as well: of those that name parties
    to one joint report (``joint``, the filing groups of such reports), all but
    the largest of a class. They signed together because the shares are the same
    ones, and the table prints each with its own number: George M. Marcus 39.4 %
    of Marcus & Millichap, and the company that holds most of them for Marcus
    37.1. It matters where the table has overtaken the report: else the report
    answers for them all."""
    inside: set[str] = set()
    for group in sorted(joint):
        signers = [p for p in parties if p["group"] == group]
        mine = [r for r in rows if _answered(r, [p["names"] for p in signers])]
        for share_class in {r.get("share_class") for r in mine}:
            same = [r for r in mine if r.get("share_class") == share_class]
            whole = max(same, key=lambda r: (r["stake_pct"], _the_one_of_before(r, {group}, {}, set(), signers) is not None,
                                             not r.get("group")))
            inside |= {r["name"] for r in same if r is not whole}
    return inside


def _the_one_of_before(row: dict, past: set[str], names_of: dict, people: set[str], parties: list[dict]) -> _TableHolder | None:
    """The holder whose older statement answered for the row until now, or the party
    to an older filing group it names, where it is one of them (`_pin_to_statement`)."""
    held = {o: (names_of[o].all, "Person" if o in people else "Entity") for o in past if o in names_of and names_of[o].all}
    held |= {p["id"]: (p["names"].all, p["label"]) for p in parties if p["group"] in past}
    found: dict[str, str] = {}
    _pin_to_statement(row, {o: names for o, (names, _) in held.items()}, found, {o for o, (_, label) in held.items() if label == "Person"})
    one = found.get(row["name"])
    return _TableHolder(one, held[one][1]) if one else None


def _pin_to_statement(row: dict, names_of: dict[str, list[str]], holders: dict[str, str],
                      people: set[str] | frozenset = frozenset(), parties: list[str] | tuple = ()) -> None:
    """Put a table row on the ONE statement holder whose name it is
    (`_same_holder`, strictly) into ``holders`` — the map the voting power
    (`write_table_voting_power`) and the footnote marks (`mark_counted_in`)
    read. Two holders of that name, or none: the row stays unpinned.

    Where the strict match finds nobody, a person's row goes to the one holder
    it stands for under another spelling (findings item 215): a proxy table
    writes "Jeff T. Green", "Chris Comparato", "Dr. Timothy Crain"; their
    statements "Jeffrey T. Green", "Christopher P. Comparato", "Timothy Price
    Crain, II" — Jeff T. Green's 50.2 % of The Trade Desk's votes never reached
    the holding. By the matcher the proxy's seats already use
    (`sec_roster.match_owner`: the surname and the first name or its nickname,
    degrees and a title tail left out, father and son told apart where both
    are there) — not a second one (findings item 220). Among ``people`` only,
    the holders that are persons: Berkshire Hathaway bears the alias "Warren
    Buffett", and "Warren E. Buffett"'s row is not the company's.

    ``parties``: the names of the parties to the filing groups held
    (`_parties_held`). A row that bears exactly one of them is that party's:
    Lewis R. Holding II is party to his family's 13D on First Citizens, and
    his 3.64 % of the votes went to Lewis R. Holding, who last filed in 2007
    (findings item 395)."""
    same = [o for o, names in names_of.items() if any(_same_holder(a, n) for a in names for n in row["names"])]
    if not same and any(_same_holder(a, n) for a in parties for n in row["names"]):
        return
    if not same and people:
        from app.scraper.sec_roster import match_owner
        # a holder under any of its names — each asked on its own, or two
        # spellings of one holder would read as two owners
        same = [o for o, names in names_of.items() if o in people
                and any(match_owner(n, [{"name": a}]) for a in names for n in row["names"])]
        if len(same) > 1:
            # several people answer (a father and his son, two of one first
            # name): the matcher's own tie-breaks, over their names side by side
            owners = [{"name": names_of[o][0], "id": o} for o in same if names_of[o]]
            picked = {m["id"] for n in row["names"] for m in [match_owner(n, owners)] if m}
            same = list(picked) if len(picked) == 1 else same
    if len(same) == 1:
        holders[row["name"]] = same[0]
