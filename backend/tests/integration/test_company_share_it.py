"""A holding as a share of the whole company, on the edges of a real ArcadeDB
(`app/scraper/company_share.py`, findings item 176). Smith Douglas Homes: two
founders whose 13Gs state 81.2 % and 32.4 % of the Class A stock, each assuming
his own conversion, beside ordinary Class A holders. Only EDGAR is mocked —
the issuer's share counts."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app import other_classes
from app.scraper.sec_shares import SharesOutstanding

pytestmark = pytest.mark.integration

SID = "sec-edgar"
SDH = "sec:0001982518"
OTHER = "sec:0000000077"
CLASSES = {"A": 8372261.0, "B": 42435897.0}
COVER = SharesOutstanding(sum(CLASSES.values()), "2026-10-30", CLASSES)
CLASS_A = "Class A Common Stock, $0.0001 par value per share"
#: owner id → (label, shares, filed percent, the total it was of, class title, until)
HOLDERS = {
    "sec:bradbury": ("Person", 38192307, 81.2, None, CLASS_A, None),
    "sec:bennett": ("Person", 4243590, 32.4, None, CLASS_A, None),
    "sec:conifer": ("Entity", 1349600, 15.0, 8997333, "Class A common Stock", None),
    "sec:nocount": ("Entity", None, 6.1, None, "Class A", None),
    "sec:left": ("Entity", 500000, 5.6, 8997333, CLASS_A, "2026-03-31"),
}


def _seed(it_db, issuer=SDH, cik="0001982518", holders=HOLDERS):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{issuer}', name: 'Smith Douglas Homes Corp', type: 'company', sec_cik: '{cik}', country: 'US'}})")
    for oid, (label, shares, pct, total, title, until) in holders.items():
        name = "full_name" if label == "Person" else "name"
        it_db.run_command(f"CREATE (:{label} {{id: '{oid}', {name}: '{oid}'}})")
        it_db.run_command(
            f"MATCH (o:{label} {{id: '{oid}'}}), (e:Entity {{id: '{issuer}'}}) CREATE (o)-[:OWNS {{source_id: '{SID}', "
            "filing_type: '13G', stake_percent: $pct, shares: $shares, shares_outstanding: $total, "
            "share_class: $title, until: $until}]->(e)",
            {"pct": pct, "shares": shares, "total": total, "title": title, "until": until})


def _edges(it_db, issuer=SDH):
    return {r["o"]: (r["pct"], r["cp"], r["total"], r["day"]) for r in it_db.run_command(
        f"MATCH (o)-[r:OWNS]->(e:Entity {{id: '{issuer}'}}) RETURN o.id AS o, r.stake_percent AS pct, "
        "r.company_percent AS cp, r.company_shares AS total, r.company_as_of AS day")}


def test_the_holders_with_a_count_get_their_share_of_the_whole_company(it_db):
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": 3, "cleared": 0, "kept": 0, "unequal": False}
    e = _edges(it_db)
    assert e["sec:bradbury"] == (81.2, pytest.approx(75.17, abs=0.01), 50808158.0, "2026-10-30")
    assert e["sec:bennett"][:2] == (32.4, pytest.approx(8.35, abs=0.01))
    assert e["sec:conifer"][:2] == (15.0, pytest.approx(2.66, abs=0.01))     # the filed percentages stay
    assert e["sec:nocount"] == (6.1, None, None, None)                        # no count, nothing to divide
    assert e["sec:left"] == (5.6, None, None, None)                           # a closed holding has no share
    # the three add up to what they hold of it — the filed ones to 128.6 %
    assert sum(e[o][1] for o in ("sec:bradbury", "sec:bennett", "sec:conifer")) == pytest.approx(86.18, abs=0.05)


def test_a_row_of_the_companys_own_table_gets_it_from_its_percentage_of_the_class(it_db):
    """Of the count of its day, over the shares there are today; the form says that it is such a row."""
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    it_db.run_command("MATCH (o {id: 'sec:nocount'})-[r:OWNS]->() SET r.filing_type = 'DEF 14A', r.share_class = 'Class B', "
                      "r.stake_percent = 50.0, r.event_date = '2026-03-31'")
    counts = SimpleNamespace(classes_at=lambda day: SharesOutstanding(5.2e7, day, {"A": 1.2e7, "B": 4.0e7}), at=lambda day: None)
    assert mark_issuer(SDH, CLASSES, COVER, counts=counts)["set"] == 4
    assert _edges(it_db)["sec:nocount"] == (50.0, pytest.approx(2.0e7 / 50808158.0 * 100, abs=0.001), 50808158.0, "2026-10-30")
    assert mark_issuer(SDH, CLASSES, COVER, counts=counts) == {"set": 0, "cleared": 0, "kept": 4, "unequal": False}


@pytest.mark.parametrize("change, then", [
    ("r.share_class = 'Common Stock', r.shares = 1500000, r.shares_outstanding = 90000000, r.event_date = '2025-05-01'",
     {"A": 90e6, "B": 410e6}),                                                                   # ten shares have become one
    ("r.security_kind = 'preferred'", None)])
def test_an_old_count_and_one_of_preferred_shares_get_none(it_db, change, then):
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    counts = SimpleNamespace(classes_at=lambda day: then and SharesOutstanding(sum(then.values()), day, then))
    assert mark_issuer(SDH, CLASSES, COVER, counts=counts)["set"] == 3
    it_db.run_command(f"MATCH (o {{id: 'sec:conifer'}})-[r:OWNS]->() SET {change}")
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": int(bool(then)), "cleared": int(not then), "kept": 2, "unequal": False}
    mark_issuer(SDH, CLASSES, COVER, counts=counts)
    assert _edges(it_db)["sec:conifer"] == (15.0, None, None, None)


def test_a_second_run_writes_nothing_and_a_dry_run_never_does(it_db):
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    assert mark_issuer(SDH, CLASSES, COVER, dry_run=True) == {"set": 3, "cleared": 0, "kept": 0, "unequal": False}
    assert all(v[1] is None for v in _edges(it_db).values())
    mark_issuer(SDH, CLASSES, COVER)
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": 0, "cleared": 0, "kept": 3, "unequal": False}


def test_the_value_goes_when_the_issuer_has_one_class_left(it_db):
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    mark_issuer(SDH, CLASSES, COVER)
    assert mark_issuer(SDH, {}, SharesOutstanding(8372261.0, "2027-01-30", {})) == {"set": 0, "cleared": 3, "kept": 0, "unequal": False}
    assert all(v[1:] == (None, None, None) for v in _edges(it_db).values())


def test_a_newer_count_of_the_issuer_replaces_the_value(it_db):
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    mark_issuer(SDH, CLASSES, COVER)
    newer = {"A": 9000000.0, "B": 42435897.0}
    assert mark_issuer(SDH, newer, SharesOutstanding(51435897.0, "2027-01-30", newer))["set"] == 3
    assert _edges(it_db)["sec:bradbury"][1:] == (pytest.approx(74.25, abs=0.01), 51435897.0, "2027-01-30")


@pytest.mark.parametrize("now", ["r.stale = true", "r.own_list_shares = 400, r.own_list_why = 'not_restated'"])
def test_a_holding_its_statement_speaks_for_no_more_gets_none_and_loses_the_one_it_had(it_db, now):
    # nobody restated it in its window: the count may predate a split the base does not show; or its holder's own
    # quarterly list gives a count of today, which is a share of the whole company as it is
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    mark_issuer(SDH, CLASSES, COVER)
    it_db.run_command(f"MATCH (o {{id: 'sec:conifer'}})-[r:OWNS]->(e:Entity {{id: '{SDH}'}}) SET {now}")
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": 0, "cleared": 1, "kept": 2, "unequal": False}
    assert _edges(it_db)["sec:conifer"] == (15.0, None, None, None)


def test_beside_a_statement_in_force_the_list_leaves_it(it_db):
    """Findings item 493: the page shows the list's figure, and the statement keeps every number of its own."""
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    mark_issuer(SDH, CLASSES, COVER)
    was = _edges(it_db)
    it_db.run_command("MATCH ()-[r:OWNS]->() SET r.own_list_shares = 400, r.own_list_day = '2026-09-30'")
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": 0, "cleared": 0, "kept": 3, "unequal": False} and _edges(it_db) == was


