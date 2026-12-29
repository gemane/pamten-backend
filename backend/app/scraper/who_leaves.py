"""Who leaves, what and when, in the prose of Form 8-K, Item 5.02 (findings item 471).

An announcement names more people than the one who leaves: the successor, the
colleague who takes over a committee, the new director who "retired from" a bank
years ago. Until 2026-12-29 everybody named in a sentence with a word like
"resign" was taken to leave. Of the 58 seats an 8-K had ended on dev 33 belonged
to people who still held them: Jesse Gary, appointed chief executive of Century
Aluminum, lost the seat there on the day the predecessor stepped down.

So each such word is asked whom it is about (`_who`). "Resigned", "will retire"
and "Ms. Doe's departure" are about who stands before, "the resignation of" and
"succeeds" about who stands after. The day is the one that belongs to the word
(`_when`), and what is left is what the words behind it name (`_left`): who stops
as president of a division may go on as vice chairman. No day, no end: a notice
that somebody will leave "at the annual meeting" leaves them serving.

Prose keeps its surprises, so a seat whose holder reports as an insider about a
later day stays open whatever is read here (`sec_insiders.fetch_departures`).
"""
from __future__ import annotations

import re

from app.generations import generation_marks
from app.scraper.mapper import has_entity_suffix
from app.scraper.names import same_given_name
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE, offices_ahead
from app.scraper.person_proof import _CAPITALS, _POST, _is_somebody, _plain, _words

_MONTHS = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"), 1)}
_MONTH = "(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_DAY = re.compile(rf"\b({_MONTH})\s+(\d{{1,2}})\s*,\s+(\d{{4}})\b")
#: a day with a name: "July 1, 2025 (the “Transition Date”)"
_NAMED_DAY = re.compile(rf"({_DAY.pattern})\s*\((?:the|such\s+date)\b[^()]{{0,20}}?[“\"]\s*([A-Z][\w ]*?)\s*[”\"]\)")

#: Sentence ends — not the dot of an honorific, an initial, a legal form or
#: "12:00 a.m. Central Time": cut at "Alignment Healthcare, Inc.", a sentence lost
#: who resigned. A lettered paragraph "b) On May 4, 2025 …" starts one too, and so
#: does the text behind a heading without a full stop: "Removal of Directors On …".
_SENTENCE = re.compile(
    r"(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bDr\.)(?<!\bMessrs\.)(?<!\bInc\.)(?<!\bCorp\.)(?<!\bCo\.)(?<!\bLtd\.)"
    r"(?<![\s.][A-Z]\.)(?<!\b[ap]\.m\.)(?<=[.!?;])\s+(?=[A-Z\d(“\"]|\(?[a-z]{1,4}\)\s)"
    rf"|\s+(?=(?:On|Effective(?:\s+as\s+of)?)\s+{_MONTH}\s+\d)")
#: no sentence of 713 real items has 3,000 characters; what is longer is no prose, and takes minutes
_LONGEST = 5_000

# ── The words, and on which side of them the person stands ───────────────────

_WORD = re.compile(r"""\b(?:
    (?P<by>(?:succeeded|replaced)\s+by)
  | (?P<after>succe(?:eds?|eded|eding)|replac(?:e[sd]?|ing)|(?:successor|replacement)\s+(?:to|of|for)
      |transition\s+of\s+(?:duties|responsibilities)\s+from
      |assum(?:e[sd]?|ing)\s+the\s+(?:role|position|duties|responsibilities)\s+(?:of\s+[\w ,]+?\s+)?from)
  | (?P<noun>resignations?|retirements?|departures?|death|passing|terminations?|removals?)
  | (?P<verb>resign(?:ed|s|ing)?|retir(?:e[ds]?|ing)|step(?:ped|s|ping)?\s+down|depart(?:ed|s|ing)?|ceas(?:e[ds]?|ing)
      |passed\s+away|died|(?:will|would|to|and)\s+leave|leaving|separated\s+from|no\s+longer\s+serv\w+
      |not\s+(?:to\s+|be\s+)?stand(?:ing)?\s+for\s+re-?election|transition(?:s|ed|ing)?\s+from
      |terminat(?:e[ds]?|ing)|remov(?:e[ds]?|ing))
)\b""", re.I | re.X)
#: said of what has happened: dated by the sentence or the filing when it gives no day of its own
_PAST = re.compile(r"\b(?:resigned|retired|passed\s+away|died|ceased|stepped\s+down|departed|separated\s+from|(?<!\bbe )removed|"
                   r"(?:was|were|has|have|had|Company|Board)\s+(?:been\s+)?terminated|succeed(?:s|ed)|replac(?:es|ed)|"
                   r"(?:was|were|been)\s+(?:succeeded|replaced)\s+by|"
                   r"assum(?:es|ed)\s.*|transition\s+of\s.*)$", re.I)

