"""A "Former …" Form 4 read on a fresh database, against a real ArcadeDB
(findings item 74, the user's option (a) of 2026-11-07): the person and the
seat their own filings state are written CLOSED. Verra Mobility's CFO Craig
Conti filed "Former Chief Financial Officer" a day before the rebuild of
2026-11-07 and vanished from it, while the database before kept him with a
closed seat. Only EDGAR is mocked."""
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

CONTI = {"name": "Craig C Conti", "role": "CFO", "former": True, "person_cik": "0001747814",
         "since": "2019-04-01", "until": "2026-11-05", "document_type": "4",
         "source_url": "https://www.sec.gov/Archives/edgar/data/1682745/x-index.htm",
         "source_date": "2026-11-06"}


def _scrape(executives, departures=()):
    from app.scraper import ownership_filings, runner, runner_sec, sec_edgar, sec_filer, sec_insiders, sources
    payload = {"name": "VERRA MOBILITY Corp", "cik": "0001682745", "ownership_filings": [],
               "executives": executives, "holdings": [], "former_names": [], "lei": None}
    with patch.object(sec_edgar, "scrape_company", return_value=payload), \
         patch.object(sec_filer, "fetch_filer_country", return_value=None), \
         patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
         patch.object(sec_filer, "fetch_filer_website", return_value=None), \
         patch.object(sec_insiders, "fetch_departures", return_value=list(departures)), \
         patch.object(sec_insiders, "fetch_insider_holding", return_value=None), \
         patch.object(ownership_filings, "_record_sec_industry", return_value=None), \
         patch.object(sources, "get_source_enabled", return_value=True), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        return runner_sec.run_scrape_sec_edgar("VERRA MOBILITY Corp")


def _seats(db):
    return db.run_command(
        "MATCH (p:Person {sec_cik:'0001747814'})-[r:HAS_ROLE]->(e:Entity) "
        "RETURN p.id AS pid, r.role AS role, r.since AS since, r.until AS until")


def test_a_fresh_read_writes_the_former_cfo_with_a_closed_seat(it_db):
    _scrape([CONTI])
    seats = _seats(it_db)
    assert len(seats) == 1
    assert seats[0]["pid"] == "sec:0001747814" and seats[0]["role"] == "CFO"
    assert seats[0]["since"] == "2019-04-01" and seats[0]["until"] == "2026-11-05"
    _scrape([CONTI])                                          # a second read
    assert _seats(it_db) == seats, "no second seat, never reopened"


def test_an_open_seat_is_closed_as_before(it_db):
    _scrape([{**CONTI, "former": False, "until": None}])      # the database before the departure
    assert _seats(it_db)[0]["until"] is None
    _scrape([CONTI])
    seats = _seats(it_db)
    assert len(seats) == 1 and seats[0]["until"] == "2026-11-05"


# ── The box "no longer subject to Section 16" (findings item 472) ────────────
#
# Reid Hoffman's Form 4 of 2026-12-11, about Microsoft's annual meeting of the day
# before: a director by its boxes, and an insider no more. It read as a sitting one.

HOFFMAN = {"name": "Reid Hoffman", "role": "Director", "former": False, "left": True, "person_cik": "0001519339",
           "since": None, "until": "2026-12-10", "document_type": "4", "shares_owned": 15905.0,
           "source_url": "https://www.sec.gov/Archives/edgar/data/1682745/hoffman-index.htm",
           "source_date": "2026-12-11"}


def _all_seats(db):
    return sorted((r["role"], r["since"], r["until"]) for r in db.run_command(
        "MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity) RETURN r.role AS role, r.since AS since, r.until AS until"))


@pytest.mark.parametrize("since", [None, "2017-03-14"])
def test_who_ticks_the_box_has_left(it_db, since):
    who = {**HOFFMAN, "since": since}
    _scrape([who])
    assert _all_seats(it_db) == [("Director", since, "2026-12-10")]
    _scrape([who])                                            # a second read
    assert _all_seats(it_db) == [("Director", since, "2026-12-10")], "no second seat, never reopened"
    # the form is the record of the end as well, on the seat and on the claim, however often it is read
    for what in ("MATCH ()-[r:HAS_ROLE]->()", "MATCH (r:Claim {kind: 'role'})"):
        assert it_db.run_command(what + " RETURN r.until AS until, r.until_source_url AS said_by") == [
            {"until": "2026-12-10", "said_by": HOFFMAN["source_url"]}]
    assert it_db.run_command("MATCH (c:Claim {kind: 'role'}) RETURN c.until_read_from AS read")[0]["read"] == "field"
    held = it_db.run_command("MATCH (:Person)-[o:OWNS]->(:Entity) RETURN o.shares AS shares, o.until AS until")
    assert held == [{"shares": 15905.0, "until": None}], "what the form says they held that day is written like any insider's"


