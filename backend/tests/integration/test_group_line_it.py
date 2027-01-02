"""A 13D filing group among a company's owners (findings item 394), as the
endpoints serve it from a real ArcadeDB: what its parties hold together in both
readings, each of them and what they control counted in it, every joint filing
once, and what is known of it on a past date. DaVita's owners, simplified."""
import pytest

from app.routers.search import get_full_profile, get_person_profile

pytestmark = pytest.mark.integration

URL = "https://www.sec.gov/Archives/edgar/data/{}/000119312526100001/0001193125-26-100001-index.htm"
#: holder → what its line says; Berkshire's own and its group's are one statement, read on either side
HOLDERS = {
    "grp": {"bloc_percent": 45.0, "voting_shares": 31_000_000.0, "shares": 31_000_000.0, "filing_type": "13D/A", "since": "2013-08-20",
            "source_date": "2026-02-07", "event_date": "2026-02-05", "source_url": URL.format(927066)},
    "brk": {"stake_percent": 45.0, "shares": 31_000_000.0, "filing_type": "13D/A", "since": "2013-08-20",
            "source_date": "2026-02-07", "event_date": "2026-02-05", "source_url": URL.format(1067983)},
    "cap": {"stake_percent": 6.0, "filing_type": "13G/A"},
    "buffett": {"filing_type": "Form 4"},                                # a party that states no figure of its own
    "sub": {"stake_percent": 2.0, "filing_type": "Form 4"},              # a company a party controls
}


def _owns(it_db, holder, company, label="Entity", **props):
    bag = {"source_id": "sec-edgar", "share_class": "Common Stock", **props}
    it_db.run_command(f"MATCH (o:{label} {{id: $o}}), (e:Entity {{id: $e}}) CREATE (o)-[:OWNS {{"
                      + ", ".join(f"{k}: ${k}" for k in bag) + "}]->(e)", {"o": holder, "e": company, **bag})


def _seed(it_db, kind="joint_filing", **changed):
    it_db.run_command("CREATE (:Entity {id: 'dva', name: 'DaVita Inc.', type: 'company'})")
    for eid in ("brk", "cap", "sub"):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{eid}', type: 'company'}})")
    it_db.run_command("CREATE (:Person {id: 'buffett', full_name: 'Warren E. Buffett'})")
    it_db.run_command(f"CREATE (:VotingGroup {{id: 'grp', name: 'Joint filing', type: 'voting_group', kind: '{kind}'}})")
    for label, party in (("Entity", "brk"), ("Person", "buffett")):
        it_db.run_command(f"MATCH (m:{label} {{id: '{party}'}}), (g:VotingGroup {{id: 'grp'}}) CREATE (m)-[:MEMBER_OF {{source_id: 'sec-edgar'}}]->(g)")
    for holder, props in HOLDERS.items():
        label = {"grp": "VotingGroup", "buffett": "Person"}.get(holder, "Entity")
        _owns(it_db, holder, "dva", label, **{**props, **changed.get(holder, {})})
    _owns(it_db, "buffett", "sub", "Person", stake_percent=80.0, filing_type="13G")


def _lines(profile) -> dict:
    return {o["owner"]["id"]: o["relationship"] for o in profile["owners"]}


def _sums(profile, view="ownership") -> tuple:
    s = profile["ownership"]["views"][view]
    return s["disclosed_pct"], s["free_float_pct"], s["unknown_owners"], [c["owner"] for c in s["counted_in"]]


def test_a_joint_filing_is_one_line_and_its_parties_are_counted_in_it(it_db):
    _seed(it_db)
    p = get_full_profile("dva")
    lines = _lines(p)
    assert set(lines) == {"grp", "cap", "buffett", "sub"} and p["counts"]["owners"] == 4          # without Berkshire's own
    assert lines["grp"]["views"] == {"ownership": {"pct": 45.0, "basis": "filed", "type": "controlling"},
                                     "voting": {"pct": 45.0, "basis": "bloc", "type": "controlling"}}
    for view in ("ownership", "voting"):
        assert _sums(p, view) == (51.0, 49.0, 0, ["buffett", "sub"]), view
    # the sum of the filings stands where clients of before the readings look for it
    assert (p["ownership"]["disclosed_pct"], p["ownership"]["unknown_owners"]) == (53.0, 2)


def test_who_agreed_on_their_votes_keeps_a_line_beside_the_groups(it_db):
    _seed(it_db, kind="voting_pact")
    p = get_full_profile("dva")
    assert set(_lines(p)) == set(HOLDERS) and p["counts"]["owners"] == 5
    assert _sums(p) == (51.0, 49.0, 0, ["brk", "buffett", "sub"])


