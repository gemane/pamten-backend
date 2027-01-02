"""The /rebuild kit's records and the search through them for contradictions (the user, 2026-12-28).

The rules ran once by hand and found what nobody had seen. They run with every rebuild now, so
each needs its case here: a rule that asks for a field no record has never finds anything, and
nothing would say so."""
import importlib.util
import json
import pathlib

import pytest

from app.db import schema
from app.searchable import COMPANY_FIELDS, of_company

KIT = pathlib.Path(__file__).resolve().parents[2] / ".claude" / "skills" / "rebuild" / "kit"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, KIT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


records, contradictions, diff = _load("records"), _load("contradictions"), _load("diff_snapshots")
comparing = diff.compare_records

TODAY = "2026-12-28"
OWNER, ISSUER, JANE = "lei:5493006MHB84DD0ZWV18", "sec:0000000002", "sec:0000000003"
SOUND = {
    "Entity": [{"@rid": "#1:0", "id": OWNER, "name": "Example Holding Inc.", "lei_id": "5493006MHB84DD0ZWV18"},
               {"@rid": "#1:1", "id": ISSUER, "name": "Example Corp", "sec_cik": "0000000002", "founded": 2000,
                "incorporated_on": "2000-03-01", "country": "US", "jurisdiction_code": "US-DE",
                "hq_lat": 40.7, "hq_lng": -74.0, "aliases": ["Example Corporation"]}],
    "Person": [{"@rid": "#2:0", "id": JANE, "full_name": "Jane Example", "sec_cik": "0000000003",
                "birth_date": "1960-04"}],
    "VotingGroup": [],
    "OWNS": [{"@rid": "#3:0", "@out": "#1:0", "@in": "#1:1", "source_id": "sec-edgar", "filing_type": "13G",
              "source_date": "2020-02-14", "since": "2019-12-31", "stake_percent": 10.0, "shares": 100.0,
              "shares_outstanding": 1000.0}],
    "HAS_ROLE": [{"@rid": "#4:0", "@out": "#2:0", "@in": "#1:1", "source_id": "sec-edgar", "role": "Director",
                  "since": "2010-05-01"}],
    "Claim": [{"@rid": "#5:0", "kind": "owns", "source_id": "sec-edgar", "from_id": OWNER, "to_id": ISSUER},
              {"@rid": "#5:1", "kind": "role", "source_id": "sec-edgar", "from_id": JANE, "to_id": ISSUER}],
}


def _graph(change=(), more=()):
    """The sound graph with fields of single records changed ({(type, row): fields}) and records added.
    Everybody is found by all they are called, unless a case says otherwise."""
    graph = {t: [dict(r) for r in rows] for t, rows in SOUND.items()}
    for (t, row), fields in dict(change).items():
        graph[t][row].update(fields)
    for t, row in more:
        graph.setdefault(t, []).append(dict(row))
    for t in ("Entity", "Person", "VotingGroup"):
        for r in graph[t]:
            r.setdefault("search_text", of_company({**r, "name": r.get("name") or r.get("full_name")}))
    return graph


HOLDING, SEAT = SOUND["OWNS"][0], SOUND["HAS_ROLE"][0]
OWNS, ROLE, E0, E1, P0 = ("OWNS", 0), ("HAS_ROLE", 0), ("Entity", 0), ("Entity", 1), ("Person", 0)
FORM = "https://www.sec.gov/Archives/edgar/data/2/000000000221000001/0000000002-21-000001-index.htm"
ENDED = {"until": "2021-01-01", "until_source_url": FORM}
OTHER_CLASS = {"class": "Class C Capital Stock", "shares": 300, "percent": 3.0, "day": "2026-09-30", "url": FORM}
BY_LIST = {"counts_unissued": True, "held_shares": 60, "held_percent": 6.0, "held_day": "2026-09-30", "held_url": FORM}
OFFICERS = "https://find-and-update.company-information.service.gov.uk/company/00000001/officers"
JANES = (("OWNS", {**HOLDING, "@rid": "#3:1", "@out": "#2:0"}), ("Claim", {"kind": "owns", "from_id": JANE, "to_id": ISSUER}))



