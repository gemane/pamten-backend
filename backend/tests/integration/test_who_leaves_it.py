"""An 8-K's Item 5.02 ends the seats of who leaves, and of nobody else it names
(findings item 471): EDGAR's index and the 8-K's own sentences through the pass
over the seat holders into the graph."""
import pytest

from app.scraper import graph_writer, runner_sec, sec_client, sec_insiders
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE
from app.scraper.sec_writer import _close_role_sec, _upsert_role_sec

pytestmark = pytest.mark.integration

CENTURY = ("On June 1, 2021, Century Aluminum Company (the “Company”) announced that its Board of Directors appointed Jesse E. Gary as "
           "President and Chief Executive Officer of the Company, effective July 1, 2021. Mr. Gary, age 41, will succeed Michael Bless, "
           "who will step down as President and Chief Executive Officer of the Company effective June 30, 2021, but will remain with the "
           "Company through March 31, 2022 to support the leadership transition.")
OCCIDENTAL = ("On April 30, 2026, Vicki Hollub, President and Chief Executive Officer (“CEO”) of Occidental Petroleum Corporation "
              "(“Occidental”), informed the Board of Directors of Occidental (the “Board”) of her decision to retire, effective as of June 1, "
              "2026 (the “Transition Date”). Following her retirement as President and CEO, Ms. Hollub will continue to serve as a member of "
              "the Board.")
WENDYS = "On July 31, 2026, Kenneth M. Cook departed the Company."


@pytest.fixture
def source(it_db):
    it_db.run_command("CREATE (:Entity {id: 'co', name: 'co', name_normalized: 'co', search_text: 'co', type: 'company'})")
    return graph_writer._ensure_source("SEC EDGAR", "https://www.sec.gov", 98, "regulator")


@pytest.fixture
def edgar(monkeypatch):
    """The company's index at EDGAR, newest first: (form, the day it is about, the text of Item 5.02 or None)."""
    def filed(company, *filings):
        n = len(filings)
        recent = {"form": [f[0] for f in filings], "items": ["5.02" if f[2] else "" for f in filings],
                  "accessionNumber": [f"0000000001-26-{n - i:06d}" for i in range(n)], "primaryDocument": [f"{n - i}.htm" for i in range(n)],
                  "reportDate": [f[1] for f in filings], "filingDate": [f[1] for f in filings]}
        texts = {f"{n - i}.htm": f[2] for i, f in enumerate(filings)}
        monkeypatch.setattr(sec_client, "_get", lambda url, params=None: {"name": company, "filings": {"recent": recent}})
        monkeypatch.setattr(sec_client, "_get_text", lambda url, params=None:
                            f"<p>Item 5.02 Departure of Directors or Certain Officers. {texts[url.split('/')[-1]]}</p><p>SIGNATURE</p>")
        monkeypatch.setattr(sec_insiders, "fetch_insider_holding", lambda *a, **k: None)
        return [sec_client._filing_index_url("1", acc) for acc in recent["accessionNumber"]]
    return filed


def _person(it_db, key, name):
    it_db.run_command("CREATE (:Person {id: $id, full_name: $name, search_text: $name})", {"id": key, "name": name})


def _seats(it_db):
    return {(r["who"], r["role"]): r["until"] for r in it_db.run_command(
        "MATCH (p:Person)-[r:HAS_ROLE]->(:Entity {id: 'co'}) RETURN p.id AS who, r.role AS role, r.until AS until")}


def _read_the_8ks(source, role_holders=None):
    scraped = []
    runner_sec._seat_holders_pass("co", "1", "co", None, source, scraped, role_holders)
    return [(s["name"], s["role"]) for s in scraped]


def test_the_successor_keeps_the_seat(it_db, source, edgar):
    _person(it_db, "gary", "Jesse E Gary")
    _person(it_db, "bless", "Michael A Bless")
    _upsert_role_sec("gary", "co", "CEO", source, source_url="form4-gary")
    _upsert_role_sec("bless", "co", "CEO", source, source_url="form4-bless")
    _upsert_role_sec("bless", "co", "Director", source, source_url="form4-bless")
    edgar("CENTURY ALUMINUM CO", ("8-K", "2021-06-01", CENTURY))
    assert _read_the_8ks(source) == [("Michael A Bless", "departed CEO")]
    assert _seats(it_db) == {("gary", "CEO"): None, ("bless", "CEO"): "2021-06-30", ("bless", "Director"): None}


