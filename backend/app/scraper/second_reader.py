"""The second reader of an ownership table: a language model points at its cells,
code takes the figures out of them.

`proxy_statement` reads the table by rules, and every year's layouts need new
ones: fifteen findings by December 2026, ten more causes known (findings item
463). In a test of 100 tables (2026-12-29) Claude Opus 5.6 read all 432 holders
of 5 % and more as the filings state them, our reader 384, and 403 after two
fixes the test led to. So a table may be read twice, and where the two readings
differ the model's cells count (`second_reading`). The locks are those of the
footnotes (`proxy_footnotes`):

1. **The model points, code reads.** It gets the tables as numbered cells and
   answers with cell numbers and copied words, never with a figure. What it
   points at has to be there: the name word for word in its cell, the figure in
   the holder's own row (`_refused`). A holder that fails a check stays as our
   own reader has it.
2. **A minimum model** (`MIN_MODEL`): the one the test was made with.
3. **Nothing is asked twice, and nothing by a scrape or a rebuild.** The cells as
   sent and the answer as given lie in the shared bucket by filing (`key_for`);
   `manage.py second-reader` alone asks (`second_reader_ask`). The values are
   taken from the stored cells each time, so a better check needs no new question.
4. **One budget** with the other readers (`footnote_model`).

What it may do: name the holders of a table, their stakes and votes. An edge
written from its cells says so (`read_by_model`). What it may not: end a holding.
The names it saw are added to those the table names (`named`), so it can
keep `table_pass.close_absent_from_table` from ending one. Nor does it date the
table: `table_day` does, which agreed with the model in 66 of 67 tables and was
right in the last. A registered fund's table is not written at all, so nobody
is asked about it.
"""
from __future__ import annotations

import json
import logging
import re
import statistics
from typing import Literal

from bs4 import BeautifulSoup, NavigableString
from pydantic import BaseModel

from app import objectstore
from app.scraper import proxy_footnotes
from app.scraper import proxy_statement as ps
from app.scraper.names import without_affiliates

log = logging.getLogger(__name__)

PREFIX = proxy_footnotes.PREFIX + "tables/"
#: the record's shape; bump when `case_of` changes what is sent
RECORD_VERSION = 1
#: bump with every change of `PROMPT` — an answer names the prompt it answered
PROMPT_VERSION = 1
#: the least capable model whose answer is used: the test's
MIN_MODEL = "claude-opus-5-6"

PROMPT = """\
You read tables from the proxy statement of a US-listed company and point at the cells that say who owns the company. \
A program then takes the figures out of the cells you point at. So your answer holds cell numbers and copied words, never a figure of your own.

HOW THE TABLES ARE PRINTED
"=== TABLE T75 ===" begins table 75. Each line is a row, "R3" its number. "C9-11" are the columns a cell covers, "C9" one that covers a single column. \
The cell of table 75 and row 3 that begins in column 9 is called T75R3C9. A heading speaks for every column it covers and for the rows below it. \
The words in front of a table are printed with it, because they often say which security it is about.

WHAT TO REPORT
1. Use the tables that state who beneficially owns shares of the company named at the top, with a percentage. \
Pass over all others: tables of contents, pay, awards, votes cast, how far directors meet a guideline, a table about another company.

2. "holders": every holder in those tables (company, fund, trust or person) with at least one percentage of 5 or more. One entry for each name cell:
- cell: the cell the holder's name stands in.
- names: the name, copied character for character from that cell, without footnote marks, address, title or "c/o". \
When the cell names several holders, one string for each. Keep the legal form ("LLC", "N.A."). \
Leave off words such as "Entities affiliated with" or "and its affiliates" and set group to true instead.
- group: true when the cell speaks of the holder together with others it does not name one by one (affiliates, a family, a group), else false.
- percents: every percentage above zero that the table states for this holder. Look at the rows below the name too when they go on with the same holder, for another class for example. For each:
  - cell: the cell of the percentage
  - shares: the cell with the number of shares this percentage goes with, null when there is none
  - of: "class" for a percentage of one class of shares, or of the only one; "votes" for a percentage of the total voting power; "all" for a percentage of all classes together
  - security: which security the percentage is of, copied character for character from a heading, from a cell of the table or from the words before it ("Class B Common Stock"); null for "votes" and "all", and when nothing names it

3. "others": the name cells of all other holders in those tables, the ones with less than 5 percent, with "*" or with no percentage. \
No headings, no totals, no line for all directors and officers as a group, no line that only splits up the shares of the holder above it.

Go by the text you are given alone, not by what you know about the company or the people. When no table states who owns the company, return empty lists."""


