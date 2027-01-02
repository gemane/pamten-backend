"""app.former_names — a company's former names with the day each ended."""
import pytest

from app.former_names import (ended, ended_keys, entry, gave_up, merge, names, parse, rename_events, same_name,
                              taken_after)


class TestEntryAndParse:
    def test_round_trip(self):
        assert entry("Facebook Inc", "2021-10-27") == "Facebook Inc|2021-10-27"
        assert parse("Facebook Inc|2021-10-27") == ("Facebook Inc", "2021-10-27")

    def test_edgar_timestamp_is_cut_to_the_day(self):
        assert entry("Facebook Inc", "2021-10-27T04:00:00.000Z") == "Facebook Inc|2021-10-27"

    def test_month_and_year_precision_survive(self):
        assert parse(entry("X Ltd", "2021-10")) == ("X Ltd", "2021-10")
        assert parse(entry("X Ltd", "2021")) == ("X Ltd", "2021")

    def test_no_date_and_garbage_date(self):
        assert entry("X Ltd", None) == "X Ltd|"
        assert entry("X Ltd", "27/10/2021") == "X Ltd|"
        assert parse("X Ltd|") == ("X Ltd", None)
        assert parse("X Ltd|yesterday") == ("X Ltd", None)

    def test_a_pipe_inside_the_name_survives(self):
        assert parse(entry("A|B Holdings", "2020-01-01")) == ("A|B Holdings", "2020-01-01")

    def test_bare_name_parses_undated(self):
        assert parse("Facebook Inc") == ("Facebook Inc", None)

    def test_empty_name_is_nothing(self):
        assert entry("", "2020-01-01") is None
        assert entry("  ", None) is None


class TestNames:
    def test_plain_names_in_order_deduped(self):
        assert names(["B Ltd|2020-01-01", "A Ltd|", "b ltd|2019-01-01", "C Ltd"]) == ["B Ltd", "A Ltd", "C Ltd"]

    def test_none(self):
        assert names(None) == []


class TestMerge:
    def test_union_keeps_existing_order_first(self):
        assert merge(["A|2020-01-01"], ["B|2021-01-01", "A|2020-01-01"]) == ["A|2020-01-01", "B|2021-01-01"]

    def test_a_date_fills_in_an_undated_name_either_way_round(self):
        assert merge(["Facebook Inc|"], ["Facebook Inc|2021-10-27"]) == ["Facebook Inc|2021-10-27"]
        assert merge(["Facebook Inc|2021-10-27"], ["facebook inc"]) == ["Facebook Inc|2021-10-27"]

    def test_the_same_name_with_two_dates_is_two_renames(self):
        # a company renamed away and back again
        assert merge(["A|2010-01-01"], ["A|2020-01-01"]) == ["A|2010-01-01", "A|2020-01-01"]

    def test_bare_names_are_taken_and_dated_entries_dedupe_exactly(self):
        assert merge(None, ["Old Co", "Old Co|2001-01-01", "OLD CO|2001-01-01"]) == ["Old Co|2001-01-01"]

    def test_empty(self):
        assert merge(None, None) == []
        assert merge(["A|2020-01-01"], None) == ["A|2020-01-01"]


class TestRenameEvents:
    FORMER = ["BRIGHTSTAR 20:20 UK LIMITED|2021-08-20", "20:20 MOBILE 1 LIMITED|2013-11-27"]

    def test_oldest_first_each_naming_what_followed(self):
        evs = rename_events("LIKEWIZE SERVICES UK LIMITED", self.FORMER)
        assert [(e["since"], e["former_name"], e["new_name"]) for e in evs] == [
            ("2013-11-27", "20:20 MOBILE 1 LIMITED", "BRIGHTSTAR 20:20 UK LIMITED"),
            ("2021-08-20", "BRIGHTSTAR 20:20 UK LIMITED", "LIKEWIZE SERVICES UK LIMITED"),
        ]
        assert all(e["kind"] == "renamed" and e["until"] is None and e["active"] is False for e in evs)

    def test_undated_names_have_no_place_on_a_timeline(self):
        assert rename_events("Now Ltd", ["Then Ltd|", "Then Ltd"]) == []

    def test_a_former_name_equal_to_the_current_one_says_nothing(self):
        assert rename_events("Acme Ltd", ["ACME LTD|2020-01-01"]) == []

    def _steps(self, current, *entries):
        return [(e["former_name"], e["new_name"]) for e in rename_events(current, list(entries))]

    def test_the_name_in_force_listed_among_the_former_ones_is_no_rename(self):
        """Findings item 337: EDGAR lists Morgan Stanley's own name as a former
        one, up to the day of its last check."""
        assert self._steps("MORGAN STANLEY", "MORGAN STANLEY|2026-12-22", "MORGAN STANLEY DEAN WITTER & CO|2002-07-12") \
            == [("MORGAN STANLEY DEAN WITTER & CO", "MORGAN STANLEY")]

    def test_another_spelling_is_no_rename(self):
        assert self._steps("Apple Inc.", "APPLE INC|2019-08-05", "APPLE COMPUTER INC|2007-01-04") \
            == [("APPLE COMPUTER INC", "APPLE INC")]
        # also between two former names: Franklin Resources until it became Franklin Templeton
        assert self._steps("FRANKLIN TEMPLETON INC", "FRANKLIN RESOURCES INC|2026-08-13", "FRANKLIN RESOURCES, INC.|2026-08-14") \
            == [("FRANKLIN RESOURCES, INC.", "FRANKLIN TEMPLETON INC")]

    def test_a_name_left_and_taken_back_is_two_renames(self):
        assert self._steps("Old Co", "Old Co|2010-01-01", "New Co|2015-01-01") == [("Old Co", "New Co"), ("New Co", "Old Co")]

    def test_no_current_name_leaves_the_last_successor_open(self):
        assert rename_events(None, ["Old|2020-01-01"])[0]["new_name"] is None

    def test_nothing(self):
        assert rename_events("X", None) == []


