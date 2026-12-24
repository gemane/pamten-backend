"""Form 13F writes, against a real ArcadeDB (EDGAR mocked).

The unit tests prove the fetching and parsing; these prove what lands: holder
edges with counts, dollars and computed percentages, one node per filer however
many forms it appears in, the CUSIP stamp, and idempotent re-runs.
"""
from unittest.mock import patch

import pytest

from app.scraper import runner, runner_sec_filings

pytestmark = pytest.mark.integration


HOLDERS = {
    "cusip_seen": "84615Q103", "cusips_seen": ["84615Q103"], "period": "2026-06-30",
    "filings_total": 91, "filings_fetched": 2,
    "holders": [
        {"filer_cik": "1713833", "filer_name": "Gigafund Management Company, LLC",
         "shares": 171826745, "value_usd": 29358317651, "share_class": "CLASS A COM STK",
         "period": "2026-06-30",
         "source_url": "https://www.sec.gov/Archives/edgar/data/1713833/x-index.htm"},
        {"filer_cik": "1166588", "filer_name": "BNP PARIBAS FINANCIAL MARKETS",
         "shares": 707796, "value_usd": 120934025, "share_class": "Equity",
         "period": "2026-06-30",
         "source_url": "https://www.sec.gov/Archives/edgar/data/1166588/y-index.htm"},
    ],
}


def _company(it_db, cusip=None):
    props = ", cusip: $cu" if cusip else ""
    it_db.run_command(
        f"CREATE (:Entity {{id:'sx', name:'Space Exploration Technologies Corp.', "
        f"name_normalized:'space exploration technologies', "
        f"search_text:'Space Exploration Technologies Corp. SpaceX', "
        # UNPADDED on purpose: the XBRL denominator endpoint 404s an unpadded
        # CIK, so the runner must pad — with an already-padded fixture that
        # padding would be unobservable.
        f"type:'company', sec_cik:'1181412'{props}}})", {"cu": cusip})


def _run(it_db, holders=None, outstanding=13_100_000_000, force=False):
    with patch("app.scraper.sec_13f.fetch_13f_holders",
               return_value=holders if holders is not None else HOLDERS) as fetched, \
         patch("app.scraper.sec_shares.fetch_shares_outstanding_detail",
               return_value=outstanding) as outs, \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        res = runner_sec_filings.run_sec_13f("SpaceX", force=force)
    return res, fetched, outs


def _edges(it_db):
    return [{k: v for k, v in r.items() if not k.startswith("@")}
            for r in it_db.run_sql("SELECT FROM OWNS")]


def test_holders_become_edges_with_counts_dollars_and_computed_percent(it_db):
    _company(it_db)
    res, _, _ = _run(it_db)
    assert res["status"] == "ok" and res["total"] == 2

    rows = it_db.run_command(
        "MATCH (f:Entity)-[r:OWNS]->(c:Entity {id:'sx'}) "
        "RETURN f.name AS filer, r.shares AS sh, r.value_usd AS usd, "
        "r.stake_percent AS pct, r.share_class AS cls, r.source_date AS d, "
        "r.since AS since")
    got = {r["filer"]: r for r in rows}
    assert len(got) == 2
    giga = got["Gigafund Management Company, LLC"]
    assert giga["sh"] == 171826745 and giga["usd"] == 29358317651
    # 171,826,745 / 13.1bn — COMPUTED, not transcribed
    assert giga["pct"] == pytest.approx(1.3117, abs=0.001)
    assert giga["d"] == "2026-06-30"
    # a quarter-end snapshot: held at the period end, not bought then — so
    # the quarter is a LOWER bound for the start, never a stated one
    assert giga["since"] == "2026-06-30"
    basis = it_db.run_command(
        "MATCH (a {name: 'Gigafund Management Company, LLC'})-[r:OWNS]->() "
        "RETURN r.since_basis AS b")[0]["b"]
    assert basis == "first_reported"


