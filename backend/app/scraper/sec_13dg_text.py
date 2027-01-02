"""
SEC EDGAR — reading a 13D/G statement's cover page and text.

Percent of class, the voting and dispositive rows, CUSIP, issuer and class
title, the reporting persons, the group box, the event date and the
final-report words; and the arithmetic that turns the rows into a stake.

Source, rate limits and licence: see `sec_edgar`.
"""

import re
from collections import Counter
from datetime import datetime
import html as html_lib
import unicodedata
import logging

import httpx
from app.scraper.mapper import (_form_plain, fold_apostrophes, join_dotted_letters, name_words, normalize_entity_name,
                                states_legal_form, strip_partnership_form)
from app import co_filers
from app.stake_figures import pct_of
from app.scraper import sec_client, sec_lookup, security_kind
from app.scraper.names import without_footnote_marks, without_shorthand, without_titles

log = logging.getLogger(__name__)


# ── Investor info from EDGAR submissions + filing document ────────────────────

#: A percentage as a cover writes it: "7.46", "5", "100" — or ".76", a figure
#: under one with no digit before the point. It never begins inside another
#: number: the pattern used to take one or two digits wherever it found them,
#: so Investor AB's ".0076%" of Edison Schools (0000921530-02-000025) was read
#: from its third digit on, as 76 % (findings item 266). A row of dots leading
#: to the figure ("......5.8%") is no part of it.
_PERCENT_NUMBER = r'((?<!\d)(?<!\d\.)\d{1,3}(?:\.\d+)?|(?<!\d)\.\d+)'

#: How old filings write zero in a power row: "0", "-0-", "—0—", "NONE".
_ZERO_WORDS = r'(?:none|nil|-\s*0\s*-|[—–]\s*0\s*[—–])'

#: The caption of the cover's percentage row (11 on a 13G, 13 on a 13D), with
#: the row it refers to where the cover names it: "… BY AMOUNT IN ROW (9)",
#: "… by the amount in Row 11".
_PERCENT_ROW_CAPTION = re.compile(
    r'percent\s+of\s+class\s+represented'
    r'(?:\s+by(?:\s+the)?\s+amount\s+in\s+row\s*\(?\s*\d+\s*\)?)?', re.IGNORECASE)

#: Where the percentage row's cell ends: the caption of the row after it.
_AFTER_PERCENT_ROW = re.compile(r'type\s+of\s+reporting\s+person', re.IGNORECASE)

#: How far a cell is read when no next row follows it (a cover cut short).
_PERCENT_CELL = 300

#: What may stand between the caption and its value: a colon, a rule of
#: dashes or dots, "(See Instructions)", "(see Item 4)". The last dot of a
#: row of dots stays: "..15%" is .15 % (UBS, findings item 266).
_CELL_LEAD = re.compile(r'(?:[\s:;_=|*]|\((?:see|as\s)[^)]{0,60}\)|-{2,}|-(?=\s)|\.(?=[\s.]))*', re.IGNORECASE)

#: A number that is a percentage because a "%" follows it — after a footnote
#: mark in brackets or stars at most ("5.8%", "12.3 (1) %", "7.5*%").
_PERCENT_SIGNED = re.compile(_PERCENT_NUMBER + r'\s*(?:\(\s*\w{1,2}\s*\)|\*{1,3})?\s*(?:%|per\s?cent\b)', re.IGNORECASE)

#: The cell's own value, where it opens the cell: a zero word; a number with
#: its "%"; or a number with no sign at all — a decimal or a zero, never a
#: whole number, which is the next row's number on an empty cell ("… ROW (9)
#: 12 TYPE OF …") or this row's own ("… 11 5 %"). So "4.9 3 %" is 4.9 with a
#: footnote mark, and "37 3 %" stays what it was read as: 3.
_CELL_ZERO = re.compile(r'(?:' + _ZERO_WORDS + r'|zero\b)', re.IGNORECASE)
_CELL_BARE = re.compile(r'((?<!\d)\d{1,3}\.\d+|(?<!\d)\.\d+|0)(?![\d,.])')

#: A decimal typed apart, opening the cell: "4. 95 %" is 4.95 (Mirae on Baidu,
#: 0001171520-09-000115, whose counts read "1, 258 , 920") — it was read from
#: its decimals on, as a stake of 95 % (findings item 290). Never behind the
#: percentage row's own number, 11 on a 13G and 13 on a 13D: "11. 5 %" is row
#: 11 stating 5 %.
_CELL_APART = re.compile(r'(?<!\d)(?!1[13]\s?\.)(\d{1,2})\s?\.\s(\d{1,2})\s?%')

#: The words that make a percentage a ceiling, directly before its number:
#: "Less than 5%", "less than 0.1% (see Item 4)". Only what stands right before
#: the figure — "(see below) 6.1%" is no bound.
_BOUND_BEFORE = re.compile(r'(?:less\s+than|fewer\s+than|not\s+more\s+than|no\s+more\s+than|<)\s*$', re.IGNORECASE)

_PERCENT_PATTERNS = [
    # Item 13 label followed by the value (some filings use "Item 13" as the header)
    r'item\s*13\.?\s*percent\s+of\s+class[^\n]*?\n[^\n]*?' + _PERCENT_NUMBER + r'\s*%',
]


#: Cover-page rows 5–8 (13G) / 7–10 (13D). Row labels are stable across both.
_POWER_ROWS = {
    "sole_voting":       r'sole\s+voting\s+power',
    "shared_voting":     r'shared\s+voting\s+power',
    "sole_dispositive":  r'sole\s+dispositive\s+power',
    "shared_dispositive": r'shared\s+dispositive\s+power',
}


#: A share count as a cover writes it: digits grouped by commas — typed apart
#: on some ("1, 258 , 920", Mirae on Baidu, 0001171520-09-000115) — or plain.
_COUNT = r'\d{1,3}(?:\s?,\s?\d{3})+(?!\d)|[\d,]+'

#: The words of the cover's side caption, "NUMBER OF SHARES BENEFICIALLY OWNED
#: BY EACH REPORTING PERSON WITH", which a table set in plain text breaks over
#: the power rows: "SOLE DISPOSITIVE POWER 7 REPORTING 1,010,800 PERSON".
_SIDE_CAPTION = r'(?:number\s+of|shares|beneficially|owned\s+by|each|reporting|person|with)\b:?'

#: After a row's own NUMBER: the side caption's words, then the cell's value
#: if it has one.
_AFTER_ROW_NUMBER = re.compile(
    r'\.?\s*(?P<side>(?:' + _SIDE_CAPTION + r'\s*)*)(?P<val>' + _ZERO_WORDS + r'|' + _COUNT + r')?', re.IGNORECASE)

#: The numbers a cover gives its power rows (5–8 on a 13G, 7–10 on a 13D) and
#: the rows around them.
_ROW_NUMBERS = range(5, 15)

#: A number that is a percentage, not a count: "Less than 5%", "7.25%
#: Convertible Notes which are convertible into …".
_IS_A_PERCENT = re.compile(r'(?:\.\d+)?\s?%')

#: A cell that refers elsewhere or states a bound instead of a count: "See
#: Item 4", "Less than 1% (See Item 5)".
_NOT_A_COUNT = re.compile(r'\bitem\b|\bless\s+than\b', re.IGNORECASE)


def _count(val: str) -> int | None:
    try:
        return int(re.sub(r'[\s,]', '', val))
    except ValueError:
        return None


def _parse_power_rows(text: str) -> dict:
    """Share counts from the cover page's four power rows.

    These are what make a 13D honest. "Beneficial ownership" is about power,
    not property: a member of a voting group reports the WHOLE group's shares
    in row 11, so summing row 13 percentages across a group counts the same
    shares once per member. AB InBev summed to 109.9% that way — Altria and the
    Stichting each reporting the same billion shares.

    Sole dispositive power is what the filer can actually sell: its own stake.
    Altria's cover reads sole-voting 0, shared-voting 1,020,598,157, and
    sole-dispositive 159,121,937 — the last is Altria's real 8.1%, and the
    first is the Voting Agreement bloc it votes within.

    Missing rows are absent from the result rather than zero: "the filing did
    not say" and "the filing said none" must not be confused, since a zero
    would otherwise read as a genuine 0% stake.
    """
    plain = _plain_text(text)
    out: dict = {}
    deferred: dict = {}
    for key, label in _POWER_ROWS.items():
        m = re.search(label + r'(?P<gap>[^0-9]{0,60}?)(?P<val>' + _ZERO_WORDS + r'|' + _COUNT + r')',
                      plain, re.IGNORECASE)
        if not m:
            continue
        gap, val, end = m.group("gap"), m.group("val"), m.end()
        if re.search(r'\brow\b', gap, re.IGNORECASE):
            # "See Row 6 above." — the value lives in another row; copy it
            # once every row has been read.
            deferred[key] = int(val) if val.isdigit() else None
            continue
        if _NOT_A_COUNT.search(gap):
            # "See Item 4" is no count of 4 (Chevron on ARKHAN Corp, stored
            # as 4 shares), nor "Less than 5%" one of 5 (findings item 288).
            continue
        if _is_a_row_number(val, plain, end):
            # An empty cell: the digits are the NEXT row's number ("SOLE VOTING
            # POWER 6 SHARED VOTING POWER …"). Berkshire's Activision 13G read
            # as 8 shares this way. Absent, not a count. Rows are numbered 5–13,
            # so a "0" before the next label is a real zero.
            continue
        after = _AFTER_ROW_NUMBER.match(plain, end) if _may_be_a_row_number(val) else None
        if after and (after.group("side") or after.group("val")):
            # The row's OWN number, set before its cell: "SOLE DISPOSITIVE POWER
            # 7 REPORTING 1,010,800 PERSON", "SHARED DISPOSITIVE POWER WITH: 8
            # -0-". Microsoft's 13Gs of 2001–02 were stored with 15 shares, rows
            # 7 + 8 (findings item 288). The value is what follows the number —
            # absent when nothing does.
            val, end = after.group("val"), after.end()
            if val is None or _is_a_row_number(val, plain, end):
                continue
        if _IS_A_PERCENT.match(plain, end):
            continue
        if re.fullmatch(_ZERO_WORDS, val, re.IGNORECASE):
            out[key] = 0
            continue
        if (n := _count(val)) is not None:
            out[key] = n
    for key, row_no in deferred.items():
        ref = _row_key(plain, row_no) if row_no else None
        if ref in out:
            out[key] = out[ref]
    return out


#: What follows a row NUMBER on the cover — used to tell "6" the next row's
#: number from "6" a share count. Row 9/10 labels vary, so the list is the
#: words that open rows 5–13 on both schedules.
_NEXT_ROW_LABEL = re.compile(
    # … behind the rule a plain-text table draws under an empty cell ("WITH 8
    # ------ AGGREGATE AMOUNT …")
    r'\.?[\s\-_=]*\(?\s*(?:sole|shared|aggregate|check|percent|type)\b', re.IGNORECASE)


def _may_be_a_row_number(val: str) -> bool:
    return bool(re.fullmatch(r'\d{1,2}', val)) and int(val) in _ROW_NUMBERS


def _is_a_row_number(val: str, plain: str, end: int) -> bool:
    """The digits are the NEXT row's number: its label follows them."""
    return _may_be_a_row_number(val) and bool(_NEXT_ROW_LABEL.match(plain, end))


def _row_key(plain: str, row_no: int) -> str | None:
    """Which power row a cover's row number denotes ("6" → shared_voting on a
    13G, sole_dispositive on a 13D — the two schedules number rows differently,
    so read the label that follows the number rather than assume)."""
    m = re.search(rf'(?:^|[\s(]){row_no}\)?\.?\s*\(?\s*((?:sole|shared)\s+(?:voting|dispositive))\s+power',
                  plain, re.IGNORECASE)
    if not m:
        return None
    return m.group(1).lower().replace(" ", "_")


def _shares_outstanding(text: str) -> int | None:
    """The denominator, from the filing's own footnote ("based on a total of
    N shares issued and outstanding"). Filings state it so the percentages can
    be checked; we use it to turn a share count into a percentage."""
    plain = _plain_text(text)
    m = re.search(r'based\s+(?:up)?on\s+a?\s*total\s+of\s+([\d,]{7,})', plain, re.IGNORECASE)
    if not m:
        m = re.search(r'([\d,]{9,})\s+(?:voting\s+)?shares?\s+issued\s+and\s+outstanding',
                      plain, re.IGNORECASE)
    if not m:
        return None
    try:
        n = int(m.group(1).replace(",", ""))
        return n if n > 0 else None
    except ValueError:
        return None


_STATED_TOTAL_RE = re.compile(
    r"([\d,]{7,})\s+(?:[A-Za-z][\w.'’-]*\s+){0,5}?shares?\s+(?:issued\s+and\s+)?outstanding", re.IGNORECASE)


def _stated_totals(text: str | None) -> tuple[int, ...]:
    """Every "N … shares outstanding" a statement writes — wider than
    `_shares_outstanding`, which names THE denominator and must not guess:
    "284,765,936 Class A common shares outstanding" is not its wording. Only
    for checking a count against the statement's own percentage
    (`sec_13dg_xml._shares_held`), where a number that is no total agrees with
    nothing and does no harm."""
    found = []
    for m in _STATED_TOTAL_RE.finditer(_plain_text(text or "")):
        try:
            n = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if n > 0 and n not in found:
            found.append(n)
    one = _shares_outstanding(text or "")
    if one and one not in found:
        found.append(one)
    return tuple(found)


