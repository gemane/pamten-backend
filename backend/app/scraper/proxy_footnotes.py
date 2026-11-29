"""What an ownership table's footnotes say about its rows — kept, and read by a model.

A proxy's ownership table lists the same shares more than once: a person and
the company they control, a subsidiary and its parent, two co-trustees. The
table's percentages then add up past 100 % (Warner Music's Class B: 99.8 +
99.3 + 33.3), and only the footnotes say which rows are one block. Two rules
that tried to tell without reading them were measured and rejected (findings
items 116(a)/134/161/163: one dropped an independent holder in 8 of 28 cases).

So a model reads the footnotes — behind three locks (the user, 2026-11-28):

1. **The model proposes, code checks.** Every relation carries a quote; the
   quote must stand word for word in the text AFTER the table (never in a
   table row), and both names must be rows of the table. Anything else is
   dropped (`check`). The model writes no holder, no percent and no edge.
2. **A minimum model.** An answer is used only when the model that gave it is
   at least `FOOTNOTE_MIN_MODEL` (`meets_minimum`); each answer records its
   model, its prompt version and who asked.
3. **Nothing is asked twice.** The table's text, the footnotes and every
   answer live in the shared bucket under ``footnotes/`` by filing
   (`key_for`), so a rebuild reads them and spends no token — and EVERY
   table's footnotes are kept, analysed or not: a better model can read them
   later.

A relation is ``stated`` (a footnote says it outright) or ``inferred`` (the
model joined a footnote with a matching number or percent) — the grade is
stored and shown. The model is asked by `manage.py proxy-footnotes` only, for
the tables one class of which adds up past 100 % (`over_100`).

What the answers DO: the table pass puts the relations in force on the
holders' edges (`counted_in`, `sec_writer.mark_counted_in` — the `counted_in*`
properties, `edge_schema.COUNTED_IN`), and a company's total leaves out a
holder whose shares are wholly counted in another listed holder's row
(`routers.search._looked_through`). The stake stays as filed.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

from app import objectstore
from app.config import settings

log = logging.getLogger(__name__)

#: the bucket prefix (app/objectstore.py)
PREFIX = "footnotes/"
#: the record's shape; bump when `extract` changes what it keeps
RECORD_VERSION = 1
#: the text kept after the last table: the footnotes, then whatever follows.
#: 14,000 in the test cut STAAR's off before the footnote that mattered
NOTES_MAX = 40_000
#: bump with every change of `PROMPT` — an answer names the prompt it answered
PROMPT_VERSION = 2

EXTENTS = ("full", "partial", "same_block", "unclear")
STATED, INFERRED = "stated", "inferred"
BASES = (STATED, INFERRED)
#: the extents that put ALL of the inner row's shares in the outer row — what
#: a sum may leave out (app.routers.search._looked_through)
WHOLLY = ("full", "same_block")
#: what the marks of this reader say they were read from (`counted_in_read_from`;
#: `statement_overlaps` writes "statement")
READ_FROM = "table"

PROMPT = """\
You read the beneficial-ownership table of a US company's proxy statement and \
decide which of its rows report the same shares.

You get: the table(s) as text, the text that follows them (the footnotes, then \
possibly unrelated sections), and a short list "ROWS IN QUESTION" — holders \
whose percentages of one share class add up to more than 100 %.

Percentages can pass 100 % for two reasons:
1. Overlap: the same shares are counted in two rows (a person and the trust or \
company they control; a subsidiary and its parent; co-trustees; spouses; \
parties to a voting agreement).
2. No overlap: each row counts its own options or convertible securities in \
its own denominator, or the rows belong to different classes. Then the rows \
are independent and nothing is to report.

Decide ONLY from the text given. Do not use outside knowledge about the \
company or the people.

