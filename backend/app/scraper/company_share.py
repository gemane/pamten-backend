"""
A holding as a share of the WHOLE company, where the company has more than one
class of ordinary shares (findings item 176).

A 13D/G states a percentage of ONE class, and a holder of another class —
a founder's Class B, a sponsor's exchangeable units — states it "assuming the
conversion" of the holder's own shares alone (Rule 13d-3(d)(1)). Each such
number is true and none of them add up: Smith Douglas Homes' two founders
filed 81.2 % and 32.4 % of the Class A stock, the panel's total read 154 %,
and Conifer's "15.0 % of Class A" beside them is 2.7 % of the company.

What does add up is the count: the shares a holder has, over every ordinary
share the company has issued. The issuer states those per class on the cover
of its 10-Q/10-K (`sec_shares`), the holding states its own count (`shares`),
and this module divides the one by the other and stores the result BESIDE the
filed percentage — `company_percent`, with `company_shares` (the denominator)
and `company_as_of` (the day the issuer counted). The filed percentage is the
source's statement and stays what it says.

A holder counts what it may still receive as well, and the rule has it divide
by the issued shares plus these (Rule 13d-3(d)(1)). No cover counts them, so
they are added to the denominator here too (`_not_issued_yet`, findings item
394): Cox's 46,153,885 shares of Charter are units of its holding company, 28.7 %
as Cox files it and 40.3 % of the 114 million there are.

Written only where it can be trusted (`company_percent`):

* the issuer states at least two classes of ordinary shares — one class, and
  the filed percentage already is the share of the company;
* the holding has a count, or is a row of the company's own ownership table,
  which states a percentage of a class: 84.7 % of Okta's Class B are as many
  of the shares the class had on that day (`_of_its_class`);
* preferred shares and other classes with rights of their own are no part of
  the denominator (Pagaya's Series A preferred). A foreign company's are where
  they share in it like the others (`stated_classes`): Inter & Co's listed
  Class A stands on its cover as preference shares;
* the count is of shares. A foreign company's holder may count depositary
  shares, and its title often names both: the count is of what its own base is
  nearer to, by the ratio the company states (`_shares_per_unit`);
* the holding's own base — the total its percentage was a percentage of —
  lies between the count of its class and the count of all classes, give or
  take `DRIFT`. A statement older than a split does not: Pagaya's founders
  filed in 2022 and 2023 on a base of some 680 million shares, and their old counts
  over today's shares read 152 to 179 %. It may lie there by chance, so where it is
  neither of the two the issuer's own count of its day has to be the same shares
  as today's (`_split_since`);
* it is a holding of ordinary shares: 474,976 shares of Charter's preferred stock
  are no part of the 114 million (`security_kind`);
* the holding is not stale (`mark-stale`): a statement nobody restated in its
  window is where a split hides that the base does not show — SB Management's
  2,700,000 shares of the shell Better Home merged into, 9.71 % in 2021, read
  14.2 % of the company it is today — and a stale holding is in no total. Nor
  one the holder's own list speaks for since (`own_lists`): that is a count of
  today, over the same shares;
* the classes are worth the same per share. Berkshire Hathaway's Class A is
  1,500 Class B: adding the two counts gives a company of 1.4 billion shares
  where there are 2.1 billion Class B equivalents. No cover says so, the
  report behind it does (`sec_shares.classes_share_unequally`: Biglari
  Holdings' Class B is a fifth of its Class A, Wise's casts nine votes a share
  and gets nothing else), and so do the positions of 13F holders, a count and its
  market value per class: where two classes' prices lie more than `PRICE_GAP`
  apart no holding of the issuer gets a value either (`unequal_classes`).

A statement is about one class, and where two are traded a holder may have both.
What its quarterly list names of the other one (`app.other_classes`) is added to
its count (`_beside`, findings item 474): the 5,379,613 Class A shares of Zillow that
Capital World reports are 2.4 % of the company, with its 12,853,905 of Class C 8.1.
Where nobody says how many of the other class a holder has, its share of the company
is an "at least" (`company_partial`, `_leaves_out`).

Where a foreign company's share cannot be said, the page names the class a
percentage is of (`app.stake_views`, findings item 330).

`mark_all` is the finishing step (`manage.py mark-company-shares`): it reads
the cover of every issuer one of whose holdings names a lettered class, and of
those whose holders name none though it has several: the one whose own ownership
table says so (`votes_by_class`: Expedia, ADT, Liberty Media) and every foreign
one (`sec_shares.files_20f`; "Common Stock" they write of Viking's, "E Shares"
of Bladex's). It sets the value where the conditions hold and clears it where
they stopped holding.
An issuer's own scrape runs it for that issuer, a holder's for the issuers
about which another statement of its own came in (`mark_restated`). The edge
writer leaves the value on the statement it was computed from and clears it
with another (`sec_writer._kept_marks`), so it never outlives its count.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date

from app import other_classes
from app.db.anchors import edges_sql
from app.scraper import sec_13dg, sec_client, sec_shares
from app.scraper.edge_schema import COMPANY_SHARE, is_table_filing
from app.share_class import (_LETTER, class_letter, classes_by_number, classes_meant, names_a_certificate, names_a_class,
                             names_a_receipt, series_letter)
from app.stake_figures import owned_together, pct_of

log = logging.getLogger(__name__)

#: The properties, set and cleared together.
PROPS: tuple = COMPANY_SHARE

#: How far a holding's own base may lie outside what the issuer states today
#: and still be the same shares — `sec_13dg._DENOMINATOR_DRIFT`'s reading of a
#: split: issues and buy-backs move a count, a split multiplies it.
DRIFT = 2.0

#: Two classes whose price per share differs by more than this are not one
#: share under two names — Berkshire's differ 1,500-fold, classes that convert
#: one for one trade within a few percent of each other.
PRICE_GAP = 1.5


#: The least part of a foreign company's shares that makes a class with a name
#: of its own one of its classes: Vale's twelve golden shares and AstraZeneca's
#: 50,000 redeemable preference shares are none.
NAMED_CLASS_MIN = 0.01

#: The least part of the company the classes nobody speaks of have to make for a
#: holder's share to be an "at least": Molson Coors' Class A, traded as well, is 1.5 %
#: of its shares, and a holder of 10.5 % of the company has little more by it.
LEFT_OUT_MIN = 0.05

#: How near a foreign company's count without a name is to a class's when it
#: counts the same shares again: Cemex's 14,507,429,244 certificates, each on
#: two A shares and one B, beside 14,508,328,248 B shares.
SAME_COUNT = 0.001

#: A foreign company's shares that vote and are no part of its capital: Ferrari's
#: 56,665,641, given for holding the common ones long enough.
_VOTES_ALONE = re.compile(r"SpecialVoting|LoyaltyVoting")

#: Its preferred stock of the American kind, an issue with a return of its own:
#: GasLog Partners' Series A, B and C preference units, Luckin's convertible
#: preferred. The bare `PreferenceShares` is the other kind of a company's own
#: shares, as in Brazil, Russia and Spain.
_AN_ISSUE = re.compile(r"(?=.*Prefer).*(?:Series|Convertible|Redeemable|Cumulative|Unit)")


def _classes_of_shares(detail: "sec_shares.SharesOutstanding | None") -> dict[str, float]:
    """The issuer's classes of shares with their counts, as its cover states
    them — the lettered ones and the unlettered common share
    (`sec_shares._class_key`: a letter or ""). A class keyed by its XBRL member
    name is something else at a domestic company: preferred shares. A foreign
    one names its classes in many ways ("SeriesLShares", "BDUnits",
    "SpecialShares", "PreferenceShares"), so there a class of its own name
    counts from 1 % of the shares on (`NAMED_CLASS_MIN`, `_AN_ISSUE`; findings
    item 330). Empty where it states one count for all."""
    by_class = (detail.by_class if detail is not None else None) or {}
    abroad = detail is not None and (detail.foreign or detail.underlying)
    named = NAMED_CLASS_MIN * sum(by_class.values()) if abroad else math.inf
    kept = {k: v for k, v in by_class.items()
            if v and (k == "" or (len(k) == 1 and k.isalpha()) or (v >= named and not _AN_ISSUE.search(k)))}
    if abroad and any(k and math.isclose(v, kept.get("", 0), rel_tol=SAME_COUNT) for k, v in kept.items()):
        del kept[""]
    return kept


def stated_classes(detail: "sec_shares.SharesOutstanding | None") -> dict[str, float]:
    """The issuer's classes of shares (`_classes_of_shares`), where there are at
    least two."""
    kept = _classes_of_shares(detail)
    return kept if len(kept) >= 2 else {}


def ordinary_classes(detail: "sec_shares.SharesOutstanding | None") -> dict[str, float]:
    """The classes that make the whole company, which a holding's count is
    divided by: those stated, without the shares that only vote — Ferrari's
    common shares are left, and a holder's percentage of them is its part of
    the company. Empty where there is one class, and where a share of one is a
    part of another's (`SharesOutstanding.unequal`)."""
    if detail is None or detail.unequal:
        return {}
    return {k: v for k, v in stated_classes(detail).items() if not _VOTES_ALONE.search(k)}