#: A percent "of the class" that counts shares the filer may still acquire —
#: units to exchange, a convertible class, notes, warrants — in the count AND
#: in the total, for this filer alone (Rule 13d-3(d)(1)(i)). The statement
#: says so where it explains the percent.
_OWN_CONVERSION_RE = re.compile(
    r"assum\w+\s+(?:the\s+)?(?:full\s+)?(?:conversion|exchange|exercise|redemption)\b"
    r"|\bas\s+increased\s+by\b"
    r"|\boutstanding\b[^.]{0,200}?\b(?:plus|and|together\s+with)\b[^.]{0,120}?\bissuable\b"
    r"|\bissuable\b[^.]{0,160}?\bheld\s+(?:in\s+the\s+aggregate\s+)?by\s+the\s+reporting\s+persons?\b",
    re.IGNORECASE)


#: how far a filed percent may be from count / (stated total + count) and still be it
_OWN_CONVERSION_TOL = 0.1
#: … and how far it must be from count / stated total, the plain reading
_OWN_CONVERSION_GAP = 0.5


def assumes_own_conversion(text: str | None, count: int | None = None, percent: float | None = None) -> bool:
    """Whether a statement's percent assumes the conversion of the FILER'S OWN
    convertible holdings (findings item 169). NGP's 13G on Infinity Natural
    Resources: 9,631,441 shares "issuable in exchange for" its units, 38.7 %
    "calculated assuming 24,868,941 shares … outstanding based upon (i)
    15,237,500 shares … as increased by (ii) 9,631,441 shares … issuable".
    Such a total is the filer's alone: it is no class total to divide anybody
    else's count by, and a newer class total is not one to divide this count
    by (`sec_13dg._restate_against_newest_denominator`).

    Said in words — or shown by the arithmetic, where the statement only
    names the class total: Overbrook235's 13D on Dick's Sporting Goods,
    12,056,390 Class B shares, "15.39 %", "based on 66,398,273 shares of
    common stock issued and outstanding" — 18.2 % of that total, 15.37 % of
    that total plus its own shares (``count``, ``percent``: the aggregate and
    the percent of class the cover states)."""
    if not text:
        return False
    plain = _plain_text(text)
    if _OWN_CONVERSION_RE.search(plain):
        return True
    if not count or not percent:
        return False
    for raw in set(re.findall(r"\b\d{1,3}(?:,\d{3}){2,}\b", plain)):
        total = int(raw.replace(",", ""))
        if (total > count and abs(count / (total + count) * 100 - percent) <= _OWN_CONVERSION_TOL
                and abs(count / total * 100 - percent) > _OWN_CONVERSION_GAP):
            return True
    return False


#: Words for shares that do not exist yet — a count that holds them, or a
#: percent a blocker caps, is no count to divide by a class total. Broad on
#: purpose (findings item 248): a statement kept as filed is never wrong, one
#: divided again can be. "Exchange" alone is the Act's name and a stock
#: exchange's; only the act of exchanging counts.
_UNISSUED_RE = re.compile(
    r"\bissuable\b|\bwarrants?\b|\bconvertible\b|\bexchangeable\b|\bexercisable\b|\bpre-?\s?funded\b"
    r"|\bblock(?:er|ing)\b|\bownership\s+limitation\b"
    r"|\b(?:upon|after|assum\w+|giving\s+effect\s+to)\s+(?:the\s+|an?\s+|full\s+|such\s+)*"
    r"(?:conversion|exchange|exercise|redemption)\b"
    r"|\bin\s+exchange\s+for\b"
    r"|\b(?:may|can|could)\s+be\s+acquired\b|\bright\s+to\s+acquire\b"
    r"|\b(?:stock\s+)?options?\s+(?:to\s+(?:purchase|acquire|buy)|held|granted)\b",
    re.IGNORECASE)


def counts_unissued_shares(text: str | None) -> bool:
    """Whether a statement's explanation speaks of shares still to be issued
    — warrants, notes to convert, units to exchange, options, a blocker
    (findings item 248). Wider than `assumes_own_conversion`, which wants the
    statement to SAY its percent assumes the conversion; five statements said
    it five other ways:

    - Renesas on Wolfspeed: "(ii) 1,893,483 shares … currently issuable upon
      conversion of the Issuer's … Notes … held by Renesas" — 39.9 % of the
      class plus its own shares, read 36.4 % of a later class total;
    - Slate Path on Wolfspeed: "Includes 2,000,000 shares … issuable upon
      exercise of warrants … subject to a 9.99% beneficial ownership blocker"
      — 9.99 % is the cap, not count / total; it read 12.5 %;
    - Walmart on Symbotic: "after giving effect to the exchange of all
      61,350,823 OpCo Units held by the Reporting Person" — 39.9 % read 58.3 %;
    - Jane Street on Strive: "includes 1,555,555.57 shares that can be
      acquired from warrants";
    - Vivo on CAMP4: the count "without giving effect to the blocking
      provisions", the percent with them.

    Such a statement stays as filed and its total is nobody else's
    (`sec_13dg._restate_against_newest_denominator`). Words only: what the
    statement means by them is not decided here."""
    return bool(text and _UNISSUED_RE.search(_plain_text(text)))


def states_total_of(text: str | None, count: int | None, percent: float | None) -> bool:
    """Whether the statement itself writes the share total its percent is a
    percent OF: one of the totals it states makes ``count`` the ``percent``
    it filed. Then the total is the class's as the filer read it — not a
    number worked back from count and percent, which agrees with itself
    whatever the two mean (findings item 248)."""
    return stated_total_of(text, count, percent) is not None


def stated_total_of(text: str | None, count: int | None, percent: float | None) -> int | None:
    """That total (`states_total_of`), or None."""
    if not text or not count or not percent:
        return None
    return next((t for t in _stated_totals(text) if abs(count / t * 100 - percent) <= 0.1), None)


#: where a typed schedule's cover pages end and its items begin
_FIRST_ITEM = re.compile(
    r"\bItem\s*1\s*(?:\(\s*a\s*\)|[.:\-–—]|(?=\s(?:Security|Name)\b))"
    r"|\bItem\s*[2-7]\b[\s.:\-–—]*(?:Identity\s+and|Source\s+(?:and|or)|Purpose\s+of|Interest\s+in|Contracts,|Material\s+to)\b",
    re.IGNORECASE)
#: "See Item 4 herein" on a cover is no heading: behind it stand the other persons' pages
_NO_REFERENCE = r"(?<!\bsee )(?<!\bto )(?<!\bin )(?<!\band )(?<!\bunder )"
_ITEM_4_13G = re.compile(_NO_REFERENCE + r"\bItem\s*4\b(.*?)(?=" + _NO_REFERENCE + r"\bItem\s*5\b|$)",
                         re.IGNORECASE | re.DOTALL)
#: the heading of a 13D's Item 5
INTEREST_IN_SECURITIES = r"\bInterest\s+in\s+(?:the\s+)?Securities\s+of\s+(?:the\s+)?Issuer\b"
#: up to its paragraph (c), the trades of the last sixty days: "… 21.64 % (c) Not
#: applicable", not "Items 5(a), (b) and (c) are hereby amended"; an amendment of
#: this item alone ends with the signature, before its exhibits
_ITEM_5_13D = re.compile(INTEREST_IN_SECURITIES + r"(.*?)(?=(?<=[.;:”\"])\s*\(\s*c\s*\)|(?<=\s)\(\s*c\s*\)\s*(?-i:[A-Z])"
                         r"|\bItem\s*6\b|\bSIGNATURES?\b|$)", re.IGNORECASE | re.DOTALL)
#: the 13G's printed instruction under Item 4, whoever files it
_FORM_ON_RIGHTS = re.compile(r"\bsecurities\s+which\s+represent\s+a\s+right\s+to\s+acquire\s+an\s+underlying\s+security\b",
                             re.IGNORECASE)


def explained_on_paper(text: str, cover: str, form_type: str | None) -> str:
    """What a typed schedule says its filer's count and percent are made of,
    from the places a structured one says it in (`sec_13dg_xml._explanation`):
    the filer's own cover page with its notes, Item 4 of a 13G, Item 5(a) and
    (b) of a 13D (findings item 473). The cover page alone was read. Nathaniel
    Ru's on Sweetgreen refers to Item 4, which counts "2,555,843 shares …
    issuable pursuant to stock options" — while a schedule with one filer was
    read whole, so that State Street's on HP "spoke" of rights to acquire in
    the sentence the form itself prints there, and a 13D in its plans."""
    items = _FIRST_ITEM.search(cover)
    said = (_ITEM_5_13D if "13D" in (form_type or "").upper() else _ITEM_4_13G).findall(_plain_text(text))
    return _FORM_ON_RIGHTS.sub(" ", " ".join([cover[:items.start()] if items else cover, *said]))


def _own_stake_and_voting(text: str, reported_pct: float | None,
                          document: str | None = None,
                          in_group: bool = True) -> tuple:
    """Split a 13D/G cover into (own stake %, voting-bloc %).

    Returns the filer's OWN holding as the stake and the reported row-13
    figure as voting power whenever the two genuinely differ — i.e. when the
    filer is part of a group. For a lone filer sole-dispositive equals the
    aggregate and there is no bloc, so voting comes back None and nothing
    about the common case changes.

    `document` is the whole filing when `text` is one reporting person's cover
    page of a joint filing: the outstanding-shares footnote sits outside the
    cover pages. `in_group` is what the caller knows about co-filers — see
    `_co_filers_form_a_bloc`; the default keeps the conservative reading for
    callers that know nothing.
    """
    return _split_stake(_parse_power_rows(text), _shares_outstanding(document or text),
                        reported_pct, in_group=in_group)


def _co_filers_form_a_bloc(form_type: str | None, reporting_persons: int) -> bool:
    """Do this filing's co-filers make the filer a group member?

    Only a 13D with more than one reporting person. A 13G is passive by
    definition: several reporting persons on one are a fund family or a parent
    with its subsidiaries (Berkshire Hathaway + Buffett + National Indemnity on
    Activision, Sequoia's four funds on LinkedIn), each holding the shares it
    reports — not a governance bloc. Treating them as one nulled the stake of
    every such filer and showed the family's aggregate as a phantom "bloc".
    """
    short = sec_client._short_form(form_type) or ""
    if short.upper().startswith("13G"):
        return False
    # 0 = the count is unknown (a cover without the "Name of Reporting Person"
    # rows): keep the conservative reading, as the text path always did.
    return reporting_persons != 1


#: what makes co-filers a voting group rather than a joint filing (findings
#: item 103): an agreement among them over how the shares vote, named in the
#: statement (Items 4 and 6)
_PACT_WORDS = re.compile(r"voting\s+agreement|(?:stock|share)holders['’]?\s+agreement|voting\s+trust", re.I)
#: a cover's "member of a group" box: (a) affirms, (b) disclaims
_GROUP_BOX_XML = re.compile(r"<(?:memberOfGroup|memberGroup)>\s*([ab])\s*<", re.I)
_GROUP_BOX_TEXT = re.compile(r"member\s+of\s+a\s+group[^()]{0,200}\(a\)\s*(\S{1,3})\s*\(b\)\s*(\S{1,3})", re.I)
_BOX_TICKED = re.compile(r"x|☒|þ|ý|✓|☑", re.I)


def _group_boxes(text: str) -> list[str]:
    """Each reporting person's "member of a group" box: 'a' (a group), 'b' (not
    one), '-' (neither ticked) — from the XML schedule or the text covers."""
    boxes = [b.lower() for b in _GROUP_BOX_XML.findall(text or "")]
    if boxes:
        return boxes
    out = []
    for a, b in _GROUP_BOX_TEXT.findall(_plain_text(text or "")):
        out.append("a" if _BOX_TICKED.search(a) else ("b" if _BOX_TICKED.search(b) else "-"))
    return out


def _is_voting_pact(form_type: str | None, reporting_persons: int, text: str | None) -> bool:
    """Do this statement's co-filers form a voting pact — the only joint 13D the
    issuer side draws as a "Voting group" (findings item 103, the user's rule of
    2026-11-11)? A 13D with co-filers (`_co_filers_form_a_bloc`) whose text
    names an agreement over the votes — a voting agreement, a stockholders' or
    shareholders' agreement, a voting trust — and whose persons do not all
    disclaim a group (box (b)). Of the 44 joint 13Ds behind dev's 27 groups,
    two are: AB InBev's (BRC, the Stichting, … — the Voting Agreement) and the
    New York Times' (the Ochs-Sulzberger family trust). The rest are one
    controlling chain or one family filing together, as Rule 13d-1(k) allows —
    Berkshire with its insurers on DaVita, Icahn's entities, SoftBank's funds:
    a "Joint filing" whose figure is one holding. How each statement's row 13
    is split stays as it was (`_co_filers_form_a_bloc`): only the group node
    the writer draws changes."""
    if not _co_filers_form_a_bloc(form_type, reporting_persons) or not _PACT_WORDS.search(text or ""):
        return False
    boxes = _group_boxes(text or "")
    return not (boxes and all(b == "b" for b in boxes))


#: where a Schedule 13D amendment says which statements it continues: "This
#: Amendment No. 9 … amends and supplements the Schedule 13D filed … on
#: February 16, 1982 …, Amendment No. 6 … filed … on July 18, 2025" (Bio-Rad),
#: "… the Schedule 13D originally filed … on June 17, 2022, as amended by
#: Amendment No. 1 … filed on July 21, 2022" (Symbotic), "as amended and
#: restated on May 12, 2016, October 19, 2017, …" (Mechel)
_CONTINUES_START = re.compile(
    r"Amendment\s+No\.?\s*\d+[^.]{0,400}?Schedule\s+13D|Schedule\s+13D[^.]{0,120}?(?:originally\s+)?filed"
    r"|amends?[^.]{0,120}?Schedule\s+13D", re.IGNORECASE)
