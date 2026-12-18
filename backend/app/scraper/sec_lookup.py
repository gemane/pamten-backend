"""
SEC EDGAR — from a name to its filer.

A company: the tickers file, then EDGAR's company-name index (10-K filers,
20-F filers, then an exact name among every registrant — read from the bulk
name list where it is configured), then full-text search. A person: the CIKs
filed under their name.

Source, rate limits and licence: see `sec_edgar`.
"""

import re
import logging
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher

import httpx
from app.scraper.mapper import (fold_apostrophes, name_key, strip_edgar_tag,
                                strip_partnership_form, strip_trailing_forms, trailing_form)
from app.scraper import sec_client
from app.scraper.names import restore_mc

log = logging.getLogger(__name__)
MAX_PERSON_CANDIDATES = 5   # filers a person's name search returns, tried in turn
# … and from the bulk name list: it lists every filer of the name, not only
# those with a Form 4, so the right one stands further down (John W. Stanton:
# sixth of seven). Measured on 300 people: 5 finds 91 of the stored CIKs, 10
# finds 95, more finds no more; a candidate with no Form 4 costs one request.
LIST_PERSON_CANDIDATES = 10

# Module-level cache for the tickers file (populated on first use per process)
_tickers_cache: dict | None = None


# ── Name helpers ──────────────────────────────────────────────────────────────

#: Legal forms that are initials, kept in capitals when an ALL-CAPS name is
#: brought to ordinary casing; "Inc", "Corp", "Ltd", "Co" are words and are not.
_FORM_INITIALS = {"LLC", "L.L.C.", "LP", "L.P.", "LLP", "L.L.P.", "LLLP", "PLLC", "PLC", "GP", "N.A.", "S.A.",
                  "N.V.", "B.V.", "P.C.", "S.P.A.", "USA", "US", "U.S.", "UK"}
#: The same, where the letters are also a word or a syllable: only as the
#: name's last word ("UBS AG", "BANK OF AMERICA NA", not "SA" in a name's middle).
_FORM_INITIALS_LAST = {"NA", "SA", "AG", "NV", "BV", "SE", "PC", "KG", "AB", "AS", "OY"}
_ROMAN = re.compile(r"^(?=[IVX])X{0,2}(?:IX|IV|V?I{0,3})$")
_WORD = re.compile(r"[^\W\d_]+")
_POSSESSIVE = re.compile(r"(?<=['’])S\b")


def holder_display_name(raw: str) -> str:
    """A 13D/G filer's name as the graph shows it (findings item 182).

    A name the filing writes in ordinary casing is kept as written: `.title()`
    on every name turned "Sr One Capital Management, LLC" into "… Llc" and
    "NEA 18 Venture Growth Equity, L.P." into "Nea 18 …", while the same
    filer named as a group's member kept its spelling — two names for one
    node, and the first filing read chose. Only a name wholly in capitals
    ("VANGUARD GROUP INC", EDGAR's older conformed names) is brought to
    ordinary casing, word by word, and there the initials of a legal form and
    a roman numeral stay as they are: "NGP XI US HOLDINGS, L.P." → "Ngp XI US
    Holdings, L.P.". What an all-capitals name's other initials stand for
    (NGP) cannot be told from the name.
    """
    name = re.sub(r"\s+", " ", raw or "").strip()
    if not name or any(c.islower() for c in name):
        return name
    words = name.split(" ")
    out = []
    for i, word in enumerate(words):
        bare = word.strip(",;()")
        if (bare in _FORM_INITIALS or _ROMAN.match(bare)
                or (i == len(words) - 1 and i > 0 and bare in _FORM_INITIALS_LAST)):
            out.append(word)
        else:
            # each run of letters ("O'NEIL" → "O'Neil"), but not a possessive's s ("MCDONALD'S")
            out.append(_POSSESSIVE.sub("s", _WORD.sub(lambda m: m.group(0).capitalize(), word)))
    return " ".join(out)


def person_display_name(raw: str) -> str:
    """A human being's name in a name's casing. Written in ordinary casing it
    is kept as written; wholly in capitals — EDGAR's older records, a Form D's
    typed fields — each run of letters gets its capital ("O'BRIEN" → "O'Brien",
    "YUN-LIEN" → "Yun-Lien") and a generation's numeral stays ("CHODAK PAUL
    III").

    Not `holder_display_name`, which is a company's: it keeps the initials of
    a legal form and every roman numeral, so "XI JINPING" read "XI Jinping",
    "LI NA" "Li NA" and "NGUYEN VI" "Nguyen VI" (findings item 223)."""
    name = re.sub(r"\s+", " ", raw or "").strip()
    if not name or any(c.islower() for c in name):
        return name
    words = name.split(" ")
    # capitals do not carry a "Mc" surname's second capital: "MCCARTHY" (item 222)
    return restore_mc(" ".join(
        word if i and word.strip(".,").lower() in _GENERATION_NUMERALS
        else _WORD.sub(lambda m: m.group(0).capitalize(), word)
        for i, word in enumerate(words)))


#: a generation written as a numeral — kept in capitals, and never a name's first word
_GENERATION_NUMERALS = {"ii", "iii", "iv"}

#: words a surname begins with: "von Ahn Luis", "VAN DER MERWE JOHN"
_SURNAME_PARTICLES = {"VON", "VAN", "DE", "DEL", "DELLA", "DI", "DA", "DOS", "DU",
                      "LA", "LE", "DER", "DEN", "TER", "ST"}


def surname_first_to_natural(name: str) -> str:
    """A person's name as EDGAR's filer record writes it — surname first,
    "Icahn Carl C", "Timken Ward J Jr" — in the order it is spoken: "Carl C
    Icahn", "Ward J Timken Jr" (findings item 184). The words are moved, never
    respelt; a surname keeps the particles it begins with ("von Ahn Luis" →
    "Luis von Ahn"), and loses the comma some records set after it. One word,
    or nothing but a surname, stays as it is."""
    words = re.sub(r"\s+", " ", name or "").strip().split(" ")
    suffix = []
    while len(words) > 1 and words[-1].strip(".,").lower() in _NAME_SUFFIXES:
        suffix.insert(0, words.pop())
    cut = 1
    while cut < len(words) - 1 and words[cut - 1].strip(".,").upper() in _SURNAME_PARTICLES:
        cut += 1
    if len(words) < 2:
        return " ".join(words + suffix)
    # "BIGLARI, SARDAR": the comma said the surname comes first, and goes with it
    surname = words[:cut - 1] + [words[cut - 1].rstrip(",")]
    given = words[cut:]
    # a suffix set right after the surname — "Umpleby III Donald J", "Parker,
    # Jr. Elton C." — belongs to the surname's end as well (findings item 186:
    # "Iii Donald J Umpleby")
    if len(given) > 1 and given[0].strip(".,").lower() in _NAME_SUFFIXES:
        suffix.insert(0, given.pop(0).rstrip(","))
    return " ".join(given + surname + suffix)