def test_without_a_denominator_counts_stay_and_percent_is_absent(it_db):
    """SpaceX is private — no XBRL, no shares outstanding. A count with no
    percentage is honest; 0.0% would be the negligible-stake bug again."""
    _company(it_db)
    _run(it_db, outstanding=None)
    rows = it_db.run_command(
        "MATCH ()-[r:OWNS]->(:Entity {id:'sx'}) "
        "RETURN r.shares AS sh, r.stake_percent AS pct")
    assert all(r["sh"] and r.get("pct") is None for r in rows)


def test_a_filer_known_from_13g_gets_one_node_not_two(it_db):
    _company(it_db)
    it_db.run_command("CREATE (:Entity {id:'giga', name:'Gigafund', "
                      "name_normalized:'gigafund', sec_cik:'0001713833', type:'fund'})")   # the 10-digit form every CIK is stored in
    _run(it_db)
    n = it_db.run_command(
        "MATCH (e:Entity) WHERE e.sec_cik = '0001713833' RETURN count(e) AS n")[0]["n"]
    assert n == 1, "the 13F filer must land on the node its CIK already has"


def test_first_run_does_a_cusip_second_pass_and_merges_new_filers(it_db):
    # The first ingest searches by NAME (no cusip stored yet) and misses every
    # filer who abbreviates the issuer — NVIDIA files SpaceX as "SPACE
    # EXPLORATION TECHN CORP". Once the run discovers the cusip it must search
    # AGAIN with it in the same run, or the first ingest silently lacks the
    # biggest holders.
    _company(it_db)   # no cusip stored → name search first
    second = {**HOLDERS, "filings_total": 120, "filings_fetched": 3, "holders": [
        HOLDERS["holders"][0],   # overlap: already found by name
        {"filer_cik": "1045810", "filer_name": "NVIDIA CORP",
         "shares": 1300000, "value_usd": 222040000, "share_class": "CL A",
         "period": "2026-06-30",
         "source_url": "https://www.sec.gov/Archives/edgar/data/1045810/z-index.htm"},
    ]}
    with patch("app.scraper.sec_13f.fetch_13f_holders",
               side_effect=[HOLDERS, second]) as fetched, \
         patch("app.scraper.sec_shares.fetch_shares_outstanding_detail",
               return_value=13_100_000_000), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        res = runner_sec_filings.run_sec_13f("SpaceX")
    assert fetched.call_count == 2, "cusip discovered → second search pass"
    assert fetched.call_args_list[1].kwargs.get("cusips") == ["84615Q103"]
    names = {r["n"] for r in it_db.run_command(
        "MATCH (a)-[:OWNS]->(:Entity {id:'sx'}) RETURN a.name AS n")}
    assert "NVIDIA CORP" in names, "the abbreviating filer arrived via the cusip pass"
    assert res["total"] == 3, "two from the name pass + one new; the overlap not doubled"
    # findings item 57: the run's figures are both passes', not the first's —
    # reads summed, the total the larger search's (the CUSIP set is a superset)
    assert (res["filings_fetched"], res["filings_total"], res["passes"]) == (2 + 3, 120, 2)
    [row] = it_db.run_sql("SELECT error AS note FROM ScrapeRun WHERE source = 'sec-13f'")   # the row's note field
    assert row["note"].startswith("5/120 filings read in two passes; ")
    assert row["note"].endswith("; second pass +1 filers")


def test_a_second_cusip_joins_the_union_and_future_searches(it_db):
    # SpaceX circulates under TWO cusips (84615Q103 and 69608A108) — NVIDIA
    # files the one nobody else used. Discovering it must extend e.cusips and
    # the same-run second pass must search with BOTH.
    _company(it_db, cusip="69608A108")   # first ingest had learned the other one
    both = dict(HOLDERS, cusips_seen=["69608A108", "84615Q103"])
    with patch("app.scraper.sec_13f.fetch_13f_holders",
               side_effect=[both, HOLDERS]) as fetched, \
         patch("app.scraper.sec_shares.fetch_shares_outstanding_detail",
               return_value=13_100_000_000), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        runner_sec_filings.run_sec_13f("SpaceX")
    assert fetched.call_count == 2
    assert fetched.call_args_list[1].kwargs["cusips"] == ["69608A108", "84615Q103"]
    stored = it_db.run_command("MATCH (e:Entity {id:'sx'}) RETURN e.cusips AS cs, e.cusip AS c")[0]
    assert sorted(stored["cs"]) == ["69608A108", "84615Q103"], "the union is stored"
    assert stored["c"] == "69608A108", "the legacy single cusip is not clobbered"


