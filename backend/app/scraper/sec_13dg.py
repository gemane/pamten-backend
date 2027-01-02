"""
SEC EDGAR — an issuer's 13D/G statements: who owns it.

The issuer's statement feed, each statement read (structured XML where the
filing has it, the cover page otherwise), the stake's start, and the restating
of older statements against the newest denominator.

Source, rate limits and licence: see `sec_edgar`.
"""

import copy
import heapq
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
import xml.etree.ElementTree as ET

import httpx
from app import co_filers, former_names, share_deals
from app.share_class import _class_key, class_letter, names_a_class
from app.stake_figures import class_total, held_percent, pct_of
from app.scraper.edge_schema import PASSED_TO_ESTATE, READ_FIELD, READ_FORM
from app.scraper.mapper import derive_ownership_type, has_entity_suffix, is_person_name, normalize_cik
from app.scraper.names import without_titles
from app.scraper import security_kind, sec_13d_group, sec_13dg_text, sec_13dg_xml, sec_client, sec_filer, sec_last_report, sec_lookup, sec_names, sec_shares

log = logging.getLogger(__name__)


# ── Ownership filings (SC 13D / SC 13G) ──────────────────────────────────────

OWNERSHIP_FEED_PAGE      = 100   # entries per browse-edgar page
OWNERSHIP_FEED_MAX_PAGES = 10    # pages read of one 13D/G list, at most
# Filings opened for one issuer's 13D/G list, at most — the most one page could
# ever cost before paging. Paging widens the window; this keeps the bill (item 49).
OWNERSHIP_MAX_OPENED     = 100
_ATOM = {"a": "http://www.w3.org/2005/Atom"}


def _feed_page(page: int, **whom: str) -> list[dict]:
    """One page of EDGAR's browse feed, newest first: the SC filings a company is
    the subject OR the filer of (``CIK``), or those about the subject that bears
    one SEC file number (``filenum``) — [{index_url, form_type, file_date,
    accession, number}], one row per entry, so that a full page counts as one.
    A page that could not be read is empty, which ends the list; a request that
    failed loses the section."""
    asked = ", ".join(f"{k}={v}" for k, v in whom.items())
    try:
        atom_text = sec_client._get_text(sec_client.BROWSE_URL, {
            "action": "getcompany",
            **whom,
            # "SC", not "SC 13": EDGAR matches this as a PREFIX, and the
            # December-2024 modernization renamed the forms from "SC 13G" to
            # "SCHEDULE 13G". The two sets are disjoint, so "SC 13" quietly
            # stopped returning anything filed after early 2024 — on Apple, the
            # newest hit was 2024-02-14 while the company had filings from 2026.
            # "SC" spans both; the SC TO-*/SC 14* noise it also matches is
            # dropped by `_of_13dg`, before any request is spent on it.
            "type":   "SC",
            "dateb":  "",
            "owner":  "include",
            "start":  str(page * OWNERSHIP_FEED_PAGE),
            "count":  sec_client.browse_count(OWNERSHIP_FEED_PAGE),
            "output": "atom",
        })
    except httpx.HTTPError as exc:
        log.error("SEC EDGAR: browse request failed for %s (page %d): %s", asked, page + 1, exc)
        sec_client._section_failed(sec_client.SECTION_OWNERS, exc)
        return []

    try:
        entries = ET.fromstring(atom_text).findall("a:entry", _ATOM)
    except ET.ParseError as exc:
        log.error("SEC EDGAR: Atom feed parse error: %s", exc)
        return []

    def said(entry, tag: str) -> str:
        return (entry.findtext(f"a:content/a:{tag}", default="", namespaces=_ATOM) or "").strip()

    def form_of(entry) -> str:
        category = entry.find("a:category", _ATOM)
        return (category.get("term") or "").strip() if category is not None else ""

    return [{"index_url": said(e, "filing-href"), "form_type": form_of(e), "file_date": said(e, "filing-date"),
             "accession": said(e, "accession-number"),      # builds the structured-XML URL
             "number": said(e, "file-number")} for e in entries]


def _of_13dg(rows: list[dict]) -> list[dict]:
    """The entries of a feed page that are SC 13s with a filing to open."""
    return [r for r in rows if "13" in r["form_type"] and r["index_url"]]


def _entries_by_number(number: str):
    """The SC 13D/G filings about the company that bears an SEC file number, newest
    first: EDGAR lists them apart from what the company files about others. A
    generator, page by page like `_ownership_feed_entries`."""
    for page in range(OWNERSHIP_FEED_MAX_PAGES):
        rows = _feed_page(page, filenum=number)
        yield from _of_13dg(rows)
        if len(rows) < OWNERSHIP_FEED_PAGE:
            return


def _numbers_on_record(cik: str) -> tuple[set[str], bool]:
    """The SEC file numbers under which a company's own record lists statements
    about it, and whether the record is all there is: a filer of more than a
    thousand filings has older pages beside it."""
    try:
        record = sec_client._submissions(cik)
    except httpx.HTTPError as exc:
        log.warning("SEC EDGAR: the record of CIK=%s did not answer (%s) — its file number is not known from it", cik, exc)
        return set(), False
    return {s["number"] for s in sec_client.statements_about(record)}, not (record.get("filings") or {}).get("files")


def _ownership_feed_entries(company_cik: str):
    """The SC 13D/G filings ABOUT a company, newest first, from EDGAR's browse feed:
    {index_url, form_type, file_date, accession, number}.

    The feed lists the filings where the company is the subject OR the filer, and
    a page holds 100. A bank or an asset manager files SC 13s itself, and they
    crowd its holders out. Bank of America's first page was 98 of its own to 2
    about it and reached back nine months: three more of its own on 2026-11-03
    pushed Vanguard Group's 13G/A of 2026-01-30 to position 101, and the closed
    holding vanished between two rebuilds (findings item 49). Of BlackRock's
    newest thousand none is about BlackRock, so ten pages named nobody who holds
    it (findings item 485).

    Which entry is about the company the SEC's file number says
    (`sec_client.statements_about`); one without a number is passed over
    unopened. And EDGAR lists what was filed under a number too: a full page
    with more of the company's own than about it ends the reading by CIK, and
    the rest comes by its number (`_entries_by_number`), which the page shows or
    its record; a complete record without one says that nobody ever reported on
    it. The other companies' lists are read by CIK to the end: one in twelve has
    borne two numbers, and the older one is mostly known from there alone.

    A generator, so a page is fetched only when the caller still needs more, up
    to OWNERSHIP_FEED_MAX_PAGES a list. A page that fails loses the section (the
    list is incomplete) but keeps what was read.
    """
    numbers: set[str] = set()
    given: set[str] = set()
    record_asked = False
    for page in range(OWNERSHIP_FEED_MAX_PAGES):
        rows = _feed_page(page, CIK=company_cik)
        about = [r for r in rows if r["number"]]
        numbers |= {r["number"] for r in about}
        for row in _of_13dg(about):
            given.add(row["accession"])
            yield row
        if len(rows) < OWNERSHIP_FEED_PAGE:
            return          # the last page: the feed has nothing older
        if 2 * len(about) >= len(rows):
            continue
        if not record_asked:
            record_asked = True
            on_record, complete = _numbers_on_record(company_cik)
            numbers |= on_record
            if complete and not numbers:
                return
        if numbers:
            break
    if not numbers:
        log.info("SEC EDGAR: no statement about CIK=%s among the %d newest of its 13D/G list nor in its record — its "
                 "file number is not known, the list is cut", company_cik, OWNERSHIP_FEED_MAX_PAGES * OWNERSHIP_FEED_PAGE)
    for row in heapq.merge(*map(_entries_by_number, sorted(numbers)), key=lambda r: r["file_date"], reverse=True):
        if row["accession"] not in given:
            yield row


@dataclass
class _Statement:
    """What one 13D/G statement says, as far as it was read. Every field starts
    empty: a cover whose document could not be fetched stays as it is, and the
    loop tells "nothing read" from "nothing held"."""
    pct: float | None = None
    voting: float | None = None
    reported: float | None = None  # row 13 as the filer stated it, before the split
    #: the percent is stated as a ceiling — "Less than 5%" (findings item 291)
    upper_bound: bool = False
    is_individual: bool | None = None
    share_class: str | None = None
    shares: int | None = None
    shares_total: int | None = None
    #: the percent counts the filer's own convertible holdings in count and total
    own_conversion: bool = False
    #: the explanation speaks of shares still to be issued (warrants, notes, a blocker)
    unissued: bool = False
    #: of the count, the shares still to be issued — where a checked reading of the
    #: explanation says so and no cap limits the percent (findings item 253)
    unissued_count: int | None = None
    #: of the count, the shares the holder HOLDS — issued shares, without those
    #: still to be issued; where a checked reading says so, capped or not (item 253, option B)
    held_count: int | None = None
    #: the same two of what the parties hold `together`: whether that may count shares
    #: still to be issued, and how many of them are issued (item 491)
    group_unissued: bool = False
    group_held: int | None = None
    #: the statement writes the total its percent is of (not worked back from count and percent)
    total_stated: bool = False
    voting_shares: int | None = None
    #: what the parties of a joint 13D hold together (`sec_13d_group`, findings item 376)
    together: sec_13d_group.Together | None = None
    event_date: str | None = None
    final: str | bool | None = None  # the filer's last report (Item 5), findings item 35
    group_members: list[dict] = field(default_factory=list)
    #: the other reporting persons of a joint 13G, for the holding itself
    #: (`app.co_filers`, findings item 241) — empty where they form a group
    co_filers: list[dict] = field(default_factory=list)
    # How the numbers below were read: a structured schedule's named XML
    # fields, or an older cover page's numbered rows found in its text
    # (`form`: the labels are the SEC's, only the figure is read). The two
    # paths could not be told apart afterwards (both cite the index page),
    # and the text path is where every misread 13D/G came from.
    read_from: str | None = None
    cover_cusip: str | None = None  # the issuer's CUSIP as the cover states it
    names: list[str] = field(default_factory=list)  # every reporting person of this statement
    signatures: list[str] = field(default_factory=list)  # who signed a structured schedule
    passive: bool = False  # co-filers who report the same shares (no bloc)
    voting_pact: bool = False  # co-filers who vote each other's shares (item 103)
    #: the filing days of the statements a 13D amendment says it continues (item 335)
    continues: list[str] = field(default_factory=list)
    #: … and its number among the schedule's amendments (item 383)
    amendment_no: int | None = None

    def parties_hold(self) -> bool:
        """Whether some party of a joint 13D reports a position, whoever files."""
        return bool(self.together and self.together.percent)

    def holds(self) -> bool:
        """Whether the statement reports a position: the filer's own, the bloc
        it votes in, or that of another party of its group (findings item 376).

        The last only where the group's members are known and it is written as
        a group. Where the header lists none the statement is written as the
        filer's alone, and the filer's row decides: 0 is its exit, whatever
        the others hold. GAMCO Investors stood at 0.0 % of Innovex for the
        4.34 % of its affiliates (findings item 401)."""
        return bool(self.pct or self.voting or (self.group_members and self.parties_hold()))


def _filer_of(raw: dict, company_cik: str) -> dict | None:
    """Who filed one statement of the feed: {investor_name, investor_cik,
    index_url, primary_url, xml, person}; None when the filing names nobody.
    A structured schedule is read here (its XML names the filer), an older one
    only as far as its index page."""
    xml = None
    if sec_13dg_xml._is_structured(raw["form_type"]) and raw.get("accession"):
        xml = sec_13dg_xml._fetch_13dg_xml(company_cik, raw["accession"])

    if xml:
        # The XML names the filer, so the index page is not needed at all —
        # one request instead of two — and `_filing_index_url` still gives a
        # readable link for provenance without fetching it.
        person = sec_13dg_xml._select_person(xml, xml.get("filer_cik"), sec_filer.names_since)
        if person is None:
            return None
        investor_name = person["name"]
        # `_select_person` gave the block the filer's CIK only where the
        # block IS the filer — never the filer's CIK on another party's name
        investor_cik = sec_client._cik_int(person["cik"]).zfill(10) if person.get("cik") else ""

        index_url = sec_client._filing_index_url(company_cik, raw["accession"])
        primary_url = None
    else:
        investor_name, investor_cik, primary_url = sec_13dg_text._fetch_filing_index(raw["index_url"])
        index_url = raw["index_url"]
        if not investor_name or not investor_cik:
            return None
    return {"investor_name": investor_name, "investor_cik": investor_cik, "index_url": index_url,
            "primary_url": primary_url, "xml": xml, "person": person if xml else None}


