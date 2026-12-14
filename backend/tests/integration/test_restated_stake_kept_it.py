"""Real-ArcadeDB tests for findings item 208: a filer-side write of the SAME
statement keeps the stake the issuer side restated against a newer total.

Berkshire's 13G/A on Lennar (0001193125-26-417254): 26,034,436 shares, filed
12.5 %, restated by Lennar's scrape to 12.3709 % of the 2026-11-16 total.
Berkshire's own scrape wrote 12.5 % back, the next table pass 12.3709 % again,
and every turn was a StakeHistory row — two of them identical in one rebuild.
"""
import pytest

from app.db.arcadedb import run_sql
from app.scraper.sec_writer import _upsert_owns_sec

pytestmark = pytest.mark.integration

ISSUER_URL = "https://www.sec.gov/Archives/edgar/data/920760/000119312526417254/0001193125-26-417254-index.htm"
FILER_URL = "https://www.sec.gov/Archives/edgar/data/1067983/000119312526417254/0001193125-26-417254-index.htm"
NEWER_URL = "https://www.sec.gov/Archives/edgar/data/1067983/000119312527000001/0001193125-27-000001-index.htm"
SHARES = 26034436


def _entity(it_db, eid: str, name: str) -> None:
    it_db.run_command("CREATE (e:Entity {id: $id, name: $name, name_normalized: $n, type: 'company', "
                      "search_text: $name})", {"id": eid, "name": name, "n": name.lower()})


@pytest.fixture
def pair(it_db):
    _entity(it_db, "brk", "Berkshire Hathaway Inc")
    _entity(it_db, "len", "Lennar Corp")
    # the issuer side: the statement re-divided by Lennar's newest total
    _upsert_owns_sec(owner_id="brk", owned_id="len", source_id="sec-edgar", ownership_type="minority",
                     file_date="2026-11-14", stake_percent=12.3709, source_url=ISSUER_URL,
                     shares=SHARES, shares_outstanding=210448940, denominator_date="2026-11-16",
                     filing_type="13G/A", event_date="2026-09-30")
    return "brk", "len"


def _edge() -> dict:
    rows = run_sql("SELECT stake_percent, filed_stake_percent, shares_outstanding, denominator_date, source_url FROM OWNS "
                   "WHERE @out.id = 'brk' AND @in.id = 'len' AND until IS NULL")
    assert len(rows) == 1
    return rows[0]


def _filer_side(**over) -> None:
    kw = dict(owner_id="brk", owned_id="len", source_id="sec-edgar", ownership_type="minority",
              file_date="2026-11-14", stake_percent=12.5, source_url=FILER_URL, shares=SHARES,
              shares_outstanding=208275000, filing_type="13G/A", event_date="2026-09-30",
              filed_figure_only=True)
    kw.update(over)
    _upsert_owns_sec(**kw)


def test_the_filer_side_keeps_the_restatement_of_the_same_statement(pair):
    _filer_side()
    e = _edge()
    assert (e["stake_percent"], e["shares_outstanding"], e["denominator_date"]) == (12.3709, 210448940, "2026-11-16")
    claim = run_sql("SELECT stake_percent, denominator_date FROM Claim WHERE from_id = 'brk' AND to_id = 'len'")
    assert [(c["stake_percent"], c["denominator_date"]) for c in claim] == [(12.3709, "2026-11-16")]
    # the issuer side writes it again: no turn, no history row
    _upsert_owns_sec(owner_id="brk", owned_id="len", source_id="sec-edgar", ownership_type="minority",
                     file_date="2026-11-14", stake_percent=12.3709, source_url=ISSUER_URL,
                     shares=SHARES, shares_outstanding=210448940, denominator_date="2026-11-16",
                     filing_type="13G/A", event_date="2026-09-30")
    assert run_sql("SELECT FROM StakeHistory") == []


def test_a_newer_statement_is_written(pair):
    _filer_side(stake_percent=13.1, source_url=NEWER_URL, shares=27500000, file_date="2027-01-05")
    e = _edge()
    assert e["stake_percent"] == 13.1 and e["denominator_date"] is None


def test_another_count_of_the_same_statement_is_written(pair):
    _filer_side(shares=SHARES + 1000)
    assert _edge()["stake_percent"] == 12.5


def test_the_issuer_sides_own_verdict_is_written(pair):
    # the issuer side decides the statement needs no restating any more (it is
    # the newest of its class now, or the rule changed): its figure stands
    _filer_side(filed_figure_only=False)
    e = _edge()
    assert e["stake_percent"] == 12.5 and e["denominator_date"] is None


