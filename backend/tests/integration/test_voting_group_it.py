"""
Writing a 13D voting group, against a real ArcadeDB.

The identity rule lives in Cypher and in list properties that a mocked session
would accept whatever they contained, so this is where it is actually checked:
one node per agreement across amendments, members linked without disturbing what
they already are, and the bloc kept out of the disclosed-percentage sum.
"""
import pytest

pytestmark = pytest.mark.integration


@pytest.fixture
def graph(it_db):
    it_db.run_command("CREATE (s:Source {id:'sec', name:'SEC EDGAR'})")
    it_db.run_command("CREATE (s:Source {id:'wd', name:'Wikidata'})")
    it_db.run_command(
        "CREATE (e:Entity {id:'abi', name:'Anheuser-Busch InBev', type:'company'})")
    # Already in the graph from Wikidata, with its own edge and classification.
    it_db.run_command(
        "CREATE (e:Entity {id:'stichting', name:'Stichting Anheuser-Busch InBev', "
        "type:'nonprofit', wikidata_id:'Q123745618', "
        "name_normalized:'stichting anheuser busch inbev'})")
    it_db.run_command(
        "MATCH (a {id:'stichting'}), (b {id:'abi'}) "
        "CREATE (a)-[:OWNS {source_id:'wd', stake_percent:null}]->(b)")
    return it_db


def _roster(*parties):
    from app.scraper.group_members import _member_key
    return [_member_key(n, c) for n, c in parties]


def _no_registrant_unless_patched():
    """EDGAR knows none of the members a test names without a CIK (the
    member lookup of findings item 280 is the outside world here), unless the
    test answers the lookup itself."""
    from unittest.mock import patch
    from app.scraper import sec_lookup
    if hasattr(sec_lookup._exact_name_registrant, "side_effect"):
        from contextlib import nullcontext
        return nullcontext()
    return patch.object(sec_lookup, "_exact_name_registrant", return_value=None)


ABI_ROSTER = (("BRC S.a R.L.", "1301486"), ("Stichting Anheuser-Busch InBev", None),
              ("Eugenie Patri Sebastien S.A.", None), ("Rayvax", None),
              ("Jorge Paulo Lemann", None))


