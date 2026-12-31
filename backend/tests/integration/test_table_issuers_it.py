"""Which companies the whole-graph table pass asks for their ownership table (findings item 483), against a real
ArcadeDB. Comcast stood with one shareholder, Microsoft until 2008: the pass asked the companies with an open holding
alone, and its own proxy, which names today's holders, was never read."""
import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
#: company -> its holdings: (form, until, why it ended)
COMPANIES = {
    "held": [("13G", None, None)],
    "left": [("13G/A", "2008-12-31", None)],
    "left-table": [("DEF 14A", "2026-03-11", "not_in_issuer_table")],
    "gone": [("13G/A", "2022-10-28", "class_ended"), ("13D", "2022-10-27", None)],
    "gone-and-held": [("13G/A", "2022-10-28", "class_ended"), ("13G", None, None)],
    "insiders": [("Form 4", None, None)],
    "listed": [("13F", None, None)],
}


@pytest.fixture
def companies(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for n, (eid, holdings) in enumerate(COMPANIES.items(), 1):
        it_db.run_command("CREATE (:Entity {id: $i, name: $n, type: 'company', sec_cik: $c})", {"i": eid, "n": f"Example {n} Inc", "c": f"{n:010d}"})
        _holdings(it_db, eid, holdings)
    it_db.run_command("CREATE (:Entity {id: 'foreign', name: 'Example Ltd', type: 'company'})")       # no CIK, no filings
    _holdings(it_db, "foreign", [("13G", None, None)])
    return it_db


def _holdings(it_db, eid, holdings, source=SID):
    for k, (form, until, why) in enumerate(holdings):
        it_db.run_command("CREATE (:Entity {id: $h, name: $h, type: 'company'})", {"h": f"{eid}-holder-{k}"})
        it_db.run_command("MATCH (h:Entity {id: $h}), (e:Entity {id: $e}) CREATE (h)-[:OWNS {source_id: $s, filing_type: $f, until: $u, "
                          "until_reason: $w}]->(e)", {"h": f"{eid}-holder-{k}", "e": eid, "s": source, "f": form, "u": until, "w": why})


def test_a_company_whose_holder_has_left_is_asked_one_that_is_gone_is_not(companies):
    from app.scraper.table_pass import _table_issuers
    assert [i for i, _, _ in _table_issuers()] == ["gone-and-held", "held", "left", "left-table"]
    assert _table_issuers(1) == [("gone-and-held", "0000000005", "Example 5 Inc")]


def test_only_what_the_sec_says_counts(companies):
    from app.scraper.table_pass import _table_issuers
    companies.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'left'}) SET r.source_id = 'wikidata'")
    assert "left" not in [i for i, _, _ in _table_issuers()]
