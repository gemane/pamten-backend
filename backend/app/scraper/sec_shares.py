"""
SEC EDGAR — shares outstanding, the denominator of a stake: the XBRL cover
fact, per class where the cover gives classes, and how old it may be.

Source, rate limits and licence: see `sec_edgar`.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from html import unescape
import logging

import httpx
from app.scraper import sec_client
from app.share_class import class_letter

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SharesOutstanding:
    """An issuer's stated share count: dated, and per class where it has more
    than one. `by_class` is keyed by the class letter ("A", "B") and stays
    empty for a single unclassed count; `total` sums the classes — which is
    what a 13F holding of an unstated class is measured against, and what
    a Form 4 holding never is: a count of one class is divided only by the
    count of that class, or not at all (`stake_for`). The key "" is the
    common or ordinary share the issuer states beside other classes without a
    letter (Vale's ordinary shares beside its twelve golden shares); a class
    that is neither lettered nor common is keyed by its XBRL member name, which
    no title matches.

    `underlying` marks a count read from a foreign issuer's 20-F cover: it
    counts the shares themselves, so it measures a holding stated in shares
    and never one stated in depositary receipts or another bundle, and never a
    13F position (`unbundled_total`).

    `foreign` marks the count of a 20-F filer, whichever way it was read (the
    cover, or the concept API — which serves a 20-F's count like any other):
    it counts shares, and a holding stated in depositary shares is measured
    against it only through the ratio. `ads_ratios` are the issuer's
    statements of that ratio (`sec_ads`, findings item 173), oldest first:
    `(stated on, shares per depositary share, class letter of the deposited
    share)`. The ratio changes — Embraer's was four until its F-6 of
    2026-10-30 said one — so a holding takes the one in force on its own date
    (`ads_ratio`).

    `unequal` says that a share of one class is worth a part of another's by the
    company's own report (`classes_share_unequally`): the counts of the two make no
    whole.

    `listed` are the classes of a company at home that anybody can buy, `(letter,
    title)` as its cover registers them (`listed_classes`): Zillow's A and C, not
    the B its founders have. Empty where the count names no class."""
    total: float
    as_of: str | None
    by_class: dict[str, float]
    underlying: bool = False
    foreign: bool = False
    ads_ratios: tuple[tuple[str, float, str], ...] = ()
    unequal: bool = False
    listed: tuple[tuple[str, str], ...] = ()

    def ads_ratio(self, on: str | None = None) -> tuple[float, str] | None:
        """`(shares per depositary share, class letter)` in force on `on`: the
        newest statement dated on or before it, the oldest one for a day before
        them all (a ratio stated in March held in February too, a change would
        have been registered), the newest when no day is given. None when the
        issuer states none."""
        if not self.ads_ratios:
            return None
        day = (on or "")[:10]
        if not day:
            return self.ads_ratios[-1][1:]
        before = [r for r in self.ads_ratios if r[0] <= day]
        return (before[-1] if before else self.ads_ratios[0])[1:]


#: A plain-tag series whose last value is older than this, counted back from
#: the day the stake is computed, is one the issuer stopped keeping, not its
#: current count. Berkshire's ended in April 2011, when it began reporting
#: per class with a dimension (which the aggregated endpoints drop); its last
#: value, 941,481 Class A shares, made Warren Buffett's Class B count a stake
#: of 1,274 %. Fifteen months lets an annual filer be a quarter late.
DENOMINATOR_MAX_AGE_DAYS = 15 * 30


def _as_detail(x: "SharesOutstanding | dict | float | int | None") -> "SharesOutstanding | None":
    """Callers hand over the dataclass, its dict (as stored in a scrape
    result) or a bare total (the 13F path, older callers): one shape."""
    if x is None:
        return None
    if isinstance(x, SharesOutstanding):
        return x
    if isinstance(x, dict):
        return SharesOutstanding(float(x["total"]), x.get("as_of"), dict(x.get("by_class") or {}),
                                 bool(x.get("underlying")), bool(x.get("foreign")),
                                 tuple((str(d), float(r), str(c)) for d, r, c in x.get("ads_ratios") or ()),
                                 bool(x.get("unequal")), tuple((str(k), str(t)) for k, t in x.get("listed") or ()))
    return SharesOutstanding(float(x), None, {})


def unbundled_total(detail: "SharesOutstanding | None") -> float | None:
    """The total a holding of an unstated security may be divided by: none
    when the count is of a foreign issuer's underlying shares. A 13F filer
    reports the receipts it holds — Televisa's GDS bundles 585 shares, so that
    division is wrong by 585x."""
    return detail.total if detail and not detail.underlying else None


def receipts_outstanding(detail: "SharesOutstanding", on: str | None = None) -> float | None:
    """How many depositary shares the issuer's share count makes: the count of
    the deposited class divided by the ratio in force on `on`. None without a
    stated ratio (findings items 173, 179)."""
    stated = detail.ads_ratio(on)
    if not stated:
        return None
    ratio, cls = stated
    shares = detail.by_class.get(cls) if detail.by_class else detail.total
    return shares / ratio if shares and ratio else None


#: A receipt on the preferred share (Petrobras's "SPON ADR PFD") is not a part
#: of the common shares counted.
_PREFERRED_TITLE = re.compile(r"prefer|\bpfd\b|\bpref\b", re.I)


def total_for_13f(detail: "SharesOutstanding | None", holding: dict) -> float | None:
    """What one 13F position (`sec_13f.fetch_13f_holders`) is divided by.
    ``detail``: the issuer's count (`company_share.whole_company`).

    A 13F row names no class the issuer's counts could be matched to, so it
    gets the issuer's total — except at a 20-F filer, whose count is of shares
    while the position is usually in depositary receipts (`holding["receipt"]`):
    that one is divided by the receipts all the shares would make, at the ratio of the
    position's quarter, and by nothing when the issuer states no ratio or the
    receipt is on its preferred share. Nothing divides a position that is no
    share of the issuer (`holding["other_security"]`, findings item 340). TSMC's 13F holders of ADSs stood over
    25,932,524,521 shares, a fifth of their stake (findings item 179). A
    position in the share itself keeps the total, as a domestic issuer's does;
    a 20-F cover's count (`unbundled_total`) only where the position's number says
    that it is the share (`holding["foreign_share"]`): VTEX, Afya and Nu list their
    class A itself."""
    if detail is None or holding.get("other_security"):
        return None
    if (detail.foreign or detail.underlying) and holding.get("receipt"):
        if _PREFERRED_TITLE.search(holding.get("share_class") or ""):
            return None
        stated = detail.ads_ratio(holding.get("period"))
        return detail.total / stated[0] if stated else None
    return detail.total if holding.get("foreign_share") else unbundled_total(detail)


def one_holding_per_filer(detail: "SharesOutstanding | None", positions: list[dict]) -> list[dict]:
    """A filer's positions in one issuer as ONE holding each, in the order the
    filers came (findings item 340).

    The graph keeps one 13F holding per filer and issuer, and a filer reports a
    position per share class. Written one after the other the last stood: of
    Berkshire's 358 filers on dev 152 hold both classes, and Morgan Stanley was
    shown with its 809 Class A shares ($604 M) of 27,493,279 ($14.3 bn) — which
    class won was the order of the rows in the filing. The positions are
    counted over the same number, the issuer's shares of all classes
    (`total_for_13f`), so their counts add up; so do their market values; the
    title names every class ("CL A, CL B NEW").

    Not added up, because nothing divides them together:

    - what is no share of the issuer (`other_security`: preferred stock, a
      warrant), and a depositary share of a domestic issuer, which stands for
      its preferred stock (Alphabet's "DEP SHS RP1/20 A") — left out beside a
      position in the shares; a filer that holds nothing else keeps its largest;
    - at a foreign issuer, a position in receipts and one in the share itself,
      or in two receipt programmes (Petrobras's ADS on its common and the one
      on its preferred share): the largest one is the holding."""
    domestic = detail is not None and not (detail.foreign or detail.underlying)
    by_filer: dict[str, list[dict]] = {}
    for p in positions:
        by_filer.setdefault(p["filer_cik"], []).append(p)
    out = []
    for held in by_filer.values():
        shares = [p for p in held if not p.get("other_security") and not (domestic and p.get("receipt"))]
        if not shares:
            out.append(max(held, key=_size))
            continue
        plain = [p for p in shares if not p.get("receipt")]
        apart = [[p] for p in shares if p.get("receipt")]
        same = max([plain, *apart] if plain else apart, key=lambda ps: tuple(map(sum, zip(*map(_size, ps)))))
        values = [p["value_usd"] for p in same if p.get("value_usd")]
        titles = list(dict.fromkeys(p["share_class"] for p in same if p.get("share_class")))
        out.append({**same[0], "shares": sum(p["shares"] for p in same),
                    "value_usd": sum(values) if values else None,
                    "share_class": ", ".join(titles) or None})
    return out


def _size(position: dict) -> tuple[float, float]:
    """How large a 13F position is: its market value, then its count."""
    return position.get("value_usd") or 0, position.get("shares") or 0


#: The plain-tag series a share count is read from, the cover's first.
_COUNT_CONCEPTS = ("dei/EntityCommonStockSharesOutstanding", "us-gaap/CommonStockSharesOutstanding")


def _concept_series(cik: str, concept: str) -> list[tuple]:
    """Every value the issuer reported under one plain tag, as `(period end,
    count, form, accession number)`, most recent reporting period last. Empty
    when it reported none or the request fails."""
    try:
        data = sec_client._get(f"{sec_client.COMPANYCONCEPT_URL}/CIK{cik}/{concept}.json")
    except httpx.HTTPError:
        return []
    units = data.get("units") or {}
    vals = units.get("shares") or (next(iter(units.values()), []) if units else [])
    dated = [(v.get("end") or "", v.get("val"), v.get("form") or "", v.get("accn") or "") for v in vals if v.get("val")]
    dated.sort(key=lambda d: d[:2])
    return dated


class SharesOverTime:
    """One issuer's share counts as it reported them over the years, read from
    EDGAR once and asked for any day (`at`).

    `fetch_shares_outstanding_detail` answers "what is the count now", and its
    age limit says a series has stopped. This answers for the day the data in
    hand is from — a 13D/G statement of this month or of four years ago
    (findings item 254): the newest count dated on or before the day and not
    older than `DENOMINATOR_MAX_AGE_DAYS` before it. The limit is measured
    from that day, never from today, and a count reported after it is not
    taken, whatever the issuer has reported since.

    Same two layers: the plain-tag series, which EDGAR serves whole (one
    request for every day asked), then the cover of the report filed last
    before the day, per class where it gives classes.

    A 20-F filer's count comes marked `foreign` (and `underlying` when read
    from the cover) without its depositary ratios: the caller that needs
    those reads the current count."""

    def __init__(self, cik: str):
        self.cik = cik
        self._series: dict[str, list[tuple[str, float, str]]] = {}
        self._reports: dict[str, str] = {}

    def at(self, day: str | None) -> "SharesOutstanding | None":
        day = (day or "")[:10]
        if not day:
            return None
        floor = _freshness_floor(day)
        for concept in _COUNT_CONCEPTS:
            if concept not in self._series:
                self._series[concept] = _concept_series(self.cik, concept)
            held = [d for d in self._series[concept] if floor <= d[0][:10] <= day]
            if not held:
                continue
            end, val, form = held[-1][:3]
            if not form.startswith("20-F") and _stopped(self.cik, concept, self._series[concept], before=day):
                newer = self._cover(day, max(floor, end[:10]))
                if newer is not None and _ordinary_only(newer):
                    return newer
            try:
                return SharesOutstanding(float(val), end[:10], {}, foreign=form.startswith("20-F"))
            except (TypeError, ValueError):
                continue
        return self._cover(day, floor)

    def classes_at(self, day: str) -> "SharesOutstanding | None":
        """The count per class on ``day``: the cover of the report filed last
        before it. `at` asks the plain-tag series first, which names no class."""
        return self._cover(day, _freshness_floor(day))

    def _cover(self, day: str, floor: str) -> "SharesOutstanding | None":
        """The counts on the cover of the report filed last before ``day``,
        where they are dated from ``floor`` to that day."""
        detail = _on_the_cover(_newest_report(self.cik, _COVER_FORMS, before=day, read=self._reports))
        return detail if detail is not None and detail.as_of and floor <= detail.as_of <= day else None

    def first_from(self, day: str | None, within_days: int = 200) -> "SharesOutstanding | None":
        """The first count the issuer reported dated on ``day`` or after it,
        within ``within_days`` — the other side of an event from `at`, which
        answers for the day before: a merger's share issue is what the two
        differ by (`merger_share.issued`, findings item 309). The plain-tag
        series alone: a cover per class is no single count to take a
        difference of. None where the issuer has reported none since."""
        day = (day or "")[:10]
        if not day:
            return None
        try:
            ceiling = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=within_days)).strftime("%Y-%m-%d")
        except ValueError:
            return None
        for concept in _COUNT_CONCEPTS:
            if concept not in self._series:
                self._series[concept] = _concept_series(self.cik, concept)
            later = [d for d in self._series[concept] if day <= d[0][:10] <= ceiling]
            if not later:
                continue
            end, val, form = later[0][:3]
            try:
                return SharesOutstanding(float(val), end[:10], {}, foreign=form.startswith("20-F"))
            except (TypeError, ValueError):
                continue
        return None


def fetch_shares_outstanding_detail(cik: str, on: str | None = None,
                                    f6: dict | None = None) -> "SharesOutstanding | None":
    """
    Latest reported common shares outstanding for an issuer (SEC XBRL facts),
    used to turn a share count into a stake percentage — dated, per class
    where the issuer reports classes. Best-effort — None if unavailable.

    A plain-tag value older than DENOMINATOR_MAX_AGE_DAYS before `on` (today
    when unset) is not the current count: the cover is read instead.

    Two layers. The concept API serves single-class issuers; a MULTI-CLASS
    issuer reports one cover-page fact per class, and dimensioned facts never
    reach the aggregated endpoints — SpaceX's 13.18bn total (7.70bn Class A +
    5.49bn Class B, stated to the share on its 10-Q cover) is simply absent
    there, which is why its holders had counts but no percentages while every
    news article computed them. The fallback reads the inline-XBRL cover of the
    newest 10-Q/10-K and sums the per-class facts.

    A foreign private issuer files 20-F, and its cover counts UNDERLYING
    shares while 13F filers report ADRs/GDRs — Televisa's GDS bundles 585
    shares, so that division is wrong by 585x. Its cover is read all the same,
    marked `underlying`: since 2026-03-18 a foreign issuer's officers file
    Form 4, most of them for the shares themselves, and without a count
    Vale's fifteen officers (81 to 410,827 of 4.27bn common shares) were
    owners of unknown size that no stake filter could hide (findings item
    172). The mark keeps the count away from a holding stated in receipts
    (`sec_insiders.stake_for`) and from the 13F path (`unbundled_total`). No
    denominator beats a confidently wrong one.

    The concept API serves a 20-F's count too (TSMC, Embraer, Toyota …), with
    the form it was reported in: that count is marked `foreign`, and either
    way a 20-F filer's count comes with the issuer's statements of how many
    shares one depositary share represents (`_with_ads_ratios`; `f6` is the
    F-6 reading when the caller has it, `sec_f6.fetch_ads_cusips`). Embraer's
    "250 American Depositary Shares" over 722,766,139 common shares was a
    quarter of the holding (findings item 173).
    """
    for concept in _COUNT_CONCEPTS:
        dated = _concept_series(cik, concept)
        if dated:
            end, val, form = dated[-1][:3]
            if end < _freshness_floor(on):
                log.info("SEC EDGAR: %s for CIK %s ends %s — stopped, not current; reading the cover",
                         concept, cik, end)
                continue
            if not form.startswith("20-F") and _stopped(cik, concept, dated):
                cover = _shares_outstanding_from_cover(cik, on, f6)
                if cover is not None and cover.as_of and cover.as_of >= end[:10] and _ordinary_only(cover):
                    log.info("SEC EDGAR: %s for CIK %s ends %s and the newest report's cover counts as of %s — the cover",
                             concept, cik, end, cover.as_of)
                    return cover
            try:
                detail = SharesOutstanding(float(val), end or None, {})
            except (TypeError, ValueError):
                continue
            if not form.startswith("20-F"):
                return detail
            return _with_ads_ratios(SharesOutstanding(detail.total, detail.as_of, {}, foreign=True), cik, f6)
    return _shares_outstanding_from_cover(cik, on, f6)


def _freshness_floor(on: str | None) -> str:
    """The oldest reporting date still taken as current, as YYYY-MM-DD."""
    try:
        ref = datetime.strptime(on[:10], "%Y-%m-%d") if on else datetime.now(timezone.utc).replace(tzinfo=None)
    except ValueError:
        ref = datetime.now(timezone.utc).replace(tzinfo=None)
    return (ref - timedelta(days=DENOMINATOR_MAX_AGE_DAYS)).strftime("%Y-%m-%d")


#: The reports whose cover states the share count. A 20-F's is of the
#: underlying shares (`SharesOutstanding.underlying`).
_COVER_FORMS = ("10-Q", "10-K", "20-F")


def _newest_accession(cik: str, forms: tuple[str, ...], before: str | None = None) -> str | None:
    """The accession number of the report `_newest_report` would read, from
    the filer's record alone — no document is requested."""
    try:
        subs = sec_client._submissions(cik)
    except httpx.HTTPError:
        return None
    rec = (subs.get("filings") or {}).get("recent") or {}
    listed = rec.get("form") or []
    days = [sec_client._iso_date(d) or "" for d in rec.get("filingDate") or []]
    idx = next((i for i, f in enumerate(listed)
                if f in forms and (before is None or (i < len(days) and days[i] and days[i] <= before))), None)
    return None if idx is None else (rec.get("accessionNumber") or [None] * (idx + 1))[idx]


def _stopped(cik: str, concept: str, series: list[tuple], before: str | None = None) -> bool:
    """Whether the cover of the issuer's newest report has to be asked although
    a plain tag still has a value young enough (findings item 329).

    The age limit alone says a series has stopped fifteen months late. HMH
    Holding's balance sheet counted the 1,000 shares of the shell it was until
    its IPO; the reports since count 12,201,501 Class A and 31,891,652 Class B
    shares on the cover, per class, which no plain series carries — and a
    director's 500 shares were half the company. Ethos Technologies' eleven
    insiders were divided by the 16,647,000 shares of December where Class A
    is 41,983,603.

    The cover's own plain fact is the `dei` series: where the newest report is
    among the filings that series has a value from, the cover says nothing
    else and is not read. The balance-sheet tag is another count — of the
    quarter's end, and of all classes together where there are several
    (Alphabet's 12,294,000,000) — so beside it the cover is always asked.
    A series read without accession numbers cannot be told, and stands.

    Two things stay as they were. A 20-F filer's plain value: its cover counts
    the underlying shares and answers other questions (`underlying`). And a
    cover one of whose classes is no ordinary share (`_ordinary_only`): a
    class keyed by a name of its own, whose count nobody can say is part of
    the ordinary shares or beside them — Sunoco's 136,896,738 "SUN" units
    beside 67,927,978 unnamed ones. What is plainly no share, and a domestic
    filer's preferred stock, never becomes a class (`_class_key`, findings
    item 330): BlackRock's cover is its 154,423,421 shares."""
    accessions = {d[3] for d in series if len(d) > 3 and d[3]}
    if not accessions:
        return False
    newest = _newest_accession(cik, _COVER_FORMS, before)
    return newest is not None and not (concept.startswith("dei/") and newest in accessions)


def _ordinary_only(detail: "SharesOutstanding") -> bool:
    """Whether every class the cover counts is an ordinary share: lettered, or
    the unlettered common share (`_class_key`)."""
    return all(k == "" or (len(k) == 1 and k.isalpha()) for k in detail.by_class)


def _newest_report(cik: str, forms: tuple[str, ...], before: str | None = None,
                   read: dict[str, str] | None = None) -> tuple[str, str, str] | None:
    """`(form, filing date, document)` of the filer's newest report of one of
    `forms` — its primary document. None when it has none or a request fails.
    `before`: the newest one filed on or before that day, among the filings
    EDGAR lists in the filer's record itself (about its last thousand).
    `read`: the documents a caller asking for several days has read already,
    by URL — the same report answers every day until the next one."""
    try:
        subs = sec_client._submissions(cik)
    except httpx.HTTPError:
        return None
    rec = (subs.get("filings") or {}).get("recent") or {}
    listed = rec.get("form") or []
    days = [sec_client._iso_date(d) or "" for d in rec.get("filingDate") or []]
    idx = next((i for i, f in enumerate(listed)
                if f in forms and (before is None or (i < len(days) and days[i] and days[i] <= before))), None)
    if idx is None:
        return None
    acc = rec["accessionNumber"][idx].replace("-", "")
    doc = (rec.get("primaryDocument") or [""])[idx]
    if not doc:
        return None
    url = f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(cik)}/{acc}/{doc}"
    if read is not None and url in read:
        html = read[url]
    else:
        try:
            html = sec_client._get_text(url)
        except httpx.HTTPError:
            return None
        if read is not None:
            read[url] = html
    filed = (rec.get("filingDate") or [""] * (idx + 1))[idx]
    return listed[idx], sec_client._iso_date(filed) or "", html


