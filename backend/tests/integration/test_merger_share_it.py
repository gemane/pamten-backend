"""The estimate across a share merger on the edges of a real ArcadeDB
(`app/scraper/merger_share.py`, findings item 309). MasterBrand after
American Woodmark: BlackRock's statement is from before the closing, Coliseum
filed after it, Vanguard has no statement on the target. Only EDGAR is given —
the issuer's share counts, the target's index of filers and its statements."""
import pytest

from app.db.arcadedb import run_sql
from app.scraper.sec_shares import SharesOutstanding

pytestmark = pytest.mark.integration

MBC = "lei:549300E0Y4BR5Z9RDZ64"
MERGER = "2026-05-28|share_merger|0000794619|AMERICAN WOODMARK CORP|https://www.sec.gov/8k-index.htm"
BLACKROCK, COLISEUM, VANGUARD = "sec:0002012383", "sec:0001409751", "sec:0002100119"
OLD, NEW = 127_984_590.0, 203_490_490.0


class _Counts:
    def __init__(self, cik):
        pass

    def at(self, day):
        return SharesOutstanding(OLD, "2026-05-04", {})

    def first_from(self, day):
        return SharesOutstanding(NEW, "2026-08-03", {})


def _holding(it_db, holder, name, now, statement, label="Entity", extra=""):
    key = "full_name" if label == "Person" else "name"
    it_db.run_command(f"MERGE (:{label} {{id: '{holder}', {key}: '{name}'}})")
    it_db.run_command(
        f"MATCH (o {{id: '{holder}'}}), (e:Entity {{id: '{MBC}'}}) CREATE (o)-[:OWNS {{source_id: 'sec-edgar', "
        f"filing_type: '13G/A', stake_percent: {now}, shares_outstanding: {NEW}, denominator_date: '2026-11-04', "
        f"event_date: '{statement}', source_date: '{statement}'{extra}}}]->(e)")


@pytest.fixture
def graph(it_db, monkeypatch):
    it_db.run_command("CREATE (:Source {id: 'sec-edgar', name: 'SEC EDGAR'})")
    it_db.run_command(f"CREATE (:Entity {{id: '{MBC}', name: 'MasterBrand, Inc.', type: 'company', sec_cik: '0001941365'}})")
    run_sql("UPDATE Entity SET sec_deals = :v WHERE id = :id", {"v": [MERGER], "id": MBC})
    _holding(it_db, BLACKROCK, "BlackRock, Inc.", 9.5105, "2025-03-31")
    _holding(it_db, COLISEUM, "Coliseum Capital Management, LLC", 6.485, "2026-06-30")
    _holding(it_db, VANGUARD, "Vanguard Capital Management LLC", 3.2944, "2026-03-31")
    asked = {"index": [], "statements": []}

    def entries(cik):
        asked["index"].append(cik)
        return {"0002012383": [{"file_date": "2025-10-17", "accession": "a-1", "index_url": "https://www.sec.gov/amwd-index.htm"}]}

    def statement(name, cik, found, holder, day):
        asked["statements"].append((holder, day))
        return {"percent": 15.0, "day": "2025-09-30", "url": found[0]["index_url"]}
    monkeypatch.setattr("app.scraper.sec_shares.SharesOverTime", _Counts)
    monkeypatch.setattr("app.scraper.sec_client.statements_by_filer", entries)
    monkeypatch.setattr("app.scraper.merger_share._target_statement", statement)
    return asked


def _stored(it_db):
    return {r["o"]: (r["p"], r["m"], r["tp"], r["tn"], r["d"], r["u"]) for r in it_db.run_command(
        f"MATCH (o)-[r:OWNS]->(e:Entity {{id: '{MBC}'}}) RETURN o.id AS o, r.stake_percent AS p, r.merger_percent AS m, "
        "r.merger_target_percent AS tp, r.merger_target_name AS tn, r.merger_day AS d, r.merger_source_url AS u")}


def test_the_holder_of_both_companies_gets_the_estimate_and_the_others_none(it_db, graph):
    from app.scraper import merger_share
    res = merger_share.mark_all()
    assert {k: res[k] for k in ("issuers", "set", "cleared", "kept", "failed")} == \
        {"issuers": 1, "set": 1, "cleared": 0, "kept": 0, "failed": 0}
    stored = _stored(it_db)
    assert stored[BLACKROCK] == (9.5105, 15.08, 15.0, "AMERICAN WOODMARK CORP", "2026-05-28", "https://www.sec.gov/amwd-index.htm")
    assert stored[COLISEUM] == (6.485, None, None, None, None, None)           # filed after the merger
    assert stored[VANGUARD] == (3.2944, None, None, None, None, None)          # no statement on the target
    # the target's index once, a statement read for the one holder that filed there
    assert graph == {"index": ["0000794619"], "statements": [("0002012383", "2026-05-28")]}
    assert res["lines"] == ["MasterBrand, Inc. ← BlackRock, Inc.: 9.5105 % recalculated, about 15.08 % with its 15.0 % of "
                            "AMERICAN WOODMARK CORP (merger of 2026-05-28)"]


