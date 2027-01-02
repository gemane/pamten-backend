"""
The edge schema, against a real ArcadeDB.

The merge paths RECREATE edges from a property list, and hand-written lists
fell behind four separate times — 6 of 25 properties in the worst block. The
lists now come from `edge_schema`, and these tests are parameterised over it:
a property added to the schema is asserted to survive a merge the same day,
with no test edit.
"""
import pytest

from app.scraper.edge_schema import (DUAL_LISTED_PROPS, OWNS_PROPS, RELATED_TO_PROPS, ROLE_PROPS,
                                     SUCCEEDED_BY_PROPS)

pytestmark = pytest.mark.integration


#: A distinct, type-plausible value per property, so a survived merge can be
#: checked field by field and a crossed wire (one property written into
#: another's slot) cannot cancel out.
_SAMPLE = {
    "stake_percent": 8.05, "voting_power_pct": 51.9, "bloc_percent": 52.3, "ownership_type": "minority",
    "since": "2016-10-10", "until": None, "until_reason": None,
    "source_id": "src-sec", "credibility_score": 98,
    "source_url": "https://sec.example.test/f1", "source_date": "2025-02-07",
    # ArcadeDB normalises timestamps on write ('T00:00:00Z' becomes 'T00:00Z'),
    # so the sample uses the normalised form — otherwise every comparison fails
    # against a value that DID survive. See the arcadedb gotchas memory.
    "last_scraped_at": "2026-08-28T00:00Z",
    "interest_types": ["ownership-of-shares-25-to-50-percent"],
    "direct_or_indirect": "direct", "psc_self_link": "/company/1/psc/2",
    "share_class": "Ordinary Shares", "shares": 159121937,
    "shares_outstanding": 1975847422, "denominator_date": "2026-05-15", "event_date": "2025-02-05",
    "cover_cusip": "037833100",
    "co_filers": '[{"name":"The Charger Corporation","type":"HC"}]',
    "voting_shares": 1020598157,
    "stale": True, "stale_since": "2026-06-30", "stale_reason": "13f_not_confirmed",
    "stale_source_url": "https://www.sec.gov/Archives/edgar/data/1/0002/ex21.htm",
    "shortcut": False, "also_ultimate": True,
    "ultimate_since": "2017-01-01", "ultimate_until": None,
    "value_usd": 12345678.9,
    "filing_type": "13G/A",
    "since_basis": "first_listed", "since_source_url": "https://sec.example.test/ex21-2014",
    "structure_basis": "ex21_indent", "since_not_before": "2019-01-01",
    "read_from": "table", "read_by_model": "claude-opus-5-6",
    "counted_in": "sec:0000000042", "counted_in_extent": "full", "counted_in_basis": "stated",
    "counted_in_quote": "Shares directly owned by EH are included in the number of shares beneficially owned by AIEH.",
    "counted_in_via": "AI Entertainment Holdings LLC", "counted_in_model": "claude-fable-5-2",
    "counted_in_source_url": "https://sec.example.test/def14a", "counted_in_read_from": "table",
    "company_percent": 75.17, "company_shares": 50808158, "company_as_of": "2026-10-30", "company_partial": True,
    "other_classes": '[{"class":"Class C Capital Stock","shares":12853905,"percent":7.2,"day":"2026-09-30"}]',
    "merger_percent": 15.08, "merger_target_percent": 15.0, "merger_target_name": "AMERICAN WOODMARK CORP",
    "merger_day": "2026-05-28", "merger_source_url": "https://sec.example.test/amwd-13g",
    "held_shares": 16852372, "held_percent": 31.4516, "held_day": "2026-09-30", "held_url": "https://sec.example.test/13f-held",
    "filed_held_shares": 16900000,
    "counts_unissued": True, "filed_stake_percent": 39.9, "security_kind": "preferred",
    "stake_is_upper_bound": True,
    "count_contradicts_percent": True,
    "own_list_day": "2026-09-30", "own_list_url": "https://sec.example.test/13f", "own_list_shares": 19436683,
    "own_list_percent": 3.512, "own_list_class": "SPONSORED ADS", "own_list_partial": True, "own_list_why": "final_report",
    "validation_sources": "FULLY_CORROBORATED", "validation_documents": "ACCOUNTS_FILING",
    "role": "CEO", "relation": "group_member",
    "until_source_url": "https://sec.example.test/8k-item-502",
    "form4_asked_at": "2026-11-24T08:00Z",
}