def _shares_outstanding_from_cover(cik: str, on: str | None = None,
                                   f6: dict | None = None) -> "SharesOutstanding | None":
    """The per-class share counts from the newest 10-Q/10-K/20-F inline-XBRL
    cover, each class told from its XBRL context (`us-gaap:CommonClassAMember`),
    dated by the context's instant. One class: an unclassed count.

    A 20-F is annual and a foreign issuer may stop filing it without leaving
    EDGAR: its count is taken only while it is as fresh as a plain-tag value
    must be (`DENOMINATOR_MAX_AGE_DAYS` before `on`)."""
    report = _newest_report(cik, _COVER_FORMS)
    detail = _on_the_cover(report)
    if detail is None:
        return None
    _, filed, html = report
    if detail.foreign and (not detail.as_of or detail.as_of < _freshness_floor(on)):
        log.info("SEC EDGAR: the 20-F cover of CIK %s counts shares as of %s — not current", cik, detail.as_of)
        return None
    if len(detail.by_class) > 1 and classes_share_unequally(html, detail.foreign):
        detail = replace(detail, unequal=True)
    return _with_ads_ratios(detail, cik, f6, (filed, html)) if detail.foreign else detail


def newest_cover(cik: str) -> "SharesOutstanding | None":
    """The counts on the cover of the issuer's newest 10-Q/10-K/20-F, however
    old they are. No denominator any more (`_shares_outstanding_from_cover`),
    but they still tell how many classes there are: Fang Holdings' last 20-F
    counts the shares of 2024, and General Atlantic's 9.8 % is of its Class A
    all the same."""
    return _on_the_cover(_newest_report(cik, _COVER_FORMS))


