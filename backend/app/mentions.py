"""Whether a stored text names one of a few persons or companies.

Some texts hold a name and no id: the other reporting persons of a joint 13G
(`app.co_filers`), who files for a filing group (`app.voting_groups`), the other
company of a reported deal (`app.share_deals`), a sentence quoted from a filing,
the target of a run. Whoever has to know whether such a name is that of a
certain record asks here: `app.suppressions` for the records a moderator hid,
`app.node_forget` for the one that is deleted.

A filing spells a person its own way, so the words are read as the duplicate
check reads them (`app.person_names`): in any order, without accents, titles and
initials. The rule is wider than that check's, on purpose. "The Jane Example
Revocable Trust" names Jane Example, and "Jane Q. Example" may be Jane Quincy
Example (not Jane Rose Example; nor is "John Example II" John Example III). A
wrong yes leaves one entry out of a list; a wrong no shows the name of somebody
who asked not to be shown.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from itertools import pairwise

from app.former_names import NODE_PROPERTIES, names as plain_names
from app.generations import generation_marks
from app.person_names import _GENERATION_WORDS, _HONORIFICS, _WORD
from app.scraper.mapper import normalize_cik, normalize_entity_name
from app.searchable import _OTHER_NAMES, fold, write_out

#: what a record is known by: the columns `Names` reads
PERSON_COLUMNS = ("full_name", "aliases", "sec_cik")
COMPANY_COLUMNS = ("name", *_OTHER_NAMES, "sec_cik")


def _own_words(name: str) -> list[str]:
    """A person's words in their order, without titles and generation marks, and
    without initials where two words are left."""
    words = [w for w in _WORD.findall(name) if w not in _HONORIFICS and w not in _GENERATION_WORDS]
    full = [w for w in words if len(w) > 1]
    return full if len(full) >= 2 else words


def _all_words(name: str | None) -> tuple:
    return tuple(sorted(_WORD.findall(fold(name))))


def _plain(name: str | None) -> str:
    return " ".join(_WORD.findall(fold(name)))


def _company_names(node: dict) -> Iterable[str]:
    yield node.get("name") or ""
    for column in _OTHER_NAMES:
        values = node.get(column) or []
        yield from plain_names(values) if column in NODE_PROPERTIES else values


class Names:
    """What a few records are called. ``persons`` and ``companies`` are their
    rows, with `PERSON_COLUMNS` and `COMPANY_COLUMNS`."""

    def __init__(self, persons: Iterable[dict] = (), companies: Iterable[dict] = ()):
        persons, companies = list(persons), list(companies)
        self._ciks = {cik for node in persons + companies if (cik := normalize_cik(node.get("sec_cik")))}
        # each name under each of its words, so that a text is compared with the few that share one;
        # the full name stands in its order, given name first, an alias may be EDGAR's "Example Jane Q"
        self._persons: dict[str, set[tuple]] = defaultdict(set)
        self._exact: set[tuple] = set()
        for node in persons:
            for n, name in enumerate((node.get("full_name"), *(node.get("aliases") or []))):
                self._exact.add(_all_words(name))
                for spell in (fold, write_out):
                    words = tuple(_own_words(spell(name)))
                    marks = frozenset(generation_marks(name))
                    for word in words:
                        self._persons[word].add((words, (words[0], words[-1]) if n == 0 else words, marks))
        called = {name for node in companies for name in _company_names(node) if name}
        self._companies = {normalize_entity_name(name) for name in called} - {""}
        # in a sentence a company is told by two words or more: "energy" is no name there
        self._phrases = {p for name in called for p in (_plain(name), _plain(normalize_entity_name(name))) if " " in p}

    def number(self, cik) -> bool:
        """Is this the SEC number of one of them?"""
        return normalize_cik(cik) in self._ciks if cik else False

    def party(self, name: str | None, cik=None) -> bool:
        """Is a party a filing names one of them, or something called after one
        of the persons (a trust, an estate)?"""
        return self.number(cik) or bool(name) and (normalize_entity_name(name) in self._companies or self._a_person(name))

    def called(self, name: str | None) -> bool:
        """Is this one of their names, word for word (`party` takes more)?"""
        return bool(name) and (_all_words(name) in self._exact or normalize_entity_name(name) in self._companies)

    def text(self, sentence: str | None) -> bool:
        """Does a sentence name one of them?"""
        if not sentence:
            return False
        plain = f" {_plain(sentence)} "
        return any(f" {phrase} " in plain for phrase in self._phrases) or self._a_person(sentence)

    def _a_person(self, text: str) -> bool:
        """The text holds all words of a person's name; or the first and the last,
        or nothing but some of them, where no initial speaks against it. A
        generation mark behind the name that is not the person's always does."""
        for spell in (fold, write_out):
            words = _WORD.findall(spell(text))
            said, own = set(words), set(_own_words(spell(text)))
            for name, ends, marks in set().union(*(self._persons[word] for word in said & self._persons.keys())):
                called = set(name)
                behind = generation_marks(*(b for a, b in pairwise(words) if a in called or len(a) == 1))
                if marks and behind and not marks & behind:
                    continue
                if len(called) < 2:
                    if own == called:             # one word is a name only where it is all there is
                        return True
                elif called <= said:
                    return True
                elif set(ends) <= said or len(own) > 1 and own <= called:
                    initials = [b for a, b in pairwise(words) if a in called and len(b) == 1]
                    if all(any(w.startswith(i) for w in called - said) for i in initials):
                        return True
        return False


def of_rows(rows: Iterable[dict]) -> Names:
    """The names of these persons and companies, in any mixture."""
    rows = list(rows)
    return Names([r for r in rows if r.get("full_name")], [r for r in rows if r.get("name")])


def of_nodes(ids: Iterable[str]) -> Names:
    """The names of the persons and companies with these ids."""
    from app.db.arcadedb import run_sql
    wanted = {"ids": sorted(ids)}
    return Names(run_sql(f"SELECT {', '.join(PERSON_COLUMNS)} FROM Person WHERE id IN :ids", wanted),
                 run_sql(f"SELECT {', '.join(COMPANY_COLUMNS)} FROM Entity WHERE id IN :ids", wanted))
