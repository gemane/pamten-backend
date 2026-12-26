"""Whose row a joint 13G gives its filer (findings item 377), written to a real
ArcadeDB by both sides that read one: the scrape of the issuer and the filer's
own. The rows of a 13G carry no CIK, so the filer is looked for by name — by the
name EDGAR had on the statement's day, and by the nearest spelling where the
filer writes itself another way. The statements are real, only EDGAR is mocked."""
import json
import pathlib
from unittest.mock import patch

import httpx
import pytest

from app.scraper import ownership_filings, runner, runner_sec_filings, sec_13dg, sec_client

pytestmark = pytest.mark.integration

SID = "sec-edgar"
FIXTURES = pathlib.Path(__file__).parent.parent / "scraper" / "fixtures"
NRG, FRANKLIN, NRG_ACC = "0001013871", "0000038777", "0000038777-26-000207"
TEMPUS, LEFKOFSKY, TEMPUS_ACC = "0001717115", "0001114357", "0001114357-26-000004"
DOCS = {NRG_ACC: (FIXTURES / "13ga_franklin_nrg_2026.xml").read_text(),
        TEMPUS_ACC: (FIXTURES / "13ga_lefkofsky_tempus_2025.xml").read_text()}
FILED = {"form": ["SCHEDULE 13G"], "filingDate": ["2026-07-28"], "accessionNumber": [NRG_ACC], "primaryDocument": ["xsl/primary_doc.xml"]}
#: EDGAR's records as they stand today: Franklin Resources was renamed two weeks after it filed
RECORDS = {FRANKLIN: {"name": "FRANKLIN TEMPLETON INC", "filings": {"recent": FILED, "files": []},
                      "formerNames": [{"name": "FRANKLIN RESOURCES INC", "from": "1995-01-01T05:00:00.000Z", "to": "2026-08-14T04:00:00.000Z"}]},
           LEFKOFSKY: {"name": "LEFKOFSKY ERIC P", "formerNames": []},
           NRG: {"name": "NRG ENERGY, INC.", "formerNames": []}, TEMPUS: {"name": "TEMPUS AI, INC.", "formerNames": []}}


def _text(url, *a, **k):
    for acc, doc in DOCS.items():
        if acc.replace("-", "") in url and url.endswith("primary_doc.xml"):
            return doc
    raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url), response=httpx.Response(404))


@pytest.fixture
def edgar(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    with patch.object(runner.settings, "SCRAPER_ENABLED", True), patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch.object(sec_client, "_get_text", side_effect=_text), \
         patch.object(sec_client, "_submissions", side_effect=lambda cik: RECORDS[str(cik).zfill(10)]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None), \
         patch("app.scraper.sec_names.lists_exactly", return_value=None), \
         patch("app.scraper.sec_13f.fetch_affiliated_managers", return_value=[]):
        yield


def _issuers_scrape(it_db, name, cik, acc, day):
    it_db.run_command("CREATE (:Entity {id: $i, name: $n, name_normalized: $k, type: 'company', sec_cik: $c})",
                      {"i": f"sec:{cik}", "n": name, "k": name.lower(), "c": cik})
    found = sec_13dg.fetch_ownership_filings(name, cik, entries=[
        {"form_type": "SCHEDULE 13G", "file_date": day, "accession": acc, "index_url": f"https://x.test/{acc}-index.htm"}])
    ownership_filings._write_ownership_filings(f"sec:{cik}", name, found, SID, [])


def _holders(it_db):
    rows = it_db.run_command("MATCH (h)-[r:OWNS]->(e:Entity) RETURN labels(h)[0] AS l, h.id AS id, coalesce(h.full_name, h.name) AS n, e.name AS e, "
                             "r.stake_percent AS p, r.share_class AS c, r.co_filers AS co, r.until AS u")
    return [(r["l"], r["id"], r["n"], r["e"], r["p"], [c["name"] for c in json.loads(r["co"] or "[]")], r["u"]) for r in rows]


def test_a_filer_renamed_since_holds_what_its_statement_says_on_either_side(it_db, edgar):
    _issuers_scrape(it_db, "NRG Energy, Inc.", NRG, NRG_ACC, "2026-07-28")
    johnsons = ["Charles B. Johnson", "Rupert H. Johnson, Jr."]
    issuer_side = _holders(it_db)
    assert [(h[0], h[1], h[4], h[5], h[6]) for h in issuer_side] == [("Entity", f"sec:{FRANKLIN}", 6.2, johnsons, None)]
    assert runner_sec_filings.run_sec_holdings(FRANKLIN)["total"] == 1                  # and the filer's own, of the same statement
    [again] = _holders(it_db)
    assert again[1] == f"sec:{FRANKLIN}" and again[4:] == (6.2, johnsons, None)
    assert again[2].casefold() == "franklin templeton inc"          # the node is called as EDGAR calls the filer today


def test_the_filers_own_scrape_alone_finds_the_row_as_well(it_db, edgar):
    assert runner_sec_filings.run_sec_holdings(FRANKLIN)["total"] == 1
    assert [(h[1], h[3], h[4]) for h in _holders(it_db)] == [(f"sec:{FRANKLIN}", "NRG Energy, Inc.", 6.2)]


def test_a_person_edgar_spells_another_way_is_the_holder(it_db, edgar):
    """EDGAR calls Eric Paul Lefkofsky "LEFKOFSKY ERIC P"; his 24.0 % of Tempus AI's Class A was dropped."""
    _issuers_scrape(it_db, "Tempus AI, Inc.", TEMPUS, TEMPUS_ACC, "2026-02-13")
    assert _holders(it_db) == [("Person", f"sec:{LEFKOFSKY}", "Eric Paul Lefkofsky", "Tempus AI, Inc.", 24.0,
                                ["Blue Media, LLC", "Gray Media, LLC", "Lefkofsky Family 2025 GRAT"], None)]