def test_classes_at_different_prices_get_no_share_of_the_whole_company(it_db):
    # Berkshire's shape: 13F positions price Class A 1,500 times Class B
    from app.scraper.company_share import mark_issuer
    _seed(it_db)
    mark_issuer(SDH, CLASSES, COVER)
    for oid, title, shares, usd in (("sec:f1", "CL A", 101, 75447505.0), ("sec:f2", "CL B NEW", 599, 298302.0)):
        it_db.run_command(f"CREATE (:Entity {{id: '{oid}', name: '{oid}'}})")
        it_db.run_command(
            f"MATCH (o:Entity {{id: '{oid}'}}), (e:Entity {{id: '{SDH}'}}) CREATE (o)-[:OWNS {{source_id: '{SID}', "
            "filing_type: '13F', shares: $shares, value_usd: $usd, share_class: $title}]->(e)",
            {"shares": shares, "usd": usd, "title": title})
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": 0, "cleared": 3, "kept": 0, "unequal": True}
    assert all(v[1] is None for v in _edges(it_db).values())


ZILLOW = {"A": 41398278.0, "B": 6217447.0, "C": 177904929.0}                  # its cover of October 2026
Z_A, Z_C = "Class A Common Stock, par value $0.0001 per share", "Class C Capital Stock, par value $0.0001 per share"
Z_COVER = SharesOutstanding(sum(ZILLOW.values()), "2026-10-30", ZILLOW, listed=(("A", Z_A), ("C", Z_C)))