def test_a_newer_statement_of_the_same_count_is_written(pair):
    # an amendment that holds the same shares is still a new statement: its own figure
    _filer_side(stake_percent=12.4, source_url=NEWER_URL, file_date="2027-01-05")
    e = _edge()
    assert e["stake_percent"] == 12.4 and e["denominator_date"] is None


# ── The filed and the recalculated number, in either order (findings item 213) ──

def _issuer_side() -> None:
    _upsert_owns_sec(owner_id="brk", owned_id="len", source_id="sec-edgar", ownership_type="minority",
                     file_date="2026-11-14", stake_percent=12.3709, source_url=ISSUER_URL,
                     shares=SHARES, shares_outstanding=210448940, denominator_date="2026-11-16",
                     filing_type="13G/A", event_date="2026-09-30", share_class="Class A Common Stock",
                     filed_stake_percent=12.5)


def _history() -> list[tuple]:
    rows = run_sql("SELECT stake_percent, previous_percent, as_of, restated, shares_outstanding, share_class "
                   "FROM StakeHistory WHERE from_id = 'brk' AND to_id = 'len'")
    return sorted((r["as_of"], r["stake_percent"], r["previous_percent"], bool(r.get("restated")),
                   r.get("shares_outstanding"), r.get("share_class")) for r in rows)


BOTH = [("2026-09-30", 12.5, None, False, None, None),
        ("2026-11-16", 12.3709, 12.5, True, 210448940.0, "Class A Common Stock")]


@pytest.fixture
def bare_pair(it_db):
    _entity(it_db, "brk", "Berkshire Hathaway Inc")
    _entity(it_db, "len", "Lennar Corp")


def test_the_issuer_side_first_keeps_the_filed_and_the_recalculated_number(bare_pair):
    """Rebuild 2026-12-04b: JPMorgan → HubSpot had no history row because
    HubSpot's scrape wrote before JPMorgan's; rebuild 12-04, where HubSpot's
    13D/G section was lost to the network and read again later, had the pair."""
    _issuer_side()
    assert _history() == BOTH
    _filer_side()                       # keeps the recalculated figure (item 208)
    _issuer_side()                      # the table pass states it again
    assert _history() == BOTH


def test_the_filer_side_first_keeps_the_same_two(bare_pair):
    _filer_side()
    assert _history() == []
    _issuer_side()
    assert _history() == BOTH
    _filer_side()
    assert _history() == BOTH


def test_a_newer_total_adds_one_recalculated_row(bare_pair):
    _issuer_side()
    _upsert_owns_sec(owner_id="brk", owned_id="len", source_id="sec-edgar", ownership_type="minority",
                     file_date="2026-11-14", stake_percent=12.31, source_url=ISSUER_URL,
                     shares=SHARES, shares_outstanding=211490000, denominator_date="2026-12-18",
                     filing_type="13G/A", event_date="2026-09-30", share_class="Class A Common Stock",
                     filed_stake_percent=12.5)
    assert _history() == BOTH + [("2026-12-18", 12.31, 12.3709, True, 211490000.0, "Class A Common Stock")]


def test_the_edge_keeps_what_the_statement_filed_beside_the_recalculated_stake(pair):
    """Findings item 250: the recalculated percent alone hid what the holder
    reported — and the issuer's table was judged by a number of months later."""
    issuer = dict(owner_id="brk", owned_id="len", source_id="sec-edgar", ownership_type="minority",
                  file_date="2026-11-14", stake_percent=12.3709, source_url=ISSUER_URL, shares=SHARES,
                  shares_outstanding=210448940, denominator_date="2026-11-16", filing_type="13G/A",
                  event_date="2026-09-30", filed_stake_percent=12.5)
    _upsert_owns_sec(**issuer)
    assert (_edge()["stake_percent"], _edge()["filed_stake_percent"]) == (12.3709, 12.5)
    # the filer side reads the filed figure and keeps the recalculated one: both stay
    _upsert_owns_sec(**{**issuer, "filed_stake_percent": None, "denominator_date": None, "stake_percent": 12.5,
                        "shares_outstanding": 208275000, "source_url": FILER_URL, "filed_figure_only": True})
    assert (_edge()["stake_percent"], _edge()["filed_stake_percent"]) == (12.3709, 12.5)
    # a statement written as filed states one number: nothing beside it
    _filer_side(filed_figure_only=False, filed_stake_percent=12.5)
    e = _edge()
    assert (e["stake_percent"], e["filed_stake_percent"], e["denominator_date"]) == (12.5, None, None)