def whole_company(detail: "sec_shares.SharesOutstanding | None") -> "sec_shares.SharesOutstanding | None":
    """``detail`` with the shares that make the whole company for its total: what
    a position on a manager's quarterly list (13F) is a part of, which says of no
    class that it is a percentage of it. The total a cover's counts add up to has the
    preferred stock in it, and the shares that only vote: 56,665,641 beside
    Ferrari's 177,278,893."""
    shares = {k: v for k, v in _classes_of_shares(detail).items() if not _VOTES_ALONE.search(k)}
    return replace(detail, total=sum(shares.values())) if shares else detail


def company_percent(shares: float | None, filed_percent: float | None, filed_total: float | None,
                    title: str | None, classes: dict[str, float], ratio: float | None = None) -> float | None:
    """`shares` as a percentage of all ordinary shares (`classes`, from
    `ordinary_classes`), or None where it cannot be said (module docstring)."""
    own = _in_own_shares(shares, filed_percent, filed_total, title, classes, ratio)
    return pct_of(own[0], sum(classes.values())) if own else None      # None above 100 %, and for a share too small to state


def _in_own_shares(shares: float | None, filed_percent: float | None, filed_total: float | None,
                   title: str | None, classes: dict[str, float], ratio: float | None = None) -> tuple[float, float] | None:
    """(count, base) of a holding, both in the issuer's own shares: what it
    counts, and the total its percentage was of. None where the two cannot be
    put over ``classes``.

    ``filed_total`` is that total (`shares_outstanding` on the edge); where the
    statement gave none it is what the count and the percentage imply.
    ``ratio``: how many shares one of the issuer's depositary shares stands
    for, where it states that."""
    if not shares or shares <= 0 or not classes:
        return None
    total = sum(classes.values())
    base = filed_total or (shares / (filed_percent / 100) if filed_percent and filed_percent > 0 else None)
    if not base:
        return None                          # nothing to tell an old count from a current one
    letter = class_letter(title)
    own_class = classes.get(letter) if letter is not None else None
    unit = _shares_per_unit(base, title, [own_class] if own_class else [*classes.values(), total], ratio)
    low = (own_class or min(classes.values())) / DRIFT
    if not unit or not low <= base * unit <= total * DRIFT:
        return None                          # a split lies between the statement and today's count
    return shares * unit, base * unit