For every pair of ROWS IN QUESTION whose shares overlap, report one relation:
- inner: the row whose shares are (wholly or partly) counted in the other row
- outer: the row that includes them. When two rows report one identical block \
and neither is inside the other (co-trustees, spouses), use extent \
"same_block" and put either one as inner.
- extent: "full" (all of inner's shares are in outer), "partial" (only some), \
"same_block", or "unclear"
- basis: "stated" when a footnote says the relation outright, naming both \
parties (by name or by an abbreviation the text defines); "inferred" when you \
join a footnote with a matching share count or percentage, or with a party it \
does not name
- quote: ONE sentence or clause copied character for character from the text \
AFTER the table that states or supports the relation. Never a table row. No \
ellipsis, no paraphrase, no corrected typos.

Use the names exactly as written under ROWS IN QUESTION. Report a relation \
only when the text supports it; when in doubt, leave it out. Rows that are not \
holders at all (a "Total" line, "All directors and officers as a group") go \
into not_a_holder. independent is true when you found no overlap at all among \
the rows in question.
"""

# ── which model may speak ─────────────────────────────────────────────────────

#: Claude's families, least to most capable — an answer's model is ranked by
#: family first, then by version. A model of no family here ranks nowhere and
#: is never used.
_FAMILIES = ("haiku", "sonnet", "opus", "fable", "mythos")
_MODEL_RE = re.compile(r"^claude-(%s)-(\d+)(?:-(\d+))?$" % "|".join(_FAMILIES))


def model_rank(model: str | None) -> tuple[int, int, int] | None:
    """(family, major, minor) of a Claude model id, or None for anything else."""
    m = _MODEL_RE.match((model or "").strip())
    if not m:
        return None
    return _FAMILIES.index(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def meets_minimum(model: str | None, minimum: str | None = None) -> bool:
    """Whether ``model`` is at least the configured minimum (`FOOTNOTE_MIN_MODEL`)."""
    have, need = model_rank(model), model_rank(minimum or settings.FOOTNOTE_MIN_MODEL)
    return have is not None and need is not None and have >= need


# ── the record in the bucket ──────────────────────────────────────────────────

_URL_RE = re.compile(r"/data/(\d+)/(\d{18})/")


def key_for(url: str | None) -> str | None:
    """``footnotes/{cik}/{accession}.json`` of a filing's document URL."""
    m = _URL_RE.search(url or "")
    return f"{PREFIX}{int(m.group(1)):010d}/{m.group(2)}.json" if m else None


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def extract(html: str) -> tuple[str, str]:
    """(the ownership tables as text, the text after the last of them) — one
    line per table row, cells joined by " | "; then up to NOTES_MAX characters
    of what follows, table rows of the ownership tables left out."""
    from bs4 import BeautifulSoup
    from app.scraper.proxy_statement import _holder_rows
    soup = BeautifulSoup(html, "lxml")
    tables = [t for t in soup.find_all("table") if _holder_rows(t)]
    if not tables:
        return "", ""
    lines: list[str] = []
    for t in tables:
        for tr in t.find_all("tr"):
            line = " | ".join(x for x in (_squash(td.get_text(" ", strip=True)) for td in tr.find_all(["td", "th"])) if x)
            if line:
                lines.append(line)
        lines.append("")
    after, n = [], 0
    for el in tables[-1].find_all_next(string=True):
        if el.find_parent("table") in tables:
            continue
        s = _squash(str(el))
        if not s:
            continue
        after.append(s)
        n += len(s)
        if n > NOTES_MAX:
            break
    return "\n".join(lines), "\n".join(after)


def load(url: str | None) -> dict | None:
    """The filing's record from the bucket, or None."""
    key = key_for(url)
    blob = objectstore.get(key) if key else None
    if not blob:
        return None
    try:
        return json.loads(blob)
    except ValueError:
        log.warning("footnotes: %s is not JSON — ignored", key)
        return None


def save(record: dict) -> bool:
    key = key_for(record.get("url"))
    return bool(key) and objectstore.put(key, json.dumps(record, ensure_ascii=False).encode(), "application/json")


#: the filings this process has already kept — a table is read by the issuer's
#: scrape and again by the whole-graph pass
_kept: set[str] = set()


def keep(filing: dict, html: str, table: dict | None = None) -> dict | None:
    """Keep a table's text and footnotes in the bucket — every table read,
    whether or not a model will ever be asked about it; written once per
    filing (a filing does not change). Best effort: None when the store is
    off, the filing has no ownership table, or the bucket did not answer."""
    key = key_for(filing.get("url"))
    if not key or not objectstore.enabled() or key in _kept:
        return None
    _kept.add(key)
    record = load(filing["url"])
    if record and record.get("v") == RECORD_VERSION and record.get("notes") is not None:
        return record
    tables, notes = extract(html)
    if not tables:
        return None
    if table is None:
        from app.scraper.proxy_statement import read_holder_table
        table = read_holder_table(html)
    record = {
        "v": RECORD_VERSION, "url": filing["url"], "form": filing.get("form"), "filed": str(filing.get("date") or "")[:10],
        "kept_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of": table.get("as_of"),
        # the rows as the reader read them — with the names the writer matches
        # holders by, so `over_100` asks about what the writer would write
        "rows": [{"name": r["name"], "names": r.get("names") or [r["name"]], "stake_pct": r.get("stake_pct"),
                  "share_class": r.get("share_class")} for r in table.get("rows") or []],
        "tables": tables, "notes": notes,
        # what a model said about it, newest last — kept across record versions
        "answers": (record or {}).get("answers") or [],
    }
    return record if save(record) else None


# ── the tables worth asking about ─────────────────────────────────────────────

def over_100(rows: list[dict]) -> list[dict]:
    """The share classes of a table whose 5 % rows add up past 100 %:
    [{"share_class", "sum", "rows": [(name, percent), …]}], largest row first.
    Rows of the SAME percent in one class are one block the writer already
    leaves out (`sec_writer._shared_blocks`) and are not counted here."""
    from app.scraper.sec_writer import TABLE_HOLDER_MIN_PCT, _shared_blocks
    rows = [{**r, "names": r.get("names") or [r["name"]]} for r in rows or []
            if (r.get("stake_pct") or 0) >= TABLE_HOLDER_MIN_PCT]
    shared = _shared_blocks(rows)
    by_class: dict = {}
    for r in rows:
        if r["name"] not in shared:
            by_class.setdefault(r.get("share_class"), []).append(r)
    out = []
    for cls, group in by_class.items():
        total = sum(r["stake_pct"] for r in group)
        if total > 100 and len(group) > 1:
            out.append({"share_class": cls, "sum": round(total, 2),
                        "rows": [(r["name"], r["stake_pct"]) for r in sorted(group, key=lambda r: -r["stake_pct"])]})
    return out


def case_text(company: str, group: dict, record: dict) -> str:
    """What the model is given for one class of one table."""
    return (f"COMPANY: {company}\nSHARE CLASS IN QUESTION: {group.get('share_class') or 'not named'}\n"
            "ROWS IN QUESTION (holder, percent of the class):\n"
            + "\n".join(f"- {name} : {pct}" for name, pct in group["rows"])
            + "\n\n=== OWNERSHIP TABLE(S) AS TEXT ===\n" + record["tables"]
            + "\n=== TEXT AFTER THE TABLE (footnotes) ===\n" + record["notes"])


# ── the check ─────────────────────────────────────────────────────────────────

def _row_of(name: str, rows: list[str]) -> str | None:
    """The table row a model's name stands for: the same name, spaces and case
    aside — our reader cut Via's "… Annuity Trust No. 1" to "… Trust No. ", and
    the models answered with and without the trailing space."""
    want = _squash(name).casefold()
    hits = [r for r in rows if _squash(r).casefold() == want]
    return hits[0] if len(hits) == 1 else None


def check(answer: dict, group: dict, record: dict) -> tuple[list[dict], list[dict]]:
    """(the relations that stand, those dropped with the reason). A relation
    stands when both names are rows in question, they differ, extent and basis
    are of the vocabulary, and the quote is in the text after the table word
    for word (line breaks aside) — a quote that is a table row proves nothing:
    two rows of equal share counts are a hint, not a statement."""
    names = [n for n, _ in group["rows"]]
    notes = _squash(record.get("notes") or "")
    good, bad = [], []
    seen: set[frozenset] = set()
    for r in answer.get("relations") or []:
        inner, outer = _row_of(r.get("inner") or "", names), _row_of(r.get("outer") or "", names)
        quote = _squash(r.get("quote") or "")
        why = None
        if not inner or not outer:
            why = "a name that is no row in question"
        elif inner == outer:
            why = "a row inside itself"
        elif r.get("extent") not in EXTENTS:
            why = "an unknown extent"
        elif r.get("basis") not in BASES:
            why = "an unknown basis"
        elif len(quote) < 20 or quote not in notes:
            why = "the quote is not in the text after the table"
        elif frozenset((inner, outer)) in seen:
            why = "the pair is reported twice"
        if why:
            bad.append({**r, "rejected": why})
            continue
        seen.add(frozenset((inner, outer)))
        good.append({"inner": inner, "outer": outer, "extent": r["extent"], "basis": r["basis"], "quote": quote})
    return good, bad


# ── asking, and what is used ──────────────────────────────────────────────────

def answer_for(record: dict | None, share_class: str | None) -> dict | None:
    """The answer in force for one class of a table: of the answers to the
    CURRENT prompt by a model that meets the minimum, the most capable
    model's, the newest of those. None when nobody qualified has been asked."""
    best = None
    for a in (record or {}).get("answers") or []:
        if a.get("share_class") != share_class or a.get("prompt") != PROMPT_VERSION or not meets_minimum(a.get("model")):
            continue
        rank = (model_rank(a["model"]), a.get("asked_at") or "")
        if best is None or rank >= best[0]:
            best = (rank, a)
    return best[1] if best else None


def relations_for(record: dict | None) -> list[dict]:
    """Every relation in force for a filing, over all its classes over 100 %."""
    out = []
    for group in over_100((record or {}).get("rows") or []):
        a = answer_for(record, group["share_class"])
        for r in (a or {}).get("relations") or []:
            out.append({**r, "share_class": group["share_class"], "model": a["model"], "url": record["url"]})
    return out


def counted_in(record: dict | None, holders: dict[str, str]) -> dict[str, dict]:
    """What the relations in force say about the OWNERS the graph holds:
    inner owner id → {"counted_in", "counted_in_extent", "counted_in_basis",
    "counted_in_quote", "counted_in_via", "counted_in_model",
    "counted_in_source_url"} (`edge_schema.COUNTED_IN`).

    ``holders``: table row → the owner the table pass found for it
    (`sec_writer.write_table_holders`). Only the relations a sum may act on
    (`WHOLLY`). A row is counted in the NEAREST row above it that is another
    owner in the graph: Warner Music's EH is inside AIEH, AIEH inside
    Blavatnik's row — with no node for AIEH, EH is counted in Blavatnik's,
    through AIEH (`counted_in_via`), on both footnotes' words. A chain is as
    good as its weakest link: `inferred` once any link is, `same_block` only
    when every link is."""
    above: dict = {}
    for r in relations_for(record):
        if r["extent"] in WHOLLY:
            above.setdefault((r["share_class"], r["inner"]), []).append(r)
    out: dict[str, dict] = {}
    for (cls, row), _ in above.items():
        me = holders.get(row)
        if not me or me in out:
            continue
        paths, seen = [[r] for r in above[(cls, row)]], {row}
        while paths:
            path = paths.pop(0)                       # breadth first: the nearest owner wins
            top = path[-1]["outer"]
            if top in seen:
                continue
            seen.add(top)
            owner = holders.get(top)
            if owner and owner != me:
                out[me] = {
                    "counted_in": owner,
                    "counted_in_extent": "same_block" if all(r["extent"] == "same_block" for r in path) else "full",
                    "counted_in_basis": "stated" if all(r["basis"] == "stated" for r in path) else "inferred",
                    "counted_in_quote": " … ".join(dict.fromkeys(r["quote"] for r in path)),
                    "counted_in_via": "; ".join(r["outer"] for r in path[:-1]) or None,
                    "counted_in_model": path[0]["model"], "counted_in_source_url": record["url"],
                    "counted_in_read_from": READ_FROM}
                break
            # a row the graph holds no owner for, or the same owner under another
            # name (Buffett's row and Berkshire's): look further up
            paths.extend(path + [r] for r in above.get((cls, top), []))
    return out


def ask(company: str, record: dict, model: str | None = None, by: str = "operator", again: bool = False) -> dict:
    """Ask the model about every class of the table over 100 % that has no
    answer by this model to this prompt yet (``again``: ask anyway), check the
    answers and store them. Returns {"asked", "kept", "relations", "rejected",
    "input_tokens", "output_tokens"}. Raises `footnote_model.Unavailable` when
    the model cannot be asked — nothing is stored then, the table stays as filed."""
    from app.scraper import footnote_model
    model = model or settings.FOOTNOTE_MODEL
    if not meets_minimum(model):
        raise footnote_model.Unavailable(f"{model} is below the minimum model {settings.FOOTNOTE_MIN_MODEL}")
    out = {"asked": 0, "kept": 0, "relations": 0, "rejected": 0, "input_tokens": 0, "output_tokens": 0}
    for group in over_100(record.get("rows") or []):
        have = [a for a in record.get("answers") or [] if a.get("share_class") == group["share_class"]
                and a.get("prompt") == PROMPT_VERSION and a.get("model") == model]
        if have and not again:
            out["kept"] += 1
            continue
        try:
            reply = footnote_model.ask(case_text(company, group, record), model)
        except footnote_model.Unavailable:
            if out["asked"]:
                save(record)        # the classes answered before this one were paid for
            raise
        good, bad = check(reply, group, record)
        record.setdefault("answers", []).append({
            # the model asked for ranks the answer; the id the API reports is kept beside it
            "model": model, "served_by": reply.get("model"), "prompt": PROMPT_VERSION, "by": by,
            "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "share_class": group["share_class"], "rows": [list(x) for x in group["rows"]],
            "relations": good, "rejected": bad,
            "not_a_holder": reply.get("not_a_holder") or [], "independent": bool(reply.get("independent")),
            "input_tokens": reply.get("input_tokens"), "output_tokens": reply.get("output_tokens"),
        })
        out["asked"] += 1
        out["relations"] += len(good)
        out["rejected"] += len(bad)
        out["input_tokens"] += reply.get("input_tokens") or 0
        out["output_tokens"] += reply.get("output_tokens") or 0
    if out["asked"]:
        save(record)
    return out


# ── the manual pass (manage.py proxy-footnotes) ───────────────────────────────

def tables_in_graph() -> list[dict]:
    """The ownership tables the graph holds a holder from: [{"id", "name",
    "url"}], one per company and filing — the open edges a table wrote name
    their filing (`source_url`). A table none of whose rows became an edge
    adds nothing to any sum, and is not asked about."""
    from app.db.arcadedb import run_query
    from app.scraper.proxy_statement import TABLE_FORMS
    forms = " OR ".join(f"r.filing_type = '{f}'" for f in TABLE_FORMS)      # Cypher takes no list literal
    rows = run_query(f"MATCH (o)-[r:OWNS]->(e:Entity) WHERE ({forms}) AND r.until IS NULL AND r.source_url IS NOT NULL "
                     "RETURN DISTINCT e.id AS id, e.name AS name, r.source_url AS url") or []
    return sorted(({"id": r["id"], "name": r["name"], "url": r["url"]} for r in rows), key=lambda r: (r["name"] or "", r["url"]))


def _record_of(url: str) -> dict | None:
    """The filing's record: from the bucket, else read from EDGAR's copy of
    the filing (our cache first) and kept."""
    record = load(url)
    if record and record.get("notes") is not None:
        return record
    from app.scraper import sec_client
    _kept.discard(key_for(url) or "")
    return keep({"url": url}, sec_client._get_text(url))


def read_tables(company: str | None = None, limit: int | None = None, dry_run: bool = False,
                model: str | None = None, again: bool = False) -> dict:
    """Ask the model about every table in the graph one class of which adds
    up past 100 % and that has no answer yet. ``dry_run``: say what would be
    asked, ask nobody. Stops at the first `Unavailable` — a missing key or a
    refused request will not get better at the next table, and a token limit
    (`footnote_model.OverBudget`) is there to be stopped at.
    Returns {"tables", "over_100", "asked", "kept", "relations", "rejected",
    "input_tokens", "output_tokens", "to_ask", "worst_case", "stopped", "lines"} —
    ``to_ask``/``worst_case``: the requests still open when the pass looked, and
    the most tokens they can take (what a dry run is for)."""
    from app.scraper import footnote_model
    out = {"tables": 0, "over_100": 0, "asked": 0, "kept": 0, "relations": 0, "rejected": 0,
           "input_tokens": 0, "output_tokens": 0, "to_ask": 0, "worst_case": 0, "stopped": None, "lines": []}
    asked_model = model or settings.FOOTNOTE_MODEL
    for t in tables_in_graph():
        if company and company.casefold() not in (t["name"] or "").casefold() and company != t["id"]:
            continue
        if limit and out["over_100"] >= limit:
            break
        out["tables"] += 1
        try:
            record = _record_of(t["url"])
        except Exception as exc:  # noqa: BLE001 - one filing that cannot be read
            out["lines"].append(f"{t['name']}: the filing could not be read ({exc})")
            continue
        groups = over_100((record or {}).get("rows") or [])
        if not groups:
            continue
        out["over_100"] += 1
        for g in groups:
            have = answer_for(record, g["share_class"])
            out["lines"].append(f"{t['name']} — {g['share_class'] or 'class not named'}: {len(g['rows'])} rows, "
                                f"{g['sum']} % ({'answered by ' + have['model'] if have else 'no answer yet'})")
            if again or not any(a.get("share_class") == g["share_class"] and a.get("prompt") == PROMPT_VERSION
                                and a.get("model") == asked_model for a in record.get("answers") or []):
                out["to_ask"] += 1
                out["worst_case"] += footnote_model.worst_case(case_text(t["name"] or t["id"], g, record))
        if dry_run:
            continue
        try:
            res = ask(t["name"] or t["id"], record, model=model, again=again)
        except footnote_model.Unavailable as exc:
            out["stopped"] = str(exc)
            break
        for k in ("asked", "kept", "relations", "rejected", "input_tokens", "output_tokens"):
            out[k] += res[k]
        if res["asked"]:
            out["lines"].append(f"    asked: {res['relations']} relation(s) stand, {res['rejected']} dropped by the check")
    return out
