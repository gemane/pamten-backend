"""
Maps raw scraper data to Owlgraph entity types and roles.
Covers both Wikidata (QID-based) and SEC EDGAR (name-based) sources.
"""

import re
import unicodedata

# The stored vocabulary lives with the model, not here — this module derives a
# value, it does not get to define the set. (models imports nothing from scraper,
# so this direction is safe.)
from app.models.relationship import OwnershipType

# Wikidata P31 ("instance of") QIDs → Owlgraph entity type, in PRIORITY order: the
# most specific category wins when an entity is an instance of several classes
# (e.g. a foundation that is also an "organization" → foundation, not company).
_TYPE_QIDS: list[tuple[str, set[str]]] = [
    # Fund is checked BEFORE government: a state investment vehicle is often
    # classified on Wikidata as *both* a sovereign wealth fund and a government
    # agency (e.g. Kuwait Investment Authority). Every fund QID is investment-
    # specific, so matching one means it really is a fund — the more useful type
    # in an ownership graph — even when a government P31 is also present.
    ("fund", {
        "Q4201895",   # investment fund
        "Q791974",    # mutual fund
        "Q845477",    # exchange-traded fund
        "Q105611",    # hedge fund
        "Q1061648",   # sovereign wealth fund (a state investment vehicle, e.g.
                      # Mubadala / PIF / KIA — a fund, NOT a government body)
    }),
    ("government", {
        "Q1802419",   # state government (e.g. Government of Abu Dhabi)
        "Q327333",    # government agency
        "Q4383245",   # public authority
        "Q2659904",   # government organization
        # The organs of a state, not just its agencies. Wikidata files a national
        # cabinet under these and under none of the four above, so the State
        # Council of the PRC — which holds CITIC Group, i.e. the top of a real
        # state-ownership chain — fell through to the "company" default and was
        # labelled a company. The default is right for an unknown organisation
        # in an ownership graph, which is exactly why a gap here produces a
        # wrong-but-plausible label instead of an obvious one.
        "Q640506",    # cabinet
        "Q35798",     # executive branch
        "Q98676607",  # state level institution (China)
        "Q11204",     # legislature — a parliament that owns something is the
                      # state owning it; Wikidata also puts this on the State
                      # Council beside "cabinet"
        "Q3624078",   # sovereign state — "Republic of X" appears as an owner in
                      # its own right, and is not a company either
    }),
    ("foundation", {
        "Q157031",    # foundation
    }),
    ("nonprofit", {
        "Q163740",    # nonprofit organization
        "Q48204",     # voluntary association
        "Q79913",     # non-governmental organization (NGO)
        "Q708676",    # charitable organization
        "Q510785",    # non-profit organisation (legal form)
    }),
    ("holding", {
        "Q219577",    # holding company
    }),
    ("brand", {
        "Q431289",    # brand
    }),
    ("company", {
        "Q4830453",   # business
        "Q891723",    # public company
        "Q167037",    # corporation
        "Q6881511",   # enterprise
        "Q783794",    # company
        "Q1616075",   # media company
        "Q18388277",  # technology company
    }),
]

# Flat lookup kept for reference/tests.
INSTANCE_TYPE_MAP = {qid: etype for etype, qids in _TYPE_QIDS for qid in qids}

# Name suffixes that indicate a legal entity (not a natural person)
_ENTITY_SUFFIXES = re.compile(
    r"\b(inc|corp|corporation|llc|llp|ltd|limited|lp|plc|"
    r"fund|trust|group|holdings|capital|management|partners|"
    r"associates|advisors|advisers|securities|financial|"
    r"investment|investments|asset|assets|bank|bancorp|"
    # European legal forms (S.A.R.L., GmbH, S.A., N.V., B.V., etc.)
    # "de Sa" is a surname: the three such names of EDGAR's list are people (findings item 381)
    r"sarl|s\.a\.r\.l|gmbh|(?<!\bde )sa|ag|nv|bv|se|sas|srl|spa|oy|ab|as|aps|"
    # Portuguese / Spanish / French "company" and its abbreviations — Cia. Bozano
    # (Embraer's holding-company shareholder) was minted as a Person without them
    r"cia|cía|companhia|compa[nñ][ií]a|compagnie|ltda|sociedad|sociedade|soci[eé]t[eé])\b"
    # dotted abbreviations like S.A.R.L. anywhere in the name
    r"|s\.a\.r\.l\.|s\.a\.|n\.v\.|b\.v\.|p\.l\.c\.|\bs/a\b"
    # "L P" / "L.P." / "L. P." — "Limited Partnership" with space or dot between initials
    r"|\bl[.\s]*p\.?\b",
    re.IGNORECASE,
)