def _two_groups(held=(), **second):
    """Two filing groups that hold ISSUER: Example's with one affiliate, and Sample's with Example, who files for it no
    more — ``second``: what of Sample's is different, ``held``: what of its holding."""
    rows = []
    for n, (name, keys, days) in enumerate((("Example", ["1|example", "|affiliate"], ["2025-03-01", "2024-11-08"]),
                                            ("Sample", ["|sample", "|example"], ["2024-11-08", "2026-04-30"]))):
        group = {"@rid": f"#6:{n}", "id": f"{n}3333333-3333-3333-3333-333333333333", "name": f"Joint filing · {name}",
                 "member_keys": keys, "continued_days": days, **(second if n else {})}
        rows += [("VotingGroup", group), ("OWNS", {**HOLDING, "@rid": f"#3:{n + 1}", "@out": f"#6:{n}", **(dict(held) if n else {})}),
                 ("Claim", {"kind": "owns", "from_id": group["id"], "to_id": ISSUER})]
    return rows


def _older_report(name="Sample Capital LP", **more):
    """ISSUER's holder ``name`` by a report of 2019, a year before that of Example Holding Inc."""
    return [("Entity", {"@rid": "#1:2", "id": "sec:0000000004", "name": name, "sec_cik": "0000000004"}),
            ("OWNS", {**HOLDING, "@rid": "#3:1", "@out": "#1:2", "source_date": "2019-02-14", "since": "2018-12-31", **more}),
            ("Claim", {"kind": "owns", "from_id": "sec:0000000004", "to_id": ISSUER})]


def _a_group(*keys, kind="joint_filing"):
    """A filing group whose statement of 2020 on ISSUER names the parties ``keys``."""
    group = {"@rid": "#6:0", "id": "33333333-3333-3333-3333-333333333333", "name": "Joint filing", "kind": kind, "member_keys": list(keys)}
    return [("VotingGroup", group), ("OWNS", {**HOLDING, "@rid": "#3:2", "@out": "#6:0", "filing_type": "13D"}),
            ("Claim", {"kind": "owns", "from_id": group["id"], "to_id": ISSUER})]


#: Example Holding's 13G as a joint one, by a co-filer whose name EDGAR writes in another order
JOINT = {OWNS: {"co_filers": '[{"name":"LP Sample, Capital","type":"PN"}]'}}