def person_record_name(record: str) -> str:
    """A person as the graph shows them, from EDGAR's record of the filer —
    the owner name of a Form 3/4, a row of the issuer's owner list — where no
    document spells the person (`sec_13dg_text.spelled_by_document`).

    EDGAR's own words, moved and never respelt (findings item 186): the record
    is in ordinary casing more often than not ("McAllister Kevin Gregory",
    "O'Toole Amie Thuener", "Lee Irene Yun-Lien", "Hunt James W III"), and
    capitalising word by word made "Kevin Gregory Mcallister", "Amie Thuener
    O'toole", "Irene Yun-lien Lee", "James W Iii Hunt" — 122 of dev's 1,760
    SEC persons. Only a record wholly in capitals is brought to ordinary
    casing (`person_display_name`: "O'BRIEN" → "O'Brien", "III" kept). The
    state tag some records carry ("KEOUGH DONALD R /NY") is no part of a name."""
    name = re.sub(r"\s*/[A-Za-z]+/?(?=\s|$)", " ", record or "")
    words = re.sub(r"\s+", " ", name).strip().split(" ")
    run = _capital_surname_run(words)
    if not run:
        return surname_first_to_natural(person_display_name(name))
    surname, given, suffix = words[:run], words[run:], []
    for part in (surname, given):
        while len(part) > 1 and part[-1].strip(".,").lower() in _NAME_SUFFIXES:
            suffix.insert(0, part.pop().rstrip(","))
    surname[-1] = surname[-1].rstrip(",")
    return " ".join(given + person_display_name(" ".join(surname)).split(" ") + suffix)


def _capital_surname_run(words: list[str]) -> int:
    """How many words a record's surname has, where the record itself marks
    it: the surname in capitals before given names in ordinary casing —
    "FERGUSON Lewis H", "GARCIA NARANJO ALVAREZ Guillermo" (findings item
    232). 0 when it marks none: a record wholly in capitals or with none
    leading, and one whose other words are only initials.

    Filers outside the United States type their record this way. Of dev's 15
    such records the 12 whose owner signs their own form all sign with exactly
    these words as the surname, two or three of them — where the one-word rule
    of `surname_first_to_natural` made "NARANJO ALVAREZ Guillermo GARCIA", and
    the capitals stayed because a record with any lower-case letter is taken
    as properly written."""
    run = 0
    for word in words:
        if not word.isupper():
            break
        run += 1
    rest = words[run:]
    if not run or not any(c.islower() for w in rest for c in w):
        return 0
    return run


#: EDGAR's tags on a filer record that is not one person's bare name: "ET AL"
#: after the lead filer of a group, and the slash tags ("/NY/", "CO/IL", "/ADR").
_RECORD_TAG = re.compile(r"/|\bET\s+AL\.?\s*$", re.IGNORECASE)


def is_tagged_record(name: str | None) -> bool:
    """Does a filer record carry one of EDGAR's tags (`_RECORD_TAG`)? Such a
    record is not turned into spoken order (findings item 189): the tag is not
    part of a name, and `surname_first_to_natural` moved it with the given
    names — 'SANDS RICHARD ET AL', the number Richard Sands files the family's
    joint 13Ds under, came out "Richard Et Al Sands"; 'AMERICA MOVIL SAB DE
    CV/', read with another reporting person's type, "Movil Sab De Cv/
    America". 426 filer numbers in EDGAR's name list have an ET AL record,
    21,913 names a slash. The record stays as EDGAR writes it."""
    return bool(_RECORD_TAG.search(name or ""))


# ── Ticker-file company lookup ────────────────────────────────────────────────

def _get_tickers() -> dict:
    """Fetch (and cache) EDGAR's company_tickers.json for the process lifetime."""
    global _tickers_cache
    if _tickers_cache is None:
        log.info("SEC EDGAR: loading company_tickers.json")
        _tickers_cache = sec_client._get(sec_client.TICKERS_URL)    # through _response: the retry (item 38)
    return _tickers_cache


#: Legal-form and filler words that carry no company identity. The single
#: source for BOTH name-comparison helpers in this module: `_LEGAL_SUFFIXES`
#: (ticker matching) and `_significant_tokens` (issuer verification) — two
#: shapes of the same knowledge, which drifted apart when they were two lists.
_LEGAL_FORM_WORDS = (
    "inc", "incorporated", "corp", "corporation", "co", "company", "companies",
    "ltd", "limited", "llc", "lp", "llp", "plc", "sa", "nv", "se", "ag", "ab",
    "as", "asa", "spa", "gmbh", "bv", "kk", "sarl", "srl",
    "group", "holding", "holdings",
)

#: at the end of a name only (`mapper.strip_trailing_forms`): anywhere, "NV
#: Energy" was "energy" and the tickers file's ENERGY FUELS INC its prefix match
_LEGAL_SUFFIXES = trailing_form(_LEGAL_FORM_WORDS)


def _ticker_normalize(name: str) -> str:
    """Lowercase, strip EDGAR's tag, apostrophes, punctuation and the legal
    forms at the end for name comparison ("Domino's Pizza" is
    company_tickers.json's "DOMINOS PIZZA INC", "Lennar Corporation" its
    "LENNAR CORP /NEW/")."""
    name = fold_apostrophes(strip_edgar_tag(name)).lower()
    name = re.sub(r"\s+", " ", name.replace(".", "").replace(",", " ")).strip()
    return strip_trailing_forms(strip_partnership_form(name), _LEGAL_SUFFIXES)


#: What a company IS, spelled one way: the legal form a name states at its end.
#: "Group", "Holding(s)" and "Companies" are not among them — they are part of
#: the name (UBS Group AG owns UBS AG; Graham Holdings Co is not Graham Corp) —
#: and "Co"/"Company" is no form either: every kind of company calls itself
#: one (Ford Motor Company is a corporation), so it tells no two apart and
#: goes with the tail unseen.
_FORM_SPELLINGS = {"incorporated": "inc", "corporation": "corp", "limited": "ltd"}
_NO_FORM_WORDS = frozenset({"group", "holding", "holdings", "companies"})
_TAIL_FILLERS = frozenset({"co", "company", "&", "and"})
_FORMS = frozenset(_LEGAL_FORM_WORDS) - _NO_FORM_WORDS - _TAIL_FILLERS | {"kg", "kgaa"}