def _shares_of(it_db):
    return {r["o"]: (r["cp"], r["partial"]) for r in it_db.run_command(
        f"MATCH (o)-[r:OWNS]->(:Entity {{id: '{SDH}'}}) RETURN o.id AS o, r.company_percent AS cp, r.company_partial AS partial")}


def _says(it_db, owner, *rows):
    it_db.run_command(f"MATCH (o {{id: '{owner}'}})-[r:OWNS]->() SET r.other_classes = $said", {"said": other_classes.encode(list(rows))})


def test_the_shares_a_holder_has_of_another_class_are_added(it_db):
    """Findings item 474. Capital World reports 13.0 % of Zillow's Class A, which is 2.4 % of the company; the page said so, and
    its list names 12,853,905 of Class C beside them."""
    from app.scraper.company_share import mark_issuer
    _seed(it_db, holders={"sec:world": ("Entity", 5379613, 13.0, 41398278, Z_A, None),
                          "sec:none": ("Entity", 5379613, 13.0, 41398278, Z_A, None),
                          "sec:silent": ("Person", 5379613, 13.0, 41398278, Z_A, None),
                          "sec:some": ("Entity", 5379613, 13.0, 41398278, Z_A, None)})
    c = {"class": Z_C, "shares": 12853905, "percent": 7.2252, "day": "2026-09-30"}
    _says(it_db, "sec:world", c)
    _says(it_db, "sec:none", {**c, "shares": 0, "percent": None})
    _says(it_db, "sec:some", {**c, "partial": True})
    assert mark_issuer(SDH, ZILLOW, Z_COVER) == {"set": 4, "cleared": 0, "kept": 0, "unequal": False}
    alone, both = (pytest.approx(pct, abs=0.0001) for pct in (2.3854, 8.0851))
    assert _shares_of(it_db) == {"sec:world": (both, None), "sec:none": (alone, None), "sec:silent": (alone, True), "sec:some": (both, True)}
    assert mark_issuer(SDH, ZILLOW, Z_COVER) == {"set": 0, "cleared": 0, "kept": 4, "unequal": False}
    it_db.run_command("MATCH (o {id: 'sec:world'})-[r:OWNS]->() SET r.other_classes = null")          # its next list could not be told apart
    assert mark_issuer(SDH, ZILLOW, Z_COVER)["set"] == 1 and _shares_of(it_db)["sec:world"] == (alone, True)
    mark_issuer(SDH, {}, None)
    assert set(_shares_of(it_db).values()) == {(None, None)}


def test_the_number_of_the_security_tells_the_class_where_the_title_does_not(it_db):
    """Vanguard writes "Common Stock" of Alphabet's Class A: with its list's Class C that is both, with its Class A one and the same."""
    from app.scraper.company_share import mark_issuer
    _seed(it_db, holders={"sec:titled": ("Entity", 5379613, 13.0, 41398278, Z_A, None),
                          "sec:untitled": ("Entity", 5379613, 13.0, 41398278, "Common Stock", None)})
    it_db.run_command("MATCH ()-[r:OWNS]->() SET r.cover_cusip = '98954M101'")
    for owner in ("sec:titled", "sec:untitled"):
        _says(it_db, owner, {"class": Z_A, "shares": 5379613}, {"class": Z_C, "shares": 0})
    mark_issuer(SDH, ZILLOW, Z_COVER)
    assert _shares_of(it_db) == {o: (pytest.approx(2.3854, abs=0.0001), None) for o in ("sec:titled", "sec:untitled")}


