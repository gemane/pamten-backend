"""
SEC EDGAR DEF 14A (proxy statement) scraper — POC.

Data source:  https://www.sec.gov
Manual lookup:
  https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&type=DEF+14A&CIK=<cik>

Endpoints used:
  The company is resolved like every SEC scrape: by the CIK the caller holds,
  else by sec_lookup.search_company (tickers file, then EDGAR's indexes).
  GET https://data.sec.gov/submissions/CIK<10-digit-cik>.json
    — filing index to find the most recent DEF 14A accession number
  GET https://www.sec.gov/Archives/edgar/data/<CIK>/<accession>/<primary-doc>.htm
    — HTML of the proxy statement, parsed with BeautifulSoup

Fields returned:
  The "Security Ownership of Certain Beneficial Owners and Management" table,
  read as a grid (findings item 47) — each owner's voting power, from:
    • the table's total-voting-power column ("Total Voting Power", "Percentage
      of Aggregate Voting Power"), or
    • its percent-of-class column, but only when the company has ONE class of
      voting stock: Vanguard's 11.68 % of Ford's common stock is not 11.68 %
      of Ford's votes (the Class B stock carries 40 %).
  A multi-class filing without a voting-power column (Ford, Nike, Comcast)
  states nobody's voting power, and the reader returns none.
  "*" is the proxy's "less than 1 %": no number (`below_one_percent`).

  This data supplements Form 3/4 specifically for companies with dual/multi-class
  share structures where voting power differs from economic ownership.

Rate limits:
  Every request goes through sec_client._response (findings item 42): the pooled
  client and its User-Agent, the 0.12 s spacing, one retry on a stall or a
  429/503, the Archives cache, and the "request lost" log (findings item 45).
  Docs: https://www.sec.gov/os/accessing-edgar-data

Data licence:
  US federal government works — public domain (17 U.S.C. § 105).

How to verify:
  1. Download the DEF 14A filing manually from EDGAR for the target company.
  2. Find the "Security Ownership of Certain Beneficial Owners and Management" table.
  3. Compare the parsed percentages with what the scraper returns for that CIK.

HTML structure varies widely across issuers; the reader is tested against the
2026 proxies of Alphabet, Meta, Berkshire Hathaway, Tesla, Apple, Amazon,
Microsoft, Ford, Nike and Comcast (tests/scraper/fixtures/def14a_*.html).
"""

import logging
import re
import warnings
from collections import Counter
from datetime import date

import httpx
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from app.scraper.countries import _ISO2_COUNTRY
from app.scraper.edge_schema import TABLE_FORMS
from app.scraper.names import without_affiliates
from app.scraper.table_day import paragraphs_before, record_date, table_as_of
from app.share_class import class_letter

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

SUBMISSIONS_URL = "https://data.sec.gov/submissions"
ARCHIVES_URL    = "https://www.sec.gov/Archives/edgar/data"

log = logging.getLogger(__name__)


# ── HTTP helpers ───────────────────────────────────────────────────────────────

# Through the SEC scraper's one request helper (findings item 42). This module
# used to call `httpx.get` itself: a new connection per request (~60 s to set
# up on a host with a dead IPv6 route), no spacing, no retry, no cache — and no
# status check, so a 503 page was parsed as the proxy statement and reported
# "Could not locate beneficial ownership table". `_response` raises on any
# error status; the callers turn that into their `error` result.
def _get(url: str, **params) -> httpx.Response:
    from app.scraper.sec_client import _response
    return _response(url, params or None)


def _get_json(url: str) -> dict:
    return _get(url).json()


# ── EDGAR filing lookup ────────────────────────────────────────────────────────

def _search_recent_for_def14a(recent: dict) -> tuple[str, str, str] | None:
    """Scan a 'recent' filings dict for the most recent DEF 14A.
    Returns (accession_no_dashes, primary_doc_filename, filing_date) or None.
    """
    forms   = recent.get("form", [])
    accnums = recent.get("accessionNumber", [])
    docs    = recent.get("primaryDocument", [])
    dates   = recent.get("filingDate", [])

    for form, acc, doc, filed in zip(forms, accnums, docs, dates):
        if form == "DEF 14A" and doc:
            return acc.replace("-", ""), doc, filed
    return None


# How old a proxy statement can be before we consider it stale (years)
_MAX_FILING_AGE_YEARS = 4


def _is_recent(filing_date: str, today: date | None = None) -> bool:
    """Return True if the filing is recent enough to be useful.

    Counted from today (findings item 48): the cut-off was written as
    `2026 - 4`, so from 2027 on the window would have stopped moving and a
    proxy from 2022 would still count as recent."""
    try:
        year = int(filing_date[:4])
    except (ValueError, TypeError):
        return False
    return year >= (today or date.today()).year - _MAX_FILING_AGE_YEARS


def find_latest_def14a(company_name: str, cik: str | None = None) -> tuple[str, str, str, str] | None:
    """The company's most recent DEF 14A: (cik, accession_no_dashes, primary_doc,
    filing_date), or None when it files none.

    The company is resolved like every SEC scrape (findings item 47): the CIK
    the caller holds, else `sec_lookup.search_company`. This module used to ask
    browse-edgar's name search, which matches the start of the registered
    name — "Amazon.com" never found AMAZON COM INC."""
    from app.scraper.sec_client import _filer_record
    from app.scraper.sec_lookup import search_company
    if not cik:
        company = search_company(company_name)
        if not company:
            return None
        cik = company["cik"]
    cik = str(cik).zfill(10)
    try:
        sub = _filer_record(cik, _get_json)      # the one read path for a filer's record
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise
    filing = _search_recent_for_def14a(sub.get("filings", {}).get("recent", {}))
    return (cik, *filing) if filing else None


# ── The ownership table, read as a grid (findings item 47) ───────────────────
#
# The old reader guessed by position — "the last non-empty cell", "the first
# decimal number" — and read "*" as 0.4. On Alphabet's 2026 proxy that gave
# Pichai, Porat, Hennessy and Shriram 0.4 % (the filing says "less than 1 %"),
# and Robin L. Washington, who holds no shares, 92.2 %: the Class B column of
# the next row, "All executive officers and directors as a group". It picked a
# defined-terms table at Nike and a director's biography at Comcast. Now each
# table is expanded into columns (colspan and rowspan), the header rows name
# the columns, and every value is read from under its header.

_ZERO_WIDTH = ("\u200b", "\ufeff")
_SUPERSCRIPTS = "¹²³⁴⁵⁶⁷⁸⁹⁰"

_VALUE = re.compile(r"^[\s\d.,%*—–\-/()" + _SUPERSCRIPTS + r"]+$")
#: … and one that is a number of shares
_COUNT = re.compile(r"^\s*(\d{1,3}(?:,\d{3})+|\d{4,})(?![\d.,%])")
# "beneficial owner" but not "Beneficial Ownership": Microsoft's director table
# spans that heading over its figures, and as the name column it hid them all
_NAME_HEADER = re.compile(r"\bname\b|beneficial owner\b", re.IGNORECASE)
#: … and in the plural, where nothing says it in the singular: Skyworks' "Names
#: and Addresses of Beneficial Owners", V.F.'s "Beneficial Owners of Common
#: Stock" (findings item 384)
_NAMES_HEADER = re.compile(r"\bnames\b|beneficial\s+owners\b", re.IGNORECASE)
#: a column of the votes: "Voting Power", "Percentage of Aggregate Voting Power"
#: — and the headings without the word "power" (findings item 384): "Total
#: Voting %†" (Cloudflare, Okta, Eventbrite), "Voting %" (Carvana, Seer),
#: "Percent (%) of Votes (All Classes)" (Expedia), "% of Total Vote"
#: (QuantumScape), "Percentage of Total Votes" (First Citizens). Read as a
#: percent of the class left of it, a founder's votes were lost — and stood as
#: the stake where they were the larger figure (Renren's Joseph Chen: 48.7 % of
#: the votes, 33.4 % of the shares). Not "Percent of Class of Voting Common
#: Stock" (Customers Bancorp) or "Voting Shares … Class A %" (Alphabet): the
#: class that votes is a class; nor "Non-Voting %"
_VOTING = re.compile(r"voting\s+(?:power|interest)"
                     r"|(?<!non-)(?<!non )\bvoting\s*[†‡*]*\s*(?:%|percent)"
                     r"|(?:%|percent(?:age)?)\s*(?:\(%\)\s*)?of\s+(?:the\s+)?(?:(?:total|aggregate|combined|all)\s+)?votes?\b"
                     r"(?!\s+cast)", re.IGNORECASE)
_VOTING_TOTAL = re.compile(r"total|aggregate|combined|all classes", re.IGNORECASE)
_PERCENT = re.compile(r"percent|%", re.IGNORECASE)
_OWNED = re.compile(r"beneficial|owned|ownership|outstanding|to be voted", re.IGNORECASE)
#: a percent that is no percent of a class: the votes a director nominee got
#: last year. NovaGold's nominee table ("Name, Province … | Age | … | 2025 AGM
#: Votes in Favor (%) | Meets Share Ownership Guidelines") read as an ownership
#: table gave every director 85–99 % of the company (findings item 117). Nor is
#: how far a director meets the company's own rule about holding shares:
#: Sensata's "% Shareholding Guideline Achieved", ARRIS's "% of Share Holding
#: Requirement Met" (61.01 % for Andrew Barron, findings item 384)
_NOT_A_STAKE = re.compile(r"votes?\s+(in\s+favou?r|for\b|cast\b|withheld)|\bAGM\b|\battendance\b"
                          r"|\bguidelines?\b|\brequirements?\b|\bachieved\b|\btarget\b", re.IGNORECASE)
#: A figure a header states is no percent sign of its own: the section heading
#: "More than 5% owners:" stood in the class column of United States
#: Antimony's table and read as a percent column (findings item 117). Only the
#: FIGURE is set aside, not the header: "Percentage (* Less than 1%)" — the
#: commonest note on a percent column — is one, and with every header that
#: states a figure refused, Whirlpool's director table read no row and no
#: record date; the statements pass then began at the filing day instead and
#: lost a 13D filed between the two (findings item 142). A figure in words is
#: one too: "Greater than Five Percent Holders" heads the names of a table of
#: purchased shares (Monte Rosa Therapeutics, findings item 384).
_FIGURE_PERCENT = re.compile(r"\d[\d.,]*\s*(?:%|percent\b)|\b(?:five|ten)\s+percent\b", re.IGNORECASE)