#: No event: the end of a term ("until his successor is elected and qualified or
#: until his earlier death, resignation or removal") …
_ENDS = r"(?:death|resignation|retirement|disability|incapacity|disqualification|removal|termination)"
_TERM = re.compile(rf"\b(?:earlier\s+)?{_ENDS}s?(?:(?:\s*,\s*(?:or\s+)?|\s+or\s+)(?:\w+\s+){{0,2}}?{_ENDS})+\b|\bearlier\s+{_ENDS}\b", re.I)
#: … a contract's "if" …
_IF = re.compile(r"\b(?:if|in\s+the\s+event|unless|whether|should|earlier\s+of|date\s+on\s+which)\b[^;]{0,250}$", re.I)
#: … a time told by one ("a director until he retired") …
_UNTIL = re.compile(r"\b(?:until|prior\s+to|before|since|after)\b[^;,]{0,60}$", re.I)
#: … or a word that describes somebody ("the retired chairman of BASF", "retiring director John Doe")
_DESCRIBES = re.compile(rf"\s+(?:(?!(?:as|from|on|in|at|and|to|with|after|upon|effective|his|her|their|the)\b)"
                        rf"[\w-]+\s+){{0,3}}?{_POST.pattern}", re.I)

#: "was terminated" is said of who stands before, "the Board removed" of who stands after
_IS_ENDED = re.compile(r"\b(?:(?:was|were|been|be|is|are|being)\s+|(?:employment|services?)\b[^.;,]{0,60})$", re.I)
_HIS_JOB = re.compile(r"\s+(?:his|her|their)\s+(?:[\w-]+\s+){0,2}(?:employment|services?)\b", re.I)
#: … and "the time sharing agreement between Mr. Doe and Altria has been terminated" of a paper
_A_PAPER = re.compile(r"\b(?:agreement|plan|contract|lease|arrangement|program)s?\b(?!.*\bemployment\b)", re.I)
_HIS = re.compile(r"\b(?:his|her|their)\s+(?:[\w-]+\s+){0,3}$", re.I)
_THEIRS = re.compile(r"['’]s?\s+(?:[\w-]+\s+){0,4}$")
_OF = re.compile(r"\s+of\s+", re.I)

# ── Who is named ─────────────────────────────────────────────────────────────

_MR = r"(?:Mr|Ms|Mrs|Dr|Messrs)\b\.?"
#: the capitalised words before a surname, the honorific among them
_BEFORE_A_SURNAME = re.compile(rf"(?:{_MR}\s+)?(?:[A-Z][\w.’'-]*\s+){{0,3}}$")
_MARK = re.compile(r",?\s+(?:Jr|Sr|II|III|IV)\b\.?")
_SOMEBODY = re.compile(rf"\b{_MR}\s+(?:[A-Z][\w.’'-]*\s+){{0,2}}[A-Z][\w’'-]+")
#: capitalised words of a contract or a business, which are nobody
_NO_NAME = re.compile(
    r"\b(?:Date|Agreement|Plans?|Period|Reason|Cause|Change|Control|Closing|Merger|Release|Award|Policy|Capital|Payments?|"
    r"Part(?:y|ies)|Time|Act|Law|Section|Exhibit|Item|Form|Class|Term|Letter|Notice|Statement|Election|Resignation|Retirement|"
    r"Departure|Departing|Transition|Separation|Severance|Employment|Compensation|Human|Investor|Relations|Marketing|Finance|"
    r"Financial|Accounting|Operating|Operations|Legal|Strategy|Product|Sales?|Corporate|Governance|Qualif\w+|Terminat\w+|"
    r"Amend\w+|Restated|Position|Performance|Units?|Options?|Transaction|Cash|Equity|Incentive|Bonus|Rights|Bylaws|"
    r"Development|Affairs|Projects|Delivery|Growth|Solutions|Ventures?|Opportunities|Gas|Real|Estate|Holdings?|Brands?)\b")