def test_a_familys_two_groups_speak_for_each_others_class(it_db):
    """Bio-Rad's: one 13D for the Class A, one for the Class B."""
    from app.scraper.company_share import mark_issuer
    _seed(it_db, holders={})
    biorad = {"A": 21832130.0, "B": 5060815.0}
    cover = SharesOutstanding(sum(biorad.values()), "2026-10-30", biorad, listed=(("A", "Class A Common Stock"), ("B", "Class B Common Stock")))
    for gid, title, votes, pct, parties in (("g1", "Class A Common Stock", 2292374, 10.5, ["1|DOE", "2|ROE"]),
                                            ("g2", "Class B Common Stock", 4919113, 97.2, ["1|DOE"]), ("g3", "Class A Common Stock", 1200000, 5.5, ["3|POE"])):
        it_db.run_command(f"CREATE (:VotingGroup {{id: '{gid}', member_keys: $parties}})", {"parties": parties})
        it_db.run_command(f"MATCH (g:VotingGroup {{id: '{gid}'}}), (e:Entity {{id: '{SDH}'}}) CREATE (g)-[:OWNS {{source_id: '{SID}', filing_type: '13D/A', "
                          "voting_shares: $votes, shares: $votes, bloc_percent: $pct, share_class: $title}]->(e)",
                          {"votes": votes, "pct": pct, "title": title})
    assert mark_issuer(SDH, biorad, cover)["set"] == 3
    assert {o: partial for o, (_, partial) in _shares_of(it_db).items()} == {"g1": None, "g2": None, "g3": True}
    it_db.run_command("MATCH ({id: 'g2'})-[r:OWNS]->() SET r.until = '2026-12-16'")                   # … as long as both stand
    mark_issuer(SDH, biorad, cover)
    assert {o: partial for o, (_, partial) in _shares_of(it_db).items()} == {"g1": True, "g2": None, "g3": True}


def test_the_sec_writer_clears_it_with_the_next_statement(it_db):
    # the value is computed from the count that is replaced (the same statement again: test_company_read_again_it.py)
    from app.scraper.company_share import mark_issuer
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    mark_issuer(SDH, CLASSES, COVER)
    _upsert_owns_sec(owner_id="sec:conifer", owned_id=SDH, source_id=SID, ownership_type="minority",
                     file_date="2026-11-20", stake_percent=12.0, shares=1004671, shares_outstanding=8372261,
                     share_class="Class A common Stock", filing_type="13G/A",
                     source_url="https://www.sec.gov/Archives/edgar/data/1/2/x-index.htm")
    e = _edges(it_db)
    assert e["sec:conifer"] == (12.0, None, None, None)
    assert e["sec:bradbury"][1] == pytest.approx(75.17, abs=0.01)             # the others keep theirs
    assert mark_issuer(SDH, CLASSES, COVER) == {"set": 1, "cleared": 0, "kept": 2, "unequal": False}
    assert _edges(it_db)["sec:conifer"][1] == pytest.approx(1.98, abs=0.01)


@pytest.fixture
def forms():
    """The reports an issuer has filed, by its number: who is no US company is
    asked for its record (`sec_shares.files_20f`). ``asked``: who was."""
    filed: dict[str, list[str]] = {}
    asked: list[str] = []

    def record(cik):
        asked.append(cik)
        if cik not in filed:
            raise RuntimeError(f"no record of {cik}")
        return {"filings": {"recent": {"form": filed[cik]}}}
    with patch("app.scraper.sec_client._submissions", side_effect=record):
        filed["asked"] = asked
        yield filed


def test_the_pass_asks_edgar_only_about_issuers_whose_holders_name_a_class(it_db, forms):
    from app.scraper import company_share
    _seed(it_db)
    # a second issuer: one class, its holders say "Common Stock" — and a value left from an earlier run
    it_db.run_command(f"CREATE (:Entity {{id: '{OTHER}', name: 'One Class Inc', type: 'company', sec_cik: '0000000077', country: 'US'}})")
    it_db.run_command("CREATE (:Entity {id: 'sec:holder', name: 'Holder LLC'})")
    it_db.run_command(
        f"MATCH (o:Entity {{id: 'sec:holder'}}), (e:Entity {{id: '{OTHER}'}}) CREATE (o)-[:OWNS {{source_id: '{SID}', "
        "filing_type: '13G', stake_percent: 9.0, shares: 900000, shares_outstanding: 10000000, share_class: 'Common Stock', "
        "company_percent: 4.5, company_shares: 20000000, company_as_of: '2025-12-31'}]->(e)")
    asked = []

    def detail(cik, *a, **k):
        asked.append(cik)
        return SharesOutstanding(sum(CLASSES.values()), "2026-10-30", dict(CLASSES))
    with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", side_effect=detail):
        res = company_share.mark_all()
    assert asked == ["0001982518"] and forms["asked"] == []          # a class named, a US company: no record is read
    assert (res["issuers"], res["multi_class"], res["set"], res["cleared"], res["failed"]) == (2, 1, 3, 1, 0)
    assert _edges(it_db, OTHER)["sec:holder"] == (9.0, None, None, None)
    assert _edges(it_db)["sec:bradbury"][1] == pytest.approx(75.17, abs=0.01)
    assert any(line.startswith("Smith Douglas Homes Corp: 3 set, 0 cleared (A 8,372,261 + B 42,435,897)") for line in res["lines"])


