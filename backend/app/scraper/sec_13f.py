"""
SEC EDGAR — quarterly Form 13F: the managers holding an issuer's shares, a
manager's own lists quarter by quarter, the filing deadlines, and a manager's
affiliated filers.

Source, rate limits and licence: see `sec_edgar`.
"""

import json
import re
import zlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from itertools import islice
import logging
from statistics import median
import xml.etree.ElementTree as ET

import httpx
from app.scraper import sec_13dg_xml, sec_client
from app.scraper.cusip import PLACEHOLDER_CUSIP, cusip_valid
from app.scraper.mapper import _US_STATE_CODES, NAME_FORMS, name_words, strip_edgar_tag
from app.share_class import names_a_bundle

log = logging.getLogger(__name__)


def latest_13f_deadline(today):
    """The most recent 13F filing deadline that has already passed.

    Form 13F is due 45 days after each calendar quarter end (Mar 31, Jun 30,
    Sep 30, Dec 31 → May 15, Aug 14, Nov 14, Feb 14/15). Computed, not
    hardcoded, so leap years around the December deadline come out right.
    Inclusive of today: on deadline day the quarter counts as due.
    """
    from datetime import date, timedelta
    deadlines = [date(y, m, d) + timedelta(days=45)
                 for y in (today.year - 1, today.year)
                 for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))]
    return max(d for d in deadlines if d <= today)


def next_13f_deadline(today):
    """The first 13F filing deadline still ahead — when new filings are due.

    The previous year matters: in early January the next deadline is LAST
    year's December quarter (Dec 31 + 45 days = mid-February).
    """
    from datetime import date, timedelta
    deadlines = [date(y, m, d) + timedelta(days=45)
                 for y in (today.year - 1, today.year, today.year + 1)
                 for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))]
    return min(d for d in deadlines if d > today)


_QUARTER_ENDS = ("03-31", "06-30", "09-30", "12-31")


def quarter_end(day: str) -> str:
    """The last day of the quarter an ISO day lies in."""
    return next(f"{day[:4]}-{end}" for end in _QUARTER_ENDS if day[5:10] <= end)


def quarter_before(day: str) -> str:
    """The last day of the quarter before the one an ISO day lies in."""
    i = _QUARTER_ENDS.index(quarter_end(day)[5:])
    return f"{day[:4]}-{_QUARTER_ENDS[i - 1]}" if i else f"{int(day[:4]) - 1}-{_QUARTER_ENDS[-1]}"


_AFFILIATE_FORMS = ("13F-NT", "13F-HR")


def fetch_affiliated_managers(cik: str) -> list[dict]:
    """The affiliated managers a filer names on its latest 13F cover page.

    A fund group files one 13F per manager, and the cover page lists the group's
    OTHER managers with their CIKs — ten of them for Vanguard, including the
    entity that took over its 13G reporting. That is an authoritative statement of
    group membership from the filer itself, far better evidence than matching on a
    shared name prefix, and it costs a single document fetch.

    What it does NOT establish is ownership or control: "reports 13F holdings
    alongside" is exactly as much as the form says. Callers should record it as an
    affiliation, not as an OWNS edge.
    """
    try:
        subs = sec_client._submissions(cik)
    except Exception as exc:  # noqa: BLE001
        log.warning("SEC EDGAR: submissions fetch failed for CIK=%s: %s", cik, exc)
        return []

    recent = subs.get("filings", {}).get("recent", {})
    filings = sorted(
        (
            {"form": f, "accession": a, "date": d}
            for f, a, d in zip(recent.get("form", []),
                               recent.get("accessionNumber", []),
                               recent.get("filingDate", []))
            if any(f.startswith(p) for p in _AFFILIATE_FORMS)
        ),
        key=lambda r: r["date"], reverse=True,
    )
    if not filings:
        return []           # not a 13F filer — most companies

    latest = filings[0]
    url = f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(cik)}/{latest['accession'].replace('-', '')}/primary_doc.xml"
    try:
        root = ET.fromstring(sec_client._get_text(url))
    except Exception as exc:  # noqa: BLE001 - pre-XML or malformed cover page
        log.debug("SEC EDGAR: no parseable 13F cover page for %s: %s", cik, exc)
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for el in root.findall(".//{*}otherManager"):
        raw_cik = sec_13dg_xml._xml_field(el, "cik")
        name = sec_13dg_xml._xml_field(el, "name")
        if not name:
            continue
        # Some entries carry a short/unpadded CIK (the Vanguard notice has one at
        # 9 digits); normalise so it matches an EDGAR-sourced node.
        manager_cik = sec_client._cik_int(raw_cik).zfill(10) if raw_cik and raw_cik.strip().isdigit() else None
        key = manager_cik or name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "cik":         manager_cik,
            "name":        name.strip(),
            "source_url":  sec_client._filing_index_url(cik, latest["accession"]),
            "source_date": latest["date"],
            "form_type":   latest["form"],
        })
    log.info("SEC EDGAR: %d affiliated managers for CIK=%s (from %s)",
             len(out), cik, latest["form"])
    return out


# ── Quarterly holdings — Form 13F ────────────────────────────────────────────
#
# Every institutional manager over $100M files a quarterly holdings report whose
# information table is structured XML: issuer name, CUSIP, dollar value, share
# count, voting authority. It is the third beneficial-ownership family this
# module reads, and it fills a structural blind spot: 13D/G only exists above
# the 5% threshold, so an 0.9% Nvidia or a 1.2% PIF position in SpaceX can
# never appear there — but every one of them is in somebody's 13F.
#
# Issuers are identified ONLY by CUSIP and a free-text name. The CUSIP is the
# reliable key; it is harvested from the 13D/G schedules we already parse
# (issuerCusipNumber) and adopted from the first name-verified 13F row, then
# stored on the entity — individual identifiers from public filings, not a
# licensed CUSIP database.

_13F_PAGE = 10          # EFTS returns 10 document hits per page

# One quarter plus the 45-day filing deadline: every filing about the CURRENT
# reporting period fits, and nothing older gets in. Without this, relevance
# ordering happily serves 2022 filings for a widely-held issuer — the Televisa
# smoke run wrote "current" positions with as-of dates spanning four years.
_13F_WINDOW_DAYS = 135

