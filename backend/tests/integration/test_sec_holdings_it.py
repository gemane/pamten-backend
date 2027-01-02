"""
Real-ArcadeDB tests for filer-side SEC ingestion.

The unit tests mock the network and prove the parsing; these prove the writes —
that holdings become OWNS edges pointing OUT of the filer, that an exited stake
is stored as history rather than as a current position, and that re-running
doesn't duplicate anything.

EDGAR is mocked here (no network in CI); only the graph is real.
"""
from unittest.mock import patch

import pytest

from app.scraper import ownership_filings, runner, runner_sec, runner_sec_filings
from tests.scraper import filer_records

pytestmark = pytest.mark.integration


HOLDINGS = [
    {"subject_cik": "0000859737", "subject_name": "Hologic Inc", "stake_percent": 7.49,
     "file_date": "2026-04-30", "form_type": "SCHEDULE 13G", "until": None,
     "source_url": "https://sec.gov/x/1"},
    {"subject_cik": "0000821189", "subject_name": "EOG Resources Inc", "stake_percent": 10.01,
     "file_date": "2025-06-05", "form_type": "SCHEDULE 13G", "until": "2026-03-26",
     "source_url": "https://sec.gov/x/2"},
]


def _run(it_db, holdings=None, cik="0002100119", name="VANGUARD CAPITAL MANAGEMENT LLC",
         succeeds=None, succeeds_name="VANGUARD GROUP INC"):
    names = {cik: name}
    if succeeds:
        names[succeeds] = succeeds_name
    with patch("app.scraper.sec_filer.fetch_filer_name", side_effect=lambda c: names.get(c)), \
         patch("app.scraper.sec_holdings.fetch_filer_holdings",
               return_value=HOLDINGS if holdings is None else holdings), \
         patch("app.scraper.sec_13f.fetch_affiliated_managers", return_value=[]), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        return runner_sec_filings.run_sec_holdings(cik, succeeds_cik=succeeds)


def _edges(it_db) -> list[dict]:
    """All OWNS edges as plain dicts.

    Filtered in Python rather than SQL: ArcadeDB drops null properties entirely
    (a current holding has no `until` key at all, rather than `until = null`),
    and float equality in a WHERE clause doesn't match a stored double.
    """
    return [{k: v for k, v in r.items() if not k.startswith("@")}
            for r in it_db.run_sql("SELECT FROM OWNS")]


def _edge_with_stake(it_db, stake: float) -> dict | None:
    return next((e for e in _edges(it_db) if e.get("stake_percent") == stake), None)


def test_holdings_become_edges_out_of_the_filer(it_db):
    result = _run(it_db)
    assert result["status"] == "ok"
    assert result["total"] == 2

    rows = it_db.run_sql(
        "SELECT name FROM (SELECT expand(out('OWNS')) FROM Entity "
        "WHERE sec_cik = '0002100119')")
    assert {r["name"] for r in rows} == {"Hologic Inc", "EOG Resources Inc"}


def test_a_live_stake_is_current_and_carries_its_percent(it_db):
    _run(it_db)
    edge = _edge_with_stake(it_db, 7.49)
    assert edge is not None
    assert not edge.get("until"), "a live holding must not carry an end date"
    assert edge["source_url"] == "https://sec.gov/x/1"


def test_an_exited_stake_is_recorded_as_history(it_db):
    # The Vanguard case: a later 0% amendment means the holding ended. Storing it
    # as current would claim ownership the filer has explicitly disclaimed.
    _run(it_db)
    edge = _edge_with_stake(it_db, 10.01)
    assert edge is not None
    assert edge.get("until") == "2026-03-26"
    assert result_count(it_db) == 2


def result_count(it_db) -> int:
    return len(_edges(it_db))


def test_rerunning_does_not_duplicate_edges(it_db):
    _run(it_db)
    first = result_count(it_db)
    _run(it_db)
    assert result_count(it_db) == first, "a second run duplicated the edges"


def test_a_subject_already_in_the_graph_is_reused_not_duplicated(it_db):
    it_db.run_command(
        "CREATE (e:Entity {id:'lei:HOLOGIC', name:'HOLOGIC INC', "
        "name_normalized:'hologic', type:'company', sec_cik:'0000859737'})")
    _run(it_db)
    rows = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0000859737'")
    assert len(rows) == 1, "the subject was created a second time instead of matched on CIK"
    assert rows[0]["id"] == "lei:HOLOGIC"


