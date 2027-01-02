"""
SEC EDGAR — reading a structured 13D/G statement (the XML filed since
December 2024) and its SGML header: the reporting persons, which of them is
the filer, the shares held and voted.

Source, rate limits and licence: see `sec_edgar`.
"""

import re
import html as html_lib
import logging
import xml.etree.ElementTree as ET

import httpx

from app.scraper import sec_13dg_text, sec_client, sec_last_report
from app.stake_figures import class_total
from app.scraper.mapper import legal_form_of
from app.scraper.names import without_shorthand, without_titles

log = logging.getLogger(__name__)


def _xml_field(root, tag: str) -> str | None:
    """First value of `tag` at any depth, ignoring the XML namespace.

    Beware the "first": on a multi-person filing the same tag recurs once per
    reporting person AND again inside `items`, with different values. Use
    `_xml_child` against a person's own element when the value belongs to that
    person. Wellington's Nasdaq 13G/A is the case in point — four cover blocks
    reading 5.4 / 5.4 / 5.4 / 5.1 and a fifth value of 5.36 under `items`.
    """
    return _xml_child(root, tag)


def _xml_child(el, tag: str) -> str | None:
    """First value of `tag` within THIS element's subtree, namespace-agnostic."""
    found = el.find(f".//{{*}}{tag}")
    return found.text.strip() if found is not None and found.text else None


def _xml_num(el, tag: str, *, as_int: bool = True):
    """A numeric field, or None when the filing does not state it.

    Absent must not become zero: `_split_stake` reads "no sole dispositive row"
    and "sole dispositive of nothing" as different facts, and conflating them
    invents a 0% stake. Values arrive both as "0" and as "1312500.00", so parse
    through float().
    """
    raw = _xml_child(el, tag)
    if raw is None:
        return None
    try:
        val = float(raw.replace(",", ""))
    except ValueError:
        return None
    return int(val) if as_int else val


#: The two schedules use different tag names for the same facts, and EDGAR
#: publishes them under different namespaces. Layout is chosen by which person
#: container is present, not by the form string or the namespace URI, so a
#: schema bump that keeps the shape keeps working.
_XML_LAYOUTS = (
    # (person container, issuer-cik tag, percent tag, aggregate tag, person-cik tag)
    ("reportingPersonInfo", "issuerCIK", "percentOfClass",
     "aggregateAmountOwned", "reportingPersonCIK"),
    ("coverPageHeaderReportingPersonDetails", "issuerCik", "classPercent",
     "reportingPersonBeneficiallyOwnedAggregateNumberOfShares", None),
)


def _xml_issuer_matches(xml: dict, company_cik: str, known_names: list) -> bool:
    """Is this structured filing about the company being scraped?

    Two tiers, and both must fail before a filing is thrown away. The CIK is
    the strong signal, but it is typed by the filer's agent — the same kind of
    human who filed Embraer's Eve Holding schedule under EMBRAER's name — while
    the reverse also occurs: Wellington's Nasdaq 13G/A carries the correct CIK
    beside the long-superseded name "The NASDAQ OMX Group, Inc.". Rejecting on
    either alone would lose a real owner in one of those two cases.
    """
    issuer_cik = xml.get("issuer_cik")
    if issuer_cik and sec_client._cik_int(issuer_cik) == sec_client._cik_int(company_cik):
        return True
    if issuer_cik and sec_13dg_text._issuer_matches(known_names, xml.get("issuer_name")):
        return True          # right company, stale or reworded name
    return not issuer_cik    # nothing stated is not a mismatch


