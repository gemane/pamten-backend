"""A statement whose count and percent cannot both be true (findings item
289), against a real ArcadeDB: the SEC writer stores the mark on the holding,
a filer-side write of the same statement keeps it, the next statement writes
its own verdict, and the company's profile lists the holder without adding
its percent up."""
from unittest.mock import patch

import pytest

from app.config import settings

pytestmark = pytest.mark.integration

KHC, LINK, BRK = "sec:0001637459", "sec:0001652795", "sec:0001067983"
SID = "sec-edgar"
URL = "https://www.sec.gov/Archives/edgar/data/1637459/000165279526000006/0001652795-26-000006-index.htm"


@pytest.fixture(autouse=True)
def _enabled():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        yield


def _seed(it_db):
    for eid, name in ((KHC, "Kraft Heinz Co"), (LINK, "Link Co"), (BRK, "Berkshire Hathaway Inc")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $name, name_normalized: $n, type: 'company', search_text: $name})",
                          {"id": eid, "name": name, "n": name.lower()})
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")


def _write(pct=10.0, shares=1, mark=False, filed="2026-04-03", n="000006", owner=LINK, **kw):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=KHC, source_id=SID, ownership_type="minority", file_date=filed,
                     stake_percent=pct, shares=shares, count_contradicts_percent=mark, filing_type="13D",
                     share_class="Common Stock", source_url=URL.replace("000006", n), **kw)


def _edge(it_db, owner=LINK):
    [row] = it_db.run_command("MATCH (:Entity {id: $a})-[r:OWNS]->(:Entity {id: $b}) "
                              "RETURN r.stake_percent AS p, r.shares AS sh, r.count_contradicts_percent AS m",
                              {"a": owner, "b": KHC})
    return row["p"], row["sh"], row["m"]


def test_the_writer_stores_the_mark_and_the_numbers_as_filed(it_db):
    _seed(it_db)
    _write(mark=True)
    assert _edge(it_db) == (10.0, 1, True)


def test_numbers_that_agree_are_stored_without_it(it_db):
    _seed(it_db)
    _write()
    assert _edge(it_db) == (10.0, 1, None)


def test_a_later_write_of_the_same_statement_keeps_the_mark(it_db):
    _seed(it_db)
    _write(mark=True)                                   # the issuer's scrape: its count and a second holder
    _write(filed_figure_only=True)                      # the holder's own scrape of the same statement
    assert _edge(it_db) == (10.0, 1, True)
    _write()                                            # the table pass, which read a handful of statements
    assert _edge(it_db) == (10.0, 1, True)


def test_another_statement_or_another_count_gets_its_own_verdict(it_db):
    _seed(it_db)
    _write(mark=True)
    _write(pct=10.0, shares=118_300_000, filed="2026-05-04", n="000009", filed_figure_only=True)   # an amendment
    assert _edge(it_db) == (10.0, 118_300_000, None)
    _write(mark=True, filed="2026-06-01", n="000011")
    assert _edge(it_db) == (10.0, 1, True)                                                         # an update sets it
    _write(filed="2026-06-15", n="000013")                                                         # the same count, filed anew
    assert _edge(it_db) == (10.0, 1, None)
    _write(mark=True, filed="2026-06-01", n="000011")
    _write(shares=2, filed="2026-06-01", n="000011")                                               # another count
    assert _edge(it_db)[2] is None


def test_an_exit_carries_none(it_db):
    _seed(it_db)
    _write(mark=True)
    _write(pct=0.0, shares=0, filed="2026-07-01", n="000012", until="2026-07-01")
    rows = it_db.run_command("MATCH (:Entity {id: $a})-[r:OWNS]->(:Entity {id: $b}) "
                             "RETURN r.until AS u, r.count_contradicts_percent AS m", {"a": LINK, "b": KHC})
    assert [(r["u"], r["m"]) for r in rows] == [("2026-07-01", None)]


def test_the_profile_lists_the_holder_and_adds_up_the_others(it_db):
    from app.routers.search import get_full_profile
    _seed(it_db)
    _write(mark=True)
    _write(pct=27.5, shares=325_634_818, owner=BRK, n="000777")
    profile = get_full_profile(KHC)
    said = {o["owner"]["id"]: (o["relationship"]["stake_percent"], o["relationship"].get("count_contradicts_percent"))
            for o in profile["owners"]}
    assert said == {LINK: (10.0, True), BRK: (27.5, None)}
    own = profile["ownership"]
    assert (own["disclosed_pct"], own["contradicted_owners"], own["free_float_pct"]) == (27.5, 1, 72.5)
