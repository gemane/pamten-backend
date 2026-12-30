"""
Real-ArcadeDB integration test for the trusted-peer federation foundation:
export → import round-trip (reconciled on external ids), and the peer registry.

Skipped unless ARCADEDB_IT_URL is set — see conftest.py.
"""
import pytest

pytestmark = pytest.mark.integration


def test_export_import_roundtrip(it_db):
    from app.routers.federation import build_export, import_snapshot

    it_db.run_command("CREATE (:Entity {id:'e1', name:'Alpha Corp', name_normalized:'alpha corp', type:'company', wikidata_id:'Q100'})")
    it_db.run_command("CREATE (:Entity {id:'e2', name:'Beta Holding', name_normalized:'beta holding', type:'holding', wikidata_id:'Q200'})")
    it_db.run_command("CREATE (:Person {id:'p1', full_name:'Jane Owner', wikidata_id:'Q300'})")
    it_db.run_command("MATCH (a:Entity{id:'e2'}),(b:Entity{id:'e1'}) CREATE (a)-[:OWNS {stake_percent:55.0, ownership_type:'majority'}]->(b)")
    it_db.run_command("MATCH (a:Person{id:'p1'}),(b:Entity{id:'e1'}) CREATE (a)-[:OWNS {stake_percent:5.0, ownership_type:'minority'}]->(b)")

    snap = build_export()
    assert snap["format"] == "owlgraph-federation"
    assert {e["name"] for e in snap["entities"]} >= {"Alpha Corp", "Beta Holding"}
    assert any(p["full_name"] == "Jane Owner" for p in snap["persons"])
    assert len(snap["ownerships"]) == 2

    # Wipe the graph and re-import — simulates a peer that had none of this data.
    it_db.run_command("MATCH (e:Entity) DETACH DELETE e")
    it_db.run_command("MATCH (p:Person) DETACH DELETE p")

    counts = import_snapshot(snap, source_name="Peer: Test", credibility=70)
    assert counts["entities"] == 2
    assert counts["persons"] == 1
    assert counts["ownerships"] == 2

    # Reconciled on QID; the ownership now carries the peer's Source.
    assert it_db.run_command("MATCH (e:Entity {wikidata_id:'Q100'}) RETURN e.name AS n")[0]["n"] == "Alpha Corp"
    peer_src = it_db.run_command("MATCH (s:Source {name:'Peer: Test'}) RETURN s.id AS id")[0]["id"]
    edge = it_db.run_command(
        "MATCH (:Person{wikidata_id:'Q300'})-[r:OWNS]->(:Entity{wikidata_id:'Q100'}) "
        "RETURN r.stake_percent AS s, r.source_id AS sid")[0]
    assert edge["s"] == 5.0
    assert edge["sid"] == peer_src


def test_import_reconciles_on_external_id_no_duplicate(it_db):
    from app.routers.federation import import_snapshot
    it_db.run_command("CREATE (:Entity {id:'x', name:'Gamma Inc', name_normalized:'gamma inc', type:'company', wikidata_id:'Q900'})")

    snap = {"format": "owlgraph-federation", "version": 1, "persons": [], "ownerships": [],
            "entities": [{"name": "Gamma Incorporated", "type": "company", "wikidata_id": "Q900"}]}
    import_snapshot(snap, "Peer: T", 60)

    n = it_db.run_command("MATCH (e:Entity {wikidata_id:'Q900'}) RETURN count(e) AS c")[0]["c"]
    assert n == 1   # matched on QID, not duplicated by the different name spelling


def test_a_name_alone_finds_the_company_of_its_country(it_db):
    """Several companies share a name's key, its legal form dropped; the first
    the database answered with was taken, wherever it is (findings item 430)."""
    from app.routers.federation import import_snapshot
    for node_id, name, country in (("nl", "Delta B.V.", "NL"), ("mx", "Delta S.A.", "MX")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $name, name_normalized: 'delta', search_text: $name, "
                          "type: 'company', country: $country})", {"id": node_id, "name": name, "country": country})
    snap = {"format": "owlgraph-federation", "version": 1, "persons": [], "ownerships": [],
            "entities": [{"name": "Delta", "type": "company", "country": "MX", "sec_cik": "0000000001"},
                         {"name": "Delta", "type": "company", "country": "BR", "lei_id": "BR"}]}
    import_snapshot(snap, "Peer: T", 60)
    rows = it_db.run_command("MATCH (e:Entity) RETURN e.id AS id, e.country AS country, e.lei_id AS lei")
    assert {r["id"] for r in rows if r["country"] != "BR"} == {"nl", "mx"}
    assert [r["lei"] for r in rows if r["country"] == "BR"] == ["BR"]          # in neither country: its own


