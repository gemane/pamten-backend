"""
Stake history — the dated statements behind a holding's stake, kept for
holdings at or above 5 %.

An `OWNS` edge and the `Claim` beneath it hold ONE stake: the latest a source
stated. Each newer statement overwrote the older — a 13F every quarter, a 13D/G
amendment, a register re-read — so a past year showed today's number and the
timeline could not say when a holder became material. A `StakeHistory` row
keeps what was overwritten.

Three rules, each the point rather than an implementation detail:

**Only changes are written, and only material ones.** A row is written when a
source's newly stated stake differs from what it stated before, and one side of
the change is at or above `MATERIAL_PCT` — the SEC's own 13D/G line, the
threshold above which a holder must disclose. The long tail of sub-5 % 13F
positions never reaches the table; a holding crossing 5 % in either direction
always does, because one side of the change is above it.

**The first change also records the statement it replaces.** A claim's first
statement writes nothing — the claim holds it, and most claims never change.
When one does, the OLD statement (its stake and its own date) goes in beside
the new one, so the series starts at the value the claim had before, not at the
change. From then on each change writes one row.

**The row says when the source stated the number** (`as_of`): the filing's date
of event when it gives one, else its filing date; a 13D/G stake re-divided by a
newer total of the class carries the date of that total. Never the day the
scrape ran — that is `recorded_at`.

The edge and the claim are unchanged. Readers:

- time travel (`/entities/.../full-profile?as_of=`) replaces a holding's stake
  with the latest row on or before the date (the earliest row when none
  precedes it, which is what the edge showed before this table existed);
- the timeline shows the two crossings of 5 % — reached, dropped below — and
  nothing else, so quarterly drift cannot flood it;
- the holding's own row offers the full series (`/relationships/stake-history`);
- the spreadsheet export carries every row on its own sheet.

Rows carry `from_id` / `to_id` / `source_id`, not the claim key: a merge
re-points them with the claims (`migrate`), and the key would go stale.

**One statement per run.** A scrape that writes the same claim twice in one
run states the LAST value, not a flap through the first. The SEC company
scrape used to put a holder's 13D/G figure and then their Form 4 figure into
the one claim (Musk → Tesla read 28.4 → 19.9 → 28.4 on every run); the Form 4
now yields to a 13D/G statement (`sec_writer.stated_by_13dg`), and this rule
stays as the safety net for any runner. A runner wraps its writes in
`one_statement_per_run()`; inside it `record_claim` defers, the stored claim
is read once at the first write of a key, and the rows are computed at the end
against that pre-run claim and the key's last write.

**A statement dated before the one it replaces** writes no replaced-statement
row: the series must not carry a later-dated number the claim no longer states.

**A recalculation is a row, and says so** (`restated`, findings item 213). A
13D/G stake is the holder's count over the class's total, and the total moves
without the holder: the issuer side re-divides the count by the newest total
(`sec_13dg._restate_against_newest_denominator`). That is two dated numbers of
ONE statement — the filed percent on the statement's day, the recalculated one
on the day of the total — and both are kept, whichever side wrote first: the
write of a recalculated stake carries the filed percent
(`filed_stake_percent`), so a claim whose FIRST statement arrives recalculated
still starts its series at the filed figure. Until then the pair existed only
when the filer's side had written before the issuer's (93 of the 95 series on
dev after the rebuild of 2026-12-04b, of 973 recalculated holdings at 5 % or
more), and time travel showed the other holdings' recalculated figure on days
before that total existed. The recalculated row carries the total it was
divided by and its class (`shares_outstanding`, `share_class`).

**The issuer's own table takes the place of a statement that speaks for today no
more** (`takes_over`, findings item 481). Exor's last 13D/A on CNH is of 2016 and
says 26.9 %, CNH's proxy of 2026 says 29.6. The two are claims of their own, and
neither write sees the other, so the table pass writes the step. The table may
speak of another class (Todd McKinnon reported 4.7 % of Okta's Class A in 2024, and
has 84.7 % of its Class B): every row names the class its statement was about, and
the number of before is not given where it is of another. No crossing of 5 % either:
the holder has reported nothing.

Beside a 13D/G that stands the table's claim holds the votes alone
(`table_pass.write_table_voting_power`): it states no stake, and is no step to or
from one.

A recalculated row is no statement by the holder: it is not a crossing of 5 %
(`crossings` — State Street "dropped below 5 %" of United States Antimony on
the day of a share issue, having filed nothing), it is in time travel and in
the holding's own series, and the company's timeline tells the new total once
(`share_totals`).

**A total of after a holding's end says nothing about the holding** (findings
item 480). A company's statements are divided by its newest total first, and
which of the holdings have ended is found out next: the old BlackRock's 16.2 %
of MasterBrand, over since 2025-03-31, read 10.1 % by a total of November 2026,
one of 294. Whatever ends a holding of the SEC's calls `settle_ended`: the edge
and the claim state the figure of the day it ended, and no row is dated after.
Nor does it say anything after the holder's next statement: a report on
30 September, filed in November, follows a total of 30 October that the last one
had been divided by (`_make_room`). Nor about a statement that speaks for today
no more, its holder's last one or one older than its form's time: that states
what it filed (`maintenance.mark_not_restated`).
"""
from __future__ import annotations