def _read_explanation(st: "_Statement", xml: dict, person: dict, inv: dict) -> None:
    """What the explanation of a held-back statement says its count is made
    of, as a model read it and `statement_explanations.check` let stand
    (findings item 253) — from the bucket; nobody is asked here. The case is
    kept there for the manual pass. Without a checked answer nothing changes:
    the statement stays as filed.

    It is about the count of who files. What the parties of a joint 13D hold
    together (`together`) has the same shares among it where it is of the same
    total (`_of_one_total`), and nobody has read about it where it is not."""
    from app.scraper import statement_explanations
    record = statement_explanations.keep(statement_explanations.case_of(xml, person, inv.get("accession")))
    verdict = statement_explanations.verdict_for(record, person.get("aggregate"), person.get("percent"))
    if not verdict:
        return
    theirs_too = _of_one_total(person, st.together)
    if theirs_too and verdict["kind"] in (statement_explanations.SPLIT, statement_explanations.CAPPED):
        st.group_held = st.together.shares - verdict["unissued"]
    if verdict["kind"] == statement_explanations.PLAIN and not st.own_conversion:
        # the words were not about this count (boilerplate, shares already issued)
        log.info("SEC EDGAR: %r's count holds no unissued share, by its explanation as read and checked",
                 inv.get("investor_name"))
        st.unissued = False
        st.group_unissued = not theirs_too
    elif verdict["kind"] in (statement_explanations.SPLIT, statement_explanations.CAPPED) \
            and st.shares == verdict["held"] + verdict["unissued"]:
        # what is held is a count like any other, also behind a cap: the cap
        # limits the percent, not the shares already issued to the holder
        st.held_count = verdict["held"]
        if verdict["kind"] == statement_explanations.SPLIT:
            st.unissued_count = verdict["unissued"]


def _of_one_total(line: dict, together: "sec_13d_group.Together | None") -> bool:
    """Whether the parties' count is a percentage of the same total as the
    filer's ``line``, as near as the two percentages are written. Each adds to the
    issued shares those still to be issued to him (Rule 13d-3(d)(1)), so who
    divides by the same total counts the same ones.

    QXO: 394,218,132 are 35.7 % and 395,600,215 are 35.9 %, both of some 1,103
    million, where 709 are issued: the 394 to come are in both, and the chairman
    holds the other 1,382,083. LENSAR: 1,100,592 are 9.3 % of 11.8 million, all
    issued, and 13,535,938 are 55.9 % of 24.2: preferred stock and warrants of a
    second fund (findings item 491)."""
    if not together or not together.shares or not together.percent or not line.get("aggregate") or not line.get("percent"):
        return False
    if together.owned not in (None, together.shares):
        return False                   # a bloc that votes shares of others
    one, other = (_total_range({"shares": count, "stake_percent": pct, "shares_outstanding": None})
                  for count, pct in ((line["aggregate"], line["percent"]), (together.shares, together.percent)))
    return together.shares >= line["aggregate"] and not _gap(one, other)


def read_count_makeup(st: "_Statement", xml: dict, person: dict, inv: dict) -> None:
    """What a structured statement says its count (`st.shares`) is made of:
    whether it counts shares still to be issued, and — where a checked reading
    of the explanation says so — how many of the count the holder holds.

    ONE reading for whoever reads the statement. The issuer's scrape and the
    holder's own read the same document, and each field read on one side only
    left the two writing different edges for it: the held shares were read
    here alone, so General Atlantic's holding of Korsana — written by General
    Atlantic's scrape — had none, and a holder scraped after its issuer took
    them off again (findings item 261). ``inv``: {accession, investor_name}."""
    # what the count is made of is not always said in the cover comment:
    # Item 4 and the exhibit note say it as often (findings item 256)
    explained = xml.get("explained_text") or xml.get("comment_text")
    st.own_conversion = sec_13dg_text.assumes_own_conversion(explained, person.get("aggregate"),
                                                             person.get("percent"))
    st.unissued = sec_13dg_text.counts_unissued_shares(explained)
    st.group_unissued = st.unissued or st.own_conversion
    if st.group_unissued:
        _read_explanation(st, xml, person, inv)


def read_makeup_on_paper(st: "_Statement", text: str, page: str, form_type: str | None,
                         aggregate: int | None, percent: float | None) -> None:
    """The same of a typed statement (``text``), whose filer's cover is ``page``:
    its words alone, for no model reads those. For both sides again: the holder's
    said nothing of it, and a holding would have lost the mark with the holder's
    own scrape (findings item 252)."""
    explained = sec_13dg_text.explained_on_paper(text, page, form_type)
    st.own_conversion = sec_13dg_text.assumes_own_conversion(explained, aggregate, percent)
    st.unissued = sec_13dg_text.counts_unissued_shares(explained)
    st.group_unissued = st.unissued or st.own_conversion


def makeup_fields(st: "_Statement") -> dict:
    """The fields of a holding that say what its count is made of, as both
    sides hand them to the writer (`read_count_makeup`)."""
    return {
        "own_conversion": st.own_conversion,
        "unissued_shares": st.unissued,
        # … either way the count may hold shares that are still to be issued
        "counts_unissued": st.own_conversion or st.unissued,
        "unissued_count": st.unissued_count,
        # the issued shares among the count, and what they are of the class
        # by the statement's own numbers (`held_percent`)
        "held_shares": st.held_count,
        "held_percent": held_percent(st.shares, st.pct, st.held_count),
    }


def _as_its_filer_has_it(st: "_Statement", line: dict) -> None:
    """Make of a joint 13D what its filer's own scrape writes of it (`sec_holdings`,
    findings item 98): the filer's ``line``, whose row 13 is its stake, and no group.
    Only what votes others' shares stays split into a stake and a bloc. Read as the
    issuer's side reads one, Naspers' 43.2 % of Skillsoft is a bloc's alone, for
    Naspers shares the power over them with its subsidiaries."""
    if not sec_13dg_xml._votes_others_shares(line):
        st.pct, st.voting, st.voting_shares = st.reported, None, None
    st.together, st.group_members = None, []


def _read_structured(inv: dict, company_name: str, company_cik: str, known_names: list[str]) -> "_Statement | None":
    """A structured schedule (the XML filed since December 2024) read from its
    named fields; None when it is about another issuer."""
    st = _Statement()
    xml, person = inv["xml"], inv["person"]
    # what a joint 13G holds may be another party's line than the filer's (item 385)
    line = sec_13d_group.line_of(xml, person)
    st.read_from = READ_FIELD
    if not sec_13dg_xml._xml_issuer_matches(xml, company_cik, known_names):
        log.info("SEC EDGAR: dropping filing by %r — its issuer is %r (CIK %s), not %r",
                 inv["investor_name"], xml.get("issuer_name"),
                 xml.get("issuer_cik"), company_name)
        return None
    st.reported = line.get("percent")
    st.cover_cusip = xml.get("issuer_cusip")
    st.pct, st.voting = sec_13dg_xml._stake_from_person(xml, line)
    st.share_class = xml.get("class_title")
    st.event_date = xml.get("event_date")
    st.final = xml.get("final_report")
    rows = {k: line[k] for k in
                     ("sole_voting", "shared_voting",
                      "sole_dispositive", "shared_dispositive")
                     if line.get(k) is not None}
    # alone or in a bloc decides what the shared rows are (see _shares_held)
    alone = not sec_13dg_text._co_filers_form_a_bloc(xml.get("schedule") or "13D",
                                               len(xml.get("persons") or []))
    st.names = [o["name"] for o in xml.get("persons") or [] if o.get("name")]
    st.signatures = list(xml.get("signatures") or [])
    st.passive = alone
    st.shares = sec_13dg_xml._shares_held(rows, line.get("aggregate"), in_group=not alone,
                                          percent=line.get("percent"),
                                          stated_totals=sec_13dg_text._stated_totals(xml.get("comment_text")))
    st.shares_total = (sec_13dg_text._shares_outstanding(xml.get("comment_text") or "")
                     or class_total(line.get("aggregate"), line.get("percent")))
    st.together = None if alone else sec_13d_group.together(xml.get("persons") or [], xml.get("raw_text"))
    read_count_makeup(st, xml, line, inv)
    st.total_stated = sec_13dg_text.states_total_of(xml.get("comment_text"), line.get("aggregate"),
                                                       line.get("percent"))
    st.voting_shares = sec_13dg_xml._shares_voted(line.get("aggregate"), st.voting)
    st.is_individual = sec_13dg_text._individual_by_code(person.get("type_code"))
    st.group_members = [_group_member(o) for o in xml["persons"] if o is not person]
    st.co_filers = co_filers_of_schedule(xml, person)
    # a group of co-filers is a voting pact only when the statement
    # names an agreement over the votes (findings item 103)
    st.voting_pact = sec_13dg_text._is_voting_pact(xml.get("schedule") or "13D", len(xml.get("persons") or []),
                                    xml.get("raw_text"))
    st.continues = sec_13dg_text.continued_days(inv.get("form_type"), xml.get("raw_text"))
    st.amendment_no = xml.get("amendment_no")
    if inv.get("own_line"):
        _as_its_filer_has_it(st, line)
    return st


def total_on_paper(text: str, aggregate: int | None, percent: float | None, form_type: str | None,
                   filed: str | None, final=None) -> tuple[int | None, bool]:
    """The class total a typed schedule's percent is of, and whether the
    schedule writes it (`total_stated`) — one reading for the issuer's scrape
    and the holder's.

    Where it writes none, the total is worked back from count and percent, as
    a structured schedule's is, and judged like one (`_is_class_total`,
    `_another_measure`; findings item 473). Without it the statement was never
    divided again: JoeBen Bevirt's 95,277,964 shares stood at the 13.56 % of
    Joby they were in March 2024, beside holders divided by the 980 M shares
    there are now.

    Only while the count still stands. The filer owes an amendment when it
    changes as long as it holds 5 % and has not made its last report, and the
    statement speaks for the holding for its form's time
    (`maintenance.restated`). FMR's 4.1 % of Verisign, its last word in 2012,
    is no share of today's class.

    ``percent``: None where the cover states a ceiling, "Less than 5%"."""
    stated = sec_13dg_text._shares_outstanding(text)
    if stated:
        return stated, True
    if not percent or percent < sec_13dg_text.LAST_REPORT_CEILING or not still_speaks(form_type, filed, final, percent):
        return None, False
    in_other_words = sec_13dg_text.stated_total_of(text, aggregate, percent)
    if in_other_words:
        return in_other_words, True
    return class_total(aggregate, percent), False


def still_speaks(form_type: str | None, filed: str | None, final, percent: float | None) -> bool:
    """Whether a statement stands for the holding today: it is not the filer's
    last report, and no older than its form's time (`maintenance.restated`)."""
    from app.scraper.maintenance import restated
    return bool(not sec_13dg_text._final_since(final, None, filed, percent)
                and restated(sec_client._short_form(form_type), filed, date.today().isoformat()))


