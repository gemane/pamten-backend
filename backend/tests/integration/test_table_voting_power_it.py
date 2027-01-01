"""The voting power an issuer's ownership table states for a holder whose
holding the holder's own 13D/G covers (findings item 176), against a real
ArcadeDB. Smith Douglas Homes' proxy of 2026-04-22: Thomas L. Bradbury 90 % of
the Class B stock, 88 % of the combined voting power; his 13G says 81.2 % of
Class A and nothing about votes. The stake stays the statement's, the voting
power is the table's. Nothing outside the database is asked."""
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
SDH = "sec:0001982518"
BRADBURY, BENNETT, CONIFER, GROUPED, FUND = "sec:bradbury", "sec:bennett", "sec:conifer", "sec:grouped", "fund"
FILING = {"form": "DEF 14A", "date": "2026-04-22",
          "url": "https://www.sec.gov/Archives/edgar/data/1982518/000162828026026561/sdhc-20260422.htm"}
NEXT = {"form": "DEF 14A", "date": "2027-04-21", "url": "https://www.sec.gov/Archives/edgar/data/1982518/x/sdhc-2027.htm"}
G13 = "https://www.sec.gov/Archives/edgar/data/1982518/000114036124046564/0001140361-24-046564-index.htm"


def _row(name, pct, votes, cls="Class B"):
    return {"name": name, "names": [name], "stake_pct": pct, "share_class": cls, "voting_power_pct": votes, "group": False}


TABLE = {"as_of": "2025-12-31", "rows": [_row("Thomas L. Bradbury", 90.0, 88.0), _row("Gregory S. Bennett", 10.0, 10.0),
                                         _row("Conifer Management, L.L.C.", 16.1, None, "Class A")]}
HOLDERS = {"Thomas L. Bradbury": BRADBURY, "Gregory S. Bennett": BENNETT, "Conifer Management, L.L.C.": CONIFER}


def _statement(owner, pct, bloc=None, label="Entity", form="13G", url=G13, day="2024-11-13"):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=SDH, source_id=SID, owner_label=label, ownership_type="minority",
                     file_date=day, stake_percent=pct, bloc_percent=bloc, filing_type=form, source_url=url,
                     share_class="Class A Common Stock", shares=1000000 if pct else None)