def _is_percent_header(text: str) -> bool:
    """A header cell that heads a percent-of-class column: it says percent
    beside any figure it states, and is no vote count."""
    return bool(_PERCENT.search(_FIGURE_PERCENT.sub(" ", text))) and not _NOT_A_STAKE.search(text)


#: the column that names each row's class: "Title of Class", "Class of Stock",
#: "Title of Series" (Liberty Media)
_CLASS_COLUMN = re.compile(r"\btitle\s+of\s+(class|securit|series)|\bclass\s+of\s+(stock|shares|securities)\b",
                           re.IGNORECASE)
#: what a name cell is when it continues the holder above it instead of naming
#: a new one: "c/o Liberty Global Ltd.", "Clarendon House, 2 Church Street",
#: "Executive Vice President &", "Director"
_CONTINUES = re.compile(
    r"^c/o\b|[&,]$|^(executive|senior|chief|vice|director|officer|president|chairman|chairwoman|chair"
    r"|general\s+counsel|counsel|secretary|treasurer|founder)\b", re.IGNORECASE)
#: a class cell that is one word: "Common", "Preferred" (Bancroft Fund)
_BARE_KIND = re.compile(r"^(common|preferred|ordinary)$", re.IGNORECASE)
# A second voting class named anywhere in the filing (findings item 47): all
# six multi-class 2026 proxies probed say "Class B common stock" / "Class B
# Stock"; none of the four single-class ones does.
_MULTI_CLASS = re.compile(
    r"\bclass\s+[b-c]\b[^.]{0,40}?\b(common|stock|shares|ordinary)|\bseries\s+b\s+common",
    re.IGNORECASE)
# Rows that are not an owner: section headings and the group total — and the
# sub-rows a table prints under one holder (findings item 168). Figma's and
# Reddit's 2026 proxies split the founder's entry in three: "Dylan Field |
# 65.8", "Shares subject to voting proxy | 32.3", "Total | 98.1". The second
# line is another holder's shares, named in its own row further down
# (Wu-Wallace Family Trust 32.3; Advance 83.5 + Tencent 7.4 = Reddit's 89.7),
# the third the sum of the two: read as holders they made a Class B of 228 %
# at Figma and 285 % at Reddit. "Total" only alone in its cell — TotalEnergies
# SE is a holder.
_NOT_AN_OWNER = re.compile(
    r"as a group|^all (current )?(executive|directors|named)|^(named )?executive officers"
    r"|^directors\b|^neos?\b|\b5\s*% (share|stock|security)holders|^other\b"
    r"|^(sub-?)?total$|^shares\s+subject\s+to\b",
    re.IGNORECASE)

# Street address appended to a person/entity name in some filings (e.g. Amazon).
# Cut from the FIRST number of a run — "717 5 th Avenue" (the ordinal's "th"
# set apart by a superscript tag) was cut at " 5 th" and left "Slate Path
# Capital LP 717", a name no statement and no registrant matched, so the 11.7 %
# holder of Wolfspeed was not written at all — and from "P.O. Box", whose
# number came after the words: "Capital Ventures International P.O. Box"
# (findings item 164)
_ADDRESS_RE = re.compile(r"\s+(?:\d+(?:\s+\d+)*\s+[A-Za-z]|(?i:P\.?\s?O\.?\s+Box)\b)")
# Footnote references like (1), (2), and superscript ones
_FOOTNOTE_RE = re.compile(r"\s*\(\d+\)|[" + _SUPERSCRIPTS + r"]+")


def _cell_text(cell) -> str:
    text = cell.get_text(" ", strip=True).replace("\xa0", " ")
    for z in _ZERO_WIDTH:
        text = text.replace(z, "")
    return re.sub(r"\s+", " ", text).strip()


def _span(cell, attr: str) -> int:
    digits = re.sub(r"\D", "", str(cell.get(attr, 1)))
    return max(1, int(digits)) if digits else 1


def _grid(table) -> list[list[tuple[int, int, str]]]:
    """The table's rows as (first column, column after the last, text) for each
    non-empty cell, with colspan and rowspan expanded. A rowspan cell's text
    belongs to its first row only, so a person's second row (Berkshire's
    Class B line) has no name and continues the person above."""
    taken: set[tuple[int, int]] = set()
    rows: list[list[tuple[int, int, str]]] = []
    for ri, tr in enumerate(table.find_all("tr")):
        if tr.find_parent("table") is not table:
            continue          # a nested table's row
        col, out = 0, []
        for cell in tr.find_all(["td", "th"], recursive=False):
            while (ri, col) in taken:
                col += 1
            width, height = _span(cell, "colspan"), _span(cell, "rowspan")
            for r in range(1, height):
                for k in range(col, col + width):
                    taken.add((ri + r, k))
            text = _cell_text(cell)
            if text:
                out.append((col, col + width, text))
            col += width
        rows.append(out)
    return rows


def _overlaps(cell: tuple[int, int, str], column: tuple[int, int, str]) -> bool:
    return cell[0] < column[1] and cell[1] > column[0]


#: "Entities affiliated with BlackRock, Inc." → "BlackRock, Inc.", in every
#: wording 944 proxies use (findings item 347): "Entities associated with"
#: (Verastem, Marqeta, Grove), "Entities and individuals affiliated with" (Yext),
#: "Investment funds affiliated with The Carlyle Group", "Funds advised by Apax
#: Partners", "Investment Funds managed by NGP". With the words left on, a holder
#: is found nowhere.
_AFFILIATED_PREFIX = re.compile(
    r"^(?:certain\s+)?(?:investment\s+)?(?:entities|funds|persons|individuals)"
    r"(?:\s+and\s+(?:entities|funds|persons|individuals))?"
    r"\s+(?:(?:affiliated|associated)\s+with|(?:managed|advised)\s+by)\s+", re.IGNORECASE)


def _clean_name(text: str) -> str:
    """A cell's name without its footnotes and the address that follows it. The
    name itself may begin with a number: "Entities affiliated with 683 Capital
    Management LLC" was cut at the "683" and named nobody, and Mereo BioPharma's
    table then ended the 8.18 % it states (findings item 347)."""
    name = _FOOTNOTE_RE.sub("", text).strip()
    prefix = _AFFILIATED_PREFIX.match(name)
    return _before_street(_ADDRESS_RE, name, prefix.end() if prefix else 0).strip(" ,")


def _before_street(street: re.Pattern, name: str, begin: int = 0) -> str:
    """The name up to the street ``street`` finds behind it. A number inside
    the name is none (findings item 387): "Fund 1 Investments, LLC" (10.2 % of
    Genesco), "MA 1994 B Shares, L.P." (Carnival) and "Shopify Strategic
    Holdings 3 LLC" (18.8 % of Klaviyo's Class B) were "Fund", "MA" and "Shopify
    Strategic Holdings", names nobody bears. It is the name's own where the
    first legal form of the text stands within three words behind it, and a
    footnote's behind a person ("Warren E. Buffett 2 Berkshire Hathaway Inc.")."""
    from app.scraper.mapper import is_person_name
    for m in street.finditer(name, begin):
        before = name[:m.start()]
        if (_NUMBER_IN_NAME.match(name, m.start()) and not _FORM_IN_NAME.search(before)
                and (before.endswith("Series") or not is_person_name(before))):
            continue
        return before
    return name


def _parse_pct(text: str | None) -> tuple[float | None, bool]:
    """A voting-power cell → (percent, below_one_percent).

    "27.4", "19.8 %", "30.2 (2)", "33 1/3%" → the number; "*" (the proxies'
    "less than 1 %") → (None, True), never a made-up figure; "—", "" → (None,
    False). A figure set apart by its tags ("6. 6": ETHZilla) is one, and a
    count's cell may hold its percent in brackets — "538,694 (55.9%)" under
    "Shares (%)" (Graham Holdings, findings item 384)."""
    if not text:
        return None, False
    t = _FOOTNOTE_RE.sub("", text).replace("%", "").replace(",", "").strip()
    if t.startswith("*") or t.startswith("<"):
        return None, True
    t = re.sub(r"(?<=\d)\.\s+(?=\d)", ".", t)
    m = re.match(r"^(\d+(?:\.\d+)?)(?:\s+(\d+)/(\d+))?$", t)
    if not m:
        m = re.search(r"\(\s*(\d{1,3}(?:\.\d+)?)\s*%\s*\)", text)
        return (float(m.group(1)) if m and float(m.group(1)) <= 100 else None), False
    value = float(m.group(1))
    if m.group(2) and int(m.group(3)):
        value += int(m.group(2)) / int(m.group(3))
    return (round(value, 2) if 0.0 <= value <= 100.0 else None), False


#: a percent column that says of what: "Percentage of Class", "% of Common
#: Stock", "Percent of Shares Outstanding" — an ownership table's own words
_OF_THE_CLASS = re.compile(r"(percent(age)?|%)\s+of\s+(the\s+)?(class|common|shares|outstanding)", re.IGNORECASE)
#: … of the class by name. "Percentage of Shares Outstanding" also heads the
#: overhang table of an equity-plan proposal ("Outstanding stock options",
#: "Shares available for awards": Hain Celestial, Simulations Plus)
_OF_THE_CLASS_BY_NAME = re.compile(r"(percent(age)?|%)\s+of\s+(the\s+)?(class|common\s+(stock|shares))", re.IGNORECASE)
_HELD = re.compile(r"beneficial|\bowned\b", re.IGNORECASE)
#: a column of share counts: "Number of Common Shares", "Shares"
_SHARE_COUNT_HEADER = re.compile(r"\bshares\b", re.IGNORECASE)
#: what heads a names column that does not say so: the table's day, alone
_DAY_HEADER = re.compile(r"^\s*as\s+of\s+[A-Z][a-z]{2,8}\.?\s+\d{1,2},?\s+\d{4}\s*$", re.IGNORECASE)


def _counts_and_percent_of_class(header: list) -> bool:
    """A share-count column beside a percent column that says of what."""
    return (any(_OF_THE_CLASS.search(c[2]) for c in header)
            and any(_SHARE_COUNT_HEADER.search(c[2]) and not _PERCENT.search(c[2]) for c in header))