def same_shares(then: float, now: float) -> bool:
    """Whether a share count of ``then`` can have become ``now`` by issues and buy-backs.
    A split makes it twice as many or more (`DRIFT`), a reverse one takes a quarter of
    them at the least (`sec_13dg._REVERSE_SPLIT_FALL`)."""
    return then * (1 - sec_13dg._REVERSE_SPLIT_FALL) < now < then * DRIFT


def _split_since(holding: dict, base: float, classes: dict[str, float], as_of: str | None,
                 counts: "sec_shares.SharesOverTime | None") -> bool:
    """Whether the issuer's shares were split, or put together, since the day the
    statement of ``holding`` speaks of. Its total (``base``) as a rule says that they
    were not: it is today's count of its class or of all ``classes`` (`same_shares`).
    Where it is neither, it counts shares nobody has issued yet, or it is an old
    count that lies among today's by chance, and the issuer's own count of that day
    tells. 752,693 shares of Urban One were 11.5 % of its Class A in May 2025. Ten
    shares have become one since, and over today's 4.65 million of all classes they
    read 16.2 % of the company, where it is 1.6."""
    total, own_class = sum(classes.values()), classes.get(class_letter(holding.get("share_class")))
    if any(same_shares(base, now) for now in (total, *([own_class] if own_class else classes.values()))):
        return False
    day = (holding.get("event_date") or holding.get("source_date") or "")[:10]
    then = counts.classes_at(day) if counts is not None and day and as_of and day < as_of[:10] else None
    return then is not None and not same_shares(sum(ordinary_classes(then).values()) or then.total, total)


