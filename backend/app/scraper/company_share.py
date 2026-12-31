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

Written only where it can be trusted (`company_percent`):

* the issuer states at least two classes of ordinary shares — one class, and
  the filed percentage already is the share of the company;
* the holding has a count;
* preferred shares and other classes with rights of their own are no part of
  the denominator (Pagaya's Series A preferred; Inter & Co's preference
  shares leave it with one ordinary class, so nothing is written);
* a 20-F filer is left out — its holders count depositary shares, and the
  ratio is another reading (`SharesOutstanding.ads_ratio`). That it has
  several classes is noted all the same (`share_classes`, `_note_classes`);
* the holding's own base — the total its percentage was a percentage of —
  lies between the count of its class and the count of all classes, give or
  take `DRIFT`. A statement older than a split does not: Pagaya's founders
  filed in 2022 and 2023 on a base of some 680 million shares, and their old counts
  over today's shares read 152 to 179 %;
* the holding is not stale (`mark-stale`): a statement nobody restated in its
  window is where a split hides that the base does not show — SB Management's
  2,700,000 shares of the shell Better Home merged into, 9.71 % in 2021, read
  14.2 % of the company it is today — and a stale holding is in no total;
* the classes are worth the same per share. Berkshire Hathaway's Class A is
  1,500 Class B: adding the two counts gives a company of 1.4 billion shares
  where there are 2.1 billion Class B equivalents. Nothing on a cover says
  so; the 13F holders' positions do — a count and its market value per class
  — and where two classes' prices lie more than `PRICE_GAP` apart no holding
  of the issuer gets a value (`unequal_classes`). An issuer without such
  positions in the graph is taken to have equal classes.

`mark_all` is the finishing step (`manage.py mark-company-shares`): it reads
the cover of every issuer one of whose holdings names a lettered class, sets
the value where the conditions hold and clears it where they stopped holding.
An issuer's own scrape runs it for that issuer, a holder's for the issuers
about which another statement of its own came in (`mark_restated`). The edge
writer leaves the value on the statement it was computed from and clears it
with another (`sec_writer._kept_marks`), so it never outlives its count.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable

from app.db.anchors import edges_sql
from app.scraper import sec_shares
from app.share_class import _LETTER, class_letter, names_a_class
from app.stake_figures import pct_of

log = logging.getLogger(__name__)

#: The three properties, set and cleared together.
PROPS: tuple = ("company_percent", "company_shares", "company_as_of")

#: How far a holding's own base may lie outside what the issuer states today
#: and still be the same shares — `sec_13dg._DENOMINATOR_DRIFT`'s reading of a
#: split: issues and buy-backs move a count, a split multiplies it.
DRIFT = 2.0

#: Two classes whose price per share differs by more than this are not one
#: share under two names — Berkshire's differ 1,500-fold, classes that convert
#: one for one trade within a few percent of each other.
PRICE_GAP = 1.5


def stated_classes(detail: "sec_shares.SharesOutstanding | None") -> dict[str, float]:
    """The issuer's classes of ordinary shares with their counts, as its cover
    states them — the lettered ones and the unlettered common share
    (`sec_shares._class_key`: a letter or ""). A class keyed by its XBRL member
    name is something else: preferred or preference shares, golden shares.
    Empty unless there are at least two."""
    by_class = (detail.by_class if detail is not None else None) or {}
    kept = {k: v for k, v in by_class.items() if v and (k == "" or (len(k) == 1 and k.isalpha()))}
    return kept if len(kept) >= 2 else {}


def ordinary_classes(detail: "sec_shares.SharesOutstanding | None") -> dict[str, float]:
    """The classes a holding's count can be divided by (`stated_classes`): none
    for a 20-F filer, whose holders count depositary shares."""
    return {} if detail is None or detail.foreign or detail.underlying else stated_classes(detail)


def company_percent(shares: float | None, filed_percent: float | None, filed_total: float | None,
                    title: str | None, classes: dict[str, float]) -> float | None:
    """`shares` as a percentage of all ordinary shares (`classes`, from
    `ordinary_classes`), or None where it cannot be said (module docstring).

    ``filed_total`` is the total the holding's own percentage was of
    (`shares_outstanding` on the edge); where the statement gave none it is
    what the count and the percentage imply."""
    if not shares or shares <= 0 or not classes:
        return None
    total = sum(classes.values())
    base = filed_total or (shares / (filed_percent / 100) if filed_percent and filed_percent > 0 else None)
    if not base:
        return None                          # nothing to tell an old count from a current one
    letter = class_letter(title)
    own_class = classes.get(letter) if letter is not None else None
    low = (own_class or min(classes.values())) / DRIFT
    if not low <= base <= total * DRIFT:
        return None                          # a split lies between the statement and today's count
    return pct_of(shares, total)      # None above 100 %, and for a share too small to state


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