#: The KIND of company a form states. Company law everywhere knows the same
#: few kinds and each language has its word for them: ROCHE HOLDING LTD is
#: Roche Holding AG (and SA) — one Swiss company in three languages — and
#: ALCON INC is Alcon AG. So a form in another language is no other company;
#: a form of another KIND is: eBay GmbH and eBay Sarl are private companies of
#: the listed EBAY INC, Tesla LLC is not Tesla, Inc. (the user's choice,
#: 2026-12-15, after the strict rule lost the target 'Roche Holding AG').
_SHARE, _PRIVATE, _PARTNERSHIP = "a company limited by shares", "a private limited company", "a partnership"
_FORM_KINDS = {
    **dict.fromkeys(("inc", "corp", "ltd", "plc", "sa", "nv", "se", "ag", "ab", "as", "asa", "spa", "kk"), _SHARE),
    **dict.fromkeys(("gmbh", "sarl", "srl", "bv", "llc"), _PRIVATE),
    **dict.fromkeys(("lp", "llp", "kg", "kgaa"), _PARTNERSHIP),
}


def _kinds(form: tuple[str, ...]) -> tuple[str, ...]:
    """The kinds a form states, one after the other: "SA/NV" is one kind said
    twice, "AG & Co. KGaA" a share company and a partnership."""
    kinds: list[str] = []
    for word in form:
        kind = _FORM_KINDS[word]
        if not kinds or kinds[-1] != kind:
            kinds.append(kind)
    return tuple(kinds)


def _name_parts(name: str) -> tuple[str, tuple[str, ...]]:
    """A company name as (its words, the legal form it states) — "Lennar
    Corporation" and "LENNAR CORP /NEW/" are ("lennar", ("corp",)), "UBS Group
    AG" is ("ubs group", ("ag",)), "Nvidia" is ("nvidia", ()), "Honda Motor
    Co., Ltd." ("honda motor", ("ltd",)).

    `_ticker_normalize` cuts the whole tail off, "Group" and "Holdings" with
    it, and what was left stood for the company: 'BRC S.a.R.L.' was 'BRC
    Inc.', 'Investor AB' the prefix of INVESTORS TITLE CO, and 20 listed
    companies were not found by their own title, because a namesake with a
    shorter one had the same key (findings item 264). The form is kept here,
    apart from the words, so two names can be held against each other on both.
    Never down to nothing: "The Limited" and "Company" are names."""
    plain = fold_apostrophes(strip_edgar_tag(name or "")).lower()
    words = [w for w in re.split(r"[\s/]+", plain.replace(".", "").replace(",", " ")) if w]
    form: list[str] = []
    while len(words) > 1 and words[:-1] != ["the"]:
        # EDGAR conforms a form of initials letter by letter: HEINEKEN HOLDING
        # N V, "NOVO NORDISK A S" — and "A/S" arrives here as two letters too
        for n in (3, 2):
            if len(words) > n and all(len(w) == 1 for w in words[-n:]) and "".join(words[-n:]) in _FORMS:
                words[-n:] = ["".join(words[-n:])]
                break
        last = _FORM_SPELLINGS.get(words[-1], words[-1])
        if last in _FORMS:
            form.insert(0, last)
        elif last not in _TAIL_FILLERS:
            break
        words.pop()
    return " ".join(words), tuple(form)


def _title_words(title: str) -> list[str]:
    """The words of a registrant's name, and of each name a two-name title
    carries (`_TITLE_NAMES`: "PETROBRAS - PETROLEO BRASILEIRO SA")."""
    names = _TITLE_NAMES.split(strip_edgar_tag(title or ""))
    return [_name_parts(title)[0]] + ([_name_parts(n)[0] for n in names] if len(names) > 1 else [])


def _form_stated_in(form: tuple[str, ...], registered_form: tuple[str, ...]) -> bool:
    """The form a query states is of the registrant's kind (`_FORM_KINDS`:
    "Roche Holding AG" for ROCHE HOLDING LTD, "Walmart Corporation" for
    Walmart Inc.), or of the first part of it: "Bertelsmann SE" for
    Bertelsmann SE & Co. KGaA — a compound form is often written by its first
    word. None stated is no statement."""
    kinds = _kinds(form)
    return _kinds(registered_form)[:len(kinds)] == kinds


def _is_name_of(query: str, registered: str) -> bool:
    """``query`` is ``registered``: the same words, and a legal form of the
    kind the query states, if it states one (`_form_stated_in`). A query without a form ("Nvidia", "SoftBank
    Group") leaves it open."""
    words, form = _name_parts(query)
    return bool(words) and words in _title_words(registered) and _form_stated_in(form, _name_parts(registered)[1])


def _states_another_form(query: str, registered: str) -> bool:
    """The query states a legal form and the registrant's name one of another
    kind, or none: 'eBay Sarl' against EBAY INC, 'Tesla LLC' against Tesla,
    Inc. — the subsidiary is not its listed parent because the word before the
    form is the same."""
    return not _form_stated_in(_name_parts(query)[1], _name_parts(registered)[1])


def _bore_the_name(cik: str, query: str, sub: dict | None = None) -> bool:
    """One of the registrant's FORMER names is the query's, words and form —
    EDGAR's own word that the two are one company, whatever it was then: a
    partnership that became a corporation (KKR & Co. L.P., Blackstone Group
    L.P.), a name that lost or gained its "Group". Of 881 names on dev that
    found their own registrant in the tickers file, five did not agree with
    its title, and all five were a name the filer record lists as former:
    Expedia, Inc. (now Expedia Group, Inc.), Sensata Technologies Holding N.V.
    (plc), Liberty Global plc (Ltd.), Atlassian Corp Plc, UTStarcom Inc. One request, asked only for
    a candidate the form speaks against; a record that cannot be read does not
    bear the name out."""
    if sub is None:
        try:
            sub = sec_client._submissions(cik)
        except httpx.HTTPError as exc:
            log.warning("SEC EDGAR: filer record of CIK %s unreadable (did it bear the name %r?): %s", cik, query, exc)
            return False
    return any(_is_name_of(query, f.get("name") or "") for f in sub.get("formerNames") or [])


