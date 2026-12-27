"""
Real-ArcadeDB integration test for "keep separate" (confirmed-distinct persons)
and the merge log. Skipped unless ARCADEDB_IT_URL is set — see conftest.py.
"""
import pytest

pytestmark = pytest.mark.integration

ROLE = {"role": "contributor"}


def _make_flagged_pair(it_db):
    # order-flipped name + shared company → a high-confidence duplicate group
    it_db.run_command("CREATE (:Person {id:'p1', full_name:'Warren E Buffett', wikidata_id:'Q1'})")
    it_db.run_command("CREATE (:Person {id:'p2', full_name:'Buffett Warren E'})")
    it_db.run_command("CREATE (:Entity {id:'brk', name:'Berkshire Hathaway', type:'company'})")
    it_db.run_command("MATCH (p:Person {id:'p1'}),(e:Entity{id:'brk'}) CREATE (p)-[:HAS_ROLE {role:'CEO'}]->(e)")
    it_db.run_command("MATCH (p:Person {id:'p2'}),(e:Entity{id:'brk'}) CREATE (p)-[:OWNS {}]->(e)")


def _flagged(res):
    return any({m["id"] for m in g["members"]} == {"p1", "p2"} for g in res["groups"])


def test_keep_separate_suppresses_and_undo_restores(it_db):
    from app.routers.persons import (find_duplicate_persons, keep_separate,
                                     undo_keep_separate, list_kept_separate)
    from app.models.person import KeepSeparateRequest
    _make_flagged_pair(it_db)

    assert _flagged(find_duplicate_persons(_=ROLE))               # flagged initially

    keep_separate(KeepSeparateRequest(ids=["p1", "p2"]), _=ROLE)
    assert not _flagged(find_duplicate_persons(_=ROLE))           # suppressed
    kept = list_kept_separate(_=ROLE)
    assert any({p["a_id"], p["b_id"]} == {"p1", "p2"} for p in kept["pairs"])

    undo_keep_separate(KeepSeparateRequest(ids=["p1", "p2"]), _=ROLE)
    assert _flagged(find_duplicate_persons(_=ROLE))               # flagged again
    assert list_kept_separate(_=ROLE)["count"] == 0


def test_the_companies_and_the_persons_kept_separate_are_two_lists_newest_first(it_db):
    from app.routers import entities, persons
    for label, prop, ids in (("Person", "full_name", ("p1", "p2")), ("Entity", "name", ("e1", "e2", "e3"))):
        for i in ids:
            it_db.run_command(f"CREATE (:{label} {{id: $id, {prop}: $n}})", {"id": i, "n": f"Name of {i}"})
    for label, a, b, day in (("Person", "p1", "p2", "2026-03-01"), ("Entity", "e1", "e2", "2026-01-01"), ("Entity", "e3", "e1", "2026-02-01")):
        it_db.run_command(f"MATCH (a:{label} {{id: $a}}), (b:{label} {{id: $b}}) CREATE (a)-[:NOT_DUPLICATE {{at: $day}}]->(b)",
                          {"a": a, "b": b, "day": f"{day}T10:00:00+00:00"})
    kept = persons.list_kept_separate(_=ROLE)
    assert kept["count"] == 1
    assert kept["pairs"] == [{"a_id": "p1", "a_name": "Name of p1", "b_id": "p2", "b_name": "Name of p2",
                              "at": "2026-03-01T10:00:00+00:00"}]
    assert [(p["a_id"], p["b_id"], p["b_name"]) for p in entities.list_kept_separate(_=ROLE)["pairs"]] == [
        ("e3", "e1", "Name of e1"), ("e1", "e2", "Name of e2")]


def test_merge_log_records_merges(it_db):
    from app.routers.persons import merge_persons, merge_log
    from app.models.person import PersonMergeRequest
    it_db.run_command("CREATE (:Person {id:'k', full_name:'Larry Page', wikidata_id:'Q1'})")
    it_db.run_command("CREATE (:Person {id:'d', full_name:'Page Lawrence'})")

    merge_persons(PersonMergeRequest(keep_id="k", dup_id="d"), _=ROLE)

    entries = merge_log(limit=200, _=ROLE)["entries"]
    hit = next((e for e in entries if e["keep_id"] == "k" and e["dup_name"] == "Page Lawrence"), None)
    assert hit is not None
    assert hit["keep_name"] == "Larry Page"
    assert hit["count"] == 1


def test_each_log_shows_its_own_merges_newest_first(it_db):
    from app.routers import entities, persons
    for kind, keep, day in (("entity", "e1", "2026-01-01"), ("person", "p1", "2026-02-01"), ("entity", "e2", "2026-03-01")):
        it_db.run_command("CREATE (:MergeLog {id: $id, kind: $kind, keep_id: $id, keep_name: 'Kept', dup_id: 'gone', "
                          "dup_name: 'Gone', at: $day, count: 1})", {"id": keep, "kind": kind, "day": f"{day}T10:00:00+00:00"})
    log = entities.merge_log(limit=200, _=ROLE)
    assert (log["count"], [(e["keep_id"], e["keep_name"], e["dup_name"]) for e in log["entries"]]) == (
        2, [("e2", "Kept", "Gone"), ("e1", "Kept", "Gone")])
    assert [e["keep_id"] for e in persons.merge_log(limit=200, _=ROLE)["entries"]] == ["p1"]
