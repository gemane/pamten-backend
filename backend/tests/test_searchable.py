"""What the search index reads of a node, and what a query asks it for
(`app.searchable`, findings item 353): an accented name is found by the
spelling of a keyboard without the accent, and the other way round."""
import ast
from pathlib import Path

import pytest

from app import searchable as sb
from app.routers.search import _credible_match, _rank
from app.scraper.mapper import normalize_entity_name

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("text, dropped, written_out", [
    ("Mathias Döpfner", "mathias dopfner", "mathias doepfner"), ("ÖSTERREICH", "osterreich", "oesterreich"),
    ("Søren Brinck", "soren brinck", "soeren brinck"), ("Ærø Å", "aero a", "aeroe aa"),
    ("Straße", "strasse", "strasse"), ("Spółka", "spolka", "spolka"), ("David Vélez", "david velez", "david velez"),
    ("Döpfner", "dopfner", "doepfner"),                       # the accent as a character of its own
    ("Þóra Guðrún", "thora gudrun", "thora gudrun"), ("Işık", "isik", "isik"),
    ("ソフトバンクグループ", "ソフトバンクグループ", "ソフトバンクグループ"),   # a kana's mark is no accent
    ("Газпром", "газпром", "газпром"), ("BlackRock", "blackrock", "blackrock"), ("", "", ""), (None, "", ""),
])
def test_two_plain_spellings(text, dropped, written_out):
    assert (sb.fold(text), sb.write_out(text)) == (dropped, written_out)


@pytest.mark.parametrize("parts, stored", [
    (("Mathias Döpfner", None), "Mathias Döpfner dopfner doepfner"),
    (("NESTLÉ ČESKO S.R.O.", "Nestlé", ""), "NESTLÉ ČESKO S.R.O. Nestlé nestle cesko"),
    (("Søren Brinck", "Soren Brinck"), "Søren Brinck Soren Brinck soeren"),      # "soren" stands there already
    (("BlackRock, Inc.", "an asset manager"), "BlackRock, Inc. an asset manager"),
    (("Do\u0308pfner",), "Do\u0308pfner dopfner doepfner"),
    (("Газпром", " Gazprom "), "Газпром Gazprom"), ((None, ""), ""), ((), ""),
])
def test_what_is_stored(parts, stored):
    assert sb.searchable(*parts) == stored
    assert sb.searchable(stored) == stored                                       # and once is enough


def test_what_is_asked_for():
    assert sb.asked_for("Döpfner Springer") == "döpfner springer dopfner doepfner"
    assert sb.asked_for("Apple") == "apple" and sb.asked_for(None) == ""


def _is(node: dict, q: str) -> tuple:
    """(words of the query the name has, how the name matches it), of the rank."""
    rank = _rank(node, q.lower(), q.lower().split(), 0, normalize_entity_name(q))
    return -rank[1], rank[2]


@pytest.mark.parametrize("name", ["Mathias Döpfner", "Mathias Dopfner", "Mathias Doepfner"])
@pytest.mark.parametrize("q", ["mathias döpfner", "döpfner"])
def test_the_rank_reads_every_spelling_of_a_name(name, q):
    assert _is({"full_name": name}, q) == ((2, 0) if " " in q else (1, 2))


@pytest.mark.parametrize("q, found", [("dopfner", 1), ("doepfner", 1), ("döpfner", 1), ("dapfner", 0)])
def test_and_every_spelling_of_the_query(q, found):
    assert _is({"full_name": "Mathias Döpfner"}, q)[0] == found
    assert _is({"full_name": "X", "aliases": ["Mathias Döpfner"]}, q)[0] == found


def test_a_whole_legal_name_keeps_its_letters_on_both_sides():
    """The query's own key has the "ł", the folded names' have not."""
    node, q = {"name": "PZU Spółka Akcyjna"}, "Spółka PZU Sp. z o.o."
    assert _credible_match(node, q.lower().split(), normalize_entity_name(q), q) is False
    node, q = {"name": "ORLEN Łódź GmbH", "name_normalized": "other"}, "Łódź Orlen GmbH"
    assert _credible_match(node, q.lower().split(), normalize_entity_name(q), q) is True


def _texts(tree):
    """Every value the source puts into a `search_text`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            yield from (v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == "search_text")
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if (isinstance(t, ast.Name) and t.id == "search_text") or (
                        isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "search_text"):
                    yield node.value
        elif isinstance(node, ast.keyword) and node.arg in ("search_text", "stext"):
            yield node.value
        elif isinstance(node, ast.FunctionDef) and node.name in ("_person_search_text", "_search_text"):
            yield from (n.value for n in ast.walk(node) if isinstance(n, ast.Return))


def test_one_function_makes_every_search_text():
    """A writer that joins the names itself leaves the plain spellings out, and nothing says so."""
    makers = {"searchable", "_person_search_text", "_search_text"}
    seen, alone = 0, []
    for path in sorted((ROOT / "app").rglob("*.py")):
        for value in _texts(ast.parse(path.read_text(encoding="utf-8"))):
            seen += 1
            made = isinstance(value, ast.Call) and getattr(value.func, "id", getattr(value.func, "attr", "")) in makers
            # a variable of the name is checked where it is made; "" is a node nobody searches for
            if not made and not (isinstance(value, ast.Name) and value.id == "search_text") and not (
                    isinstance(value, ast.Constant) and value.value in ("", "LIST", "STRING")):
                alone.append(f"{path.relative_to(ROOT)}:{value.lineno}")
    assert not alone, f"search_text made without app.searchable: {alone}"
    assert seen >= 20
