"""The two readings of a holding — ownership and voting power — as the
endpoints serve them (`app/stake_views.py`, findings item 176), against a real
ArcadeDB: the company's profile, the holder's own page (a person's and a
company's) and the subsidiary tree. Smith Douglas Homes' numbers."""
import pytest

pytestmark = pytest.mark.integration

SDH = "sec:0001982518"


def _seed(it_db, classes=2):
    extra = f", share_classes: {classes}" if classes else ""
    it_db.run_command(f"CREATE (:Entity {{id: '{SDH}', name: 'Smith Douglas Homes Corp', type: 'company'{extra}}})")
    it_db.run_command("CREATE (:Person {id: 'p:bradbury', full_name: 'Thomas L. Bradbury'})")
    it_db.run_command("CREATE (:Entity {id: 'e:conifer', name: 'Conifer Management, L.L.C.', type: 'company'})")
    for label, oid, props in (
            ("Person", "p:bradbury", "stake_percent: 81.2, company_percent: 75.17, voting_power_pct: 88.0, "
                                     "ownership_type: 'majority', share_class: 'Class A Common Stock'"),
            ("Entity", "e:conifer", "stake_percent: 15.0, company_percent: 2.66, ownership_type: 'minority', "
                                    "share_class: 'Class A common Stock'")):
        it_db.run_command(f"MATCH (o:{label} {{id: '{oid}'}}), (e:Entity {{id: '{SDH}'}}) "
                          f"CREATE (o)-[:OWNS {{{props}, source_id: 'sec-edgar', filing_type: '13G', until: null}}]->(e)")


def _views(profile, oid):
    return next(o for o in profile["owners"] if o["owner"]["id"] == oid)["relationship"]["views"]


def test_the_company_profile_serves_both_readings_per_owner_and_per_sum(it_db):
    from app.routers.search import get_full_profile
    _seed(it_db)
    p = get_full_profile(SDH)
    assert _views(p, "p:bradbury") == {"ownership": {"pct": 75.17, "basis": "company", "type": "majority"},
                                       "voting": {"pct": 88.0, "basis": "stated", "type": "majority"}}
    assert _views(p, "e:conifer") == {"ownership": {"pct": 2.66, "basis": "company", "type": "minority"},
                                      "voting": {"pct": None, "basis": None, "type": "minority"}}
    own = p["ownership"]
    assert (own["disclosed_pct"], own["exceeds_100"]) == (96.2, False)                 # as filed, unchanged
    assert (own["views"]["ownership"]["disclosed_pct"], own["views"]["ownership"]["free_float_pct"]) == (77.83, 22.17)
    assert (own["views"]["voting"]["disclosed_pct"], own["views"]["voting"]["unknown_owners"],
            own["views"]["voting"]["free_float_pct"]) == (88.0, 1, None)


def test_a_one_class_company_votes_as_it_is_owned(it_db):
    from app.routers.search import get_full_profile
    it_db.run_command("CREATE (:Entity {id: 'co', name: 'Public Co', type: 'company'})")
    it_db.run_command("CREATE (:Entity {id: 'blk', name: 'BlackRock', type: 'company'})")
    it_db.run_command("MATCH (a:Entity {id: 'blk'}), (b:Entity {id: 'co'}) "
                      "CREATE (a)-[:OWNS {stake_percent: 7.0, ownership_type: 'minority', until: null}]->(b)")
    p = get_full_profile("co")
    assert _views(p, "blk") == {"ownership": {"pct": 7.0, "basis": "filed", "type": "minority"},
                                "voting": {"pct": 7.0, "basis": "ownership", "type": "minority"}}
    v = p["ownership"]["views"]
    assert v["ownership"]["free_float_pct"] == v["voting"]["free_float_pct"] == 93.0


def test_the_holders_own_pages_read_the_issuers_class_count(it_db):
    # Conifer's count could have been left out (a stale statement): the node still says
    # the issuer has two classes, and no voting number is made up on Conifer's page
    from app.subsidiary_tree import subsidiary_tree_of
    from app.routers.search import get_full_profile, get_person_profile
    _seed(it_db)
    it_db.run_command(f"MATCH (o {{id: 'e:conifer'}})-[r:OWNS]->(e:Entity {{id: '{SDH}'}}) SET r.company_percent = null")
    held = get_full_profile("e:conifer")["subsidiaries"][0]["relationship"]["views"]
    assert held == {"ownership": {"pct": 15.0, "basis": "filed", "type": "minority"},
                    "voting": {"pct": None, "basis": None, "type": "minority"}}
    mine = get_person_profile("p:bradbury")["holdings"][0]["relationship"]["views"]
    assert (mine["ownership"]["pct"], mine["voting"]["pct"]) == (75.17, 88.0)
    edge = subsidiary_tree_of("e:conifer")["edges"][0]["relationship"]["views"]
    assert edge["voting"]["pct"] is None and edge["ownership"]["basis"] == "filed"


