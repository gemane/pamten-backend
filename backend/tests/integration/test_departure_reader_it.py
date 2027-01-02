"""The announcements who leaves that a model read as well (`departure_reader`), on their way into the graph and onto the page, against a
real ArcadeDB. Toast's 8-K of October 2026; the answer lies in the bucket as `manage.py departure-reader` leaves it there. Nobody is
asked, and nothing outside the database is read."""
from unittest.mock import patch

import pytest

from app.db import edge_filters
from tests.scraper.departure_reader_cases import GOMEZ, MODEL, TOAST, answered, leaves

pytestmark = pytest.mark.integration

SEC, TST, CIK = "sec-edgar", "sec:0001650164", "0001650164"
INDEX = "https://www.sec.gov/Archives/edgar/data/1650164/000165016426000123/0001650164-26-000123-index.htm"
FORM_3 = "https://www.sec.gov/Archives/edgar/data/1650164/000165016426000200/0001650164-26-000200-index.htm"
SUBMISSIONS = {"name": "Toast, Inc.", "filings": {"recent": {
    "form": ["4", "8-K"], "items": ["", "5.02"], "accessionNumber": ["0001650164-26-000200", "0001650164-26-000123"],
    "primaryDocument": ["f4.xml", "tost-20261028.htm"], "filingDate": ["2027-01-06", "2026-10-30"], "reportDate": ["2027-01-05", "2026-10-28"]}}}


@pytest.fixture
def toast(it_db, bucket, monkeypatch):
    """Gomez as Form 4 has them: three seats, one of them without a name of its own. The day is one between the announcement and the
    ends it names: by the real date the page leaves the seats out from 2026-12-31 on, since an end is reached on its own day."""
    monkeypatch.setattr(edge_filters, "today", lambda: "2026-11-02")
    it_db.run_command(f"CREATE (:Source {{id: '{SEC}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{TST}', name: 'Toast, Inc.', type: 'company', name_normalized: 'toast', sec_cik: '{CIK}'}})")
    it_db.run_command("CREATE (:Person {id: 'gomez', full_name: 'Elena Gomez'})")
    for role in ("CFO", "President", "Executive Adviser"):
        _seat(role)
    return it_db


def _seat(role, person="gomez", cites="u-form4", since="2021-05-01"):
    from app.scraper.sec_writer import _upsert_role_sec
    _upsert_role_sec(person, TST, role, SEC, since=since, source_url=cites, source_date="2026-05-20", filing_type="Form 4", read_from="field")


def _scrape(text=TOAST):
    """The pass over the seat holders of a scrape, with the 8-K at hand."""
    from app.scraper import runner_sec
    with patch("app.scraper.sec_client._submissions", return_value=SUBMISSIONS), \
         patch("app.scraper.sec_client._get_text", return_value=f"<p>Item 5.02 {text}</p><p>SIGNATURES</p>"), \
         patch("app.scraper.sec_insiders.fetch_insider_holding", return_value=None):
        runner_sec._seat_holders_pass(TST, CIK, "Toast, Inc.", None, SEC, [])


def _seats(db):
    return {r["role"]: (r["until"], r["cites"]) for r in db.run_command(
        "MATCH (:Person)-[r:HAS_ROLE]->(:Entity) RETURN r.role AS role, r.until AS until, r.until_source_url AS cites")}


def _claims(db):
    return {r["role"]: (r["until"], r["until_read_by_model"], r["until_read_from"], r["read_from"], r["read_by_model"]) for r in db.run_sql(
        "SELECT role, until, until_read_by_model, until_read_from, read_from, read_by_model FROM Claim WHERE kind = 'role'")}


def _keep(leaving=(), others=(), text=TOAST):
    from app.scraper import departure_reader as dr
    assert dr.SHELF.save(answered(text, "2026-10-28", leaving, others, company="Toast, Inc."))


def test_without_an_answer_our_own_reading_ends_the_seat(toast):
    _scrape()
    assert _seats(toast) == {"CFO": ("2027-01-01", INDEX), "President": (None, None), "Executive Adviser": (None, None)}
    assert _claims(toast)["CFO"] == ("2027-01-01", None, "narrative", "field", None)


def test_the_seats_end_as_the_model_read_it_and_the_claims_say_so(toast):
    _keep(GOMEZ, ["Michael Senno"])
    _scrape()
    assert _seats(toast) == {"CFO": ("2026-12-31", INDEX), "President": ("2026-12-31", INDEX), "Executive Adviser": ("2027-07-02", INDEX)}
    # who read the end, beside the appointment's own reading, which was a form's field
    assert _claims(toast) == {role: (day, MODEL, "narrative", "field", None)
                              for role, day in (("CFO", "2026-12-31"), ("President", "2026-12-31"), ("Executive Adviser", "2027-07-02"))}
    # nobody else came into the graph, though the answer names a successor
    assert toast.run_command("MATCH (p:Person) RETURN count(p) AS n")[0]["n"] == 1
    # and the same once more
    seats, claims = _seats(toast), _claims(toast)
    _scrape()
    assert (_seats(toast), _claims(toast)) == (seats, claims)