def test_a_stored_cusip_means_no_second_pass(it_db):
    _company(it_db, cusip="84615Q103")   # cusip known → first search already used it
    _, fetched, _ = _run(it_db)
    assert fetched.call_count == 1


def test_the_cusip_is_stamped_fill_if_missing(it_db):
    _company(it_db)
    _run(it_db)
    assert it_db.run_command("MATCH (e:Entity {id:'sx'}) RETURN e.cusip AS c")[0]["c"] \
        == "84615Q103"

    # A second run reporting a different class's CUSIP must not clobber it.
    other = dict(HOLDERS, cusip_seen="69608A108", cusips_seen=["69608A108"])
    _run(it_db, holders=other)
    assert it_db.run_command("MATCH (e:Entity {id:'sx'}) RETURN e.cusip AS c")[0]["c"] \
        == "84615Q103"


def test_a_stored_cusip_reaches_the_fetcher(it_db):
    _company(it_db, cusip="84615Q103")
    _, fetched, _ = _run(it_db)
    assert fetched.call_args.kwargs["cusips"] == ["84615Q103"]


def test_the_denominator_cik_is_padded(it_db):
    _company(it_db)
    _, _, outs = _run(it_db)
    outs.assert_called_once_with("0001181412")


def test_rerun_refreshes_not_duplicates_and_lands_in_the_run_log(it_db):
    _company(it_db)
    _run(it_db)
    _run(it_db, force=True)  # the quarterly gate would (rightly) skip this
    n = it_db.run_command(
        "MATCH ()-[r:OWNS]->(:Entity {id:'sx'}) RETURN count(r) AS n")[0]["n"]
    assert n == 2, "a quarterly refresh must update the same edges"
    runs = it_db.run_sql("SELECT source, target, status, total FROM ScrapeRun "
                         "WHERE source = 'sec-13f'")
    assert len(runs) == 2
    assert all(r["status"] == "ok" and r["total"] == 2 for r in runs)


def test_the_claims_carry_the_counts(it_db):
    from app.claims import claims_for
    _company(it_db)
    _run(it_db)
    giga = it_db.run_command("MATCH (e:Entity) WHERE e.sec_cik = '0001713833' "
                             "RETURN e.id AS id")[0]["id"]
    rows = claims_for(from_id=giga, to_id="sx")
    assert len(rows) == 1 and rows[0]["shares"] == 171826745


def test_an_unknown_company_writes_nothing(it_db):
    res, _, _ = _run(it_db)
    assert res["status"] == "no_results"
    assert _edges(it_db) == []


def test_the_filing_type_reaches_edge_claim_and_sources_panel(it_db):
    """The whole chain the "SEC EDGAR · 13F" label depends on: writer → OWNS
    edge → claim → the sources endpoint's claims query → the deduped row."""
    from app.claims import claims_for
    from app.routers.sources import get_sources_for_entity

    _company(it_db)
    _run(it_db)

    edge = it_db.run_command(
        "MATCH ()-[r:OWNS]->(:Entity {id:'sx'}) RETURN r.filing_type AS ft LIMIT 1")[0]
    assert edge["ft"] == "13F"

    giga = it_db.run_command("MATCH (e:Entity) WHERE e.sec_cik = '0001713833' "
                             "RETURN e.id AS id")[0]["id"]
    assert claims_for(from_id=giga, to_id="sx")[0]["filing_type"] == "13F"

    rows = get_sources_for_entity("sx")
    sec_rows = [r for r in rows if r.get("filing_type")]
    assert sec_rows and all(r["filing_type"] == "13F" for r in sec_rows)


