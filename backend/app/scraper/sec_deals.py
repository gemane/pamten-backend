"""What a company reported as completed between its holders' statements and
a much larger share count — EDGAR's index only (findings items 257 and 309).

`app.share_deals` says what is stored and why. This is the reader and the
finishing step that writes it (`manage.py mark-share-deals`).

Two things on EDGAR say it without reading prose:

* The company's list of filings names every 8-K with its items. Item 2.01 is
  "Completion of Acquisition or Disposition of Assets": the day the company
  reported that a deal closed.
* A Form 425 is a merger communication under Rule 425, filed only where
  securities are offered in the deal. Its index page names both sides with
  their CIKs — "Filed by" and "Subject" — whichever of the two filed it. The
  one that is not the company is the other party.

The two are joined by the 8-K's own words: the completion counts as that
merger only when the 8-K names the other party. A company can run a share
merger and close an unrelated cash purchase in the same months (QXO), and a
date alone would pair them. What the first Form 425 names is not enough
either: MasterBrand's and Waters' name only themselves, so the newest few
before the completion are read until another registrant appears.

A reverse merger — a private company taking over a listed one that keeps its
CIK under a new name (Jade Biosciences, formerly Aerovate) — names nobody
else on a Form 425: it stays a plain `completion` (findings item 312).

Cost: the filer record (one request, kept for the pass), per completion its
8-K and at most `MAX_INDEXES` index pages. Only issuers whose share total
rose by `share_deals.NOTABLE_RISE_PCT` for one of its holders are asked — 115
on dev.
"""
from __future__ import annotations

import html as html_lib
import logging
import re
from datetime import date, timedelta

from app import share_deals
from app.scraper import sec_client

log = logging.getLogger(__name__)

#: How many Form 425 index pages one completion may cost.
MAX_INDEXES = 6
#: How long before its completion a merger's communications are looked for:
#: a bank merger waits a year for its approvals (CNB + ESSA: announced
#: January, closed July), Skyworks + Qorvo took eleven months.
LOOK_BACK_DAYS = 550
#: Within so many days a second 8-K naming the same company is the same merger.
REPEAT_DAYS = 30

#: Every company block of a filing's index page: the name (which may hold
#: brackets of its own, findings item 273), its role and the block's CIK.
_PARTY = re.compile(
    r'class="companyName">\s*((?:(?!\((?:Subject|Filed by|Filer)\))[^<])+?)\s*\((Subject|Filed by|Filer)\)'
    r'(?:(?!class="companyName").)*?CIK=(\d+)', re.DOTALL | re.IGNORECASE)

#: Words that end a company's name without being it.
_LEGAL_FORMS = frozenset("inc incorporated corp corporation co company ltd limited llc lp plc sa nv ag se "
                         "holdings holding group the of and de".split())


def parties(index_html: str) -> list[tuple[str, str]]:
    """(10-digit CIK, name) of every company an index page names, each once."""
    out: dict[str, str] = {}
    for name, _, cik in _PARTY.findall(index_html or ""):
        out.setdefault(cik.zfill(10), html_lib.unescape(re.sub(r"\s+", " ", name).strip()))
    return list(out.items())


def filers(index_html: str) -> set[str]:
    """10-digit CIKs of those who filed what an index page shows — not of the
    company it is about, unless that filed it itself."""
    return {cik.zfill(10) for _, role, cik in _PARTY.findall(index_html) if role.lower() != "subject"}


def name_pattern(name: str | None) -> re.Pattern | None:
    """What a text must hold to name this company: its first two words, or
    its first alone where a legal form follows ("PACIFIC PREMIER BANCORP INC"
    → pacific premier; "Qorvo, Inc." → qorvo; "Mr. Cooper Group Inc." → mr
    cooper; "INTERPUBLIC GROUP OF COMPANIES, INC." → interpublic — the words
    after "Group of" are not how an 8-K speaks of it), as whole words with
    anything but letters between them. None for a name of legal forms only."""
    words: list[str] = []
    for w in re.findall(r"[a-z0-9]+", (name or "").lower()):
        if w in _LEGAL_FORMS:
            if words:
                break
            continue                      # a leading "The"
        words.append(w)
        if len(words) == 2:
            break
    if not words or len("".join(words)) < 3:
        return None
    return re.compile(r"(?<![a-z0-9])" + r"[^a-z0-9]+".join(map(re.escape, words)) + r"(?![a-z0-9])")


