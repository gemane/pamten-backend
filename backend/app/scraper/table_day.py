"""The day an ownership table speaks for (findings item 462).

It dates the holdings the table names, and what an issuer's holders filed
"since the table" is counted from it (`table_pass`). The table's own heading
states it, or the text in front of it:

    The following table sets forth, as of March 19, 2026, information …
    … based on 157,991,593 shares of common stock outstanding as of March 19, 2026.

Until 2026-12-29 the first "as of" of the 40 pieces of text before the table was
taken, whatever it spoke of: Ivanhoe Electric's was a stockholders' agreement of
2021, Goodyear's the end of an audit in ten months, Carnival's the day 60 days
AFTER the table's. So a day counts by its sentence, and by the words right
before it.
"""
import re
from collections.abc import Callable
from datetime import datetime

from bs4 import NavigableString

#: how far back the text is read, in pieces between two tags: past the notes and
#: headings, not into the chapter before
_PIECES = 200
_BLOCKS = ["p", "div", "td", "th", "tr", "li", "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd",
           "center", "body"]

_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?"
          r"|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
_DAY = re.compile(r"\b(" + _MONTH + r"\.?\s+\d{1,2}\s*,?\s*\d{4}|\d{1,2}/\d{1,2}/\d{4})\b", re.I)

# ── What stands before a day ─────────────────────────────────────────────────

_AT = re.compile(r"\b(as\s+of|as\s+at|on|at)\s+(?:the\s+)?(close\s+of\s+business\s+on\s+)?$", re.I)
#: "on" and "at" date an event as well ("closed on", "the annual meeting on"): what
#: they date has to be a holding, a share count or somebody's knowledge of it
_HELD = re.compile(r"\b(?:own(?:s|ed|ership)?|beneficially|held|outstanding|known(?:\s+to\s+(?:us|the\s+company))?"
                   r"|stock|shares)\b[^.;]{0,12}$", re.I)
#: shares a holder can acquire "within 60 days of March 19, 2026" count as held: the
#: table's day is the one the 60 days are counted from
_SIXTY = re.compile(r"\b(?:sixty|60)\s*(?:\(60\)\s*)?(?:calendar\s+)?days\s+(?:of|after|from|following)\s+(?:the\s+)?$", re.I)
#: one holder's own day: "… is as of October 29, 2025, the date on which she stopped serving"
_SOMEBODYS = re.compile(r"\s*,?\s*the\s+date\s+(?:on\s+which|of\s+(?:his|her|their)|(?:he|she|they)\b)", re.I)

# ── What a sentence speaks of ────────────────────────────────────────────────

_TABLE = re.compile(r"\b(?:tables?|following|set(?:s|ting)?\s+forth|below|shows?|lists?)\b", re.I)
_HOLDERS = re.compile(r"\b(?:beneficial(?:ly)?|own(?:s|ed|ers?|ership)?|(?:stock|share)?holders?|holdings?)\b", re.I)
#: "The information reported is as of January 13, 2026.", "amounts and percentages are as of …"
_FIGURES_ARE = re.compile(r"\b(?:information|amounts|percentages?|ownership|holdings)\b[^.;]*\b(?:is|are)\s+$"
                          r"|\binformation\b[^.;]{0,60}$", re.I)
_SHARE_COUNT = re.compile(r"\bshares\b[^.;]*\boutstanding\b", re.I)
_BENEFICIAL = re.compile(r"\bbeneficial", re.I)
#: … and of something else: the tables beside it, of what was granted and what a plan
#: has left, and what a partnership's unit is exchanged for (Newmark)
_OTHER = re.compile(r"\b(?:unvested|equity\s+compensation\s+plans?|exchange\s+ratio)\b", re.I)

_RECORD_DATE = re.compile(r"\b(?:as\s+of|on|at|of|after|following)\s+(?:the\s+|our\s+|such\s+)?(record\s+date)\b", re.I)
#: where a proxy says which day that is: "holders of record at the close of business on
#: April 17, 2026", "April 17, 2026 (the “Record Date”)", "The record date for the meeting is …"
_DAY_OF_RECORD = re.compile(
    r"(?:\b(?:close\s+of\s+business|of\s+record)\b[^.;\d]{0,40}?\b(?:on|of|at)\s+|\brecord\s+date\b[^.;\d]{0,90}?)" + _DAY.pattern
    + r"|" + _DAY.pattern + r"[^.;\d]{0,60}?\brecord\s+date\b", re.I)

#: a sentence ends here; not before a figure ("as of Feb. 27, 2026")
_SENTENCE_END = re.compile(r"(?<=[a-z0-9)\]”\"%][.;])\s+(?=[A-Z“\"(•*])")
#: a page laid out line by line breaks a sentence off: "… is as of April 13," / "2026, except …"
_GOES_ON = re.compile(r"(?:,|\b(?:as|of|on|at|the|by|and|or|to|for|in|with|a|an|our|is|are|from|that|who|which))$", re.I)


