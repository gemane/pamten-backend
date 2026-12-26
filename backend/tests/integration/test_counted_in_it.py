"""The footnote relations on the holders' edges, against a real ArcadeDB
(`table_pass.mark_counted_in`, `ownership_summary._looked_through`). Warner
Music's Class B: Len Blavatnik 99.8 %, AI Entertainment Holdings 99.3 % and
Entertainment Holdings II 33.3 % — two companies he controls, whose shares the
proxy's footnotes count in the row above. The answers come from the bucket (a
model was asked earlier, `manage.py proxy-footnotes`); nobody is asked here."""
import json
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
ISSUER = "sec:0001319161"
LEN, AIEH, EH = "sec:len", "sec:aieh", "sec:eh"
FILING = {"form": "DEF 14A", "date": "2026-01-20",
          "url": "https://www.sec.gov/Archives/edgar/data/1319161/000119312526012345/d1def14a.htm"}
NEXT = {"form": "DEF 14A", "date": "2027-01-19",
        "url": "https://www.sec.gov/Archives/edgar/data/1319161/000119312527000001/d2def14a.htm"}
Q1 = "Shares of Class B Common Stock directly owned by EH are included in the number of shares beneficially owned by AIEH."
Q2 = "Represents shares held by entities over which Len Blavatnik either exercises or may be deemed to exercise control."
ROWS = [("Len Blavatnik", 99.8), ("AI Entertainment Holdings LLC", 99.3), ("Entertainment Holdings II LLC", 33.3)]


def _rel(inner, outer, quote, basis="stated", extent="full"):
    return {"inner": inner, "outer": outer, "extent": extent, "basis": basis, "quote": quote}


RELATIONS = [_rel(ROWS[2][0], ROWS[1][0], Q1), _rel(ROWS[1][0], ROWS[0][0], Q2, basis="inferred")]


@pytest.fixture
def bucket(monkeypatch):
    from app.scraper import proxy_footnotes as pf
    store: dict[str, bytes] = {}
    monkeypatch.setattr(pf.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(pf.objectstore, "get", lambda key: store.get(key))
    monkeypatch.setattr(pf.objectstore, "put", lambda key, data, content_type="": store.__setitem__(key, data) or True)
    return store


def _answer(bucket, relations, url=FILING["url"], model="claude-fable-5-2"):
    from app.scraper import proxy_footnotes as pf
    bucket[pf.key_for(url)] = json.dumps({
        "v": pf.RECORD_VERSION, "url": url, "tables": "", "notes": f"{Q1} {Q2}",
        "rows": [{"name": n, "names": [n], "stake_pct": p, "share_class": "Class B"} for n, p in ROWS],
        "answers": [{"model": model, "prompt": pf.PROMPT_VERSION, "share_class": "Class B",
                     "asked_at": "2026-11-29T10:00:00+00:00", "relations": relations}]}).encode()


def _seed(it_db, owners=(LEN, AIEH, EH)):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{ISSUER}', name: 'Warner Music Group Corp.', type: 'company', sec_cik: '0001319161'}})")
    it_db.run_command(f"CREATE (:Person {{id: '{LEN}', full_name: 'Len Blavatnik'}})")
    for eid, name in ((AIEH, ROWS[1][0]), (EH, ROWS[2][0])):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    for oid, (_, pct) in zip((LEN, AIEH, EH), ROWS):
        if oid in owners:
            it_db.run_command(
                f"MATCH (o {{id: '{oid}'}}), (e:Entity {{id: '{ISSUER}'}}) CREATE (o)-[:OWNS {{stake_percent: {pct}, "
                f"share_class: 'Class B', source_id: '{SID}', filing_type: 'DEF 14A', source_url: '{FILING['url']}'}}]->(e)")


HOLDERS = {ROWS[0][0]: LEN, ROWS[1][0]: AIEH, ROWS[2][0]: EH}


def _marks(it_db):
    return {r["a"]: r for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{ISSUER}'}}) RETURN a.id AS a, r.counted_in AS inside, "
        "r.counted_in_extent AS extent, r.counted_in_basis AS basis, r.counted_in_quote AS quote, "
        "r.counted_in_via AS via, r.counted_in_model AS model, r.counted_in_source_url AS url, r.stake_percent AS pct")}


def _summary():
    from app.db.arcadedb import run_query
    from app.ownership_summary import _ownership_summary
    rows = run_query(f"MATCH (o)-[r:OWNS]->(e:Entity {{id: '{ISSUER}'}}) WHERE r.until IS NULL RETURN o.id AS id, r") or []
    return _ownership_summary([{"owner": {"id": x["id"]}, "relationship": dict(x["r"])} for x in rows])