class TestGroupNodeIdentity:
    def test_a_group_is_created_once(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group
        gid = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*ABI_ROSTER), "sec")
        rows = graph.run_command(
            "MATCH (g:VotingGroup) "
            "RETURN g.id AS id, g.name AS name, g.type AS type")
        assert len(rows) == 1 and rows[0]["id"] == gid
        # Named for what it is and how many are in it — the panel already says
        # whose shares they are, and naming it after the company read as though
        # the group were a subsidiary of it.
        assert rows[0]["name"] == "Voting group · 5 parties"

    def test_a_later_amendment_updates_rather_than_duplicates(self, graph):
        # The group's OWNS edge is what scopes the search to this subject, so it
        # has to exist before the second call can find the first node.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
        first = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(first, "abi", "sec", "unknown", "2025-01-01", None, owner_label="VotingGroup",
                         bloc_percent=52.3)
        # Filed by a different member, one party gone, one added.
        later = ABI_ROSTER[1:] + (("Fonds Baillet Latour CV", None),)
        second = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*later), "sec")
        assert second == first, "a changed filer and roster forked the group"
        assert len(graph.run_command(
            "MATCH (g:VotingGroup) RETURN g.id AS id")) == 1

    def test_what_it_is_ends_in_one_full_stop_and_follows_the_newer_statement(self, graph):
        """ "… concerning Example Systems, Inc.." stood under every pact about an Inc. (findings item 451)."""
        from app.scraper.sec_writer import _upsert_owns_sec, _upsert_voting_group
        from app.voting_groups import JOINT_FILING, VOTING_PACT

        def written(name, **kind):
            gid = _upsert_voting_group("abi", name, _roster(*ABI_ROSTER), "sec", **kind)
            _upsert_owns_sec(gid, "abi", "sec", "unknown", "2025-01-01", None, owner_label="VotingGroup")
            return graph.run_command("MATCH (g:VotingGroup) RETURN g.description AS d")

        pact = "Parties acting together under a shareholders' or voting agreement reported to the SEC on Schedule 13D concerning "
        assert written("Example Systems, Inc.", kind=VOTING_PACT) == [{"d": pact + "Example Systems, Inc."}]
        assert written("Example SE", kind=VOTING_PACT) == [{"d": pact + "Example SE."}]
        # no pact any more: the newer statement reports one filer's holding
        assert written("Example Systems, Inc.", kind=JOINT_FILING, filer="Example LP")[0]["d"].startswith(
            "Example LP and its affiliates, reporting one holding of Example Systems, Inc. together on Schedule 13D")

    def test_the_roster_is_replaced_by_the_newer_one(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(gid, "abi", "sec", "unknown", "2025-01-01", None, owner_label="VotingGroup",
                         bloc_percent=52.3)
        _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER[:4]), "sec")
        rows = graph.run_command("MATCH (g:VotingGroup) "
                                 "RETURN g.member_keys AS member_keys")
        assert len(rows[0]["member_keys"]) == 4

    def test_two_groups_of_the_same_size_do_not_share_a_matching_key(self, graph):
        # Both are called "Voting group · 5 parties" — that is the point of the
        # name. But `name_normalized` is what `resolve_entity_id` matches on, so
        # if the label were normalised straight into it, one company's bloc could
        # resolve onto another's.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
        graph.run_command("CREATE (e:Entity {id:'other', name:'Other Co', type:'company'})")
        a = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(a, "abi", "sec", "unknown", "2025-01-01", None, owner_label="VotingGroup", bloc_percent=52.3)
        b = _upsert_voting_group("other", "Other Co", _roster(*ABI_ROSTER), "sec")

        rows = graph.run_command(
            "MATCH (g:VotingGroup) "
            "RETURN g.name AS name, g.name_normalized AS norm, g.search_text AS st")
        assert len({r["name"] for r in rows}) == 1, "the display names should match"
        assert len({r["norm"] for r in rows}) == 2, "the matching keys must not"
        # And each is findable by the company whose shares it votes.
        assert any("anheuser" in (r["st"] or "").lower() for r in rows)
        assert any("other co" in (r["st"] or "").lower() for r in rows)
        assert a != b

    def test_a_second_bloc_over_one_company_is_its_own_node(self, graph):
        # AB InBev genuinely has two: the families' pact and the Altria voting
        # agreement, overlapping only on the Stichting.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
        first = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(first, "abi", "sec", "unknown", "2025-01-01", None, owner_label="VotingGroup",
                         bloc_percent=52.3)
        altria = _roster(("Altria Group, Inc.", "764180"), ("Bevco Lux S.a.r.l.", None),
                         ("Stichting Anheuser-Busch InBev", None))
        second = _upsert_voting_group("abi", "Anheuser-Busch InBev", altria,
                                      "sec")
        assert second != first
        names = sorted(r["name"] for r in graph.run_command(
            "MATCH (g:VotingGroup) RETURN g.name AS name"))
        assert names == ["Voting group · 3 parties", "Voting group · 5 parties"]

    def test_the_same_roster_over_another_company_is_another_group(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
        graph.run_command("CREATE (e:Entity {id:'other', name:'Other Co', type:'company'})")
        a = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(a, "abi", "sec", "unknown", "2025-01-01", None, owner_label="VotingGroup", bloc_percent=52.3)
        b = _upsert_voting_group("other", "Other Co", _roster(*ABI_ROSTER), "sec")
        assert a != b


class TestMembershipLeavesMembersAlone:
    def test_an_existing_member_keeps_its_own_edges_and_type(self, graph):
        # The Stichting arrived from Wikidata as a nonprofit with its own OWNS
        # edge. Joining a group must add a link and change nothing else.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_group_membership("stichting", gid, "Entity", "sec")

        node = graph.run_command("MATCH (e:Entity {id:'stichting'}) "
                                 "RETURN e.type AS type, e.wikidata_id AS wikidata_id")[0]
        assert node["type"] == "nonprofit"
        assert node["wikidata_id"] == "Q123745618"
        owns = graph.run_command(
            "MATCH (a {id:'stichting'})-[r:OWNS]->(b {id:'abi'}) RETURN r.source_id AS s")
        assert [r["s"] for r in owns] == ["wd"], "the Wikidata edge was disturbed"

    def test_membership_is_not_ownership(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_group_membership("stichting", gid, "Entity", "sec")
        rows = graph.run_command(
            "MATCH (a {id:'stichting'})-[r:MEMBER_OF]->(g {id:$g}) RETURN r",
            {"g": gid})
        assert len(rows) == 1
        assert graph.run_command(
            "MATCH (a {id:'stichting'})-[r:OWNS]->(g {id:$g}) RETURN r", {"g": gid}) == []

    def test_joining_twice_makes_one_edge(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        for _ in range(2):
            _upsert_group_membership("stichting", gid, "Entity", "sec")
        rows = graph.run_command(
            "MATCH (a {id:'stichting'})-[r:MEMBER_OF]->(g {id:$g}) RETURN r", {"g": gid})
        assert len(rows) == 1


class TestTheProfileShowsTheParties:
    """Members join by MEMBER_OF, so nothing in the owners query can see them.
    Without this the group's panel listed nobody — the section was there and
    empty, which is how it shipped the first time."""

    def test_the_parties_come_back_on_the_profile(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        from app.scraper.graph_writer import _upsert_person_by_name
        from app.routers.search import get_full_profile
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_group_membership("stichting", gid, "Entity", "sec")
        pid = _upsert_person_by_name("Jorge Paulo Lemann", source_id="sec")
        _upsert_group_membership(pid, gid, "Person", "sec")

        parties = get_full_profile(gid)["group_members"]
        assert len(parties) == 2
        by_kind = {p["kind"]: (p["party"].get("name") or p["party"].get("full_name"))
                   for p in parties}
        assert by_kind["entity"] == "Stichting Anheuser-Busch InBev"
        assert by_kind["person"] == "Jorge Paulo Lemann"

    def test_a_person_member_sees_the_group_too(self, graph):
        # A bloc's members are as often people as companies — AB InBev's
        # includes Lemann, Sicupira and Telles — and the person profile is a
        # separate endpoint that knew nothing about groups.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        from app.scraper.graph_writer import _upsert_person_by_name
        from app.routers.search import get_person_profile
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        pid = _upsert_person_by_name("Jorge Paulo Lemann", source_id="sec")
        _upsert_group_membership(pid, gid, "Person", "sec")

        prof = get_person_profile(pid)
        assert [g["group"]["id"] for g in prof["voting_groups"]] == [gid]

    def test_a_members_profile_carries_what_its_group_holds(self, graph):
        """2026-10-26: Berkshire's profile listed its DaVita group but not the
        group's edge, so the graph drew the group as a dead end. The group's
        current holding comes with it — voting power, no stake — and an ended
        one does not."""
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership, _upsert_owns_sec
        from app.routers.search import get_full_profile
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(gid, "abi", "sec", "unknown", "2025-02-07", None, owner_label="VotingGroup",
                         bloc_percent=52.3)
        _upsert_group_membership("stichting", gid, "Entity", "sec")
        graph.run_command("CREATE (:Entity {id:'old', name:'Old Co', type:'company'})")
        graph.run_command("MATCH (g:VotingGroup {id:$g}), (b:Entity {id:'old'}) "
                          "CREATE (g)-[:OWNS {source_id:'sec', bloc_percent:30.0, until:'2020-01-01'}]->(b)", {"g": gid})
        [g] = get_full_profile("stichting")["voting_groups"]
        assert g["group"]["id"] == gid
        assert [(h["entity"]["id"], h["relationship"]["bloc_percent"], h["relationship"].get("stake_percent"))
                for h in g["holds"]] == [("abi", 52.3, None)]
        # with both readings: one class of shares, so the bloc's part of it is its vote (findings item 378) …
        assert g["holds"][0]["relationship"]["views"]["voting"] == {"pct": 52.3, "basis": "bloc", "type": "majority"}
        # … and at a company with several nobody has stated it
        graph.run_command("MATCH (e:Entity {id:'abi'}) SET e.share_classes = 2")
        [again] = get_full_profile("stichting")["voting_groups"]
        assert again["holds"][0]["relationship"]["views"]["voting"]["pct"] is None

    def test_a_person_in_no_group_gets_an_empty_list(self, graph):
        from app.scraper.graph_writer import _upsert_person_by_name
        from app.routers.search import get_person_profile
        pid = _upsert_person_by_name("Nobody Special", source_id="sec")
        assert get_person_profile(pid)["voting_groups"] == []

    def test_an_ordinary_company_has_no_parties(self, graph):
        # The query costs a round trip, so it only runs for a group — and a
        # company is not one even if something points a membership edge at it.
        from app.routers.search import get_full_profile
        graph.run_command(
            "MATCH (m {id:'stichting'}), (c {id:'abi'}) "
            "CREATE (m)-[:MEMBER_OF {source_id:'sec'}]->(c)")
        assert get_full_profile("abi")["group_members"] == []

    def test_only_membership_edges_count(self, graph):
        # RELATED_TO also carries 'affiliate', which _upsert_affiliate writes for
        # 13F fund groups. An affiliate is not a party to the agreement.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        from app.routers.search import get_full_profile
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        _upsert_group_membership("stichting", gid, "Entity", "sec")
        graph.run_command("CREATE (e:Entity {id:'aff', name:'Some Affiliate'})")
        graph.run_command(
            "MATCH (a {id:'aff'}), (g {id:$g}) "
            "CREATE (a)-[:RELATED_TO {relation:'affiliate'}]->(g)", {"g": gid})

        parties = get_full_profile(gid)["group_members"]
        assert [p["party"]["name"] for p in parties] == ["Stichting Anheuser-Busch InBev"]


def test_the_counts_behind_a_stake_are_stored(graph):
    """The arithmetic should be visible on the edge, not only its result — a
    percentage cannot be rechecked, or recomputed against a newer denominator,
    from the quotient alone."""
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.database import db as _db

    graph.run_command("CREATE (e:Entity {id:'altria', name:'Altria', type:'company'})")
    _upsert_owns_sec("altria", "abi", "sec", "minority", "2025-02-07", 8.0534,
                     shares=159121937, shares_outstanding=1975847422)
    with _db.get_session() as s:
        r = list(s.run("""MATCH (a {id:'altria'})-[r:OWNS]->(b {id:'abi'})
                          RETURN r.shares AS sh, r.shares_outstanding AS tot,
                                 r.stake_percent AS pct"""))[0]
    assert r["sh"] == 159121937 and r["tot"] == 1975847422
    assert round(r["sh"] / r["tot"] * 100, 4) == r["pct"], "the stored stake no longer follows from the counts"


def test_a_count_survives_a_rescrape_that_omits_it(graph):
    # The same statement, read again without its count, leaves it there. A later
    # one that states none has none: the count of a former day is not its own
    # (findings item 481).
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.database import db as _db
    graph.run_command("CREATE (e:Entity {id:'altria', name:'Altria', type:'company'})")
    folder = "https://www.sec.gov/Archives/edgar/data/1668717"
    first = dict(stake_percent=8.0, source_url=f"{folder}/000119312525000111/0001193125-25-000111-index.htm")
    later = dict(stake_percent=8.1, source_url=f"{folder}/000119312525000222/0001193125-25-000222-index.htm")

    def edge():
        with _db.get_session() as s:
            [r] = s.run("MATCH (:Entity {id:'altria'})-[r:OWNS]->(:Entity {id:'abi'}) "
                        "RETURN r.shares AS sh, r.voting_shares AS vs, r.stake_percent AS pct")
            return r["sh"], r["vs"], r["pct"]
    _upsert_owns_sec("altria", "abi", "sec", "minority", "2025-01-01", shares=159121937,
                     shares_outstanding=1975847422, voting_shares=1020598157, **first)
    _upsert_owns_sec("altria", "abi", "sec", "minority", "2025-01-01", **first)
    assert edge() == (159121937, 1020598157, 8.0), "the count was wiped by a reading that missed it"
    _upsert_owns_sec("altria", "abi", "sec", "minority", "2025-06-01", **later)
    assert edge() == (None, None, 8.1), "the newer percentage stands with the older count"


def test_the_group_edge_carries_the_blocs_count(graph):
    """The one place a bloc's number is not repeated by nine parties: on the
    group's own edge it is the group's, once."""
    from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
    from app.database import db as _db
    gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
    _upsert_owns_sec(gid, "abi", "sec", "unknown", "2025-02-07", None, owner_label="VotingGroup",
                     bloc_percent=52.3, voting_shares=1033081237)
    with _db.get_session() as s:
        r = list(s.run("""MATCH (g:VotingGroup)-[r:OWNS]->(b {id:'abi'})
                          RETURN r.voting_shares AS vs, r.shares AS sh,
                                 r.bloc_percent AS vp"""))[0]
    assert r["vs"] == 1033081237
    assert r["vp"] == 52.3
    # how many of them are its parties' own is for the statement to say
    assert r["sh"] is None


def test_the_bloc_does_not_enter_the_disclosed_total(graph):
    # The reason the group's OWNS edge carries a null stake: its members hold the
    # shares individually, and adding a bloc percentage to theirs would put the
    # company over 100% of itself — the bug this whole line of work started from.
    # The readings count its parties in it (`test_group_line_it.py`); the sum of
    # the filings, which older clients read, knows nothing of them.
    from app.scraper.sec_writer import _upsert_voting_group, _upsert_owns_sec
    from app.routers.search import get_full_profile

    gid = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*ABI_ROSTER), "sec")
    _upsert_owns_sec(gid, "abi", "sec", "unknown", "2025-02-07", None, owner_label="VotingGroup",
                     bloc_percent=52.3)
    graph.run_command("CREATE (e:Entity {id:'altria', name:'Altria', type:'company'})")
    graph.run_command(
        "MATCH (a {id:'altria'}), (b {id:'abi'}) CREATE (a)-[:OWNS "
        "{source_id:'sec', stake_percent:8.1, bloc_percent:51.9}]->(b)")

    prof = get_full_profile("abi")
    assert prof["ownership"]["disclosed_pct"] == 8.1
    assert prof["ownership"]["exceeds_100"] is False
    group_row = next(o for o in prof["owners"] if o["owner"]["id"] == gid)
    # ArcadeDB does not store a null property, so the key is absent rather than
    # present-and-None. `_ownership_summary` reads it with .get(), which is why
    # the bloc contributes nothing either way — but assert the absence plainly
    # rather than letting a future non-null value slip through.
    assert group_row["relationship"].get("stake_percent") is None
    assert group_row["relationship"]["bloc_percent"] == 52.3


class TestTheWholeScrapeWritesTheGroup:
    """Everything above tests the writers directly. This drives the actual
    ownership-filings loop, which is where the decisions live: whether the bloc
    becomes a group at all, whether the filer still gets an edge of its own, and
    whether the group's edge carries a stake it must not."""

    FILING = {
        "investor_name": "BRC S.a R.L.", "investor_cik": "0001301486",
        "form_type": "SCHEDULE 13D/A", "file_date": "2026-05-15",
        "stake_percent": None, "bloc_percent": 52.3,
        "ownership_type": "unknown", "is_individual": False,
        "share_class": "Ordinary Shares", "source_url": "https://sec.gov/x-index.htm",
        "voting_shares": 1033081237,
        "group_members": [
            {"name": "Stichting Anheuser-Busch InBev", "cik": None, "source": "xml",
             "type_code": "CO"},
            {"name": "Eugenie Patri Sebastien S.A.", "cik": None, "source": "xml",
             "type_code": "CO"},
            {"name": "Jorge Paulo Lemann", "cik": None, "source": "xml",
             "type_code": "IN"},
        ],
        # the statement names the Voting Agreement (findings item 103)
        "voting_pact": True,
    }

    def _scrape(self, graph, filing):
        from unittest.mock import patch
        from app.scraper import runner, runner_sec, sec_edgar, sec_filer, sources
        payload = {"name": "Anheuser-Busch InBev", "cik": "0001668717",
                   "ownership_filings": [filing], "executives": [], "holdings": [],
                   "former_names": [], "lei": None}
        with patch.object(sec_edgar, "scrape_company", return_value=payload), \
             patch.object(sec_filer, "fetch_filer_country", return_value=None), \
             patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
             patch.object(sources, "get_source_enabled", return_value=True), \
             patch.object(runner.settings, "SCRAPER_ENABLED", True), \
             patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
             _no_registrant_unless_patched():
            return runner_sec.run_scrape_sec_edgar("Anheuser-Busch InBev")

    def test_the_groups_holding_is_what_its_parties_hold_together(self, graph):
        """Findings item 376: the filer's row says 0 (Gabelli) or its own part (First Citizens);
        the group's holding carries the parties' total and its count — and stays open."""
        self._scrape(graph, dict(self.FILING, stake_percent=0.0, bloc_percent=None, voting_shares=None,
                                 group_percent=20.98, group_shares=7332244, voting_pact=False))
        [e] = graph.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity {id:'abi'}) RETURN r.bloc_percent AS bloc, "
                                "r.voting_shares AS n, r.stake_percent AS stake, r.until AS until, r.ownership_type AS kind")
        assert (e["bloc"], e["n"], e["stake"], e["until"], e["kind"]) == (20.98, 7332244, None, None, "controlling")
        # the filer is a party of it, and has no 0 % holding of its own
        assert graph.run_command("MATCH (:Entity {name:'BRC S.a R.L.'})-[r:OWNS]->() RETURN count(r) AS n")[0]["n"] == 0

    def test_a_figure_divided_again_says_so_until_a_statement_replaces_it(self, graph):
        """Findings item 391: the group's holding carries what its statement says beside the figure
        by a newer total, as a holder's does — and no series of stakes, for it states none."""
        def seen():
            [e] = graph.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity {id:'abi'}) RETURN r.bloc_percent AS bloc, "
                                    "r.filed_stake_percent AS filed, r.shares_outstanding AS total, r.denominator_date AS day, "
                                    "r.stake_percent AS stake")
            return e["bloc"], e["filed"], e["total"], e["day"], e["stake"]
        together = dict(self.FILING, stake_percent=0.0, bloc_percent=None, voting_shares=None, voting_pact=False,
                        event_date="2026-05-13")
        self._scrape(graph, dict(together, group_percent=27.58, group_shares=395600215, group_filed_percent=35.9,
                                 group_total=1434178000, group_total_date="2026-11-04"))
        assert seen() == (27.58, 35.9, 1434178000, "2026-11-04", None)
        assert graph.run_command("MATCH (h:StakeHistory) RETURN count(h) AS n")[0]["n"] == 0
        self._scrape(graph, dict(together, file_date="2026-12-01", event_date="2026-11-28", group_percent=28.1,
                                 group_shares=403000000, group_total=1434163701,
                                 source_url="https://www.sec.gov/Archives/edgar/data/1668717/000119312526999999/0001193125-26-999999-index.htm"))
        assert seen() == (28.1, None, 1434163701, None, None)
        assert graph.run_command("MATCH (h:StakeHistory) RETURN count(h) AS n")[0]["n"] == 0

    def test_a_header_member_is_what_its_cover_page_says(self, graph):
        """Findings item 185. A co-filer from the submission header has a name
        and no CIK; with the type its own cover page states, a foundation of
        three capitalised words is a company — and without one the shape of
        the name still decides, as it did for both before."""
        filing = dict(self.FILING, group_members=[
            {"name": "SANDS FAMILY FOUNDATION", "cik": None, "source": "sgml", "type_code": "CO"},
            {"name": "ABIGAIL BENNETT", "cik": None, "source": "sgml", "type_code": "IN"},
            {"name": "YAKUTUGOL JSHC", "cik": None, "source": "sgml", "type_code": None},
        ])
        self._scrape(graph, filing)
        members = graph.run_command(
            "MATCH (m)-[:MEMBER_OF]->(g:VotingGroup) "
            "RETURN COALESCE(m.name, m.full_name) AS n, labels(m)[0] AS label")
        assert {m["n"]: m["label"] for m in members} == {
            "BRC S.a R.L.": "Entity", "SANDS FAMILY FOUNDATION": "Entity",
            "ABIGAIL BENNETT": "Person", "YAKUTUGOL JSHC": "Person"}

    def _scrape_with_registrants(self, graph, filing, registrants):
        """The scrape with EDGAR's exact-name lookup answering from
        ``registrants`` (name -> CIK); returns the names it was asked."""
        from unittest.mock import patch
        from app.scraper import sec_lookup
        asked = []

        def lookup(name):
            asked.append(name)
            cik = registrants.get(name)
            return {"cik": cik, "name": name} if cik else None

        with patch.object(sec_lookup, "_exact_name_registrant", side_effect=lookup):
            self._scrape(graph, filing)
        return asked

    SGML_ICAHN = [
        {"name": "Icahn Partners LP", "cik": None, "source": "sgml", "type_code": "PN"},
        {"name": "Fonds Baillet Latour CV", "cik": None, "source": "sgml", "type_code": "CO"},
        {"name": "Carl C. Icahn", "cik": None, "source": "sgml", "type_code": "IN"},
        {"name": "IPH GP LLC", "cik": "0001412091", "source": "xml", "type_code": "OO"},
    ]

    def test_a_header_member_edgar_knows_is_written_by_its_cik(self, graph):
        """Findings item 280. An SGML header names a group member without a
        CIK; a company EDGAR knows under exactly that name is written on its
        registrant's node, not on a node with no id."""
        filing = dict(self.FILING, group_members=self.SGML_ICAHN)
        asked = self._scrape_with_registrants(graph, filing, {"Icahn Partners LP": "0001313666"})
        rows = graph.run_command(
            "MATCH (m:Entity)-[:MEMBER_OF]->(g:VotingGroup) WHERE m.name = 'Icahn Partners LP' "
            "RETURN m.id AS id, m.sec_cik AS cik")
        assert rows == [{"id": "sec:0001313666", "cik": "0001313666"}]
        # the roster carries the CIK too, so a later XML filing finds the member by it
        keys = graph.run_command("MATCH (g:VotingGroup) RETURN g.member_keys AS k")[0]["k"]
        assert any(k.startswith("0001313666|") for k in keys)
        # only the companies without a CIK are asked: no person, no member the XML gave a CIK
        assert sorted(asked) == ["Fonds Baillet Latour CV", "Icahn Partners LP"]

    def test_a_header_member_edgar_does_not_know_keeps_its_name_node(self, graph):
        filing = dict(self.FILING, group_members=self.SGML_ICAHN)
        self._scrape_with_registrants(graph, filing, {})
        rows = graph.run_command(
            "MATCH (m:Entity)-[:MEMBER_OF]->(g:VotingGroup) WHERE m.name = 'Fonds Baillet Latour CV' "
            "RETURN m.id AS id, m.sec_cik AS cik")
        assert len(rows) == 1 and rows[0]["cik"] is None
        people = graph.run_command(
            "MATCH (p:Person)-[:MEMBER_OF]->(g:VotingGroup) RETURN p.full_name AS n, p.sec_cik AS cik")
        assert people == [{"n": "Carl C. Icahn", "cik": None}]

    def test_a_name_node_the_graph_holds_learns_the_cik(self, graph):
        """A member an earlier statement wrote by name alone is the node the
        CIK lands on — one node, not a twin beside it."""
        graph.run_command("CREATE (e:Entity {id:'5e61a273-55d1-4041-9560-1357cc4fa44c', "
                          "name:'Icahn Partners LP', type:'company', name_normalized:'icahn partners'})")
        filing = dict(self.FILING, group_members=self.SGML_ICAHN[:1])
        self._scrape_with_registrants(graph, filing, {"Icahn Partners LP": "0001313666"})
        rows = graph.run_command(
            "MATCH (m:Entity) WHERE m.name = 'Icahn Partners LP' RETURN m.sec_cik AS cik")
        assert rows == [{"cik": "0001313666"}]

    # ── an older statement of the same group, filed under another CIK (item 304) ──

    #: W. R. Berkley's family: July's 13D/A is indexed under the son and names
    #: the father's estate, March's under the father himself
    JULY = {"investor_name": "William R. Berkley Jr.", "investor_cik": "0001236253", "is_individual": True,
            "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A", "file_date": "2026-07-21",
            "stake_percent": None, "bloc_percent": 21.0, "ownership_type": "unknown",
            "source_url": "https://sec.gov/july-index.htm",
            "group_members": [
                {"name": "Estate of William R. Berkley", "cik": None, "source": "xml", "type_code": "OO"},
                {"name": "Marjorie J. Berkley", "cik": None, "source": "xml", "type_code": "IN"},
                {"name": "WR Berkley & Others LLC", "cik": None, "source": "xml", "type_code": "OO"}]}
    MARCH = {**JULY, "investor_name": "William R. Berkley", "investor_cik": "0000918186", "file_date": "2026-03-05",
             "bloc_percent": 22.5, "source_url": "https://sec.gov/march-index.htm",
             "group_members": [
                 {"name": "William R. Berkley Jr.", "cik": "0001236253", "source": "xml", "type_code": "IN"},
                 {"name": "Marjorie J. Berkley", "cik": None, "source": "xml", "type_code": "IN"},
                 {"name": "WR Berkley & Others LLC", "cik": None, "source": "xml", "type_code": "OO"}]}

    def _group(self, graph):
        [g] = graph.run_command(
            "MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) RETURN g.id AS id, g.name AS name, "
            "r.source_date AS day, r.bloc_percent AS bloc, r.source_url AS url")
        # the parties in force: a line a newer statement ended stays, with its `until` (item 339)
        members = sorted(r["n"] for r in graph.run_command(
            "MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup {id:$g}) WHERE r.until IS NULL "
            "RETURN coalesce(m.name, m.full_name) AS n", {"g": g["id"]}))
        return g, members

    def _lines(self, graph):
        """party -> (since, source_date, until, since_basis) over every group"""
        return {r["n"]: (r["since"], r["last"], r["until"], r["basis"]) for r in graph.run_command(
            "MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup) RETURN coalesce(m.name, m.full_name) AS n, r.since AS since, "
            "r.source_date AS last, r.until AS until, r.since_basis AS basis")}

    def test_an_older_statement_does_not_replace_the_groups_newer_one(self, graph):
        self._scrape(graph, self.JULY)
        newest, roster = self._group(graph)
        self._scrape(graph, self.MARCH)
        g, members = self._group(graph)
        assert (g["day"], g["bloc"], g["url"], g["name"]) == ("2026-07-21", 21.0, "https://sec.gov/july-index.htm",
                                                             newest["name"])
        assert members == roster and "Estate of William R. Berkley" in members
        # … and the party only the older statement names was a member until the newer one (item 339)
        assert self._lines(graph)["William R. Berkley"] == ("2026-03-05", "2026-03-05", "2026-07-21", "oldest_statement")

    def test_read_oldest_first_the_newer_statement_takes_the_group_over(self, graph):
        self._scrape(graph, self.MARCH)
        self._scrape(graph, self.JULY)
        g, members = self._group(graph)
        assert (g["day"], g["bloc"]) == ("2026-07-21", 21.0)
        assert "Estate of William R. Berkley" in members and "William R. Berkley" not in members

    @pytest.mark.parametrize("held, title, member", [
        ("Class A Common Stock", "Class B Common Stock", False),       # the family's other schedule (items 357, 358)
        ("Class A Common Stock", "Class A Common Stock", True),
        ("Class A Common Stock", "Common Stock", True),                # names no letter: contradicts nothing
        ("Class A Common Stock", None, True), (None, "Class B Common Stock", True)])
    @pytest.mark.parametrize("order", [("held", "other"), ("other", "held")])
    def test_a_statement_about_another_class_is_another_groups(self, graph, held, title, member, order):
        both = {"held": {**self.JULY, "share_class": held}, "other": {**self.MARCH, "share_class": title}}
        for which in order:
            self._scrape(graph, both[which])
        groups = {r["day"]: (r["bloc"], r["n"]) for r in graph.run_command(
            "MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) OPTIONAL MATCH (m)-[q:MEMBER_OF]->(g) WHERE q.until IS NULL "
            "RETURN r.source_date AS day, r.bloc_percent AS bloc, count(m) AS n")}
        july, march = len(self.JULY["group_members"]) + 1, len(self.MARCH["group_members"]) + 1
        assert groups == ({"2026-07-21": (21.0, july)} if member else {"2026-07-21": (21.0, july), "2026-03-05": (22.5, march)})

    def test_the_class_of_a_group_is_that_of_its_newest_statement(self, graph):
        """A group with an ended holding beside the open one."""
        from app.scraper.group_members import _member_key
        from app.scraper.sec_writer import newer_group_of
        self._scrape(graph, {**self.JULY, "share_class": "Class A Common Stock"})
        [g] = graph.run_command("MATCH (g:VotingGroup)-[:OWNS]->(e:Entity) RETURN g.id AS id, e.id AS eid")
        graph.run_command("MATCH (g:VotingGroup {id: $g}), (e:Entity {id: $e}) CREATE (g)-[:OWNS {source_id: 'old', "
                          "source_date: '2024-05-01', share_class: 'Class B Common Stock'}]->(e)", {"g": g["id"], "e": g["eid"]})
        roster = [_member_key(self.JULY["investor_name"], self.JULY["investor_cik"]),
                  *(_member_key(m["name"], m.get("cik")) for m in self.JULY["group_members"])]
        assert newer_group_of(g["eid"], roster, "2026-01-01", "Class A Common Stock") == (g["id"], "2026-07-21")
        assert newer_group_of(g["eid"], roster, "2026-01-01") == (g["id"], "2026-07-21")
        assert newer_group_of(g["eid"], roster, "2026-01-01", "Class B Common Stock") is None

    def test_a_statement_of_the_same_day_is_written(self, graph):
        # an amendment filed the day of the original is the newer word
        self._scrape(graph, self.JULY)
        self._scrape(graph, {**self.MARCH, "file_date": "2026-07-21"})
        g, members = self._group(graph)
        assert g["bloc"] == 22.5 and "William R. Berkley" in members
        # … and whom it does not name has left on that day, though no later day says so (item 339)
        assert "Estate of William R. Berkley" not in members
        assert self._lines(graph)["Estate of William R. Berkley"][2] == "2026-07-21"

    def test_an_older_statement_of_another_group_is_its_own(self, graph):
        self._scrape(graph, self.JULY)
        self._scrape(graph, dict(self.FILING, file_date="2026-01-10"))
        groups = graph.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e) RETURN r.source_date AS day ORDER BY day")
        assert [g["day"] for g in groups] == ["2026-01-10", "2026-07-21"]

    def test_only_the_groups_own_statement_counts_not_another_groups_newer_one(self, graph):
        self._scrape(graph, self.MARCH)
        self._scrape(graph, dict(self.FILING, file_date="2026-08-01"))        # another group, newer than both
        self._scrape(graph, self.JULY)
        days = sorted(r["day"] for r in graph.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e) RETURN r.source_date AS day"))
        assert days == ["2026-07-21", "2026-08-01"]

    # ── one schedule under two lead filers (item 335) ──

    #: Bio-Rad's family block: Amendment No. 6 is Alice N. Schwartz's with her
    #: trust; she died, and Amendment No. 9 is Norman D. Schwartz's, naming
    #: No. 6 by its filing day — one party shared of two, no roster match
    ALICE = {"investor_name": "Alice N. Schwartz", "investor_cik": "0001248076", "is_individual": True,
             "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A", "file_date": "2025-07-18",
             "stake_percent": None, "bloc_percent": 11.0, "ownership_type": "unknown",
             "source_url": "https://sec.gov/alice-index.htm", "continues": ["1982-02-16", "2017-06-29"],
             "group_members": [
                 {"name": "Alice N. Schwartz Revocable Trust", "cik": None, "source": "xml", "type_code": "OO"}]}
    NORMAN = {**ALICE, "investor_name": "Norman D. Schwartz", "investor_cik": "0000940805", "file_date": "2026-12-16",
              "bloc_percent": 10.5, "source_url": "https://sec.gov/norman-index.htm",
              "continues": ["1982-02-16", "2017-06-29", "2025-07-18", "2025-10-30"]}

    def _groups(self, graph):
        return graph.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) RETURN g.id AS id, r.source_date AS day, "
                                 "r.bloc_percent AS bloc, g.continued_days AS chain ORDER BY day")

    def test_an_amendment_naming_the_groups_statement_is_its_next_one(self, graph):
        self._scrape(graph, self.ALICE)
        [before] = self._groups(graph)
        self._scrape(graph, self.NORMAN)
        g, members = self._group(graph)
        assert (g["id"], g["day"], g["bloc"], g["url"]) == (before["id"], "2026-12-16", 10.5,
                                                             "https://sec.gov/norman-index.htm")
        # the roster and the lead are the amendment's: who it no longer names has left
        assert members == ["Alice N. Schwartz Revocable Trust", "Norman D. Schwartz"]
        assert g["name"] == "Joint filing · Norman D. Schwartz and 1 affiliate"

    def test_a_voting_pact_is_continued_the_same_way(self, graph):
        # the rule asks for no kind: a pact's schedule changes its lead like a joint filing's
        self._scrape(graph, {**self.ALICE, "voting_pact": True})
        self._scrape(graph, {**self.NORMAN, "voting_pact": True})
        [g] = graph.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) "
                                "RETURN g.kind AS kind, g.name AS name, r.source_date AS day")
        assert g == {"kind": "voting_pact", "name": "Voting group · 2 parties", "day": "2026-12-16"}

    def test_the_older_statement_read_afterwards_does_not_replace_it(self, graph):
        self._scrape(graph, self.NORMAN)
        self._scrape(graph, self.ALICE)
        [g] = self._groups(graph)
        assert (g["day"], g["bloc"]) == ("2026-12-16", 10.5)
        assert g["chain"] == ["1982-02-16", "2017-06-29", "2025-07-18", "2025-10-30"]
        # … and its lead is the member she was until the newer one (item 339)
        assert self._lines(graph)["Alice N. Schwartz"][2] == "2026-12-16"

    def test_the_days_alone_do_not_join_two_schedules(self, graph):
        # Symbotic: Richard B. Cohen's amendment lists the days of Janet L. Cohen's — a family
        # filing on the same days, each its own schedule; they share no party
        self._scrape(graph, self.ALICE)
        other = {**self.NORMAN, "group_members": [
            {"name": "Norman D. Schwartz Family Trust", "cik": None, "source": "xml", "type_code": "OO"}]}
        self._scrape(graph, other)
        assert [g["day"] for g in self._groups(graph)] == ["2025-07-18", "2026-12-16"]

    def test_a_shared_party_alone_does_not_join_them(self, graph):
        # Mechel: MetHol reports in Irina Zyuzina's 13D and in Ksenia Zyuzina's amendment of another schedule
        self._scrape(graph, self.ALICE)
        self._scrape(graph, {**self.NORMAN, "continues": ["1982-02-16", "2017-06-29"]})
        assert [g["day"] for g in self._groups(graph)] == ["2025-07-18", "2026-12-16"]
        # … in either order
        self._scrape(graph, self.ALICE)
        assert [g["day"] for g in self._groups(graph)] == ["2025-07-18", "2026-12-16"]

    #: Mid Penn Bancorp (item 383): Amendment No. 5 is Susan D. Hudson's, No. 8 Philip A. Norcross's, a party of hers. Both
    #: name the day of the original schedule, and neither the other's
    HUDSON = {**ALICE, "investor_name": "Susan D. Hudson", "investor_cik": "0002044313", "file_date": "2026-03-20",
              "bloc_percent": 9.69, "source_url": "https://sec.gov/hudson-index.htm",
              "continues": ["2024-11-08", "2025-08-05"], "amendment_no": 5, "group_members": [
                  {"name": "General American Capital, LLC", "cik": None, "source": "xml", "type_code": "OO"},
                  {"name": "Philip A. Norcross", "cik": None, "source": "xml", "type_code": "IN"}]}
    NORCROSS = {**ALICE, "investor_name": "Philip A. Norcross", "investor_cik": "0001548007", "file_date": "2026-11-16",
                "bloc_percent": 10.1, "source_url": "https://sec.gov/norcross-index.htm",
                "continues": ["2024-11-08", "2026-10-31"], "amendment_no": 8, "group_members": [
                    {"name": "GAH Capital, LLC", "cik": None, "source": "xml", "type_code": "OO"}]}

    @pytest.mark.parametrize("order", [("HUDSON", "NORCROSS"), ("NORCROSS", "HUDSON")], ids="->".join)
    def test_the_next_number_of_a_party_of_the_last_one_is_the_same_schedule(self, graph, order):
        for name in order:
            self._scrape(graph, getattr(self, name))
        g, members = self._group(graph)
        assert (g["day"], g["bloc"], g["url"]) == ("2026-11-16", 10.1, "https://sec.gov/norcross-index.htm")
        assert (g["name"], members) == ("Joint filing · Philip A. Norcross and 1 affiliate", ["GAH Capital, LLC", "Philip A. Norcross"])
        assert self._lines(graph) == {
            "Susan D. Hudson": ("2026-03-20", "2026-03-20", "2026-11-16", "oldest_statement"),
            "General American Capital, LLC": ("2026-03-20", "2026-03-20", "2026-11-16", "oldest_statement"),
            "Philip A. Norcross": ("2026-03-20", "2026-11-16", None, "oldest_statement"),
            "GAH Capital, LLC": ("2026-11-16", "2026-11-16", None, "newly_listed")}
        assert graph.run_command("MATCH (g:VotingGroup) RETURN g.amendment_no AS no") == [{"no": 8}]
        assert graph.run_command("MATCH (p:Person) RETURN count(p) AS n") == [{"n": 2}]        # he is one person in both

    def test_a_party_the_schedule_knows_under_another_spelling_is_met(self, graph):
        # the rosters share one party: the schedule alone tells among whose members to look
        def also(filing, name):
            return {**filing, "group_members": [*filing["group_members"], {"name": name, "cik": None, "source": "xml", "type_code": "OO"}]}
        self._scrape(graph, also(self.HUDSON, "The Doe and Roe Descendants Trust"))
        self._scrape(graph, also(self.NORCROSS, "The Doe & Roe Descendants Trust"))
        [trust] = [line for name, line in self._lines(graph).items() if "Roe" in name]
        assert trust == ("2026-03-20", "2026-11-16", None, "oldest_statement")

    @pytest.mark.parametrize("changed", [
        {"investor_name": "GAH Capital, LLC", "investor_cik": None, "is_individual": False, "group_members": [
            {"name": "Philip A. Norcross", "cik": "0001548007", "source": "xml", "type_code": "IN"}]},     # filed by nobody of hers
        {"amendment_no": 5}, {"amendment_no": None}, {"continues": ["2024-11-07"]}], ids=["filer", "same number", "no number", "another day"])
    def test_else_they_are_two_schedules(self, graph, changed):
        for filing in (self.HUDSON, {**self.NORCROSS, **changed}, self.HUDSON):
            self._scrape(graph, filing)
        assert [g["day"] for g in self._groups(graph)] == ["2026-03-20", "2026-11-16"]

    def test_a_day_named_by_a_lower_number_is_another_schedules(self, graph):
        # Mechel: Igor V. Zyuzin's No. 29 was filed on the day Ksenia I. Zyuzina's No. 2 names as her No. 1's
        self._scrape(graph, {**self.ALICE, "amendment_no": 29})
        self._scrape(graph, {**self.NORMAN, "amendment_no": 2})
        self._scrape(graph, {**self.ALICE, "amendment_no": 29})
        assert [g["day"] for g in self._groups(graph)] == ["2025-07-18", "2026-12-16"]

    #: Mechel, 2022-04-27 (item 394): two of a family file a statement each and sign with the same companies
    COMPANIES = [{"name": n, "cik": None, "source": "sgml", "type_code": "CO"} for n in ("MetHol OOO", "JSC COALMETBANK", "SKYBLOCK LIMITED")]
    IGOR = {**ALICE, "investor_name": "Igor V. Zyuzin", "investor_cik": "0001317728", "file_date": "2022-04-27", "bloc_percent": 49.33,
            "source_url": "https://sec.gov/igor-index.htm", "continues": ["2008-07-21", "2022-04-27"], "amendment_no": 54,
            "group_members": [{"name": "Irina V. Zyuzina", "cik": None, "source": "sgml", "type_code": "IN"}, *COMPANIES]}
    KSENIA = {**IGOR, "investor_name": "Ksenia I. Zyuzina", "investor_cik": "0001629075", "bloc_percent": 21.64,
              "source_url": "https://sec.gov/ksenia-index.htm", "continues": ["2014-12-11", "2022-04-27"], "amendment_no": 26,
              "group_members": [{"name": "Swan Agency Ltd.", "cik": None, "source": "sgml", "type_code": "CO"}, *COMPANIES]}

    @pytest.mark.parametrize("order", [("IGOR", "KSENIA"), ("KSENIA", "IGOR")], ids="->".join)
    def test_two_of_a_family_who_sign_with_the_same_companies_have_a_group_each(self, graph, order):
        for name in (*order, *order):
            self._scrape(graph, getattr(self, name))
        assert sorted(g["bloc"] for g in self._groups(graph)) == [21.64, 49.33]
        assert graph.run_command("MATCH (m:Entity {name: 'MetHol OOO'})-[r:MEMBER_OF]->(g:VotingGroup) WHERE r.until IS NULL "
                                 "RETURN count(DISTINCT m) AS one, count(g) AS n") == [{"one": 1, "n": 2}]

    def test_a_lower_number_filed_later_is_no_older_statement(self, graph):
        # two schedules opened on one day: the days decide which of two statements could be the older one
        self._scrape(graph, self.NORCROSS)
        self._scrape(graph, {**self.HUDSON, "file_date": "2026-12-01", "amendment_no": 2})
        assert [g["day"] for g in self._groups(graph)] == ["2026-11-16", "2026-12-01"]

    def test_the_number_is_the_newest_statements(self, graph):
        for day, number in (("2026-11-16", 8), ("2026-12-20", 9), ("2027-01-10", None)):
            self._scrape(graph, {**self.NORCROSS, "file_date": day, "amendment_no": number})
            assert graph.run_command("MATCH (g:VotingGroup) RETURN g.amendment_no AS no") == [{"no": number}]

    def test_an_amendment_without_days_is_a_group_of_its_own_as_before(self, graph):
        self._scrape(graph, self.ALICE)
        self._scrape(graph, {k: v for k, v in self.NORMAN.items() if k != "continues"})
        assert len(self._groups(graph)) == 2

    def test_the_day_named_is_the_one_the_group_carries(self, graph):
        # the schedule's older amendments are named too: only the statement the group holds counts
        self._scrape(graph, {**self.ALICE, "file_date": "2025-07-19"})
        self._scrape(graph, self.NORMAN)
        assert len(self._groups(graph)) == 2

    def test_a_roster_that_matches_comes_first(self, graph):
        # two groups over the issuer: the amendment is the one whose roster it shares,
        # though it names the other's day
        self._scrape(graph, self.JULY)                                         # 2026-07-21, the Berkleys
        self._scrape(graph, self.ALICE)
        later = {**self.MARCH, "file_date": "2026-12-01", "bloc_percent": 20.0, "continues": ["2025-07-18"],
                 "group_members": self.MARCH["group_members"] + [
                     {"name": "Alice N. Schwartz Revocable Trust", "cik": None, "source": "xml", "type_code": "OO"}]}
        self._scrape(graph, later)
        assert [(g["day"], g["bloc"]) for g in self._groups(graph)] == [("2025-07-18", 11.0), ("2026-12-01", 20.0)]

    def test_the_chain_is_replaced_by_the_newer_statements(self, graph):
        self._scrape(graph, self.NORMAN)
        self._scrape(graph, {**self.NORMAN, "file_date": "2027-01-10", "continues": ["2026-12-16"]})
        [g] = self._groups(graph)
        assert (g["day"], g["chain"]) == ("2027-01-10", ["2026-12-16"])

    # ── the members a group had (item 339) ──

    #: what Bio-Rad's lines say once both statements are read, in either order
    BIO_RAD = {"Alice N. Schwartz": ("2025-07-18", "2025-07-18", "2026-12-16", "oldest_statement"),
               "Alice N. Schwartz Revocable Trust": ("2025-07-18", "2026-12-16", None, "oldest_statement"),
               "Norman D. Schwartz": ("2026-12-16", "2026-12-16", None, "newly_listed")}

    def test_a_party_a_newer_statement_drops_is_ended_on_its_day(self, graph):
        self._scrape(graph, self.ALICE)
        assert self._lines(graph) == {
            "Alice N. Schwartz": ("2025-07-18", "2025-07-18", None, "oldest_statement"),
            "Alice N. Schwartz Revocable Trust": ("2025-07-18", "2025-07-18", None, "oldest_statement")}
        self._scrape(graph, self.NORMAN)
        assert self._lines(graph) == self.BIO_RAD

    def test_the_older_statement_read_afterwards_gives_the_same_lines(self, graph):
        self._scrape(graph, self.NORMAN)
        assert self._lines(graph)["Norman D. Schwartz"] == ("2026-12-16", "2026-12-16", None, "oldest_statement")
        self._scrape(graph, self.ALICE)
        assert self._lines(graph) == self.BIO_RAD
        # … and reading either again changes nothing
        self._scrape(graph, self.ALICE)
        self._scrape(graph, self.NORMAN)
        assert self._lines(graph) == self.BIO_RAD

    def test_the_group_keeps_the_days_of_the_statements_read_for_it(self, graph):
        self._scrape(graph, self.NORMAN)
        self._scrape(graph, self.ALICE)
        assert graph.run_command("MATCH (g:VotingGroup) RETURN g.statement_days AS days") == [
            {"days": ["2025-07-18", "2026-12-16"]}]

    def test_a_statement_read_between_two_moves_the_end_to_its_day(self, graph):
        # newest, oldest, then the one between: Alice left with the FIRST statement not naming her
        self._scrape(graph, self.NORMAN)
        self._scrape(graph, self.ALICE)
        self._scrape(graph, {**self.NORMAN, "file_date": "2025-10-30", "continues": ["2025-07-18"]})
        lines = self._lines(graph)
        assert lines["Alice N. Schwartz"] == ("2025-07-18", "2025-07-18", "2025-10-30", "oldest_statement")
        assert lines["Norman D. Schwartz"] == ("2025-10-30", "2026-12-16", None, "newly_listed")

    def test_a_party_named_again_is_a_member_again(self, graph):
        self._scrape(graph, self.ALICE)
        self._scrape(graph, self.NORMAN)
        back = {**self.NORMAN, "file_date": "2027-02-01", "continues": ["2026-12-16"], "group_members":
                self.NORMAN["group_members"] + [{"name": "Alice N. Schwartz", "cik": "0001248076",
                                                 "source": "xml", "type_code": "IN"}]}
        self._scrape(graph, back)
        assert self._lines(graph)["Alice N. Schwartz"] == ("2025-07-18", "2027-02-01", None, "oldest_statement")

    def test_the_older_statement_writes_members_and_nothing_else(self, graph):
        self._scrape(graph, self.NORMAN)
        [before] = graph.run_command("MATCH (g:VotingGroup) RETURN g.name AS name, g.member_keys AS roster")
        self._scrape(graph, self.ALICE)
        assert graph.run_command("MATCH (g:VotingGroup) RETURN g.name AS name, g.member_keys AS roster") == [before]
        # no holding of her own, and no second edge from the group
        assert graph.run_command("MATCH (p:Person)-[r:OWNS]->(e) WHERE p.sec_cik = '0001248076' RETURN r.source_date AS d") == []
        assert len(graph.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e) RETURN r.source_date AS d")) == 1

    def test_a_line_written_before_memberships_were_dated_is_ended_too(self, graph):
        from app.scraper.sec_writer import _upsert_group_membership
        self._scrape(graph, self.ALICE)
        graph.run_command("MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup) SET r.since = null, r.source_date = null, "
                          "r.since_basis = null")
        [g] = graph.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")
        graph.run_command("MATCH (g:VotingGroup) SET g.statement_days = null")
        _upsert_group_membership("stichting", g["id"], "Entity", "sec")        # an undated line, as before the item
        self._scrape(graph, self.NORMAN)
        lines = self._lines(graph)
        assert lines["Alice N. Schwartz"] == (None, None, "2026-12-16", None)
        assert lines["Stichting Anheuser-Busch InBev"] == (None, None, "2026-12-16", None)
        assert lines["Alice N. Schwartz Revocable Trust"] == ("2026-12-16", "2026-12-16", None, "oldest_statement")

    def test_a_statement_without_a_day_removes_the_lines_it_does_not_name(self, graph):
        # nothing to date an end with: as before the item
        self._scrape(graph, self.ALICE)
        self._scrape(graph, {**self.NORMAN, "file_date": None})
        assert sorted(self._lines(graph)) == ["Alice N. Schwartz Revocable Trust", "Norman D. Schwartz"]

    def test_the_groups_panel_lists_who_is_in_it_and_who_was(self, graph):
        from app.routers.search import get_full_profile
        self._scrape(graph, self.NORMAN)
        self._scrape(graph, self.ALICE)
        [g] = graph.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")
        def names(rows):
            return [r["party"].get("name") or r["party"].get("full_name") for r in rows]
        now = get_full_profile(g["id"], limit=50, as_of=None)
        assert names(now["group_members"]) == ["Alice N. Schwartz Revocable Trust", "Norman D. Schwartz"]
        assert names(now["former_members"]) == ["Alice N. Schwartz"]
        assert now["former_members"][0]["membership"] == {
            "since": "2025-07-18", "since_basis": "oldest_statement", "until": "2026-12-16", "source_date": "2025-07-18"}
        assert now["former_members"][0]["kind"] == "person"
        # the year before: she leads it, he has not joined, nobody has left
        then = get_full_profile(g["id"], limit=50, as_of="2026-01-01")
        assert names(then["group_members"]) == ["Alice N. Schwartz", "Alice N. Schwartz Revocable Trust"]
        assert then["former_members"] == []
        # before the oldest statement read: its parties, a lower bound — never an empty group
        early = get_full_profile(g["id"], limit=50, as_of="2020-01-01")
        assert names(early["group_members"]) == ["Alice N. Schwartz", "Alice N. Schwartz Revocable Trust"]
        # on the day itself the newer statement is in force
        assert names(get_full_profile(g["id"], limit=50, as_of="2026-12-16")["group_members"]) == names(now["group_members"])

    def test_the_last_to_leave_is_listed_first(self, graph):
        from app.routers.search import get_full_profile
        self._scrape(graph, self.ALICE)
        self._scrape(graph, self.NORMAN)
        self._scrape(graph, {**self.NORMAN, "file_date": "2026-12-22", "continues": ["2026-12-16"], "group_members": [
            {"name": "Norman D. Schwartz Family Trust", "cik": None, "source": "xml", "type_code": "OO"}]})
        [g] = graph.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")
        former = get_full_profile(g["id"], limit=50, as_of=None)["former_members"]
        assert [(r["party"].get("name") or r["party"].get("full_name"), r["membership"]["until"]) for r in former] == [
            ("Alice N. Schwartz Revocable Trust", "2026-12-22"), ("Alice N. Schwartz", "2026-12-16")]

    def test_a_former_members_own_page_no_longer_lists_the_group(self, graph):
        from app.routers.search import get_full_profile, get_person_profile
        self._scrape(graph, self.ALICE)
        self._scrape(graph, self.NORMAN)
        ids = {r["cik"]: r["id"] for r in graph.run_command("MATCH (p:Person) RETURN p.sec_cik AS cik, p.id AS id")}
        assert get_person_profile(ids["0001248076"])["voting_groups"] == []
        assert len(get_person_profile(ids["0000940805"])["voting_groups"]) == 1
        # a company's page follows the date asked for
        later = {**self.NORMAN, "file_date": "2026-12-22", "continues": ["2026-12-16"], "group_members": [
            {"name": "Norman D. Schwartz Family Trust", "cik": None, "source": "xml", "type_code": "OO"}]}
        self._scrape(graph, later)
        [trust] = graph.run_command("MATCH (e:Entity {name: 'Alice N. Schwartz Revocable Trust'}) RETURN e.id AS id")
        assert get_full_profile(trust["id"], limit=50, as_of=None)["voting_groups"] == []
        assert len(get_full_profile(trust["id"], limit=50, as_of="2026-12-21")["voting_groups"]) == 1

    # ── a group whose newer statement reported no position (item 307) ──

    def _group_edges(self, graph):
        return graph.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) "
                                 "RETURN r.source_date AS day, r.until AS until ORDER BY day")

    def test_a_groups_statement_that_ended_is_written_ended(self, graph):
        """Findings item 307. The reader gives a statement the day its filer's
        newer one reported no position (`until`); the group's holding ends
        that day, as a single holder's does — 5AM Ventures and six affiliates
        on Avenzo, whose 13D/A of 2026-05-06 reports nothing held."""
        self._scrape(graph, {**self.JULY, "until": "2026-09-30"})
        assert self._group_edges(graph) == [{"day": "2026-07-21", "until": "2026-09-30"}]

    def test_an_open_group_holding_is_closed_when_the_exit_is_read(self, graph):
        self._scrape(graph, self.JULY)
        assert self._group_edges(graph) == [{"day": "2026-07-21", "until": None}]
        self._scrape(graph, {**self.JULY, "until": "2026-09-30"})
        assert self._group_edges(graph) == [{"day": "2026-07-21", "until": "2026-09-30"}]

    def test_a_group_statement_without_an_end_stays_open(self, graph):
        self._scrape(graph, self.JULY)
        assert [e["until"] for e in self._group_edges(graph)] == [None]

    def test_a_13g_naming_the_same_parties_is_a_holding_of_its_own(self, graph):
        # only a 13D speaks for a group; a 13G of March beside the group's July statement is written
        self._scrape(graph, self.JULY)
        self._scrape(graph, {**self.MARCH, "form_type": "SCHEDULE 13G/A", "filing_type": "13G/A", "stake_percent": 6.5})
        own = graph.run_command("MATCH (p:Person)-[r:OWNS]->(e:Entity) WHERE p.sec_cik = '0000918186' "
                                "RETURN r.source_date AS day, r.filing_type AS ft")
        assert own == [{"day": "2026-03-05", "ft": "13G/A"}]
        assert self._group(graph)[0]["day"] == "2026-07-21"

    def test_the_bloc_becomes_a_group_and_the_filer_becomes_a_member(self, graph):
        self._scrape(graph, self.FILING)

        groups = graph.run_command(
            "MATCH (g:VotingGroup) RETURN g.id AS id, g.name AS name")
        assert len(groups) == 1
        gid = groups[0]["id"]

        # Four parties: the filer plus its three co-filers.
        members = graph.run_command(
            "MATCH (m)-[r:MEMBER_OF]->(g {id:$g}) "
            "RETURN COALESCE(m.name, m.full_name) AS n", {"g": gid})
        assert len(members) == 4
        assert "BRC S.a R.L." in {m["n"] for m in members}

        # And BRC must NOT also hold the bloc itself — that was the original bug.
        direct = graph.run_command(
            "MATCH (a:Entity)-[r:OWNS]->(b {id:$t}) WHERE a.name = 'BRC S.a R.L.' RETURN r",
            {"t": graph.run_command("MATCH (e:Entity) WHERE e.name = 'Anheuser-Busch InBev' "
                                    "RETURN e.id AS id")[0]["id"]})
        assert direct == [], "the filer kept a direct edge as well as joining the group"

    def test_the_group_edge_carries_voting_but_never_a_stake(self, graph):
        # A bloc percentage written as a stake would sum with the members' own
        # holdings and put the company over 100% of itself: who reads it has to
        # see whose it is.
        self._scrape(graph, self.FILING)
        rows = graph.run_command(
            "MATCH (g:VotingGroup)-[r:OWNS]->(b:Entity) "
            "RETURN r.stake_percent AS stake, r.bloc_percent AS vote, "
            "r.voting_shares AS vshares, r.shares AS own")
        assert len(rows) == 1
        assert rows[0]["stake"] is None
        assert rows[0]["vote"] == 52.3
        assert rows[0]["vshares"] == rows[0]["own"] == 1033081237, "the bloc's count never reached the group"

    def test_a_reading_that_tells_whose_the_shares_are_corrects_the_last_one(self, graph):
        """769,576,631 of the 1,031,561,286 are its nine parties' own (findings item 394)."""
        def own():
            [e] = graph.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity {id:'abi'}) RETURN r.voting_shares AS n, r.shares AS own")
            return e["n"], e["own"]
        together = dict(self.FILING, group_percent=52.3, group_shares=1031561286)
        self._scrape(graph, dict(together, group_owned=1031561286))
        assert own() == (1031561286, 1031561286)
        self._scrape(graph, dict(together, group_owned=769576631))
        assert own() == (1031561286, 769576631)

    def test_an_individual_member_becomes_a_person(self, graph):
        # Item 8's "IN" code says so; nothing has to guess from the name.
        self._scrape(graph, self.FILING)
        people = graph.run_command(
            "MATCH (p:Person) WHERE p.full_name = 'Jorge Paulo Lemann' RETURN p.id AS id")
        assert len(people) == 1

    def test_the_filers_earlier_bloc_edge_is_retired(self, graph):
        # Graphs scraped before groups existed have the bloc written straight
        # onto the filer. That row is not merely stale — it is this same filing —
        # so the company would show its group AND BRC each voting 52.3%.
        graph.run_command("CREATE (e:Entity {id:'brc', name:'BRC S.a R.L.', "
                          "type:'company', name_normalized:'brc rl', sec_cik:'0001301486'})")
        graph.run_command("MATCH (a {id:'brc'}), (b {id:'abi'}) CREATE (a)-[:OWNS "
                          "{source_id:'sec', stake_percent:null, bloc_percent:52.3}]->(b)")
        self._scrape(graph, self.FILING)
        assert graph.run_command(
            "MATCH (a {id:'brc'})-[r:OWNS]->(b {id:'abi'}) RETURN r") == []

    def test_a_members_own_holding_survives(self, graph):
        # Only the stakeless bloc row is retired. A member that also reports a
        # real holding keeps it — and the Stichting's Wikidata edge is untouched.
        graph.run_command("CREATE (e:Entity {id:'brc', name:'BRC S.a R.L.', "
                          "type:'company', name_normalized:'brc rl', sec_cik:'0001301486'})")
        graph.run_command("MATCH (a {id:'brc'}), (b {id:'abi'}) CREATE (a)-[:OWNS "
                          "{source_id:'sec', stake_percent:3.2}]->(b)")
        self._scrape(graph, self.FILING)
        kept = graph.run_command(
            "MATCH (a {id:'brc'})-[r:OWNS]->(b {id:'abi'}) RETURN r.stake_percent AS s")
        assert [r["s"] for r in kept] == [3.2]
        assert len(graph.run_command(
            "MATCH (a {id:'stichting'})-[r:OWNS]->(b {id:'abi'}) RETURN r")) == 1

    def test_an_organisation_is_not_mistaken_for_a_person(self, graph):
        # The reason the filing's own Item 8 code is used instead of a name
        # heuristic: `is_person_name` returns True for BOTH "Stichting
        # Anheuser-Busch InBev" and "Fonds Baillet Latour CV", which are a Dutch
        # foundation and a Belgian one. Guessing would mint a Person for each and
        # leave the Stichting's real Entity node — already here from Wikidata —
        # unconnected to the group it belongs to.
        self._scrape(graph, self.FILING)

        assert graph.run_command(
            "MATCH (p:Person) WHERE p.full_name = 'Stichting Anheuser-Busch InBev' "
            "RETURN p.id AS id") == [], "a foundation was created as a person"
        linked = graph.run_command(
            "MATCH (m:Entity {id:'stichting'})-[r:MEMBER_OF]->(g:VotingGroup) RETURN r")
        assert len(linked) == 1, \
            "the existing Stichting node was not the one joined to the group"

    def test_an_insiders_form_4_holding_keeps_its_share_count(self, graph):
        # Form 4 states the holding exactly. Until now that number decided
        # whether to write an edge at all and was then thrown away, leaving only
        # a percentage derived from a denominator that moves.
        payload_exec = {"name": "COOK TIMOTHY D", "role": "CEO",
                        "shares_owned": 3280000, "stake_percent": 0.02,
                        "source_date": "2026-02-01",
                        "source_url": "https://sec.gov/f4-index.htm"}
        from unittest.mock import patch
        from app.scraper import runner, runner_sec, sec_edgar, sec_filer, sources
        payload = {"name": "Anheuser-Busch InBev", "cik": "0001668717",
                   "ownership_filings": [], "executives": [payload_exec],
                   "holdings": [], "former_names": [], "lei": None}
        with patch.object(sec_edgar, "scrape_company", return_value=payload), \
             patch.object(sec_filer, "fetch_filer_country", return_value=None), \
             patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
             patch.object(sources, "get_source_enabled", return_value=True), \
             patch.object(runner.settings, "SCRAPER_ENABLED", True), \
             patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
            runner_sec.run_scrape_sec_edgar("Anheuser-Busch InBev")

        rows = graph.run_command(
            "MATCH (p:Person)-[r:OWNS]->(e:Entity) RETURN r.shares AS sh, "
            "r.stake_percent AS pct")
        assert len(rows) == 1
        assert rows[0]["sh"] == 3280000, "the exact holding was discarded again"
        assert rows[0]["pct"] == 0.02

    def test_a_company_form4_filer_is_an_entity_not_a_person(self, graph):
        # A 10% owner that files Form 4 is a company (Berkshire Hathaway Inc
        # files about the companies it holds). It must be an Entity owner, never
        # a Person with a director role.
        payload_exec = {"name": "Berkshire Hathaway Inc", "role": "Director",
                        "shares_owned": 5000, "stake_percent": 0.02,
                        "source_date": "2026-02-01",
                        "source_url": "https://sec.gov/f4-index.htm"}
        from unittest.mock import patch
        from app.scraper import runner, runner_sec, sec_edgar, sec_filer, sources
        payload = {"name": "Anheuser-Busch InBev", "cik": "0001668717",
                   "ownership_filings": [], "executives": [payload_exec],
                   "holdings": [], "former_names": [], "lei": None,
                   "shares_outstanding": 2_000_000_000}
        with patch.object(sec_edgar, "scrape_company", return_value=payload), \
             patch.object(sec_filer, "fetch_filer_country", return_value=None), \
             patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
             patch.object(sources, "get_source_enabled", return_value=True), \
             patch.object(runner.settings, "SCRAPER_ENABLED", True), \
             patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
            runner_sec.run_scrape_sec_edgar("Anheuser-Busch InBev")
        assert graph.run_command(
            "MATCH (p:Person) WHERE p.full_name = 'Berkshire Hathaway Inc' RETURN p") == [], \
            "a company was minted as a person"
        owns = graph.run_command(
            "MATCH (e:Entity {name:'Berkshire Hathaway Inc'})-[r:OWNS]->(:Entity) "
            "RETURN r.shares AS sh")
        assert [r["sh"] for r in owns] == [5000], "its holding was recorded as an entity"
        assert graph.run_command(
            "MATCH (:Entity {name:'Berkshire Hathaway Inc'})-[r:HAS_ROLE]->() RETURN r") == [], \
            "a company got a director role"

    def test_a_13g_filer_with_a_corporate_name_is_never_a_person(self, graph):
        # Even if Item 8 were misread as an individual, a legal-entity suffix
        # vetoes it — the bug that left Berkshire Hathaway Inc a Person owner.
        filing = {**self.FILING, "form_type": "SCHEDULE 13G/A",
                  "investor_name": "Acme Holdings Inc", "is_individual": True,
                  "investor_cik": "0009999999"}
        self._scrape(graph, filing)
        assert graph.run_command(
            "MATCH (p:Person) WHERE p.full_name = 'Acme Holdings Inc' RETURN p") == []
        assert graph.run_command(
            "MATCH (e:Entity) WHERE e.name = 'Acme Holdings Inc' RETURN e") != []

    def test_a_form4_holding_carries_the_denominator_for_filtering(self, graph):
        # A director's below-floor holding (1,139 shares of billions) gets a
        # null stake_percent, but the edge must carry shares_outstanding so the
        # UI can size it and the ≥1% stake filter can hide it, instead of
        # surfacing it as an unquantified owner under every filter.
        payload_exec = {"name": "GORSKY ALEX", "role": "Director",
                        "shares_owned": 1139, "stake_percent": None,
                        "source_date": "2026-02-01",
                        "source_url": "https://sec.gov/f4-index.htm"}
        from unittest.mock import patch
        from app.scraper import runner, runner_sec, sec_edgar, sec_filer, sources
        payload = {"name": "Anheuser-Busch InBev", "cik": "0001668717",
                   "ownership_filings": [], "executives": [payload_exec],
                   "holdings": [], "former_names": [], "lei": None,
                   "shares_outstanding": 2_000_000_000}
        with patch.object(sec_edgar, "scrape_company", return_value=payload), \
             patch.object(sec_filer, "fetch_filer_country", return_value=None), \
             patch.object(sec_filer, "fetch_filer_headquarters", return_value=None), \
             patch.object(sources, "get_source_enabled", return_value=True), \
             patch.object(runner.settings, "SCRAPER_ENABLED", True), \
             patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
            runner_sec.run_scrape_sec_edgar("Anheuser-Busch InBev")
        rows = graph.run_command(
            "MATCH (p:Person)-[r:OWNS]->(e:Entity) RETURN r.shares AS sh, "
            "r.stake_percent AS pct, r.shares_outstanding AS out")
        assert len(rows) == 1
        assert rows[0]["sh"] == 1139
        assert rows[0]["pct"] is None, "below the precision floor — no false percentage"
        assert rows[0]["out"] == 2_000_000_000, "the denominator must reach the edge"

    def test_a_13g_bloc_makes_no_group(self, graph):
        # State Street sharing voting power across its own subsidiaries is not a
        # governance bloc, and modelling it as one would be misleading.
        passive = {**self.FILING, "form_type": "SCHEDULE 13G/A",
                   "investor_name": "State Street Corporation"}
        self._scrape(graph, passive)
        assert graph.run_command(
            "MATCH (g:VotingGroup) RETURN g.id AS id") == []
        # It keeps an ordinary edge of its own instead.
        assert graph.run_command(
            "MATCH (a:Entity)-[r:OWNS]->(b:Entity) WHERE a.name = 'State Street Corporation' "
            "RETURN r.bloc_percent AS v")[0]["v"] == 52.3