def _names(text: str, name: str | None) -> bool:
    pattern = name_pattern(name)
    return bool(pattern and pattern.search(text))


def _plain(document: str) -> str:
    """A filing document as lower-case words: tags and entities out, so a
    name broken over two elements still reads as one."""
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", document or "")).lower()


def _own_names(record: dict) -> list[str]:
    """The company's name and its former ones, as its filer record has them."""
    return [n for n in [record.get("name"), *[(f or {}).get("name") for f in record.get("formerNames") or []]] if n]


def _filings(record: dict) -> list[dict]:
    recent = (record.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    blank = [""] * len(forms)
    return [{"form": f, "day": d, "items": i or "", "accession": a, "document": doc or ""}
            for f, d, i, a, doc in zip(forms, recent.get("filingDate") or blank, recent.get("items") or blank,
                                       recent.get("accessionNumber") or blank, recent.get("primaryDocument") or blank)]


def _earlier(day: str, days: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


def completed(cik: str, after: str, until: str) -> list[str]:
    """The deals the company reported as completed after ``after`` and on or
    before ``until``, as `share_deals` entries, oldest first."""
    cik10 = sec_client._cik10(cik)
    record = sec_client._submissions(cik10)
    filings = _filings(record)
    # a party the company's own name would pass for cannot be told from the
    # company in its own 8-K: "USA Rare Earth, LLC", the private company the
    # listed "USA Rare Earth, Inc." took its name from, read as the other side
    # of every later completion — it is a reverse merger's case (item 312)
    own = " ".join(_plain(n) for n in _own_names(record))
    indexes: dict[str, list[tuple[str, str]]] = {}

    def others(accession: str) -> list[tuple[str, str]]:
        if accession not in indexes:
            page = sec_client._get_text(sec_client._filing_index_url(cik10, accession))
            indexes[accession] = [(c, n) for c, n in parties(page) if c != cik10 and not _names(own, n)]
        return indexes[accession]

    out: list[str] = []
    merged: dict[str, str] = {}          # other CIK → the day its merger was reported
    for f in sorted(filings, key=lambda f: f["day"]):
        if f["form"] != "8-K" or "2.01" not in f["items"] or not after < f["day"] <= until:
            continue
        url = sec_client._filing_index_url(cik10, f["accession"])
        other = None
        communications = [c for c in filings if c["form"] == "425"
                          and _earlier(f["day"], LOOK_BACK_DAYS) <= c["day"] <= f["day"]]
        if communications and f["document"]:
            text = _plain(sec_client._get_text(
                f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(cik10)}/{f['accession'].replace('-', '')}/{f['document']}"))
            tried: set[str] = set()
            for c in sorted(communications, key=lambda c: c["day"], reverse=True)[:MAX_INDEXES]:
                for other_cik, name in others(c["accession"]):
                    if other is None and other_cik not in tried and _names(text, name):
                        other = (other_cik, name)
                    tried.add(other_cik)
                if other:
                    break
        if other and other[0] in merged:
            # a merger completes once; a second 8-K of its days repeats it
            # (Rocket + Redfin: 30 June and 1 July), a later one is another deal
            if _earlier(f["day"], REPEAT_DAYS) <= merged[other[0]]:
                continue
            other = None
        if other:
            merged[other[0]] = f["day"]
        made = (share_deals.entry(f["day"], share_deals.SHARE_MERGER, other[0], other[1], url) if other
                else share_deals.entry(f["day"], share_deals.COMPLETION, None, None, url))
        if made and made not in out:
            out.append(made)
    return out


def _window(totals: list[dict]) -> tuple[str, str] | None:
    """From the earliest statement a notable rise is measured from to the day
    of the last total that rose so — None when no total did."""
    notable = [t for t in totals if t.get("rise_percent") is not None and t.get("statements_from")]
    if not notable:
        return None
    return min(t["statements_from"] for t in notable), max(t["as_of"] for t in notable)


def _day(value) -> str | None:
    day = str(value or "")[:10]
    return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else None


def _holding_windows() -> dict[str, tuple[str, str]]:
    """Per issuer, from the earliest statement of an open recalculated
    holding the total moved by a tenth or more to the last such total's
    day. The holdings themselves, not their history: a history row is written
    for a change at 5 % or more only, and a holder that filed 4.9 % is
    recalculated across a merger all the same — Omnicom, Columbia Banking and
    Rocket have no such row at all."""
    from app.db.arcadedb import run_query
    out: dict[str, tuple[str, str]] = {}
    for r in run_query(
            "MATCH ()-[r:OWNS]->(e:Entity) WHERE r.source_id = 'sec-edgar' AND r.filed_stake_percent IS NOT NULL "
            "AND r.until IS NULL AND e.sec_cik IS NOT NULL "
            "RETURN e.id AS id, r.filed_stake_percent AS filed, r.stake_percent AS now, r.event_date AS event_day, "
            "r.source_date AS filed_day, r.denominator_date AS total_day", {}):
        start, end = _day(r.get("event_day")) or _day(r.get("filed_day")), _day(r.get("total_day"))
        if not start or not end or share_deals.rise_percent([(r.get("filed"), r.get("now"))]) is None:
            continue
        known = out.get(r["id"])
        out[r["id"]] = (min(start, known[0]), max(end, known[1])) if known else (start, end)
    return out


def mark_all(dry_run: bool = False, only: str | None = None) -> dict:
    """The finishing step: for every issuer with an SEC number whose holders
    were recalculated against a share total a tenth or more above their
    statements — as the open holdings say it (`_holding_windows`) or the
    stake history the timeline reads (`_window`) — the deals it reported as
    completed in between; and every issuer that carries a list from an
    earlier run, so it is cleared when the rise is gone. Reads EDGAR; writes
    `Entity.sec_deals` and nothing else. ``only``: one issuer id."""
    from app.db.arcadedb import run_sql
    from app.stake_history import TYPE, history_for_entity, share_totals
    holdings = _holding_windows()
    ids = {r["to_id"] for r in run_sql(f"SELECT DISTINCT to_id FROM {TYPE} WHERE restated = true", {}) if r.get("to_id")}
    ids |= {r["id"] for r in run_sql("SELECT id FROM Entity WHERE sec_deals IS NOT NULL", {})} | set(holdings)
    res = {"issuers": 0, "risen": 0, "mergers": 0, "completions": 0, "set": 0, "cleared": 0, "kept": 0,
           "failed": 0, "lines": []}
    for issuer_id in sorted(ids):
        if only and issuer_id != only:
            continue
        rows = run_sql("SELECT id, name, sec_cik, sec_deals FROM Entity WHERE id = :id", {"id": issuer_id})
        if not rows or not rows[0].get("sec_cik"):
            continue
        node = rows[0]
        res["issuers"] += 1
        windows = [w for w in (_window(share_totals(history_for_entity(issuer_id), issuer_id)),
                               holdings.get(issuer_id)) if w]
        window = (min(w[0] for w in windows), max(w[1] for w in windows)) if windows else None
        deals: list[str] = []
        if window:
            res["risen"] += 1
            try:
                deals = completed(str(node["sec_cik"]), *window)
            except Exception as exc:  # noqa: BLE001 - one issuer's lost request must not end the pass
                log.warning("share deals: %s (%s) not read: %s", node.get("name"), issuer_id, exc)
                res["failed"] += 1
                continue
        known = list(node.get("sec_deals") or [])
        parsed = [p for p in map(share_deals.parse, deals) if p]
        res["mergers"] += sum(p["kind"] == share_deals.SHARE_MERGER for p in parsed)
        res["completions"] += sum(p["kind"] == share_deals.COMPLETION for p in parsed)
        if deals == known:
            res["kept"] += bool(deals)
            continue
        res["set" if deals else "cleared"] += 1
        said = "; ".join(f"{p['day']} {'merger with ' + p['other_name'] if p['other_name'] else 'a completion'}"
                         for p in parsed) or "none any more"
        res["lines"].append(f"{node.get('name')}: {said} (statements from {window[0]}, total of {window[1]})"
                            if window else f"{node.get('name')}: cleared, its share total no longer stands a tenth above")
        if not dry_run:
            run_sql("UPDATE Entity SET sec_deals = :v WHERE id = :id", {"v": deals or None, "id": issuer_id})
    return res
