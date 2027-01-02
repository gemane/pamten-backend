"""The words a filing uses for the shares themselves, read as one.

Two readers compare share-class titles: the 13D/G recalculation
(`_class_key`, which decides whose share total reaches whom) and the
ownership panel (`ownership_summary._class_key`, which decides which percentages
are added up). Each strips the wording around a title in its own way — the
panel keeps a list of securities as a set of parts — but which words mean the
same security is one question with one answer, and it lives here: the first
reader learned it in findings item 324 and the second was left behind until
item 326 (a class's holders stood in two sums at 131 companies on dev).

Which class a title names by its letter is asked here too (`class_letter`): the
recalculation and the share of the whole company (`company_share`) look up the
count of that class with it.
"""
import re
from collections import Counter
from collections.abc import Iterable

#: "Common Shares" is "Common Stock", "Ordinary Shares" the same in a foreign
#: issuer's words.
_SHARE_WORDS = {"share": "stock", "shares": "stock", "stocks": "stock", "ordinary": "common"}
#: The letter (or number) of a lettered class: "class a", "class 1".
_LETTERED_CLASS = re.compile(r"\bclass ([a-z]|\d+)\b")
#: Every class a title names by a letter or number: "class b", "series a".
_CLASS_LETTERS = re.compile(r"\b(?:class|series)\s+([a-z]|\d+)\b")


def same_security_words(key: str) -> str:
    """``key`` — one title in lower-case words, its glosses and par value
    already dropped — with the words for the shares read as one.

    A lettered class is its letter: BlackRock covers "Class A Stock" where
    other holders write "Class A Common Stock", "Class A Ordinary Shares",
    "Common Stock, Class B" or a bare "Class A". What names another security
    stays — a second letter, "preferred", "series", "units", "depositary"."""
    key = " ".join(_SHARE_WORDS.get(w, w) for w in key.split())
    lettered = _LETTERED_CLASS.search(key)
    if lettered and set(key.replace(lettered.group(0), " ").split()) <= {"common", "stock"}:
        return f"class {lettered.group(1)} stock"
    return key


def of_another_class(title: str | None, other: str | None) -> bool:
    """Whether two covers are about different share classes: each names one by
    its letter, and none in common (findings item 357).

    For asking whether two Schedule 13Ds of one family can be the same one, so
    only what the titles say outright counts. Wording is no difference — one
    schedule's covers said "Common Shares" and later "Voting Common Stock"
    (NovaGold), "Class A Common Stock and Class V Common Stock" and later
    "Class A Common Stock" (Rush Street Interactive) — and a title that names no
    letter contradicts none."""
    mine, theirs = (set(_CLASS_LETTERS.findall((t or "").lower())) for t in (title, other))
    return bool(mine and theirs and not mine & theirs)


#: "Series C Liberty Live Common Stock": the Liberty companies call their classes
#: series, and a manager's quarterly list says "COM SER C". Only of ordinary shares — a
#: series of preferred stock, notes or a fund is another security.
_SHARES_NAMED = r"\b(?:common|ordinary|stock|shares|com|shs)\b"
_SERIES = re.compile(rf"\bser(?:ies)?\s+([a-z])\b(?=.*{_SHARES_NAMED})|{_SHARES_NAMED}.*\bser(?:ies)?\s+([a-z])\b", re.I)
_OTHER_SERIES = re.compile(
    r"prefer|\bpref\b|\bpfd\b|\bnotes?\b|\bbonds?\b|debenture|warrant|\brights?\b|\bunits?\b|\bfunds?\b|\btrust\b|depositary", re.I)


def series_letter(title: str | None) -> str | None:
    """The letter of the class a title names as a "series" of ordinary shares,
    or None (findings item 350). Read as a title without a class, Linonia's
    5,703,902 "Series C Liberty Live Common Stock" were divided by the count of
    two Series A: 11.51 % for the 9.0 % it filed."""
    m = _SERIES.search(title or "")
    return (m.group(1) or m.group(2)).upper() if m and not _OTHER_SERIES.search(title or "") else None


#: The par value a cover's title carries, in whichever order the filer wrote it:
#: "par value $0.001 per share", "$0.001 par value per share", "par value NIS 0.10
#: per share", "nominal value 25p per share". Only the amount and its "per share"
#: go — what follows may be a second security ("… per share Class B Common Stock").
#: The amount's leading word is its currency ("NIS", "US", "Euro") — or the "of" of
#: "par value of $0.001".
_AMOUNT = r"(?:[a-z]{1,4}\s?)?[$€£]{0,2}\s?\d*[.,]?\d[\d.,]*(?:\s?(?:p|pence|cents?|euros?)\b)?"
_PER_SHARE = r"(?:\s+(?:per|each)\s+share|\s+each)?"
_PAR_VALUE_AFTER = re.compile(
    rf"(?:par|nominal)\s+value\s*,?\s*{_AMOUNT}{_PER_SHARE}")