def test_a_party_that_has_left_is_a_holder_of_its_own(it_db):
    _seed(it_db, sub={"stake_percent": None})
    it_db.run_command("MATCH (:Person)-[r:MEMBER_OF]->(:VotingGroup) SET r.until = '2026-02-07'")
    assert _sums(get_full_profile("dva")) == (51.0, None, 2, [])


def test_shares_the_parties_only_vote_are_not_owned(it_db):
    _seed(it_db, grp={"shares": 24_800_000.0})
    p = get_full_profile("dva")
    assert [_lines(p)["grp"]["views"][v]["pct"] for v in ("ownership", "voting")] == [36.0, 45.0]
    assert (_sums(p)[0], _sums(p, "voting")[0]) == (42.0, 51.0)


def test_every_page_says_what_the_group_holds(it_db):
    """Its own page, a member's — company or person — and the tree the graph draws from it."""
    from app.subsidiary_tree import subsidiary_tree_of
    _seed(it_db, grp={"shares": 24_800_000.0})
    member, person = get_full_profile("brk"), get_person_profile("buffett")
    for views in (get_full_profile("grp")["subsidiaries"][0]["relationship"]["views"], member["voting_groups"][0]["holds"][0]["relationship"]["views"],
                  person["voting_groups"][0]["holds"][0]["relationship"]["views"], subsidiary_tree_of("grp")["edges"][0]["relationship"]["views"]):
        assert (views["ownership"]["pct"], views["ownership"]["type"], views["voting"]["pct"]) == (36.0, "controlling", 45.0)
    # … and the holder's own page what it states for itself
    [held] = [s["relationship"] for s in member["subsidiaries"] if s["entity"]["id"] == "dva"]
    assert held["views"]["ownership"]["pct"] == 45.0
    assert subsidiary_tree_of("buffett") is None
    edge = next(e for e in subsidiary_tree_of("brk")["edges"] if e["to_id"] == "dva")
    assert edge["relationship"]["views"]["ownership"]["pct"] == 45.0


def test_who_states_the_blocs_figure_alone_owns_nothing_by_it(it_db):
    """BRC at AB InBev: 52.3 % of the votes with eight others, and no word of which shares are its own."""
    from app.subsidiary_tree import subsidiary_tree_of
    from app.timeline import ownership_history_of
    _seed(it_db, kind="voting_pact", brk={"stake_percent": None, "bloc_percent": 45.0})
    edge = next(e for e in subsidiary_tree_of("brk")["edges"] if e["to_id"] == "dva")
    for line in (_lines(get_full_profile("dva"))["brk"], get_full_profile("brk")["subsidiaries"][0]["relationship"], edge["relationship"]):
        assert (line["views"]["ownership"]["pct"], line["views"]["voting"]["pct"]) == (None, 45.0)
    [told] = [e for e in ownership_history_of("brk")[0] if e["kind"] == "ownership_out"]
    assert (told["party"]["id"], told["stake_percent"]) == ("dva", None)
    # … and below what a group holds a company's holding is a company's
    it_db.run_command("CREATE (:Entity {id: 'below', name: 'below', type: 'company'})")
    _owns(it_db, "dva", "below", bloc_percent=30.0, filing_type="13D")
    shown = {e["to_id"]: e["relationship"]["views"]["ownership"]["pct"] for e in subsidiary_tree_of("grp")["edges"]}
    assert shown == {"dva": 45.0, "below": None}


def test_the_class_it_is_of_is_named_on_the_members_page_too(it_db):
    _seed(it_db, grp={"share_class": "Class B Common Stock"})
    it_db.run_command("MATCH (e:Entity {id: 'dva'}) SET e.share_classes = 2")
    for views in (get_full_profile("brk")["voting_groups"][0]["holds"][0]["relationship"]["views"],
                  get_full_profile("grp")["subsidiaries"][0]["relationship"]["views"]):
        assert views["ownership"]["of_class"] == {"name": "Class B"} and views["voting"]["pct"] is None


def test_on_a_past_date_it_says_what_was_stated_then(it_db):
    """Divided since by a newer share total, and filed for the first time on 7 February 2026."""
    _seed(it_db, grp={"bloc_percent": 47.5, "filed_stake_percent": 45.0, "denominator_date": "2026-10-30"})

    def on(day):
        p, own = get_full_profile("dva", as_of=day), get_full_profile("grp", as_of=day)["subsidiaries"][0]["relationship"]
        line = _lines(p)["grp"]
        assert line["views"] == own["views"] and line.get("stake_as_of") == own.get("stake_as_of")
        return line["views"]["ownership"]["pct"], line["views"]["voting"]["pct"], line.get("stake_as_of"), "brk" in _lines(p)
    assert on(None) == (47.5, 47.5, None, False)
    assert on("2026-12-01") == (47.5, 47.5, "2026-10-30", False)
    assert on("2026-03-01") == (45.0, 45.0, "2026-02-05", False)
    # nobody knows what its older statements said, and Berkshire's own line stays where the group's has no figure
    assert on("2026-02-01") == (None, None, None, True)
    # a single holder has a series, and without one the number it has always had
    own = get_full_profile("brk", as_of="2026-03-01")["subsidiaries"][0]["relationship"]
    assert (own["stake_percent"], own.get("stake_as_of")) == (45.0, None)
    # a share of the whole company is worked out by today's count of it
    it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) SET r.company_percent = 30.0")
    assert [on(day)[0] for day in (None, "2026-12-01", "2026-03-01", "2026-02-01")] == [30.0, 47.5, 45.0, None]


