"""What the suppression guard takes out of a finished answer (`app.suppressions.Guard`): the
texts of other records that name a hidden one without its id. Which route asks it is
`tests/integration/test_suppression_reads_it.py`'s business."""
import copy
import json

import pytest

from app import share_deals, voting_groups
from app.mentions import Names
from app.suppressions import Guard

JANE, WORKS = "p-jane", "co-works"


@pytest.fixture
def shown():
    """Jane Quincy Example and Example Trading Ltd. are hidden."""
    guard = Guard({JANE, WORKS}, set())
    guard.names = Names([{"full_name": "Jane Quincy Example", "aliases": [], "sec_cik": "1234567"}],
                        [{"name": "Example Trading Ltd.", "sec_cik": "7654321"}])
    guard._filed = set()
    return guard


def test_a_co_filer_goes_and_the_others_stay(shown):
    others = [{"name": "Sample Capital LP", "type": "IA"}, {"name": "Richard Roe", "shares": 5}]
    rel = {"stake_percent": 6.0, "co_filers": [others[0], {"name": "EXAMPLE JANE Q"}, others[1]]}
    assert shown.clean({"relationship": rel})["relationship"] == {"stake_percent": 6.0, "co_filers": others}
    assert shown.clean({"co_filers": [{"name": "Jane Example"}, {"name": "Example Trading Limited"}]}) == {}


def test_co_filers_a_reader_left_as_the_edge_keeps_them(shown):
    """The tree and the owners' list hand on the stored text: it stays a text, in the same form."""
    text = json.dumps([{"name": "Sample Capital LP"}, {"name": "Jane Q. Example"}])
    assert shown.clean([{"co_filers": text}]) == [{"co_filers": '[{"name":"Sample Capital LP"}]'}]
    assert shown.clean({"co_filers": '[{"name":"Jane Example"}]'}) == {}


def test_the_filers_own_line_is_nobodys_name(shown):
    """A holding that states the whole report opens its list with the filer's own line, which names nobody (item 385)."""
    own, other = '{"own":true,"shares":10,"percent":0.7}', '{"name":"Sample Capital LP"}'
    assert shown.clean({"co_filers": f'[{own},{other},{{"name":"Jane Example"}}]'}) == {"co_filers": f"[{own},{other}]"}
    assert shown.clean({"co_filers": f'[{own},{{"name":"Jane Example"}}]'}) == {"co_filers": f"[{own}]"}
    read = {"own_line": {"shares": 10, "percent": 0.7}, "co_filers": [{"name": "Sample Capital LP"}, {"name": "Jane Example"}]}
    assert shown.clean(read) == {"own_line": {"shares": 10, "percent": 0.7}, "co_filers": [{"name": "Sample Capital LP"}]}


def _group(filer, size=8, **more):
    return {"id": "g1", **voting_groups.texts(size, voting_groups.JOINT_FILING, filer, "Sample Works Inc."),
            "search_text": f"joint filing {filer} sample works", **more}


def test_a_group_called_by_its_filer(shown):
    group = shown.clean({"group": _group("Jane Q. Example")})["group"]
    assert group["name"] == "Joint filing · 8 parties"
    assert group["description"].startswith("A holder and its affiliates, reporting one holding of Sample Works Inc.")
    assert "Example" not in json.dumps(group) and "search_text" not in group
    other = _group("Sample Capital LP")
    assert shown.clean(copy.deepcopy(other)) == other


def test_a_group_whose_title_spells_the_filer_as_no_record_does(shown):
    """Who files is known by the roster too (`voting_groups.filed_by`)."""
    shown._filed = {"g1"}
    assert shown.titled(_group("J. Quincy-Example Family Office"))
    assert shown.clean(_group("J. Quincy-Example Family Office"))["name"] == "Joint filing · 8 parties"
    assert not shown.titled(_group("J. Quincy-Example Family Office", id="g2"))


def test_only_what_the_answer_has_is_changed(shown):
    """A list that carries a group's name alone does not grow a description."""
    assert shown.clean([{"id": "g1", "name": "Joint filing · Jane Example and 7 affiliates"}]) == [
        {"id": "g1", "name": "Joint filing · 8 parties"}]


def test_a_list_loses_the_entries_about_a_hidden_record(shown):
    answer = {"owners": [{"owner": {"id": JANE}, "relationship": {}}, {"owner": {"id": "p-roe"}, "relationship": {}}],
              "successors": [{"id": WORKS, "name": "Example Trading Ltd."}, {"id": "co-b", "name": "Sample Works Inc."}],
              "edges": [{"from_id": "co-b", "to_id": WORKS}, {"from_id": JANE, "to_id": "co-b"}, {"from_id": "co-b", "to_id": "co-c"}],
              "ids": [JANE]}
    assert shown.clean(answer) == {"owners": [{"owner": {"id": "p-roe"}, "relationship": {}}],
                                   "successors": [{"id": "co-b", "name": "Sample Works Inc."}],
                                   "edges": [{"from_id": "co-b", "to_id": "co-c"}], "ids": [JANE]}


