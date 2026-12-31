"""
A holding across a share merger, where the holder owned BOTH companies
(findings item 309).

A 13D/G percentage is recalculated when the issuer counts more shares than the
statement divided by (`sec_13dg._restate_against_newest_denominator`): the
holder's count over the newer total. Across a merger paid in shares that is
right for a holder of the acquirer alone — and too low for a holder of the
target as well, which received new shares for its old ones. BlackRock filed
15.2 % of MasterBrand and 15.0 % of American Woodmark; after their merger its
MasterBrand statement read 9.51 % where it holds about 15.

What the holder holds now is its old count plus its part of the shares the
acquirer issued:

    estimate = recalculated percent + target percent × issued shares ÷ total now

* *issued shares* are the acquirer's own counts around the closing — the
  last before the day, the first from it (`issued`). No exchange ratio is
  read: what the target's holders received together is what the count rose
  by, and each of them received its percentage of that.
* *target percent* is the holder's last 13D/G statement about the target,
  as of the closing or before it (`_target_statement`), by the same filer
  number.

It is an ESTIMATE and is stored as one, beside the recalculated percentage
(`merger_percent`, with what it stands on: `merger_target_percent`,
`merger_target_name`, `merger_day`, `merger_source_url`) — `stake_percent`
stays what the statement and the issuer's count say. `app.stake_views` puts
it into the ownership reading, with its basis.

Back-tested before it was built (2026-12-20, `docs/sec-edgar/13dg.md`): 303
share mergers on EDGAR since 2024, 48 holders with a statement on both
companies before the closing and one on the acquirer after it. The next filed
percent lay a median 1.03 points from this estimate, 1.96 from the
recalculated percent and 1.25 from the percent as filed; within one point 23,
8 and 8. The recalculated percent was BELOW the next filed one for 45 of 48;
the estimate above it for 22. What is left is the holder's own trading: where
its count moved less than a tenth, the estimate was within one point for 13
of 17.

Written only inside what was tested:

* the holding is an open, not stale 13D/G statement from before the closing,
  recalculated against a total from the closing's day or later;
* its count holds issued shares only (no `held_shares` split, no ceiling, no
  other security, no share of a multi-class company);
* the acquirer's count rose by `MIN_RISE` to `MAX_RISE` across the closing —
  less is no merger's issue, more is a reverse merger or a split;
* one merger lies between the statement and the total, not two;
* the target statement is at most `TARGET_MAX_AGE_DAYS` old at the closing
  and reports a position: an exit is the holder's last word.

A holder of the target alone gets nothing: its part of the issued shares is a
lower bound of a holding no statement about the acquirer states.

`mark_all` is the finishing step (`manage.py mark-merger-estimates`), after
`mark-share-deals`, whose list (`Entity.sec_deals`) names the mergers; the
issuer's own scrape runs it for that issuer. The SEC writer leaves the estimate
on the statement it was made for and clears it with another
(`sec_writer._kept_marks`): the holder's next one is the answer it stood in for.
"""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta

from app import share_deals
from app.db.anchors import edges_sql
from app.scraper import sec_client, sec_shares

log = logging.getLogger(__name__)

#: The five properties, set and cleared together.
PROPS: tuple = ("merger_percent", "merger_target_percent", "merger_target_name", "merger_day", "merger_source_url")

#: The acquirer's count across the closing, new over old: the back-test's
#: range. Under 5 % more is ordinary issuance; above three times the count a
#: reverse merger (findings item 312) or a split stands between the two.
MIN_RISE, MAX_RISE = 1.05, 3.0

#: How old the holder's statement about the target may be at the closing: a
#: 13G is amended within 45 days of each year's end, so the last word of a
#: holder that still held is a year and some weeks old at the most. In the
#: back-test 44 of 48 lay inside it (median error 0.97 against 1.96).
TARGET_MAX_AGE_DAYS = 550

#: The target's statements read for one holder, at the most — the newest as
#: of the closing is among its last few.
TARGET_READS = 4

#: Hits of the target's index looked through for the holder.
INDEX_SCAN = 800

_STATEMENT = re.compile(r"13[DG]", re.I)