import logging
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from app.stake_figures import class_total, held_percent

log = logging.getLogger(__name__)

#: A holding at or above this is material: the SEC 13D/G disclosure line.
MATERIAL_PCT = 5.0

TYPE = "StakeHistory"

#: What the pre-read needs of a stored claim to decide whether a write changes it.
_CLAIM_COLUMNS = ("claim_key, from_id, to_id, source_id, stake_percent, event_date, "
                  "source_date, denominator_date, filing_type, source_url, first_seen_at, "
                  "shares_outstanding, share_class, stake_is_upper_bound, bloc_percent")

_ROW_FIELDS = ("from_id", "to_id", "source_id", "stake_percent", "previous_percent",
               "as_of", "filing_type", "source_url", "recorded_at",
               "restated", "shares_outstanding", "share_class", "stake_is_upper_bound")

#: The accession number in an SEC filing's URL: the statement itself, whichever
#: party's folder the URL goes through.
_ACCESSION = re.compile(r"(\d{10}-\d{2}-\d{6})")
#: Schedule 13D/G under each of its spellings — the one filing whose stake is
#: recalculated against a newer total (a Form 4's total is its own).
_STATEMENT_FORM = re.compile(r"^\s*(?:SC(?:HEDULE)?\s+)?13[DG]\b", re.IGNORECASE)

_PRE_READ_CHUNK = 500


# ── Pure logic ───────────────────────────────────────────────────────────────

