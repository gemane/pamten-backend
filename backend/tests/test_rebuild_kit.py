"""The /rebuild kit's snapshot and its diff (findings item 51).

The snapshot's OWNS rows carry the filing type, and the diff tells a 13F
holder that came or went WITH its filer node (the relevance sample's boundary
moving — Dixon Financial, rank 100 of 100) from a lost edge. Snapshots from
before item 51 carry four fields an edge and are still read."""
import importlib.util
import pathlib
from unittest.mock import ANY

import pytest

KIT = pathlib.Path(__file__).resolve().parents[2] / ".claude" / "skills" / "rebuild" / "kit"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, KIT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


snapshot = _load("snapshot")
diff = _load("diff_snapshots")

BRK, DIXON, BLK = "lei:5493000C01ZX7D35SD85", "sec:0001909993", "sec:0001364742"


def _fake_sql(sql):
    if "schema:types" in sql:
        return [{"name": "Entity"}, {"name": "OWNS"}]
    if "count(*)" in sql:
        return [{"n": 2}]
    if sql.startswith("SELECT id, name, source_id"):
        return [{"id": BRK, "name": "BERKSHIRE HATHAWAY INC", "source_id": "gleif", "sec_cik": "0001067983",
                 "lei_id": "5493000C01ZX7D35SD85", "wikidata_id": None},
                {"id": DIXON, "name": "DIXON FNANCIAL SERVICES, INC.", "source_id": "sec-edgar",
                 "sec_cik": "0001909993", "lei_id": None, "wikidata_id": None}]
    if sql.startswith("SELECT id FROM"):
        return [{"id": BRK}, {"id": DIXON}]
    return []


GROUP = "33333333-3333-3333-3333-333333333333"
OLD, NEW = "lei:529900NBET57WDRXAR22", "lei:529900G1S6D7T5ZIX198"     # Random House LLC -> Penguin Random House LLC
lei_ids = _load("lei_ids")


def _fake_cypher(cy):
    if "[r:OWNS]" in cy:
        return [{"a": DIXON, "b": BRK, "s": "sec-edgar", "u": None, "f": "13F"},
                {"a": BLK, "b": BRK, "s": "sec-edgar", "u": "2026-03-13", "f": "13G/A"},
                {"a": GROUP, "b": BRK, "s": "sec-edgar", "u": None, "f": "13D"}]
    if "[r:SUCCEEDED_BY]" in cy:
        return [{"a": OLD, "b": NEW, "s": "gleif"}]
    if "[r:MEMBER_OF]" in cy:
        # one row per line, in storage order, with a None for a party whose
        # node has neither name nor full_name; an ended line carries its day
        return [{"id": GROUP, "member": m, "until": u} for m, u in (
            ("Warren Buffett", None), ("GEICO Corporation", None), (None, None),
            ("BNSF Master Retirement Trust", None), ("General Re Corporation", "2026-02-17T00:00:00"))]
    if "VotingGroup" in cy:
        return [{"id": GROUP, "name": "Voting group · 3 parties", "nn": "voting group berkshire hathaway"}]
    return []


class TestSnapshot:
    def test_the_holdings_with_an_estimate_across_a_share_merger_are_listed(self):
        def cy(q):
            if "[m:OWNS]" in q:
                assert "m.merger_percent IS NOT NULL" in q
                return [{"holder": "BlackRock, Inc.", "issuer": "MasterBrand, Inc.", "now": 9.5105, "estimate": 15.08,
                         "target": "AMERICAN WOODMARK CORP", "target_pct": 15.0, "day": "2026-05-28"}]
            return _fake_cypher(q)
        snap = snapshot.take(_fake_sql, cy)
        assert snap["merger_estimates"] == [["BlackRock, Inc.", "MasterBrand, Inc.", 9.5105, 15.08,
                                             "AMERICAN WOODMARK CORP", 15.0, "2026-05-28"]]
        assert snapshot.take(_fake_sql, _fake_cypher)["merger_estimates"] == []

    def test_every_owns_row_carries_its_filing_type(self):
        snap = snapshot.take(_fake_sql, _fake_cypher)
        assert snap["owns_edges"] == [[GROUP, BRK, "sec-edgar", None, "13D"],
                                      [BLK, BRK, "sec-edgar", "2026-03-13", "13G/A"],
                                      [DIXON, BRK, "sec-edgar", None, "13F"]]
        assert all(len(row) == len(diff.OWNS_FIELDS) for row in snap["owns_edges"])

    def test_what_a_model_read_is_counted_and_shown_from_the_first_rebuild_on(self, capsys):
        """A count the last rebuild's kit did not take yet has nothing to stand against, and is the one
        the verify is waiting for."""
        def sql(q):
            if "read_by_model" in q:
                return [{"n": 14 if "FROM OWNS" in q else 9 if "until_read_by_model" in q else 31}]
            return _fake_sql(q)
        snap = snapshot.take(sql, _fake_cypher)
        assert snap["read_by_model"] == {"OWNS": 14, "Claim": 31, "seats ended": 9}
        diff._print_counts({"owns_active": 7, "gone": 1}, {"owns_active": 7, "gone": 0, "read_by_model": snap["read_by_model"], "runs": []})
        assert capsys.readouterr().out.splitlines() == ["gone: 1 -> 0", "read_by_model: {'Claim': (None, 31), 'OWNS': (None, 14), 'seats ended': (None, 9)}"]

    def test_the_cypher_asks_for_the_filing_type(self):
        asked = []
        def cy(q):
            asked.append(q)
            return _fake_cypher(q)
        snapshot.take(_fake_sql, cy)
        owns = next(q for q in asked if "[r:OWNS]" in q)
        assert "r.filing_type AS f" in owns

    def test_voting_groups_are_dumped_with_their_members_sorted(self):
        # findings item 56: a group's uuid is minted anew by every rebuild; its
        # identity is the issuer (in the name key) and the roster
        snap = snapshot.take(_fake_sql, _fake_cypher)
        assert snap["voting_groups"] == [[GROUP, "Voting group · 3 parties", "voting group berkshire hathaway",
                                         ["BNSF Master Retirement Trust", "GEICO Corporation", "Warren Buffett"],
                                         [["General Re Corporation", "2026-02-17"]]]]

    def test_a_party_whose_membership_ended_is_not_in_the_roster(self):
        # findings item 339: the line stays, ended — the roster is who is in the group
        snap = snapshot.take(_fake_sql, _fake_cypher)
        assert "General Re Corporation" not in snap["voting_groups"][0][3]

    def test_the_group_cypher_reads_the_members_through_member_of(self):
        asked = []
        def cy(q):
            asked.append(q)
            return _fake_cypher(q)
        snapshot.take(_fake_sql, cy)
        lines = next(q for q in asked if "MEMBER_OF" in q)
        assert "coalesce(m.name, m.full_name)" in lines and "r.until AS until" in lines


def _snap(entities, edges, groups=None):
    snap = {"entities": entities, "persons": [], "owns_edges": edges}
    if groups is not None:
        snap["voting_groups"] = groups
    return snap


ISSUER = [BRK, "BERKSHIRE HATHAWAY INC", "gleif", "0001067983", "5493000C01ZX7D35SD85", None]
DIXON_NODE = [DIXON, "DIXON FNANCIAL SERVICES, INC.", "sec-edgar", "0001909993", None, None]
BLK_NODE = [BLK, "BlackRock Finance, Inc.", "sec-edgar", "0001364742", None, None]


class TestDiff:
    def test_a_13f_holder_gone_with_its_node_is_sample_churn(self):
        prev = _snap([ISSUER, DIXON_NODE], [[DIXON, BRK, "sec-edgar", None, "13F"]])
        new = _snap([ISSUER], [])
        c = diff.classify(prev, new)
        assert sum(c["churn_gone"].values()) == 1 and not c["gone"] and not c["new"] and not c["churn_new"]

    def test_a_13f_holder_new_with_its_node_is_sample_churn(self):
        prev = _snap([ISSUER], [])
        new = _snap([ISSUER, DIXON_NODE], [[DIXON, BRK, "sec-edgar", None, "13F"]])
        c = diff.classify(prev, new)
        assert sum(c["churn_new"].values()) == 1 and not c["new"] and not c["gone"]

    def test_a_13f_edge_lost_by_a_filer_the_graph_keeps_is_a_finding(self):
        # findings item 40: BlackRock stayed in the graph, its 13F edge went
        prev = _snap([ISSUER, BLK_NODE], [[BLK, BRK, "sec-edgar", None, "13F"]])
        new = _snap([ISSUER, BLK_NODE], [])
        c = diff.classify(prev, new)
        assert sum(c["gone"].values()) == 1 and not c["churn_gone"]

    def test_a_non_13f_edge_gone_with_its_node_is_a_finding(self):
        prev = _snap([ISSUER, BLK_NODE], [[BLK, BRK, "sec-edgar", None, "13G/A"]])
        new = _snap([ISSUER], [])
        c = diff.classify(prev, new)
        assert sum(c["gone"].values()) == 1 and not c["churn_gone"]

    def test_a_snapshot_from_before_item_51_is_read_without_a_filing_type(self):
        prev = _snap([ISSUER, DIXON_NODE], [[DIXON, BRK, "sec-edgar", None]])
        new = _snap([ISSUER], [])
        assert diff.edge([DIXON, BRK, "sec-edgar", None])["filing_type"] is None
        c = diff.classify(prev, new)
        # no filing type to go by: judged as a finding, never silently as churn
        assert sum(c["gone"].values()) == 1 and not c["churn_gone"]

    def test_uuid_ends_are_named_by_their_names(self):
        u1, u2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
        prev = _snap([ISSUER, [u1, "Sub LLC", "sec-edgar", None, None, None]], [[BRK, u1, "sec-edgar", None, "EX-21"]])
        new = _snap([ISSUER, [u2, "Sub LLC", "sec-edgar", None, None, None]], [[BRK, u2, "sec-edgar", None, "EX-21"]])
        c = diff.classify(prev, new)
        assert not c["gone"] and not c["new"]


