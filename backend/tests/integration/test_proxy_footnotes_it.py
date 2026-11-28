"""Real-ArcadeDB: the tables the footnote pass finds in the graph (app/scraper/proxy_footnotes.py).

Skipped unless ARCADEDB_IT_URL is set — see conftest.py.
"""
import pytest

pytestmark = pytest.mark.integration

URL = "https://www.sec.gov/Archives/edgar/data/1319161/000119312526012345/d1def14a.htm"


def test_the_tables_in_the_graph_are_those_an_open_edge_names(it_db):
    from app.scraper import proxy_footnotes
    it_db.run_command("CREATE (:Entity {id:'sec:0001319161', name:'Warner Music Group Corp.'})")
    it_db.run_command("CREATE (:Entity {id:'sec:1', name:'Other Corp'})")
    for owner, form, url, until in (("a", "DEF 14A", URL, None), ("b", "DEF 14A", URL, None),          # one table, two rows
                                    ("c", "10-K/A", URL + "2", None), ("d", "DEF 14A", URL + "3", "2026-01-01"),
                                    ("e", "13G", URL + "4", None)):
        it_db.run_command("CREATE (:Entity {id:$o})", {"o": owner})
        it_db.run_command("MATCH (o:Entity {id:$o}), (e:Entity {id:$e}) CREATE (o)-[:OWNS {filing_type:$f, source_url:$u, until:$t}]->(e)",
                          {"o": owner, "e": "sec:1" if owner == "c" else "sec:0001319161", "f": form, "u": url, "t": until})
    assert proxy_footnotes.tables_in_graph() == [
        {"id": "sec:1", "name": "Other Corp", "url": URL + "2"},
        {"id": "sec:0001319161", "name": "Warner Music Group Corp.", "url": URL}]   # the ended and the 13G edge name no table