def test_every_page_asks_what_the_companys_own_table_says_of_its_votes(it_db):
    """Findings item 398 — Expedia: one count on its cover, 8.7 % of the common stock are 5.9 % of the votes."""
    from app.subsidiary_tree import subsidiary_tree_of
    from app.routers.search import get_full_profile, get_person_profile
    _seed(it_db, classes=None)
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.company_percent = null, r.voting_power_pct = null")

    def votes():
        company = get_full_profile(SDH)
        return (_views(company, "e:conifer")["voting"]["pct"], _views(company, "p:bradbury")["voting"]["pct"],
                get_full_profile("e:conifer")["subsidiaries"][0]["relationship"]["views"]["voting"]["pct"],
                get_person_profile("p:bradbury")["holdings"][0]["relationship"]["views"]["voting"]["pct"],
                subsidiary_tree_of("e:conifer")["edges"][0]["relationship"]["views"]["voting"]["pct"])
    assert votes() == (15.0, 81.2, 15.0, 81.2, 15.0)
    it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.votes_by_class = true")
    assert votes() == (None,) * 5
    assert get_full_profile(SDH)["ownership"]["views"]["voting"]["unknown_owners"] == 2


def test_the_finishing_step_writes_the_class_count_on_the_issuer(it_db):
    from unittest.mock import patch
    from app.scraper import company_share
    from app.scraper.sec_shares import SharesOutstanding
    it_db.run_command("CREATE (:Source {id: 'sec-edgar', name: 'SEC EDGAR'})")
    it_db.run_command(f"CREATE (:Entity {{id: '{SDH}', name: 'Smith Douglas Homes Corp', type: 'company', sec_cik: '0001982518'}})")
    it_db.run_command("CREATE (:Entity {id: 'e:conifer', name: 'Conifer', type: 'company'})")
    it_db.run_command(f"MATCH (o:Entity {{id: 'e:conifer'}}), (e:Entity {{id: '{SDH}'}}) CREATE (o)-[:OWNS {{source_id: 'sec-edgar', "
                      "filing_type: '13G', stake_percent: 15.0, shares: 1349600, shares_outstanding: 8997333, "
                      "share_class: 'Class A common Stock'}]->(e)")

    def count():
        return it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) RETURN e.share_classes AS n")[0]["n"]
    two = SharesOutstanding(50808158.0, "2026-10-30", {"A": 8372261.0, "B": 42435897.0})
    with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=two):
        company_share.mark_all(dry_run=True)
        assert count() is None                          # a dry run writes nothing
        company_share.mark_all()
    assert count() == 2
    one = SharesOutstanding(8372261.0, "2027-01-30", {})
    with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=one), \
         patch("app.scraper.sec_shares._shares_outstanding_from_cover", return_value=None):
        company_share.mark_all()
    assert count() is None                              # one class left: the mark goes with the values


def test_the_classes_of_a_20f_filer_are_counted_though_no_holding_can_be_divided(it_db):
    """Findings item 398 — Baidu's cover: 2,197,993,760 Class A and 524,020,320 Class B. Its holders count depositary
    shares, so none of them gets a share of the whole company — and a percentage of Class A is no share of the votes."""
    from unittest.mock import patch
    from app.routers.search import get_full_profile
    from app.scraper import company_share
    from app.scraper.sec_shares import SharesOutstanding
    _seed(it_db, classes=None)
    it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.sec_cik = '0001329099'")
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.company_percent = null, r.voting_power_pct = null, "
                      "r.shares = 1349600, r.shares_outstanding = 8997333")
    cover = SharesOutstanding(2722014080.0, "2025-12-31", {"A": 2197993760.0, "B": 524020320.0}, underlying=True, foreign=True)
    # the concept API may answer with one number for the whole company: the cover is asked for the classes
    for first in (cover, SharesOutstanding(2722014080.0, "2025-12-31", {}, foreign=True)):
        it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.share_classes = null")
        with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=first), \
             patch("app.scraper.sec_shares._shares_outstanding_from_cover", return_value=cover):
            res = company_share.mark_all()
        assert (res["issuers"], res["multi_class"], res["set"], res["cleared"]) == (1, 1, 0, 0)
        row = it_db.run_command(f"MATCH (o)-[r:OWNS]->(e:Entity {{id: '{SDH}'}}) RETURN e.share_classes AS n, r.company_percent AS cp")
        assert {(r["n"], r["cp"]) for r in row} == {(2, None)}
        assert _views(get_full_profile(SDH), "e:conifer")["voting"]["pct"] is None