G1, G2 = "44444444-4444-4444-4444-444444444444", "55555555-5555-5555-5555-555555555555"
ROSTER_A = ["BNSF Master Retirement Trust", "GEICO Corporation", "Warren Buffett"]
ROSTER_B = ["Berkshire Hathaway Consolidated Pension Plan Master Trust", "GEICO Corporation"]


def _group(gid, roster, nn="voting group berkshire hathaway"):
    return [gid, f"Voting group · {len(roster)} parties", nn, roster]


class TestDiffOneIdTwice:
    """Findings item 341: Bruce Schanzer stood as a company and as a person
    under one id in every rebuild for weeks and no section said so."""

    TWICE = {"entities": [ISSUER, ["sec:0001522587", "Bruce Schanzer", "sec-edgar", "0001522587", None, None]],
             "persons": [["sec:0001522587", "Bruce J Schanzer", "sec-edgar", "0001522587", None]], "owns_edges": []}

    def test_the_ids_both_kinds_carry_are_named(self):
        assert diff.twice_as_company_and_person(self.TWICE) == {"sec:0001522587": ("Bruce Schanzer", "Bruce J Schanzer")}
        assert diff.twice_as_company_and_person(_snap([ISSUER], [])) == {}

    def test_the_diff_prints_those_there_now(self, capsys):
        diff._print_nodes(_snap([ISSUER], []), self.TWICE)
        out = capsys.readouterr().out
        assert "one id on a company and a person (findings item 341): 0 -> 1" in out
        assert "! sec:0001522587 company 'Bruce Schanzer', person 'Bruce J Schanzer' (new)" in out
        diff._print_nodes(self.TWICE, self.TWICE)
        assert "(new)" not in capsys.readouterr().out


class TestDiffFormerMembers:
    def test_a_membership_that_ended_is_listed_by_issuer_party_and_day(self):
        group = _group(G1, ROSTER_A) + [[["Alice N. Schwartz", "2026-12-16"]]]
        assert diff.former_members(_snap([ISSUER], [], [group])) == {
            ("voting group berkshire hathaway", "alice n. schwartz", "2026-12-16")}

    def test_a_snapshot_from_before_item_339_lists_none(self):
        assert diff.former_members(_snap([ISSUER], [], [_group(G1, ROSTER_A)])) == set()
        assert diff.former_members(_snap([ISSUER], [])) == set()

    def test_the_diff_prints_the_ones_gone_and_new(self, capsys):
        prev = _snap([ISSUER], [], [_group(G1, ROSTER_A) + [[["Old Party", "2025-01-02"]]]])
        new = _snap([ISSUER], [], [_group(G2, ROSTER_A) + [[["New Party", "2026-12-16"]]]])
        diff._print_nodes(prev, new)
        out = capsys.readouterr().out
        assert "former members of a group (findings item 339): 1 -> 1" in out
        assert "old party" in out and "new party" in out


SCHMIDT = ["person", "Eric Schmidt", "Eric E. Schmidt", "same name/alias, share a company", None, "wd:Q92747", "sec:0001242463"]
MUSK = ["person", "Elon Musk", "Elon Musk", "same name/alias, share a company", None, "wd:Q317521", "sec:0001494730"]
NESTLE = ["entity", "Nestle S.A.", "NESTLÉ S.A.", None, None, "chpsc:00462438:mYNwK4p0Q9oRU", "lei:KY37LUS27QQX7BB93L28"]


class TestMerges:
    """Who was joined with whom, and why (findings item 359)."""

    def test_the_snapshot_keeps_each_with_its_reason_and_the_filing(self):
        def sql(q):
            if "MergeLog" in q and "keep_name" in q:
                assert "undone_at IS NULL" in q
                return [{"kind": "person", "keep_name": "Nelson Peltz", "dup_name": "Nelson Peltz", "reason": "a filing names both",
                         "evidence_url": "https://x.test/6k.htm", "keep_id": "choff:832", "dup_id": "f4f2"},
                        {"kind": "entity", "keep_name": "Nestle S.A.", "dup_name": "NESTLÉ S.A.", "keep_id": "chpsc:1", "dup_id": "lei:K"},
                        {"keep_name": "Al Gore", "dup_name": "Gore Albert", "keep_id": "wd:Q19673", "dup_id": "sec:1"}]
            return _fake_sql(q)
        assert snapshot.take(sql, _fake_cypher)["merges"] == [
            ["entity", "Nestle S.A.", "NESTLÉ S.A.", None, None, "chpsc:1", "lei:K"],
            ["person", "Al Gore", "Gore Albert", None, None, "wd:Q19673", "sec:1"],            # a row from before the kinds
            ["person", "Nelson Peltz", "Nelson Peltz", "a filing names both", "https://x.test/6k.htm", "choff:832", "f4f2"]]

    @staticmethod
    def _printed(capsys, prev, new, people=((), ())):
        P, N = ({"persons": [[f"id{i}", n, "sec-edgar", None, None] for i, n in enumerate(names)],
                 **({} if rows is None else {"merges": rows})} for rows, names in zip((prev, new), people))
        diff._print_merges(P, N)
        return capsys.readouterr().out.strip().splitlines()

    def test_who_is_joined_newly_and_who_no_longer(self, capsys):
        assert self._printed(capsys, [SCHMIDT, NESTLE], [SCHMIDT, MUSK]) == [
            "== merges: person 1 -> 2, entity 1 -> 0",
            "  - entity: Nestle S.A. + NESTLÉ S.A. | -",
            "  + person: Elon Musk + Elon Musk | same name/alias, share a company",
            "== persons' names another number of entries bears: 0"]

    def test_the_order_the_casing_and_the_ids_are_no_difference(self, capsys):
        other = ["person", "ERIC E.  SCHMIDT", "Eric Schmidt", SCHMIDT[3], None, "sec:0001242463", "5e61a273-uuid"]
        assert self._printed(capsys, [SCHMIDT], [other])[1:] == ["== persons' names another number of entries bears: 0"]

    def test_the_same_two_joined_for_another_reason(self, capsys):
        proved = [*MUSK[:3], "a filing names both", "https://x.test/6k.htm", *MUSK[5:]]
        assert self._printed(capsys, [MUSK], [proved])[1] == (
            "  ~ person: Elon Musk + Elon Musk | same name/alias, share a company -> a filing names both — https://x.test/6k.htm")
        later = [*proved[:4], "https://x.test/newer.htm", *MUSK[5:]]                # a newer filing is no other reason
        assert self._printed(capsys, [proved], [later])[1:] == ["== persons' names another number of entries bears: 0"]

    def test_two_pairs_of_one_name_are_two(self, capsys):
        assert self._printed(capsys, [MUSK], [MUSK, MUSK, MUSK])[1] == (
            "  + person: Elon Musk + Elon Musk (2 times) | same name/alias, share a company")

    def test_a_name_that_more_or_fewer_entries_bear(self, capsys):
        """James Healy fell apart, Nelson Peltz was joined; one entry gone or new is the node list's to say."""
        before = ("James Healy", "Nelson Peltz", "nelson  peltz", "Gone Person", "Two Always", "Two Always")
        after = ("James Healy", "JAMES HEALY", "Nelson Peltz", "New Person", "Two Always", "Two Always", "Twice New", "Twice New")
        assert self._printed(capsys, [], [], (before, after)) == [
            "== merges: person 0 -> 0", "== persons' names another number of entries bears: 3",
            "  ! James Healy: 1 -> 2", "  ! Nelson Peltz: 2 -> 1", "  ! Twice New: 0 -> 2"]

    def test_against_a_snapshot_from_before_the_list_they_are_counted_only(self, capsys):
        assert self._printed(capsys, None, [SCHMIDT, MUSK]) == [
            "== merges: person - -> 2 (no list in the previous snapshot, before item 359)",
            "== persons' names another number of entries bears: 0"]
        assert self._printed(capsys, [SCHMIDT], None) == []

    def test_the_verify_prints_them(self, capsys, tmp_path, monkeypatch):
        import json
        import sys
        snap = snapshot.take(_fake_sql, _fake_cypher)
        for name, rows in (("old.json", []), ("new.json", [MUSK])):
            (tmp_path / name).write_text(json.dumps({**snap, "merges": rows}))
        monkeypatch.setattr(sys, "argv", ["diff", str(tmp_path / "old.json"), str(tmp_path / "new.json")])
        diff.main()
        out = capsys.readouterr().out
        assert "== merges: person 0 -> 1\n  + person: Elon Musk + Elon Musk | same name/alias, share a company\n" in out