def _on_the_cover(report: tuple[str, str, str] | None) -> "SharesOutstanding | None":
    """What the cover of a report (`_newest_report`) counts, a 20-F's marked
    as the underlying shares, and which of a domestic company's classes trade."""
    if report is None:
        return None
    form, _, html = report
    detail = cover_counts(cover_facts(html), html, foreign=form == "20-F")
    if detail is not None and form == "20-F":
        return replace(detail, underlying=True, foreign=True)
    return replace(detail, listed=listed_classes(html)) if detail is not None and detail.by_class else detail


#: The cover's table of the securities registered on an exchange: each row's title
#: and trading symbol are facts of one context.
_REGISTERED = re.compile(r'<ix:nonNumeric\b([^>]*\bname="dei:(TradingSymbol|Security12bTitle)"[^>]*)>(.*?)</ix:nonNumeric>', re.S)
_SYMBOL = re.compile(r"(?!NONE$|N/?A$)[A-Z][A-Z0-9.\-/ ]{0,9}")
#: … which lists more than shares: "Warrants, each exercisable for one share of Class A
#: Common Stock", "Rights to purchase Series A Junior Participating Preferred Stock".
_NO_CLASS_OF_SHARES = re.compile(r"warrant|\bunits?\b|\brights?\b|\bnotes?\b|debenture|prefer|depositary", re.I)