def _read_cover(inv: dict, company_name: str, company_cik: str, known_names: list[str]) -> "_Statement | None":
    """An older schedule read from its cover page (`form`: the labels are the
    SEC's, only the figure is read); None when it is about another issuer. A
    document that cannot be fetched leaves the statement as far as it was
    read — empty, when the document itself was lost."""
    st = _Statement()
    try:
        text = sec_client._get_text(inv["primary_url"])
        if issuer := sec_13dg_text.another_issuer(text, known_names):
            log.info(
                "SEC EDGAR: dropping filing by %r — its issuer is %r, not %r",
                inv["investor_name"], issuer, company_name)
            # the day it speaks of, for the caller that asked about this very
            # statement (`set_aside`, findings item 247)
            inv["set_aside_event_date"] = sec_13dg_text._parse_event_date_from_text(text)
            return None
        # Per-reporter fields come from THIS filer's cover page — a
        # joint filing has one per reporting person, and the first
        # page's numbers belong to someone else.
        # But for a joint 13G, whose holding is the report's: its figures can
        # stand on another person's page (`line`, findings item 385).
        cover = sec_13dg_text._cover_page_for(text, inv["investor_name"])
        line = sec_13d_group.line_on_covers(text, cover, inv["form_type"])
        st.read_from = READ_FORM
        st.reported = line["percent"]
        bloc = sec_13dg_text._co_filers_form_a_bloc(inv["form_type"], sec_13dg_text._cover_page_count(text))
        st.names = sec_13dg_text._cover_page_names(text) or [inv["investor_name"]]
        st.passive = not bloc
        st.voting_pact = sec_13dg_text._is_voting_pact(inv["form_type"], sec_13dg_text._cover_page_count(text), text)
        st.continues = sec_13dg_text.continued_days(inv["form_type"], text)
        st.amendment_no = sec_13dg_text.amendment_number(inv["form_type"], text)
        st.pct, st.voting = sec_13dg_text._own_stake_and_voting(line["page"], st.reported, document=text, in_group=bloc)
        st.final = sec_last_report.of_typed(inv["form_type"], text)
        st.together = sec_13d_group.together_on_covers(text) if bloc else None
        # Who signs with the filer is asked for where that says more than its
        # line (findings item 394), as long as the statement stands for today
        more = sec_13d_group.says_more_on_covers(text, cover) if bloc else None
        told = more and still_speaks(inv["form_type"], inv.get("file_date"), st.final, st.together and st.together.percent)
        if inv.get("own_line"):
            _as_its_filer_has_it(st, sec_13dg_text._parse_power_rows(line["page"]))
        elif (st.voting or told or (not st.pct and st.parties_hold())) and inv.get("accession"):
            # A bloc without an XML membership list: the SGML header
            # names the co-filers. Only fetched for the few filings that
            # actually report one — 3 of AB InBev's 40, not all 40.
            # ... and the cover pages of this document say what each of
            # them is (findings item 185)
            members = sec_13dg_xml._sgml_group_members(company_cik, inv["accession"])
            if members == [] and more is False and not sec_13dg_xml._votes_others_shares(sec_13dg_text._parse_power_rows(cover)):
                # Nobody is named beside the filer, and nobody's shares are in
                # its figure: it is its own, as on the filer's side
                # (`sec_holdings`). Cannae's 7.6 % of Alight, signed with a
                # company of its own, stood as votes alone.
                bloc, st.pct, st.voting = False, st.reported, None
            if not members and told:
                members = sec_13dg_text._members_from_covers(text, cover)      # the pages name them all the same
            elif members is None and not st.voting:
                # The header was lost, so the filer's 0 may be its exit or one
                # row of a group that holds: nothing read, not nothing held.
                st.reported = st.pct = None
            st.group_members = sec_13dg_text._type_members_from_covers(members or [], text)
        # a ceiling only where the stake IS the row's figure (a stake split off
        # the power rows is a division of counts, no bound)
        st.upper_bound = st.pct == st.reported and bool(line.get("ceiling"))
        st.is_individual = sec_13dg_text._parse_reporter_type_from_text(cover)
        st.share_class = sec_13dg_text.security_reported_on(text, known_names)
        st.event_date = sec_13dg_text._parse_event_date_from_text(text)
        st.cover_cusip = sec_13dg_text._parse_cusip_from_text(text)
        aggregate = line["aggregate"]
        st.shares = sec_13dg_xml._shares_held(sec_13dg_text._parse_power_rows(line["page"]), aggregate, in_group=bloc,
                                              percent=st.reported, stated_totals=sec_13dg_text._stated_totals(text))
        st.shares_total, st.total_stated = total_on_paper(
            text, aggregate, None if st.upper_bound else st.reported, inv["form_type"], inv.get("file_date"), st.final)
        read_makeup_on_paper(st, text, line["page"] or cover, inv["form_type"], aggregate, st.reported)
        st.voting_shares = sec_13dg_xml._shares_voted(aggregate, st.voting)
        st.co_filers = sec_13dg_text._co_filers_from_covers(text, inv["investor_name"], inv["form_type"], line)
    except httpx.HTTPError:
        pass
    return st


def _individual(name: str, stated: bool | None, cik: str | None) -> bool | None:
    """Item 8's answer to "is this a human being", unless it gives an entity's
    code for a name of a person's shape whose record at EDGAR is a person's
    (`sec_filer.is_a_human_being`). Paras Chitrakar's one Schedule 13D, about Dave
    Inc., gives "OO", and the filer stood as a company named "Chitrakar Paras"
    (findings item 381). The writer asks the same (`ownership_filings._is_individual`);
    it is asked here because a person's name is turned and a company's is not."""
    if stated is False and is_person_name(name) and sec_filer.is_a_human_being(cik, name):
        return True
    return stated


def _type_code(block: dict) -> str | None:
    """Item 8's code of a co-filer's block — "IN" where it gives an entity's for
    somebody whom EDGAR's record shows to be a person (`_individual`)."""
    stated = sec_13dg_text._individual_by_code(block.get("type_code"))
    if stated is False and _individual(block["name"], stated, normalize_cik(block.get("cik"))):
        return "IN"
    return block.get("type_code")


def _a_companys_name(name: str, individual: bool | None, cik: str | None) -> bool:
    """A name with a legal form in it, whatever Item 8 says — but for somebody
    called Bank or Trust, whom EDGAR's record shows to be a person."""
    return has_entity_suffix(name) and not (individual and sec_filer.is_a_human_being(cik, name))


def _shown_name(inv: dict, st: "_Statement") -> str:
    return _shown_name_and_basis(inv, st)[0]


def _shown_name_and_basis(inv: dict, st: "_Statement") -> tuple[str, str | None]:
    """The holder's name as the graph shows it. A company's is the filing's
    (`sec_lookup.holder_display_name`); a person's is brought to the order it
    is spoken in (findings item 184): EDGAR's filer record names a person
    surname first, and both readers hand that name on — the index page of an
    older filing, the name field of a structured one, which EDGAR fills from
    the record. 70 of dev's 169 13D/G persons read "Icahn Carl C".

    The filing's own spelling comes first: the cover page of an older filing
    ("Carl C. Icahn", periods and accents included), the signature of a
    structured one — the same full words in another order. Where it gives none and Item 8 says the filer is a human
    being, the record's order is turned (`surname_first_to_natural`) — for a
    structured filing only when its name field is in the record's order, since
    many filers type their name as it is spoken. A record that is itself in
    natural order ("Sergey Brin") and has no spelling beside it comes out
    turned; one such record in 77 was seen.

    With the name, how a PERSON's was got (`sec_13dg_text.NAME_*`; None for a
    company's, and where nothing says in which order the name is) — for the
    person's writer, which keeps the best-grounded name whichever filing was
    read first (item 238)."""
    raw = without_titles(inv["investor_name"]) if st.is_individual else inv["investor_name"]
    name = sec_lookup.holder_display_name(raw)
    # ... and a record with one of EDGAR's tags is nobody's bare name: never
    # turned, whatever Item 8 says (findings item 189)
    if (st.is_individual is False or _a_companys_name(name, st.is_individual, inv.get("investor_cik"))
            or sec_lookup.is_tagged_record(raw)):
        return name, None
    words = sec_13dg_text._person_words(raw)
    # Not the filer's name over again: a structured schedule's own block is
    # `raw` itself and its signature may be the name field repeated; a cover
    # nobody could read leaves `st.names` as the filer's name. Neither says
    # how the person writes it.
    written = [n for n in map(without_titles, st.signatures if inv.get("xml") else st.names)
               if sec_13dg_text._person_words(n) != words]
    # the document's spelling, where it has one (shared with the Form 3/4
    # reader: `sec_13dg_text.spelled_by_document`)
    spelled = sec_13dg_text.spelled_by_document(raw, written)
    if spelled:
        return spelled, sec_13dg_text.spelling_basis(raw, written, spelled)
    if not st.is_individual:
        return name, None
    if inv.get("xml"):
        record = sec_filer.fetch_filer_name(inv["investor_cik"]) if inv.get("investor_cik") else None
        if record and _in_another_order(record, raw):
            return name, sec_13dg_text.NAME_TYPED
        if not record or sec_13dg_text._person_words(record) != words:
            return name, None
    # a human being by now: a name's casing, not a company's (findings item
    # 223), and the record's own mark of its surname (item 232) — one rule
    # with the Form 3/4 reader. (A tagged record never gets here.)
    return sec_lookup.person_record_name(raw), sec_13dg_text.NAME_RECORD


def _member_name(block: dict) -> str:
    return _member_name_and_basis(block)[0]


def _member_name_and_basis(block: dict) -> tuple[str, str | None]:
    """A co-filer's name as the graph shows it (findings item 187). A person's
    block of a structured schedule is often filled with EDGAR's record name,
    surname first ("Feld Peter A"): 25 of the 103 co-filer blocks with a CIK
    behind dev's groups, the other 78 typed as the name is spoken. Such a
    name is turned (`surname_first_to_natural`) when Item 8 calls the block an
    individual, it carries a CIK, and its words are in the order of that
    filer's record. The record is read only when the local name list holds
    the name as typed (or there is no list): a name typed as spoken is not in
    it. A record that spells a word otherwise leaves the order to the name
    list (item 229). Nothing else says how a co-filer writes their name — a group schedule
    is signed once, or by an attorney. A block without a CIK has no record to
    compare with: the name list alone decides it (`_listed_surname_first_only`,
    findings item 226), and without a list it stays as it is. A record that is
    itself in natural order ("Mat Ishbia") comes out turned.

    With the name, how it was got, as `_shown_name_and_basis` says it of the
    filer (findings item 399): turned by us, or typed as it is spoken. None for
    a company, and where nothing says which of the two it is: EDGAR lists the
    name in this very order, or there is no list."""
    name, cik = block["name"], normalize_cik(block.get("cik"))
    individual = sec_13dg_text._individual_by_code(_type_code(block))
    if individual is not True or _a_companys_name(name, individual, cik) or sec_lookup.is_tagged_record(name):
        return name, None
    listed = sec_names.lists_exactly(name)
    turned = sec_lookup.surname_first_to_natural(name), sec_13dg_text.NAME_RECORD
    typed = name, sec_13dg_text.NAME_TYPED if listed is False else None
    if not block.get("cik"):
        return turned if _listed_surname_first_only(name) else typed
    if listed is False:
        return typed
    record = sec_filer.fetch_filer_name(sec_client._cik_int(block["cik"]).zfill(10))
    if not record:
        return name, None
    if _in_another_order(record, name):
        return name, sec_13dg_text.NAME_TYPED
    if sec_13dg_text._person_words(record) != sec_13dg_text._person_words(name):
        # The record spells a word otherwise — "Shcherbakov Eugene A", record
        # SCHERBAKOV EUGENE A — and so cannot say which order the block is in.
        # The name list can, as for a block without a CIK (findings item 229);
        # a block not listed, or listed both ways, stays.
        return turned if _listed_surname_first_only(name) else typed
    return turned


def _group_member(block: dict) -> dict:
    """A co-filer's block of a structured schedule, as the group's writer takes it."""
    (name, basis), code = _member_name_and_basis(block), _type_code(block)
    return {"name": sec_13dg_text.shown_member_name(name, code), "name_basis": basis,
            "cik": block["cik"], "source": "xml",
            # Item 8's code: IN means a human being. Stated by the filer, so the
            # writer need not guess from the shape of the name.
            "type_code": code,
            # the name a company had before, where the block says it
            **({"former_names": [block["former_name"]]} if block.get("former_name") else {})}


def _in_another_order(record: str, name: str) -> bool:
    """Whether a name is EDGAR's record of the filer in another order — the
    same words, and so typed as the name is spoken ("Peter A Feld" beside FELD
    PETER A)."""
    a, b = sec_13dg_text._person_words(record), sec_13dg_text._person_words(name)
    return a != b and sorted(a) == sorted(b)