def test_succession_links_the_old_filer_to_the_new_one(it_db):
    result = _run(it_db, succeeds="0000102909")
    assert result["succession"] == {"predecessor": "VANGUARD GROUP INC",
                                    "successor": "VANGUARD CAPITAL MANAGEMENT LLC"}
    rows = it_db.run_sql(
        "SELECT name FROM (SELECT expand(out('SUCCEEDED_BY')) FROM Entity "
        "WHERE sec_cik = '0000102909')")
    assert [r["name"] for r in rows] == ["VANGUARD CAPITAL MANAGEMENT LLC"]


def test_no_succession_edge_without_the_flag(it_db):
    _run(it_db)
    assert it_db.run_sql("SELECT count(*) AS n FROM SUCCEEDED_BY")[0]["n"] == 0


def test_an_unknown_filer_writes_nothing(it_db):
    with patch("app.scraper.sec_filer.fetch_filer_name", return_value=None), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        result = runner_sec_filings.run_sec_holdings("0009999999")
    assert result["status"] == "no_results"
    assert result_count(it_db) == 0


# ── Affiliated managers ───────────────────────────────────────────────────────
#
# Modelled as RELATED_TO{relation:'affiliate'}, deliberately not OWNS: a 13F cover
# page naming another manager establishes group membership, not ownership. Writing
# it as ownership would invent a fact the filing doesn't support.

AFFILIATES = [
    {"cik": "0002100119", "name": "VANGUARD CAPITAL MANAGEMENT LLC",
     "source_url": "https://sec.gov/13fnt", "source_date": "2026-05-08", "form_type": "13F-NT"},
    {"cik": "0000933478", "name": "VANGUARD FIDUCIARY TRUST CO",
     "source_url": "https://sec.gov/13fnt", "source_date": "2026-05-08", "form_type": "13F-NT"},
]


def _run_with_affiliates(affiliates=None, holdings=None):
    with patch("app.scraper.sec_filer.fetch_filer_name", return_value="VANGUARD GROUP INC"), \
         patch("app.scraper.sec_holdings.fetch_filer_holdings", return_value=holdings or []), \
         patch("app.scraper.sec_13f.fetch_affiliated_managers",
               return_value=AFFILIATES if affiliates is None else affiliates), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        return runner_sec_filings.run_sec_holdings("0000102909")


def test_affiliates_are_linked_with_a_named_relation(it_db):
    result = _run_with_affiliates()
    assert result["affiliates"] == 2

    rows = it_db.run_sql(
        "SELECT name FROM (SELECT expand(out('RELATED_TO')) FROM Entity WHERE sec_cik='0000102909')")
    assert {r["name"] for r in rows} == {"VANGUARD CAPITAL MANAGEMENT LLC",
                                         "VANGUARD FIDUCIARY TRUST CO"}


def test_a_filer_and_a_co_manager_who_are_people(it_db):
    # findings item 368: the same command for a trustee who files in their own name, beside a colleague
    records = {"9990001": filer_records.person("DOE JANE M"), "9990002": filer_records.person("ROE RICHARD")}
    with patch("app.scraper.sec_client._submissions", side_effect=lambda cik: records.get(cik.lstrip("0"), {})), \
         patch("app.scraper.sec_holdings.fetch_filer_holdings", return_value=HOLDINGS[:1]), \
         patch("app.scraper.sec_13f.fetch_affiliated_managers", return_value=[
             {"cik": "0009990002", "name": "ROE RICHARD", "source_url": "https://sec.gov/13f"},
             {"cik": "0000933478", "name": "VANGUARD FIDUCIARY TRUST CO", "source_url": "https://sec.gov/13f"}]), \
         patch.object(ownership_filings, "_record_sec_industry") as industry, \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        result = runner_sec_filings.run_sec_holdings("0009990001")
    assert (result["total"], result["affiliates"]) == (1, 2)
    held = it_db.run_command("MATCH (p:Person)-[r:OWNS]->(e:Entity) RETURN p.id AS id, p.full_name AS n, e.name AS e, r.stake_percent AS pct")
    assert [(r["id"], r["n"], r["e"], r["pct"]) for r in held] == [("sec:0009990001", "Jane M Doe", "Hologic Inc", 7.49)]
    beside = it_db.run_command("MATCH (:Person {id:'sec:0009990001'})-[r:RELATED_TO]->(b) RETURN labels(b)[0] AS kind, b.id AS id")
    assert sorted((r["kind"], r["id"]) for r in beside) == [("Entity", "sec:0000933478"), ("Person", "sec:0009990002")]
    assert [c.args[0] for c in industry.call_args_list] == ["sec:0000859737"]            # the company held, nobody else


