"""What stays on a holding when a statement is written onto it again (findings
item 478): the rules on their own. A company read on demand lost whatever a
finishing step had concluded about the statements of its holders; on the graph
of 2026-12-31 a second reading of 24 companies opened 73 ended holdings."""
import pytest

from app.scraper import edge_schema, sec_writer as w
from app.scraper.maintenance import NOT_RESTATED, TABLE_OUTDATED, outlived

URL = "https://www.sec.gov/Archives/edgar/data/{}/{}/x-index.htm"
OURS, SAME, OTHER = (URL.format(1, "000119312516000007"), URL.format(909, "000119312516000007"),
                     URL.format(1, "000119312518000009"))
BY_RULE = (w.REPORTED_BY_PARENT, w.REPORTED_BY_CO_FILER, w.CLASS_ENDED, w.HOLDER_IS_SUBSIDIARY, w.NOT_IN_TABLE)


@pytest.mark.parametrize("url, shares, same", [
    (OURS, 1000, True), (SAME, 1000, True),               # read under the issuer's number or the holder's
    (OURS, 1000.0, True), (OURS, None, True),             # a write without a count has none to compare
    (OURS, 1001, False), (OTHER, 1000, False),
    ("https://www.sec.gov/no-number", 1000, False), (None, 1000, False),
])
def test_the_same_statement_is_the_filing_and_its_count(url, shares, same):
    assert w._same_statement({"source_url": OURS, "shares": 1000}, url, shares) is same


def test_a_holding_that_had_no_count_yet_is_the_same_one_with_it():
    """Every filing group's, before its edge said how many of the shares are its parties' own (findings item 394)."""
    assert w._same_statement({"source_url": OURS, "shares": None}, OURS, 1000)
    assert w._same_statement({"source_url": OURS}, SAME, 1000) and not w._same_statement({"source_url": OURS}, OTHER, 1000)


def test_a_statement_without_an_address_is_no_other_ones_twin():
    assert not w._same_statement({"source_url": None, "shares": 1000}, None, 1000)
    assert not w._same_statement({}, OURS, 1000)


# ── the figures only the issuer's side knows ─────────────────────────────────

@pytest.mark.parametrize("held, divided_again", [
    ({"stake_percent": 12.3709, "shares_outstanding": 24_000_000, "denominator_date": "2026-09-30"}, True),
    ({"stake_percent": 5.0, "shares_outstanding": 100_000_000, "denominator_date": None}, False),          # as filed
    ({"stake_percent": None, "shares_outstanding": None, "denominator_date": None}, False),
])
def test_a_percentage_of_a_newer_total_comes_with_the_total_and_its_day(held, divided_again):
    assert w._kept_restatement({**held, "shares": 1000}) == (held if divided_again else None)


def test_the_held_percentage_belongs_to_the_held_shares():
    of_the_newest_total = {"held_shares": 5_000_000, "held_percent": 4.87}
    assert w._kept_held(of_the_newest_total, 5_000_000, 5.0) == 4.87
    assert w._kept_held(of_the_newest_total, 4_000_000, 4.0) == 4.0        # what the count is made of was read anew
    assert w._kept_held({"held_shares": 5_000_000}, 5_000_000, 5.0) == 5.0


# ── the marks other passes put there ─────────────────────────────────────────

HELD = {"stake_percent": 6.1, "denominator_date": None, "share_class": "Class A",
        "company_percent": 2.4, "company_shares": 5e7, "company_as_of": "2026-10-30",
        "merger_percent": 7.7, "merger_target_percent": 5.2, "merger_target_name": "Example Target Corp",
        "merger_day": "2026-05-28", "merger_source_url": OTHER,
        **{f: f"value of {f}" for f in (*edge_schema.COUNTED_IN, *edge_schema.OWN_LIST)}, "counted_in_read_from": "table"}
SAID = {"stake_percent": 6.1, "denominator_date": None, "share_class": "Class A", "until": None, "stale": False,
        "count_contradicts_percent": None}


def _kept(held=HELD, same=True, **bag) -> set:
    """Which of the four marks a write leaves on the holding."""
    kept = w._kept_marks(held, {**SAID, **bag}, same)
    out = {name for name, fields in (("counted in", edge_schema.COUNTED_IN), ("company", edge_schema.COMPANY_SHARE),
                                     ("merger", edge_schema.MERGER_ESTIMATE), ("own list", edge_schema.OWN_LIST))
           if set(fields) <= set(kept)}
    assert all(kept[f] == held[f] for f in kept)
    return out


def test_the_same_statement_keeps_all_four():
    assert _kept() == {"counted in", "company", "merger", "own list"}


@pytest.mark.parametrize("bag", [{"until": "2026-04-30"}, {"stale": True}, {"count_contradicts_percent": True}])
def test_an_ended_a_dimmed_and_a_contradicted_holding_have_no_worked_out_share(bag):
    # … and neither of the two passes would give them one; the list stays what the holder said on its day
    assert _kept(**bag) == {"counted in", "own list"}


def test_what_was_worked_out_stands_on_what_it_was_worked_out_from():
    assert _kept(share_class="Class B") == {"counted in", "merger", "own list"}       # which class the count is of
    assert _kept(stake_percent=6.4) == {"counted in", "company", "own list"}          # the estimate starts from the percent
    assert _kept(denominator_date="2026-10-30") == {"counted in", "company", "own list"}