def _stake_from_person(xml: dict, person: dict) -> tuple:
    """(own stake %, voting-bloc %) for one reporting person of a structured filing.

    The same judgement `_own_stake_and_voting` applies to an HTML cover, fed
    from fields instead of regexes. The denominator is not a tagged value, so
    prefer the one the filer states in the comment and fall back to deriving it
    from the aggregate — derivation is only as precise as `percentOfClass`,
    which is often two significant figures.
    """
    rows = {k: person[k] for k in
            ("sole_voting", "shared_voting", "sole_dispositive", "shared_dispositive")
            if person.get(k) is not None}
    total = sec_13dg_text._shares_outstanding(xml.get("comment_text") or "")
    if not total:
        total = class_total(person.get("aggregate"), person.get("percent"))
        if total:
            log.info("SEC EDGAR: derived %s shares outstanding for %r from %s at %s%%",
                     total, person["name"], person.get("aggregate"), person.get("percent"))
    # More than one reporting person on a 13D = a genuine group of co-filers;
    # a lone filer's all-shared power is custodial, and a 13G's co-filers are
    # a family, not a bloc. Test dicts without a schedule read as 13D.
    in_group = sec_13dg_text._co_filers_form_a_bloc(xml.get("schedule") or "13D",
                                      len(xml.get("persons") or []))
    return sec_13dg_text._split_stake(rows, total, person.get("percent"), in_group=in_group)


def _shares_voted(aggregate: int | None, voting_pct: float | None) -> int | None:
    """The count behind a voting bloc, or None when there is no bloc.

    Row 11 is what row 13's percentage is computed from, so this is that
    percentage's numerator. Like the percentage, it belongs to the GROUP and is
    repeated verbatim by every member — Altria and the Stichting each report the
    same 1,020,598,157 shares. Never sum it across owners, for exactly the
    reason `stake_percent` may not be summed across share classes.
    """
    return aggregate if voting_pct is not None else None


def _shares_held(rows: dict, aggregate: int | None, in_group: bool = True,
                 percent: float | None = None, stated_totals: tuple = ()) -> int | None:
    """How many shares this filer actually holds, as a count.

    The count is the fact the filing states; the percentage is a division we
    perform against a denominator that moves. Bevco's "5.9%" went stale purely
    because AB InBev issued more shares — its holding never changed — so the
    number worth keeping is the one that did not.

    Dispositive power, not voting: what the filer can sell is what it owns.
    Sole where it has any, otherwise the shares it disposes of jointly (BRC can
    sell nothing alone, but the Stichting it co-owns holds 771,096,582), and the
    reported aggregate only when neither row is given. That is the rule for a
    member of a bloc (`in_group`) whose aggregate is the group's; one whose own
    rows make the aggregate, and a filer alone, hold the aggregate they report,
    and a filer alone the rows only where it reports none — sole and shared
    together.

    ``stated_totals``: every count of shares outstanding the statement itself
    gives (`sec_13dg_text._stated_totals`) — never one derived from its aggregate.

    ``percent``: the statement's own percentage. A power row that holds it
    instead of a count is no count (`_is_the_percent`) and is read as not
    given: MUFG typed "24.12" into its sole rows on Morgan Stanley, beside an
    aggregate of 380,511,118 — 24 shares were stored (findings item 192).
    """
    rows = {k: (None if _is_the_percent(v, percent, aggregate) else v) for k, v in rows.items()}
    sole = rows.get("sole_dispositive")
    shared = rows.get("shared_dispositive")
    if not in_group:
        # A filer alone — or among a 13G's co-filers, who are a family and not
        # a bloc — states its holding in the aggregate (row 9): the figure its
        # percentage stands for. The power rows can say less: every block of
        # First Trust's joint 13G on Dolby states the family's 3,023,033 shares
        # and 5.09 %, and First Trust Portfolios' own rows 17,727 (its unit
        # trusts) — stored together, a 5.09 % holder of 0.03 % of the shares
        # (findings item 205). They can say more: Musk's Tesla 13G/A lists its
        # 699,580,882 shares as sole AND shared, and the sum was twice his
        # holding. Count and percentage are one statement.
        # …except for a party to a voting agreement filing alone, whose
        # aggregate is the pact's: Altria disposes of 159,121,937 AB InBev
        # shares and reports 1,020,598,157. Its percentage is split from the
        # rows too (`_split_stake`), by the same test.
        if aggregate and not sec_13dg_text._lone_party_to_a_pact(rows):
            # …and for an aggregate the statement's own numbers contradict:
            # Hottaire's 13G on Inter & Co types 117,037,105 in row 9 beside
            # rows of 16,500,000, 5.8 % and "284,765,936 shares outstanding" —
            # 16.5 M is 5.8 % of that, 117 M is 41 %. Only against a total the
            # filer STATES; one derived from the aggregate proves nothing.
            held = (sole or 0) + (shared or 0)
            if (held and any(_is_percent_of(held, t, percent) for t in stated_totals)
                    and not any(_is_percent_of(aggregate, t, percent) for t in stated_totals)):
                return held
            return aggregate
        # No aggregate given, or a pact's: the rows it is, and both are its own —
        # it disposes jointly with nobody in a bloc, its shared power is over
        # shares held through subsidiaries or trusts (SoftBank's Alibaba 13G/A:
        # 3,788,048 sole and 627,002,296 shared).
        if sole or shared:
            held = (sole or 0) + (shared or 0)
            return min(held, aggregate) if aggregate else held
    elif aggregate and not sec_13dg_text._votes_shares_of_others(rows) and _makes_the_aggregate(rows, aggregate):
        # A party whose percentage stands for all it sells and votes, alone and
        # with others: Igor Zyuzin's 49.33 % of Mechel is 205,335,808 shares;
        # the 110,238,398 of the sole row are 26 % of the class.
        return aggregate
    if sole:
        return sole
    if shared:
        return shared
    return aggregate


