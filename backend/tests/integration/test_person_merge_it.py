"""
Real-ArcadeDB integration test for merging duplicate persons: the duplicate's
relationships (with their edge properties) must move onto the kept person, blank
bio fields must backfill, and the duplicate must be gone. Exercises the
CREATE ... SET nr += properties(r) / DETACH DELETE Cypher the mocks can't check.

Skipped unless ARCADEDB_IT_URL is set — see conftest.py.
"""
import pytest

pytestmark = pytest.mark.integration


def test_merge_rehomes_edges_and_backfills_then_deletes_dup(it_db):
    from app.routers.persons import merge_persons
    from app.routers.search import get_person_profile
    from app.models.person import PersonMergeRequest

    # keep = canonical (Wikidata) with a wikidata_id but no edges.
    it_db.run_command("CREATE (:Person {id:'keep', full_name:'Larry Page', wikidata_id:'Q4934', description:''})")
    # dup = SEC artifact: no wikidata_id, but holds the real ownership fact.
    it_db.run_command("CREATE (:Person {id:'dup', full_name:'Page Lawrence', description:'SEC filer'})")
    it_db.run_command("CREATE (:Entity {id:'alphabet', name:'Alphabet Inc.', type:'company'})")
    it_db.run_command("MATCH (p:Person {id:'dup'}), (e:Entity {id:'alphabet'}) "
                      "CREATE (p)-[:OWNS {stake_percent: 6.12, ownership_type:'minority'}]->(e)")

    merge_persons(PersonMergeRequest(keep_id="keep", dup_id="dup"), _={"role": "contributor"})

    # The duplicate is gone.
    assert it_db.run_command("MATCH (p:Person {id:'dup'}) RETURN p.id AS id") == []

    # The ownership fact now hangs off the kept person, with its stake preserved.
    prof = get_person_profile("keep")
    holdings = {(h["entity"]["name"], h["relationship"]["stake_percent"]) for h in prof["holdings"]}
    assert ("Alphabet Inc.", 6.12) in holdings

    # Blank bio field backfilled from the dup; wikidata_id retained; the dup's
    # name is captured as an alias so the kept person stays findable by it.
    keep = it_db.run_command("MATCH (p:Person {id:'keep'}) RETURN p.wikidata_id AS w, p.description AS d, p.aliases AS a")[0]
    assert keep["w"] == "Q4934"
    assert keep["d"] == "SEC filer"     # keep's blank description filled from dup
    assert "Page Lawrence" in (keep["a"] or [])   # dup's name is now an alias
    assert "Larry Page" not in (keep["a"] or [])  # not the kept person's own name


def test_merge_folds_onto_existing_edge_and_backfills_stake(it_db):
    """keep already owns the company (blank stake); dup owns it with a real stake.
    Merge must fold onto the single existing edge and backfill the stake — not
    create a duplicate. (This is the shape used to repair a bad earlier merge.)"""
    from app.routers.persons import merge_persons
    from app.routers.search import get_person_profile
    from app.models.person import PersonMergeRequest

    it_db.run_command("CREATE (:Person {id:'keep', full_name:'Larry Page'})")
    it_db.run_command("CREATE (:Person {id:'dup',  full_name:'Page Lawrence'})")
    it_db.run_command("CREATE (:Entity {id:'alphabet', name:'Alphabet Inc.', type:'company'})")
    it_db.run_command("MATCH (p:Person {id:'keep'}), (e:Entity {id:'alphabet'}) CREATE (p)-[:OWNS {}]->(e)")           # blank
    it_db.run_command("MATCH (p:Person {id:'dup'}),  (e:Entity {id:'alphabet'}) CREATE (p)-[:OWNS {stake_percent: 6.12, ownership_type:'minority'}]->(e)")

    merge_persons(PersonMergeRequest(keep_id="keep", dup_id="dup"), _={"role": "contributor"})

    holdings = get_person_profile("keep")["holdings"]
    assert len(holdings) == 1                                   # folded, not duplicated
    assert holdings[0]["relationship"]["stake_percent"] == 6.12  # blank backfilled
    assert holdings[0]["relationship"]["ownership_type"] == "minority"


def test_merge_same_id_rejected(it_db):
    from app.routers.persons import merge_persons
    from app.models.person import PersonMergeRequest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        merge_persons(PersonMergeRequest(keep_id="x", dup_id="x"), _={"role": "contributor"})
    assert exc.value.status_code == 400