#: what an estate is called: "Estate of William R. Berkley", EDGAR's "SLIFKA
#: ESTATE OF ALFRED" and "LEROY GREEN JR ESTATE" — never "real estate"
_ESTATE = re.compile(r"(?<!real )(?<!real-)\bestate(?:\s+of\b|\s*$)", re.IGNORECASE)


def is_estate_name(name: str | None) -> bool:
    """True for the estate of somebody who died: what their representatives
    hold and vote until the heirs have it. A party of its own, not the person —
    and never a human being, whatever a filing's type code says (W. R. Berkley's
    13D/A of 2026-07-21 types "Estate of William R. Berkley" IN, an individual).
    The user's choice of 2026-12-23: a company node of its own (findings item
    341)."""
    return bool(name and _ESTATE.search(name.strip()))


def infer_entity_type(instances: list) -> str:
    """Classify by Wikidata P31 QIDs, most-specific category first."""
    inst = set(instances)
    for etype, qids in _TYPE_QIDS:
        if inst & qids:
            return etype
    return "company"


def parse_full_name(full_name: str) -> tuple:
    """Split 'First Last' → ('First', 'Last'). Handles single-word names."""
    if not full_name:
        return ("", "")
    parts = full_name.strip().split(" ", 1)
    if len(parts) == 1:
        return ("", parts[0])
    return (parts[0], parts[1])


def has_entity_suffix(name: str | None) -> bool:
    """True if the name carries a legal-entity marker (Inc, Corp, LLC, GmbH …)
    or is an estate's (`is_estate_name`).

    A definite "this is a company" signal, unlike is_person_name's positive
    guess. Used to VETO a person classification a filing got wrong — an entity
    that files Form 4 as a 10% owner, or a 13G whose Item 8 code was misread,
    must never be minted as a Person (Berkshire Hathaway Inc was)."""
    return bool(name and _ENTITY_SUFFIXES.search(name)) or is_estate_name(name)


#: the legal forms that are people's surnames too, by EDGAR's list of 1,064,697 names
_SURNAMES_LIKE_A_FORM = frozenset(("bank", "corp", "sa", "sas", "se", "trust"))


def form_is_a_surname(record: str | None) -> bool:
    """A filer record whose one legal form is its first word, where EDGAR writes
    a person's surname, and is one of the few that are: "BANK JANE M" — and "BANK
    OF ALMA". Which of the two it is only the record's other fields say
    (`sec_filer.is_a_human_being`, findings item 381): of the list's 140 such
    names some twenty are people. "AB VOLVO" and "SOCIETE GENERALE" are none."""
    first, _, rest = (record or "").strip().partition(" ")
    return first.lower() in _SURNAMES_LIKE_A_FORM and bool(rest.strip()) and not has_entity_suffix(rest)


def is_person_name(name: str) -> bool:
    """
    Heuristic: return True if `name` looks like a natural person rather than
    a legal entity. Used to decide whether to create a Person or Entity node
    for SEC EDGAR filers that have no explicit type information.
    """
    if not name or has_entity_suffix(name):
        return False
    # Two or three capitalised words with no digits → likely a person
    words = name.strip().split()
    return (
        2 <= len(words) <= 4
        and all(w[0].isupper() for w in words if w)
        and not any(ch.isdigit() for ch in name)
    )


# Names of holders-of-record that are NOT beneficial owners: nominee vehicles
# ("… Nominees Limited"), custodians, and Cede & Co (the DTC nominee that is the
# registered holder of most US listed shares). Flagging these keeps a custodial
# holder from masquerading as a real owner — the beneficial owners sit behind it.
_NOMINEE_NAME = re.compile(
    r"\bnominees?\b"
    r"|\bcustodian\b|\bcustody\b"
    r"|\bcede\s*(?:&|and)\s*co\b",
    re.IGNORECASE,
)