def _of_its_class(row: dict, classes: dict[str, float], counts: "sec_shares.SharesOverTime | None") -> float | None:
    """How many shares a holding read from the company's own ownership table
    stands for. Of the row the graph keeps the percentage of its class alone; it
    was of the shares the class had then, which the cover of that time states,
    else it is taken of today's. None where the row names no class of the
    company's. The table's reader writes "Series A" of ordinary shares, and "Series A
    Preferred Stock" of the others; on the cover of a 13D/G the first may be either."""
    title, filed = row.get("share_class"), row.get("stake_percent")
    letter = series_letter(f"{title} shares") if class_letter(title) is None else class_letter(title)
    if not filed or letter not in classes:
        return None
    then = counts.classes_at((row.get("event_date") or row.get("source_date") or "")[:10]) if counts is not None else None
    return ordinary_classes(then).get(letter, classes[letter]) * filed / 100


#: How far a statement's total may lie above the issuer's own count and still be
#: the same shares on another day.
_SAME_TOTAL = 0.01


def _not_issued_yet(holding: dict, own: tuple[float, float], filed_percent: float | None, total: float,
                    as_of: str | None, counts: "sec_shares.SharesOverTime | None") -> float:
    """How many of the shares ``holding`` counts nobody has issued yet: units of
    the company's partnership, convertible notes, options. ``own``: its count and
    the total its percentage is of (`_in_own_shares`); ``total``: all the issuer's
    classes, as of ``as_of``.

    Known where the statement's own explanation was read (`held_shares`). Else
    it is what the statement's total has over all the classes of its day: the
    holder added its own to them. Over ALL classes, for a founder's units that
    each come with a Class B share are on the cover and counted already. Cox:
    160,814,930 over Charter's 114,454,222, and the difference is the whole count.

    0 where that says something else: the total is the issuer's own (a count
    divided again), its count of that day is as high, or nobody knows it, or the
    difference is more than the holder has. Above today's classes too: the last
    cover before NET Power's merger counts the shell's 43 million shares, and the
    123 million of Occidental's statement had been issued by the day it speaks of."""
    count, base = own
    if (held := holding.get("held_shares")) is not None:
        return count * (1 - held / holding["shares"])
    slack = max(_SAME_TOTAL * total, base * 0.06 / filed_percent if filed_percent else 0)     # a percentage of one decimal
    day = (holding.get("event_date") or holding.get("source_date") or "")[:10]
    if holding.get("filed_stake_percent") is not None or base - total <= slack or not day or not as_of:
        return 0.0
    issued = total
    if day < as_of[:10]:
        then = counts.classes_at(day) if counts is not None else None
        there_were = (sum(ordinary_classes(then).values()) or then.total) if then is not None else None
        if not there_were or base - there_were <= slack:
            return 0.0
        if _days_between(then.as_of, day) < _days_between(day, as_of):
            issued = there_were
    over = base - issued
    return min(over, count) if over <= count * 1.05 else 0.0