def test_the_largest_holders_come_first_a_group_among_them(it_db):
    """SpaceX has more holders than a page lists: whom it leaves out are the smallest."""
    from app import profile
    _seed(it_db, brk={"source_url": None})
    assert [o["owner"]["id"] for o in profile.of_company("dva", limit=2)["owners"]] == ["grp", "brk"]
    it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) SET r.bloc_percent = 20.0")
    assert [o["owner"]["id"] for o in profile.of_company("dva", limit=2)["owners"]] == ["brk", "grp"]


def test_who_controls_an_owner_is_asked_of_the_parties_too(it_db):
    from app.ownership_summary import _controls_among
    _seed(it_db)
    assert _controls_among(["grp", "cap", "sub"]) == {}
    assert _controls_among(["grp", "cap", "sub"], {"brk", "buffett"}) == {"sub": {"buffett"}}
    assert _controls_among(["sub"], ["buffett", None]) == {"sub": {"buffett"}}       # one owner, and a group's party
    assert _controls_among([], ["buffett"]) == _controls_among(["sub"]) == {}
    # so a party without a line of its own counts what it controls into the group
    it_db.run_command("MATCH (:Person)-[r:OWNS]->(:Entity {id: 'dva'}) DELETE r")
    assert _sums(get_full_profile("dva")) == (51.0, 49.0, 0, ["sub"])


def test_the_timeline_tells_of_a_joint_filing_once(it_db):
    from app.timeline import ownership_history_of

    def told(node="dva", kind="ownership_in"):
        return {(e["party"]["id"], e["stake_percent"], e["ownership_type"], e["active"]) for e in ownership_history_of(node)[0] if e["kind"] == kind}
    _seed(it_db, grp={"shares": 24_800_000.0, "ownership_type": "controlling"})
    others = {("cap", 6.0, None, True), ("buffett", None, None, True), ("sub", 2.0, None, True)}
    assert told() == {("grp", 36.0, "controlling", True), *others}
    assert told("grp", "ownership_out") == {("dva", 36.0, "controlling", True)}
    assert told("brk", "ownership_out") == {("dva", 45.0, None, True)}                  # the holder's own timeline keeps its line
    # one of the two has ended: both are told
    it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) SET r.until = '2026-05-04'")
    assert told() == {("grp", 36.0, "controlling", False), ("brk", 45.0, None, True), *others}
    it_db.run_command("MATCH (:Entity {id: 'brk'})-[r:OWNS]->(:Entity) SET r.until = '2026-05-04'")
    assert told() == {("grp", 36.0, "controlling", False), *others}


def test_who_files_stands_for_itself_where_the_groups_line_is_hidden(it_db):
    """A moderator has hidden the group's holding: the statement is still told of, once."""
    from app.timeline import ownership_history_of
    _seed(it_db)
    it_db.run_command("CREATE (:Suppression {id: 's', target_kind: 'owns', from_id: 'grp', to_id: 'dva', role: ''})")
    assert set(_lines(get_full_profile("dva"))) == {"brk", "cap", "buffett", "sub"}
    told = {e["party"]["id"] for e in ownership_history_of("dva")[0] if e["kind"] == "ownership_in"}
    assert told == {"brk", "cap", "buffett", "sub"}


def test_the_plain_list_of_owners_has_it_once(it_db):
    from app.routers.relationships import owners_of
    _seed(it_db)
    assert {o["owner"]["id"] for o in owners_of("dva")[0]} == {"grp", "cap", "buffett", "sub"}


def test_the_export_names_who_files_in_its_claims(it_db):
    """Its own line is not among the owners, its claim is among the claims."""
    from app.timeline import nodes_by_id
    _seed(it_db)
    found = nodes_by_id({"brk", "buffett", "grp", "nobody", None})
    assert {i: n.get("name") or n.get("full_name") for i, n in found.items()} == {
        "brk": "brk", "buffett": "Warren E. Buffett", "grp": "Joint filing"}
    assert nodes_by_id({None}) == nodes_by_id(set()) == {}