_PAR_VALUE_BEFORE = re.compile(rf"(?:[a-z]{{0,4}}[$€£])?\s?\d*[.,]?\d[\d.,]*\s+(?:par|nominal)\s+value{_PER_SHARE}")
_PAR_VALUE_WORDS = re.compile(r"(?:(?:without|no)\s+)?(?:par|nominal)\s+value|\bper\s+share\b")


def without_par_value(title: str) -> str:
    """A lower-case title without its par value, in either order (findings
    item 242): "common stock, $0.001 par value per share", "common stock, par
    value $0.001 per share", "ordinary shares, nominal value 25p per share",
    "common stock, no par value"."""
    title = _PAR_VALUE_AFTER.sub(" ", title)
    title = _PAR_VALUE_BEFORE.sub(" ", title)
    return _PAR_VALUE_WORDS.sub(" ", title)


#: the words of a title that say it is a class of a company's shares, not which
_ANY_CLASS = frozenset({"class", "series", "common", "ordinary", "stock", "stocks", "share", "shares", "units", "group",
                        "and", "of", "the", "corporation", "corp", "inc", "company", "co", "ltd", "limited", "plc", "llc", "lp"})
_TICKER = re.compile(r"\(\s*[a-z.]{1,6}\s*\)")
_WORDS = re.compile(r"[a-z0-9]+")


def class_name(title: str | None, company: str) -> tuple[frozenset[str], str]:
    """Which class of ``company`` a title names (findings item 351): (its
    letters, the name of its own as one word). Of Liberty Media Corp:

    - "Series C Liberty Live Common Stock, par value $0.01" → ({"c"}, "live")
    - "SERIES C SIRIUS XM COMMON STOCK", "Series C Liberty SiriusXM Common
      Stock (LSXMK)" → ({"c"}, "siriusxm")
    - "Series A common stock" → ({"a"}, ""), "Common Stock" → ({}, "")

    The company's own name is no name of a class."""
    t = without_par_value(_TICKER.sub(" ", re.split(r"\brepresenting\b", (title or "").lower())[0]))
    letters = frozenset(_CLASS_LETTERS.findall(t))
    known = _ANY_CLASS | letters | set(_WORDS.findall(company.lower()))
    return letters, "".join(w for w in _WORDS.findall(t) if w not in known)


#: "Class A common stock", "Class V-1", a 13F table's "CL A" / "CLA" / "CL B
#: NEW" — the letter a holding's title names.
_LETTER = re.compile(r"\bclass\s*([a-z])(?![a-z])|\bcl\s+([a-z])(?![a-z])|\bcl([a-c])\b", re.I)
_PREFERRED = re.compile(r"prefer|\bpfd\b|\bpref\b", re.I)
_COMMON = re.compile(r"common|ordinary", re.I)


def class_letter(title: str | None) -> str | None:
    """The `by_class` key of the class a holding's title names: its letter, ""
    for common or ordinary shares without one, None for a preferred class or a
    title that says neither."""
    t = title or ""
    if _PREFERRED.search(t):
        return None
    if m := _LETTER.search(t):
        return next(g for g in m.groups() if g).upper()
    return series_letter(t) or ("" if _COMMON.search(t) else None)


def classes_named(title: str | None) -> list[str]:
    """Every class a title names by its letter or number, as a page says it:
    ["Class B"], ["Series A"], "CL A" as ["Class A"], "COM SER C" as ["Series C"]."""
    t = title or ""
    named = {tuple(m.group(0).split()) for m in _CLASS_LETTERS.finditer(t.lower())}
    named |= {("class", letter.lower()) for found in _LETTER.findall(t) for letter in found if letter}
    if not named and (letter := series_letter(t)):
        named = {("series", letter.lower())}
    return sorted(f"{word.capitalize()} {letter.upper()}" for word, letter in named)


#: "Class R6 Shares" of a fund, "Class V-1 Common Stock"
_NUMBERED = re.compile(r"\b(class|series)\s+([a-z]-?\d{1,2})\b", re.I)


def in_short(title: str | None) -> str | None:
    """A title as a page says it: the classes it names, "Class B", or itself up to
    its first comma, "Common Stock"."""
    if m := _NUMBERED.search(title or ""):
        return f"{m.group(1).capitalize()} {m.group(2).upper()}"
    return ", ".join(classes_named(title)) or (title or "").split(",")[0].strip() or None


