"""What a holder's own quarterly list says where that is a later word than its statement.

A statement speaks for a holding for a while: a Schedule 13G until its yearly
amendment is overdue, a last one ("5 percent or less") for its own day alone, a
row of a company's ownership table for a year and a half
(`maintenance.mark_not_restated`). After that the holding stood dimmed, and nobody
could say whether the shares were still there: 1,967 of them on dev in December
2026, twelve at Tesla. But a manager of more than $100 million states every
position it has four times a year, those under 5 % too, on its Form 13F
(`sec_13f`). So its own list is asked (the user, 2026-12-31), and says one of
three things:

* **it names the shares.** The holding gets what the list says BESIDE its
  statement (`edge_schema.OWN_LIST`): the count on the newest list, its percentage
  of all the company's shares, the day and the address. It is dimmed no more. The
  statement keeps every field it had, for the rules that end, replace and compare
  statements go by the form each of them is;
* **it names them no longer.** The holding has ended, by the day of the first list
  without them (`sec_writer.NOT_IN_OWN_LIST`);
* **nothing**, where there is no list or it does not answer for the statement. The
  holding stays the earlier report it is.

**When a list answers** (`_had`, `_answers`). The two count different things: a
13D/G options, notes and shares on a foreign exchange too, a 13F only what is on
the SEC's list of securities. Of the 186 million shares of Infosys BlackRock
reported, its list of the same day has 17 million, and a figure of the list would
read as a sale that never was. So the list of the statement's own time, or a later
one, has to have carried at least `COVERED` of what the statement counts. Where
that of the statement's own day had less than `WHOLE`, the figure is an "at least"
(`own_list_partial`).

**When its silence is an end** (`_Lists.gone`). The lists have to have carried the
shares in the same way: of General Atlantic's 14.2 million of Royalty Pharma a
tenth stood on one, and when that was gone the class B behind the rest was not. And
a list leaves out what the manager keeps confidential, what another manager reports
for it, and every security that has left the exchange. So only the silence of a
whole list, after one that had named the shares, and while `WITNESSES` other
managers list that security still.

**A statement as new as the list**, or newer, stands with its own figure, and the
list says no more of it than that the shares are there: FMR's last report on
Upstream Bio, 1.4 % as of 30 November, knows more than a list of September.

**Nothing is counted twice.** A row whose shares an included manager states itself,
by a statement in force, is that manager's: Fortress lists the NextNav shares FIG
Buyer GP reports as its 12.7 %.

**What a statement in force was true of** (`_newer`, findings item 493; the user,
2027-01-02). A Schedule 13G speaks of the last day of a quarter and stands until the
next one, and its holder amends it only after a change by 5 % of the class. So a list
of a later day knows more, and where it does, its count stands beside the statement
as it does beside one that has run out. But here nothing is missing without it. So it
speaks only where the two are known to count alike: on the statement's own day the
list had what the statement counts, no less than `WHOLE` of it and no more. More is a
statement about a part: since the managers of a house report apart from one another,
a list may be of them all. And both percentages have to be of the same shares
(`_same_total`). `own_list_why` is empty then, for the holding needs no list to stand.

**What a statement in force leaves out** (`_told`, findings item 474). A statement is
about one class of shares. Thirteen companies on dev have two that anybody can buy, and
what the holder has of the other one stands on its list alone: of Zillow's Class C,
which has no vote, nobody has to report anything. So for these companies the newest
list is asked beside every 13D/G and every row of their own ownership table, and what
it says of the other class is kept on the holding (`app.other_classes`). Each list
tells the classes apart by its titles ("CL A"), and where it writes "COM" for both by
their numbers, as the statements about the company have them.

**What a statement counts that is not issued yet** (`_issued`, findings item 252). A
13D/G counts the shares its holder may still receive, and where it does not say how
many they are, nobody could add it up: Slate Path's 9.99 % of Wolfspeed holds warrants
and notes, and the company's holders made 103.5 %. No list names those as shares. So
where a statement in force may count some (`counts_unissued`), the newest list says how
many shares the holder has (`edge_schema.HELD`), beside the percentage it reported. A
statement that says it itself comes before a list of its own day, and a later list before
the statement (findings item 491).

The finishing step `mark-own-lists` (`mark_all`) asks the lists, for every holding
by a 13D/G or a row of an ownership table, and again for those that carry a list's
word, which the next quarter's list may take back. No page view does: a big manager's
list has fifty thousand rows.
"""
import logging
from collections import Counter
from datetime import date, timedelta
from functools import cache
from typing import NamedTuple

import httpx

from app import former_names, other_classes
from app.accession import accession_of
from app.db.anchors import edges_sql
from app.db.edge_filters import today as _today
from app.scraper import company_share, sec_13dg, sec_13f, sec_client, sec_shares, sec_writer
from app.scraper.edge_schema import FINAL_REPORT, HELD, OWN_LIST, STALE_CLEAR, is_table_filing
from app.scraper.maintenance import NOT_RESTATED, TABLE_OUTDATED, last_report, outlived
from app.share_class import class_letter, classes_by_number, classes_meant
from app.stake_figures import held_percent, owned_together, pct_of
from app.voting_groups import JOINT_FILING

log = logging.getLogger(__name__)

#: The part of what a statement counts that the holder's list of its time has to
#: carry to speak for the holding. Of 741 dimmed holdings on dev whose statement is
#: about the last day of a quarter the list had 95 % or more at 630, 80 to 95 at 60,
#: and less at 51: options, convertible notes, shares listed abroad.
COVERED = 0.8
#: … and the part below which, on the statement's own day, it is known to leave
#: some out. Vanguard Capital Management's has 84 to 88 % of what it reports. Beside
#: a statement in force as much more is as telling (`_alike`).
WHOLE = 0.95

