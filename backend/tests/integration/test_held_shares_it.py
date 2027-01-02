"""The issued shares among a 13D/G's count (findings item 253, option B),
against a real ArcadeDB: the writer sets and clears them with the statement,
the filer side keeps what the issuer side knew, and the company's profile shows
each holder as filed while it adds up what is held. Wolfspeed's numbers."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.scraper import statement_explanations
from tests.scraper.group_history_docs import party, schedule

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
        "r.held_shares AS held, r.held_percent AS held_pct, r.held_day AS day, r.held_url AS url, r.filed_held_shares AS own, r.counts_unissued AS unissued",
        {"a": owner, "b": WOLF})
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


def test_whether_the_count_may_hold_shares_still_to_be_issued_goes_with_the_statement(it_db):
    """Findings item 252: written on both sides, and gone with the next statement that says nothing of the kind."""
    from app.scraper.sec_writer import upsert_filer_holding
    _seed(it_db)
    _write(counts_unissued=True)
    assert _edge(it_db)["unissued"] is True
    holding = {"ownership_type": "controlling", "file_date": "2026-05-11", "stake_percent": 39.9, "shares": 18_745_855,
               "share_class": "Common Stock", "filing_type": "13G/A", "source_url": URL}
    upsert_filer_holding(REA, WOLF, SID, {**holding, "counts_unissued": True})
    assert _edge(it_db)["unissued"] is True
    newer = {**holding, "source_url": URL.replace("054624", "060001"), "file_date": "2026-08-11"}
    upsert_filer_holding(REA, WOLF, SID, newer)
    assert _edge(it_db)["unissued"] is None
    _write(url=newer["source_url"], filed="2026-08-11")
    assert _edge(it_db)["unissued"] is None


def test_what_the_holders_list_says_stays_beside_the_same_statement(it_db):
    """`own_lists` puts it there once a night at most, and a company is read whenever somebody asks for it."""
    from app.scraper.sec_writer import upsert_filer_holding
    _seed(it_db)
    _write(counts_unissued=True)
    by_list = (16_000_000, 29.86, "2026-09-30", "https://www.sec.gov/list")

    def listed(day="2026-09-30"):
        it_db.run_command("MATCH ()-[r:OWNS]->() SET r.held_shares = $s, r.held_percent = $p, r.held_day = $d, r.held_url = $u",
                          {**dict(zip("spdu", by_list)), "d": day})

    def held():
        e = _edge(it_db)
        return e["held"], e["held_pct"], e["day"], e["url"]

    listed()
    _write(counts_unissued=True)
    assert held() == by_list
    upsert_filer_holding(REA, WOLF, SID, {
        "ownership_type": "controlling", "file_date": "2026-05-11", "stake_percent": 39.9, "shares": 18_745_855, "share_class": "Common Stock",
        "filing_type": "13G/A", "source_url": URL, "counts_unissued": True})
    assert held() == by_list
    own = {"held_shares": 16_852_372, "held_percent": 31.4516}                         # the statement's own words have been read since
    for _ in range(2):
        _write(counts_unissued=True, **own)
        assert (held(), _edge(it_db)["own"]) == (by_list, 16_852_372)                  # … and the list is of a later day (findings item 491)
    listed(day="2026-03-31")
    _write(counts_unissued=True, **own)
    assert (held(), _edge(it_db)["own"]) == ((16_852_372, 31.4516, None, None), None)
    listed()
    _write(pct=38.0, shares=18_000_000, url=URL.replace("054624", "060001"), filed="2026-08-11", counts_unissued=True)
    assert held() == (None,) * 4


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


# ── what the parties of a joint 13D hold (findings item 491) ─────────────────

COMPANY, PEOPLE = "Example Equity II, LLC", "Jane Roe"
TOTAL = "Percentage ownership is calculated based on (i) 708,551,189 Shares outstanding"
TO_COME = "394,218,132 Shares issuable upon conversion of all outstanding Preferred Stock and exercise of the Warrants"
ANSWER = {"counts_unissued": "yes", "held": 0, "unissued": 394_218_132, "capped": False, "other_class": False, "stated_total": 708_551_189,
          "quote_held": "", "quote_unissued": TO_COME, "quote_total": TOTAL, "quote_reason": None}


def _write_joint(answers):
    """A joint 13D with QXO's numbers, read as EDGAR serves it and written as the issuer's scrape does;
    ``answers``: what a model said of its explanation, as the bucket keeps it."""
    from app.scraper import ownership_filings, sec_13dg, sec_client
    item_5 = f"<item5><percentageOfClassSecurities>{TOTAL} plus (ii) {TO_COME} by the Reporting Persons.</percentageOfClassSecurities></item5>"
    doc = schedule("0001999001", party(COMPANY, "0001999001", "OO", 394_218_132, 35.7), party(PEOPLE, None, "IN", 395_600_215, 35.9),
                   issuer=WOLF[4:], issuer_name="Wolfspeed, Inc.").replace("</items1To7>", f"{item_5}</items1To7>")
    asked = [{"model": "claude-opus-5-6", "prompt_version": statement_explanations.PROMPT_VERSION, "answer": a} for a in answers]
    with patch.object(sec_client, "_get_text", return_value=doc), patch.object(sec_client, "_submissions", return_value={}), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None), \
         patch.object(statement_explanations, "keep", side_effect=lambda case: {**case, "answers": asked}), \
         patch("app.scraper.sec_lookup._exact_name_registrant", return_value=None), patch("app.scraper.sec_names.lists_exactly", return_value=None):
        found = sec_13dg.fetch_ownership_filings("Wolfspeed, Inc.", WOLF[4:], entries=[
            {"form_type": "SCHEDULE 13D/A", "file_date": "2026-04-18", "accession": "0001999001-26-000011", "index_url": URL.replace("054624", "080001")}])
        ownership_filings._write_ownership_filings(WOLF, "Wolfspeed, Inc.", found, SID, [])


def _joint(it_db):
    [row] = it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity {id: $b}) RETURN r.bloc_percent AS bloc, r.shares AS shares, "
                              "r.held_shares AS held, r.held_percent AS held_pct, r.counts_unissued AS unissued", {"b": WOLF})
    return row


def test_a_joint_statements_line_is_added_with_what_its_parties_hold(it_db):
    """The company's preferred stock and warrants are nobody's shares yet; 1,382,083 of the 395,600,215 are the chairman's own."""
    from app.routers.search import get_full_profile
    _seed(it_db)
    _write(owner=TROWE, pct=10.0, shares=70_855_000, url=URL.replace("054624", "070002"))

    def summed():
        p = get_full_profile(WOLF)
        [line] = [o["relationship"]["views"] for o in p["owners"] if o["owner"]["type"] == "voting_group"]
        return ({v: line[v].get("held") for v in line}, {v: (s["disclosed_pct"], s["held_owners"], s["unissued_owners"])
                                                         for v, s in p["ownership"]["views"].items()})
    _write_joint([])                                              # nobody has been asked: as filed
    assert _joint(it_db) == {"bloc": 35.9, "shares": 395_600_215, "held": None, "held_pct": None, "unissued": True}
    assert summed() == ({"ownership": None, "voting": None}, {"ownership": (45.9, 0, 1), "voting": (45.9, 0, 1)})
    _write_joint([ANSWER])                                        # … and the same statement once the answer is there
    edge = _joint(it_db)
    assert (edge["bloc"], edge["shares"], edge["held"]) == (35.9, 395_600_215, 1_382_083)
    assert edge["held_pct"] == pytest.approx(0.1953, abs=0.0002)
    held, sums = summed()
    assert held["ownership"] == held["voting"] == {"pct": edge["held_pct"], "shares": 1_382_083}
    assert sums == {v: (pytest.approx(10.1953, abs=0.0002), 1, 0) for v in ("ownership", "voting")}
