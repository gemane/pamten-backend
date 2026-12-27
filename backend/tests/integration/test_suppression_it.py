"""
Real-ArcadeDB test for Phase-B suppression: suppressing an edge flag deletes the
edge, resolves the flag, and hides the edge from reads — and it stays hidden even
after a re-scrape recreates it (read-time enforcement). Un-suppress restores it.
"""
import pytest

from app.routers import flags, search

pytestmark = pytest.mark.integration


def _owns(it_db):
    it_db.run_command("MATCH (o:Entity {id:'O'}), (t:Entity {id:'T'}) "
                      "CREATE (o)-[:OWNS {until:null, source_id:'s'}]->(t)")


def test_suppress_hides_edge_and_survives_rescrape(it_db):
    it_db.run_command("CREATE (e:Entity {id:'T', name:'Target', type:'company'})")
    it_db.run_command("CREATE (e:Entity {id:'O', name:'Owner Co', type:'company'})")
    _owns(it_db)
    it_db.run_command(
        "CREATE (f:Flag {id:'flg', target_kind:'owns', from_id:'O', to_id:'T', role:'', "
        "category:'wrong-owner', status:'open', reporter_kind:'anon', reporter_id:'', "
        "reporter_fp:'x', note:'', node_id:'', created_at:'2026', updated_at:'2026'})")

    # Owner shows before suppression.
    assert any(o["owner"]["id"] == "O" for o in search.get_full_profile("T")["owners"])

    res = flags.suppress_flag("flg", _=None)
    assert res["status"] == "suppressed"
    sup_id = res["id"]

    # The edge is deleted and the flag is resolved.
    n = it_db.run_command("MATCH (:Entity {id:'O'})-[r:OWNS]->(:Entity {id:'T'}) RETURN count(r) AS n")
    assert n[0]["n"] == 0
    st = it_db.run_command("MATCH (f:Flag {id:'flg'}) RETURN f.status AS s")
    assert st[0]["s"] == "resolved"

    # Hidden from the profile.
    assert search.get_full_profile("T")["owners"] == []

    # A re-scrape recreates the edge — still hidden (read-time filter).
    _owns(it_db)
    assert search.get_full_profile("T")["owners"] == []
    # ...and from /relationships/owners too. Call the plain core, not the route:
    # the route takes a Response (for the truncation header) that only FastAPI
    # supplies. It returns (owners, truncated).
    from app.routers.relationships import owners_of
    assert owners_of("T")[0] == []

    # Un-suppress → the owner reappears.
    flags.remove_suppression(sup_id, _=None)
    assert any(o["owner"]["id"] == "O" for o in search.get_full_profile("T")["owners"])


@pytest.mark.parametrize("label, edge, kind, role", [
    ("Person", "OWNS", "owns", ""), ("VotingGroup", "OWNS", "owns", ""), ("Entity", "OWNS", "owns", ""),
    ("Person", "HAS_ROLE", "role", "Director")])
def test_the_edge_goes_whatever_kind_the_holder_is_and_its_neighbours_stay(it_db, label, edge, kind, role):
    """Each end is found under its own type (findings item 413: without it the
    delete read every node of the graph) — so the type has to be the right one."""
    it_db.run_command("CREATE (:Entity {id:'T', name:'Target', type:'company'})")
    it_db.run_command(f"CREATE (:{label} {{id:'H', name:'Holder', full_name:'Holder'}})")
    it_db.run_command("CREATE (:Person {id:'other', full_name:'Another'})")
    for holder, holder_label, name, until in (("H", label, role or None, None), ("H", label, role or None, "2020-01-01"),
                                              ("H", label, "Chairman", None), ("other", "Person", role or None, None)):
        if edge == "OWNS" and name == "Chairman":
            continue
        it_db.run_command(f"MATCH (h:{holder_label} {{id: $h}}), (t:Entity {{id: 'T'}}) "
                          f"CREATE (h)-[:{edge} {{role: $role, until: $until, source_id: 's'}}]->(t)",
                          {"h": holder, "role": name, "until": until})
    it_db.run_command(
        "CREATE (:Flag {id:'flg', target_kind: $kind, from_id:'H', to_id:'T', role: $role, category:'wrong-owner', status:'open', "
        "reporter_kind:'anon', reporter_id:'', reporter_fp:'x', note:'', node_id:'', created_at:'2026', updated_at:'2026'})",
        {"kind": kind, "role": role})

    flags.suppress_flag("flg", _=None)

    left = {(r["h"], r["role"], r["until"]) for r in it_db.run_query(
        f"MATCH (h)-[r:{edge}]->(t:Entity) RETURN h.id AS h, r.role AS role, r.until AS until")}
    kept = {("H", role or None, "2020-01-01"), ("other", role or None, None)}
    assert left == (kept if edge == "OWNS" else kept | {("H", "Chairman", None)})


def test_suppress_is_idempotent_by_natural_key(it_db):
    it_db.run_command("CREATE (e:Entity {id:'E2', name:'E2', type:'company'})")
    it_db.run_command("CREATE (e:Entity {id:'O2', name:'O2', type:'company'})")
    it_db.run_command("MATCH (o:Entity {id:'O2'}), (t:Entity {id:'E2'}) "
                      "CREATE (o)-[:OWNS {until:null}]->(t)")
    for fid in ("g1", "g2"):
        it_db.run_command(
            f"CREATE (f:Flag {{id:'{fid}', target_kind:'owns', from_id:'O2', to_id:'E2', role:'', "
            f"category:'wrong-owner', status:'open', reporter_kind:'anon', reporter_id:'', "
            f"reporter_fp:'y', note:'', node_id:'', created_at:'2026', updated_at:'2026'}})")

    flags.suppress_flag("g1", _=None)
    flags.suppress_flag("g2", _=None)   # same edge → no second Suppression row

    rows = it_db.run_command("MATCH (s:Suppression) WHERE s.from_id='O2' AND s.to_id='E2' RETURN count(s) AS n")
    assert rows[0]["n"] == 1
