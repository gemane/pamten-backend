"""What the parties of a joint Schedule 13D hold together (`app/scraper/sec_13d_group.py`,
findings item 376): the total the statement states, else the largest party's row, never a
sum — and a group that has not left while one of its parties holds. The two XML fixtures
are real amendments with the addresses and the unused items cut."""
import re
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.scraper import sec_13d_group, sec_13dg, sec_13dg_text, sec_13dg_xml, sec_client, sec_filer, statement_explanations
from app.scraper.sec_13d_group import together, together_on_covers

FIXTURES = Path(__file__).parent / "fixtures"
HOLDINGS, GABELLI, ABI = ("13da_first_citizens_class_b_2025.xml", "13da_gabelli_tredegar_2026.xml", "13da_brc_abinbev_2026.xml")


def _xml(name: str) -> dict:
    return sec_13dg_xml._parse_13dg_xml((FIXTURES / name).read_text())


def _rows(*rows) -> list[dict]:
    return [{"percent": p, "aggregate": n} for p, n in rows]


def _all_theirs(percent, shares, stated) -> tuple:
    """A group that owns what it reports: its parties vote no shares of others."""
    return percent, shares, stated, shares


# ── the real statements ─────────────────────────────────────────────────────

def test_the_total_a_familys_statement_states():
    """First Citizens, Class B: six rows from 5.14 to 17.78 %, "in the aggregate … 672,184 shares … 66.87%"."""
    x = _xml(HOLDINGS)
    assert max(p["percent"] for p in x["persons"]) == 17.78
    assert together(x["persons"], x["raw_text"]) == _all_theirs(66.87, 672184, True)


def test_the_number_of_securities_the_schedule_relates_to_is_the_groups():
    """Every 13D of the Gabelli family: the filer's own row is empty, the text says 20.98 % of Tredegar."""
    x = _xml(GABELLI)
    assert (x["persons"][0]["percent"], x["persons"][0]["aggregate"]) == (0.0, 0)
    assert together(x["persons"], x["raw_text"]) == _all_theirs(20.98, 7332244, True)


def test_the_parties_of_a_pact_all_state_the_bloc():
    x = _xml(ABI)
    g = together(x["persons"], x["raw_text"])
    assert (g.percent, g.stated) == (max(p["percent"] for p in x["persons"]), False)


# ── which figure ────────────────────────────────────────────────────────────

FAMILY = _rows((5.0, 5_000_000), (3.0, 3_000_000), (2.0, 2_000_000))          # of 100,000,000 shares


def test_without_a_stated_total_it_is_the_largest_row():
    assert together(FAMILY, "Each of them holds what the cover says.") == _all_theirs(5.0, 5_000_000, False)
    assert together(FAMILY, None) == _all_theirs(5.0, 5_000_000, False)


def test_a_party_that_states_no_percentage_is_passed_over_and_none_at_all_is_nothing_read():
    assert together(_rows((None, 1_000), (4.0, 4_000_000)), "") == _all_theirs(4.0, 4_000_000, False)
    assert together(_rows((None, None), (None, 10)), "") is None
    assert together(_rows((0.0, 0), (0.0, 0)), "").percent == 0.0


@pytest.mark.parametrize("sentence", [
    "In the aggregate, the Reporting Persons may be considered to beneficially own 9,000,000 shares, or approximately 9.0% of that class",
    "Collectively, the Reporting Persons beneficially own an aggregate of 9,000,000 shares of common stock, which represents 9% of the class",
    "The Filing Persons beneficially owned, in the aggregate, 9,000,000 shares of Common Stock, representing approximately 9.02% of it",
    "As a group, the Reporting Persons would hold 9,000,000 shares of Common Stock, or 9.0 percent of the outstanding Common Stock",
    "Waldo 3,000,000 3.0% Total for Group 9,000,000 9.0%",
    "The aggregate number of Securities to which this Schedule 13D relates is 9,000,000 shares, representing 9.00% of the shares outstanding",
    "The aggregate number of shares to which this Statement relates is 9,000,000, representing 9.0% of the class",
])
def test_the_wordings_that_state_a_total(sentence):
    assert together(FAMILY, f"Item 5. {sentence}. Item 6.") == _all_theirs(pytest.approx(9.0, abs=0.03), 9_000_000, True)


@pytest.mark.parametrize("sentence", [
    # Tripadvisor: what swaps give exposure to is held by nobody here
    "Taking into account the Subject Shares, the Reporting Persons collectively have economic exposure to an aggregate of 9,000,000 Shares, or 9.0%",
    # HireRight: another group's parties, who file for themselves
    "In the aggregate, the Reporting Persons and the Stone Point Reporting Persons may be deemed to beneficially own 9,000,000 shares, or 9.0%",
    "Previously the Reporting Persons held an aggregate of 9,000,000 shares, or 9.0%",
    "Each of the Reporting Persons of the group may be deemed to own 9,000,000 shares, or 9.0%",
    "There are 9,000,000 shares of which 9.0% are restricted",                                                   # nobody's
    "The Reporting Persons bought 9,000,000 shares, 9.0% of the class",                                            # not said to be all
    "An aggregate of 9,000,000 shares, or 9.0%, were issued under the plan",                                       # said to be all, not theirs
    "In the aggregate the Reporting Persons beneficially own 9,000,000 shares, or 11.0%",                          # another class's percentage
    "In the aggregate the Reporting Persons beneficially own 4,000,000 shares, or 4.0%",                           # less than one of them
    "In the aggregate the Reporting Persons beneficially own 11,000,000 shares, or 11.0%",                         # more than all of them
    "In the aggregate the Reporting Persons beneficially own 9,000,000 shares. Another 9.0% are options",          # of the next sentence
])
def test_a_number_that_is_not_the_groups(sentence):
    assert together(FAMILY, f"Item 5. {sentence}. Item 6.") == _all_theirs(5.0, 5_000_000, False)