def _fits_stated_form(query: str, registered: str, cik: str, sub: dict | None = None) -> bool:
    """The hold every vector of the name search applies to a candidate: the
    query states no form, or the registrant's name states one of the same
    kind, or the registrant bore the query's name before (`_bore_the_name`)."""
    if not _states_another_form(query, registered):
        return True
    if _bore_the_name(cik, query, sub):
        log.info("SEC EDGAR: %r is a former name of %r (CIK %s)", query, registered, cik)
        return True
    log.info("SEC EDGAR: %r states another kind of company than %r (CIK %s) and was never its name — not taken",
             query, registered, cik)
    return False


#: how many candidates of another form the tickers lookup asks the filer record about
_FORMER_NAME_CANDIDATES = 3


#: EDGAR's tag on an ADR programme's registration: "MTN GROUP LTD/ADR" is the
#: depositary's F-6 filer for MTN's American receipts, no 10-K, 20-F or
#: holders of its own. Matched only by its tag, it would give MTN Group a CIK
#: that carries nothing (2026-10-30, the user's choice: ADR-only listings out).
_ADR_TAG = re.compile(r"[/\\]\s*adrs?\s*[/\\]?\s*$", re.IGNORECASE)


def is_adr_listing(title: str | None) -> bool:
    """The tickers file's title names an ADR programme, not the company."""
    return bool(_ADR_TAG.search(title or ""))


# Minimum SequenceMatcher ratio for a match to be accepted.
# Rejects EFTS false positives (e.g. a Chesapeake Corp 10-K that merely
# *mentions* Nestlé in its text) and overly loose prefix matches.
_MIN_NAME_SIMILARITY = 0.55
#: the tickers lookup's unordered tier needs this many words — the writers' rule
#: for a name in another word order (`graph_writer._UNORDERED_MIN_WORDS`, item 58)
_UNORDERED_MIN_WORDS = 3

#: Words that make a name a fund vehicle — an investment company registered
#: under its sponsor's name, not the sponsor.
_FUND_WORDS = frozenset({"fund", "funds", "trust", "etf", "etfs", "portfolio", "portfolios"})


def _fund_words(norm: str) -> set[str]:
    return set(re.findall(r"[a-z]+", norm)) & _FUND_WORDS


def _name_similarity(a: str, b: str) -> float:
    """Normalized similarity [0, 1] between two company names after stripping suffixes.

    0 when ``b`` names a fund vehicle ``a`` does not: the full-text search's
    best hit for "Baillie Gifford & Co" — the 13F manager, CIK 0001088875,
    which files neither a 10-K nor a proxy — is the DEF 14A of BAILLIE GIFFORD
    FUNDS (CIK 0001120543), and at 0.84 it passed. Before the 2026-10-29
    rebuild the manager's node carried the funds' CIK."""
    na = _ticker_normalize(a)
    nb = _ticker_normalize(b)
    if not na or not nb:
        return 0.0
    if _fund_words(nb) - _fund_words(na):
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


#: A title carrying two names of one company: "PETROBRAS - PETROLEO BRASILEIRO
#: SA", "BrasilAgro - Brazilian Agricultural Real Estate Co" — the trade name,
#: a spaced dash, the legal name. ("Veraxa Biotech AG - Post de-SPAC" has the
#: shape too; its second part is no name, and no query is a prefix of it.)
_TITLE_NAMES = re.compile(r"\s+[-–—]\s+")


def _title_names(title: str) -> list[str]:
    """The normalised names of a two-name title; none for any other title."""
    names = _TITLE_NAMES.split(strip_edgar_tag(title))
    return [_ticker_normalize(n) for n in names] if len(names) > 1 else []


def _title_similarity(query: str, title: str) -> float:
    """`_name_similarity` of ``query`` against a tickers title, or against the
    closest of the names a two-name title carries (`_TITLE_NAMES`).

    The target "Petrobras" is the prefix of "PETROBRAS - PETROLEO BRASILEIRO
    SA" and scored 0.45 against the whole of it: the lookup refused the
    company's own entry, and the name index then gave Petrobras Argentina S.A.
    (0.64, a former subsidiary) — two rebuilds scraped the wrong company, the
    second with 48 of its subsidiaries (findings item 136). The fund hold stays
    on the whole title: a part must not hide the word that makes it a fund."""
    whole = _name_similarity(query, title)
    names = _TITLE_NAMES.split(strip_edgar_tag(title))
    if len(names) < 2 or _fund_words(_ticker_normalize(title)) - _fund_words(_ticker_normalize(query)):
        return whole
    return max([whole] + [_name_similarity(query, n) for n in names])


def _literal(name: str) -> str:
    """A name as written, case and punctuation aside — EDGAR's tag kept:
    FIRST BANCORP /NC/ is not FIRST BANCORP /PR/."""
    return re.sub(r"[\s.,]+", " ", fold_apostrophes(name or "")).strip().casefold()


#: the tickers file read once: (the file it was read from, its rows)
_ticker_rows_cache: tuple[dict, list[tuple]] | None = None


def _ticker_rows(tickers: dict) -> list[tuple]:
    """Each company of the tickers file as (title, CIK, the words of its
    names, its form, the title as written, its old key), ADR programmes left
    out — read once per file: a lookup that parsed 7,600 titles anew took a
    third of a second."""
    global _ticker_rows_cache
    if _ticker_rows_cache is None or _ticker_rows_cache[0] is not tickers:
        rows = []
        for entry in tickers.values():
            title = entry.get("title", "")
            if is_adr_listing(title):
                continue
            rows.append((title, str(entry.get("cik_str", "")).zfill(10), _title_words(title),
                         _name_parts(title)[1], _literal(title), _ticker_normalize(title)))
        _ticker_rows_cache = (tickers, rows)
    return _ticker_rows_cache[1]


