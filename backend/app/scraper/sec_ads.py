"""
SEC EDGAR — how many shares one American Depositary Share stands for.

A foreign issuer counts its shares (the 20-F cover); a holder in the US often
counts depositary shares. One over the other is wrong by the ratio: a Form 4
of "250 American Depositary Shares" at Embraer is 1,000 of its 722,766,139
common shares, not 250 (findings item 173).

Where the ratio is stated, and what the filings taught (2026-11-30, fourteen
20-F covers and the F-6 filings of seven issuers):
- the 20-F COVER names the registered securities, and for a depositary share
  nearly always what it represents: "American Depositary Shares, each
  representing eight Ordinary Shares" (Alibaba), "each of which represents one
  share of common stock" (MUFG), "each represented by one Equity Share"
  (Infosys), in a footnote "Each American Depositary Share representing ten
  shares of the registrant's Common Stock" (Toyota). The XBRL title fact
  (`dei:Security12bTitle`) is often cut short ("American Depositary Shares"),
  so the page's text is read, not the fact;
- a cover may name the receipts and no number (TSMC: "American Depositary
  Shares representing such Common Shares") — then the report's body does
  ("each ADS represents five (5) common shares"), and is taken only when every
  statement in it agrees;
- the F-6 states it in the fee table of most filings ("each American
  Depositary Share representing one (1) common share"), not of all (Toyota's
  of 2021: "representing common shares");
- THE RATIO CHANGES: Embraer's 20-F of 2026-03-30 says four, its F-6 of
  2026-10-30 one. A statement is dated by its filing, and a holding is
  measured with the one in force on its own date (`SharesOutstanding.ads_ratio`);
- a receipt may stand for something that is not a share: Televisa's GDS for
  five CPOs, each of them 117 shares of four series. No ratio is read from
  such a sentence, and none from the one about the CPO;
- an issuer may register receipts for its preferred shares beside those for
  the common (Petrobras, two each): the preferred programme's ratio says
  nothing about the common count and is left out;
- where one share is several receipts the sentence is turned round: TAL's
  "each three representing one Class A common share", Fresenius Medical Care's
  "two ADSs represent one share";
- a change is told with both ratios, the former one first: "changed from one
  ADS representing two Class A common shares to three ADSs representing one",
  a footnote on TAL's cover since 2017, or "two ADSs represent one Class A
  ordinary share before November 14, 2022, and one ADS represent five". What
  follows "from", or stands in front of "before", is over.
"""
from __future__ import annotations

import html
import logging
import re
from typing import NamedTuple

log = logging.getLogger(__name__)


class AdsStatement(NamedTuple):
    """One sentence saying what a depositary share represents."""
    ratio: float          # shares per depositary share
    share_class: str      # the class letter of the deposited share, "" when none
    preferred: bool       # the deposited share is a preferred share


_UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
          "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_PARTS = {"half": 2, "third": 3, "quarter": 4, "fourth": 4, "fifth": 5, "sixth": 6, "eighth": 8,
          "tenth": 10, "twentieth": 20, "hundredth": 100}

_WORD = "|".join([*_TENS, *_UNITS])
#: "one-half of one", "one-tenth of a" · "0.5", "20" · "twenty-five", "ten", "one hundred"
_NUM = (r"(?P<frac>one[\s-](?:%s))\s+of\s+(?:one|a)\b"
        r"|(?P<digits>\d+(?:\.\d+)?)(?![\d.]*\s*%%)"
        r"|(?P<words>(?:%s)(?:[\s-](?:%s))?(?:\s+hundred)?)\b") % ("|".join(_PARTS), _WORD, "|".join(_UNITS))

#: the depositary share or receipt, American or global
_SUBJECT = (r"(?:(?:American|Global)\s+Depositary\s+(?:Shares?|Receipts?)|\b(?:ADS|ADR|GDS|GDR)s?\b)")
#: nothing between the receipt and its own verb may start another statement
_GAP = r"(?:(?!\beach\b|represent)[^.;]){0,140}?"
_VERB = r"(?:represent(?:s|ing)?|(?:is\s+)?represented\s+by)\s+(?:the\s+right\s+to\s+receive\s+)?"
#: what it stands for: the words up to "share(s)" or "stock", inside one clause
_DEPOSITED = r"(?:\s*\(\d+\))?(?P<what>[^.;,()]{0,70}?\b(?:shares?|stock)\b(?:\s+of\s+(?:\w+\s+){0,3}?(?:stock|shares?)\b)?)"

_STATEMENT = re.compile(
    r"(?:%(subj)s%(gap)s\beach\b(?:\s+of\s+which)?\s+%(verb)s"       # "ADSs, each representing …"
    r"|\b(?:each|one|every)\s+%(subj)s\s+%(verb)s)"                  # "each ADS represents …"
    r"(?:%(num)s)%(what)s" % {"subj": _SUBJECT, "gap": _GAP, "verb": _VERB, "num": _NUM, "what": _DEPOSITED},
    re.I)