def _classes_of(cik: str, lettered: bool, fetch_detail=None,
                fetch_cover=None) -> tuple[dict[str, float], str | None, int | None]:
    """The issuer's ordinary classes a count can be divided by, the day they
    were counted, and how many the cover states, divisible or not (None: one).
    The concept API answers first and names no class: where a holding does, the
    cover is read for the count per class (`sec_shares._shares_outstanding_from_cover`)."""
    fetch_detail = fetch_detail or sec_shares.fetch_shares_outstanding_detail
    fetch_cover = fetch_cover or sec_shares._shares_outstanding_from_cover
    detail = fetch_detail(cik)
    if detail is not None and not detail.by_class and lettered:
        detail = fetch_cover(cik) or detail
    return ordinary_classes(detail), (detail.as_of if detail else None), len(stated_classes(detail)) or None


def mark_issuer(owned_id: str, classes: dict[str, float], as_of: str | None, dry_run: bool = False) -> dict:
    """Set the value on the issuer's open SEC holdings that have a count, and
    clear it where it no longer holds. Returns {"set", "cleared", "kept",
    "unequal"} — the last when the classes' prices say they are not one share
    (`unequal_classes`) and nothing is set."""
    from app.db.arcadedb import run_sql
    out = {"set": 0, "cleared": 0, "kept": 0, "unequal": False}
    edges = run_sql(f"SELECT @rid AS rid, shares, stake_percent, shares_outstanding, share_class, until, stale, "
                    f"count_contradicts_percent, value_usd, {', '.join(PROPS)} FROM {edges_sql('OWNS', 'in')} "
                    "WHERE source_id = 'sec-edgar'", {"id": owned_id})
    if classes and unequal_classes([e for e in edges if not e.get("until")]):
        out["unequal"], classes = True, {}
    total = sum(classes.values()) if classes else None
    for e in edges:
        # a count its own percent contradicts is no count to divide (findings item 289)
        pct = None if e.get("until") or e.get("stale") or e.get("count_contradicts_percent") else company_percent(
            e.get("shares"), e.get("stake_percent"), e.get("shares_outstanding"), e.get("share_class"), classes)
        new = ({"company_percent": pct, "company_shares": total, "company_as_of": as_of} if pct is not None
               else dict.fromkeys(PROPS))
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
    a 20-F filer's too: until findings item 398 they were not, and at Baidu,
    Nu Holdings and some forty more a holder's percentage of Class A stood as
    its votes."""
    if known == count or dry_run:
        return
    from app.db.arcadedb import run_sql
    run_sql("UPDATE Entity SET share_classes = :n WHERE id = :id", {"n": count, "id": owned_id})


def mark_all(dry_run: bool = False, only: str | None = None) -> dict:
    """The finishing step: every issuer with an SEC number one of whose open
    holdings names a lettered class — and every issuer that carries a value
    from an earlier run, so it is cleared when the class is gone. Reads EDGAR
    (the issuer's share counts); writes nothing else than the three
    properties and the issuer's number of classes. ``only``: one issuer id, for
    the scrape that has just written its holders' statements.

    Every open holding's title counts, whether or not its own count can be
    divided: at Tradeweb and Biglari Holdings the only one to name a class is a
    13D filing group's, whose count is `voting_shares`. Asked for holdings with
    `shares`, both passed for companies with one class, and 50.8 % of Class A
    was shown as 50.8 % of the votes (findings item 400)."""
    from app.db.arcadedb import run_query
    rows = [dict(r) for r in run_query(
        ("MATCH (e:Entity {id: $only})<-[r:OWNS]-() " if only else "MATCH ()-[r:OWNS]->(e:Entity) ")
        + "WHERE r.source_id = 'sec-edgar' AND e.sec_cik IS NOT NULL "
          "AND (r.company_percent IS NOT NULL OR r.until IS NULL) "
          "RETURN e.id AS id, e.name AS name, e.sec_cik AS cik, e.share_classes AS known, "
          "collect(DISTINCT r.share_class) AS titles, "
          "sum(CASE WHEN r.company_percent IS NOT NULL THEN 1 ELSE 0 END) AS marked", {"only": only})]
    res = {"issuers": 0, "multi_class": 0, "unequal": 0, "set": 0, "cleared": 0, "kept": 0, "failed": 0, "lines": []}
    for row in sorted(rows, key=lambda r: r["id"]):
        lettered = any(names_a_class(t) for t in row.get("titles") or [])
        if not lettered and not row.get("marked"):
            continue
        res["issuers"] += 1
        try:
            classes, as_of, stated = _classes_of(str(row["cik"]).zfill(10), lettered) if lettered else ({}, None, None)
        except Exception as exc:  # noqa: BLE001 - one issuer's lost request must not end the pass
            log.warning("company share: %s (%s) not read: %s", row.get("name"), row["id"], exc)
            res["failed"] += 1
            continue
        _note_classes(row["id"], row.get("known"), stated, dry_run)
        done = mark_issuer(row["id"], classes, as_of, dry_run=dry_run)
        res["multi_class"] += bool(stated)
        res["unequal"] += done["unequal"]
        for k in ("set", "cleared", "kept"):
            res[k] += done[k]
        said = " + ".join(f"{k or 'common'} {int(v):,}" for k, v in sorted(classes.items())) or "one class now"
        if done["unequal"]:
            res["lines"].append(f"{row.get('name')}: its classes trade at different prices, no share of the "
                                f"whole company is stated ({said}); {done['cleared']} cleared")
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