# Graph-known filers per EFTS request when they are asked for by CIK (findings
# item 40). Measured 2026-11-02: 500 CIKs in one `ciks=` list work, 1,200 are a
# 400 (the URL is too long); 250 leaves room for long query terms.
_13F_CIK_BATCH = 250


def _13f_base_params(window_days: int) -> dict:
    params: dict = {"forms": "13F-HR"}
    if window_days:
        start = (datetime.now(timezone.utc) - timedelta(days=window_days)).date()
        params |= {"dateRange": "custom", "startdt": start.isoformat(),
                   "enddt": datetime.now(timezone.utc).date().isoformat()}
    return params


def _13f_entry(hit: dict) -> dict | None:
    """One EFTS hit as {accession, filer_cik, period, file_date, display_name}."""
    src = hit.get("_source", {})
    accession = (hit.get("_id") or "").split(":")[0]
    ciks = src.get("ciks") or []
    if not accession or not ciks:
        return None
    return {"accession": accession, "filer_cik": ciks[0].lstrip("0") or "0",
            "period": src.get("period_ending") or "", "file_date": src.get("file_date") or "",
            "display_name": (src.get("display_names") or [""])[0]}


def _cik10(cik) -> str:
    return sec_client._cik_int(cik).zfill(10)


def _newest(entry: dict, held: dict | None) -> dict:
    """Which of a filer's two filings its holdings are read in: that of the later
    quarter, and of one quarter the one filed last — of one day, the higher
    accession number; which of them a search ranks first must not decide. The
    others of that quarter stay beside it under "before", the newest first, for
    an amendment may only add to the list it follows (`_13f_list`).

    The quarter comes first because managers correct lists of long ago. Royal Bank
    of Canada filed its list of 30 September 2026 and, two days later, a correction
    of the one of June: by the day of filing alone June's was read, and its holding
    of Berkshire stood dimmed as not confirmed, as three others did."""
    if held is None or entry["period"] != held["period"]:
        return entry if held is None or entry["period"] > held["period"] else held
    of_quarter = {e["accession"]: e for f in (held, entry) for e in (f, *f.get("before", ()))}
    newest, *before = sorted(of_quarter.values(), key=lambda e: (e["file_date"], e["accession"]), reverse=True)
    return {**newest, "before": [{k: v for k, v in e.items() if k != "before"} for e in before]} if before else newest


def _13f_priority_filings(query: str, window_days: int, priority: list[str]) -> tuple[dict[str, dict], int]:
    """The newest 13F naming `query` for each graph-known filer, asked for BY
    CIK: ({10-digit CIK: entry}, failed requests).

    Relevance ranks a mega-filer's one row among thousands at the tail of every
    query, so the relevance sweep never reaches it, and priority could only
    reorder what that sweep found. Berkshire lost BlackRock, Vanguard, JPMorgan
    and 43 more this way on 2026-11-01: on its class-B CUSIP and its name they
    ranked past the 2,500-hit cap, 3 and 6 of 46 found (findings item 40).
    EFTS filters by filer with `ciks=`, and one request per term found 43-46
    of the 46. A failed batch is logged and counted, never fatal: the relevance
    sweep still stands."""
    base = _13f_base_params(window_days)
    found: dict[str, dict] = {}
    failed = 0
    for i in range(0, len(priority), _13F_CIK_BATCH):
        batch = priority[i:i + _13F_CIK_BATCH]
        wanted = set(batch)
        params = {**base, "q": f'"{query}"', "ciks": ",".join(batch)}
        offset = 0
        while True:
            try:
                data = sec_client.search({**params, "from": offset})
            except httpx.HTTPError as exc:
                log.warning("SEC EDGAR: 13F search %r by %d CIKs failed (%s)",
                            query, len(batch), exc)
                failed += 1
                break
            hits = data.get("hits", {}).get("hits", [])
            qtotal = data.get("hits", {}).get("total", {}).get("value", 0)
            for h in hits:
                entry = _13f_entry(h)
                cik = entry and _cik10(entry["filer_cik"])
                # only the filers asked for: a co-filer on the same
                # filing is not a graph-known holder
                if entry and cik in wanted:
                    found[cik] = _newest(entry, found.get(cik))
            offset += max(len(hits), _13F_PAGE)
            if not hits or offset >= qtotal:
                break
    return found, failed


def _13f_filings_for(query: str, limit: int, window_days: int = _13F_WINDOW_DAYS,
                     alone: bool = False) -> tuple[list[dict], int, int]:
    """13F filings whose info table mentions `query`, the newest per filer, in
    the index's order of relevance: (filings, how many there are on EDGAR, pages
    the index did not answer). ``alone``: the run has no other search.

    Full-text search matches the information-table DOCUMENT, so each hit is one
    filing naming the issuer. Hits are relevance-ordered, NOT date-ordered, so
    the search is windowed to the last `window_days` (0 = all time): a stale
    position from years ago is not a current holding, however relevant the
    document. Within the window, for a rarely-held issuer (SpaceX: 91 filings)
    `limit` covers everything; for a mega-cap it is a sample — the caller
    reports fetched-vs-total so nobody mistakes one for the other. Per filer only
    the filings of its newest quarter survive (`_newest`).
    """
    base_params = _13f_base_params(window_days)
    seen_acc: set[str] = set()
    by_filer: dict[str, dict] = {}
    total = 0
    failed = 0
    # Discovery sweeps WIDER than the fetch limit: EFTS pages carry ~100 hits
    # (documented 10 — measured, as ever), so surveying thousands of matching
    # filings costs a handful of requests. WHO gets fetched is decided later,
    # by priority — relevance ranks a mega-filer's single row near the bottom.
    # 2,500 covers a private-company universe COMPLETELY (SpaceX: 1,823
    # filings — FMR's ranked outside a 1,250 sweep and Fidelity went missing);
    # a mega-cap's 10,000-hit universe stays a prioritised sample either way.
    discover_cap = max(limit * 5, 2500)
    params = {**base_params, "q": f'"{query}"'}
    offset = 0
    while offset < discover_cap:
        try:
            data = sec_client.search({**params, "from": offset})
        except httpx.HTTPError as exc:
            # A failed LATER page must not sink the holders already read; and
            # with SEVERAL searches a failed FIRST page only kills ITS search —
            # the others still run. "The search is down" is only the verdict
            # when the only search's first page failed and nothing was found.
            # But a page not answered is filings not seen, so it is COUNTED
            # (findings item 331): this branch used to log and go on, on the
            # word that the index "500s deterministically on deep pagination"
            # (SpaceX's page at from=30, months before) — on 2026-12-22 fifteen
            # searches for Berkshire's holders failed in three minutes and the
            # run said `ok`. Every one of those pages, and SpaceX's, answered
            # when asked the next morning.
            if offset == 0 and alone:
                raise
            log.warning("SEC EDGAR: 13F search %r offset %d failed (%s) — "
                        "continuing with %d filings", query, offset, exc,
                        len(seen_acc))
            failed += 1
            break
        hits = data.get("hits", {}).get("hits", [])
        total = max(total, data.get("hits", {}).get("total", {}).get("value", 0))
        if not hits:
            break
        for h in hits:
            if len(seen_acc) >= discover_cap:
                break
            entry = _13f_entry(h)
            if not entry or entry["accession"] in seen_acc:
                continue
            seen_acc.add(entry["accession"])
            by_filer[entry["filer_cik"]] = _newest(entry, by_filer.get(entry["filer_cik"]))
        offset += max(len(hits), _13F_PAGE)
        if offset >= total or len(seen_acc) >= discover_cap:
            break
    return list(by_filer.values()), total, failed