#: how far such a sentence runs: Mechel's Amendment No. 54 lists 53 days
_CONTINUES_SPAN = 4000
_DAY_IN_WORDS = re.compile(r"\b([A-Z][a-z]+)\.?\s+(\d{1,2}),\s+(\d{4})\b")


def _amends_a_13d(form_type: str | None) -> bool:
    return "13D" in (form_type or "").upper() and "/A" in (form_type or "").upper()


#: the number an amendment bears on its cover: "SCHEDULE 13D/A … (Amendment
#: No. 8)*"; behind the cover others are cited
_AMENDMENT_NO = re.compile(r"Amendment\s+(?:No\.?|Number|#)\s*(\d{1,3})(?!\d)", re.IGNORECASE)
_COVER_HEAD = 6000


def amendment_number(form_type: str | None, text: str | None) -> int | None:
    """Which amendment of its schedule a typed Schedule 13D/A is, by its cover
    (findings item 383); None where the cover gives no number, for an original
    schedule and for a 13G. A structured schedule has a field for it."""
    m = _AMENDMENT_NO.search(_plain_text(text or "")[:_COVER_HEAD]) if _amends_a_13d(form_type) else None
    return int(m.group(1)) if m else None


def continued_days(form_type: str | None, text: str | None) -> list[str]:
    """The filing days of the statements a Schedule 13D amendment says it
    continues — the original schedule and its earlier amendments, as its
    explanatory note or Item 1 lists them (findings item 335). ISO days,
    oldest first; [] for an original schedule, a 13G, or a note without days.

    Every day written in words after such a sentence begins is taken: the
    writer matches them against the day of a statement the graph holds on the
    same issuer, of a group that shares a party with this one
    (`sec_writer._group_of_roster`) — a date of another kind in the passage
    finds no such statement."""
    if not _amends_a_13d(form_type):
        return []
    plain = _plain_text(text or "")
    days: set[str] = set()
    for m in _CONTINUES_START.finditer(plain):
        for d in _DAY_IN_WORDS.finditer(plain[m.start(): m.start() + _CONTINUES_SPAN]):
            day = _event_date(f"{d.group(1)} {d.group(2)}, {d.group(3)}")
            if day:
                days.add(day)
    return sorted(days)


def _lone_party_to_a_pact(rows: dict) -> bool:
    """Does a filer alone hold shares of its own and vote more than it can
    dispose of at all? Then its aggregate and percentage are a voting
    agreement's (Altria on AB InBev: 159,121,937 its own, the vote shared over
    1,020,598,157), and its own rows are its holding. One test for the
    percentage (`_split_stake`) and the count (`sec_13dg_xml._shares_held`):
    they are one statement and must be read the same way."""
    sole_disp = rows.get("sole_dispositive")
    shared_vote = rows.get("shared_voting")
    if not sole_disp or not shared_vote or sole_disp >= shared_vote:
        return False
    return shared_vote > sole_disp + (rows.get("shared_dispositive") or 0)


def _votes_shares_of_others(rows: dict) -> bool:
    """Does a reporting person share the vote over more than it can sell alone?
    Only then may the percentage on its cover be a bloc's (`_split_stake`), and
    its count with it (`sec_13dg_xml._shares_held`)."""
    sole_disp, shared_vote = rows.get("sole_dispositive"), rows.get("shared_voting")
    return sole_disp is not None and bool(shared_vote) and sole_disp < shared_vote


def _split_stake(rows: dict, total: int | None, reported_pct: float | None,
                 in_group: bool = False) -> tuple:
    """The stake/voting split over already-extracted numbers.

    Separated from the text parsing so the XML path can reuse the judgement
    without going near a regex; `_own_stake_and_voting` above is now a thin
    wrapper that supplies the numbers from an HTML cover page.

    `in_group` is the fact the power rows alone cannot reveal. A lone
    institutional custodian (State Street over News Corp) reports sole
    dispositive 0 and everything "shared" — it holds for client accounts, not
    as a control bloc — and its aggregate IS its 4.7% beneficial stake. A
    genuine group member (BRC in the AB InBev Voting Agreement) has the same
    row shape but reports the WHOLE bloc's shares, which must NOT become its
    individual stake or members sum past 100%. Only co-filers tell them apart.
    """
    if not _votes_shares_of_others(rows):
        return reported_pct, None          # the percentage is its own

    sole_disp = rows.get("sole_dispositive")
    if not in_group:
        shared_disp = rows.get("shared_dispositive") or 0
        if not _lone_party_to_a_pact(rows):
            # A lone filer with all-shared power is a custodian, not a bloc:
            # its reported percent of class is its own stake, exactly like the
            # common case above. Without this, every all-shared custodian
            # (State Street, and many BlackRock/Vanguard filings) lost its
            # stake to a phantom bloc.
            return reported_pct, None
        # A lone filer that holds shares of its OWN and votes more than it can
        # dispose of at all is a party to a voting agreement, filing alone:
        # Altria's 2025 13D/A (the structured kind, one reporting person)
        # disposes of 159,121,937 AB InBev shares and shares the vote over
        # 1,020,598,157 with Bevco and the Stichting. Row 13's 51.9% is that
        # bloc, and as Altria's stake it made Altria AB InBev's majority
        # owner; its own shares are 8.1%. The excess vote is somebody else's
        # shares, so it is the voting power, never the stake. (No denominator:
        # pct_of states no stake; the bloc stands.)
        return pct_of(sole_disp + shared_disp, total), reported_pct

    if sole_disp == 0:
        # Everything this filer holds, it holds jointly — BRC S.à.r.l. can
        # dispose of nothing alone; its shares sit in the Stichting it co-owns
        # with EPS. There is no individual stake to state, and 0.0 would read
        # as "owns nothing" — the opposite of the truth. Unknown, plus the
        # bloc it votes in; `unknown_owners` in the ownership summary already
        # accounts for owners whose share we cannot put a number on.
        return None, reported_pct

    if not total:
        # The bloc is real but the denominator is unknown. Keeping the bloc
        # figure as the stake is exactly what produced the >100% sums, so
        # state only what is certain.
        return None, reported_pct
    return pct_of(sole_disp, total), reported_pct


#: Fidelity's cover, as FMR filed its 13Gs until the structured schedules of
#: 2025: no captions at all, the rows by their numbers alone —
#:
#:     Item 1: Reporting Person - FMR LLC  Item 4: Delaware  Item 5: 757,112
#:     Item 6: 0  Item 7: 4,748,968  Item 8: 0  Item 9: 4,748,968
#:     Item 11: 3.945%  Item 12: HC
#:
#: one block per reporting person (FMR LLC, then Abigail P. Johnson). Items 2
#: (the group boxes) and 10 are there on some and missing on others.
_SHORTHAND_COVER = re.compile(
    r'Item\s+1:\s*Reporting\s+Person\s*-\s*(?P<name>.{1,150}?)\s+'
    r'(?:Item\s+2:.{0,40}?\s+)?(?:Item\s+3:.{0,40}?\s+)?'
    r'Item\s+4:\s*(?P<place>.{0,80}?)\s+'
    r'Item\s+5:\s*(?P<sole_voting>\S+)\s+Item\s+6:\s*(?P<shared_voting>\S+)\s+'
    r'Item\s+7:\s*(?P<sole_dispositive>\S+)\s+Item\s+8:\s*(?P<shared_dispositive>\S+)\s+'
    r'Item\s+9:\s*(?P<aggregate>\S+)\s+(?:Item\s+10:.{0,40}?\s+)?'
    r'Item\s+11:\s*(?P<percent>\S+)\s+Item\s+12:\s*(?P<type>[A-Z]{2}(?:\s*,\s*[A-Z]{2})*)', re.IGNORECASE)

#: … and the same block under the captions every other cover bears.
_SHORTHAND_AS_CAPTIONED = (
    "NAMES OF REPORTING PERSONS {name} 2 CHECK THE APPROPRIATE BOX IF A MEMBER OF A GROUP 3 SEC USE ONLY "
    "4 CITIZENSHIP OR PLACE OF ORGANIZATION {place} "
    "5 SOLE VOTING POWER {sole_voting} 6 SHARED VOTING POWER {shared_voting} "
    "7 SOLE DISPOSITIVE POWER {sole_dispositive} 8 SHARED DISPOSITIVE POWER {shared_dispositive} "
    "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON {aggregate} "
    "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) {percent} 12 TYPE OF REPORTING PERSON {type}")


def _captioned(plain: str) -> str:
    """A cover in Fidelity's shorthand with its rows under the standard
    captions, so that every reader of a cover reads it — the pages, the names,
    the power rows, the aggregate, the percentage, the type (findings item
    272: dev held no FMR holding read from a form, 148 from the structured
    schedules of 2025 on). Any other text comes back as it is."""
    if "Reporting Person -" not in plain and "REPORTING PERSON -" not in plain.upper():
        return plain
    return _SHORTHAND_COVER.sub(lambda m: _SHORTHAND_AS_CAPTIONED.format(**m.groupdict()), plain)


def _plain_text(raw: str) -> str:
    """Strip HTML tags and decode entities so regex patterns match cleanly;
    a cover in Fidelity's shorthand comes back captioned (`_captioned`)."""
    decoded = html_lib.unescape(raw)
    stripped = re.sub(r'<[^>]+>', ' ', decoded)
    return _captioned(re.sub(r'\s+', ' ', stripped))


# SC 13G/13D Item 8 "Type of Reporting Person" codes that mean an individual.
# All other codes (CO, PN, IA, IC, BK, BD, SA, OO, EP, GP …) are entities —
# except the ones below, which say nothing either way.
_INDIVIDUAL_CODES = {"IN"}

#: "HC" is a parent holding company OR a control person: Berkshire Hathaway
#: Inc. files as HC, and so does James Dondero on NexPoint's 13D/A, beside
#: his wife's IN. Read as an entity it minted a company "Dondero James D"
#: carrying his CIK, which his own Form 4 then gave a Person node too
#: (findings item 21). The code decides nothing; the name does.
_EITHER_CODES = {"HC"}


def type_codes(code: str | None) -> set[str]:
    """The codes of an Item 8 box: {"HC", "CO"} for "HC, CO"."""
    return {c for c in re.split(r"[\s,;/]+", (code or "").upper()) if c}


def _individual_by_code(code: str | None) -> bool | None:
    """Item 8's answer to "is this a human being": True for IN, False for an
    entity code, None when the box is empty or holds only `_EITHER_CODES` —
    the caller then decides by the name. A box may list several codes
    ("HC, CO" on Berkshire's covers); the definite ones decide.

    IN beside an entity code decides nothing either: such a box speaks of two
    reporting persons at once — "IA, IN" on the one cover page Austin W. Marxe
    and David M. Greenhouse share, whose filer record is both names (findings
    item 185)."""
    codes = type_codes(code) - _EITHER_CODES
    if not codes or (codes & _INDIVIDUAL_CODES and codes - _INDIVIDUAL_CODES):
        return None
    return bool(codes & _INDIVIDUAL_CODES)

def _row_percent(plain: str) -> float | None:
    return _row_percent_read(plain)[0]


def percent_is_upper_bound(text: str | None) -> bool:
    """Whether the cover's percentage row states a ceiling, not a figure:
    "Less than 5%" (findings item 291). UBS's closing 13G/A on Baidu
    (0001362310-09-001998) and Columbia Wanger's on Pool ("Less than 5%
    (closing filing)") were stored as holdings of exactly 5.0 % — at the 13D/G
    line, so under it for no rule. The number stays the filing's; this says
    what kind of number it is."""
    return bool(text) and _row_percent_read(_plain_text(text))[1]


def _row_percent_read(plain: str) -> tuple[float | None, bool]:
    """(the percentage a cover's own row states, whether it is stated as an
    upper bound). The percentage, read where it stands (findings
    item 272): the cell between the row's caption and the next row's.

    The value that opens the cell is the row's — a zero word ("-0-", "None":
    an exit), a number with its "%", or a decimal with none ("0.8", "9.99",
    "0.00"). Only where the cell opens with something else is the first
    percentage inside it taken ("less than 5%", "Approximately 6.1%"). The
    reader used to take the first "N %" within 300 characters of the caption,
    wherever that was: Vale's row on CSN (0000950103-02-000141) says 0 and the
    10.3 % was a footnote's "transferred its 10.3% interest", after the next
    row; Marsico's "4.9 3 %" on Youku Tudou (0001398344-12-000078) read as its
    footnote mark, 3 %; and a value with no sign read as no percentage, so
    Zhaopin's, Anaren's and Merix's exits were none. A decimal typed apart
    ("4. 95 %") is one number (`_CELL_APART`, item 290)."""
    for caption in _PERCENT_ROW_CAPTION.finditer(plain):
        rest = plain[caption.end():caption.end() + _PERCENT_CELL]
        end = _AFTER_PERCENT_ROW.search(rest)
        cell = rest[:end.start()] if end else rest
        at = _CELL_LEAD.match(cell).end()
        if _CELL_ZERO.match(cell, at):
            return 0.0, False
        if apart := _CELL_APART.match(cell, at):
            return float(f"{apart.group(1)}.{apart.group(2)}"), False
        m = _PERCENT_SIGNED.match(cell, at) or _CELL_BARE.match(cell, at) or _PERCENT_SIGNED.search(cell, at)
        if m and 0 <= (val := float(m.group(1))) <= 100:
            # 0 is a statement (the filer holds nothing — an exit); only an
            # unreadable or impossible figure is none. "Less than N %" is N,
            # marked as a ceiling (item 291) — never of 0: "less than 0 %" says nothing
            return val, bool(val and _BOUND_BEFORE.search(cell[at:m.start(1)]))
    return None, False


