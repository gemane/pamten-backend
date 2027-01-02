"""What a holder has of a company's other classes of shares, as its edge keeps it
(`app/other_classes.py`, findings item 474). Capital World's list of 2026-09-30 on
Zillow, whose Class A its Schedule 13G/A is about."""
import json

import pytest

from app import other_classes as oc

LIST = "https://www.sec.gov/Archives/edgar/data/1422849/000142284926000200/0001422849-26-000200-index.htm"
CLASS_C = {"class": "Class C Capital Stock, par value $0.0001 per share", "shares": 12853905, "percent": 7.2252, "day": "2026-09-30", "url": LIST}


def test_the_rows_come_back_as_they_were():
    rows = [{"class": "Class A Common Stock", "own": True}, CLASS_C]
    assert oc.decode(oc.encode(rows)) == rows
    assert oc.encode([]) is None and oc.encode(None) is None


@pytest.mark.parametrize("value", [None, "", "nonsense", "{}", "7", '["Class A"]', 7, [CLASS_C]])
def test_what_it_does_not_write_is_nothing(value):
    assert oc.decode(value) == [] and oc.told(value) == [] and oc.own_class(value) is None


def test_what_a_list_tells_of_the_others():
    """None of a class is an answer as well."""
    none = {**CLASS_C, "class": "Class D Common Stock", "shares": 0, "percent": None}
    said = oc.encode([{"class": "Class A Common Stock", "own": True}, CLASS_C, none, {"class": "Class E Stock"}, {"shares": 5}])
    assert oc.told(said) == [CLASS_C, none]
    assert oc.own_class(said) == "Class A Common Stock" and oc.own_class(oc.encode([CLASS_C])) is None


def test_the_text_keeps_what_a_reader_sees():
    assert "Aktien für Köln" in oc.encode([{"class": "Aktien für Köln", "shares": 1}])
    assert json.loads(oc.encode([CLASS_C])) == [CLASS_C]


SERIES_B = {"class": "Series B Common Stock", "shares": 2_465_003, "percent": 97.4, "day": "2025-12-15", "url": "https://sec.example.test/b0",
            "form": "13D"}


class TestTheListsAndTheStatements:
    """Two writers, each of whom leaves the other's rows alone (findings item 375)."""

    def test_each_replaces_its_own_rows(self):
        both = oc.with_reports(oc.with_lists(None, [CLASS_C]), [SERIES_B])
        assert oc.decode(both) == [CLASS_C, SERIES_B] == oc.decode(oc.with_lists(oc.with_reports(None, [SERIES_B]), [CLASS_C]))
        newer = {**CLASS_C, "shares": 5}
        assert oc.decode(oc.with_lists(both, [newer])) == [newer, SERIES_B]
        assert oc.decode(oc.with_lists(both, None)) == [SERIES_B] and oc.decode(oc.with_reports(both, [])) == [CLASS_C]
        assert oc.with_lists(oc.with_reports(None, [SERIES_B]), None) == oc.encode([SERIES_B])
        assert oc.with_reports(oc.with_lists(None, None), []) is None
        assert oc.with_reports(both, [SERIES_B]) == both                                  # said again, written as it was

    def test_of_one_class_the_list_counts(self):
        """Caledonia reported 31,020,952 of Zillow's Class C in May 2025, and lists 20,569,882 in September 2026."""
        report = {**SERIES_B, "class": "Class C Capital Stock, par value $0.0001 per share", "shares": 31_020_952}
        assert oc.told(oc.encode([report, CLASS_C])) == [CLASS_C]
        assert oc.told(oc.encode([report, {**CLASS_C, "shares": 0}])) == [{**CLASS_C, "shares": 0}]      # none is an answer too
        assert oc.told(oc.encode([report, SERIES_B])) == [report, SERIES_B]
        plain = {**SERIES_B, "class": "4.75% Series B Cumulative Preferred Shares"}                # no class of the company's shares
        assert oc.told(oc.encode([plain, {**SERIES_B, "form": None}])) == [plain, {**SERIES_B, "form": None}]