def normalize_cik(raw: str | None) -> str | None:
    """A CIK zero-padded to 10 digits, matching how SEC EDGAR reports it —
    or None for a value that is not a CIK.

    Wikidata's P5531 is sometimes padded ("0000789019") and sometimes not
    ("789019"), and 84 dev entities held a bare CIK from an SEC path that did
    not pad (2026-10-26) — so a CIK lookup missed its padded twin and four
    filers sat on the graph twice. Every writer and lookup normalises here;
    the keyed id (`sec:{cik}`) is minted from the padded form.
    """
    if not raw:
        return None
    digits = str(raw).strip().lstrip("#").strip()
    return digits.zfill(10) if digits.isdigit() and len(digits) <= 10 else None


def is_nominee_name(name: str | None) -> bool:
    """True if `name` looks like a nominee / custodian (holder of record), not a
    beneficial owner."""
    return bool(name and _NOMINEE_NAME.search(name))


def derive_ownership_type(stake_pct: float | None, form_type: str | None = None) -> str:
    """
    Derive a canonical ownership type from stake % and SEC form type.

    Thresholds:
      >= 99%          → full        (essentially wholly owned)
      > 50%           → majority    (outright control)
      >= 20% – 50%    → controlling (significant blocking minority)
      > 0%  – 20%     → minority    (passive stake)

    When stake is unknown, fall back on the SEC form type:
      SC 13D (activist / strategic)  → controlling
      SC 13G (passive institutional) → minority
      no info at all                 → unknown  (don't guess minority/majority
                                       without a % — a founder listed as an "owner"
                                       with no disclosed stake is neither; the UI
                                       shows it as a neutral "Owned")
    """
    if stake_pct is not None:
        if stake_pct >= 99:
            return OwnershipType.full.value
        if stake_pct > 50:
            return OwnershipType.majority.value
        if stake_pct >= 20:
            return OwnershipType.controlling.value
        return OwnershipType.minority.value
    if form_type and "13D" in form_type:
        return OwnershipType.controlling.value
    if form_type and "13G" in form_type:
        return OwnershipType.minority.value
    return OwnershipType.unknown.value


#: Two or more single letters separated by single spaces — "s a b", "j p".
_SPACED_LETTERS = re.compile(r"(?<![^\s])\w(?: \w(?![^\s]))+(?![^\s])")

#: A dotted abbreviation, "l.p." / "l.p" / "j.p." — one word once its dots go.
DOTTED_LETTERS = re.compile(r"(?<![a-z0-9])[a-z](?:\.[a-z])+\.?(?![a-z0-9])")


def join_dotted_letters(lowered: str) -> str:
    """"blackstone l.p." → "blackstone lp": a key that splits on punctuation
    turned a dotted legal form into stray letters ("l", "p") that matched
    nothing (findings item 12). Expects lower case."""
    return DOTTED_LETTERS.sub(lambda m: m.group(0).replace(".", ""), lowered)


# A pattern for the end of a name that begins with spaces begins at the first of a row
# (``(?<!\s)``) and gives back nothing it has read (``\s*+``). Begun at each of them it reads
# the row again every time, and a row twice as long takes four times as long.

#: The German partnership forms are a legal form only as the last word: "Siemens
#: Beteiligungen GmbH & Co. KG", "Henkel AG & Co. KGaA" — never "KG Mobility Corp".
_PARTNERSHIP_FORM = re.compile(r"(?<!\s)\s++(?:kgaa|kg)\.?\s*+$", re.IGNORECASE)


def strip_partnership_form(name: str) -> str:
    """The name without a trailing KG or KGaA (findings item 13)."""
    return _PARTNERSHIP_FORM.sub("", name)