#: How many other managers have to list a security for its absence from one list
#: to mean that the shares are gone.
WITNESSES = 3

#: How many times as many shares, each worth as many times less, look like a split
#: between two lists. The smallest that is usual makes three shares of two. On the
#: lists of 254 managers (2025 and 2026) this finds four of five positions of fifty
#: million dollars and more in the 50 securities that were split, and takes one in two
#: hundred of the others for one.
SPLIT_STEP = 1.5

#: The marks of a holding whose statement has run out, which a list can lift.
ASKED = (FINAL_REPORT, NOT_RESTATED, TABLE_OUTDATED)

#: Why the lists say nothing of a holding, as the step prints it.
NO_LIST = "no list"
OF_ITS_DAY = "not on a list as old as the statement"
NOT_PROVED = "not on the list, and nothing shows that it was sold"
A_PART = "the list leaves out most of what was reported"
NO_TOTAL = "no share count to divide by"
SPLIT = "the company's shares may have been split between the list and its newest count"
ANOTHERS = "another holder's statement counts them"
#: … and why a statement in force stands with its own figure
NOT_ALIKE = "the list of the statement's own day has another count"
OTHER_TOTAL = "the company's newest share count is not the total the statement is a percentage of"

_ISSUER = ("name", "other_names", "former_names", "gleif_former_names", "cusip", "cusips", "sec_cik")
_STATEMENT = ("filing_type", "source_url", "source_date", "event_date", "share_class", "shares", "stake_percent",
              "filed_stake_percent", "shares_outstanding", "denominator_date", "cover_cusip", "security_kind", "stale_reason", "counts_unissued",
              "bloc_percent", "voting_shares")


class _Company(NamedTuple):
    """A company with two classes of shares that are traded."""
    count: sec_shares.SharesOutstanding        # its shares, per class
    traded: dict[str, str]                     # {a class that is traded: its title on the cover}
    numbers: dict[str, str]                    # {a security's number: its class}, by the statements about it


class _Word(NamedTuple):
    """What a holder's lists say of one of its holdings."""
    block: dict | None = None                  # the list names the shares: the values of OWN_LIST
    end: tuple[str, str | None] | None = None  # it does no longer: (the day, the list's address)
    nothing: str = ""                          # … and why it says neither


class _Lists:
    """One manager's lists, each read once, when it is first asked for, with its
    rows about the companies the manager's ``holdings`` are in."""

    def __init__(self, cik: str, holdings: list[dict]):
        self.cik = cik
        self.holdings = holdings
        self.filings = sec_13f.fetch_13f_filings(cik, since=min(_of_its_time(e)[0] for e in holdings))
        self._read: dict[str, dict | None] = {}

    def on(self, quarter: str) -> dict | None:
        """The list of the ``quarter`` that ends on this day, None where the
        manager filed none: no report, or one without a table."""
        if quarter not in self._read:
            filing = self.filings.get(quarter)
            self._read[quarter] = filing and sec_13f.fetch_13f_list(
                filing, {e["issuer"]: _known_as(e, quarter) for e in self.holdings})
        return self._read[quarter]

    def newest(self) -> str | None:
        return next((q for q in sorted(self.filings, reverse=True) if self.on(q)), None)

    def gone(self, e: dict, edgar: "_Edgar") -> tuple[str, str | None] | None:
        """(the day, the address) of the first list that shows the shares of ``e``
        gone; None where none does.

        Read forward from the statement, or from the list that named them last
        time: first one that has them, then the next whole one without. Its day is
        not before the statement was filed, for a holding ends after what is said of
        it."""
        begins, filed = str(e.get("own_list_day") or "")[:10] or _of_its_time(e)[0], str(e.get("source_date") or "")[:10]
        quarters = sorted(q for q in self.filings if q >= begins)
        named, number = [], None
        for i, quarter in enumerate(quarters):
            listed = self.on(quarter)
            if shares := _share_rows(e, listed):
                named.append(quarter)
                number = max(shares, key=lambda r: r["shares"])["cusip"]
            elif not number:
                if i >= len(_of_its_time(e)) - 1:
                    return None                # it never was on them
            elif listed and listed["whole"] and quarter >= filed:
                if len(edgar.managers_listing(number, quarter) - {self.cik}) < WITNESSES:
                    return None
                detail = edgar.share_count(e.get("issuer_sec_cik"))
                had = _had(e, self, detail, named)
                carried = _at_home(detail) if had is None else had >= COVERED
                return (quarter, listed["source_url"]) if carried else None
        return None


class _Edgar:
    """What a pass asks about the companies and their securities, each thing once."""

    def __init__(self):
        self.share_count = cache(_share_count)
        self.managers_listing = cache(sec_13f.managers_listing)


def _share_count(cik: str | None, on: str | None = None, per_class: bool = False) -> "sec_shares.SharesOutstanding | None":
    """The company's shares outstanding now, or by the day ``on``, of all the
    classes that make it (`company_share.whole_company`), ``per_class`` where its
    cover has to say it; None where it states none. Raises when EDGAR did not
    answer: a count nobody read is not a company without one."""
    if not cik:
        return None
    cik = sec_client._cik10(cik)
    with sec_client.collect_lost_requests() as lost:
        detail = sec_shares.SharesOverTime(cik).at(on) if on else company_share.newest_count(cik, per_class)
    if lost:
        raise httpx.RequestError(f"the share count of CIK {cik} was not read: {lost[0]}")
    return company_share.whole_company(detail)


