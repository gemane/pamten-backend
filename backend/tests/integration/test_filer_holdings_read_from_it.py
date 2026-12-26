"""A filer's own 13D/G holdings, written by the company scrape against a real
ArcadeDB, carry their reading grade — the edge and its claim. The scrape's
holdings loop passes the row's `read_from` through; the rows had none, and 681
13D/G edges were ungraded after the 2026-10-27 rebuild. Only EDGAR is mocked."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.db.arcadedb import run_query, run_sql
from tests.scraper.test_sec_holdings import XML, _doc_for, _subs

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _flags():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.sources.get_source_enabled", return_value=True):
        yield


def test_the_scrape_grades_a_filer_side_holding(it_db):
    from app.scraper import runner_sec, sec_edgar, sec_filer, sec_holdings, sec_insiders
    subs = _subs([("SCHEDULE 13G", "a-1", "2026-04-30")])
    # the cover's class title is read and written too (findings item 157)
    docs = {"a-1": XML.format(cik="0000105770", name="West Pharmaceutical", pct="7.48").replace(
        "</issuerName>", "</issuerName><securitiesClassTitle>Class A common stock</securitiesClassTitle>")}
    with patch("app.scraper.sec_client._get", return_value=subs), \
         patch("app.scraper.sec_client._get_text", side_effect=_doc_for(docs)):
        holdings = sec_holdings.fetch_filer_holdings("0002100119")
    payload = {"name": "VANGUARD CAPITAL MANAGEMENT LLC", "cik": "0002100119", "lei": None,
               "former_names": [], "ownership_filings": [], "holdings": holdings, "executives": []}
    with patch.object(sec_edgar, "scrape_company", return_value=payload), \
         patch.object(sec_filer, "fetch_filer_country", return_value="US"), \
         patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
         patch.object(sec_filer, "fetch_filer_website", return_value=None), \
         patch.object(sec_filer, "fetch_filer_sic", return_value=None), \
         patch.object(sec_insiders, "fetch_departures", return_value=[]), \
         patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        runner_sec.run_scrape_sec_edgar("Vanguard Capital Management")
    edges = run_query("MATCH (a:Entity)-[r:OWNS]->(b:Entity {name: 'West Pharmaceutical'}) "
                      "RETURN r.read_from AS rf, r.filing_type AS ft, r.stake_percent AS pct, r.share_class AS cls")
    assert [dict(e) for e in edges] == [{"rf": "field", "ft": "13G", "pct": 7.48, "cls": "Class A common stock"}]
    claims = run_sql("SELECT read_from, share_class FROM Claim WHERE kind = 'owns' AND filing_type = '13G'")
    assert [(c["read_from"], c["share_class"]) for c in claims] == [("field", "Class A common stock")]
    # findings item 176: the count behind the percentage and its total, which
    # this side never returned — on the edge and on its claim
    counts = (1099168953, round(1099168953 / 0.0748))
    edge = run_query("MATCH (a:Entity)-[r:OWNS]->(b:Entity {name: 'West Pharmaceutical'}) "
                     "RETURN r.shares AS n, r.shares_outstanding AS total")
    assert [(e["n"], e["total"]) for e in edge] == [counts]
    stored = run_sql("SELECT shares, shares_outstanding FROM Claim WHERE kind = 'owns' AND filing_type = '13G'")
    assert [(c["shares"], c["shares_outstanding"]) for c in stored] == [counts]
    # findings item 191: the kind of holding is the row's, not a fixed 'minority'
    kind = run_query("MATCH (a:Entity)-[r:OWNS]->(b:Entity {name: 'West Pharmaceutical'}) RETURN r.ownership_type AS t")
    assert [e["t"] for e in kind] == ["minority"]


def test_the_scrape_writes_a_majority_holding_as_majority(it_db):
    from app.scraper import runner_sec, sec_edgar, sec_filer, sec_holdings, sec_insiders
    subs = _subs([("SCHEDULE 13D/A", "a-1", "2026-04-30")])
    docs = {"a-1": XML.format(cik="0001722608", name="IQIYI, INC.", pct="50.57")}
    with patch("app.scraper.sec_client._get", return_value=subs), \
         patch("app.scraper.sec_client._get_text", side_effect=_doc_for(docs)):
        holdings = sec_holdings.fetch_filer_holdings("0001329099")
    payload = {"name": "Baidu, Inc.", "cik": "0001329099", "lei": None,
               "former_names": [], "ownership_filings": [], "holdings": holdings, "executives": []}
    with patch.object(sec_edgar, "scrape_company", return_value=payload), \
         patch.object(sec_filer, "fetch_filer_country", return_value="CN"), \
         patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
         patch.object(sec_filer, "fetch_filer_website", return_value=None), \
         patch.object(sec_filer, "fetch_filer_sic", return_value=None), \
         patch.object(sec_insiders, "fetch_departures", return_value=[]), \
         patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        runner_sec.run_scrape_sec_edgar("Baidu")
    kind = run_query("MATCH (a:Entity)-[r:OWNS]->(b:Entity {name: 'IQIYI, INC.'}) RETURN r.ownership_type AS t")
    assert [e["t"] for e in kind] == ["majority"]


def _old_altaba_holdings():
    """Altaba's real 2019 13G/A on Alibaba, read through the old-filing path
    (index page + cover text, no XML — findings item 44)."""
    from app.scraper import sec_filer, sec_holdings
    from tests.scraper.test_sec_holdings import OLD_OUT, _old_docs
    with patch("app.scraper.sec_client._get", return_value=_subs([("SC 13G/A", OLD_OUT, "2019-02-14")])), \
         patch("app.scraper.sec_client._get_text", side_effect=_old_docs()), \
         patch.object(sec_filer, "fetch_filer_name", return_value="ALTABA INC."), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]):
        return sec_holdings.fetch_filer_holdings("0001011006")


def _alibaba_edges():
    return [dict(e) for e in run_query(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity {sec_cik: '0001577552'}) "
        "RETURN r.read_from AS rf, r.filing_type AS ft, r.stake_percent AS pct, r.share_class AS cls")]


#: the class Altaba's cover states — written by both writers of a filer's holdings (item 157)
ORDINARY = "Ordinary shares, par value US $0.000025 per share"


def test_the_scrape_grades_an_old_cover_page_holding_form(it_db):
    from app.scraper import runner_sec, sec_edgar, sec_filer, sec_insiders
    holdings = _old_altaba_holdings()
    payload = {"name": "ALTABA INC.", "cik": "0001011006", "lei": None,
               "former_names": [], "ownership_filings": [], "holdings": holdings, "executives": []}
    with patch.object(sec_edgar, "scrape_company", return_value=payload), \
         patch.object(sec_filer, "fetch_filer_country", return_value="US"), \
         patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
         patch.object(sec_filer, "fetch_filer_website", return_value=None), \
         patch.object(sec_filer, "fetch_filer_sic", return_value=None), \
         patch.object(sec_insiders, "fetch_departures", return_value=[]), \
         patch("app.scraper.sec_lei.confirm_filer_lei", return_value=None):
        runner_sec.run_scrape_sec_edgar("Altaba")
    assert _alibaba_edges() == [{"rf": "form", "ft": "13G/A", "pct": 11.0, "cls": ORDINARY}]
    # findings item 71: the cover's CUSIP (Alibaba's ADS, read from Altaba's real
    # 2019 text cover) lands on the subject, the securities bridge's input
    assert [r["cusip"] for r in run_sql("SELECT cusip FROM Entity WHERE sec_cik = '0001577552'")] == ["01609W102"]
    claims = run_sql("SELECT read_from FROM Claim WHERE kind = 'owns' AND filing_type = '13G/A'")
    assert [c["read_from"] for c in claims] == ["form"]


def test_the_holdings_run_grades_an_old_cover_page_holding_form(it_db):
    # `run_sec_holdings` wrote `field` for every row whatever it was read from.
    from app.scraper import runner_sec_filings, sec_13f, sec_filer, sec_holdings
    holdings = _old_altaba_holdings()
    # the total the cover states ("Based upon the 2,585,521,779 ordinary
    # shares"), given here: the old-cover reader does not find this wording
    holdings[0]["shares_outstanding"] = 2585521779
    with patch.object(sec_filer, "fetch_filer_name", return_value="ALTABA INC."), \
         patch.object(sec_holdings, "fetch_filer_holdings", return_value=holdings), \
         patch.object(sec_13f, "fetch_affiliated_managers", return_value=[]), \
         patch.object(sec_filer, "fetch_filer_country", return_value="US"), \
         patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
         patch.object(sec_filer, "fetch_filer_website", return_value=None), \
         patch.object(sec_filer, "fetch_filer_sic", return_value=None):
        runner_sec_filings.run_sec_holdings("0001011006")
    assert _alibaba_edges() == [{"rf": "form", "ft": "13G/A", "pct": 11.0, "cls": ORDINARY}]
    assert [r["cusip"] for r in run_sql("SELECT cusip FROM Entity WHERE sec_cik = '0001577552'")] == ["01609W102"]
    # the other writer of these rows passes the count too (findings item 176)
    assert [(e["n"], e["total"]) for e in run_query(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity {sec_cik: '0001577552'}) "
        "RETURN r.shares AS n, r.shares_outstanding AS total")] == [(283315416, 2585521779)]