def _makes_the_aggregate(rows: dict, aggregate: int) -> bool:
    """Do a person's own rows, sole and shared together, add up to the aggregate
    — give or take what a cover mistypes? Exor's on Ferrari do not: 44,435,280
    of an aggregate of 63,329,575, which counts the Ferrari family's too."""
    return any(abs((rows.get(f"sole_{power}") or 0) + (rows.get(f"shared_{power}") or 0) - aggregate) <= 0.005 * aggregate
               for power in ("dispositive", "voting"))


def _is_percent_of(count: int, total: int | None, percent: float | None) -> bool:
    """Is `count` the `percent` of `total` the statement gives — to the tenth a
    cover rounds to? False where either is not stated."""
    if not total or not percent:
        return False
    return abs(count / total * 100 - percent) <= 0.1


def _is_the_percent(value: int | None, percent: float | None, aggregate: int | None) -> bool:
    """Is a power row the statement's percentage typed where its count belongs?
    The row's whole number is the percentage's, and the aggregate is more than
    a hundred times the row — a real row of 24 shares beside 380 million
    aggregate shares would be the filer's mistake either way, and the aggregate
    is the figure the percentage stands for."""
    if not value or percent is None or not aggregate:
        return False
    return value in (int(percent), round(percent)) and aggregate > 100 * value


def _sgml_group_members(subject_cik: str, accession: str) -> list[dict] | None:
    """Co-filers named in the submission's SGML header; [] where it names none
    or EDGAR has no such page (404), None when the request was lost: who files
    together is then not known.

    Pre-2024 filings carry no XML, but EDGAR's header has always listed
    `GROUP MEMBERS:` — names only, no CIKs. Read from the header-only document
    (about 4 KB) rather than the full submission, which for AB InBev's schedule
    is 287 KB of exhibits.
    """
    nodash = accession.replace("-", "")
    url = (f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(subject_cik)}/{nodash}/"
           f"{accession}-index-headers.htm")
    try:
        raw = sec_client._get_text(url)
    except Exception as exc:  # noqa: BLE001 - a missing header must not sink the scrape
        log.debug("SEC EDGAR: no SGML header for %s (%s)", accession, exc)
        missing = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404
        return [] if missing else None
    # NOT _plain_text: it collapses every run of whitespace including newlines,
    # and this format is line-oriented — one GROUP MEMBERS per line. Flattened,
    # a single match swallows the rest of the header as one enormous "name".
    text = html_lib.unescape(re.sub(r"<[^>]+>", "", raw))
    names = re.findall(r"GROUP MEMBERS:[ \t]*([^\r\n]+)", text)
    # No type code in the header — the writer falls back to a name heuristic here. What a party
    # was called before is no part of its name, as in a structured block (findings item 382)
    return [{"name": name, "cik": None, "source": "sgml", "type_code": None, **({"former_names": [former]} if former else {})}
            for name, former in map(without_shorthand, filter(None, map(str.strip, names)))]