#: (rule, what of the sound graph is changed, records added)
CASES = [
    ("one Schedule 13D under two groups", {}, _two_groups()),
    ("one Schedule 13D under two groups", {}, _two_groups(member_keys=["|sample", "1|e. example"])),     # one number, two spellings
    ("co-filer that states more than the joint holding",
     {OWNS: {"co_filers": '[{"name":"A","shares":90},{"name":"B","percent":10.1},{"name":"C","percent":12.5}]'}}, ()),
    ("co-filer that states more than the joint holding",
     {OWNS: {"filed_stake_percent": 9.0, "co_filers": '[{"name":"A","percent":9.4}]'}}, ()),
    ("open holding of a party to a newer joint report", JOINT, _older_report()),
    ("open holding of a party to a newer joint report", {}, _older_report() + _a_group("0000000004|another name")),
    ("open holding of a party to a newer joint report", {}, _older_report() + _a_group("|capital lp sample")),
    ("holding ends before it begins", {OWNS: {"until": "2018-06-30"}}, ()),
    ("holding ends in the future", {OWNS: {"until": "2027-06-30"}}, ()),
    ("holding begins in the future", {OWNS: {"since": "2027-06-30"}}, ()),
    ("open holding of a dissolved company", {E0: {"dissolved_on": "2024-06-30"}}, ()),
    ("open holding in a dissolved company", {E1: {"dissolved_on": "2024-06-30"}, ROLE: ENDED}, ()),
    ("open holding of a dead person", {P0: {"death_date": "2024-06-30"}, ROLE: ENDED}, JANES),
    ("one holding open twice", {}, [("OWNS", {**HOLDING, "@rid": "#3:1"})]),
    ("holding older than its owner", {P0: {"birth_date": "2020-04"}, ROLE: {"since": None}}, JANES),
    ("holding older than the company held", {OWNS: {"since": "1999-12-31"}}, ()),
    ("shares by the total are not the percentage", {OWNS: {"stake_percent": 2.3}}, ()),
    ("more held than the percentage says", {OWNS: {"held_percent": 10.4}}, ()),
    ("ended holding by a later share total", {OWNS: {**ENDED, "denominator_date": "2021-06-30"}}, ()),
    ("ended and marked as outdated", {OWNS: {**ENDED, "stale": True, "stale_reason": "final_report"}}, ()),
    ("outdated without a reason", {OWNS: {"stale": True}}, ()),
    ("outdated though its holder's own list names the shares",
     {OWNS: {"stale": True, "stale_reason": "final_report", "own_list_day": "2026-09-30", "own_list_url": FORM, "own_list_why": "final_report"}}, ()),
    ("figure of a holder's list without the list", {OWNS: {"own_list_percent": 2.0, "own_list_day": "2026-09-30", "own_list_shares": 20.0}}, ()),
    ("figure of a holder's list without the list", {OWNS: {"own_list_why": "final_report"}}, ()),
    ("a holder's list that says nothing beside a statement in force", {OWNS: {"own_list_day": "2026-09-30", "own_list_url": FORM}}, ()),      # item 493
    *(("issued shares by a list without the list or the count they are of", {OWNS: {**BY_LIST, gone: None}}, ())      # item 252
      for gone in ("held_url", "held_shares", "counts_unissued")),
    ("issued shares by a list beside a statement that has run out", {OWNS: {**BY_LIST, "stale": True, "stale_reason": "final_report"}}, ()),
    ("at least a share that is not stated", {OWNS: {"company_partial": True}}, ()),
    *(("shares of another class without the list or the statement that names them", {OWNS: {"other_classes": json.dumps([{**OTHER_CLASS, gone: None}])}}, ())
      for gone in ("class", "day", "url")),
    ("holding without a source", {OWNS: {"source_id": None}}, ()),
    ("seat ends before it begins", {ROLE: {**ENDED, "until": "2009-01-01"}}, ()),
    ("seat begins in the future", {ROLE: {"since": "2027-01-01"}}, ()),
    ("open seat of a dead person", {P0: {"death_date": "2024-06-30"}}, ()),
    ("open seat at a dissolved company", {E1: {"dissolved_on": "2024-06-30"}, OWNS: ENDED}, ()),
    ("open seat at over 95", {P0: {"birth_date": "1930"}}, ()),
    ("one seat open twice", {}, [("HAS_ROLE", {**SEAT, "@rid": "#4:1", "role": "director"})]),
    ("one seat ended twice", {ROLE: ENDED}, [("HAS_ROLE", {**SEAT, **ENDED, "@rid": "#4:1", "role": "director"})]),
    ("seat ended without the record of its end", {ROLE: {"until": "2021-01-01"}}, ()),
    *(("one source's name over another's link", change, ()) for change in (
        {ROLE: {"source_id": "wikidata", "source_url": FORM}}, {OWNS: {"source_id": "gleif", "source_url": FORM}},
        {OWNS: {"source_url": "https://www.wikidata.org/wiki/Q42"}})),
    ("seat held under 18", {P0: {"birth_date": "1995-04-02"}}, ()),
    ("seat older than the company", {ROLE: {"since": "1999-00-00"}}, ()),
    *((f"two companies with one {key}", {E0: {key: "5493006MHB84DD0ZWV18"}, E1: {key: "5493006MHB84DD0ZWV18"}}, ())
      for key in contradictions.COMPANY_IDS),
    *((f"two persons with one {key}", {P0: {key: "Q42"}},
       [("Person", {"@rid": "#2:1", "id": "wd:Q42", "full_name": "J. Example", key: "Q42"}),
        ("HAS_ROLE", {**SEAT, "@rid": "#4:1", "@out": "#2:1"}),
        ("Claim", {"kind": "role", "from_id": "wd:Q42", "to_id": ISSUER})]) for key in contradictions.PERSON_IDS),
    ("company without a name", {E1: {"name": ""}}, ()),
    ("person without a name", {P0: {"full_name": None}}, ()),
    ("company name with stray spaces", {E1: {"name": "Example  Corp"}}, ()),
    ("person name with stray spaces", {P0: {"full_name": "Jane Example "}}, ()),
    ("company name with HTML codes", {E1: {"name": "Example &amp; Sons"}}, ()),
    ("company name with control characters", {E1: {"name": "Example\u0093 Corp\ufffd"}}, ()),
    ("person name wrongly decoded", {P0: {"full_name": "SÃ¸ren Example"}}, ()),
    ("company with its own name among the others", {E1: {"aliases": ["Example Corp"]}}, ()),
    ("person with its own name among the others", {P0: {"aliases": ["Jane Example"]}}, ()),
    *((f"{word} not found by a name of its own", {at: {field: value, "search_text": found}}, ()) for word, at, field, value, found in (
        ("company", E1, "aliases", ["Example Works"], "Example Corp"), ("company", E1, "former_names", ["Old Corp|2020-01-01"], "example corp"),
        ("company", E1, "gleif_former_names", ["Pre|Corp|"], "Example Corp"), ("company", E1, "registration_number", "0815", "Example Corp"),
        ("company", E1, "description", "a maker", "Example Corporation Corp"), ("company", E0, "name", "Example Holding SE", None),
        ("person", P0, "aliases", ["J. Sample"], "Jane Example"), ("person", P0, "full_name", "Kim Example", "Jane Example"))),
    ("group not found by a name of its own", {}, [
        ("VotingGroup", {"@rid": "#6:0", "id": "33333333-3333-3333-3333-333333333333", "name": "Two parties", "search_text": "Two"}),
        ("OWNS", {**HOLDING, "@rid": "#3:1", "@out": "#6:0"}),
        ("Claim", {"kind": "owns", "from_id": "33333333-3333-3333-3333-333333333333", "to_id": ISSUER})]),
    ("LEI with wrong check digits", {E0: {"lei_id": "5493006MHB84DD0ZWV81"}}, ()),
    ("company ends before it begins", {E1: {"dissolved_on": "1999-01-01", "founded": None}, OWNS: ENDED, ROLE: ENDED}, ()),
    ("company ends before it begins", {E1: {"dissolved_on": "2000-02-01"}, OWNS: ENDED, ROLE: ENDED}, ()),
    ("company begins in the future", {E0: {"founded": 2027}}, ()),
    ("company dissolved in the future", {E1: {"dissolved_on": "2027-01-01"}, OWNS: ENDED, ROLE: ENDED}, ()),
    ("country that is no two-letter code", {E0: {"country": "Austria"}}, ()),
    ("country and place of registration differ", {E1: {"country": "CA"}}, ()),
    ("half a coordinate", {E0: {"reg_lat": 48.2}}, ()),
    ("coordinate that is nowhere", {E1: {"hq_lat": 0.0, "hq_lng": 0.0}}, ()),
    ("coordinate that is nowhere", {E0: {"reg_lat": 48.2, "reg_lng": 200.0}}, ()),
    ("person died before being born", {P0: {"death_date": "1950-01-01"}, ROLE: ENDED}, ()),
    ("person name with digits", {P0: {"full_name": "Jane Example (1)"}}, ()),
    ("person with a company's name", {P0: {"full_name": "Jane Example Family Trust"}}, ()),
    ("claim about a record that is gone", {}, [("Claim", {"kind": "owns", "from_id": "lei:GONE", "to_id": ISSUER})]),
    ("holding without a claim", {("Claim", 0): {"kind": "succession"}}, ()),
    ("seat without a claim", {("Claim", 1): {"to_id": OWNER}}, ()),
    ("history of a record that is gone", {}, [("StakeHistory", {"from_id": "lei:GONE", "to_id": ISSUER, "as_of": "2020-01-01"})]),
    ("industry code of a company that is gone", {}, [("IndustryCode", {"entity_id": "lei:GONE", "code": "6010"})]),
    ("forwarding to a record that is gone", {}, [("MergedId", {"old_id": "sec:1", "new_id": "lei:GONE"})]),
    ("forwarded id still in use", {}, [("MergedId", {"old_id": ISSUER, "new_id": OWNER})]),
    ("company tied to nothing", {}, [("Entity", {"@rid": "#1:2", "id": "lei:ALONE", "name": "Alone Ltd"})]),
    ("person tied to nothing", {}, [("Person", {"@rid": "#2:1", "id": "wd:Q1", "full_name": "Kim Example"})]),
    ("group tied to nothing", {}, [("VotingGroup", {"@rid": "#6:0", "id": "33333333-3333-3333-3333-333333333333", "name": "Two parties"})]),
]