def _seed(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{SDH}', name: 'Smith Douglas Homes Corp', type: 'company', sec_cik: '0001982518'}})")
    for pid, name in ((BRADBURY, "Thomas L. Bradbury"), (BENNETT, "Gregory S. Bennett")):
        it_db.run_command(f"CREATE (:Person {{id: '{pid}', full_name: '{name}'}})")
    for eid, name in ((CONIFER, "Conifer Management, L.L.C."), (GROUPED, "Founder Fund LLC"), (FUND, "Table Only Fund LP")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    _statement(BRADBURY, 81.2, label="Person")
    _statement(BENNETT, 32.4, label="Person")
    _statement(CONIFER, 15.0)


def _edges(it_db):
    return {r["a"]: (r["pct"], r["votes"], r["ft"]) for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{SDH}'}}) RETURN a.id AS a, r.stake_percent AS pct, "
        "r.voting_power_pct AS votes, r.filing_type AS ft")}


def _blocs(it_db):
    return {r["a"]: r["bloc"] for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{SDH}'}}) WHERE r.bloc_percent IS NOT NULL RETURN a.id AS a, r.bloc_percent AS bloc")}


def _voting_claims(owner):
    from app.claims import claims_for
    return [(c.get("filing_type"), c.get("voting_power_pct"), c.get("stake_percent"), c.get("source_url"), c.get("read_from"))
            for c in claims_for(from_id=owner, to_id=SDH, kind="owns") if c.get("filing_type") in ("DEF 14A", "10-K/A")]


def _write(table=TABLE, holders=HOLDERS, filing=FILING):
    from app.scraper.table_pass import write_table_voting_power
    return write_table_voting_power(SDH, filing, table, holders, SID)


def test_a_holder_with_a_statement_of_its_own_gets_the_tables_voting_power(it_db):
    _seed(it_db)
    assert _write() == 2
    e = _edges(it_db)
    assert e[BRADBURY] == (81.2, 88.0, "13G")            # the stake and its form stay the statement's
    assert e[BENNETT] == (32.4, 10.0, "13G")
    assert e[CONIFER] == (15.0, None, "13G")             # the table states no voting power for it
    assert _voting_claims(BRADBURY) == [("DEF 14A", 88.0, None, FILING["url"], "table")]
    assert _voting_claims(CONIFER) == []


def test_a_row_the_pass_could_not_pin_to_one_owner_writes_nothing(it_db):
    _seed(it_db)
    assert _write(holders={"Gregory S. Bennett": BENNETT}) == 1
    assert _edges(it_db)[BRADBURY] == (81.2, None, "13G")


def test_a_party_that_states_only_its_blocs_percentage_gets_its_own_votes_beside_it(it_db):
    # no stake of its own, the bloc's 52.3 % of the class — as a lone 13D party is stored; what the
    # party votes is the table's to say, and the bloc's figure stays (findings item 378)
    _seed(it_db)
    _statement(GROUPED, None, bloc=52.3, form="13D/A")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 90.0, 88.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 1
    assert _edges(it_db)[GROUPED] == (None, 88.0, "13D/A") and _blocs(it_db) == {GROUPED: 52.3}
    assert [c[1] for c in _voting_claims(GROUPED)] == [88.0]


def test_a_holding_without_a_stake_gets_none_even_with_no_voting_figure(it_db):
    # a group's edge before its bloc figure is read, a subsidiary list's edge: no stake of its
    # own to set a voting power beside
    _seed(it_db)
    _statement(GROUPED, None, form="13D/A")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 90.0, 88.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 0
    assert _edges(it_db)[GROUPED] == (None, None, "13D/A")
    assert _voting_claims(GROUPED) == []


def test_a_table_holding_without_the_figure_is_not_given_a_voting_only_claim(it_db):
    # the table claim holds the stake under the same key: a voting-only claim would erase it
    from app.claims import record_claim
    _seed(it_db)
    it_db.run_command(
        f"MATCH (o:Entity {{id: '{FUND}'}}), (e:Entity {{id: '{SDH}'}}) CREATE (o)-[:OWNS {{source_id: '{SID}', "
        "filing_type: 'DEF 14A', stake_percent: 12.0, share_class: 'Class A'}]->(e)")
    record_claim(kind="owns", from_id=FUND, to_id=SDH, source_id=SID, stake_percent=12.0, filing_type="DEF 14A",
                 source_url=FILING["url"], read_from="table", credibility_score=98)
    table = {"as_of": "2025-12-31", "rows": [_row("Table Only Fund LP", 12.0, 3.0, "Class A")]}
    assert _write(table, {"Table Only Fund LP": FUND}) == 0
    assert _edges(it_db)[FUND] == (12.0, None, "DEF 14A")
    assert [(c[1], c[2]) for c in _voting_claims(FUND)] == [(None, 12.0)]


def test_the_blocs_percentage_stays_beside_the_tables_votes(it_db):
    # a lone party to a voting agreement: its own 8.1 %, the bloc's 51.9 % (Altria's shape)
    _seed(it_db)
    _statement(GROUPED, 8.1, bloc=51.9, form="13D")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 9.0, 30.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 1
    assert _edges(it_db)[GROUPED] == (8.1, 30.0, "13D") and _blocs(it_db) == {GROUPED: 51.9}


def test_a_table_holding_of_the_pair_a_13d_has_taken_over_leaves_a_voting_claim(it_db):
    # the holder was first written from a table (a claim WITH a stake), then filed a 13D:
    # the statement speaks for the stake, and the table for the votes alone
    from app.claims import record_claim
    _seed(it_db)
    record_claim(kind="owns", from_id=GROUPED, to_id=SDH, source_id=SID, stake_percent=9.0, voting_power_pct=30.0,
                 filing_type="DEF 14A", source_url=FILING["url"], read_from="table", credibility_score=98)
    _statement(GROUPED, 8.1, bloc=51.9, form="13D")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 9.0, 30.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 1
    assert _edges(it_db)[GROUPED] == (8.1, 30.0, "13D")
    assert [(c[1], c[2]) for c in _voting_claims(GROUPED)] == [(30.0, None)]


def test_a_holding_written_from_the_table_has_the_column_already(it_db):
    from app.scraper import sec_lookup
    from app.scraper.table_pass import _TableHolder, write_table_holders
    _seed(it_db)
    table = {"as_of": "2025-12-31", "rows": [_row("Table Only Fund LP", 12.0, 3.0, "Class A")]}
    holders: dict = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]), \
         patch("app.scraper.table_pass._table_holder_node", return_value=_TableHolder(FUND, "Entity")):
        assert write_table_holders(SDH, FILING, table, SID, {}, holders=holders)["written"] == 1
    assert _write(table, holders) == 0
    assert _edges(it_db)[FUND] == (12.0, 3.0, "DEF 14A")
    assert [c[2] for c in _voting_claims(FUND)] == [12.0]                    # one table claim, with its stake


