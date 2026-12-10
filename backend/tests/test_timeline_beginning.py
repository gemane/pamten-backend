"""The company's own beginning on its timeline: the year the business began
(`founded`) and the day the register entered the legal entity
(`incorporated_on`) — the two rows the panel shows, as the timeline's first
entries. The timeline had the end (dissolved, merged) and no beginning."""
import pytest

from app.routers.relationships import _beginning_events, _year


def _kinds(events):
    return [(e["kind"], e["since"]) for e in events]


def test_both_facts_are_told_each_as_recorded():
    # Apple: the business began in 1976, Apple Inc. was registered in 1977
    assert _kinds(_beginning_events(1976, "1977-01-03")) == [("incorporated", "1977-01-03"), ("founded", "1976")]


def test_both_are_told_when_they_fall_in_one_year():
    # Alphabet: the register's day does not say when the business began
    assert _kinds(_beginning_events(2015, "2015-07-23")) == [("incorporated", "2015-07-23"), ("founded", "2015")]


def test_one_alone_and_none():
    assert _kinds(_beginning_events(1976, None)) == [("founded", "1976")]
    assert _kinds(_beginning_events(None, "1985-04-18")) == [("incorporated", "1985-04-18")]
    assert _beginning_events(None, None) == []
    assert _beginning_events(None, "") == []


def test_the_events_are_the_company_s_own():
    for event in _beginning_events(1976, "1977-01-03"):
        assert event["party"] is None and event["until"] is None and event["active"] is False


def test_a_founding_year_stays_a_year():
    """Never a made-up 1 January: the source states a year."""
    (event,) = _beginning_events(1690, None)
    assert event["since"] == "1690"


def test_a_year_sorts_as_the_oldest_entry_of_its_year():
    """The timeline sorts by `since`, newest first: a year is shorter than any
    day in it, so "Founded 2015" comes after "Incorporated 2015-07-23"."""
    events = _beginning_events(2015, "2015-07-23") + [{"kind": "role", "since": "2015-01-01"}]
    assert [e["kind"] for e in sorted(events, key=lambda e: e["since"], reverse=True)] == [
        "incorporated", "role", "founded"]


def test_an_incorporation_day_is_cut_to_the_day():
    assert _kinds(_beginning_events(None, "1977-01-03T00:00:00Z")) == [("incorporated", "1977-01-03")]


@pytest.mark.parametrize("value, year", [
    (1976, "1976"), ("1976", "1976"), (862, "0862"), (9999, "9999"),
    (0, None), (-500, None), (10000, None), (None, None), ("", None), ("old", None),
])
def test_what_counts_as_a_year(value, year):
    assert _year(value) == year