def _day(value) -> str | None:
    text = str(value or "")[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else None


def _back(day: str, days: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


def estimate(now_percent: float | None, total_now: float | None, old: float | None, new: float | None,
             target_percent: float | None) -> float | None:
    """The holder's percent of the merged company: its recalculated percent
    plus its part of the issued shares over the total the percent is of. None
    where a number is missing, the count did not rise as a merger's does, the
    target part is nothing, or the result is no percentage."""
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
               for v in (now_percent, total_now, old, new, target_percent)):
        return None
    if not MIN_RISE <= new / old <= MAX_RISE:
        return None
    added = target_percent * (new - old) / total_now
    result = round(now_percent + added, 2)
    if round(added, 2) <= 0 or result > 100:
        return None
    return result


def issued(counts: "sec_shares.SharesOverTime", day: str) -> tuple[float, float] | None:
    """The acquirer's own share count before the closing and from it: (old,
    new), or None where it stated none on a side, states classes, or files 20-F."""
    before, after = counts.at(_back(day, 1)), counts.first_from(day)
    if before is None or after is None or len(before.by_class or {}) > 1 or before.foreign or after.foreign:
        return None                     # a 20-F filer's holders count depositary shares: another reading
    return before.total, after.total


def _target_entries(target_cik: str) -> dict[str, list[dict]] | None:
    """Per filer, the 13D/G filings about the target that EDGAR's index lists,
    newest first — every one, where `table_pass._statement_filers` keeps the
    newest alone: after a merger that is the holder's exit. None when the
    index did not answer."""
    import httpx
    from app.scraper import sec_writer
    own = sec_client._cik10(target_cik)
    hits: list[dict] = []
    try:
        while len(hits) < INDEX_SCAN:
            res = sec_client.search({"ciks": own, "forms": sec_writer._STATEMENT_FORMS, "from": len(hits)})
            page = (res.get("hits") or {}).get("hits") or []
            hits += page
            if not page or len(hits) >= (((res.get("hits") or {}).get("total") or {}).get("value") or 0):
                break
    except httpx.HTTPError as exc:
        log.warning("merger estimate: the index of 13D/G filers of CIK %s did not answer: %s", target_cik, exc)
        return None
    per: dict[str, dict[str, dict]] = {}
    for hit in sec_client._hits_about(hits, own):
        src = hit.get("_source") or {}
        accession, filed = src.get("adsh"), _day(src.get("file_date"))
        if not accession or not filed:
            continue
        for party in src.get("ciks") or []:
            party = sec_client._cik10(party)
            if party != own:
                per.setdefault(party, {})[accession] = {
                    "cik": party, "file_date": filed, "form_type": src.get("form") or src.get("file_type") or "",
                    "accession": accession, "index_url": sec_client._filing_index_url(target_cik, accession)}
    return {party: sorted(found.values(), key=lambda e: e["file_date"], reverse=True) for party, found in per.items()}


def _target_statement(target_name: str | None, target_cik: str, entries: list[dict], holder_cik: str,
                      day: str) -> dict | None:
    """The holder's last statement about the target as of the closing:
    {"percent", "day", "url"} — None where it has none in
    `TARGET_MAX_AGE_DAYS`, where that one is an exit, a ceiling or a count
    with shares still to be issued, or where it could not be read."""
    from app.scraper import sec_13dg
    floor = _back(day, TARGET_MAX_AGE_DAYS)
    for entry in [e for e in entries if e["file_date"] >= floor][:TARGET_READS]:
        read: list[dict] = []
        exits: list[tuple] = []
        try:
            sec_13dg.fetch_ownership_filings(target_name or target_cik, target_cik, entries=[entry], as_filed=read,
                                             exit_days=exits)
        except Exception as exc:  # noqa: BLE001 - one statement that cannot be read ends this holder, not the pass
            log.warning("merger estimate: %s of CIK %s not read: %s", entry["accession"], target_cik, exc)
            return None
        mine = [h for h in read if h.get("investor_cik") and sec_client._cik10(h["investor_cik"]) == holder_cik]
        as_of = _day(mine[0].get("event_date")) if mine else None
        as_of = as_of or entry["file_date"]
        if as_of > day:
            continue                    # a statement from after the closing: look at the one before it
        if not mine:
            return None                 # an exit, or a statement the reader set aside: nothing to add
        h = mine[0]
        if as_of < floor or h.get("stake_is_upper_bound") or h.get("unissued_shares") or h.get("own_conversion"):
            return None
        pct = h.get("stake_percent")
        if not isinstance(pct, (int, float)) or pct <= 0:
            return None
        return {"percent": float(pct), "day": as_of, "url": entry["index_url"]}
    return None


def _holder_cik(edge: dict) -> str | None:
    cik = edge.get("holder_cik") or (str(edge.get("holder_id") or "")[4:] if str(edge.get("holder_id") or "").startswith("sec:") else None)
    return sec_client._cik10(cik) if cik and str(cik).strip().isdigit() else None


def eligible(edge: dict, mergers: list[dict]) -> dict | None:
    """The merger a holding gets an estimate for, or None: the holding is
    inside what was tested (module docstring) and exactly one of the issuer's
    share mergers closed between its statement and its total."""
    if edge.get("until") or edge.get("stale") or not _STATEMENT.search(str(edge.get("filing_type") or "")):
        return None
    if (edge.get("held_shares") is not None or edge.get("stake_is_upper_bound") or edge.get("security_kind")
            or edge.get("count_contradicts_percent")       # no figure to estimate from (item 289)
            or edge.get("company_percent") is not None):
        return None
    statement, total_day = _day(edge.get("event_date")) or _day(edge.get("source_date")), _day(edge.get("denominator_date"))
    if not statement or not total_day or not _holder_cik(edge):
        return None
    between = [m for m in mergers if statement < m["day"] <= total_day]
    return between[0] if len(between) == 1 else None


def mark_issuer(owned_id: str, cik: str, deals: list[str] | None, dry_run: bool = False,
                counts=None, target_entries=None, target_statement=None) -> dict:
    """Set the estimate on the issuer's holdings it holds for and clear it
    where it stopped holding. ``deals``: the issuer's `sec_deals`. Returns
    {"set", "cleared", "kept", "lines"}. Raises what EDGAR raises: the caller
    keeps what the issuer had."""
    from app.db.arcadedb import run_sql
    out = {"set": 0, "cleared": 0, "kept": 0, "lines": []}
    mergers = [m for m in (share_deals.parse(d) for d in deals or [])
               if m and m["kind"] == share_deals.SHARE_MERGER and m.get("other_cik")]
    edges = run_sql(
        "SELECT @rid AS rid, stake_percent, shares_outstanding, denominator_date, event_date, source_date, filing_type, "
        "until, stale, held_shares, stake_is_upper_bound, count_contradicts_percent, security_kind, company_percent, "
        f"@out.sec_cik AS holder_cik, @out.id AS holder_id, @out.name AS holder_name, {', '.join(PROPS)} "
        f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = 'sec-edgar'", {"id": owned_id})
    counts = counts or sec_shares.SharesOverTime(sec_client._cik10(cik))
    target_entries = target_entries or _target_entries
    target_statement = target_statement or _target_statement
    rises: dict[str, tuple | None] = {}
    indexes: dict[str, dict | None] = {}
    for e in edges:
        new = dict.fromkeys(PROPS)
        merger = eligible(e, mergers)
        if merger:
            day, target = merger["day"], merger["other_cik"]
            if day not in rises:
                rises[day] = issued(counts, day)
            if target not in indexes:
                indexes[target] = target_entries(target)
            if indexes[target] is None:
                raise OSError(f"the index of the target's filers ({target}) did not answer")
            holder = _holder_cik(e)
            found = (target_statement(merger.get("other_name"), target, indexes[target].get(holder) or [], holder, day)
                     if rises[day] and indexes[target].get(holder) else None)
            pct = estimate(e.get("stake_percent"), e.get("shares_outstanding"), *(rises[day] or (None, None)),
                           found["percent"] if found else None)
            if pct is not None:
                new = {"merger_percent": pct, "merger_target_percent": found["percent"],
                       "merger_target_name": merger.get("other_name"), "merger_day": day,
                       "merger_source_url": found["url"]}
        if all(e.get(k) == new[k] for k in PROPS):
            out["kept"] += new["merger_percent"] is not None
            continue
        if new["merger_percent"] is not None:
            out["set"] += 1
            out["lines"].append(f"{e.get('holder_name')}: {e.get('stake_percent')} % recalculated, about "
                                f"{new['merger_percent']} % with its {new['merger_target_percent']} % of "
                                f"{new['merger_target_name']} (merger of {new['merger_day']})")
        else:
            out["cleared"] += 1
        if not dry_run:
            run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{k} = :{k}" for k in PROPS), new)
    return out


def mark_all(dry_run: bool = False, only: str | None = None) -> dict:
    """The finishing step: every issuer with an SEC number whose list of
    reported deals (`sec_deals`) names a share merger — and every issuer one
    of whose holdings carries an estimate from an earlier run, so it is
    cleared when it no longer holds. Reads EDGAR (the issuer's share counts,
    the target's 13D/G filers and their statements); writes the five
    properties and nothing else. ``only``: one issuer id, for the scrape that
    has just written its holders' statements."""
    from app.db.arcadedb import run_query, run_sql
    ids = {r["id"] for r in run_sql("SELECT id FROM Entity WHERE " + ("id = :only AND " if only else "")
                                    + "sec_deals IS NOT NULL", {"only": only})}
    ids |= {r["id"] for r in run_query(
        ("MATCH (e:Entity {id: $only})<-[r:OWNS]-() " if only else "MATCH ()-[r:OWNS]->(e:Entity) ")
        + "WHERE r.merger_percent IS NOT NULL RETURN DISTINCT e.id AS id", {"only": only})}
    res = {"issuers": 0, "set": 0, "cleared": 0, "kept": 0, "failed": 0, "lines": []}
    for issuer_id in sorted(ids):
        rows = run_sql("SELECT id, name, sec_cik, sec_deals, share_classes FROM Entity WHERE id = :id", {"id": issuer_id})
        if not rows or not rows[0].get("sec_cik"):
            continue
        node = rows[0]
        # an issuer with several classes of ordinary shares states no one count to take the issue from
        deals = [] if (node.get("share_classes") or 0) >= 2 else node.get("sec_deals")
        res["issuers"] += 1
        try:
            done = mark_issuer(issuer_id, str(node["sec_cik"]), deals, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - one issuer's lost request must not end the pass
            log.warning("merger estimate: %s (%s) not read: %s", node.get("name"), issuer_id, exc)
            res["failed"] += 1
            continue
        for k in ("set", "cleared", "kept"):
            res[k] += done[k]
        res["lines"] += [f"{node.get('name')} ← {line}" for line in done["lines"]]
        if done["cleared"]:
            res["lines"].append(f"{node.get('name')}: {done['cleared']} estimate(s) cleared")
    return res