def listed_classes(html: str) -> tuple[tuple[str, str], ...]:
    """The classes of shares with a trading symbol of their own on a report's
    cover, each `(its letter, its title there)`, "" for common shares without a
    letter. Pure.

    Only eleven of the hundred or so companies on dev whose holdings are measured
    against the whole company have two (Alphabet, Fox, News Corp, Zillow, Lennar
    …): there a manager holds both, and a statement about one is not all it has
    (findings item 474). Elsewhere the other class is the founders'."""
    rows: dict[str | None, dict[str, str]] = {}
    for attributes, fact, said in _REGISTERED.findall(html):
        context = re.search(r'contextRef="([^"]+)"', attributes)
        words = " ".join(unescape(re.sub(r"<[^>]+>", " ", said)).split()).replace(" ,", ",")
        rows.setdefault(context and context.group(1), {}).setdefault(fact, words)
    out: dict[str, str] = {}
    for row in rows.values():
        title = row.get("Security12bTitle") or ""
        letter = class_letter(title)
        if letter is not None and _SYMBOL.fullmatch(row.get("TradingSymbol") or "") and not _NO_CLASS_OF_SHARES.search(title):
            out.setdefault(letter, title)
    return tuple(sorted(out.items()))


def _with_ads_ratios(detail: SharesOutstanding, cik: str, f6: dict | None = None,
                     report: tuple[str, str] | None = None) -> SharesOutstanding:
    """A 20-F filer's count with what the issuer states one depositary share
    represents (`SharesOutstanding.ads_ratios`): its newest 20-F — `report`,
    `(filing date, document)`, when the caller holds it, else one request —
    and the newest F-6 that says, when it was filed after that report (`f6`,
    else read here: the documents are cached and the filer record is the
    scrape's own). Best-effort like the
    count itself: a request that fails leaves a statement out, and a holding in
    depositary shares then stays a count."""
    from app.scraper import sec_ads, sec_f6
    stated: list[tuple[str, float, str]] = []
    if report is None and (newest := _newest_report(cik, ("20-F",))):
        report = newest[1:]
    if report and report[0] and (found := sec_ads.cover_ratio(report[1])):
        stated.append((report[0], found.ratio, found.share_class))
    if f6 is None:
        f6 = sec_f6.fetch_ads_cusips(cik)
    # The F-6 only where it is the newer word, or the only one: a registration
    # is not restated every year as the report is — Baidu's newest F-6 that
    # says is of 2005 (one share), its 20-F of 2026 says eight.
    if (found := f6.get("ratio")) and f6.get("ratio_date") and all(f6["ratio_date"] > day for day, _, _ in stated):
        stated.append((f6["ratio_date"], found.ratio, found.share_class))
    if not stated:
        return detail
    stated.sort(key=lambda r: r[0])
    return replace(detail, ads_ratios=tuple(stated))