class TestTheRules:
    @pytest.mark.parametrize(("rule", "change", "more"), CASES, ids=[c[0] for c in CASES])
    def test_a_contradiction_is_found_by_its_own_rule_alone(self, rule, change, more):
        found = contradictions.find(_graph(change, more), TODAY)
        assert list(found) == [rule] and len(found[rule]) == 1, found

    @pytest.mark.parametrize(("change", "more"), [
        ({}, ()),
        ({OWNS: {"since": "2000-01-15"}}, ()),                      # held in the year it was founded
        ({OWNS: {"since": "2000"}, E1: {"founded": 2000}}, ()),
        ({OWNS: {"until": "2019"}}, ()),                            # a year is not before a day of it
        ({OWNS: {**ENDED, "since": "2021-01-01"}}, ()),             # ended on the day it began
        ({OWNS: {"stake_percent": 10.9}}, ()),                      # a rounded percentage
        ({OWNS: {"stake_percent": 2.3, "count_contradicts_percent": True}}, ()),    # said already
        ({OWNS: {"held_percent": 10.0}}, ()),
        ({OWNS: BY_LIST}, ()), ({OWNS: {**BY_LIST, "held_shares": 0, "held_percent": 0.0}}, ()), ({OWNS: {"counts_unissued": True}}, ()),
        ({OWNS: {"denominator_date": "2021-06-30"}}, ()),           # a holding of today
        ({OWNS: {**ENDED, "denominator_date": "2021-01-01"}}, ()),  # a total of its last day, and one of before
        ({OWNS: {**ENDED, "denominator_date": "2020-06-30"}}, ()),
        ({OWNS: {"stale": True, "stale_reason": "final_report"}}, ()),
        ({OWNS: {"company_percent": 2.4, "company_partial": True, "other_classes": json.dumps(      # item 474
            [{"class": "Class A Common Stock", "own": True}, {**OTHER_CLASS, "shares": 0}, {"unequal": True}])}}, ()),
        ({ROLE: {**ENDED, "until": "2027-03-31"}}, ()),             # a departure that is announced (item 415)
        ({ROLE: ENDED}, [("HAS_ROLE", {**SEAT, **ENDED, "@rid": "#4:1", "since": "2001", "until": "2005-05-01"})]),
        ({ROLE: {"source_id": "wikidata", "until": "2021-01-01"}}, ()),     # an item states an end, no record of it
        ({ROLE: {"source_url": FORM}, OWNS: {"source_url": FORM}}, ()),
        ({ROLE: {"source_id": "ch-officers", "source_url": OFFICERS}}, ()),
        ({ROLE: {"source_id": "wikidata", "source_url": "https://example.com/board"}}, ()),
        ({ROLE: {"role": "Founder"}, P0: {"death_date": "2024-06-30"}}, ()),
        ({ROLE: ENDED, P0: {"birth_date": "1920"}}, ()),
        ({}, [("HAS_ROLE", {**SEAT, "@rid": "#4:1", "role": "Chair"})]),
        ({}, [("OWNS", {**HOLDING, "@rid": "#3:1", "until": "2015-01-01", "since": "2012-01-01"})]),
        ({}, [("OWNS", {**HOLDING, "@rid": "#3:1", "source_id": "gleif"})]),
        ({}, [("MergedId", {"old_id": "sec:1", "new_id": "sec:2"}), ("MergedId", {"old_id": "sec:2", "new_id": OWNER})]),
        ({E0: {"country": "PR", "jurisdiction_code": "PR"}}, ()),
        *(({}, _two_groups(**other)) for other in (                 # two groups, two schedules (item 383)
            {"continued_days": ["2024-11-09", "2025-03-01"]}, {"continued_days": []}, {"member_keys": ["|sample", "2|other"]},
            {"held": ENDED})),
        ({}, [(t, {**r, "continued_days": None} if t == "VotingGroup" else r) for t, r in _two_groups()]),
        # the filer's own line, a co-filer with less, one within the rounding (item 385)
        ({OWNS: {"co_filers": '[{"own":true,"percent":12.0},{"name":"A","percent":4.0},{"name":"B","percent":10.05}]'}}, ()),
        ({OWNS: {"filing_type": "PSC", "co_filers": '[{"name":"A","percent":12.0}]'}}, ()),
        *((JOINT, _older_report(**other)) for other in (            # reported since, over, of a stranger, by another rulebook
            {"source_date": "2020-02-14"}, {"source_date": "2020-08-14"}, {**ENDED, "until": "2020-01-31"}, {"name": "Sample Capital II LP"},
            {"filing_type": "13F"})),
        ({}, _older_report() + _a_group("0000000004|sample capital lp", kind="voting_pact")),       # each with a holding of its own
        ({}, _older_report() + _a_group("0000000005|another name")),
        # the day a former name ended is no word of it; how it is written in the text does not matter
        ({E1: {"aliases": ["EXAMPLE, Corp!"], "former_names": ["Corp|2020-01-01", "Example"], "search_text": "Example CORP"}}, ()),
    ])
    def test_what_is_no_contradiction_is_left_alone(self, change, more):
        assert contradictions.find(_graph(change, more), TODAY) == {}

    def test_every_field_a_rule_asks_for_exists(self):
        asked = set()

        class Record(dict):
            def __init__(self, kind, fields):
                super().__init__(fields)
                self.kind = kind

            def get(self, key, default=None):
                asked.add((self.kind, key))
                return super().get(key, default)

            def __getitem__(self, key):
                asked.add((self.kind, key))
                return super().__getitem__(key)

        for _, change, more in CASES:
            graph = {t: [Record(t, r) for r in rows] for t, rows in _graph(change, more).items()}
            contradictions.find(graph, TODAY)
        ledger, nodes = schema.all_properties(), set(records.NODES)
        # an end of a line is asked without knowing whether it is a company, a person or a group
        unknown = {(kind, key) for kind, key in asked if not key.startswith("@")
                   and not any((k, key) in ledger for k in (nodes if kind in nodes else {kind}))}
        assert len(asked) > 60 and unknown == set()

    def test_a_company_s_names_are_the_ones_the_app_searches(self):
        assert contradictions.SEARCHED["Entity"] == COMPANY_FIELDS

    def test_every_name_that_finds_nobody_is_said(self):
        lost = {"aliases": ["Example Works", "Example"], "registration_number": "0815", "search_text": "Example Corp"}
        assert contradictions.find(_graph({E1: lost}), TODAY) == {"company not found by a name of its own": [
            ["Example Corp (sec:0000000002)", "aliases: Example Works; registration_number: 0815"]]}

    def test_two_groups_of_one_schedule_are_named_with_their_company(self):
        assert contradictions.find(_graph((), _two_groups()), TODAY) == {"one Schedule 13D under two groups": [
            ["Joint filing · Example and Joint filing · Sample -> Example Corp (sec:0000000002)", "filed on 2024-11-08"]]}

    def test_a_case_is_named_by_name_and_id_and_a_random_id_is_left_out(self):
        group = {"@rid": "#6:0", "id": "33333333-3333-3333-3333-333333333333", "name": "Two parties"}
        found = contradictions.find(_graph({OWNS: {"until": "2018-06-30"}}, [("VotingGroup", group)]), TODAY)
        assert found == {
            "group tied to nothing": [["Two parties", "None"]],
            "holding ends before it begins": [[
                "Example Holding Inc. (lei:5493006MHB84DD0ZWV18) -> Example Corp (sec:0000000002)",
                "13G of 2020-02-14, 2019-12-31 to 2018-06-30, 10.0 %"]]}


