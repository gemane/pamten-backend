"""The same shares in several holders' own statements, against a real ArcadeDB
(`statement_overlaps.holders_in_graph`, `mark_in_graph`; findings item 170).
América Móvil's Series B: the CEO's Form 3 counts the Control Trust's and
Control Empresarial's shares again — 103.3 % in all. The answer comes from
the bucket (a model was asked earlier, `manage.py statement-overlaps`);
nobody is asked here and no filing is read."""
import json

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
ISSUER = "lei:5493000FNR3UCEAONM59"
BASE = "https://www.sec.gov/Archives/edgar/data/1129137"
U_HAJJ = f"{BASE}/000114036126010293/0001140361-26-010293-index.htm"
U_TRUST = f"{BASE}/000114036126009667/0001140361-26-009667-index.htm"
U_CE = f"{BASE}/000114036126009668/0001140361-26-009668-index.htm"
HAJJ, TRUST, CE, CARLOS = "sec:0002122013", "uuid-trust", "uuid-ce", "sec:0002117932"
NAMES = {HAJJ: "Aboumrad Daniel Antonio Hajj", TRUST: "Control Trust", CE: "Control Empresarial", CARLOS: "Domit Carlos Slim"}
EDGES = {HAJJ: (49.4903, 29824857979, U_HAJJ), TRUST: (29.4413, 17742515522, U_TRUST), CE: (18.1424, 10933355873, U_CE),
         CARLOS: (5.75, 3465000000, f"{BASE}/000114036126009666/0001140361-26-009666-index.htm")}
Q_TRUST = "17,742,515,522 Series B Shares held by Banco Inbursa, S.A., Institucion de Banca Multiple"
Q_CE = "10,933,355,873 Series B Shares held by Control Empresarial de Capitales S.A. de C.V."
NOTE = f"footnote F1: Consists of (i) 890,913,546 Series B Shares held directly by the spouse; (ii) {Q_TRUST}; (iii) {Q_CE};"


@pytest.fixture
def bucket(monkeypatch):
    from app.scraper import statement_overlaps as so
    store: dict[str, bytes] = {}
    monkeypatch.setattr(so.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(so.objectstore, "get", lambda key: store.get(key))
    monkeypatch.setattr(so.objectstore, "put", lambda key, data, content_type="": store.__setitem__(key, data) or True)
    return store


def _seed(it_db, extra=""):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{ISSUER}', name: 'AMERICA MOVIL SAB DE CV/', type: 'company'}})")
    for oid, name in NAMES.items():
        if oid.startswith("sec:"):
            it_db.run_command(f"CREATE (:Person {{id: '{oid}', full_name: '{name}'}})")
        else:
            it_db.run_command(f"CREATE (:Entity {{id: '{oid}', name: '{name}', type: 'company'}})")
        pct, shares, url = EDGES[oid]
        it_db.run_command(
            f"MATCH (o {{id: '{oid}'}}), (e:Entity {{id: '{ISSUER}'}}) CREATE (o)-[:OWNS {{stake_percent: {pct}, shares: {shares}, "
            f"share_class: 'Series B Shares', source_id: '{SID}', filing_type: 'Form 4', source_url: '{url}', "
            f"source_date: '2026-03-18', stale: false, shortcut: false}}]->(e)")


def _case(bucket, relations=None, model="claude-fable-5-2"):
    """Find the case in the graph as the manual pass does, and store it answered."""
    from app.scraper import statement_overlaps as so
    cases, lost = so.find_cases(so.holders_in_graph(), text_of=lambda url: NOTE if url == U_HAJJ else "")
    assert lost == []
    [case] = cases
    record = so.record_of(case)
    good, bad = so.check({"relations": relations if relations is not None else [
        {"inner": NAMES[TRUST], "outer": NAMES[HAJJ], "extent": "full", "basis": "stated", "quote": Q_TRUST},
        {"inner": NAMES[CE], "outer": NAMES[HAJJ], "extent": "full", "basis": "inferred", "quote": Q_CE}]}, record)
    assert bad == [], bad
    record["answers"] = [{"model": model, "prompt": so.PROMPT_VERSION, "asked_at": "2026-11-29T18:00:00+00:00", "relations": good}]
    assert so.save(record)
    return record


def _marks(it_db):
    return {r["a"]: r for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{ISSUER}'}}) RETURN a.id AS a, r.counted_in AS inside, "
        "r.counted_in_extent AS extent, r.counted_in_basis AS basis, r.counted_in_quote AS quote, "
        "r.counted_in_model AS model, r.counted_in_source_url AS url, r.counted_in_read_from AS read_from")}