def _parse_percent_from_text(text: str) -> float | None:
    """The stake % a SC 13D/13G cover states in its percentage row
    (`_row_percent`), else under an "Item 13" heading."""
    plain = _plain_text(text)
    val = _row_percent(plain)
    if val is not None:
        return val
    for pattern in _PERCENT_PATTERNS:
        m = re.search(pattern, plain, re.IGNORECASE | re.DOTALL)
        if m:
            try:
                val = float(m.group(1))
                if 0 <= val <= 100:
                    return val
            except (ValueError, IndexError):
                pass
    return None


#: Where a 13D/G cover states the issuer's CUSIP: "CUSIP No. 46435G508",
#: "CUSIP Number: 084670702", "00507V109 (CUSIP Number)" (real covers of
#: BlackRock, Berkshire Hathaway), sometimes spaced "82968B 10 3".
_CUSIP_AFTER = re.compile(r"CUSIP\s*(?:No\.?|Number|#)\s*:?\s*([0-9A-Z][0-9A-Z \-]{5,16})", re.I)
_CUSIP_BEFORE = re.compile(r"([0-9A-Z][0-9A-Z \-]{5,16}?)[\s\-_=]*\(\s*CUSIP\s+Number\s*\)", re.I)


def _cover_cusip(raw: str | None) -> str | None:
    """A CUSIP as a cover states it, or None: spaces and dashes go
    ("82968B 10 3"), and only nine characters whose check digit is right are a
    CUSIP. A wrong one would hand the securities bridge (findings item 71) an
    ISIN of another issuer; a typo almost never survives the check digit."""
    from app.scraper.cusip import cusip_valid
    c = re.sub(r"[\s\-]", "", raw or "").upper()
    return c if cusip_valid(c) else None


def _cusip_from_words(words: str, *, from_end: bool = False) -> str | None:
    """The run of words next to the label that makes exactly nine characters,
    if they are a valid CUSIP. After "CUSIP No." the capture runs on into the
    next field ("084670702 1. Names"), so the words are read from the start;
    before "(CUSIP Number)" it reaches back into the class title ("Common
    Stock 82968B 10 3"), so they are read from the end."""
    parts = [w for w in re.split(r"[\s\-]+", words.strip()) if w]
    joined = ""
    for word in (reversed(parts) if from_end else parts):
        joined = word + joined if from_end else joined + word
        if len(joined) >= 9:
            return _cover_cusip(joined) if len(joined) == 9 else None
    return None


def _parse_cusip_from_text(text: str) -> str | None:
    """The issuer's CUSIP from an older (text or HTML) 13D/G cover, the first
    valid one in the document. Every cover states it — the securities bridge
    reads it as the issuer's ISIN — and the XML schedules carry it as a field
    (`_parse_13dg_xml`)."""
    plain = _plain_text(text)
    found = sorted([(m.start(), m.group(1), False) for m in _CUSIP_AFTER.finditer(plain)]
                   + [(m.start(), m.group(1), True) for m in _CUSIP_BEFORE.finditer(plain)])
    for _, words, from_end in found:
        if (c := _cusip_from_words(words, from_end=from_end)):
            return c
    return None


#: The form's words for the title in the spellings filers give them: "Title and Class of
#: Securities", "Title of Class or Securities", "Titles of Class of Securities".
_TITLE_WORDS = r"titles?\s+(?:(?:and|of)\s+)?class(?:es)?\s+(?:(?:of|and|or)\s+)?securit(?:y|ies)\b"
#: a line drawn under an answer, eighty dashes long on many a cover
_DRAWN_LINE = re.compile(r"(?:[-_=~–—]\s?){3,}")
#: The issuer's label as the form prints it, in brackets under the name …
_ISSUER_LABEL = re.compile(r"\(\s*name\s+of\s+(?:the\s+)?issuer\s*\)", re.IGNORECASE)
#: … and in front of it: "Name of issuer: Bluebird Bio Inc Title of Class of Securities: Common Stock".
_ISSUER_BEHIND_LABEL = re.compile(rf"\bname\s+of\s+(?:the\s+)?issuer\s*:\s*([^:]{{2,160}}?)\s*\(?\s*{_TITLE_WORDS}", re.IGNORECASE)
#: Item 1(a) of a 13G states it again: "Item 1(a). Name of Issuer: BLUEBIRD BIO INC Item 1(b). Address of Issuer's …".
_ITEM_ISSUER = re.compile(r"\bitem\s*1\s*[.:]?\s*\(?\s*a\s*\)?[\s.:–—-]*name\s+of\s+(?:the\s+)?issuer\s*[:.–—-]*\s*(.{2,160}?)\s*"
                          r"(?:\bitem\s*1\s*[.:]?\s*)?\(?\s*\bb\s*\)?[\s.:–—-]*(?:name\s+and\s+)?address", re.IGNORECASE)
#: … or is left empty, or sends the reader somewhere else: "Reference is made to page 1 of this Schedule 13G".
_NO_NAME = re.compile(r"^item\s*1\b|\b(?:see|refer(?:ence)?|pages?|cover|above|address)\b", re.IGNORECASE)
#: What the cover prints above the name: the form, the rule, the Act, the amendment's number, with the
#: mark of a footnote behind it: "(Amendment No. )1 Becton, Dickinson and Company".
_ABOVE_THE_ISSUER = re.compile(
    r"(?:\bact\s+of\s+1934|\bschedule\s+13[dg]\b(?:\s*/\s*a\b)?|\b13d\s?[-‑]\s?\d\b(?:\s*\(\w\))*"
    r"|\(\s*(?:final\s+)?amendment\b[^()]{0,40}\)[\s*]*(?:\(\d\)|/\s?\d?\s?/|\d(?=\s))?"
    r"|\bamendment\s*(?:(?:no|number)\b[\s.:#]*\d*|#?\s*\d+))[\s)*:.]*", re.IGNORECASE)


def _parse_issuer_from_text(text: str) -> str | None:
    """The issuer's name on the cover page of a typed 13D/G.

    Every 13D/G cover opens with the company whose shares are being reported:
    "Eve Holding, Inc. (Name of Issuer)". This is the only field on the whole
    filing that reliably says WHO the stake is in — the EDGAR index metadata
    does not: Embraer's agent filed its Eve Holding 13D/A with EMBRAER S.A. in
    the SUBJECT COMPANY header, so both the index page and the SGML header
    named the wrong company, and only the cover page told the truth.

    The name begins behind what the cover prints above it and may hold brackets
    of its own ("Gores Metropoulos Inc. (GMHI)"). On covers that print a label
    above its answer it stands behind the label, as the title does
    (`_under_its_label`). Until findings item 488 it was the hundred characters
    before the label, the line drawn between the two among them: "CommScope
    Holding Company, Inc." over eighty dashes was read "lding Company, Inc",
    another company's name, and the statement was thrown away — 283 of the
    12,232 covers on disk whose issuer was read. On 2,683 more it was not read.
    """
    plain = _DRAWN_LINE.sub(" ", _plain_text(text))
    label, title = _ISSUER_LABEL.search(plain), _COVER_TITLE.search(plain)
    if label and title and _under_its_label(plain, title):
        name = plain[label.end():title.start()] if label.end() < title.start() else ""
    elif label:
        above = plain[max(0, label.start() - 400):label.start()]
        printed = list(_ABOVE_THE_ISSUER.finditer(above))
        name = above[printed[-1].end():] if printed else re.search(r"[^()]{0,120}$", above)[0]
    else:
        behind = _ISSUER_BEHIND_LABEL.search(plain)
        name = behind[1] if behind else ""
    name = re.sub(r"^[^\w(]+|[\s.*:,]+$", "", " ".join(name.replace("\u200b", "").split()))
    return name if re.search(r"[^\W\d_]{2}", name) else None


def _issuer_in_item_1(text: str) -> str | None:
    """The issuer's name as Item 1(a) of a typed 13G states it."""
    said = _ITEM_ISSUER.search(_DRAWN_LINE.sub(" ", _plain_text(text)))
    name = said[1].strip(" .*:,") if said else ""
    return name if re.search(r"[^\W\d_]{2}", name) and not _NO_NAME.search(name) else None


def another_issuer(text: str, company_names) -> str | None:
    """The company a typed 13D/G is about, by its own words, where that is not
    the one asked about (`_issuer_matches`) — else None. The cover and Item
    1(a) both state it, and it takes both to say another: a slip of the pen
    on one ("Samasara Inc.", "Mitusi & Co., Ltd.") does not lose a holder. The
    name of its notes says nothing of the bank that issues them."""
    named = [n for n in (_parse_issuer_from_text(text), _issuer_in_item_1(text)) if n]
    if not named or security_kind.names_a_note(named[0]) or any(_issuer_matches(company_names, n) for n in named):
        return None
    return named[0]


#: The issuer check filters tokens rather than substituting substrings, and
#: additionally ignores pure filler and depositary-receipt words that the
#: ticker matcher has no reason to strip.
#: "KGaA" is no word of a name wherever it stands: a page can put a footnote's
#: digit behind it ("Bertelsmann SE & Co. KGaA 1").
_NAME_NOISE = frozenset(sec_lookup._LEGAL_FORM_WORDS) | {"the", "of", "and", "adr", "ads", "kgaa", "hldg", "hldgs"}


def _significant_words(name: str) -> list[str]:
    # Fold diacritics first: "Nestlé" must tokenize to "nestle", not split on
    # the é into a stump that matches nothing — that would silently reject
    # every legitimate filing about an accented-name company.
    # Apostrophes go before that, or "Domino's" splits off a stray "s" token.
    folded = unicodedata.normalize("NFKD", fold_apostrophes(name)).encode("ascii", "ignore").decode()
    # "L.P." is one word; a trailing KG/KGaA is a legal form
    tokens = re.split(r"[^a-z0-9]+", strip_partnership_form(join_dotted_letters(folded.lower())))
    return [t for t in tokens if t and t not in _NAME_NOISE]


def _significant_tokens(name: str) -> set:
    return set(_significant_words(name))


def _same_letters(ours: str, theirs: str) -> bool:
    """One name spaced otherwise: "SOUTH STATE CORPORATION" is SouthState Corp's,
    "Trip Advisor, Inc." TripAdvisor's; and small capitals come out of their
    HTML as "F IRST C ITIZENS B ANC S HARES , I NC", legal form and all."""
    return any(a and a == b for a, b in (("".join(words(ours)), "".join(words(theirs)))
                                         for words in (_significant_words, name_words)))


def _issuer_matches(company_names, issuer_name: str | None) -> bool:
    """Does the filing's cover-page issuer plausibly mean the scraped company?

    Deliberately tolerant: it exists to catch a filing about a DIFFERENT company
    ("Eve Holding" vs "Embraer"), not to police spelling. Sharing one
    significant token with ANY known name of the company is agreement —
    "Anheuser-Busch InBev SA/NV" vs "Anheuser-Busch InBev", "EMBRAER S.A." vs
    "Embraer" —, and so are the same letters spaced otherwise (`_same_letters`).
    `company_names` may be one name or an iterable of them: the
    caller passes the current name plus EDGAR's formerNames, because a rename
    keeps the CIK and the older covers carry the old name — a scrape of "Meta
    Platforms" must not throw away a 13G whose cover says "Facebook, Inc".

    No issuer extracted (None) is also agreement: a positive mismatch is the
    only safe ground to throw a filing away, and old text-format filings may
    not parse.
    """
    if not issuer_name:
        return True
    if isinstance(company_names, str):
        company_names = [company_names]
    theirs = _significant_tokens(issuer_name)
    if not theirs:
        return True
    seen_any = False
    for name in company_names:
        ours = _significant_tokens(name)
        if not ours:
            continue
        seen_any = True
        if ours & theirs or _same_letters(name, issuer_name):
            return True
    return not seen_any


_COVER_TITLE = re.compile(rf"\(\s*(?:{_TITLE_WORDS}|class\s+of\s+securities)\s*\)?", re.IGNORECASE)
#: What the cover prints under the lines above the title: "(Name of Issuer)", on a few
#: also "(Translation of Issuer's Name into English)", "(Name(s) of Person(s) Filing Statement)".
_ABOVE_THE_TITLE = re.compile(r"\(\s*(?:names?|translation)\b(?:[^()]|\([^()]*\))*\)|\bname\s+of\s+(?:the\s+)?issuer\b",
                              re.IGNORECASE)