def co_filers_of_schedule(xml: dict, person: dict | None) -> list[dict]:
    """The other reporting persons of a structured joint 13G, as the holding
    keeps them (`app.co_filers`, findings item 241): every block but the
    filer's own, named as a group member is (`_member_name`), with the type
    code of its Item 12 and — where its count is not the holding's — its own
    aggregate and percent of class. Both sides of a statement read it here,
    so the issuer's scrape and the filer's write the same words. Where the
    holding states more than the filer's own block (`sec_13d_group.line_of`),
    that one opens the list (item 385).

    Empty for a statement filed alone and for a 13D's co-filers, who form a
    group (`_co_filers_form_a_bloc`) and are named on the group node."""
    persons = xml.get("persons") or []
    if person is None or sec_13dg_text._co_filers_form_a_bloc(xml.get("schedule") or "13D", len(persons)):
        return []
    line = sec_13d_group.line_of(xml, person)
    rows, seen = [], {" ".join(sec_13dg_text._all_words(person.get("name") or ""))}
    if line is not person:
        rows.append(co_filers.own(person.get("aggregate"), person.get("percent")))
    for o in persons:
        key = " ".join(sec_13dg_text._all_words(o.get("name") or ""))
        if not key or key in seen:
            continue
        seen.add(key)
        rows.append(co_filers.row(sec_13dg_text.shown_member_name(_member_name(o), _type_code(o)),
                                  o.get("type_code"), o.get("aggregate"), o.get("percent"),
                                  line.get("aggregate")))
    return rows


def _listed_surname_first_only(name: str) -> bool:
    """Whether EDGAR's name list says a name typed WITHOUT a CIK is in a
    record's order — surname first (findings item 226). The list holds it word
    for word, and does not hold its counterpart: the last word put first, as a
    record would write the name were it typed as spoken.

    "DONDERO NANCY MARIE" is listed and "MARIE DONDERO NANCY" is not: a
    record's order. "Jorge Paulo Lemann" is not listed: typed as spoken.
    "Nelson Peltz" is listed, and so is "PELTZ NELSON": either, so it stays.
    Of the 58 individual blocks without a CIK behind dev's groups this turns
    exactly the three typed surname first; on the 151 blocks WITH a CIK, whose
    record says which order is right, it agrees 150 times and is right the
    151st ("Shcherbakov Eugene A", record SCHERBAKOV). No list, no answer."""
    words = name.replace(",", " ").split()
    if not words or sec_names.lists_exactly(name) is not True:
        return False
    # (a single word is its own counterpart: listed, so it stays)
    return sec_names.lists_exactly(" ".join([words[-1], *words[:-1]])) is False


@dataclass(frozen=True)
class _Exit:
    """A statement that reports no position: the day the position ended (its
    date of event, else its filing day), and what tells whose and which."""
    day: str
    filed: str
    share_class: str | None
    names: tuple


def _persons_at_zero(inv: dict, st: "_Statement") -> list[str]:
    """Who left by a statement that reports no position for its filer. A
    structured schedule gives every reporting person's own figures, and in a
    joint one the filer can stand at zero beside a co-filer that still holds:
    only those at zero have left (findings item 328). A cover page read as text
    gives the filer's figures alone: its persons are taken together, unless
    one of their pages still states a position — then the filer has left and
    nobody else is known to (findings item 401)."""
    persons = (inv.get("xml") or {}).get("persons") or []
    zero = [p["name"] for p in persons if p.get("name") and not p.get("aggregate") and not p.get("percent")]
    if not zero and st.parties_hold():
        return [inv["investor_name"]]
    return zero or st.names or [inv["investor_name"]]


def _ended_elsewhere(inv: dict, share_class: str | None, left_before: list | None) -> str | None:
    """The day a statement's holding ended by an exit another call read: one
    filed after it that names its filer, about no other class — the oldest,
    the day the position ended and not a later repetition of it.

    The table pass reads an issuer's statements in two calls, those filed
    since its table and the older ones. Mithril LP's 13D/A of 2026-08-20 says
    that it and Mithril II LP distributed their BlackSky shares; the second
    call, by filer number, then read Mithril II's own 13D/A of 2023 and wrote
    the seven parties' 5.9 % as held today (findings item 328)."""
    filed, mine = str(inv["file_date"])[:10], _class_key(share_class)
    days = [e.day for e in left_before or []
            if e.filed > filed and sec_13dg_text._named_in(inv["investor_name"], list(e.names))
            and not (mine and _class_key(e.share_class) and _class_key(e.share_class) != mine)]
    return min(days, default=None)


def _all_left_since(inv: dict, st: "_Statement", gone: list) -> str | None:
    """The day a joint 13D's group ended by exits its parties filed for
    themselves: every party that held shares by this statement has reported
    none since, and the last of them that day. None while one still holds.

    The 13D/A on Black Rock Coffee Bar of 2026-05-19 has four of Viking Cake's
    five parties at zero and Demi I. Winters at 14.8 %; on 2026-11-02 she
    reported none, in a statement of her own. The group's filer had left in
    May, so nothing newer of its own ends it (findings item 376)."""
    persons = (inv.get("xml") or {}).get("persons") or []
    filed, mine, days = str(inv["file_date"])[:10], _class_key(st.share_class), []
    for p in persons:
        if not p.get("name") or not (p.get("aggregate") or p.get("percent")):
            continue
        left = [e.day for e in gone if e.filed > filed and sec_13dg_text._named_in(p["name"], list(e.names))
                and not (mine and _class_key(e.share_class) and _class_key(e.share_class) != mine)]
        if not left:
            return None
        days.append(min(left))
    return max(days, default=None)


def _another_schedule(exit_: _Exit, share_class: str | None, file_date) -> bool:
    """Whether an exit and a statement of the same filer are two schedules
    side by side, not one position that ended: filed the same day, each
    naming a class, and not the same one.

    John C. Malone filed two 13D/As on Liberty Media on 2026-11-05: 3.5 % of
    the Series A common stock and 0 % of the Series B. An exit was matched
    by the filer alone, so the Series B one ended his Series A holding on the
    day before (findings item 325). The class alone cannot decide — an exit
    amendment often words the class otherwise than the statement it ends
    ("Common Stock" for "Class A Common Stock" at 21 of 161 issuers with
    several classes; Steadfast's exit from Strive says Class A where its 13G
    said Class B, one schedule across a merger) — but a statement is never
    ended by an exit of the very day it was filed on about other shares."""
    mine, theirs = _class_key(share_class), _class_key(exit_.share_class)
    return bool(mine and theirs and mine != theirs and str(file_date)[:10] == exit_.filed)


def _person_before(inv: dict) -> str | None:
    """The person whose number the filer, an estate, files under
    (`sec_filer.person_before_estate`), or None: anybody else, and an estate
    with a number of its own. EDGAR's record not answering reads as None — the
    statement is then one filer's like any other, and the writer still keeps
    the number off the estate's node (`graph_writer._own_number`)."""
    try:
        found = sec_filer.person_before_estate(inv["investor_cik"], inv["investor_name"])
    except Exception as exc:  # noqa: BLE001
        log.warning("SEC EDGAR: whose number %s is, which %r files under, was not read: %s",
                    inv["investor_cik"], inv["investor_name"], exc)
        return None
    return found[0] if found else None


def _holding(inv: dict, st: "_Statement", since: str | None, since_basis: str | None, until: str | None) -> dict:
    """One holder of the issuer, as `fetch_ownership_filings` returns it."""
    st.is_individual = _individual(inv["investor_name"], st.is_individual, inv["investor_cik"])
    name, name_basis = _shown_name_and_basis(inv, st)
    return {
        "investor_name":    name,
        # how a person's name was got (item 238); None for a company
        "investor_name_basis": name_basis,
        "investor_cik":     inv["investor_cik"],
        "form_type":        inv["form_type"],
        "file_date":        inv["file_date"],
        "period_of_report": None,
        # The issuer's security id from the schedule cover — the key 13F
        # info tables match on, so a 13D/G scrape leaves the company ready
        # for an exact `sec-13f` run.
        "issuer_cusip":     st.cover_cusip,
        "filing_type":      sec_client._short_form(inv["form_type"]),
        # which reader the numbers came through (edge_schema.READ_GRADES)
        "read_from":        st.read_from,
        "stake_percent":    st.pct,
        # "Less than 5%": the number is a ceiling (findings item 291)
        "stake_is_upper_bound": st.upper_bound,
        # The bloc a group member votes within — see _own_stake_and_voting —
        # as a percentage of the CLASS the statement is about, never of all
        # votes (findings item 378). None for a lone filer, whose stake
        # already is its whole position.
        "bloc_percent":     st.voting,
        # What the parties of a joint 13D hold together, for the group's own
        # holding: the total the statement states, else the largest party's
        # row (`sec_13d_group`, findings item 376) — `bloc_percent` is the
        # filer's row, one party's. And how many of these shares are theirs,
        # where they vote others' too (item 394).
        "group_percent":    st.together.percent if st.together else None,
        "group_shares":     st.together.shares if st.together else None,
        "group_owned":      st.together.owned if st.together else None,
        # … and what the count is made of, as `makeup_fields` says it of the
        # filer's (findings item 491)
        "group_counts_unissued": st.group_unissued,
        "group_held_shares":  st.group_held,
        "group_held_percent": held_percent(st.together.shares, st.together.percent, st.group_held) if st.together else None,
        "ownership_type":   derive_ownership_type(st.pct, inv["form_type"]),
        # The security this percentage is a percentage OF.
        "share_class":      st.share_class,
        # The counts behind the percentage, so the arithmetic can be seen
        # and redone: a stake is `shares / shares_outstanding`.
        "shares":           st.shares,
        "shares_outstanding": st.shares_total,
        **makeup_fields(st),
        "total_stated": st.total_stated,
        # The day the count and the percentage were as stated (the
        # cover's date of event) — what they are "as of".
        "event_date":       st.event_date,
        # When the holding began, as far as this filing can say: an
        # original schedule states it, an amendment only bounds it.
        "since":            since,
        "since_basis":      since_basis,
        # The bloc's own count. Belongs to the group, repeated by every
        # member — never summed, exactly like bloc_percent.
        "voting_shares":    st.voting_shares,
        "is_individual":    st.is_individual,   # None = unknown (use name heuristic)
        # Set when a NEWER filing by this investor reported nothing: the
        # position is history, and the writer closes the edge with it.
        "until":            until,
        # … and why, where no filing of their own says so: PASSED_TO_ESTATE
        "until_reason":     None,
        # An estate that files under the number of the person who died: {"from":
        # that person, "day": when it took the holding over, "url"} (item 341)
        "took_over":        None,
        # The filer's last report — Item 5 ticked, "5 percent or less": the
        # holding stays, dimmed from this day, never closed (findings item 35)
        # — unless the holder's own cover states more than 5 % (item 306), or
        # the parties of the group together do (item 376)
        "final_report":     sec_13dg_text._final_since(st.final, st.event_date, inv["file_date"],
                                                       st.together.percent if st.together
                                                       else st.reported if st.reported is not None else st.pct),
        # Provenance: the filing index page (readable), with the primary doc
        # as a fallback. file_date is the filing's date.
        "source_url":       inv.get("index_url") or inv.get("primary_url"),
        # Co-filers on this schedule — the filing group. Returned for the
        # caller to use; deliberately NOT written to the graph (see the
        # module docstring), because membership is not ownership.
        "group_members":    st.group_members,
        # whether they form a voting pact — the only joint schedule the
        # issuer side draws as a group (findings item 103)
        "voting_pact":      st.voting_pact,
        # the statements this amendment says it continues, by their filing
        # days, and its own number: how the writer knows a group whose lead
        # filer changed (items 335, 383)
        "continues":        st.continues,
        "amendment_no":     st.amendment_no,
        # The other reporting persons of a joint 13G — a family, not a group:
        # written on the filer's holding as the statement's own words
        # (findings item 241)
        "co_filers":        st.co_filers,
    }


#: why a statement was read and not used (`fetch_ownership_filings`' ``set_aside``)
SET_ASIDE_OWN = "own"            # filed by the company itself: about another company
SET_ASIDE_OTHER = "other"        # its fields name another issuer's CIK
SET_ASIDE_NAME = "name"          # its cover names an issuer this one is not known as
SET_ASIDE_UNREAD = "unread"      # its cover gave no percentage