def _pct(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def changed(old, new) -> bool:
    """A different number, or a number where there was none (and the reverse)."""
    o, n = _pct(old), _pct(new)
    if o is None or n is None:
        return (o is None) != (n is None)
    return abs(o - n) > 1e-6


def material(old, new) -> bool:
    """One side of the change is at or above the 5 % line."""
    return max(_pct(old) or 0.0, _pct(new) or 0.0) >= MATERIAL_PCT


def _day(v) -> str | None:
    s = str(v or "").strip()
    return s[:10] if len(s) >= 10 else (s or None)


def statement_date(claim: dict) -> str | None:
    """When the source stated this stake: the date of event, else the filing
    date; a stake re-divided by a newer total of the class (`denominator_date`
    after the statement) is as of that total."""
    base = _day(claim.get("event_date")) or _day(claim.get("source_date"))
    restated = _day(claim.get("denominator_date"))
    if base and restated and restated > base:
        return restated
    return base


def is_restated(claim: dict) -> bool:
    """A 13D/G stake re-divided by a total newer than the statement — the
    holder's count against a total the holder did not state."""
    if not _STATEMENT_FORM.match(str(claim.get("filing_type") or "")):
        return False
    base = _day(claim.get("event_date")) or _day(claim.get("source_date"))
    total = _day(claim.get("denominator_date"))
    return bool(base and total and total > base)


def _accession(claim: dict | None) -> str | None:
    m = _ACCESSION.search(str((claim or {}).get("source_url") or ""))
    return m.group(1) if m else None


def _one_filing(a: dict | None, b: dict | None) -> bool:
    """Whether two claims or rows state the same filing."""
    return _accession(a) is not None and _accession(a) == _accession(b)


def _as_filed(claim: dict) -> dict | None:
    """The statement a recalculated write stands for, as its holder filed it —
    None when the write is not recalculated or does not say what was filed, and
    for a filing group: it states no stake, its figure is a bloc's
    (`bloc_percent`), and the series is of stakes."""
    filed = _pct(claim.get("filed_stake_percent"))
    if filed is None or _pct(claim.get("stake_percent")) is None or not is_restated(claim):
        return None
    return {**claim, "stake_percent": filed, "denominator_date": None, "shares_outstanding": None,
            "filed_stake_percent": None}


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _row(claim: dict, stake, previous, as_of: str, recorded_at: str) -> dict:
    restated = is_restated(claim)
    return {
        "from_id": claim.get("from_id"),
        "to_id": claim.get("to_id"),
        "source_id": claim.get("source_id"),
        "stake_percent": _pct(stake),
        "previous_percent": _pct(previous),
        "as_of": as_of,
        "filing_type": claim.get("filing_type"),
        "source_url": claim.get("source_url"),
        "recorded_at": recorded_at,
        "restated": restated,
        "shares_outstanding": _pct(claim.get("shares_outstanding")) if restated else None,
        "share_class": claim.get("share_class"),
        # "Less than 5 %": the number is a ceiling (findings item 291) — the
        # statement's own figure only, never a recalculated one
        "stake_is_upper_bound": True if claim.get("stake_is_upper_bound") and not restated
                                and _pct(stake) == _pct(claim.get("stake_percent")) else None,
    }


def rows_for(old: dict | None, new: dict, had_history: bool,
             now: str | None = None) -> list[dict]:
    """The rows one claim write produces.

    `old` is the stored claim (None when this is its first statement: nothing
    is written — the claim holds it). `had_history` says whether the pair +
    source already has rows; when it has none, the old statement is written
    first so the series starts where the claim stood.

    A recalculated stake that says what its statement filed
    (`filed_stake_percent`) is two statements in a row — as filed, then
    recalculated (findings item 213) — unless the stored claim is that very
    statement already: then it holds the filed figure, or an earlier
    recalculation, and the write is the one step from there.
    """
    if new.get("kind", "owns") != "owns":
        return []
    rows: list[dict] = []
    for before, after in _steps(old, new):
        rows += _rows_step(before, after, had_history or bool(rows), now)
    return rows


def _of_the_table(row: dict | None) -> bool:
    """Is a claim or a row the word of the issuer's ownership table?"""
    from app.scraper.edge_schema import is_table_filing
    return is_table_filing((row or {}).get("filing_type"))


def _votes_alone(claim: dict | None) -> bool:
    """A claim of the issuer's table that states no stake (module docstring)."""
    return claim is not None and _pct(claim.get("stake_percent")) is None and _of_the_table(claim)


def _steps(old: dict | None, new: dict) -> list[tuple[dict | None, dict]]:
    """The statements a write is, each with the one it follows: itself after
    the stored claim — or, recalculated and saying what was filed, the filed
    statement after the stored claim and the recalculation after that."""
    if _votes_alone(new):
        return []
    old = None if _votes_alone(old) else old
    filed = _as_filed(new)
    if filed is None or _one_filing(old, new):
        return [(old, new)]
    return [(old, filed), (filed, new)]


def _rows_step(old: dict | None, new: dict, had_history: bool, now: str | None) -> list[dict]:
    if old is None:
        return []
    o, n = old.get("stake_percent"), new.get("stake_percent")
    if not changed(o, n) or not material(o, n):
        return []
    recorded_at = now or datetime.now(timezone.utc).isoformat()
    old_day = statement_date(old) or _day(old.get("first_seen_at")) or recorded_at[:10]
    new_day = statement_date(new) or recorded_at[:10]
    rows = []
    # The replaced statement is kept only when it precedes the new one: a
    # statement dated BEFORE the one it replaces (a holder's 13G/A beneficial
    # ownership taking over from their later-dated Form 4 count of record) must
    # not leave a later-dated number in the series that the claim no longer
    # states — time travel would show it after the new statement's day.
    if _pct(o) is not None and not had_history and old_day <= new_day:
        rows.append(_row(old, o, None, old_day, recorded_at))
    rows.append(_row(new, n, o, new_day, recorded_at))
    return rows


def _standing(row: dict) -> float | None:
    """The number a row stands at against the 5 % line: its percent — just
    under it where the statement gives a ceiling ("Less than 5 %" is below
    5 %, findings item 291)."""
    n = _pct(row.get("stake_percent"))
    return n - 1e-9 if n and row.get("stake_is_upper_bound") else n


def crossings(rows: list[dict]) -> list[dict]:
    """The rows where a holding crossed the 5 % line — reached it, or dropped
    below it. A statement with no previous number is not a crossing: before it
    the stake was unknown, not below. Between the holder's own statements only:
    a recalculated row (`restated`) is neither a crossing nor the number the
    next statement is measured from (findings item 213), nor is one of the
    issuer's table (`takes_over`)."""
    out = []
    filed: dict[tuple, float | None] = {}        # series → the last number its holder stated
    for r in _ordered(rows):
        if r.get("restated") or _of_the_table(r):
            continue
        key, n = _series_key(r), _standing(r)
        p = filed[key] if key in filed else _pct(r.get("previous_percent"))
        filed[key] = n
        if p is None or n is None:
            continue
        if p < MATERIAL_PCT <= n:
            out.append({**r, "previous_percent": p, "crossing": "reached"})
        elif n < MATERIAL_PCT <= p:
            out.append({**r, "previous_percent": p, "crossing": "dropped"})
    return out


def share_totals(rows: list[dict], issuer_id: str) -> list[dict]:
    """The totals of a company's share classes its holders' stakes were
    recalculated against, one per day and class: [{as_of, share_class,
    shares_outstanding, source_id, holders, rise_percent, statements_from}] —
    what the company's timeline tells once, where every holder's recalculated
    percent would be a row about nothing the holder did (findings item 213).

    `rise_percent` says by how much the total lies above what the oldest of
    those holders' statements divided by — the largest rise among them, where
    that is a tenth or more (`share_deals.rise_percent`) — and
    `statements_from` the earliest day of the statements it moved that far:
    a merger or a share sale lies in between, and the recalculated
    percentages are an estimate across it (findings item 257).

    The class is the one the recalculation itself compares (`share_class._class_key`),
    not each cover's wording: "Common Stock", "COMMON STOCK" and "Common Stock,
    par value $0.001 per share" are one total told once (findings item 216 —
    690 entries on dev where 541 totals were). Shown is the wording most
    holders use, the shortest among equals."""
    from app import share_deals
    from app.share_class import _class_key
    totals: dict[tuple, dict] = {}
    for r in rows:
        if not r.get("restated") or r.get("to_id") != issuer_id or not r.get("shares_outstanding") or not r.get("as_of"):
            continue
        key = (r["as_of"], _class_key(r.get("share_class")), r["shares_outstanding"])
        t = totals.setdefault(key, {"as_of": r["as_of"], "shares_outstanding": r["shares_outstanding"],
                                    "source_id": r.get("source_id"), "_holders": set(), "_wordings": {},
                                    "_pairs": []})
        t["_holders"].add(r.get("from_id"))
        filed = _filed_before(rows, r)
        t["_pairs"].append((_pct(filed.get("stake_percent")) if filed else _pct(r.get("previous_percent")),
                            _pct(r.get("stake_percent")), filed.get("as_of") if filed else None))
        if r.get("share_class"):
            t["_wordings"][r["share_class"]] = t["_wordings"].get(r["share_class"], 0) + 1
    out = []
    for _, t in sorted(totals.items(), key=lambda kv: kv[0][:2]):
        wording = min(t["_wordings"], key=lambda w: (-t["_wordings"][w], len(w), w)) if t["_wordings"] else None
        rise = share_deals.rise_percent([(filed, now) for filed, now, _ in t["_pairs"]])
        # the statements the rise is measured from: of the holders it moved
        days = [day for filed, now, day in t["_pairs"]
                if day and share_deals.rise_percent([(filed, now)]) is not None] if rise is not None else []
        out.append({"as_of": t["as_of"], "share_class": wording, "shares_outstanding": t["shares_outstanding"],
                    "source_id": t["source_id"], "holders": len(t["_holders"]),
                    "rise_percent": rise, "statements_from": min(days) if days else None})
    return out


def _filed_before(rows: list[dict], restated: dict) -> dict | None:
    """The holder's own statement a recalculated row stands on: the newest
    row of its series that is no recalculation, not after it."""
    key, day = _series_key(restated), restated.get("as_of") or ""
    own = [r for r in rows if not r.get("restated") and _series_key(r) == key and (r.get("as_of") or "") <= day]
    return max(own, key=lambda r: (r.get("as_of") or "", r.get("recorded_at") or ""), default=None)


def _series_key(r: dict) -> tuple:
    return (r.get("from_id"), r.get("to_id"), r.get("source_id"))


def _ordered(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r.get("as_of") or "", r.get("recorded_at") or ""))