def _summary():
    from app.db.arcadedb import run_query
    from app.ownership_summary import _ownership_summary
    rows = run_query(f"MATCH (o)-[r:OWNS]->(e:Entity {{id: '{ISSUER}'}}) WHERE r.until IS NULL RETURN o.id AS id, r") or []
    return _ownership_summary([{"owner": {"id": x["id"]}, "relationship": dict(x["r"])} for x in rows])


def test_the_holders_of_a_case_are_the_open_stated_statement_holdings(it_db):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    for oid, props in (("x:13f", "filing_type: '13F', stake_percent: 4.0"), ("x:table", "filing_type: 'DEF 14A', stake_percent: 7.0"),
                       ("x:stale", "filing_type: '13G', stake_percent: 6.0, stale: true"),
                       ("x:listed", "filing_type: '13G', stake_percent: 4.9, own_list_shares: 400, own_list_why: 'final_report'"),
                       ("x:newer", "filing_type: '13G', stake_percent: 4.9, own_list_shares: 400"),           # its statement is in force
                       ("x:short", "filing_type: '13G', stake_percent: 6.0, shortcut: true"),
                       ("x:ended", "filing_type: '13D', stake_percent: 6.0, until: '2026-01-01'"),
                       ("x:nopct", "filing_type: 'Form 4', shares: 500"), ("x:13g", "filing_type: '13G/A', stake_percent: 5.5")):
        it_db.run_command(f"CREATE (:Entity {{id: '{oid}', name: 'Holder {oid}', type: 'company'}})")
        it_db.run_command(f"MATCH (o {{id: '{oid}'}}), (e:Entity {{id: '{ISSUER}'}}) CREATE (o)-[:OWNS {{{props}, "
                          f"source_id: '{SID}', source_url: '{BASE}/000114036126000001/0001140361-26-000001-index.htm'}}]->(e)")
    rows = so.holders_in_graph()[ISSUER]
    assert {h["id"] for h in rows} == {HAJJ, TRUST, CE, CARLOS, "x:13g", "x:newer"}
    hajj = next(h for h in rows if h["id"] == HAJJ)
    assert hajj == {"issuer": ISSUER, "issuer_name": "AMERICA MOVIL SAB DE CV/", "id": HAJJ, "name": NAMES[HAJJ], "pct": 49.4903,
                    "shares": 29824857979, "share_class": "Series B Shares", "form": "Form 4", "url": U_HAJJ, "filed": "2026-03-18"}


def test_the_stored_answer_is_marked_and_the_total_leaves_the_inner_holders_out(it_db, bucket):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    assert _summary()["exceeds_100"] is True and _summary()["exceeds_pct"] == 102.824
    _case(bucket)
    res = so.mark_in_graph()
    assert (res["cases"], res["marked"], res["set"], res["cleared"]) == (1, 2, 2, 0)
    m = _marks(it_db)
    assert m[TRUST] == {"a": TRUST, "inside": HAJJ, "extent": "full", "basis": "stated", "quote": Q_TRUST,
                        "model": "claude-fable-5-2", "url": U_HAJJ, "read_from": "statement"}
    assert (m[CE]["inside"], m[CE]["basis"]) == (HAJJ, "inferred")
    assert m[HAJJ]["inside"] is None and m[CARLOS]["inside"] is None
    s = _summary()
    assert s["exceeds_100"] is False and s["disclosed_pct"] == 55.2403        # Hajj's 49.4903 + Carlos Slim's 5.75
    # a second pass writes nothing
    again = so.mark_in_graph()
    assert (again["marked"], again["set"], again["cleared"]) == (2, 0, 0)


def test_a_dry_run_says_it_and_writes_nothing(it_db, bucket):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    _case(bucket)
    res = so.mark_in_graph(dry_run=True)
    assert res["set"] == 2 and any(line.startswith(f"marked: {TRUST} is counted in {HAJJ}") for line in res["lines"])
    assert all(m["inside"] is None for m in _marks(it_db).values())


def test_a_holder_that_filed_again_loses_its_mark(it_db, bucket):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    _case(bucket)
    so.mark_in_graph()
    newer = U_TRUST.replace("009667", "077777")
    it_db.run_command(f"MATCH (o {{id: '{TRUST}'}})-[r:OWNS]->(e:Entity {{id: '{ISSUER}'}}) SET r.source_url = '{newer}'")
    res = so.mark_in_graph()
    assert (res["marked"], res["cleared"]) == (1, 1)
    m = _marks(it_db)
    assert m[TRUST]["inside"] is None and m[TRUST]["read_from"] is None and m[TRUST]["quote"] is None
    assert m[CE]["inside"] == HAJJ