def fetch_ownership_filings(company_name: str, company_cik: str | None = None,
                            limit: int = 20, entries=None, exits: list | None = None,
                            exit_days: list | None = None, beside: list | None = None,
                            as_filed: list | None = None, set_aside: list | None = None,
                            left: list | None = None, left_before: list | None = None) -> list:
    """
    Find SC 13D/13G large-shareholder filings where this company is the issuer.
    Uses EDGAR's company browse Atom feed (keyed by CIK), which is more reliable
    than full-text search. Each entry represents an investor holding >5%.
    Names and stake percentages are fetched from individual submissions JSONs.

    ``entries``: read these filings instead of the feed — the same rows, newest
    first ({index_url, form_type, file_date, accession}); the whole-graph table
    pass gives the statements filed since an issuer's ownership table
    (`table_pass.write_statements_since`, findings item 116). ``own_line`` on one
    says that the graph has it from its filer's scrape (`_as_its_filer_has_it`).
    ``exits``: a list that receives the reporting persons of every statement
    that reports no position — the caller that reads only the newest filings
    never reaches the older holding an exit closes, and must still know who
    left.
    ``exit_days``: the same, each with the statement's filing date, as
    (name, "YYYY-MM-DD") — for the ownership table step, which weighs an exit
    by its age (`table_pass.recent_exits`, findings item 159).
    ``left``: the same as `_Exit`s, to hand to the next call about the same
    issuer as ``left_before``: exits read elsewhere, newer than what this call
    reads. A statement whose filer one of them names ended that day
    (`_ended_elsewhere`, findings item 328).
    ``as_filed``: a list that receives the holders as read, before any count
    is divided again — to hand to the next call about the same issuer as
    ``beside``: statements read elsewhere that take part in the restatement
    (their totals are the class's too) and are not returned. The table pass
    reads an issuer's statements in two calls, those filed since its table
    and the older ones of the holders it names; apart, Wolfspeed's four older
    statements met only each other and were divided by May's total where the
    issuer's own scrape divides them by November's (findings item 248).
    ``set_aside``: a list that receives one row for every statement read and
    not used, {"why", "event_date"} — for the caller that must know what a
    statement it asked about says (`sec_class_end.statement_after`, findings
    item 247). ``why`` is SET_ASIDE_OWN (the company filed it itself, so it is
    about another company), SET_ASIDE_OTHER (its fields name another issuer's
    CIK), SET_ASIDE_NAME (its cover names an issuer we do not know this one
    by) or SET_ASIDE_UNREAD (its cover gave no percentage); ``event_date``
    its date of event where one was read.
    """
    if not company_cik:
        log.warning("SEC EDGAR: CIK required for ownership search; skipping %r", company_name)
        return []

    log.info("SEC EDGAR: fetching SC 13D/13G via browse for CIK=%s (%r)", company_cik, company_name)
    # Read lazily, page by page: the loop below asks for the next page only
    # while it still needs holders (findings item 49).
    raw_entries = iter(entries) if entries is not None else _ownership_feed_entries(company_cik)
    norm_company_cik = company_cik.zfill(10)

    # One pass per filing: fetch, verify, then claim the investor's slot.
    #
    # This used to be two passes, enrichment then verification, with the dedup
    # claim made in the first. That let a filing dropped for naming the wrong
    # issuer still burn its investor's CIK, so a later, correct filing by the
    # same investor was silently skipped. The claim now happens only after the
    # filing has been verified, which requires it to be in the same loop.
    seen_investor_ciks: set[str] = set()
    # The company filing about itself — compared zero-padded, because the
    # investor CIKs below are zfill(10) and an unpadded entry never matched.
    seen_investor_ciks.add(norm_company_cik)
    # investor CIK → the date they reported holding nothing. `fetch_filer_holdings`
    # has always read a zero this way; this side never did, so an exit was written
    # as a live "owns 0.0%" edge instead of closing the position. The Vanguard
    # Group's January-2026 realignment put eighteen of those in the graph at once:
    # its 13G/As report 0 for every power row because the holdings moved to
    # subsidiaries that now file separately. Newest zero wins (feed order).
    closed_since: dict[str, list[_Exit]] = {}

    # One statement, newest wins (findings item 93). A passive schedule names
    # every reporting person of the SAME shares — Berkshire's 13G/As on Sirius
    # XM list Warren E. Buffett, Berkshire, National Indemnity, GEICO … each
    # with the whole 124.8 M shares — and EDGAR files it under whichever of
    # them the agent picked: the Feb-2025 amendment under Buffett's CIK, the
    # Nov-2025 one under Berkshire's. Deduplicating by the filer's CIK alone
    # read the older one as a second holder (Buffett 34.6 % beside Berkshire
    # 37.1 %, 72 % of the company). The persons carry no CIK on a 13G, so the
    # match is by name. Only non-bloc filings feed it: in a 13D group every
    # member reports shares of its own, and an older amendment under another
    # member's CIK is that member's stake, not a repetition.
    stated_by: list[str] = []
    # The same for an exit: the reporting persons of a newer passive schedule
    # that reported nothing, with its date, so an older holding filed under
    # another member's CIK is closed by it rather than left live.
    group_closed: list[tuple[list[str], str]] = []
    # number → the estate filing under it that a dead person bore before
    # (findings item 341). Two parties under one CIK: the estate's newest
    # statement is one holder, the person's own last one another, which ended
    # when the estate took the holding over — Buffett's 13D/A of 2026-11-17 on
    # Berkshire beside his corepresentatives' of 2026-12-21. "One statement per
    # CIK" read the estate's alone and left his Form 4 as a holding of today.
    estates: dict[str, dict] = {}

    # Every name this CIK has filed under: renames keep the CIK, and covers
    # from before a rename carry the old name. Fetched at most once, and only
    # when a filing actually needs verifying.
    known_names: list[str] | None = None

    results: list[dict] = []
    opened = 0
    # Checked BEFORE the next entry is pulled: pulling it may fetch the feed's
    # next page, which is wasted once enough holders are in.
    while len(results) < limit and opened < OWNERSHIP_MAX_OPENED:
        raw = next(raw_entries, None)
        if raw is None:
            break
        opened += 1

        inv = _filer_of(raw, company_cik)
        if inv is None:
            continue
        investor_name, investor_cik = inv["investor_name"], inv["investor_cik"]

        if not investor_cik or investor_cik in seen_investor_ciks:
            if set_aside is not None and investor_cik == norm_company_cik:
                set_aside.append({"why": SET_ASIDE_OWN, "event_date": None})
            continue
        if sec_13dg_text._named_in(investor_name, stated_by):
            log.info("SEC EDGAR: %r's %s filing repeats a newer statement it is a "
                     "reporting person of — skipped (findings item 93)",
                     investor_name, raw["file_date"])
            continue

        if known_names is None:
            known_names = [company_name] + former_names.names(sec_filer.fetch_former_names(company_cik))

        inv.update(form_type=raw["form_type"], file_date=raw["file_date"], accession=raw.get("accession"), own_line=raw.get("own_line"))

        # How the numbers were read — a structured schedule's named XML fields, or
        # an older cover page's numbered rows found in its text — is the reader's
        # to say (`read_from`): the two paths could not be told apart afterwards
        # (both cite the index page), and the text path is where every misread
        # 13D/G came from.
        if inv.get("xml"):
            st = _read_structured(inv, company_name, company_cik, known_names)
        elif inv.get("primary_url"):
            st = _read_cover(inv, company_name, company_cik, known_names)
        else:
            # Neither a parsed XML nor a cover page to check: admitting this
            # would be an unverified filing, which is how the Eve Holding rows
            # got in. A modern index page offers no `SC 13`-typed .htm at all,
            # so this is exactly the case a widened feed would otherwise slip
            # through unverified.
            log.info("SEC EDGAR: dropping unverifiable filing by %r (no XML, no cover page)",
                     inv["investor_name"])
            continue

        if st is None:
            if set_aside is not None:
                set_aside.append({"why": SET_ASIDE_OTHER if inv.get("xml") else SET_ASIDE_NAME,
                                  "event_date": inv.get("set_aside_event_date")})
            continue

        if st.reported is None and st.pct is None and not st.holds():
            # Nothing READ — not "nothing held". This used to count as an exit
            # and closed a live holding whenever a cover defeated the parser.
            # The investor is not marked seen, so its older, readable filing
            # is used instead: possibly out of date, never a false exit.
            log.info("SEC EDGAR: %r's %s cover gave no percentage — skipped, not an exit",
                     inv["investor_name"], inv["file_date"])
            if set_aside is not None:
                set_aside.append({"why": SET_ASIDE_UNREAD, "event_date": st.event_date})
            continue

        if not st.holds():
            # Nothing held and no bloc voted: an exit, not a holding. `voting`
            # is what separates this from a group member who can dispose of
            # nothing alone — BRC reports a null stake beside a real 52.3% bloc
            # and must stay; and a group has not left while a party of it holds,
            # whoever files (findings item 376). The CIK is deliberately NOT marked seen, so this
            # investor's older, non-zero filing is still read and emitted below,
            # closed with this date — which is what builds the timeline.
            #
            # The feed runs newest first and every zero NEWER than the holding
            # is read before it, so the last one assigned is the oldest: the
            # day the position actually ended (the cover's date of event when
            # it states one), not a later repetition of the exit.
            gone_now = _Exit(day=st.event_date or inv["file_date"], filed=str(inv["file_date"])[:10],
                             share_class=st.share_class, names=tuple(_persons_at_zero(inv, st)))
            closed_since.setdefault(inv["investor_cik"], []).append(gone_now)
            if exits is not None:
                exits.extend(gone_now.names)
            if exit_days is not None:
                exit_days.extend((n, gone_now.filed) for n in gone_now.names)
            if left is not None:
                left.append(gone_now)
            if st.passive:
                group_closed.append((sec_13dg_text._co_filer_names(st.names, inv["investor_name"]),
                                     st.event_date or inv["file_date"]))
            log.info("SEC EDGAR: %r reported no position on %s — closing, not writing 0%%",
                     inv["investor_name"], inv["file_date"])
            continue

        since, since_basis = sec_13dg_text._stake_start(inv["form_type"], st.event_date, inv["file_date"])

        estate, person = estates.get(inv["investor_cik"]), _person_before(inv)
        if person and estate:
            # an older statement of the same estate: only when it began is news
            estate["since"], estate["since_basis"] = since, since_basis
            estate["took_over"].update(day=since, url=inv.get("index_url") or inv.get("primary_url"))
            continue
        if not person:
            seen_investor_ciks.add(inv["investor_cik"])
        if st.passive:
            stated_by.extend(sec_13dg_text._co_filer_names(st.names, inv["investor_name"]))
        # A newer exit of the same statement filed under another member's CIK
        # closes this one; the oldest such exit is the last one recorded.
        mine = closed_since.get(inv["investor_cik"]) or []
        beside_it = [e for e in mine if _another_schedule(e, st.share_class, inv["file_date"])]
        until = next((e.day for e in reversed(mine) if e not in beside_it), None)
        if beside_it and until is None:
            # still a holder: the exit was from another class, so the callers
            # that leave an exited holder out (`exits`, `exit_days`) do not
            # hear of it either
            gone = {n for e in beside_it for n in e.names}
            for heard in (exits, exit_days):
                if heard is not None:
                    heard[:] = [x for x in heard if (x[0] if isinstance(x, tuple) else x) not in gone]
            if left is not None:
                left[:] = [e for e in left if e not in beside_it]
            log.info("SEC EDGAR: %r's exit of %s is from %r, filed the same day as its %s statement on %r — "
                     "another schedule, the holding stays open (findings item 325)",
                     inv["investor_name"], beside_it[0].filed, beside_it[0].share_class, st.pct, st.share_class)
        if until is None:
            until = next((d for n, d in reversed(group_closed)
                          if sec_13dg_text._named_in(inv["investor_name"], n)), None)
        if until is None:
            until = _ended_elsewhere(inv, st.share_class, left_before)
        if until is None and st.together:
            until = _all_left_since(inv, st, [e for read in closed_since.values() for e in read] + list(left_before or []))
        log.info(
            "SEC EDGAR: investor %r (CIK=%s) stake=%s is_individual=%s",
            inv["investor_name"], inv["investor_cik"], st.pct, st.is_individual,
        )
        found = _holding(inv, st, since, since_basis, until)
        results.append(found)
        if person:
            found["took_over"] = {"from": person, "day": since, "url": found["source_url"]}
            estates[inv["investor_cik"]] = found
        elif estate:
            # The person's own last statement. The estate's first one follows it
            # directly, so the day that one gives IS its start, not the "held at
            # least since" of an amendment: time travel would show the estate
            # beside the living person in every year before.
            took_over = estate["took_over"]["day"]
            estate["since_basis"] = None
            if not until or until >= took_over:
                found["until"], found["until_reason"] = took_over, PASSED_TO_ESTATE

    if as_filed is not None:
        as_filed.extend(copy.deepcopy(results))
    # copies: the other call's holders are judged with, never changed
    _restate_against_newest_denominator(
        results + copy.deepcopy(list(beside or [])),
        count_at=_issuer_counts(company_cik) if company_cik else None, issuer=company_name,
        rights_changed=_rights_changes(company_cik) if company_cik else None)
    log.info("SEC EDGAR: found %d investors for CIK=%s", len(results), company_cik)
    return results



