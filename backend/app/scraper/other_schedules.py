"""The schedule a holder has beside the one its holding stands by, about another
class of the company's shares (findings item 375).

A Schedule 13D/G is about one class, so a holder of two files two. A scrape takes
each filer's newest statement, and the graph has one holding for a holder and a
company: of John C. Malone's two on Liberty Live the one on its Series A was read,
791,925 shares and 3.1 %, and nobody saw the 2,465,003 of its Series B, 97.4 % of
them with ten votes each. So the other statement is looked for, and what it says is
kept beside the holding (`app.other_classes`, a row with the statement's ``form``).
Where the holder's own quarterly list names that class as well, the list is newer
and it counts.

A filing group's other schedule is a line of its own (`group_history`, findings item
358), for another class may have other parties.

**When it counts** (`_in_force`, `_another_security`). The statement stands for today
as the holding's own has to: no last report, no exit after it, not too old for its
form. And its shares are still there beside those of the holding. Citadel reported
"Class B" of Asset Entities in August 2025 and "Class A" of Strive a quarter later,
which are the same shares after a merger. So the numbers of the two securities have
to be numbers of one issuer, the company's cover has to know the class, and the
holder's statements about the other class are no later amendments of this one: they
are as old as it is, or count theirs otherwise.

**Shares that are in both** (`_counted_already`). Who can turn Class B into Class A
reports them under both (rule 13d-3(d)(1)): the count of the one statement has them,
and so has the total its percentage is of. Such a row says so, and is not added.

`company_share.mark_all` asks, before it adds the classes up: for every company with
several in the finishing step, and for the one a scrape has just read. One request to
EDGAR's index of who filed about the company (`sec_client.statements_by_filer`), and
the statements of the holders that have more than one.
"""
from __future__ import annotations

import logging
from typing import NamedTuple

from app import other_classes
from app.claims import filing_family
from app.db.anchors import edges_sql
from app.scraper import sec_13dg, sec_13dg_xml, sec_client, sec_shares, security_kind
from app.share_class import classes_by_number, classes_meant, classes_named

log = logging.getLogger(__name__)

#: EDGAR has the schedules as fields since then. A typed one names its class
#: somewhere on its cover, and those in force are too few to read them all for it.
STRUCTURED_SINCE = "2024-12-01"


class _Read(NamedTuple):
    """One statement of a holder's about the company, as far as it takes to tell
    whose schedule it continues."""
    entry: dict
    classes: frozenset[str]        # the letters of the classes it is about
    number: str | None             # of the security on its cover, None where that is no valid one
    amendment: int                 # its number among the schedule's amendments: 0 for a schedule's first, -1 for one without
    kind: str | None               # `security_kind`: preferred stock, notes; None for shares


def _statements(entries: list[dict], cik: str, name: str, numbers: dict[str, str], classes: dict) -> list[_Read]:
    """The holder's own structured statements among ``entries``, newest first."""
    out = []
    for entry in entries:
        xml = (sec_13dg_xml._fetch_13dg_xml(cik, entry["accession"])
               if sec_13dg_xml._is_structured(entry["form_type"]) else None)
        if not xml or sec_client._cik10(xml.get("filer_cik") or "0") != entry["cik"]:
            continue
        title, number = xml.get("class_title"), xml.get("issuer_cusip")
        out.append(_Read(entry, frozenset(classes_meant(title, number, numbers, classes)), number,
                         (xml.get("amendment_no") or -1) if entry["form_type"].endswith("/A") else 0,
                         security_kind.kind(title, name)))
    return out


def _another_security(other: _Read, own: list[_Read], classes: dict) -> bool:
    """Whether the statement ``other`` is about shares that are there beside those of
    the holder's statements ``own`` (newest first), not about the same ones under an
    earlier name. ``classes``: those the company's cover counts, where it does."""
    if classes and not other.classes & classes.keys():
        return False
    if other.number and own[0].number and other.number[:6] != own[0].number[:6]:
        return False                        # of another issuer's making: a merger gave the shares a new number
    first, filed = own[-1], other.entry["file_date"]
    if first.entry["file_date"] <= filed or first.amendment == 0:
        return True                         # two schedules side by side, or one begun anew
    return -1 not in (first.amendment, other.amendment) and first.amendment != other.amendment + 1