def stakes_as_of(rows: list[dict], as_of: str) -> dict[tuple, dict]:
    """Per (from, to, source): the stake in force on `as_of` — the latest row on
    or before it, else the earliest row (what the edge showed before the table
    existed) —, {stake_percent, as_of} and, where the row names it, its
    `share_class`. ISO strings compare as dates."""
    series: dict[tuple, list[dict]] = {}
    for r in _ordered(rows):
        series.setdefault(_series_key(r), []).append(r)
    out = {}
    for key, seq in series.items():
        pick = seq[0]
        for r in seq:
            if (r.get("as_of") or "") <= as_of:
                pick = r
            else:
                break
        out[key] = {"stake_percent": pick.get("stake_percent"), "as_of": pick.get("as_of")}
        if pick.get("share_class"):
            out[key]["share_class"] = pick["share_class"]          # … of this class, where its rows are of two (`takes_over`)
    return out


def create_statements(rows: list[dict], params: dict, prefix: str = "sh") -> list[str]:
    """SQL-script statements creating the rows, parameters added to `params`."""
    stmts = []
    for k, row in enumerate(rows):
        sets = []
        for name in _ROW_FIELDS:
            pk = f"{prefix}_{name}__{k}"
            params[pk] = row.get(name)
            sets.append(f"{name} = :{pk}")
        stmts.append(f"CREATE VERTEX {TYPE} SET {', '.join(sets)};")
    return stmts