def test_a_second_run_writes_nothing_new_and_a_newer_table_replaces_the_figure(it_db):
    _seed(it_db)
    _write()
    assert _write() == 2 and len(_voting_claims(BRADBURY)) == 1
    newer = {"as_of": "2026-12-31", "rows": [_row("Thomas L. Bradbury", 89.0, 86.5)]}
    assert _write(newer, HOLDERS, NEXT) == 1
    e = _edges(it_db)
    assert e[BRADBURY] == (81.2, 86.5, "13G")
    assert e[BENNETT] == (32.4, None, "13G")             # what an older table stated goes with it (item 478)
    assert _voting_claims(BRADBURY) == [("DEF 14A", 86.5, None, NEXT["url"], "table")]


@pytest.mark.parametrize("url, day, pct", [
    (G13, "2024-11-13", 81.2),                                                        # the same statement, read again
    ("https://www.sec.gov/Archives/edgar/data/1982518/000114036126000001/0001140361-26-000001-index.htm", "2026-11-12", 80.9)])
def test_a_statement_says_nothing_of_the_votes_and_takes_none_away(it_db, url, day, pct):
    # findings item 478: only this pass knows what the table says, and it does not run after a holder's own scrape
    _seed(it_db)
    _write()
    _statement(BRADBURY, pct, label="Person", form="13G/A", day=day, url=url)
    assert _edges(it_db)[BRADBURY] == (pct, 88.0, "13G/A")
    assert _write({"as_of": "2026-12-31", "rows": []}, HOLDERS, NEXT) == 0
    assert _edges(it_db)[BRADBURY] == (pct, None, "13G/A")


def test_a_table_that_takes_the_place_of_another_brings_its_own_votes(it_db):
    # a row of the table is written with its column, an empty one too
    _seed(it_db)
    _statement(FUND, 12.0, form="DEF 14A", url=FILING["url"], day=FILING["date"])
    it_db.run_command(f"MATCH (:Entity {{id: '{FUND}'}})-[r:OWNS]->() SET r.voting_power_pct = 3.0")
    _statement(FUND, 12.5, form="DEF 14A", url=NEXT["url"], day=NEXT["date"])
    assert _edges(it_db)[FUND] == (12.5, None, "DEF 14A")
    it_db.run_command(f"MATCH (:Entity {{id: '{FUND}'}})-[r:OWNS]->() SET r.voting_power_pct = 3.0")
    assert _write({"as_of": "2026-12-31", "rows": []}, HOLDERS, NEXT) == 0
    assert _edges(it_db)[FUND] == (12.5, 3.0, "DEF 14A")               # the row's own, not this pass's to take


def test_a_closed_holding_gets_none(it_db):
    _seed(it_db)
    it_db.run_command(f"MATCH (a {{id: '{BENNETT}'}})-[r:OWNS]->(b:Entity {{id: '{SDH}'}}) SET r.until = '2026-01-31'")
    assert _write() == 1
    assert _edges(it_db)[BENNETT] == (32.4, None, "13G")


def test_the_voting_claim_is_no_table_holding_for_the_next_reading(it_db):
    # the holder stays "covered by its statement": the table writes no second holding
    from app.scraper import sec_lookup
    from app.scraper.sec_writer import stated_by_13dg
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    _write()
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        out = write_table_holders(SDH, FILING, TABLE, SID, {})
    assert (out["written"], out["covered"]) == (0, 3)
    assert stated_by_13dg(BRADBURY, SDH, SID) is True
    assert len(_edges(it_db)) == 3


def test_a_failure_does_not_stop_the_table_pass(it_db):
    _seed(it_db)
    with patch("app.scraper.table_pass.record_claim", side_effect=RuntimeError("boom")):
        assert _write() == 0


