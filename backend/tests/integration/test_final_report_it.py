"""A 13D/G that is the filer's last report stays a holding, dimmed from its
date (findings item 35), against a real ArcadeDB. BlackRock, Inc.'s 13G/A on
Tesla of 2026-10-27 ticks Item 5 — 4.96 % as of 2026-09-30, "5 percent or
less" — and stood as a current holding. A 13D has no box and says it in words
(findings item 390)."""
from pathlib import Path

import pytest
from unittest.mock import patch

from app.config import settings

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parents[1] / "scraper" / "fixtures"
SID = "sec-edgar"
BLK, TSLA = "lei:529900VBK42Y5HHRMD23", "lei:54930043XZGB27CTOV49"
URL = "https://www.sec.gov/Archives/edgar/data/1318605/000201238326003852/0002012383-26-003852-index.htm"


@pytest.fixture(autouse=True)
def _flags():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        yield


def _companies(it_db):
    for eid, name in ((BLK, "BlackRock, Inc."), (TSLA, "Tesla, Inc.")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")


def _report(filed, pct, final=None, url=URL):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=BLK, owned_id=TSLA, source_id=SID, ownership_type="minority",
                     file_date=filed, stake_percent=pct, filing_type="13G/A", source_url=url,
                     final_report=final)


def _edge(it_db):
    rows = it_db.run_command(
        "MATCH (:Entity {id: $a})-[r:OWNS]->(:Entity {id: $b}) RETURN r.until AS until, r.stale AS stale, "
        "r.stale_reason AS why, r.stale_since AS since, r.stale_source_url AS url, r.stake_percent AS pct",
        {"a": BLK, "b": TSLA})
    assert len(rows) == 1
    return rows[0]


def test_the_last_report_is_an_open_holding_dimmed_from_its_day(it_db):
    _companies(it_db)
    _report("2026-10-27", 4.96, final="2026-09-30")
    e = _edge(it_db)
    assert e["until"] is None and e["pct"] == 4.96                 # held, as stated
    assert (e["stale"], e["why"], e["since"], e["url"]) == (True, "final_report", "2026-09-30", URL)
    from app.quality import quality_report
    assert quality_report()["contradictions"]["stale_without_reason"] == 0


def test_a_later_report_above_5_percent_clears_all_of_it(it_db):
    _companies(it_db)
    _report("2026-10-27", 4.96, final="2026-09-30")
    _report("2027-02-10", 6.1)
    e = _edge(it_db)
    assert (e["stale"], e["why"], e["since"], e["url"]) == (False, None, None, None)


def test_an_older_final_report_re_read_under_a_newer_statement_dims_nothing(it_db):
    _companies(it_db)
    _report("2027-02-10", 6.1)
    from app.scraper.sec_writer import _mark_final_report
    _mark_final_report(BLK, TSLA, SID, "Entity", "2026-09-30", "2026-10-27", URL)
    assert not _edge(it_db)["stale"]


def test_the_restatement_pass_leaves_it_to_its_reason(it_db):
    from app.scraper.maintenance import mark_not_restated
    _companies(it_db)
    _report("2024-02-12", 4.2, final="2023-12-31")
    mark_not_restated(today="2026-11-01")
    e = _edge(it_db)
    assert (e["why"], e["since"]) == ("final_report", "2023-12-31")


def test_a_holdings_run_dims_it(it_db):
    from app.scraper import runner_sec_filings
    _companies(it_db)
    holding = {"subject_name": "Tesla, Inc.", "subject_cik": None, "stake_percent": 4.96,
               "file_date": "2026-10-27", "filing_type": "13G/A", "event_date": "2026-09-30",
               "final_report": "2026-09-30", "source_url": URL}
    with patch("app.scraper.sec_filer.fetch_filer_name", return_value="BlackRock, Inc."), \
         patch("app.scraper.sec_holdings.fetch_filer_holdings", return_value=[holding]), \
         patch("app.scraper.sec_13f.fetch_affiliated_managers", return_value=[]), \
         patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"), \
         patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
         patch("app.scraper.ownership_filings._record_sec_industry"), \
         patch("app.scraper.graph_writer._upsert_entity_by_name",
               side_effect=lambda **kw: BLK if kw.get("cik") == "0002012383" else TSLA):
        runner_sec_filings.run_sec_holdings("0002012383")
    assert _edge(it_db)["why"] == "final_report"


@pytest.mark.parametrize("fixture, issuer, cik, filed, accession, holder, pct, since", [
    # "On October 19, 2026, the reporting person ceased to be the beneficial owner of more than five percent …"
    ("13da_graham_cable_one_last_report_2026.xml", "Cable One, Inc.", "0001632127", "2026-10-19", "0000957157-26-001110",
     "Person", 4.99, "2026-10-19"),
    # five parties; Item 5(e) says "Not applicable.", and the text around it that they ceased to on May 15
    ("13da_satellogic_last_report_2026.xml", "Satellogic Inc.", "0001874315", "2026-05-19", "0001213900-26-058986",
     "VotingGroup", None, "2026-05-15"),
])
def test_a_13d_that_says_it_in_a_sentence_dims_its_holding(it_db, fixture, issuer, cik, filed, accession, holder, pct, since):
    """EDGAR's own documents, read, written by the issuer's scrape: a person's holding, and a group's."""
    from app.scraper import runner_sec, sec_13dg, sec_client, sec_edgar, sec_filer, sec_lookup, sources
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command("CREATE (:Entity {id: $i, name: $n, type: 'company', sec_cik: $c})", {"i": f"sec:{cik}", "n": issuer, "c": cik})
    entries = [{"index_url": f"https://x.test/{accession}-index.htm", "form_type": "SCHEDULE 13D/A", "file_date": filed, "accession": accession}]
    with patch.object(sec_client, "_get_text", return_value=(FIXTURES / fixture).read_text()), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        filings = sec_13dg.fetch_ownership_filings(issuer, cik, entries=entries)
    payload = {"name": issuer, "cik": cik, "ownership_filings": filings, "executives": [], "holdings": [], "former_names": [], "lei": None}
    with patch.object(sec_edgar, "scrape_company", return_value=payload), \
         patch.object(sec_filer, "fetch_filer_country", return_value=None), \
         patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
         patch.object(sec_lookup, "_exact_name_registrant", return_value=None), \
         patch.object(sources, "get_source_enabled", return_value=True):
        runner_sec.run_scrape_sec_edgar(issuer)
    [e] = it_db.run_command("MATCH (h)-[r:OWNS]->(:Entity {sec_cik: $c}) RETURN labels(h)[0] AS holder, r.stake_percent AS pct, "
                            "r.until AS until, r.stale AS stale, r.stale_reason AS why, r.stale_since AS since", {"c": cik})
    assert (e["holder"], e["pct"], e["until"]) == (holder, pct, None)                       # held, as stated …
    assert (e["stale"], e["why"], e["since"]) == (True, "final_report", since)              # … and dimmed from its day
