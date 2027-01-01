"""What a holder has of a company's other classes of shares, beside the class its
statement is about (findings item 474).

A Schedule 13D/G reports on one class of shares that vote, and a row of a company's
own ownership table gives a percentage of one. Where two classes are traded that is
not all a holder has: Capital World reports 5,379,613 of Zillow's Class A, 13.0 %
of it, and its quarterly list of the same day (Form 13F) names 12,853,905 of
Class C beside them, which have no vote, so that nobody has to report them. Its
share of the whole company is 8.1 %, and the page said 2.4.

So the holding keeps what the holder's list says of the others, as one JSON text
with a row for each class that is traded: `[{"class", "shares", "percent", "day",
"url"}]`.

- `class`: its title on the company's cover ("Class C Capital Stock, $0.0001 par
  value per share"), which every list shortens in its own way ("CL C CAP STK");
- `shares`: how many of it the list names, 0 where it names none, which is an
  answer too; and `percent`, how much of the class that is;
- `day` and `url` of the list;
- `partial`: true where the list is known to carry only a part of what the holder
  reports (`own_lists.WHOLE`).

A row `{"class", "own": true}` says which class the statement is about, where it
does not: Vanguard writes "Common Stock" of Alphabet's Class A, and the list tells
the two apart by their numbers.

No value at all means that nobody could be asked: a person files no list.

Written by the finishing step `mark-own-lists` (`app/scraper/own_lists.py`), added up
by `company_share`, shown through `stake_views`.
"""
from __future__ import annotations

import json

PROP = "other_classes"


def encode(rows: list[dict] | None) -> str | None:
    """The edge's value; None where nobody could tell."""
    return None if rows is None else json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


def decode(value) -> list[dict]:
    """The rows of an edge's value; none where it has no value, or one that
    `encode` does not write (never a reason to fail a profile)."""
    if not isinstance(value, str) or not value:
        return []
    try:
        rows = json.loads(value)
    except ValueError:
        return []
    return rows if isinstance(rows, list) and all(isinstance(r, dict) for r in rows) else []


def told(value) -> list[dict]:
    """The rows that say how many shares of another class the holder has, 0 included."""
    return [r for r in decode(value) if isinstance(r.get("shares"), (int, float)) and r.get("class")]


def own_class(value) -> str | None:
    """The title of the class the statement is about, where it took the list to tell."""
    return next((r.get("class") for r in decode(value) if r.get("own")), None)