def test_the_whole_graph_pass_keeps_it_and_says_so(it_db):
    """`close_absent_from_tables` → `read_table_and_close`: the table's rows are
    covered by the holders' statements, nothing is written from it — and the
    voting power of the two founders is kept and counted."""
    from app.scraper.table_pass import close_absent_from_tables
    _seed(it_db)
    subs = {"cik": "1982518", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in TABLE["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=TABLE), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        res = close_absent_from_tables()
    assert (res["voting"], res["written"], res["closed"]) == (2, 0, 0)
    assert ("Smith Douglas Homes Corp: 2 holder(s) of a 13D/G carry the voting power its DEF 14A of 2026-04-22 states"
            in res["lines"])
    e = _edges(it_db)
    assert (e[BRADBURY], e[BENNETT], e[CONIFER]) == ((81.2, 88.0, "13G"), (32.4, 10.0, "13G"), (15.0, None, "13G"))


# ── whether a percentage of a class is a share of the votes (findings item 398) ──

def _read(table, subs=None, write=True):
    """`read_table_and_close` over ``table``; None: the company has no table (any more)."""
    from app.scraper.table_pass import read_table_and_close
    subs = {"cik": "1982518", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}} if subs is None else subs
    with patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING if table else None), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_rows", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        return read_table_and_close(SDH, "0001982518", subs, write=write, source_id=SID)


def _said(it_db):
    return it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) RETURN e.votes_by_class AS said")[0]["said"]


APART = {"as_of": "2026-02-28", "rows": [_row("Conifer Management, L.L.C.", 16.1, 2.7, None)]}
ALIKE = {"as_of": "2026-02-28", "rows": [_row("Conifer Management, L.L.C.", 16.1, 16.1, None)]}


def test_the_company_says_that_a_percentage_is_no_share_of_its_votes(it_db):
    from app.routers.search import get_full_profile
    _seed(it_db)

    def votes():
        owners = {o["owner"]["id"]: o["relationship"]["views"]["voting"] for o in get_full_profile(SDH)["owners"]}
        return owners[CONIFER]["pct"], owners[BRADBURY]["pct"]
    assert (_said(it_db), votes()) == (None, (15.0, 81.2))         # nobody has read a table: one share, one vote
    _read(APART)
    assert (_said(it_db), votes()) == (True, (2.7, None))          # stated for the one, for the other not known
    _read(APART)
    assert _said(it_db) is True
    _read(ALIKE)
    assert (_said(it_db), votes()) == (None, (16.1, 81.2))         # its next table says otherwise


def test_what_the_table_said_ends_with_the_table(it_db):
    _seed(it_db)
    _read(APART)
    _read(None, write=False)                                       # a pass that only closes holdings writes nothing
    assert _said(it_db) is True
    _read(None, subs={})                                           # EDGAR did not give the company's record
    assert _said(it_db) is True
    votes = {o: e[1] for o, e in _edges(it_db).items()}
    assert votes == {BRADBURY: None, BENNETT: None, CONIFER: 2.7}
    _read(None)                                                    # … and here it has no table young enough
    assert _said(it_db) is None
    assert {o: e[1] for o, e in _edges(it_db).items()} == dict.fromkeys(votes)     # nor the votes it stated (item 478)


def test_a_table_read_only_to_close_holdings_says_nothing(it_db):
    _seed(it_db)
    _read(APART, write=False)
    assert _said(it_db) is None


def test_a_registered_funds_table_says_nothing(it_db):
    """Its holders are the customers' brokers (`write_table_holders` leaves it whole)."""
    _seed(it_db)
    _read(APART, subs={"cik": "1982518", "filings": {"recent": {"form": ["N-CSR", "DEF 14A"]}}})
    assert _said(it_db) is None


# ── a row that shares its block with another row (findings item 199) ─────────
#
# The real table of 2026-04-22 lists Founder Fund AND Thomas L. Bradbury at
# 90 % of Class B / 88 % of the votes — one block on two rows. The block is
# written on neither person's row (`_shared_blocks`), and until item 199 the
# row was dropped before the pass pinned it to Bradbury's own 13G, so his
# 88 % never reached the holding.

SHARED = {"as_of": "2025-12-31", "rows": [_row("Founder Fund", 90.0, 88.0), _row("Gregory S. Bennett", 10.0, 10.0),
                                          _row("Thomas L. Bradbury", 90.0, 88.0)]}