# ── Database ─────────────────────────────────────────────────────────────────
# `run_sql` is imported inside each function so the pure logic above stays
# importable without a database layer (as app.claims does).

def previous_claims(keys: list[str]) -> dict[str, dict]:
    """The stored claims for these keys, by key — one indexed query per chunk."""
    from app.db.arcadedb import run_sql
    out: dict[str, dict] = {}
    keys = list(dict.fromkeys(k for k in keys if k))
    for i in range(0, len(keys), _PRE_READ_CHUNK):
        for r in run_sql(f"SELECT {_CLAIM_COLUMNS} FROM Claim WHERE claim_key IN :keys",
                         {"keys": keys[i:i + _PRE_READ_CHUNK]}):
            out[r["claim_key"]] = r
    return out


def has_history(from_id: str, to_id: str, source_id: str) -> bool:
    from app.db.arcadedb import run_sql
    rows = run_sql(f"SELECT count(*) AS n FROM {TYPE} "
                   "WHERE from_id = :f AND to_id = :t AND source_id = :s",
                   {"f": from_id, "t": to_id, "s": source_id})
    return bool(rows and rows[0].get("n"))


def _owns_with_keys(claims: list[dict]) -> list[dict]:
    return [c for c in claims if c.get("kind", "owns") == "owns" and c.get("claim_key")]


def _differs(old: dict, new: dict) -> bool:
    return changed(old.get("stake_percent"), new.get("stake_percent")) \
        and material(old.get("stake_percent"), new.get("stake_percent"))


def _rows_against(stored: dict[str, dict], owns: list[dict]) -> list[dict]:
    """The rows these writes produce against the claims in `stored` (by key)."""
    rows: list[dict] = []
    seen_history: set[tuple] = set()
    for c in owns:
        old = stored.get(c["claim_key"])
        merged = c if old is None else {**old, **c}
        if not any(before is not None and _differs(before, after) for before, after in _steps(old, c)):
            stored[c["claim_key"]] = merged       # a twin later in the batch compares to this
            continue
        key = _series_key(c)
        had = key in seen_history or has_history(*key)
        rows.extend(rows_for(old, c, had))
        seen_history.add(key)
        stored[c["claim_key"]] = merged
    return rows