def _days_between(one: str | None, other: str | None) -> float:
    try:
        return abs((date.fromisoformat(one[:10]) - date.fromisoformat(other[:10])).days)
    except (TypeError, ValueError):
        return math.inf


def _shares_per_unit(base: float, title: str | None, counts: list[float], ratio: float | None) -> float | None:
    """How many shares one of what a holding counts is: 1, or ``ratio`` for
    depositary shares — whichever brings ``base``, the total its percentage was
    of, nearer to one of ``counts``, the issuer's own. A title says little: of a
    cover's "Class A ordinary shares; American Depositary Shares, each
    representing eight" the count may be of either, and Baidu's old holders
    counted receipts under "Class A ordinary shares".

    None where receipts, by the ratio or by the title, leave the base off by
    more than half a doubling: the ratio is another then, or the count is of
    something else. And for certificates, which stand for shares of several
    classes."""
    if names_a_certificate(title):
        return None
    def off(unit: float) -> float:
        return min(abs(math.log(base * unit / c)) for c in counts)
    unit = min((1.0, ratio), key=off) if ratio and ratio > 0 else 1.0
    return None if (unit != 1 or names_a_receipt(title)) and off(unit) > math.log(2) / 2 else unit


def unequal_classes(holdings: list[dict]) -> bool:
    """Do the issuer's classes trade at different prices (`PRICE_GAP`)? From
    the holdings that state a count AND its market value — 13F positions —
    by the class their title names: the median price per class, compared. A
    13F holding of several classes ("CL A, CL B NEW", findings item 340) has a
    price between theirs and is no witness."""
    prices: dict[str, list[float]] = {}
    for h in holdings:
        letter = class_letter(h.get("share_class"))
        if len({g.upper() for m in _LETTER.findall(h.get("share_class") or "") for g in m if g}) > 1:
            continue
        if letter and h.get("shares") and h.get("value_usd") and h["shares"] > 0 and h["value_usd"] > 0:
            prices.setdefault(letter, []).append(h["value_usd"] / h["shares"])
    mid = [sorted(v)[len(v) // 2] for v in prices.values()]
    return len(mid) >= 2 and max(mid) / min(mid) > PRICE_GAP


def newest_count(cik: str, several: bool, fetch_detail=None, fetch_cover=None) -> "sec_shares.SharesOutstanding | None":
    """The issuer's newest count. The concept API answers first and names no
    class: where there may be ``several``, the cover is read for the count per
    class (`sec_shares._shares_outstanding_from_cover`)."""
    detail = (fetch_detail or sec_shares.fetch_shares_outstanding_detail)(cik)
    if detail is not None and not detail.by_class and several:
        detail = (fetch_cover or sec_shares._shares_outstanding_from_cover)(cik) or detail
    return detail


def _classes_of(cik: str, several: bool, fetch_detail=None, fetch_cover=None,
                fetch_last=None) -> tuple[dict[str, float], int | None, "sec_shares.SharesOutstanding | None"]:
    """The issuer's ordinary classes a count can be divided by, how many the
    cover states, divisible or not (None: one), and the count itself
    (`newest_count`). A company without a current count has as many classes as
    its last cover states (`sec_shares.newest_cover`)."""
    detail = newest_count(cik, several, fetch_detail, fetch_cover)
    last = (fetch_last or sec_shares.newest_cover)(cik) if detail is None and several else detail
    return ordinary_classes(detail), len(stated_classes(last)) or None, detail


def _meant(e: dict, numbers: dict[str, str], classes: dict[str, float]) -> set[str]:
    """The letters of the classes the statement of a holding is about
    (`share_class.classes_meant`), by its holder's list where nothing else says it."""
    return (classes_meant(e.get("share_class"), e.get("cover_cusip"), numbers, classes)
            or {class_letter(other_classes.own_class(e.get(other_classes.PROP)))} - {None})


def _beside(e: dict, meant: set[str], classes: dict[str, float]) -> float:
    """How many shares of the issuer's other classes the holder has, by its own
    quarterly list (`app.other_classes`)."""
    return sum(r["shares"] for r in other_classes.told(e.get(other_classes.PROP))
               if (letter := class_letter(r["class"])) in classes and letter not in meant)


def _sisters(e: dict, standing: list[dict], about: dict[str, set[str]]) -> set[str]:
    """The classes the other filing groups with a party of this one are about: the
    Schwartz family has a line for Bio-Rad's Class A and one for its Class B."""
    parties = set(e.get("parties") or [])
    return {k for o in standing if parties & set(o.get("parties") or []) and o["rid"] != e["rid"] and not o.get("stale")
            for k in about[o["rid"]]}


def _leaves_out(e: dict, meant: set[str], detail: "sec_shares.SharesOutstanding | None", classes: dict[str, float],
                beside: set[str] = frozenset()) -> bool:
    """Whether a holding says nothing of shares its holder may well have: of a
    class that is traded and that its statement is not about, where nobody tells
    how many of it there are (`app.other_classes`), or only of a part of them.
    Where a statement does not say which class it is about, it is the largest of
    them. ``beside``: the classes another line of the same holder is about.

    Not where these classes together are next to nothing (`LEFT_OUT_MIN`), nor for
    the founders' class, which nobody can buy: a fund that reports Class A has none
    of it."""
    traded = {k for k, _ in (detail.listed if detail is not None else ()) if k in classes}
    if len(traded) < 2 or e.get("filing_type") == "13F":          # a position on a list is of all the classes it names
        return False
    told = {class_letter(r["class"]) for r in other_classes.told(e.get(other_classes.PROP)) if not r.get("partial")}
    silent = sorted(traded - meant - told - beside, key=lambda k: classes[k])
    return sum(classes[k] for k in (silent if meant else silent[:-1])) >= LEFT_OUT_MIN * sum(classes.values())


def mark_issuer(owned_id: str, classes: dict[str, float], detail: "sec_shares.SharesOutstanding | None",
                dry_run: bool = False, counts: "sec_shares.SharesOverTime | None" = None) -> dict:
    """Set the value on the issuer's open SEC holdings that have a count, or a
    percentage of a class from the issuer's own table (`_of_its_class`), and
    clear it where it no longer holds. What the parties of a 13D filing group
    hold together is the count and the percentage of the group's own holding
    (findings item 394). What a holder's own list says of the other classes is
    added (`_beside`), and where nobody says it the value is an "at least"
    (`_leaves_out`). ``detail``: the count ``classes`` are
    from, for its day, what a depositary share stands for and which classes are
    traded; ``counts``: the issuer's own of other days (`_not_issued_yet`). Returns
    {"set", "cleared", "kept", "unequal"} — the last when the classes' prices say
    they are not one share (`unequal_classes`) and nothing is set."""
    from app.db.arcadedb import run_sql
    out = {"set": 0, "cleared": 0, "kept": 0, "unequal": False}
    as_of = detail.as_of if detail is not None else None
    edges = run_sql(f"SELECT @rid AS rid, @out.@type AS olabel, @out.member_keys AS parties, filing_type, shares, stake_percent, "
                    f"voting_shares, bloc_percent, shares_outstanding, filed_stake_percent, held_shares, share_class, cover_cusip, "
                    f"until, stale, count_contradicts_percent, security_kind, value_usd, event_date, source_date, own_list_shares, "
                    f"{other_classes.PROP}, {', '.join(PROPS)} "
                    f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = 'sec-edgar'", {"id": owned_id})
    standing = [e for e in edges if not e.get("until")]
    if classes and unequal_classes(standing):
        out["unequal"], classes = True, {}
    total = sum(classes.values()) if classes else None
    numbers = classes_by_number((e.get("cover_cusip"), e.get("share_class")) for e in edges)
    about = {e["rid"]: _meant(e, numbers, classes) for e in standing}
    for e in edges:
        ratio = (detail.ads_ratio(e.get("event_date") or e.get("source_date")) or (None,))[0] if detail is not None else None
        shares, filed = (owned_together(e) if e.get("olabel") == "VotingGroup"
                         else (e.get("shares"), e.get("stake_percent")))
        if shares is None and is_table_filing(e.get("filing_type")):
            shares = _of_its_class(e, classes, counts)
        # a count its own percent contradicts is no count to divide (findings item 289), nor is one of preferred shares
        own = (None if e.get("until") or e.get("stale") or e.get("count_contradicts_percent") or e.get("security_kind")
               or e.get("own_list_shares") is not None
               else _in_own_shares(shares, filed, e.get("shares_outstanding"), e.get("share_class"), classes, ratio))
        if own and _split_since(e, own[1], classes, as_of, counts):
            own = None
        whole = round(total + _not_issued_yet(e, own, filed, total, as_of, counts)) if own else None
        pct = pct_of(own[0] + _beside(e, about[e["rid"]], classes), whole) if own else None
        new = dict.fromkeys(PROPS) if pct is None else {
            "company_percent": pct, "company_shares": whole, "company_as_of": as_of,
            "company_partial": _leaves_out(e, about[e["rid"]], detail, classes, _sisters(e, standing, about)) or None}
        if all(e.get(k) == new[k] for k in PROPS):
            out["kept"] += pct is not None
            continue
        out["set" if pct is not None else "cleared"] += 1
        if not dry_run:
            run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{k} = :{k}" for k in PROPS), new)
    return out


def _note_classes(owned_id: str, known, count: int | None, dry_run: bool) -> None:
    """How many classes of ordinary shares the issuer states, on its node
    (`share_classes`; unset for one class or none stated). The switch between
    ownership and voting power reads it (`app.stake_views`): with one class a
    holder's share of the company is its share of the vote, with several it is
    not — whether or not this holder's count could be divided. Berkshire's
    two classes are counted here although no holding of it gets a value, and
    Ferrari's special voting shares, which are no part of the capital. Until
    findings items 398 and 330 a foreign company's were not, and at Baidu, Nu
    Holdings, Viking and some fifty more a holder's percentage of one class
    stood as its votes."""
    if known == count or dry_run:
        return
    from app.db.arcadedb import run_sql
    run_sql("UPDATE Entity SET share_classes = :n WHERE id = :id", {"n": count, "id": owned_id})


def issuers(only: str | None = None) -> list[dict]:
    """The issuers with an SEC number that have an open SEC holding, or a value from
    an earlier run, with what tells whether they have several classes
    (`says_several`): {id, name, cik, known, country, votes_by_class, titles,
    marked}, by id. ``only``: one of them."""
    from app.db.arcadedb import run_query
    rows = [dict(r) for r in run_query(
        ("MATCH (e:Entity {id: $only})<-[r:OWNS]-() " if only else "MATCH ()-[r:OWNS]->(e:Entity) ")
        + "WHERE r.source_id = 'sec-edgar' AND e.sec_cik IS NOT NULL "
          "AND (r.company_percent IS NOT NULL OR r.until IS NULL) "
          "RETURN e.id AS id, e.name AS name, e.sec_cik AS cik, e.share_classes AS known, e.country AS country, "
          "e.votes_by_class AS votes_by_class, "
          "collect(DISTINCT r.share_class) AS titles, "
          "sum(CASE WHEN r.company_percent IS NOT NULL THEN 1 ELSE 0 END) AS marked", {"only": only})]
    return sorted(rows, key=lambda r: r["id"])


def says_several(issuer: dict) -> bool:
    """Whether the holders' titles or the company's own table say that it has more
    than one class of shares."""
    return any(names_a_class(t) for t in issuer.get("titles") or []) or bool(issuer.get("votes_by_class"))


def mark_all(dry_run: bool = False, only: str | None = None) -> dict:
    """The finishing step: every issuer with an SEC number one of whose open
    holdings names a lettered class, whose own table knows several, or that is a
    foreign company — and every issuer that carries a value from an earlier run,
    so it is cleared when the class is gone. Reads EDGAR (the issuer's share
    counts, and the filer record of one not known to be of the US); writes nothing else than these
    properties and the issuer's number of classes. ``only``: one issuer id, for
    the scrape that has just written its holders' statements.

    Every open holding's title counts, whether or not its own count can be
    divided: at Tradeweb and Biglari Holdings the only one to name a class is a
    13D filing group's, whose count is `voting_shares`. Asked for holdings with
    `shares`, both passed for companies with one class, and 50.8 % of Class A
    was shown as 50.8 % of the votes (findings item 400)."""
    res = {"issuers": 0, "multi_class": 0, "unequal": 0, "set": 0, "cleared": 0, "kept": 0, "failed": 0, "lines": []}
    with sec_client.filer_records_for_a_pass():
        for row in issuers(only):
            cik = str(row["cik"]).zfill(10)
            try:
                several = says_several(row) or (row.get("country") != "US" and sec_shares.files_20f(cik))
                if not several and not row.get("marked"):
                    continue
                classes, stated, detail = _classes_of(cik, several) if several else ({}, None, None)
                _note_classes(row["id"], row.get("known"), stated, dry_run)
                done = mark_issuer(row["id"], classes, detail, dry_run=dry_run, counts=sec_shares.SharesOverTime(cik))
            except Exception as exc:  # noqa: BLE001 - one issuer's lost request must not end the pass
                log.warning("company share: %s (%s) not read: %s", row.get("name"), row["id"], exc)
                res["issuers"] += 1
                res["failed"] += 1
                continue
            res["issuers"] += 1
            by_report = detail is not None and detail.unequal
            res["multi_class"] += bool(stated)
            res["unequal"] += done["unequal"] or by_report
            for k in ("set", "cleared", "kept"):
                res[k] += done[k]
            said = " + ".join(f"{k or 'common'} {int(v):,}" for k, v in sorted((detail.by_class if by_report else classes).items())) or "one class now"
            if done["unequal"] or by_report:
                why = "a share of one class is a part of another's by its own report" if by_report else "its classes trade at different prices"
                res["lines"].append(f"{row.get('name')}: {why}, no share of the whole company is stated ({said}); {done['cleared']} cleared")
            elif done["set"] or done["cleared"]:
                res["lines"].append(f"{row.get('name')}: {done['set']} set, {done['cleared']} cleared ({said})")
    return res


def mark_restated(owned_ids: Iterable[str]) -> None:
    """`mark_all` for the companies a holder has filed anew about, as its own
    scrape found (findings item 478): another count gets another share of the
    whole. Only where the issuer is known to have several classes — asking EDGAR
    about every company a manager holds is the finishing step's to do."""
    from app.db.arcadedb import run_sql
    ids = sorted({i for i in owned_ids if i})
    for row in run_sql("SELECT id FROM Entity WHERE id IN :ids AND share_classes >= 2", {"ids": ids}) if ids else []:
        mark_all(only=row["id"])