def _says_ownership(header: list) -> bool:
    """The header's own words for an ownership table: "beneficial", "owned",
    "outstanding" … — or a share count beside a percent that says it is of
    the class (findings item 334): The New York Times' "Name and Address |
    Shares of Class A Stock | Percent of Class A Stock" has none of the words.
    The count is needed: a fund's "Name of Board Member | Companies | Title of
    Class | Value of Securities | Percent of Class" lists what a trustee holds
    of OTHER companies (Nuveen, Ellsworth)."""
    return bool(_OWNED.search(" ".join(c[2] for c in header))) or _counts_and_percent_of_class(header)


def _heads_a_figure(text: str) -> bool:
    """A header cell over a count or a percent."""
    return bool(_PERCENT.search(text) or _SHARE_COUNT_HEADER.search(text) or _VOTING.search(text))


def _name_columns(header: list) -> list[tuple[int, int, str]]:
    """The header cells over the holders' names: those that say "Name" or
    "Beneficial Owner" — and, where none does, the first column of a table
    whose other columns are a share count and a percent of the class, when
    that column is headed by the table's day or by nothing (findings item 334).

    Franklin Covey's table reads "As of November 30, 2026 | Number of Common
    Shares | Percentage of Class": no "Name" and none of the ownership words,
    so it was no ownership table to the reader — in the proxy of 2025 and in
    that of 2026. Nothing was read, no row stood uncovered, and BlackRock (8.7 %
    in the table), whose newest statement was by then older than the 410 days
    the pass reads without a row asking, left the graph in the rebuild of
    2026-12-22. Humana's is "(nothing) | Number of Shares | Percent of Class
    Outstanding", Activision's "(nothing) | Shares … Beneficially Owned |
    Percent of Outstanding Shares".

    Without a "Name" the percent must name the class ("of Class", "of Common
    Stock"), or the header say "beneficially"/"owned": "Shares | Weighted
    Average Exercise Price | Percentage of Shares Outstanding" is the overhang
    table of an equity-plan proposal, its rows "Outstanding stock options"."""
    names = [c for c in header if _NAME_HEADER.search(c[2])]
    if names or not header:
        return names
    # a cell over the names alone: the table's title ("Security Ownership of
    # Certain Beneficial Owners") lies over its figures too
    names = [c for c in header if _NAMES_HEADER.search(c[2]) and not _PERCENT.search(c[2])
             and not any(o is not c and _overlaps(o, c) and _heads_a_figure(o[2]) for o in header)]
    if names:
        return names
    if not _counts_and_percent_of_class(header):
        return []
    if not (any(_OF_THE_CLASS_BY_NAME.search(c[2]) for c in header) or any(_HELD.search(c[2]) for c in header)):
        return []
    first = min(header, key=lambda c: c[0])
    if first[0] == 0:
        return [first] if _DAY_HEADER.match(first[2]) else []
    return [(0, first[0], "")]            # nothing stands over the names


#: how many rows of a table are looked at for its first holder
_HEADING_ROWS = 12


def _first_data_row(grid) -> int | None:
    """Index of the first row with a name cell and a value right of it.

    The name cell is the row's first cell that is no value — not the row's
    first cell: Whirlpool's 5 % holders table opens every row with the day the
    Schedule 13G was filed ("4/5/2024 | BlackRock, Inc. … | 6,226,160 |
    11.01 %"), and with the date taken for the name's place the table had no
    data row at all (findings item 143).

    Looked for in the first twelve rows that hold anything: Hut 8 and TaskUs
    space their headings with as many empty rows (findings item 384)."""
    filled = 0
    for i, row in enumerate(grid):
        if not row:
            continue
        filled += 1
        if filled > _HEADING_ROWS:
            return None
        k = next((j for j, c in enumerate(row) if not _VALUE.match(c[2])), None)
        # a figure has a digit: Skydance's header row "Name of Beneficial
        # Owner | Shares | % | Shares | %" is no data row (findings item 86),
        # nor is "Name of Beneficial Owner | Number | % (1)" (TWFG, item 384):
        # a footnote's mark is no figure
        if k is not None and any(c[0] >= row[k][1] and _VALUE.match(c[2])
                                 and re.search(r"\d", _FOOTNOTE_RE.sub("", c[2])) for c in row[k + 1:]):
            return i
    return None


# ── A table whose heading does not say what it is (findings item 384) ────────
#
# The reader asked the HEADING for a names column ("Name", "Beneficial Owner")
# and for a word of ownership, and gave the table up without them: 80 of the 724
# proxies filed in the year and a half before 2026-12-25 gave no row, and 72 of
# those state a holder of 5 % or more. Ralph Lauren's own table was one: nothing
# stands over the names, so the man who holds 100 % of the Class B stock and
# 85.5 % of the votes was in no graph. So were Roku's, Okta's and First Solar's;
# Cloudflare writes a section line there ("Named Executive Officers and
# Directors:"), NOV "5% Owners"; Citizens Financial's "Name | Total | %" and
# Astronics' "Name & Address of Owner | Number | Percentage" have no word of
# ownership. What the table HOLDS says it as well (`_lists_holders`), and the
# names stand where its rows begin (`_names_by_position`).
#
# Narrow on purpose: with wider rules the reader took the overhang table of an
# equity-plan proposal and a fund trustee's list of other companies for
# ownership tables (findings item 334).

#: small capitals, each word in two tags: "N AME AND A DDRESS OF B ENEFICIAL
#: O WNER" (Wendy's) — not the letter of a class: "CLASS A AND CLASS B STOCK"
_SMALL_CAPITALS = re.compile(r"(?<!CLASS )(?<!SERIES )\b([A-Z]) (?=[A-Z]{2,})")


def _unspaced(text: str) -> str:
    """A heading in small capitals with its words put together again — two of
    them at least: a lone capital may be a word."""
    return _SMALL_CAPITALS.sub(r"\1", text) if len(_SMALL_CAPITALS.findall(text)) >= 2 else text


def _is_section_line(row: list) -> bool:
    """One line over a group of holders — "5% Stockholders:", "Named Executive
    Officers and Directors" — that heads no column: alone on its row, and no
    word of a holding, a percent, the votes or a class. EchoStar's "Class A
    Common Stock:" is no such line: it says which class the rows below are of."""
    if len(row) != 1 or _VALUE.match(row[0][2]):
        return False
    text = _FIGURE_PERCENT.sub(" ", row[0][2])
    return not (_NAME_HEADER.search(text) or _HELD.search(text) or _PERCENT.search(text)
                or _VOTING.search(text) or _security(text))


#: the share count of a row, with its footnote's mark: "12,477,080", "73,107 2"
_SHARE_COUNT = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\s*\(\w{1,2}\)|\s+\w{1,2})*$")
#: a line only an ownership table has: "5% Stockholders:", "Beneficial Owners of
#: 5% or More", "Principal Stockholders" …
_HOLDERS_LINE = re.compile(r"(?:5|five)\s*(?:%|percent)[^.]{0,45}?(?:holders?|owners?)\b"
                           r"|(?:holders?|owners?)\b[^.]{0,30}?(?:5|five)\s*(?:%|percent)"
                           r"|^principal\s+(?:stock|share|unit|security)\s?holders?", re.IGNORECASE)
#: … and the row every one of them ends with
_GROUP_ROW = re.compile(r"\bas\s+a\s+group\b", re.IGNORECASE)
#: the 5 % holders' addresses are asked for by the rule that asks for the table
#: (Regulation S-K, Item 403): Hurco's heading is "Name and Address", no more
_NAME_AND_ADDRESS = re.compile(r"\bnames?\s+(?:and|&)\s+address", re.IGNORECASE)
_BENEFICIAL = re.compile(r"\bbeneficial", re.IGNORECASE)
#: the asset managers that are among the 5 % holders of most companies: two of
#: them in one table's first column are holders of its company
_LARGE_MANAGERS = re.compile(r"\b(black\s?rock|vanguard|fmr|fidelity|state street|dimensional fund|wellington management"
                             r"|t\. rowe price|capital (?:world|research|international)|jpmorgan|invesco|geode)\b", re.IGNORECASE)


def _lists_holders(grid: list, first: int, header: list) -> bool:
    """What a table holds says that it lists the company's holders: share
    counts beside a percent — and "beneficial" or the votes over them, a line
    or a row only an ownership table has, or two of the large asset managers by
    name. "Owned" alone is no sign: "Shares Owned | Percent Vested"."""
    first_cells = [r[0][2] for r in grid if r]
    return (any(_SHARE_COUNT.match(c[2]) for r in grid[first:] for c in r[1:])
            and (any(_is_percent_header(c[2]) for c in header) or bool(_percents_by_cell(header, grid[first:], 0)))
            and (any(_BENEFICIAL.search(c[2]) or _VOTING.search(c[2]) or _NAME_AND_ADDRESS.search(c[2]) for c in header)
                 or any(_GROUP_ROW.search(t) or (len(t) < 140 and _HOLDERS_LINE.search(t)) for t in first_cells)
                 or len({re.sub(r"\s", "", m.group(1).lower()) for t in first_cells
                         for m in [_LARGE_MANAGERS.search(t)] if m}) >= 2))


def _names_by_position(grid: list, first: int) -> list[tuple[int, int, str]]:
    """The names column of a table that heads none: where most of its rows
    begin — past a column that names the security ("Common Stock | Frank
    Cotroneo …": interclick) — up to their first figure."""
    begins, figures = [], []
    for row in grid[first:]:
        name = next((c for c in row if not _VALUE.match(c[2]) and not _security(c[2])), None)
        figure = next((c[0] for c in row if name and c[0] >= name[1] and _VALUE.match(c[2])), None)
        if figure is not None:
            begins.append(name[0])
            figures.append((name[0], figure))
    if not begins:
        return []
    begin = Counter(begins).most_common(1)[0][0]
    return [(begin, min(f for b, f in figures if b == begin), "")]


def _heading(grid: list, first: int) -> tuple[list, list]:
    """(the heading's cells, the names column) of an ownership table — by the
    heading's own words, else by what the table holds; no names column for any
    other table."""
    header = [c for row in grid[:first] if not _is_section_line(row) for c in row]
    names = _name_columns(header)
    if names and _says_ownership(header):
        return header, names
    if not _lists_holders(grid, first, header):
        return header, []
    return header, names or _names_by_position(grid, first)