def rows_for_batch(claims: list[dict]) -> list[dict]:
    """The history rows a batch of claim writes produces, read against the
    stored claims BEFORE the writes land. Best-effort: a failed pre-read logs
    and writes no history — the claim and the edge still go through."""
    owns = _owns_with_keys(claims)
    if not owns:
        return []
    try:
        return _rows_against(previous_claims([c["claim_key"] for c in owns]), owns)
    except Exception as exc:  # noqa: BLE001 - history must never break a write
        log.warning("stake history: pre-read failed, rows skipped for this batch: %s", exc)
        return []


# ── One statement per run ────────────────────────────────────────────────────

_UNREAD = object()      # the pre-read of this key failed: no history for it this run
_run_state = threading.local()


class _Run:
    def __init__(self) -> None:
        self.before: dict[str, object] = {}     # claim_key → stored claim | None | _UNREAD
        self.last: dict[str, dict] = {}         # claim_key → the key's last write
        self.order: list[str] = []


def deferred(props: dict) -> bool:
    """`record_claim` asks before it computes history: inside
    `one_statement_per_run()` the write is noted and its rows wait for the end
    of the run (True); outside, history is immediate (False)."""
    run = getattr(_run_state, "run", None)
    if run is None:
        return False
    if props.get("kind", "owns") != "owns" or not props.get("claim_key"):
        return True
    key = props["claim_key"]
    if key not in run.before:
        try:
            run.before[key] = previous_claims([key]).get(key)
        except Exception as exc:  # noqa: BLE001
            log.warning("stake history: pre-read of %s failed, no history this run: %s", key, exc)
            run.before[key] = _UNREAD
        run.order.append(key)
    run.last[key] = props
    return True


def _flush(run: _Run) -> list[dict]:
    stored = {k: v for k, v in run.before.items() if isinstance(v, dict)}
    writes = [run.last[k] for k in run.order if run.before[k] is not _UNREAD]
    try:
        return _rows_against(stored, writes)
    except Exception as exc:  # noqa: BLE001
        log.warning("stake history: rows skipped for this run: %s", exc)
        return []


@contextmanager
def one_statement_per_run():
    """Inside: every `record_claim` of one key counts once, as its LAST write
    against the claim stored BEFORE the run. Nested blocks join the outer one.
    Usable as a decorator. The rows are written when the block ends, also when
    it ends by an exception — the claims it wrote have landed."""
    outer = getattr(_run_state, "run", None)
    if outer is not None:
        yield outer
        return
    run = _Run()
    _run_state.run = run
    try:
        yield run
    finally:
        _run_state.run = None
        rows = _flush(run)
        if rows:
            record_rows(rows)


def record_rows(rows: list[dict]) -> None:
    """Write the rows one by one (the incremental scrapers' path)."""
    from app.db.arcadedb import run_sql
    for row in rows:
        params: dict = {}
        try:
            if (_STATEMENT_FORM.match(str(row.get("filing_type") or "")) or _of_the_table(row)) and _make_room(row):
                continue
            run_sql(create_statements([row], params)[0].rstrip(";"), params)
        except Exception as exc:  # noqa: BLE001
            log.warning("stake history: could not record %s->%s from %s: %s",
                        row.get("from_id"), row.get("to_id"), row.get("source_id"), exc)


def _series(pair: dict) -> list[dict]:
    """The rows of the pair and source that ``pair`` is of."""
    from app.db.arcadedb import run_sql
    return run_sql(f"SELECT @rid AS rid, as_of, restated, stake_percent, shares_outstanding, source_url FROM {TYPE} "
                   "WHERE from_id = :f AND to_id = :t AND source_id = :s", dict(zip("fts", _series_key(pair)))) or []


def _strike(series: list[dict], gone: list[dict], statement: dict | None) -> None:
    """Delete the rows ``gone`` of a ``series``, and the one that is left where
    it is the own row of the ``statement`` that stands as filed: one that
    replaced none has no row, the claim holds it."""
    from app.db.arcadedb import run_sql
    left = [r for r in series if r not in gone]
    if gone and len(left) == 1 and _one_filing(left[0], statement):
        gone = series
    for r in gone:
        run_sql(f"DELETE FROM {r['rid']}")