def _13f_search(query: str, limit: int, window_days: int, known: list[str], alone: bool) -> dict:
    """Everything the index says about one identifier: the relevance sweep and
    the graph-known filers by CIK."""
    filings, total, lost = _13f_filings_for(query, limit, window_days, alone)
    by_cik, cik_lost = _13f_priority_filings(query, window_days, known) if known else ({}, 0)
    return {"filings": filings, "total": total, "by_cik": by_cik, "lost": lost + cik_lost, "cik_lost": cik_lost}


def _13f_selection(searches: list[dict], known: set[str], limit: int) -> tuple[list[dict], int]:
    """(The filings to read, how many of them are of filers the graph knows): the
    newest one of every graph-known filer any search found, whatever its rank —
    a mega-filer's single SpaceX row among a thousand positions ranks near the
    bottom of 5,000 hits, which is how NVIDIA and Alphabet stayed invisible at
    any sane limit — then of the first `limit` others of EACH search.

    Each search its own (findings item 356). One hundred shared by them all was
    spent by the first: Berkshire's class-A CUSIP fills it, the class-B one
    has 91 filers more and the name 21, and which came first was an accident of
    what the graph had read before. Between two rebuilds its holders went from 358
    to 186 because an estate's 13D had named class A."""
    newest: dict[str, dict] = {}
    sample: dict[str, None] = {}
    for s in searches:
        for f in [*s["filings"], *s["by_cik"].values()]:
            newest[_cik10(f["filer_cik"])] = _newest(f, newest.get(_cik10(f["filer_cik"])))
        others = (c for f in s["filings"] if (c := _cik10(f["filer_cik"])) not in known)
        sample.update(dict.fromkeys(islice(others, limit)))
    of_known = [c for c in newest if c in known]
    return [newest[c] for c in [*of_known, *sample]], len(of_known)