#: two people in one breath: "Eve Howard and Deneen Howell", "Ms. Howard's and Ms. Howell's"
_JOINS = re.compile(r"^(?:['’]s?)?\s*,?\s*(?:(?:and|or|nor|&)\s+)?$", re.I)
_AND = re.compile(r"\b(?:and|or|nor)\b|&", re.I)
#: … and with their offices: "Drew Buckley, Chief Executive Officer, Kate Suhadolnik, …"
_OFFICE_BETWEEN = re.compile(r"^,\s+(?!(?:and|who|will|was|has)\b)[^.;()]{3,90}?(?:,\s*(?:and\s+)?|\s+and\s+)$", re.I)
_VERB = re.compile(r"\b(?:who|whom|which|that|will|would|was|were|is|are|has|have|had|to|by|after|following|with|"
                   r"appoint\w*|elect\w*|succe\w*|replac\w*)\b", re.I)


class _People:
    """The people an item names: ours, each under the name we list them by, and
    everybody else (None)."""

    def __init__(self, text: str, names: list[str], issuer: str | None):
        self.text = text
        self.firm = {w for w in re.findall(r"[^\W\d_]{4,}", (issuer or "").casefold())}
        self.ours = []
        for name in names:
            words = _words(name)
            if not words:
                continue
            # a father and his son on one list: "Thomas S. Murphy" is not the "Jr."
            if generation_marks(name) and [_words(n) for n in names].count(words) > 1 and not _MARK.search(text):
                continue
            # listed as "Andrew Justin Mackenzie Thomson", spoken of as "Justin Thomson"
            first, last = words
            given = tuple(w for w in (x.strip(".,") for x in _plain(name).split()) if w != last and (w == first or len(w) > 2))
            # EDGAR's "Demuro Gerard J" is the filing's "DeMuro"; a name all in capitals is a company's: "Example SA"
            capitals = "" if last.isupper() else rf"(?!{re.escape(last.upper())}\b)"
            surname = re.compile(rf"\b{capitals}{re.escape(last[0])}(?i:{re.escape(last[1:])})\b(?!-\w)")
            spoken = [self._spoken(text, m, given) for m in surname.finditer(text)]
            # "Mr. Smith" is ours when the item names no other Smith (ONEOK's board has a Gerald and a Wayne)
            only_one = not any(kind == "other" for kind, _ in spoken)
            self.ours.append((name, given, surname, only_one))

    @staticmethod
    def _spoken(text: str, surname: re.Match, given: tuple[str, ...]) -> tuple[str, int]:
        """How a surname is met: ("full", start) with a given name that is ours,
        ("mr", start), ("other", …) with somebody else's, ("", …) alone."""
        before = _BEFORE_A_SURNAME.search(text, max(0, surname.start() - 80), surname.start())
        words = list(re.finditer(r"\S+", before.group(0)))
        other = False
        for w in reversed(words):
            word, at = w.group(0).strip("."), before.start() + w.start()
            if re.fullmatch(_MR.replace(r"\b\.?", ""), word):
                return ("other" if other else "mr"), at
            if any(word[:3].casefold() == g[:3].casefold() or same_given_name(word, g) for g in given):
                return "full", at
            other = other or len(word) > 1
        return ("other" if other else ""), surname.start()

    def named_in(self, sentence: str) -> list[tuple[int, int, str | None]]:
        """(start, end, our name or None) of everybody the sentence names, in its order."""
        found = []
        for name, given, surname, only_one in self.ours:
            for m in surname.finditer(sentence):
                kind, start = self._spoken(sentence, m, given)
                if kind == "full" or kind == "mr" and only_one:
                    mark = _MARK.match(sentence, m.end())
                    if mark and not generation_marks(name) and len(name.split()) > 2:
                        continue          # "Arthur Sulzberger, Jr." is not Arthur G. Sulzberger
                    found.append((start, mark.end() if mark else m.end(), name))
        for rx in (_SOMEBODY, _CAPITALS):
            for m in rx.finditer(sentence):
                if any(m.start() < end and start < m.end() for start, end, _ in found):
                    continue
                if rx is _SOMEBODY or self._a_person(m.group(0)):
                    found.append((m.start(), m.end(), None))
        return sorted(found, key=lambda f: (f[0], f[2] is None))

    def _a_person(self, words: str) -> bool:
        return _is_somebody(words) and not _NO_NAME.search(words) \
            and not self.firm & {re.sub(r"['’]s$", "", w) for w in words.casefold().split()}