def test_merge_missing_person_404(it_db):
    from app.routers.persons import merge_persons
    from app.models.person import PersonMergeRequest
    from fastapi import HTTPException

    it_db.run_command("CREATE (:Person {id:'solo', full_name:'Solo'})")
    with pytest.raises(HTTPException) as exc:
        merge_persons(PersonMergeRequest(keep_id="solo", dup_id="ghost"), _={"role": "contributor"})
    assert exc.value.status_code == 404


# ── The fifth edge-recreate block (found 2026-08-28 validating a live dedup) ──
# merge_person_records kept its own list of 11 of the 25 OWNS properties and
# migrated no claims: the audit behind the edge schema found four recreate
# blocks, all in maintenance.py, and missed this one in the router.

def test_a_person_merge_carries_every_owns_property(it_db):
    from app.routers.persons import merge_person_records
    from app.scraper.edge_schema import OWNS_PROPS

    sample = {"stake_percent": 8.05, "voting_power_pct": 51.9, "bloc_percent": 52.3,
              "ownership_type": "minority", "since": "2020-01-01", "until": None,
              "until_reason": "withdrawn", "source_id": "sec",
              "credibility_score": 98, "source_url": "https://example.test/f",
              "source_date": "2026-01-02", "last_scraped_at": "2026-08-28T00:00Z",
              "interest_types": ["voting-rights"], "direct_or_indirect": "direct",
              "psc_self_link": "/company/x/psc/1", "share_class": "Common Stock",
              "shares": 159121937, "shares_outstanding": 1965328900, "denominator_date": "2026-05-15", "event_date": "2025-12-31",
              "cover_cusip": "037833100",
              "co_filers": '[{"name":"The Charger Corporation","type":"HC"}]',
              "voting_shares": 1020598157, "stale": True, "stale_since": "2026-06-30",
              "stale_reason": "13f_not_confirmed", "stale_source_url": None, "shortcut": False,
              "also_ultimate": True, "ultimate_since": "2019-05-05",
              "ultimate_until": None, "value_usd": 1234.5,
              "filing_type": "13G/A",
              "since_basis": "first_listed", "since_source_url": "https://sec.example.test/ex21-2014",
              "structure_basis": "ex21_indent", "since_not_before": "2019-01-01",
              "read_from": "table", "validation_sources": "FULLY_CORROBORATED",
              "validation_documents": "ACCOUNTS_FILING",
              "counted_in": "sec:0000000042", "counted_in_extent": "full", "counted_in_basis": "stated",
              "counted_in_quote": "Shares directly owned by EH are included in the shares beneficially owned by AIEH.",
              "counted_in_via": "AI Entertainment Holdings LLC", "counted_in_model": "claude-fable-5-2",
              "counted_in_source_url": "https://sec.example.test/def14a", "counted_in_read_from": "table",
              "company_percent": 0.0345, "company_shares": 1404286070, "company_as_of": "2026-10-28",
              "merger_percent": 0.05, "merger_target_percent": 0.04, "merger_target_name": "Target Corp",
              "merger_day": "2026-05-28", "merger_source_url": "https://sec.example.test/target-13g",
              "held_shares": 410000, "held_percent": 0.0292, "filed_stake_percent": 0.03,
              "security_kind": "preferred", "stake_is_upper_bound": True,
              "count_contradicts_percent": True}
    assert set(sample) == set(OWNS_PROPS), "keep the fixture in step with the schema"

    it_db.run_command("CREATE (:Person {id:'keep', full_name:'Warren Buffett', aliases: []})")
    it_db.run_command("CREATE (:Person {id:'dup', full_name:'Warren E Buffett', aliases: []})")
    it_db.run_command("CREATE (:Entity {id:'brk', name:'Berkshire Hathaway', type:'company'})")
    assigns = ", ".join(f"{k}: ${k}" for k in sample)
    it_db.run_command(
        f"MATCH (p:Person {{id:'dup'}}), (e:Entity {{id:'brk'}}) "
        f"CREATE (p)-[:OWNS {{{assigns}}}]->(e)", sample)

    merge_person_records("keep", "dup")

    rows = it_db.run_command(
        "MATCH (:Person {id:'keep'})-[r:OWNS]->(:Entity {id:'brk'}) RETURN "
        + ", ".join(f"r.{p} AS {p}" for p in OWNS_PROPS))
    assert len(rows) == 1
    lost = [p for p in OWNS_PROPS
            if sample[p] is not None and rows[0].get(p) != sample[p]]
    assert not lost, f"the merge dropped {lost}"