def read_group_statements(company_name: str, company_cik: str, entries: list[dict],
                          exits: list[dict] | None = None) -> list[dict]:
    """The structured Schedule 13Ds among ``entries`` (rows of the 13D/G feed)
    that several parties file together and that state a position in the company,
    each as `fetch_ownership_filings` returns a holder — for who files it — with
    the row it was read from (``entry``). Every one of them, not each filer's
    newest, and no count divided again: an older statement is read for its
    parties alone (`group_history`, findings item 339). ``exits``: a list that
    receives those that report no position, in the same shape (item 358)."""
    known_names: list[str] | None = None
    out: list[dict] = []
    for raw in entries:
        inv = _filer_of(raw, company_cik)
        if inv is None or not inv.get("xml") or not inv.get("investor_name"):
            continue
        if known_names is None:
            known_names = [company_name] + former_names.names(sec_filer.fetch_former_names(company_cik))
        inv.update(form_type=raw["form_type"], file_date=str(raw["file_date"])[:10], accession=raw.get("accession"))
        st = _read_structured(inv, company_name, company_cik, known_names)
        if st is None or not st.group_members:
            continue
        statement = dict(_holding(inv, st, None, None, None), entry=raw)
        if st.holds():
            out.append(statement)
        elif exits is not None and (st.reported is not None or st.pct is not None):      # nothing read is no exit
            exits.append(statement)
    return out


#: A newer total this far from the old one is not the same shares any more —
#: a split or a reverse split makes an old share count meaningless.
_DENOMINATOR_DRIFT = 2.0

#: Two statements of one class that are "as of" days this close read the
#: issuer's share count from about the same report.
_SAME_TIME_DAYS = 30
#: A second holder's total may be this old and still bear a worked-back total
#: out: two holders arriving at the same number is the evidence, not the day
#: (CNB Financial: Wellington's 29.4 M of November 2026, BlackRock's 29.5 M of
#: October 2025).
_AGREEING_TOTAL_DAYS = 400
#: … and their totals are the same total when they are this close, beyond
#: what the rounding of a percent explains (shares issued or bought back
#: between two reports).
_SAME_TOTAL_SLACK = 0.02
#: … and are two different measures when they are this far apart.
_OTHER_TOTAL_GAP = 0.10
#: … and numbers that allow a range of totals wider than that gap say no
#: total at all — they cannot tell one measure from the other: "4.0 %" of
#: 753,196 shares is anything from 16.7 M to 21.5 M, which agrees with every
#: total there is (findings item 282). A percentage to one decimal tells from
#: 1.1 % up (The Founders Fund's 1.4 % of SpaceX: 7.8–8.3 bn), a whole one
#: from 11 % up.
_TELLING_RANGE = _OTHER_TOTAL_GAP
#: The issuer's next report with a share count follows a statement within
#: about a quarter.
_NEXT_REPORT_DAYS = 100
#: A count and a percent that, taken together, give the class this many times
#: the shares its issuer counted then — or this small a part of them — cannot
#: both be what the holder holds: one of the two is a slip of the filer's
#: (findings item 289). Beyond what a split, a depositary ratio or shares
#: still to be issued explain (the largest such distance on dev is 32-fold),
#: and under the mildest slip there: 351-fold, a percent typed as a fraction.
_CONTRADICTION_FACTOR = 100
#: A holder of this much of a class holds all of it, and says what it is.
_ALL_OF_IT = 99.5


def _total_range(f: dict) -> tuple[float, float]:
    """The share totals a statement's numbers allow. A total the statement
    writes is that number; one worked back from "N shares are P %" is only as
    exact as P — "5.1 %" of 2,675,399 is anything from 51.9 M to 53.0 M."""
    total = f["shares_outstanding"]
    pct, count = f.get("stake_percent"), f.get("shares")
    if f.get("total_stated") or not pct or not count:
        return total, total
    half = share_deals.rounding_half(pct)
    return count / (pct + half) * 100, (count / (pct - half) * 100 if pct > half else float("inf"))


def _days_apart(a: dict, b: dict) -> int | None:
    """Between the days two statements' numbers are "as of" — the cover's date
    of event, a quarter end for the passive filers, else the filing day.
    Wolfspeed's class grew from 45 M to 51.5 M shares between 31 March and
    13 May 2026; statements filed a fortnight apart, FMR's of 7 May (as of
    March) and Sculptor's of 20 May, speak of two different totals."""
    try:
        return abs((date.fromisoformat(str(a.get("event_date") or a.get("file_date"))[:10])
                    - date.fromisoformat(str(b.get("event_date") or b.get("file_date"))[:10])).days)
    except ValueError:
        return None


def _witnesses(f: dict, plain: list[dict], within: int = _SAME_TIME_DAYS) -> list[dict]:
    """The other holders' statements of the same class filed within ``within``
    days of ``f`` — what its total can be held against. The same shares reported twice
    (a parent and its adviser: Voya and Allianz Global Investors, 1,400,509
    shares of Wolfspeed each) are one statement, not a second witness."""
    k = _class_key(f.get("share_class"))
    out = []
    for g in plain:
        if g is f or g.get("investor_cik") == f.get("investor_cik") or _class_key(g.get("share_class")) != k:
            continue
        if g.get("shares") and g.get("shares") == f.get("shares"):
            continue
        days = _days_apart(f, g)
        if days is not None and days <= within:
            out.append(g)
    return out


def _gap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """How far two ranges of totals are apart, as a share of the smaller."""
    if a[0] <= b[1] and b[0] <= a[1]:
        return 0.0
    lo, hi = (a[1], b[0]) if a[1] < b[0] else (b[1], a[0])
    return (hi - lo) / lo


def _is_class_total(f: dict, plain: list[dict]) -> bool:
    """Whether a statement's total may be the class's for every other holder.
    One the statement writes is. One worked back from its count and percent
    is the class total only if both are what they seem — a count of issued
    shares, a percent of the class — and nothing in the numbers says so:
    Alyeska's 6,460,099 shares, "8.54 %", give Strive 75.6 M shares while
    Jane Street's statement of the same week writes 88.5 M. So a second
    holder has to agree (findings item 248) — and both have to say a total
    at all (`_tells`, findings item 282)."""
    if f.get("total_stated"):
        return True
    if not _tells(f):
        return False
    mine = _total_range(f)
    return any(_gap(mine, _total_range(g)) <= _SAME_TOTAL_SLACK
               for g in _witnesses(f, plain, _AGREEING_TOTAL_DAYS) if _tells(g))


def _tells(f: dict) -> bool:
    """Whether a statement's numbers pin a total down (`_TELLING_RANGE`) —
    well enough to be the class's, and to bear another holder's out.

    A percentage written without decimals, or one that reads so ("4.0"),
    leaves half a point either way; of a 4 % holder that is a quarter of the
    total. RH's founder filed 4,926,337 shares as 23.88 % on 2026-12-07, his
    options on both sides of the division: 20.6 M shares, where BlackRock,
    Alyeska and Citadel gave 18.7–18.9 M and the company counts 18,933,791.
    Susquehanna's "4.0 %" allowed 16.7–21.5 M, so it "agreed" — the one
    witness of four that could not disagree — and the three were divided by
    his total: BlackRock 9.03 % for 9.84 % (findings item 282). The same
    vagueness in the total itself is no better: JPMorgan's "0.9 %" of
    Andersen is 19.4–21.7 M, and its midpoint is nobody's count."""
    lo, hi = _total_range(f)
    return lo > 0 and (hi - lo) / lo <= _TELLING_RANGE


def _contradicted(f: dict, plain: list[dict], total: int) -> dict | None:
    """The statement of the same time whose total says ``f``'s worked-back one
    is another measure — Elon Musk's 13G on SpaceX, 6,418,547,515 shares,
    "48.4 %", no word of explanation: 13.3 bn shares where Google's of the
    next day implies 7.7 bn Class A. His count holds what is not Class A, and
    a Class A total is none to divide it by. Of two that disagree, the one
    nearer the class's ``total`` is the class's: Google's count is divided
    again, by November's 8.3 bn."""
    mine = _total_range(f)
    off = abs(f["shares_outstanding"] - total)
    return next((g for g in _witnesses(f, plain)
                 if _gap(mine, _total_range(g)) > _OTHER_TOTAL_GAP and abs(g["shares_outstanding"] - total) < off),
                None)


def _issuer_counts(cik: str):
    """A day → the issuer's own share count as it stood then
    (`sec_shares.SharesOverTime`): one or two requests to EDGAR for all the
    days of one reading."""
    return sec_shares.SharesOverTime(sec_client._cik10(cik)).at


#: A total that fell by this share of a statement's own, with a change to the
#: holders' rights reported in between, may be a reverse split (item 332) …
_REVERSE_SPLIT_FALL = 0.25
_RIGHTS_ITEM = "3.03"                  # 8-K: Material Modification to Rights of Security Holders


def _rights_changes(cik: str):
    """(after, until) → the day the issuer filed an 8-K with item 3.03 after
    ``after`` and on or before ``until``, else None. A reverse split is
    reported under that item. The filer record is read when first asked, once
    — the one the scrape has read already (`sec_client._submissions`); its
    recent list is what is known, and a record that does not answer says
    nothing (None)."""
    days: list[str] | None = None

    def between(after: str, until: str) -> str | None:
        nonlocal days
        if days is None:
            try:
                recent = (sec_client._submissions(sec_client._cik10(cik)).get("filings") or {}).get("recent") or {}
            except httpx.HTTPError as e:
                log.warning("SEC EDGAR: the filer record of CIK %s did not answer (%s); no 8-K read for a "
                            "reverse split", cik, e)
                recent = {}
            days = sorted(d for form, d, items in zip(recent.get("form") or [], recent.get("filingDate") or [],
                                                      recent.get("items") or [])
                          if form in ("8-K", "8-K/A") and _RIGHTS_ITEM in str(items or "").split(","))
        return next((d for d in days if after < d <= until), None)
    return between


#: … when the statement whose total fell is of the year before that 8-K: over
#: a decade a buy-back does take a quarter of the shares (VeriSign's holders of
#: 2012 and 2014 beside its charter amendment of 2025)
_REVERSE_SPLIT_WITHIN_DAYS = 365


def _reverse_split_reported(statements: list[tuple[str, float]], day: str, total: float, rights_changed) -> str | None:
    """The day of the issuer's 8-K that may report a reverse split before a
    class's newest total, else None (findings item 332). ``statements``: the
    class's plain statements older than the total, (the day each is of, its
    own total).

    A reverse split with shares issued beside it hides from the
    `_DENOMINATOR_DRIFT` rule: Fulcrum Therapeutics, 76,381,948 shares,
    reversed 1-for-30 on 2026-12-14 and issued 48,330,710 new shares to the
    holders of Slate Medicines four days later — 50,878,942 after it, two
    thirds of the old count. EcoR1's 6,803,785 shares of before the split
    (226,793 after it, 0.45 %) were divided by the new total: 13.34 %.

    The split is told by its 8-K alone, and item 3.03 between a statement
    and the newer total is no proof of one — 40 of 41 issuers on dev with such
    an 8-K had none: preferred issues, charter amendments, mergers. So only
    beside a total that FELL by a quarter or more since a statement of the year
    before that 8-K, which a buy-back does not do. Then EVERY statement from
    before the 8-K stays as filed, also one whose own total is nearer the new
    one — Adage's of 2025, 54.0 M then: its shares are the old shares all the
    same. True on its day, and not thirty times too large."""
    if rights_changed is None:
        return None
    reported = None
    for own_day, old in statements:
        if not old or total > old * (1 - _REVERSE_SPLIT_FALL):
            continue
        d = rights_changed(own_day, day)
        if d and (date.fromisoformat(d) - date.fromisoformat(own_day[:10])).days <= _REVERSE_SPLIT_WITHIN_DAYS:
            reported = max(reported or "", d)
    return reported