@pytest.fixture
def graph(it_db):
    it_db.run_command("CREATE (e:Entity {id:'dead', name:'Old Node'})")
    it_db.run_command("CREATE (e:Entity {id:'keep', name:'Survivor'})")
    it_db.run_command("CREATE (e:Entity {id:'target', name:'Held Co'})")
    return it_db


def _create_edge(it_db, kind: str, props: tuple, frm="dead", to="target",
                 from_label="Entity"):
    clause = ", ".join(f"{p}: ${p}" for p in props)
    it_db.run_command(
        f"MATCH (a:{from_label} {{id:'{frm}'}}), (b:Entity {{id:'{to}'}}) "
        f"CREATE (a)-[:{kind} {{{clause}}}]->(b)",
        {p: _SAMPLE[p] for p in props})


class TestEveryPropertySurvivesAnEntityMerge:
    @pytest.mark.parametrize("prop", OWNS_PROPS)
    def test_owns(self, graph, prop):
        from app.scraper.maintenance import _migrate_entity_edges
        _create_edge(graph, "OWNS", OWNS_PROPS)
        _migrate_entity_edges("dead", "keep")
        r = graph.run_command(
            f"MATCH (a {{id:'keep'}})-[r:OWNS]->(b {{id:'target'}}) "
            f"RETURN r.{prop} AS v")[0]
        assert r.get("v") == _SAMPLE[prop], f"{prop} did not survive the merge"

    @pytest.mark.parametrize("prop", ROLE_PROPS)
    def test_role(self, graph, prop):
        from app.scraper.maintenance import _migrate_entity_edges
        graph.run_command("CREATE (p:Person {id:'boss', full_name:'A Boss'})")
        _create_edge(graph, "HAS_ROLE", ROLE_PROPS, frm="boss", to="dead",
                     from_label="Person")
        _migrate_entity_edges("dead", "keep")
        r = graph.run_command(
            f"MATCH (p {{id:'boss'}})-[r:HAS_ROLE]->(b {{id:'keep'}}) "
            f"RETURN r.{prop} AS v")[0]
        assert r.get("v") == _SAMPLE[prop]

    @pytest.mark.parametrize("prop", RELATED_TO_PROPS)
    def test_related_to(self, graph, prop):
        from app.scraper.maintenance import _migrate_entity_edges
        _create_edge(graph, "RELATED_TO", RELATED_TO_PROPS)
        _migrate_entity_edges("dead", "keep")
        r = graph.run_command(
            f"MATCH (a {{id:'keep'}})-[r:RELATED_TO]->(b {{id:'target'}}) "
            f"RETURN r.{prop} AS v")[0]
        assert r.get("v") == _SAMPLE[prop]


    # findings item 92: the merge's DETACH DELETE took these with the dead node
    @pytest.mark.parametrize("kind,props", [("SUCCEEDED_BY", SUCCEEDED_BY_PROPS),
                                            ("DUAL_LISTED_WITH", DUAL_LISTED_PROPS)])
    def test_succession_and_dual_listing_both_ways(self, graph, kind, props):
        from app.scraper.maintenance import _migrate_entity_edges
        graph.run_command("CREATE (e:Entity {id:'pred', name:'Predecessor'})")
        _create_edge(graph, kind, props)                       # dead → target
        _create_edge(graph, kind, props, frm="pred", to="dead")  # pred → dead
        _create_edge(graph, kind, props, frm="dead", to="keep")  # between the two: dropped
        _migrate_entity_edges("dead", "keep")
        for frm, to in (("keep", "target"), ("pred", "keep")):
            rows = graph.run_command(
                f"MATCH (a {{id:'{frm}'}})-[r:{kind}]->(b {{id:'{to}'}}) "
                f"RETURN {', '.join(f'r.{p} AS {p}' for p in props)}")
            assert len(rows) == 1, (frm, to)
            assert {p: rows[0].get(p) for p in props} == {p: _SAMPLE[p] for p in props}
        assert not graph.run_command(f"MATCH (a {{id:'keep'}})-[r:{kind}]->(b {{id:'keep'}}) RETURN r")
        # a second merge of a twin with the same link does not double it
        graph.run_command("CREATE (e:Entity {id:'dead2', name:'Old Node 2'})")
        _create_edge(graph, kind, props, frm="dead2", to="target")
        _migrate_entity_edges("dead2", "keep")
        assert len(graph.run_command(f"MATCH (a {{id:'keep'}})-[r:{kind}]->(b {{id:'target'}}) RETURN r")) == 1