class TestSameName:
    @pytest.mark.parametrize("a, b", [
        ("J P MORGAN CHASE & CO", "JPMORGAN CHASE & CO"), ("DICKS SPORTING GOODS INC", "DICK'S SPORTING GOODS, INC."),
        ("Nestlé S.A.", "NESTLE SA"), ('ПАО "Газпром"', "ПАО ГАЗПРОМ"), ("iSHARES INC", "iShares, Inc."), ("CASCADE INVESTMENT LLC", "CASCADE INVESTMENT, L.L.C.")])
    def test_one_name_in_two_spellings(self, a, b):
        assert same_name(a, b) and same_name(b, a)

    @pytest.mark.parametrize("a, b", [
        ("AMERICA MOVIL SA DE CV", "AMERICA MOVIL SAB DE CV"), ('"НЕСТЛЕ БЪЛГАРИЯ" АД', '"НЕСТЛЕ БЪЛГАРИЯ" ЕАД'),
        ("ソニーモバイルコミュニケーションズ株式会社", "ソニー株式会社"), ("Fund III LP", "Fund IV LP"), ("***", "---"), (None, None), ("", "X")])
    def test_two_names(self, a, b):
        assert not same_name(a, b)


class TestEnded:
    """A name has a time span: the last day it was in force (2026-10-30)."""
    BLACKROCK = ["New BlackRock, Inc.|2006-09-29", "BlackRock, Inc.|2006-10-05", "BlackRock Inc.|2024-09-26"]

    def test_today_every_dated_former_name_has_ended_and_so_has_an_undated_one(self):
        assert ended(self.BLACKROCK) == ["New BlackRock, Inc.", "BlackRock, Inc.", "BlackRock Inc."]
        assert ended(["Then Ltd|"]) == ["Then Ltd"]

    def test_on_a_past_day_only_the_names_that_had_stopped_by_then(self):
        assert ended(self.BLACKROCK, "2020-01-01") == ["New BlackRock, Inc.", "BlackRock, Inc."]
        # the last day in force is still in force
        assert ended(self.BLACKROCK, "2024-09-26") == ["New BlackRock, Inc.", "BlackRock, Inc."]
        # an undated name may still have applied on a past day
        assert ended(["Then Ltd|"], "2020-01-01") == []

    def test_a_key_still_in_force_through_another_spelling_has_not_ended(self):
        assert ended_keys(self.BLACKROCK, "BlackRock Finance, Inc.") == {"new blackrock", "blackrock"}
        # 2020: "BlackRock, Inc." had ended, "BlackRock Inc." (one key) had not
        assert ended_keys(self.BLACKROCK, "BlackRock Finance, Inc.", "2020-01-01") == {"new blackrock"}

    def test_the_current_name_never_ends(self):
        assert ended_keys(["ACME LTD|2020-01-01"], "Acme Ltd") == set()

    def test_nothing(self):
        assert ended(None) == [] and ended_keys(None, "X") == set()


class TestGaveUp:
    """A name that passed on to another company between two days (findings
    item 469): the old BlackRock filed as "BlackRock Inc." and is BlackRock
    Finance, Inc. since the autumn of 2024."""
    OLD = {"name": "BlackRock Finance, Inc.", "former_names": TestEnded.BLACKROCK}

    @pytest.mark.parametrize("after, by, gone", [
        ("2024-01-31", "2026-03-26", True),       # its 13G, and the proxy that names "BlackRock, Inc."
        ("2024-09-26", "2024-09-27", True),       # the last day in force, and the first without it
        ("2024-01-31", "2024-08-01", False),      # still its own when the table was made
        ("2025-02-05", "2026-03-26", False),      # filed under the new name: it speaks for itself
        ("", "2026-03-26", False)])               # nobody knows when it filed
    def test_between_two_days(self, after, by, gone):
        assert gave_up(self.OLD, "BlackRock, Inc.", after, by) is gone

    @pytest.mark.parametrize("node, name", [
        ({"name": "T. Rowe Price Associates, Inc.", "former_names": []}, "T. Rowe Price Group, Inc."),   # never its name
        ({"name": "BlackRock Finance, Inc.", "former_names": ["BlackRock Inc.|"]}, "BlackRock, Inc."),   # nobody knows since when
        ({"name": "BlackRock, Inc.", "former_names": TestEnded.BLACKROCK}, "BlackRock, Inc."),           # it has the name again
        (OLD, None), (OLD, "Inc."), ({}, "BlackRock, Inc."), (None, "BlackRock, Inc.")])
    def test_not_given_up(self, node, name):
        assert gave_up(node, name, "2024-01-31", "2026-03-26") is False

    def test_a_name_only_gleif_dates(self):
        assert gave_up({"name": "BlackRock Finance, Inc.", "gleif_former_names": ["BLACKROCK, INC.|2024-09-30"]},
                       "BlackRock, Inc.", "2024-01-31", "2026-03-26") is True


