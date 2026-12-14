"""Which statements the manual pass reads, against a real ArcadeDB
(`statement_explanations.statements_in_graph`; findings item 253): the open
13D/G holdings read from a structured schedule, one per statement."""
import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
ISSUER = "lei:549300OGU88P3AW3TO93"
BASE = "https://www.sec.gov/Archives/edgar/data/895419"


def _edge(it_db, owner, url, filing_type="13G/A", read_from="field", until=None, source=SID):
    it_db.run_command(f"CREATE (:Entity {{id: '{owner}', name: '{owner}', type: 'company'}})")
    it_db.run_command(
        f"MATCH (o:Entity {{id: '{owner}'}}), (e:Entity {{id: '{ISSUER}'}}) CREATE (o)-[:OWNS {{stake_percent: 9.9, "
        f"source_id: '{source}', filing_type: '{filing_type}', read_from: '{read_from}', source_url: '{url}', "
        f"source_date: '2026-05-11'{', until: ' + repr(until) if until else ''}, stale: false, shortcut: false}}]->(e)")


def test_the_open_structured_statements_once_each(it_db):
    from app.scraper import statement_explanations as se
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{ISSUER}', name: 'Wolfspeed, Inc.', type: 'company'}})")
    renesas = f"{BASE}/000070336126000012/0000703361-26-000012-index.htm"
    _edge(it_db, "sec:0000703361", renesas)
    _edge(it_db, "sec:0000703362", renesas)                                               # a co-filer of the same statement
    _edge(it_db, "sec:0001559706", f"{BASE}/000155970626000003/0001559706-26-000003-index.htm", filing_type="13D")
    _edge(it_db, "sec:1", f"{BASE}/000000000126000001/0000000001-26-000001-index.htm", until="2026-06-30")        # closed
    _edge(it_db, "sec:2", f"{BASE}/000000000226000001/0000000002-26-000001-index.htm", read_from="layout")       # a text cover
    _edge(it_db, "sec:3", f"{BASE}/000000000326000001/0000000003-26-000001-index.htm", filing_type="DEF 14A", read_from="table")
    _edge(it_db, "sec:4", f"{BASE}/000000000426000001/0000000004-26-000001-index.htm", filing_type="Form 4")
    _edge(it_db, "sec:5", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany")                         # no accession in it
    assert se.statements_in_graph() == [
        {"issuer": "Wolfspeed, Inc.", "issuer_cik": "895419", "accession": "0000703361-26-000012"},
        {"issuer": "Wolfspeed, Inc.", "issuer_cik": "895419", "accession": "0001559706-26-000003"}]
    assert se.statements_in_graph("wolf") and se.statements_in_graph("Strive") == []