def test_a_total_below_the_largest_row_is_no_total_though_its_percentage_rounds_to_it():
    assert together(FAMILY, "In the aggregate the Reporting Persons beneficially own 4,990,000 shares, or 5.0%.") == _all_theirs(5.0, 5_000_000, False)


def test_of_two_totals_the_larger_stands_and_a_block_reported_by_all_needs_none():
    two = "In the aggregate the Reporting Persons own 7,000,000 shares, or 7.0%. In the aggregate the Reporting Persons own 9,000,000 shares, or 9.0%"
    assert together(FAMILY, two).shares == 9_000_000
    assert together(_rows((5.0, 5_000_000), (5.0, 5_000_000)), two) == _all_theirs(5.0, 5_000_000, False)


# ── every party's block, added up in the text (findings item 394) ────────────

FERRARI = _rows((21.3, 37_768_613), (10.7, 18_894_295), (10.7, 18_894_295))        # Exor, Piero Ferrari, and a trust of the same shares
GOOSE = _rows((19.0, 10_773_742), (30.5, 20_100_000))                                # two Bain Capital companies on Canada Goose
Q32 = _rows((3.6, 864_261), (3.1, 724_549), (2.6, 625_000), (2.1, 503_296))         # four funds of Atlas Venture on Q32 Bio
VERSANT = _rows((3.4, 2_236_708), (1.6, 1_013_361))                                 # two of Versant on Monte Rosa


@pytest.mark.parametrize("rows, sentence, percent, shares", [
    (FERRARI, "In the aggregate, the Reporting Persons beneficially own a total of 56,662,908 common shares of the Issuer, representing "
              "approximately 30.2% of the common shares outstanding", 31.96, 56_662_908),
    (GOOSE, "the Reporting Persons may be deemed to collectively beneficially own an aggregate of 30,873,742 Multiple Voting Shares, representing "
            "approximately 55.5% of the Issuer's total voting power, and which are convertible into an aggregate of 30,873,742 Subordinate Voting "
            "Shares, or approximately 40.2% of the outstanding Subordinate Voting Shares", 40.2, 30_873_742),
    (GOOSE, "The Reporting Persons together own 30,873,742 shares, or approximately 40.2% of the class. In the aggregate the Reporting "       # said twice
            "Persons own 30,873,742 shares", 40.2, 30_873_742),
    (Q32, "Collectively, the Reporting Persons beneficially own an aggregate of 2,717,106 shares of Common Stock, which represents an estimated "
          "11.5% of the Issuer's outstanding Common Stock", 11.5, 2_717_106),
    (VERSANT, "The aggregate percentage ownership of the Reporting Persons is 4.99%, calculated by taking 3,250,069 aggregate shares of Common Stock "
              "held by the Reporting Persons", 4.94, 3_250_069),
    (FAMILY, "As of the date hereof, the Reporting Persons in the aggregate may be deemed to be the beneficial owners of 10,000,000 shares", 10.0, 10_000_000),
    (FAMILY, "The number of shares to which this Statement relates is 10,000,000", 10.0, 10_000_000),
    (_rows((21.3, 212_540), (21.1, 211_460)), "In the aggregate the Reporting Persons own 424,000 shares", 42.49, 424_000),   # of 1,000,000, each rounded
])
def test_a_total_that_is_the_rows_added_up_counts_without_its_percentage(rows, sentence, percent, shares):
    assert together(rows, f"Item 5. {sentence}. Item 6.") == _all_theirs(percent, shares, True)


@pytest.mark.parametrize("rows, sentence", [
    (FERRARI, "In the aggregate, the Reporting Persons beneficially own a total of 56,662,909 common shares, or 30.2%"),        # a share off
    (FAMILY, "Each of the Reporting Persons of the group may be deemed to own 10,000,000 shares"),
    (FAMILY, "An aggregate of 10,000,000 shares were issued under the plan"),
    (GOOSE, "In the aggregate the Reporting Persons beneficially own 30,873,742 shares"),                                     # each row is of another total
])
def test_and_one_that_is_not_theirs_does_not(rows, sentence):
    assert together(rows, f"Item 5. {sentence}. Item 6.") == together(rows, None)


def test_a_percentage_stated_further_on_comes_before_one_worked_out():
    own = "In the aggregate the Reporting Persons beneficially own 10,000,000 shares"
    assert together(FAMILY, f"{own}. {own}, or 10.1% of the class.").percent == 10.1
    assert together(FAMILY, f"{own}, or 10.1% of the class. {own}.").percent == 10.1


def test_of_a_part_and_all_of_them_the_larger_stands():
    part, both = "In the aggregate the Reporting Persons own 7,000,000 shares, or 7.0%", "In the aggregate the Reporting Persons own 10,000,000 shares"
    for text in (f"{part}. {both}.", f"{both}. {part}."):
        assert together(FAMILY, text) == _all_theirs(10.0, 10_000_000, True)
    # … but where nobody can say what part of the class all of them are
    of_several_totals = _rows((30.5, 20_100_000), (19.0, 10_773_742), (5.0, 2_500_000))
    sums = "In the aggregate the Reporting Persons own 33,373,742 shares. In the aggregate the Reporting Persons own 21,000,000 shares, or 31.9%"
    assert together(of_several_totals, sums) == _all_theirs(31.9, 21_000_000, True)
    # two blocks of one size: 8,000,000 are the blocks' sum, and 13,000,000 the parties'
    twins = _rows((5.0, 5_000_000), (5.0, 5_000_000), (3.0, 3_000_000))
    sums = "In the aggregate the Reporting Persons own 8,000,000 shares. In the aggregate the Reporting Persons own 13,000,000 shares, or 13.0%"
    assert together(twins, sums).shares == 13_000_000