def _of_its_time(e: dict) -> list[str]:
    """The quarters whose lists can show what the statement of ``e`` counts: the
    one its day ends, or the two its day lies between. A quarter ends on its last
    three days: a Friday the 29th is the day many a report of the 31st names."""
    day = sec_writer._day_spoken_of(e)
    end = sec_13f.quarter_end(day)
    if date.fromisoformat(end) - date.fromisoformat(day) <= timedelta(days=2):
        return [end]
    return [sec_13f.quarter_before(day), end]


def _known_as(e: dict, day: str) -> tuple[list[str], list[str]]:
    """(the CUSIPs, the names) a list of ``day`` knows the company of ``e`` by. The
    names are its own, as in `runner_sec_filings.run_sec_13f`, those it had then:
    on a list of 2018 "MATCH GROUP INC" is another company than the one called so
    today, which was IAC."""
    node = {f: e.get(f"issuer_{f}") for f in _ISSUER}
    names = former_names.borne_on(former_names.of_node(node), node["name"], day)
    if node["name"] in names:
        names += node["other_names"] or []
    return [c for c in (e.get("cover_cusip"), node["cusip"], *(node["cusips"] or [])) if c], names


def _rows(e: dict, listed: dict | None) -> list[dict]:
    """What the list says about the company of ``e``, its preferred stock and warrants too."""
    return listed["about"].get(e["issuer"], []) if listed else []


def _share_rows(e: dict, listed: dict | None) -> list[dict]:
    """… and what it says of its shares."""
    return [r for r in _rows(e, listed) if r["shares"] and not sec_13f.names_other_security(r["class"])]


def _at_home(detail) -> bool:
    """Whether the company files as one of the United States."""
    return detail is not None and not (detail.foreign or detail.underlying)


def _positions(listed: dict, rows: list[dict], detail) -> list[dict]:
    """The manager's positions in the company's shares, one per title. Where a
    company has depositary shares, a number that begins with a digit is theirs,
    whatever the title says: the share itself, listed abroad, has one that begins
    with a letter. Of Toyota's (892331307, ten shares each) one list says "COM".
    Those of a company at home are left out: they stand for its preferred stock, or
    for a number of shares nobody has told us."""
    ads = {r["cusip"] for r in rows if r["cusip"] and r["cusip"][0].isdigit()} if detail and detail.ads_ratios else set()
    return [p for p in sec_13f.positions_in(listed, rows, receipts=ads)
            if not p["other_security"] and not (p["receipt"] and _at_home(detail))]


def _told_apart(e: dict) -> float | None:
    """How many of the shares it counts are issued, by the statement of ``e`` itself; None
    where it does not say. A later list's count may stand in its place (HELD)."""
    return e.get("filed_held_shares" if e.get("held_day") else "held_shares")


def _said(e: dict) -> float | None:
    """How many shares the statement of ``e`` says the holder has: those that are
    issued, where it tells them apart, else its count."""
    return _told_apart(e) or e.get("shares")


def _base(e: dict) -> float | None:
    """The total the percentage in the statement of ``e`` was one of."""
    filed = e.get("filed_stake_percent") or e.get("stake_percent")
    if e.get("shares_outstanding") and not e.get("filed_stake_percent"):
        return e["shares_outstanding"]
    return e["shares"] / filed * 100 if filed and e.get("shares") else None


def _split_between(e: dict, day: str, detail, lists: _Lists, edgar: _Edgar) -> bool:
    """Whether the company's shares may have been split between ``day``, that of a
    list, and its newest count. One of the two is then a count of the old shares,
    and a percentage made of both many times too large or too small: Jasper
    Therapeutics made one share of thirty on 2 November 2026, and the 2,997 shares
    Morgan Stanley had in September are 0.009 % of it, not 0.27. A split multiplies a
    count, which issues and buy-backs do not do within a quarter or two. Only
    asked where the statement's own total is no longer near today's either.

    Until the company's next report the list is the newer of the two, for one from
    abroad most of the year. Then no count tells, but the manager's own lists do
    (`_looks_split`), or a statement about a day after the count."""
    counts = [detail.total, *detail.by_class.values()]
    counts += [n / ratio for n in counts for _, ratio, _ in detail.ads_ratios]                   # … in receipts
    base = _base(e)
    apart = not base or not any(company_share.same_shares(base, now) for now in counts)
    if detail.as_of and detail.as_of < day:
        return bool(base and apart and sec_writer._day_spoken_of(e) > detail.as_of) or _looks_split(e, lists, detail.as_of, day)
    if not apart:
        return False
    then = edgar.share_count(e["issuer_sec_cik"], day)
    return then is not None and not company_share.same_shares(then.total, detail.total)


def _looks_split(e: dict, lists: _Lists, then: str, day: str) -> bool:
    """Whether the manager's position looks split between its last list up to
    ``then`` and that of ``day``: many times the shares, each worth as many times
    less, or the other way round, while the whole is worth about the same. Who buys
    of a share that fell has more in it: Morgan Stanley's position in Baidu grew
    by 1.6, for 2.4 times the shares at two thirds of the price."""
    def held(quarter: str) -> tuple[float, float]:
        rows = _share_rows(e, lists.on(quarter))
        return sum(r["shares"] for r in rows), sum(r["value"] or 0 for r in rows)

    (was, worth), (now, worth_now) = held(max((q for q in lists.filings if q <= then), default="")), held(day)
    if not worth or not worth_now:
        return False
    more, dearer = now / was, worth_now / now / (worth / was)
    step = min(max(more, 1 / more), max(dearer, 1 / dearer))
    return step >= SPLIT_STEP and 1 / step < worth_now / worth < step


