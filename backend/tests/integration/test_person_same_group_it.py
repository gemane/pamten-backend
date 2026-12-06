"""Namesakes whose companies belong to one group (findings item 231): the scan
puts them before the bare namesakes for a reviewer — "medium", with the reason
— and merges nobody. Against a real ArcadeDB, through the scan.

The case: Yoshimitsu Goto, an SEC insider of PayPay Corp (no birth date) and a
Companies House officer of SB Global Advisers Limited (born 1963-02) — both
SoftBank's, one by a majority 13G, one by GLEIF's relationship record."""
import pytest

from app import person_evidence

pytestmark = pytest.mark.integration

SEC, CH = "sec:0002114223", "choff:goto"


def _people(it_db, name="Yoshimitsu Goto", ch_birth="1963-02", sec_birth=None):
    for pid, birth in ((SEC, sec_birth), (CH, ch_birth)):
        birth_sql = f", birth_date: '{birth}'" if birth else ""
        it_db.run_command(f"CREATE (:Person {{id: '{pid}', full_name: '{name}'{birth_sql}}})")


def _company(it_db, eid, officer=None):
    it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{eid} ltd', type: 'company'}})")
    if officer:
        it_db.run_command(f"MATCH (p:Person {{id: '{officer}'}}), (e:Entity {{id: '{eid}'}}) "
                          "CREATE (p)-[:HAS_ROLE {role: 'Director'}]->(e)")


def _owns(it_db, owner, eid, **props):
    body = ", ".join(f"{k}: {v!r}" for k, v in props.items())
    it_db.run_command(f"MATCH (o:Entity {{id: '{owner}'}}), (e:Entity {{id: '{eid}'}}) CREATE (o)-[:OWNS {{{body}}}]->(e)")


def _softbank(it_db, paypay=None, advisers=None):
    """PayPay (the SEC insider's) and SB Global Advisers (the UK officer's),
    each under SoftBank by the given edge."""
    _company(it_db, "paypay", SEC)
    _company(it_db, "advisers", CH)
    _company(it_db, "softbank")
    if paypay is not None:
        _owns(it_db, "softbank", "paypay", **paypay)
    if advisers is not None:
        _owns(it_db, "softbank", "advisers", **advisers)


def _group(it_db):
    from app.routers.persons import scan_duplicate_groups
    groups = [g for g in scan_duplicate_groups() if {m["id"] for m in g["members"]} == {SEC, CH}]
    assert len(groups) == 1
    return groups[0]


MAJORITY_13G = {"filing_type": "13G", "ownership_type": "majority"}
RR = {"filing_type": "RR", "ownership_type": "controlling", "source_id": "gleif"}


def test_two_companies_of_one_parent_are_a_hint(it_db):
    _people(it_db)
    _softbank(it_db, paypay=MAJORITY_13G, advisers=RR)
    g = _group(it_db)
    assert g["confidence"] == "medium" and person_evidence.SAME_GROUP in g["reason"]


def test_and_nobody_is_merged_on_it(it_db):
    from app.routers.persons import deduplicate_high_confidence
    _people(it_db)
    _softbank(it_db, paypay=MAJORITY_13G, advisers=RR)
    assert deduplicate_high_confidence(apply=True)["merged_count"] == 0
    assert len(it_db.run_command("MATCH (p:Person) RETURN p.id AS id")) == 2


def test_a_parent_and_its_subsidiary_are_one_group(it_db):
    # Rachel Lord: an insider of BlackRock, Inc. and an officer of BlackRock Group Limited
    _people(it_db, name="Rachel Lord")
    _company(it_db, "parent", SEC)
    _company(it_db, "sub", CH)
    _owns(it_db, "parent", "sub", filing_type="EX-21", ownership_type="controlling")
    g = _group(it_db)
    assert g["confidence"] == "medium" and person_evidence.SAME_GROUP in g["reason"]


@pytest.mark.parametrize("paypay, advisers", [
    (None, RR),                                                           # only one of them is the group's
    ({"filing_type": "13G/A", "ownership_type": "minority"}, RR),         # an investor's stake is no group
    ({"filing_type": "13G", "ownership_type": "controlling"}, RR),        # 20 % and more: a blocking minority
    ({**MAJORITY_13G, "until": "2025-06-30"}, RR),                        # sold since
], ids=["one side", "minority stake", "blocking minority", "ended"])
def test_no_group_no_hint(it_db, paypay, advisers):
    _people(it_db)
    _softbank(it_db, paypay=paypay, advisers=advisers)
    g = _group(it_db)
    assert g["confidence"] == "low" and person_evidence.SAME_GROUP not in g["reason"]


def test_a_counted_majority_is_control(it_db):
    _people(it_db)
    _softbank(it_db, paypay={"filing_type": "13D", "stake_percent": 50.5}, advisers=RR)
    assert _group(it_db)["confidence"] == "medium"


def test_different_birth_dates_stay_likely_distinct(it_db):
    # a father and a son on two boards of the family's group
    _people(it_db, sec_birth="1990-07")
    _softbank(it_db, paypay=MAJORITY_13G, advisers=RR)
    g = _group(it_db)
    assert g["likely_distinct"] and g["confidence"] == "low" and person_evidence.SAME_GROUP not in g["reason"]


def test_a_distinctive_name_says_why_too(it_db):
    # medium by its three words already: the reviewer still reads the reason
    _people(it_db, name="Marc David Comerchero")
    _softbank(it_db, paypay=MAJORITY_13G, advisers=RR)
    g = _group(it_db)
    assert g["confidence"] == "medium" and person_evidence.SAME_GROUP in g["reason"]


def test_a_nominee_is_not_read(it_db, monkeypatch):
    monkeypatch.setattr(person_evidence, "PERSON_MAX_COMPANIES", 1)
    _people(it_db)
    _softbank(it_db, paypay=MAJORITY_13G, advisers=RR)
    _company(it_db, "third", CH)
    assert _group(it_db)["confidence"] == "low"


def test_the_hint_has_no_merge_grade():
    # no evidence: a merge is never logged with it, so it carries no tier
    from app import merge_quality
    assert person_evidence.SAME_GROUP not in merge_quality._SECOND_FACTS