def _in_force(name: str, cik: str, schedule: list[_Read]) -> dict | None:
    """The row for a ``schedule``, its statements newest first, or None where it
    stands for today no more."""
    for f in sec_13dg.fetch_ownership_filings(name, cik, limit=1, entries=[s.entry for s in schedule]):
        percent = f["stake_percent"] if f["stake_percent"] is not None else f["bloc_percent"]
        shares = f["shares"] if f["stake_percent"] is not None else f["voting_shares"]
        if (percent and shares and not f["until"] and not f["final_report"]
                and sec_13dg.still_speaks(f["form_type"], f["file_date"], None, percent)):
            title, letters = f["share_class"], " and ".join(sorted(schedule[0].classes))
            return {"class": title if classes_named(title) or not letters else f"Class {letters}", "shares": shares, "percent": percent,
                    "day": str(f["event_date"] or f["file_date"])[:10], "url": f["source_url"], "form": f["filing_type"]}
    return None


def beside(mine: set[str], entries: list[dict], cik: str, name: str, numbers: dict[str, str], classes: dict) -> list[dict]:
    """What a holder states of the classes its holding is not about: a row of
    `app.other_classes` for each it has a schedule in force about. ``mine``: the
    letters of the classes the holding is about; ``entries``: the holder's 13D/Gs about
    the company, newest first."""
    if len(entries) < 2 or not mine:
        return []
    read = _statements(entries, cik, name, numbers, classes)
    own = [s for s in read if s.classes & mine]
    others: dict[frozenset, list[_Read]] = {}
    for s in read:
        if own and s.classes and not s.classes & mine and s.kind == own[0].kind:
            others.setdefault(s.classes, []).append(s)
    rows = [_in_force(name, cik, schedule) for _, schedule in sorted(others.items(), key=lambda o: sorted(o[0]))
            if _another_security(schedule[0], own, classes)]
    return [r for r in rows if r]


def _counted_already(holding: dict, row: dict, mine: set[str], classes: dict[str, float],
                     counts: "sec_shares.SharesOverTime | None") -> bool:
    """Whether the ``holding``'s own count has the shares of ``row`` too. Then the total
    of its percentage, as filed, is above all the shares its class had on the day by about
    as many; Malone's of 3.1 % is not, for the statement says that it leaves the Series B
    out. By the cover of that time where there is one (``counts``): BlackRock's 5.02 % of
    Liberty Global's Class A is of six million shares more than today's ``classes`` have,
    and the company has bought those back since."""
    count, percent = holding.get("shares"), holding.get("filed_stake_percent") or holding.get("stake_percent")
    if not (count and percent) or count < row["shares"]:
        return False
    day = (holding.get("event_date") or holding.get("source_date") or "")[:10]
    then = counts.classes_at(day) if counts is not None and day else None
    there_were = sum(then.by_class.get(letter, 0) for letter in mine) if then is not None else 0
    there_were = there_were or sum(classes.get(letter, 0) for letter in mine)
    return bool(there_were) and count / percent * 100 - there_were >= row["shares"] / 2


def mark(owned_id: str, cik: str, name: str, classes: dict, dry_run: bool = False,
         counts: "sec_shares.SharesOverTime | None" = None) -> int:
    """Put beside each holder's statement on the company those it has in force about
    other classes, and take off what stands no more. ``classes``: those the company's
    cover counts (`company_share.ordinary_classes`), empty where it does not tell;
    ``counts``: the same on other days. Returns how many holdings changed. A holding keeps
    what it has where the index did not answer, or a document could not be fetched."""
    from app.db.arcadedb import run_sql
    edges = run_sql(f"SELECT @rid AS rid, @out.@type AS olabel, @out.sec_cik AS cik, filing_type, share_class, cover_cusip, until, "
                    f"stale, shares, stake_percent, filed_stake_percent, event_date, source_date, {other_classes.PROP} "
                    f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = 'sec-edgar'", {"id": owned_id})
    numbers = classes_by_number((e.get("cover_cusip"), e.get("share_class")) for e in edges)
    about = {e["rid"]: other_classes.meant(e, numbers, classes) for e in edges
             if e.get("cik") and e.get("olabel") != "VotingGroup" and not (e.get("until") or e.get("stale"))
             and filing_family(e.get("filing_type")) == "13dg"}
    filed = sec_client.statements_by_filer(cik, STRUCTURED_SINCE) if any(about.values()) else {}
    if filed is None:
        return 0
    changed = 0
    for e in edges:
        mine, rows = about.get(e["rid"]), []
        if mine:
            with sec_client.collect_lost_requests() as lost:
                rows = beside(mine, filed.get(sec_client._cik10(e["cik"])) or [], cik, name, numbers, classes)
                rows = [{**r, "counted": True} if _counted_already(e, r, mine, classes, counts) else r for r in rows]
            if lost:
                continue
        value = other_classes.with_reports(e.get(other_classes.PROP), rows)
        if value != e.get(other_classes.PROP):
            changed += 1
            if not dry_run:
                run_sql(f"UPDATE {e['rid']} SET {other_classes.PROP} = :said", {"said": value})
    return changed
