"""docs/overview.md as a test: one filing on its whole way, against a real ArcadeDB.

Somebody opens Apple, which the graph does not know yet. EDGAR has one statement about who owns it,
the Schedule 13G that Vanguard Capital Management filed on 2026-04-29. `edgar` below answers as EDGAR
does, everything else is the app itself. The numbers are the steps of that page. To look around, write
`breakpoint()` on any line, here or in the app, and run this file alone."""
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.scraper import ondemand, sec_13dg, sec_client
from tests.scraper.sec_statement_fakes import _fixture

pytestmark = pytest.mark.integration

APPLE, VANGUARD = "0000320193", "0002100119"            # their numbers at the SEC
FILING = "https://www.sec.gov/Archives/edgar/data/320193/000210011926000139"
FILING_PAGE = f"{FILING}/0002100119-26-000139-index.htm"

#: the statements about Apple, as EDGAR lists them
LIST = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
  <category term="SCHEDULE 13G"/>
  <content type="text/xml">
    <filing-href>{FILING_PAGE}</filing-href>
    <filing-date>2026-04-29</filing-date>
    <accession-number>0002100119-26-000139</accession-number>
    <file-number>005-33632</file-number>
  </content>
</entry></feed>"""


def edgar(url: str, params: dict | None = None) -> httpx.Response:
    """What EDGAR answers. It has nothing else, and says so with a 404."""
    answers = {
        sec_client.TICKERS_URL: {"json": {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}},
        f"{sec_client.SUBMISSIONS_URL}/CIK{APPLE}.json": {"json": {"name": "Apple Inc.", "filings": {"recent": {}}}},
        sec_client.BROWSE_URL: {"text": LIST},
        f"{FILING}/primary_doc.xml": {"text": _fixture("13g_vanguard.xml")},
    }
    answer = httpx.Response(200 if url in answers else 404, request=httpx.Request("GET", url), **answers.get(url, {}))
    return answer.raise_for_status()


@pytest.fixture(autouse=True)
def _edgar_alone():
    with patch.object(sec_client, "_response", side_effect=edgar), \
         patch.object(settings, "SCRAPER_ENABLED", True), patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch.object(settings, "SCRAPER_WIKIDATA_ENABLED", False), \
         patch.object(settings, "SCRAPER_OPENCORPORATES_ENABLED", False):
        yield


def test_a_filing_becomes_a_line(it_db):
    # 2 and 3, alone: fetched and read, a statement is plain values, and nothing is in the graph.
    [statement] = sec_13dg.fetch_ownership_filings("Apple Inc", APPLE)
    assert (statement["investor_name"], statement["investor_cik"]) == ("Vanguard Capital Management", VANGUARD)
    assert (statement["stake_percent"], statement["shares"]) == (7.48, 1099168953)
    assert (statement["event_date"], statement["file_date"]) == ("2026-03-31", "2026-04-29")
    assert it_db.run_command("MATCH (e:Entity) RETURN e.id AS id") == []

    # 1, and with it the whole way: somebody opens a company (depth 0: that company, not what it holds).
    answer = ondemand.ensure_scrape("Apple Inc", depth=0)
    assert (answer["reason"], answer["sources_run"]) == ("absent", ["sec_edgar"])

    # 4: two companies, each known by its number at the SEC.
    companies = it_db.run_command("MATCH (e:Entity) RETURN e.id AS id, e.name AS name ORDER BY e.name")
    assert companies == [{"id": f"sec:{APPLE}", "name": "Apple Inc."},
                         {"id": f"sec:{VANGUARD}", "name": "Vanguard Capital Management"}]

    # 5: what this source says about the two, …
    claims = it_db.run_sql("SELECT from_id, to_id, source_id, stake_percent, source_url FROM Claim")
    assert claims == [{"from_id": f"sec:{VANGUARD}", "to_id": f"sec:{APPLE}", "source_id": "sec-edgar",
                       "stake_percent": 7.48, "source_url": FILING_PAGE}]
    # … and the line between them, which carries that answer.
    lines = it_db.run_command("MATCH (a:Entity)-[r:OWNS]->(b:Entity) RETURN a.name AS owner, b.name AS owned, "
                              "r.stake_percent AS percent, r.source_id AS source")
    assert lines == [{"owner": "Vanguard Capital Management", "owned": "Apple Inc.", "percent": 7.48, "source": "sec-edgar"}]

    # 6: Apple carries the day on which it was read, so whoever opens it next gets the stored answer.
    assert ondemand.ensure_scrape("Apple Inc", depth=0)["reason"] == "fresh"

    # 7: what the page is given to draw.
    company = TestClient(app).get(f"/v1/search/entity/sec:{APPLE}/full-profile").json()
    [row] = company["owners"]
    assert row["owner"]["name"] == "Vanguard Capital Management"
    assert (row["relationship"]["stake_percent"], row["relationship"]["asserted_by"]) == (7.48, ["SEC EDGAR"])
