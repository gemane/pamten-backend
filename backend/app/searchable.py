"""What the search index reads of a node, and what a query asks it for: names in
the spelling of a plain keyboard beside their own (findings item 353).

ArcadeDB's FULL_TEXT index keeps every accent and matches whole words, so Mathias
Döpfner was found by "döpfner" and by nothing somebody without that key types: on
dev the plain word found 89 of 446 accented words of company names. Both sides
carry the plain spellings now — the text a writer stores (`searchable`) and the
words a query asks for (`asked_for`), since the SEC writes "Dopfner" and the
reader may type "Döpfner".

There are two plain spellings: the accent dropped ("Dopfner") and, for the
letters that have one, the written-out form ("Doepfner", "Oesterreich", "Soeren").

One function for all who write `search_text`; `tests/test_searchable.py` reads the
source for another. Pure, and quick for the millions of names that need nothing.

A company's is made of its whole node (`of_company`), never of the names a writer
happens to hold: each of them rebuilt the text from its own and took the others' out.
"""
from __future__ import annotations

import re

from app import former_names
from app.scraper.mapper import fold_marks

#: letters no accent makes: `fold_marks` keeps them, because a name's key must
#: tell them apart; a search need not
_LETTERS = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ð": "d", "Ð": "D", "ħ": "h", "Ħ": "H",
                          "ı": "i", "ŧ": "t", "Ŧ": "T", "æ": "ae", "Æ": "Ae", "œ": "oe", "Œ": "Oe", "ß": "ss", "ẞ": "SS",
                          "þ": "th", "Þ": "Th"})
_WRITTEN_OUT = str.maketrans({"ä": "ae", "Ä": "Ae", "ö": "oe", "Ö": "Oe", "ü": "ue", "Ü": "Ue", "ø": "oe", "Ø": "Oe",
                              "å": "aa", "Å": "Aa"})
_WORD = re.compile(r"\w+")

#: The longest text that is looked for. Of 11 million names in EDGAR's list, GLEIF's file and
#: the UK register the longest has 429 characters: a longer one finds nothing and only takes time.
LONGEST_QUERY = 500


def fold(text: str | None) -> str:
    """The text in small letters with every accent dropped: "Döpfner" → "dopfner"."""
    text = (text or "").lower()
    return text if text.isascii() else fold_marks(text).translate(_LETTERS)


def write_out(text: str | None) -> str:
    """The same with ä, ö, ü, ø and å written out: "Döpfner" → "doepfner"."""
    text = (text or "").lower()
    return text if text.isascii() else fold(_composed(text).translate(_WRITTEN_OUT))


def _composed(text: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", text)


def _plain_words(text: str) -> list[str]:
    """The plain spellings of the text's words that it does not hold itself."""
    if text.isascii():
        return []
    held = {w.lower() for w in _WORD.findall(text)}
    out: list[str] = []
    for word in dict.fromkeys(_WORD.findall(_composed(text))):
        if not word.isascii():
            for plain in (fold(word), write_out(word)):
                if plain != word.lower() and plain not in held:
                    held.add(plain)
                    out.append(plain)
    return out


def searchable(*parts: str | None) -> str:
    """The `search_text` of a node: its name, description, other names and
    numbers, whichever it has, and the plain spellings of their words."""
    text = " ".join(p.strip() for p in parts if p and p.strip())
    return " ".join([text, *_plain_words(text)]) if not text.isascii() else text


#: what a company's node keeps of names beside its own: lists, two of them dated
_OTHER_NAMES = ("aliases", "other_names", "gleif_trading_names", *former_names.NODE_PROPERTIES)
#: the fields a company is found by …
COMPANY_FIELDS = ("name", "description", *_OTHER_NAMES, "registration_number")
#: … and the same for a Cypher RETURN, the company called `e`
COMPANY_COLUMNS = ", ".join(f"e.{f} AS {f}" for f in COMPANY_FIELDS)


def of_company(node, **changes) -> str:
    """The `search_text` of a company: every name its node holds, the description
    and the registration number, each once. ``node``: the company as stored (its
    `COMPANY_FIELDS`); ``changes``: the fields the caller is about to write.

    On dev 365 of 12,195 companies lacked one of these, most of them the number or a
    former name: the SEC's writer, Wikidata's, the filer's join and the merge each
    made the text of the names they knew. The night after a rebuild "Foxconn" found
    no longer the company, but only subsidiaries, because GLEIF's update had written
    the text from GLEIF's names (findings item 411, 2026-12-29)."""
    said: dict[str, str] = {}
    for field in COMPANY_FIELDS:
        value = changes[field] if field in changes else node.get(field)
        values = value if isinstance(value, (list, tuple)) else [value]
        for v in former_names.names(values) if field in former_names.NODE_PROPERTIES and value else values:
            if v:
                said.setdefault(str(v).strip().lower(), str(v))
    return searchable(*said.values())


def asked_for(query: str | None) -> str:
    """The words to ask the index for: the query's in small letters, and their
    plain spellings. (`CONTAINSTEXT` finds a row that holds any of them.)"""
    return searchable((query or "").lower())