#: The legal forms a name key drops — at the END of a name only
#: (`strip_trailing_forms`). Anywhere else the word is part of the name: NV
#: Energy is Nevada's utility, and "NV ENERGY, INC." was keyed "energy" and
#: matched EDGAR's ENERGY FUELS INC (findings item 5, 2026-10-30); "Innovex
#: Co-Invest Fund" became "innovex -invest fund", "Bimbo SA de CV" "bimbo de cv".
LEGAL_FORM_WORDS = ("inc", "corp", "corporation", "llc", "llp", "ltd", "limited", "co", "company",
                    "plc", "sa", "ag", "nv", "bv", "lp", "gmbh")


def trailing_form(words) -> re.Pattern:
    """A pattern for one of ``words`` as the last word of a lower-cased name,
    after a space or the slash of "SA/NV"."""
    return re.compile(r"(?:^|(?<=[\s/]))(?:" + "|".join(words) + r")\s*$")


_TRAILING_LEGAL_FORM = trailing_form(LEGAL_FORM_WORDS)


#: "&" or "and" left at the end once the legal form went: "& Co" and "and
#: Company" are one legal phrase, and its first half alone is no name.
_DANGLING_CONJUNCTION = re.compile(r"(?<!\s)(?:\s++(?:&|and))++\s*+$")


#: Straight, curly and modifier-letter apostrophes. EDGAR writes "DOMINOS PIZZA
#: INC", GLEIF "Domino's Pizza, Inc.", others "Domino’s": one name, and until
#: 2026-10-30 three keys — the straight one even split off a stray "s" word.
_APOSTROPHES = re.compile(r"['‘’ʼ]")


def fold_apostrophes(name: str) -> str:
    """Drop apostrophes so "Domino's", "Domino’s" and EDGAR's "DOMINOS" agree.
    Every company-name key applies it first."""
    return _APOSTROPHES.sub("", name)


#: dropped only at the end of a name, as many as there are ("GmbH & Co. KG" is
#: one legal form; "KG Mobility Corp" keeps its KG): anywhere, "NV ENERGY,
#: INC." keyed ("energy",) and "Innovex Co-Invest" lost its "co" (2026-10-30)
NAME_FORMS = frozenset({"inc", "incorporated", "corp", "corporation", "co", "company",
                        "ltd", "limited", "plc", "llc", "lp", "llp", "sa", "ag", "nv", "se", "gmbh",
                        "&", "and", "kg", "kgaa"})


def name_key(name: str) -> tuple[str, ...]:
    """Two spellings of one name agree on this key: GLEIF's "The Coca-Cola
    Company" and EDGAR's "COCA COLA CO", "Amazon.com, Inc." and "AMAZON COM
    INC", "Bank of America Corporation" and "BANK OF AMERICA CORP /DE/". Words
    stay words, so "BlackRock" and "BlackRock Finance" do not — nor "Nestlé"
    and "NESTLE HOLDINGS INC" (the Swiss parent and its US holding; findings
    item 63). The graph writer's key for a filer met by name; the EDGAR name
    search's for a registrant found without a form filter."""
    words = name_words(name)
    while len(words) > 1 and words[-1] in NAME_FORMS:   # never down to nothing: "The Limited"
        words.pop()
    return tuple(words)


def name_words(name: str) -> list[str]:
    """`name_key`'s words with the legal forms still on the end: EDGAR's tag, a
    leading "the", accents, case and punctuation dropped."""
    # apostrophes first: the split below made "Domino's" ("domino", "s") and
    # the ASCII fold made "Domino’s" ("dominos"), EDGAR's spelling
    plain = unicodedata.normalize("NFKD", fold_apostrophes(strip_edgar_tag(name or ""))) \
        .encode("ascii", "ignore").decode().lower()
    # "L.P." is one word before the split, or it became the letters "l", "p"
    plain = join_dotted_letters(plain)
    words = [w for w in re.split(r"[^a-z0-9&]+", plain) if w]
    if len(words) > 1 and words[0] == "the":        # a leading "the" only
        words.pop(0)
    return words


