"""The issued shares among a 13D/G's count (findings item 253, option B),
against a real ArcadeDB: the writer sets and clears them with the statement,
the filer side keeps what the issuer side knew, and the company's profile shows
each holder as filed while it adds up what is held. Wolfspeed's numbers."""
from unittest.mock import patch

import pytest

from app.config import settings

pytestmark = pytest.mark.integration

WOLF, REA, TROWE = "sec:0000895419", "sec:0000703361", "sec:0001113169"
SID = "sec-edgar"
URL = "https://www.sec.gov/Archives/edgar/data/895419/000121390026054624/0001213900-26-054624-index.htm"


@pytest.fixture(autouse=True)
def _enabled():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        yield


def _seed(it_db):
    for eid, name in ((WOLF, "Wolfspeed, Inc."), (REA, "Renesas Electronics America Inc."), (TROWE, "T. Rowe Price Associates")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")


def _write(owner=REA, pct=39.9, shares=18_745_855, url=URL, filed="2026-05-11", **more):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=WOLF, source_id=SID, ownership_type="controlling", file_date=filed,
                     stake_percent=pct, shares=shares, share_class="Common Stock", filing_type="13G/A",
                     source_url=url, **more)


def _edge(it_db, owner=REA):
    [row] = it_db.run_command(
        "MATCH (:Entity {id: $a})-[r:OWNS]->(:Entity {id: $b}) RETURN r.stake_percent AS pct, r.shares AS shares, "
        "r.held_shares AS held, r.held_percent AS held_pct", {"a": owner, "b": WOLF})
    return row


def test_the_statement_writes_its_held_shares_and_the_next_one_clears_them(it_db):
    _seed(it_db)
    _write(held_shares=16_852_372, held_percent=31.4516)
    e = _edge(it_db)
    assert (e["pct"], e["held"], e["held_pct"]) == (39.9, 16_852_372, 31.4516)
    # an amendment nobody has read the explanation of: what the old one held says nothing about it
    _write(pct=38.0, shares=18_000_000, url=URL.replace("054624", "060001"), filed="2026-08-11")
    e = _edge(it_db)
    assert (e["pct"], e["held"], e["held_pct"]) == (38.0, None, None)


def test_a_first_write_carries_them_too(it_db):
    _seed(it_db)
    _write(held_shares=0, held_percent=None)                      # all of the count is still to be issued
    e = _edge(it_db)
    assert (e["held"], e["held_pct"]) == (0, None)


def test_the_filer_side_keeps_the_percent_against_the_newest_total(it_db):
    """The issuer side knows the class's newest total (31.45 %); the filer side
    reads the one statement and knows its own (37.38 %) — the same statement
    and counts keep the issuer side's, as the restated stake is kept (item 208)."""
    _seed(it_db)
    _write(held_shares=16_852_372, held_percent=31.4516)
    _write(held_shares=16_852_372, held_percent=37.3761, filed_figure_only=True)
    assert _edge(it_db)["held_pct"] == 31.4516
    # another split of the same count is another reading: written as read
    _write(held_shares=16_000_000, held_percent=35.4863, filed_figure_only=True)
    e = _edge(it_db)
    assert (e["held"], e["held_pct"]) == (16_000_000, 35.4863)


def test_the_profile_shows_the_filed_percent_and_adds_up_what_is_held(it_db):
    from app.routers.search import get_full_profile
    _seed(it_db)
    _write(held_shares=16_852_372, held_percent=31.4516)
    _write(owner=TROWE, pct=65.0, shares=34_828_000, url=URL.replace("054624", "070002"))
    p = get_full_profile(WOLF)
    rel = next(o for o in p["owners"] if o["owner"]["id"] == REA)["relationship"]
    assert rel["stake_percent"] == 39.9
    assert rel["views"]["ownership"] == {"pct": 39.9, "basis": "filed", "type": "controlling",
                                         "held": {"pct": 31.4516, "shares": 16_852_372}}
    own = p["ownership"]
    assert (own["disclosed_pct"], own["exceeds_100"]) == (104.9, True)                 # as filed
    held = own["views"]["ownership"]
    assert (held["disclosed_pct"], held["exceeds_100"], held["held_owners"]) == (96.4516, False, 1)


def test_the_holders_own_scrape_writes_them_and_does_not_take_the_issuers_off(it_db):
    """Findings item 261: a holding written by the holder's scrape alone had no
    held shares, and one written after its issuer's lost them."""
    from app.scraper.sec_writer import upsert_filer_holding
    _seed(it_db)
    holding = {"ownership_type": "controlling", "file_date": "2026-05-11", "stake_percent": 39.9, "shares": 18_745_855,
               "share_class": "Common Stock", "filing_type": "13G/A", "source_url": URL,
               "held_shares": 16_852_372, "held_percent": 37.3761}
    upsert_filer_holding(REA, WOLF, SID, holding)                 # nobody scraped the issuer
    e = _edge(it_db)
    assert (e["held"], e["held_pct"]) == (16_852_372, 37.3761)
    _write(held_shares=16_852_372, held_percent=31.4516)          # the issuer's scrape: against the newest total
    upsert_filer_holding(REA, WOLF, SID, holding)                 # … and the holder's again
    e = _edge(it_db)
    assert (e["held"], e["held_pct"]) == (16_852_372, 31.4516)
