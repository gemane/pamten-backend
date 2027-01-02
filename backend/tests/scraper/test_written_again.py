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
        "company_percent": 2.4, "company_shares": 5e7, "company_as_of": "2026-10-30", "company_partial": True,
        "merger_percent": 7.7, "merger_target_percent": 5.2, "merger_target_name": "Example Target Corp",
        "merger_day": "2026-05-28", "merger_source_url": OTHER,
        **{f: f"value of {f}" for f in (*edge_schema.COUNTED_IN, *edge_schema.OWN_LIST, *edge_schema.OTHER_CLASSES)},
        "counted_in_read_from": "table"}
SAID = {"stake_percent": 6.1, "denominator_date": None, "share_class": "Class A", "until": None, "stale": False,
        "count_contradicts_percent": None}


def _kept(held=HELD, same=True, **bag) -> set:
    """Which of the five marks a write leaves on the holding."""
    kept = w._kept_marks(held, {**SAID, **bag}, same)
    out = {name for name, fields in (("counted in", edge_schema.COUNTED_IN), ("company", edge_schema.COMPANY_SHARE),
                                     ("merger", edge_schema.MERGER_ESTIMATE), ("own list", edge_schema.OWN_LIST),
                                     ("other classes", edge_schema.OTHER_CLASSES))
           if set(fields) <= set(kept)}
    assert all(kept[f] == held.get(f) for f in kept)
    return out


def test_the_same_statement_keeps_all_five():
    assert _kept() == {"counted in", "company", "merger", "own list", "other classes"}


def test_a_count_stays_with_its_statement():
    """Exor's report of 2016 counted 366,927,900 shares of CNH. The 29.6 % of CNH's own table of 2026 come without a
    count, and that one is none of it (findings item 481)."""
    counts = {"shares": 366_927_900, "shares_outstanding": 1_364_043_000, "voting_shares": 360_000_000, "value_usd": 3.1e9}
    held = {**HELD, **counts}
    # one reading of a statement may miss what another has read
    assert {f: w._kept_marks(held, SAID, True).get(f) for f in counts} == counts
    read = w._kept_marks(held, {**SAID, "shares": 366_927_900, "value_usd": None}, True)
    assert "shares" not in read and read["value_usd"] == 3.1e9
    assert not set(counts) & set(w._kept_marks(held, SAID, False))


@pytest.mark.parametrize("bag", [{"until": "2026-04-30"}, {"stale": True}, {"count_contradicts_percent": True}])
def test_an_ended_a_dimmed_and_a_contradicted_holding_have_no_worked_out_share(bag):
    # … and neither of the two passes would give them one; the list stays what the holder said on its day
    assert _kept(**bag) - {"other classes", "own list"} == {"counted in"}
    # beside a statement that has run out since, it has to be asked again: no write dims one the list speaks for
    assert ("own list" in _kept(**bag)) is not bag.get("stale", False)


def test_what_the_list_names_of_the_other_classes_stays_beside_a_statement_on_the_same_one():
    """Capital World's next report on Zillow's Class A takes nothing off its Class C (findings item 474)."""
    assert _kept(same=False) == {"counted in", "other classes"}
    assert _kept(same=False, share_class="Class A Common Stock, $0.0001 par value") == {"counted in", "other classes"}
    assert _kept(same=False, share_class="Class C") == {"counted in"}                 # that one the new statement is about
    for gone in ({"until": "2026-04-30"}, {"stale": True}):
        assert "other classes" not in _kept(**gone)
    assert "other classes" not in _kept(held={**HELD, "until": "2026-04-30"}, same=False)      # bought again: the list is of before


@pytest.mark.parametrize("held, bag, same, stays", [
    ({}, {}, True, True),
    ({}, {}, False, False),                                                # another statement, another count
    ({"held_day": None}, {}, True, False),                                 # what the statement says itself every reading of it says
    ({}, {"held_shares": 700, "event_date": "2026-09-30"}, True, False),   # … and that comes before a list of its day
    ({}, {"held_shares": 700, "event_date": "2026-08-17"}, True, True),    # … not before a later one (findings item 491)
    ({}, {"held_shares": 700, "event_date": None, "source_date": "2026-10-05"}, True, False),
    ({}, {"until": "2026-11-30"}, True, False), ({}, {"stale": True}, True, False),
])
def test_how_many_of_the_shares_are_issued_by_the_holders_list(held, bag, same, stays):
    """The next reading of Slate Path's statement on Wolfspeed says as little of it as the last (findings item 252)."""
    by_list = {"held_shares": 600, "held_percent": 3.0, "held_day": "2026-09-30", "held_url": OTHER, "filed_held_shares": 650}
    kept = w._kept_marks({**HELD, **by_list, **held}, {**SAID, "held_shares": None, **bag}, same)
    assert {f: kept[f] for f in by_list if f in kept} == ({**by_list, "filed_held_shares": bag.get("held_shares", 650)} if stays else {})