#: EDGAR's two-letter state codes: its tag after a conformed name is mostly one
_US_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI GU AS MP".split())
#: the tag's other words: a re-used name ("/NEW/", "/OLD/"), an ADR, Canada,
#: the filer-agent mark ("/ FA"), a foreign issuer ("SAMSUNG ELECTRONICS CO LTD
#: /FI", "NESTLE SA /FI" — 14 titles in the tickers file, findings item 63),
#: the article EDGAR moves to the end ("Co/The"), and a place it writes out or
#: shortens without a slash behind it ("CHURCHILL CAPITAL CORP X/CAYMAN")
_EDGAR_TAG_WORDS = frozenset(
    "new old adr can fa fi the "
    "bahamas bc bermuda california canada cayman ci cn delaware eng japan london panama switzerland texas uk".split())
#: the last "/" or "\" segment of a name, with or without spaces and a closing slash
_EDGAR_TAG = re.compile(r"(?<!\s)\s*+[/\\]\s*+([A-Za-z0-9][A-Za-z0-9-]*+)?+\s*+([/\\])?+\s*+$")
_LAST_SLASH = re.compile(r"(?<!\s)\s*+/\s*+$")
#: a legal form written with a slash, which is part of the name: Belgian SA/NV,
#: Danish A/S, I/S, K/S, P/S, Brazilian S/A, and "d/b/a"
_SLASHED_FORM = re.compile(r"(?i)\b(?:s\.?a\.?\s*/\s*n\.?v|n\.?v\.?\s*/\s*s\.?a|[aikp]\s*/\s*s|s\s*/\s*a|d\s*/\s*b\s*/\s*a)\.?\s*$")


def strip_edgar_tag(name: str) -> str:
    """The name without EDGAR's tag after a conformed name. EDGAR writes it
    every way: "OCCIDENTAL PETROLEUM CORP /DE/", glued ("WELLS FARGO & CO/MN",
    "IDS FINANCIAL CORP/MN/"), without the closing slash ("ALLEN HOLDING INC
    /NY", "Baupost Group Llc/Ma"), a country code ("/E9/"), a city
    ("Amvescap Plc/London/"), a space after the slash ("… LTD/ CAN"), a
    number ("Corp/132-129/"), the article ("Macerich Co/The"), a backslash
    ("Deutsche Bank Ag\\"). A tag is a state code, one of the words above, a
    letter and a digit, a number, or any one word between two slashes; a
    slash in a legal form ("Anheuser-Busch InBev SA/NV", "Novo Nordisk A/S")
    or in the middle of a name ("RiverNorth/DoubleLine …") stays. Every
    company-name key applies it (2026-10-30: three rules, each missing
    shapes the others caught)."""
    out = name or ""
    for _ in range(2):                      # "… CORP /DE/ /NEW/"
        if _SLASHED_FORM.search(out):
            break
        m = _EDGAR_TAG.search(out)
        if not m:
            break
        token, closed = m.group(1) or "", bool(m.group(2))
        if not (token == "" or token.lower() in _EDGAR_TAG_WORDS or token.upper() in _US_STATE_CODES
                or re.fullmatch(r"[A-Za-z][0-9]|[0-9][0-9-]*", token)
                or (closed and token.isalpha())):
            break
        out = out[:m.start()].rstrip()
    return out


def strip_dangling_conjunction(name: str) -> str:
    """'baillie gifford &' → 'baillie gifford'; 'procter & gamble' unchanged."""
    return _DANGLING_CONJUNCTION.sub("", name)


def strip_trailing_forms(name: str, form: re.Pattern = _TRAILING_LEGAL_FORM) -> str:
    """A lower-cased name without the legal forms at its end, however many
    there are ("co ltd", "sa/nv", "gmbh & co") — never down to nothing: "the
    limited" and "company" are names. A form word anywhere else stays, so the
    Swedish "AB Volvo" keeps its "ab" as it always did, and Indonesia's "PT"
    stays in front where every source writes it (2026-10-30)."""
    name = name.strip()
    while True:
        cut = strip_dangling_conjunction(_LAST_SLASH.sub("", form.sub("", name)).strip())
        if not cut or cut == name:
            return name
        name = cut