def _lookup_in_tickers(query: str) -> dict | None:
    """
    Look up a company in EDGAR's listed-company tickers file.

    A registrant of the query's name first (`_is_name_of`: the same words, and
    the same legal form when the query states one) — the title as written
    before a namesake, then the shortest. A query that states no form may be
    the first words of a longer name ("Petrobras", "Alibaba Group"); one that
    states its form is a whole name and is nobody's prefix: 'Investor AB' was INVESTORS TITLE CO and
    'Mitsubishi Corporation' MITSUBISHI UFJ FINANCIAL GROUP INC in every
    rebuild until 2026-12-14 (findings item 264). A registrant whose name
    states another kind of company is taken only when it bore the query's name before
    (`_bore_the_name`).
    Returns {cik: zero-padded-10-digit, name: str} or None.
    """
    try:
        tickers = _get_tickers()
    except httpx.HTTPError as exc:
        log.warning("SEC EDGAR: tickers file fetch failed: %s", exc)
        return None

    q, q_form = _name_parts(query)
    if not q:
        return None
    q_key = _ticker_normalize(query)
    q_literal = _literal(query)
    exact: list[tuple[str, str, tuple]] = []   # (title, cik, rank)
    prefix: list[tuple[str, str, tuple]] = []
    # EDGAR conforms a filer named after a person surname first: the file's
    # "PRICE T ROWE GROUP INC" is "T. Rowe Price Group, Inc." — the same words in
    # another order, which neither the exact nor the prefix match sees
    # (findings item 59, 2026-11-05/06). Held to three words or more, as the
    # writers' unordered rule is (item 58): two words swapped are too often
    # another company.
    unordered: list[tuple[str, str, tuple]] = []
    # the same words under another form, or the same name without its "Group"
    # or "Holdings": one company only if the registrant bore the query's name
    other_form: list[tuple[str, str, tuple]] = []
    q_words = tuple(sorted(q.split()))
    q_unordered = q_words if len(q_words) >= _UNORDERED_MIN_WORDS else None

    for title, cik, names, form, literal, key in _ticker_rows(tickers):
        rank  = (literal != q_literal, len(title))
        fits  = _form_stated_in(q_form, form)
        if q in names and fits:
            exact.append((title, cik, rank))
        elif not q_form and names[0].startswith(q + " "):
            prefix.append((title, cik, rank))
        elif q_unordered and fits and tuple(sorted(names[0].split())) == q_unordered:
            unordered.append((title, cik, rank))
        elif q_form and key == q_key:
            other_form.append((title, cik, rank))

    for pool in (exact, prefix):
        if pool:
            pool.sort(key=lambda x: x[2])
            title, cik, _ = pool[0]
            sim = _title_similarity(query, title)
            if sim < _MIN_NAME_SIMILARITY:
                log.warning(
                    "SEC EDGAR: tickers match rejected (similarity %.2f < %.2f): %r vs %r",
                    sim, _MIN_NAME_SIMILARITY, query, title,
                )
                continue
            log.info("SEC EDGAR: tickers matched %r → %r (CIK=%s, sim=%.2f)", query, title, cik, sim)
            return {"cik": cik, "name": title}
    if unordered:
        # the words are the same, so no similarity hold: it would reject the
        # very order difference this tier is for (0.29 for T. Rowe Price)
        unordered.sort(key=lambda x: x[2])
        title, cik, _ = unordered[0]
        log.info("SEC EDGAR: tickers matched %r → %r (CIK=%s, the same words in another order)", query, title, cik)
        return {"cik": cik, "name": title}
    other_form.sort(key=lambda x: x[2])
    for title, cik, _ in other_form[:_FORMER_NAME_CANDIDATES]:
        if _bore_the_name(cik, query):
            log.info("SEC EDGAR: tickers matched %r → %r (CIK=%s, its former name)", query, title, cik)
            return {"cik": cik, "name": title}
        log.info("SEC EDGAR: tickers entry %r (CIK %s) is not %r: another legal form or name, and never its name",
                 title, cik, query)

    return None


# ── EDGAR company-name index lookup (second vector) ───────────────────────────

#: The passes of the name index, in order: 10-K filers, 20-F filers, then every
#: registrant ("" = no form filter). The first two take the closest name
#: (`_closest_registrant`); the last, which lists subsidiaries, ADR programmes
#: and namesakes alike, takes an exact name only (`_exact_registrant`).
_BROWSE_PASSES = ("10-K", "20-F", "")
#: registrants browse-edgar lists per pass: 5 was enough for a filtered pass,
#: and the type-free pass must reach the exact name past the prefix namesakes
#: (10 registrants start with "Nestle"); each list entry costs a submissions request
_BROWSE_COUNT = {"": 20}
_BROWSE_COUNT_DEFAULT = 5

#: What the scraper reads of a filer: holder statements (both namings, the
#: Dec-2024 rename), insider forms, 13F reports, the annual and quarterly
#: reports (Exhibit 21, acquisitions, cover). EDGAR holds some names twice —
#: CITADEL SECURITIES LLC is CIK 0001307720 (SC 13D/G and Form 4) and
#: 0001146184 (broker-dealer FOCUS reports) — and the one that files what we
#: read is the one a company name means here (findings item 63).
_READ_FORM_PREFIXES = ("SC 13D", "SC 13G", "SCHEDULE 13D", "SCHEDULE 13G", "13F-HR", "10-K", "20-F", "10-Q")
_READ_FORMS = frozenset({"3", "4", "5", "3/A", "4/A", "5/A"})


def _browse_registrants(root: ET.Element) -> list[tuple[str, str | None]]:
    """(CIK, conformed name or None) for every registrant a browse-edgar
    company search names.

    EDGAR answers two ways. Several matches come as a list of registrants:
    Atom entries whose <id> carries the CIK and whose name a server-side bug
    leaves empty (the submissions document supplies it). A single match comes
    as that registrant's own filing feed: a <company-info> block at the root,
    with the CIK and the conformed name, over entries that are filings, not
    companies. The lookup read the list only, so a name with exactly one
    registrant was "not found" — Sears Holdings Corp, a 10-K filer, and every
    holder that files under a name of its own (findings item 63). The person
    lookup (`_lookup_person_ciks`) always read both shapes."""
    out: list[tuple[str, str | None]] = []
    ns_a = {"a": "http://www.w3.org/2005/Atom"}
    info = root.find("{*}company-info")           # a direct child: the lone shape only
    if info is not None and (cik := (info.findtext("{*}cik") or "").strip()):
        out.append((cik.zfill(10), (info.findtext("{*}conformed-name") or "").strip() or None))
        return out
    for entry in root.findall("a:entry", ns_a):
        id_text = (entry.findtext("a:id", "", ns_a) or "").strip()
        m = re.search(r"cik=(\d+)", id_text, re.IGNORECASE)
        cik = m.group(1) if m else (entry.findtext(".//{*}company-info/{*}cik") or "").strip()
        if cik and cik.zfill(10) not in {c for c, _ in out}:
            out.append((cik.zfill(10), None))
    return out


def _registrant(cik: str, conformed: str | None) -> tuple[str | None, dict | None]:
    """The registrant's name — from the feed when the answer named it, else
    from its submissions document — and that document when it was read."""
    if conformed:
        return conformed, None
    try:
        sub = sec_client._submissions(cik)
    except httpx.HTTPError:
        return None, None
    return (sub.get("name") or "").strip() or None, sub