_FORMER_NAME = re.compile(r"\s*\(\s*(?:f/?k/?a|formerly)\b[^()]*\)", re.IGNORECASE)
#: Some filers print a label above its answer, "(Name of Issuer) V2X, INC. (Title of Class of Securities)
#: Common stock, par value $0.01 per share (CUSIP Number) 92242T101": there the title stands behind its
#: label, words for shares and no number. Elsewhere that is the place of the number, some with a word
#: beside it ("Class A Shares: 34958B106").
_TITLE_UNDER_ITS_LABEL = re.compile(r"((?:(?!cusip)[^()]){3,160}?)\(\s*cusip", re.IGNORECASE)
_SHARES_NAMED = re.compile(r"\b(?:common|ordinary|stock|shares?|units?)\b", re.IGNORECASE)
_NUMBER_OF_A_SECURITY = re.compile(r"(?<![.\w])(?:\d{5}|(?=\w*\d)\w{6})")
#: Item 2(d) of a 13G says the title again: "(d) Title of Class of Securities: Common Stock (e) CUSIP Number".
_ITEM_TITLE = re.compile(rf"(?<!\()(?<!\(\s){_TITLE_WORDS}\s*[:.\-–—]*(?!\s*item\b)\s*(.{{1,300}}?)\s*"
                         r"(?:\(?\b(?:item\s*)?2?\s*\(?\s*e\s*\)|\bitem\s*[23]|\bcusip\b)", re.IGNORECASE)
#: Behind a title: a footnote's mark, "(1)" or a star, a word about one, the page's number.
_BEHIND_THE_TITLE = re.compile(r"(?:\s*\(\s*(?:\d{1,2}|see\b[^()]*)\s*\)|\s*[*†‡§¹²³]+"
                               r"|\s*\bpage\s+\d+(?:\s+of\s+\d+)?(?:\s+pages?)?)+$", re.IGNORECASE)


def _under_its_label(plain: str, label: re.Match) -> str | None:
    """The title behind its label, on a cover that prints its labels above the answers."""
    under = _TITLE_UNDER_ITS_LABEL.match(plain, label.end())
    said = under and _SHARES_NAMED.search(under[1]) and not _NUMBER_OF_A_SECURITY.search(under[1])
    return under[1] if said else None


def _tidy_title(written: str) -> str | None:
    """A class title without the rules drawn around it, a footnote's mark and a page number."""
    title = re.sub(r"\s*[-_=~–—*]{3,}\s*", " ", written.replace("\u200b", "")).strip()
    return _BEHIND_THE_TITLE.sub("", title).strip(" .,*:-–—_=") or None


def _parse_class_title_from_text(text: str) -> str | None:
    """The security a cover page's percentages refer to.

    Every 13D/G cover names it right under the issuer: "Ordinary Shares,
    without nominal value (Title of Class of Securities)". Pre-2024 filings
    have no XML, so this is the only way to know whether two percentages share
    a denominator.

    It begins behind the "(Name of Issuer)" and may hold brackets of its own:
    "Class A Ordinary Shares (including Class A Ordinary Shares represented by
    ADSs)". A cover without a title in this place says it in Item 2(d). Until
    findings item 364 one in six of the 15,370 typed covers on disk gave no
    title at all, 230 a cut one and 190 the issuer's own name.
    """
    plain = _plain_text(text)
    if label := _COVER_TITLE.search(plain):
        if under := _under_its_label(plain, label):
            return _tidy_title(under)
        above = plain[max(0, label.start() - 700):label.start()]
        lines = list(_ABOVE_THE_TITLE.finditer(above))
        # without the line above: the words that stand before the label
        written = (_FORMER_NAME.sub("", above[lines[-1].end():], count=1) if lines
                   else re.search(r"[^()]{0,120}$", above)[0])
        if title := _tidy_title(written):
            return title
    for item in _ITEM_TITLE.finditer(plain):
        title = _tidy_title(item[1])
        if title and re.search(r"[a-z]{3}", title, re.IGNORECASE):
            return title
    return None


def security_reported_on(text: str, issuer_names: list[str]) -> str | None:
    """The security a typed cover's percentages refer to: its class title, or
    the fund or the notes it names as the issuer where the title says neither
    (`security_kind.of_the_line`). "Common Stock" of a trust with a hundred
    funds is no answer, and AXA's 5.8 % of one of them stood as 5.8 % of SPDR
    Series Trust (findings item 488)."""
    title, line = _parse_class_title_from_text(text), _parse_issuer_from_text(text)
    told = any(security_kind.kind(title, name) for name in issuer_names)
    return line if not told and security_kind.of_the_line(line, issuer_names) else title


#: Every code the instructions of Schedule 13D/13G give for "Type of Reporting
#: Person". IV (investment company), FI (non-U.S. institution) and CP (church
#: plan) were missing: Vanguard Specialized Funds (IV) and Carmignac Gestion
#: (FI) were read with no type, and the shape of their names made them people
#: (findings item 185).
_TYPE_CODES = "IN|CO|PN|IA|IC|IV|BK|BD|SA|OO|HC|EP|CP|FI|GP|LP"

#: The box and its code(s). Between the label and the code only non-letters
#: may stand — and the form's own "(See Instructions)", which most covers
#: print there: "TYPE OF REPORTING PERSON (SEE INSTRUCTIONS) CO" on American
#: Express's 13G read as no type at all (findings item 185). The second and
#: later codes count only in capitals, so the prose after the box ("CO in
#: the …") is not read as one.
_TYPE_CODED = re.compile(
    r'type\s+of\s+reporting\s+persons?(?:\s*\(\s*see\s+instructions?\s*\))?[^a-z]{0,80}'
    rf'\b((?:{_TYPE_CODES})\b(?:[\s,;/]+(?-i:{_TYPE_CODES})\b)*)',
    re.IGNORECASE | re.DOTALL)


def _reporter_type_code(text: str) -> str | None:
    """Item 8/12 'Type of Reporting Person' of a cover page, as its code(s) —
    "CO", "HC, CO" — or None when the box is absent or unreadable. A type
    written out in words comes back as the code the instructions give it
    (`_type_code_in_words`)."""
    plain = _plain_text(text)
    m = _TYPE_CODED.search(plain)
    if m:
        return m.group(1)
    return _type_code_in_words(plain)


def _parse_reporter_type_from_text(text: str) -> bool | None:
    """
    Extract Item 8 'Type of Reporting Person' from a SC 13D/13G filing.
    Returns True if the filer is an individual (code IN), False if it is
    a legal entity (CO, PN, IA, IC, BK, …), or None if the field is absent
    or says nothing either way (HC, IN beside an entity code —
    `_individual_by_code`).
    """
    return _individual_by_code(_reporter_type_code(text))


#: Item 12 written out instead of coded — the instructions' own wording for
#: each code. "Parent holding company" and "control person" (HC) say nothing
#: either way and are not listed, as the code is not (`_EITHER_CODES`).
_TYPE_IN_WORDS = (
    (re.compile(r"individual", re.IGNORECASE), "IN"),
    (re.compile(r"investment\s+advis[eo]r", re.IGNORECASE), "IA"),
    (re.compile(r"investment\s+company", re.IGNORECASE), "IV"),
    (re.compile(r"insurance\s+company", re.IGNORECASE), "IC"),
    (re.compile(r"broker(?:\s*[-/]\s*|\s+(?:or\s+)?)dealer", re.IGNORECASE), "BD"),
    (re.compile(r"(?:savings\s+association|bank)", re.IGNORECASE), "BK"),
    (re.compile(r"employee\s+benefit\s+plan|endowment\s+fund|church\s+plan", re.IGNORECASE), "EP"),
    (re.compile(r"limited\s+liability\s+company", re.IGNORECASE), "OO"),
    (re.compile(r"(?:limited\s+|general\s+)?partnership", re.IGNORECASE), "PN"),
    (re.compile(r"corporation", re.IGNORECASE), "CO"),
)
_TYPE_LABEL = re.compile(r"type\s+of\s+reporting\s+persons?(?:\s*\(\s*see\s+instructions?\s*\))?[\s:.\-–—*]{0,12}",
                         re.IGNORECASE)


def _type_code_in_words(plain: str) -> str | None:
    """Item 12 where the cover writes the type out — "Type of Reporting Person
    (See Instructions) Investment Adviser" on Creative Planning's 13G of
    2020-01-30 (findings item 177). No code was read there, the name's shape
    decided, and two capitalised words made the adviser a person. Only the
    words that open the box count: the phrase must follow the label directly."""
    for label in _TYPE_LABEL.finditer(plain):
        rest = plain[label.end():label.end() + 40]
        for words, code in _TYPE_IN_WORDS:
            if words.match(rest):
                return code
    return None


#: The row that opens every reporting person's cover page ("NAME OF REPORTING
#: PERSON" on a 13G, "NAMES OF REPORTING PERSONS" on a 13D).
_REPORTING_PERSON_ROW = re.compile(r'names?\s+of\s+reporting\s+persons?', re.IGNORECASE)


def _cover_page_count(text: str) -> int:
    """How many reporting persons a 13D/G document has — one cover page each.
    The text path's co-filer count, which the SGML header otherwise supplies
    only on a second request."""
    return len(_REPORTING_PERSON_ROW.findall(_plain_text(text)))


def _cover_pages(plain: str) -> list[str]:
    """The cover pages of a 13D/G document (its `_plain_text`), one per
    reporting person: from each "Name of Reporting Person" row to the next, the
    last to the document's end."""
    starts = [m.start() for m in _REPORTING_PERSON_ROW.finditer(plain)]
    return [plain[start:end] for start, end in zip(starts, [*starts[1:], len(plain)])]


def _cover_page_names(text: str) -> list[str]:
    """The reporting persons a 13D/G document names, one per cover page.

    The text path's counterpart of the XML's person blocks: the name is what
    follows the "Name of Reporting Person" row up to the S.S./I.R.S. line,
    "(see instructions)" or row 2 (`_page_name`) — the same cut
    `_cover_page_for` makes.
    """
    plain = _plain_text(text)
    names = []
    for m in _REPORTING_PERSON_ROW.finditer(plain):
        name = _page_name(plain[m.end():m.start() + _NAME_WINDOW])
        if name:
            names.append(name)
    return names


def _co_filer_names(names: list[str], filer: str) -> list[str]:
    """The reporting persons of a statement other than its filer.

    Never the filer's own name: another CIK under that name is another legal
    entity — BlackRock's old parent (CIK 0001364742, 'BlackRock Inc.' on its
    2024 13G/As) and the new BlackRock, Inc. (0002012383), whose newer 13Gs on
    the same 33 dev issuers would otherwise have swallowed the old parent's.
    That pair is `close_reported_by_parent`'s, which closes the old holding
    instead of dropping it (findings item 34).
    """
    return [n for n in names if not _same_filer_name(n, filer)]


def _named_in(name: str | None, stated: list[str]) -> bool:
    """Is `name` one of the reporting persons of a statement already taken?"""
    return bool(name) and any(_same_filer_name(n, name) for n in stated)


#: A trade name behind the legal one: "Putnam, LLC. d/b/a/ Putnam Investments".
_TRADING_AS = re.compile(r"[\s,.]+(?:d\s*/\s*b\s*/\s*a\b\s*/?|dba\b|doing\s+business\s+as\b).*$", re.IGNORECASE | re.DOTALL)


def _page_heading(page: str) -> str:
    """The name a cover page is headed with — what follows the row label up to
    the next row, the trade name behind a "d/b/a" aside: it is how the filer is
    known, not what it is called — nor is what a human being signs as ("Franco
    Ravanetti, in his capacity as a guardian", item 380), nor the name it had
    before ("(formerly known as …)", item 382)."""
    name = _shown_on(page)
    if _is_a_persons_page(page):
        name = without_titles(name)
    return _TRADING_AS.sub("", name)


def _is_a_persons_page(page: str) -> bool:
    return _individual_by_code(_reporter_type_code(page)) is True


def _cover_page_for(text: str, filer_name: str | None) -> str:
    """The cover page belonging to `filer_name` in a joint 13D/G, as plain text.

    A joint filing carries one cover page per reporting person, back to back.
    Embraer's 2009 13G has Júlio Bozano (IN, 10.4%) on the first page and his
    holding company Cia. Bozano (CO, 9.2%) on the second. Every field parser
    above takes the FIRST match in the document, so a filer named on a later
    page was read with the first page's type code, percentage and share
    count — Cia. Bozano was minted as a Person owning 10.4%.

    Cut the document at each "Name of Reporting Person" row and hand the
    parsers the page whose header names the filer. A single-page filing, no
    filer name, or a header matching no page returns the whole document, so
    nothing about the common case changes. The shared header (issuer, class
    title) and the outstanding-shares footnote sit outside the pages and are
    still read from the whole document.
    """
    plain = _plain_text(text)
    pages = _cover_pages(plain)
    if len(pages) < 2 or not filer_name:
        return plain
    wanted = _significant_tokens(filer_name)
    if not wanted:
        return plain
    # The name is what follows the row label up to the next row — the
    # S.S./I.R.S. line, "(see instructions)" or row 2. Nothing after that
    # may count: a shorter name lets more boilerplate into a fixed window,
    # which is how "Berkshire Hathaway International Insurance Ltd." outscored
    # "Berkshire Hathaway Inc." for the filer Berkshire Hathaway Inc.
    # … nor the trade name behind a "d/b/a" (`_page_heading`): for "Putnam
    # LLC" the page of The Putnam Advisory Company (one word of two) outscored
    # "Putnam, LLC. d/b/a/ Putnam Investments" (one of five), and the filer was
    # stored with the subsidiary's 0.6 % for its own 4.3 %
    # (0000766524-05-000143, findings item 281).
    # A page is found by the name its party had before too, which EDGAR's index
    # can still have: KAQ Holdings Ltd's reads "Future Capital Management Ltd
    # (formerly KAQ Holdings Limited)". Behind all the present ones: where both
    # fit alike, the party that bears the name now is meant (findings item 382).
    best, best_score = None, (0, 0.0, 0.0)
    for page, heading in [(p, _page_heading(p)) for p in pages] + [(p, _names_on(p)[1] or "") for p in pages]:
        header = _significant_tokens(heading)
        overlap = len(wanted & header)
        if not overlap:
            continue
        # Most shared tokens wins; the share of the name they cover breaks
        # ties — "Bozano" alone matches both Bozano pages, "Cia. Bozano" only one.
        # Sister companies can still be level, since the tokens leave out the
        # legal form and "Holdings": "Baidu Holdings Limited" and "Baidu, Inc."
        # are one word each, and so are Ridgemont Equity Management III's L.P.
        # (2.3 % of Forward Air) and its LLC (16.5 %), who files. There the
        # whole name decides, form and all, not the order of the pages
        # (findings item 379). Among level pages only: by itself it takes
        # "Draper Fisher Jurvetson Fund VIII Partners, L.P." for "… Fund VIII L P".
        score = (overlap, overlap / len(header), name_likeness(heading, filer_name))
        if score > best_score:
            best, best_score = page, score
    return best if best is not None else plain


