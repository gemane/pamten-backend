"""A percentage stated as a ceiling — "Less than 5%" (findings item 291),
against a real ArcadeDB: the SEC writer stores the word on the holding and on
its claim, the next statement writes its own, the stake history keeps it on
the row, the timeline tells the drop below 5 %, and the company's profile
lists the holder without adding the ceiling up."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.db.arcadedb import run_sql

pytestmark = pytest.mark.integration

POOL, WANGER, OTHER = "sec:0000945841", "sec:0001019967", "sec:0000102909"
SID = "sec-edgar"
URL = "https://www.sec.gov/Archives/edgar/data/945841/000119312515041111/0001193125-15-041111-index.htm"


@pytest.fixture(autouse=True)
def _enabled():
    # … in the year of the statements: a 13G/A of 2015 is dimmed when it is written today (findings item 478)
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.sec_writer.today", lambda: "2015-12-31"):
        yield


@pytest.fixture
def it_client(it_db):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def _seed(it_db):
    for eid, name in ((POOL, "POOL CORP"), (WANGER, "Columbia Wanger Asset Management, LLC"), (OTHER, "Vanguard Group Inc")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $name, name_normalized: $n, type: 'company', search_text: $name})",
                          {"id": eid, "name": name, "n": name.lower()})
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")


def _write(pct, bound=False, filed="2015-02-10", n="041111", owner=WANGER, **kw):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=POOL, source_id=SID, ownership_type="minority", file_date=filed,
                     stake_percent=pct, stake_is_upper_bound=bound, filing_type="13G/A", share_class="Common Stock",
                     source_url=URL.replace("041111", n), **kw)


def _edge(it_db, owner=WANGER):
    [row] = it_db.run_command("MATCH (:Entity {id: $a})-[r:OWNS]->(:Entity {id: $b}) "
                              "RETURN r.stake_percent AS p, r.stake_is_upper_bound AS ub", {"a": owner, "b": POOL})
    return row["p"], row["ub"]


def _claim():
    [row] = run_sql("SELECT stake_percent, stake_is_upper_bound FROM Claim WHERE from_id = :a AND to_id = :b",
                    {"a": WANGER, "b": POOL})
    return row["stake_percent"], row.get("stake_is_upper_bound")


def test_the_writer_stores_the_word_on_the_holding_and_its_claim(it_db):
    _seed(it_db)
    _write(5.0, bound=True)
    assert _edge(it_db) == (5.0, True)
    assert _claim() == (5.0, True)


def test_a_figure_is_stored_without_it(it_db):
    _seed(it_db)
    _write(5.0)
    assert _edge(it_db) == (5.0, None)
    assert _claim() == (5.0, None)


def test_the_next_statement_writes_its_own_word(it_db):
    _seed(it_db)
    _write(7.3, filed="2014-02-11", n="030001")
    _write(5.0, bound=True)                                   # an update of the stored edge sets it …
    assert _edge(it_db) == (5.0, True) and _claim() == (5.0, True)
    _write(6.1, filed="2016-02-10", n="050001")               # … and one with a figure clears it
    assert _edge(it_db) == (6.1, None) and _claim() == (6.1, None)


def test_the_history_keeps_the_word_and_the_timeline_tells_the_drop(it_db, it_client):
    from app.stake_history import history_for_pair
    _seed(it_db)
    _write(7.3, filed="2014-02-11", n="030001")
    _write(5.0, bound=True)
    rows = history_for_pair(WANGER, POOL)                     # newest first
    assert [(r["stake_percent"], r["previous_percent"], r["stake_is_upper_bound"]) for r in rows] == [
        (5.0, 7.3, True), (7.3, None, None)]
    events = [e for e in it_client.get(f"/v1/relationships/history/{POOL}").json() if e["kind"].startswith("stake_")]
    assert [(e["kind"], e["since"], e["stake_percent"], e["stake_is_upper_bound"], e["previous_percent"])
            for e in events] == [("stake_dropped", "2015-02-10", 5.0, True, 7.3)]


def test_five_percent_as_a_figure_is_no_drop(it_db, it_client):
    _seed(it_db)
    _write(7.3, filed="2014-02-11", n="030001")
    _write(5.0)
    events = [e for e in it_client.get(f"/v1/relationships/history/{POOL}").json() if e["kind"].startswith("stake_")]
    assert events == []


def test_the_profile_lists_the_holder_and_adds_up_the_others(it_db):
    from app.routers.search import get_full_profile
    _seed(it_db)
    _write(5.0, bound=True)
    _write(9.0, owner=OTHER, n="041222")
    profile = get_full_profile(POOL)
    said = {o["owner"]["id"]: (o["relationship"]["stake_percent"], o["relationship"].get("stake_is_upper_bound"))
            for o in profile["owners"]}
    assert said == {WANGER: (5.0, True), OTHER: (9.0, None)}
    own = profile["ownership"]
    assert (own["disclosed_pct"], own["upper_bound_owners"], own["free_float_pct"]) == (9.0, 1, 86.0)
