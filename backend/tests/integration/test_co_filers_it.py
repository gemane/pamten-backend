"""The co-filers of a joint 13G on the holding (findings item 241), against a
real ArcadeDB: each writer of a 13D/G holding keeps them, a later statement
replaces or clears them, the claim records them, and the endpoints that feed
the panel serve them as a list. EDGAR is mocked; only the graph is real.
"""
import json

import pytest

from tests.integration.test_sec_holdings_it import HOLDINGS, _edges, _filing, _run, _write_issuer_side

pytestmark = pytest.mark.integration

FAMILY = [{"name": "First Trust Advisors L.P.", "type": "IA"},
          {"name": "The Charger Corporation", "type": "HC"}]
PARTS = [{"name": "Warren E. Buffett", "type": "IN"},
         {"name": "National Indemnity Company", "type": "IC", "shares": 107497736, "percent": 31.9}]
HOLOGIC = HOLDINGS[0]


def _kept(it_db, stake=7.49) -> list | None:
    """The co-filers on the edge with this stake, decoded — None when the edge has none."""
    [edge] = [e for e in _edges(it_db) if e.get("stake_percent") == stake]
    return json.loads(edge["co_filers"]) if edge.get("co_filers") else None


def test_the_holdings_run_keeps_them_on_the_holding(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=FAMILY)])
    assert _kept(it_db) == FAMILY


def test_a_statement_filed_alone_keeps_none(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=[])])
    assert _kept(it_db) is None
    _run(it_db, holdings=[HOLOGIC])                       # a caller that says nothing
    assert _kept(it_db) is None


def test_a_newer_statement_replaces_them(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=FAMILY)])
    _run(it_db, holdings=[dict(HOLOGIC, file_date="2026-09-30", source_url="https://sec.gov/x/1b", co_filers=PARTS)])
    assert _kept(it_db) == PARTS and len(_edges(it_db)) == 1


def test_a_newer_statement_filed_alone_clears_them(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=FAMILY)])
    _run(it_db, holdings=[dict(HOLOGIC, file_date="2026-09-30", source_url="https://sec.gov/x/1b")])
    assert _kept(it_db) is None and len(_edges(it_db)) == 1


def test_the_issuers_own_scrape_keeps_them(it_db):
    _write_issuer_side(it_db, [_filing(co_filers=PARTS)])
    assert _kept(it_db, 7.48) == PARTS


def test_a_scraped_companys_own_holding_keeps_them(it_db):
    holding = {"subject_cik": "0000789019", "subject_name": "Microsoft Corp", "stake_percent": 6.25,
               "file_date": "2026-04-20", "form_type": "SCHEDULE 13G/A", "filing_type": "13G/A", "until": None,
               "source_url": "https://sec.gov/x/4", "co_filers": FAMILY}
    _write_issuer_side(it_db, [], holdings=[holding])
    assert _kept(it_db, 6.25) == FAMILY


def test_both_sides_of_one_statement_leave_one_holding_with_them(it_db):
    # Vanguard's statement on Apple, read by Apple's scrape and then by Vanguard's
    _write_issuer_side(it_db, [_filing(co_filers=FAMILY)])
    _run(it_db, cik="0000102909", name="The Vanguard Group",
         holdings=[{"subject_cik": "0000320193", "subject_name": "Apple Inc", "stake_percent": 7.48,
                    "file_date": "2025-02-10", "form_type": "SCHEDULE 13G/A", "until": None,
                    "source_url": "https://sec.gov/x/1", "co_filers": FAMILY}])
    assert _kept(it_db, 7.48) == FAMILY and len(_edges(it_db)) == 1


def test_the_claim_records_them(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=FAMILY)])
    [claim] = [c for c in it_db.run_sql("SELECT FROM Claim") if c.get("stake_percent") == 7.49]
    assert json.loads(claim["co_filers"]) == FAMILY


def test_the_profiles_serve_a_list(it_db):
    from app.routers.relationships import subsidiary_tree_of
    from app.routers.search import get_full_profile
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=PARTS), dict(HOLDINGS[1], until=None)])
    [filer] = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0002100119'")
    [hologic] = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0000859737'")
    held = {s["entity"]["name"]: s["relationship"] for s in get_full_profile(filer["id"])["subsidiaries"]}
    assert held["Hologic Inc"]["co_filers"] == PARTS             # the holder's page
    assert "co_filers" not in held["EOG Resources Inc"]          # filed alone: no key
    [owner] = get_full_profile(hologic["id"])["owners"]          # the issuer's page
    assert owner["relationship"]["co_filers"] == PARTS
    edges = {e["to_id"]: e["relationship"] for e in subsidiary_tree_of(filer["id"])["edges"]}
    assert edges[hologic["id"]]["co_filers"] == PARTS


def test_a_persons_page_serves_a_list(it_db):
    from app.routers.search import get_person_profile
    _write_issuer_side(it_db, [_filing(investor_name="Abigail P. Johnson", investor_cik="0001238565",
                                       is_individual=True, co_filers=FAMILY)])
    [person] = it_db.run_sql("SELECT id FROM Person")
    [holding] = get_person_profile(person["id"])["holdings"]
    assert holding["relationship"]["co_filers"] == FAMILY


def test_they_go_with_the_answer_onto_another_sources_edge(it_db):
    # Wikidata drew the pair first: SEC takes over that edge (owns_merge.ANSWER_FIELDS)
    for eid, name, cik in (("e:vcm", "VANGUARD CAPITAL MANAGEMENT LLC", "0002100119"),
                           ("e:hologic", "HOLOGIC INC", "0000859737")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', sec_cik: '{cik}'}})")
    it_db.run_command("MATCH (a:Entity {id: 'e:vcm'}), (b:Entity {id: 'e:hologic'}) "
                      "CREATE (a)-[:OWNS {source_id: 'wikidata', credibility_score: 60, ownership_type: 'unknown', "
                      "until: null}]->(b)")
    _run(it_db, holdings=[dict(HOLOGIC, co_filers=FAMILY)])
    [edge] = _edges(it_db)
    assert edge["stake_percent"] == 7.49 and json.loads(edge["co_filers"]) == FAMILY