def _is_structured(form_type: str) -> bool:
    """Does this filing have a `primary_doc.xml`?

    Decided from the form name the feed already gave us, so no request is
    wasted discovering it: the December-2024 modernization both mandated the
    XML and renamed the forms, so "SCHEDULE 13D" has it and the older
    "SC 13D" does not. A modern filing whose XML is missing anyway costs one
    404 and falls back to HTML.
    """
    return form_type.strip().upper().startswith("SCHEDULE 13")


def _fetch_13dg_xml(subject_cik: str, accession: str) -> dict | None:
    """The structured filing, or None if it isn't there or won't parse.

    The Archives path accepts the SUBJECT's CIK even though another party
    filed, so this needs nothing the Atom feed did not already provide.
    """
    nodash = accession.replace("-", "")
    url = f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(subject_cik)}/{nodash}/primary_doc.xml"
    try:
        raw = sec_client._get_text(url)
    except Exception as exc:  # noqa: BLE001 - absent XML is normal; fall back to HTML
        log.debug("SEC EDGAR: no structured XML for %s (%s)", accession, exc)
        return None
    return _parse_13dg_xml(raw)


#: How near a row's name has to come to the filer's when none is the same (`name_likeness`):
#: about three words of four. On the 41 statements of 16 filers saved here that name their
#: filer in a spelling of their own (findings item 377) the filer's row comes to 0.80 and
#: more, the best other row beside it at least 0.2 lower.
_NEAR_ENOUGH = 0.75


def _row_of_the_name(rows: list[dict], names: list[str]) -> dict | None:
    """The row of ``rows`` that bears one of the filer's ``names``, oldest name
    first: the same words, in any order (`_same_filer_name`), and of two such
    rows the one with the name's legal form — Abrams Capital Management, LLC
    files beside Abrams Capital Management, L.P. Where no row does, the filer
    spells itself another way than EDGAR ("Eric Paul Lefkofsky" for "Lefkofsky
    Eric P", "Hotchkis and Wiley" for "HOTCHKIS & WILEY"): the row that comes
    nearest, if it comes near."""
    for name in names:
        same = [p for p in rows if sec_13dg_text._same_filer_name(p["name"], name)]
        if same:
            return next((p for p in same if legal_form_of(p["name"]) == legal_form_of(name)), same[0])
    near, at = max(((sec_13dg_text.name_likeness(p["name"], name), -at) for name in names
                    for at, p in enumerate(rows)), default=(0.0, 0))      # of equals the first
    if near < _NEAR_ENOUGH:
        return None
    log.info("SEC EDGAR: %r is taken for the filer, %s at EDGAR (%.2f alike)", rows[-at]["name"], names[-1], near)
    return rows[-at]