def test_a_rerun_inside_the_quarter_is_fresh_and_fetches_nothing(it_db):
    _company(it_db)
    _run(it_db)
    res, fetched, _ = _run(it_db)
    assert res["status"] == "fresh"
    assert res["last_run"] and res["next_deadline"]
    fetched.assert_not_called()
    runs = it_db.run_sql("SELECT FROM ScrapeRun WHERE source = 'sec-13f'")
    assert len(runs) == 1, "a fresh skip is not a run"


def test_the_gate_opens_when_a_deadline_has_passed_since_the_last_run(it_db):
    _company(it_db)
    _run(it_db)
    # Age the stamp to before the most recent deadline — a new quarter's
    # filings exist that this entity has never seen.
    it_db.run_command(
        "MATCH (e:Entity {id:'sx'}) SET e.sec_13f_scraped_at = '2020-01-01T00:00:00+00:00'")
    res, fetched, _ = _run(it_db)
    assert res["status"] == "ok"
    fetched.assert_called_once()


def test_force_rereads_within_the_quarter(it_db):
    _company(it_db)
    _run(it_db)
    res, fetched, _ = _run(it_db, force=True)
    assert res["status"] == "ok"
    fetched.assert_called_once()


def test_a_completed_run_stamps_the_gate_date(it_db):
    _company(it_db)
    _run(it_db)
    at = it_db.run_sql("SELECT sec_13f_scraped_at FROM Entity WHERE id = 'sx'")[0]
    assert at["sec_13f_scraped_at"], "no stamp, no gate"


def test_without_a_cik_the_answer_is_run_the_sec_scrape_first(it_db):
    it_db.run_command(
        "CREATE (:Entity {id:'nocik', name:'Space Exploration Technologies Corp.', "
        "name_normalized:'space exploration technologies', "
        "search_text:'Space Exploration Technologies Corp. SpaceX', type:'company'})")
    res, fetched, _ = _run(it_db)
    assert res["status"] == "needs_sec_scrape"
    fetched.assert_not_called()


OLD_HOLDERS = {**HOLDERS, "period": "2026-03-31",
               "holders": [dict(h, period="2026-03-31") for h in HOLDERS["holders"]]}

GIGAFUND_ONLY = {**HOLDERS,
                 "holders": [h for h in HOLDERS["holders"]
                             if "Gigafund" in h["filer_name"]]}


def test_a_filer_missing_from_the_new_quarter_goes_stale_not_closed(it_db):
    _company(it_db)
    _run(it_db, holders=OLD_HOLDERS)          # Q1: both filers present
    res, _, _ = _run(it_db, holders=GIGAFUND_ONLY, force=True)   # Q2: BNP gone
    assert res["status"] == "ok" and res["stale_marked"] == 1
    edges = {e["source_url"].split("/")[-2]: e for e in _edges(it_db)}
    bnp, giga = edges["1166588"], edges["1713833"]
    assert bnp["stale"] is True,  "the vanished position dims"
    assert bnp.get("until") is None, "silence is not an exit — never closed"
    assert not giga.get("stale"), "the refiled position stays bright"


def test_a_stale_filer_that_reappears_heals(it_db):
    _company(it_db)
    _run(it_db, holders=OLD_HOLDERS)
    _run(it_db, holders=GIGAFUND_ONLY, force=True)
    res, _, _ = _run(it_db, holders=HOLDERS, force=True)         # BNP is back
    assert res["stale_marked"] == 0
    edges = {e["source_url"].split("/")[-2]: e for e in _edges(it_db)}
    assert not edges["1166588"].get("stale"), "the upsert clears the flag itself"


def test_a_refresh_shrinks_the_fetch_window_to_since_the_last_run(it_db):
    _company(it_db)
    _run(it_db)
    _, fetched, _ = _run(it_db, force=True)
    window = fetched.call_args.kwargs["window_days"]
    assert window <= 7, f"a same-day refresh must not re-read the quarter (got {window})"