def _in_one_breath(sentence: str, named: list, at: int, step: int) -> list[tuple[int, int, str | None]]:
    """Those named together with ``named[at]``, going back (``step`` -1) or on
    (1). A list has an "and" before its last name: in "the start date of his
    successor John Roe, Ms. Doe will be retiring" there is one."""
    group, listed = [named[at]], 1
    while 0 <= at + step < len(named):
        a, b = sorted((named[at], named[at + step]))
        twice = a[1] > b[0]                 # one mention that fits two of ours
        between = sentence[a[1]:b[0]]
        if not twice:
            if not (_JOINS.match(between) or _OFFICE_BETWEEN.match(between)):
                break
            if step < 0 and listed == 1 and not _AND.search(between):
                break
        at += step
        group.append(named[at])
        if step < 0 or twice and listed == len(group) - 1 or _AND.search(between):
            listed = len(group)
    return group[:listed]


def _who(sentence: str, named: list, word: re.Match) -> tuple[list[tuple[int, int, str | None]], int]:
    """Whom a word is about, and where what is said of them all goes on."""
    before, after, end = sentence[:word.start()], sentence[word.end():], word.end()
    left = [i for i, p in enumerate(named) if p[1] <= word.start()]
    right = [i for i, p in enumerate(named) if p[0] >= end]

    def who_stands_after() -> tuple[list, int]:
        if not right or _VERB.search(after[:named[right[0]][0] - end]):
            return [], end
        group = _in_one_breath(sentence, named, right[0], 1)
        return group, group[-1][1]

    def who_stands_before() -> tuple[list, int]:
        return (_in_one_breath(sentence, named, left[-1], -1) if left else []), end

    if word.group("after"):
        return who_stands_after()
    if word.group("by"):                             # "was succeeded by Jane Roe as Chief Financial Officer"
        return who_stands_before()[0], named[right[0]][1] if right else end
    if word.group("noun"):
        if _OF.match(after):
            return who_stands_after()
        if left and _THEIRS.fullmatch(sentence, named[left[-1]][1], word.start()):
            return who_stands_before()
        if not _HIS.search(before):
            return [], end
        return who_stands_before() if left else ((_in_one_breath(sentence, named, right[0], 1) if right else []), end)
    text = word.group("verb").lower()
    if text.startswith(("retir", "depart", "leaving")) and _DESCRIBES.match(after):
        return [], end
    if text.startswith(("terminat", "remov")) and not _HIS_JOB.match(after):
        if not _IS_ENDED.search(before):
            return who_stands_after()
        if _A_PAPER.search(before):
            return [], end
    if text.startswith("transition") and right and not after[:named[right[0]][0] - end].strip():
        return [], end                               # "with related duties expected to transition from Mr. Doe to Ms. Roe"
    return who_stands_before()


# ── When ─────────────────────────────────────────────────────────────────────

#: what else a sentence reports: a day behind one of these is that event's
_BEGINS = re.compile(
    r"\b(?:appoint|elect(?!ion)|increas|commenc(?!ement)|bec[oa]m|assum|named\b(?!\s+executive)|promot|join|beg[ai]n|"
    r"(?:select|enter|inform)(?:s|ed|ing)?\b|"
    r"approv|(?:will|shall|would)\s+(?:be\s+(?!effective)|serve|receive|continue|remain|become)|agreement\b|"
    r"succeed|replac|notif|announc|the\s+Board\s+(?:\w+\s+)?(?:\w+ed|took|chose|has|will)\b)", re.I)