def test_a_second_run_keeps_it_and_a_dry_run_writes_nothing(it_db, graph):
    from app.scraper import merger_share
    assert merger_share.mark_all(dry_run=True)["set"] == 1 and _stored(it_db)[BLACKROCK][1] is None
    merger_share.mark_all()
    again = merger_share.mark_all()
    assert (again["set"], again["kept"], again["cleared"]) == (0, 1, 0)


def test_a_person_holder_is_found_by_the_number_in_its_id(it_db, graph):
    from app.scraper import merger_share
    it_db.run_command(f"MATCH (o {{id: '{BLACKROCK}'}})-[r:OWNS]->() DELETE r")
    it_db.run_command(f"MATCH (o {{id: '{BLACKROCK}'}}) DELETE o")
    _holding(it_db, BLACKROCK, "A Person", 9.5105, "2025-03-31", label="Person")
    assert merger_share.mark_all()["set"] == 1 and _stored(it_db)[BLACKROCK][1] == 15.08


def test_a_holder_node_keyed_by_its_lei_is_found_by_its_filer_number(it_db, graph):
    from app.scraper import merger_share
    it_db.run_command(f"MATCH (o {{id: '{BLACKROCK}'}})-[r:OWNS]->() DELETE r")
    it_db.run_command("CREATE (:Entity {id: 'lei:BLK', name: 'BlackRock, Inc.', sec_cik: '0002012383'})")
    _holding(it_db, "lei:BLK", "BlackRock, Inc.", 9.5105, "2025-03-31")
    assert merger_share.mark_all()["set"] == 1 and _stored(it_db)["lei:BLK"][1] == 15.08


def test_an_estimate_is_cleared_when_the_holding_turns_stale_or_the_list_is_gone(it_db, graph):
    from app.scraper import merger_share
    merger_share.mark_all()
    it_db.run_command(f"MATCH (o {{id: '{BLACKROCK}'}})-[r:OWNS]->() SET r.stale = true")
    res = merger_share.mark_all()
    assert (res["set"], res["cleared"]) == (0, 1) and _stored(it_db)[BLACKROCK][1:] == (None,) * 5
    assert res["lines"] == ["MasterBrand, Inc.: 1 estimate(s) cleared"]
    # … and an issuer found through its estimate alone, the list gone
    it_db.run_command(f"MATCH (o {{id: '{BLACKROCK}'}})-[r:OWNS]->() SET r.stale = null")
    merger_share.mark_all()
    run_sql("UPDATE Entity SET sec_deals = null WHERE id = :id", {"id": MBC})
    assert merger_share.mark_all()["cleared"] == 1 and _stored(it_db)[BLACKROCK][1] is None


def test_an_issuer_with_several_classes_gets_none(it_db, graph):
    from app.scraper import merger_share
    run_sql("UPDATE Entity SET share_classes = 2 WHERE id = :id", {"id": MBC})
    assert merger_share.mark_all()["set"] == 0 and graph["index"] == []


def test_a_lost_request_keeps_what_the_issuer_had(it_db, graph, monkeypatch):
    from app.scraper import merger_share
    merger_share.mark_all()
    monkeypatch.setattr("app.scraper.sec_client.statements_by_filer", lambda cik: None)
    res = merger_share.mark_all()
    assert res["failed"] == 1 and _stored(it_db)[BLACKROCK][1] == 15.08


def test_the_profile_shows_and_adds_the_estimate(it_db, graph):
    from app.routers.search import get_full_profile
    from app.scraper import merger_share
    merger_share.mark_all()
    body = get_full_profile(MBC)
    by_id = {o["owner"]["id"]: o["relationship"] for o in body["owners"]}
    own = by_id[BLACKROCK]["views"]["ownership"]
    assert (own["pct"], own["basis"]) == (15.08, "merger") and by_id[BLACKROCK]["stake_percent"] == 9.5105
    assert own["merger"] == {"recalculated": 9.5105, "target_pct": 15.0, "target_name": "AMERICAN WOODMARK CORP",
                             "day": "2026-05-28", "source_url": "https://www.sec.gov/amwd-index.htm"}
    summary = body["ownership"]["views"]["ownership"]
    assert summary["merger_owners"] == 1 and summary["disclosed_pct"] == pytest.approx(15.08 + 6.485 + 3.2944)