def test_an_explicit_window_wins_over_the_refresh_shrink(it_db):
    # The shrink is a default-only optimisation. A caller asking for 135 days
    # MEANS 135 — shrinking it to ~a week is how the cusip re-read kept
    # missing NVIDIA's August filing on a next-day re-run.
    _company(it_db, cusip="84615Q103")
    _run(it_db)                                            # stamps last-run = now
    with patch("app.scraper.sec_13f.fetch_13f_holders",
               return_value=HOLDERS) as fetched, \
         patch("app.scraper.sec_shares.fetch_shares_outstanding_detail",
               return_value=13_100_000_000), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        runner_sec_filings.run_sec_13f("SpaceX", force=True, window_days=135)
    assert fetched.call_args.kwargs.get("window_days") == 135, \
        "explicit 135 must not shrink to days-since-last-run"


def test_the_first_run_keeps_the_full_discovery_window(it_db):
    _company(it_db)
    _, fetched, _ = _run(it_db)
    assert fetched.call_args.kwargs["window_days"] == 135


def test_the_run_log_row_names_the_selection(it_db):
    # findings item 40: a rebuild that loses the big holders shows it here
    _company(it_db, cusip="84615Q103")     # the CUSIP stored: one pass, the figures that search's (item 57)
    _run(it_db, holders={**HOLDERS, "priority_known": 5, "priority_found": 1, "priority_failed": 0})
    rows = it_db.run_sql("SELECT status, error FROM ScrapeRun WHERE source = 'sec-13f'")
    assert rows == [{"status": "ok", "error": "2/91 filings read; known filers: 1 of 5 found by CIK"}]


def test_a_run_that_lost_a_search_is_partial_and_not_the_quarter_s_reading(it_db):
    """Findings item 331: fifteen searches for Berkshire's holders got a 500 on
    2026-12-22; the run wrote what it had, said `ok`, stamped the quarterly gate
    and would have dimmed every holder the lost searches hid."""
    _company(it_db, cusip="84615Q103")
    # an older quarter's holder the half-read quarter does not confirm
    it_db.run_command("CREATE (:Entity {id:'old', name:'Old Holder LP', name_normalized:'old holder', "
                      "sec_cik:'0000000077', type:'fund'})")
    it_db.run_command("MATCH (a:Entity {id:'old'}), (b:Entity {id:'sx'}) CREATE (a)-[:OWNS {filing_type:'13F', "
                      "source_date:'2026-03-31', stale:false, source_id:'sec-edgar'}]->(b)")
    lost = {**HOLDERS, "priority_known": 5, "priority_found": 1, "priority_failed": 1, "searches_failed": 3}
    res, _, _ = _run(it_db, holders=lost)
    assert (res["status"], res["total"], res["searches_failed"], res["stale_marked"]) == ("partial", 2, 3, 0)
    assert len([e for e in _edges(it_db) if e.get("source_date") == "2026-06-30"]) == 2, "what was read is written"
    node = it_db.run_command("MATCH (e:Entity {id:'sx'}) RETURN e.sec_13f_scraped_at AS at")[0]
    assert node["at"] is None, "not the quarter's reading: the next run must read again"
    old = it_db.run_command("MATCH (:Entity {id:'old'})-[o:OWNS]->(:Entity {id:'sx'}) RETURN o.stale AS s")[0]
    assert old["s"] is False, "'not confirmed' would mean 'not asked'"
    [row] = it_db.run_sql("SELECT status, error FROM ScrapeRun WHERE source = 'sec-13f'")
    assert row["status"] == "partial"
    assert row["error"].startswith("lost to the network: 3 search(es) of the full-text index; 2/91 filings read")

    # the next run is not `fresh`: it reads again, and a whole reading closes the quarter
    res, fetched, _ = _run(it_db, holders={**lost, "priority_failed": 0, "searches_failed": 0})
    assert fetched.call_count == 1 and (res["status"], res["stale_marked"]) == ("ok", 1)
    node = it_db.run_command("MATCH (e:Entity {id:'sx'}) RETURN e.sec_13f_scraped_at AS at")[0]
    assert node["at"], "a completed run stamps the gate"
    assert _run(it_db)[0]["status"] == "fresh"