# ── whose the shares are (findings item 394) ────────────────────────────────

def _bloc(votes: int, *blocks) -> list[dict]:
    """The rows of a voting agreement's parties: each votes all of it and can sell (alone, with others)."""
    return [{"percent": 50.0, "aggregate": votes, "sole_voting": 0, "shared_voting": votes, "sole_dispositive": sole, "shared_dispositive": shared}
            for sole, shared in blocks]


def test_the_votes_of_others_are_not_the_parties_own():
    """AB InBev's nine vote with Altria and Bevco, who file for themselves."""
    x = _xml(ABI)
    g = together(x["persons"], x["raw_text"])
    assert (g.shares, g.owned) == (1_031_561_286, 769_576_631)
    # one side of Molson Coors' agreement on its Class A stock, the other side's half in its votes
    assert together(_bloc(5_044_534, (0, 2_524_534), (0, 2_524_534)), None).owned == 2_524_534


def test_a_bloc_of_its_parties_own_blocks_is_all_theirs():
    """Vale until 2020: four parties with a block each, and a fifth it holds with the bank above it."""
    vale = _bloc(1_363_316_161, (0, 188_496_276), (0, 188_496_276), (293_907_266, 0), (74_832_355, 0), (519_733_209, 0), (286_347_055, 0))
    assert together(vale, None).owned == 1_363_316_161
    # Wendy's: Nelson Peltz votes for all, and a small block two of the others share is in nobody's sole rows
    wendys = _bloc(30_946_510, (0, 9_959_519), (12_000_000, 0), (8_600_000, 0))
    assert together(wendys, None).owned == 30_946_510


@pytest.mark.parametrize("rows", [
    {"sole_voting": 9_000_000, "sole_dispositive": 9_000_000},                                        # its own, all of it
    {"shared_voting": 9_000_000, "shared_dispositive": 9_000_000},                                    # through its companies
    {"sole_voting": 0, "shared_voting": 9_000_000, "shared_dispositive": 9_000_000, "sole_dispositive": 400_000},
    {"shared_voting": 9_000_000},                                                                     # who can sell them is not said
    {"sole_voting": 5_000_000, "sole_dispositive": 5_000_000},                                        # its options are in the total alone
    {},
])
def test_who_votes_no_more_than_it_can_sell_owns_it(rows):
    smaller = {"percent": 1.0, "aggregate": 1_000_000, "shared_voting": 1_000_000}
    assert together([smaller, {"percent": 9.0, "aggregate": 9_000_000, **rows}], None) == _all_theirs(9.0, 9_000_000, False)


# ── an older schedule, off its cover pages ──────────────────────────────────

def _cover(name: str, count: str, percent: str) -> str:
    return (f"<p>1. NAME OF REPORTING PERSON {name} I.R.S. IDENTIFICATION NO.</p><p>11. AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH "
            f"REPORTING PERSON {count}</p><p>13. PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (11) {percent}</p>")


def test_a_typed_schedules_parties_are_read_off_their_pages():
    """Ridgemont on Forward Air: the L.P.'s page says 2.3 %, the LLC's, which controls it, 16.5 %."""
    doc = _cover("Ridgemont Equity Management III, L.P.", "703,466", "2.3%") + _cover("Ridgemont Equity Management III, LLC", "5,096,414", "16.5%")
    assert together_on_covers(doc) == _all_theirs(16.5, 5_096_414, False)
    total = doc + "<p>As a group, the Reporting Persons would hold 5,600,000 shares, or 18.1% of the class.</p>"
    assert together_on_covers(total) == _all_theirs(18.1, 5_600_000, True)


def test_a_typed_schedules_power_rows_say_whose_the_shares_are():
    """One side of a voting agreement, on covers of before December 2024."""
    def page(name):
        powers = "7. SOLE VOTING POWER 0 8. SHARED VOTING POWER 5,044,534 9. SOLE DISPOSITIVE POWER 0 10. SHARED DISPOSITIVE POWER 2,524,534"
        return _cover(name, "5,044,534", "95.4%").replace("<p>11.", f"<p>{powers}</p><p>11.")
    g = together_on_covers(page("Alpha Securities Inc.") + page("Beta Holdings Limited"))
    assert (g.percent, g.shares, g.owned) == (95.4, 5_044_534, 2_524_534)


def test_one_page_is_no_group():
    assert together_on_covers(_cover("Alpha LLC", "703,466", "2.3%")) is None


# ── through the reader of an issuer's statements ────────────────────────────

def _fetch(fixture: str, name: str, cik: str, accession: str, exits=None) -> list[dict]:
    entries = [{"index_url": "https://x.test/a.htm", "form_type": "SCHEDULE 13D/A", "file_date": "2026-08-24", "accession": accession}]
    with patch.object(sec_client, "_get_text", return_value=(FIXTURES / fixture).read_text()), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]):
        return sec_13dg.fetch_ownership_filings(name, cik, entries=entries, exits=exits)


def test_a_group_whose_filer_reports_nothing_has_not_left():
    """GAMCO Investors files with 0 shares for GAMCO Asset Management's 16.6 %: read as an exit, nobody held Tredegar."""
    exits: list = []
    [filing] = _fetch(GABELLI, "Tredegar Corp", "0000850429", "0000807249-26-000074", exits)
    assert exits == [] and filing["until"] is None
    assert (filing["group_percent"], filing["group_shares"], filing["stake_percent"] or 0) == (20.98, 7332244, 0)
    assert filing["group_owned"] == 7332244
    assert len(filing["group_members"]) == 8