def _read_table(table, single_class: bool) -> dict | None:
    """One ownership table → {"basis", "owners": [...]}, or None when it is not
    an ownership table or states no voting power."""
    grid = _grid(table)
    first = _first_data_row(grid)
    if first is None:
        return None
    header = [c for row in grid[:first] for c in row]
    names = _name_columns(header)
    voting = [c for c in header if _VOTING.search(c[2])]
    percent = [c for c in header if _PERCENT.search(c[2]) and not _VOTING.search(c[2])]
    if not names:
        # nothing heads the names: read by the row reader (findings item 384)
        return _voting_of_rows(_holder_rows(table), single_class)
    if voting:
        column = ([c for c in voting if _VOTING_TOTAL.search(c[2])] or voting)[0]
        basis = "voting power"
    elif percent and single_class and _says_ownership(header):
        column, basis = percent[0], "percent of class (one voting class)"
    else:
        return _voting_of_rows(_holder_rows(table), single_class)      # … or nothing says ownership

    name_col = names[0]
    owners: list[dict] = []
    current: dict | None = None
    for row in grid[first:]:
        if not row:
            continue
        name_cell = next((c for c in row if _overlaps(c, name_col) and not _VALUE.match(c[2])), None)
        values = [c[2] for c in row if c[0] >= name_col[1] and _overlaps(c, column)]
        has_data = any(c[0] >= name_col[1] and _VALUE.match(c[2]) for c in row)
        if name_cell is not None:
            name = _clean_name(name_cell[2])
            if not name or _NOT_AN_OWNER.search(name) or not has_data:
                current = None        # a section heading or the group total
                continue
            current = {"name": name, "cell": None}
            owners.append(current)
        if current is not None and values and current["cell"] is None:
            current["cell"] = " ".join(values)
    out = []
    for o in owners:
        pct, below = _parse_pct(o["cell"])
        out.append({"name": o["name"], "voting_power_pct": pct, "below_one_percent": below})
    return {"basis": basis, "column": column[2], "owners": out}


def _voting_of_rows(rows: list[dict] | None, single_class: bool) -> dict | None:
    """`_read_table`'s result from the row reader's rows, for a table whose
    heading does not say what it is — Ralph Lauren's "% | Voting Power of Total
    Common Stock %", the names under nothing. The owners it states a figure
    for; one "below 1 %" (`*`) has none and is left out."""
    stakes = [(r["name"], holder_stake(r["columns"], r["several_classes"], r.get("only_vote")))
              for r in rows or [] if r.get("columns")]
    voting = [(n, s["voting_power_pct"]) for n, s in stakes if s["voting_power_pct"] is not None]
    if not voting and not single_class:
        return None
    figures = voting or [(n, s["stake_pct"]) for n, s in stakes if s["stake_pct"] is not None]
    return {"basis": "voting power" if voting else "percent of class (one voting class)",
            "column": "read by its rows",
            "owners": [{"name": n, "voting_power_pct": p, "below_one_percent": False} for n, p in figures]}


def read_ownership_tables(html: str) -> dict:
    """Every owner's voting power from a proxy statement's HTML.

    {"share_class_structure": "multi_class" | "single_class",
     "basis": [...], "owners": [{"name", "voting_power_pct", "below_one_percent"}]}
    An owner listed twice (Tesla lists Musk as a 5 % holder and as an officer)
    is kept once, with the first figure."""
    soup = BeautifulSoup(html, "lxml")
    single_class = not _MULTI_CLASS.search(soup.get_text(" "))
    owners: list[dict] = []
    seen: set[str] = set()
    bases: list[str] = []
    for table in soup.find_all("table"):
        read = _read_table(table, single_class)
        if not read or not read["owners"]:
            continue
        bases.append(f"{read['basis']}: {read['column']}")
        for o in read["owners"]:
            if o["name"] not in seen:
                seen.add(o["name"])
                owners.append(o)
    return {"share_class_structure": "single_class" if single_class else "multi_class",
            "basis": bases, "owners": owners}


# ── Every holder the table names (findings item 99) ─────────────────────────
#
# The voting-power reader above keeps a table only when it states voting power.
# Whether a Schedule 13D/G holder is still a 5 % holder needs every name the
# issuer's table lists, whatever its columns: the 5 % holders section and the
# directors and officers. A name with a trailing footnote number ("BlackRock,
# Inc. 3" on DaVita's 2026 proxy) is cut at it.

_TRAILING_NOTE = re.compile(r"[\s,]+\d{1,2}(\s*,\s*\d{1,2})*$|\s*\(\s*\d{1,2}\s*\)")
#: proxies that name a group by its controlling person add these words
_GROUP_WORDS = re.compile(r"\s+(and|&)\s+(certain\s+)?(affiliated|related)\s+(entities|parties|persons)\b.*$",
                          re.IGNORECASE)
#: the holder's postal address, begun in the name's own cell: "John C. Malone
#: c/o Liberty Media Corporation". No group — the stake is the person's own —
#: and often all that is left of it once the street is cut: "Patrick W. Galley
#: c/o 360 South Rosemary Avenue" (RiverNorth, findings item 152)
_CARE_OF = re.compile(r"\s+c/o(\s+.*)?$", re.IGNORECASE)
#: a row's number in front of its holder: "1 The Vanguard Group (1)"
_ROW_NUMBER = re.compile(r"^(\d{1,2})[.)]?\s+(?=\D)")


def holder_name(text: str) -> str:
    """A table's owner cell → the holder's name: footnotes, an appended
    address, "and affiliated entities" and "c/o …" cut ("Warren E. Buffett and
    affiliated entities" → "Warren E. Buffett"; "John C. Malone c/o Liberty
    Media Corporation" → "John C. Malone")."""
    name = _clean_name(text)
    name = _CARE_OF.sub("", _GROUP_WORDS.sub("", name))
    return _TRAILING_NOTE.sub("", name).strip(" ,")  # "(5 )", " 3", " 2, 4"


_PERCENT_CELL = re.compile(r"^\d[\d.,]*\s*%$")
_FIGURE_CELL = re.compile(r"^\d{1,3}(?:\.\d+)?$")
#: the header a percent column gets that stands under no header cell
_UNHEADED_PERCENT = "Percent"


def _states_percent(rows: list, column: tuple[int, int, str]) -> bool:
    """A column whose figures are percents by their own cells: a "%" in the
    figure's cell or in the cell right of it ("30.3 | %")."""
    for row in rows:
        cells = [c for c in row if _overlaps(c, column)]
        if not any(re.search(r"\d", c[2]) for c in cells):
            continue
        if any("%" in c[2] for c in cells) or any(c[0] == column[1] and c[2].strip() == "%" for c in row):
            return True
    return False


def _percents_by_cell(header: list, rows: list, right_of: int) -> list[tuple[int, int, str]]:
    """The one column under no header cell whose cells say that it is a
    percent — "10.0%", or "11.6 | %" (Roper) — on two rows at least. One only:
    a second would need a header to say which percent is which."""
    spans: Counter = Counter()
    for row in rows:
        signs = {c[0] for c in row if c[2].strip() == "%"}
        for c in row:
            if (c[0] >= right_of and (_PERCENT_CELL.match(c[2]) or (_FIGURE_CELL.match(c[2]) and c[1] in signs))
                    and not any(_overlaps(c, h) for h in header)):
                spans[(c[0], c[1])] += 1
    if len(spans) == 1:
        (span, count), = spans.items()
        if count >= 2:
            return [(span[0], span[1], _UNHEADED_PERCENT)]
    return []


def _a_column_per_class(column: tuple[int, int, str], heading: list) -> list[tuple[int, int, str]]:
    """The columns under one percent heading that spans several: News Corp's
    "Percent of Class" over "Non-Voting Class A Common Stock | Voting Class B
    Common Stock", Comcast's and Zillow's over a class each (findings item
    384). Read as one column, the figures of a row were joined ("0.03 100")
    and stated nothing. The column itself where the heading spans none."""
    below: list = []
    start = next((i for i, row in enumerate(heading) if column in row), len(heading))
    for row in heading[start + 1:]:
        inside = [c for c in row if c[0] >= column[0] and c[1] <= column[1]]
        if len(inside) >= 2:
            below = inside
    return below or [column]


def _percent_columns(header: list, rows: list, name_col: tuple[int, int, str],
                     heading: list | None = None) -> list[tuple[int, int, str]]:
    """The table's percent columns, by their header (`heading`: its rows, for a
    header that spans a column per class) — and where the header does not say
    it, by the cells (findings items 139 and 144):

    * a voting-power column headed without "percent" or "%": Liberty Global's
      "Voting Power" (John C. Malone 30.3 %), Restaurant Brands' and Penguin
      Solutions' "Total Voting Power" state the sign only beside the figures;
    * a column under no header cell at all, when the header names no percent
      column anywhere: OneSpan's "Name and Address of Beneficial Owner |
      Amount and Nature of Beneficial Ownership" stands over "3,720,220 | (2)
      | 10.0%"."""
    percents = [c for c in header if _is_percent_header(c[2])
                or (_VOTING.search(c[2]) and not _NOT_A_STAKE.search(c[2]) and _states_percent(rows, c))]
    if percents:
        return list(dict.fromkeys(c for p in percents for c in _a_column_per_class(p, heading or [])))
    return _percents_by_cell(header, rows, name_col[1])


_STREET_WORD = (r"(street|st\.?|avenue|ave\.?|road|rd\.?|boulevard|blvd\.?|drive|dr\.?|lane|way|plaza|place"
                r"|square|floor|suite|yards|center|centre|parkway|pkwy\.?|broadway|highway|court|circle|building)")
_ADDRESS_START = re.compile(
    r"^(c/o\b|p\.?\s?o\.?\s+box\b|(building|suite|floor)\s)"
    r"|^(\d[\d-]*|one|two|three|four|five)\s+.*\b" + _STREET_WORD + r"(?!\w)",
    re.IGNORECASE)