def _held(it_db, issuer, name, cik, holders, **node):
    """An issuer whose holders are (id, filing, shares, percent, the total it was of, title)."""
    props = "".join(f", {k}: {v!r}" if isinstance(v, str) else f", {k}: {str(v).lower()}" for k, v in node.items())
    it_db.run_command(f"CREATE (:Entity {{id: '{issuer}', name: '{name}', type: 'company', sec_cik: '{cik}'{props}}})")
    for oid, form, shares, pct, total, title in holders:
        it_db.run_command(f"CREATE (:Entity {{id: '{oid}', name: '{oid}'}})")
        it_db.run_command(
            f"MATCH (o:Entity {{id: '{oid}'}}), (e:Entity {{id: '{issuer}'}}) CREATE (o)-[:OWNS {{source_id: '{SID}', filing_type: $form, "
            "stake_percent: $pct, shares: $shares, shares_outstanding: $total, share_class: $title, event_date: '2026-09-30'}]->(e)",
            {"form": form, "pct": pct, "shares": shares, "total": total, "title": title})


def _mark(cover, first=None):
    """`mark_all` with the issuer's cover; the concept API's answer, ``first``, names no class."""
    from app.scraper import company_share
    with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=first or cover), \
         patch("app.scraper.sec_shares._shares_outstanding_from_cover", return_value=cover):
        return company_share.mark_all()


def _classes(it_db, issuer):
    return it_db.run_command(f"MATCH (e:Entity {{id: '{issuer}'}}) RETURN e.share_classes AS n")[0]["n"]


def test_a_foreign_companys_holders_get_their_share_of_it(it_db, forms):
    """Findings item 330, the 20-Fs for 2025. Tencent's title names a class; Capital Research
    writes "Common Stock" of Viking's, and only the company's record says that it files 20-Fs."""
    _held(it_db, "sec:cheetah", "CHEETAH MOBILE INC.", "0001597835", [
        ("sec:tencent", "13D/A", 235513048, 31.9, 738285417, "Class A ordinary shares, par value $0.000025 per share")])
    cover = SharesOutstanding(1551931347.0, "2025-12-31", {"A": 511244362.0, "B": 1040686985.0}, underlying=True, foreign=True,
                              ads_ratios=(("2026-04-10", 50.0, "A"),))
    assert _mark(cover, first=SharesOutstanding(1.55e9, "2025-12-31", {}, foreign=True))["set"] == 1
    assert _edges(it_db, "sec:cheetah") == {"sec:tencent": (31.9, 15.1755, 1551931347.0, "2025-12-31")}
    assert _classes(it_db, "sec:cheetah") == 2 and forms["asked"] == []
    it_db.run_command("MATCH (e:Entity {id: 'sec:cheetah'}) DETACH DELETE e")

    _held(it_db, "sec:viking", "Viking Holdings Ltd.", "0001745201", [
        ("sec:capital", "13G/A", 20439594, 6.4, 319368656, "Common Stock")])
    viking = SharesOutstanding(445678425.0, "2025-12-31", {"": 317907301.0, "SpecialShares": 127771124.0}, underlying=True, foreign=True)
    forms["0001745201"] = ["6-K", "20-F"]
    assert _mark(viking)["set"] == 1 and forms["asked"] == ["0001745201"]
    assert _edges(it_db, "sec:viking")["sec:capital"][:2] == (6.4, 4.5862) and _classes(it_db, "sec:viking") == 2
    # nobody asks about a company that files 10-Ks, whatever its country says
    it_db.run_command("MATCH (e:Entity {id: 'sec:viking'}) SET e.share_classes = null, e.country = 'BM'")
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'sec:viking'}) SET r.company_percent = null")
    forms["0001745201"] = ["10-Q", "20-F"]
    assert _mark(viking)["issuers"] == 0 and _classes(it_db, "sec:viking") is None