_AUXILIARY = re.compile(r"\b(?:will|shall|would|to|intends?\s+to)\s+(?:be\s+)?$", re.I)
_EFFECTIVE = re.compile(r"\beffective\b[^;,]{0,60}$", re.I)
_ON = re.compile(r"(?<!,)\s(?:on|as\s+of)(?:\s+or\s+about)?\s*$")
_EFFECTIVE_FIRST = re.compile(rf"\W*effective\b[^;,]{{0,60}}?{_DAY.pattern}\W*(?=(?:as|from)\b)", re.I)
#: an end that a later day decides
_LATER = re.compile(r"[^;]{0,160}?\beffective\b[^;]{0,100}?\b(?:meeting|successor|appointment|election)\b", re.I)
_AT_ONCE = re.compile(r"[^;]{0,160}?\beffective\s+immediately\b(?!\s+(?:prior|before|after|following|upon))", re.I)


def _iso(m: re.Match) -> str:
    return f"{int(m.group(3)):04d}-{_MONTHS[m.group(1).lower()]:02d}-{int(m.group(2)):02d}"


def _when(sentence: str, word: re.Match, end: int, reported: str | None) -> tuple[str | None, bool]:
    """The day a word belongs to, and whether the sentence states it as its day."""
    head, tail = sentence[:word.start()], sentence[end:]
    if _IF.search(head):
        return None, False
    begins, another_end = _BEGINS.search(tail), _WORD.search(tail)
    said = tail[:begins.start()] if begins else tail
    # "resigned on May 2, 2025, effective as of June 1, 2025" — but in "appointed Mr. Poe to fill the vacancy
    # resulting from the resignation of Ms. Doe on May 2, 2025, effective June 1, 2025" he begins that day
    order = (_ON, _EFFECTIVE) if re.search(r"\bvacan", head, re.I) else (_EFFECTIVE, _ON)
    # "will cease to be President as of July 22, and her employment was terminated effective August 15": the nearer one
    for part in (said[:another_end.start()], said) if another_end else (said,):
        for belongs in order:
            for m in _DAY.finditer(part):
                if belongs.search(part[:m.start()]):
                    return _iso(m), True
    # "Effective January 1, 2027, Ms. Doe will retire" — or the day the successor begins, but not
    # "Effective February 6, 2024, Mr. Poe will share the title with Ms. Doe until her resignation takes effect"
    another, told_by_it = bool(word.group("after") or word.group("noun")), _UNTIL.search(head)
    for m in _DAY.finditer(head) if not (word.group("noun") and told_by_it) else ():
        if _EFFECTIVE.search(head[:m.start()]) or word.group("after") and _ON.search(head[:m.start()]):
            if another or not _BEGINS.search(_AUXILIARY.sub("", head[m.end():])):
                return _iso(m), not another
    at_once = bool(_AT_ONCE.match(said))                # "effective immediately" states a day: the sentence's
    if told_by_it or not at_once and (_LATER.match(said) or not _PAST.search(head[-20:] + word.group(0))):
        return None, False
    for m in _DAY.finditer(head):
        if not re.search(r"\b(?:since|from|dated|until|to)\s*$", head[:m.start()], re.I):
            return _iso(m), at_once
    return reported, at_once


# ── What is left ─────────────────────────────────────────────────────────────

#: where the words about the post end: its day, its reason, what it was not …
_REASON = re.compile(rf"\b(?:effective|(?:on|as\s+of|by)\s+{_MONTH}|in\s+(?:connection|order)|due\s+to|upon|following|pursuant|"
                     r"(?:was|were|is|are)\s+not|had|to\s+(?:pursue|accept|focus|take|attend|spend|assume|join|devote)|"
                     # … and the next one: "and serve as Executive Chairman", "but not as a director" (not "cease to serve as")
                     r"but|while|(?:al)?though|(?<!^)(?<!^\s)(?:and|to)\s+(?:will\s+)?(?:serv|act\b|mov|transition|retain|keep|remain|continu)\w*)\b", re.I)