def test_a_statement_says_how_many_of_the_shares_its_parties_own():
    """The bloc is the votes of AB InBev's nine, with Altria's and Bevco's among them (findings item 394)."""
    [filing] = _fetch(ABI, "Anheuser-Busch InBev SA/NV", "0001668717", "0000950103-26-000001")
    assert (filing["group_percent"], filing["group_shares"], filing["group_owned"]) == (52.3, 1_031_561_286, 769_576_631)


def test_a_group_all_of_whose_parties_report_nothing_has():
    raw = (FIXTURES / GABELLI).read_text()
    gone = re.sub(r"<(percentOfClass|aggregateAmountOwned|sole\w+Power|shared\w+Power)>[^<]*<", r"<\1>0<", raw)
    entries = [{"index_url": "https://x.test/a.htm", "form_type": "SCHEDULE 13D/A", "file_date": "2026-08-24", "accession": "0000807249-26-000074"}]
    exits: list = []
    with patch.object(sec_client, "_get_text", return_value=gone), patch.object(sec_filer, "fetch_former_names", return_value=[]):
        assert sec_13dg.fetch_ownership_filings("Tredegar Corp", "0000850429", entries=entries, exits=exits) == []
    assert exits


def _typed(doc: str, filer: str, members=("GAMCO Asset Management Inc.",)):
    """A schedule from before December 2024 through the reader of covers; the co-filers from the submission header."""
    inv = {"primary_url": "https://x.test/sc13da.htm", "investor_name": filer, "form_type": "SC 13D/A", "file_date": "2024-09-10",
           "accession": "0000807249-24-000115"}
    asked: list = []
    head = "<p>SCHEDULE 13D</p><p>Dril-Quip, Inc.</p><p>(Name of Issuer)</p>"
    with patch.object(sec_client, "_get_text", return_value=head + doc), \
         patch.object(sec_13dg_xml, "_sgml_group_members", side_effect=lambda cik, acc: asked.append(acc) or (members and [{"name": m, "cik": None} for m in members])):
        return sec_13dg._read_cover(inv, "Dril-Quip, Inc.", "0001042893", ["Dril-Quip, Inc."]), asked


# Black Rock Coffee Bar: the 13D/A of 2026-05-19 has four of five parties at zero, Demi I. Winters
# at 14.8 %; her own of 2026-11-17 reports none since 2026-11-02
LAST_PARTY, HER_EXIT = "13da_black_rock_coffee_last_party_2026.xml", "13da_black_rock_coffee_winters_exit_2026.xml"


def _coffee(exit_day="2026-11-17", exit_xml=None, group_xml=None, together=True, **more) -> list[dict]:
    """The two statements in one call; without ``together`` the exit reaches the group's by `left_before`."""
    docs = {"0001493152-26-052824": exit_xml or (FIXTURES / HER_EXIT).read_text(),
            "0001493152-26-024349": group_xml or (FIXTURES / LAST_PARTY).read_text()}
    entry = {a: {"index_url": f"https://x.test/{a}-index.htm", "form_type": "SCHEDULE 13D/A", "file_date": d, "accession": a}
             for a, d in (("0001493152-26-052824", exit_day), ("0001493152-26-024349", "2026-05-19"))}
    hers, theirs = entry.values()

    def text(url, *a, **k):
        return next(t for acc, t in docs.items() if acc.replace("-", "") in url or acc in url)

    def read(entries, **k):
        return sec_13dg.fetch_ownership_filings("Black Rock Coffee Bar, Inc.", "0002068577", entries=entries, **k)
    with patch.object(sec_client, "_get_text", side_effect=text), patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        if together:
            return read(sorted((hers, theirs), key=lambda e: e["file_date"], reverse=True))
        left: list = []
        assert read([hers], left=left) == []
        return read([theirs], left_before=left)


def test_a_group_ends_when_the_last_of_its_parties_leaves_on_her_own():
    [group] = _coffee()
    assert (group["group_percent"], group["until"]) == (14.8, "2026-11-02")
    [group] = _coffee(together=False)                # the exit read by the table pass's other call
    assert group["until"] == "2026-11-02"


def test_a_group_stays_while_another_party_holds_or_the_exit_is_not_its_own():
    raw = (FIXTURES / LAST_PARTY).read_text()
    zero = re.search(r"<percentOfClass>0(?:\.0+)?</percentOfClass>", raw).group(0)
    [group] = _coffee(group_xml=raw.replace(zero, "<percentOfClass>6.1</percentOfClass>", 1))
    assert group["until"] is None                    # Viking Cake BR, LLC still holds 6.1 %
    assert [g["until"] for g in _coffee(exit_day="2026-03-06") if g["group_percent"]] == [None]      # filed before the group's
    hers = (FIXTURES / HER_EXIT).read_text()
    assert [g["until"] for g in _coffee(exit_xml=hers.replace("Class A Common Stock", "Class B Common Stock"))] == [None]
    assert [g["until"] for g in _coffee(exit_xml=hers.replace("Demi I. Winters", "Dana J. Summers"))] == [None]


def test_the_day_is_the_last_partys():
    from app.scraper.sec_13dg import _all_left_since, _Exit
    group = {"file_date": "2026-01-10", "xml": {"persons": [
        {"name": "Alpha Fund, L.P.", "aggregate": 100, "percent": 6.0}, {"name": "Jane B. Roe", "aggregate": 50, "percent": 3.0},
        {"name": "Alpha GP LLC", "aggregate": 0, "percent": 0.0}]}}
    st = type("St", (), {"share_class": "Common Stock"})()
    fund = _Exit(day="2026-03-01", filed="2026-03-05", share_class="Common Stock", names=("ALPHA FUND LP",))
    jane = _Exit(day="2026-06-01", filed="2026-06-02", share_class=None, names=("Jane B. Roe",))
    again = _Exit(day="2026-09-01", filed="2026-09-02", share_class=None, names=("Jane B. Roe",))
    assert _all_left_since(group, st, [again, jane, fund]) == "2026-06-01"        # a repeated exit is no later end
    assert _all_left_since(group, st, [fund]) is None
    before = _Exit(day="2026-01-02", filed="2026-01-08", share_class=None, names=("Alpha Fund, L.P.",))
    assert _all_left_since(group, st, [jane, before]) is None                     # it holds again by this statement
    assert _all_left_since({**group, "xml": None}, st, [fund, jane]) is None      # a typed cover gives the filer's row alone


