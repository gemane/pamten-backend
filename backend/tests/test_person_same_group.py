"""`person_evidence.CompanySide.one_group` (findings item 231): whether two
persons' companies belong to one group — a reviewer's hint, no evidence."""
import pytest

from app import person_evidence

RR = {"source_id": "gleif", "filing_type": "RR", "ownership_type": "controlling"}
MAJORITY = {"filing_type": "13G", "ownership_type": "majority"}
MINORITY = {"filing_type": "13G/A", "ownership_type": "minority"}


class _Session:
    """Answers the parents query from {company: [(owner, edge)]}; counts the reads."""

    def __init__(self, owners):
        self.owners, self.asked = owners, []

    def run(self, _query, id):
        self.asked.append(id)
        return [{"id": owner, **edge} for owner, edge in self.owners.get(id, [])]


def _side(owners):
    return person_evidence.CompanySide(_Session(owners))


@pytest.mark.parametrize("owners, a, b, one", [
    ({"paypay": [("softbank", MAJORITY)], "advisers": [("softbank", RR)]}, {"paypay"}, {"advisers"}, True),    # sisters
    ({"sub": [("parent", RR)]}, {"parent"}, {"sub"}, True),                                                    # parent, subsidiary
    ({"sub": [("parent", RR)]}, {"sub"}, {"parent"}, True),
    ({"paypay": [("fund", MINORITY)], "advisers": [("fund", MINORITY)]}, {"paypay"}, {"advisers"}, False),     # one investor in both
    ({"paypay": [("fund", MINORITY)], "advisers": [("softbank", RR)]}, {"paypay"}, {"advisers"}, False),
    ({"paypay": [("paypay", RR)]}, {"paypay"}, {"advisers"}, False),                                           # a self-loop is no parent
    ({}, {"paypay"}, {"advisers"}, False),
    ({}, set(), {"advisers"}, False),
    ({"x": [("softbank", RR)], "advisers": [("softbank", RR)]}, {"other", "x"}, {"advisers"}, True),           # any of theirs
])
def test_one_group(owners, a, b, one):
    assert _side(owners).one_group(a, b) is one


def test_a_stake_over_half_is_control():
    side = _side({"paypay": [("softbank", {"filing_type": "13D", "stake_percent": 50.5})],
                  "advisers": [("softbank", RR)]})
    assert side.one_group({"paypay"}, {"advisers"}) is True
    assert _side({"paypay": [("softbank", {"filing_type": "13D", "stake_percent": 49.9})],
                  "advisers": [("softbank", RR)]}).one_group({"paypay"}, {"advisers"}) is False


def test_a_company_is_read_once():
    side = _side({"paypay": [("softbank", MAJORITY)], "advisers": [("softbank", RR)]})
    side.one_group({"paypay"}, {"advisers"})
    side.one_group({"paypay"}, {"advisers"})
    assert sorted(side.session.asked) == ["advisers", "paypay"]


def test_a_nominee_is_not_read(monkeypatch):
    monkeypatch.setattr(person_evidence, "PERSON_MAX_COMPANIES", 1)
    side = _side({"paypay": [("softbank", MAJORITY)], "advisers": [("softbank", RR)]})
    assert side.one_group({"paypay"}, {"advisers", "third"}) is False and side.session.asked == []