def _as_of(f: dict) -> str:
    """The day a statement's numbers are "as of": the cover's date of event,
    else the filing day (`_days_apart`)."""
    return str(f.get("event_date") or f.get("file_date") or "")[:10]


def _issuer_count_of(detail, title: str | None, lettered: bool, plain: list[dict]) -> float | None:
    """The issuer's count of the class a statement's `title` names, or None
    where its report does not say it.

    A company with one class of shares reports one count, and that is it. A
    cover that counts each class is read by the class's letter. What is left
    is a count that may be another measure: Symbotic reports 604,999,625
    shares without a class where its Class A is 131 M, Better Home 19.0 M
    where the holders of its Class A divide by 14.8 M. Such a number — the
    total where the holders name a lettered class (`lettered`: any statement
    about the issuer does) or where the cover has classes and none is this
    one — is the class's only when a holder's own total agrees with it
    (`_SAME_TOTAL_SLACK`, `_AGREEING_TOTAL_DAYS`): then it is the same shares,
    counted by the issuer to the share.

    The holder has to say a total at all (`_tells`), as a second holder does
    for a worked-back one: AllianceBernstein's "0.3 %" of Amplitude allows
    91 M to 127 M shares and so agreed with the 127.5 M of Class A and B
    together, where Class A is 104.1 M — and Vanguard's 6.0 % read 4.90 %,
    under the threshold it had reported crossing (findings item 318). Or, of
    several counts, to be in reach of this one alone (`_tells_apart`, item
    322).

    An unlettered count beside a Class A is not what "Common Stock" names
    (findings item 329; `sec_insiders.stake_for` has refused it since
    Constellation's Class 1): it is one more count a holder's total may agree
    with, like the others."""
    letter = class_letter(title)
    if detail is None or detail.foreign or detail.underlying or letter is None:
        return None                      # a 20-F counts shares where the holders may count receipts
    by = {k: v for k, v in (detail.by_class or {}).items() if v}
    # The unlettered count is "the common stock" only where the cover has no
    # Class A beside it: TPG counts 167,443,419 Class A shares and, without a
    # letter, its 6,605,963 non-voting ones; Constellation Brands 25,733 of
    # Class 1; Arxis one convertible share. A holder's "Common Stock" there
    # is the listed class, which a holder's own total has to say (below).
    # Astronics counts "Common Stock" and Class B: there the title is the count.
    if by.get(letter) and (letter or "A" not in by):
        return by[letter]
    if not by and not lettered:
        return detail.total
    k, at = _class_key(title), {"file_date": detail.as_of}
    counts = (detail.total, *by.values())
    for count in counts:
        for g in plain:
            days = _days_apart(g, at)
            if (_class_key(g.get("share_class")) == k and days is not None and days <= _AGREEING_TOTAL_DAYS
                    and _gap(_total_range(g), (count, count)) <= _SAME_TOTAL_SLACK
                    and (_tells(g) or _tells_apart(g, count, counts))):
                return count
    return None


def _tells_apart(g: dict, count: float, counts) -> bool:
    """Whether a holder's numbers, too vague to pin a total down (`_tells`),
    still say WHICH of the issuer's counts they are of: ``count`` and none of
    the others, each of which lies another measure away (`_OTHER_TOTAL_GAP`).

    Vanguard Portfolio Management's "6.0 %" of Amplitude allows 96 M to 114 M
    shares — wider than a tenth, so it tells no total; but the issuer counts
    104.1 M of Class A, 23.4 M of Class B and 127.5 M together, and only the
    first is in reach. AllianceBernstein's "0.3 %" allows 91 M to 127 M: Class
    A and, by a hair, both classes together — it tells nothing, as before
    (item 318). Without this the count was taken only where a holder with an
    exact percent stood in the same reading: the issuer's own scrape had one
    (The Vanguard Group's 10.44 %), the table pass's handful of statements
    had none, and the same statement was stored recalculated by the one and
    as filed by the other (findings item 322). A single count has nothing to
    be told apart from: there a vague holder agrees with anything (item 282)."""
    mine = _total_range(g)
    others = {c for c in counts if c and c != count}
    return bool(others) and all(_gap(mine, (c, c)) > _OTHER_TOTAL_GAP for c in others)


def _issuer_totals(filings: list[dict], plain: list[dict], count_on, lettered: bool) -> dict[str, tuple[str, int]]:
    """Per share class, the issuer's own count as of the class's newest
    statement: `(the day it is of, the count)`.

    The day asked for is the filing day of the newest statement about the
    class, not today: a class nobody has reported on since 2022 is measured
    against the issuer's count of 2022 (`sec_shares.SharesOverTime`)."""
    out: dict[str, tuple[str, int]] = {}
    for k in {_class_key(f.get("share_class")) for f in plain}:
        day = max(str(f["file_date"])[:10] for f in filings
                  if f.get("file_date") and _class_key(f.get("share_class")) == k)
        detail = count_on(day)
        title = next(f.get("share_class") for f in plain if _class_key(f.get("share_class")) == k)
        count = _issuer_count_of(detail, title, lettered, plain)
        if count and detail.as_of:
            out[k] = (detail.as_of[:10], int(count))
    return out


def _its_days(f: dict) -> list[str]:
    """The days as of which the issuer's own counts tell what a statement's
    total can be: the statement's day, that of its filing — a holder divides by
    the newest report it has — and the report after (`_NEXT_REPORT_DAYS`),
    which shows where a count on the move was heading."""
    filed = str(f.get("file_date") or "")[:10]
    try:
        after = (date.fromisoformat(filed) + timedelta(days=_NEXT_REPORT_DAYS)).isoformat()
    except ValueError:
        after = ""
    return sorted({_as_of(f), filed, after} - {""})


def _another_measure(f: dict, plain: list[dict], count_on, lettered: bool) -> bool | None:
    """Whether a total worked back from a statement's count and percent is
    something else than the class's shares of its time, by the issuer's own
    counts (`_its_days`). Outside what those span, by more than
    `_OTHER_TOTAL_GAP`, it is another measure. None where the issuer says
    nothing for any of the days; then the other holders are the check
    (`_contradicted`).

    Amplify's 13G on Neighborhood Intelligence, as of 30 September 2026,
    implies 94.9 M shares where Mitchell Rosen's of the same day implies
    110.1 M. Not another measure: the company counted 94.9 M in August and
    110.0 M on 3 November, and each holder read one of the two reports.
    Nantahala's 77.7 M of Verastem at the end of 2025 lies between the 66.8 M
    of the 10-Q before and the 87.8 M of the 10-K after. Elon Musk's 13.3 bn
    shares of SpaceX match no count of its Class A, then or since."""
    known = [c for c in (_issuer_count_of(count_on(day), f.get("share_class"), lettered, plain) for day in _its_days(f)) if c]
    if not known:
        return None
    return _gap(_total_range(f), (min(known), max(known))) > _OTHER_TOTAL_GAP


def _times_off(f: dict, known: list[float]) -> float:
    """How many times the total a statement's numbers imply (`_total_range`)
    lies above the largest of the issuer's counts ``known``, or the smallest
    of them above it; 1.0 where it lies among them."""
    lo, hi = _total_range(f)
    if lo > max(known):
        return lo / max(known)
    return min(known) / hi if 0 < hi < min(known) else 1.0


def _count_contradicts_percent(f: dict, plain: list[dict], count_on, lettered: bool, issuer: str | None = None) -> bool:
    """Whether a statement's count and its percent cannot both be true
    (findings item 289): the total the two imply lies `_CONTRADICTION_FACTOR`
    times off the issuer's own count of that class at the time — and another
    holder of the class bears the issuer's count out.

    The statement is stored as filed all the same — which of its two numbers
    is the slip the filing does not say — and the holding carries the mark
    (`count_contradicts_percent`): listed with a hint, in no sum.

    'Link Co' filed a Schedule 13D on Kraft Heinz for 1 share, "10.0 %", where
    the company counts 1.21 bn; San Bernardino County's pension fund
    4,784,006,000 shares of Kayne Anderson BDC as 7.2 % (4,784,006.000 without
    its point: the company has 65.8 M); Richard Bunch 34,276,133 Class A
    shares of TWFG as "0.7 %" (of 13 M: the percent is the slip); Ranger 3.89
    shares of Excelerate as 3.9 % (the percent in the count's box).

    The second holder is what tells a filer's slip from OURS, or the
    issuer's: of 21 holdings on dev that far from their issuer's count, 13
    were right and the count was not the class's — Lamar Advertising's read
    as 100 (its subsidiary's shares), Constellation Brands' as 26,197 (its
    Class 1), AuthenTec's reported in thousands — and there every holder
    agrees with every other. So the issuer's count judges a statement only
    where some other holder's numbers come to it (`_DENOMINATOR_DRIFT`); a
    lone holder is not judged. The other holders are asked first and the
    issuer only for a statement far from one of them: no request for nearly
    every reading.

    Only by the count of THAT class (`_issuer_count_of`): 182,140 Class A
    shares are 38.4 % of Berkshire, whatever its Class B counts. Not for a
    holder of all of it, who says what the class is — Roche's 101 shares are
    100 % of Foundation Medicine since the merger. Not for a percentage of
    another security (a fund of an umbrella trust, a preferred issue), nor
    for a foreign issuer, where the holders may count receipts and the issuer
    shares. Not for an ended holding, which states no position."""
    def judged(g: dict) -> bool:
        return bool(not g.get("until") and g.get("shares") and g.get("stake_percent")
                    and g.get("shares_outstanding") and g.get("file_date"))

    if not judged(f) or f["stake_percent"] >= _ALL_OF_IT or security_kind.kind(f.get("share_class"), issuer or "?"):
        return False
    k, mine = _class_key(f.get("share_class")), _total_range(f)
    # another holder's numbers first: no slip is told without one, and none costs a request
    others = [g for g in plain if g is not f and judged(g) and _class_key(g.get("share_class")) == k]
    far = _CONTRADICTION_FACTOR / _DENOMINATOR_DRIFT
    if not any(_gap(mine, _total_range(g)) >= far - 1 for g in others):
        return False

    def known(g: dict) -> list[float]:
        return [c for c in (_issuer_count_of(count_on(day), g.get("share_class"), lettered, plain) for day in _its_days(g)) if c]

    counts = known(f)
    if not counts or _times_off(f, counts) < _CONTRADICTION_FACTOR:
        return False
    return any(c and _times_off(g, c) <= _DENOMINATOR_DRIFT for g in others for c in [known(g)])


def _held_against(f: dict, day: str, total: int, by_issuer: bool, split_day: str | None = None) -> float | None:
    """The held shares of a statement against the class's newest total — on the
    terms a split is restated on (`_on_own_basis`): the statement is older than
    the total, and its own class total is not a split of the stock away."""
    held, count, pct = f.get("held_shares"), f.get("shares"), f.get("stake_percent")
    if held is None or not count or not pct or held > count:
        return None
    own_day = _as_of(f) if by_issuer else (f.get("file_date") or "")
    own_class = count / pct * 100 - (count - held)
    if own_day >= day or own_class <= 0 or max(total, own_class) / min(total, own_class) > _DENOMINATOR_DRIFT:
        return None
    if split_day and own_day < split_day:
        return None                    # a reverse split may stand between them (item 332)
    return held_percent(count, pct, held, total)


def _on_own_basis(f: dict, day: str, total: int, by_issuer: bool, split_day: str | None = None) -> tuple[float, int] | None:
    """A statement whose count holds a KNOWN number of shares still to be
    issued, against the class's newest total: (percent, its denominator) — the
    count over the class plus this holder's own unissued shares, as Rule
    13d-3(d)(1) has the holder compute it. None where it stays as filed: the
    split is not known (`unissued_count`, findings item 253), the statement
    is not older than the total, or its own class total — worked back from
    what it filed — is so far from the newest that a split or a new class
    stands between them.

    Renesas on Wolfspeed: 18,745,855 = 16,852,372 held + 1,893,483 on its
    notes, 39.9 % of 45,088,610 + 1,893,483; against 53,581,878 it is
    18,745,855 / 55,475,361 = 33.8 % — as filed it stood at 39.9 % for good,
    and divided by the class alone it would have been 35.0 %."""
    unissued, count, pct = f.get("unissued_count"), f.get("shares"), f.get("stake_percent")
    if not unissued or not count or not pct or unissued > count:
        return None
    own_day = _as_of(f) if by_issuer else (f.get("file_date") or "")
    own_class = count / pct * 100 - unissued          # the class total its own percent is of
    if own_day >= day or own_class <= 0 or max(total, own_class) / min(total, own_class) > _DENOMINATOR_DRIFT:
        return None
    if split_day and own_day < split_day:
        return None                    # a reverse split may stand between them (item 332)
    return pct_of(count, total + unissued), total + unissued