def test_the_relation_is_labelled_and_sourced(it_db):
    _run_with_affiliates()
    edges = [{k: v for k, v in r.items() if not k.startswith("@")}
             for r in it_db.run_sql("SELECT FROM RELATED_TO")]
    assert edges and all(e["relation"] == "affiliate" for e in edges)
    assert all(e.get("source_url") == "https://sec.gov/13fnt" for e in edges)


def test_affiliation_is_not_written_as_ownership(it_db):
    # The whole point of the modelling choice.
    _run_with_affiliates()
    assert it_db.run_sql("SELECT count(*) AS n FROM OWNS")[0]["n"] == 0


def test_rerunning_does_not_duplicate_affiliate_edges(it_db):
    _run_with_affiliates()
    first = it_db.run_sql("SELECT count(*) AS n FROM RELATED_TO")[0]["n"]
    _run_with_affiliates()
    assert it_db.run_sql("SELECT count(*) AS n FROM RELATED_TO")[0]["n"] == first


def test_an_affiliate_already_in_the_graph_is_matched_on_cik(it_db):
    it_db.run_command(
        "CREATE (e:Entity {id:'vcm', name:'Vanguard Capital Management', "
        "name_normalized:'vanguard capital management', type:'company', sec_cik:'0002100119'})")
    _run_with_affiliates()
    rows = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0002100119'")
    assert len(rows) == 1 and rows[0]["id"] == "vcm"


def test_a_filer_listing_itself_is_skipped(it_db):
    self_ref = [{"cik": "0000102909", "name": "VANGUARD GROUP INC",
                 "source_url": "u", "source_date": "2026-05-08", "form_type": "13F-NT"}]
    result = _run_with_affiliates(affiliates=self_ref)
    assert result["affiliates"] == 0
    assert it_db.run_sql("SELECT count(*) AS n FROM RELATED_TO")[0]["n"] == 0


# ── The issuer-side path closes an exit too (reported 2026-08-28) ────────────
# `fetch_ownership_filings` had no zero-percent handling at all — its filer-side
# sibling above has had it since the beginning. Vanguard's realignment 13G/As
# report 0 in every power row, and eighteen went into the graph as live
# "owns 0.0%" edges instead of closing the position.

def _write_issuer_side(it_db, filings, holdings=None):
    """Drive the issuer-side writer with parsed filings, as a scrape would."""
    from unittest.mock import patch
    data = {"name": "Apple Inc", "cik": "0000320193",
            "ownership_filings": filings, "executives": [], "holdings": holdings or []}
    with patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
         patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"), \
         patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.sec_lookup._exact_name_registrant", return_value=None):
        # a group member without a CIK is looked up at EDGAR (findings item 280)
        return runner_sec.run_scrape_sec_edgar("Apple Inc")


def _filing(**over):
    base = {"investor_name": "The Vanguard Group", "investor_cik": "0000102909",
            "form_type": "SCHEDULE 13G/A", "file_date": "2025-02-10",
            "stake_percent": 7.48, "bloc_percent": None, "ownership_type": "minority",
            "share_class": "Common Stock", "shares": None, "shares_outstanding": None,
            "voting_shares": None, "is_individual": False, "until": None,
            "source_url": "https://sec.gov/x/1", "group_members": []}
    base.update(over)
    return base


def test_an_issuer_side_exit_closes_the_holding(it_db):
    _write_issuer_side(it_db, [_filing(until="2026-03-26")])
    edge = _edge_with_stake(it_db, 7.48)
    assert edge is not None, "the position must stay in the timeline, not vanish"
    assert edge.get("until") == "2026-03-26"


def test_a_live_issuer_side_holding_stays_current(it_db):
    _write_issuer_side(it_db, [_filing()])
    edge = _edge_with_stake(it_db, 7.48)
    assert edge is not None and edge.get("until") is None


def _websites(it_db) -> dict:
    return {r["name"]: r.get("website")
            for r in it_db.run_sql("SELECT name, website FROM Entity")}