def _closest_registrant(name: str, registrants: list[tuple[str, str | None]], form_type: str) -> dict | None:
    """The filtered passes' rule: the registrant closest to the query by
    `_name_similarity`, at least `_MIN_NAME_SIMILARITY` — chosen over the whole
    list, so a subsidiary listed ahead of its parent does not win by position."""
    best_sim = 0.0
    best: dict | None = None
    for cik, conformed in registrants:
        registered, sub = _registrant(cik, conformed)
        if not registered:
            continue
        s = _name_similarity(name, registered)
        # only for one that would win: the hold may cost a request
        if s > best_sim and s >= _MIN_NAME_SIMILARITY and not _fits_stated_form(name, registered, cik, sub):
            continue
        log.debug("SEC EDGAR: browse-edgar candidate (sim=%.2f): %r vs %r", s, name, registered)
        if s > best_sim:
            best_sim, best = s, {"cik": cik, "name": registered}
    if best and best_sim >= _MIN_NAME_SIMILARITY:
        log.info("SEC EDGAR: browse-edgar matched %r → %r (CIK=%s, sim=%.2f, form=%s)",
                 name, best["name"], best["cik"], best_sim, form_type)
        return best
    return None


def _files_what_we_read(sub: dict) -> bool:
    forms = ((sub.get("filings") or {}).get("recent") or {}).get("form") or []
    return any(f in _READ_FORMS or f.startswith(_READ_FORM_PREFIXES) for f in forms)


def _latest_filing(sub: dict) -> str:
    return max(((sub.get("filings") or {}).get("recent") or {}).get("filingDate") or [], default="")


def _exact_registrant(name: str, registrants: list[tuple[str, str | None]]) -> dict | None:
    """The type-free pass's rule (findings item 63): a registrant of exactly the
    query's name (`mapper.name_key`: legal form, tag, case, accents and
    punctuation aside), whatever it files.

    Without a form filter the index lists every registrant whose name starts
    with the query — the company, its holdings and subsidiaries, the depositary's
    ADR programme, and namesakes abroad — and similarity cannot tell them apart:
    "Nestlé" scores NESTLE HOLDINGS INC and NESTLE SA alike (0.83), "MFS
    Investment Management" scores the Japanese K.K. 1.00. The exact key takes
    NESTLE SA and refuses both MFS subsidiaries (the adviser is MASSACHUSETTS
    FINANCIAL SERVICES CO, found by no name); an ADR programme is never the
    company (`is_adr_listing`, the user's rule of 2026-10-30). EDGAR's
    duplicates of one name go to the registrant that files what the scraper
    reads, then to the one that filed last."""
    key = name_key(name)
    if not key:
        return None
    found: list[tuple[str, str, dict | None]] = []
    for cik, conformed in registrants:
        registered, sub = _registrant(cik, conformed)
        if not registered or is_adr_listing(registered):
            continue
        if name_key(registered) != key:
            log.debug("SEC EDGAR: browse-edgar registrant %r is not %r by name", registered, name)
            continue
        # the key leaves the legal form aside: 'eBay GmbH', asked by its base
        # word, listed EBAY INC (findings item 264)
        if not _fits_stated_form(name, registered, cik, sub):
            continue
        found.append((cik, registered, sub))
    if not found:
        return None
    if len(found) > 1:
        ranked = []
        for cik, registered, sub in found:
            if sub is None:
                try:
                    sub = sec_client._submissions(cik)
                except httpx.HTTPError:
                    sub = {}
            ranked.append(((_files_what_we_read(sub), _latest_filing(sub)), cik, registered))
        ranked.sort(key=lambda r: r[0], reverse=True)       # stable: the feed's order last
        log.info("SEC EDGAR: %d registrants named %r; taking CIK %s (files what we read: %s, last filing %s)",
                 len(ranked), name, ranked[0][1], *ranked[0][0])
        found = [(ranked[0][1], ranked[0][2], None)]
    cik, registered, _ = found[0]
    log.info("SEC EDGAR: browse-edgar matched %r → %r (CIK=%s, exact name, any form)", name, registered, cik)
    return {"cik": cik, "name": registered}


def _lookup_edgar_by_name(name: str) -> dict | None:
    """
    Second vector: EDGAR's registered company-name index via browse-edgar.

    Unlike the EFTS full-text search, browse-edgar only returns companies whose
    *registered name* starts with the query — filing text that merely mentions
    the company never shows up here, so a company that is no registrant at
    all (Heineken, Saudi Aramco) stays unfound however often filings name it.

    Three passes (`_BROWSE_PASSES`): 10-K filers, 20-F filers — the closest
    name wins — and then every registrant, where only the exact name does.
    The third is what finds a filer with no annual report: a 13D/G holder
    (Capital Ventures International, Tencent Holdings Ltd), a Form 4 reporting
    owner (NESTLE SA), a 13F manager. Until 2026-11-06 the lookup stopped after
    20-F, and a holder in the target list for its own holdings had a CIK only
    when an issuer's scrape had happened to write it first: Tesla's 13D/G page
    was lost to the network and its seven holder-targets scraped nothing
    (findings item 63). Each pass reads both of EDGAR's answer shapes
    (`_browse_registrants`).
    """
    for form_type in _BROWSE_PASSES:
        if not form_type:
            break                       # the type-free pass: `_exact_name_registrant` below
        registrants = _browse_index(name, form_type)
        if registrants is None:
            continue
        if match := _closest_registrant(name, registrants, form_type):
            return match
    if match := _exact_name_registrant(name):
        return match
    log.info("SEC EDGAR: browse-edgar found no registered match for %r", name)
    return None


def _named_registrants(name: str, query: str) -> tuple[list[tuple[str, str | None]] | None, bool]:
    """Every registrant that may be exactly ``name``, found under ``query``,
    and whether the bulk name list answered: from the list when there is one
    (`sec_names.registrants_named` — no request, and no punctuation trap: the
    live index lists nothing for "Amgen Inc." with its dot), else from the live
    index. A list hit carries no name on purpose: the list holds former names
    too, so `_exact_registrant` reads the filer's record and holds its CURRENT
    name against the query. None when the live request failed."""
    from app.scraper import sec_names
    listed = sec_names.registrants_named(name, query)
    if listed is not None:
        return [(cik, None) for cik in listed[:_BROWSE_COUNT[""]]], True
    return _browse_index(query, ""), False


def _files_something_read(match: dict, name: str, how: str) -> bool:
    """Whether the matched registrant files what the scraper reads; says so when not."""
    try:
        sub = sec_client._submissions(match["cik"])
    except httpx.HTTPError:
        sub = {}
    if _files_what_we_read(sub):
        return True
    log.info("SEC EDGAR: %r %s is %r (CIK %s), which files nothing the scraper reads — not taken",
             name, how, match["name"], match["cik"])
    return False