def _holders_of(table):
    from app.scraper import sec_lookup
    from app.scraper.table_pass import write_table_holders
    holders: dict = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]), \
         patch("app.scraper.table_pass._table_holder_node", return_value=None):
        out = write_table_holders(SDH, FILING, table, SID, {}, holders=holders)
    return out, holders


def test_a_shared_row_is_pinned_to_the_holders_own_statement_and_not_written(it_db):
    _seed(it_db)
    out, holders = _holders_of(SHARED)
    assert (out["shared"], out["written"], out["covered"]) == (1, 0, 1)      # Bradbury's row: shared, not written
    assert holders == {"Thomas L. Bradbury": BRADBURY, "Gregory S. Bennett": BENNETT}
    assert _write(SHARED, holders) == 2
    assert _edges(it_db)[BRADBURY] == (81.2, 88.0, "13G")
    assert len(_edges(it_db)) == 3                                           # no second holding from the table


def test_every_shared_row_with_a_statement_of_its_own_is_pinned(it_db):
    # Workday's founders: Aneel Bhusri and David A. Duffield, 99 % of Class B each, 69 % of the votes
    _seed(it_db)
    table = {"as_of": "2025-12-31", "rows": [_row("Thomas L. Bradbury", 99.0, 69.0), _row("Gregory S. Bennett", 99.0, 69.0),
                                             _row("Nobody With A Statement", 99.0, 69.0)]}
    out, holders = _holders_of(table)
    assert (out["shared"], out["written"]) == (3, 0)
    assert holders == {"Thomas L. Bradbury": BRADBURY, "Gregory S. Bennett": BENNETT}
    assert _write(table, holders) == 2
    assert (_edges(it_db)[BRADBURY][1], _edges(it_db)[BENNETT][1]) == (69.0, 69.0)


def test_a_shared_row_two_statement_holders_answer_to_is_not_pinned(it_db):
    _seed(it_db)
    twin = "sec:bradbury-2"
    it_db.run_command(f"CREATE (:Person {{id: '{twin}', full_name: 'Thomas L. Bradbury'}})")
    _statement(twin, 6.0, label="Person")
    out, holders = _holders_of(SHARED)
    assert out["shared"] == 1 and "Thomas L. Bradbury" not in holders


def test_the_whole_graph_pass_keeps_the_shared_rows_voting_power(it_db):
    from app.scraper.table_pass import close_absent_from_tables
    _seed(it_db)
    subs = {"cik": "1982518", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]), \
         patch("app.scraper.table_pass._table_holder_node", return_value=None), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in SHARED["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=SHARED), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        res = close_absent_from_tables()
    assert (res["voting"], res["written"], res["closed"]) == (2, 0, 0)
    assert _edges(it_db)[BRADBURY] == (81.2, 88.0, "13G")


def test_a_persons_row_under_a_shorter_first_name_carries_its_voting_power(it_db):
    """Findings items 215 and 220: the table writes "Tom Bradbury" and "Gregory Bennett, M.B.A.",
    the statements are Thomas L. Bradbury's and Gregory S. Bennett's — the same
    people, and the voting power the table states reaches their holdings. A
    relative of the same surname gets nobody's."""
    from app.scraper import sec_lookup
    from app.scraper.table_pass import write_table_holders
    _seed(it_db)
    table = {"as_of": "2025-12-31", "rows": [_row("Tom Bradbury", 90.0, 88.0), _row("Gregory Bennett, M.B.A.", 10.0, 10.0),
                                             _row("Sarah Bradbury", 6.0, 5.0)]}
    holders: dict = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]), \
         patch("app.scraper.table_pass._table_holder_node", return_value=None):
        write_table_holders(SDH, FILING, table, SID, {}, holders=holders)
    assert holders == {"Tom Bradbury": BRADBURY, "Gregory Bennett, M.B.A.": BENNETT}
    assert _write(table, holders) == 2
    assert _edges(it_db)[BRADBURY] == (81.2, 88.0, "13G")
    assert _edges(it_db)[BENNETT] == (32.4, 10.0, "13G")


# ── a 13D filing group's votes (findings item 378) ──────────────────────────