def _own_cover_page(text: str, name: str | None) -> str | None:
    """The cover page that names exactly `name`, as plain text — None when no
    page does. `_cover_page_for` always answers, with the nearest page or the
    whole document: right for the filer, whose page it must be, wrong for a
    co-filer known only from the submission header, who may have no page the
    reader can tell apart. Here the page's name must be the same words
    (`_significant_tokens` — capitals, punctuation and legal forms aside), so
    "Sands Family Foundation" never takes Richard Sands's page. A person's page
    is compared without title, degree and capacity on either side: the header
    types them on one name ("NOUBAR B. AFEYAN, PH.D") and leaves them off the
    next ("FRANCO RAVANETTI", item 380).

    Of two pages with the same words — "Deer X & Co. L.P." and "Deer X & Co.
    Ltd." — the one whose whole name is nearer, as for the filer's (item 379)."""
    if not _significant_tokens(name or ""):
        return None
    own, nearest = None, -1.0
    for page in _cover_pages(_plain_text(text)):
        stated, heading = without_titles(name) if _is_a_persons_page(page) else name, _page_heading(page)
        if (_significant_tokens(heading) == _significant_tokens(stated)
                and (near := name_likeness(heading, stated)) > nearest):
            own, nearest = page, near
    return own


#: a name's last word that is an abbreviation — "Inc", "Corp", "Ltd", "L.P"
_ABBREVIATED_END = re.compile(r"(?:(?<![^\W\d_])[^\W\d_]{1,4}|\.[^\W\d_]{1,2})$")


def _page_name_as_written(after_label: str) -> tuple[str, str | None]:
    """A cover page's name for showing: `_page_name`, on one line, with the
    period of a closing abbreviation and the closing bracket it cut ("Altaba
    Inc.", "First Trust Portfolios L.P.", "Baillie Gifford & Co (Scottish
    partnership)") — `_page_name` ends a name before every dot and bracket,
    which is right for comparing names and wrong for writing one. A period
    after a whole word ("John Smith.") ends the row, not the name. The name it
    had before is no part of it either, so it comes second: "AT&T
    International, Inc. (formerly known as SBC International, Inc.)"
    (`names.without_shorthand`, findings item 382)."""
    name = _page_name(after_label)
    rest = after_label[after_label.find(name) + len(name):] if name else ""
    if rest.startswith(".") and _ABBREVIATED_END.search(name):
        name, rest = name + ".", rest[1:]
    if name.count("(") > name.count(")") and rest.lstrip().startswith(")"):
        name += ")"
    return without_shorthand(re.sub(r"\s+", " ", name))


def _names_on(page: str) -> tuple[str, str | None]:
    """The party of a cover page: its name and, where the page says it, the one it had before."""
    return _page_name_as_written(_REPORTING_PERSON_ROW.sub("", page[:_NAME_WINDOW], count=1))


#: footnotes' marks behind a name: "El Vedado, LLC (1) (2)"
_MARKS_AT_THE_END = re.compile(r"(?:\s*\(\s*\d{1,2}\s*\))+$")


def _shown_on(page: str) -> str:
    """The name a cover page shows (`_page_name_as_written`), without the mark
    of a footnote: "Alice N. Schwartz (1)", "WLR Recovery Fund IV, L.P. (1)".
    A company's only behind its legal form: "M&G Investment Funds (1)" is
    called so, and "Accel Investors (2019) L.L.C." (findings item 382)."""
    name, _ = _names_on(page)
    if _is_a_persons_page(page):
        return without_footnote_marks(name)
    bare = _MARKS_AT_THE_END.sub("", name)
    return bare if states_legal_form(bare) else name


def _co_filers_from_covers(text: str, filer_name: str | None, form_type: str | None,
                           line: dict | None = None) -> list[dict]:
    """The other reporting persons of a joint 13G read from its cover pages,
    as the holding keeps them (`app.co_filers`, findings item 241) — the text
    path's counterpart of a structured schedule's person blocks
    (`sec_13dg.co_filers_of_schedule`).

    Each page gives its name, its type code and its own row 11 and row 13;
    ``line`` is the one the holding states (`sec_13d_group.line_on_covers`).
    Empty for a statement filed alone, for co-filers that form a group (a
    13D's: the group node names them), and when no page can be told to be the
    filer's own — then nobody can say who the OTHERS are, and the first page's
    name would be listed beside itself."""
    if _co_filers_form_a_bloc(form_type, _cover_page_count(text)):
        return []
    own = _cover_page_for(text, filer_name)
    others = _others_pages(text, own)
    if others is None:
        return []
    own_aggregate = _parse_aggregate_from_text(own)
    rows, held = [], line["aggregate"] if line else own_aggregate
    if line and line.get("page") != own:
        rows.append(co_filers.own(own_aggregate, _parse_percent_from_text(own)))
    for name, page in others:
        code = _reporter_type_code(page)
        rows.append(co_filers.row(shown_member_name(name, code), code, _parse_aggregate_from_text(page),
                                  _parse_percent_from_text(page), held))
    return rows


def _others_pages(text: str, own: str) -> list[tuple[str, str]] | None:
    """(name, page) of every reporting person of a typed joint statement but the
    one of the page ``own``, each once; None where none of the pages is ``own``."""
    pages, found = _cover_pages(_plain_text(text)), {}
    if own not in pages:
        return None
    for page in pages:
        name = _shown_on(page)
        if page != own and (key := " ".join(_all_words(name))):
            found.setdefault(key, (name, page))
    return list(found.values())


def _members_from_covers(text: str, own: str) -> list[dict]:
    """The parties of a typed joint 13D but for the one of the page ``own``, as the
    submission header lists them (`sec_13dg_xml._sgml_group_members`): for a
    statement whose header names nobody (findings item 394). OneWater's 13D of
    January 2024 is signed by Philip Austin Singleton, Jr. and six others, and its
    header knows its filer alone."""
    return [{"name": name, "cik": None, "source": "cover", "type_code": None,
             **({"former_names": [former]} if (former := _names_on(page)[1]) else {})}
            for name, page in _others_pages(text, own) or []]


def _type_members_from_covers(members: list[dict], text: str) -> list[dict]:
    """Give the co-filers named in the submission header their type code.

    The header's GROUP MEMBERS lines carry a name and nothing else, so the
    shape of the name decided who is a human being: 'SANDS FAMILY FOUNDATION'
    and 'VOLKSWAGEN AKTIENGESELLSCHAFT' are two to four capitalised words and
    were stored as people (findings item 185). The same document has a cover
    page for each reporting person, with the type in its last row — the
    filer's own statement, as a structured schedule's block carries it. A
    member whose page is not found keeps no code, and the name decides as
    before.

    The same page spells the member (findings item 188): the header writes
    every name in capitals ("ABIGAIL BENNETT", "RSS BUSINESS HOLDINGS LP",
    "WILDSTAR PARTNERS LLC"), the page as the filer does ("Abigail Bennett",
    "RSS Business Holdings LP", "WildStar Partners LLC") — 78 of dev's 105
    header members. Taken only when the words are the same, every one of
    them; no casing rule is applied to a company, which would write "Rss"
    and "Wildstar". A person no page spells (`shown_member_name`) gets a
    name's ordinary casing.

    A header's line is typed by who files, never filled in from EDGAR's record:
    all 68 people the headers behind dev's holdings name stand as they are
    spoken, hence `NAME_TYPED` (findings item 399). A company's is not graded."""
    for member in members:
        page = _own_cover_page(text, member.get("name"))
        if page:
            if not member.get("type_code"):
                member["type_code"] = _reporter_type_code(page)
            written, typed = _shown_on(page), member["name"]
            if _is_a_persons_page(page):       # "Henri de Castries, as AXA Voting Trustee"
                written, typed = without_titles(written), without_titles(typed)
            if _is_capitals(typed) and _all_words(written) == _all_words(typed):
                member["name"] = written
        member["name"] = shown_member_name(member["name"], member.get("type_code"))
        member["name_basis"] = None if _individual_by_code(member.get("type_code")) is False else NAME_TYPED
    return members


def _is_capitals(name: str | None) -> bool:
    return bool(name) and any(c.isalpha() for c in name) and not any(c.islower() for c in name)


def _all_words(name: str) -> list[str]:
    """Every word and number of a name, legal form included, without case,
    accents or punctuation — "the same words" for a spelling to be taken."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", plain.lower())


def shown_member_name(name: str, type_code: str | None) -> str:
    """A group member's name where no document spells it: a human being
    (Item 8 / row 14 says IN) written wholly in capitals gets a name's
    ordinary casing (`sec_lookup.person_display_name`, findings item 188) —
    "ARTHUR G. SULZBERGER" → "Arthur G. Sulzberger". A person's rule, not a
    company's (item 225): that one keeps a legal form's initials and every
    roman numeral, and made "XI JINPING" "XI Jinping" and "MARY SA" "Mary SA". A
    company stays as its filer typed it: what its capitals stand for cannot
    be told (item 183), and neither can it for a member whose type nobody
    stated. A person's title and degrees are no part of the name either
    (`names.without_titles`, findings item 354)."""
    if _individual_by_code(type_code) is True:
        name = without_titles(name)
        if _is_capitals(name):
            return sec_lookup.person_display_name(name)
    return name


#: What ends the reporting person's name on a cover page: the S.S./I.R.S.
#: line, "(see instructions)", row 2 — and, where the name comes after the
#: I.R.S. line, what the filer writes behind it: a rule of dashes or
#: underscores, its tax number ("EIN #84-0765359", "I.D. No. 13-4044523",
#: "(13-3669571)", "161241537", "IRS No", "I.R.S. #") or a defined short name ("(“PIP V”)").
#: Its label in all the spellings of the 41,000 pages saved here, and what stands where there is no
#: number (findings item 382): "(b) Tax ID 36-4863445", "Fed.Tax ID #", "(I.R.S. ID #23-2173820)",
#: "No I.R.S. Identification Number", "N/A", "Not applicable", "(None)", "[See Item 2]". A number with
#: a slip is one too, no word of the name: "20/19383152", "13-337-6808", "63 - 0695291"; a date is not.
#: A table in the body that heads a column "Name of Reporting Person" ("Date
#: of Transaction …", "Sole Voting Power …") is no cover page: its "name"
#: ends before it starts.
_COVER_NAME_END = re.compile(
    r'\(?\s*see\s+instructions|s\.?\s*s\.?\s+or\s+i\.?\s*r\.?\s*s'
    r'|(?:\(?\bno\.?\s+)?\(?i\.?\s*r\.?\s*s\.?\s+(?:employer\s+)?identificat'
    r'|\(?\bi\.?\s*r\.?\s*s\.?\s*(?:no\b|number\b|i\.?\s*d\b|#)|(?-i:\bI\.R\.S\.)'
    r'|(?:\(?\bb\)\s*)?\(?\b(?:fed(?:eral|\.)?\s*)?tax\s*(?:i\.?\s*d\b|identificat|#)'
    r'|\(?\bfederal\s+identificat|\bn/a(?!\w)|\bnot\s+applicable\b|\(\s*none\b|[(\[]?\s*\*?\bsee\s+item\s+\d'
    r'|\((?:for\s+the\s+benefit\s+and\s+)?on\s+behalf\s+of\b|\bthis\s+entity\s+does\s+not\b'
    r'|\b\d{1,2}\s*[.)]?\s*\(?\s*(?:check\b|the\s+appropriate\s+box)'
    r'|-{3,}|_{3,}|(?-i:\bEIN\b)|(?-i:\bTIN\b)\s*(?:[#:]|\d)|\bI\.?\s*D\.?\s*No\b'
    r'|\(?(?:[#–]\s*)?\b\d{2}\s?[-–/]{1,2}\s?(?:\d{7,8}|\d{3}-\d{4})(?!\d)|\b\d{9}\b|\(\s*[“"]'
    r'|\bdate\s+of\s+transaction|\bsole\s+voting\s+power',
    re.IGNORECASE)

#: The I.R.S. line when it stands BETWEEN the row label and the name — "Names
#: of Reporting Persons. I.R.S. Identification Nos. of above persons (entities
#: only). MetHol OOO" (Mechel's 13D/As), the layout of most cover pages before
#: about 2015. Cut at the line, the name read empty, no page was recognised and
#: every filer was read with page one's type and numbers (findings item 190).
_ID_LINE_FIRST = re.compile(
    r'^[\s\W]*(?:s\.?\s*s\.?\s*)?(?:or\s+)?(?:i\.?\s*r\.?\s*s\.?\s*)?in?dentification'
    r'(?:\s+nos?\.?(?:\(s\))?)?(?:\s*\.)?\s+of\s+(?:the\s+)?above\s+persons?(?:\(s\))?\.?'
    r'(?:\s*\(\s*entities\s+only\s*\)\.?)?',
    re.IGNORECASE)

#: How much of a page after its row label may hold the name: the I.R.S. line
#: before a long partnership name takes 150 characters.
_NAME_WINDOW = 300


def _page_name(shown: str) -> str:
    """The reporting person's name from the text after a cover page's "Name of
    Reporting Person" label: the I.R.S. line skipped when it comes first, then
    up to what ends the name (`_COVER_NAME_END`)."""
    shown = _ID_LINE_FIRST.sub("", shown, count=1).lstrip(" \t:.-_()")
    return _COVER_NAME_END.split(shown, maxsplit=1)[0].strip(" \t:.-_()")


def _fetch_filing_index(index_url: str) -> tuple[str | None, str | None, str | None]:
    """
    Fetch an EDGAR filing index HTML page and extract:
      - investor (filer) name
      - investor CIK (zero-padded 10 digits)
      - primary document URL (for parsing stake percentage)

    The index page has separate filerDiv blocks for the subject company ("Subject")
    and the reporting persons ("Filed by"). We want the latter.
    """
    try:
        html = sec_client._get_text(index_url)
    except httpx.HTTPError as exc:
        log.debug("SEC EDGAR: index fetch failed %s: %s", index_url, exc)
        return None, None, None

    name, cik = _index_filer(html)
    return name, cik, _primary_doc_url(html)


#: The first "(Filed by)" block of an index page: the name up to that tag, and
#: the CIK of the same block. The name may hold brackets of its own —
#: "Caledonia (Private) Investments Pty Ltd", "… (UK) Ltd", "… (Cayman) L.P.".
#: The pattern stopped at the first "(" until findings item 273: such a filer
#: read as nobody and its statement was dropped without a line in the log, and
#: on a joint filing the next co-filer's block was taken as the filer of record.
_INDEX_FILER = re.compile(
    r'class="companyName">\s*((?:(?!\(Filed by\))[^<])+?)\s*\(Filed by\)(?:(?!class="companyName").)*?CIK=(\d+)',
    re.DOTALL | re.IGNORECASE)


def _index_filer(index_html: str) -> tuple[str | None, str | None]:
    """(name, 10-digit CIK) of the filer of record on a filing's index page."""
    m = _INDEX_FILER.search(index_html)
    if not m:
        return None, None
    return html_lib.unescape(m.group(1).strip()), m.group(2).zfill(10)