def _select_person(xml: dict, filer_cik: str | None, filer_names=None) -> dict | None:
    """Which reporting person is *the investor* on this filing, with its CIK —
    the filer itself, whoever asks: the scrape of the issuer, or the filer's own.

    A group files one schedule listing every member, so one block has to be
    chosen as the edge's owner and the rest become the group. Prefer the block
    whose CIK is the filer's. 13G blocks carry no CIK: a lone block is the
    filer; among several, the block that bears a name of the filer's
    (`_row_of_the_name`). ``filer_names`` gives them, a callable (CIK, day) →
    the names EDGAR has for the filer since the statement's day
    (`sec_filer.names_since`), asked only then: a filer renamed since signs
    with the name of its day (findings item 377). The chosen block is given
    the filer's CIK only in those cases.

    Never the first block on the filer's CIK: Berkshire's 13Gs list Warren E.
    Buffett first, and his name on Berkshire's CIK made a Person
    "sec:0001067983" holding twelve of Berkshire's stakes (findings item 21).
    A block of its own CIK is still taken when nothing matched; a CIK-less one
    is not — None, the filing is skipped, and says so: 173 statements were
    skipped unseen until item 377.
    """
    persons = xml.get("persons") or []
    if not persons:
        return None
    names: list[str] = []
    if filer_cik:
        want = sec_client._cik_int(filer_cik)
        for p in persons:
            if p.get("cik") and sec_client._cik_int(p["cik"]) == want:
                return p
        without_cik = [p for p in persons if not p.get("cik")]
        if len(persons) == 1 and without_cik:
            persons[0]["cik"] = filer_cik
            return persons[0]
        names = filer_names(filer_cik, xml.get("event_date")) if filer_names and without_cik else []
        if row := _row_of_the_name(without_cik, names):
            row["cik"] = filer_cik
            return row
    if persons[0].get("cik"):
        log.debug("SEC EDGAR: no reporting person matched filer CIK %s; using the first",
                  filer_cik)
        return persons[0]
    log.warning("SEC EDGAR: no reporting person of the %s on %r is the filer (CIK %s, %s); skipping the filing",
                xml.get("schedule") or "schedule", xml.get("issuer_name"), filer_cik, " / ".join(names) or "no name known")
    return None


#: Where a structured schedule explains its count and its percent besides
#: the cover comment: a 13G in Item 4 (the amount and the percent are free
#: text there) and in its exhibit note, a 13D in Item 5(a) and (b). Not Item
#: 5(c), the trades of the last sixty days — "acquired upon exercise of
#: options" there is about shares that exist by now — nor a 13D's Items 4 and
#: 6, its plans and its contracts.
_EXPLAINED_13G = ("item4", "exhibitInfo")
_EXPLAINED_13D = ("percentageOfClassSecurities", "numberOfShares")


def _explanation(root, schedule: str, comments: list[str]) -> str:
    """Everything a schedule says about what its count and percent are made
    of (findings item 256). The cover comment is one place of three: Alyeska's
    13G/A on Strive left it empty and wrote in the exhibit note that 6,417,592
    of its 6,460,099 shares are "issuable upon exercise of warrants"; Anson's
    wrote into Item 4's percent that every share it reports is a warrant
    share behind a 9.99 % limitation; Susquehanna's into Item 4's amount that
    it "includes options to buy 5,001,631 Shares". Read from the comment
    alone, all three were plain counts and were divided by a newer class
    total."""
    parts = list(comments)
    if schedule == "13G":
        for tag in _EXPLAINED_13G:
            for el in root.findall(f".//{{*}}{tag}"):
                parts.extend(e.text or "" for e in el.iter())
    else:
        for tag in _EXPLAINED_13D:
            parts.extend(e.text or "" for e in root.findall(f".//{{*}}item5/{{*}}{tag}"))
    return " ".join(t.strip() for t in parts if t and t.strip())


#: the figures of a 13G's cover page that its Item 4 gives once more, as text
_IN_ITEM_4 = {"aggregate": "amountBeneficiallyOwned", "percent": "classPercent",
              "sole_voting": "solePowerOrDirectToVote", "shared_voting": "sharedPowerOrDirectToVote",
              "sole_dispositive": "solePowerOrDirectToDispose", "shared_dispositive": "sharedPowerOrDirectToDispose"}