class TestTheRecords:
    def test_every_page_is_read_and_no_account(self, monkeypatch):
        monkeypatch.setattr(records, "PAGE", 2)
        stored = {"Entity": [{"@rid": f"#1:{i}", "id": f"sec:{i}"} for i in range(5)], "OWNS": [{"@rid": "#3:0"}, {"@rid": "#3:1"}]}
        asked = []

        def q(sql):
            asked.append(sql)
            assert len(asked) < 50, "the same page again and again"
            words = sql.split()
            rows = stored.get(words[2], [])
            if "WHERE" in words:
                rows = rows[1 + [r["@rid"] for r in rows].index(words[words.index(">") + 1]):]
            return rows[:2]

        got = records.read(q)
        assert got["Entity"] == stored["Entity"] and got["OWNS"] == stored["OWNS"] and got["Person"] == []
        assert asked[:3] == ["SELECT FROM Entity ORDER BY @rid LIMIT 2",
                             "SELECT FROM Entity WHERE @rid > #1:1 ORDER BY @rid LIMIT 2",
                             "SELECT FROM Entity WHERE @rid > #1:3 ORDER BY @rid LIMIT 2"]
        assert not {"User", "RefreshToken", "ImportState"} & set(got)

    def test_every_type_of_line_and_node_of_the_schema_is_read(self):
        assert set(schema._EDGE_TYPES) - set(records.TYPES) == set()
        assert set(records.TYPES) <= {t for t, _ in schema.all_properties()}

    def test_what_is_saved_beside_a_snapshot_is_read_back(self, tmp_path):
        folder = records.folder(str(tmp_path / "after.json"))
        assert folder == str(tmp_path / "after-records")
        graph = _graph({P0: {"full_name": "Søren Example"}})
        records.save(folder, graph, TODAY)
        assert records.load(folder) == (graph, TODAY)