def test_the_outer_holders_new_statement_takes_every_mark_off(it_db, bucket):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    _case(bucket)
    so.mark_in_graph()
    it_db.run_command(f"MATCH (o {{id: '{HAJJ}'}})-[r:OWNS]->(e:Entity {{id: '{ISSUER}'}}) "
                      f"SET r.source_url = '{U_HAJJ.replace('010293', '088888')}'")
    assert so.mark_in_graph()["cleared"] == 2
    assert all(m["inside"] is None for m in _marks(it_db).values())
    assert _summary()["exceeds_100"] is True


def test_an_answer_below_the_minimum_model_marks_nothing(it_db, bucket):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    _case(bucket, model="claude-sonnet-5-5")
    assert so.mark_in_graph()["marked"] == 0


def test_without_the_bucket_no_mark_is_touched(it_db, bucket, monkeypatch):
    from app.scraper import statement_overlaps as so
    _seed(it_db)
    _case(bucket)
    so.mark_in_graph()
    monkeypatch.setattr(so.objectstore, "enabled", lambda: False)
    res = so.mark_in_graph()
    assert (res["marked"], res["cleared"]) == (0, 0) and "no mark was touched" in res["lines"][0]
    assert _marks(it_db)[TRUST]["inside"] == HAJJ
    # … nor when one case of the index cannot be read
    monkeypatch.setattr(so.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(so.objectstore, "get", lambda key: bucket.get(key) if key == so.INDEX else None)
    assert so.mark_in_graph()["cleared"] == 0 and _marks(it_db)[TRUST]["inside"] == HAJJ


def test_the_tables_mark_stays_and_the_table_pass_leaves_this_readers_mark(it_db, bucket):
    """Two readers, one set of fields: each sets and clears only its own."""
    from app.scraper import statement_overlaps as so
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    _case(bucket)
    # the issuer's own table already says where the Control Trust's shares are counted
    it_db.run_command(f"MATCH (o {{id: '{TRUST}'}})-[r:OWNS]->(e:Entity {{id: '{ISSUER}'}}) SET r.counted_in = '{CARLOS}', "
                      "r.counted_in_extent = 'full', r.counted_in_basis = 'stated', r.counted_in_read_from = 'table', "
                      "r.counted_in_source_url = 'https://www.sec.gov/Archives/edgar/data/1129137/000114036126000009/old.htm'")
    res = so.mark_in_graph()
    assert (res["marked"], res["set"]) == (1, 1)
    m = _marks(it_db)
    assert (m[TRUST]["inside"], m[TRUST]["read_from"]) == (CARLOS, "table") and m[CE]["inside"] == HAJJ
    # a table pass for a newer filing nobody asked about takes off the table's mark, not the statement's
    filing = {"form": "DEF 14A", "date": "2026-04-20", "url": f"{BASE}/000114036126055555/proxy.htm"}
    assert mark_counted_in(ISSUER, filing, {}) == 0
    m = _marks(it_db)
    assert m[TRUST]["inside"] is None and (m[CE]["inside"], m[CE]["read_from"]) == (HAJJ, "statement")
    # and now the statement's relation about the Control Trust is put in force
    assert so.mark_in_graph()["set"] == 1 and _marks(it_db)[TRUST]["inside"] == HAJJ


def test_the_table_reader_says_what_it_read_from(it_db, bucket):
    from app.scraper import proxy_footnotes as pf
    from app.scraper.table_pass import mark_counted_in
    _seed(it_db)
    url = f"{BASE}/000114036126055555/proxy.htm"
    q = "Shares held by the Control Trust are included in the shares reported for Mr. Slim in this table."
    bucket[pf.key_for(url)] = json.dumps({
        "v": pf.RECORD_VERSION, "url": url, "tables": "", "notes": q,
        "rows": [{"name": n, "names": [n], "stake_pct": p, "share_class": "Series B"} for n, p in (("Slim", 60.0), ("Trust", 55.0))],
        "answers": [{"model": "claude-fable-5-2", "prompt": pf.PROMPT_VERSION, "share_class": "Series B",
                     "asked_at": "2026-11-29T10:00:00+00:00",
                     "relations": [{"inner": "Trust", "outer": "Slim", "extent": "full", "basis": "stated", "quote": q}]}]}).encode()
    assert mark_counted_in(ISSUER, {"form": "DEF 14A", "date": "2026-04-20", "url": url}, {"Slim": CARLOS, "Trust": TRUST}) == 1
    assert _marks(it_db)[TRUST]["read_from"] == "table"