class TestDiffVotingGroups:
    """findings item 56: 37 group-owned edges read as gone + new at every verify."""

    def test_a_groups_edge_survives_the_re_minted_uuid(self):
        prev = _snap([ISSUER], [[G1, BRK, "sec-edgar", None, "13D"]], [_group(G1, ROSTER_A)])
        new = _snap([ISSUER], [[G2, BRK, "sec-edgar", None, "13D"]], [_group(G2, ROSTER_A)])
        c = diff.classify(prev, new)
        assert not c["gone"] and not c["new"]

    def test_two_blocs_over_one_issuer_are_two_keys(self):
        # the name key carries only the issuer: Better Home & Finance has six
        # groups on dev, 24 distinct name keys for 37 groups
        assert diff.group_key(_group(G1, ROSTER_A)) != diff.group_key(_group(G2, ROSTER_B))
        prev = _snap([ISSUER], [[G1, BRK, "sec-edgar", None, "13D"]], [_group(G1, ROSTER_A)])
        new = _snap([ISSUER], [[G2, BRK, "sec-edgar", None, "13D"]], [_group(G2, ROSTER_B)])
        c = diff.classify(prev, new)
        assert sum(c["gone"].values()) == 1 and sum(c["new"].values()) == 1, "a changed roster is a changed group"

    def test_the_key_names_the_issuer_and_the_members(self):
        assert diff.group_key(_group(G1, ROSTER_A)) == (
            "voting group berkshire hathaway [bnsf master retirement trust, geico corporation, warren buffett]")

    def test_a_member_s_name_in_another_casing_is_the_same_group(self):
        # findings item 182: sec:0001880239 was "NEA 18 Venture Growth Equity, L.P." in one
        # rebuild and "Nea 18 …" in the next — the filing that wrote the node first differed
        recased = ["Nea 18 Venture Growth Equity, L.P.", "Paul Walker"]
        prev = _snap([ISSUER], [[G1, BRK, "sec-edgar", None, "13D"]],
                     [_group(G1, ["NEA 18 Venture Growth Equity, L.P.", "Paul Walker"])])
        new = _snap([ISSUER], [[G2, BRK, "sec-edgar", None, "13D"]], [_group(G2, recased)])
        c = diff.classify(prev, new)
        assert not c["gone"] and not c["new"]

    def test_the_folded_names_are_sorted_again(self):
        # "abc" sorts after "Zed" as written and before it once folded
        assert diff.group_key(_group(G1, ["Zed", "abc"])) == diff.group_key(_group(G2, ["ABC", "zed"]))

    def test_a_snapshot_from_before_item_56_keeps_the_raw_uuid(self):
        prev = _snap([ISSUER], [[G1, BRK, "sec-edgar", None, "13D"]])            # no voting_groups list
        new = _snap([ISSUER], [[G2, BRK, "sec-edgar", None, "13D"]], [_group(G2, ROSTER_A)])
        assert diff.names(prev)[BRK] == BRK and G1 not in diff.names(prev)
        c = diff.classify(prev, new)
        assert sum(c["gone"].values()) == 1 and sum(c["new"].values()) == 1, "the one-time transition, never silent"


@pytest.mark.parametrize("value, expected", [("13F", True), ("13F-HR", True), ("13G/A", False), (None, False)])
def test_is_13f(value, expected):
    assert diff.is_13f(value) is expected


class TestSuccession:
    """Findings item 89: the SUCCEEDED_BY edges as a list in the snapshot, a
    diff section by name, and the LEI list step 7 feeds the succession pass."""

    def test_the_snapshot_dumps_every_succession_edge(self):
        snap = snapshot.take(_fake_sql, _fake_cypher)
        assert snap["succeeded_by"] == [[OLD, NEW, "gleif"]]

    def test_the_diff_names_the_links_gone_and_new(self, capsys):
        names_ = [[OLD, "Random House LLC", "gleif", None, "529900NBET57WDRXAR22", None],
                  [NEW, "Penguin Random House LLC", "gleif", None, "529900G1S6D7T5ZIX198", None]]
        before = {"entities": names_, "persons": [], "succeeded_by": []}
        after = {"entities": names_, "persons": [], "succeeded_by": [[OLD, NEW, "gleif"], [NEW, NEW, "gleif"]]}
        diff._print_succession(before, after)
        out = capsys.readouterr().out
        assert "succession (SUCCEEDED_BY): 0 -> 2; gone 0, new 2" in out
        assert f"+ ('{OLD}', '{NEW}') (Random House LLC -> Penguin Random House LLC) 1" in out
        assert "self-loops (a merge folded both ends, item 88)" in out        # the item-88 shape is called out

    def test_a_snapshot_from_before_the_list_prints_a_note_and_no_error(self, capsys):
        diff._print_succession({"entities": [], "persons": []}, {"entities": [], "persons": [], "succeeded_by": []})
        assert "no edge list in one snapshot (before item 89)" in capsys.readouterr().out

    def test_the_lei_list_is_every_lei_node_bare_and_sorted(self):
        def q(sql):
            assert "lei:%" in sql
            return [{"id": NEW}, {"id": OLD}, {"id": "lei:short"}]
        assert lei_ids.ids(q) == ["529900G1S6D7T5ZIX198", "529900NBET57WDRXAR22"]
        assert lei_ids.ids(lambda sql: None) == []


class TestSourceCalls:
    def test_the_snapshot_keeps_the_calls_per_source_and_kind(self):
        def sql(q):
            if "FROM SourceCall" in q:
                return [{"source": "sec-edgar", "kind": "ok", "n": 9000},
                        {"source": "bucket:edgar", "kind": "hit", "n": 4000},
                        {"source": "sec-edgar", "kind": "429", "n": 2}]
            return _fake_sql(q)
        snap = snapshot.take(sql, _fake_cypher)
        assert snap["source_calls"] == {"bucket:edgar": {"hit": 4000},
                                        "sec-edgar": {"ok": 9000, "429": 2}}

    def test_the_snapshot_keeps_what_was_asked(self):
        def sql(q):
            if "FROM SourceCall" in q and "what" in q:
                return [{"source": "sec-edgar", "what": "filer-record", "n": 7000},
                        {"source": "sec-edgar", "what": "full-text", "n": 60},
                        {"source": "gleif", "what": "", "n": 40}, {"source": "wikidata", "n": 9}]
            if "FROM SourceCall" in q:
                return [{"source": "sec-edgar", "kind": "ok", "n": 9000}]
            return _fake_sql(q)
        snap = snapshot.take(sql, _fake_cypher)
        assert snap["source_call_types"] == {"sec-edgar": {"filer-record": 7000, "full-text": 60}}
        assert snap["source_calls"] == {"sec-edgar": {"ok": 9000}}

    def test_the_diff_prints_what_was_asked_most_asked_first(self, capsys):
        diff._print_source_calls(
            {"source_calls": {"sec-edgar": {"ok": 9000}}},
            {"source_calls": {"sec-edgar": {"ok": 8700}},
             "source_call_types": {"sec-edgar": {"filer-record": 60, "full-text": 7000}}})
        lines = capsys.readouterr().out.splitlines()
        at = lines.index("  sec-edgar by request type:")
        assert [ln.split() for ln in lines[at + 1:at + 3]] == [["full-text", "-", "->", "7000"],
                                                              ["filer-record", "-", "->", "60"]]

    def test_the_diff_prints_them_previous_against_new(self, capsys):
        diff._print_source_calls({"source_calls": {"sec-edgar": {"ok": 9000}}},
                                 {"source_calls": {"sec-edgar": {"ok": 8700, "429": 2},
                                                   "gleif": {"ok": 40}}})
        out = capsys.readouterr().out
        assert "gleif                  ok - -> 40" in out
        assert "sec-edgar              429 - -> 2, ok 9000 -> 8700" in out

    def test_a_snapshot_from_before_the_counts_prints_nothing(self, capsys):
        diff._print_source_calls({}, {})
        assert capsys.readouterr().out == ""


def _o(a, b, p, c=None, f="13D/A", st=False):
    return {"a": a, "b": b, "an": a.upper(), "bn": b.upper(), "p": p, "c": c, "f": f, "st": st}