NORMAN, STEVEN, RAVEN = "sec:0001185148", "p:steven", "sec:0001420100"
FAMILY = [_row("Norman Schwartz", 97.3, 72.3), _row("Steven Schwartz", 97.2, 71.6), _row("BlackRock, Inc.", 8.7, 2.2, "Class A")]
FAMILY[0]["percents"], FAMILY[1]["percents"], FAMILY[2]["percents"] = [14.7, 97.3], [11.0, 97.2], [8.7]


def _family(it_db, group="g-b", bloc=97.2, cls="Class B Common Stock", parties=(NORMAN, STEVEN, RAVEN), day="2026-02-13"):
    """Bio-Rad's 13D group as the writer stores it: the group's own percentage of one class, no stake."""
    from app.scraper.sec_writer import _upsert_group_membership
    if not it_db.run_command("MATCH (s:Source) RETURN s.id AS id"):
        it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
        it_db.run_command(f"CREATE (:Entity {{id: '{SDH}', name: 'BIO-RAD LABORATORIES INC', type: 'company'}})")
        for pid, name in ((NORMAN, "Norman D. Schwartz"), (STEVEN, "Steven Schwartz")):
            it_db.run_command(f"CREATE (:Person {{id: '{pid}', full_name: '{name}'}})")
        it_db.run_command(f"CREATE (:Entity {{id: '{RAVEN}', name: 'Blue Raven Partners, L.P.', type: 'company'}})")
    it_db.run_command(f"CREATE (:VotingGroup {{id: '{group}', name: 'Joint filing · Norman D. Schwartz and 2 affiliates', type: 'voting_group'}})")
    for p in parties:
        _upsert_group_membership(p, group, "Entity" if p == RAVEN else "Person", SID, day)
    _groups_statement(group, bloc, cls, day)


def _groups_statement(group="g-b", bloc=97.2, cls="Class B Common Stock", day="2026-02-13"):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=group, owned_id=SDH, source_id=SID, owner_label="VotingGroup", ownership_type="majority",
                     file_date=day, stake_percent=None, bloc_percent=bloc, voting_shares=4900000, share_class=cls,
                     filing_type="13D/A", source_url="https://www.sec.gov/x-index.htm")


def _group_edge(it_db, group="g-b"):
    [e] = it_db.run_command(f"MATCH (:VotingGroup {{id: '{group}'}})-[r:OWNS]->(:Entity) RETURN r.voting_power_pct AS votes, "
                            "r.bloc_percent AS bloc, r.stake_percent AS stake, r.ownership_type AS kind")
    return e["votes"], e["bloc"], e["stake"], e["kind"]


def test_a_group_votes_what_the_table_states_of_the_party_that_speaks_for_it(it_db):
    """The group has no row; Norman Schwartz's states all its shares, and 72.3 % of the votes —
    not the 97.2 % of Class B its own statement reports."""
    _family(it_db)
    assert _write({"as_of": "2026-03-02", "rows": FAMILY}, {}) == 1
    assert _group_edge(it_db) == (72.3, 97.2, None, "majority")
    assert [(c[1], c[2]) for c in _voting_claims("g-b")] == [(72.3, None)]


def test_the_votes_a_model_read_say_so_on_the_claim_alone(it_db):
    """The holding is the statement's, which nobody but us read; only the votes on it are the table's
    (`second_reader`). Of two rows that speak for the group the one with more votes is taken, with its mark."""
    from app.claims import claims_for
    _family(it_db)
    norman, steven, other = FAMILY
    rows = [steven, {**norman, "read_by_model": "claude-opus-5-6"}, other]
    assert _write({"as_of": "2026-03-02", "rows": rows}, {}) == 1
    by_form = {c["filing_type"]: c.get("read_by_model") for c in claims_for(from_id="g-b", to_id=SDH, kind="owns")}
    assert by_form == {"DEF 14A": "claude-opus-5-6", "13D/A": None}
    assert it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) RETURN r.read_by_model AS m")[0]["m"] is None


def test_a_party_is_found_by_the_name_it_took_since(it_db):
    # the family's company renamed itself between the statement and the table (findings item 479)
    _family(it_db)
    it_db.run_command(f"MATCH (e:Entity {{id: '{RAVEN}'}}) SET e.former_names = ['Example Family Partners, L.P.|2026-02-20']")
    rows = [{**FAMILY[0], "name": "Blue Raven Partners, L.P.", "names": ["Blue Raven Partners, L.P."]}]
    assert _write({"as_of": "2026-03-02", "rows": rows}, {}) == 1
    assert _group_edge(it_db)[0] == 72.3