def _part(e: dict, listed: dict, detail, day: str, every_class: bool = False) -> float:
    """How much of what the statement of ``e`` counts the list of ``day`` has, of
    the same class or of ``every_class``, both in the company's own shares. 0
    where the two cannot be compared.

    A title that names no class is about the common stock that has no letter,
    where there is one, else about the class reported: most lists call Class A
    "COM"."""
    count, letter = _said(e), class_letter(e.get("share_class"))
    plain = "" if detail and "" in detail.by_class else letter
    ratio = ((detail.ads_ratio(day) if detail else None) or (1.0,))[0]
    unit = 1.0
    if ratio != 1:
        base = _base(e)
        unit = base and company_share._shares_per_unit(base, e.get("share_class"), [detail.total, *detail.by_class.values()], ratio)
    there = sum(p["shares"] * (ratio if p["receipt"] else 1) for p in _positions(listed, _rows(e, listed), detail)
                if every_class or not letter or (class_letter(p["share_class"]) or plain) == letter)
    return there / (count * unit) if unit else 0.0


def _had(e: dict, lists: _Lists, detail, later: "list[str] | tuple" = ()) -> float | None:
    """How much of what the statement of ``e`` counts a list had (`_part`): the one
    with the most of it, of those of its time and of the quarters ``later``. None
    where nothing can be compared: the statement gives no count, or its time has no
    list."""
    its_time = [q for q in _of_its_time(e) if lists.on(q)]
    if not its_time or not _said(e):
        return None
    return max(_part(e, lists.on(q), detail, q) for q in (*its_time, *later))


def _answers(e: dict, lists: _Lists, newest: str, detail, pct: float | None) -> tuple[bool, bool]:
    """(Does the list of ``newest`` speak for the statement of ``e``? Does it have
    only a part of what the holder reports?) See the module docstring.

    Where nothing can be compared, a company at home is taken at the list's word,
    for there its shares are on the SEC's list. Of a foreign one the list has to
    have as large a part of the company as the statement had: by the percentages,
    for a count of 2007 and one of today are a split or two apart. ``pct``: the
    list's.

    A list with more shares of the company than the statement counts speaks for it
    whatever their class: BlackRock's last report on Astronics is of 82,314 Class B,
    which no list names, and its list has 3,200,608 of the common stock."""
    had = _had(e, lists, detail)
    if had is None:
        filed = e.get("filed_stake_percent") or e.get("stake_percent")
        return _at_home(detail) or bool(filed and pct and pct >= COVERED * filed), False
    if _had(e, lists, detail, [newest]) >= COVERED:
        return True, len(_of_its_time(e)) == 1 and had < WHOLE
    more = _part(e, lists.on(newest), detail, newest, every_class=True) >= 1
    return more, more


def _without_anothers(e: dict, listed: dict, rows: list[dict]) -> list[dict]:
    """The ``rows`` less those with the shares of a manager the list includes that
    holds the company by a statement of its own in force. None is left where one that the
    manager of the list controls does and the list does not name it: its shares are on it
    all the same, and no row says which. BlackRock's names thirty managers, and not BlackRock
    Portfolio Management LLC, whose 5.7 % of Fortune Brands are among its 16.2."""
    from app.db.arcadedb import run_sql
    from app.ownership_summary import _controls_among
    numbers = listed["includes"]
    if not any(n in numbers for r in rows for n in r.get("managers", ())):
        return rows
    stated = {sec_client._cik10(h["cik"]): h["id"] for h in run_sql(
        f"SELECT @out.id AS id, @out.sec_cik AS cik FROM {edges_sql('OWNS', 'in')} WHERE until IS NULL AND source_id = 'sec-edgar' "
        "AND own_list_why IS NULL AND (stale IS NULL OR stale = false)", {"id": e["issuer"]}) if h.get("cik")}
    unnamed = [holder for cik, holder in stated.items() if cik not in numbers.values()]
    if any(e["owner"] in controllers for controllers in _controls_among([e["owner"], *unnamed]).values()):
        return []
    return [r for r in rows if not any(numbers.get(n) in stated for n in r.get("managers", ()))]


def _ask(e: dict, lists: _Lists, recent: str, edgar: _Edgar) -> _Word:
    """What the manager's lists say of the holding ``e``. ``recent``: the oldest
    quarter whose list may give a figure of today."""
    newest, day = lists.newest(), sec_writer._day_spoken_of(e)
    if not newest:
        return _Word(nothing=NO_LIST)
    listed = lists.on(newest)
    if not _share_rows(e, listed):
        if day >= newest:
            return _Word(nothing=OF_ITS_DAY)
        end = lists.gone(e, edgar)
        return _Word(end=end) if end else _Word(nothing=NOT_PROVED)
    if newest < recent:
        return _Word(nothing=NO_LIST)
    if not (rows := _without_anothers(e, listed, _rows(e, listed))):
        return _Word(nothing=ANOTHERS)
    block = {"own_list_day": newest, "own_list_url": listed["source_url"], "own_list_why": e.get("own_list_why") or e["stale_reason"]}
    if day >= newest:
        return _Word(block)                    # the statement's own figure stands
    figure = _figure(e, lists, rows, edgar)
    if isinstance(figure, str):
        return _Word(nothing=figure)
    answers, a_part = _answers(e, lists, newest, edgar.share_count(e.get("issuer_sec_cik")), figure["own_list_percent"])
    if not answers:
        return _Word(nothing=A_PART)
    return _Word({**block, **figure, "own_list_partial": a_part or None})