def _fill_from_item_4(root, person: dict) -> None:
    """The figures a 13G's only reporting person left out on the cover, from its
    Item 4 (findings item 465): CIBC's 13G/A on Infinity Natural Resources names
    the holder there and nothing else, and states 715,562 shares and 4.58 %
    below. A field with words in it ("See Item 11 of the cover page") is none."""
    item = root.find(".//{*}item4")
    if item is None or person["percent"] is not None:
        return
    for key, tag in _IN_ITEM_4.items():
        figure = re.fullmatch(r"(\d[\d,]*(?:\.\d+)?)\s*%?", _xml_child(item, tag) or "")
        if person[key] is None and figure:
            value = float(figure[1].replace(",", ""))
            person[key] = value if key == "percent" else int(value)


def _parse_13dg_xml(raw: str) -> dict | None:
    """A Schedule 13D or 13G `primary_doc.xml`, normalised.

    Since the SEC's December 2024 beneficial-ownership modernization these
    filings are machine-readable, which removes the guesswork this module used
    to do against HTML cover pages: the issuer is a CIK rather than a name to
    match, the four power rows are fields rather than regex captures, and — the
    reason this was written — every member of a filing group gets its own
    block, so group membership no longer has to be read out of Item 6 prose.

    Returns None for anything unparseable, including pre-2024 filings, which
    simply have no XML; the caller falls back to the HTML path for those.
    """
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        log.debug("SEC EDGAR: unparseable 13D/G XML: %s", exc)
        return None

    for container, issuer_tag, pct_tag, agg_tag, person_cik_tag in _XML_LAYOUTS:
        blocks = root.findall(f".//{{*}}{container}")
        if blocks:
            break
    else:
        return None

    # Which schedule this is, from the layout that matched: a 13G's co-filers
    # are a fund family, a 13D's a group — see `_co_filers_form_a_bloc`.
    schedule = "13G" if container.startswith("coverPageHeader") else "13D"

    persons = []
    for b in blocks:
        # as the text covers' reader ends a name (`_COVER_NAME_END`): the
        # schedule's shorthand for the party is none of it (findings item 354)
        name, former = without_shorthand(_xml_child(b, "reportingPersonName"))
        if not name:
            continue
        code = _xml_child(b, "typeOfReportingPerson")
        if sec_13dg_text._individual_by_code(code) is True:
            # … nor what a human being signs as: 'Philip A. Norcross, individually
            # and in his capacity as Manager and Trustee' (findings item 380). Taken
            # off here, before anybody compares the name: the "as" reads as a legal
            # form (A/S) and made a company of him against his own type code, and no
            # name with a capacity is EDGAR's for the filer (`_select_person`)
            name = without_titles(name)
        persons.append({
            "name":               name,
            "former_name":        former,
            "cik":                _xml_child(b, person_cik_tag) if person_cik_tag else None,
            "sole_voting":        _xml_num(b, "soleVotingPower"),
            "shared_voting":      _xml_num(b, "sharedVotingPower"),
            "sole_dispositive":   _xml_num(b, "soleDispositivePower"),
            "shared_dispositive": _xml_num(b, "sharedDispositivePower"),
            "aggregate":          _xml_num(b, agg_tag),
            "percent":            _xml_num(b, pct_tag, as_int=False),
            "type_code":          code,
        })
    if not persons:
        return None
    if len(blocks) == 1:
        _fill_from_item_4(root, persons[0])

    # The denominator is not a field, but filers usually state it in the
    # comment; that text is worth carrying so `_shares_outstanding` can read it.
    comments = [(e.text or "") for tag in ("commentContent", "comments")
                for e in root.findall(f".//{{*}}{tag}")]

    explained = _explanation(root, schedule, comments)

    return {
        "issuer_cik":   _xml_child(root, issuer_tag),
        "issuer_name":  _xml_child(root, "issuerName"),
        # The security identifier 13F info tables key on — harvesting it from
        # the schedules we already read is how companies gain a CUSIP without a
        # licensed database. Both spellings occur in real filings.
        # Three spellings: 13G's `issuerCusip`, the list form `issuerCusips/
        # issuerCusipNumber`, and Schedule 13D's `issuerCUSIP` (Berkshire
        # Hathaway's 13D/A of 2025) — the last was never read, so no 13D
        # cover gave its issuer a CUSIP. Only a valid one (check digit) counts.
        "issuer_cusip": next((c for tag in ("issuerCusipNumber", "issuerCusip", "issuerCUSIP")
                              for e in root.findall(f".//{{*}}{tag}")
                              if (c := sec_13dg_text._cover_cusip(e.text))), None),
        "filer_cik":    _xml_child(root, "cik"),
        # WHICH security the percentages are percentages OF. A percent of class
        # is meaningless without it: Grupo Televisa's filers report 22.3% of
        # "Series A/B/Dividend Preferred" beside 9.7% of "CPOs and Global D
        # shares", and adding those gave the company 115.9% of itself.
        "class_title":  _xml_child(root, "securitiesClassTitle"),
        # The day the position was as stated — 13D "dateOfEvent", 13G
        # "eventDateRequiresFilingThisStatement" (a quarter-end for the
        # passive filers). Not the filing date, which can be weeks later.
        "event_date":   sec_13dg_text._event_date(_xml_child(root, "dateOfEvent")
                                    or _xml_child(root, "eventDateRequiresFilingThisStatement")),
        "persons":      persons,
        # who signed, as they wrote their name ("/s/ Luis von Ahn") — the
        # one place a structured schedule may spell a person in natural
        # order (`sec_13dg._shown_name`, findings item 184)
        "signatures":   [n for e in root.findall(".//{*}signatureDetails/{*}signature")
                         if (n := sec_13dg_text.without_signature_mark(e.text))],
        "schedule":     schedule,
        # which amendment of its schedule it is; an original has none (findings item 383)
        "amendment_no": _xml_num(root, "amendmentNo"),
        # the whole schedule, its Items 4 and 6 included: whether it names
        # an agreement over the votes (`_is_voting_pact`, findings item 103)
        "raw_text": raw,
        "comment_text": " ".join(comments),
        # … and everywhere else the schedule explains its count and percent
        # (`_explanation`, findings item 256)
        "explained_text": explained,
        # The filer's LAST report (findings item 35): a 13G ticks Item 5,
        # "Ownership of 5 Percent or Less of a Class" — it has ceased to own
        # more than 5 % and files nothing more; a 13D states in Item 5(e) the
        # day it ceased (free text, "Not applicable." while it has not).
        "final_report": _final_report_of_xml(root, schedule, raw),
    }


