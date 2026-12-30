"""The questions to the reader of the announcements who leaves: what `manage.py
departure-reader` runs.

`departure_reader` says what a model is asked, what its answer may do and where it
lies. This module asks. It goes over the companies whose officers and directors the
graph knows, since a scrape reads the answers for them alone, and no scrape and no
rebuild comes here.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone

from app.scraper import departure_reader as dr
from app.scraper import footnote_model, sec_client, sec_insiders
from app.scraper.model_run import WAIT_MINUTES, Run
from app.scraper.who_leaves import leavers

READER = "departures"
EFFORT = "medium"


def _longest(text: str) -> int:
    """The longest answer a text may take, in tokens, what the model thinks before
    it included. An answer is a few lines a person, however long the text."""
    return max(4_000, len(text) // 3)


def _companies(company: str | None) -> list[dict]:
    """The companies with an SEC CIK and a seat: {"cik", "name", "people": the names
    of all who hold one there or held it — a rebuild has every seat open until it
    reads the announcement that ended it}."""
    from app.db.arcadedb import run_sql
    out: dict[str, dict] = {}
    for r in run_sql("SELECT @in.id AS id, @in.sec_cik AS cik, @in.name AS name, @out.full_name AS person "
                     "FROM HAS_ROLE WHERE @in.sec_cik IS NOT NULL") or []:
        if not company or company.casefold() in (r.get("name") or "").casefold() or company == r["id"]:
            one = out.setdefault(r["id"], {"cik": r["cik"], "name": r.get("name") or "", "people": set()})
            one["people"] |= {r["person"]} if r.get("person") else set()
    return [{**c, "people": sorted(c["people"])} for _, c in sorted(out.items()) if c["people"]]


def _announcements(company: str | None, lines: list[str]) -> Iterator[tuple[dict, dict]]:
    """(company, filing) of all 8-Ks a scrape reads who leaves from, the newest of
    every company first: a trial run then sees many companies, not one."""
    found = []
    for c in _companies(company):
        try:
            submissions = sec_client._submissions(c["cik"])
        except Exception as exc:  # noqa: BLE001 - one company EDGAR does not answer about
            lines.append(f"{c['name']}: its filings could not be listed ({exc})")
            continue
        c["issuer"] = sec_insiders.company_names(submissions)
        filings = sec_insiders.item_502_filings(c["cik"], submissions)[:sec_insiders.MAX_8K_FETCH]
        found += [(rank, len(found), c, filing) for rank, filing in enumerate(filings)]
    yield from ((c, filing) for *_, c, filing in sorted(found, key=lambda f: f[:2]))


def _record_of(filing: dict, text: str, c: dict) -> dict:
    """The filing's record: from the bucket, or made anew."""
    record = dr.SHELF.load(filing["url"])
    if record and record.get("v") == dr.RECORD_VERSION:
        return record
    return {"v": dr.RECORD_VERSION, **filing, "cik": str(c["cik"]), "company": c["name"], "text": text, "answers": [],
            "kept_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _said(departures: list[dict]) -> str:
    return ", ".join(f"{d['role'] or 'every seat'} until {d['until']}" for d in departures) or "stays, or no day"


def differences(record: dict, c: dict) -> list[str]:
    """What the second reading changes in a text, a line per person, and what the
    checks refused — for the person who runs the command."""
    ours = leavers(record["text"], c["people"], record["reported"], c["issuer"])
    both = dr.second_reading(ours, record, c["people"], c["issuer"])
    lines = []
    for name in c["people"]:
        before, after = ([d for d in reading if d["name"] == name] for reading in (ours, both))
        if before != after:
            lines.append(f"{name}: {_said(before)}  →  {_said(after)}" + "".join(f"\n      “{d['sentence']}”" for d in after[:1]))
    _, refused = dr.checked(record, c["issuer"])
    return [f"{record['reported']} {line}" for line in lines + [f"refused, {r['rejected']}: {r['name']}" for r in refused]]


def read_departures(company: str | None = None, limit: int | None = None, dry_run: bool = False, model: str | None = None,
                    again: bool = False, wait: float = WAIT_MINUTES) -> dict:
    """Ask the model about every announcement a scrape reads that names somebody of
    the company's people, tells nothing of anybody's health, and has no answer yet.
    Stops at the first `footnote_model.Unavailable`. Returns `Run.out`, its cases
    under "texts"."""
    run = Run(READER, "texts", dr.SHELF, dr.DepartureAnswer, dr.PROMPT, effort=EFFORT, model=model, again=again, limit=limit,
              dry_run=dry_run, wait=wait)
    out = run.out
    try:
        run.begin()
        asked: dict[str, dict] = {}                     # what goes to the model, and whose company it is
        for c, filing in _announcements(company, out["lines"]):
            text = sec_insiders.read_item_502(filing)
            if not text or not dr.names_one_of(text, c["people"], c["issuer"]):
                continue
            if dr.tells_of_health(text):
                out["lines"].append(f"{c['name']}, {filing['reported']}: not sent, it tells of somebody's health")
                continue
            out["texts"] += 1
            record = _record_of(filing, text, c)
            if have := dr.SHELF.answer_for(record):
                out["lines"] += [f"{c['name']}, {line}" for line in differences({**record, "answer": have}, c)]
            if run.add(record, dr.as_text(record), _longest(text)):
                asked[filing["url"]] = c
            if run.full:
                break
        for record in run.send():
            c = asked[record["url"]]
            out["lines"] += [f"{c['name']}, {line}" for line in differences(record, c)]
    except footnote_model.Unavailable as exc:
        out["stopped"] = str(exc)
    return out