def _13f_documents(filer_cik: str, accession: str) -> tuple[str | None, str | None]:
    """(info table XML, primary_doc XML) for one 13F accession, either None where
    the filing has none. A request the network lost raises: a table nobody could
    read is not a filing without one (findings item 362), and without the primary
    document its positions would stand on the day of the filing, not the quarter's.

    The info table's file NAME varies by filing agent (informationtable.xml,
    infotable.xml, form13fInfoTable.xml…), so it is found by shape — an XML that
    is not the primary document — rather than by name.
    """
    nodash = accession.replace("-", "")
    base = f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(filer_cik)}/{nodash}"

    def ask(get, name):
        try:
            return get(f"{base}/{name}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:      # "not there" is an answer
                return None
            raise

    index = ask(sec_client._get, "index.json") or {}
    names = [i.get("name", "") for i in index.get("directory", {}).get("item", [])]
    info_name = next((n for n in names
                      if n.lower().endswith(".xml") and "primary" not in n.lower()), None)
    return (ask(sec_client._get_text, info_name) if info_name else None,
            ask(sec_client._get_text, "primary_doc.xml") if "primary_doc.xml" in names else None)


def _valid_cusip(raw: str | None) -> str | None:
    """A CUSIP is EXACTLY nine alphanumerics. MercadoLibre's stored identifier
    was a ten-character typo from some filer's table (0 filings on EDGAR use
    it; the real nine-character one appears in 10,000) — malformed values are
    dropped at the row, like normalize_lei does for LEIs."""
    c = (raw or "").strip().upper()
    # ... and nine zeros stand for "no CUSIP" (findings item 227): a node that
    # knew them would be given every filer's placeholder rows
    return c if len(c) == 9 and c.isalnum() and c != PLACEHOLDER_CUSIP else None


#: A 13F row's `titleOfClass` that names a depositary receipt: "SPONSORED ADS",
#: "ADR", "SPON ADR", "AMERICAN DEP SHS", "DEPOSITARY RECEIPTS". Filing agents
#: type it freely — two of ten Toyota rows say "Com" over the ADR's CUSIP — so
#: the title marks the CUSIP, and the CUSIP marks every row (`fetch_13f_holders`).
_RECEIPT_TITLE = re.compile(r"\b(?:ADS|ADR|GDS|GDR)S?\b|\bSPON|DEPOSIT[AO]R|\bDEP\.?\s+(?:SH|RC|REC)", re.I)


#: A `titleOfClass` that names something else than the issuer's shares:
#: preferred stock ("PERP PFD CNV A", "PREF CONV", "PRF", "6.5 DEP CUM SR D"),
#: warrants ("*W EXP 08/03/202", "WTS", "WARR"), rights, notes that trade like
#: shares ("7.25 CV SR NT 24", "NT LKD 38"; but "FLTG RATE NT ETF" and "US TREAS
#: 5 YR NT" are funds). All carry the issuer's name, so the name match takes them
#: for its shares (findings item 340).
_OTHER_SECURITY = re.compile(
    r"\bpfd\b|\bprf\b|\bpref\b|prefer|\d%?\s+dep\b|\bwarr|\bwts?\b|\*w\b|\brights?\b|\brts\b"
    r"|(?<!yr )(?<!rate )\b(?:nts?|notes?)\b", re.I)
#: … and the wordings that name a convertible or perpetual preferred issue
#: ("SERIES A PERP PF", "SER A MAND CNV", "6.25 CON SER D", "CONV") only where
#: nothing in the title names a share.
_CONVERTIBLE = re.compile(r"\bperp\b|\bcnv\b|\bconv\b|\bcon\s+ser\b", re.I)
_SHARE_TITLE = re.compile(r"\bcom\b|common|\bcl\b|\bclass\b|\bord\b|ordinary|\bcmn\b", re.I)


def names_other_security(title: str | None) -> bool:
    """Does a 13F row's title name preferred stock, a warrant, a right or a
    note rather than a share of the issuer?"""
    t = title or ""
    return bool(_OTHER_SECURITY.search(t) or (_CONVERTIBLE.search(t) and not _SHARE_TITLE.search(t)))


#: A `titleOfClass` that says of a row without the `putCall` mark that it is an
#: option (findings item 361): "PUT" or "CALL" and nothing else. In 17 of 1,380
#: tables (15 filers, 2,235 rows) the title is the only sign — one states 682,000
#: puts on TSMC beside the 545,524 shares it holds. With another word it is a
#: security of its own, a fund ("KWEB COVERD CALL") or a note ("CALL LKD 46"),
#: and an option's number, a CUSIP with 90 or 95 for the class, decides nothing:
#: New Jersey's police pension fund writes 91 of its shareholdings so.
_OPTION_TITLE = re.compile(r"(?:put|call)s?", re.I)


def _is_a_bond(cusip: str | None) -> bool:
    """Whether a security's number is that of a bond: it has a letter in the
    seventh place, where a share's has a digit. 4,206 rows in 182 of 3,324 lists
    count a bond's principal as shares: the State of Wisconsin 4,000,000 of Liberty
    Media (531229AP7, "NOTE 3.750% 3/1"), others under "CMN". (So do iShares' bond
    funds, whose holders nobody asks for.) Two numbers that look like one are none:
    a share's with a slip, whose check digit does not fit ("012621E10" for CNO's
    12621E103), and a London number behind two zeros (AB InBev, "00BYYHL23")."""
    return bool(cusip) and cusip[:3].isdigit() and cusip[6].isalpha() and cusip_valid(cusip)


def _13f_rows(info_xml: str) -> list[dict]:
    """The information table as dicts; share rows only (PRN = debt principal)."""
    try:
        root = ET.fromstring(info_xml)
    except ET.ParseError:
        return []
    rows = []
    for t in root.findall(".//{*}infoTable"):
        kind = (sec_13dg_xml._xml_child(t, "sshPrnamtType") or "SH").upper()
        if kind != "SH":
            continue
        # An option row reports the shares UNDERLYING the contract, not shares
        # held — BNP's SpaceX table carries "Option"/"Equity Option" rows worth
        # hundreds of millions that own nothing. putCall marks them, or the title.
        title = sec_13dg_xml._xml_child(t, "titleOfClass")
        if sec_13dg_xml._xml_child(t, "putCall") or _OPTION_TITLE.fullmatch(title or ""):
            continue
        cusip = _valid_cusip(sec_13dg_xml._xml_child(t, "cusip"))
        if _is_a_bond(cusip):
            continue
        rows.append({
            "issuer":  sec_13dg_xml._xml_child(t, "nameOfIssuer"),
            "class":   title,
            "cusip":   cusip,
            "value":   sec_13dg_xml._xml_num(t, "value"),
            "shares":  sec_13dg_xml._xml_num(t, "sshPrnamt"),
        })
        # the managers included in this list whose shares the row's are, by the
        # numbers the cover gives them ("1,2,13")
        if managers := re.findall(r"\d+", sec_13dg_xml._xml_child(t, "otherManager") or ""):
            rows[-1]["managers"] = [int(m) for m in managers]
    return rows


#: The security a filer writes behind the issuer's name: "BERKSHIRE HATHAWAY
#: INC-CL A", "ALPHABET INC CAP STK CL C", "INFOSYS LTD-SP ADR".
_SECURITY_WORDS = frozenset({
    "com", "common", "cl", "class", "cap", "shs", "shares", "ord", "ordinary", "adr", "adrs", "ads", "gdr",
    "spon", "spons", "sponsored", "reit"})
#: What may follow a legal form and is no part of the name: the security, and the
#: marks of the SEC's list of 13F securities — the state ("BERKSHIRE HATHAWAY INC
#: DEL", "FIRST CTZNS BANCSHARES INC N C"), a number issued anew ("WELLS FARGO CO
#: NEW"). After anything else the name goes on: "CHURCHILL CAP CORP XIII", "OIL
#: DRI CORP AMER".
_NAME_MARKS = _SECURITY_WORDS | (frozenset(c.lower() for c in _US_STATE_CODES) - {"vi"}) | {
    "sp", "new", "del", "the", "us", "usa", "reg", "formerly", "a", "b", "c", "n", "s",
    "mass", "wis", "mich", "ohio", "nev", "ind", "fla", "tenn", "ill", "wash", "colo", "minn", "conn", "tex",
    "calif", "ore", "okla", "ariz", "ark", "utah", "iowa", "kans", "cda", "ireland"}
_AMPERSAND = frozenset({"&", "and"})
_ONE_FORM = {"incorporated": "inc", "corporation": "corp", "company": "co", "limited": "ltd", "llp": "lp", "kgaa": "kg"}


@lru_cache(maxsize=65536)          # every manager's table names the same few thousand companies
def _13f_name(name: str) -> tuple[tuple[str, ...], frozenset[str]]:
    """(The words of a name as 13F tables write it, its legal forms)."""
    words = name_words(name)
    form = next((i for i, w in enumerate(words) if i and w in NAME_FORMS - _AMPERSAND), None)
    if form is None:
        end = next((i for i, w in enumerate(words) if i and (
            w in _SECURITY_WORDS or (w == "sp" and words[i + 1:i + 2] in (["adr"], ["ads"])))), len(words))
        return tuple(words[:end]), frozenset()
    after = form
    while after < len(words) and words[after] in NAME_FORMS:
        after += 1
    if words[after:after + 1] and words[after] in _NAME_MARKS:
        words = words[:after]
    end = len(words)
    while end > 1 and words[end - 1] in NAME_FORMS:
        end -= 1
    return tuple(words[:end]), frozenset(_ONE_FORM.get(w, w) for w in words[end:] if w not in _AMPERSAND)


def _13f_issuer_matches(names: list[str], candidate: str | None) -> bool:
    """Whether a 13F row's issuer, as its filer typed it, IS one of the
    company's own ``names`` (findings item 360): the same words, and no other
    legal form where both state one — Blue Owl Capital Inc. and Blue Owl Capital
    Corporation are two listed companies. Only the last word may be cut short,
    as the list does to fit its 28 characters ("SPACE EXPLORATION TECHN CORP",
    "TAIWAN SEMICONDUCTOR MANUFAC") — the row's, never ours: QuantumScape is not
    Quantum.

    Until 2026-12-24 half of the words was enough. The rows a table lists beside
    the company's are every other company there is, and among 681,298 of them
    that rule gave 432 of 1,207 companies the shares of somebody else: Bank of
    New York Mellon those of Bank of America, First Citizens those of First
    Solar and Citizens Financial Group, TSMC those of The Taiwan Fund. This one
    leaves 24, each the same company under a second number. What it does not
    recognise — "WASTE MGMT INC DEL", "BERKSHIRE HATH-B" — is told by the
    issuer's code (`_issuer_code`)."""
    words, forms = _13f_name(candidate or "")
    for name in names:
        own, own_forms = _13f_name(name)
        if not own or (forms and own_forms and not forms & own_forms):
            continue
        if words == own or (len(own) == len(words) > 1 and words[:-1] == own[:-1]
                            and len(words[-1]) > 2 and own[-1].startswith(words[-1])):
            return True
    return False


def _issuer_code(cusip: str | None) -> str | None:
    """The first six characters of a CUSIP: the issuer's, whatever the security.
    Berkshire's class A is 084670108 and its class B 084670702. Over the tables of
    371 managers no code of 1,207 companies stood for anybody else."""
    valid = _valid_cusip(cusip)
    return valid[:6] if valid else None


def _is_of(row: dict, codes: set[str], names: list[str]) -> bool:
    """Whether a row is about the issuer with these ``codes`` (`_issuer_code`)
    that goes by these ``names``: by the one or the other."""
    return _issuer_code(row["cusip"]) in codes or _13f_issuer_matches(names, row["issuer"])


def rows_of_issuers(rows: list[dict], issuers: dict[str, tuple[set[str], list[str]]]) -> dict[str, list[dict]]:
    """The rows of one list about each of ``issuers``, {key: (codes, names)}, as
    {key: rows} (`_is_of`). A big manager's list has fifty thousand rows, and the
    statements it has filed are about some hundred issuers."""
    near: dict[str, set[str]] = {}            # an issuer's code, or the first word of a name → the issuers to look at
    for key, (codes, names) in issuers.items():
        for sign in {*codes, *(words[0] for n in names if (words := _13f_name(n)[0]))}:
            near.setdefault(sign, set()).add(key)
    found: dict[str, list[dict]] = {}
    for row in rows:
        words = _13f_name(row["issuer"] or "")[0]
        for key in {*near.get(_issuer_code(row["cusip"]) or "", ()), *near.get(words[0] if words else "", ())}:
            if _is_of(row, *issuers[key]):
                found.setdefault(key, []).append(row)
    return found


def _packed(rows: list[dict]) -> bytes:
    return zlib.compress(json.dumps(rows).encode())


def _unpacked(table: dict) -> list[dict]:
    return json.loads(zlib.decompress(table["rows"]))


def _13f_table(filing: dict) -> dict | None:
    """One filing as {accession, rows: its information table's (`_13f_rows`), packed —
    a big manager's has ten thousand, and a run keeps some hundreds of tables until
    it knows every identifier —, period, manager, signed: the name under it, adds:
    whether its cover calls it an amendment that adds holdings, whole: whether it is
    everything the manager holds — no other one reports a part of it (a "combination
    report"), and no position is kept confidential —, includes: the managers whose
    holdings it lists as well, {number in the rows: CIK}}; None when it has no
    table. Raises when a request was lost (`_13f_documents`)."""
    info, primary = _13f_documents(filing["filer_cik"], filing["accession"])
    if not info:
        return None
    period = manager = signed = amends = None
    whole, includes = False, {}
    if primary:
        try:
            proot = ET.fromstring(primary)
            period = sec_client._iso_date(sec_13dg_xml._xml_child(proot, "periodOfReport"))
            manager = sec_13dg_xml._xml_child(proot, "name")
            amends = sec_13dg_xml._xml_child(proot, "amendmentType")
            whole = ((sec_13dg_xml._xml_child(proot, "reportType") or "").upper() == "13F HOLDINGS REPORT"
                     and (sec_13dg_xml._xml_child(proot, "isConfidentialOmitted") or "").lower() not in ("true", "1"))
            for m in proot.findall(".//{*}otherManagers2Info/{*}otherManager2"):
                number, cik = (sec_13dg_xml._xml_child(m, tag) or "" for tag in ("sequenceNumber", "cik"))
                if number.isdigit() and cik.isdigit():
                    includes[int(number)] = _cik10(cik)
            block = proot.find(".//{*}signatureBlock")
            signed = sec_13dg_xml._xml_child(block, "name") if block is not None else None
        except ET.ParseError:
            pass
    if not manager:
        # "Gigafund Management Company, LLC  (CIK 0001713833)" → the name
        manager = re.sub(r"\s*\(CIK[^)]*\)\s*$", "", filing["display_name"]).strip()
    return {"accession": filing["accession"], "rows": _packed(_13f_rows(info)), "period": period,
            "manager": manager, "signed": signed, "adds": (amends or "").upper() == "NEW HOLDINGS",
            "whole": whole, "includes": includes}


def _13f_list(filing: dict) -> dict | None:
    """A manager's list of one quarter as its filings leave it (`_newest`): the
    table of the newest one, and the rows of the one before it too when the newest
    is an amendment that adds holdings. A row added names its own ``accession``.

    Only one marked "NEW HOLDINGS" adds: Berkshire's of 15 May 2024 names the one
    position it had kept confidential. But 9 of 44 marked so state the whole list
    again, with figures corrected — T. Rowe Price Investment Management's for the
    end of 2025 has all 873 securities of the first, 602 of them with another count
    or value —, and adding those would double the list: one that names half of the
    securities before it is the list."""
    read, older = _13f_table(filing), filing.get("before")
    if not older or (read and not read["adds"]):
        return read
    under = _13f_list({**older[0], "before": older[1:]})
    if not read or not under:
        return read or under
    held, new = _unpacked(under), _unpacked(read)
    listed = {r["cusip"] for r in held}
    if 2 * len(listed & {r["cusip"] for r in new}) >= len(listed):
        return read
    return {**under, "rows": _packed([*held, *({**r, "accession": read["accession"]} for r in new)])}


def _per_title(filing: dict, read: dict, rows: list[dict]) -> list[dict]:
    """One manager's ``rows`` about an issuer as its positions, one per title, the
    counts and values of a title's rows added up; ``read``: the list they stand in
    (`_13f_list`). `_cusips` are the numbers a position's rows give, for
    `_tell_apart`."""
    by_class: dict[str, dict] = {}
    for row in rows:
        agg = by_class.setdefault(row["class"] or "", {"shares": 0, "value": 0, "cusips": set()})
        agg["shares"] += row["shares"] or 0
        agg["value"] += row["value"] or 0
        agg["accession"] = row.get("accession") or read["accession"]
        if row["cusip"]:
            agg["cusips"].add(row["cusip"])
    return [{
        "filer_cik":   filing["filer_cik"],
        "filer_name":  read["manager"],
        "signed":      read["signed"],
        "shares":      agg["shares"],
        "value_usd":   agg["value"] or None,
        "share_class": share_class or None,
        "_cusips":     agg["cusips"],
        "period":      read["period"] or filing["file_date"],
        "source_url":  sec_client._filing_index_url(filing["filer_cik"], agg["accession"]),
    } for share_class, agg in by_class.items() if agg["shares"]]


def _tell_apart(positions: list[dict], rows: list[dict], receipts: set[str] = frozenset()) -> None:
    """Put on each of the ``positions`` in one issuer (`_per_title`), which are
    of its ``rows``, whether it is in depositary receipts (`receipt`), whether
    its number says that it is the share of a company abroad itself
    (`foreign_share`), and whether it is no share of the issuer
    (`other_security`).

    Which positions are in depositary receipts, not shares (findings item
    179): the caller divides those by a count of receipts. TSMC's filers hold
    the ADS (874039100, five shares each) and, one of them, the Taiwan share
    itself (Y84629107, "COM") — so it is told per position, by the CUSIP any
    filer titles as a receipt (``receipts``: others known to be one), else by
    the position's own title. The number of a security from abroad begins with
    a letter, and that of a receipt on it, which a bank in the United States
    issues, with a digit: of 55,829 such rows on 428 lists of 2026-09-30 32 say
    "ADR", over the shares of ASML, CRH, Ferrari and Ascendis.
    Likewise which are no shares of the issuer at all (findings item 340):
    Wells Fargo's convertible preferred (949746804) is "PERP PFD CNV A" for 32
    of 36 filers and "CMN" for one. Here most of a CUSIP's rows decide — one
    filer's slip over the common stock's CUSIP must not take every holder's
    shares away — and the position's own title where it has no CUSIP."""
    receipts = {*receipts, *(r["cusip"] for r in rows if r["cusip"] and _RECEIPT_TITLE.search(r["class"] or ""))}
    others = _no_shares(rows)
    for p in positions:
        cs = p.pop("_cusips")
        p["receipt"] = bool(cs & receipts) or bool(_RECEIPT_TITLE.search(p["share_class"] or ""))
        p["foreign_share"] = bool(cs) and all(c[0].isalpha() for c in cs) and not names_a_bundle(p["share_class"])
        p["other_security"] = cs <= others if cs else names_other_security(p["share_class"])


#: A unit as the SEC's list of 13F securities titles it: "UNIT 02/15/2029", "UNIT
#: 99/99/9999". A blank-check company's is one share and a part of a warrant,
#: Carnival's is its share, and each costs about what a share does. PPL's is a
#: contract to buy shares in 2029, paid for with a bond, and no share yet.
_UNIT_TITLE = re.compile(r"\bunits?\b.*\d\d/\d\d/\d{4}", re.I)
#: How far a unit's price may lie from a share's where it is one: a quarter. In
#: 3,324 lists 838 issuers' units lie within it, four of them such contracts all
#: the same (Dominion, Black Hills, Tyson, Essential Utilities), and 77 do not.
_LIKE_A_SHARE = 0.25


def _no_shares(rows: list[dict]) -> set[str]:
    """The CUSIPs that most of ``rows``, those about one issuer, title as another
    security than the share, and those of the units that cost something else than
    the shares beside them (`_UNIT_TITLE`)."""
    of: dict[str, list[dict]] = {}
    for r in rows:
        if r["cusip"]:
            of.setdefault(r["cusip"], []).append(r)
    price = {c: median(each) for c, its in of.items() if (each := [r["value"] / r["shares"] for r in its if r["value"] and r["shares"]])}
    others = {c for c, its in of.items() if 2 * sum(names_other_security(r["class"]) for r in its) > len(its)}
    units = {c for c, its in of.items() if c in price and any(_UNIT_TITLE.search(r["class"] or "") for r in its)}
    shares = [price[c] for c in price.keys() - others - units]
    return others | {c for c in units if shares and not any(abs(price[c] / p - 1) < _LIKE_A_SHARE for p in shares)}


def positions_in(listed: dict, rows: list[dict], receipts: set[str] = frozenset()) -> list[dict]:
    """The manager's positions in one issuer, as `fetch_13f_holders` gives them:
    from the ``rows`` about it on the list ``listed`` (`fetch_13f_list`).
    ``receipts``: the CUSIPs the caller knows to be of depositary receipts."""
    positions = _per_title(listed, listed, rows)
    _tell_apart(positions, rows, receipts)
    return positions


def shares_by_number(rows: list[dict]) -> dict[str, dict]:
    """{a security's number (CUSIP): {"shares", "value_usd", "class"}} of one
    manager's ``rows`` about an issuer, as far as they are of its shares: no
    preferred stock, no warrant, no depositary receipt (`_tell_apart`). For who has to
    tell the issuer's classes apart, which many a list calls "COM" alike; the title
    is the one that names the most shares."""
    receipts = {r["cusip"] for r in rows if r["cusip"] and _RECEIPT_TITLE.search(r["class"] or "")}
    none = receipts | _no_shares(rows)
    said: dict[str, Counter] = {}
    out: dict[str, dict] = {}
    for r in rows:
        if not r["cusip"] or r["cusip"] in none or not r["shares"]:
            continue
        held = out.setdefault(r["cusip"], {"shares": 0, "value_usd": 0})
        held["shares"] += r["shares"]
        held["value_usd"] += r["value"] or 0
        said.setdefault(r["cusip"], Counter())[r["class"] or ""] += r["shares"]
    for number, titles in said.items():
        out[number]["class"] = max(titles, key=lambda t: (titles[t], t))
    return out


#: The first quarter whose lists are XML documents; those before it are text.
_FIRST_XML_QUARTER = "2013-06-30"


def fetch_13f_filings(cik: str, since: str = "") -> dict[str, dict]:
    """The quarterly lists a manager filed itself: {the quarter's last day: the
    filing its list is read in (`_newest`)}, from the quarter on that ends on
    ``since`` or after it, and none that is not XML yet. {} for who files none.
    One request, and one more for each older page of the filer's record that
    reaches so far; raises when one was lost, for a list nobody asked for is not
    a quarter without one."""
    since = max(since, _FIRST_XML_QUARTER)
    try:
        record = sec_client._submissions(cik)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:          # a number EDGAR does not know
            return {}
        raise
    filings = record.get("filings") or {}
    pages = [filings.get("recent") or {},
             *(sec_client._get(f"{sec_client.SUBMISSIONS_URL}/{p['name']}") for p in filings.get("files") or []
               if p.get("name") and (p.get("filingTo") or since) >= since)]
    found: dict[str, dict] = {}
    for page in pages:
        for form, accession, filed, quarter in zip(*(page.get(k) or [] for k in ("form", "accessionNumber", "filingDate", "reportDate"))):
            if form in ("13F-HR", "13F-HR/A") and (quarter or "") >= since:
                found[quarter] = _newest({"accession": accession, "filer_cik": str(int(cik)), "period": quarter,
                                          "file_date": filed, "display_name": record.get("name") or ""}, found.get(quarter))
    return found


def fetch_13f_list(filing: dict, issuers: dict[str, tuple[list[str], list[str]]]) -> dict | None:
    """One manager's list of a quarter (``filing``: of `fetch_13f_filings`) as far
    as it is about ``issuers``, {key: (CUSIPs, names)}: what its cover says
    (`_13f_table`), its ``source_url``, and under ``about`` {key: its rows}. None
    for a filing without a table; raises when a request was lost."""
    read = _13f_list(filing)
    if not read:
        return None
    about = rows_of_issuers(_unpacked(read), {key: ({code for c in cusips if (code := _issuer_code(c))}, names)
                                              for key, (cusips, names) in issuers.items()})
    return {**filing, **{k: v for k, v in read.items() if k != "rows"}, "about": about,
            "source_url": sec_client._filing_index_url(filing["filer_cik"], read["accession"])}


def managers_listing(cusip: str, quarter: str) -> set[str]:
    """Managers (10-digit CIKs) whose list of the ``quarter`` names this security:
    as many as the first page of EDGAR's index gives, a hundred at most. The list
    is due 45 days after the quarter; one of another quarter that was filed in the
    same weeks does not count. Raises when the index did not answer."""
    ended = date.fromisoformat(quarter)
    hits = sec_client.search({"forms": "13F-HR", "dateRange": "custom", "startdt": (ended + timedelta(days=1)).isoformat(),
                              "enddt": (ended + timedelta(days=75)).isoformat(), "q": f'"{cusip}"'})["hits"]["hits"]
    return {_cik10(e["filer_cik"]) for e in map(_13f_entry, hits) if e and e["period"] == quarter}


def _13f_positions(filings: list[dict], tables: dict[str, dict], names: list[str], cusips: list[str]) -> dict:
    """The positions in the issuer the read tables state — one per filer and
    share class — and the CUSIPs they carry: {holders, period, reported: {CUSIP:
    rows}, believed: the CUSIPs to search for, the most reported first}.

    One issuer legitimately has SEVERAL — SpaceX's filers report 84615Q103
    (Class A) and 69608A108 side by side — so a run must NOT lock onto the first
    it sees, or every filer holding another class is silently skipped. The name
    path stays active beside stored CUSIPs, because that is how one under
    another code is learned: a foreign issuer's receipts beside its share,
    SpaceX's second number."""
    issuer_codes = {code for c in cusips if (code := _issuer_code(c))}
    holders: list[dict] = []
    period_seen = None
    its_rows: list[dict] = []
    cusip_filers: dict[str, set] = {}
    for f in filings:
        read = tables.get(f["accession"])
        if not read:
            continue
        rows = [row for row in _unpacked(read) if _is_of(row, issuer_codes, names)]
        its_rows += rows
        for row in rows:
            if row["cusip"]:
                cusip_filers.setdefault(row["cusip"], set()).add(f["filer_cik"])
        held = _per_title(f, read, rows)
        holders += held
        period_seen = period_seen or (read["period"] if held else None)
    _tell_apart(holders, its_rows)
    cusip_counts = Counter(row["cusip"] for row in its_rows if row["cusip"])
    other_cusips = _no_shares(its_rows)
    # A cusip is believed only when INDEPENDENT filers corroborate it: three
    # distinct managers labelling the same security with the company's name.
    # One filer's typo (a mislabelled Zebra row) must not join the union —
    # and unanimity of one is how Palantir's cusip got stamped onto SpaceX.
    # Nor one that is no share of the issuer: whoever holds the common stock is
    # asked for, not whoever holds a preferred issue.
    believed = sorted((c for c, filers in cusip_filers.items() if len(filers) >= 3 and c not in other_cusips),
                      key=lambda c: (-cusip_counts[c], c))
    return {"holders": holders, "period": period_seen, "reported": cusip_counts, "believed": believed}


#: How many identifiers a run searches for before it learns no more: each is a
#: search of its own with a sample of its own. Of 1,207 companies 856 have one to
#: three in 371 managers' tables and Alphabet four; the 15 with more are fund
#: trusts, up to 60 funds under one code (findings item 356).
_13F_IDENTIFIERS = 4


def fetch_13f_holders(company_name: str, known_names: list | None = None,
                      cusips: list[str] | None = None, limit: int = 100,
                      window_days: int = _13F_WINDOW_DAYS,
                      priority_ciks: set[str] | None = None) -> dict:
    """Institutional holders of one issuer, from Form 13F information tables.

    A row is the issuer's when its CUSIP carries the issuer's code — that of a
    CUSIP we know, whatever the class (`_issuer_code`) — or when its free-text
    `nameOfIssuer`, typed by each filing agent, is one of ``known_names``, the
    names the company goes by itself (`_13f_issuer_matches`; never a node's
    aliases, which name brands, relatives and what others are called today).

    **The answer does not depend on which of its CUSIPs is known** (findings
    item 356). One that three filers' tables teach is searched for in the same
    call and the tables are matched again with it, until nothing is learned. A company never
    read is searched by its NAME first, which misses each filer who abbreviates
    it — NVIDIA files SpaceX as "SPACE EXPLORATION TECHN CORP" — and one whose
    class-A CUSIP came from a 13D knows nothing of class B's. Until 2026-12-24
    the caller searched a second time, with one sample for all identifiers that
    the first of them spent. No search is made twice — but one the index did not
    answer is — and no table fetched twice, except one that was lost.

    A filer may hold the issuer in several rows (share classes, lending
    programs): rows aggregate per (filer, share class), shares and value
    summed — several positions per filer, which the caller makes one holding of
    (`sec_shares.one_holding_per_filer`). Each position says whether it is in
    depositary receipts (`receipt`) and whether it is no share of the issuer
    but preferred stock, a warrant or a right (`other_security`). Values are
    dollars (the SEC dropped the report-in-thousands rule in 2023). Percentages are deliberately NOT computed here — the caller divides
    shares by shares outstanding, so every percent in the graph is arithmetic
    on counts rather than a transcribed number.
    """
    names = known_names or [company_name]
    known = sorted({_cik10(c) for c in (priority_ciks or set()) if c})
    ids = sorted(set(cusips or []))
    # The NAME is always among the searches: it is how brand-new CUSIPs are
    # discovered (a filer using a third identifier still spells some name).
    # Without EDGAR's tag, which no table has: "WELLS FARGO & COMPANY/MN" is in none.
    by_name = strip_edgar_tag(company_name)
    searches: dict[str, dict] = {}
    tables: dict[str, dict] = {}
    first_filers: set[str] | None = None
    readings = 0
    while True:
        readings += 1
        queries = [*dict.fromkeys([*ids, by_name])]
        for query in queries:
            if query not in searches or searches[query]["lost"]:
                searches[query] = _13f_search(query, limit, window_days, known, alone=len(queries) == 1)
        asked = [searches[q] for q in queries]
        filings, of_known = _13f_selection(asked, set(known), limit)
        unread = 0
        for f in filings:
            if f["accession"] in tables:
                continue
            try:
                read = _13f_list(f)
            except httpx.HTTPError as exc:       # logged and counted by the client
                log.warning("SEC EDGAR 13F: the filing %s of %s could not be read (%s)",
                            f["accession"], f["display_name"], type(exc).__name__)
                unread += 1
                continue
            if read:
                tables[f["accession"]] = read
        got = _13f_positions(filings, tables, names, ids)
        filers = {h["filer_cik"] for h in got["holders"]}
        first_filers = filers if first_filers is None else first_filers
        learned = [c for c in got["believed"] if c not in ids][:max(0, _13F_IDENTIFIERS - len(ids))]
        if not learned:
            break
        ids = sorted([*ids, *learned])
    seen = sorted((c for c in ids if c in got["reported"]), key=lambda c: (-got["reported"][c], c))
    total = max(s["total"] for s in asked)
    log.info("SEC EDGAR 13F: %d holders of %r from %d filings (%d total on EDGAR; "
             "%d of %d known filers found by CIK; %d reading(s))", len(got["holders"]), company_name,
             len(filings), total, of_known, len(known), readings)
    return {"cusip_seen": seen[0] if seen else (cusips[0] if cusips else None),
            "cusips_seen": sorted(seen),
            "period": got["period"],
            "filings_total": total, "filings_fetched": len(filings),
            # how often it read, and the filers a learned CUSIP brought
            "passes": readings, "extra_filers": len(filers - first_filers),
            # the selection, for the run log (findings item 40)
            "priority_known": len(known), "priority_found": of_known,
            "priority_failed": sum(s["cik_lost"] for s in asked),
            # every search the index did not answer, the relevance sweeps'
            # pages and the by-CIK batches: what makes the run `partial`
            # (findings item 331)
            "searches_failed": sum(s["lost"] for s in asked),
            # ... and every filing a search found whose table did not come: a
            # holder missing for the same reason (findings item 362)
            "tables_failed": unread,
            "holders": got["holders"]}