def test_two_statements_of_one_family_get_the_same_votes(it_db):
    _family(it_db)
    _family(it_db, "g-a", 10.5, "Class A Common Stock", (NORMAN, STEVEN))
    assert _write({"as_of": "2026-03-02", "rows": FAMILY}, {}) == 2
    assert _group_edge(it_db, "g-b")[0] == _group_edge(it_db, "g-a")[0] == 72.3


def test_a_party_with_a_part_of_its_own_does_not_speak_for_the_group(it_db):
    """First Citizens: the family's statement says 66.87 % of Class B, Olivia Holding's row 17.8 %
    of it and 14.04 % of the votes — hers. Nobody states the family's."""
    _family(it_db, bloc=66.87)
    rows = [{**_row("Norman Schwartz", 17.8, 14.04), "percents": [8.47, 17.8]}]
    assert _write({"as_of": "2026-03-02", "rows": rows}, {}) == 0
    assert _group_edge(it_db) == (None, 66.87, None, "majority")


def test_a_percentage_of_the_only_class_that_votes_is_a_share_of_the_votes(it_db):
    """Fox: the table calls Class A non-voting. The 13D/A of Cruden 2, LLC, 38.7 % of Class B, has no row — the
    table names LGC Holdco, another party of it. A holding of Class A, a Form 4 and a table without that word: nothing."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    for owner, cls, pct, form in ((BRADBURY, "Class B Common Stock", 38.7, "13D/A"), (CONIFER, "Class A Common Stock", 5.4, "13G/A"),
                                  (BENNETT, "Class B Common Stock", 0.02, "4")):
        _upsert_owns_sec(owner_id=owner, owned_id=SDH, source_id=SID, owner_label="Person" if owner != CONIFER else "Entity",
                         ownership_type="minority", file_date="2026-06-16", stake_percent=pct, filing_type=form,
                         source_url=G13.replace("2404", "2604"), share_class=cls, shares=1000)
    table = {"as_of": "2026-09-08", "rows": [_row("LGC Holdco, LLC", 38.76, 38.76)]}
    assert _write(table, {}) == 0
    assert _write({**table, "voting_class": "Class B"}, {}) == 1
    e = _edges(it_db)
    assert (e[BRADBURY][:2], e[CONIFER][1], e[BENNETT][1]) == ((38.7, 38.7), None, None)
    assert [c[:3] for c in _voting_claims(BRADBURY)] == [("DEF 14A", 38.7, None)]


def test_a_group_without_a_row_votes_its_percentage_of_the_only_voting_class(it_db):
    _family(it_db, bloc=33.2)
    none = {"as_of": "2026-09-08", "rows": [_row("SOF Ltd", 5.4, 5.4)]}
    assert _write(none, {}) == 0
    assert _write({**none, "voting_class": "Class B"}, {}) == 1
    assert _group_edge(it_db) == (33.2, 33.2, None, "controlling")
    # … and a party's row, where there is one, says it better
    assert _write({"as_of": "2026-09-08", "voting_class": "Class B", "rows": [{**_row("Norman Schwartz", 34.8, 34.8), "percents": [34.8]}]}, {}) == 1
    assert _group_edge(it_db)[:2] == (34.8, 33.2)


def test_the_votes_say_what_kind_of_holding_a_groups_is(it_db):
    """Cynosure's group reports 52.6 % of Black Rock Coffee's Class A, counted as converted, and votes 3.3 %."""
    from app.stake_views import controls
    _family(it_db, bloc=52.6, cls="Class A Common Stock")
    rows = [{**_row("Norman Schwartz", 75.9, 3.3), "percents": [1.8, 75.9]}]
    assert _write({"as_of": "2026-03-02", "rows": rows}, {}) == 1
    votes, bloc, _, kind = _group_edge(it_db)
    assert (votes, bloc, kind) == (3.3, 52.6, "minority")
    assert not controls({"ownership_type": kind, "voting_power_pct": votes, "bloc_percent": bloc})
    # the group's statement, read again before the table is, knows the percentage of the class alone
    _groups_statement(bloc=52.6, cls="Class A Common Stock")
    assert _group_edge(it_db) == (3.3, 52.6, None, "minority")
    # … which says what kind it is again when the next table states no votes for it (findings item 478)
    assert _write({"as_of": "2026-12-31", "rows": []}, {}, NEXT) == 0
    assert _group_edge(it_db) == (None, 52.6, None, "majority")


def test_the_kind_of_a_single_holders_holding_is_that_of_its_stake(it_db):
    _seed(it_db)
    it_db.run_command(f"MATCH ({{id: '{BENNETT}'}})-[r:OWNS]->() SET r.ownership_type = 'controlling'")
    assert _write({"as_of": "2025-12-31", "rows": [_row("Gregory S. Bennett", 32.4, 3.0)]}) == 1
    assert _edges(it_db)[BENNETT] == (32.4, 3.0, "13G")
    assert it_db.run_command(f"MATCH ({{id: '{BENNETT}'}})-[r:OWNS]->() RETURN r.ownership_type AS k")[0]["k"] == "controlling"


def test_a_party_that_has_left_and_a_group_that_has_ended_say_nothing(it_db):
    _family(it_db)
    it_db.run_command("MATCH (:Person)-[m:MEMBER_OF]->(:VotingGroup) SET m.until = '2026-01-01'")
    assert _write({"as_of": "2026-03-02", "rows": FAMILY}, {}) == 0
    it_db.run_command("MATCH (:Person)-[m:MEMBER_OF]->(:VotingGroup) SET m.until = null")
    it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) SET r.until = '2026-01-01'")
    assert _write({"as_of": "2026-03-02", "rows": FAMILY}, {}) == 0


def test_the_panel_shows_the_class_percentage_and_adds_the_votes_once(it_db):
    from app.routers.search import get_full_profile
    _family(it_db)
    _family(it_db, "g-a", 10.5, "Class A Common Stock", (NORMAN, STEVEN))
    it_db.run_command(f"MATCH (e:Entity {{id: '{SDH}'}}) SET e.share_classes = 2")
    keys = "['0001185148|norman d schwartz', '|steven schwartz']"
    it_db.run_command(f"MATCH (g:VotingGroup) SET g.member_keys = {keys}")
    before = get_full_profile(SDH)["ownership"]["views"]["voting"]
    assert (before["disclosed_pct"], before["unknown_owners"]) == (None, 2)        # until then: 107.7 % of the votes
    _write({"as_of": "2026-03-02", "rows": FAMILY}, {})
    prof = get_full_profile(SDH)
    after = prof["ownership"]["views"]["voting"]
    assert (after["disclosed_pct"], after["exceeds_100"], after["unknown_owners"]) == (72.3, False, 0)
    b = next(o["relationship"] for o in prof["owners"] if o["owner"]["id"] == "g-b")
    # … and as shares the line has the percentage of its class, which adds up to no total (findings item 394)
    assert (b["bloc_percent"], b["views"]["voting"]["pct"], b["views"]["ownership"]["pct"]) == (97.2, 72.3, 97.2)
    assert prof["ownership"]["views"]["ownership"]["disclosed_pct"] is None


def test_a_party_with_a_second_record_is_known_by_the_groups_roster(it_db):
    """The votes are the group's already (findings item 399). The roster says so, and since no answer
    carries it (`app.database.PRIVATE_PROPERTIES`) the sum reads it for itself."""
    from app.routers.search import get_full_profile
    _family(it_db)
    it_db.run_command("MATCH (g:VotingGroup) SET g.member_keys = ['0001185148|norman d schwartz', '|steven schwartz']")
    _write({"as_of": "2026-03-02", "rows": FAMILY}, {})
    it_db.run_command("CREATE (:Person {id: 'p:twice', full_name: 'STEVEN SCHWARTZ'})")
    it_db.run_command(f"MATCH (p:Person {{id: 'p:twice'}}), (e:Entity {{id: '{SDH}'}}) CREATE (p)-[:OWNS {{stake_percent: 20.0, "
                      f"voting_power_pct: 20.0, share_class: 'Class B Common Stock', source_id: '{SID}'}}]->(e)")
    prof = get_full_profile(SDH)
    assert {"g-b", "p:twice"} <= {o["owner"]["id"] for o in prof["owners"]}
    assert prof["ownership"]["views"]["voting"]["disclosed_pct"] == 72.3
    assert all("member_keys" not in o["owner"] for o in prof["owners"])