def iso_day(text: str) -> str | None:
    """"March 2, 2026", "Feb. 27 2026" or "09/30/2026" → the ISO date."""
    t = re.sub(r"\s+", " ", re.sub(r"[.,]", " ", text)).strip()
    t = re.sub(r"^Sept\b", "Sep", t, flags=re.I)
    for form in ("%B %d %Y", "%b %d %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(t, form).date().isoformat()
        except ValueError:
            continue
    return None


def paragraphs_before(table) -> list[str]:
    """The text in front of a table, a string per paragraph, the nearest last.
    The pieces of one paragraph are joined as the page shows them: a day whose
    first letter is set apart ("M" + "arch 26, 2026") is still a day."""
    out: list[str] = []
    block = None
    for piece in table.find_all_previous(string=True, limit=_PIECES):
        if type(piece) is not NavigableString:      # a comment, a style sheet
            continue
        parent = piece.find_parent(_BLOCKS)
        if out and parent is block:
            out[-1] = str(piece) + out[-1]
        else:
            out.append(str(piece))
            block = parent
    lines = (" ".join(p.split()) for p in reversed(out))
    return [line for line in lines if line]


def record_date(text: str, filed: str | None) -> str | None:
    """The day a proxy calls its record date — the first it states as such: the
    notice of the meeting opens the document. One after the filing is another's
    (Ralph Lauren's next dividend)."""
    for m in _DAY_OF_RECORD.finditer(text):
        day = iso_day(m.group(1) or m.group(2))
        if day and not (filed and day > filed):
            return day
    return None


def _stated(text: str, m: re.Match, filed: str | None) -> str | None:
    """The day `m`, when something is stated as of it — never one after the
    filing: "the right to acquire as of March 14, 2026 (being 60 days after
    January 13, 2026)", Carnival on 27 February."""
    day = iso_day(m.group(1))
    if not day or (filed and day > filed) or _SOMEBODYS.match(text, m.end()):
        return None
    before = text[:m.start()]
    if _SIXTY.search(before):
        return day
    at = _AT.search(before)
    if not at:
        return None
    front = before[:at.start()]
    if at.group(1).lower().startswith("as") or at.group(2) or _HELD.search(front):
        return day
    # "On March 2, 2026, there were 36,841,052 shares of common stock outstanding"
    return day if not front.strip() and _SHARE_COUNT.search(text, m.end()) else None


def _speaks_of(before: str, after: str) -> int | None:
    """What the sentence around a day speaks of, the best first: the table and
    its holders (0), the number of shares (1), the 60 days (2), a beneficial
    owner (3) — None for anything else."""
    around = f"{before[-300:]} … {after[:200]}"
    other = _OTHER.search(f"{before[-200:]} … {after[:80]}")
    if not other and (_TABLE.search(around) and _HOLDERS.search(around) or _FIGURES_ARE.search(_AT.sub("", before))):
        return 0
    if not other and _SHARE_COUNT.search(around):
        return 1
    if _SIXTY.search(before):
        return 2
    return 3 if _BENEFICIAL.search(around) else None


def _sentences(paragraphs: list[str]) -> list[str]:
    whole: list[str] = []
    for p in paragraphs:
        if whole and (_GOES_ON.search(whole[-1]) or re.match(r"[a-z,;)]", p)):
            whole[-1] += " " + p
        else:
            whole.append(p)
    return [s for p in whole for s in _SENTENCE_END.split(p)]


def table_as_of(header_text: str, before: list[str], filed: str | None = None,
                find_record_date: Callable[[], str | None] = lambda: None) -> str | None:
    """The day a table speaks for: the one its own heading states ("Shares
    Beneficially Owned as of April 2, 2026", Sirius XM), else the first day of
    the nearest sentence before it that speaks of the table — of those that do
    not, the ones that count the shares, then the rest (`_speaks_of`). A
    sentence that says only "as of the Record Date" gets the day the document
    gives that name (``find_record_date``; one proxy in ten)."""
    for m in _DAY.finditer(header_text):
        if day := _stated(header_text, m, filed):
            return day
    best: dict[int, str] = {}
    for s in _sentences(before):
        days: dict[int, str] = {}
        for m in _DAY.finditer(s):
            day = _stated(s, m, filed)
            rank = _speaks_of(s[:m.start()], s[m.end():]) if day else None
            if rank is not None:
                days.setdefault(rank, day)
        named = None if days else _RECORD_DATE.search(s)
        if named and (rank := _speaks_of(s[:named.start(1)], s[named.end(1):])) is not None:
            days[rank] = ""
        best.update(days)
    for rank in sorted(best):
        if day := best[rank] or find_record_date():
            return day
    return None
