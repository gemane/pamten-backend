"""A Schedule 13D/G holding whose last statement is older than its form's
restatement window is dimmed as `not_restated` — and un-dimmed when a newer
filing refreshes the edge. Register-tier edges were exempt from every stale
pass, so a 13G/A from 2014 stood at full strength beside this year's."""
import pytest

from app.scraper.maintenance import mark_not_restated

pytestmark = pytest.mark.integration

TODAY = "2026-10-25"


@pytest.fixture
def graph(it_db):
    it_db.run_command("CREATE (:Entity {id:'issuer', name:'VeriSign', type:'company'})")
    for i in range(1, 8):
        it_db.run_command(f"CREATE (:Entity {{id:'h{i}', name:'Holder {i}', type:'company'}})")
    return it_db


def _seed(db, holder, filing_type, filed, until=None, stale=False, reason=None, source="sec-edgar"):
    db.run_command(
        "MATCH (a:Entity {id:$h}), (b:Entity {id:'issuer'}) CREATE (a)-[:OWNS "
        "{source_id:$src, filing_type:$ft, source_date:$sd, until:$u, stale:$st, "
        "stale_reason:$reason, stale_since:$ss, credibility_score:98, stake_percent:7.1}]->(b)",
        {"h": holder, "src": source, "ft": filing_type, "sd": filed, "u": until,
         "st": stale, "reason": reason, "ss": filed if stale else None})


def _edge(db, holder):
    return db.run_command(
        "MATCH (a {id:$h})-[r:OWNS]->(b {id:'issuer'}) RETURN r.stale AS stale, "
        "r.stale_reason AS reason, r.stale_since AS since, r.until AS until", {"h": holder})[0]


def test_an_old_13g_is_dimmed_from_its_filing_date_and_a_recent_one_is_not(graph):
    _seed(graph, "h1", "13G/A", "2014-02-14")          # Macquarie's 7.11 % of VeriSign
    _seed(graph, "h2", "13G/A", "2025-11-14")
    res = mark_not_restated(TODAY)
    assert res["marked"] == 1 and res["judged"] == 2
    assert _edge(graph, "h1") == {"stale": True, "reason": "not_restated", "since": "2014-02-14", "until": None}
    assert _edge(graph, "h2")["stale"] is False


def test_a_13g_filed_since_2024_gets_the_13d_window(graph):
    # findings item 33: Berkshire's 35 % of Sirius XM, 13G/A 2025-02-14 — dimmed
    # by the old cadence, though nothing has been due since 2024's round
    _seed(graph, "h1", "13G/A", "2025-02-14", stale=True, reason="not_restated")
    _seed(graph, "h2", "13G/A", "2024-02-12")          # the last annual round
    _seed(graph, "h3", "13G/A", "2023-12-29")          # the old cadence
    res = mark_not_restated("2026-11-01")
    assert (res["marked"], res["cleared"]) == (1, 1)
    assert not _edge(graph, "h1")["stale"] and _edge(graph, "h1")["reason"] is None
    assert not _edge(graph, "h2")["stale"]
    assert _edge(graph, "h3")["reason"] == "not_restated"


def test_a_13d_gets_the_longer_window(graph):
    _seed(graph, "h1", "13D", "2009-04-30")            # Liberty Media's 2009 13D on Sirius XM
    _seed(graph, "h2", "13D/A", "2023-03-01")
    mark_not_restated(TODAY)
    assert _edge(graph, "h1")["reason"] == "not_restated"
    assert _edge(graph, "h2")["stale"] is False


def test_a_row_of_an_outdated_table_is_dimmed_and_says_so(graph):
    # findings item 444: the company has filed no proxy since, and its holders of then stood as today's
    _seed(graph, "h1", "DEF 14A", "2025-04-10")
    _seed(graph, "h2", "10-K/A", "2024-04-29")
    _seed(graph, "h3", "DEF 14A", "2025-04-24")                                  # 549 days: still read
    _seed(graph, "h4", "DEF 14A", "2020-04-10", until="2020-10-01")
    _seed(graph, "h5", "DEF 14A", "2026-04-10", stale=True, reason="table_outdated")   # a new proxy names it again
    res = mark_not_restated(TODAY)
    assert (res["marked"], res["cleared"], res["judged"]) == (2, 1, 4) and res["windows"]["ownership table"] == 550
    assert _edge(graph, "h1") == {"stale": True, "reason": "table_outdated", "since": "2025-04-10", "until": None}
    assert _edge(graph, "h2")["since"] == "2024-04-29"
    assert not _edge(graph, "h3")["stale"] and not _edge(graph, "h4")["stale"]
    assert _edge(graph, "h5") == {"stale": False, "reason": None, "since": None, "until": None}