def files_20f(cik: str) -> bool:
    """Does the filer report as a foreign company: is the newest of its reports
    a 20-F? From its record alone. A number nobody files under has none (404:
    Alibaba ZT Investment, a party of its parent's 13D). Raises where the
    record cannot be read."""
    try:
        record = sec_client._submissions(cik)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        return False
    listed = ((record.get("filings") or {}).get("recent") or {}).get("form") or []
    return next((f for f in listed if f in _COVER_FORMS), None) == "20-F"


#: "Class B shares with a nominal value of CHF 0.01", "Class A ordinary shares,
#: par value US$0.0001 per share" — up to the next class named: Lilium's "one Class A
#: share and one Class C ordinary share, nominal value € 0.02" is of Class C.
_NOMINAL_VALUE = re.compile(
    r"\bclass\s+([a-z])\b(?:(?!\bclass\s+[a-z]\b).){0,60}?\b(?:par|nominal|face)\s+value\b"
    r"(?:\s+(?:of|is|equal\s+to))?\s*:?\s*(?:[a-z]{1,5}\.?\s?)?[$€£¥]?\s?(\d*\.?\d+)", re.I)


#: "the right to receive dividends per share equal to 35 times the value of the
#: dividends received per common share" (Gol's preferred; Azul's: seventy-five) — and
#: not a Chinese company's "fine ranging from one to three times the amount overdue"
_TIMES_THE_DIVIDEND = re.compile(r"\bdividends?\b.{0,80}?\btimes\s+the\s+(?:value|amount)\b", re.I)