def test_the_website_reaches_the_filer_and_its_subjects(it_db):
    # The submissions document is already fetched (and cached) for the name,
    # country and headquarters — the website rides along for free, on the
    # filer AND on every subject with a CIK. First writer wins thereafter.
    with patch("app.scraper.sec_filer.fetch_filer_website",
               side_effect=lambda c: f"https://cik-{c.lstrip('0')}.example.com/"):
        _run(it_db)
    sites = _websites(it_db)
    assert sites["VANGUARD CAPITAL MANAGEMENT LLC"] == "https://cik-2100119.example.com/"
    assert sites["Hologic Inc"] == "https://cik-859737.example.com/"
    assert sites["EOG Resources Inc"] == "https://cik-821189.example.com/"

    # A later run with a different answer must not clobber what is stored.
    with patch("app.scraper.sec_filer.fetch_filer_website",
               return_value="https://usurper.example.com/"):
        _run(it_db)
    assert _websites(it_db)["Hologic Inc"] == "https://cik-859737.example.com/"


# ── A stake restated against the issuer's newest total (2026-10-04) ──────────
# Bevco's 2020 count against AB InBev's 2026 total: the edge and the claim
# carry the restated percentage, the new total and where that total is from;
# a later write without a restatement clears the date.

def test_a_restated_stake_carries_its_denominator_date(it_db):
    _write_issuer_side(it_db, [_filing(stake_percent=5.2158, shares=102862718,
                                       shares_outstanding=1972133054,
                                       denominator_date="2026-05-15")])
    edge = _edge_with_stake(it_db, 5.2158)
    assert edge is not None
    assert edge.get("shares_outstanding") == 1972133054
    assert edge.get("denominator_date") == "2026-05-15"
    claim = it_db.run_sql("SELECT FROM Claim WHERE kind = 'owns'")[0]
    assert claim.get("denominator_date") == "2026-05-15"

    # the holder files again, its own total current: no restatement, no date
    _write_issuer_side(it_db, [_filing(stake_percent=5.3, shares=102862718,
                                       shares_outstanding=1940000000,
                                       denominator_date=None)])
    edge = _edge_with_stake(it_db, 5.3)
    assert edge is not None and edge.get("denominator_date") is None
    assert it_db.run_sql("SELECT FROM Claim WHERE kind = 'owns'")[0].get("denominator_date") is None


def test_the_date_of_event_is_written_and_follows_the_newest_filing(it_db):
    _write_issuer_side(it_db, [_filing(event_date="2025-12-31")])
    edge = _edge_with_stake(it_db, 7.48)
    assert edge.get("event_date") == "2025-12-31"
    assert edge.get("source_date") == "2025-02-10"          # the filing date stays its own fact
    assert it_db.run_sql("SELECT FROM Claim WHERE kind = 'owns'")[0].get("event_date") == "2025-12-31"
    # the next amendment states another day — and one without a date leaves none behind
    _write_issuer_side(it_db, [_filing(event_date="2026-03-31", file_date="2026-04-20")])
    assert _edge_with_stake(it_db, 7.48).get("event_date") == "2026-03-31"
    _write_issuer_side(it_db, [_filing(event_date=None, file_date="2026-07-20")])
    assert _edge_with_stake(it_db, 7.48).get("event_date") is None


def test_the_filer_side_holding_carries_its_date_of_event(it_db):
    _run(it_db, holdings=[{"subject_cik": "0000320193", "subject_name": "Apple Inc",
                           "stake_percent": 7.48, "file_date": "2026-04-20",
                           "event_date": "2026-03-31", "form_type": "SCHEDULE 13G/A",
                           "filing_type": "13G/A", "until": None,
                           "source_url": "https://sec.gov/x/3"}])
    assert _edge_with_stake(it_db, 7.48).get("event_date") == "2026-03-31"


def test_a_scraped_company_s_own_holdings_and_a_voting_group_carry_the_date(it_db):
    # what the scraped company files about others, and a bloc over it
    holding = {"subject_cik": "0000789019", "subject_name": "Microsoft Corp",
               "stake_percent": 6.25, "file_date": "2026-04-20", "event_date": "2026-03-31",
               "form_type": "SCHEDULE 13G/A", "filing_type": "13G/A", "until": None,
               "source_url": "https://sec.gov/x/4"}
    bloc = _filing(investor_name="Brc S.A R.L.", investor_cik="0001301486",
                   form_type="SCHEDULE 13D/A", stake_percent=None, bloc_percent=52.3,
                   voting_shares=1033081237, event_date="2026-05-13",
                   group_members=[{"name": "Stichting Anheuser-Busch InBev", "cik": None,
                                   "source": "xml", "type_code": "OO"}], voting_pact=True)
    with patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"):
        _write_issuer_side(it_db, [bloc], holdings=[holding])
    assert _edge_with_stake(it_db, 6.25).get("event_date") == "2026-03-31"
    assert _edge_with_stake(it_db, 6.25).get("filing_type") == "13G/A"
    group_edge = next(e for e in _edges(it_db) if e.get("bloc_percent") == 52.3)
    assert group_edge.get("event_date") == "2026-05-13"