def test_who_retires_and_stays_on_the_board(it_db, source, edgar):
    """The seats Wikidata and a register stated end by the same 8-K; the one on the board does not."""
    _person(it_db, "hollub", "Vicki A. Hollub")
    for role in ("President", "SVP, Oil", "Director", "Vice Chairman"):
        _upsert_role_sec("hollub", "co", role, source, source_url="form4-of-may")
    graph_writer._upsert_role("hollub", "co", "Chief Executive Officer", "wikidata", source_url="https://www.wikidata.org/wiki/Q1")
    edgar("OCCIDENTAL PETROLEUM CORP /DE/", ("8-K", "2026-04-30", OCCIDENTAL))
    _read_the_8ks(source)
    seats = {role: until for (_, role), until in _seats(it_db).items()}
    assert seats.pop("Director") is None and seats.pop("Vice Chairman") is None
    assert len(seats) == 3 and set(seats.values()) == {"2026-06-01"}


def test_a_report_about_a_later_day_holds_the_seat_it_is_cited_by(it_db, source, edgar):
    """Wendy's Kenneth Cook left on July 31: a Form 4 about August would say the
    prose was misread. The seat no such form is cited by ends — in the scrape
    itself as in the pass after the knowledge bases, which names no holders."""
    _person(it_db, "cook", "Kenneth M. Cook")
    later, _, before = edgar("Wendy's Co", ("4", "2026-08-15", None), ("8-K", "2026-07-31", WENDYS), ("4", "2026-07-31", None))
    _upsert_role_sec("cook", "co", "CFO", source, source_url=later)
    _upsert_role_sec("cook", "co", "Director", source, source_url=before)
    graph_writer._upsert_role("cook", "co", "Treasurer", "wikidata", source_url="https://www.wikidata.org/wiki/Q1")
    for holders in ({"Kenneth M. Cook": "cook"}, None):
        _read_the_8ks(source, holders)
        assert _seats(it_db) == {("cook", "CFO"): None, ("cook", "Director"): "2026-07-31", ("cook", "Treasurer"): "2026-07-31"}
    # a rebuild and an update say the same of a seat somebody else has drawn since
    it_db.run_command("MATCH (:Person {id: 'cook'})-[r:HAS_ROLE {role: 'CFO'}]->(:Entity {id: 'co'}) SET r.source_url = $u", {"u": before})
    _read_the_8ks(source)
    assert _seats(it_db)[("cook", "CFO")] == "2026-07-31"


@pytest.mark.parametrize("role, ended", [
    ("CEO", {"CEO"}),
    ("Director", {"Director"}),
    (OTHER_OFFICE, {"SVP, Finance", "Interim CFO"}),
    (EVERY_OFFICE, {"CEO", "SVP, Finance", "Interim CFO"}),
    (None, {"CEO", "SVP, Finance", "Interim CFO", "Director", "Chairman"}),
])
def test_which_seats_a_departure_ends(it_db, source, role, ended):
    _person(it_db, "doe", "Jane Doe")
    for seat in ("CEO", "SVP, Finance", "Interim CFO", "Director", "Chairman", "Founder"):
        _upsert_role_sec("doe", "co", seat, source, source_url="u")
    assert _close_role_sec("doe", "co", "2026-05-01", role=role, source_id=source, source_url="8k") == len(ended)
    assert {seat for (_, seat), until in _seats(it_db).items() if until == "2026-05-01"} == ended
    # and the claim of each, no other
    claims = it_db.run_sql("SELECT role, until FROM Claim WHERE kind = 'role' AND until = '2026-05-01'")
    assert sorted(c["role"] for c in claims) == sorted(ended)


def test_the_seat_that_begins_on_the_day_is_the_new_one(it_db, source):
    _person(it_db, "doe", "Jane Doe")
    _upsert_role_sec("doe", "co", "President", source, since="2020-01-01")
    _upsert_role_sec("doe", "co", "CEO", source, since="2026-05-01")
    assert _close_role_sec("doe", "co", "2026-05-01", source_id=source, source_url="8k") == 1
    assert _seats(it_db) == {("doe", "President"): "2026-05-01", ("doe", "CEO"): None}