@pytest.mark.parametrize("deal, stays", [
    ({"other_name": "EXAMPLE TRADING LTD", "date": "2026-01-01"}, False),
    ({"other_name": "Renamed Since Inc.", "other_cik": "0007654321"}, False),
    ({"other_name": "Sample Works Inc.", "other_cik": "0000000001"}, True), ({"other_name": None}, True)])
def test_a_deal_with_a_hidden_company(shown, deal, stays):
    assert shown.clean({"deals": [deal]}) == {"deals": [deal] if stays else []}


def test_a_deal_as_the_company_s_record_keeps_it(shown):
    """The search and the record itself hand on the stored line of text."""
    hidden, other = (share_deals.entry("2026-01-01", share_deals.SHARE_MERGER, None, name, "https://example.com/8k")
                     for name in ("Example Trading Ltd.", "Sample Works Inc."))
    assert hidden and shown.clean([{"id": "co-b", "sec_deals": [hidden, other, "no such line"]}]) == [
        {"id": "co-b", "sec_deals": [other, "no such line"]}]


def test_a_merger_with_a_hidden_company(shown):
    rel = {"merger_estimate_percent": 9.5, "merger_target_name": "Example Trading Ltd.", "merger_source_url": "https://example.com/8k"}
    assert shown.clean(rel) == {"merger_estimate_percent": 9.5, "merger_target_name": None, "merger_source_url": None}
    event = {"target_name": "Example Trading Ltd.", "source_url": "https://example.com/8k", "percent": 9.5}
    assert shown.clean(event) == {"target_name": None, "source_url": None, "percent": 9.5}
    other = {"target_name": "Sample Works Inc.", "source_url": "https://example.com/8k"}
    assert shown.clean(dict(other)) == other


def test_shares_counted_in_a_hidden_holder_s_row(shown):
    rel = {"stake_percent": 5.0, "counted_in": JANE, "counted_in_extent": "full", "counted_in_quote": "Ms. Example controls the fund",
           "counted_in_source_url": "https://example.com/def14a"}
    assert shown.clean(rel) == {"stake_percent": 5.0}
    quoted = {"counted_in": "co-b", "counted_in_quote": "held through Sample LP, of which Jane Example is the manager",
              "counted_in_via": "The Jane Example 2012 Trust"}
    assert shown.clean(quoted) == {"counted_in": "co-b", "counted_in_quote": None, "counted_in_via": None}


def test_the_summary_s_own_list_of_what_is_counted_where(shown):
    """The same word on the summary is a list of pairs, not a holder's id."""
    summary = {"disclosed_pct": 40.0, "counted_in": [{"owner": "co-b", "in": "co-c"}]}
    assert shown.clean({"ownership": copy.deepcopy(summary)}) == {"ownership": summary}


def test_a_sentence_about_somebody_hidden(shown):
    company = {"id": "co-b", "name": "Sample Works Inc.", "description": "A maker of samples founded by Jane Example",
               "search_text": "sample works jane example"}
    assert shown.clean(company) == {"id": "co-b", "name": "Sample Works Inc.", "description": None, "search_text": None}


def test_a_record_of_its_own_keeps_its_name(shown):
    """A trust or a company called after a hidden person is a record; a moderator hides it by itself."""
    trust = {"id": "co-t", "name": "The Jane Example Family Trust", "country": "US"}
    assert shown.clean({"owners": [{"owner": dict(trust)}]}) == {"owners": [{"owner": trust}]}


@pytest.mark.parametrize("line, about", [
    ({"target": "Sample Works Inc.", "entity_id": WORKS}, True), ({"target": "jane example", "entity_id": None}, True),
    ({"target": "Example Trading Ltd", "entity_id": "co-x"}, True),
    ({"target": "Sample Works Inc.", "entity_id": "co-b"}, False), ({"target": None, "entity_id": None}, False)])
def test_a_line_of_the_run_log(shown, line, about):
    assert shown.run(line) is about


def test_with_nothing_hidden_nothing_is_asked_and_nothing_changes(monkeypatch):
    """The unit tests' database refuses every question: the names are not read then."""
    guard = Guard(set(), {("owns", "a", "b", "")})
    answer = {"owners": [{"owner": {"id": JANE}, "relationship": {"co_filers": [{"name": "Jane Example"}]}}]}
    assert guard.clean(copy.deepcopy(answer)) == answer
    assert not guard.titled(_group("Jane Example")) and not guard.run({"target": "Jane Example"})