def _cusip(it_db, cik="0000859737") -> str | None:
    [row] = it_db.run_sql(f"SELECT cusip FROM Entity WHERE sec_cik = '{cik}'")
    return row.get("cusip")


def _stated(it_db) -> dict:
    """filer CIK → the cover CUSIP on its edge to Hologic."""
    rows = it_db.run_query("MATCH (a)-[r:OWNS]->(e:Entity {sec_cik: '0000859737'}) "
                           "RETURN a.sec_cik AS a, r.cover_cusip AS c")
    return {r.get("a"): r.get("c") for r in rows}


HOLOGIC, EOG = HOLDINGS[0], dict(HOLDINGS[1], until=None)
FILERS = {"brandes": ("0001015079", "BRANDES INVESTMENT PARTNERS, LP"), "blackrock": ("0001364742", "BlackRock Inc."),
          "wasatch": ("0000814133", "Wasatch Advisors LP")}


def _files(it_db, who, *holdings):
    cik, name = FILERS[who]
    _run(it_db, holdings=[dict(h, source_url=f"{h['source_url']}/{who}") for h in holdings], cik=cik, name=name)


def test_a_holding_gives_its_subject_the_covers_cusip_and_keeps_it_on_the_edge(it_db):
    # findings item 71: the cover's CUSIP is the securities bridge's input; before
    # 2026-11-07 a filer's scrape dropped it, so only the issuer's own scrape kept one
    _run(it_db, holdings=[dict(HOLOGIC, subject_cusip="436440101")])
    assert _cusip(it_db) == "436440101"
    assert _stated(it_db) == {"0002100119": "436440101"}       # the statement's own word (item 178)


def test_another_companys_cusip_leaves_the_node_once_its_own_holders_state_theirs(it_db):
    # findings item 178: Brandes' 13G/A about Orion Group Holdings states Utah Medical's
    # CUSIP and was read first; BlackRock's and Wasatch's state Orion's own. Here Hologic
    # plays Orion and EOG Utah Medical.
    theirs, own = "917488108", "436440101"
    _files(it_db, "blackrock", dict(EOG, subject_cusip=theirs))
    _files(it_db, "wasatch", dict(EOG, subject_cusip=theirs))
    _files(it_db, "brandes", dict(HOLOGIC, subject_cusip=theirs))
    assert _cusip(it_db) == theirs                       # the only statement about it: its word stands
    _files(it_db, "blackrock", dict(EOG, subject_cusip=theirs), dict(HOLOGIC, subject_cusip=own))
    assert _cusip(it_db) == own                          # two holders name it for EOG, one for Hologic
    assert _cusip(it_db, "0000821189") == theirs         # ... and EOG keeps its own
    _files(it_db, "brandes", dict(HOLOGIC, subject_cusip=theirs))
    assert _cusip(it_db) == own                          # read again: the order of reading no longer decides
    assert _stated(it_db) == {"0001015079": theirs, "0001364742": own}


def test_a_companys_own_other_cusip_does_not_replace_the_first(it_db):
    # a second class, a new code after a split, a foreign share's code: which of a
    # company's own CUSIPs is the current one the covers do not say — "most holders"
    # changed 45 of dev's 1,213 nodes and lost seven LEI links
    _run(it_db, holdings=[dict(HOLOGIC, subject_cusip="436440101")])
    _files(it_db, "blackrock", dict(HOLOGIC, subject_cusip="436440200"))
    _files(it_db, "wasatch", dict(HOLOGIC, subject_cusip="436440200"))
    assert _cusip(it_db) == "436440101"


def test_another_companys_cusip_stays_while_no_statement_names_the_nodes_own(it_db):
    # nothing to put in its place: the securities bridge decides between the two
    # registrants (`gleif_isin._refuse_rival_registrants`)
    _files(it_db, "blackrock", dict(EOG, subject_cusip="917488108"))
    _files(it_db, "wasatch", dict(EOG, subject_cusip="917488108"))
    _files(it_db, "brandes", dict(HOLOGIC, subject_cusip="917488108"))
    assert _cusip(it_db) == "917488108"


