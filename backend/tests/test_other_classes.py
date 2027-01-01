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
    assert oc.encode([]) == "[]" and oc.encode(None) is None                     # an answer, and nobody to ask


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