#: the line an address ends with, alone in its cell: "New York, NY 10001",
#: "Boston, MA 02114-2016", "Hamilton, Bermuda HM11" — or, where the postal code
#: goes in front, "5230 Paradis, Norway" (Transocean, findings item 347)
_PLACE_LINE = re.compile(r"[A-Za-z. ]+,\s*(?:[A-Z]{2}\s+\d{5}(?:-\d{4})?"
                         r"|[A-Za-z. ]*?\b(?=[A-Z0-9]*\d)[A-Z0-9]{3,8}(?:\s[A-Z0-9]{3})?)"
                         r"|(?:[A-Z]{1,2}-)?\d{4,6}\s+[^\W\d][\w. '\u2019-]*,\s*(?:The\s+)?(?:"
                         + "|".join(map(re.escape, sorted(_ISO2_COUNTRY.values(), key=len, reverse=True))) + r")\.?")
#: a legal form says the cell names somebody: "59 North Capital Management,
#: LP" and "1607 Capital Partners, LLC" begin with a number and are no street
_LEGAL_FORM = re.compile(r"\b(LLC|L\.L\.C\.|LP|L\.P\.|LLP|Inc\.?|Ltd\.?|Limited|Corp\.?|Corporation|Company|N\.A\.|PLC)(?!\w)")


def _is_address_line(text: str) -> bool:
    """A name cell that is a line of an address from its first word and names
    nobody: "50 Hudson Yards", "One Coleman Street, London", "c/o …", "New
    York, NY 10001". A cell that begins with a name and goes on with the
    address ("The Vanguard Group 100 Vanguard Blvd. Malvern, PA 19355") is
    the holder's own row."""
    text = _FOOTNOTE_RE.sub("", text).strip()
    if re.match(r"c/o\b", text, re.IGNORECASE):
        return True
    return bool(_ADDRESS_START.search(text) or _PLACE_LINE.fullmatch(text)) and not _LEGAL_FORM.search(text)


def _named_above(block: list[str]) -> str:
    """Of the lines that stood alone above an address row, the one that names
    the holder: the first with a legal form or a footnote mark ("State Street
    Corporation (3)" over "State Street Financial Center"), else the last (a
    heading the reader does not know, then the name)."""
    return next((t for t in block if _LEGAL_FORM.search(t) or _FOOTNOTE_RE.search(t)), block[-1])


def _holder_rows(table) -> list[dict] | None:
    """One ownership table → [{"name", "percents": [float…]}], every percent
    column read under its header; None when it is no ownership table (no name
    column, no percent column, no ownership words in the header).

    A table may name the class per ROW instead of per column (findings item
    117) — a "Title of Class" column whose cell stands beside each figure
    (Liberty Global: one holder over three rows, Class A / B / C) or alone on
    a row above a group of holders (Universal Display: "Common Stock", then
    "Series A Nonconvertible Preferred Stock"). The class then goes in front
    of the percent column's header, so a row is read as a table with a column
    per class is. In the first shape the name cell goes on below the name
    with an address or a title; a row that brings a class the holder has no
    figure for yet is the holder's next row, not a new holder."""
    grid = _grid(table)
    first = _first_data_row(grid)
    if first is None:
        return None
    grid = [[(a, b, _unspaced(s)) for a, b, s in row] for row in grid[:first]] + grid[first:]
    header, names = _heading(grid, first)
    if not names:
        return None
    name_col = names[0]
    percents = _percent_columns(header, grid[first:], name_col, grid[:first])
    if not percents:
        return None
    # a column of its own: "Title of Class" spanning the percent columns is a
    # heading over a column per class (Universal Health Services, LENSAR)
    class_col = next((c for c in header if _CLASS_COLUMN.search(c[2]) and c is not name_col
                      and not _PERCENT.search(c[2]) and not any(_overlaps(c, p) for p in percents)), None)

    def row_class(row) -> str | None:
        if class_col is None:
            return None
        text = next((c[2] for c in row if _overlaps(c, class_col) and c is not class_col
                     and not _VALUE.match(c[2]) and not _overlaps(c, name_col)), None)
        if text is None or _security(text):
            return text
        if _BARE_KIND.match(text.strip()):
            return f"{text} Stock"
        # alone on its row and no security the reader knows: a section heading
        # standing in the class column ("Directors and Executive Officers:",
        # United States Antimony), not a class
        if not any(c[0] >= name_col[1] and _VALUE.match(c[2]) for c in row):
            return None
        # beside figures, a class the reader has no word for is still a class
        return f"{_OTHER_SECURITY}: {text} |"

    # the class column's own cells are no heading of the percent columns
    above = [c for c in header if class_col is None or not _overlaps(c, class_col)]
    headers = {col: _column_header(above, col) for col in percents}
    # the names column may be the only header to say which security the table
    # is of — Kayne Anderson's "Name of Owner of Preferred Stock | Number of
    # Shares | Percent of Class" under the fund's ticker (findings item 334)
    of_names = _security(name_col[2])
    # — a preferred only: under "… of Common Stock" a heading over the figures
    # stays what it was (Kayne Anderson BDC's two companies side by side)
    if (of_names and _PREFERRED.search(of_names) and not _COMMON.search(name_col[2])
            and not any(_security(c[2]) for c in above if c is not name_col)):
        headers = {col: f"{of_names} " + " ".join(c[2] for c in above if _overlaps(c, col) and _PERCENT.search(c[2]))
                   for col in percents}
    securities = {_security(headers[c]) for c in percents if not _VOTING.search(c[2])}
    if class_col is not None:
        securities |= {t if t.startswith(_OTHER_SECURITY) else _security(t)
                       for t in (row_class(r) for r in grid) if t}
    # a table with a column per security (Class A beside Class B, common
    # beside a preferred series) names the security on every row it writes
    several = len(securities - {None}) > 1
    # the classes the heading calls non-voting: the table owes nobody a list of
    # their holders (`table_pass.close_absent_from_table`)
    no_vote = sorted({cls for h in headers.values() if _NON_VOTING.search(h) for cls in [_share_class(h)] if cls})
    silent = {"no_vote": no_vote} if no_vote else {}
    # … and the one class that is left to vote: its percent is a percent of the votes
    only_vote = _only_voting_class(list(headers.values()))
    if only_vote:
        silent["only_vote"] = only_vote
    # the class in force: a class cell in the header rows (Universal Display's
    # "Common Stock" stands above the first holder), then each one met
    in_force = next((t for r in grid[:first] for t in [row_class(r)] if t), None)
    rows: list[dict] = []
    current: dict | None = None
    # the holder named alone on a row, its figures on the address row below
    # (findings item 150): "BlackRock, Inc." / "50 Hudson Yards | 6,085,591 |
    # 13.87%" — Dime Community's five holders were all named by their street.
    # `block`: the lines that named somebody since the last row with figures.
    block: list[str] = []

    def alone(text: str) -> None:
        name = holder_name(text)
        if not name or _NOT_AN_OWNER.search(name) or text.rstrip().endswith(":"):
            block.clear()                  # a heading: what stood above it is over
        elif not _is_address_line(text):
            block.append(text)

    # the first holder's name row has no figure, so it lies above the first data
    # row — below the names' heading, or where nothing heads them below the figures'
    last_header = max((i for i, r in enumerate(grid[:first]) if any(c in names for c in r)),
                      default=max((i for i, r in enumerate(grid[:first]) if len(r) > 1), default=-1))
    for row in grid[last_header + 1:first]:
        if len(row) == 1 and _overlaps(row[0], name_col):
            alone(row[0][2])
    for row in grid[first:]:
        if not row:
            continue
        name_cell = next((c for c in row if _overlaps(c, name_col) and not _VALUE.match(c[2])), None)
        has_data = any(c[0] >= name_col[1] and _VALUE.match(c[2]) for c in row)
        here = row_class(row)
        if here:
            in_force = here
        # … once a row has continued the holder (no name, "c/o …", a title),
        # whatever the name cell goes on with below is the same holder's
        # ("Clarendon House, 2 Church Street" under "c/o Liberty Global Ltd.")
        continues = (here is not None and current is not None and here not in current["classes"]
                     and (name_cell is None or current["chain"] or bool(_CONTINUES.search(name_cell[2]))))
        if continues:
            current["chain"] = True
        if name_cell is not None and not continues:
            owner_cell = name_cell[2]
            if has_data and block and _is_address_line(owner_cell):
                owner_cell = _named_above(block)
            name = holder_name(owner_cell)
            if not has_data:
                alone(owner_cell)
            else:
                block.clear()
            if not name or _NOT_AN_OWNER.search(name) or not has_data:
                current = None
                continue
            current = {"name": name, "percents": [], "raw": owner_cell,
                       "several_classes": several, **silent, "classes": set(), "chain": False}
            rows.append(current)
        if current is not None:
            if here:
                current["classes"].add(here)
            counts = [float(m.group(1).replace(",", "")) for c in row if c[0] >= name_col[1] for m in [_COUNT.match(c[2])] if m]
            current["count"] = min([*counts, *([current["count"]] if current.get("count") else [])], default=None)
            for col in percents:
                cells = [c[2] for c in row if c[0] >= name_col[1] and _overlaps(c, col)]
                pct = _parse_pct(" ".join(cells))[0] if cells else None
                if pct is not None:
                    current["percents"].append(pct)
                    head = f"{in_force} {headers[col]}" if in_force else headers[col]
                    current.setdefault("columns", []).append((head, pct))
    for r in rows:
        r.pop("classes", None)
        r.pop("chain", None)
    _drop_row_numbers(rows)
    return rows


def _only_voting_class(headings: list[str]) -> str | None:
    """The heading of the one class that votes, where a table calls every
    other class non-voting (findings item 378): News Corp's and Fox's "Voting
    Class B Common Stock" beside the "Non-Voting Class A", Prelude's "Voting
    Common Stock". None where a second class has no such word — it votes too,
    a preferred may — and where no class has it."""
    classes = {h for h in headings if _security(h)}
    left = [h for h in classes if not _NON_VOTING.search(h)]
    return left[0] if len(left) == 1 < len(classes) else None


def _drop_row_numbers(rows: list[dict]) -> None:
    """A table that numbers its holders — Ovintiv's "1 The Vanguard Group (1)",
    "2 BlackRock, Inc. (2)", "3 FMR LLC (3)" — is read without the numbers
    (findings item 151). Only when the rows that begin with a number count 1,
    2, 3 … in the table's order, two of them at least: a number alone does
    not tell a row's from a name's ("59 North Capital Management, LP", "65
    Equity Partners", "3M Company")."""
    numbered = [(r, int(m.group(1))) for r in rows for m in [_ROW_NUMBER.match(r["raw"])] if m]
    if len(numbered) < 2 or [n for _, n in numbered] != list(range(1, len(numbered) + 1)):
        return
    for r, _ in numbered:
        r["name"] = _ROW_NUMBER.sub("", r["name"])
        r["raw"] = _ROW_NUMBER.sub("", r["raw"])