def _final_report_of_xml(root, schedule: str, raw: str) -> str | bool | None:
    """True when a structured 13G ticks Item 5 (ceased to own more than 5 %) —
    BlackRock's 13G/A on Tesla of 2026-10-27 states 4.96 % with the box ticked —
    and what a 13D says of it: the day, or True without one (`sec_last_report`,
    findings item 390). Else None."""
    if schedule == "13G":
        box = (_xml_child(root, "classOwnership5PercentOrLess") or "").strip().upper()
        return True if box in ("Y", "YES", "TRUE", "X") else None
    return sec_last_report.of_structured_13d(_xml_child(root, "date5PercentOwnership"), raw)


def _votes_others_shares(rows: dict) -> bool:
    """Does this reporting person vote more shares than it can dispose of —
    alone or jointly? The excess is other parties' shares under a voting
    agreement: a bloc (findings item 98).

    BRC votes 1,031,302,286 AB InBev shares and disposes (jointly) of
    769,317,631; Altria votes 1,020,598,157 and disposes of 159,121,937. A
    parent filing with its own subsidiaries — Berkshire on DaVita, Bank of
    America with its preferred-funding arm, General Atlantic's 30 funds,
    SoftBank on Sprint — disposes of every share it votes: its row 13 IS its
    stake, held through those subsidiaries. 77 of the 83 filer-side holdings
    the issuer-side split would have changed on dev were such families."""
    shared_vote = rows.get("shared_voting") or 0
    disposable = (rows.get("sole_dispositive") or 0) + (rows.get("shared_dispositive") or 0)
    return shared_vote > disposable