class Percent(BaseModel):
    cell: str
    shares: str | None
    of: Literal["class", "votes", "all"]
    security: str | None


class Holder(BaseModel):
    cell: str
    names: list[str]
    group: bool
    percents: list[Percent]


class TableAnswer(BaseModel):
    holders: list[Holder]
    others: list[str]


# ── the tables as numbered cells ──────────────────────────────────────────────

#: the words of a table that may state who owns the company, or of the text in
#: front of it. Wide on purpose: about a table left out here nobody is asked
_OWNED = re.compile(r"beneficial|security ownership"
                    r"|(?:principal|major|significant|largest)\s+(?:share|stock|unit|security)\s*holders?", re.I)
_PERCENT = re.compile(r"%|percent", re.I)
_LETTERS = re.compile(r"[A-Za-z]{3}")
_FIGURE = re.compile(r"\d")
#: how many letters of the words in front of a table are looked through, and how many are sent with it
LOOKED_AT, WORDS_BEFORE = 1200, 900


def _words_before(table) -> str:
    """The words in front of a table, back to the table before it."""
    out: list[str] = []
    for piece in table.find_all_previous(string=True):
        if type(piece) is not NavigableString:          # a comment, a style sheet
            continue
        if piece.find_parent("table"):
            if out:
                break
            continue
        out.extend(reversed(piece.split()))
        if sum(len(word) + 1 for word in out) > LOOKED_AT:
            break
    return " ".join(reversed(out))[-LOOKED_AT:]


def _cells(table) -> list[list[tuple[int, int, str]]]:
    """The table's grid with a lone "%" joined to the figure left of it, "$" and
    opening brackets left out."""
    rows = []
    for row in ps._grid(table):
        out: list[tuple[int, int, str]] = []
        for a, b, text in row:
            if text in ("%", ")%", ")", "*%") and out:
                out[-1] = (out[-1][0], b, out[-1][2] + text)
            elif text not in ("%", ")%", ")", "*%", "$", "(", "—%"):
                out.append((a, b, text))
        rows.append(out)
    return rows


def _heading(grid: list) -> set[str]:
    """The words of a table's first rows, down to the first with a figure alone in a cell."""
    out: set[str] = set()
    for row in grid[:5]:
        if any(re.fullmatch(r"[\d,.%*—–()\s]+", s) for _, _, s in row):
            break
        out |= {re.sub(r"[^a-z]", "", s.lower()) for _, _, s in row if len(s) < 90}
    return {w for w in out if len(w) > 3}


def case_of(html: str) -> list[dict]:
    """The tables of a proxy that may state who owns the company, as they are
    sent: [{"t": the table's number in the document, "before": the words in
    front of it, "grid": rows of (first column, column after the last, text)}]."""
    tables = BeautifulSoup(html, "lxml").find_all("table")
    picked: dict[int, dict] = {}
    for n, table in enumerate(tables):
        grid = _cells(table)
        text = " ".join(s for row in grid for _, _, s in row)
        if len(grid) < 2 or not _PERCENT.search(text) or not _FIGURE.search(text):
            continue
        if not any(any(_LETTERS.search(s) for _, _, s in row) and any(ps._VALUE.match(s) for _, _, s in row) for row in grid):
            continue
        before = _words_before(table)
        if _OWNED.search(text) or _OWNED.search(before):
            picked[n] = {"t": n, "before": before[-WORDS_BEFORE:], "grid": grid}
    # a table that goes on over the page stands there as a table of its own (Astronics' last holder,
    # Ralph Lauren's two managers): the next three behind a picked one, where its row of headings comes back
    for n in sorted(picked):
        heads = _heading(picked[n]["grid"])
        for m in range(n + 1, min(n + 4, len(tables))):
            if m in picked:
                continue
            grid = _cells(tables[m])
            if len(heads & _heading(grid)) >= 2 and _FIGURE.search(" ".join(s for row in grid for _, _, s in row)):
                picked[m] = {"t": m, "before": _words_before(tables[m])[-WORDS_BEFORE:], "grid": grid}
    return [picked[n] for n in sorted(picked)]


def as_text(company: str, tables: list[dict]) -> str:
    """What the model is given about one proxy."""
    out = [f"Company: {company}\n"]
    for t in tables:
        out.append(f"=== TABLE T{t['t']} ===\nWORDS BEFORE: …{t['before']}")
        out += [f"R{i} | " + " | ".join(f"C{a}{f'-{b - 1}' if b - a > 1 else ''} {s}" for a, b, s in row)
                for i, row in enumerate(t["grid"]) if row]
    return "\n".join(out)