def _figure(e: dict, lists: _Lists, rows: list[dict], edgar: _Edgar) -> dict | str:
    """The count ``rows`` of the manager's newest list give of the company of ``e``, and
    its percentage of all the company's shares, as the fields of OWN_LIST; or why
    there is none."""
    newest, detail = lists.newest(), edgar.share_count(e.get("issuer_sec_cik"))
    held = next(iter(sec_shares.one_holding_per_filer(detail, _positions(lists.on(newest), rows, detail))), None)
    total = sec_shares.total_for_13f(detail, held) if held else None
    if not total or held["shares"] > total or detail.unequal:
        return NO_TOTAL
    if _split_between(e, newest, detail, lists, edgar):
        return SPLIT
    return {"own_list_url": held["source_url"], "own_list_shares": held["shares"], "own_list_percent": pct_of(held["shares"], total),
            "own_list_class": held["share_class"]}


def _alike(e: dict, lists: _Lists, detail) -> bool:
    """Whether a list of the statement's own time has as many shares as the statement of
    ``e`` counts, to `WHOLE` of them on either side; none, where none of them is issued."""
    its_time = [q for q in _of_its_time(e) if lists.on(q)]
    if _told_apart(e) == 0:
        return any(not _share_rows(e, lists.on(q)) for q in its_time)
    return bool(_said(e)) and any(WHOLE <= _part(e, lists.on(q), detail, q) <= 1 / WHOLE for q in its_time)


def _same_total(e: dict, detail, edgar: _Edgar) -> bool:
    """Whether the company's newest count, ``detail``, is of the shares the statement
    of ``e`` states a percentage of.

    It is where the statement is divided by as many now: all of them, those of one class,
    or as many receipts. The class is the one its title names; few do, and "Common Stock" at
    Tradeweb is its Class A. Where it is not, shares were issued, split or bought back since, if the
    company's own counts of the statement's time (`sec_13dg._its_days`) come to what it was divided
    by then: the 20.2 % SoftBank reported of ESS Tech are 7.3 of today's shares. If they do not,
    the two are not of the same shares. PG&E's cover counts the 477,743,590 its own
    subsidiary holds, and no holder does; Sunoco LP's newest one has its common units under
    a name of its own, and the total is without them.

    A count that is older than the statement's total knows nothing of what came after,
    so there the two have to be one: the cover of Wix's last annual report has a quarter
    more shares than there are."""
    said = {"shares": e["shares"], "stake_percent": e.get("stake_percent"), "shares_outstanding": _base(e),
            "event_date": e.get("event_date"), "file_date": e.get("source_date")}
    if not said["shares_outstanding"]:
        return True                               # it has no percentage for the list's to differ from
    letter, ratios = class_letter(e.get("share_class")), [1, *(ratio for _, ratio, _ in detail.ads_ratios)]

    def counts(of) -> dict:
        own = {letter: of.by_class.get(letter)} if letter else company_share.ordinary_classes(of)
        return {(ratio, k): n / ratio for ratio in ratios for k, n in (("all", of.total), *own.items()) if n}

    def apart(known: list) -> float:
        return sec_13dg._gap(sec_13dg._total_range(said), (min(known), max(known)))

    now = detail
    if detail.foreign and not detail.by_class:    # EDGAR has its sum alone, and its cover the classes
        now = edgar.share_count(e["issuer_sec_cik"], per_class=True)
    nearest = min(apart([n]) for n in counts(now).values())
    if detail.as_of and detail.as_of < str(e.get("denominator_date") or sec_writer._day_spoken_of(e))[:10]:
        return nearest <= sec_13dg._SAME_TOTAL_SLACK
    if nearest <= sec_13dg._OTHER_TOTAL_GAP:
        return True
    said["stake_percent"] = e.get("filed_stake_percent") or e.get("stake_percent")
    then = [edgar.share_count(e["issuer_sec_cik"], day) for day in sec_13dg._its_days(said)]
    alike = [counts(c) for c in then if c is not None and c.by_class.keys() == detail.by_class.keys()]
    return any(apart([c[kind] for c in alike if kind in c]) <= sec_13dg._OTHER_TOTAL_GAP for kind in set().union(*alike))


def _newer(e: dict, lists: _Lists, recent: str, edgar: _Edgar) -> _Word:
    """What the manager's newest list says of the holding ``e``, whose statement is in
    force; nothing where the statement is the newer word, or the two do not count
    alike. ``recent``: as in `_ask`."""
    newest = lists.newest()
    if not newest or newest < recent or newest <= sec_writer._day_spoken_of(e):
        return _Word()
    detail = edgar.share_count(e.get("issuer_sec_cik"))
    if not _alike(e, lists, detail):
        return _Word(nothing=NOT_ALIKE)
    rows = _rows(e, listed := lists.on(newest))
    if not _share_rows(e, listed):
        end = lists.gone(e, edgar)
        return _Word(end=end) if end else _Word(nothing=NOT_PROVED)
    if len(_without_anothers(e, listed, rows)) < len(rows):
        return _Word(nothing=ANOTHERS)
    figure = _figure(e, lists, rows, edgar)
    if isinstance(figure, str):
        return _Word(nothing=figure)
    if not _same_total(e, detail, edgar):
        return _Word(nothing=OTHER_TOTAL)
    return _Word({"own_list_day": newest, **figure})


