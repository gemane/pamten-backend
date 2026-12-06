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


def _statement(owner, pct, votes=None, label="Entity", form="13G", url=G13, day="2024-11-13"):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=SDH, source_id=SID, owner_label=label, ownership_type="minority",
                     file_date=day, stake_percent=pct, voting_power_pct=votes, filing_type=form, source_url=url,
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


def _voting_claims(owner):
    from app.claims import claims_for
    return [(c.get("filing_type"), c.get("voting_power_pct"), c.get("stake_percent"), c.get("source_url"), c.get("read_from"))
            for c in claims_for(from_id=owner, to_id=SDH, kind="owns") if c.get("filing_type") in ("DEF 14A", "10-K/A")]


def _write(table=TABLE, holders=HOLDERS, filing=FILING):
    from app.scraper.sec_writer import write_table_voting_power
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


def test_the_blocs_figure_of_a_group_member_is_not_the_tables_to_replace(it_db):
    # no stake of its own, the bloc's 52.3 % as voting power — as a 13D member is stored
    _seed(it_db)
    _statement(GROUPED, None, votes=52.3, form="13D/A")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 90.0, 88.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 0
    assert _edges(it_db)[GROUPED] == (None, 52.3, "13D/A")
    assert _voting_claims(GROUPED) == []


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


def test_a_voting_figure_the_holders_own_statement_gave_stays(it_db):
    # a lone party to a voting agreement: its own 8.1 %, the bloc's 51.9 % (Altria's shape)
    _seed(it_db)
    _statement(GROUPED, 8.1, votes=51.9, form="13D")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 9.0, 30.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 0
    assert _edges(it_db)[GROUPED] == (8.1, 51.9, "13D")


def test_an_old_table_holding_of_the_pair_does_not_make_the_statements_figure_the_tables(it_db):
    # the holder was first written from a table (a claim WITH a stake), then filed a 13D
    # that gives the bloc's figure: that figure is the statement's, whatever the old claim says
    from app.claims import record_claim
    _seed(it_db)
    record_claim(kind="owns", from_id=GROUPED, to_id=SDH, source_id=SID, stake_percent=9.0, voting_power_pct=30.0,
                 filing_type="DEF 14A", source_url=FILING["url"], read_from="table", credibility_score=98)
    _statement(GROUPED, 8.1, votes=51.9, form="13D")
    table = {"as_of": "2025-12-31", "rows": [_row("Founder Fund LLC", 9.0, 30.0)]}
    assert _write(table, {"Founder Fund LLC": GROUPED}) == 0
    assert _edges(it_db)[GROUPED] == (8.1, 51.9, "13D")


def test_a_holding_written_from_the_table_has_the_column_already(it_db):
    from app.scraper import sec_lookup
    from app.scraper.sec_writer import write_table_holders
    _seed(it_db)
    table = {"as_of": "2025-12-31", "rows": [_row("Table Only Fund LP", 12.0, 3.0, "Class A")]}
    holders: dict = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.sec_writer.statement_persons", return_value=[]), \
         patch("app.scraper.sec_writer._table_holder_node", return_value=(FUND, "Entity")):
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
    assert _edges(it_db)[BRADBURY] == (81.2, 86.5, "13G")
    assert _voting_claims(BRADBURY) == [("DEF 14A", 86.5, None, NEXT["url"], "table")]


def test_the_figure_comes_back_after_the_statement_is_written_again(it_db):
    # the SEC writer sets the statement's own voting power — none — with every rewrite
    _seed(it_db)
    _write()
    _statement(BRADBURY, 80.9, label="Person", form="13G/A", day="2026-11-12",
               url="https://www.sec.gov/Archives/edgar/data/1982518/2/0001140361-26-000001-index.htm")
    assert _edges(it_db)[BRADBURY] == (80.9, None, "13G/A")
    assert _write() == 2
    assert _edges(it_db)[BRADBURY] == (80.9, 88.0, "13G/A")


def test_a_closed_holding_gets_none(it_db):
    _seed(it_db)
    it_db.run_command(f"MATCH (a {{id: '{BENNETT}'}})-[r:OWNS]->(b:Entity {{id: '{SDH}'}}) SET r.until = '2026-01-31'")
    assert _write() == 1
    assert _edges(it_db)[BENNETT] == (32.4, None, "13G")