class TestOver100:
    """Findings item 97: the companies whose disclosed stakes add up over
    100 %, as the panel sums them (the app's `_ownership_summary`)."""

    def test_shares_of_the_whole_company_are_added_not_the_filed_class_percentages(self):
        # findings item 176: Smith Douglas Homes' founders file 81.2 % and 32.4 % of Class A,
        # each assuming his own conversion; they own 75.17 % and 8.35 % of the company
        rows = [{**_o("bradbury", "sdh", 81.2, "Class A", "13G"), "cp": 75.17},
                {**_o("bennett", "sdh", 32.4, "Class A", "13G"), "cp": 8.35},
                {**_o("conifer", "sdh", 15.0, "Class A", "13G/A"), "cp": 2.66}]
        assert snapshot.over_100(rows) == []
        assert snapshot.over_100([{k: v for k, v in r.items() if k != "cp"} for r in rows])[0][2] == 128.6

    def test_a_holder_of_both_companies_of_a_share_merger_is_added_with_its_estimate(self):
        # findings item 309: BlackRock's 9.51 % of MasterBrand is about 15.08 % with its American Woodmark shares
        rows = [{**_o("blackrock", "mbc", 9.5105, "Common Stock", "13G/A"), "mp": 15.08},
                _o("others", "mbc", 88.0, "Common Stock", "13G")]
        assert snapshot.over_100(rows)[0][2] == pytest.approx(103.08)
        assert snapshot.over_100([{k: v for k, v in r.items() if k != "mp"} for r in rows]) == []

    def test_holders_are_added_with_the_shares_they_hold(self):
        """Findings item 253, option B — Wolfspeed stood on the list at 108 % as
        filed: Renesas's 39.9 % counts the shares its notes may still become."""
        rows = [{**_o("renesas", "wolf", 39.9, "Common Stock", "13G/A"), "hs": 16_852_372, "hp": 31.4516, "sh": 18_745_855},
                {**_o("css", "wolf", 5.91, "Common Stock", "13G"), "hs": 50, "hp": None, "sh": 3_036_553},
                _o("others", "wolf", 62.0, "Common Stock", "13G")]
        assert snapshot.over_100(rows) == []                                        # 31.45 + 0 + 62
        as_filed = [{k: v for k, v in r.items() if k not in ("hs", "hp", "sh")} for r in rows]
        assert snapshot.over_100(as_filed)[0][2] == pytest.approx(107.81)

    def test_the_held_shares_of_a_holder_of_two_classes_are_added_with_the_others(self):
        """Findings item 474: of its 5,379,613 Class A 4,000,000 are issued, and its list names 12,853,905 Class C: 7.52 %, not 1.80."""
        other = '[{"class":"Class C Capital Stock","shares":12853905,"percent":7.2252,"day":"2026-09-30","url":"https://www.sec.gov/list"}]'
        rows = [{**_o("world", "z", 13.0, "Class A", "13G/A"), "cp": 8.0851, "hs": 4_000_000, "hp": 9.6622, "sh": 5_379_613, "oc": other},
                {**_o("x", "z", 93.0), "cp": 93.0}]
        assert snapshot.over_100(rows)[0][2] == pytest.approx(100.52, abs=0.01)
        assert snapshot.over_100([{**rows[0], "oc": None}, rows[1]]) == []

    def test_a_percentage_of_another_security_is_not_added(self):
        # findings item 239: 76.84 % of the fund's preferred shares beside its common holders
        rows = [_o("x", "fund", 60.0, None, "13G"), {**_o("wells", "fund", 76.84, "Preferred Shares", "13G"), "sk": "preferred"}]
        assert snapshot.over_100(rows) == []
        # … and is not among the owners of a company that is over without it
        rows = [_o("x", "fund", 60.0), _o("y", "fund", 55.0), {**_o("wells", "fund", 76.84), "sk": "preferred"}]
        assert snapshot.over_100(rows) == [["fund", "FUND", 115.0, [["x", "X", 60.0, "13D/A", False],
                                                                     ["y", "Y", 55.0, "13D/A", False]]]]

    def test_a_percent_stated_as_a_ceiling_is_not_added(self):
        # findings item 291: "Less than 5%" beside 97 % of figures
        rows = [_o("x", "co", 97.0), {**_o("ubs", "co", 5.0, None, "13G/A"), "ub": True}]
        assert snapshot.over_100(rows) == []
        assert snapshot.over_100([_o("x", "co", 97.0), _o("ubs", "co", 5.0, None, "13G/A")])[0][2] == 102.0
        rows = [_o("x", "co", 60.0), _o("y", "co", 55.0), {**_o("ubs", "co", 5.0), "ub": True}]
        assert [o[0] for o in snapshot.over_100(rows)[0][3]] == ["x", "y"]

    def test_a_count_its_percent_contradicts_is_not_added(self):
        # findings item 289: 'Link Co', 1 share of Kraft Heinz filed as 10 %, beside 95 % of figures
        rows = [_o("x", "co", 95.0), {**_o("link", "co", 10.0, None, "13D"), "ccp": True}]
        assert snapshot.over_100(rows) == []
        assert snapshot.over_100([_o("x", "co", 95.0), _o("link", "co", 10.0, None, "13D")])[0][2] == 105.0
        rows = [_o("x", "co", 60.0), _o("y", "co", 55.0), {**_o("link", "co", 10.0), "ccp": True}]
        assert [o[0] for o in snapshot.over_100(rows)[0][3]] == ["x", "y"]

    def test_a_holders_own_list_is_added_in_the_place_of_its_old_report(self):
        """`app/scraper/own_lists.py`: 9 % by a last report, 2 by the list of today; "less than 5 %", and 0.5."""
        rows = [_o("x", "co", 95.0), {**_o("old", "co", 9.0, None, "13G/A"), "ols": 400.0, "olp": 2.0},
                {**_o("ubs", "co", 5.0, None, "13G/A"), "ub": True, "ols": 100.0, "olp": 0.5}]
        assert snapshot.over_100(rows) == [] and snapshot.over_100(rows, "voting") == []
        rows[0]["p"] = 99.0
        assert snapshot.over_100(rows) == [["co", "CO", 101.5, [["x", "X", 99.0, "13D/A", False], ["old", "OLD", 2.0, "13G/A", False],
                                                                 ["ubs", "UBS", 0.5, "13G/A", False]]]]

    def test_beside_a_report_in_force_the_votes_its_companys_table_states_stay(self):
        """Findings item 493: a list of a later day corrects the shares, and with classes of their own votes says nothing of these."""
        rows = [{**_o("x", "co", 90.0), "sc": 2, "cp": 90.0, "v": 90.0},
                {**_o("fund", "co", 12.0, None, "13G/A"), "sc": 2, "v": 20.0, "ols": 400.0, "olp": 2.0}]
        assert snapshot.over_100(rows) == [] and snapshot.over_100(rows, "voting")[0][2] == 110.0
        rows[1]["olw"] = "not_restated"
        assert snapshot.over_100(rows, "voting") == []

    def test_who_controls_another_owner_by_an_old_report_alone_does_not(self):
        rows = [_o("parent", "co", 60.0), _o("sub", "co", 50.0), {**_o("parent", "sub", 68.0), "ot": "majority"}]
        assert snapshot.over_100(rows) == []                                        # the parent's 60 counts the other's 50
        assert snapshot.over_100([*rows[:2], {**rows[2], "ols": 400.0, "olp": 2.0}])[0][2] == 110.0

    def test_company_wide_shares_over_100_are_listed_with_those_numbers(self):
        rows = [{**_o("x", "co", 90.0, "Class A"), "cp": 70.0}, {**_o("y", "co", 80.0, "Class A"), "cp": 45.0}]
        assert snapshot.over_100(rows) == [["co", "CO", 115.0, [["x", "X", 70.0, "13D/A", False],
                                                                 ["y", "Y", 45.0, "13D/A", False]]]]

    def test_the_company_says_how_many_classes_its_holders_titles_are_of(self):
        """Findings item 489: two names for one class hid a company over 100 %."""
        rows = [_o("x", "co", 60.0, "Common Stock"), _o("y", "co", 55.0, "COM")]
        for one in ({}, {"vc": True}):                # its table knows votes by class, its cover counts one
            assert snapshot.over_100([{**r, **one} for r in rows])[0][2] == 115.0
        assert snapshot.over_100([{**r, "sc": 2} for r in rows]) == []

    def _g(self, a, b, bloc, votes=None, keys=()):
        """A 13D filing group's holding: a percentage of its class, no stake (findings item 378)."""
        return {**_o(a, b, None), "bp": bloc, "v": votes, "al": "VotingGroup", "mk": list(keys), "sc": 2}

    def test_the_votes_are_checked_as_the_voting_reading_adds_them(self):
        # Pagaya: three founders, as its own table states them
        rows = [{**_o(n, "pgy", 10.0, "Class B", "DEF 14A"), "v": v, "sc": 2} for n, v in (("a", 43.3), ("b", 42.5), ("c", 40.1))]
        assert snapshot.over_100(rows) == []
        assert snapshot.over_100(rows, "voting") == [["pgy", "PGY", 125.9, [["a", "A", 43.3, "DEF 14A", False],
                                                                            ["b", "B", 42.5, "DEF 14A", False],
                                                                            ["c", "C", 40.1, "DEF 14A", False]]]]

    def test_a_groups_part_of_its_class_is_no_vote_and_its_votes_count_once(self):
        two = [self._g("g1", "bio", 97.2, keys=["0000000001|schwartz"]), self._g("g2", "bio", 10.5, keys=["0000000001|schwartz"])]
        assert snapshot.over_100(two, "voting") == []                             # nobody states what they vote
        stated = [{**r, "v": 72.3} for r in two]
        assert snapshot.over_100(stated, "voting") == []                          # 72.3 once, not 144.6
        assert snapshot.over_100([*stated, {**_o("x", "bio", 5.0), "v": 30.0, "sc": 2}], "voting")[0][2] == 102.3
        # with one class of shares the group's part of it is its vote, and a party of it adds nothing
        one = [{**self._g("g", "abi", 60.0, keys=["0000000007|altria"]), "sc": 1},
               {**_o("altria", "abi", 8.1), "bp": 59.0, "ac": "0000000007", "sc": 1}]
        assert snapshot.over_100(one, "voting") == []
        assert snapshot.over_100([*one, {**_o("z", "abi", 41.0), "sc": 1}], "voting")[0][2] == 101.0
        # … with votes stated for it as well: known by the group's own list of its parties
        assert snapshot.over_100([one[0], {**one[1], "v": 59.0}], "voting") == []
        assert snapshot.over_100([{**one[0], "mk": []}, {**one[1], "v": 59.0}], "voting")[0][2] == 119.0
        # … or by the node it is, whatever name it stands under (findings item 399)
        assert snapshot.over_100([{**one[0], "mk": []}, {**one[1], "v": 59.0}], "voting", {"g": {"altria"}}) == []

    def test_a_percentage_that_is_no_vote_is_not_added_among_the_votes(self):
        """Findings item 398: Mobileye, Franklin BSP Realty and Wolfspeed as the rebuild of 2026-12-29 had them."""
        mbly = [{**_o("intel", "mbly", 79.8, "Class A", "13G/A"), "v": 96.9}, _o("shashua", "mbly", 7.3, "Class A", "13D")]
        assert snapshot.over_100(mbly, "voting")[0][2] == 104.2
        assert snapshot.over_100([{**r, "vc": True} for r in mbly], "voting") == []         # what its own table says
        fbrt = [{**_o("sbl", "fbrt", 100.0, "Series H Preferred Stock", "DEF 14A"), "sk": "preferred"},
                _o("blackrock", "fbrt", 10.8, "Common Stock", "13G/A")]
        assert snapshot.over_100(fbrt, "voting") == []
        wolf = [{**_o("renesas", "wolf", 39.9, None, "13G/A"), "hs": 16852372, "hp": 31.4516, "sh": 18745855},
                _o("rest", "wolf", 67.0, None, "13G/A")]
        assert snapshot.over_100(wolf) == snapshot.over_100(wolf, "voting") == []           # 98.45, not 106.9
        assert snapshot.over_100([*wolf, _o("more", "wolf", 5.0)], "voting")[0][2] == 103.45

    def test_shares_of_the_one_class_a_cover_counts_are_added_beside_a_lists(self):
        """Restaurant Brands, whose table knows one share with votes besides: one total, as the page has it."""
        rows = [{**_o("edge", "rbi", 4.95, "Common Shares"), "ols": 21_000_000, "olp": 4.83, "vc": True}, _o("x", "rbi", 99.0, "Common Stock")]
        assert snapshot.over_100(rows)[0][2] == 103.83
        assert snapshot.over_100([{**r, "sc": 2} for r in rows]) == []

    def test_the_snapshot_reads_what_the_companys_table_says_of_its_votes(self):
        asked = []

        def cy(q):
            asked.append(q)
            if "[o:OWNS]" in q and "o.until IS NULL" in q:
                return [{**_o("intel", "mbly", 79.8, "Class A", "13G/A"), "v": 96.9, "vc": said}, _o("shashua", "mbly", 7.3, "Class A", "13D")]
            return _fake_cypher(q)
        said = None
        assert snapshot.take(_fake_sql, cy)["over_100_votes"] == [["mbly", "MBLY", 104.2, ANY]]
        said = True
        assert snapshot.take(_fake_sql, cy)["over_100_votes"] == []
        assert any("b.votes_by_class AS vc" in q for q in asked)

    def test_the_snapshot_hands_the_check_the_parties_in_force(self):
        """América Móvil stood on the list with 102.56 %: the family's block, and once more on one of its members."""
        def cy(q):
            if "[o:OWNS]" in q and "o.until IS NULL" in q:
                return [{**self._g("grp", "amx", 51.0, keys=["|patrick slim domit"]), "sc": 1},
                        {**_o("patrick", "amx", None), "bp": 51.0, "v": 51.0, "sc": 1}, _o("hajj", "amx", 49.49)]
            if "[r:MEMBER_OF]" in q:
                return [{"id": "grp", "node": "patrick", "member": "Domit Patrick Slim", "until": until}]
            return _fake_cypher(q)
        until = None
        assert snapshot.take(_fake_sql, cy)["over_100_votes"] == []        # 100.49, a rounding's distance from 100
        until = "2026-12-01T00:00:00"                                      # no longer of the group: a holding of its own
        assert snapshot.take(_fake_sql, cy)["over_100_votes"] == [["amx", "AMX", 151.49, ANY]]

    def _joint(self, a, b, bloc, url=None, kind="joint_filing", **more):
        """A filing group's holding, which the ownership reading shows too (findings item 394)."""
        return {**_o(a, b, None), "bp": bloc, "al": "VotingGroup", "kd": kind, "su": url, **more}

    def test_what_a_group_reports_is_added_once(self):
        """… with what its parties hold in their own names, and a company one of them controls."""
        rows = [self._joint("g", "co", 60.0), _o("p", "co", 55.0, f="Form 4"), _o("sub", "co", 12.0, f="Form 4"), _o("p", "sub", 80.0),
                _o("x", "co", 39.0)]
        assert snapshot.over_100(rows, parties={"g": {"p"}}) == []
        assert snapshot.over_100([*rows, _o("y", "co", 7.0)], parties={"g": {"p"}}) == [
            ["co", "CO", 106.0, [["g", "G", 60.0, "13D/A", False], ["x", "X", 39.0, "13D/A", False], ["y", "Y", 7.0, "13D/A", False]]]]
        assert [r[2] for r in snapshot.over_100(rows, parties={"g": {"q"}})] == [166.0]       # nobody of it
        assert [r[2] for r in snapshot.over_100(rows[:2] + rows[3:], parties={})] == [154.0]
        # … nor what is controlled by a party that no line of its own names
        unnamed = [r for r in rows if (r["a"], r["b"]) != ("p", "co")]
        assert snapshot.over_100(unnamed, parties={"g": {"p"}}) == [] and snapshot.over_100(unnamed)[0][2] == 111.0

    def test_a_joint_filing_is_one_line(self):
        """DaVita, whose page listed Berkshire's own line beside its group's: one statement, read on either side."""
        url = "https://www.sec.gov/Archives/edgar/data/%s/000119312526100001/0001193125-26-100001-index.htm"
        own = {**_o("filer", "co", 60.0), "su": url % 1067983}
        assert snapshot.over_100([self._joint("g", "co", 60.0, url % 927066), own]) == []
        assert snapshot.over_100([self._joint("g", "co", 60.0, url % 927066, "voting_pact"), own])[0][2] == 120.0

    def test_shares_a_group_only_votes_are_in_its_votes_alone(self):
        """AB InBev's nine, and Altria, whose shares they vote: 52.3 % of the votes, 39.0 of the shares."""
        rows = [self._joint("g", "abi", 52.3, sh=769_576_631, vs=1_031_561_286), _o("x", "abi", 55.0)]
        assert snapshot.over_100(rows) == [] and snapshot.over_100(rows, "voting")[0][2] == 107.3

    def test_the_snapshot_asks_for_what_these_rules_need(self):
        asked = []

        def cy(q):
            asked.append(q)
            if "[o:OWNS]" in q and "o.until IS NULL" in q:
                return [self._joint("grp", "co", 60.0), _o("p", "co", 55.0)]
            if "[r:MEMBER_OF]" in q:
                return [{"id": "grp", "node": "p", "member": "P", "until": until}]
            return _fake_cypher(q)
        until = None
        assert snapshot.take(_fake_sql, cy)["over_100"] == []
        until = "2026-12-01T00:00:00"                                      # no longer of the group: added beside it
        assert snapshot.take(_fake_sql, cy)["over_100"] == [["co", "CO", 115.0, ANY]]
        live = next(q for q in asked if "[o:OWNS]" in q)
        assert all(f in live for f in ("o.voting_shares AS vs", "o.source_url AS su", "a.kind AS kd", "o.shares AS sh"))

    def test_a_group_that_controls_an_owner_by_its_part_of_the_class_is_looked_through(self):
        rows = [_o("brc", "ambev", 71.9), _o("abi", "ambev", 61.73, f="EX-8.1"), {**_o("brc", "abi", None), "bp": 52.3}]
        assert snapshot.over_100(rows) == []

    def test_a_company_over_100_is_listed_with_its_owners_highest_first(self):
        out = snapshot.over_100([_o("x", "sirius", 49.5), _o("y", "sirius", 40.15), _o("z", "sirius", 37.1)])
        assert out == [["sirius", "SIRIUS", 126.75, [["x", "X", 49.5, "13D/A", False],
                                                      ["y", "Y", 40.15, "13D/A", False],
                                                      ["z", "Z", 37.1, "13D/A", False]]]]

    @pytest.mark.parametrize("rows", [
        [_o("x", "c", 60), _o("y", "c", 40.4)],                       # within the panel's 0.5 tolerance
        [_o("x", "c", 60), _o("x", "c", 55)],                         # one owner, two edges: its highest counts, alone
        [_o("c", "c", 99), _o("y", "c", 60)],                         # a self-loop is dropped, as on the panel
        [_o("x", "c", 60, "Class A"), _o("y", "c", 60, "Class B")],   # two named classes: no single total
        [_o("x", "c", None), _o("y", "c", 90)],                       # an unknown stake adds nothing
    ])
    def test_what_the_panel_does_not_flag_is_not_listed(self, rows):
        assert snapshot.over_100(rows) == []

    def test_a_holder_the_table_counts_in_anothers_row_is_not_summed(self):
        # Warner Music's Class B: two companies Len Blavatnik controls, inside his row
        rows = [_o("len", "wmg", 99.8, "Class B", f="DEF 14A"),
                {**_o("aieh", "wmg", 99.3, "Class B", f="DEF 14A"), "ci": "len", "cx": "full"}]
        assert snapshot.over_100(rows) == []
        assert snapshot.over_100([rows[0], {**rows[1], "cx": "partial"}])[0][2] == 199.1

    def test_a_stale_holding_is_not_summed(self):
        # findings item 171: Dick's read 114.4 % with Wells Fargo's 4.87 % of 2013 and seven more
        rows = [_o("x", "dicks", 49.5), _o("y", "dicks", 40.0), _o("old", "dicks", 20.0, st=True)]
        assert snapshot.over_100(rows) == []
        over = snapshot.over_100(rows + [_o("z", "dicks", 15.0)])
        assert over[0][2] == 104.5 and [r[0] for r in over[0][3]] == ["x", "y", "z"]      # … nor listed in the sum

    def test_an_indirect_owner_beside_a_direct_one_is_not_summed(self):
        # findings item 101: Heineken N.V. (indirect) beside 3-101-949828 S.A. (direct)
        rows = [{**_o("heineken", "florida", 100.0, f="RR"), "d": "indirect"},
                {**_o("costa", "florida", 100.0, f="RR"), "d": "direct"}]
        assert snapshot.over_100(rows) == []
        # and a company that is over 100 % lists only what was added
        rows += [{**_o("z", "florida", 30.0), "d": None}]
        assert [[o[0] for o in r[3]] for r in snapshot.over_100(rows)] == [["costa", "z"]]
        assert snapshot.over_100(rows)[0][2] == 130.0

    def test_a_controller_s_13d_beside_the_company_it_controls_is_not_summed(self):
        # findings item 102: BRC's 13D/A on AmBev counts AB InBev's shares; BRC
        # votes 52.3 % of AB InBev in its bloc, so it controls it
        rows = [_o("brc", "ambev", 71.9), _o("abi", "ambev", 61.73, f="EX-8.1"),
                {**_o("brc", "abi", None), "v": 52.3, "ot": "minority"}]
        assert snapshot.over_100(rows) == []
        # a passive holding in the other owner is no control: both are summed
        rows[2] = {**_o("brc", "abi", 7.0, f="13G")}
        assert [r[2] for r in snapshot.over_100(rows)] == [133.63]

    def test_one_owner_counts_once_with_its_highest_stake(self):
        rows = [_o("x", "c", 60), _o("x", "c", 30), _o("y", "c", 45)]
        assert [r[2] for r in snapshot.over_100(rows)] == [105.0]
        assert snapshot.over_100(list(reversed(rows)))[0][3][0][2] == 60

    def test_the_snapshot_reads_live_drawn_edges_only(self):
        seen = []
        def cy(q):
            seen.append(q)
            return _fake_cypher(q)
        snap = snapshot.take(_fake_sql, cy)
        q = next(x for x in seen if "[o:OWNS]" in x)
        assert "o.until IS NULL" in q and "COALESCE(o.shortcut, false) <> true" in q
        assert "o.direct_or_indirect AS d" in q        # the summary needs the mode (item 101)
        assert snap["over_100"] == [] and snap["cycles"] == []