#: Under the income statement of the two US companies whose classes are no equal parts of them: "Net earnings per
#: average equivalent Class B share outstanding is equal to one-fifteen-hundredth of the equivalent Class A amount"
#: (Berkshire Hathaway), "… are one-fifth of the equivalent Class A share" (Biglari Holdings).
_A_PART_OF_THE_OTHER = re.compile(r"\bequivalent class [a-z] share outstanding (?:is|are) (?:equal to )?one-", re.I)


def classes_share_unequally(report_html: str, abroad: bool = True) -> bool:
    """Is a share of one of a company's classes a part of another's, by the text of
    its report? A US company says so beside its earnings per share: of 171 with
    several classes Berkshire Hathaway and Biglari Holdings. By a foreign one's
    20-F (``abroad``) it is where it gets a multiple of the other's dividend, or two
    lettered classes have no nominal value in common (findings item 330).

    A share abroad is a part of the capital by its nominal value, and the cover
    states the counts alone. Sunrise's Class B has a tenth of Class A's (CHF
    0.01 and 0.10) and gets a tenth of the dividend; Wise's Class B, of a
    billionth of a dollar, casts nine votes and gets nothing. Six of 67 reports
    of companies with several classes: these two, Gol, Lilium, and Grifols and
    Nebius, whose classes do share alike — which only the articles say, so
    nothing is said about them either."""
    from app.scraper import sec_ads
    plain = sec_ads.plain_text(report_html)
    if not abroad:
        return bool(_A_PART_OF_THE_OTHER.search(plain))
    if _TIMES_THE_DIVIDEND.search(plain):
        return True
    stated: dict[str, set[float]] = {}
    for m in _NOMINAL_VALUE.finditer(plain):
        stated.setdefault(m.group(1).upper(), set()).add(float(m.group(2)))
    classes = list(stated.values())
    return any(a.isdisjoint(b) for i, a in enumerate(classes) for b in classes[:i])