def test_status_counts(it_db, monkeypatch):
    from app.config import settings
    from app.routers.federation import federation_status
    from app.routers import federation
    monkeypatch.setattr(settings, "FEDERATION_ENABLED", True)
    monkeypatch.setattr(federation, "FEDERATION_ON_HOLD", False)   # parked, not deleted
    it_db.run_command("CREATE (:Entity {id:'e1', name:'A', name_normalized:'a', type:'company'})")
    it_db.run_command("CREATE (:Entity {id:'e2', name:'B', name_normalized:'b', type:'company'})")
    it_db.run_command("CREATE (:Person {id:'p1', full_name:'P'})")
    it_db.run_command("MATCH (a:Person{id:'p1'}),(b:Entity{id:'e1'}) CREATE (a)-[:OWNS {}]->(b)")

    st = federation_status(_={"role": "contributor"})
    assert st == {"enabled": True, "entities": 2, "persons": 1, "ownerships": 1}


def test_signed_export_verifies_and_attributes(it_db, monkeypatch):
    from app.config import settings
    from app import federation_keys
    from app.routers.federation import export_snapshot, import_snapshot
    from app.routers import federation

    priv, pub = federation_keys.generate_keypair()
    monkeypatch.setattr(settings, "FEDERATION_ENABLED", True)
    monkeypatch.setattr(federation, "FEDERATION_ON_HOLD", False)   # parked, not deleted
    monkeypatch.setattr(settings, "FEDERATION_SIGNING_KEY", priv)

    it_db.run_command("CREATE (:Entity {id:'e1', name:'Signed Co', name_normalized:'signed co', type:'company', wikidata_id:'Q77'})")

    snap = export_snapshot(_={"role": "contributor"})
    assert snap["algorithm"] == "ed25519"
    assert snap["key_id"] == federation_keys.fingerprint(pub)
    assert federation_keys.verify(snap, pub) is True             # signature is valid

    import_snapshot(snap, source_name="Peer: Signed", credibility=80,
                    verified=True, key_id=snap["key_id"])
    src = it_db.run_command(
        "MATCH (s:Source {name:'Peer: Signed'}) RETURN s.verified AS v, s.key_id AS k")[0]
    assert src["v"] is True
    assert src["k"] == snap["key_id"]


def test_peer_registry(it_db, monkeypatch):
    from app.config import settings
    from app.routers.federation import add_peer, list_peers, remove_peer
    from app.routers import federation
    from app.models.federation import PeerCreate
    monkeypatch.setattr(settings, "FEDERATION_ENABLED", True)
    monkeypatch.setattr(federation, "FEDERATION_ON_HOLD", False)   # parked, not deleted
    admin = {"role": "admin"}

    out = add_peer(PeerCreate(name="Peer One", base_url="https://peer.example.com/", auth_token="secret"), _=admin)
    pid = out["id"]

    row = next(p for p in list_peers(_=admin)["peers"] if p["id"] == pid)
    assert row["base_url"] == "https://peer.example.com"   # trailing slash stripped
    assert row["has_token"] is True
    assert "auth_token" not in row                          # token never returned

    remove_peer(pid, _=admin)
    assert all(p["id"] != pid for p in list_peers(_=admin)["peers"])


# ── What an import must leave behind (PR: claims & federation completeness) ──
# Federated nodes used to be created without `search_text`, so a peer's company
# existed but could never be FOUND; federated edges carried no credibility_score
# (mark_stale read COALESCE(cred, 0) → community tier) and no last_scraped_at
# (→ never judged stale), and asserted no claim (→ never corroborated anything).

_SNAP = {
    "format": "owlgraph-federation", "version": 1,
    "entities": [
        {"name": "Peer Parent AG", "type": "company", "wikidata_id": "Q7001"},
        {"name": "Peer Child GmbH", "type": "company", "wikidata_id": "Q7002"},
    ],
    "persons": [{"full_name": "Petra Peer", "wikidata_id": "Q7003"}],
    "ownerships": [{
        "owner": {"name": "Peer Parent AG", "wikidata_id": "Q7001"},
        "owned": {"name": "Peer Child GmbH", "wikidata_id": "Q7002"},
        "stake_percent": 61.0, "ownership_type": "majority",
        "source_url": "https://peer.example.com/company/7002",
        "source_date": "2026-08-01",
    }],
}


def test_imported_nodes_are_searchable(it_db):
    from app.routers.federation import import_snapshot
    import_snapshot(_SNAP, source_name="Peer: Complete", credibility=70)
    ent = it_db.run_command(
        "MATCH (e:Entity {wikidata_id:'Q7001'}) "
        "RETURN e.search_text AS st, e.is_nominee AS nom, e.name_credibility AS nc")[0]
    assert ent["st"] == "Peer Parent AG"
    assert ent["nom"] is False
    assert ent["nc"] == 70, "name_credibility carries the peer's configured trust"
    person = it_db.run_command(
        "MATCH (p:Person {wikidata_id:'Q7003'}) RETURN p.search_text AS st")[0]
    assert person["st"] == "Petra Peer"