def _issued(e: dict, lists: _Lists, recent: str, edgar: _Edgar) -> dict | None:
    """The values of HELD by the manager's newest list, for the holding ``e`` whose
    statement may count shares still to be issued. None where the statement says itself
    how many are, unless the list is a later word: of another day, and the one of the
    statement's time has as many as it says (`_alike`). And None where the list does not
    say it:

    * it is older than the statement's day, or of no quarter that counts for today;
    * it is not all the manager holds, or the company's shares are listed elsewhere
      too: what it lacks may be there (so may what the lists of a manager lack that
      leave out some of most holdings it reports, see `mark_all`);
    * the company has several classes of shares. What the count adds may be another
      one, which is issued: 605 of the 655 million shares Intel reports of
      Mobileye's Class A are its Class B;
    * it does not name the company, and nothing shows that it would if there were
      shares to name: then `WITNESSES` others list them, by one of the numbers the
      company has;
    * it leaves the holder no less than it reported, in per cent as they are shown.
      Then there is nothing to take off: where the statement took some off, they have
      been issued since."""
    newest, stake, own = lists.newest(), e.get("stake_percent"), _told_apart(e)
    if not e.get("counts_unissued") or not stake or not newest or newest < max(recent, sec_writer._day_spoken_of(e)):
        return None
    if own is not None and _of_its_time(e) == [newest]:
        return None
    listed, detail = lists.on(newest), edgar.share_count(e.get("issuer_sec_cik"))
    if not listed["whole"] or not _at_home(detail) or len(detail.by_class) > 1:
        return None
    if own is not None and not _alike(e, lists, detail):
        return None
    if _share_rows(e, listed):
        positions = _positions(listed, _without_anothers(e, listed, _rows(e, listed)), detail)
        held = next(iter(sec_shares.one_holding_per_filer(detail, positions)), None)
        if not held or _split_between(e, newest, detail, lists, edgar):
            return None
        shares, url = held["shares"], held["source_url"]
    elif any(len(edgar.managers_listing(number, newest) - {lists.cik}) >= WITNESSES for number in _known_as(e, newest)[0]):
        shares, url = 0, listed["source_url"]
    else:
        return None
    pct = pct_of(shares, detail.total)
    if round(pct or 0, 2) >= round(stake, 2):
        if own is None:
            return None
        shares, pct = min(shares, e["shares"]), stake
    return {"held_shares": shares, "held_percent": pct, "held_day": newest, "held_url": url, "filed_held_shares": own}


def _per_class(rows: list[dict], company: _Company) -> dict[str, dict]:
    """{a class of the company: what ``rows`` of a list say of it}
    (`sec_13f.shares_by_number`). Which class a number is of says the list's title,
    else the statements about the company, else there is one class left for it. {}
    where a number stays unknown: it may be of the class that is asked for."""
    held = sec_13f.shares_by_number(rows)
    known = {n: next((k for k in (class_letter(h["class"]), company.numbers.get(n)) if k in company.count.by_class), None)
             for n, h in held.items()}
    unknown = [n for n, k in known.items() if k is None]
    left = company.traded.keys() - set(known.values())
    if len(unknown) == len(left) == 1:
        known[unknown[0]] = left.pop()
    elif unknown:
        return {}
    out: dict[str, dict] = {}
    for n, h in held.items():
        its = out.setdefault(known[n], {"shares": 0, "numbers": set()})
        its["shares"] += h["shares"]
        its["numbers"].add(n)
    return out


def _told(e: dict, lists: _Lists, recent: str, company: _Company, edgar: _Edgar) -> list[dict] | None:
    """What the manager's newest list says of the classes of shares the statement of
    ``e`` is not about, a row for each that is traded, and which class it is about
    where its title does not say (`app.other_classes`). None where the list says nothing: none of today,
    none of the company's shares on it, nobody can tell the classes apart, or it has
    little of what the statement counts (`COVERED`), as where that one counts options.
    Where it has not all of it (`WHOLE`), it may have as little of the other class
    (`partial`)."""
    newest = lists.newest()
    if not newest or newest < recent:
        return None
    listed = lists.on(newest)
    held = _per_class(_without_anothers(e, listed, _rows(e, listed)), company)
    title, number, classes = e.get("share_class"), str(e.get("cover_cusip")).upper(), company.count.by_class
    mine = classes_meant(title, number, company.numbers, classes) or {k for k, h in held.items() if number in h["numbers"]}
    if not held or not mine or _split_between(e, newest, company.count, lists, edgar):
        return None

    def part(quarter: str) -> float:
        there = _per_class(_rows(e, lists.on(quarter)), company)
        return sum(there[k]["shares"] for k in mine & there.keys()) / count

    a_part = {}
    if count := _said(e):
        its_time = _of_its_time(e)
        if max(part(q) for q in {*its_time, newest} if lists.on(q)) < COVERED:
            return None
        if len(its_time) == 1 and lists.on(its_time[0]) and part(its_time[0]) < WHOLE:
            a_part = {"partial": True}
    unsaid = mine != classes_meant(title, None, {}, classes)
    rows = [{"class": company.traded[k], "own": True} for k in sorted(mine & company.traded.keys()) if unsaid]
    for k in sorted(company.traded.keys() - mine):
        shares = held[k]["shares"] if k in held else 0
        rows.append({"class": company.traded[k], "shares": shares, "percent": pct_of(shares, classes[k]),
                     "day": newest, "url": listed["source_url"], **a_part})
    return rows


