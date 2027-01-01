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
"url"}]`. And what a second statement of the holder's says: who has more than 5 % of
two classes files a schedule about each (findings item 375). Its row has a ``form``
too ("13D/A"), and counts where the list says nothing of that class: of the
Series B of Liberty Live, which nobody can buy, no list speaks.

- `class`: its title on the company's cover ("Class C Capital Stock, $0.0001 par
  value per share"), which every list shortens in its own way ("CL C CAP STK");
- `shares`: how many of it the list names, 0 where it names none, which is an
  answer too; and `percent`, how much of the class that is;
- `day` and `url` of the list, or of the statement;
- `partial`: true where the list is known to carry only a part of what the holder
  reports (`own_lists.WHOLE`);
- `counted`: true where the count of the holding itself has these shares too. Who can
  turn Class B into Class A reports them under both.

A row `{"class", "own": true}` says which class the statement is about, where it
does not: Vanguard writes "Common Stock" of Alphabet's Class A, and the list tells
the two apart by their numbers.

No value at all means that nobody could be asked: a person files no list.

Written by the finishing step `mark-own-lists` (`app/scraper/own_lists.py`) and, the
rows with a ``form``, by `app/scraper/other_schedules.py`, each leaving the other's
alone (`with_lists`, `with_reports`); added up by `company_share`, shown through
`stake_views`.
"""
from __future__ import annotations

import json

from app.share_class import class_letter, classes_meant

PROP = "other_classes"


def encode(rows: list[dict] | None) -> str | None:
    """The edge's value; None where nobody could tell."""
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")) if rows else None


def with_lists(value, rows: list[dict] | None) -> str | None:
    """The edge's ``value`` with what the holder's list says now, ``rows``, in place of
    what one said before; None where none says anything."""
    return encode([*(rows or []), *(r for r in decode(value) if r.get("form"))])


def with_reports(value, rows: list[dict]) -> str | None:
    """… and with what the holder's other statements say now, a row with its ``form``
    for each."""
    return encode([*(r for r in decode(value) if not r.get("form")), *rows])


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
    """The rows that say how many shares of another class the holder has, 0 included:
    of each class what its list says, else its other statement."""
    rows = [r for r in decode(value) if isinstance(r.get("shares"), (int, float)) and r.get("class")]
    listed = {class_letter(r["class"]) for r in rows if not r.get("form")}
    return [r for r in rows if not r.get("form") or class_letter(r["class"]) not in listed]


def meant(holding: dict, numbers: dict[str, str], classes) -> set[str]:
    """The letters of the classes the statement of a ``holding`` is about
    (`share_class.classes_meant`), by its holder's list where nothing else says it."""
    return (classes_meant(holding.get("share_class"), holding.get("cover_cusip"), numbers, classes)
            or {class_letter(own_class(holding.get(PROP)))} - {None})


def own_class(value) -> str | None:
    """The title of the class the statement is about, where it took the list to tell."""
    return next((r.get("class") for r in decode(value) if r.get("own")), None)
