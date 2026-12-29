"""The questions to the second reader of an ownership table: what `manage.py
second-reader` runs.

`second_reader` says what a model is asked, what its answer may do and where it
lies. This module asks. It goes over the companies of the table pass, which reads
the answers, so it stands above both, and no scrape and no rebuild comes here.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.scraper import footnote_model, sec_client, table_pass
from app.scraper import proxy_statement as ps
from app.scraper import second_reader as sr
from app.scraper.model_run import WAIT_MINUTES, Run

READER = "tables"
EFFORT = "medium"


def _longest(text: str) -> int:
    """The longest answer a case may take, in tokens. In the test a small table's
    answer ran to 0.56 a letter sent (1,442 tokens), the largest table's to 0.45
    (9,081): the ceiling leaves both half as much again."""
    return min(24_000, max(4_000, len(text) * 2 // 3))


def _record_of(filing: dict, html: str, cik: str, company: str) -> dict:
    """The filing's record: from the bucket, or its tables cut anew."""
    record = sr.SHELF.load(filing["url"])
    if record and record.get("v") == sr.RECORD_VERSION:
        return record
    return {"v": sr.RECORD_VERSION, "url": filing["url"], "form": filing.get("form"), "filed": str(filing.get("date") or "")[:10],
            "cik": str(cik), "company": company, "tables": sr.case_of(html), "answers": [],
            "kept_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _row(r: dict) -> str:
    votes = f", {r['voting_power_pct']} % of the votes" if r.get("voting_power_pct") is not None else ""
    stake = f"{r['stake_pct']} %" if r.get("stake_pct") is not None else "no stake"
    return f"{' + '.join(r['names'])}: {stake}{' of ' + r['share_class'] if r.get('share_class') else ''}{votes}"


def differences(table: dict, record: dict) -> list[str]:
    """What the second reading changes in a table, a line per row, and what the
    checks refused — for the person who runs the command."""
    ours = {r["name"]: r for r in table.get("rows") or []}
    lines = [f"{_row(ours[r['name']]) if r['name'] in ours else 'no such row'}  →  {_row(r)}"
             for r in sr.read(table, record)["rows"] if r.get("read_by_model")]
    _, refused = sr.rows_of(record["tables"], record["answer"])
    return lines + [f"refused, {r['rejected']}: {' + '.join(r['names']) or r['cell']}" for r in refused]


def read_tables(company: str | None = None, limit: int | None = None, dry_run: bool = False, model: str | None = None,
                again: bool = False, wait: float = WAIT_MINUTES) -> dict:
    """Ask the model about the ownership table of every company the table pass
    reads (`table_pass.close_absent_from_tables`), except a registered fund's,
    that it has not answered yet. Stops at the first `footnote_model.Unavailable`.
    Returns `Run.out`, its cases under "tables"."""
    run = Run(READER, "tables", sr.SHELF, sr.TableAnswer, sr.PROMPT, effort=EFFORT, model=model, again=again, limit=limit,
              dry_run=dry_run, wait=wait)
    out = run.out
    try:
        run.begin()
        asked: dict[str, tuple[str, dict]] = {}         # what goes to the model: its company, our own reading
        for eid, cik, name in table_pass._table_issuers():
            if company and company.casefold() not in (name or "").casefold() and company != eid:
                continue
            try:
                subs = sec_client._submissions(cik)
                found = None if table_pass.is_registered_fund(subs) else ps.latest_table(subs)
                if not found:
                    continue
                filing, html = found
                record = _record_of(filing, html, cik, name)
                table = ps.read_holder_table(html, record["filed"])
            except Exception as exc:  # noqa: BLE001 - one filing that cannot be read
                out["lines"].append(f"{name}: the filing could not be read ({exc})")
                continue
            out["tables"] += 1
            if have := sr.SHELF.answer_for(record):
                out["lines"] += [f"{name}: {line}" for line in differences(table, {**record, "answer": have})]
            if not record["tables"]:
                continue
            text = sr.as_text(name, record["tables"])
            if run.add(record, text, _longest(text)):
                asked[filing["url"]] = name, table
            if run.full:
                break
        for record in run.send():
            name, table = asked[record["url"]]
            out["lines"] += [f"{name}: {line}" for line in differences(table, record)]
    except footnote_model.Unavailable as exc:
        out["stopped"] = str(exc)
    return out