def cover_facts(html: str) -> dict[str, float]:
    """The cover's share counts, contextRef → count. Pure, for the tests.

    One ix:nonFraction fact per share class. Keyed by contextRef, which is
    what distinguishes the classes — and, being a dict, also what keeps a
    fact echoed elsewhere in the document from double-counting.

    **The displayed figure times 10^`scale`.** Toast's 10-Q cover shows "514"
    and "64" with `scale="6"` — 514 million Class A, 64 million Class B. Read
    as written, a director's 3,566 shares became 693.77 % of Class A; the
    database refused the edge and the whole Toast scrape failed (both
    rebuilds, 2026-10-26 and -27)."""
    seen: dict[str, float] = {}
    for tag in re.findall(r"<ix:nonFraction[^>]*>", html):
        if 'name="dei:EntityCommonStockSharesOutstanding"' not in tag:
            continue
        ctx = re.search(r'contextRef="([^"]+)"', tag)
        if not ctx:
            continue
        m = re.search(re.escape(tag) + r"([\d,]+(?:\.\d+)?)<", html)
        if not m:
            continue
        scale = re.search(r'\bscale="(-?\d+)"', tag)
        try:
            seen[ctx.group(1)] = float(m.group(1).replace(",", "")) * 10 ** int(scale.group(1) if scale else 0)
        except ValueError:
            continue
    return seen


#: A cover fact that counts receipts, not a class of shares: Sony's 20-F
#: states 5,907,667,254 ordinary shares and, under `dei:AdrMember`, the
#: 523,381,332 of them held as ADRs — a part of the first number, not a
#: second class to add to it.
_RECEIPT_MEMBER = re.compile(r"^(?:A[Dd][RrSs]|G[Dd][RrSs])s?$|Depositar")

#: The member of the common or ordinary share itself, whatever else the name
#: says (`ifrs-full:OrdinarySharesMember`, `us-gaap:CommonStockMember`,
#: `NonvotingCommonStockMember`).
_COMMON_MEMBER = re.compile(r"Common|Ordinary", re.I)


#: A cover fact that counts no share at all (findings item 330): what may be
#: exchanged for a share or become one, and a figure worked out from the
#: others. BlackRock's cover states its 154,423,421 shares, the 7,606,927
#: exchangeable units of a subsidiary and the two together as 162,030,348
#: "fully diluted" — three facts under the one tag, 324 M added up, twice the
#: company. Brookfield-type partnerships state their exchangeable units the
#: same way, others their warrants or the general partner's units.
_NO_SHARE_MEMBER = re.compile(r"Warrant|Exchangeable|FullyDiluted|GeneralPartner")

#: Preferred stock under the common-stock tag: left out at a domestic filer
#: only (`_class_key`).
_PREFERRED_MEMBER = re.compile(r"Prefer")


def _class_key(member: str | None, foreign: bool = False) -> str | None:
    """The `by_class` key of a cover fact's class-of-stock member: the class
    letter, "" for the common or ordinary share (or no member at all), the
    member's own name for any other class — Vale's golden shares, Inter & Co's
    `PreferenceSharesMember` — and None for what is no class of the shares
    counted: receipts, what is no share (`_NO_SHARE_MEMBER`), and a domestic
    filer's preferred stock.

    ``foreign``: the cover is a 20-F's. A domestic filer's preferred stock is
    another security beside its common shares — USA Rare Earth's 1,224,351
    Series A preferred beside 375,319,930 common, and the cover was refused
    for them (`_ordinary_only`) while its holders were divided by a stale
    132.6 M. A foreign filer's preference share can be the share that is
    listed and that holders report on (Brazil), so there the name alone does
    not say, and it stays a class of its own (findings item 330)."""
    if not member:
        return ""
    if _NO_SHARE_MEMBER.search(member) or (not foreign and _PREFERRED_MEMBER.search(member)):
        return None
    if letter := re.search(r"Class([A-Z])(?![a-z])", member):            # CommonClassAMember → A
        return letter.group(1)
    name = re.sub(r"Member$", "", member)
    if _RECEIPT_MEMBER.search(name):
        return None
    return "" if _COMMON_MEMBER.search(name) else name


#: The axes a cover fact's class of shares is named on: us-gaap's
#: StatementClassOfStockAxis, IFRS's ClassesOfShareCapitalAxis and
#: ClassesOfOrdinarySharesAxis, and the equity-components axes some filers use
#: for the same thing (Mechel's preferred shares).
_CLASS_AXIS = re.compile(r"Class(?:es)?Of(?:Stock|ShareCapital|OrdinaryShares)Axis$|(?:Equity)?ComponentsAxis$|ComponentsOfEquityAxis$")


#: A member that counts several classes together: FinVolution's
#: `CommonClassAAndClassBMember`, `CommonClassAndCommonClassBMember` of Chicken
#: Soup for the Soul Entertainment.
_SEVERAL_CLASSES = re.compile(
    r"Class[A-Z]?(?:Common|Ordinary|Stock|Shares?)*And(?:Common)?(?:Class)?[A-Z](?=Common|Ordinary|Member)")