class TestCycles:
    @pytest.mark.parametrize("edges, expected", [
        ([("a", "b"), ("b", "c")], []),                                        # a chain
        ([("texaco", "chevron"), ("chevron", "texaco")], [["chevron", "texaco"]]),
        ([("s", "s"), ("s", "t")], [["s"]]),                                    # a self-loop on its own
        ([("a", "b"), ("b", "c"), ("c", "a"), ("c", "d"), ("d", "e"), ("e", "d")],
         [["a", "b", "c"], ["d", "e"]]),                                        # two components
        ([("a", "b"), ("b", "a"), ("b", "b")], [["a", "b"], ["b"]]),            # the loop inside a cycle too
    ])
    def test_cycles(self, edges, expected):
        assert snapshot.cycles([{"a": a, "b": b} for a, b in edges]) == expected

    def test_a_long_chain_does_not_recurse(self):
        rows = [{"a": f"n{i}", "b": f"n{i + 1}"} for i in range(5000)] + [{"a": "n5000", "b": "n0"}]
        assert len(snapshot.cycles(rows)[0]) == 5001


class TestChecksDiff:
    ENT = [["lei:S", "SIRIUS XM", "gleif", None, "S", None], ["u-1", "Chubb Seguros Chile", "sec-edgar", None, None, None],
           ["sec:T", "Texaco", "sec-edgar", "T", None, None], ["sec:C", "CHEVRON", "sec-edgar", "C", None, None]]

    def _s(self, over, cyc, ent=None):
        return {"entities": ent or self.ENT, "persons": [], "over_100": over, "cycles": cyc}

    def test_a_uuid_issuer_re_minted_is_the_same_issuer(self, capsys):
        ent2 = [["u-2", "Chubb Seguros Chile", "sec-edgar", None, None, None]] + self.ENT[2:] + self.ENT[:1]
        diff._print_checks(self._s([["u-1", "Chubb Seguros Chile", 198.95, []]], []),
                           self._s([["u-2", "Chubb Seguros Chile", 198.95, []]], [], ent2))
        assert "over 100 %: 1 -> 1; gone 0, new 0" in capsys.readouterr().out

    def test_gone_new_and_changed_are_named(self, capsys):
        diff._print_checks(self._s([["lei:S", "SIRIUS XM", 213.59, []], ["u-1", "Chubb Seguros Chile", 198.95, []]],
                                   [["sec:C", "sec:T"]]),
                           self._s([["lei:S", "SIRIUS XM", 79.0, []]], [["lei:S"]]))
        out = capsys.readouterr().out
        assert "-  198.95  Chubb Seguros Chile\n" in out
        assert "~  213.59 ->   79.00  SIRIUS XM  lei:S" in out
        assert "ownership cycles: 1 -> 1; gone 1, new 1" in out
        assert "- CHEVRON (sec:C) <-> Texaco (sec:T)" in out
        assert "+ self-loop SIRIUS XM (lei:S)" in out

    def test_the_votes_over_100_have_a_list_of_their_own(self, capsys):
        diff._print_checks({**self._s([], []), "over_100_votes": [["sec:T", "Texaco", 132.6, []]]},
                           {**self._s([], []), "over_100_votes": [["sec:C", "CHEVRON", 125.9, []]]})
        out = capsys.readouterr().out
        assert "over 100 % of the votes: 1 -> 1; gone 1, new 1" in out
        assert "-  132.60  Texaco" in out and "+  125.90  CHEVRON" in out
        diff._print_checks(self._s([], []), {**self._s([], []), "over_100_votes": []})
        assert "of the votes: - -> 0; gone 0, new 0 (no check in the previous snapshot, before item 378)" in capsys.readouterr().out

    def test_a_previous_snapshot_without_the_checks_lists_all_as_new(self, capsys):
        diff._print_checks({"entities": [], "persons": []}, self._s([["lei:S", "SIRIUS XM", 213.59, []]], []))
        assert "over 100 %: - -> 1; gone 0, new 1 (no check in the previous snapshot" in capsys.readouterr().out

    def test_a_new_snapshot_without_the_checks_prints_nothing(self, capsys):
        diff._print_checks({}, {"entities": [], "persons": []})
        assert capsys.readouterr().out == ""

    def test_the_holders_counted_in_anothers_row_are_compared_by_name(self, capsys):
        # a uuid owner re-minted by the rebuild is the same holder; one mark is gone, one new
        was = {**self._s([], []), "counted_in": [["u-1", "lei:S", "sec:C", "full", "stated"],
                                                 ["sec:T", "lei:S", "sec:C", "same_block", "inferred"]]}
        ent2 = [["u-2", "Chubb Seguros Chile", "sec-edgar", None, None, None]] + self.ENT[2:] + self.ENT[:1]
        now = {**self._s([], [], ent2), "counted_in": [["u-2", "lei:S", "sec:C", "full", "stated"],
                                                       ["sec:T", "lei:S", "sec:C", "full", "stated"]]}
        diff._print_checks(was, now)
        out = capsys.readouterr().out
        assert "counted in another holder's row: 2 -> 2; gone 1, new 1" in out
        assert "- sec:T in sec:C at lei:S (same_block, inferred)" in out and "+ sec:T in sec:C at lei:S (full, stated)" in out

    def test_the_estimates_across_a_share_merger_are_compared(self, capsys):
        # findings item 309: an estimate goes when the holder files again
        row = ["BlackRock, Inc.", "MasterBrand, Inc.", 9.5105, 15.08, "AMERICAN WOODMARK CORP", 15.0, "2026-05-28"]
        new = ["BlackRock, Inc.", "SKYWORKS SOLUTIONS INC", 4.4783, 8.29, "Qorvo, Inc.", 10.6, "2026-10-05"]
        diff._print_checks({**self._s([], []), "merger_estimates": [row]}, {**self._s([], []), "merger_estimates": [new]})
        out = capsys.readouterr().out
        assert "estimates across a share merger: 1 -> 1; gone 1, new 1" in out
        assert "- BlackRock, Inc. → MasterBrand, Inc.: 9.5105 % recalculated, about 15.08 % with 15.0 % of AMERICAN WOODMARK CORP (2026-05-28)" in out
        assert "+ BlackRock, Inc. → SKYWORKS SOLUTIONS INC: 4.4783 % recalculated, about 8.29 %" in out
        diff._print_checks(self._s([], []), {**self._s([], []), "merger_estimates": [row]})
        assert "estimates across a share merger: - -> 1; gone 0, new 1" in capsys.readouterr().out
        diff._print_checks(self._s([], []), self._s([], []))
        assert "estimates across a share merger" not in capsys.readouterr().out      # a kit from before them

    def test_a_previous_snapshot_from_before_the_marks(self, capsys):
        diff._print_checks(self._s([], []), {**self._s([], []), "counted_in": []})
        assert "counted in another holder's row: - -> 0; gone 0, new 0" in capsys.readouterr().out