class TestTheDiff:
    def _kept(self, tmp_path, name, day=TODAY, **graph):
        path = str(tmp_path / f"{name}.json")
        records.save(records.folder(path), _graph(**graph), day)
        return diff._records(path)

    def test_the_cases_gone_and_new_are_named_and_the_others_counted(self, tmp_path, capsys):
        was = self._kept(tmp_path, "was", change={P0: {"full_name": "Jane Example (1)"}, OWNS: {"stale": True}})
        now = self._kept(tmp_path, "now", change={P0: {"birth_date": "1995"}, OWNS: {"stale": True, "stake_percent": 10.2}})
        diff._print_contradictions(was, now)
        assert capsys.readouterr().out == (
            "\n== records that contradict each other: 2 -> 2; gone 1, new 1\n"
            "     1 ->    1  outdated without a reason\n"
            "     1 ->    0  person name with digits\n"
            "      - Jane Example (1) (sec:0000000003)\n"
            "     0 ->    1  seat held under 18\n"
            "      + Jane Example (sec:0000000003) -> Example Corp (sec:0000000002) | born 1995; Director, 2010-05-01 to now\n")

    def test_each_side_is_judged_by_its_own_day(self, tmp_path, capsys):
        ends = {OWNS: {"until": "2026-12-27"}}
        diff._print_contradictions(self._kept(tmp_path, "was", day="2026-12-26", change=ends), self._kept(tmp_path, "now", change=ends))
        assert "1 -> 0; gone 1, new 0" in capsys.readouterr().out

    def test_a_snapshot_without_records(self, tmp_path, capsys):
        now = self._kept(tmp_path, "now", change={OWNS: {"stale": True}})
        diff._print_contradictions(diff._records(str(tmp_path / "older.json")), now)
        assert "- -> 1; gone 0, new 1 (no records beside the previous snapshot)" in capsys.readouterr().out
        diff._print_contradictions(now, diff._records(str(tmp_path / "older.json")))
        assert capsys.readouterr().out == ""


