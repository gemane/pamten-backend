"""Real-ArcadeDB: the timeline begins with the company's founding year and
its incorporation day, read off the node itself — and a filing group, which
has neither, gets none.

Skipped unless ARCADEDB_IT_URL is set — see conftest.py.
"""
import pytest

pytestmark = pytest.mark.integration


def _own(events):
    return [(e["kind"], e["since"]) for e in events if e["party"] is None]


def test_the_timeline_begins_with_the_founding_and_the_incorporation(it_db):
    from app.routers.relationships import ownership_history_of
    it_db.run_command("CREATE (:Entity {id:'a', name:'Apple Inc.', name_normalized:'apple inc', "
                      "founded:1976, incorporated_on:'1977-01-03'})")
    it_db.run_command("CREATE (:Entity {id:'s', name:'Sub', name_normalized:'sub'})")
    it_db.run_command("MATCH (a:Entity {id:'a'}), (b:Entity {id:'s'}) "
                      "CREATE (a)-[:OWNS {since:'1990-05-01', until:null, source_id:'gleif'}]->(b)")
    events, _ = ownership_history_of("a")
    assert _own(events) == [("incorporated", "1977-01-03"), ("founded", "1976")]
    assert [e["kind"] for e in events] == ["ownership_out", "incorporated", "founded"], "newest first; the beginning is last"
    assert events[-1] == {"kind": "founded", "since": "1976", "until": None, "active": False, "party": None}
    # a company with neither fact tells neither
    assert _own(ownership_history_of("s")[0]) == []


def test_one_fact_alone_and_a_beginning_beside_an_end(it_db):
    from app.routers.relationships import ownership_history_of
    it_db.run_command("CREATE (:Entity {id:'y', name:'Year Only', name_normalized:'year only', founded:1690})")
    it_db.run_command("CREATE (:Entity {id:'d', name:'Day Only', name_normalized:'day only', "
                      "incorporated_on:'1985-04-18', dissolved_on:'2023-03-15'})")
    assert _own(ownership_history_of("y")[0]) == [("founded", "1690")]
    assert _own(ownership_history_of("d")[0]) == [("dissolved", "2023-03-15"), ("incorporated", "1985-04-18")]
