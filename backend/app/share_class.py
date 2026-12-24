"""The words a filing uses for the shares themselves, read as one.

Two readers compare share-class titles: the 13D/G recalculation
(`sec_13dg._class_key`, which decides whose share total reaches whom) and the
ownership panel (`routers/search._class_key`, which decides which percentages
are added up). Each strips the wording around a title in its own way — the
panel keeps a list of securities as a set of parts — but which words mean the
same security is one question with one answer, and it lives here: the first
reader learned it in findings item 324 and the second was left behind until
item 326 (a class's holders stood in two sums at 131 companies on dev).
"""
import re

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
#: series. Only of ordinary shares — a series of preferred stock, notes or a fund
#: is another security.
_SERIES = re.compile(r"\bseries\s+([a-z])\b(?=.*\b(?:common|ordinary|stock|shares)\b)", re.I)
_OTHER_SERIES = re.compile(
    r"prefer|\bpref\b|\bpfd\b|\bnotes?\b|\bbonds?\b|debenture|warrant|\brights?\b|\bunits?\b|\bfunds?\b|\btrust\b|depositary", re.I)


def series_letter(title: str | None) -> str | None:
    """The letter of the class a title names as a "series" of ordinary shares,
    or None (findings item 350). Read as a title without a class, Linonia's
    5,703,902 "Series C Liberty Live Common Stock" were divided by the count of
    two Series A: 11.51 % for the 9.0 % it filed."""
    m = _SERIES.search(title or "")
    return m.group(1).upper() if m and not _OTHER_SERIES.search(title or "") else None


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