def test_another_statement_keeps_what_the_issuers_table_says_of_the_holder_alone():
    assert _kept(same=False) == {"counted in"}
    # what a model read in the holder's own statement it read in the one that is replaced
    assert _kept(held={**HELD, "counted_in_read_from": "statement"}, same=False) == set()
    assert _kept(held={**HELD, "counted_in_read_from": "statement"}) == {"counted in", "company", "merger", "own list"}


# ── the ends a rule has set ──────────────────────────────────────────────────

def _stays(why, same=False, holders_side=True, held=None, **statement) -> bool:
    return w._stays_ended({"until": "2018-06-01", "until_reason": why, **(held or {})},
                          {"until": None, "source_date": "2016-02-10", **statement}, same, holders_side)


@pytest.mark.parametrize("why", BY_RULE)
def test_the_very_statement_a_rule_has_ended_stays_ended_on_the_holders_side(why):
    assert _stays(why, same=True)
    assert not _stays(why, same=True, holders_side=False)                  # the issuer's side judges anew
    assert not _stays(why, same=True, until="2017-12-31")                  # the holder says itself when it left


@pytest.mark.parametrize("why, stays", [
    (w.CLASS_ENDED, True), (w.HOLDER_IS_SUBSIDIARY, True),                 # the shares, the holder: gone for good
    (w.NOT_IN_TABLE, False), (w.REPORTED_BY_PARENT, False), (w.REPORTED_BY_CO_FILER, False),       # said of the other statement
])
def test_another_statement_from_before_the_end(why, stays):
    assert _stays(why) is stays
    assert not _stays(why, source_date="2018-06-01")                       # … and one of that day or later opens it
    assert not _stays(why, source_date="2019-02-12")


def test_a_statement_filed_after_the_class_ended_about_a_day_before_it():
    assert _stays(w.CLASS_ENDED, source_date="2018-07-10", event_date="2018-05-31")
    assert not _stays(w.CLASS_ENDED, source_date="2018-07-10", event_date="2018-06-30")
    # a subsidiary list says since when the holder is one, not of which day it reports
    assert not _stays(w.HOLDER_IS_SUBSIDIARY, source_date="2018-07-10", event_date="2018-05-31")


def test_the_acquirers_own_statement_and_another_class_go_on():
    assert not _stays(w.CLASS_ENDED, stake_percent=100.0)
    assert _stays(w.CLASS_ENDED, stake_percent=62.0)
    of_a = {"share_class": "Class A Common Stock"}
    assert not _stays(w.CLASS_ENDED, held=of_a, share_class="Class B Common Stock")
    assert _stays(w.CLASS_ENDED, held=of_a, share_class="Common Stock")


@pytest.mark.parametrize("why", ["dissolution", "merged", "split", None])
def test_an_end_that_hangs_on_the_company_is_put_back_by_the_scrape_itself(why):
    assert not _stays(why, same=True)


@pytest.mark.parametrize("holders_side", [True, False])
def test_what_an_estate_took_over_stays_ended_whatever_is_filed(holders_side):
    for more in ({}, {"until": "2018-09-30"}, {"source_date": "2020-01-01"}):
        assert _stays(edge_schema.PASSED_TO_ESTATE, holders_side=holders_side, **more)


# ── what the ownership table just read says about an end ─────────────────────

@pytest.mark.parametrize("heard, own_table, judged", [
    ({}, True, True), ({}, False, False),                                  # silent: it speaks for its own ends only
    ({"h": True}, True, True), ({"h": True}, False, True),                 # it names the holder
    ({"h": False}, True, False), ({"h": False}, False, False),             # the statement could not be read
])
def test_a_table_judges_its_own_ends_and_the_holders_it_names(heard, own_table, judged):
    was = {"owner": "h", "until_reason": w.NOT_IN_TABLE, "until_source_url": "t1"}
    table = {"filing": {"url": "t1" if own_table else "t2"}, "heard": heard}
    assert w._judged_by_table(was, table) is judged
    assert not w._judged_by_table({**was, "until_reason": w.CLASS_ENDED}, table)


@pytest.mark.parametrize("table", [None, {}, {"filing": None, "heard": {}}])
def test_no_table_judges_nobody(table):
    assert not w._judged_by_table({"owner": "h", "until_reason": w.NOT_IN_TABLE, "until_source_url": None}, table)


# ── too old to speak for today ───────────────────────────────────────────────

@pytest.mark.parametrize("form, filed, reason", [
    ("13G/A", "2022-02-10", NOT_RESTATED), ("13G/A", "2026-02-10", None), ("13G", "2024-02-10", None),
    ("13D", "2020-06-01", NOT_RESTATED), ("13D/A", "2023-06-01", None),
    ("DEF 14A", "2022-04-12", TABLE_OUTDATED), ("10-K/A", "2012-06-01", TABLE_OUTDATED), ("DEF 14A", "2026-04-12", None),
    ("Form 4", "2012-06-01", None), ("13F", "2012-06-01", None), ("13G", None, None), (None, "2012-06-01", None),
])
def test_a_statement_past_its_window_is_dimmed_from_the_day_it_was_filed(form, filed, reason):
    mark = outlived(form, filed, "2026-12-31")
    if not reason:
        assert mark == {}
        return
    assert set(mark) == set(edge_schema.STALE_CLEAR)                       # every field, so no older reason stays behind
    assert (mark["stale"], mark["stale_reason"], mark["stale_since"], mark["stale_source_url"]) == (
        True, reason, filed, None)
