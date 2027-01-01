"""The last ownership table of a company that is gone (findings item 444; the user, 2026-12-31), against a real
ArcadeDB. Twitter's last proxy is of 2022-04-12 and its shares ended on 2022-10-28. Judged by today that table was
too old to be read, and the page knew one former holder of the company."""
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
TWITTER, VANGUARD, BLACKROCK = "sec:0001418091", "sec:0000102909", "sec:0001364742"
FIX = Path(__file__).parents[1] / "scraper" / "fixtures" / "class_end"
PROXY = ("<html><p>as of April 8, 2022</p><table><tr><td>Name of Beneficial Owner</td><td>Shares</td><td>Percent</td></tr>"
         "<tr><td>The Vanguard Group</td><td>82,403,665</td><td>10.29%</td></tr>"
         "<tr><td>BlackRock, Inc.</td><td>52,040,783</td><td>6.5%</td></tr>"
         "<tr><td>Jordan Example</td><td>18,042,428</td><td>2.36%</td></tr></table></html>")
TABLE = ("DEF 14A", "2022-04-12", "0001193125-22-101111", "proxy.htm")
REPORT = ("10-Q", "2022-07-26", "0001418091-22-000147", "q.htm")
STRUCK = ("25-NSE", "2022-10-28", "0000876661-22-000888", "xslF25X02/primary_doc.xml")
GIVEN_UP = ("15-12B", "2022-11-07", "0001193125-22-279999", "d15.htm")


@pytest.fixture
def twitter(it_db):
    from app.scraper.sec_writer import _upsert_owns_sec
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name, key in ((TWITTER, "TWITTER, INC.", "twitter"), (VANGUARD, "VANGUARD GROUP INC", "vanguard group"),
                           (BLACKROCK, "BlackRock, Inc.", "blackrock")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', name_normalized: '{key}', "
                          f"sec_cik: '{eid[4:]}'}})")
    # the one holder the page knew, from its own scrape
    _upsert_owns_sec(BLACKROCK, TWITTER, SID, ownership_type="minority", file_date="2022-02-03", event_date="2021-12-31",
                     stake_percent=6.5, filing_type="13G/A", source_url="https://www.sec.gov/blk-index.htm")
    return it_db


def _load(rows, form25="sprint_25nse_2020.xml"):
    """The steps of a load that read Twitter, in their order: what each says of itself."""
    from app.scraper.maintenance import mark_not_restated
    from app.scraper.sec_writer import close_ended_classes
    from app.scraper.table_pass import close_absent_from_tables, write_table_statements
    pages = {"proxy.htm": PROXY, "primary_doc.xml": (FIX / form25).read_text(),
             "d15.htm": (FIX / "texaco_15_12b_2001.txt").read_text()}
    subs = {"cik": "1418091", "name": "TWITTER, INC.", "filings": {"recent": {
        "form": [r[0] for r in rows], "filingDate": [r[1] for r in rows],
        "accessionNumber": [r[2] for r in rows], "primaryDocument": [r[3] for r in rows]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.sec_client._get_text", side_effect=lambda url, *a, **k: pages[url.rsplit("/", 1)[-1]]), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]), \
         patch("app.scraper.table_pass._shares_there_were", return_value=[763_577_530.0]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        return write_table_statements(), close_absent_from_tables(), close_ended_classes(), mark_not_restated()


def _holders(it_db):
    return {r["a"]: r for r in it_db.run_command(
        f"MATCH (a:Entity)-[r:OWNS]->(b:Entity {{id: '{TWITTER}'}}) RETURN a.id AS a, r.stake_percent AS pct, "
        "r.filing_type AS form, r.source_date AS filed, r.until AS until, r.until_reason AS why, r.stale AS stale, "
        "r.stale_reason AS reason, r.stale_since AS since")}


def test_the_holders_of_its_last_table_end_with_its_shares(twitter):
    statements, table, ended, old = _load([GIVEN_UP, STRUCK, REPORT, TABLE])
    assert (statements["tables"], statements["failed"], table["tables"], table["failed"]) == (1, 0, 1, 0)
    holders = _holders(twitter)
    assert set(holders) == {VANGUARD, BLACKROCK}
    assert (holders[VANGUARD]["pct"], holders[VANGUARD]["form"], str(holders[VANGUARD]["filed"])[:10]) == (
        10.29, "DEF 14A", "2022-04-12")
    assert {(h["until"], h["why"], h["stale"], h["reason"]) for h in holders.values()} == {("2022-10-28", "class_ended", False, None)}
    assert ended["closed"] == 2 and old["marked"] == 0
    _load([GIVEN_UP, STRUCK, REPORT, TABLE])                          # the next load
    assert _holders(twitter) == holders


def test_a_company_known_by_a_former_holder_is_asked_once(twitter):
    # findings item 483: the one holder the page knew had left the day before the shares ended
    twitter.run_command(f"MATCH (:Entity {{id: '{BLACKROCK}'}})-[r:OWNS]->(:Entity) SET r.until = '2022-10-27'")
    statements, _, ended, _ = _load([GIVEN_UP, STRUCK, REPORT, TABLE])
    assert (statements["companies"], statements["tables"], ended["closed"]) == (1, 1, 1)
    holders = _holders(twitter)
    assert {a: (h["until"], h["why"]) for a, h in holders.items()} == {
        VANGUARD: ("2022-10-28", "class_ended"), BLACKROCK: ("2022-10-27", None)}
    statements, table, _, _ = _load([GIVEN_UP, STRUCK, REPORT, TABLE])
    assert (statements["companies"], table["companies"]) == (0, 0) and _holders(twitter) == holders


def test_without_a_proof_they_are_dimmed_not_ended(twitter):
    # struck off for the listing rules (12d2-2(b)), as a bankrupt company is: its shares may live on
    _, table, ended, old = _load([STRUCK, REPORT, TABLE], form25="rule_b_25nse.xml")
    holders = _holders(twitter)
    assert (table["tables"], ended["closed"], old["marked"], old["cleared"]) == (1, 0, 0, 0)      # dimmed when written
    assert (holders[VANGUARD]["until"], holders[VANGUARD]["stale"], holders[VANGUARD]["reason"], holders[VANGUARD]["since"]) == (
        None, True, "table_outdated", "2022-04-12")
    assert (holders[BLACKROCK]["until"], holders[BLACKROCK]["reason"]) == (None, "not_restated")


def test_an_old_table_of_a_company_that_goes_on_says_nothing(twitter):
    report = ("10-Q", (date.today() - timedelta(days=40)).isoformat(), "0001418091-26-000147", "q.htm")
    statements, table, ended, _ = _load([report, REPORT, TABLE])
    assert (statements["tables"], table["tables"], ended["closed"]) == (0, 0, 0)
    assert set(_holders(twitter)) == {BLACKROCK}