class TestEveryRecordFieldByField:
    """Findings item 393: 28 holdings changed in one rebuild, the diff named four; and a name that
    changed under the same id was seen by nobody."""

    def _lines(self, was, now, days=("2026-12-27", TODAY)):
        sides = (was, days[0]), (now, days[1])
        return comparing.lines(comparing.compare(*sides), *sides)

    def test_the_same_records_give_no_line(self):
        assert self._lines(_graph(), _graph()) == []

    def test_a_changed_figure_is_named_with_both_values(self):
        assert self._lines(_graph(), _graph({OWNS: {"stake_percent": 9.8, "shares": 98.0, "share_class": "Common Stock"}})) == [
            "OWNS ~ Example Holding Inc. (lei:5493006MHB84DD0ZWV18), Example Corp (sec:0000000002), sec-edgar, 13G: "
            "share_class None → Common Stock; shares 100.0 → 98.0; stake_percent 10.0 → 9.8"]

    def test_a_name_changed_under_the_same_id(self):
        assert self._lines(_graph(), _graph({P0: {"full_name": "Example Jane"}})) == [
            "Person ~ Example Jane (sec:0000000003): full_name Jane Example → Example Jane"]

    def test_a_record_on_one_side_only_is_gone_or_new(self):
        ended = ("OWNS", {**HOLDING, "@rid": "#3:1", "filing_type": "13D"})
        gone, new = self._lines(_graph(more=[ended]), _graph()), self._lines(_graph(), _graph(more=[ended]))
        assert len(gone) == len(new) == 1
        assert gone[0].startswith("OWNS - Example Holding Inc.") and new[0].startswith("OWNS + Example Holding Inc.")
        assert '"filing_type": "13D"' in new[0]

    def test_two_records_of_one_key_are_not_paired_by_guess(self):
        def side(one, other):
            return _graph({OWNS: {"stake_percent": one}}, [("OWNS", {**HOLDING, "@rid": "#3:1", "stake_percent": other})])
        assert [line.split()[1] for line in self._lines(side(1.0, 2.0), side(3.0, 4.0))] == ["-", "-", "+", "+"]
        assert [line.split()[1] for line in self._lines(side(1.0, 2.0), side(1.0, 4.0))] == ["~"]     # the other is the same

    def test_what_every_run_writes_anew_is_no_difference(self):
        def side(rid, uuid, day, words, empty):
            return _graph({E1: {"@rid": f"#{rid}:1", "last_seen_at": f"{day}T01:00:00Z", "search_text": words,
                                "lei_source": f"name+country@{day} (EXAMPLE)"},
                           OWNS: {"@rid": f"#{rid}:9", "@in": f"#{rid}:1", **empty}, ROLE: {"@in": f"#{rid}:1", "source_date": day}},
                          [("VotingGroup", {"@rid": "#6:0", "id": uuid, "name": "Two parties"}),
                           ("OWNS", {"@rid": "#3:5", "@out": "#6:0", "@in": f"#{rid}:1", "source_id": "sec-edgar"}),
                           ("Claim", {"claim_key": uuid[:8], "kind": "owns", "from_id": uuid, "to_id": ISSUER}),
                           ("MergedId", {"old_id": "sec:1", "new_id": uuid, "at": f"{day}T01:00:00Z"})])
        assert self._lines(side(1, "33333333-3333-3333-3333-333333333333", "2026-12-26", "example corp", {"until": None}),
                           side(8, "44444444-4444-4444-4444-444444444444", TODAY, "corp example", {})) == []

    def test_a_day_that_is_not_the_run_s_own_is_a_difference(self):
        got = self._lines(_graph({ROLE: {"source_date": "2026-12-20"}}), _graph({ROLE: {"source_date": TODAY}}))
        assert got == ["HAS_ROLE ~ Jane Example (sec:0000000003), Example Corp (sec:0000000002), Director, sec-edgar: "
                       "source_date 2026-12-20 → the day of the run"]

    def test_a_group_is_told_by_the_company_it_holds(self):
        def side(uuid, issuer):
            return _graph(more=[("VotingGroup", {"@rid": "#6:0", "id": uuid, "name": "Two parties"}),
                                ("OWNS", {"@rid": "#3:5", "@out": "#6:0", "@in": issuer, "source_id": "sec-edgar"})])
        got = self._lines(side("33333333-3333-3333-3333-333333333333", "#1:1"), side("44444444-4444-4444-4444-444444444444", "#1:0"))
        assert {line.split(":")[0] for line in got} >= {"VotingGroup - Two parties at Example Corp", "VotingGroup + Two parties at Example Holding Inc."}

    def test_every_field_that_makes_a_record_itself_exists(self):
        ledger = schema.all_properties()
        assert {(t, k) for t, keys in comparing._KEYS.items() for k in keys if k not in ("from", "to")} - ledger == set()
        assert set(comparing._KEYS) <= set(records.TYPES)

    def test_the_diff_prints_a_line_a_type_and_writes_each_difference(self, tmp_path, capsys):
        more = [("Entity", {"@rid": "#1:2", "id": "lei:NEW", "name": "New Ltd"})]
        was, now = (_graph(), "2026-12-27"), (_graph({OWNS: {"stake_percent": 9.8, "shares": 98.0}}, more), TODAY)
        path = tmp_path / "after-changes.txt"
        diff._print_changes(was, now, str(path))
        assert capsys.readouterr().out == (
            f"\n== every record, field by field: 2 differ; each in one line of {path}\n"
            "  Entity            2 ->      3  changed 0, gone 0, new 1\n"
            "  OWNS              1 ->      1  changed 1, gone 0, new 0: shares 1, stake_percent 1\n")
        assert [line.split(":")[0] for line in path.read_text().splitlines()] == [
            "Entity + New Ltd (lei", "OWNS ~ Example Holding Inc. (lei"]
        diff._print_changes(None, now, str(tmp_path / "none.txt"))
        assert capsys.readouterr().out == "" and not (tmp_path / "none.txt").exists()


def test_the_snapshot_keeps_the_records_and_the_diff_reads_them():
    snapshot, comparison = (KIT / "snapshot.py").read_text(), (KIT / "diff_snapshots.py").read_text()
    assert "records.save(records.folder(out), everything, day)" in snapshot
    assert ("was, now = map(_records, sys.argv[1:3])\n    _print_contradictions(was, now)\n"
            '    _print_changes(was, now, os.path.splitext(sys.argv[2])[0] + "-changes.txt")') in comparison