def _bore_the_name_until(sub: dict, query: str) -> str:
    """The last day the registrant carried the query's name, by its record's
    list of former names (`_is_name_of`: words and form); "" when it never
    did or the record gives no day."""
    return max(((f.get("to") or "")[:10] for f in sub.get("formerNames") or []
                if _is_name_of(query, f.get("name") or "")), default="")


def _former_name_filer(name: str, registrants: list[tuple[str, str | None]], dormant: dict | None) -> dict | None:
    """The listed registrant that BORE the name (EDGAR's own record of its
    former names) and files what the scraper reads — asked when the registrant
    carrying the name today (``dormant``) files nothing read, and taken only
    when that one has not filed since the other gave the name up; and asked
    when NO listed registrant carries the name today (``dormant`` None), the
    list having found it under a former name alone (findings item 287).
    Magellan Asset Management Ltd has been Barrenjoey Investment Management
    Ltd since 2026-08-27, UBS Global Asset Management Americas Inc is "UBS AM,
    a distinct business unit of UBS ASSET MANAGEMENT AMERICAS LLC", Europacific
    Growth Fund is EUPAC FUND: each the one registrant the list gives for the
    name, each dropped by the hold against the current name, and each a scrape
    target that reached its filer only through the node another scrape had
    written under the old spelling.

    The name list holds former names beside current ones, and
    `_exact_registrant` holds a hit against the CURRENT name, so a filer that
    was renamed is dropped there. "Oppenheimer Funds Inc" lists two: CIK
    0000728889, OPPENHEIMER FUNDS INC from 2002 to 2015 and OppenheimerFunds,
    Inc. since (1,003 filings, 13G and 13F), and CIK 0000841068, which carries
    the name today and filed four 40-6C/A, the last in 2003. The scrape target
    of that spelling took the second from the live index and lost 25 of its 26
    holdings (rebuild 2026-12-17, findings item 285); until then it had never
    reached the name search, because an issuer's scrape wrote the node under
    the old spelling first.

    A holder of the name that still files is the company the name means now:
    Wellington Management Co LLP (CIK 0001633863, 13F notices, last in 2026)
    is not Wellington Management Group LLP, which bore the name until 2014
    (guard on 1,325 names, 2026-12-17: taken for Oppenheimer, Janus Capital
    Management LLC and CNH Partners LLC — whose namesakes last filed in 2003
    and 2007 — and not for Wellington). Several such: the one that filed last."""
    last_under_the_name = ""
    if dormant:
        try:
            last_under_the_name = _latest_filing(sec_client._submissions(dormant["cik"]))
        except httpx.HTTPError:
            return None
    found: list[tuple[str, str, str]] = []
    for cik, _ in registrants:
        if dormant and cik == dormant["cik"]:
            continue
        registered, sub = _registrant(cik, None)
        if not registered or sub is None or is_adr_listing(registered) or not _files_what_we_read(sub):
            continue
        if _bore_the_name_until(sub, name) > last_under_the_name:
            found.append((_latest_filing(sub), cik, registered))
    if not found:
        return None
    _, cik, registered = max(found)
    if dormant:
        log.info("SEC EDGAR: %r is a former name of %r (CIK %s), which files what the scraper reads — taken "
                 "instead of %r (CIK %s), which has not filed since", name, registered, cik, dormant["name"], dormant["cik"])
    else:
        log.info("SEC EDGAR: %r is a former name of %r (CIK %s), which files what the scraper reads — taken; "
                 "no registrant carries the name today", name, registered, cik)
    return {"cik": cik, "name": registered}


def _exact_name_registrant(name: str) -> dict | None:
    """The registrant of exactly this name, whatever it files — the type-free
    pass of the name lookup, and the rule a proxy table's holder is found by
    (`sec_writer._table_holder_node`): first among the names starting with the
    name as written, then among those starting with its base words.

    A registrant found through the bulk name list is taken when it files what
    the scraper reads: the list reaches EDGAR's dormant duplicates that the
    live index's spelling hid — "T. Rowe Price Group, Inc." lists nothing
    live, and in the list it is T ROWE PRICE GROUP INC, five no-action letters
    of 2015, not the filer PRICE T ROWE GROUP INC (item 59). One that files
    nothing read is left to the live index, asked as before the list: a fund
    that files Form D alone, a broker that files 13F notices, is still the
    holder a proxy names, and the live index's answer for the name as written
    took 12 such of 752 holder names (guard 2026-11-24) — unless the list holds,
    under the same name, a filer that BORE it and files what the scraper reads
    (`_former_name_filer`, findings item 285). A name the list gives only
    registrants of another name for today is taken by the one of them that
    bore it and files what the scraper reads (findings item 287)."""
    tried: set[str] = set()
    registrants, from_list = _named_registrants(name, name)
    if registrants:
        match = _exact_registrant(name, registrants)
        if match and from_list and not _files_something_read(match, name, "in the name list"):
            dormant = match
            match = _former_name_filer(name, registrants, dormant)
            if not match:
                live = _browse_index(name, "")
                match = _exact_registrant(name, live) if live else None
        elif not match and from_list:
            # the list found the name, and every registrant it gives carries
            # another name today: one of them was renamed (findings item 287)
            match = _former_name_filer(name, registrants, None)
        if match:
            return match
        tried = {cik for cik, _ in registrants}

    # The index is a PREFIX search on the registered spelling, so a query
    # carrying another form word than the registrant's never lists it:
    # "Independent Franchise Partners, Llp" lists nothing, "independent
    # franchise partners" lists the 13F filer (findings item 69, 2026-11-06
    # rebuild). So the type-free pass asks once more with the name's base words
    # when the full name listed no registrant of its key; the hold is the same
    # exact key — and the registrant must file what the scraper reads
    # (`_files_what_we_read`): the broader query lists EDGAR's dormant
    # duplicates alone when the filer is spelled otherwise — "t rowe price
    # group" lists T ROWE PRICE GROUP INC (five no-action letters, 2015) and
    # never the filer PRICE T ROWE GROUP INC, conformed surname first (item
    # 59) — and a record with nothing to read (YouTube Inc, two REGDEX of
    # 2006) gives the scrape nothing a name search should decide.
    base = " ".join(name_key(name))
    if base and base.casefold() != name.casefold():
        # not the ones the first query already held against the name
        registrants = [r for r in _named_registrants(name, base)[0] or [] if r[0] not in tried]
        if registrants and (match := _exact_registrant(name, registrants)) \
                and _files_something_read(match, name, "by its base name"):
            return match
    return None