def test_a_search_lost_in_the_second_pass_makes_the_run_partial(it_db):
    _company(it_db)   # no cusip stored: the run learns it and searches again
    second = {**HOLDERS, "priority_failed": 2, "searches_failed": 2}
    with patch("app.scraper.sec_13f.fetch_13f_holders", side_effect=[HOLDERS, second]), \
         patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=13_100_000_000), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        res = runner_sec_filings.run_sec_13f("SpaceX")
    assert (res["status"], res["searches_failed"], res["priority_failed"]) == ("partial", 2, 2)


def test_a_graph_known_filer_outside_the_relevance_sweep_lands(it_db):
    """Findings item 40 end to end: the graph's CIKs reach EFTS as `ciks=`,
    the known filer the relevance sweep never returns is fetched and written."""
    from tests.scraper.test_sec_13f import GIGA_ACC, _fts_hit, _giga_docs, _serve_by_cik, _small_filers
    _company(it_db, cusip="84615Q103")
    it_db.run_command("CREATE (:Entity {id:'giga', name:'Gigafund Management Company, LLC', "
                      "name_normalized:'gigafund management', sec_cik:'0001713833', type:'fund'})")
    small, docs = _small_filers(30)
    giga = _fts_hit(GIGA_ACC, "1713833", "Gigafund Management Company, LLC", "2026-08-12")
    g, t, searches = _serve_by_cik(small, [giga], {**docs, **_giga_docs()})
    with g, t, \
         patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=13_100_000_000), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        res = runner_sec_filings.run_sec_13f("SpaceX", limit=2)
    assert any("0001713833" in s.get("ciks", "").split(",") for s in searches)
    owners = {r["id"] for r in it_db.run_command(
        "MATCH (a:Entity)-[:OWNS]->(:Entity {id:'sx'}) RETURN a.id AS id")}
    assert "giga" in owners
    assert res["priority_found"] == 1 and res["filings_fetched"] == 3


def test_a_foreign_issuers_receipt_position_is_divided_by_the_receipts(it_db):
    """findings item 179: TSMC's count is of shares, five to an ADS. A position
    in ADSs is measured in ADSs; one in the share itself in shares."""
    from app.scraper.sec_shares import SharesOutstanding
    _company(it_db)
    tsmc = SharesOutstanding(25_932_524_521.0, "2025-12-31", {}, foreign=True,
                             ads_ratios=(("2026-04-16", 5.0, ""),))
    holders = {**HOLDERS, "holders": [
        {**HOLDERS["holders"][0], "shares": 51_865_049, "share_class": "SPONSORED ADS", "receipt": True},
        {**HOLDERS["holders"][1], "shares": 259_325_245, "share_class": "COM", "receipt": False}]}
    res, _, _ = _run(it_db, holders=holders, outstanding=tsmc)
    assert res["status"] == "ok"
    got = {r["cls"]: r for r in it_db.run_command(
        "MATCH (f:Entity)-[r:OWNS]->(c:Entity {id:'sx'}) "
        "RETURN r.share_class AS cls, r.stake_percent AS pct, r.shares_outstanding AS so")}
    assert got["SPONSORED ADS"]["so"] == pytest.approx(25_932_524_521.0 / 5)
    assert got["SPONSORED ADS"]["pct"] == pytest.approx(1.0, abs=0.001)      # not 0.2
    assert got["COM"]["so"] == 25_932_524_521.0
    assert got["COM"]["pct"] == pytest.approx(1.0, abs=0.001)