def _group_as_a_statement(f: dict) -> dict | None:
    """What the parties of a joint 13D hold together (`sec_13d_group`) as one
    more statement to divide again: the group's count and percentage are a
    second pair of numbers in the filing, and the class's total moves under
    them as under the filer's. QXO: 35.7 % for the company that files, 35.9 %
    for Bradley Jacobs, who owns it — 27.5 % of the shares there are since, and
    the group's holding would have gone on saying 35.9 (findings item 376).

    None where there is nothing to divide: a voting pact's bloc, which stays as
    its parties state it, and a row that is of another total than the filer's —
    it counts shares still to be issued to that party alone. What the filer's
    count holds of such shares, the group's does too: it is of the same total
    (`_of_one_total`)."""
    count, pct = f.get("group_shares"), f.get("group_percent")
    if not count or not pct or f.get("bloc_percent"):
        return None
    g = {**f, "investor_name": f"the group of {f.get('investor_name')}", "stake_percent": pct, "shares": count,
         "held_shares": f.get("group_held_shares"), "held_percent": f.get("group_held_percent"), "unissued_count": None}
    if not f.get("total_stated"):
        g["shares_outstanding"] = round(count / pct * 100)
    if f.get("stake_percent") and f.get("shares") and f.get("shares_outstanding"):
        if _gap(_total_range(f), _total_range(g)) > _SAME_TOTAL_SLACK:
            return None
        g["unissued_count"] = f.get("unissued_count")
    return g


def _for_today(f: dict) -> bool:
    """Whether a statement as read stands for the holding today: neither the
    holder's last report nor older than its form's time (`still_speaks` says the
    same of one that is still being read)."""
    from app.scraper.maintenance import restated
    return not f.get("final_report") and restated(
        sec_client._short_form(f.get("form_type")), f.get("file_date"), date.today().isoformat()) is not False


def _restate_against_newest_denominator(filings: list[dict], count_at=None, issuer: str | None = None,
                                        rights_changed=None) -> None:
    """Re-divide each holder's count by the newest total its class has.

    A stake is `shares / shares_outstanding`, and only the first of the two is
    the holder's: the second moves with every issue and buy-back. Bevco's 13D/A
    on AB InBev of 2020 said 102,862,718 shares of 1,730,242,027, "5.9%" — and a
    13D must be amended for any change of 1% or more, so for five years the count
    stood; the total did not. By 1,972,133,054, which the company's newest
    schedule (BRC, May 2026) states, the same shares are 5.2%.

    In place, on the filings of ONE issuer as read in one scrape: for each
    share class the newest total that IS the class's wins (`_is_class_total`);
    every older filing with a count of its own (not a bloc-only row, not an
    ended one) is restated against it, `denominator_date` saying where the
    total comes from. A total that moved more than `_DENOMINATOR_DRIFT`-fold
    is a split, not the same shares, and is left alone — and so is one that
    fell by a quarter or more with an 8-K item 3.03 of the issuer between the
    statement and the total (``rights_changed``, `_rights_changes`): a reverse
    split with shares issued beside it (`_reverse_split_reported`); then no
    statement from before that 8-K is restated.

    The issuer counts its own shares, to the share and every quarter
    (``count_at``: a day → its `SharesOutstanding` as of that day; findings
    item 254). Where it says the class's count (`_issuer_count_of`) and that
    count is not older than the newest total a statement gives — each by the
    day it is "as of" — it IS the class's total: every statement as of an
    earlier day is divided by it, `denominator_date` the day the count is of.
    A holder's total is a number it copied from an older report or worked out
    for itself; Yarrow's eight holders of November 2026 divide by eight
    different totals between 8.5 M and 16.0 M, as of 30 September, and the
    newest of them had no second holder to bear it out — nobody was restated,
    while the company's 10-Q counts 15,234,944 shares on 3 November. A
    statement as of a later day than the issuer's count keeps what it filed.

    A statement whose count holds shares still to be issued takes no part,
    neither giving its total nor taking one: its total is the class plus what
    this filer alone may still acquire, and its count holds shares no class
    total includes. Said outright (`own_conversion`, findings item 169) — NGP's
    13G on Infinity Natural Resources, 9,631,441 exchangeable units, 38.7 % of
    24,868,941 (15,237,500 Class A + its own), read 51.3 % of a newer Class A
    count; the RBC Millennium trust's 60.3 % of Symbotic read 86.6 % — or only
    spoken of (`unissued_shares`, findings item 248: warrants, notes, a
    blocker). Such a stake stays as filed.

    What the parties of a joint 13D hold together (`group_percent`) is divided
    again on the same terms (`_group_as_a_statement`), also where the filer
    itself reports nothing.

    Nor is a statement divided again that speaks for today no more (`_for_today`):
    nobody owes a correction of its count, so a newer total makes no newer figure
    of it, only one nobody ever stated. Lone Pine's last report on Verisign, 4.6 %
    for 2013, read 7.07 % by the total of 2026, and it had sold long since. It says
    what it said, with its date; its total is still one of the class's.
    """
    plain = [f for f in filings
             if f.get("shares_outstanding") and f.get("file_date")
             and not f.get("own_conversion") and not f.get("unissued_shares")]
    asked: dict[str, object] = {}

    def count_on(day: str):
        if count_at is None or not day:
            return None
        if day not in asked:
            asked[day] = count_at(day)
        return asked[day]

    lettered = any(names_a_class(f.get("share_class")) for f in filings)
    # A count the issuer's own contradicts by orders of magnitude (item 289)
    # says no total: the statement neither gives one nor takes one.
    for f in filings:
        f["count_contradicts_percent"] = _count_contradicts_percent(f, plain, count_on, lettered, issuer)
        if f["count_contradicts_percent"]:
            log.info("SEC EDGAR: %r files %s shares as %s%%, which the issuer's own count of the class "
                     "contradicts; stored as filed and marked", f.get("investor_name"), f.get("shares"),
                     f.get("stake_percent"))
    plain = [f for f in plain if not f["count_contradicts_percent"]]
    newest: dict[str, tuple[str, int]] = {}
    stated_as_of: dict[str, str] = {}
    for f in sorted(plain, key=lambda f: f["file_date"], reverse=True):   # stable: the feed's order within a day
        k = _class_key(f.get("share_class"))
        if k in newest:
            continue
        if _is_class_total(f, plain):
            newest[k] = (f["file_date"], f["shares_outstanding"])
            stated_as_of[k] = _as_of(f)
        else:
            log.info("SEC EDGAR: %r's total of %s is worked back from its own numbers and no other "
                     "holder's agrees; not the class's total", f.get("investor_name"), f["shares_outstanding"])
    by_issuer = set()
    for k, (day, count) in _issuer_totals(filings, plain, count_on, lettered).items():
        if k in newest and stated_as_of[k] >= day:
            continue                     # a statement speaks of that day or a later one
        log.info("SEC EDGAR: the issuer counts %s shares of %r as of %s; the class's total", count, k, day)
        newest[k] = (day, count)
        by_issuer.add(k)
    split_days: dict[str, str | None] = {}

    def split_day_of(k: str) -> str | None:
        if k not in split_days:
            day, total = newest[k]
            split_days[k] = _reverse_split_reported(
                [(_as_of(f) if k in by_issuer else f["file_date"], f["shares_outstanding"])
                 for f in plain if _class_key(f.get("share_class")) == k], day, total, rights_changed)
            if split_days[k]:
                log.info("SEC EDGAR: the total of %r fell by a quarter or more and the issuer's 8-K of %s reports "
                         "a change to its holders' rights; no statement from before it is restated — a reverse "
                         "split may stand between them", k, split_days[k])
        return split_days[k]

    changes, held = [], []
    groups = [(f, g) for f in filings if (g := _group_as_a_statement(f))]
    for f in [*filings, *(g for _, g in groups)]:
        f.setdefault("denominator_date", None)
        k = _class_key(f.get("share_class"))
        if k not in newest or f.get("until") or f.get("stake_percent") is None or not f.get("shares") or not _for_today(f):
            continue
        day, total = newest[k]
        if f.get("held_shares") is not None:
            # the held shares are a count of issued shares: against the newest
            # total also where the percent stays as filed behind a cap
            against = _held_against(f, day, total, k in by_issuer, split_day_of(k))
            if against is not None:
                held.append((f, against))
        if f.get("own_conversion") or f.get("unissued_shares"):
            on_own_basis = _on_own_basis(f, day, total, k in by_issuer, split_day_of(k))
            if on_own_basis:
                changes.append((f, *on_own_basis, day))
            else:
                log.info("SEC EDGAR: %r's %s%% counts shares still to be issued; not restating",
                         f.get("investor_name"), f.get("stake_percent"))
            continue
        old = f.get("shares_outstanding")
        # the issuer's count is of a day; a statement's total is known by its filing only
        own_day = _as_of(f) if k in by_issuer else (f.get("file_date") or "")
        if own_day >= day or not old or total == old:
            continue
        # Only a count that IS the filed percentage may be divided again: if
        # shares / its own total is not the stake it filed, the count is not
        # the holding (a part of it, another unit) and a new total would
        # turn that mismatch into a confidently wrong stake.
        own = f["shares"] / old * 100
        if abs(own - f["stake_percent"]) > max(0.15, 0.05 * f["stake_percent"]):
            log.info("SEC EDGAR: %r's count is %.4g%% of its total but it filed %s%%; not restating",
                     f.get("investor_name"), own, f["stake_percent"])
            continue
        # … which a total worked back from the count and the percent always
        # is. There the other statements of its time are the check
        # is the check — and before them the issuer's own counts of its time.
        apart = None if f.get("total_stated") else _another_measure(f, plain, count_on, lettered)
        if apart:
            log.info("SEC EDGAR: %r's numbers imply %s shares, which the issuer's own counts around %s "
                     "do not come near; not restating", f.get("investor_name"), old, _as_of(f))
            continue
        other = None if f.get("total_stated") or apart is False else _contradicted(f, plain, total)
        if other:
            log.info("SEC EDGAR: %r's numbers imply %s shares where %r's of %s imply %s; not restating",
                     f.get("investor_name"), old, other.get("investor_name"), other.get("file_date"),
                     other.get("shares_outstanding"))
            continue
        if max(total, old) / min(total, old) > _DENOMINATOR_DRIFT:
            log.info("SEC EDGAR: %r's total moved %s → %s; not restating across a split",
                     f.get("investor_name"), old, total)
            continue
        if (split_day_of(k) or "") > own_day:
            log.info("SEC EDGAR: %r's statement is from before the 8-K of %s; not restating across what may "
                     "be a reverse split", f.get("investor_name"), split_day_of(k))
            continue
        pct = pct_of(f["shares"], total)
        if pct is None:
            log.info("SEC EDGAR: %r's %s shares are more than the %s there are on %s; not restating",
                     f.get("investor_name"), f["shares"], total, day)
            continue
        changes.append((f, pct, total, day))
    # every decision above is taken on the numbers as filed; only then are they changed
    for f, against in held:
        f["held_percent"] = against
    for f, pct, total, day in changes:
        log.info("SEC EDGAR: restated %r %s%% → %s%% against the %s total",
                 f.get("investor_name"), f.get("stake_percent"), pct, day)
        # what the statement filed stays known: the stake history keeps both
        # numbers, each on its own day (findings item 213)
        f["filed_stake_percent"] = f["stake_percent"]
        f["stake_percent"] = pct
        f["shares_outstanding"] = total
        f["denominator_date"] = day
        f["ownership_type"] = derive_ownership_type(pct, f.get("form_type") or "")
    for f, g in groups:
        f["group_percent"], f["group_held_percent"] = g["stake_percent"], g["held_percent"]
        # … and says what was filed and what it is of now, as a holder's does
        # (`ownership_filings._group_figure`, findings item 391)
        f["group_filed_percent"] = g.get("filed_stake_percent")
        f["group_total"], f["group_total_date"] = g["shares_outstanding"], g["denominator_date"]
