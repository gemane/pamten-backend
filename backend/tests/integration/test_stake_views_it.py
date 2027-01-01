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


def test_a_company_with_one_class_has_one_total_whatever_its_holders_call_it(it_db):
    """Findings item 489: "COM" beside "Common Stock" at a company that counts one class."""
    from app.routers.search import get_full_profile
    it_db.run_command("CREATE (:Entity {id: 'co', name: 'Public Co', type: 'company'})")
    for oid, pct, title in (("blk", 7.0, "Common Stock"), ("vgd", 5.0, "COM")):
        it_db.run_command(f"CREATE (:Entity {{id: '{oid}', name: '{oid}', type: 'company'}})")
        it_db.run_command(f"MATCH (a:Entity {{id: '{oid}'}}), (b:Entity {{id: 'co'}}) CREATE (a)-[:OWNS {{stake_percent: {pct}, "
                          f"share_class: '{title}', source_id: 'sec-edgar', filing_type: '13G', until: null}}]->(b)")

    def reading():
        o = get_full_profile("co")["ownership"]["views"]["ownership"]
        return o["disclosed_pct"], o["free_float_pct"], o["multi_class"]
    assert reading() == (12.0, 88.0, False)
    it_db.run_command("MATCH (e:Entity {id: 'co'}) SET e.share_classes = 2")
    assert reading() == (None, None, True)


def test_the_holders_own_pages_read_the_issuers_class_count(it_db):
    # Conifer's count could have been left out (a stale statement): the node still says
    # the issuer has two classes, and no voting number is made up on Conifer's page
    from app.subsidiary_tree import subsidiary_tree_of
    from app.routers.search import get_full_profile, get_person_profile
    _seed(it_db)
    it_db.run_command(f"MATCH (o {{id: 'e:conifer'}})-[r:OWNS]->(e:Entity {{id: '{SDH}'}}) SET r.company_percent = null")
    held = get_full_profile("e:conifer")["subsidiaries"][0]["relationship"]["views"]
    assert held == {"ownership": {"pct": 15.0, "basis": "filed", "type": "minority", "of_class": {"name": "Class A"}},
                    "voting": {"pct": None, "basis": None, "type": "minority"}}
    mine = get_person_profile("p:bradbury")["holdings"][0]["relationship"]["views"]
    assert (mine["ownership"]["pct"], mine["voting"]["pct"]) == (75.17, 88.0)
    edge = subsidiary_tree_of("e:conifer")["edges"][0]["relationship"]["views"]
    assert edge["voting"]["pct"] is None and edge["ownership"]["basis"] == "filed"


def test_every_page_says_which_class_a_percentage_is_of(it_db):
    """Findings item 330 — Brandes' 24.3 % is of Grifols' Class B, UBS writes "Common Stock" of Sunrise's two classes."""
    from app.subsidiary_tree import subsidiary_tree_of
    from app.routers.search import get_full_profile, get_person_profile
    _seed(it_db)
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.company_percent = null, r.share_class = 'Common Stock'")

    def said():
        company = get_full_profile(SDH)
        pages = (_views(company, "e:conifer"), _views(company, "p:bradbury"),
                 get_full_profile("e:conifer")["subsidiaries"][0]["relationship"]["views"],
                 get_person_profile("p:bradbury")["holdings"][0]["relationship"]["views"],
                 subsidiary_tree_of("e:conifer")["edges"][0]["relationship"]["views"])
        assert not any("of_class" in v["voting"] for v in pages)
        total = company["ownership"]["views"]["ownership"]
        assert total["one_class"] is ("of_class" in pages[0]["ownership"])
        assert (total["disclosed_pct"], total["free_float_pct"]) == ((None, None) if total["one_class"] else (96.2, 3.8))
        return [v["ownership"].get("of_class") for v in pages]
    assert said() == [{"name": None}] * 5
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.share_class = 'Class B shares'")
    assert said() == [{"name": "Class B"}] * 5
    it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.share_classes = null")
    assert said() == [None] * 5
    # its own table knows a second class and its cover counts none: only a title that names one is believed
    it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.votes_by_class = true")
    assert said() == [{"name": "Class B"}] * 5
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.share_class = 'Common Stock'")
    assert said() == [None] * 5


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


def test_a_20f_filers_holding_is_a_share_of_the_whole_company_and_no_share_of_its_votes(it_db):
    """Findings items 398 and 330 — Baidu's cover: 2,197,993,760 Class A and 524,020,320 Class B. BlackRock's 5.7 % of
    Class A are 4.73 % of the company, and nobody says how many votes."""
    from unittest.mock import patch
    from app.routers.search import get_full_profile
    from app.scraper import company_share
    from app.scraper.sec_shares import SharesOutstanding
    _seed(it_db, classes=None)
    it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.sec_cik = '0001329099'")
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.voting_power_pct = null, r.stake_percent = 5.7, "
                      "r.shares = 128640168, r.shares_outstanding = 2256845053")
    cover = SharesOutstanding(2722014080.0, "2025-12-31", {"A": 2197993760.0, "B": 524020320.0}, underlying=True, foreign=True)
    # the concept API may answer with one number for the whole company: the cover is asked for the classes
    for first in (cover, SharesOutstanding(2722014080.0, "2025-12-31", {}, foreign=True)):
        it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.share_classes = null")
        it_db.run_command("MATCH ()-[r:OWNS]->(:Entity) SET r.company_percent = null")
        with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=first), \
             patch("app.scraper.sec_shares._shares_outstanding_from_cover", return_value=cover):
            res = company_share.mark_all()
        assert (res["issuers"], res["multi_class"], res["set"], res["cleared"]) == (1, 1, 2, 0)
        row = it_db.run_command(f"MATCH (o)-[r:OWNS]->(e:Entity {{id: '{SDH}'}}) RETURN e.share_classes AS n, r.company_percent AS cp")
        assert {(r["n"], r["cp"]) for r in row} == {(2, 4.7259)}
        assert _views(get_full_profile(SDH), "e:conifer") == {"ownership": {"pct": 4.7259, "basis": "company", "type": "minority"},
                                                              "voting": {"pct": None, "basis": None, "type": "minority"}}
