"""A Schedule 13D's own words that it is its filer's last report (findings item 390).

Who holds more than 5 % of a class reports on a Schedule 13D until it falls to
5 % or less, and says so in Item 5(e) — "On May 11, 2026 the Reporting Persons
ceased to be the beneficial owner of more than five percent of the Issuer's
Common Stock." After that it owes nothing more. The holding is a stated one and
stays, dimmed from that day (`sec_writer.FINAL_REPORT`).

It is true where it is said: of 117 statements at 5 % or less that say it, 112
have none after them, and four of the other five are of a holder that rose above
5 % again. Where it is not said the percentage tells nothing: 32 of 58 such
statements were followed by another.

The structured form (since December 2024) has a field for it, which is free
text. A date was all that was read there, so "October 28, 2026." with its full
stop was none, and the sentences — 175 of the 203 answers that say it — were none
either. A typed schedule has no field, and was read by the box a 13G has. 78
holdings stood as current on dev beside a statement that calls itself the last:
John C. Malone on Liberty Media, Barry Diller on Expedia, Naspers on Trip.com.

Only what the statement says OUTRIGHT counts. "If applicable, state the date on
which the reporting person ceased …" is the form speaking, "Date ceased to be a
5% owner. Not applicable." its caption, and "until such time as it no longer
beneficially owns 5 %" an agreement. Which of a statement's parties a sentence is
about is not read: the percentage decides (over 5 % no statement is a last one,
`sec_13dg_text._final_since`, findings item 306)."""
from __future__ import annotations

import html
import re

from app.scraper import sec_13dg_text
from app.scraper.person_proof import _SENTENCE_END

_FIVE = r"(?:five|5(?:\.0+)?)\s*(?:%|per\s?cent)"
_OWN = r"(?:(?:the\s+|a\s+)?beneficial(?:ly)?\s+own\w*|owns?\b|holds?\b)"
#: said so, wherever in the statement it stands
_SAID = re.compile(
    rf"\bceased\s+to\s+(?:be|collectively|beneficially|own|hold)\b[^.;]{{0,140}}?{_FIVE}"
    rf"|{_FIVE}[^.;]{{0,160}}\bceased\s+to\s+do\s+so\b"
    rf"|\bno\s+longer\s+(?:be\s+)?(?:deemed\s+)?(?:to\s+)?{_OWN}[^.;]{{0,140}}?{_FIVE}"
    rf"|\b(?:fell|fallen|dropped|decreased|declined|reduced)\s+(?:to\s+)?(?:below|under|less\s+than)\s+{_FIVE}", re.IGNORECASE)
#: … or that this amendment is the last
_LAST_ONE = re.compile(r"\bfinal\s+amendment\s+to\s+(?:the|this|its|their)\s+(?:Schedule\s+13D|Statement)\b"
                       r"|\bno\s+(?:further|additional)\s+(?:filings|amendments)\s+are\s+required\b", re.IGNORECASE)
#: … and what says it only as the answer to Item 5(e), which asks for the day of
#: falling to 5 %: "The reporting person beneficially owns less than 5% …"
_ANSWERED = re.compile(
    rf"\bbeneficially\s+own(?:s|ed)?\s+less\s+than\s+{_FIVE}|\bnone\s+of\b[^.;]{{0,100}}\bbeneficial[^.;]{{0,100}}?{_FIVE}"
    rf"|\bnot\b[^.;]{{0,60}}\bbeneficial[^.;]{{0,60}}?\bmore\s+than\s+{_FIVE}", re.IGNORECASE)
#: not said outright: a condition or a denial before the words
_SUPPOSED = re.compile(r"\b(?:if|until|unless|(?:so|as)\s+long\s+as|at\s+such\s+time|in\s+the\s+event|would|will|shall)\b"
                       r"|\b(?:not|never)\s+(?:yet\s+)?ceased\b", re.IGNORECASE)