def names_a_class(title: str | None) -> bool:
    """Does a holding's title name a lettered class — the sign its issuer has
    more than one? The Liberty companies call theirs a series (findings item
    363)."""
    return bool(_LETTER.search(title or "")) or series_letter(title) is not None


def classes_by_number(statements: Iterable[tuple[str | None, str | None]]) -> dict[str, str]:
    """{a security's number (CUSIP): the letter of its class}, from the (number,
    title) pairs of the ``statements`` about one company. Most of them decide:
    Adolph Coors' 13D on Molson Coors' Class A gives the number of its Class B."""
    said: dict[str, Counter] = {}
    for number, title in statements:
        if number and len(classes_named(title)) == 1 and (letter := class_letter(title)):
            said.setdefault(number.upper(), Counter())[letter] += 1
    return {number: max(letters, key=lambda x: (letters[x], x)) for number, letters in said.items()}


def classes_meant(title: str | None, number: str | None, numbers: dict[str, str], classes: Iterable[str]) -> set[str]:
    """The letters of the classes of shares a statement is about: those its title
    names, else that of its security's number (``numbers``: `classes_by_number`),
    else "" for the common share without a letter, where the company has one
    (``classes``: those its cover counts). Empty where nobody can say: Vanguard
    writes "Common Stock" of Alphabet's Class A."""
    if named := classes_named(title):
        return {name.split()[-1] for name in named}
    if letter := numbers.get((number or "").upper()):
        return {letter}
    return {""} if "" in classes and class_letter(title) == "" else set()


#: A depositary share or receipt — "Depository" as Infosys' officers spell it.
_RECEIPT = re.compile(r"deposit[ao]r|\b(?:ADS|ADR|GDS|GDR)s?\b", re.I)


def names_a_receipt(title: str | None) -> bool:
    """Does a title name depositary shares, which stand for the issuer's own?"""
    return bool(_RECEIPT.search(title or ""))


#: A certificate on shares of several classes at once: Televisa's CPO stands for
#: 117 shares of four series, Cemex's for two A and one B.
_CERTIFICATE = re.compile(r"\bCPOs?\b|participation\s+certificate|certificados?\s+de\s+participaci", re.I)


_UNIT = re.compile(r"\bunits?\b", re.I)


def names_a_certificate(title: str | None) -> bool:
    """Does a title name participation certificates, whose count is of no class?"""
    return bool(_CERTIFICATE.search(title or ""))


def names_a_bundle(title: str | None) -> bool:
    """Does a title name a bundle of shares and not the share: a depositary
    receipt, a certificate, a unit? Its count over a count of shares is wrong by
    what one bundle holds."""
    return names_a_receipt(title) or names_a_certificate(title) or bool(_UNIT.search(title or ""))


def _class_key(title: str | None) -> str:
    """The share class a cover's title names, without the wording around it.

    BRC's 2026 schedule on AB InBev covers "Ordinary Shares, without nominal
    value and American Depositary Shares, each of which represents one (1)
    Ordinary Share, without nominal value"; Altria's and Bevco's cover
    "Ordinary Shares, without nominal value". Same shares: the depositary
    receipts are only how some of them trade, and the counts are stated in
    ordinary shares. A different class — "Class A Common Stock" beside
    "Class B" — keeps a different key.

    The par value is wording too, in either order (findings item 242): Weiss's
    13G on Semler Scientific covers "Common Stock, $0.001 par value per share",
    Citadel's "Common Stock, par value $0.001 per share", BlackRock's "Common
    Stock". Read as two classes, Weiss's newer total never reached the other
    two — on dev 373 keys stood for 236 classes.

    So are the words for the shares themselves (findings item 324): "Common
    Shares" is "Common Stock", "Ordinary Shares" the same in a foreign
    issuer's words, and a lettered class is its letter — BlackRock covers
    "Class A Stock" where every other holder writes "Class A Common Stock",
    one writes "Class A Ordinary Shares", "Common Stock, Class B" or a bare
    "Class A". On dev such a statement stood alone at 139 of 1,200 issuers:
    it gave its total to nobody, took nobody's and bore no other holder out
    (Amplitude: BlackRock's 7.6 % against the count of May where FMR's stood
    against August's). What names another security stays in the key — a
    second letter, "preferred", "series", "units", "depositary".
    """
    t = (title or "").lower()
    t = re.split(r"\s+and\s+american\s+depositary", t)[0]
    t = re.sub(r"\([^)]*\)", " ", t)
    t = without_par_value(t)
    # the words for the shares themselves: one rule with the panel's key (item 326)
    return same_security_words(" ".join(re.sub(r"[^a-z0-9]+", " ", t).split()))
