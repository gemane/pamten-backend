"""What the parties of a joint Schedule 13D hold together (findings item 376).

A joint 13D has a cover block per reporting person, each with its own count
(row 11) and percentage (row 13). The parties to a voting agreement all report
the whole bloc — AB InBev's nine, 52.3 % each. Most others report what each
beneficially owns, and then no row need be the group's: First Citizens' family
stood at 16.08 % of the Class B stock, the row of Frank B. Holding, Jr., who
files for it, where the statement says that they hold 66.87 % in all; LENSAR's
six parties at 9.3 % for 55.9 %. And a group whose filer reports nothing itself
had left: every 13D of the Gabelli family opens with "GAMCO Investors, Inc. et
al", 0 shares, beside GAMCO Asset Management's 16.6 % of Tredegar.

`together` reads, in this order:

1. **the total the statement states.** Two wordings carry one, on 63 of the 700
   joint statements whose parties report different counts: "the Reporting
   Persons, in the aggregate, beneficially own N shares, or P %", and "the
   aggregate number of Securities to which this Schedule 13D relates is N
   shares, representing P %". A number in a filing's prose can be anything, so
   it counts only when it can be the group's: more than the largest row, no
   more than all rows together, with the percentage beside it that this count
   is of the class;
2. **else the largest row.** One party often stands over the others — a parent,
   the person who controls the vehicles —, and what one party holds is the
   least the group does.

Never a sum. Biglari's three parties report the same shares three times
(147 %), Lexicon's make 90 % for the 51.1 % they state; and the counts under
"sole power" are no better, though no two should hold them of one share: each
company of a chain reports them (BrightSpring: 437 %)."""
from __future__ import annotations

import re
from typing import NamedTuple

from app.scraper import sec_13dg_text


class Together(NamedTuple):
    percent: float
    shares: int | None
    #: the statement says the total itself (False: the largest party's row)
    stated: bool


_COUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{5,})(?![\d,]*\d)")
_PERCENT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)
_PARTIES = re.compile(r"\b(?:reporting|filing)\s+persons?\b|\bgroup\b", re.IGNORECASE)
_IN_ALL = re.compile(r"\bcollectively\b|\bin\s+the\s+aggregate\b|\ban?\s+aggregate\b|\btogether\b|\bas\s+a\s+group\b|\bthe\s+group\b"
                     r"|\btotal\s+for\s+(?:the\s+)?group\b|\ball\s+(?:of\s+the\s+)?reporting\s+persons\b|\bin\s+total\b|\bcombined\b",
                     re.IGNORECASE)
#: a sentence that speaks of another number: what swaps give exposure to
#: (Tripadvisor: 9.4 % "economic exposure" beside 4.4 % held), what each party
#: holds, what was held before — or what the parties hold with somebody who
#: files a statement of its own (HireRight: "the Reporting Persons and the Stone
#: Point Reporting Persons", 75.2 % for General Atlantic's 47.7)
_ANOTHER_FIGURE = re.compile(r"\beach\s+of\b|\beconomic\s+exposure\b|\bswaps?\b|\bnotional\b|\bevent\s+date\b|\bmay\s+acquire\b"
                             r"|\bprior\s+to\b|\bpreviously\b|\bfollowing\s+the\b"
                             r"|\breporting\s+persons,?\s+(?:and|together\s+with|along\s+with)\s+(?:the|certain|other|any)\b",
                             re.IGNORECASE)
_RELATES_TO = re.compile(r"\b(?:securities|shares)\b[^.]{0,60}?\bto\s+which\s+this\s+(?:schedule|statement)[^.]{0,20}?\s+relates?\s+is\b",
                         re.IGNORECASE)
#: a count this much above another is another count, not its rounding
_MORE = 1.0005
#: how far a sentence is followed from its number, back and on
_BEFORE, _AFTER = 420, 330


def together(parties: list[dict], text: str | None) -> Together | None:
    """The group's part of the class. ``parties``: [{"percent", "aggregate"}],
    a cover's rows 13 and 11 per reporting person; ``text``: the statement.
    0 % when every party reports nothing; None when none states a percentage."""
    rows = [(p["percent"], p.get("aggregate")) for p in parties if p.get("percent") is not None]
    if not rows:
        return None
    percent, shares = max(rows, key=lambda r: (r[0], r[1] or 0))
    stated = _stated_total(rows, text or "")
    return stated if stated and stated.percent >= percent else Together(percent, shares, False)


def together_on_covers(text: str) -> Together | None:
    """`together` for a schedule from before December 2024, its parties read
    off their cover pages. None for one with fewer than two."""
    plain = sec_13dg_text._plain_text(text)
    starts = [m.start() for m in sec_13dg_text._REPORTING_PERSON_ROW.finditer(plain)]
    if len(starts) < 2:
        return None
    pages = [plain[a:b] for a, b in zip(starts, [*starts[1:], len(plain)])]
    return together([{"percent": sec_13dg_text._parse_percent_from_text(page),
                      "aggregate": sec_13dg_text._parse_aggregate_from_text(page)} for page in pages], text)


def _stated_total(rows: list[tuple], text: str) -> Together | None:
    counts = [n or 0 for _, n in rows]
    of_class = max(((p, n / p * 100) for p, n in rows if p and n), default=(0, 0))[1]
    if not of_class or len(set(counts)) < 2:
        return None                       # nothing to divide by, or every party reports the same block
    plain = sec_13dg_text._plain_text(text)
    best = None
    for m in _COUNT.finditer(plain):
        count = int(m.group(1).replace(",", ""))
        if not max(counts) * _MORE < count <= sum(counts) * _MORE or (best and count <= best.shares):
            continue
        end = plain.find(". ", m.end())
        end = min(end if end > 0 else len(plain), m.end() + _AFTER)
        sentence = plain[max(plain.rfind(". ", 0, m.start()) + 1, m.start() - _BEFORE):end]
        expected = count / of_class * 100
        percent = next((float(p.group(1)) for p in _PERCENT.finditer(plain[m.end():end])
                        if abs(float(p.group(1)) - expected) <= max(0.15, 0.012 * expected)), None)
        if percent is not None and (_RELATES_TO.search(sentence) or (
                _PARTIES.search(sentence) and _IN_ALL.search(sentence) and not _ANOTHER_FIGURE.search(sentence))):
            best = Together(percent, count, True)
    return best