def test_the_group_history_reads_it_as_a_statement_and_not_as_an_exit():
    """`read_group_statements`, for the parties a group had: Viking Cake files with 0 beside Demi I. Winters' 14.8 %."""
    entry = {"index_url": "https://x.test/a-index.htm", "form_type": "SCHEDULE 13D/A", "file_date": "2026-05-19", "accession": "0001493152-26-024349"}
    raw, exits = (FIXTURES / LAST_PARTY).read_text(), []

    def read(xml):
        exits.clear()
        with patch.object(sec_client, "_get_text", return_value=xml), patch.object(sec_filer, "fetch_former_names", return_value=[]):
            return sec_13dg.read_group_statements("Black Rock Coffee Bar, Inc.", "0002068577", [entry], exits=exits)
    [statement] = read(raw)
    assert (statement["group_percent"], len(statement["group_members"]), exits) == (14.8, 4, [])
    gone = re.sub(r"<(percentOfClass|aggregateAmountOwned|sole\w+Power|shared\w+Power)>[^<]*<", r"<\1>0<", raw)
    assert read(gone) == [] and len(exits) == 1


def test_an_older_statement_whose_filer_reports_nothing_is_the_groups():
    """GAMCO's typed 13D/A on Dril-Quip: its own page 0, GAMCO Asset Management's 3.1 %, "relates is 2,893,596 shares … 4.34%"."""
    doc = (_cover("GAMCO Investors, Inc. et al", "0", "0.00%") + _cover("GAMCO Asset Management Inc.", "2,066,666", "3.10%")
           + _cover("Gabelli Funds LLC", "900,000", "1.35%")
           + "<p>The aggregate number of Securities to which this Schedule 13D relates is 2,893,596 shares, representing 4.34% of the shares outstanding.</p>")
    st, asked = _typed(doc, "GAMCO INVESTORS, INC. ET AL")
    assert st.holds() and st.together == _all_theirs(4.34, 2893596, True)
    assert [m["name"] for m in st.group_members] == ["GAMCO Asset Management Inc."] and asked     # its parties are read, as for a bloc


def test_an_older_statement_of_a_filer_with_its_own_stake_stays_that_filers():
    """A party that can dispose of what it reports: its holding is its own, no group is made of it (as before)."""
    st, asked = _typed(_cover("GAMCO Investors, Inc. et al", "2,066,666", "3.10%") + _cover("Gabelli Funds LLC", "900,000", "1.35%"),
                       "GAMCO INVESTORS, INC. ET AL")
    assert st.holds() and st.together.percent == 3.1
    assert bool(asked) is bool(st.voting)


# GAMCO's 13D/A on Innovex of 2024-09-09 (three of its ten pages): GAMCO Investors, which files it, at none, GAMCO Asset
# Management at 3.43 % — and a submission header that names nobody but the filer
INNOVEX = "13da_old_gamco_innovex_2024.txt"


def _innovex(header, newest=None, exits=None) -> list[dict]:
    """The 2024 statement and an older one in which the filer holds 6.1 % itself. ``header``: the submission header of the
    first, or what asking for it raises."""
    raw = newest or (FIXTURES / INNOVEX).read_text()
    before = _HEAD.format("Innovex International, Inc.", "March 1, 2023") + _cover("GAMCO Investors, Inc.", "4,000,000", "6.1%")
    docs = {"new": raw, "old": before}

    def text(url, *a, **k):
        if "index-headers" in url:
            if isinstance(header, Exception):
                raise header
            return header
        which = "new" if "new" in url else "old"
        if url.endswith("doc.htm"):
            return docs[which]
        return ('<span class="companyName">GAMCO INVESTORS, INC. ET AL (Filed by)</span> <a href="x">CIK=0000807249</a><table><tr>'
                f'<td><a href="/Archives/edgar/data/1042893/{which}/doc.htm">doc</a></td><td>SC 13D/A</td></tr></table>')
    entries = [{"index_url": f"https://x.test/{w}-index.htm", "form_type": "SC 13D/A", "file_date": d, "accession": a}
               for w, d, a in (("new", "2024-09-09", "0000807249-24-000115"), ("old", "2023-03-06", "0000807249-23-000001"))]
    with patch.object(sec_client, "_get_text", side_effect=text), patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None):
        return sec_13dg.fetch_ownership_filings("Innovex International, Inc.", "0001042893", entries=entries, exits=exits)


_HEAD = "<p>SCHEDULE 13D</p><p>{}</p><p>(Name of Issuer)</p><p>{}</p><p>(Date of Event which Requires Filing of this Statement)</p>"
_ALONE = "<pre>SUBJECT COMPANY:\nCOMPANY CONFORMED NAME: Innovex International, Inc.\nFILED BY:\nCOMPANY CONFORMED NAME: GAMCO INVESTORS, INC. ET AL\n</pre>"
_JOINT = "<pre>GROUP MEMBERS:\t\tGAMCO ASSET MANAGEMENT INC.\nGROUP MEMBERS:\t\tGABELLI FUNDS, LLC\n" + _ALONE[5:]


def test_a_statement_whose_group_nobody_lists_goes_by_its_filers_row():
    """Findings item 401: written as GAMCO Investors' own holding, it stood at 0.0 % for what the affiliates hold."""
    exits: list = []
    [held] = _innovex(_ALONE, exits=exits)
    assert (held["stake_percent"], held["file_date"], held["until"]) == (6.1, "2023-03-06", "2024-09-06")
    assert exits == ["GAMCO INVESTORS, INC. ET AL"]                       # the affiliates' pages still state shares