#: how `_column_header` and a class cell mark a security the reader has no
#: word for: "Other security: <its heading> | <the column's own header>"
_OTHER_SECURITY = "Other security"


#: a column of every class together: "Total Ownership %", "% of All Shares"
_OF_ALL_CLASSES = re.compile(r"\b(total|aggregate|combined|all)\b", re.IGNORECASE)


def _column_header(header: list, column: tuple[int, int, str]) -> str:
    """Every header cell above a column, top to bottom: "Class A Common Stock"
    spanning "Shares | %" gives the percent column "Class A Common Stock %".
    A header that names no security takes that of the shares column left of
    it: Molson Coors' "Class A Shares | Percent of class (%)", QXO's "Shares of
    Convertible Preferred Stock Beneficially Owned | Percentage of Class
    Outstanding" (findings item 116).

    Only inside its own group, though (findings item 117). A percent column
    under a heading that spans it — Penguin Solutions' "Issued CPS" over
    "Amount | Percentage of Shares Beneficially Owned", beside "Common Stock"
    over the same pair — is a percent of what THAT heading names: read with
    the class of the group left of it, SK Telecom's 100 % of the convertible
    preferred was 100 % of the common. A heading the reader has no word for is
    marked as another security, which `holder_stake` keeps apart.

    Nor a column of the TOTAL right of several classes (findings item 384):
    ThredUp's and Okta's "Class A | Class B | Total Voting % | Total Ownership
    %" is a percent of all shares, and with the class left of it BlackRock's
    7.1 % of Class A stood as 7.1 % of Class B."""
    above = [c for c in header if _overlaps(c, column)]
    text = " ".join(c[2] for c in above)
    if _security(text):
        return text
    group = min((c for c in above if c[0] < column[0]), key=lambda c: c[0], default=None)
    left = [c for c in header if c[1] <= column[0] and _security(c[2])
            and (group is None or c[0] >= group[0])]
    if left and _OF_ALL_CLASSES.search(column[2]) and len({_security(c[2]) for c in left}) > 1:
        return text
    if left:
        return f"{max(left, key=lambda c: c[1])[2]} {text}"
    named_elsewhere = any(_security(c[2]) for c in header if c[1] <= (group or column)[0])
    return f"{_OTHER_SECURITY}: {group[2]} | {text}" if group is not None and named_elsewhere else text


def read_holder_rows(html: str) -> list[dict]:
    """Every holder the proxy's ownership tables name: [{"name", "percents"}],
    in table order, a name listed twice kept once (its percents merged). Where
    the table's heading calls a class non-voting, each of its rows says so:
    "no_vote": ["Class A"] at News Corp."""
    soup = BeautifulSoup(html, "lxml")
    out: dict[str, dict] = {}
    for table in soup.find_all("table"):
        for r in _holder_rows(table) or []:
            row = out.setdefault(r["name"], {"name": r["name"], "percents": [],
                                             **({"no_vote": r["no_vote"]} if r.get("no_vote") else {})})
            row["percents"] += r["percents"]
    return list(out.values())


# ── The holders the table adds to the graph (findings item 86) ─────────────
#
# A controlling holder that files no Schedule 13D/G is invisible to the
# 13D/G reader: Skydance's 10-K/A (2026-04-24) names Harbor Lights
# Entertainment with 100 % of the Class A stock, and EDGAR holds no statement
# of it. The table states, per holder, the percent of each class and — on a
# multi-class issuer — of the votes, as of a record date.

_CLASS = re.compile(r"\b(class|series)\s+([A-Z]{1,2}|\d)\b(?!\w)", re.IGNORECASE)
#: words after "class" that name no class: "Title or Class of Securities",
#: "Class of Shares or Units" (LENSAR, Forward Air read as "Class OF")
_NOT_A_CLASS = frozenset({"OF", "OR", "AS", "IN", "TO", "ON", "BY", "IS", "AT"})
#: a numbered class is one only with its security named after it ("Class 1
#: Common Stock"): "Percent of Class 1" is a footnote mark (Baxter, Equifax)
_CLASS_SECURITY = re.compile(r"\s*(common|ordinary|preferred|stock|shares|units)\b", re.IGNORECASE)


def _class_match(text: str | None) -> re.Match | None:
    """The first share class a header names, None when it names none."""
    for m in _CLASS.finditer(text or ""):
        word = m.group(2).upper()
        if word in _NOT_A_CLASS:
            continue
        if word.isdigit() and not _CLASS_SECURITY.match(text, m.end()):
            continue
        return m
    return None
#: an address run into the name: "GAMCO Investors, Inc. One Corporate Center
#: Rye, NY", "MUFG 4-5, Marunouchi 1-chome" — a street number, or "One"
#: followed by a place word
_STREET = re.compile(r"\s+(\d[\d-]*,?\s+[A-Z]|One\s+[A-Z][a-z]+\s+(Center|Centre|Plaza|Street|Avenue|Way|Drive|Road|Park|Place|Square)\b)")
#: an address that begins with no digit (findings item 338). 32 of the 3,661
#: five-percent rows of 944 proxies kept one on the holder's name, and a name
#: with it is found nowhere: "MetLife Investment Management, LLC One
#: MetLife Way Whippany, NJ 07981", "KLR, LLC Two Alhambra Plaza Suite" — a
#: house number written as a word, up to a place word or a ZIP code …
_PLACE_WORD = (r"(?:Center|Centre|Ctr\.?|Plaza|Street|Avenue|Ave\.?|Way|Drive|Road|Park|Place|Square|Tower|Boulevard|Blvd\.?"
               r"|Parkway|Broadway|Building|Floor|Suite)(?!\w)")
_NUMBER_WORD_STREET = re.compile(
    r"\s+(?:One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten)\s+"
    r"(?:(?:[A-Z][\w.'\u2019-]*\s+){1,3}(?:" + _PLACE_WORD + r"|(?:West|East)$)|[A-Z].*\b[A-Z]{2},?\s+\d{5}\b).*$")
#: … and the name of a building behind the holder's legal form: "State Street
#: Corporation State Street Financial Center" (six issuers), "Dimensional Fund
#: Advisors LP Palisades West, Building One", "Baillie Gifford & Co Calton Square".
#: It begins with a capital: the Trust Company "of the West" is no address
_BUILDING = re.compile(r"\s*(?=[A-Z0-9])(?:(?:[A-Z0-9][\w.'\u2019&-]*|of|the),?\s+){0,4}" + _PLACE_WORD)
_FORM_IN_NAME = re.compile(r"\b(?:LLC|L\.L\.C\.|LP|L\.P\.|LLP|Inc\.?|Ltd\.?|Limited|Corp\.?|Corporation|Company|Co\.?|N\.A\.|PLC|plc)(?!\w)")
#: a number that is the name's own (`_before_street`): at most three words, none
#: of them a street's, and a legal form behind it
_NUMBER_IN_NAME = re.compile(r"\s+\d{1,4}(?:\s+(?!" + _PLACE_WORD + r")[A-Z][\w.'\u2019&-]*){0,3},?\s+" + _FORM_IN_NAME.pattern)


def _without_address(name: str) -> str:
    """The name without an address run into it. A building is one only behind
    the LAST legal form of the text — "State Street Corporation State Street
    Global Advisors Trust Company" goes on with a second holder, not with a
    street."""
    name = _NUMBER_WORD_STREET.sub("", _before_street(_STREET, name))
    forms = list(_FORM_IN_NAME.finditer(name))
    if forms and _BUILDING.match(name, forms[-1].end()):
        name = name[:forms[-1].end()]
    return name.strip(" ,")


#: What points to a footnote behind a name, beside the plain number `holder_name`
#: cuts (findings items 387 and 425): one small letter ("(a)"), a number set
#: apart by its tags ("(1 3 )") or in square brackets, a sign, bare or in
#: brackets — and "(as defined below)". Capitals in brackets are the name's
#: ("General Atlantic (CH), L.P.", "INR (II) Investments, LLC"); so are "UMH
#: 401(k) Plan", a sign inside a word ("E*TRADE") and a "+" with words behind it
#: ("Canal+ SA")
_MARK = re.compile(
    r"\s*(?:(?<!\d)[(\[]\s*(?:[a-z]|\d[\d\s,]*|[*†‡§^+#°●]+|as\s+defined\b[^()]*)\s*[)\]}]"
    r"|[" + _SUPERSCRIPTS + r"]+|[*†‡§°●]+(?=[\s(\[,]|$)|[+#^]+(?=\s*(?:[^\w\s]|$)))")


def _marked_parts(text: str) -> list[str]:
    """An owner's cell cut at its footnotes' marks; the legal form behind one
    ("The Vanguard Group (1), Inc.") is still the name's."""
    parts: list[str] = []
    for part in _MARK.split(text):
        if parts and _FORM_IN_NAME.match(part.lstrip(" ,")):
            parts[-1] += part
        elif part.strip(" ,;"):
            parts.append(part)
    return parts


def _names_in_a_row(name: str) -> list[str]:
    """A name cut where it starts over behind a legal form, two companies of one
    house in two lines of a cell: "State Street Corporation State Street Global
    Advisors Trust Company", 8.3 % of Southwest Airlines, was looked up as one
    name and is nobody's (findings item 466)."""
    lead = re.match(r"(?:the\s+)?(\S+)", name, re.IGNORECASE)
    if not lead:
        return []
    return re.sub(r"(" + _FORM_IN_NAME.pattern + r")[\s,;]+(?:(?:and|&)\s+)?(?=(?:[Tt]he\s+)?" + re.escape(lead[1]) + r"(?!\w))",
                  r"\1\n", name).split("\n")


