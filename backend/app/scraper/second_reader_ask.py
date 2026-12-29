"""The questions to the second reader of an ownership table: what `manage.py
second-reader` runs.

`second_reader` says what a model is asked, what its answer may do and where it
lies. This module asks. It goes over the companies of the table pass, which reads
the answers, so it stands above both, and no scrape and no rebuild comes here.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from app.scraper import footnote_model, proxy_footnotes, sec_client, table_pass
from app.scraper import proxy_statement as ps
from app.scraper import second_reader as sr

READER = "tables"
EFFORT = "medium"
#: how long a run waits for its batch, and how often it looks
WAIT_MINUTES, LOOK_SECONDS = 90, 30


def _longest(text: str) -> int:
    """The longest answer a case may take, in tokens. In the test a small table's
    answer ran to 0.56 a letter sent (1,442 tokens), the largest table's to 0.45
    (9,081): the ceiling leaves both half as much again."""
    return min(24_000, max(4_000, len(text) * 2 // 3))


def _asked(record: dict | None, model: str) -> bool:
    """Whether this model was asked the current question about these cells — an
    answer that was none counts: the same again buys the same."""
    return any(a.get("model") == model for a in sr._answers(record))


def _record_of(filing: dict, html: str, cik: str, company: str) -> dict:
    """The filing's record: from the bucket, or its tables cut anew."""
    record = sr.load(filing["url"])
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


def _keep_answers(batch: dict, answers: dict, out: dict) -> None:
    """Put a batch's answers with their filings, and only then forget the batch."""
    for url, reply in answers.items():
        if reply is None:                   # there is no answer to be had: the next run asks again
            out["unanswered"] += 1
            continue
        record = sr.load(url)
        if record is None:
            raise footnote_model.Unavailable(f"the cells the model was asked about are gone from the bucket: {sr.key_for(url)}")
        if any(a.get("batch") == batch["id"] for a in record["answers"]):
            continue                        # a run before this one got so far
        entry = {"model": batch["model"], "prompt": batch["about"]["prompt"], "batch": batch["id"], "asked_at": batch["sent_at"]}
        if isinstance(reply, footnote_model.NoAnswer):
            entry |= {"served_by": reply.model, "no_answer": str(reply),
                      "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens}
            out["no_answer"] += 1
        else:
            entry |= {"served_by": reply["model"], **{k: reply[k] for k in ("holders", "others", "input_tokens", "output_tokens")}}
            out["answered"] += 1
        out["input_tokens"] += entry["input_tokens"]
        out["output_tokens"] += entry["output_tokens"]
        record["answers"].append(entry)
        if not sr.save(record):
            raise footnote_model.Unavailable(f"the answer about {url} could not be kept; the next run fetches the batch again")
    footnote_model.close(batch)


def _wait_for(batch: dict, out: dict, until: float) -> bool:
    """Fetch a batch's answers when they are there; False when time is up first."""
    while (answers := footnote_model.collect(batch, schema=sr.TableAnswer)) is None:
        if time.monotonic() >= until:
            return False
        time.sleep(LOOK_SECONDS)
    _keep_answers(batch, answers, out)
    return True


def read_tables(company: str | None = None, limit: int | None = None, dry_run: bool = False, model: str | None = None,
                again: bool = False, wait: float = WAIT_MINUTES) -> dict:
    """Ask the model about the ownership table of every company the table pass
    reads (`table_pass.close_absent_from_tables`), except a registered fund's,
    that it has not answered yet. First the batches an earlier run left on their
    way are fetched. ``dry_run``: say what would be asked, ask nobody, fetch
    nothing (``waiting``: the batches on their way). ``wait``: the minutes to
    wait for the answers; what is not here by then the next run fetches. Stops
    at the first `footnote_model.Unavailable`.
    Returns {"tables", "to_ask", "worst_case", "waiting", "answered", "no_answer", "unanswered",
    "input_tokens", "output_tokens", "stopped", "lines"}."""
    model = model or sr.MIN_MODEL
    out: dict = {"tables": 0, "to_ask": 0, "worst_case": 0, "waiting": 0, "answered": 0, "no_answer": 0,
                 "unanswered": 0, "input_tokens": 0, "output_tokens": 0, "stopped": None, "lines": []}
    until = time.monotonic() + wait * 60
    try:
        if not proxy_footnotes.meets_minimum(model, sr.MIN_MODEL):
            raise footnote_model.Unavailable(f"{model} is below the minimum model {sr.MIN_MODEL}")
        on_their_way = footnote_model.waiting(READER)
        out["waiting"] = len(on_their_way)
        for batch in [] if dry_run else on_their_way:
            if not _wait_for(batch, out, until):
                raise footnote_model.Unavailable(f"batch {batch['id']} of {batch['sent_at']} is still on its way")
        asked: dict[str, tuple[str, dict]] = {}         # what goes to the model: its company, our own reading
        cases = []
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
            if have := sr.answer_for(record):
                out["lines"] += [f"{name}: {line}" for line in differences(table, {**record, "answer": have})]
            if not record["tables"] or not again and _asked(record, model):
                continue
            text = sr.as_text(name, record["tables"])
            out["to_ask"] += 1
            out["worst_case"] += footnote_model.worst_case(text, sr.PROMPT, _longest(text))
            if not dry_run:
                if not sr.save(record):                 # the cells the answer will point at
                    raise footnote_model.Unavailable(f"the tables of {name} could not be kept in the bucket")
                asked[filing["url"]] = name, table
                cases.append({"key": filing["url"], "text": text, "max_tokens": _longest(text)})
            if limit and out["to_ask"] >= limit:
                break
        while cases:
            batch = footnote_model.send(READER, cases, model, sr.PROMPT, schema=sr.TableAnswer, effort=EFFORT,
                                        about={"prompt": sr.PROMPT_VERSION})
            sent = list(batch["cases"].values())
            cases = cases[len(sent):]
            if not _wait_for(batch, out, until):
                raise footnote_model.Unavailable(f"batch {batch['id']} is still on its way — run the command again to fetch it")
            for url in sent:
                if record := sr.in_force({"url": url}):
                    out["lines"] += [f"{asked[url][0]}: {line}" for line in differences(asked[url][1], record)]
    except footnote_model.Unavailable as exc:
        out["stopped"] = str(exc)
    return out