def _primary_doc_url(index_html: str) -> str | None:
    """The cover document of a pre-2025 13D/G: the first row of the index
    page's document table whose type cell says SC 13."""
    m = re.search(
        r'href="(/Archives/edgar/data/\d+/[^"]+\.(?:htm|txt))"[^>]*>[^<]*</a>\s*</td>\s*<td[^>]*>SC\s*13',
        index_html, re.DOTALL | re.IGNORECASE,
    )
    return f"https://www.sec.gov{m.group(1)}" if m else None


_MONTHS = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"), 1)}


def _stake_start(form_type: str | None, event_date: str | None,
                 file_date: str | None) -> tuple[str | None, str | None]:
    """(since, since_basis) for a 13D/G holding, from the one filing read.

    An ORIGINAL schedule is due within days of crossing 5 % (10 for a 13D, 45
    for a passive 13G), so its date of event states the start — the file date
    where the cover gives none. An AMENDMENT says only that the position
    existed by then: the scrape reads each holder's newest filing, and its
    date written as a stated start made a holder since 2005, first scraped in
    2026, "since 2026" — absent from every year before. So it is a lower bound
    (`amendment`), which time travel shows dimmed before the date, not hidden.
    """
    when = event_date or file_date
    if not when:
        return None, None
    if "/A" in (form_type or "").upper():
        return when, "amendment"
    return when, None


#: a date in the sentences of a statement
_A_DATE = r"([A-Za-z]+\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}/\d{1,2}/\d{4})"
#: a date as covers write it: "March 10, 2020", "02/07/2025", and with less care
#: "DECEMBER 31,2012", "Jan 31, 2024", "December 31, 200 6", "30th April 2016",
#: "31-Dec-20", "12/31/15" (two digits of a year only after a stroke)
_COVER_DATE = (r"(?:(?P<name>[A-Za-z]+)\.?\s*(?P<day>\d{1,2})\s*(?:st|nd|rd|th)?\s*,?\s*"
               r"|(?P<first>\d{1,2})\s*(?:st|nd|rd|th)?[\s-]+(?P<then>[A-Za-z]+)\.?,?[\s-]+"
               r"|(?P<month>\d{1,2})[/-](?P<of>\d{1,2})[/-])"
               r"(?P<year>(?:19|20)\s?\d\s?\d|(?<=[/-])\d\d)(?!\d)")
_EVENT_CAPTION = (r"Date\s+of\s+Events?(?:\(s\))?,?\s+"
                  r"(?:(?:which|that)\s+Require|to\s+which\s+this\s+Filing\s+Relates)")
#: the date, then its caption — with nothing between them but the mark of a
#: footnote and the rule a typed cover draws under each answer ("12/31/2014 -
#: -------- (Date of Event …"). A law firm prints the day of its filing first:
#: "May 7, 2024 (May 6, 2024) (Date of Event …"
_EVENT_ABOVE = re.compile(rf"(?P<open>\(\s*)?(?<![^\W_])(?P<date>{_COVER_DATE})(?(open)\s*\))"
                          r"(?:\s*[*†‡]+|\s*\(\s*\d\s*\)|\s+\d(?![^\W_]))?[\s\-_=]*\(?\s*"
                          rf"(?:{_EVENT_CAPTION}|Date\s+of\s+Event\s*\))", re.IGNORECASE)
#: … or the caption as a label, the date right after it ("Date of Event Which
#: Requires Filing of this Statement: 12/31/2018")
_EVENT_AFTER = re.compile(rf"{_EVENT_CAPTION}[a-z\s]{{0,45}}[\s):_]*(?<![^\W_])(?P<date>{_COVER_DATE})", re.IGNORECASE)


def _month_of(word: str) -> int:
    """"December", "Dec" and "Sept" as a number, 0 for another word."""
    return next((i for m, i in _MONTHS.items() if len(word) > 2 and m.startswith(word.lower())), 0)


def _event_date(value: str | None) -> str | None:
    """A cover's date of event as ISO `YYYY-MM-DD` (`_COVER_DATE`). None for
    anything else — a date we cannot read is not a date we may guess."""
    m = re.fullmatch(_COVER_DATE, (value or "").strip(), re.IGNORECASE)
    if not m:
        return None
    year = int(re.sub(r"\s", "", m["year"]))
    if year < 100:
        year += 1900 if year > 90 else 2000                     # EDGAR's statements begin in 1993
    try:
        return datetime(year, _month_of(m["name"] or m["then"] or "") or int(m["month"] or 0),
                        int(m["day"] or m["first"] or m["of"])).date().isoformat()
    except ValueError:
        return None


def _parse_event_date_from_text(text: str) -> str | None:
    """The date of event a cover page states: printed above "(Date of Event
    Which Requires Filing of this Statement)" — directly, or over the rule a
    typed cover draws between an answer and its caption — or after the
    caption where the cover is a list of "label: value" lines.

    The two last were not read (findings item 247), and a statement without a
    date of event counts by its filing date: Janus Henderson's 13G on Access
    National, filed 2019-02-12 about 12/31/2018, read as a holding eleven days
    after the company's merger of 2019-02-01, and BlackRock's on Apollo Asset
    Management (filed 2022-02-04 about December 31, 2021) as one after its
    class ended on 2022-01-03."""
    plain = _plain_text(text)
    m = _EVENT_ABOVE.search(plain) or _EVENT_AFTER.search(plain)
    return _event_date(m["date"]) if m else None


def _parse_aggregate_from_text(text: str) -> int | None:
    """Row 11, "Aggregate Amount Beneficially Owned" — the count the cover's
    percent-of-class is a percentage of. State Street's covers of January 2024
    write "Aggregated Amount" (findings item 473)."""
    # the row's own number may stand before the count ("… REPORTING PERSON 9
    # 1,010,800"): one or two digits, then the count (findings item 288)
    m = re.search(r'Aggregated? Amount Beneficially Owned[^0-9]{0,60}(?:\d{1,2}\.?\s+(?=\d))?'
                  r'(\d{1,3}(?:\s?,\s?\d{3})+(?!\d)|[\d,]{4,})',
                  _plain_text(text), re.IGNORECASE)
    return _count(m.group(1)) if m else None


def _same_filer_name(block_name: str, edgar_name: str) -> bool:
    """A reporting person's name and EDGAR's name for the filer mean the same
    party: the same words once the legal form is dropped, in any order —
    EDGAR writes a person 'BUFFETT WARREN E', the block 'Warren E. Buffett'."""
    a, b = normalize_entity_name(block_name).split(), normalize_entity_name(edgar_name).split()
    return bool(a) and sorted(a) == sorted(b)


#: the words that come and go with a spelling: "The Toronto-Dominion Bank",
#: "Hotchkis & Wiley", "Power Corporation of Canada"
_SMALL_WORDS = frozenset({"the", "and", "of", "for", "in", "a"})


def _spelled_words(name: str) -> list[str]:
    """A name's words as `name_likeness` counts them: the legal form is one of
    them, spelled one way ("Corp." is "Corporation"); accents, apostrophes and
    the small words are gone."""
    plain = unicodedata.normalize("NFKD", _form_plain(fold_apostrophes(name))).encode("ascii", "ignore").decode()
    return [w for w in re.findall(r"[a-z0-9]+", join_dotted_letters(plain)) if w not in _SMALL_WORDS]


def _initial_for(a: str, b: str) -> bool:
    return min(len(a), len(b)) == 1 and a[0] == b[0]


def name_likeness(one: str, other: str) -> float:
    """How near two spellings of a name are, from 0 to 1: twice the words they
    share over all the words of both (findings item 377). A word one typing slip
    away counts 0.9, an initial for its word 0.5: "Eric Paul Lefkofsky" and
    EDGAR's "Lefkofsky Eric P" come to 0.83, "Lefkofsky Family 2025 GRAT" on
    the same cover to 0.29.

    Counted over BOTH names, so that a sister company loses by the word it has
    more: "Foo Capital Fund LP" holds every word of "Foo Capital LP". A measure
    to choose among the parties of ONE statement by, never to tell whether two
    names are one party."""
    a, b = _spelled_words(one), _spelled_words(other)
    count, shared = len(a) + len(b), 0.0
    for alike, worth in ((str.__eq__, 1.0), (_one_slip, 0.9), (_initial_for, 0.5)):
        for word in list(a):
            match = next((w for w in b if alike(word, w)), None)
            if match is not None:
                a.remove(word)
                b.remove(match)
                shared += worth
    return 2 * shared / count if count else 0.0


def _person_words(name: str) -> list[str]:
    """A person's name as lower-case words without accents or punctuation."""
    import unicodedata
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return re.findall(r"[a-z]+", plain.lower())


def _same_person(a: list[str], b: list[str]) -> bool:
    """Two spellings of one person: the same full words in any order, and
    initials that do not contradict — "Robotti Robert" is "Robert E. Robotti",
    "John A Smith" is not "John B. Smith" (father and son file together)."""
    full_a, full_b = sorted(w for w in a if len(w) > 1), sorted(w for w in b if len(w) > 1)
    init_a, init_b = {w for w in a if len(w) == 1}, {w for w in b if len(w) == 1}
    return len(full_a) >= 2 and full_a == full_b and (init_a <= init_b or init_b <= init_a)


def _mistyped_person(a: list[str], b: list[str]) -> bool:
    """One person, a letter of the name mistyped: `_same_person` but for one
    word that is `_one_slip` off. "FREDERICK W. MOHN" of a cover of 2022 is
    Frederik W. Mohn, "Vavilovs Valerjis" Valerijs Vavilovs (findings item 366).
    Proof only among the parties of one filing group, for the caller to see to —
    and a family files together, so never the word's last letter: there a
    daughter's name differs from her father's (Daniel, Daniela), a sister's from
    her sister's (Christina, Christine)."""
    left, right = Counter(w for w in a if len(w) > 1), Counter(w for w in b if len(w) > 1)
    only_a, only_b = list((left - right).elements()), list((right - left).elements())
    if not left & right or len(only_a) != 1 or len(only_b) != 1:
        return False
    init_a, init_b = {w for w in a if len(w) == 1}, {w for w in b if len(w) == 1}
    return (_one_slip(only_a[0], only_b[0]) and only_a[0][-1] == only_b[0][-1]
            and (init_a <= init_b or init_b <= init_a))


def _own_spelling(filer_name: str, written: list[str]) -> str | None:
    """How the document itself writes the filer, a person (findings item 184).

    EDGAR's record names a person surname first ("ICAHN CARL C"); the cover
    page of the same filing says "Carl C. Icahn". The one name in `written`
    that is this person, without the mark of a footnote behind it ("Alice N.
    Schwartz (1", whose bracket `_page_name` cut); None when none is, or when
    two different ones are (which of them is the filer cannot be told)."""
    words = _person_words(filer_name)
    found = {without_footnote_marks(n + ")" * (n.count("(") - n.count(")")))
             for n in written if n and _same_person(words, _person_words(n))}
    exact = {n for n in found if sorted(_person_words(n)) == sorted(words)}
    for names in (exact, found):
        if len({tuple(_person_words(n)) for n in names}) == 1:
            return sorted(names)[0]
    return None