class TestTimings:
    """The user, 2026-11-11: the big steps' durations — GLEIF, UK PSC, the
    replay's phases and per source (SEC, Wikidata), Exhibit 21 and its history."""

    def test_the_snapshot_reads_the_kit_folder_s_timings(self, tmp_path):
        f = tmp_path / "timings.tsv"
        f.write_text("2a bulk import: GLEIF (curated subset)\t900\n6.A run-all over the list · sec_edgar\t5400\n"
                     "half a line\n6.C2 Exhibit 21 history\t1500\n")
        assert snapshot.timings(str(f)) == [["2a bulk import: GLEIF (curated subset)", 900],
                                            ["6.A run-all over the list · sec_edgar", 5400],
                                            ["6.C2 Exhibit 21 history", 1500]]
        assert snapshot.timings(str(tmp_path / "none.tsv")) == []

    def test_the_diff_prints_minutes_previous_against_new(self, capsys):
        diff._print_timings({"timings": [["2a GLEIF", 600], ["6.C Exhibit 21", 1200]]},
                            {"timings": [["2a GLEIF", 900], ["6.C Exhibit 21", 1200], ["6.C2 history", 1500]]})
        out = capsys.readouterr().out
        assert "2a GLEIF" in out and "10.0 ->   15.0  (+5.0)" in out
        assert "6.C2 history" in out and "-> " in out and "25.0" in out
        diff._print_timings({}, {})
        assert capsys.readouterr().out == ""

    def test_the_rebuild_script_times_each_step_and_splits_the_import(self):
        script = (KIT / "rebuild.sh").read_text()
        assert 't "2a bulk import: GLEIF' in script and 't "2b bulk import: UK PSC' in script
        assert "close_step" in script and "timings.tsv" in script and "Timings (min)" in script


calls_by_step = _load("calls_by_step")