def _of_several_classes(edgar: _Edgar) -> tuple[dict[str, _Company], set[str], set[str]]:
    """({a company's id: what has to be known of it} for those with two classes of
    shares that are traded, the ids of all that have several, and of those whose cover
    could not be read). The company's own ownership table says it too, by its votes:
    Mobileye's cover counts the 252 million of its Class A alone, and no word of the
    598 million of Class B."""
    from app.db.arcadedb import run_sql
    out, several, unread = {}, set(), set()
    for row in filter(company_share.says_several, company_share.issuers()):
        try:
            count = edgar.share_count(row["cik"], per_class=True)
        except Exception as exc:  # noqa: BLE001 - one company's lost request must not end the pass
            log.warning("own lists: the share classes of %s were not read: %s", row.get("name"), exc)
            unread.add(row["id"])
            continue
        if row.get("votes_by_class") or (count is not None and len(count.by_class) > 1):
            several.add(row["id"])
        traded = {k: title for k, title in (count.listed if count is not None else ()) if count.by_class.get(k)}
        if len(traded) > 1:
            out[row["id"]] = _Company(count, traded, classes_by_number((s.get("cover_cusip"), s.get("share_class")) for s in run_sql(
                f"SELECT cover_cusip, share_class FROM {edges_sql('OWNS', 'in')} WHERE cover_cusip IS NOT NULL", {"id": row["id"]})))
    return out, several, unread


def _write(e: dict, word: _Word, dry_run: bool) -> str:
    """Put the lists' word on the holding ``e``; what that did: "set", "kept",
    "ended", "cleared" (the mark is back, or the figure of a statement in force) or
    "left"."""
    from app.db.arcadedb import run_sql
    if word.end:
        if not dry_run:
            sec_writer.end_holding(e["rid"], word.end[0], sec_writer.NOT_IN_OWN_LIST, word.end[1])
        return "ended"
    if word.block:
        fields, done = {**dict.fromkeys(OWN_LIST), **word.block, **STALE_CLEAR}, "set"
        if all(e.get(f) == fields[f] for f in OWN_LIST) and not e.get("stale_reason"):
            return "kept"
    elif e.get("own_list_day"):
        past = (last_report(sec_writer._day_spoken_of(e), e.get("source_url")) if e.get("own_list_why") == FINAL_REPORT
                else outlived(e.get("filing_type"), e.get("source_date"), _today()))
        fields, done = {**dict.fromkeys(OWN_LIST), **STALE_CLEAR, **past}, "cleared"
    else:
        return "left"
    if not dry_run:
        run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{f} = :{f}" for f in fields), fields)
    return done


def _write_issued(e: dict, held: dict | None, edgar: _Edgar, dry_run: bool) -> bool:
    """Put on the holding ``e`` how many issued shares its holder's list names
    (`_issued`), or take off what a list had said; whether that changed it. What the
    statement says itself stays, or stands again."""
    from app.db.arcadedb import run_sql
    if held is None and e.get("held_day"):
        own, held = _told_apart(e), dict.fromkeys(HELD)
        if own is not None:
            detail = edgar.share_count(e.get("issuer_sec_cik"))
            held.update(held_shares=own, held_percent=held_percent(e.get("shares"), e.get("stake_percent"), own, detail and detail.total))
    if held is None or all(e.get(f) == held[f] for f in HELD):
        return False
    if not dry_run:
        run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{f} = :{f}" for f in held), held)
    return True


def _has_run_out(e: dict) -> bool:
    """Whether the statement of ``e`` speaks for today no more, or did not when a list
    was asked."""
    return bool(e.get("own_list_why") or e.get("stale_reason") in ASKED)


def _holdings(holder: str | None = None) -> dict[str, list[dict]]:
    """{a holder's SEC number: its holdings by a statement that has run out, and by one
    in force, a 13D/G or a row of the company's own table}. ``holder``: one of them,
    by its number or its node's id. Without the filing groups, which file no list, and
    the holdings of another security than the company's shares (`security_kind`).

    ``joint``: the line of the filing group that has its statement from the same filing,
    where it counts as many shares, to `WHOLE` of them. Of the two a company's page shows
    the group's (`ownership_summary.one_line_per_report`), so what the list says has to
    stand there too."""
    from app.db.arcadedb import run_sql
    select = ("SELECT @rid AS rid, @out.@type AS olabel, @out.id AS owner, @out.sec_cik AS cik, @out.name AS company, @out.full_name AS person, "
              f"@out.kind AS kind, @in.id AS issuer, {', '.join(f'@in.{f} AS issuer_{f}' for f in _ISSUER)}, stale, "
              f"{', '.join((*_STATEMENT, *HELD, *OWN_LIST, other_classes.PROP))} FROM ")
    out: dict[str, list[dict]] = {}
    joint: dict[tuple, dict] = {}
    for e in run_sql(f"{select}OWNS WHERE until IS NULL AND source_id = 'sec-edgar' "
                     f"AND (shares IS NOT NULL OR stake_percent IS NOT NULL OR stale = true OR own_list_day IS NOT NULL OR @out.kind = '{JOINT_FILING}')"):
        if e.get("kind") == JOINT_FILING and (statement := accession_of(e.get("source_url"))):
            joint[e["issuer"], statement] = e
        states_a_stake = sec_writer.is_beneficial_ownership_filing(e.get("filing_type")) or is_table_filing(e.get("filing_type"))
        if (e.get("cik") and e["olabel"] != "VotingGroup" and not e.get("security_kind") and sec_writer._day_spoken_of(e)
                and (_has_run_out(e) or (states_a_stake and not e.get("stale")))
                and holder in (None, e["cik"], e["owner"])):
            out.setdefault(e["cik"], []).append(e)
    for e in (e for held in out.values() for e in held):
        line = joint.get((e["issuer"], accession_of(e.get("source_url"))))
        count = line and owned_together(line)[0]
        e["joint"] = line if count and WHOLE <= (e.get("shares") or 0) / count <= 1 / WHOLE else None
    return out


