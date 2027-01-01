"""What the parties of a joint statement hold together: of a Schedule 13D the
group's figure (findings item 376), of a 13G the line its one holding states
(findings item 385).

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
   is of the class, or the rows' sum to the share;
2. **else the largest row.** One party often stands over the others — a parent,
   the person who controls the vehicles —, and what one party holds is the
   least the group does.

Never a sum. Biglari's three parties report the same shares three times
(147 %), Lexicon's make 90 % for the 51.1 % they state; and the counts under
"sole power" are no better, though no two should hold them of one share: each
company of a chain reports them (BrightSpring: 437 %).

**What they own of it** is less where they vote shares of others
(`Together.owned`, findings item 394): 52.3 % of AB InBev are voted by its nine
parties, and 39.0 % are theirs to sell. The rest is Altria's and Bevco's, bound
by a voting agreement, and each of them files a statement of its own.

**Who signs beside the filer** is worth a group where the statement says more
than its filer's line (`says_more`, `says_more_on_covers`, findings item 394): a
person who holds shares, a larger line, a larger total. Else the others are the
filer's own companies.

**A joint 13G** is one holding, of the party that files it, and stated that
party's own line. A fund family files through any of its companies, though:
ICONIQ Strategic Partners III signs with 23 others, and its 0.7 % of Procore
stood there for the family's 9.4 %; Manulife Financial reports nothing beside
its adviser's 6.17 % of First Watch, which read as a sale. The holding states
the report's figure, found in the same order (`line_of`, `line_on_covers`): one
party's line and not the largest of each figure, since percentage, count and
power rows are one statement. Another party's only where it is the larger by
both (`_larger`): where percentage and count name different lines, one of them
is a slip of the pen or of the reader (Neuberger Berman on First Watch: 5.1 %
for 2,258,069 shares beside 3.7 % for 2,258,285), and a ceiling, "Less than 5%",
is no figure to be larger by. The two disagreed in one of 5,007 structured joint
13Gs and in eight of 5,792 typed ones. And where the filer is out and nobody it
signed with has over 5 %, its own line stands (`_has_left`)."""
from __future__ import annotations

import re
from typing import NamedTuple

from app.scraper import sec_13dg_text, sec_13dg_xml


class Together(NamedTuple):
    percent: float
    shares: int | None
    #: the statement says the total itself (False: the largest party's row)
    stated: bool
    #: how many of these the parties can dispose of: all, but in a bloc that votes others' too
    owned: int | None = None


_COUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{5,})(?![\d,]*\d)")
_PERCENT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)
_PARTIES = re.compile(r"\b(?:reporting|filing)\s+persons?\b|\bgroup\b", re.IGNORECASE)
_IN_ALL = re.compile(r"\bcollectively\b|\bin\s+the\s+aggregate\b|\ban?\s+aggregate\b|\baggregate\s+shares\b|\btogether\b|\bas\s+a\s+group\b|\bthe\s+group\b"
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
#: … or a total of an earlier day than the cover's: Millennium's 13Gs give the
#: aggregate that made it file ("As of the close of business on March 10, 2021 …
#: 1,783,143 shares … or 5.0%") and go on to what is held by now, 1.6 %
_OVERTAKEN = re.compile(r"\b(?:thereafter|however|subsequently),?\s+as\s+of\s+the\s+close\s+of\s+business\b", re.IGNORECASE)
_RELATES_TO = re.compile(r"\b(?:securities|shares)\b[^.]{0,60}?\bto\s+which\s+this\s+(?:schedule|statement)[^.]{0,20}?\s+relates?\s+is\b",
                         re.IGNORECASE)
#: a count this much above another is another count, not its rounding
_MORE = 1.0005
#: how far off a percentage of one decimal is
_ROUNDING = 0.06
#: how far a sentence is followed from its number, back and on
_BEFORE, _AFTER = 420, 330
#: … and how far on what is held "thereafter" may stand
_LATER = 1_000


def together(parties: list[dict], text: str | None) -> Together | None:
    """The group's part of the class. ``parties``: [{"percent", "aggregate"}],
    a cover's rows 13 and 11 per reporting person, with its power rows;
    ``text``: the statement. 0 % when every party reports nothing; None when
    none states a percentage."""
    counted = [p for p in parties if p.get("percent") is not None]
    if not counted:
        return None
    speaks = max(counted, key=lambda p: (p["percent"], p.get("aggregate") or 0))
    stated = _stated_total([(p["percent"], p.get("aggregate")) for p in counted], text or "")
    if stated and stated.percent >= speaks["percent"]:
        return stated
    return Together(speaks["percent"], speaks.get("aggregate"), False, _owned(parties, speaks))


#: From this part of the bloc on it is all the parties': what is missing is a
#: smaller block two of them share, which the rows do not tell apart.
_ALL_OF_IT = 0.95


def _owned(parties: list[dict], speaks: dict) -> int | None:
    """How many of the shares ``speaks`` reports, the party whose row is the
    group's, its parties can dispose of.

    All of them, unless it votes more than it can sell
    (`sec_13dg_xml._votes_others_shares`). Then the excess is another party's
    or an outsider's. Nelson Peltz votes 30,946,510 shares of Wendy's and can
    sell 9,959,519; Peter W. May's and the Trian funds' are the rest, all of
    them parties. AB InBev's nine are told apart from Altria and Bevco by the
    same sum: what each party can dispose of alone, and the largest block they
    share, 259,000 + 769,317,631 of 1,031,561,286."""
    bloc = speaks.get("aggregate")
    if not bloc or not sec_13dg_xml._votes_others_shares(speaks):
        return bloc
    theirs = (sum(p.get("sole_dispositive") or 0 for p in parties)
              + max(p.get("shared_dispositive") or 0 for p in parties))
    return theirs if 0 < theirs < _ALL_OF_IT * bloc else bloc


def together_on_covers(text: str) -> Together | None:
    """`together` for a schedule from before December 2024, its parties read
    off their cover pages. None for one with fewer than two."""
    plain = sec_13dg_text._plain_text(text)
    pages = sec_13dg_text._cover_pages(plain)
    if len(pages) < 2:
        return None
    return together([{**sec_13dg_text._parse_power_rows(page), "percent": sec_13dg_text._parse_percent_from_text(page),
                      "aggregate": sec_13dg_text._parse_aggregate_from_text(page)} for page in pages], text)


def line_of(xml: dict, person: dict | None) -> dict | None:
    """The block of a structured statement its one holding states. ``person``,
    the block of who files it, but for a joint 13G whose report says more: the
    party with the largest line, or a block with the total the statement states,
    which nobody's power rows stand behind."""
    persons = xml.get("persons") or []
    if not person or sec_13dg_text._co_filers_form_a_bloc(xml.get("schedule") or "13D", len(persons)):
        return person
    return _line(persons, person, xml.get("raw_text"))


def line_on_covers(text: str, cover: str, form_type: str | None) -> dict:
    """`line_of` for a schedule typed before December 2024. ``cover`` is the
    filer's own page (`sec_13dg_text._cover_page_for`), which is the whole
    document where there is one page or none that can be told to be the filer's:
    then nobody knows whose the other lines are, and it is read as ever.
    {"percent", "aggregate", "ceiling", "page"}, the page those stand on: "" for
    a total the statement states."""
    own, blocks = _typed_blocks(text, cover)
    if sec_13dg_text._co_filers_form_a_bloc(form_type, len(blocks)):
        return own
    return _line(blocks, own, text)


def says_more(xml: dict, person: dict | None) -> bool:
    """Whether a structured joint 13D tells of more than ``person``, the block of
    who files it: of another human being who holds shares, of a party whose line
    is larger, or of a larger total (findings item 394).

    Cascade Investment files for 1.4 % of Canadian National Railway, and William H.
    Gates III, who signs with it, holds 9.3 % with these. Where none of the
    three is there the others are companies of the filer's (29 sign with General
    Atlantic for XP), and its own line says all there is."""
    return person is not None and _says_more(xml.get("persons") or [], person, xml.get("raw_text"))


def says_more_on_covers(text: str, cover: str) -> bool | None:
    """`says_more` for a schedule typed before December 2024, ``cover`` being the
    filer's own page. None where no page can be told to be the filer's."""
    own, blocks = _typed_blocks(text, cover)
    return _says_more(blocks, own, text) if blocks else None


def _says_more(blocks: list[dict], own: dict, text: str | None) -> bool:
    others = [b for b in blocks if b is not own and (b.get("percent") or b.get("aggregate"))]
    if any(sec_13dg_text._individual_by_code(b.get("type_code")) or _larger(b, own) for b in others):
        return True
    all_of_them = together(blocks, text)
    return bool(all_of_them and all_of_them.stated)         # a stated total is more than any row


def _typed_blocks(text: str, cover: str) -> tuple[dict, list[dict]]:
    """The filer's block and every party's, the filer's among them, off the pages
    of a typed statement; [] where none of these can be told to be the filer's."""
    own = _block(cover)
    pages = sec_13dg_text._cover_pages(sec_13dg_text._plain_text(text))
    return own, [own if page == cover else _block(page) for page in pages] if cover in pages else []


def _block(page: str) -> dict:
    return {"percent": sec_13dg_text._parse_percent_from_text(page),
            "aggregate": sec_13dg_text._parse_aggregate_from_text(page),
            "type_code": sec_13dg_text._reporter_type_code(page),
            "ceiling": sec_13dg_text.percent_is_upper_bound(page), "page": page}


def _line(blocks: list[dict], own: dict, text: str | None) -> dict:
    best = max((b for b in blocks if not b.get("ceiling") and _larger(b, own)),
               key=lambda b: (b["percent"], b.get("aggregate") or 0), default=own)
    rows = [(b["percent"], b.get("aggregate")) for b in blocks if b.get("percent") is not None]
    stated = _stated_total(rows, text or "")
    if stated and stated.percent >= (best.get("percent") or 0):
        best = {"name": own.get("name"), "percent": stated.percent, "aggregate": stated.shares, "page": ""}
    return own if _has_left(own, best.get("percent")) else best


def _has_left(own: dict, percent: float | None) -> bool:
    """Whether a joint 13G is its filer's exit: none for itself, and no more than
    5 % in the whole report. What the others keep is no last report of the one
    that files: Cruden Financial Services held 38.6 % of News Corp until September
    2025, and the 0.5 % in that amendment is K. Rupert Murdoch's. A parent that
    answers "None, except through its subsidiaries" has not left by it, its type
    is HC alone (Manulife Financial, 4.21 % of Veeco); an adviser's box that
    lists HC too is one with shares of its own (Citadel Advisors)."""
    codes = sec_13dg_text.type_codes(own.get("type_code"))
    return (own.get("percent") == 0 and (percent or 0) <= sec_13dg_text.LAST_REPORT_CEILING
            and not ("HC" in codes and "IA" not in codes))


def _larger(line: dict, own: dict) -> bool:
    """Whether a party's line is the larger one: neither its percentage nor its
    count the smaller, one of them larger. A figure that was not read decides
    nothing, and any position is more than a percentage that is missing."""
    percent, count = line.get("percent"), line.get("aggregate")
    if percent is None:
        return False
    if own.get("percent") is None:
        return percent > 0 and not (count is not None and own.get("aggregate") is not None and count <= own["aggregate"])
    if percent < own["percent"]:
        return False
    if count is None or own.get("aggregate") is None:
        return percent > own["percent"]
    return count > _MORE * own["aggregate"]


def _stated_total(rows: list[tuple], text: str) -> Together | None:
    counts = [n or 0 for _, n in rows]
    of_class = max(((p, n / p * 100) for p, n in rows if p and n), default=(0, 0))[1]
    if not of_class or len(set(counts)) < 2:
        return None                       # nothing to divide by, or every party reports the same block
    plain = sec_13dg_text._plain_text(text)
    best, all_blocks, beside_all = None, sum(set(counts)), None
    for m in _COUNT.finditer(plain):
        count = int(m.group(1).replace(",", ""))
        if not max(counts) * _MORE < count <= sum(counts) * _MORE or (best and count <= best.shares):
            continue
        end = plain.find(". ", m.end())
        end = min(end if end > 0 else len(plain), m.end() + _AFTER)
        sentence = plain[max(plain.rfind(". ", 0, m.start()) + 1, m.start() - _BEFORE):end]
        if not (_RELATES_TO.search(sentence) or (
                _PARTIES.search(sentence) and _IN_ALL.search(sentence) and not _ANOTHER_FIGURE.search(sentence)
                and not _OVERTAKEN.search(plain[m.end():m.end() + _LATER]))):
            continue
        beside, expected = [float(p.group(1)) for p in _PERCENT.finditer(plain[m.end():end])], count / of_class * 100
        percent = next((p for p in beside if abs(p - expected) <= max(0.15, 0.012 * expected)), None)
        if percent is not None:
            best = Together(percent, count, True, count)
        elif count == all_blocks:
            beside_all = (beside_all or []) + beside
    if beside_all is not None and not (best and best.shares >= all_blocks):
        percent = _of_all_blocks(rows, all_blocks, beside_all)
        best = best if percent is None else Together(percent, all_blocks, True, all_blocks)
    return best


def _of_all_blocks(rows: list[tuple], count: int, beside: list[float]) -> float | None:
    """The percentage of a stated total that is the parties' blocks added up, to
    the share: then it is theirs, whatever percentage stands ``beside`` it.

    One of these counts where each row is of the issued shares and the party's
    own still to come: the two Bain Capital companies hold 30.5 and 19.0 % of
    Canada Goose, and 40.2 together. Else the rows say it, if they are of one
    total: Ferrari's holders state 21.3 and 10.7 %, and type 30.2 for both."""
    held = [(p, n) for p, n in rows if p and n]
    percent, largest = max(held)
    of_class, off = largest / percent * 100, _ROUNDING / percent
    of_one_total, of_their_own = count / of_class * 100, count / (of_class - largest + count) * 100
    for expected in (of_one_total, of_their_own):
        said = next((p for p in beside if abs(p - expected) <= _ROUNDING + expected * off), None)
        if said is not None:
            return said
    agree = all(abs(n / p * 100 / of_class - 1) <= _ROUNDING / p + off for p, n in held)
    return round(of_one_total, 2) if agree else None