def test_a_count_of_depositary_shares_is_measured_by_what_one_stands_for(it_db, forms):
    # Baidu: eight shares to the depositary share, and holders who count either under one title.
    # A ratio that changes after the statements' day (2026-09-30) says nothing about them
    title = "Class A Common Stock"
    _held(it_db, "sec:baidu", "Baidu, Inc.", "0001329099", [
        ("sec:blackrock", "13G/A", 128640168, 5.7, 2256845053, title), ("sec:same", "13G/A", 16080021, 5.7, 282105632, title)])
    _mark(SharesOutstanding(2722014080.0, "2025-12-31", {"A": 2197993760.0, "B": 524020320.0}, underlying=True, foreign=True,
                            ads_ratios=(("2026-03-30", 8.0, "A"), ("2026-12-01", 16.0, "A"))))
    assert {o: e[1] for o, e in _edges(it_db, "sec:baidu").items()} == {"sec:blackrock": 4.7259, "sec:same": 4.7259}


def test_classes_that_share_unequally_are_counted_and_divide_nothing(it_db, forms):
    # Sunrise: a Class B share is a tenth of a Class A share. A value from before goes
    _held(it_db, "sec:sunrise", "Sunrise Communications AG", "0002021938", [
        ("sec:ubs", "13G", 3498295, 5.0, 69965900, "Common Stock")])
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'sec:sunrise'}) SET r.company_percent = 3.6474, r.company_shares = 95914000.0")
    forms["0002021938"] = ["20-F"]
    res = _mark(SharesOutstanding(95914000.0, "2025-12-31", {"A": 70108614.0, "B": 25805386.0}, underlying=True, foreign=True, unequal=True))
    assert (res["set"], res["cleared"], res["unequal"], res["multi_class"]) == (0, 1, 1, 1)
    assert res["lines"] == ["Sunrise Communications AG: a share of one class is a part of another's by its own report, no share of the "
                            "whole company is stated (A 70,108,614 + B 25,805,386); 1 cleared"]
    assert _edges(it_db, "sec:sunrise") == {"sec:ubs": (5.0, None, None, None)} and _classes(it_db, "sec:sunrise") == 2


def test_a_company_whose_last_report_is_old_keeps_its_number_of_classes(it_db, forms):
    """Findings item 330 — Fang Holdings' last 20-F is for 2024: no count to divide by, and General
    Atlantic's 9.8 % is of its Class A all the same, and no share of its votes."""
    from app.routers.search import get_full_profile
    _held(it_db, "sec:fang", "Fang Holdings Ltd", "0001294404", [
        ("sec:atlantic", "13D/A", 6498143, 9.8, 66307582, "Class A Ordinary Shares, par value HK$1.00 per share")])
    last = SharesOutstanding(90357329.0, "2024-12-31", {"A": 66020679.0, "B": 24336650.0}, underlying=True, foreign=True)
    with patch("app.scraper.sec_shares.newest_cover", return_value=last):
        res = _mark(None)
    assert (res["set"], res["multi_class"], res["failed"]) == (0, 1, 0)
    assert _edges(it_db, "sec:fang") == {"sec:atlantic": (9.8, None, None, None)} and _classes(it_db, "sec:fang") == 2
    read = get_full_profile("sec:fang")["owners"][0]["relationship"]["views"]
    assert read["ownership"]["of_class"] == {"name": "Class A"} and read["voting"]["pct"] is None


def test_the_companys_own_table_says_that_there_are_classes_to_ask_for(it_db, forms):
    """Findings item 330: Expedia's holders write "Common Stock", its cover counts a Class B beside
    it, and its own ownership table names holders of both (`votes_by_class`)."""
    _held(it_db, "sec:expedia", "Expedia Group, Inc.", "0001324424", [
        ("sec:street", "13G", 5745071, 5.0818, 113050852, "COMMON STOCK"), ("sec:row", "DEF 14A", None, 8.7, None, "Common Stock")],
          country="US")
    cover = SharesOutstanding(118574304.0, "2026-10-30", {"": 113050852.0, "B": 5523452.0})
    assert _mark(cover)["issuers"] == 0                                   # nobody names a class, nobody knows of one
    it_db.run_command("MATCH (e:Entity {id: 'sec:expedia'}) SET e.votes_by_class = true")
    forms["0001324424"] = []                                              # its reports are asked for the count on the day of the row
    assert _mark(cover)["set"] == 2 and _classes(it_db, "sec:expedia") == 2 and forms["asked"] == ["0001324424"]
    assert _edges(it_db, "sec:expedia") == {"sec:street": (5.0818, 4.8451, 118574304.0, "2026-10-30"),
                                            "sec:row": (8.7, 8.2947, 118574304.0, "2026-10-30")}


