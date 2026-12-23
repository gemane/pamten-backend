"""An estate as a party of its own, against a real ArcadeDB (findings item 341,
the user's choice of 2026-12-23). Warren E. Buffett died on 2026-12-01; his
estate's 13D/A of 2026-12-21, filed under his number 0000315090, states the
182,140 Class A shares his own statement and Form 4 did. On dev the estate and
the man stood under one id and Berkshire listed the block twice, 38.4 % + 37.9 %.
Only EDGAR is mocked."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.scraper import runner_sec

pytestmark = pytest.mark.integration

NUMBER, BRK_CIK, BRK = "0000315090", "0001067983", "sec:0001067983"
HIM = f"sec:{NUMBER}"
ESTATE_NAME = "Estate of Warren E. Buffett, Deceased, Personal Corepresentatives"
RECORD = {"name": ESTATE_NAME, "formerNames": [{"name": "BUFFETT WARREN E", "to": "2026-11-17T05:00:00.000Z"}]}
URL = "https://www.sec.gov/Archives/edgar/data/1067983/{}-index.htm"

ESTATE = {"investor_name": ESTATE_NAME, "investor_cik": NUMBER, "is_individual": False,
          "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A", "file_date": "2026-12-21", "stake_percent": 38.4,
          "shares": 182140, "ownership_type": "controlling", "since": "2026-12-14", "since_basis": None,
          "source_url": URL.format("estate"),
          "took_over": {"from": "BUFFETT WARREN E", "day": "2026-12-14", "url": URL.format("estate")}}
HIS = {"investor_name": "Warren E. Buffett", "investor_cik": NUMBER, "is_individual": True,
       "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A", "file_date": "2026-11-17", "stake_percent": 38.4,
       "shares": 182140, "ownership_type": "controlling", "since": "2026-11-16", "since_basis": "amendment",
       "source_url": URL.format("his"), "until": "2026-12-14", "until_reason": "passed_to_estate"}
STILL_HIS = {**HIS, "until": None, "until_reason": None}
FORM4 = {"name": "Warren E. Buffett", "role": "Director", "person_cik": NUMBER, "shares_owned": 182140,
         "share_class": "Class A Common Stock", "stake_percent": 37.9082, "source_url": URL.format("form4"),
         "source_date": "2026-11-17", "document_type": "4", "former": False}


@pytest.fixture(autouse=True)
def _edgar():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.runner.get_source_enabled", return_value=True), \
         patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"), \
         patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_sic", return_value=None), \
         patch("app.scraper.sec_client._submissions", return_value=RECORD) as record, \
         patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
         patch("app.scraper.sec_lookup._exact_name_registrant", return_value=None), \
         patch("app.scraper.sec_insiders.fetch_insider_holding", return_value=None), \
         patch("app.scraper.sec_class_end.class_ends", return_value=[]), \
         patch("app.scraper.sec_writer.read_table_and_close", return_value={}), \
         patch("app.scraper.graph_writer._geocode_after_scrape", return_value={}):
        yield record


def _scrape(filings, executives=(), name="BERKSHIRE HATHAWAY INC", cik=BRK_CIK, failed=(), **more):
    data = {"cik": cik, "name": name, "lei": None, "former_names": [], "ownership_filings": list(filings),
            "holdings": [], "executives": [dict(e) for e in executives], "shares_outstanding": None,
            "shares_outstanding_detail": None, "failed_sections": list(failed), **more}
    with patch("app.scraper.sec_edgar.scrape_company", return_value=data):
        return runner_sec.run_scrape_sec_edgar(name)


def _holdings(it_db, owned=BRK):
    """(holder's type, name, form) → (percent, until, why), one row per edge"""
    rows = it_db.run_command(
        "MATCH (a)-[r:OWNS]->(b:Entity {id: $b}) RETURN labels(a)[0] AS t, coalesce(a.name, a.full_name) AS n, a.id AS id, "
        "a.sec_cik AS cik, r.filing_type AS f, r.stake_percent AS p, r.until AS until, r.until_reason AS why, "
        "r.until_source_url AS url, r.since AS since", {"b": owned})
    out = {(r["t"], r["f"]): (r["p"], str(r["until"])[:10] if r["until"] else None, r["why"]) for r in rows}
    assert len(out) == len(rows), rows                           # no pair of edges for one holder's one form
    return out


ENDED = ("2026-12-14", "passed_to_estate")
BOTH = {("Entity", "13D/A"): (38.4, None, None), ("Person", "13D/A"): (38.4, *ENDED)}


def test_the_estate_is_a_company_node_without_his_number(it_db):
    _scrape([ESTATE, HIS])
    [estate] = it_db.run_command("MATCH (e:Entity {name: $n}) RETURN e.id AS id, e.sec_cik AS cik, e.type AS type, "
                                 "e.former_names AS former, e.aliases AS aliases", {"n": ESTATE_NAME})
    assert estate["cik"] is None and estate["type"] == "company" and not estate["id"].startswith("sec:")
    [him] = it_db.run_command("MATCH (p:Person) RETURN p.id AS id, p.sec_cik AS cik")
    assert (him["id"], him["cik"]) == (HIM, NUMBER)
    assert _holdings(it_db) == BOTH


def test_his_form_4_yields_to_his_own_statement_and_his_seat_stays(it_db):
    _scrape([ESTATE, HIS], [FORM4])
    assert _holdings(it_db) == BOTH                              # 38.4 % once, not 38.4 + 37.9
    assert it_db.run_command("MATCH (p:Person)-[r:HAS_ROLE]->() RETURN p.id AS id") == [{"id": HIM}]


def test_a_form_4_alone_ends_with_the_estates_statement(it_db):
    """He filed no 13D/G in reach: the Form 4 is written after the estate's
    statement, and is all there is of him."""
    _scrape([ESTATE], [FORM4])
    assert _holdings(it_db) == {("Entity", "13D/A"): (38.4, None, None), ("Person", "Form 4"): (37.9082, *ENDED)}


def test_what_the_graph_holds_of_him_ends_when_the_estate_reports(it_db):
    _scrape([STILL_HIS], [FORM4])
    assert _holdings(it_db) == {("Person", "13D/A"): (38.4, None, None)}
    _scrape([ESTATE, HIS], [FORM4])
    assert _holdings(it_db) == BOTH
    [edge] = it_db.run_command("MATCH (:Person)-[r:OWNS]->() RETURN r.until_source_url AS url, r.stale AS stale")
    assert edge["url"] == URL.format("estate") and not edge["stale"]
    _scrape([ESTATE, HIS], [FORM4])
    assert _holdings(it_db) == BOTH                              # … and once more changes nothing


@pytest.mark.parametrize("day", ["2026-11-17", "2026-12-18"])
def test_a_run_that_lost_the_owners_does_not_bring_him_back(it_db, day):
    """The night's case: the 13D/G list timed out and the Form 4 was read alone
    — also one filed late, after the estate took over."""
    _scrape([ESTATE], [FORM4])
    _scrape([], [{**FORM4, "source_date": day}], failed=["13D/G owners"])
    assert _holdings(it_db) == {("Entity", "13D/A"): (38.4, None, None), ("Person", "Form 4"): (37.9082, *ENDED)}


def test_a_lost_night_repaired_by_the_retry(it_db):
    _scrape([], [FORM4], failed=["13D/G owners"])
    assert _holdings(it_db) == {("Person", "Form 4"): (37.9082, None, None)}
    _scrape([ESTATE, HIS], [FORM4])
    assert _holdings(it_db) == BOTH


def test_only_his_holding_of_this_issuer_ends(it_db):
    other = {**STILL_HIS, "investor_name": "Howard G. Buffett", "investor_cik": "0001055544", "filing_type": "13G",
             "form_type": "SCHEDULE 13G", "stake_percent": 6.1, "shares": 30000}
    _scrape([STILL_HIS], name="Seritage Growth Properties", cik="0001628063")
    _scrape([ESTATE, HIS, other])
    assert _holdings(it_db, "sec:0001628063") == {("Person", "13D/A"): (38.4, None, None)}
    assert _holdings(it_db)[("Person", "13G")] == (6.1, None, None)


def test_time_travel_shows_one_holder_on_every_day(it_db):
    from app.routers.search import _active_clause
    _scrape([ESTATE, HIS], [FORM4])

    def on(day):
        rows = it_db.run_command(f"MATCH (a)-[r:OWNS]->(:Entity {{id: $b}}) WHERE {_active_clause('r', day)} "
                                 "RETURN labels(a)[0] AS t", {"b": BRK, "as_of": day})
        return [r["t"] for r in rows]
    assert on("2020-06-30") == on("2026-12-13") == ["Person"]
    assert on("2026-12-14") == on("2026-12-31") == ["Entity"]


def test_an_estate_with_a_number_of_its_own_keeps_it(it_db, _edgar):
    _edgar.return_value = {"name": "ESTATE OF KEVIN J ZUGIBE", "formerNames": []}
    _scrape([{**ESTATE, "investor_name": "Estate of Kevin J. Zugibe", "investor_cik": "0001824177", "took_over": None}])
    assert it_db.run_command("MATCH (e:Entity {sec_cik: '0001824177'}) RETURN e.id AS id") == [{"id": "sec:0001824177"}]


def test_a_filer_record_that_cannot_be_read_leaves_the_number_out(it_db, _edgar):
    import httpx
    _edgar.side_effect = httpx.ReadTimeout("stalled")
    _scrape([{**ESTATE, "took_over": None}])
    assert it_db.run_command("MATCH (e:Entity {name: $n}) RETURN e.sec_cik AS cik", {"n": ESTATE_NAME}) == [{"cik": None}]


def test_the_person_holding_the_number_is_enough_to_keep_it_off_the_estate(it_db, _edgar):
    _scrape([STILL_HIS])
    _edgar.return_value = {"name": ESTATE_NAME, "formerNames": []}
    _scrape([ESTATE])
    assert it_db.run_command("MATCH (e:Entity {name: $n}) RETURN e.sec_cik AS cik", {"n": ESTATE_NAME}) == [{"cik": None}]


def test_a_scrape_of_the_estate_itself_takes_nothing_of_his(it_db):
    _scrape([ESTATE, HIS])
    _scrape([], name=ESTATE_NAME, cik=NUMBER, former_names=["BUFFETT WARREN E|2026-11-17"])
    [estate] = it_db.run_command("MATCH (e:Entity {name: $n}) RETURN e.sec_cik AS cik, e.former_names AS former, "
                                 "e.aliases AS aliases, e.search_text AS text", {"n": ESTATE_NAME})
    assert estate["cik"] is None and not estate["former"] and not estate["aliases"]
    assert "BUFFETT WARREN E" not in (estate["text"] or "")


def test_an_estate_in_a_group_is_a_company_whatever_its_type_code_says(it_db):
    # W. R. Berkley's 13D/A of 2026-07-21 types the father's estate IN
    _scrape([{"investor_name": "W. Robert Berkley, Jr.", "investor_cik": "0001236253", "is_individual": True,
              "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A", "file_date": "2026-07-21", "stake_percent": None,
              "voting_power_pct": 25.67, "ownership_type": "unknown", "source_url": URL.format("berkley"),
              "group_members": [{"name": "Estate of William R. Berkley", "cik": None, "source": "xml", "type_code": "IN"},
                                {"name": "Marjorie J. Berkley", "cik": None, "source": "xml", "type_code": "IN"}]}],
            name="W R Berkley Corp", cik="0000011544")
    rows = it_db.run_command("MATCH (m)-[:MEMBER_OF]->(:VotingGroup) RETURN labels(m)[0] AS t, "
                             "coalesce(m.name, m.full_name) AS n ORDER BY n")
    assert [(r["t"], r["n"]) for r in rows] == [("Entity", "Estate of William R. Berkley"),
                                                ("Person", "Marjorie J. Berkley"), ("Person", "W. Robert Berkley, Jr.")]


def test_the_estates_node_that_still_has_his_number_keeps_its_holding(it_db):
    """As a database built before this rule holds it: a company and a person
    under one CIK. Only the person's holding ends."""
    it_db.run_command("CREATE (:Entity {id: $i, name: $n, name_normalized: 'estate of warren e buffett deceased "
                      "personal corepresentatives', type: 'company', sec_cik: $c})",
                      {"i": HIM, "n": ESTATE_NAME, "c": NUMBER})
    _scrape([STILL_HIS])
    _scrape([ESTATE, HIS])
    assert _holdings(it_db) == BOTH


def test_the_table_pass_ends_him_too(it_db):
    """It writes an issuer's statements without the scrape around them
    (`sec_writer.write_statements_since`)."""
    from app.scraper.sec_writer import write_statements_since
    _scrape([], [FORM4], failed=["13D/G owners"])
    with patch("app.scraper.sec_13dg.fetch_ownership_filings", return_value=[ESTATE]), \
         patch("app.scraper.sec_writer._statements_since", return_value=[]):
        write_statements_since(BRK, "BERKSHIRE HATHAWAY INC", BRK_CIK, "2026-03-13", "sec-edgar")
    assert _holdings(it_db) == {("Entity", "13D/A"): (38.4, None, None), ("Person", "Form 4"): (37.9082, *ENDED)}