def _write_other_classes(e: dict, rows: list[dict] | None, dry_run: bool) -> bool:
    """Put on the holding ``e`` what its holder's list says of the company's other
    classes, or take off what it says no more; whether that changed it."""
    from app.db.arcadedb import run_sql
    value = other_classes.with_lists(e.get(other_classes.PROP), rows)
    if value == e.get(other_classes.PROP):
        return False
    if not dry_run:
        run_sql(f"UPDATE {e['rid']} SET {other_classes.PROP} = :said", {"said": value})
    return True


def mark_all(dry_run: bool = False, holder: str | None = None) -> dict:
    """The finishing step: ask the lists of every holder with an SEC number about
    its holdings by a statement (`_holdings`) — one that has run out, and one in
    force from before the list —, about the other class of a company that has two, and
    about how many of the shares a 13D/G counts are issued, and write what they say.
    Reads EDGAR: the
    cover of every company that may have several classes, a filer record per holder,
    three requests a list that is not in the store yet, the share count of every
    company concerned. A holder or a company that could not be read keeps what it
    had.

    Returns {holders, asked, set, kept, ended, cleared, left: {why: holdings},
    there: how many stand with their own figure, failed: the statements that have run out;
    in_force: how many in force are older than a list, newer: how many of them have its
    figure, newer_changed, gone: how many it ended, stand: {why: holdings};
    two_classes: how many companies have two, beside: how many holdings in them a list
    spoke of, changed; issued: of how many holdings a list tells the issued shares,
    issued_changed; lines}."""
    due = sec_13f.latest_13f_deadline(date.fromisoformat(_today())) - timedelta(days=45)
    recent = sec_13f.quarter_before(due.isoformat())
    edgar = _Edgar()
    companies, several, unread = _of_several_classes(edgar)
    held_by = _holdings(holder)
    joint: dict[str, tuple[dict, _Word]] = {}     # the lines of filing groups, each with what the list of one of its parties says
    res: dict = {"holders": len(held_by), "asked": sum(_has_run_out(e) for held in held_by.values() for e in held),
                 "set": 0, "kept": 0, "ended": 0, "cleared": 0, "there": 0, "failed": 0, "left": Counter(),
                 "in_force": 0, "newer": 0, "newer_changed": 0, "gone": 0, "stand": Counter(),
                 "two_classes": len(companies), "beside": 0, "changed": 0, "issued": 0, "issued_changed": 0, "lines": []}
    with sec_client.filer_records_for_a_pass(keep=2):
        for cik, holdings in sorted(held_by.items()):
            name = holdings[0].get("company") or holdings[0].get("person") or cik
            did, now, parts = Counter(), Counter(), Counter()
            try:
                lists = _Lists(cik, holdings)
                newest = lists.newest()
            except Exception as exc:  # noqa: BLE001 - one holder's lost record must not end the pass
                log.warning("own lists: %s (CIK %s) not read: %s", name, cik, exc)
                res["failed"] += len(holdings)
                continue
            # … those that may count shares still to be issued last: whether its lists leave some out tell the others
            for e in sorted(holdings, key=lambda e: (bool(e.get("counts_unissued")), str(e.get("issuer_name")))):
                company, run_out = companies.get(e["issuer"]), _has_run_out(e)
                if not run_out and e["issuer"] in unread:
                    continue
                try:
                    # a statement in force says more where the list would tell the other class, or what is issued
                    word = (_ask(e, lists, recent, edgar) if run_out
                            else _Word() if company or e.get("counts_unissued") else _newer(e, lists, recent, edgar))
                    done = _write(e, word, dry_run)
                    if e["joint"] and (word.block or word.end or e["joint"]["rid"] not in joint):
                        joint[e["joint"]["rid"]] = e["joint"], word
                    figure = bool(word.block) and word.block.get("own_list_shares") is not None
                    by_itself = not figure and (not run_out or bool(word.block))
                    if run_out and figure and not e.get("counts_unissued"):
                        parts[bool(word.block["own_list_partial"])] += 1
                    if e["issuer"] not in unread:
                        rows = _told(e, lists, recent, company, edgar) if company and by_itself else None
                        res["beside"] += rows is not None
                        res["changed"] += _write_other_classes(e, rows, dry_run)
                        issued = (_issued(e, lists, recent, edgar)
                                  if by_itself and e["issuer"] not in several and parts[True] <= parts[False] else None)
                        res["issued"] += issued is not None
                        res["issued_changed"] += _write_issued(e, issued, edgar, dry_run)
                except Exception as exc:  # noqa: BLE001 - nor a list, or a company's share count
                    log.warning("own lists: %s → %s not judged: %s", name, e.get("issuer_name"), exc)
                    res["failed"] += 1
                    continue
                if run_out:
                    did[done] += 1
                    res["there"] += by_itself
                else:
                    now[done] += 1
                    res["in_force"] += word != _Word()
                if word.nothing:
                    res["left" if run_out else "stand"][word.nothing] += 1
                if done in ("ended", "cleared"):
                    res["lines"].append(f"{name} → {e.get('issuer_name')}: " + (
                        f"ended by {word.end[0]}, the first list without it" if word.end
                        else f"dimmed again, {word.nothing}" if run_out else f"its statement's own figure again, {word.nothing or 'the newer one'}"))
            for k in ("set", "kept", "ended", "cleared"):
                res[k] += did[k]
            res["newer"] += now["set"] + now["kept"]
            res["newer_changed"] += now["set"] + now["cleared"]
            res["gone"] += now["ended"]
            if did["set"] or now["set"]:
                res["lines"].append(f"{name}: {did['set']} of {sum(map(_has_run_out, holdings))} by its list of {newest}"
                                    + (f", and {now['set']} whose statement is older" if now["set"] else ""))
    for line, word in joint.values():
        _write(line, word, dry_run)
    return res
