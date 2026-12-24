"""An accented name is found by the spelling of a keyboard without the accent,
and a plain one by the accented (findings item 353), against a real ArcadeDB:
its FULL_TEXT index matches whole words and keeps every accent, so both the
stored text and the query have to carry the plain words."""
import types

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture
def graph(it_db):
    from app.scraper import runner
    from app.scraper.graph_writer import _upsert_entity_by_name, _upsert_person_by_name
    runner._upsert_person(full_name="Mathias Döpfner", nationality="DE", description="", wikidata_id="Q64581")
    _upsert_person_by_name("Søren Brinck", source_id=None)
    _upsert_person_by_name("George Munoz", source_id=None)
    for name in ("NESTLÉ ČESKO S.R.O.", "Österreichische Post AG", "Mueller Industries Inc", "Polska Spółka Gazownictwa"):
        _upsert_entity_by_name(name, source_id=None)
    return it_db


def _find(query):
    from app.routers.search import search
    return [r["node"].get("name") or r["node"].get("full_name") for r in search(q=query, limit=10)]


@pytest.mark.parametrize("query, name", [
    ("dopfner", "Mathias Döpfner"), ("doepfner", "Mathias Döpfner"), ("Döpfner", "Mathias Döpfner"),
    ("Mathias Dopfner", "Mathias Döpfner"),
    ("soren", "Søren Brinck"), ("Soeren Brinck", "Søren Brinck"), ("Søren", "Søren Brinck"),
    ("Muñoz", "George Munoz"),                                          # the SEC writes no accent, the reader does
    ("nestle cesko", "NESTLÉ ČESKO S.R.O."), ("oesterreichische post", "Österreichische Post AG"),
    ("osterreichische post", "Österreichische Post AG"), ("Müller", "Mueller Industries Inc"),
    ("polska spolka", "Polska Spółka Gazownictwa"),
])
def test_found_by_either_spelling(graph, query, name):
    assert _find(query)[0] == name


def test_the_right_name_leads_the_words_it_shares(graph):
    """Ranked by the name in its plain spelling: "Mathias Brinck" shares one word, Döpfner both."""
    from app.scraper.graph_writer import _upsert_person_by_name
    _upsert_person_by_name("Mathias Brinck", source_id=None)
    assert _find("mathias dopfner")[0] == "Mathias Döpfner"


def test_the_backfill_writes_what_the_writers_write(it_db):
    import manage
    it_db.run_command("CREATE (:Person {id: 'p', full_name: 'Mathias Döpfner', aliases: ['M. Döpfner']})")
    it_db.run_command("CREATE (:Entity {id: 'e', name: 'BlackRock, Inc.', type: 'company'})")
    manage.cmd_backfill_search(types.SimpleNamespace(batch=1000))
    assert it_db.run_sql("SELECT search_text FROM Person")[0]["search_text"].split()[-2:] == ["dopfner", "doepfner"]
    assert it_db.run_sql("SELECT search_text FROM Entity")[0]["search_text"].strip() == "BlackRock, Inc."
    assert _find("doepfner") == ["Mathias Döpfner"]