def holder_names(text: str) -> list[str]:
    """A table's owner cell → the names it may stand for, in order: footnotes,
    an appended address, "Entities affiliated with" and "and affiliates" cut,
    and two names joined by "/" split ("Warren E. Buffett/Berkshire Hathaway
    Inc." on Domino's 2026 proxy), by nothing (`_names_in_a_row`) or by the first
    one's footnote: "First Trust Portfolios L.P. (a) First Trust Advisors L.P. (a)". Behind a mark only a
    company is taken for a second holder — "Independent Franchise Partners (d)
    Level 1, 10 Portman Square" goes on with its address, and a place reads
    like a person.

    The names are what a holder is looked up by, exactly: one footnote letter
    left on "Harris Associates L.P. (e)" and its 7.6 % of Ally Financial was
    nobody's (findings item 387)."""
    from app.scraper.mapper import has_entity_suffix

    def plain(cell: str) -> str:
        return without_affiliates(_without_address(_AFFILIATED_PREFIX.sub("", holder_name(cell)))).strip(" ,")
    parts = _marked_parts(text)
    if not parts:
        return []
    # an address may begin before the mark: "State Street Corporation State (6)
    # State Street Financial Center" (C. H. Robinson)
    names = [min(plain(parts[0]), plain(" ".join(parts)), key=len)]
    names += [n for n in (plain(p) for p in parts[1:] if not _is_address_line(p))
              if has_entity_suffix(n) and not _BUILDING.fullmatch(n)]
    return list(dict.fromkeys(p.strip(" ,") for n in names for one in re.split(r"[/|]", n)
                              for p in _names_in_a_row(one.strip(" ,")) if p.strip(" ,")))


def _share_class(header: str | None) -> str | None:
    m = _class_match(header)
    return f"{m.group(1).title()} {m.group(2).upper()}" if m else None


#: a security a column is a percent OF when its header gives it no letter:
#: "Shares of Convertible Preferred Stock Beneficially Owned" (QXO) — and the
#: totals over every class, which are no preferred: "% of Total Capital Stock"
#: (Victory Capital: Amundi's 27.8 %, beside 4.9 % of the common), "Total
#: Shares of Voting Stock" (Arbor Realty)
#: Voting and non-voting common stock are two: Prelude's table has a column of
#: each — Baker Bros. 15.8 and 48.7 % (findings item 384)
_SECURITY_KIND = re.compile(
    r"\b((?:convertible\s+)?preferred|(?:(?:non-?\s?)?voting\s+)?(?:common|ordinary)|capital|voting)\s+(stock|shares|units)\b"
    # units of the operating company under an Up-C or an UPREIT, exchangeable
    # for the issuer's shares: "LLC Units" (Malibu Boats), "Partnership
    # Exchangeable Units" (Restaurant Brands), "OP Units" (findings item 117)
    r"|\b(?:(?:llc|op|lp|ltip|partnership|membership|exchangeable|operating|holdco|opco)\s+)+units\b",
    re.IGNORECASE)
_PREFERRED = re.compile(r"\bpreferred\b", re.IGNORECASE)
_UNITS = re.compile(r"\b(?:llc|op|lp|ltip|partnership|membership|exchangeable|operating|holdco|opco)\s+units\b",
                    re.IGNORECASE)
_COMMON = re.compile(r"\b(common|ordinary)\b", re.IGNORECASE)
_NON_VOTING = re.compile(r"\bnon-?\s?voting\b", re.IGNORECASE)


def _security(header: str | None) -> str | None:
    """The security a header names — its class ("Class B", "Series A", "Series
    H Preferred Stock"), else its kind ("Common Stock", "Convertible Preferred
    Stock") — or None."""
    header = header or ""
    if header.startswith(_OTHER_SECURITY):          # named as its heading names it: "Issued CPS"
        return holder_name(header[len(_OTHER_SECURITY) + 1:].split("|")[0]) or _OTHER_SECURITY
    named = _share_class(header)
    if named:
        # Franklin BSP's "Series H Preferred Stock" cut to "Series H" stood
        # beside the common as a class of the company's shares, and its one
        # holder's 100 % as votes (findings item 398)
        return f"{named} Preferred Stock" if _PREFERRED.search(header) and not _COMMON.search(header) else named
    m = _SECURITY_KIND.search(header)
    return re.sub(r"\s+", " ", m.group(0)).title() if m else None


def _is_preferred(header: str) -> bool:
    """A column that is not a percent of the issuer's stock: a preferred
    class, units of the operating company, a security the header has no word
    the reader knows for (findings items 116 and 117)."""
    if header.startswith(_OTHER_SECURITY) or _UNITS.search(header):
        return True
    return bool(_PREFERRED.search(header)) and not _COMMON.search(header)


def holder_stake(columns: list[tuple[str, float]], several_classes: bool = False,
                 only_vote: str | None = None) -> dict:
    """A row's percent columns → {"stake_pct", "share_class", "voting_power_pct"}:
    the largest stated percent of a class is the stake (Better Home's Vishal
    Garg: 13.2 % of Class A, 40.4 % of Class B → 40.4, "Class B"), a
    voting-power column the voting power.

    A preferred class beside common stock is not the stake (findings item
    116): the common percent is beneficial ownership and already counts the
    shares the preferred converts into — QXO's Jacobs Private Equity II, 35.7 %
    of the common and 90.0 % of the Convertible Preferred, holds 35.7 %, and
    the 90 beside Vanguard's 7.8 summed to 102.3 %. A row that states a
    preferred only keeps it (Security Benefit Life: 100 % of Franklin BSP's
    Series H).

    ``several_classes``: the table has a column per security, so the class is
    named even where the header gives it no letter ("Common Stock") — a
    preferred-only holder beside holders of an unnamed class would be added
    to them (LENSAR: 100 % of the Series A beside 8.4 and 5.1 % of the common).
    A one-class table names none, as before.

    ``only_vote``: the heading of the one class that votes
    (`_only_voting_class`). Without a column of the votes its percent is the
    voting power: State Street's 6.36 % of Fox's Class B, beside 8.68 % of the
    Class A that has none."""
    voting = ([p for h, p in columns if _VOTING.search(h)]
              or [p for h, p in columns if only_vote and h == only_vote])
    classes = [(p, h) for h, p in columns if not _VOTING.search(h)]
    pool = [c for c in classes if not _is_preferred(c[1])] or classes
    # of two equal figures the one of a class, not the total over all of them
    best = max(pool, key=lambda c: (c[0], _security(c[1]) is not None)) if pool else None
    # a table of its own for the preferred holders names its security too
    # (findings item 334): Tortoise Energy's "Name and Address | Number of the
    # Company Preferred Shares | Percent of Class" is one class, and Prudential's
    # 82.9 % of it is no 82.9 % of the company
    by_kind = several_classes or bool(best and _PREFERRED.search(best[1]) and not _COMMON.search(best[1])
                                      and not best[1].startswith(_OTHER_SECURITY))
    named = (_security(best[1]) if by_kind else _share_class(best[1])) if best else None
    return {"stake_pct": best[0] if best else None,
            "share_class": named,
            "voting_power_pct": max(voting) if voting else None}


#: a class under the symbol it trades by: "our Series A Liberty Formula One common
#: stock, par value $0.01 per share (FWONA)"
_SYMBOL = re.compile(r"[A-Z]{3,5}")
_SYMBOL_OF = re.compile(r"\b((?:class|series)\s+[A-Z]\b(?:(?!\b(?:stock|shares|and|or)\b)[^(),;.]){0,80}\b(?:stock|shares))\b"
                        r"(?:,?\s*(?:(?:\$[\d.]+|no|without)\s+)?par\s+value[^();]{0,60})?"
                        r"\s*\(\s*[“\"]?\s*([A-Z]{3,5})\s*[”\"]?\s*\)", re.IGNORECASE)


def _by_class(table, soup) -> bool:
    """Write its class over each trading symbol in the ``table``, as the proxy
    defines them; whether there was one. The Liberty companies' tables state a
    holding of "FWONA", "FWONB" or "FWONK", and the 8.8 % of Linonia Partnership,
    of Liberty Media's Series A, read as 8.8 % of the company."""
    cells = [(c, _cell_text(c)) for c in table.find_all(["td", "th"])]
    symbols = {text for _, text in cells if _SYMBOL.fullmatch(text)}
    if not symbols:
        return False
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    named = {m.group(2): m.group(1) for m in _SYMBOL_OF.finditer(text) if m.group(2) in symbols}
    for cell, symbol in cells:
        if symbol in named:
            cell.string = named[symbol]
    return bool(named)


def read_holder_table(html: str, filed: str | None = None) -> dict:
    """The holders an ownership table states a percent for, with what the
    graph needs to write them: {"as_of", "rows": [{"name", "names", "group",
    "percents", "count", "stake_pct", "share_class", "voting_power_pct"}], "voting_class"} —
    a name listed twice kept once (its first row). "as_of": the day the table
    speaks for (`table_day.table_as_of`), never one after ``filed``, the
    filing's own. "count": the smallest number of shares the row states, of
    whatever class. "voting_class": the class that votes alone ("Class B"), where
    the heading calls every other one non-voting (`_only_voting_class`)."""
    soup = BeautifulSoup(html, "lxml")
    as_of = voting_class = None
    out: dict[str, dict] = {}
    for table in soup.find_all("table"):
        rows = _holder_rows(table)
        if rows and _by_class(table, soup):
            rows = _holder_rows(table)
        if not rows:
            continue
        if as_of is None:
            grid = _grid(table)
            first = _first_data_row(grid) or 0
            header_text = " ".join(c[2] for row in grid[:first] for c in row)
            as_of = table_as_of(header_text, paragraphs_before(table), filed,
                                lambda: record_date(soup.get_text(" "), filed))
        voting_class = voting_class or _share_class(rows[0].get("only_vote"))
        for r in rows:
            if r["name"] in out or not r.get("columns"):
                continue
            raw = _clean_name(r["raw"])
            out[r["name"]] = {"name": r["name"], "names": holder_names(r["raw"]),
                              # "Entities affiliated with X", "X and affiliated
                              # entities": the stake is the group's, not X's own
                              "group": bool(_AFFILIATED_PREFIX.search(raw) or _GROUP_WORDS.search(raw)),
                              # every class percentage of the row, the stake being the largest
                              # (`table_pass._group_votes`)
                              "percents": [p for h, p in r["columns"] if not _VOTING.search(h)],
                              "count": r.get("count"),
                              **holder_stake(r["columns"], r.get("several_classes", False), r.get("only_vote"))}
    return {"as_of": as_of, "rows": list(out.values()), "voting_class": voting_class}