def coherent_ownership_type(stake_pct: float | None, ownership_type: str | None) -> str:
    """Reconcile a stake with the type stored beside it.

    `unknown` means "we have no idea what kind of holding this is". A disclosed
    percentage *is* that idea, so the two cannot both be true — yet several writers
    set the fields independently and the pair drifts apart. On Alphabet, Larry Page
    sat at 6.12% typed `unknown` (grey, "Owned") beside Sergey Brin at 6.16% typed
    `minority` (orange): the same holding, rendered as two different things.

    Only `unknown` is overridden, never a real type. A UK PSC with a 75% stake and
    the right to appoint directors is `controlling`, and re-deriving from the
    percentage alone would quietly downgrade it to `majority`, throwing away the
    appointment right — the more important half of the fact.
    """
    if stake_pct is not None and ownership_type in (None, "", "unknown"):
        return derive_ownership_type(stake_pct)
    return ownership_type or "unknown"

def normalize_address(text: str | None) -> str | None:
    """The matching key of an address: lowercased, punctuation to spaces,
    whitespace collapsed — `address_normalized`, derived from the readable
    `address` by every importer (GLEIF, Companies House PSC and company data)
    and indexed as the same-name dedup's corroborator. Until 2026-10-25 the
    field was `registered_address`, which GLEIF filled with this key and the
    Companies House importers with the readable address — one field, two
    meanings, so a UK company never corroborated its GLEIF twin."""
    if not text:
        return None
    norm = re.sub(r"[^\w\s]", " ", text.lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm or None


_LEADING_THE = re.compile(r"^the\s+")


#: Unicode's dashes (hyphen, non-breaking hyphen, figure dash, en and em dash,
#: horizontal bar, minus): one spelling of a name uses "–", another "-"
_DASHES = re.compile(r"[‐-―−]")
#: the Latin accents: Unicode's combining diacritical marks (U+0300–U+036F)
#: and their extensions — NOT a kana's voicing mark (U+3099, U+309A): "グ" is
#: "ク" + a mark too, and dropping it would rename ソフトバンクグループ
_LATIN_MARKS = re.compile(r"[̀-ͯ᪰-᫿᷀-᷿]")


def fold_marks(text: str) -> str:
    """``text`` with its Latin accents folded and its dashes made plain:
    "Perú" is "Peru", "Yaborã" "Yabora", "International – EAI" "International
    - EAI". The letters themselves stay — every script keeps its characters:
    NFKD splits an accented letter into the letter and its mark (dropped),
    widens a fullwidth Latin letter to the plain one ("ｅＦｒｏｎｔ株式会社"
    keys as "efront株式会社") and splits a voiced kana or a Hangul syllable
    too, which NFC puts back together. The stored key `normalize_entity_name`
    never folded accents while `name_key` and `legal_name_key` did, so an
    accented Exhibit 21 row ("MercadoPago Perú S.R.L.") minted a twin of the
    GLEIF node whose record spells the name without them — 7 pairs on dev
    (findings item 65, 2026-11-06)."""
    plain = _LATIN_MARKS.sub("", unicodedata.normalize("NFKD", text))
    return _DASHES.sub("-", unicodedata.normalize("NFC", plain))


def _plain_name(name: str) -> str:
    """The name lowercased, accents and dots gone, spaced abbreviations joined
    and commas made spaces — `normalize_entity_name` before it strips forms."""
    name = fold_marks(fold_apostrophes(strip_edgar_tag(name)).lower())
    name = name.replace(".", "")
    # A run of spaced single letters is an abbreviation written with spaces:
    # GLEIF's "GRUPO TELEVISA S A B" is EDGAR's "Grupo Televisa, S.A.B.", and
    # "J P Morgan" is "J.P. Morgan". Joined BEFORE the suffix strip, so
    # "CERVECERIA CHILE S A" loses its "sa" like "Cerveceria Chile S.A." does,
    # and BEFORE the commas go, so a comma still parts a name from its legal
    # form ("Infraestructura I, S. de R.L." keeps its roman numeral: "i, s" is
    # not "is"). Dev held the two Televisas as two companies until 2026-10-25.
    # A lone letter ("Toys R Us") is left alone: one letter is no abbreviation.
    name = _SPACED_LETTERS.sub(lambda m: m.group(0).replace(" ", ""), name)
    # a comma parts words: "Co.,Llc" is "co llc", not "collc"
    name = re.sub(r"\s+", " ", name.replace(",", " ")).strip()
    return name


def legal_form_of(name: str) -> str:
    """The legal form a name ends in — the part `normalize_entity_name` strips
    (a partnership's "& Co. KG" too) — spelled one way ("Ltd." is "limited",
    as `legal_name_key` spells it); "" for none. "Citadel Securities
    Llc" ends in "llc"; "Citadel Securities" and "Investor AB" (an
    abbreviation the key keeps) end in none (findings item 104)."""
    plain = _plain_name(name or "")
    base = strip_trailing_forms(strip_partnership_form(plain))
    if not plain or base == plain or not plain.startswith(base):
        return ""
    return _form_key(plain[len(base):])


def states_legal_form(name: str) -> bool:
    """Whether the name ends in a legal form: written so, it is a company's
    whole legal name (findings item 104)."""
    return bool(legal_form_of(name))


def normalize_entity_name(name: str) -> str:
    """
    Canonical form of a company name for cross-source deduplication.
    Strips legal suffixes, punctuation, and whitespace.
    e.g. 'BlackRock, Inc.' → 'blackrock'
         'BLACKROCK INC'   → 'blackrock'
         'BlackRock'       → 'blackrock'
         'JPMorgan Chase & Co.', 'JPMorgan Chase and Company' → 'jpmorgan chase'
         "Domino's Pizza, Inc.", 'DOMINOS PIZZA INC' → 'dominos pizza'
         'The New York Times Company', 'NEW YORK TIMES CO' → 'new york times'
    """
    name = _plain_name(name)
    # KG first, so the "GmbH & Co." before it goes as a legal form too; then
    # every form at the end, the slash "SA/NV" leaves and a dangling "&" of
    # "& Co" with it ("JPMorgan Chase &" matched nothing, 2026-10-29)
    key = strip_trailing_forms(strip_partnership_form(name))
    # A leading "the": NYT's own "The New York Times Company" keyed apart from
    # EDGAR's "NEW YORK TIMES CO" (2026-10-29b). Kept when nothing else is
    # left — "The Limited" is a name.
    return _LEADING_THE.sub("", key) or key


# ── A legal name's key: the legal form kept ───────────────────────────────────

# "Northwest Natural Gas Company (dba NW Natural)": the name is before it
_ALIAS = re.compile(r"(?<!\s)\s*+\((?:dba|d/b/a|fka|f/k/a|formerly|aka|a/k/a)\b[^()]*\)", re.I)
#: of a name as typed; `_LEADING_THE` above is for a finished key, in lower case already
_LEADING_THE_ANY_CASE = re.compile(r"^\s*the\s+", re.I)

# One legal form, spelled either way.
_FORM_SPELLING = ((r"\blimited\b", "ltd"), (r"\bcorporation\b", "corp"), (r"\bincorporated\b", "inc"),
                  (r"\bcompany\b", "co"), (r"\bpublic limited company\b", "plc"))


def _form_plain(name: str) -> str:
    """The name casefolded, accents and EDGAR's state tag dropped, each legal
    form in one spelling: "Ltd." is "Limited"."""
    plain = unicodedata.normalize("NFKD", strip_edgar_tag(name)).casefold()
    for long, short in sorted(_FORM_SPELLING, key=lambda p: -len(p[0])):
        plain = re.sub(long, short, plain)
    return plain


def _form_key(name: str) -> str:
    """``sec_ex21._compact`` with each legal form in one spelling: "Ltd." is "Limited"."""
    return re.sub(r"[^a-z0-9]", "", _form_plain(name))


def _own_name(name: str) -> str:
    """A name without what is not the name: a leading "The", an alias in
    brackets ("(dba NW Natural)")."""
    return _LEADING_THE_ANY_CASE.sub("", _ALIAS.sub("", name or ""))


def legal_name_key(name: str) -> str:
    """One legal entity's name, however it is typeset: a leading "The", an
    alias in brackets, EDGAR's state tag, punctuation, accents and case
    dropped, the legal form kept and spelled one way — "The New York Times
    Company" and "NEW YORK TIMES CO" agree, "PBF Energy Limited" and "PBF
    Energy Inc." do not (`sec_ex21._is_filer`, `legal_identity`)."""
    return _form_key(_own_name(name))