def test_a_statement_without_a_cusip_takes_its_predecessors_off_the_edge(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, subject_cusip="436440101")])
    _run(it_db, holdings=[dict(HOLOGIC, file_date="2026-09-30", source_url="https://sec.gov/x/1b")])
    assert _stated(it_db) == {"0002100119": None} and _cusip(it_db) == "436440101"


def test_an_edge_carries_the_cusip_of_the_statement_it_cites(it_db):
    _run(it_db, holdings=[dict(HOLOGIC, subject_cusip="436440101")])
    [node] = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0000859737'")
    [filer] = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0002100119'")
    # a statement the writer let the edge's own stand against leaves no word on it
    ownership_filings._keep_cover_cusip(node["id"], "436440200", owner_id=filer["id"], source_url="https://sec.gov/x/other")
    assert _stated(it_db) == {"0002100119": "436440101"}
    ownership_filings._keep_cover_cusip(node["id"], "436440200", owner_id=filer["id"], source_url=HOLOGIC["source_url"])
    assert _stated(it_db) == {"0002100119": "436440200"}
    # ... and only the holder's own edge takes it
    _files(it_db, "blackrock", dict(HOLOGIC, subject_cusip="436440101"))
    assert _stated(it_db) == {"0002100119": "436440200", "0001364742": "436440101"}
    ownership_filings._keep_cover_cusip(node["id"], "436440309", owner_id=filer["id"],
                                 source_url=HOLOGIC["source_url"] + "/blackrock")
    assert _stated(it_db) == {"0002100119": "436440200", "0001364742": "436440101"}


def test_the_issuers_own_scrape_keeps_each_statements_cusip(it_db):
    first = _filing(issuer_cusip="037833100", source_url="https://sec.gov/x/t")
    others = [_filing(investor_name=n, investor_cik=c, issuer_cusip="037833209", source_url=f"https://sec.gov/x/{c}")
              for n, c in (("BlackRock Inc.", "0001364742"), ("Wasatch Advisors LP", "0000814133"))]
    _write_issuer_side(it_db, [first, *others])
    assert _cusip(it_db, "0000320193") == "037833100"
    from app.scraper.gleif_isin import _holders_stating
    [node] = it_db.run_sql("SELECT id FROM Entity WHERE sec_cik = '0000320193'")
    assert (_holders_stating(node["id"], "037833209"), _holders_stating(node["id"], "037833100")) == (2, 1)


def test_a_holding_without_a_cusip_writes_none(it_db):
    _run(it_db, holdings=[HOLDINGS[0]])
    [row] = it_db.run_sql("SELECT cusip FROM Entity WHERE sec_cik = '0000859737'")
    assert row.get("cusip") is None


# A group member's filing read from the filer side (findings item 98): the
# bloc's 52.3 % is voting power, never the member's stake — through both
# writers of filer-side holdings.
BLOC_HOLDING = {"subject_cik": "0001668717", "subject_name": "Anheuser-Busch InBev SA/NV",
                "stake_percent": None, "bloc_percent": 52.3, "file_date": "2026-05-15",
                "event_date": "2026-05-13", "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A",
                "until": None, "source_url": "https://sec.gov/x/brc"}


def _bloc_edge(it_db):
    return next(e for e in _edges(it_db) if e.get("source_url") == "https://sec.gov/x/brc")


def test_the_holdings_run_writes_a_members_bloc_as_voting_power(it_db):
    _run(it_db, holdings=[BLOC_HOLDING], cik="0001301486", name="BRC S.a.R.L.")
    edge = _bloc_edge(it_db)
    assert edge.get("stake_percent") is None and edge.get("bloc_percent") == 52.3


def test_a_scraped_companys_own_holding_writes_a_members_bloc_as_voting_power(it_db):
    _write_issuer_side(it_db, [], holdings=[BLOC_HOLDING])
    edge = _bloc_edge(it_db)
    assert edge.get("stake_percent") is None and edge.get("bloc_percent") == 52.3