#: A member that names a class of a stock: `CommonClassAMember`,
#: `LibertyLiveGroupCommonClassCMember` — (the stock, the letter).
_CLASS_MEMBER = re.compile(r"^(.*?)(?:Common)?Class([A-Z](?![a-z]))?Member$")


def _class_keys(members: list[str | None], foreign: bool) -> dict[str | None, str | None]:
    """The `by_class` key of each class member of one cover: `_class_key`, but for
    what only the members beside it tell (findings item 350).

    * A class A can stand without its letter: Liberty Media's cover of
      2026-08-06 states `LibertyFormulaOneGroupCommonClassMember` beside
      `…CommonClassBMember` and `…CommonClassCMember`.
    * A company with tracking stocks counts a class A, B and C of each. They are
      two stocks with one letter — 223.6 M shares of Formula One's Series C and
      63.8 M of Liberty Live's, on its cover of 2025-08-07 — and were added up.
      Each is a class of its own, under the stock's name, like any other class
      that is not simply the ordinary share.
    * A count of several classes together is their total. Read by its first
      letter, FinVolution's 1,216,442,834 were added to the 649,742,834 Class A
      they contain. Beside another count it is none; alone it is all the shares."""
    keys = {m: _class_key(m, foreign) for m in members}
    for m in [m for m in keys if m and _SEVERAL_CLASSES.search(m)]:
        keys[m] = None if any(key is not None for other, key in keys.items() if other != m) else ""
    named = {m: got.groups() for m in keys if m and keys[m] is not None and (got := _CLASS_MEMBER.match(m))}
    several = len({stock for stock, _letter in named.values() if stock}) > 1
    for m, (stock, letter) in named.items():
        beside = {x for s, x in named.values() if s == stock and x}
        if not letter and beside and "A" not in beside:
            letter = keys[m] = "A"
        if several and stock:
            keys[m] = f"{stock} {letter or ''}".strip()
    return keys


def _classes_from(facts: list[tuple[float, str | None, list[tuple[str, str]]]],
                  foreign: bool = False) -> "SharesOutstanding | None":
    """`SharesOutstanding` from a cover's share-count facts, each `(count,
    the context's day, its (axis, member) pairs)`. Pure. ``foreign``: the
    cover is a 20-F's (`_class_key`).

    Only what counts a class of THIS issuer's shares is taken (findings item
    329):

    * a fact on another axis and on no class axis is somebody else's number —
      Lamar Advertising files one report with its subsidiary Lamar Media, whose
      100 shares stand on the cover under `srt:ConsolidatedEntitiesAxis` and
      read as a third class of the parent; the utilities' co-registrants
      (`dei:LegalEntityAxis`: PPL's three were 126 M shares on top of its own
      752 M) and Service Corporation's count repeated as a subsequent event,
      which doubled it;
    * the total stated beside its classes is no class: ZKH states 4,528,133,584
      Class A, 1,035,394,860 Class B and, as `us-gaap:CommonStockMember`, their
      sum — added up, a company twice its size, and "the common share" was all
      of it."""
    counted: list[tuple[str | None, float, str | None]] = []
    for val, day, dims in facts:
        on_class = [m for axis, m in dims if _CLASS_AXIS.search(axis)]
        if not dims or on_class:
            counted.append((on_class[0].split(":")[-1] if on_class else None, val, day))
    keys = _class_keys([m for m, _val, _day in counted], foreign)
    kept = [(key, val, day) for m, val, day in counted if (key := keys[m]) is not None]
    ordinary = [f for f in kept if len(f[0]) <= 1]

    def is_the_total(f) -> bool:
        parts = [g[1] for g in ordinary if g is not f and abs(g[1] - f[1]) > 0.5]
        return f[0] == "" and abs(sum(parts) - f[1]) <= 0.5

    by_class: dict[str, float] = {}
    as_of: str | None = None
    for f in kept:
        if is_the_total(f):
            continue
        key, val, day = f
        by_class[key] = by_class.get(key, 0.0) + val
        if day and (as_of is None or day > as_of):
            as_of = day
    total = sum(by_class.values())
    if not total:
        return None
    classes = dict(by_class) if len(by_class) > 1 else {}
    return SharesOutstanding(total, as_of, classes)


def cover_counts(facts: dict[str, float], html: str, foreign: bool = False) -> "SharesOutstanding | None":
    """`SharesOutstanding` from a cover's facts (contextRef → count) and the
    document the contexts are defined in. Pure, for the tests. ``foreign``:
    the report is a 20-F (`_class_key`)."""
    read: list[tuple[float, str | None, list[tuple[str, str]]]] = []
    for ctx, val in facts.items():
        block = re.search(r'<(?:xbrli:)?context id="%s"[^>]*>(.*?)</(?:xbrli:)?context>' % re.escape(ctx), html, re.S)
        body = block.group(1) if block else ""
        instant = re.search(r"<(?:xbrli:)?instant>(\d{4}-\d{2}-\d{2})", body)
        read.append((val, instant.group(1) if instant else None,
                     re.findall(r'dimension="([^"]+)"[^>]*>\s*([\w.:-]+)', body)))
    return _classes_from(read, foreign)