def spelled_by_document(record: str, written: list[str]) -> str | None:
    """A person's name as a document of their own spells it, or None when
    none does — for every reader that has EDGAR's record of a filer and a
    place where the filer wrote their name: the cover or signature of a
    13D/G (`sec_13dg._shown_name`, findings item 184), the signature of a
    Form 3/4 (`sec_insiders`, item 186).

    The one name in ``written`` that is this person (`_own_spelling`), with
    its periods, accents and inner capitals ("Brian P. McAndrews" for
    MCANDREWS BRIAN P). Unless it drops an initial the record has ("Craig
    Evans" for "Evans Craig E"): the initial is what tells a father from his
    son, so the record's words stay, in the order they are spoken. A name
    wholly in capitals that repeats the record word for word is no spelling
    (item 233)."""
    own = _own_spelling(record, written)
    if not own:
        return None
    if own.isupper() and _person_words(own) == _person_words(record):
        # "/s/ HUANG CHARLES" under the record HUANG CHARLES, "/s/ FOO JIXUN"
        # under "Foo Jixun": a line wholly in capitals that repeats the record
        # is the record copied, not the person's own order (findings item
        # 233). Typed properly — "attorney in fact for Sandeep Reddy" — the
        # repeat does say the record is in spoken order (item 195).
        return None
    if {w for w in _person_words(record) if len(w) == 1} <= set(_person_words(own)):
        return sec_lookup.person_display_name(own)
    return sec_lookup.person_record_name(record)


#: How a person's name was got, best first (findings item 238): the person's
#: own document spells it; a document gives the order of the record's words; a
#: Schedule 13D/G the person files or is a party of types it as it is spoken
#: (findings item 399: nobody signs there, but it is no guess either); EDGAR's
#: record alone, turned on the guess that the surname is one word.
NAME_DOCUMENT, NAME_ORDER, NAME_TYPED, NAME_RECORD = "document", "order", "typed", "record"


def spelling_basis(record: str, written: list[str], name: str) -> str:
    """Whether ``name`` — what `spelled_by_document` answered — is the
    document's own spelling, or the record's words it fell back to (the
    document dropped an initial): the second is no better grounded than the
    record's turn."""
    own = _own_spelling(record, written)
    return NAME_DOCUMENT if own and sec_lookup.person_display_name(own) == name else NAME_RECORD


def name_from_record(record: str, written: list[str]) -> tuple[str, str]:
    """A person EDGAR's record names, as the graph shows them, and how the name
    was got (`NAME_*`): as a document of their own spells it (``written``: whom
    its signature names), else the record's words in that document's order, else
    turned from surname first. One rule for the forms people file about
    themselves (`sec_insiders`) and about what they manage (Form 13F,
    `ownership_filings.write_manager`)."""
    spelled = spelled_by_document(record, written)
    if spelled:
        return spelled, spelling_basis(record, written, spelled)
    # the signature shortens or misspells a word: its order, the record's words (item 234)
    ordered = ordered_by_document(record, written)
    if ordered:
        return ordered, NAME_ORDER
    return sec_lookup.person_record_name(record), NAME_RECORD


def ordered_by_document(record: str, written: list[str]) -> str | None:
    """The record's own words in the order a document writes them, where the
    document names this person but not word for word — it shortens a word to
    its initial or misspells one (findings item 234). None when no name in
    ``written`` does, or two give different orders.

    "de Souza Maia Maria Fernanda Nazareth Teixeira" signs as "Maria Fernanda
    Nazareth T. de Souza Maia", "Galvao de Oliviera Simone" as "Simone Galvao
    De Oliveira": `spelled_by_document` wants the same full words and found
    nobody, so the record was turned after one surname word — "Maia Maria
    Fernanda Nazareth Teixeira de Souza". The record cannot say where a
    surname of several words ends (against the signature its turn is right
    for 673 of 675 two-word records, 98 of 121 three-word, 10 of 30 four-word);
    the signature can. Only the order is taken: the words stay the record's,
    so a namesake's line could at worst reorder them."""
    words = re.sub(r"\s*/[A-Za-z]+/?(?=\s|$)", " ", record or "").split()
    suffix = [w for w in words if _is_suffix(w)]
    # a word in capitals gets a name's casing, each by itself: the record may
    # write only its surname so ("MEJIA BARBERENA Sebastian")
    words = [sec_lookup.person_display_name(w.rstrip(",")) for w in words if not _is_suffix(w)]
    plain = [("".join(_person_words(w)), w) for w in words]
    if len(plain) < 2 or any(not key for key, _ in plain):
        return None
    orders = {tuple(order) for name in written if (order := _order_of(plain, name))}
    if len(orders) != 1:
        return None
    return " ".join([*orders.pop(), *suffix])


def _order_of(plain: list[tuple[str, str]], name: str) -> list[str] | None:
    """The record's words (``plain``: key, word) arranged as ``name`` has
    them, when every word of ``name`` is exactly one of the record's: the
    same word, its initial, or — once, in a word of five letters or more —
    one letter off or two neighbours swapped ("Oliveira" for "Oliviera").
    Two words must be the same outright, and an initial that could stand for
    two of the record's words settles nothing."""
    signed = [w for w in ("".join(_person_words(part)) for part in name.split())
              if w and w not in sec_lookup._NAME_SUFFIXES]
    if len(signed) != len(plain):
        return None
    left = list(range(len(plain)))
    placed: dict[int, str] = {}
    for at, word in enumerate(signed):                       # the same word
        hit = next((i for i in left if plain[i][0] == word), None)
        if hit is not None:
            placed[at] = plain[hit][1]
            left.remove(hit)
    # Word for word the record's is `spelled_by_document`'s to judge, and it
    # has: "/s/ HUANG CHARLES" is the record copied, no order (item 233).
    if len(placed) < 2 or not left:
        return None
    misspelt = 0
    for at, word in enumerate(signed):
        if at in placed:
            continue
        if len(word) == 1:                                   # an initial for a word written out
            hits = [i for i in left if len(plain[i][0]) > 1 and plain[i][0][0] == word]
        else:
            hits = [i for i in left if _one_slip(plain[i][0], word)]
            misspelt += 1
        if len(hits) != 1 or misspelt > 1:
            return None
        placed[at] = plain[hits[0]][1]
        left.remove(hits[0])
    return [placed[at] for at in range(len(signed))]


def _one_slip(a: str, b: str) -> bool:
    """Two words of five letters or more one typing slip apart: a letter
    other, missing or added, or two neighbours swapped."""
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


#: the mark of a typed signature: "/s/", and what typing makes of it — "s/
#: Samuel H. Altman" on Oklo's 13D (findings item 348), "/s Name", "\\s\\", "(s)".
#: A slash or a bracket has to touch it: "S. Altman" and "S Altman" are initials
_SIGNED = r"[/\\(\[]+\s*s(?=[\s/\\)\]])\s*[/\\)\]]*|(?<![^\W_])s\s*[/\\)\]]+"
_SIGNATURE_MARK = re.compile(_SIGNED, re.IGNORECASE)


def without_signature_mark(signature: str | None) -> str:
    """A signature field without its mark, before the name or behind it, nor a
    footnote's. One pattern for both readers of signatures: the structured
    13D/G's here, the Form 3/4's line in `signed_names`."""
    return " ".join(_SIGNATURE_MARK.sub(" ", without_footnote_marks(signature)).split())


#: what stands around the owner's name in a Form 3/4 signature: "/s/ Rose Z.
#: Pierson, Attorney-in-Fact for Donald J. Umpleby III", "Timothy Rodgers by
#: POA from Elton C. Parker, Jr.", "/s/ By: Jennifer Neil For: Kenneth G St
#: Romain", "Maria T. Zuber / Michael P. Lapp POA"
_SIGNATURE_CUT = re.compile(
    rf"{_SIGNED}|" r"/|;|\bby\b:?|\bfor\b:?|\bfrom\b|\bas\b|\bunder\b|\bpursuant\s+to\b|\bon\s+behalf\s+of\b"
    r"|\b(?:his|her|their|an?|the)\b|\battorney(?:[-\s]+in[-\s]+fact)?\b|\bpower\s+of\s+attorney\b|\bP\.?O\.?A\.?(?=\W|$)"
    r"|\b(?:mr|mrs|ms|dr)\b\.?",
    re.IGNORECASE)


#: a period that ends the line, not a name: after a whole word ("… for Sandeep
#: Reddy."), never after an initial or a suffix ("Sharps, Robert W.", "Jr.")
_NOT_NAME_END = re.compile(r"(?<=[^\W\d_]{4})[.\s]+$")


def signed_names(signature: str | None) -> list[str]:
    """The names a Form 3/4 signature line holds, the signer's and the one
    signed for — each as written, a ", Jr." kept, and also without what
    follows a comma (", Attorney-in-Fact", ", By: …"), and without a footnote's
    mark ("… for Gill Andrews Pratt (1)": Toyota's Forms 3). Which of them is the
    reporting owner is not decided here: `spelled_by_document` takes the one
    that is the record's person, and an attorney's name is nobody's spelling
    but the attorney's."""
    out: list[str] = []
    for part in _SIGNATURE_CUT.split(without_footnote_marks(signature)):
        part = _NOT_NAME_END.sub("", part.strip(" ,:-").lstrip("."))
        words = part.split()
        if len(words) > 1 and words[0].endswith(",") and not _is_suffix(words[1]):
            # "POA for Johnson, Kimberly H.": the comma says the surname comes
            # first — the signature in the record's order is no spoken order
            out.append(sec_lookup.surname_first_to_natural(part))
            continue
        for name in (part, _NOT_NAME_END.sub("", part.split(",")[0].strip(" :-"))):
            if len(name.split()) >= 2 and name not in out:
                out.append(name)
    return out


def _is_suffix(word: str) -> bool:
    return word.strip(".,").lower() in sec_lookup._NAME_SUFFIXES


#: Item 5 of a pre-2024 text cover, up to Item 6: "…ceased to be the
#: beneficial owner of more than five percent…, check the following [X]."
_ITEM5_TEXT = re.compile(r"Item\s*5\b.{0,80}?(?:5|five)\s*(?:%|percent)\s*or\s*less(.{0,700}?)Item\s*6\b",
                         re.IGNORECASE | re.DOTALL)
#: the box ticked: "[X]", "☒", "x ." — or Wingdings' check glyphs as Latin-1
#: decodes them ("ý", "þ"; Fir Tree's 13G/A of 2019); "[ ]", "[_]" and a bare
#: "check the following." are not ticked
_TICKED = re.compile(r"check\s+the\s+following[\s:.]*(?:box)?[\s:.]*[\[(]?\s*(?:x|☒|☑|✓|✔|■|ý|þ)(?![a-z])",
                     re.IGNORECASE)
#: or said outright, without the "If": "This statement is being filed to
#: report the fact that … has ceased to be …" (T. Rowe Price's covers)
_STATED = re.compile(r"(?<![Ii]f )\bthis\s+statement\s+is\s+being\s+filed\s+to\s+report\s+the\s+fact\s+that.{0,160}?"
                     r"(?:has|have)\s*(?:\(have\)\s*)?ceased", re.IGNORECASE)
#: … unless the cover marks the line before it: T. Rowe Price's template prints
#: "Not Applicable." AND the sentence, with the X before the one that is meant —
#: "X Not Applicable. This statement is being filed …" says it has NOT ceased
#: (its 13G on Barclays of 2011, 6.0 %; findings item 308), "Not Applicable. X This
#: statement …" that it has
_NOT_APPLICABLE_MARKED = re.compile(r"(?<![a-z])[\[(_]*\s*x\s*[\])_]*\s*not\s+applicable\.?\s*this\s+statement",
                                    re.IGNORECASE)


def _parse_final_report_from_text(text: str) -> bool | None:
    """True when a text/HTML 13G cover ticks Item 5 (the filer's last report,
    findings item 35); None when the box is empty or not found."""
    import html as _html
    flat = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", text or "")))
    m = _ITEM5_TEXT.search(flat)
    if not m:
        return None
    item5 = m.group(1)
    if _TICKED.search(item5):
        return True
    return True if _STATED.search(item5) and not _NOT_APPLICABLE_MARKED.search(item5) else None


#: "Ownership of 5 percent or less of a class": above this a statement cannot be
#: its holder's last report, whatever its box says
LAST_REPORT_CEILING = 5.0


def _final_since(final, event_date: str | None, file_date: str | None,
                 percent: float | None = None) -> str | None:
    """The day a final report speaks for: a 13D's stated day of ceasing, else
    the cover's date of event, else the filing date; None when not final.

    `percent` is what the holding states. Over 5 % it is no last report
    (findings item 306): a joint statement has one box for all its holders —
    Access Industries' 13G/A on Warner Music ticks it for five co-filers at 5 %
    or less and states 72 % for Access, which was dimmed with them — and filers
    tick it by mistake (Burgundy on Cable One at 8.02 %; an original 13D with
    the day it CROSSED 5 % typed as the day it ceased). At or below 5 % the box
    still decides, never the percentage (item 35)."""
    if not final:
        return None
    if percent is not None and percent > LAST_REPORT_CEILING:
        return None
    return final if isinstance(final, str) else (event_date or file_date)