#: the form's own words before "ceased": "(e) Date ceased to be a 5% owner."
_CAPTION = r"\bdate\s+(?:(?:on\s+which|when|that)\s+)?(?:(?:the|each|any|such)\s+)*(?:reporting\s+persons?\s+)?(?:has\s+|have\s+)?"
_IN_A_CAPTION = re.compile(_CAPTION + "$", re.IGNORECASE)
_DATE = re.compile(sec_13dg_text._A_DATE)
#: what may stand before the answer: "Item 5(e) is hereby amended and restated in
#: its entirety as follows: October 28, 2026.", or the caption
_BEFORE_THE_ANSWER = re.compile(
    rf"^(?:.*\bas\s+follows:)?\s*(?:(?:if\s+applicable,?\s+)?(?:state\s+)?(?:the\s+)?{_CAPTION}ceased\b.{{0,140}}?{_FIVE}"
    r"(?:\s+owners?)?(?:\s+of\s+the\s+(?:class\s+of\s+)?(?:securities|shares))?\s*[.:]?)?\s*", re.IGNORECASE)
#: Item 5 of a typed schedule, and its paragraph (e)
_ITEM_5 = re.compile(r"\bInterest\s+in\s+(?:the\s+)?Securities\s+of\s+(?:the\s+)?Issuer\b(.*?)(?=\bItem\s*6\b|\bSIGNATURES?\b|\bCUSIP\b|$)",
                     re.IGNORECASE)
_PARAGRAPH_E = re.compile(r"\(e\)\s*(.{1,700})")


def of_structured_13d(field: str | None, raw: str) -> str | bool | None:
    """The day a structured Schedule 13D says it fell to 5 % or less, True where
    it says so without a day, else None. ``field``: `date5PercentOwnership`;
    ``raw``: the whole schedule — Satellogic's holders answer the field with
    "Not applicable." and say it in Item 5 all the same."""
    plain = _flat(raw)
    return _answer(_flat(field or "")) or _said(plain, _SAID) or _closes(plain)


def of_typed(form_type: str | None, text: str) -> str | bool | None:
    """The same of a schedule typed before December 2024 — of a 13D. A 13G
    prints the sentence for everybody, "If this statement is being filed to
    report the fact that … has ceased …", and ticks a box beside it."""
    if "13D" not in (form_type or "").upper():
        return sec_13dg_text._parse_final_report_from_text(text)
    plain = _flat(text)
    answers = (_answer(e.group(1)) for item in _ITEM_5.finditer(plain) for e in _PARAGRAPH_E.finditer(item.group(1)))
    return next((a for a in answers if a), None) or _said(plain, _SAID) or _closes(plain)


def _answer(text: str) -> str | bool | None:
    """What the answer to Item 5(e) says: a date, or a sentence."""
    m = _DATE.match(text, _BEFORE_THE_ANSWER.match(text).end())
    return (sec_13dg_text._event_date(m.group(1)) if m else None) or _said(text, _SAID) or _said(text, _ANSWERED)


def _flat(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text))).split())


def _said(plain: str, words: re.Pattern) -> str | bool | None:
    """The day ``words`` are said of — the latest, where the parties fell to 5 %
    one after the other —, True without a day, None where nobody says it."""
    days, said = [], False
    for m, start in _outright(plain, words):
        said = True
        after = _SENTENCE_END.search(plain, m.end())
        # "On November 1, 2024 the Reporting Person ceased …" — the nearest, for a
        # table of trades may run into it —, else "… ceased … on March 9, 2026."
        days += (_days(plain, start, m.start())[-1:]
                 or _days(plain, m.start(), after.start() if after else m.end() + 200)[:1])
    return max(days) if days else said or None


def _closes(plain: str) -> bool | None:
    """Whether the filer calls this its last amendment. A date beside that is
    the schedule's ("… originally filed on …"), not of the holding."""
    return any(True for _ in _outright(plain, _LAST_ONE)) or None


def _outright(plain: str, words: re.Pattern):
    """Where ``words`` are said, each with the start of its sentence: no
    condition, no denial, not the form's caption."""
    for m in words.finditer(plain):
        reach = max(0, m.start() - 600)
        start = max((e.end() for e in _SENTENCE_END.finditer(plain, reach, m.start())), default=reach)
        if not _SUPPOSED.search(plain, start, m.end()) and not _IN_A_CAPTION.search(plain[start:m.start()]):
            yield m, start


def _days(plain: str, start: int, end: int) -> list[str]:
    return [day for m in _DATE.finditer(plain, start, end) if (day := sec_13dg_text._event_date(m.group(1)))]