def test_a_person_merge_takes_the_claims_with_it(it_db):
    from app.claims import KIND_OWNS, claims_for, record_claim
    from app.routers.persons import merge_person_records

    it_db.run_command("CREATE (:Person {id:'keep', full_name:'Larry Page', aliases: []})")
    it_db.run_command("CREATE (:Person {id:'dup', full_name:'Page Lawrence', aliases: []})")
    it_db.run_command("CREATE (:Entity {id:'goog', name:'Alphabet Inc.', type:'company'})")
    it_db.run_command("MATCH (p:Person {id:'dup'}), (e:Entity {id:'goog'}) "
                      "CREATE (p)-[:OWNS {source_id:'sec'}]->(e)")
    record_claim(kind=KIND_OWNS, from_id="dup", to_id="goog", source_id="sec",
                 stake_percent=6.1, credibility_score=98)

    merge_person_records("keep", "dup")

    assert claims_for(from_id="dup", to_id="goog") == [], "left pointing at a deleted node"
    moved = claims_for(from_id="keep", to_id="goog")
    assert len(moved) == 1 and moved[0]["stake_percent"] == 6.1


def test_a_person_merge_keeps_voting_group_membership(it_db):
    """Membership is MEMBER_OF (2026-10-26) and carries `last_scraped_at`
    too — the merge recreates it from the schema's list, so it survives."""
    from app.routers.persons import merge_person_records

    it_db.run_command("CREATE (:Person {id:'keep', full_name:'Jorge Paulo Lemann', aliases: []})")
    it_db.run_command("CREATE (:Person {id:'dup', full_name:'Lemann Jorge Paulo', aliases: []})")
    it_db.run_command("CREATE (:VotingGroup {id:'grp', name:'Voting group · 3 parties', type:'voting_group'})")
    it_db.run_command(
        "MATCH (p:Person {id:'dup'}), (g:VotingGroup {id:'grp'}) CREATE (p)-[:MEMBER_OF "
        "{source_id:'sec', last_scraped_at:'2026-08-28T00:00Z'}]->(g)")

    merge_person_records("keep", "dup")

    rows = it_db.run_command(
        "MATCH (:Person {id:'keep'})-[r:MEMBER_OF]->(:VotingGroup {id:'grp'}) "
        "RETURN r.source_id AS sid, r.last_scraped_at AS seen")
    assert len(rows) == 1
    assert rows[0]["sid"] == "sec" and rows[0]["seen"] == "2026-08-28T00:00Z"


def test_a_merge_keeps_the_13dg_over_a_newer_form_4(it_db):
    """Findings item 73 (rebuild 2026-11-07): Galperin's 13G/A sat on his sec:
    node, a Form 4 found for his Wikidata node landed there, and the merge
    folded the two edges by date — the Form 4 (0.0001 %) took MercadoLibre."""
    from app.routers.persons import merge_person_records
    it_db.run_command("CREATE (:Person {id:'wd:Q5996574', full_name:'Marcos Galperin', wikidata_id:'Q5996574'})")
    it_db.run_command("CREATE (:Person {id:'sec:0001409288', full_name:'Galperin Marcos', sec_cik:'0001409288'})")
    it_db.run_command("CREATE (:Entity {id:'meli', name:'MERCADOLIBRE INC', type:'company'})")
    it_db.run_command(
        "MATCH (p:Person {id:'sec:0001409288'}), (e:Entity {id:'meli'}) CREATE (p)-[:OWNS {stake_percent: 1.7, "
        "filing_type:'13G/A', source_id:'sec-edgar', credibility_score:98, source_date:'2012-12-12', "
        "read_from:'form', ownership_type:'minority'}]->(e)")
    it_db.run_command(
        "MATCH (p:Person {id:'wd:Q5996574'}), (e:Entity {id:'meli'}) CREATE (p)-[:OWNS {stake_percent: 0.0001, "
        "filing_type:'Form 4', source_id:'sec-edgar', credibility_score:98, source_date:'2024-08-19', "
        "read_from:'field', ownership_type:'minority'}]->(e)")

    for keep, dup in (("wd:Q5996574", "sec:0001409288"),):   # the dev order: keep the wd: node
        kept = merge_person_records(keep, dup)
    edges = it_db.run_command(
        "MATCH (p:Person {id:$id})-[r:OWNS]->(:Entity {id:'meli'}) RETURN r.filing_type AS f, r.stake_percent AS s",
        {"id": kept})
    assert edges == [{"f": "13G/A", "s": 1.7}]