def test_a_statement_whose_parties_are_listed_is_the_groups():
    exits: list = []
    [held] = _innovex(_JOINT, exits=exits)
    assert (held["group_percent"], held["file_date"], held["until"], exits) == (3.43, "2024-09-09", None, [])
    assert [m["name"] for m in held["group_members"]] == ["GAMCO Asset Management Inc.", "Gabelli Funds, LLC"]


def test_a_lost_header_ends_nothing():
    """Who files together is not known then: neither an exit of the filer nor a row at 0 %."""
    exits: list = []
    [held] = _innovex(httpx.ReadTimeout("slow"), exits=exits)
    assert (held["stake_percent"], held["until"], exits) == (6.1, None, [])


def test_a_bloc_whose_header_is_lost_stays_the_filers():
    """The filer votes with the others, so it is in the bloc whoever they are (Altria's 51.7 % of AB InBev)."""
    doc = (FIXTURES / INNOVEX).read_text().replace("Shared voting power None", "Shared voting power 2,282,116")
    with patch.object(sec_13dg_text, "_own_stake_and_voting", return_value=(None, 3.43)):
        st, _ = _typed(doc, "GAMCO INVESTORS, INC. ET AL", members=None)
    assert (st.pct, st.voting, st.reported, st.group_members) == (None, 3.43, 0.0, []) and st.holds()


def test_an_exit_of_all_the_parties_is_everybodys():
    raw = (FIXTURES / INNOVEX).read_text()
    gone = re.sub(r"572,180|2,239,216|2,282,116", "None", raw).replace("0.86%", "0.00%").replace("3.43%", "0.00%")
    exits: list = []
    [held] = _innovex(_ALONE, newest=gone, exits=exits)
    assert held["until"] == "2024-09-06" and exits == ["Gabelli Funds, LLC", "GAMCO Asset Management Inc", "GAMCO Investors, Inc"]


def test_a_last_report_of_a_group_is_judged_by_what_its_parties_hold():
    """Item 5's box is one for all: ticked by a filer at 2 %, whose group holds 16 %, it is no last report (item 306)."""
    inv = {"investor_name": "Alpha LP", "investor_cik": "0000000001", "form_type": "SCHEDULE 13D/A", "file_date": "2026-08-24"}
    st = sec_13dg._Statement(pct=2.0, reported=2.0, final="2026-08-01", together=sec_13d_group.Together(16.0, 1, False))
    assert sec_13dg._holding(inv, st, None, None, None)["final_report"] is None
    st.together = sec_13d_group.Together(4.0, 1, False)
    assert sec_13dg._holding(inv, st, None, None, None)["final_report"] == "2026-08-01"


def test_the_filers_own_figures_stay_beside_the_groups():
    [filing] = _fetch(HOLDINGS, "First Citizens BancShares, Inc.", "0000798941", "0001193125-25-329053")
    assert (filing["group_percent"], filing["group_shares"]) == (66.87, 672184)
    assert (filing["bloc_percent"] or filing["stake_percent"]) == pytest.approx(16.08, abs=0.01)


def test_a_statement_filed_alone_has_no_group_figure():
    x = _xml(HOLDINGS)
    x["persons"] = x["persons"][:1]
    inv = {"xml": x, "person": x["persons"][0], "investor_name": "Frank B. Holding, Jr."}
    st = sec_13dg._read_structured(inv, "First Citizens BancShares, Inc.", "0000798941", ["First Citizens BancShares, Inc."])
    assert st.together is None and st.holds()
    alone = sec_13dg._holding({**inv, "investor_cik": "0000000001", "form_type": "SCHEDULE 13D/A", "file_date": "2026-08-24"}, st, None, None, None)
    assert alone["group_shares"] is None and alone["group_owned"] is None
    assert sec_13d_group.together(x["persons"], "").percent == 16.08


# ── what the count is made of ───────────────────────────────────────────────

@pytest.mark.parametrize("filers,groups,same", [
    ((35.7, 394_218_132), (35.9, 395_600_215), True),             # QXO: 394,218,132 to be issued in both, and its chairman's own
    ((42.5, 21_231_422), (42.5, 21_231_422), True),               # Columbus McKinnon: CD&R's companies all state the one block
    ((9.3, 1_100_592), (55.9, 13_535_938), False),                # LENSAR: the second fund's preferred stock and warrants
    ((15.9, 9_330_878), (27.2, 20_774_885), False),               # Foghorn: two more funds with pre-funded warrants
    ((5.05, 5_050_000), (9.01, 9_010_000), True), ((5.05, 5_050_000), (9.01, 9_150_000), False),      # … one percent more: others to come
    ((5.0, 5_000_000), (5.0, 4_950_000), False),                  # no count that has the filer's among it
    ((None, 5_000_000), (5.0, 5_000_000), False), ((5.0, None), (5.0, 5_000_000), False), ((5.0, 5_000_000), (0.0, 0), False),
])
def test_who_divides_by_the_same_total_counts_the_same_shares_still_to_come(filers, groups, same):
    line, [parties] = dict(zip(("percent", "aggregate"), filers)), [together(_rows(groups), "")]
    assert sec_13dg._of_one_total(line, parties) is same
    assert sec_13dg._of_one_total(line, None) is False


def test_a_bloc_that_votes_others_shares_is_not_told_apart():
    """What is held is a part of what the parties own, and nobody says which of the bloc's shares are still to come."""
    line = {"percent": 52.3, "aggregate": 1_031_561_286}
    assert sec_13dg._of_one_total(line, sec_13d_group.Together(52.3, 1_031_561_286, False, 1_031_561_286))
    assert not sec_13dg._of_one_total(line, sec_13d_group.Together(52.3, 1_031_561_286, False, 769_576_631))