def test_the_box_ends_the_seat_the_database_had_open(it_db):
    _scrape([{**HOFFMAN, "left": False, "until": None, "since": "2017-03-14"}])
    assert _all_seats(it_db) == [("Director", "2017-03-14", None)]
    _scrape([HOFFMAN])
    assert _all_seats(it_db) == [("Director", "2017-03-14", "2026-12-10")]
    claims = it_db.run_command("MATCH (c:Claim {kind: 'role'}) RETURN c.until AS until, c.until_source_url AS said_by")
    assert claims == [{"until": "2026-12-10", "said_by": HOFFMAN["source_url"]}]


def test_a_last_form_filed_after_the_departure_draws_no_second_seat(it_db):
    """The box is not ticked, an 8-K ends the seat, and the form is about that very day."""
    who = {**HOFFMAN, "left": False, "until": None, "period_of_report": "2026-12-10"}
    left = {"name": who["name"], "role": None, "until": "2026-12-10", "source_url": "8-K", "source_date": "2026-12-10"}
    for _ in range(3):
        _scrape([who], [left])
        assert _all_seats(it_db) == [("Director", None, "2026-12-10")]


def test_any_other_seat_ends_too_but_a_founder_stays_one(it_db):
    from app.scraper.graph_writer import _upsert_role
    _scrape([{**HOFFMAN, "left": False, "until": None}])
    pid, eid = (it_db.run_command("MATCH (p:Person)-[:HAS_ROLE]->(e:Entity) RETURN p.id AS p, e.id AS e")[0][k] for k in "pe")
    _upsert_role(pid, eid, "Chairman", "wikidata", since="2009-05-01")
    _upsert_role(pid, eid, "Founder", "wikidata")
    _scrape([HOFFMAN])
    assert _all_seats(it_db) == [("Chairman", "2009-05-01", "2026-12-10"), ("Director", None, "2026-12-10"),
                                 ("Founder", None, None)]


# ── A title that names several offices (findings item 468) ───────────────────

TWO = {"name": "Craig C Conti", "role": "President", "also": [{"role": "CEO", "since": "2023-01-01"}], "former": False,
       "person_cik": "0001747814", "since": "2020-05-04", "until": None, "document_type": "4", "shares_owned": 500.0,
       "source_url": "https://www.sec.gov/Archives/edgar/data/1682745/two-index.htm", "source_date": "2026-05-06"}


def test_president_and_ceo_is_two_seats_each_with_its_claim(it_db):
    for _ in range(2):                                        # and a second read adds nothing
        _scrape([TWO])
        assert _all_seats(it_db) == [("CEO", "2023-01-01", None), ("President", "2020-05-04", None)]
        claims = it_db.run_command("MATCH (c:Claim {kind: 'role'}) RETURN c.role AS role, c.since AS since, c.source_url AS url")
        assert sorted((c["role"], c["since"]) for c in claims) == [("CEO", "2023-01-01"), ("President", "2020-05-04")]
        assert {c["url"] for c in claims} == {TWO["source_url"]}
    assert it_db.run_command("MATCH (p:Person)-[o:OWNS]->(:Entity) RETURN p.id AS who, o.shares AS shares") == [
        {"who": "sec:0001747814", "shares": 500.0}], "one person, one holding"


def test_the_seat_an_older_reading_had_drawn_gets_the_other_beside_it(it_db):
    """Before 2026-12-29 "President & CEO" was the President alone."""
    _scrape([{**TWO, "also": []}])
    assert _all_seats(it_db) == [("President", "2020-05-04", None)]
    _scrape([TWO])
    assert _all_seats(it_db) == [("CEO", "2023-01-01", None), ("President", "2020-05-04", None)]


@pytest.mark.parametrize("end", [{"former": True}, {"left": True}])
def test_both_offices_end_together(it_db, end):
    gone = {**TWO, **end, "until": "2026-11-05", "source_date": "2026-11-06"}
    _scrape([TWO])
    _scrape([gone])
    ended = [("CEO", "2023-01-01", "2026-11-05"), ("President", "2020-05-04", "2026-11-05")]
    assert _all_seats(it_db) == ended
    _scrape([gone])
    assert _all_seats(it_db) == ended, "no second seat, never reopened"


@pytest.mark.parametrize("end", [{"former": True}, {"left": True}])
def test_on_a_fresh_database_both_are_written_closed(it_db, end):
    _scrape([{**TWO, **end, "until": "2026-11-05", "source_date": "2026-11-06"}])
    assert _all_seats(it_db) == [("CEO", "2023-01-01", "2026-11-05"), ("President", "2020-05-04", "2026-11-05")]


def test_another_source_s_seat_takes_the_office_not_a_second_seat(it_db):
    """Wikidata's "Chief Executive Officer" and the CEO of the title are one seat."""
    from app.scraper.graph_writer import _upsert_role
    _scrape([{**TWO, "also": []}])
    pid, eid = (it_db.run_command("MATCH (p:Person)-[:HAS_ROLE]->(e:Entity) RETURN p.id AS p, e.id AS e")[0][k] for k in "pe")
    _upsert_role(pid, eid, "Chief Executive Officer", "wikidata")
    _scrape([TWO])
    assert len(_all_seats(it_db)) == 2