def _make_room(row: dict) -> bool:
    """Before a ``row`` of a 13D/G statement or of the issuer's table is written:
    what the pair's statements had been recalculated to by totals of after its day
    goes. Another number has been stated since, or an older total is the one that
    counts now, and time travel would show the old number after it. True when the
    row is not to be written: one of its day and number is there, and the same
    statement stands as it was filed again."""
    series, own = _series(row), not row.get("restated")
    there = any((not r.get("restated")) == own and r["as_of"] == row["as_of"]
                and not changed(r.get("stake_percent"), row.get("stake_percent")) for r in series)
    _strike(series, [r for r in series if r.get("restated") and _later(r["as_of"], row["as_of"])], row if own else None)
    return there


def takes_over(statement: dict, row: dict, another_class: bool) -> None:
    """Write the step from a holder's 13D/G to the row of the issuer's table that
    stands in its place now (module docstring), both as claims. ``another_class``:
    the two are not percentages of the same shares."""
    step = rows_for(statement, row, had_history=False)
    # the table's first: a statement's row that is alone goes with what it was recalculated to (`_strike`)
    record_rows([{**r, "previous_percent": None} if another_class else r for r in reversed(step)])


# ── A holding that has ended ─────────────────────────────────────────────────

#: what a statement comes to, on its edge and on its claim
_FIGURE = ("stake_percent", "bloc_percent", "ownership_type", "shares_outstanding", "denominator_date")


def _later(day, than) -> bool:
    return (_day(day) or "") > (_day(than) or "")


def figure_at_end(holding: dict, day: str, earlier: list[dict] | tuple = ()) -> dict:
    """What a holding that ended on ``day`` has to state instead of what its
    edge does, by field; {} where that is nothing (module docstring).

    ``earlier``: what the same statement came to before, as claims. The one
    against the newest total of before the end stands; without any it is the
    percentage filed. The shares held among a count with unissued ones
    (`held_shares`) are a part of the class by the same total: their percentage
    does not say of which day it is, so it is worked out again.

    A filing group's figure is its bloc's part of the class; it has no stake,
    and its kind goes by its votes where the issuer's table states them."""
    from app.scraper.mapper import derive_ownership_type
    stake = holding.get("stake_percent") is not None
    figure, count = ("stake_percent", "shares") if stake else ("bloc_percent", "voting_shares")
    stands, filed = _pct(holding.get(figure)), _pct(holding.get("filed_stake_percent"))
    out: dict = {}
    if filed is not None and _later(holding.get("denominator_date"), day):
        then = max((c for c in earlier if c.get("denominator_date") and c.get(figure) is not None
                    and not _later(c["denominator_date"], day)), key=lambda c: _day(c["denominator_date"]), default=None)
        stands = _pct(then[figure]) if then else filed
        out = {figure: stands,
               "filed_stake_percent": filed if then else None,
               "denominator_date": _day(then["denominator_date"]) if then else None,
               "shares_outstanding": then.get("shares_outstanding") if then else class_total(holding.get(count), filed)}
        if stake or holding.get("voting_power_pct") is None:
            out["ownership_type"] = derive_ownership_type(stands)
    held = held_percent(holding.get("shares"), stands, holding.get("held_shares"))
    if changed(held, holding.get("held_percent")):
        out["held_percent"] = held
    return out


def figure_on(holding: dict, day: str) -> dict:
    """What a filing group's holding stated on ``day``, by field, instead of what
    its edge does today, with the day it stated that (`stake_as_of`, as a single
    holder's on a past date). A group has no series (`_as_filed`): the graph
    keeps its newest statement alone. Before a newer share total that is the
    percentage filed; what an older statement said nobody knows any more, and
    there is no figure then."""
    stated = _day(holding.get("event_date")) or _day(holding.get("source_date"))
    if _later(stated, day):
        return dict.fromkeys(("bloc_percent", "voting_shares", "shares", "company_percent",
                              "filed_stake_percent", "shares_outstanding", "denominator_date"))
    then = figure_at_end(holding, day)
    return {**then, "stake_as_of": _day({**holding, **then}.get("denominator_date")) or stated}