_DEFINED = re.compile(r"\s*\([^()]*[\"“][^()]*\)")          # Herc Holdings Inc. (the “Company”)
_COMMITTEE = re.compile(r"""
    (?:\b(?:as|an?|the|its|his|her|their|each|every|any|all|both|such|other|of|on|from|and|[Mm]ember\w*|[Cc]hair\w*)\s+)*
    (?:(?!(?:Board|Directors?|Trustees?|Company|Corporation|Registrant|Fund|Trust|Officer|President|Chair\w*|Secretary|Treasurer
          |Counsel)\b(?!['’]))[A-Z][\w&’'-]*,?\s+(?:(?:and|&)\s+)?)*
    (?:(?:audit|compensation|nominating|corporate|governance|strategic|planning|finance|risk|executive|board|and),?\s+)*
    [Cc]ommittees?\b(?:\s+(?:[Cc]hair|member)\w*)?
    (?:\s+(?:thereof|of\s+the\s+(?:\S+\s+)?[Bb]oard\b(?:\s+of\s+(?:Directors|Trustees))?))?""", re.X)
_A_POST = re.compile(r"\b(?:board|director|trustee|chair|officer|president|counsel|secretary|treasurer|controller|head\b|company|employ)", re.I)

_THE_CHAIR = re.compile(r"\bchair\w*\s+of\s+(?:(?:the|its|our|[\w.&]+['’]s)\s+)*board(?:\s+of\s+(?:directors|trustees))?", re.I)
_THE_BOARD = re.compile(r"\b(?:[Bb]oards?|[Rr]e-?election)\b|(?<![Mm]anaging )\b(?:[Dd]irectors?|[Tt]rustees?)\b(?:\s+of\s+(?P<of>[A-Z]\w+))?")
_TITLE = re.compile(r"(?:\b(?:as|be|(?:appointed|named|promoted)\s+to|(?:role|position|office)s?\s+of)|^\s*,?)\s+(?:(?:an?|the|its|our|[\w.&]+['’]s?)\s+)*"
                    r"(?=[A-Z](?![\w.&]*['’])|president|chief|general\s+counsel|chair|vice|principal|interim|acting|director|trustee)")
#: a rank says nothing of what somebody did: who gives it up gives up everything
_RANK = re.compile(r"(?:(?:Executive|Senior|Group|Corporate)\s+)*Vice[\s-]+President\s*(?:$|[.,;]\s*$|of\s+(?:the\s+)?(?P<of>[A-Z][\w-]*))")

_YEAR = re.compile(rf"\bin\s+(?:({_MONTH})\s+(?:of\s+)?)?((?:19|20)\d\d)\b")
_FIRM = r"(?P<firm>[A-Z][\w&’'-]*(?:,?\s+(?:[A-Z&][\w&.’'-]*|of(?=\s+[A-Z])))*)"
_THE_FIRM = re.compile(rf"\s*(?:from\s+)?(?:[Tt]he\s+)?(?:(?P<company>company)\b|{_FIRM})")
_OF_A_FIRM = re.compile(rf"\b(?:of|at|with|from)\s+(?:the\s+)?{_FIRM}")
_FROM_A_FIRM = re.compile(rf"\s*(?:from\s+)?(?:the\s+)?(?!{_MONTH}\b){_FIRM}")
_THE_COMPANY = {"company", "corporation", "registrant", "trust", "fund", "bank", "partnership"}

#: who stops in one post may go on in another: "Mr. Doe will continue to serve as Chairman of the Board" — not who is
#: "a consultant to the Board", nor in "no family relationship with any person chosen to become a director" …
_GOES_ON = re.compile(
    r"(?<!chosen to )(?<!selected to )(?<!nominated to )\b(?:remain|continue|stay|serve|become)\s+(?:to\s+(?:serve|be)\s+)?(?:as\s+)?(?:(?:an?|the|its|our)\s+)?"
    r"(?:on\s+[^.;,]{0,60}?\bboard\b|(?:(?!(?:to|of|for|with|and|managing)\b)[\w-]+\s+){0,2}?(?:director|chair(?:man|woman|person)?)\b"
    r"|member\s+of\s+[^.;,]{0,60}?\bboard\b)", re.I)