class TestCallsByStep:
    """Findings item 135: EDGAR was asked 14,399 times in a rebuild, 11,753 of
    them for a filer's record — and nothing said in which step."""

    ROWS = [{"source": "sec-edgar", "what": "filer-record", "n": 700},
            {"source": "sec-edgar", "what": "full-text", "n": 30},
            {"source": "sec-edgar", "what": "", "n": 5},             # counted before the types existed
            {"source": "sec-edgar", "what": None, "n": 2},           # … a second untyped group of the same source
            {"source": "gleif", "n": 40}, {"source": "bucket:edgar", "what": None, "n": 9},
            {"source": None, "n": 3}]

    def test_the_totals_are_keyed_by_source_and_request_type(self):
        assert calls_by_step.totals(lambda q: self.ROWS) == {
            "sec-edgar/filer-record": 700, "sec-edgar/full-text": 30, "sec-edgar": 7, "gleif": 40, "bucket:edgar": 9}
        assert calls_by_step.totals(lambda q: None) == {}

    def test_a_step_is_what_was_added_since_the_step_before(self, tmp_path):
        tsv, state = str(tmp_path / "calls.tsv"), str(tmp_path / "state.json")
        first = calls_by_step.record("2a GLEIF", {"gleif": 40}, tsv, state)
        second = calls_by_step.record("6.A run-all", {"gleif": 40, "sec-edgar/filer-record": 700, "sec-edgar/xbrl": 20},
                                      tsv, state)
        third = calls_by_step.record("7 close-absent-from-table",
                                     {"gleif": 41, "sec-edgar/filer-record": 5700, "sec-edgar/xbrl": 20}, tsv, state)
        assert first == {"gleif": 40}                        # no state file: from zero
        assert second == {"sec-edgar/filer-record": 700, "sec-edgar/xbrl": 20}   # an unchanged source is no row
        assert third == {"gleif": 1, "sec-edgar/filer-record": 5000}
        assert calls_by_step.read(tsv) == [["2a GLEIF", "gleif", 40],
                                           ["6.A run-all", "sec-edgar/filer-record", 700],
                                           ["6.A run-all", "sec-edgar/xbrl", 20],
                                           ["7 close-absent-from-table", "gleif", 1],
                                           ["7 close-absent-from-table", "sec-edgar/filer-record", 5000]]

    def test_a_total_that_fell_counts_from_zero(self, tmp_path):
        tsv, state = str(tmp_path / "calls.tsv"), str(tmp_path / "state.json")
        calls_by_step.record("old database", {"gleif": 900}, tsv, state)
        assert calls_by_step.record("2a GLEIF", {"gleif": 40}, tsv, state) == {"gleif": 40}

    def test_a_broken_state_file_is_a_start_from_zero(self, tmp_path):
        state = tmp_path / "state.json"
        state.write_text("{half")
        assert calls_by_step.record("2a", {"gleif": 40}, str(tmp_path / "calls.tsv"), str(state)) == {"gleif": 40}

    def test_reading_skips_what_is_no_row(self, tmp_path):
        f = tmp_path / "calls.tsv"
        f.write_text("6.A\tsec-edgar/filer-record\t700\nhalf a line\n6.A\tgleif\tmany\n")
        assert calls_by_step.read(str(f)) == [["6.A", "sec-edgar/filer-record", 700]]
        assert calls_by_step.read(str(tmp_path / "none.tsv")) == []

    def test_the_log_line_names_each_source_and_what_it_was_asked_most(self):
        step = {"sec-edgar/filer-record": 3900, "sec-edgar/filing-document": 310, "wikidata": 12, "bucket:edgar": 80}
        assert calls_by_step.line("7 x", step) == "  calls in 7 x: sec-edgar 4,210 (filer-record 3,900), wikidata 12"
        assert calls_by_step.line("5 accounts", {"bucket:edgar": 3}) == "  calls in 5 accounts: none"
        assert calls_by_step.by_source(step) == {"sec-edgar": 4210, "wikidata": 12, "bucket:edgar": 80}

    def test_the_snapshot_keeps_the_kit_folder_s_calls(self, monkeypatch):
        monkeypatch.setattr(snapshot.calls_by_step, "read", lambda path=None: [["6.A", "gleif", 4]])
        assert snapshot.take(_fake_sql, _fake_cypher)["calls_by_step"] == [["6.A", "gleif", 4]]

    def test_the_diff_prints_each_step_previous_against_new(self, capsys):
        old = {"calls_by_step": [["6.A run-all", "sec-edgar/filer-record", 4000], ["6.A run-all", "sec-edgar/xbrl", 100],
                                 ["6.A run-all", "bucket:edgar", 50]]}
        new = {"calls_by_step": [["6.A run-all", "sec-edgar/filer-record", 900], ["6.A run-all", "sec-edgar/xbrl", 100],
                                 ["6.A run-all", "wikidata", 7], ["7 close-absent-from-table", "sec-edgar/filer-record", 5000]]}
        diff._print_calls_by_step(old, new)
        out = capsys.readouterr().out.splitlines()
        row = lambda *words: next(line.split() for line in out if all(w in line for w in words))  # noqa: E731
        assert row("6.A run-all", "sec-edgar")[-3:] == ["4100", "->", "1000"]
        assert row("filer-record", "4000")[-3:] == ["4000", "->", "900"]
        assert row("6.A run-all", "wikidata")[-3:] == ["0", "->", "7"]     # the step was recorded, the source not asked
        assert row("7 close-absent-from-table", "sec-edgar")[-3:] == ["-", "->", "5000"]
        assert not any("bucket" in line for line in out)
        diff._print_calls_by_step({}, {})
        assert capsys.readouterr().out == ""

    def test_the_steps_are_printed_once_in_their_own_section(self):
        script = (KIT / "diff_snapshots.py").read_text()
        assert '"calls_by_step")}' in script                    # kept out of the generic counts
        assert script.count("    _print_calls_by_step(P, N)\n") == 1

    def test_the_rebuild_records_after_every_step_that_asks_a_source(self):
        script = (KIT / "rebuild.sh").read_text()
        assert ': > "$R/calls.tsv"; rm -f "$R/calls_state.json"' in script
        assert 'case "$STEP" in 0*|1*) ;; *) calls "$STEP" ;; esac' in script
        # step 7 runs the backend's finishing list one step at a time and records after each
        loop = script[script.index("while IFS=$'\\t' read -r name label; do"):script.index('done <<< "$FINISHING"')]
        assert loop.index("manage.py finish --profile after-scrapes --only") < loop.index('calls "7 $label"')
        assert "by step (bucket left out)" in script

    def test_the_replay_records_after_every_phase(self):
        script = (KIT / "replay_scrapes.py").read_text()
        assert "    timing(label, took)\n    calls(label)\n" in script
        assert 'calls("F industry fill")' in script
        assert script.index("source_calls.flush()") < script.index("calls_by_step.record(")


class TestTheReplayRetriesWhatALossLeftUnfound:
    """Findings item 263: "Brc S.A R.L." is found only as the node Anheuser-Busch
    InBev's 13D group writes; when that section was lost and read again by A3,
    BRC — long past in the list — stayed not found."""
    SCRIPT = (KIT / "replay_scrapes.py").read_text()

    def _replay(self, sec_status):
        """The retry phases of the script, run against a stub: which companies each phase visits."""
        visits: list[tuple[str, str]] = []
        state = {"phase": None, "calls": 0}

        def run_scrape_all(name, depth):
            state["calls"] += 1
            status = sec_status(name, state["phase"])
            return {"results": {"sec_edgar": {"status": status, "total": 0, "failed_sections": ["13D/G owners"]}}}

        class _Run(dict):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def phase(label, names, fn):
            state["phase"] = label.split()[0]
            for name in names:
                visits.append((state["phase"], name))
                fn(name)

        class _Spec:
            name = "sec_edgar"
            @staticmethod
            def run(name, depth, country): return {"status": "ok", "total": 12}

        head = self.SCRIPT[self.SCRIPT.index("def run_all(name):"):self.SCRIPT.index("def phase(label, names, fn):")]
        tail = self.SCRIPT[self.SCRIPT.index('steps = sys.argv[1:]'):self.SCRIPT.index("def ex21(name):")]
        tail = tail.replace("from app.scraper.scraper_registry import registered", "registered = lambda: [_Spec]")
        import time as real_time
        ns = {"run_scrape_all": run_scrape_all, "record_run": lambda *a: _Run(), "phase": phase, "_Spec": _Spec,
              "time": type("T", (), {"sleep": staticmethod(lambda s: None), "time": real_time.time})(),
              "sys": type("S", (), {"argv": ["x", "A"]})(), "TARGETS": ["AB InBev", "Heineken", "Brc"], "REFRESHED": [],
              "WIKIDATA_FAILED": [], "SEC_PARTIAL": [], "SEC_NOT_FOUND": [], "SOURCE_SECONDS": {}}
        exec(head + tail, ns)                                             # noqa: S102 — the kit's own text
        return visits

    def test_a_company_not_found_is_asked_again_after_a_retry(self):
        def status(name, phase):
            if name == "AB InBev":
                return "partial" if phase == "A" else "ok"
            return "no_results" if (name == "Heineken" or phase == "A") else "ok"      # Brc: found once A3 wrote the group
        visits = self._replay(status)
        assert [v for v in visits if v[0] == "A3"] == [("A3", "AB InBev")]
        assert [v for v in visits if v[0] == "A4"] == [("A4", "Heineken"), ("A4", "Brc")]
        assert visits.index(("A3", "AB InBev")) < visits.index(("A4", "Brc"))

    def test_the_second_visit_does_not_depend_on_a_loss(self):
        """Findings item 445: a claim that needs what a later company wrote was there
        in the rebuilds the network had disturbed, and missing in the one it had not."""
        visits = self._replay(lambda name, phase: "no_results" if name != "AB InBev" else "ok")
        assert [v for v in visits if v[0] != "A"] == [("A4", "Heineken"), ("A4", "Brc")]

    def test_nobody_left_to_find_is_no_phase(self):
        assert {v[0] for v in self._replay(lambda name, phase: "ok")} == {"A"}