class TestAMergeDoesNotLoseMembership:
    """`_migrate_entity_edges` moved OWNS and HAS_ROLE only, so a merge
    destroyed membership without trace — a party merged into another node simply
    vanished from the group it belongs to. Membership is MEMBER_OF since
    2026-10-26 (`_migrate_membership`, shared by the person merge). A group
    itself is never merged: its identity is its roster, not a name."""

    def _merge(self, dead: str, keep: str):
        from app.scraper.maintenance import _migrate_entity_edges
        return _migrate_entity_edges(dead, keep)

    def test_membership_follows_the_surviving_node(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        graph.run_command("CREATE (e:Entity {id:'dupe', name:'Stichting (dupe)'})")
        _upsert_group_membership("dupe", gid, "Entity", "sec")

        self._merge("dupe", "stichting")
        rows = graph.run_command(
            "MATCH (m {id:'stichting'})-[r:MEMBER_OF]->(g {id:$g}) RETURN r", {"g": gid})
        assert len(rows) == 1, \
            "the merged party lost its place in the group"

    def test_the_direction_is_preserved(self, graph):
        # A member points AT its group. Reversing it would make the group a
        # member of itself.
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        graph.run_command("CREATE (e:Entity {id:'dupe', name:'Dupe'})")
        _upsert_group_membership("dupe", gid, "Entity", "sec")
        self._merge("dupe", "stichting")
        assert graph.run_command(
            "MATCH (g {id:$g})-[r:MEMBER_OF]->(m {id:'stichting'}) RETURN r",
            {"g": gid}) == []

    def test_an_edge_the_survivor_already_has_is_not_duplicated(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        graph.run_command("CREATE (e:Entity {id:'dupe', name:'Dupe'})")
        _upsert_group_membership("dupe", gid, "Entity", "sec")
        _upsert_group_membership("stichting", gid, "Entity", "sec")
        self._merge("dupe", "stichting")
        rows = graph.run_command(
            "MATCH (m {id:'stichting'})-[r:MEMBER_OF]->(g {id:$g}) RETURN r", {"g": gid})
        assert len(rows) == 1

    def _line(self, graph, gid):
        [r] = graph.run_command("MATCH (m {id:'stichting'})-[r:MEMBER_OF]->(g {id:$g}) RETURN r.since AS since, "
                                "r.source_date AS last, r.until AS until, r.since_basis AS basis", {"g": gid})
        return r["since"], r["last"], r["until"], r["basis"]

    def test_the_dates_of_the_membership_follow_it(self, graph):
        # findings item 339: a membership is dated, and a merge must not undate it
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership, _settle_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        graph.run_command("CREATE (e:Entity {id:'dupe', name:'Dupe'})")
        _upsert_group_membership("dupe", gid, "Entity", "sec", "2025-03-01")
        _settle_group_membership(gid, "2025-03-01", {"dupe"})
        _settle_group_membership(gid, "2026-03-01", set())
        self._merge("dupe", "stichting")
        assert self._line(graph, gid) == ("2025-03-01", "2025-03-01", "2026-03-01", "oldest_statement")

    def test_two_lines_of_one_party_become_one_membership(self, graph):
        # the twin was named by the older statement, the survivor by the newer: one party, still in the group
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership, _settle_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        graph.run_command("CREATE (e:Entity {id:'dupe', name:'Dupe'})")
        _upsert_group_membership("dupe", gid, "Entity", "sec", "2025-03-01")
        _settle_group_membership(gid, "2025-03-01", {"dupe"})
        _upsert_group_membership("stichting", gid, "Entity", "sec", "2026-03-01")
        _settle_group_membership(gid, "2026-03-01", {"stichting"})
        self._merge("dupe", "stichting")
        assert self._line(graph, gid) == ("2025-03-01", "2026-03-01", None, "oldest_statement")

    def test_two_ended_lines_end_with_the_later(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership, _settle_group_membership
        gid = _upsert_voting_group("abi", "ABI", _roster(*ABI_ROSTER), "sec")
        graph.run_command("CREATE (e:Entity {id:'dupe', name:'Dupe'})")
        _upsert_group_membership("dupe", gid, "Entity", "sec", "2025-03-01")
        _settle_group_membership(gid, "2025-03-01", {"dupe"})
        _upsert_group_membership("stichting", gid, "Entity", "sec", "2026-03-01")
        _settle_group_membership(gid, "2026-03-01", {"stichting"})
        _settle_group_membership(gid, "2027-03-01", set())
        self._merge("dupe", "stichting")
        assert self._line(graph, gid) == ("2025-03-01", "2026-03-01", "2027-03-01", "oldest_statement")


def test_a_merge_keeps_the_share_counts(graph):
    """The docstring warns that an OWNS edge is RECREATED, so every property
    must be listed — and four added this week were not: share_class, shares,
    shares_outstanding and voting_shares would all have been dropped."""
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.maintenance import _migrate_entity_edges

    graph.run_command("CREATE (e:Entity {id:'dead', name:'Old Altria'})")
    graph.run_command("CREATE (e:Entity {id:'keep', name:'Altria'})")
    _upsert_owns_sec("dead", "abi", "sec", "minority", "2025-02-07", 8.05,
                     share_class="Ordinary Shares", shares=159121937,
                     shares_outstanding=1975847422, voting_shares=1020598157,
                     bloc_percent=51.9)
    _migrate_entity_edges("dead", "keep")

    r = graph.run_command(
        "MATCH (a {id:'keep'})-[r:OWNS]->(b {id:'abi'}) "
        "RETURN r.share_class AS cls, r.shares AS sh, "
        "r.shares_outstanding AS tot, r.voting_shares AS vs")[0]
    assert r["cls"] == "Ordinary Shares"
    assert r["sh"] == 159121937
    assert r["tot"] == 1975847422
    assert r["vs"] == 1020598157


class TestAGroupIsItsOwnVertexType:
    """Since 2026-10-26 a 13D filing group is a `VotingGroup`, not an Entity
    of type `voting_group` — so nothing that walks the entities meets one,
    while the client still opens it through the entity routes and reads
    `type = voting_group` off it, the node kind it has always drawn."""

    def _group(self, graph):
        from app.scraper.sec_writer import _upsert_voting_group, _upsert_group_membership, _upsert_owns_sec
        gid = _upsert_voting_group("abi", "Anheuser-Busch InBev", _roster(*ABI_ROSTER), "sec")
        _upsert_owns_sec(gid, "abi", "sec", "unknown", "2025-02-07", None, owner_label="VotingGroup",
                         bloc_percent=52.3, source_url="https://sec.example.test/13d")
        _upsert_group_membership("stichting", gid, "Entity", "sec")
        return gid

    def test_the_node_is_a_voting_group_and_no_entity(self, graph):
        gid = self._group(graph)
        assert graph.run_command("MATCH (g:VotingGroup {id:$g}) RETURN g.type AS t", {"g": gid})[0]["t"] == "voting_group"
        assert graph.run_command("MATCH (e:Entity {id:$g}) RETURN e", {"g": gid}) == []
        # the entity walks no longer need a fence: the quality ratio counts entities only
        from app.quality import _identity
        assert _identity()["entities"] == 2                     # abi and the Stichting

    def test_the_profile_the_history_and_the_tree_open_a_group(self, graph):
        from app.routers.search import get_full_profile
        from app.routers.sources import get_sources_for_entity
        from app.subsidiary_tree import subsidiary_tree_of
        from app.timeline import ownership_history_of
        gid = self._group(graph)
        prof = get_full_profile(gid)
        assert prof["entity"]["type"] == "voting_group" and prof["entity"]["id"] == gid
        assert [s["entity"]["id"] for s in prof["subsidiaries"]] == ["abi"]
        assert [m["party"]["id"] for m in prof["group_members"]] == ["stichting"]
        assert prof["counts"]["subsidiaries"] == 1
        # the company's side: the group among its owners, with its node kind
        owners = get_full_profile("abi")["owners"]
        bloc = next(o for o in owners if o["owner"]["id"] == gid)
        assert bloc["owner"]["type"] == "voting_group" and bloc["relationship"]["bloc_percent"] == 52.3
        events, _ = ownership_history_of(gid)
        assert [e["kind"] for e in events] == ["ownership_out"] and events[0]["party"]["id"] == "abi"
        tree = subsidiary_tree_of(gid)
        assert tree["root_id"] == gid and [n["entity"]["id"] for n in tree["nodes"]] == ["abi"]
        # and its Sources panel names the register that derived it
        assert [s["id"] for s in get_sources_for_entity(gid)] == ["sec"]

    def test_search_finds_the_group_by_the_company_it_holds(self, graph):
        from app.routers.search import search
        gid = self._group(graph)
        hits = search(q="anheuser voting", country=None, limit=20)
        found = [h for h in hits if h["node"].get("id") == gid]
        assert found and found[0]["type"] == "Entity" and found[0]["node"]["type"] == "voting_group"

    def test_a_merged_company_keeps_the_bloc_over_it(self, graph):
        """The group's OWNS edge follows the company it holds through a merge
        (`_migrate_entity_edges` reads the owner's label off the edge)."""
        from app.scraper.maintenance import _migrate_entity_edges
        gid = self._group(graph)
        graph.run_command("CREATE (e:Entity {id:'abi2', name:'AB InBev (survivor)', type:'company'})")
        _migrate_entity_edges("abi", "abi2")
        rows = graph.run_command("MATCH (g:VotingGroup {id:$g})-[r:OWNS]->(b:Entity {id:'abi2'}) "
                                 "RETURN r.bloc_percent AS v", {"g": gid})
        assert [r["v"] for r in rows] == [52.3]
        # the statement names its Voting Agreement: a pact (findings item 103)
        assert [r["k"] for r in graph.run_command("MATCH (g:VotingGroup) RETURN g.kind AS k")] == ["voting_pact"]


class TestARosterThatShrinks:
    """2026-10-26: Symbotic's group was named for 8 parties and listed 12 —
    the newer filing replaced the roster and the name, but the four parties
    who left kept their membership lines."""

    def test_a_newer_filing_without_a_party_ends_its_line(self, graph):
        filing = TestTheWholeScrapeWritesTheGroup.FILING
        TestTheWholeScrapeWritesTheGroup()._scrape(graph, filing)
        later = {**filing, "file_date": "2026-08-01",
                 "group_members": [m for m in filing["group_members"] if m["name"] != "Jorge Paulo Lemann"]}
        TestTheWholeScrapeWritesTheGroup()._scrape(graph, later)
        [g] = graph.run_command("MATCH (g:VotingGroup) RETURN g.id AS id, g.name AS name")
        lines = {r["n"]: r["until"] for r in graph.run_command(
            "MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup {id:$g}) RETURN coalesce(m.name, m.full_name) AS n, r.until AS until",
            {"g": g["id"]})}
        members = sorted(n for n, until in lines.items() if not until)
        assert g["name"] == "Voting group · 3 parties"
        assert len(members) == 3 and "Jorge Paulo Lemann" not in members
        # the line is ended on the newer filing's day, not removed (findings item 339)
        assert lines["Jorge Paulo Lemann"] == "2026-08-01"


class TestAPartyIsNotAddedBesideItsGroup:
    """findings item 399: América Móvil's votes made 102.56 %. The family's
    Schedule 13D types "Patrick Slim Domit", the entry behind that party stood
    as "Domit Patrick Slim" after a merge, and the sum knew a group's parties
    by their names on its cover alone: his own holding, with the family's
    51 % on it, was added to the group's."""

    @pytest.fixture
    def amx(self, graph):
        from app.scraper.sec_writer import _upsert_group_membership, _upsert_owns_sec, _upsert_voting_group
        graph.run_command("CREATE (:Entity {id: 'amx', name: 'AMERICA MOVIL', type: 'company'})")
        gid = _upsert_voting_group("amx", "AMERICA MOVIL", _roster(("Carlos Slim Helu", None), ("Patrick Slim Domit", None)), "sec")
        _upsert_owns_sec(gid, "amx", "sec", "unknown", "2026-12-01", None, owner_label="VotingGroup", bloc_percent=51.0)
        for pid, name, stake, bloc in (("carlos", "Carlos Slim", None, None),               # Wikidata's label
                                       ("patrick", "Domit Patrick Slim", None, 50.9), ("hajj", "Daniel Hajj", 41.4, None)):
            graph.run_command("CREATE (:Person {id: $id, full_name: $n})", {"id": pid, "n": name})
            if stake or bloc:
                _upsert_owns_sec(pid, "amx", "sec", "unknown", "2026-10-01", stake, owner_label="Person", bloc_percent=bloc)
        for pid in ("carlos", "patrick"):
            _upsert_group_membership(pid, gid, "Person", "sec", "2026-12-01")
        return gid

    @staticmethod
    def _votes(as_of=None):
        from app.routers.search import get_full_profile
        return get_full_profile("amx", limit=50, as_of=as_of)["ownership"]["views"]["voting"]

    def test_whatever_name_the_party_stands_under(self, graph, amx):
        votes = self._votes()
        assert (votes["disclosed_pct"], votes["exceeds_100"], votes["unknown_owners"]) == (92.4, False, 0)
        assert votes["counted_in"] == [{"owner": "patrick", "in": amx}]

    def test_who_has_left_the_group_is_no_party_of_it_and_was_one_before(self, graph, amx):
        graph.run_command("MATCH (:Person {id: 'patrick'})-[r:MEMBER_OF]->(:VotingGroup) SET r.until = '2026-12-10'")
        graph.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'amx'}) SET r.since = '2020-01-01'")
        assert self._votes()["counted_in"] == []
        assert self._votes("2026-12-05")["counted_in"] == [{"owner": "patrick", "in": amx}]
        # an end that lies ahead has not come (findings item 415)
        graph.run_command("MATCH (:Person {id: 'patrick'})-[r:MEMBER_OF]->(:VotingGroup) SET r.until = '2999-01-01'")
        assert self._votes()["counted_in"] == [{"owner": "patrick", "in": amx}]

    def test_the_parties_are_read_for_the_groups_among_the_owners(self, graph, amx):
        from app.database import db
        from app.ownership_summary import parties_of
        with db.get_session() as session:
            assert parties_of(session, [amx, "no-such-group"]) == {amx: {"carlos", "patrick"}, "no-such-group": set()}
            assert parties_of(session, []) == {}