def _makeup(verdict, *rows, words="Includes shares issuable upon the exercise of warrants") -> dict:
    """What a joint 13D of ``rows``, the first being who files it, says of its parties' count, by a checked answer on the filer's."""
    persons = [{"name": f"Example {i} LP", "cik": None, "type_code": "PN", "percent": pct, "aggregate": count, "sole_voting": count,
                "shared_voting": 0, "sole_dispositive": count, "shared_dispositive": 0} for i, (pct, count) in enumerate(rows)]
    xml = {"schedule": "13D", "persons": persons, "issuer_name": "Alpha Corp", "issuer_cik": "0000000009", "class_title": "Common Stock",
           "event_date": "2026-08-01", "raw_text": words, "comment_text": words, "explained_text": words}
    inv = {"xml": xml, "person": persons[0], "investor_name": "Example 0 LP", "investor_cik": "0000000001", "accession": "0000000001-26-000001",
           "form_type": "SCHEDULE 13D", "file_date": "2026-08-03"}
    with patch.object(statement_explanations, "keep", side_effect=lambda case: case), \
         patch.object(statement_explanations, "verdict_for", return_value=verdict):
        st = sec_13dg._read_structured(inv, "Alpha Corp", "0000000009", ["Alpha Corp"])
    found = sec_13dg._holding(inv, st, None, None, None)
    return {**{k: found[f"group_{k}"] for k in ("counts_unissued", "held_shares", "held_percent")}, "filer": found["counts_unissued"]}


QXO = ((35.7, 394_218_132), (35.9, 395_600_215))
LENSAR = ((9.3, 1_100_592), (55.9, 13_535_938))


@pytest.mark.parametrize("kind", ["split", "capped"])
def test_what_is_issued_of_the_parties_count(kind):
    """Findings item 491: of QXO's 395,600,215 the chairman's own 1,382,083, and not the 35.9 % in the company's total."""
    makeup = _makeup({"kind": kind, "held": 0, "unissued": 394_218_132}, *QXO)
    assert makeup == {"counts_unissued": True, "held_shares": 1_382_083, "held_percent": pytest.approx(0.195, abs=0.001), "filer": True}
    # the same answer about a party whose count is of another total says nothing of the rest
    assert _makeup({"kind": kind, "held": 1_000_000, "unissued": 100_592}, *LENSAR) \
        == {"counts_unissued": True, "held_shares": None, "held_percent": None, "filer": True}


def test_a_filer_whose_own_shares_are_all_issued_speaks_for_itself():
    """LENSAR: the 1,100,592 shares of who files are there, the 12.4 million beside them in the group's 55.9 % are not."""
    plain = {"kind": "plain", "stated_total": 11_789_492}
    assert _makeup(plain, *LENSAR) == {"counts_unissued": True, "held_shares": None, "held_percent": None, "filer": False}
    assert _makeup(plain, (9.6, 42_765_057), (51.1, 227_034_705))["counts_unissued"] is False           # Lexicon: of one total


def test_without_an_answer_the_parties_count_is_as_the_words_say():
    assert _makeup(None, *QXO) == {"counts_unissued": True, "held_shares": None, "held_percent": None, "filer": True}
    assert _makeup(None, *QXO, words="They hold what the cover says")["counts_unissued"] is False
    # … and so it is on a typed statement, which nobody is asked about
    for note, said in (("Includes 1,800,000 shares issuable upon the exercise of warrants.", True), ("Jointly with its manager.", False)):
        st, page = sec_13dg._Statement(), f"<p>(11) Aggregate amount beneficially owned: 5,000,000. {note}</p>"
        sec_13dg.read_makeup_on_paper(st, page, page, "SC 13D/A", 5_000_000, 5.0)
        assert st.group_unissued is st.unissued is said


# ── divided again by the class's newest total ───────────────────────────────

def _filing(name, day, percent, shares, group=None, **more) -> dict:
    """A holder as `fetch_ownership_filings` has it before the recalculation; the total worked back from its numbers."""
    return {"investor_name": name, "investor_cik": f"{abs(hash(name)) % 10**9:010d}", "form_type": "SCHEDULE 13D/A", "file_date": day,
            "event_date": day, "share_class": "Common Stock", "stake_percent": percent, "shares": shares, "until": None,
            "shares_outstanding": round(shares / percent * 100) if shares and percent else None, "total_stated": False,
            "own_conversion": False, "unissued_shares": False, "unissued_count": None, "held_shares": None, "bloc_percent": None,
            "group_percent": group[0] if group else None, "group_shares": group[1] if group else None, **more}


