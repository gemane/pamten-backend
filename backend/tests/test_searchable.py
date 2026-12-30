"""What the search index reads of a node, and what a query asks it for
(`app.searchable`, findings item 353): an accented name is found by the
spelling of a keyboard without the accent, and the other way round."""
import ast
from pathlib import Path

import pytest

from app import searchable as sb
from app.name_search import _credible_match, _rank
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


HON_HAI = {"name": "鸿海精密工业股份有限公司", "description": "a maker", "aliases": ["Foxconn", "Hon Hai"],
           "other_names": ["Hon Hai Precision Industry Co., Ltd."], "gleif_trading_names": ["HH"],
           "former_names": ["Hon Hai Plastics|1982-01-01", "Hon Hai|"], "gleif_former_names": ["Pre|Pipe Ltd|2001-05-05"],
           "registration_number": "04541302", "sec_cik": "0001", "country": "TW"}


def test_a_company_is_found_by_everything_its_node_calls_it():
    """Each once, a former name without its day, nothing that is no name (findings item 411)."""
    assert sb.of_company(HON_HAI) == ("鸿海精密工业股份有限公司 a maker Foxconn Hon Hai Hon Hai Precision Industry Co., Ltd. HH "
                                      "Hon Hai Plastics Pre|Pipe Ltd 04541302")
    assert sb.of_company({}) == "" == sb.of_company({"name": None, "aliases": [None, " "], "former_names": []})
    assert sb.of_company({"name": "Döpfner GmbH", "aliases": ["DÖPFNER GMBH"]}) == "Döpfner GmbH dopfner doepfner"


def test_what_the_caller_writes_replaces_what_is_stored():
    text = sb.of_company(HON_HAI, name="Hon Hai Inc", aliases=["Fox"], description=None, former_names=["Old|2020-01-01"])
    assert text == "Hon Hai Inc Fox Hon Hai Precision Industry Co., Ltd. HH Old Pre|Pipe Ltd 04541302"


def test_every_list_of_names_a_company_has_is_read():
    """A new field that holds names of a company has to be in `COMPANY_FIELDS`, or nobody finds it by them."""
    from app.db import schema
    lists = {field for label, field, kind in schema._TYPED_PROPERTIES if label == "Entity" and kind == "LIST" and "name" in field}
    assert lists and lists <= set(sb.COMPANY_FIELDS)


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
        elif isinstance(node, ast.FunctionDef) and node.name == "_person_search_text":
            yield from (n.value for n in ast.walk(node) if isinstance(n, ast.Return))


def test_one_function_makes_every_search_text():
    """A writer that joins the names itself leaves the plain spellings out, and nothing says so."""
    makers = {"searchable", "_person_search_text", "of_company"}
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


#: who names the parts itself: a person's name and aliases are all there is of them, a voting
#: group has its own two, a trusted peer sends a bare name
_NAME_THE_PARTS = {"best_name.keep_best_name", "bulk_import.keep_other_names", "federation._upsert_entity",
                   "federation._upsert_person", "graph_writer._person_search_text", "node_forget._forget_party",
                   "person_merge.merge_person_records",
                   "persons.create_person", "persons.update_person", "sec_writer._upsert_voting_group"}


def test_a_company_s_text_is_made_of_its_whole_node():
    """A company has eight fields of names; a writer that lists the ones it holds takes the others'
    words out (findings item 411). It calls `of_company`, or leaves the text to the bulk writer."""
    calls = {f"{path.stem}.{f.name}" for path in (ROOT / "app").rglob("*.py") if path.name != "searchable.py"
             for f in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(f, ast.FunctionDef)
             for n in ast.walk(f) if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "searchable"}
    assert calls == _NAME_THE_PARTS