# ── what the cells say ────────────────────────────────────────────────────────

_REF = re.compile(r"^T(\d+)R(\d+)C(\d+)$")
_COUNT = re.compile(r"\d{1,3}(?:,\d{3})+|\d+")
_ONE_PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
#: a heading a share of the votes may stand under, "Percent of Voting Stock" too
_VOTES = re.compile(r"\bvot(?:es?|ing)\b", re.I)


def _ref(text: str | None) -> tuple[int, int, int] | None:
    m = _REF.match(text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _plain(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("’", "'").replace("‘", "'")).strip().casefold()


def _percent_in(text: str | None) -> float | None:
    """The percentage of a cell the model points at: as our reader has it, else
    the one number in front of a "%" ("75%*", "VRDP: 100%")."""
    pct = ps._parse_pct(text)[0]
    if pct is not None:
        return pct
    found = _ONE_PERCENT.findall(text or "")
    return float(found[0]) if len(found) == 1 and float(found[0]) <= 100 else None


class _Case:
    """A record's cells by number, and its words, for the checks."""

    def __init__(self, tables: list[dict]):
        self.grids = {t["t"]: t["grid"] for t in tables}
        self.cells = {(t["t"], i, a): s for t in tables for i, row in enumerate(t["grid"]) for a, b, s in row}
        self.words = _plain(" ".join(self.cells.values()) + " " + " ".join(t["before"] for t in tables))

    def at(self, ref: str | None) -> str | None:
        place = _ref(ref)
        return self.cells.get(place) if place else None

    def over(self, place: tuple[int, int, int]) -> list[str]:
        """The words over a cell, down the column: what heads its figure. A
        heading set on several lines comes in one piece ("Total" / "Voting" /
        "Power", EchoStar)."""
        table, row, column = place
        end = next(b for a, b, _ in self.grids[table][row] if a == column)
        return [s for line in self.grids[table][:row] for a, b, s in line
                if 0 < a < end and b > column and _LETTERS.search(s) and _percent_in(s) is None]


def _refused(holder: dict, case: _Case, next_name: int | None) -> str | None:
    """Why a holder of the answer does not count, or None. Measured on the
    test's 539 holders, read twice: no right one is refused."""
    name = _ref(holder["cell"])
    text = case.at(holder["cell"])
    if name is None or text is None:
        return "no such name cell"
    if not holder["names"] or any(not _plain(n) or _plain(n) not in _plain(text) for n in holder["names"]):
        return "a name that is not in its cell"
    if not holder["percents"]:
        return "no percentage"
    for p in holder["percents"]:
        place = _ref(p["cell"])
        if place is None or _percent_in(case.at(p["cell"])) is None:
            return "no percentage in the cell"
        if place[0] != name[0] or place[1] < name[1] or place[2] <= name[2] or (next_name is not None and place[1] >= next_name):
            return "a percentage of another row"
        if p["security"] and _plain(p["security"]) not in case.words:
            return "a security the text does not name"
        over = case.over(place)
        votes = ps._VOTING.search(" ".join(over))
        if p["of"] != "votes" and votes:
            return "a share of the votes taken for one of a class"
        # "Percent of Voting Stock" beside "Percent of Class" is the votes (United States Antimony); alone it
        # is what the shares are called (NovaGold)
        if p["of"] == "votes" and not votes and not (_VOTES.search(" ".join(over)) and len(holder["percents"]) > 1):
            return "votes under a heading that does not speak of them"
        named = {ps._security(x) for x in over} - {None}
        if p["security"] and named and ps._security(p["security"]) not in named | {None}:
            return "another security than its heading names"
        if p["shares"]:
            shares = _ref(p["shares"])
            if shares is None or not _COUNT.search(case.at(p["shares"]) or ""):
                return "no number of shares in the cell"
            if shares[:2] != place[:2]:
                return "shares of another row"
    return None


def _unfit(holders: list[dict], case: _Case) -> set[str]:
    """The cells of percentages that do not fit the shares beside them: of one
    security in one table, shares / percentage is the same total on every row.
    A holder whose shares count convertible ones is off by them (EchoStar's
    Ergens, LENSAR's North Run), so this alone refuses nothing: such a
    percentage counts where our own reader has it too (`second_reading`)."""
    totals: dict[tuple, list[tuple[float, str]]] = {}
    for h in holders:
        for p in h["percents"]:
            pct = _percent_in(case.at(p["cell"]))
            if p["shares"] and pct and p["of"] != "votes":
                shares = int(_COUNT.search(case.at(p["shares"])).group().replace(",", ""))
                key = (_ref(p["cell"])[0], p["of"], _plain(p["security"]))
                totals.setdefault(key, []).append((shares / pct, p["cell"]))
    out: set[str] = set()
    for group in totals.values():
        if len(group) > 2:
            middle = statistics.median(total for total, _ in group)
            out |= {cell for total, cell in group if not 0.7 < total / middle < 1.6}
    return out


def _columns(holder: dict, case: _Case) -> list[tuple[str, float]]:
    """A holder's percentages under headings `proxy_statement.holder_stake` reads."""
    head = {"votes": "Voting Power", "all": "Total Ownership"}
    return [(head.get(p["of"]) or f"{p['security'] or ''} Percent".strip(), _percent_in(case.at(p["cell"])))
            for p in holder["percents"]]


def rows_of(tables: list[dict], answer: dict) -> tuple[list[dict], list[dict]]:
    """(the holders the answer points at, as our own reader gives a table's rows,
    those refused with the reason). A holder named twice is kept once, its first
    row, as there. Beside a row, for `second_reading`: "unfit" (`_unfit`)."""
    case = _Case(tables)
    named: dict[int, list[int]] = {}
    for ref in [h["cell"] for h in answer["holders"]] + answer["others"]:
        if place := _ref(ref):
            named.setdefault(place[0], []).append(place[1])
    good, bad = [], []
    for h in answer["holders"]:
        place = _ref(h["cell"])
        below = [r for r in named.get(place[0], []) if r > place[1]] if place else []
        why = _refused(h, case, min(below, default=None))
        if why:
            bad.append({"cell": h["cell"], "text": case.at(h["cell"]), "names": h["names"], "rejected": why})
        else:
            good.append(h)
    unfit = _unfit(good, case)
    # per table: one class alone needs no name, and one that votes alone has the votes
    classes: dict[int, set[str]] = {}
    for h in good:
        classes.setdefault(_ref(h["cell"])[0], set()).update(f"{p['security']} Percent" for p in h["percents"]
                                                             if p["of"] == "class" and p["security"])
    rows: dict[str, dict] = {}
    for h in good:
        text = case.at(h["cell"])
        name = ps.holder_name(text)
        heads = classes[_ref(h["cell"])[0]]
        columns = _columns(h, case)
        several = len({ps._security(x) for x in heads} - {None}) > 1
        rows.setdefault(name, {
            "name": name, "names": [re.sub(r"\s+", " ", n).strip() for n in h["names"]], "group": h["group"],
            "percents": [p for head, p in columns if not ps._VOTING.search(head)],
            **ps.holder_stake(columns, several, ps._only_voting_class(sorted(heads))),
            "unfit": any(p["cell"] in unfit for p in h["percents"])})
    return list(rows.values()), bad


# ── two readings made one ─────────────────────────────────────────────────────

_TITLE = re.compile(r"(?:,?\s*\b(?:M\.?D\.?|Ph\.?D\.?|MPH|J\.?D\.?|CPA|Esq\.?)\b\.?)+$|^(?:The|Dr|Mr|Ms|Mrs|Prof)\.?\s+", re.I)


def _same_names(a: list[str], b: list[str]) -> bool:
    """Whether two readings of a cell name the same holders — titles, "The" and
    "Entities" aside."""
    def key(name: str) -> str:
        name = _TITLE.sub("", _TITLE.sub("", without_affiliates(name) or name))
        return re.sub(r"[^a-z0-9]|entities$", "", name.casefold().replace("&", "and"))
    return {key(n) for n in a} == {key(n) for n in b}


def _kind(share_class: str | None) -> str:
    return re.sub(r"\s*(?:stock|shares)$", "", (share_class or "").casefold()).strip()


def _large(row: dict) -> bool:
    return max(row.get("stake_pct") or 0, row.get("voting_power_pct") or 0) >= ps.TABLE_HOLDER_MIN_PCT


def _alike(ours: dict, theirs: dict) -> bool:
    """Whether the two readings of a row say the same. A class the model does not
    name is no contradiction: it says "nothing names it"."""
    return (ours.get("stake_pct") == theirs["stake_pct"] and ours.get("voting_power_pct") == theirs["voting_power_pct"]
            and (not theirs["share_class"] or _kind(ours.get("share_class")) == _kind(theirs["share_class"]))
            and _same_names(ours["names"], theirs["names"]))


def second_reading(table: dict, tables: list[dict], answer: dict, model: str) -> dict:
    """The table's rows after both readings (`read_holder_table`'s form). A row
    both read alike stays ours. Where they differ, or ours has none, the model's
    cells count and the row says so ("read_by_model"). The model adds and
    corrects, it takes nothing away: a row ours alone has stays as today. (In
    the test four rows were no holders of the company and the model said so —
    Kayne DL 2021's beside Kayne Anderson BDC's, Flex in the table of its
    spin-off. None of them finds an owner in the graph.)"""
    theirs, _ = rows_of(tables, answer)
    rows = {r["name"]: r for r in table.get("rows") or []}
    added = []
    for t in theirs:
        if not _large(t):
            continue
        # by its name, or by the holders it names: our reader cuts the numbers a table
        # gives its rows ("1 The Vanguard Group", Ovintiv)
        name = t["name"] if t["name"] in rows else next(
            (n for n, r in rows.items() if _large(r) and _same_names(r["names"], t["names"])), None)
        ours = rows.get(name)
        unfit = t["unfit"] and not (ours and ours.get("stake_pct") == t["stake_pct"])
        if unfit or ours and _alike(ours, t):
            continue
        row = {k: v for k, v in t.items() if k != "unfit"} | {"read_by_model": model}
        if ours:
            rows[name] = {**row, "name": name}
        else:
            added.append(row)
    return {**table, "rows": list(rows.values()) + added}


# ── the record in the bucket ──────────────────────────────────────────────────

def key_for(url: str | None) -> str | None:
    """``footnotes/tables/{cik}/{accession}.json`` of a filing's document URL."""
    key = proxy_footnotes.key_for(url)
    return PREFIX + key[len(proxy_footnotes.PREFIX):] if key else None


def load(url: str | None) -> dict | None:
    """The filing's record from the bucket, or None."""
    key = key_for(url)
    blob = objectstore.get(key) if key else None
    if not blob:
        return None
    try:
        return json.loads(blob)
    except ValueError:
        log.warning("second reader: %s is not JSON — ignored", key)
        return None


def save(record: dict) -> bool:
    key = key_for(record.get("url"))
    return bool(key) and objectstore.put(key, json.dumps(record, ensure_ascii=False).encode(), "application/json")


def _answers(record: dict | None) -> list[dict]:
    """The usable and unusable answers to the current question about the record's cells."""
    if not record or record.get("v") != RECORD_VERSION:
        return []
    return [a for a in record.get("answers") or [] if a.get("prompt") == PROMPT_VERSION]


def answer_for(record: dict | None) -> dict | None:
    """The answer in force: of those by a model that meets the minimum the most
    capable model's, the newest of these. None when nobody qualified has answered."""
    good = [a for a in _answers(record) if "holders" in a and proxy_footnotes.meets_minimum(a.get("model"), MIN_MODEL)]
    return max(good, key=lambda a: (proxy_footnotes.model_rank(a["model"]), a.get("asked_at") or ""), default=None)


def in_force(filing: dict) -> dict | None:
    """The filing's record with its answer in force under "answer", or None —
    also when the bucket does not answer: a second reader must not cost the
    pass its first one."""
    try:
        record = load(filing.get("url"))
        answer = answer_for(record)
    except Exception as exc:  # noqa: BLE001 - see above
        log.warning("second reader: the answer about %s not read, our own reading counts: %s", filing.get("url"), exc)
        return None
    return {**record, "answer": answer} if answer else None


def read(table: dict, record: dict | None) -> dict:
    """``table``, our own reading, after the second one (`in_force`)."""
    if not record:
        return table
    try:
        return second_reading(table, record["tables"], record["answer"], record["answer"]["model"])
    except Exception as exc:  # noqa: BLE001 - as `in_force`
        log.warning("second reader: %s, our own reading counts: %s", record.get("url"), exc)
        return table


def named(record: dict | None) -> list[dict]:
    """Every holder the model saw in the filing's tables, the small ones too, as
    rows for `table_pass.close_absent_from_table` — without a percentage: they
    can keep a holding from being ended, and are no evidence that the table
    lists the holders of 5 % (`read_holder_rows`)."""
    if not record:
        return []
    case = _Case(record["tables"])
    names = [n for h in record["answer"]["holders"] for n in h["names"] if _plain(n) and _plain(n) in _plain(case.at(h["cell"]))]
    names += [ps.holder_name(text) for ref in record["answer"]["others"] for text in [case.at(ref)] if text]
    return [{"name": n, "percents": []} for n in names]