class TestTakenAfter:
    """The names a company did not bear yet on the day it signed something
    (findings item 479): Barclays Global Investors reported its Apple shares in
    2007, and is BlackRock Institutional Trust Company since BlackRock bought it."""
    TRUST = "BlackRock Institutional Trust Company, N.A."
    BARCLAYS = ["BARCLAYS GLOBAL INVESTORS NA /CA/|2009-12-10", "BZW BARCLAYS GLOBAL INVESTORS NA|1999-06-09"]

    @pytest.mark.parametrize("day, later", [
        ("1998-02-01", {"barclays global investors na", "blackrock institutional trust company na"}),
        ("2007-01-18", {"blackrock institutional trust company na"}),
        ("2009-12-10", {"blackrock institutional trust company na"}),   # the last day of the name before it
        ("2009-12-11", set()),
        ("2026-01-02", set()),
        ("", set())])                                                   # nobody knows when it signed
    def test_a_name_begins_when_the_one_before_it_ends(self, day, later):
        assert taken_after(self.BARCLAYS, self.TRUST, day) == later
        assert taken_after(self.BARCLAYS[::-1], self.TRUST, day) == later      # in whatever order they are stored

    @pytest.mark.parametrize("former, current", [
        (None, TRUST), ([], TRUST),                                     # no other name known
        (["Barclays Global Investors|"], TRUST),                        # nobody knows until when
        (["J P MORGAN CHASE & CO|2004-07-20"], "JPMORGAN CHASE & CO"),  # one name in two spellings
        (["Old Co|2010-01-01"], None),
        (["Acme|2010-01-01", "New Acme|"], "New Acme")])                # an undated entry may be of any time
    def test_no_name_known_to_be_of_later(self, former, current):
        assert taken_after(former, current, "2003-02-14") == set()

    def test_a_name_left_and_taken_back_is_its_own_on_the_day(self):
        former = ["Old Co|2010-01-01", "New Co|2015-01-01"]
        assert taken_after(former, "Old Co", "2008-02-14") == {"new"}

    def test_the_name_in_force_listed_among_the_former_ones(self):
        # EDGAR lists it up to the day of its last check (findings item 337)
        former = ["MORGAN STANLEY|2026-12-22", "MORGAN STANLEY DEAN WITTER & CO|2002-07-12"]
        assert taken_after(former, "MORGAN STANLEY", "2010-02-12") == set()
        assert taken_after(former, "MORGAN STANLEY", "2001-02-12") == {"morgan stanley"}


class TestOfNode:
    """A node's former names from both properties (findings item 16a): the
    writers' own and GLEIF's, which its bulk writer overwrites."""

    def test_union_and_a_date_wins(self):
        from app.former_names import of_node
        node = {"former_names": ["BlackRock Funding, Inc. /DE|2024-10-01", "Acme|"],
                "gleif_former_names": ["BLACKROCK FUNDING, INC.|2024-09-30", "acme|2001-02-03"]}
        assert of_node(node) == ["BlackRock Funding, Inc. /DE|2024-10-01", "acme|2001-02-03",
                                 "BLACKROCK FUNDING, INC.|2024-09-30"]

    def test_either_alone_and_none(self):
        from app.former_names import of_node
        assert of_node({"gleif_former_names": ["Old|"]}) == ["Old|"]
        assert of_node({"former_names": ["Old|2020-01-01"]}) == ["Old|2020-01-01"]
        assert of_node({}) == [] and of_node(None) == []



def test_a_merge_unions_both_former_name_lists_and_the_trading_names():
    from app.scraper.maintenance import _merge_entity_props
    keep = {"id": "sec:1", "name": "BlackRock, Inc.", "former_names": ["BlackRock Funding, Inc. /DE|2024-10-01"],
            "gleif_trading_names": ["BLK"]}
    dead = {"id": "lei:X", "name": "BlackRock, Inc.", "gleif_former_names": ["BLACKROCK FUNDING, INC.|2024-09-30"],
            "gleif_trading_names": ["BlackRock"]}
    out = _merge_entity_props(keep, dead)
    assert out["gleif_former_names"] == ["BLACKROCK FUNDING, INC.|2024-09-30"]
    assert "former_names" not in out                         # the survivor's own list is complete
    assert out["gleif_trading_names"] == ["BLK", "BlackRock"]