def test_other_records_closed_holdings_and_other_reasons_are_left_alone(graph):
    _seed(graph, "h1", "EX-21", "2014-02-14")
    _seed(graph, "h2", "13F", "2014-02-14")
    _seed(graph, "h3", "13G/A", "2014-02-14", until="2015-02-14")
    _seed(graph, "h4", "13G/A", "2014-02-14", stale=True, reason="ex21_not_listed")
    _seed(graph, "h5", "13G/A", "2014-02-14", source="wikidata")
    res = mark_not_restated(TODAY)
    assert res["marked"] == 0
    assert _edge(graph, "h1")["stale"] is False and _edge(graph, "h2")["stale"] is False
    assert _edge(graph, "h3")["stale"] is False and _edge(graph, "h5")["stale"] is False
    assert _edge(graph, "h4")["reason"] == "ex21_not_listed"


def test_a_refreshed_holding_is_cleared_and_only_this_reason_is(graph):
    _seed(graph, "h1", "13G/A", "2026-02-13", stale=True, reason="not_restated")
    _seed(graph, "h2", "13G/A", "2026-02-13", stale=True, reason="13f_not_confirmed")
    res = mark_not_restated(TODAY)
    assert res["cleared"] == 1
    assert _edge(graph, "h1") == {"stale": False, "reason": None, "since": None, "until": None}
    assert _edge(graph, "h2")["reason"] == "13f_not_confirmed"


def test_the_pass_is_idempotent(graph):
    _seed(graph, "h1", "13G/A", "2014-02-14")
    mark_not_restated(TODAY)
    assert mark_not_restated(TODAY)["marked"] == 0
    assert _edge(graph, "h1")["since"] == "2014-02-14"


def _recalculated(filed, form, **more):
    """A holder's 5.9 % as filed, divided by the share total of 2025 while the statement spoke for the holding."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id="h1", owned_id="issuer", source_id="sec-edgar", ownership_type="minority", file_date=filed,
                     filing_type=form, source_url="https://www.sec.gov/Archives/edgar/data/7/0000950103-22-004612-index.htm",
                     stake_percent=5.216, filed_stake_percent=5.9, shares=102_862_718, shares_outstanding=1_972_133_054,
                     **{"denominator_date": "2025-05-15", **more})


def _stands(db):
    """What the edge, its claim and the stake history say."""
    [edge] = db.run_command("MATCH (:Entity {id:'h1'})-[r:OWNS]->(:Entity {id:'issuer'}) RETURN r.stake_percent AS pct, "
                            "r.filed_stake_percent AS filed, r.denominator_date AS day, r.stale_reason AS why")
    [claim] = db.run_sql("SELECT stake_percent, denominator_date FROM Claim WHERE from_id = 'h1'")
    rows = db.run_sql("SELECT as_of, stake_percent FROM StakeHistory WHERE from_id = 'h1'")
    return (edge["pct"], edge["filed"], edge["day"], edge["why"]), (claim["stake_percent"], claim.get("denominator_date")), \
        sorted((r["as_of"], r["stake_percent"]) for r in rows)


def test_a_statement_that_has_grown_old_states_what_its_holder_reported(graph):
    """Lone Pine reported 4.6 % of Verisign in 2014 and nothing since; the page said 7.07 %, by the share total of 2026."""
    _recalculated("2022-03-10", "13D/A")
    then = ((5.216, 5.9, "2025-05-15", None), (5.216, "2025-05-15"), [("2022-03-10", 5.9), ("2025-05-15", 5.216)])
    mark_not_restated(TODAY)
    assert _stands(graph) == then                                             # it speaks for the holding still
    assert mark_not_restated("2027-04-01")["as_filed"] == 1
    # the one statement there is stands on the claim: no history
    assert _stands(graph) == ((5.9, None, None, "not_restated"), (5.9, None), [])
    assert mark_not_restated("2027-04-02")["as_filed"] == 0


def test_so_does_a_last_report_the_writer_had_dimmed(graph):
    # … whose total is of a day between the one it speaks of and the one it was filed on
    _recalculated("2024-02-10", "13G/A", event_date="2023-12-29", final_report="2023-12-29", denominator_date="2024-01-20")
    assert mark_not_restated(TODAY)["as_filed"] == 1
    assert _stands(graph) == ((5.9, None, None, "final_report"), (5.9, None), [])