#: a row's percentage that is one of the shares everybody votes with
_NO_SHARE_OF_THE_VOTES = re.compile(r"\bpreferred\b|\bunits\b|\bcapital\b|\bnon-?\s?voting\b", re.IGNORECASE)


def _same_figure(a: float, b: float) -> bool:
    """Are two percentages one number, each to its own decimals (12.6 and 13)?"""
    places = min(len(str(float(x)).partition(".")[2].rstrip("0")) for x in (a, b))
    return round(a, places) == round(b, places)


def votes_by_class(table: dict | None) -> bool:
    """Does the issuer's own ownership table (`read_holder_table`) say that a
    holder's percentage of a class is NOT its share of the votes (findings
    item 398)? It does

    * where it names holders of two classes of shares: ADT's common and the
      Class B that is Google's, Plains GP's Class A and Class C;
    * where it states the votes, and they are not the percentages: BlackRock's
      8.7 % of Expedia's common are 5.9 % of the votes.

    The cover of a 10-Q, which counts the classes for `company_share`, does not
    know all of it: Mobileye's counts the Class A alone, and what votes beside
    the common of Restaurant Brands (partnership units) or LENSAR (a preferred)
    is no class of ordinary shares.

    Only the table's two columns are compared. The figure of a holder's own
    statement is of another day: Ameriprise filed 17.2 % of Lyft, whose table
    has it with 8.3 % and 8.3 % of the votes. And more rows have to differ than
    agree: Victory Capital's has seven holders of the common with one figure
    twice, and one slip."""
    rows = (table or {}).get("rows") or []
    if len({class_letter(r.get("share_class")) for r in rows} - {None}) > 1:
        return True
    both = [(r["stake_pct"], r["voting_power_pct"]) for r in rows
            if r.get("stake_pct") is not None and r.get("voting_power_pct") is not None
            and not _NO_SHARE_OF_THE_VOTES.search(r.get("share_class") or "")]
    return 2 * sum(_same_figure(*b) for b in both) < len(both)


def _shared_blocks(rows: list[dict]) -> set[str]:
    """The rows that report one block between them: the same percent of the
    same class on several rows adding up to more than 100 % — Skydance's
    Harbor Lights (holder) and David Ellison (deemed, as its controller) both
    at 100 % of Class A; Molson Coors' Coors and Pentland sides of the voting
    trust, four rows at 96.2 %. The block is written once, on the one company
    among them (Harbor Lights); with several companies (Molson's) on none — the
    table does not say which holds it. Returns the names NOT to write."""
    from app.scraper.mapper import has_entity_suffix
    groups: dict = {}
    for r in rows:
        if r.get("stake_pct"):
            groups.setdefault((r["stake_pct"], r.get("share_class")), []).append(r)
    skip: set[str] = set()
    for (pct, _), group in groups.items():
        if len(group) < 2 or pct * len(group) <= 100:
            continue
        companies = [r for r in group if any(has_entity_suffix(n) for n in r["names"])]
        keep = companies[0]["name"] if len(companies) == 1 else None
        skip.update(r["name"] for r in group if r["name"] != keep)
    return skip


#: the form that carries the table of a company whose board election is
#: contested, in place of the proxy (findings item 482)
_CONTESTED_PROXY = "DEFC14A"

#: a table older than this says nothing about today's holders
TABLE_MAX_AGE_DAYS = 550

#: a table row below this states no 5 % holding: the directors' "*" rows
TABLE_HOLDER_MIN_PCT = 5.0


#: EDGAR keeps the submissions of its first years as one file each: a document
#: of theirs has no address of its own, whatever name the list gives it (none
#: at all until 2000, "0001.txt" until the spring of 2001)
_IN_THE_SUBMISSION = re.compile(r"^(\d{4}\.txt)?$")


def table_filings(submissions: dict, today: date | None = None) -> list[dict]:
    """Every filing of the TABLE_FORMS on a submissions document filed within
    TABLE_MAX_AGE_DAYS, newest first: [{"form", "date", "url"}]."""
    from datetime import timedelta
    from app.scraper.sec_f6 import submission_url
    cik = str(submissions.get("cik") or "").lstrip("0")
    recent = (submissions.get("filings") or {}).get("recent") or {}
    oldest = ((today or date.today()) - timedelta(days=TABLE_MAX_AGE_DAYS)).isoformat()
    return [{"form": form, "date": filed,
             "url": submission_url(cik, acc) if _IN_THE_SUBMISSION.match(doc)
             else f"{ARCHIVES_URL}/{cik}/{acc.replace('-', '')}/{doc}"}
            for form, acc, doc, filed in zip(recent.get("form") or [], recent.get("accessionNumber") or [],
                                             recent.get("primaryDocument") or [], recent.get("filingDate") or [])
            if form in TABLE_FORMS and filed >= oldest and cik]


def latest_table_filing(submissions: dict, today: date | None = None) -> dict | None:
    """The newest filing of the TABLE_FORMS on a submissions document filed
    within TABLE_MAX_AGE_DAYS: {"form", "date", "url"} or None — by its form
    alone; whether it carries the table is `latest_table`'s to say."""
    return next(iter(table_filings(submissions, today)), None)


#: the form that carries the table only sometimes: an amendment of the annual
#: report is filed for its Part III — or for anything else
_AMENDED_ANNUAL_REPORT = "10-K/A"


def latest_table(submissions: dict, today: date | None = None) -> tuple[dict, str] | None:
    """The newest filing that CARRIES the ownership table, with its document:
    (filing, html) — or None (findings item 298).

    A proxy carries it. A 10-K/A does when it is filed for Part III; it is
    also filed to correct anything else. LENSAR's Amendment No. 2 of
    2026-12-18 restates Item 8 for an audit report that had omitted a critical
    audit matter, and has no table: taken as "the newest table" by its form,
    it replaced the proxy of 2026-06-23 — nothing was filed since it, the
    statements of the year before it alone were read, no row was matched, and
    North Run's 54.7 % group and Nicholas Curtis's 9 % were gone. Eight of the
    14 issuers on dev whose newest such filing is a 10-K/A are of this kind
    (Cadiz, Adicet Bio, Albemarle, Altria, Biglari Holdings, Planet Labs,
    Satellogic). So a 10-K/A counts only when the table readers find a holder
    in it; else the next older filing is asked, and with none there is no
    table. The proxy of a contested election counts when it is the company's
    own (`_filed_by_the_company`)."""
    first = latest_table_filing(submissions, today)
    if not first:
        return None
    html = _with_its_table(first)
    if html is not None:
        return first, html
    older = table_filings(submissions, today)
    for filing in older[older.index(first) + 1:] if first in older else older:
        html = _with_its_table(filing)
        if html is not None:
            log.info("SEC: the %s of %s carries no ownership table of the company's — the %s of %s is read",
                     first["form"], first["date"], filing["form"], filing["date"])
            return filing, html
    log.info("SEC: the %s of %s carries no ownership table of the company's, and no older filing does",
             first["form"], first["date"])
    return None


def _with_its_table(filing: dict) -> str | None:
    """The document of a filing that carries the company's own ownership
    table; None for one that does not. A proxy does, by its form; an amended
    annual report when a holder is read from it (either reader: the rows the
    closing rule compares, or the table the writer takes its holders from)."""
    from app.scraper import sec_client
    if filing.get("form") == _CONTESTED_PROXY and not _filed_by_the_company(filing["url"]):
        return None
    html = sec_client._get_text(filing["url"])
    if filing.get("form") == _AMENDED_ANNUAL_REPORT and not (
            read_holder_rows(html) or read_holder_table(html).get("rows")):
        return None
    return html


def _filed_by_the_company(url: str) -> bool:
    """Is a contested election's proxy, standing on the company's list, the
    company's own paper (findings item 482)?

    Whoever runs against the board files one too, and EDGAR lists it with the
    company it is about: of 19 such papers of ten companies eight were the
    company's. lululemon's of 2026-05-18 names its holders, Dennis J. Wilson
    with 8.7 % first; that of 2026-04-10 is Wilson's, and has no table. The
    index page says who filed it."""
    from app.scraper import sec_client, sec_deals
    cik, *accession = re.search(r"/data/(\d+)/(\d{10})(\d{2})(\d{6})/", url).groups()
    index = sec_client._get_text(sec_client._filing_index_url(cik, "-".join(accession)))
    return cik.zfill(10) in sec_deals.filers(index)


# ── Public API ─────────────────────────────────────────────────────────────────

def fetch_proxy_ownership(company_name: str, cik: str | None = None) -> dict:
    """
    Fetch and read the most recent DEF 14A proxy statement for a company.

    Returns:
        {
            "company", "cik", "filing_date", "filing_url",
            "share_class_structure": "multi_class" | "single_class",
            "basis":  [which column of which table the figures are from],
            "owners": [{"name": str, "voting_power_pct": float|None,
                        "below_one_percent": bool}],
        }
    or {"error": str, "owners": []} on failure. A multi-class filing that
    states no voting power returns owners [] and a "note".
    """
    try:
        found = find_latest_def14a(company_name, cik)
    except httpx.HTTPError as exc:
        # the company search or its submissions file failed (already logged as
        # a lost request) — not "this company files no proxy"
        return {"error": f"EDGAR search failed: {exc}", "owners": []}
    if not found:
        return {"error": f"No DEF 14A found on EDGAR for '{company_name}'", "owners": []}

    cik, acc_nodash, primary_doc, filing_date = found
    doc_url = f"{ARCHIVES_URL}/{int(cik)}/{acc_nodash}/{primary_doc}"

    try:
        resp = _get(doc_url)
    except httpx.HTTPError as exc:
        return {"error": f"Failed to fetch filing: {exc}", "owners": []}

    read = read_ownership_tables(resp.text)
    result: dict = {
        "company":     company_name,
        "cik":         cik,
        "filing_date": filing_date,
        "filing_url":  doc_url,
        **read,
    }
    if not read["owners"]:
        result["note"] = ("The filing states no voting power per owner (several share "
                          "classes and no voting-power column)"
                          if read["share_class_structure"] == "multi_class"
                          else "Could not locate the beneficial ownership table")
    if not _is_recent(filing_date):
        result["warning"] = (
            f"Most recent DEF 14A is from {filing_date[:4]}; the company may have "
            f"been reorganised — pass the current filer's CIK."
        )
    return result