def test_a_parent_filing_with_its_own_subsidiaries_is_a_joint_filing(it_db):
    # findings item 103 (the user's choice of 2026-11-11): Berkshire's 13D/A on
    # DaVita names Buffett, National Indemnity, GEICO … and no agreement over the
    # votes — one holder with its affiliates: a "Joint filing", not a "Voting
    # group". Its figure is what the nine hold together, not one holder's stake (item 394).
    family = _filing(investor_name="BERKSHIRE HATHAWAY INC", investor_cik="0001067983",
                     form_type="SCHEDULE 13D/A", stake_percent=None, bloc_percent=45.0,
                     group_members=[{"name": "Warren E. Buffett", "cik": None, "source": "xml", "type_code": "IN"},
                                    {"name": "National Indemnity Company", "cik": None, "source": "xml",
                                     "type_code": "IC"}], voting_pact=False)
    with patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"):
        _write_issuer_side(it_db, [family])
    [g] = it_db.run_command("MATCH (g:VotingGroup)-[r:OWNS]->() RETURN g.kind AS kind, g.name AS name, "
                            "g.description AS d, r.stake_percent AS stake, r.bloc_percent AS votes")
    assert g["kind"] == "joint_filing" and g["name"] == "Joint filing · BERKSHIRE HATHAWAY INC and 2 affiliates"
    assert "no agreement over the votes" in g["d"]
    assert (g["stake"], g["votes"]) == (None, 45.0)


# ── the kind of holding (findings item 191) ────────────────────────────────────

def _kind(subject):
    from app.db.arcadedb import run_query
    return [r["t"] for r in run_query(
        "MATCH (a)-[r:OWNS]->(b:Entity {name: $n}) RETURN r.ownership_type AS t", {"n": subject})]


def test_a_holding_is_written_as_the_kind_its_stake_says(it_db):
    from app.scraper.mapper import derive_ownership_type
    rows = [{**HOLDINGS[0], "subject_name": "Dreyers Grand Ice Cream", "subject_cik": "0000890929",
             "stake_percent": 100.0, "filing_type": "13D/A",
             "ownership_type": derive_ownership_type(100.0, "SCHEDULE 13D/A")}]
    _run(it_db, holdings=rows, cik="0000071252", name="NESTLE SA")
    assert _kind("Dreyers Grand Ice Cream") == ["full"]


def test_a_majority_stake_stays_majority_when_the_holder_is_read_again(it_db):
    # Baidu's 50.57 % of iQIYI: the holder's scrape wrote 'minority' every time
    from app.scraper.mapper import derive_ownership_type
    row = {**HOLDINGS[0], "subject_name": "IQIYI, INC.", "subject_cik": "0001722608", "stake_percent": 50.57,
           "filing_type": "13D/A", "ownership_type": derive_ownership_type(50.57, "SCHEDULE 13D/A")}
    _run(it_db, holdings=[row], cik="0001329099", name="Baidu, Inc.")
    assert _kind("IQIYI, INC.") == ["majority"]
    _run(it_db, holdings=[row], cik="0001329099", name="Baidu, Inc.")
    assert _kind("IQIYI, INC.") == ["majority"]


def test_the_filer_side_keeps_the_issuers_restatement_of_the_same_statement(it_db):
    """Findings item 208: Lennar's scrape restated Berkshire's 13G/A 12.5 % to
    12.3709 % of the newest total; Berkshire's own holdings read must not
    write 12.5 % back (each turn was a StakeHistory row)."""
    acc = "000119312526417254/0001193125-26-417254-index.htm"
    holding = {"subject_cik": "0000920760", "subject_name": "Lennar Corp", "stake_percent": 12.5,
               "shares": 26034436, "shares_outstanding": 208275000, "file_date": "2026-11-14",
               "form_type": "SCHEDULE 13G/A", "filing_type": "13G/A", "until": None,
               "source_url": f"https://www.sec.gov/Archives/edgar/data/1067983/{acc}"}
    _run(it_db, holdings=[holding], cik="0001067983", name="BERKSHIRE HATHAWAY INC")
    it_db.run_sql("UPDATE OWNS SET stake_percent = 12.3709, shares_outstanding = 210448940, "
                  "denominator_date = '2026-11-16', "
                  f"source_url = 'https://www.sec.gov/Archives/edgar/data/920760/{acc}'")
    _run(it_db, holdings=[holding], cik="0001067983", name="BERKSHIRE HATHAWAY INC")
    [e] = [e for e in _edges(it_db) if e.get("until") is None]
    assert (e["stake_percent"], e["denominator_date"]) == (12.3709, "2026-11-16")