def test_what_was_worked_out_stands_on_what_it_was_worked_out_from():
    assert _kept(share_class="Class B") == {"counted in", "merger", "own list"}       # which class the count is of
    assert _kept(stake_percent=6.4) == {"counted in", "company", "own list", "other classes"}      # the estimate starts from the percent
    assert _kept(denominator_date="2026-10-30") == {"counted in", "company", "own list", "other classes"}


def test_another_statement_keeps_what_the_issuers_table_says_of_the_holder_alone():
    assert _kept(same=False) - {"other classes"} == {"counted in"}
    # what a model read in the holder's own statement it read in the one that is replaced
    assert _kept(held={**HELD, "counted_in_read_from": "statement"}, same=False) == {"other classes"}
    assert _kept(held={**HELD, "counted_in_read_from": "statement"}) == {"counted in", "company", "merger", "own list", "other classes"}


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


# ── a 13D/G read again beside the row of the issuer's own table (findings item 481) ──

def _behind(held=None, before=None, **statement) -> bool:
    row = {"filing_type": "DEF 14A", "source_date": "2026-04-24", "event_date": "2026-02-20", "source_url": OTHER, "share_class": "Class B"}
    return w._behind_the_table({**row, **(held or {})},
                               {"filing_type": "13D/A", "source_date": "2016-11-22", "source_url": OURS,
                                "share_class": "Class B Common Stock", "until": None, "final": None, **statement}, before)


def test_the_table_has_the_newer_word_on_a_report_that_has_run_out(monkeypatch):
    monkeypatch.setattr(w, "today", lambda: "2027-01-01")
    assert _behind() and _behind(held={"filing_type": "10-K/A"})
    assert _behind(held={"until": "2026-10-01", "until_reason": w.NOT_IN_TABLE})               # a row that has ended since stays so
    assert not _behind(source_date="2024-11-22")                           # in force: the holder answers for itself
    assert not _behind(until="2026-11-05")                                 # its holder's exit ends the row
    assert not _behind(held={"filing_type": "13G"}) and not _behind(filing_type="Form 4")


@pytest.mark.parametrize("filed, behind", [("2026-02-19", True), ("2026-02-20", False), ("2026-03-10", False), ("2026-04-24", False)])
def test_what_was_filed_since_the_day_the_table_speaks_of_is_newer(filed, behind):
    """Filed on 24 April, the table speaks of 20 February."""
    assert _behind(source_date=filed, filing_type="13G/A", final="2025-12-31", share_class="Class A") is behind


def test_a_last_report_is_the_last_word_on_its_class():
    last = {"filing_type": "13G/A", "source_date": "2024-02-09", "final": "2023-12-31"}
    assert not _behind(**last) and not _behind(**last, before={"source_url": OTHER})
    assert _behind(**last, before={"source_url": SAME})                    # it stood there, and the table was held against it
    assert _behind(**{**last, "share_class": "Class A Common Stock"})      # the table names another class


# ── a 13D/G beside the holder's own quarterly list (Form 13F) ────────────────

LIST = {"filing_type": "13F", "source_date": "2026-09-30", "event_date": None, "until": None}


def _report(about, filed="2026-12-01", form="13G/A", **more) -> dict:
    return {"filing_type": form, "source_date": filed, "event_date": about, "until": None, **more}


@pytest.mark.parametrize("about, filed, the_list_stands", [
    ("2023-12-31", "2024-01-29", True), ("2026-09-29", "2026-11-14", True),      # filed after the quarter, about a day before its end
    ("2026-09-30", "2026-11-14", False), ("2026-11-20", "2026-11-30", False),
    (None, "2026-02-10", True), (None, "2026-11-14", False),                     # without a day of its own it counts from its filing
])
def test_of_a_holders_report_and_its_list_the_one_about_the_later_day_stands(about, filed, the_list_stands):
    report = _report(about, filed)
    assert w._of_an_earlier_day(LIST, report) is the_list_stands
    assert w._of_an_earlier_day(report, LIST) is not the_list_stands             # whichever is read first


def test_an_exit_of_before_the_lists_day_ends_nothing_the_list_names():
    assert w._of_an_earlier_day(LIST, _report("2025-06-30", "2025-08-14", until="2025-06-30"))
    assert not w._of_an_earlier_day(LIST, _report("2026-11-30", "2026-12-02", until="2026-11-30"))


@pytest.mark.parametrize("there, new", [
    ({"filing_type": "13F"}, {"filing_type": "13F"}), ({"filing_type": "13F"}, {"filing_type": "Form 4"}),
    ({"filing_type": "Form 4"}, {"filing_type": "13F"}), ({"filing_type": "DEF 14A"}, {"filing_type": "13F"}),
    ({"filing_type": "13G"}, {"filing_type": "13G/A"}), ({}, {"filing_type": "13G"}), ({}, {"filing_type": "13F"}),
])
def test_only_these_two_are_compared_by_their_day(there, new):
    assert not w._of_an_earlier_day({"source_date": "2026-09-30", **there} if there else {}, {"source_date": "2024-01-29", **new})


def test_a_holding_that_has_ended_keeps_no_later_one_out():
    assert not w._of_an_earlier_day({**LIST, "until": "2026-10-15"}, _report("2023-12-31", "2024-01-29"))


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