#: the same turned round: "ADSs, each three representing one …", "ADSs, four of
#: which represent one …", "two ADSs represent one …"
_SEVERAL = r"(?<![\d,.])(?P<%%s>\d{1,3}|(?:%s)(?:[\s-](?:%s))?)(?:\s*\(\d+\))?" % (_WORD, "|".join(_UNITS))
_TURNED_ROUND = re.compile(
    r"(?:%(subj)s%(gap)s(?:\b(?:each|every)\s+%(a)s(?:\s+of\s+which)?|%(b)s\s+of\s+which)"
    r"|%(c)s\s+%(subj)s)\s+%(verb)s(?:one|1)\b%(what)s"
    % {"subj": _SUBJECT, "gap": _GAP, "verb": _VERB, "what": _DEPOSITED,
       "a": _SEVERAL % "a", "b": _SEVERAL % "b", "c": _SEVERAL % "c"},
    re.I)
#: what stands before the former ratio, where a text tells of a change, or behind it
_CHANGED_FROM = re.compile(r"\bfrom\s+(?:a\s+)?(?:ratio\s+of\s+)?$", re.I)
_UNTIL_THEN = re.compile(r"\s*(?:before|prior\s+to|until)\b", re.I)

#: a deposited security that is no share of the issuer's capital count
_NOT_A_SHARE = re.compile(r"certificat|\bunits?\b|depositar|\bnotes?\b|warrant|\bbonds?\b|debenture", re.I)
_TAG = re.compile(r"<[^>]+>")
#: the hidden XBRL header: facts, not the page — and it sits wherever the
#: filer's software put it (after the cover in América Móvil's 20-F)
_IX_HEADER = re.compile(r"<ix:header>.*?</ix:header>", re.S)

#: how much of a 20-F's text is its cover page — the registered securities and
#: their footnotes end well before the table of contents
COVER_CHARS = 12_000


def _number(m: re.Match) -> float | None:
    if m.group("frac"):
        return 1.0 / _PARTS[re.split(r"[\s-]", m.group("frac").lower())[-1]]
    return _count(m.group("digits") or m.group("words"))


def _count(said: str) -> float | None:
    """A number in digits or in words: "20", "twenty-five", "one hundred"."""
    if said[0].isdigit():
        return float(said)
    total = 0
    for w in re.split(r"[\s-]+", said.lower()):
        if w == "hundred":
            total = (total or 1) * 100
        else:
            total += _TENS.get(w) or _UNITS.get(w) or 0
    return float(total) if total else None


def _share_class(what: str) -> str:
    """The class letter the deposited share names: "Class A ordinary share",
    "Series B shares", América Móvil's "B Shares"."""
    m = (re.search(r"\b(?:class|series)\s+[\"“”']?([A-Z])\b", what, re.I)
         or re.search(r"\b([A-Z])\s+[Ss]hares?\b", what))
    return m.group(1).upper() if m else ""


def plain_text(text: str) -> str:
    """A filing's text without markup, entities and runs of white space."""
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or "")).replace("\xa0", " "))


def statements(plain: str) -> list[AdsStatement]:
    """Every sentence of a marked-down text (`plain_text`) that says how many
    shares one depositary share represents, in the order of the text; without the
    former ratio, where it tells of a change. Pure."""
    plain = plain or ""
    found = [(m, _number(m)) for m in _STATEMENT.finditer(plain)]
    for m in _TURNED_ROUND.finditer(plain):
        several = _count(m.group("a") or m.group("b") or m.group("c"))
        found.append((m, 1 / several if several and several > 1 else None))
    return [AdsStatement(ratio, _share_class(m.group("what")), bool(re.search(r"prefer", m.group("what"), re.I)))
            for m, ratio in sorted(found, key=lambda f: f[0].start())
            if ratio and not _NOT_A_SHARE.search(m.group("what"))
            and not _CHANGED_FROM.search(plain[:m.start()][-40:]) and not _UNTIL_THEN.match(plain, m.end())]


def the_ratio(found: list[AdsStatement]) -> AdsStatement | None:
    """The one ratio of the common share a text states: none when it states
    none, only a preferred programme's, or two that differ."""
    common = [s for s in found if not s.preferred]
    if not common or len({s.ratio for s in common}) > 1:
        return None
    return common[0]


def f6_ratio(text: str) -> AdsStatement | None:
    """What one depositary share represents, from an F-6 filing's text: its
    FIRST statement about the common share — the fee table on the facing page.
    The exhibits behind it may carry the agreement being replaced: Embraer's
    F-6 of 2026-10-30 registers one share per ADS and attaches the old form of
    receipt, which says four."""
    common = [s for s in statements(plain_text(text)) if not s.preferred]
    return common[0] if common else None


def cover_ratio(report_html: str) -> AdsStatement | None:
    """What one depositary share represents, from a 20-F: its cover page, else
    the report's body when every statement there agrees."""
    start = report_html.find("<body")
    body = _IX_HEADER.sub(" ", report_html[max(start, 0):])
    # the cover is a few thousand characters of text inside far more markup
    head = plain_text(body[:COVER_CHARS * 60])[:COVER_CHARS]
    if on_cover := statements(head):
        return the_ratio(on_cover)
    return the_ratio(statements(plain_text(body)))