def test_a_company_whose_record_is_not_read_keeps_what_it_has(it_db, forms):
    _held(it_db, "sec:viking", "Viking Holdings Ltd.", "0001745201", [("sec:capital", "13G/A", 20439594, 6.4, 319368656, "Common Stock")])
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'sec:viking'}) SET r.company_percent = 4.5862")
    res = _mark(None)                                                     # no record of it: the fixture raises
    assert (res["failed"], res["cleared"]) == (1, 0) and _edges(it_db, "sec:viking")["sec:capital"][1] == 4.5862


def test_a_class_only_a_filing_group_names_is_a_class_of_the_company(it_db, forms):
    """Findings item 400: Tradeweb's single holders say "Common Stock", its
    13D group "Class A Common Stock". Nobody asked for the classes, and the
    company counted as one of a single class: the group's percentage of Class
    A was shown as its votes."""
    from app.scraper import company_share
    from app.scraper.sec_writer import _upsert_owns_sec, _upsert_voting_group
    _seed(it_db, holders={"sec:price": ("Entity", 16832836, 15.01, None, "COMMON STOCK", None),
                          "sec:gone": ("Entity", 1000000, 0.9, None, "Class A Common Stock", "2026-03-31")})
    counts = {"A": 112144146.0, "B": 96933192.0, "C": 18000000.0, "D": 5056868.0}

    def mark():
        # LSEG's count is of the 236,170,693 shares there were in January 2025
        with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail",
                   return_value=SharesOutstanding(sum(counts.values()), "2026-10-22", counts)), \
             patch("app.scraper.sec_shares.SharesOverTime.classes_at",
                   return_value=SharesOutstanding(236170693.0, "2025-01-31", {"A": 116163963.0, "B": 96933192.0, "C": 18000000.0, "D": 5073538.0})):
            company_share.mark_all()
        return it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) RETURN e.share_classes AS n")[0]["n"]
    assert mark() is None                       # only a holding that has ended names one
    gid = _upsert_voting_group(subject_id=SDH, subject_name="Smith Douglas Homes Corp", roster=["One plc", "Two Ltd"],
                               source_id=SID, filer="One plc")
    _upsert_owns_sec(owner_id=gid, owned_id=SDH, source_id=SID, owner_label="VotingGroup", ownership_type="controlling",
                     file_date="2025-03-10", stake_percent=None, bloc_percent=50.8, voting_shares=119921521,
                     share_class="Class A Common Stock", filing_type="13D/A", source_url="https://www.sec.gov/x-index.htm")
    assert mark() == 4
    assert _edges(it_db)["sec:price"][:2] == (15.01, pytest.approx(7.25, abs=0.01))
    # what its parties hold together is a part of the company like another holder's (findings item 394)
    assert _edges(it_db)[gid] == (None, pytest.approx(51.66, abs=0.01), 232134206.0, "2026-10-22")


def test_a_filing_groups_share_of_the_company_is_what_its_parties_own(it_db):
    """Findings item 394. The shares of others it votes are theirs, and a party's line that repeats the
    bloc's percentage has no count of its own to divide."""
    from app.scraper import company_share
    from app.scraper.sec_writer import _upsert_owns_sec, _upsert_voting_group
    _seed(it_db, holders={"sec:party": ("Person", None, None, None, CLASS_A, None)})
    it_db.run_command("MATCH (:Person {id: 'sec:party'})-[r:OWNS]->(:Entity) SET r.bloc_percent = 47.8, r.voting_shares = 4000000")
    gid = _upsert_voting_group(subject_id=SDH, subject_name="Smith Douglas Homes Corp", roster=["One plc", "Two Ltd"],
                               source_id=SID, filer="One plc")

    def share(**kw):
        _upsert_owns_sec(owner_id=gid, owned_id=SDH, source_id=SID, owner_label="VotingGroup", ownership_type="controlling",
                         file_date="2026-11-14", stake_percent=None, share_class=CLASS_A, filing_type="13D/A", **kw)
        company_share.mark_issuer(SDH, CLASSES, COVER)
        return _edges(it_db)[gid][1]
    assert share(bloc_percent=47.8, voting_shares=4000000) == pytest.approx(7.87, abs=0.01)            # written before it said whose
    assert share(bloc_percent=47.8, voting_shares=4000000, shares=4000000) == pytest.approx(7.87, abs=0.01)
    assert share(bloc_percent=47.8, voting_shares=4000000, shares=3000000) == pytest.approx(5.9, abs=0.01)
    assert _edges(it_db)["sec:party"] == (None, None, None, None)