class TestEveryPropertySurvivesAPersonMerge:
    """The person merge (`merge_person_records`, the one path since findings
    item 125 removed the older `_migrate_person_edges`) carries every property."""

    @pytest.mark.parametrize("prop", OWNS_PROPS)
    def test_owns(self, graph, prop):
        from app.person_merge import merge_person_records
        graph.run_command("CREATE (p:Person {id:'p-dead', full_name:'Dupe'})")
        graph.run_command("CREATE (p:Person {id:'p-keep', full_name:'Real'})")
        _create_edge(graph, "OWNS", OWNS_PROPS, frm="p-dead", from_label="Person")
        merge_person_records("p-keep", "p-dead")
        r = graph.run_command(
            f"MATCH (p {{id:'p-keep'}})-[r:OWNS]->(b {{id:'target'}}) "
            f"RETURN r.{prop} AS v")[0]
        assert r.get("v") == _SAMPLE[prop], f"{prop} stripped by the person merge"

    def test_a_person_keeps_group_membership(self, graph):
        # Lemann, Sicupira and Telles are all Person group members; a person
        # merge used to sever them from their bloc. MEMBER_OF since 2026-10-26,
        # recreated from `MEMBER_OF_PROPS`.
        from app.scraper.edge_schema import MEMBER_OF_PROPS
        from app.person_merge import merge_person_records
        graph.run_command("CREATE (p:Person {id:'p-dead', full_name:'Dupe'})")
        graph.run_command("CREATE (p:Person {id:'p-keep', full_name:'Real'})")
        graph.run_command("CREATE (g:VotingGroup {id:'grp', name:'Voting group · 3 parties', type:'voting_group'})")
        clause = ", ".join(f"{p}: ${p}" for p in MEMBER_OF_PROPS)
        graph.run_command(f"MATCH (a:Person {{id:'p-dead'}}), (g:VotingGroup {{id:'grp'}}) "
                          f"CREATE (a)-[:MEMBER_OF {{{clause}}}]->(g)", {p: _SAMPLE[p] for p in MEMBER_OF_PROPS})
        merge_person_records("p-keep", "p-dead")
        rows = graph.run_command(
            "MATCH (p:Person {id:'p-keep'})-[r:MEMBER_OF]->(g:VotingGroup {id:'grp'}) "
            + "RETURN " + ", ".join(f"r.{p} AS {p}" for p in MEMBER_OF_PROPS))
        assert len(rows) == 1
        for p in MEMBER_OF_PROPS:
            assert rows[0][p] == _SAMPLE[p], f"{p} stripped by the person merge"