def test_the_rows_inside_another_are_marked_and_left_out_of_the_total(it_db, bucket):
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    assert _summary()["exceeds_100"] is True                      # 232.4 % as filed
    _answer(bucket, RELATIONS)
    assert mark_counted_in(ISSUER, FILING, HOLDERS) == 2
    m = _marks(it_db)
    assert (m[EH]["inside"], m[EH]["extent"], m[EH]["basis"], m[EH]["quote"], m[EH]["via"]) == (AIEH, "full", "stated", Q1, None)
    assert (m[AIEH]["inside"], m[AIEH]["basis"], m[AIEH]["model"], m[AIEH]["url"]) == (LEN, "inferred", "claude-fable-5-2", FILING["url"])
    assert m[LEN]["inside"] is None
    assert [m[x]["pct"] for x in (LEN, AIEH, EH)] == [99.8, 99.3, 33.3]       # the stakes stay as filed
    s = _summary()
    assert (s["disclosed_pct"], s["exceeds_100"]) == (99.8, False)


def test_a_row_without_a_node_is_looked_through(it_db, bucket):
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db, owners=(LEN, EH))                                # no edge for AI Entertainment Holdings
    _answer(bucket, RELATIONS)
    assert mark_counted_in(ISSUER, FILING, {ROWS[0][0]: LEN, ROWS[2][0]: EH}) == 1
    m = _marks(it_db)[EH]
    assert (m["inside"], m["via"], m["basis"], m["quote"]) == (LEN, ROWS[1][0], "inferred", f"{Q1} … {Q2}")
    assert _summary()["disclosed_pct"] == 99.8


def test_marking_twice_changes_nothing_and_a_dropped_relation_takes_the_mark_off(it_db, bucket):
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    _answer(bucket, RELATIONS)
    mark_counted_in(ISSUER, FILING, HOLDERS)
    with patch("app.db.arcadedb.run_sql", wraps=__import__("app.db.arcadedb", fromlist=["run_sql"]).run_sql) as sql:
        assert mark_counted_in(ISSUER, FILING, HOLDERS) == 2
    assert not [c for c in sql.call_args_list if c.args[0].startswith("UPDATE")]
    _answer(bucket, RELATIONS[:1])                                 # a newer answer no longer says AIEH is in Len's row
    assert mark_counted_in(ISSUER, FILING, HOLDERS) == 1
    m = _marks(it_db)
    assert m[AIEH]["inside"] is None and m[AIEH]["quote"] is None and m[EH]["inside"] == AIEH


def test_a_newer_table_nobody_asked_about_takes_the_old_marks_off(it_db, bucket):
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    _answer(bucket, RELATIONS)
    mark_counted_in(ISSUER, FILING, HOLDERS)
    assert mark_counted_in(ISSUER, NEXT, HOLDERS) == 0             # no record of the new filing
    assert all(m["inside"] is None for m in _marks(it_db).values())


def test_a_bucket_that_does_not_answer_keeps_this_tables_marks(it_db, bucket, monkeypatch):
    from app.scraper import proxy_footnotes as pf
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    _answer(bucket, RELATIONS)
    mark_counted_in(ISSUER, FILING, HOLDERS)
    monkeypatch.setattr(pf.objectstore, "get", lambda key: None)
    assert mark_counted_in(ISSUER, FILING, HOLDERS) == 0
    assert _marks(it_db)[EH]["inside"] == AIEH
    monkeypatch.setattr(pf.objectstore, "enabled", lambda: False)   # … and so does a store that is off
    mark_counted_in(ISSUER, FILING, HOLDERS)
    assert _marks(it_db)[EH]["inside"] == AIEH


def test_an_answer_below_the_minimum_model_marks_nothing(it_db, bucket):
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    _answer(bucket, RELATIONS, model="claude-sonnet-5-5")
    assert mark_counted_in(ISSUER, FILING, HOLDERS) == 0
    assert _summary()["exceeds_100"] is True


def test_the_table_pass_marks_the_holders_it_wrote(it_db, bucket):
    """`read_table_and_close(write=True)`: the rows are written, then marked from the stored answer."""
    from app.scraper import sec_lookup
    from app.scraper.table_pass import read_table_and_close
    _seed(it_db, owners=())
    for eid, name in ((AIEH, "ai entertainment holdings"), (EH, "entertainment holdings ii")):
        it_db.run_command(f"MATCH (e:Entity {{id: '{eid}'}}) SET e.name_normalized = '{name}'")
    # a row goes to a person the graph ties to the issuer, not to a bearer of the name (item 276)
    it_db.run_command(f"MATCH (p:Person {{id: '{LEN}'}}), (e:Entity {{id: '{ISSUER}'}}) "
                      f"CREATE (p)-[:HAS_ROLE {{role: 'Director', source_id: '{SID}'}}]->(e)")
    _answer(bucket, RELATIONS)
    table = {"as_of": "2026-01-06", "rows": [{"name": n, "names": [n], "stake_pct": p, "share_class": "Class B",
                                             "voting_power_pct": None, "group": False} for n, p in ROWS]}
    subs = {"cik": "1319161", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}
    with patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_rows", return_value=[{"name": n, "percents": [p]} for n, p in ROWS]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]):
        res = read_table_and_close(ISSUER, "1319161", subs, write=True, source_id=SID)
    assert (res["written"]["written"], res["written"]["counted_in"]) == (3, 2)
    assert _summary()["disclosed_pct"] == 99.8