def settle_ended(rid: str, day: str) -> dict:
    """Put a holding (its edge ``rid``) that has ended on ``day`` right: the
    edge, the claim of the same statement and what the run has still to write
    state the figure of its end (`figure_at_end`), and the rows dated after it
    go. For an open one whose statement speaks for today no more, ``day`` is that
    of the statement: it states what was filed. Returns what changed on the edge."""
    from app.db.arcadedb import run_sql
    held = next(iter(run_sql(
        "SELECT @out.id AS from_id, @in.id AS to_id, source_id, source_url, voting_power_pct, filed_stake_percent, shares, "
        f"voting_shares, held_shares, held_percent, {', '.join(_FIGURE)} FROM {rid}") or []), {})
    if _accession(held) is None:
        return {}                                               # a register's holding, or none
    series = _series(held)
    run = getattr(_run_state, "run", None)
    writes = [(kept, key) for kept in ((run.before, run.last) if run is not None else ()) for key, c in kept.items()
              if isinstance(c, dict) and _one_filing(c, held) and _series_key(c) == _series_key(held)]
    figure = figure_at_end(held, day, [{**r, "denominator_date": r["as_of"]} for r in series if _one_filing(r, held) and r.get("restated")]
                           + [kept[key] for kept, key in writes])
    if not figure:
        return {}
    run_sql(f"UPDATE {rid} SET " + ", ".join(f"{k} = :{k}" for k in figure), figure)
    stands = {k: {**held, **figure}.get(k) for k in _FIGURE}
    for kept, key in writes:
        kept[key] = {**kept[key], **stands}
    for c in run_sql("SELECT @rid AS rid, source_url FROM Claim WHERE from_id = :f AND to_id = :t AND source_id = :s",
                     dict(zip("fts", _series_key(held)))) or []:
        if _one_filing(c, held):
            run_sql(f"UPDATE {c['rid']} SET " + ", ".join(f"{k} = :{k}" for k in _FIGURE), stands)
    _strike(series, [r for r in series if _one_filing(r, held) and r.get("restated") and _later(r["as_of"], day)], held)
    return figure


def settle_pair(from_id: str, to_id: str, day: str) -> None:
    """`settle_ended` for whoever has ended the pair's holding by its two ends
    and has no edge in hand."""
    from app.db.anchors import edges_sql
    from app.db.arcadedb import run_sql
    for e in run_sql(f"SELECT @rid AS rid, until FROM {edges_sql('OWNS', 'in')} WHERE @out.id = :f", {"id": to_id, "f": from_id}) or []:
        if _day(e.get("until")) == _day(day):
            settle_ended(e["rid"], day)


def _clean(r: dict) -> dict:
    return {f: r.get(f) for f in _ROW_FIELDS}


def history_for_pair(from_id: str, to_id: str) -> list[dict]:
    """Every source's rows for one holding, newest first. Where they are of several
    share classes each has the name of its own in `of_class`."""
    from app.db.arcadedb import run_sql
    from app.share_class import class_letter, in_short
    rows = run_sql(f"SELECT FROM {TYPE} WHERE from_id = :f AND to_id = :t",
                   {"f": from_id, "t": to_id})
    rows = list(reversed(_ordered([_clean(r) for r in rows])))
    if len({class_letter(r.get("share_class")) for r in rows} - {None}) > 1:
        rows = [{**r, "of_class": in_short(r.get("share_class"))} for r in rows]
    return rows


def history_for_entity(entity_id: str) -> list[dict]:
    """Every row about an entity's holders (to_id) and holdings (from_id),
    oldest first. Two indexed queries rather than one OR."""
    from app.db.arcadedb import run_sql
    rows = [_clean(r) for r in run_sql(f"SELECT FROM {TYPE} WHERE to_id = :id", {"id": entity_id})]
    rows += [_clean(r) for r in run_sql(f"SELECT FROM {TYPE} WHERE from_id = :id", {"id": entity_id})
             if r.get("to_id") != entity_id]
    return _ordered(rows)


def migrate(dead_id: str, keep_id: str) -> int:
    """Re-point the rows of a merged-away (or renamed) node at its survivor."""
    from app.db.arcadedb import run_sql
    moved = 0
    for col in ("from_id", "to_id"):
        res = run_sql(f"UPDATE {TYPE} SET {col} = :new WHERE {col} = :old",
                      {"new": keep_id, "old": dead_id})
        moved += int((res[0].get("count") or 0) if res and isinstance(res[0], dict) else 0)
    return moved