def test_the_page_says_it_at_the_company_and_at_the_person(toast):
    from app import profile
    _keep(GOMEZ[:1])
    _scrape()
    said = {"CFO": MODEL, "President": MODEL, "Executive Adviser": None}
    assert {e["role"]["role"]: e["role"]["until_read_by_model"] for e in profile.of_company(TST)["executives"]} == said
    assert {p["role"]["role"]: p["role"]["until_read_by_model"] for p in profile.of_person("gomez")["positions"]} == said
    # a day somebody else gave the seat since is not the model's
    toast.run_command("MATCH ()-[r:HAS_ROLE]->() WHERE r.role = 'CFO' SET r.until = '2026-11-30'")
    assert {p["role"]["role"]: p["role"]["until_read_by_model"] for p in profile.of_person("gomez")["positions"]} == {**said, "CFO": None}


def test_an_end_both_read_alike_does_not_say_so(toast):
    text = "Ms. Gomez as the Company’s Chief Financial Officer and the principal financial officer, effective January 1, 2027."
    _keep([leaves("Elena Gomez", "to succeed Ms. Gomez as the Company’s Chief Financial Officer", "January 1, 2027", ["Chief Financial Officer"])])
    assert text in TOAST
    _scrape()
    assert _claims(toast)["CFO"] == ("2027-01-01", None, "narrative", "field", None)


def test_who_stays_by_the_model_keeps_the_seat(toast):
    _keep(others=["Elena Gomez"])
    _scrape()
    assert {until for until, _ in _seats(toast).values()} == {None}


def test_a_post_the_graph_has_no_name_for_ends_however_it_is_worded(toast):
    """Who goes on in another such post: the seats that name what is given up, and none that is kept (findings item 486)."""
    text = "Effective November 30, 2026, Ms. Elena Gomez, Chief Accounting Officer and Controller, assumed the role of Controller and Treasurer."
    for role in ("SVP, Chief Accounting Officer", "Corporate Controller", "VP, Treasurer"):
        _seat(role)
    _keep([leaves("Elena Gomez", text, "November 30, 2026", ["Chief Accounting Officer and Controller"], ["Controller and Treasurer"])], text=text)
    _scrape(text)
    assert _seats(toast) == {"SVP, Chief Accounting Officer": ("2026-11-30", INDEX),
                             **dict.fromkeys(("CFO", "President", "Executive Adviser", "Corporate Controller", "VP, Treasurer"), (None, None))}


def test_a_later_insider_form_holds_the_seat_whoever_read_the_prose(toast):
    _keep(GOMEZ[:1])
    _seat("CFO", cites=FORM_3)
    _scrape()
    assert _seats(toast) == {"CFO": (None, None), "President": ("2026-12-31", INDEX), "Executive Adviser": (None, None)}


def test_reading_the_form_again_keeps_the_end_with_its_reader_and_a_new_spell_drops_both(toast):
    _keep(GOMEZ[:1])
    _scrape()
    _seat("President")
    assert _claims(toast)["President"][:2] == ("2026-12-31", MODEL)
    _seat("President", since="2028-03-01")
    assert _claims(toast)["President"][:2] == (None, None)


def test_a_source_that_never_stated_the_seat_says_who_read_its_end(toast):
    """The seat is Wikidata's: the 8-K gets a claim of its own, all of which the model read."""
    from app.scraper.runner import _upsert_role
    toast.run_command("CREATE (:Person {id: 'poe', full_name: 'Richard Poe'})")
    toast.run_command("CREATE (:Source {id: 'wikidata', name: 'Wikidata'})")
    _upsert_role("poe", TST, "Chairman", "wikidata", since="2020-01-01", source_url="https://www.wikidata.org/wiki/Q1")
    from app.scraper import sec_writer
    assert sec_writer._close_role_sec("poe", TST, "2026-12-31", role="Chairman", source_id=SEC, source_url=INDEX, filing_type="8-K",
                                      read_from="narrative", read_by_model=MODEL) == 1
    rows = {r["source_id"]: (r["until"], r["until_read_by_model"], r["read_by_model"]) for r in toast.run_sql(
        "SELECT source_id, until, until_read_by_model, read_by_model FROM Claim WHERE from_id = 'poe'")}
    assert rows[SEC] == ("2026-12-31", MODEL, MODEL) and rows["wikidata"][1:] == (None, None)


def test_the_companies_asked_about_are_those_with_a_seat_ended_ones_too(toast):
    from app.scraper import departure_reader_ask as ask
    for eid, cik in (("e2", "'0000000022'"), ("e3", "null"), ("e4", "'0000000044'")):
        toast.run_command(f"CREATE (:Entity {{id: '{eid}', name: 'Example {eid}', type: 'company', name_normalized: '{eid}', sec_cik: {cik}}})")
    for pid, name, eid, until in (("p2", "Jane Roe", "e2", "'2020-01-01'"), ("p3", "John Doe", "e3", "null")):
        toast.run_command(f"CREATE (:Person {{id: '{pid}', full_name: '{name}'}})")
        toast.run_command(f"MATCH (p:Person {{id: '{pid}'}}), (e:Entity {{id: '{eid}'}}) CREATE (p)-[:HAS_ROLE {{role: 'Director', until: {until}}}]->(e)")
    assert ask._companies(None) == [{"cik": "0000000022", "name": "Example e2", "people": ["Jane Roe"]},
                                    {"cik": CIK, "name": "Toast, Inc.", "people": ["Elena Gomez"]}]
    assert [c["cik"] for c in ask._companies("TOAST")] == [c["cik"] for c in ask._companies(TST)] == [CIK]


def test_nothing_is_written_that_the_schema_does_not_know(toast):
    from app.db.schema import undeclared_properties
    _keep(GOMEZ)
    _scrape()
    assert undeclared_properties() == {}