def _browse_index(query: str, form_type: str) -> list[tuple[str, str | None]] | None:
    """The registrants browse-edgar lists for ``query`` (a prefix of the
    registered name) filtered to ``form_type`` filers ("" for every
    registrant), in both of EDGAR's answer shapes; None when the request or
    its parse failed."""
    wanted = _BROWSE_COUNT.get(form_type, _BROWSE_COUNT_DEFAULT)
    try:
        resp = sec_client._response(sec_client.BROWSE_URL, {      # the retry (findings item 38)
            "company":     query,
            "action":      "getcompany",
            "type":        form_type,
            "dateb":       "",
            "owner":       "include",
            "count":       sec_client.browse_count(wanted),
            "search_text": "",
            "output":      "atom",
        })
    except httpx.HTTPError as exc:
        log.debug("SEC EDGAR: browse-edgar (%s) failed for %r: %s", form_type or "any form", query, exc)
        return None
    try:
        root = ET.fromstring(resp.content)
    except (ET.ParseError, TypeError):
        return None
    # the page may be larger than asked for (`browse_count`); each entry kept
    # costs a submissions request, so the list stays as long as it always was
    return _browse_registrants(root)[:wanted]


# ── EDGAR search helpers ──────────────────────────────────────────────────────

def _parse_hit(src: dict) -> tuple[str | None, str | None]:
    """
    Extract (entity_name, cik) from an EDGAR full-text search _source dict.
    Real field names: display_names, ciks, adsh (not entity_name/accession_no).
    """
    ciks = src.get("ciks", [])
    cik  = ciks[0].zfill(10) if ciks else sec_client._cik_from_accession(src.get("adsh", ""))

    display_names = src.get("display_names", [])
    entity_name   = None
    if display_names:
        entity_name = re.split(r"\s{2,}|\s+\(", display_names[0])[0].strip()

    return entity_name, cik


# ── Company search ────────────────────────────────────────────────────────────

def search_company(name: str) -> dict | None:
    """
    Find a company's CIK and registered name on EDGAR.

    Three-vector strategy:
    1. company_tickers.json      — fast, unambiguous for all US-listed companies.
    2. browse-edgar name index   — EDGAR's registered company-name search: 10-K and
                                   20-F filers by the closest name, then any registrant
                                   of exactly that name, whatever it files (a 13D/G
                                   holder, a Form 4 owner, a 13F manager; findings
                                   item 63). A company that is no registrant at all
                                   (Heineken, Saudi Aramco) stays unfound here, since
                                   its name never appears as a filer's — only inside
                                   other filers' text.
    3. EFTS full-text search     — last resort, guarded by name-similarity check.

    Returns {cik: zero-padded-10-digit, name: str} or None.
    """
    log.info("SEC EDGAR: searching for company %r", name)

    result = _lookup_in_tickers(name)
    if result:
        return result

    log.info("SEC EDGAR: tickers miss for %r, trying browse-edgar name index", name)
    result = _lookup_edgar_by_name(name)
    if result:
        return result

    log.info("SEC EDGAR: browse-edgar miss for %r, falling back to EFTS full-text search", name)
    for forms in ("10-K", "DEF 14A"):
        try:
            data = sec_client._get(sec_client.SEARCH_URL, {"q": f'"{name}"', "forms": forms})
            hits = data.get("hits", {}).get("hits", [])
            if not hits:
                continue
            entity_name, cik = _parse_hit(hits[0]["_source"])
            if entity_name and cik:
                sim = _name_similarity(name, entity_name)
                if sim < _MIN_NAME_SIMILARITY:
                    log.warning(
                        "SEC EDGAR: EFTS match rejected (similarity %.2f < %.2f): %r vs %r",
                        sim, _MIN_NAME_SIMILARITY, name, entity_name,
                    )
                    continue
                if not _fits_stated_form(name, entity_name, cik):
                    continue
                log.info("SEC EDGAR: full-text matched %r → CIK=%s (sim=%.2f)", entity_name, cik, sim)
                return {"cik": cik, "name": entity_name}
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("SEC EDGAR: company search error (%s): %s", forms, exc)

    log.warning("SEC EDGAR: company %r not found", name)
    return None


_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def _name_words(name: str) -> list[str]:
    """The words of a person's name, without commas and a Jr./Sr./III suffix."""
    return [w for w in name.replace(",", " ").split()
            if w.strip(".").lower() not in _NAME_SUFFIXES]


def _lookup_person_ciks(name: str) -> list[str]:
    """Resolve an individual's name to the EDGAR filer CIKs it may be (they file Form 4s).

    EDGAR names a person surname first ("DENHOLM ROBYN M") and its name search
    matches from the start, so "Robyn Denholm" — the order Wikidata gives —
    finds nobody (findings item 29). The surname-first form is asked first,
    then the name as given (an SEC-styled name already is surname first).
    Answered from the bulk name list where one is kept (`sec_names`), else by
    the live search. A search with one match answers with that filer's name, kept only when it
    has the given name and the surname; a search with several answers with
    CIKs alone, each a candidate the caller's issuer check decides."""
    words = _name_words(name)
    if not words:
        return []
    # the bulk name list, when this machine keeps one: the same question
    # without a request (findings item 135)
    from app.scraper import sec_names
    listed = sec_names.person_ciks(words, LIST_PERSON_CANDIDATES)
    if listed is not None:
        return listed
    return _search_person_ciks(words)


def _search_person_ciks(words: list[str]) -> list[str]:
    """`_lookup_person_ciks` by EDGAR's live name search (browse-edgar)."""
    queries = [f"{words[-1]} {words[0]}"] if len(words) > 1 else []
    queries.append(" ".join(words))
    wanted = {w.strip(".").upper() for w in (words[0], words[-1])}
    found: list[str] = []
    for query in queries:
        try:
            resp = sec_client._response(sec_client.BROWSE_URL, {      # the retry (findings item 38)
                "company": query, "action": "getcompany", "type": "4",
                "dateb": "", "owner": "include", "count": sec_client.browse_count(MAX_PERSON_CANDIDATES),
                "output": "atom",
            })
        except httpx.HTTPError:
            continue
        conformed = re.search(r"<conformed-name>([^<]*)</conformed-name>", resp.text)
        if conformed and not wanted <= set(conformed.group(1).upper().replace(",", " ").split()):
            continue                       # the one filer it found is someone else
        for cik in re.findall(r"<cik>(\d+)</cik>", resp.text):
            if cik.zfill(10) not in found:
                found.append(cik.zfill(10))
        if found:
            break
    return found[:MAX_PERSON_CANDIDATES]