def _divided(filing: dict, total: int, day: str = "2026-11-10") -> tuple:
    """(the filer's percentage, the group's) once a newer statement writes the class's ``total``."""
    newest = _filing("The Vanguard Group", day, 10.0, total // 10, shares_outstanding=total, total_stated=True)
    sec_13dg._restate_against_newest_denominator([filing, newest])
    return filing["stake_percent"], filing["group_percent"]


def test_the_groups_figure_moves_with_the_filers():
    """Amtech Systems: Piton Capital files, 600,000 shares, 4.1 %; Robert Averick, who runs it, 2,986,341, 20.6 %."""
    assert _divided(_filing("Piton Capital Partners LLC", "2026-06-01", 4.1, 600_000, (20.6, 2_986_341)), 17_508_024) \
        == (pytest.approx(3.427, abs=0.001), pytest.approx(17.057, abs=0.001))


def test_a_figure_divided_again_says_what_was_filed():
    """Findings item 391: QXO's group read 27.6 % on the page and its statement 35.9 %, without a word."""
    from app.scraper.ownership_filings import _group_figure
    amtech = _filing("Piton Capital Partners LLC", "2026-06-01", 4.1, 600_000, (20.6, 2_986_341))
    _divided(amtech, 17_508_024)
    assert _group_figure(amtech) == {"bloc_percent": pytest.approx(17.057, abs=0.001), "filed_stake_percent": 20.6,
                                     "shares_outstanding": 17_508_024, "denominator_date": "2026-11-10"}
    # by the total its own numbers give it is what was filed: that total, and no other figure beside it
    as_filed = _filing("Piton Capital Partners LLC", "2026-06-01", 4.1, 600_000, (20.6, 2_986_341))
    sec_13dg._restate_against_newest_denominator([as_filed])
    assert _group_figure(as_filed) == {"bloc_percent": 20.6, "filed_stake_percent": None,
                                       "shares_outstanding": 14_496_801, "denominator_date": None}


def test_a_group_without_a_figure_of_its_own_says_the_same_of_its_filers():
    from app.scraper.ownership_filings import _group_figure
    alone = _filing("Alpha LP", "2026-05-13", 5.0, 5_000_000)
    _divided(alone, 125_000_000)
    assert _group_figure(alone) == {"bloc_percent": 4.0, "filed_stake_percent": 5.0, "shares_outstanding": 125_000_000,
                                    "denominator_date": "2026-11-10"}
    # a pact's bloc is never divided: the total beside it is the filer's own holding's
    pact = _filing("BRC S.a R.L.", "2026-05-13", 5.0, 5_000_000, bloc_percent=52.3)
    _divided(pact, 125_000_000)
    assert pact["denominator_date"] == "2026-11-10" and _group_figure(pact) == {"bloc_percent": 52.3}


def test_shares_still_to_be_issued_stay_in_the_groups_total():
    """QXO: both rows count the company's 219,000,000 warrant and preferred shares — the same total, 27.5 % and not 32.6."""
    qxo = _filing("Jacobs Private Equity II, LLC", "2026-04-18", 35.7, 394_218_132, (35.9, 395_600_215),
                  unissued_shares=True, unissued_count=219_000_000)
    own, group = _divided(qxo, 1_215_178_000)
    assert (own, group) == (pytest.approx(27.487, abs=0.01), pytest.approx(27.584, abs=0.01))


def test_what_the_parties_hold_is_a_part_of_todays_class_too():
    """Findings item 491. Satellogic: 10,000,000 of Liberty 77's 32,500,000 are issued, 7.3 % of the class then and 6.99 today."""
    numbers = dict(unissued_shares=True, unissued_count=22_500_000, held_shares=10_000_000, held_percent=7.266)
    joint = _filing("Liberty 77 Capital L.P.", "2026-05-28", 20.3, 32_500_000, (20.3, 32_500_000), **numbers,
                    group_held_shares=10_000_000, group_held_percent=7.266)
    assert _divided(joint, 143_157_270) == (pytest.approx(19.6188, abs=0.001),) * 2
    assert (joint["held_percent"], joint["group_held_percent"]) == (pytest.approx(6.9853, abs=0.001),) * 2
    # a figure that stays as filed keeps its part of the class by the statement's own numbers
    bloc = _filing("CD&R Investment Associates XII, Ltd.", "2026-05-28", None, None, (42.5, 21_231_422), bloc_percent=42.5,
                   unissued_shares=True, group_held_shares=231_422, group_held_percent=0.8)
    assert _divided(bloc, 35_000_000)[1] == 42.5 and bloc["group_held_percent"] == 0.8


def test_a_group_whose_filer_reports_nothing_is_divided_on_its_own_numbers():
    assert _divided(_filing("GAMCO Investors, Inc.", "2026-08-21", 0.0, 0, (20.98, 7_332_244)), 36_000_000) \
        == (0.0, pytest.approx(20.367, abs=0.001))


@pytest.mark.parametrize("filing,group", [
    # the party counts units only it can exchange: 20,000,000 of 119.8 M, where the filer divides by 100 M
    (_filing("Alpha LP", "2026-05-13", 1.2, 1_200_000, (16.7, 20_000_000)), 16.7),
    # shares still to be issued, nobody knows how many
    (_filing("Alpha LP", "2026-05-13", 5.0, 5_000_000, (9.0, 9_000_000), unissued_shares=True), 9.0),
    # it has ended
    (_filing("Alpha LP", "2026-05-13", 5.0, 5_000_000, (9.0, 9_000_000), until="2026-10-01"), 9.0),
])
def test_a_groups_figure_that_stays_as_filed(filing, group):
    assert _divided(filing, 125_000_000)[1] == group


def test_a_pacts_bloc_stays_as_its_parties_state_it():
    """AB InBev: nine parties, each with the bloc's 52.3 %; the group does not read another figure than its members."""
    abi = _filing("BRC S.a R.L.", "2026-05-13", None, None, (52.3, 1_033_081_237), bloc_percent=52.3)
    assert _divided(abi, 2_100_000_000)[1] == 52.3


def test_a_total_the_statement_writes_is_the_groups_too():
    """… and a figure that is not its count of that total is no share of it: left as filed, as a holder's is."""
    kw = {"shares_outstanding": 100_000_000, "total_stated": True}
    assert _divided(_filing("Alpha LP", "2026-05-13", 5.0, 5_000_000, (9.0, 9_000_000), **kw), 125_000_000) == (4.0, 7.2)
    assert _divided(_filing("Alpha LP", "2026-05-13", 5.0, 5_000_000, (12.0, 9_000_000), **kw), 125_000_000) == (4.0, 12.0)
    assert _divided(_filing("Alpha LP", "2026-05-13", 0.0, 0, (12.0, 9_000_000), **kw), 125_000_000) == (0.0, 12.0)