def _two_classes(it_db, *order):
    rows = {"A": {"filer_cik": "895421", "filer_name": "MORGAN STANLEY", "shares": 809, "value_usd": 604327045,
                  "share_class": "CL A", "period": "2026-09-30", "source_url": "https://www.sec.gov/ms"},
            "B": {"filer_cik": "895421", "filer_name": "MORGAN STANLEY", "shares": 1_110_000_000, "value_usd": 13689876628,
                  "share_class": "CL B NEW", "period": "2026-09-30", "source_url": "https://www.sec.gov/ms"}}
    return {**HOLDERS, "period": "2026-09-30", "holders": [rows[k] for k in order]}


def test_a_filer_of_two_classes_is_one_holding_of_both(it_db):
    """Findings item 340: Morgan Stanley's 27.5 M Berkshire shares stood as the
    809 of Class A — the row its filing lists last."""
    _company(it_db, cusip="84615Q103")
    res, _, _ = _run(it_db, holders=_two_classes(it_db, "B", "A"))
    [edge] = _edges(it_db)
    assert (edge["shares"], edge["value_usd"], edge["share_class"]) == (1_110_000_809, 14294203673, "CL B NEW, CL A")
    assert edge["stake_percent"] == pytest.approx(100 * 1_110_000_809 / 13_100_000_000, abs=1e-3)
    assert res["total"] == 1, "one holding, not one per class"


def test_reading_a_quarter_twice_writes_no_history(it_db):
    """The classes used to be written one after the other: each reading left
    8.4752 → 0.0001 → 8.4752 in the holding's history, all of one day."""
    _company(it_db, cusip="84615Q103")
    _run(it_db, holders=_two_classes(it_db, "B", "A"))
    _run(it_db, holders=_two_classes(it_db, "A", "B"), force=True)
    assert it_db.run_sql("SELECT FROM StakeHistory") == []


def test_two_filers_on_one_node_state_the_last_number_once(it_db):
    """`one_statement_per_run`: two filer numbers that lead to one node are one
    claim, and a second reading of the same quarter changes nothing."""
    _company(it_db, cusip="84615Q103")
    data = _two_classes(it_db, "B")
    data["holders"] = [data["holders"][0], {**data["holders"][0], "shares": 5_000, "filer_cik": "0000895421"}]
    _run(it_db, holders=data)
    _run(it_db, holders=data, force=True)
    assert [e["shares"] for e in _edges(it_db)] == [5_000]
    assert it_db.run_sql("SELECT FROM StakeHistory") == []


def test_a_former_name_is_another_companys_today(it_db):
    """Findings item 360: QVC Group was Liberty Media Corp and has it among its
    aliases; the rows of the Liberty Media Corp of today are not its holders'."""
    from tests.scraper.test_sec_13f import _serve_tables
    it_db.run_command("CREATE (:Entity {id:'qvc', name:'QVC Group, Inc.', name_normalized:'qvc group', type:'company', "
                      "search_text:'QVC Group, Inc. Liberty Media Corp', sec_cik:'0001355096', "
                      "aliases:['Liberty Media Corp', 'Qurate Retail, Inc.'], other_names:['QVC Holdings Inc']})")
    liberty = ("LIBERTY MEDIA CORP DEL", "COM SER C", "531229755", 4000)
    g, t = _serve_tables({"1111111": [("QVC GROUP INC", "COMMON STOCK", "747292100", 10), liberty],
                          "2222222": [("QVC HOLDINGS INC", "COM", "N/A", 20), liberty], "3333333": [liberty]})
    with g, t, patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=None), \
         patch.object(runner.settings, "SCRAPER_ENABLED", True), \
         patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        assert runner_sec_filings.run_sec_13f("QVC Group, Inc.")["total"] == 2
    assert {(r["c"], r["n"]) for r in it_db.run_command(
        "MATCH (f:Entity)-[r:OWNS]->(:Entity {id:'qvc'}) RETURN f.sec_cik AS c, r.shares AS n")} == {
        ("0001111111", 10), ("0002222222", 20)}
    assert not it_db.run_command("MATCH (e:Entity {id:'qvc'}) RETURN e.cusips AS c")[0]["c"]