class TestClaimsFollowTheSurvivor:
    def test_a_merged_nodes_claims_are_rekeyed(self, graph):
        # A claim's key hashes its endpoints, so this cannot be an UPDATE; the
        # old behaviour left every claim pointing at the dead id, and the
        # merged company showed as uncorroborated however many sources agreed.
        from app.claims import migrate_claims, claim_key
        graph.run_command(
            "CREATE (c:Claim {claim_key:$k, kind:'owns', from_id:'dead', "
            "to_id:'target', source_id:'src-sec', stake_percent:8.05})",
            {"k": claim_key("owns", "dead", "target", "src-sec")})

        moved = migrate_claims("dead", "keep")
        assert moved == 1
        rows = graph.run_command("MATCH (c:Claim) RETURN c.from_id AS f, "
                                 "c.claim_key AS k, c.stake_percent AS st")
        assert len(rows) == 1
        assert rows[0]["f"] == "keep"
        assert rows[0]["k"] == claim_key("owns", "keep", "target", "src-sec")
        assert rows[0]["st"] == 8.05

    def test_an_existing_claim_on_the_survivor_wins(self, graph):
        # Same (kind, pair, source) on both nodes: they describe one assertion,
        # so the merge must end with one claim, not a duplicate pair.
        from app.claims import migrate_claims, claim_key
        for node in ("dead", "keep"):
            graph.run_command(
                "CREATE (c:Claim {claim_key:$k, kind:'owns', from_id:$f, "
                "to_id:'target', source_id:'src-sec'})",
                {"k": claim_key("owns", node, "target", "src-sec"), "f": node})
        migrate_claims("dead", "keep")
        rows = graph.run_command("MATCH (c:Claim) RETURN c.from_id AS f")
        assert [r["f"] for r in rows] == ["keep"]

    def test_the_merge_paths_actually_call_it(self, graph):
        # Direct calls prove migrate_claims works; this proves the merges USE
        # it — the wiring a refactor can silently drop.
        from app.claims import claim_key
        from app.person_merge import merge_person_records
        from app.scraper.maintenance import _migrate_entity_edges
        graph.run_command(
            "CREATE (c:Claim {claim_key:$k, kind:'owns', from_id:'dead', "
            "to_id:'target', source_id:'src-sec'})",
            {"k": claim_key("owns", "dead", "target", "src-sec")})
        _migrate_entity_edges("dead", "keep")
        assert graph.run_command(
            "MATCH (c:Claim) WHERE c.from_id = 'dead' RETURN c") == [], \
            "the entity merge left claims on the dead node"

        graph.run_command("CREATE (p:Person {id:'p-dead', full_name:'D'})")
        graph.run_command("CREATE (p:Person {id:'p-keep', full_name:'K'})")
        graph.run_command(
            "CREATE (c:Claim {claim_key:$k, kind:'owns', from_id:'p-dead', "
            "to_id:'target', source_id:'src-sec'})",
            {"k": claim_key("owns", "p-dead", "target", "src-sec")})
        merge_person_records("p-keep", "p-dead")
        assert graph.run_command(
            "MATCH (c:Claim) WHERE c.from_id = 'p-dead' RETURN c") == [], \
            "the person merge left claims on the dead node"

    def test_corroboration_is_visible_after_a_merge(self, graph):
        # The user-facing consequence: the profile's corroboration count must
        # not reset to zero because the owner was deduplicated.
        from app.claims import migrate_claims, claim_key
        from app.profile import _corroborations_for
        graph.run_command("CREATE (s:Source {id:'src-sec', name:'SEC EDGAR'})")
        graph.run_command("CREATE (s:Source {id:'src-wd', name:'Wikidata'})")
        for src in ("src-sec", "src-wd"):
            graph.run_command(
                "CREATE (c:Claim {claim_key:$k, kind:'owns', from_id:'dead', "
                "to_id:'target', source_id:$s})",
                {"k": claim_key("owns", "dead", "target", src), "s": src})
        migrate_claims("dead", "keep")
        assert sorted(_corroborations_for("target")[("keep", "target", "owns")]) == \
            ["SEC EDGAR", "Wikidata"]


def test_a_reconfirmed_sec_edge_recovers_from_stale(graph):
    # `_upsert_owns_sec` refreshed the edge but never cleared `stale`; its
    # Wikidata sibling does, with a comment explaining why. A re-confirmed
    # register edge stayed dimmed forever.
    from app.scraper.sec_writer import _upsert_owns_sec
    graph.run_command(
        "MATCH (a {id:'dead'}), (b {id:'target'}) CREATE (a)-[:OWNS "
        "{source_id:'src-sec', stale:true, stake_percent:5.0}]->(b)")
    _upsert_owns_sec("dead", "target", "src-sec", "minority", "2026-08-01", 5.1)
    r = graph.run_command(
        "MATCH (a {id:'dead'})-[r:OWNS]->(b {id:'target'}) RETURN r.stale AS s")[0]
    assert r["s"] is False