#: … but "until then" says what ends
_TILL_THEN = re.compile(r"\b(?:until|through)\s+(?:(?:his|her|their|the)\s+(?:\w+\s+)?(?:retirement|resignation|departure)|then|(?:that|such)\s+(?:date|day|time))\b", re.I)
_TILL = re.compile(rf"\b(?:until|through)\s+{_DAY.pattern}", re.I)


def _firm_words(name: str | None) -> set[str]:
    return set(re.findall(r"[^\W\d_]{3,}", (name or "").casefold())) - {"the", "inc", "corp", "ltd", "llc"}


def _what(sentence: str, named: list, end: int) -> str:
    """What the words behind say of the one who leaves: up to the day, the
    reason, the next person or the next event."""
    first = _EFFECTIVE_FIRST.match(sentence, end)          # "resigned, effective May 1, 2026, as members of the Board"
    end = first.end() if first else end
    rest = sentence[end:]
    stops = [p[0] - end for p in named if p[0] >= end] + [m.start() for rx in (_BEGINS, _WORD, _REASON) for m in [rx.search(rest)] if m]
    return _DEFINED.sub("", rest[:min(stops, default=None)])


def _seats(words: str, issuer: set[str]) -> tuple[str, ...] | None:
    """The seats some words name, as the graph calls them: () is every seat —
    nothing is named, or the company or the employment is —, None is no seat,
    only a committee's."""
    plain = _COMMITTEE.sub(" ", words)
    if plain != words and not _A_POST.search(plain):
        return None
    firm = _THE_FIRM.match(plain)
    if re.search(r"\bemploy", plain, re.I) or firm and (firm.group("company") or not re.search(r"['’]s\b|\bBoard\b", firm.group("firm"))
                                                      and _firm_words(firm.group("firm")) & (issuer | _THE_COMPANY)):
        return ()
    titles = [plain[m.end():] for m in _TITLE.finditer(plain)]
    seats = [office for title in titles for office in offices_ahead(title)]
    if any(not m.group("of") or m.group("of").casefold() in issuer | _THE_COMPANY for m in _THE_BOARD.finditer(_THE_CHAIR.sub(" ", plain))):
        seats.append("Director")
    for title in titles if not seats else ():
        rank = _RANK.match(title)
        if not rank or rank.group("of") and rank.group("of").casefold() not in issuer | _THE_COMPANY:
            return (OTHER_OFFICE,)
    return tuple(dict.fromkeys(seats))


def _left(sentence: str, named: list, word: re.Match, end: int, issuer: set[str]) -> tuple[str, ...] | None:
    """Which seats a word ends (as `_seats`)."""
    if re.match(r"death|passing|passed|died", word.group(0), re.I):
        return ()
    if "stand" in word.group(0):
        return ("Director",)
    what = _what(sentence, named, end)
    if (word.group("verb") or "").lower().startswith("transition"):       # "from President and COO to President and CEO"
        old, _, new = re.sub(r"\bto\b", "\0", what, count=1).partition("\0")
        return tuple(s for s in _seats(old, issuer) or () if s not in (_seats(f", {new}", issuer) or ())) or (EVERY_OFFICE,)
    seats = _seats(what, issuer)
    if seats == () and word.group("after"):         # the office is the successor's: "appointed CFO to succeed Ms. Doe"
        start = max([p[1] for p in named if p[1] <= word.start()] + [0])
        seats = _seats(_DEFINED.sub("", sentence[start:word.start()]), issuer)
    elif seats == () and end > word.end():          # "removed from the Board without cause each of Mr. Roe and Ms. Doe"
        seats = _seats(_DEFINED.sub("", sentence[word.end():min(p[0] for p in named if p[0] >= word.end())]), issuer)
    return seats


def _stay_on_the_board(sentence: str, named: list) -> list[tuple[str, str | None]]:
    """Who the sentence says will still be a director or the chairman, and until
    when, if it says a day."""
    out = []
    for m in _GOES_ON.finditer(sentence):
        who, till = [p for p in named if p[1] <= m.start()], _TILL.search(sentence, m.end())
        if who and not _TILL_THEN.search(sentence, m.end()):
            out.append((who[-1][2], _iso(till) if till else None))
    return out