def test_the_voting_claim_is_no_table_holding_for_the_next_reading(it_db):
    # the holder stays "covered by its statement": the table writes no second holding
    from app.scraper import sec_lookup
    from app.scraper.sec_writer import stated_by_13dg, write_table_holders
    _seed(it_db)
    _write()
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.sec_writer.statement_persons", return_value=[]):
        out = write_table_holders(SDH, FILING, TABLE, SID, {})
    assert (out["written"], out["covered"]) == (0, 3)
    assert stated_by_13dg(BRADBURY, SDH, SID) is True
    assert len(_edges(it_db)) == 3


def test_a_failure_does_not_stop_the_table_pass(it_db):
    _seed(it_db)
    with patch("app.scraper.sec_writer.record_claim", side_effect=RuntimeError("boom")):
        assert _write() == 0


def test_the_whole_graph_pass_keeps_it_and_says_so(it_db):
    """`close_absent_from_tables` → `read_table_and_close`: the table's rows are
    covered by the holders' statements, nothing is written from it — and the
    voting power of the two founders is kept and counted."""
    from app.scraper.sec_writer import close_absent_from_tables
    _seed(it_db)
    subs = {"cik": "1982518", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.sec_writer._statement_filers", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in TABLE["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=TABLE), \
         patch("app.scraper.sec_writer.statement_persons", return_value=[]):
        res = close_absent_from_tables()
    assert (res["voting"], res["written"], res["closed"]) == (2, 0, 0)
    assert ("Smith Douglas Homes Corp: 2 holder(s) of a 13D/G carry the voting power its DEF 14A of 2026-04-22 states"
            in res["lines"])
    e = _edges(it_db)
    assert (e[BRADBURY], e[BENNETT], e[CONIFER]) == ((81.2, 88.0, "13G"), (32.4, 10.0, "13G"), (15.0, None, "13G"))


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
    from app.scraper.sec_writer import write_table_holders
    holders: dict = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.sec_writer.statement_persons", return_value=[]), \
         patch("app.scraper.sec_writer._table_holder_node", return_value=None):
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
    from app.scraper.sec_writer import close_absent_from_tables
    _seed(it_db)
    subs = {"cik": "1982518", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.sec_writer._statement_filers", return_value=[]), \
         patch("app.scraper.sec_writer._table_holder_node", return_value=None), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in SHARED["rows"]]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=SHARED), \
         patch("app.scraper.sec_writer.statement_persons", return_value=[]):
        res = close_absent_from_tables()
    assert (res["voting"], res["written"], res["closed"]) == (2, 0, 0)
    assert _edges(it_db)[BRADBURY] == (81.2, 88.0, "13G")


def test_a_persons_row_under_a_shorter_first_name_carries_its_voting_power(it_db):
    """Findings item 215: the table writes "Tom Bradbury" and "Greg S. Bennett, M.B.A.",
    the statements are Thomas L. Bradbury's and Gregory S. Bennett's — the same
    people, and the voting power the table states reaches their holdings. A
    relative of the same surname gets nobody's."""
    from app.scraper import sec_lookup
    from app.scraper.sec_writer import write_table_holders
    _seed(it_db)
    table = {"as_of": "2025-12-31", "rows": [_row("Tom Bradbury", 90.0, 88.0), _row("Greg S. Bennett, M.B.A.", 10.0, 10.0),
                                             _row("Sarah Bradbury", 6.0, 5.0)]}
    holders: dict = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.sec_writer.statement_persons", return_value=[]), \
         patch("app.scraper.sec_writer._table_holder_node", return_value=None):
        write_table_holders(SDH, FILING, table, SID, {}, holders=holders)
    assert holders == {"Greg S. Bennett, M.B.A.": BENNETT}                   # "Tom" does not begin "Thomas"
    assert _write(table, holders) == 1
    assert _edges(it_db)[BENNETT] == (32.4, 10.0, "13G")
    assert _edges(it_db)[BRADBURY] == (81.2, None, "13G")