def test_shares_nobody_has_issued_yet_are_in_their_holders_denominator_alone(it_db):
    """Findings item 394. Cox's count on Charter is units of Charter's holding company: in the total of its own 28.7 %, on
    no cover. Dodge & Cox counts shares there are, and Charter has bought some back since."""
    from app.scraper import company_share
    from app.scraper.sec_writer import _upsert_owns_sec, _upsert_voting_group
    a = "Class A Common Stock, $.001 par value"
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    _held(it_db, "sec:charter", "Charter Communications, Inc.", "0001091667", [
        ("sec:dodge", "13G/A", 15032214, 12.6, 119303286, a), ("sec:explains", "13G/A", 6736226, 5.9, None, a),
        ("sec:again", "13G/A", 10000000, 8.1, 123456790, a), ("sec:advance", "13D/A", 18647794, 14.35, None, a)], country="US")
    it_db.run_command("MATCH (:Entity {id: 'sec:dodge'})-[r:OWNS]->(:Entity) SET r.event_date = '2026-06-30'")
    it_db.run_command("MATCH (:Entity {id: 'sec:advance'})-[r:OWNS]->(:Entity) SET r.event_date = '2026-08-19'")
    it_db.run_command("MATCH (:Entity {id: 'sec:explains'})-[r:OWNS]->(:Entity) SET r.held_shares = 5180671, r.held_percent = 4.5")
    it_db.run_command("MATCH (:Entity {id: 'sec:again'})-[r:OWNS]->(:Entity) SET r.filed_stake_percent = 7.9")
    cox = _upsert_voting_group(subject_id="sec:charter", subject_name="Charter Communications, Inc.", source_id=SID,
                               roster=["Cox Enterprises, Inc.", "Cox Family Voting Trust"], filer="Cox Enterprises, Inc.")
    _upsert_owns_sec(owner_id=cox, owned_id="sec:charter", source_id=SID, owner_label="VotingGroup", ownership_type="controlling",
                     file_date="2026-09-30", event_date="2026-09-28", stake_percent=None, bloc_percent=28.7, voting_shares=46153885,
                     shares=46153885, share_class=a, filing_type="13D/A", source_url="https://www.sec.gov/x-index.htm")
    now = SharesOutstanding(114454222.0, "2026-09-30", {"A": 114454221.0, "B": 1.0})
    june = SharesOutstanding(119277493.0, "2026-06-30", {"A": 119277492.0, "B": 1.0})

    def mark(**then):
        with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=now), \
             patch("app.scraper.sec_shares.SharesOverTime.classes_at", **then) as classes_at:
            done = company_share.mark_all()
        return (done["set"], done["kept"], done["failed"]), sorted({c.args[0] for c in classes_at.call_args_list})
    # one explains its count and one is divided by the issuer's own total: nobody is asked for these
    assert mark(return_value=june) == ((5, 0, 0), ["2026-06-30", "2026-08-19", "2026-09-28"])
    marked = _edges(it_db, "sec:charter")
    assert marked == {cox: (None, 28.737, 160608107.0, "2026-09-30"), "sec:dodge": (12.6, 13.1338, 114454222.0, "2026-09-30"),
                      "sec:advance": (14.35, 14.35, 129949784.0, "2026-09-30"),      # counted in whole shares
                      "sec:explains": (5.9, 5.8066, 116009777.0, "2026-09-30"), "sec:again": (8.1, 8.7371, 114454222.0, "2026-09-30")}
    assert mark(return_value=june)[0] == (0, 5, 0)
    assert mark(side_effect=RuntimeError("503"))[0] == (0, 0, 1) and _edges(it_db, "sec:charter") == marked


def test_an_issuer_edgar_does_not_answer_for_keeps_what_it_has_and_the_pass_goes_on(it_db):
    from app.scraper import company_share
    _seed(it_db)
    company_share.mark_issuer(SDH, CLASSES, COVER)
    with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", side_effect=RuntimeError("503")):
        res = company_share.mark_all()
    assert (res["failed"], res["set"], res["cleared"]) == (1, 0, 0)
    assert _edges(it_db)["sec:bradbury"][1] == pytest.approx(75.17, abs=0.01)