class TestAPartial13fRun:
    """Findings item 331: on 2026-12-22 fifteen 13F searches for Berkshire's
    holders got a 500 from EDGAR's index; the replay line read 'ok', nothing ran
    again, and the diff filed the 88 holders gone under the sample's churn."""
    SCRIPT = (KIT / "replay_scrapes.py").read_text()

    def _replay(self, results):
        """Phase E of the script against a stub: (visits, the printed rows)."""
        visits, rows, answers = [], [], {k: list(v) for k, v in results.items()}

        def phase(label, names, fn):
            for name in names:
                visits.append((label.split()[0], name))
                rows.append(fn(name))
        short = self.SCRIPT[self.SCRIPT.index("def short(res):"):self.SCRIPT.index("def timing(label")]
        tail = self.SCRIPT[self.SCRIPT.index("F13_PARTIAL: list[str] = []"):self.SCRIPT.index('if "F" in steps:')]
        ns = {"run_sec_13f": lambda name: answers[name].pop(0), "phase": phase, "steps": ["E"], "F13": list(results),
              "time": type("T", (), {"sleep": staticmethod(lambda s: None)})()}
        exec(short + tail, ns)                                            # noqa: S102 — the kit's own text
        return visits, rows

    def test_a_partial_run_is_read_once_more(self):
        visits, rows = self._replay({
            "BERKSHIRE": [{"status": "partial", "total": 278, "searches_failed": 15}, {"status": "ok", "total": 375}],
            "YouTube": [{"status": "no_results", "total": 0}]})
        assert visits == [("E", "BERKSHIRE"), ("E", "YouTube"), ("E2", "BERKSHIRE")]
        assert rows[0] == {"status": "partial", "total": 278, "searches_failed": 15}, "the line shows what was lost"
        assert rows[2] == {"status": "ok", "total": 375}

    def test_a_filing_not_read_is_told_too(self):
        _, rows = self._replay({"BERKSHIRE": [{"status": "partial", "total": 374, "searches_failed": 0, "tables_failed": 1},
                                              {"status": "ok", "total": 375, "tables_failed": 0}]})
        assert rows == [{"status": "partial", "total": 374, "tables_failed": 1}, {"status": "ok", "total": 375}]

    def test_once_only(self):
        visits, _ = self._replay({"BERKSHIRE": [{"status": "partial", "searches_failed": 2}] * 2})
        assert visits == [("E", "BERKSHIRE"), ("E2", "BERKSHIRE")]

    def test_no_loss_no_second_visit(self):
        visits, rows = self._replay({"BERKSHIRE": [{"status": "ok", "total": 375, "searches_failed": 0}]})
        assert visits == [("E", "BERKSHIRE")] and "searches_failed" not in rows[0]

    @staticmethod
    def _runs(*rows):
        return {"runs": [{"source": s, "target": t, "status": st} for s, t, st in rows]}

    def test_the_diff_says_whose_churn_is_the_network(self):
        [line] = diff.partial_13f(self._runs(("all", "BERKSHIRE", "partial"), ("sec-13f", "BERKSHIRE", "partial"),
                                             ("sec-13f", "YouTube", "ok")))
        assert line.startswith("  ! the 13F run for BERKSHIRE is partial")

    def test_a_retry_that_read_it_all_clears_the_line(self):
        assert diff.partial_13f(self._runs(("sec-13f", "BERKSHIRE", "partial"), ("sec-13f", "BERKSHIRE", "ok"))) == []

    def test_a_retry_that_lost_again_keeps_it(self):
        assert len(diff.partial_13f(self._runs(("sec-13f", "B", "ok"), ("sec-13f", "B", "partial")))) == 1

    def test_a_snapshot_without_runs_prints_nothing(self):
        assert diff.partial_13f({}) == []

    @pytest.mark.parametrize("status", ["failed", "fresh", "running"])
    def test_only_a_partial_run_is_named(self, status):
        # a failed run wrote nothing and says so itself; this line is for the run that wrote a part
        assert diff.partial_13f(self._runs(("sec-13f", "B", status))) == []

    def test_the_edge_section_prints_it(self, capsys):
        new = {**_snap([ISSUER], []), **self._runs(("sec-13f", "BERKSHIRE HATHAWAY INC.", "partial"))}
        diff._print_edges(_snap([ISSUER, DIXON_NODE], [[DIXON, BRK, "sec-edgar", None, "13F"]]), new)
        out = capsys.readouterr().out
        assert "13F sample churn (expected): gone 1" in out and "! the 13F run for BERKSHIRE HATHAWAY INC. is partial" in out


class TestStakeHistory:
    """Findings item 202: the 12-03 verify saw StakeHistory 222 -> 207 and could
    not say whose rows went; the snapshot lists them and the diff names them."""
    ENT = [["lei:B", "BlackRock, Inc.", "gleif", None, "B", None], ["sec:S", "STAAR SURGICAL CO", "sec-edgar", "S", None, None],
           ["u-1", "Some Holder", "sec-edgar", None, None, None]]

    def _s(self, rows, ent=None):
        return {"entities": ent or self.ENT, "persons": [], "stake_history": rows}

    def test_the_snapshot_lists_the_rows(self):
        def sql(q):
            if "FROM StakeHistory" in q:
                return [{"from_id": "lei:B", "to_id": "sec:S", "as_of": "2026-02-01T00:00:00", "stake_percent": 9.1,
                         "previous_percent": 14.2, "filing_type": "13G/A"}]
            return _fake_sql(q)
        snap = snapshot.take(sql, _fake_cypher)
        assert snap["stake_history"] == [["lei:B", "sec:S", "2026-02-01", 9.1, 14.2, "13G/A", False]]

    def test_the_snapshot_says_which_rows_are_recalculated(self):
        def sql(q):
            if "FROM StakeHistory" in q:
                assert "restated" in q
                return [{"from_id": "lei:B", "to_id": "sec:S", "as_of": "2026-11-16", "stake_percent": 7.447,
                         "previous_percent": 7.3, "filing_type": "13G", "restated": True}]
            return _fake_sql(q)
        assert snapshot.take(sql, _fake_cypher)["stake_history"][0][6] is True

    def test_a_statements_two_numbers_are_counted_not_listed(self, capsys):
        # findings item 213: every recalculated holding of 5 % has the pair
        was = self._s([["lei:B", "sec:S", "2025-01-01", 14.2, None, "13G"]])
        now = self._s([["lei:B", "sec:S", "2025-01-01", 14.2, None, "13G", False],
                       ["u-1", "sec:S", "2026-09-30", 7.3, None, "13G", False],
                       ["u-1", "sec:S", "2026-11-16", 7.447, 7.3, "13G", True]])
        diff._print_stake_history(was, now)
        out = capsys.readouterr().out
        assert "stake history rows: 1 -> 3; gone 0, new 2" in out
        assert "recalculated against a newer share total: 0 -> 1" in out
        assert "+ 1 holding(s) with one statement's two numbers, as filed and recalculated (item 213) — not listed" in out
        assert "Some Holder" not in out

    def test_a_recalculated_row_beside_a_real_change_is_listed_and_marked(self, capsys):
        now = self._s([["lei:B", "sec:S", "2025-01-01", 14.2, None, "13G", False],
                       ["lei:B", "sec:S", "2026-09-30", 9.1, 14.2, "13G/A", False],
                       ["lei:B", "sec:S", "2026-11-16", 9.3, 9.1, "13G/A", True]])
        diff._print_stake_history(self._s([]), now)
        out = capsys.readouterr().out
        assert ("+ BlackRock, Inc. (lei:B) -> STAAR SURGICAL CO (sec:S): 3 row(s) — 2025-01-01 14.2, "
                "2026-09-30 9.1 (was 14.2), 2026-11-16 9.3 (was 9.1, recalculated)") in out
        assert "not listed" not in out

    def test_gone_and_new_are_named_per_holding(self, capsys):
        was = self._s([["lei:B", "sec:S", "2025-01-01", 14.2, None, "13G"], ["lei:B", "sec:S", "2026-02-01", 9.1, 14.2, "13G/A"],
                       ["u-1", "sec:S", "2026-01-01", 6.0, None, "13G"]])
        ent2 = self.ENT[:2] + [["u-2", "Some Holder", "sec-edgar", None, None, None]]
        now = self._s([["u-2", "sec:S", "2026-01-01", 6.0, None, "13G"], ["u-2", "sec:S", "2026-06-01", 4.0, 6.0, "13G/A"]], ent2)
        diff._print_stake_history(was, now)
        out = capsys.readouterr().out
        assert "stake history rows: 3 -> 2; gone 2, new 1" in out
        assert "- BlackRock, Inc. (lei:B) -> STAAR SURGICAL CO (sec:S): 2 row(s) — 2025-01-01 14.2, 2026-02-01 9.1 (was 14.2)" in out
        assert "+ Some Holder -> STAAR SURGICAL CO (sec:S): 1 row(s) — 2026-06-01 4.0 (was 6.0)" in out

    def test_identical_rows_are_counted_and_called_out(self, capsys):
        # findings item 208: Berkshire -> Lennar's 12.3709 was written twice;
        # a set showed 209 rows of 211 and hid it
        row = ["lei:B", "sec:S", "2026-11-16", 12.3709, 12.5, "13G/A"]
        diff._print_stake_history(self._s([row]), self._s([row, list(row)]))
        out = capsys.readouterr().out
        assert "stake history rows: 1 -> 2; gone 0, new 1" in out
        assert "! BlackRock, Inc. (lei:B) -> STAAR SURGICAL CO (sec:S): the row 2026-11-16 12.3709 (was 12.5) is there 2 times" in out
        assert "+ BlackRock, Inc. (lei:B) -> STAAR SURGICAL CO (sec:S): 1 row(s) — 2026-11-16 12.3709 (was 12.5)" in out

    def test_a_previous_snapshot_without_the_rows(self, capsys):
        diff._print_stake_history({"entities": [], "persons": []}, self._s([]))
        assert "stake history rows: - -> 0; gone 0, new 0 (no rows in the previous snapshot" in capsys.readouterr().out

    def test_a_new_snapshot_without_the_rows_prints_nothing(self, capsys):
        diff._print_stake_history({}, {"entities": [], "persons": []})
        assert capsys.readouterr().out == ""


def test_the_diff_prints_the_stake_history_section(tmp_path, monkeypatch, capsys):
    import json
    base = {"counts": {}, "entities": [], "persons": [], "owns_edges": [], "lei_and_cik": [],
            "wikidata_entities": [], "users": []}
    for name, rows in (("p.json", []), ("n.json", [["sec:A", "sec:B", "2026-01-01", 6.0, None, "13G"]])):
        (tmp_path / name).write_text(json.dumps({**base, "stake_history": rows}))
    monkeypatch.setattr(diff.sys, "argv", ["diff", str(tmp_path / "p.json"), str(tmp_path / "n.json")])
    diff.main()
    assert "stake history rows: 0 -> 1; gone 0, new 1" in capsys.readouterr().out