def test_imported_edge_carries_tier_and_freshness(it_db):
    from app.routers.federation import import_snapshot
    import_snapshot(_SNAP, source_name="Peer: Complete", credibility=70)
    edge = it_db.run_command(
        "MATCH (:Entity {wikidata_id:'Q7001'})-[r:OWNS]->(:Entity {wikidata_id:'Q7002'}) "
        "RETURN r.credibility_score AS cred, r.last_scraped_at AS seen")[0]
    assert edge["cred"] == 70
    assert edge["seen"] is not None, "an edge with no last_scraped_at can never go stale"


def test_import_records_the_peers_claim(it_db):
    from app.claims import claims_for
    from app.routers.federation import import_snapshot
    import_snapshot(_SNAP, source_name="Peer: Complete", credibility=70)
    oid = it_db.run_command(
        "MATCH (e:Entity {wikidata_id:'Q7001'}) RETURN e.id AS id")[0]["id"]
    tid = it_db.run_command(
        "MATCH (e:Entity {wikidata_id:'Q7002'}) RETURN e.id AS id")[0]["id"]
    rows = claims_for(from_id=oid, to_id=tid)
    assert len(rows) == 1
    assert rows[0]["stake_percent"] == 61.0
    assert rows[0]["credibility_score"] == 70

    # A re-import is the peer re-asserting, not a second assertion.
    import_snapshot(_SNAP, source_name="Peer: Complete", credibility=70)
    assert len(claims_for(from_id=oid, to_id=tid)) == 1


def test_how_an_answer_was_read_travels_with_it(it_db):
    """The grade, and the model that read it, where one did: on the export, the peer's edge and the peer's claim."""
    from app.claims import claims_for
    from app.routers.federation import build_export, import_snapshot
    it_db.run_command("CREATE (:Entity {id:'a', name:'Alpha Trust', type:'company', wikidata_id:'Q7101'})")
    it_db.run_command("CREATE (:Entity {id:'b', name:'Beta Corp', type:'company', wikidata_id:'Q7102'})")
    it_db.run_command("MATCH (a:Entity {id:'a'}), (b:Entity {id:'b'}) CREATE (a)-[:OWNS {stake_percent: 14.36, "
                      "ownership_type: 'minority', read_from: 'table', read_by_model: 'claude-opus-5-6'}]->(b)")
    snap = build_export()
    it_db.run_command("MATCH (e:Entity) DETACH DELETE e")
    import_snapshot(snap, "Peer: Reader", 70)
    edge = it_db.run_command("MATCH (a:Entity {wikidata_id:'Q7101'})-[r:OWNS]->(b:Entity {wikidata_id:'Q7102'}) RETURN "
                             "a.id AS a, b.id AS b, r.read_from AS rf, r.read_by_model AS rm")[0]
    [claim] = claims_for(from_id=edge["a"], to_id=edge["b"])
    assert (edge["rf"], edge["rm"]) == (claim["read_from"], claim["read_by_model"]) == ("table", "claude-opus-5-6")


def test_register_id_reconciles_across_the_federation(it_db):
    """Round-trip: a company whose ONLY identifier is its register number must
    come back as the same node, not a duplicate — and the created node must
    carry the id so the next snapshot still reconciles."""
    from app.routers.federation import build_export, import_snapshot

    it_db.run_command("CREATE (:Entity {id:'e1', name:'Registro SA', "
                      "name_normalized:'registro sa', type:'company', "
                      "register_id:'RA000440:155692169'})")
    snap = build_export()
    assert any(e.get("register_id") == "RA000440:155692169" for e in snap["entities"])

    # Same-graph import simulates the peer already holding the company.
    counts = import_snapshot(snap, source_name="Peer: Reg", credibility=70)
    n = it_db.run_command(
        "MATCH (e:Entity) WHERE e.register_id = 'RA000440:155692169' RETURN count(e) AS n")
    assert n[0]["n"] == 1, f"duplicate created despite shared register_id ({counts})"

    # And a fresh graph must CREATE the node carrying the id.
    it_db.run_command("MATCH (e:Entity) DETACH DELETE e")
    import_snapshot(snap, source_name="Peer: Reg", credibility=70)
    row = it_db.run_command(
        "MATCH (e:Entity {name:'Registro SA'}) RETURN e.register_id AS rid")[0]
    assert row["rid"] == "RA000440:155692169"