def _elsewhere(said: str, issuer: set[str], reported: str | None) -> bool:
    """Whether it was another company's: "retired from Walmart Inc.", "retired in
    June 2021 as a tax partner of Ernst & Young LLP", "left Stanford University"."""
    year = _YEAR.search(said)
    if year and reported:
        month = f"-{_MONTHS[year.group(1).lower()]:02d}" if year.group(1) else ""
        if year.group(2) + month < reported[:4 + len(month)]:
            return True
    firm = next((m for m in _OF_A_FIRM.finditer(said) if has_entity_suffix(m.group("firm"))), None) or _FROM_A_FIRM.match(said)
    words = _firm_words(firm.group("firm")) if firm and issuer else set()
    return bool(words) and not words & (issuer | _THE_COMPANY) and not _A_POST.search(firm.group("firm"))


def _the_successor_begins(sentence: str, named: list, word: re.Match, before: str) -> str | None:
    """"The Board appointed Ben Borders …, effective January 1, 2026. Mr. Borders
    succeeds Chris Kondo": the day in the sentence before that names the successor."""
    successor = [p for p in named if p[1] <= word.start()]
    if not word.group("after") or not successor or sentence[:successor[-1][1]].split()[-1] not in before:
        return None
    return next((_iso(m) for m in _DAY.finditer(before) if _EFFECTIVE.search(before[:m.start()])), None)


def leavers(text: str, names: list[str], reported: str | None, issuer: str | None = None) -> list[dict]:
    """Which of ``names`` the item says are leaving: {name, until, role, sentence}
    for each seat, the earliest first. ``role``: the office as the graph calls
    it, `OTHER_OFFICE`, `EVERY_OFFICE`, or None for every seat. ``reported``:
    the day of the event the 8-K reports, for what has happened on no day the
    text gives. ``issuer``: the company's names.

    An item says it more than once. A day given as that of the change beats the
    day of the announcement or of the filing, and the earliest such day beats a
    later one: Steven Nicola's office went to a successor on December 1, 2025,
    the retirement followed on December 31. "Mr. Roe succeeds Ms. Doe" alone is
    every seat, beside "who resigned as Chief Executive Officer" it says no more."""
    for day in _NAMED_DAY.finditer(text):
        text = re.sub(rf"\b[Tt]he\s+{re.escape(day.group(5))}\b(?!\s*[”\"])", day.group(1), text)
    people, firm, said, stay = _People(text, names, issuer), _firm_words(issuer), [], []
    sentences = [s for s in _SENTENCE.split(text) if len(s) <= _LONGEST]
    for before, sentence in zip(["", *sentences], sentences):
        plain = _TERM.sub(lambda m: " " * len(m.group(0)), sentence)
        words = list(_WORD.finditer(plain))
        named = people.named_in(plain) if words or _GOES_ON.search(plain) else []
        stay += _stay_on_the_board(plain, named)
        for word in words:
            who, end = _who(plain, named, word)
            if not any(name for _, _, name in who) or _elsewhere(_what(plain, named, end), firm, reported):
                continue
            seats = _left(plain, named, word, end, firm)
            until, stated = _when(plain, word, end, reported) if seats is not None else (None, False)
            begins = None if stated or not until else _the_successor_begins(plain, named, word, before)
            until, stated = (begins, True) if begins else (until, stated)
            for _, stop, name in who if until else ():
                # "terminated Drew Buckley, Chief Executive Officer, and Kelly Goodman, General Counsel": to each their own
                own = _seats(_what(plain, named, stop), firm) if word.end() < stop <= end else None
                if name:
                    said.append((name, until, stated, set(own or seats), bool(word.group("after")), sentence.strip()))
    out: dict[tuple, dict] = {}
    for name, until, stated, seats, succeeded, sentence in sorted(said, key=lambda s: s[1]):
        others = [s for s in said if s[0] == name]
        if not stated and any(day_given and (not seats or not other or seats & other) for _, _, day_given, other, _, _ in others) \
                or succeeded and not seats and any(other for _, _, _, other, _, _ in others):
            continue
        stays = any(n == name and (till is None or till > until) for n, till in stay)
        for role in sorted(seats) or (EVERY_OFFICE if stays else None,):
            out.setdefault((name, role), {"name": name, "until": until, "role": role, "sentence": sentence[:300]})
    return list(out.values())
