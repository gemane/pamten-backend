"""The table pass knows who is party to the 13D filing groups the graph holds
(findings item 395), against a real ArcadeDB. Wendy's: Trian's twelve parties
stand on one node, "Voting group · 12 parties", with their statement of October
2026. The company's table of April names two of them, and EDGAR's index of its
filers lists Nelson Peltz with a 13D/A of 2011 (26.02 %). Only EDGAR is mocked."""
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID, WEN = "sec-edgar", "sec:0000030697"
PELTZ, MAY, TRIAN = "sec:0000928265", "sec:0000928264", "sec:0001345471"
FILING = {"form": "DEF 14A", "date": "2026-04-03", "url": "https://www.sec.gov/Archives/edgar/data/30697/x/wen-2026.htm"}


def _seed(it_db, day="2026-10-28", group="g", name="Voting group · 12 parties"):
    from app.scraper.sec_writer import _upsert_group_membership, _upsert_owns_sec
    if not it_db.run_command("MATCH (s:Source) RETURN s.id AS id"):
        it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
        it_db.run_command(f"CREATE (:Entity {{id: '{WEN}', name: \"Wendy's Co\", type: 'company', sec_cik: '0000030697'}})")
        it_db.run_command(f"CREATE (:Person {{id: '{PELTZ}', full_name: 'Nelson Peltz', sec_cik: '0000928265'}})")
        it_db.run_command(f"CREATE (:Person {{id: '{MAY}', full_name: 'Peter W. May', sec_cik: '0000928264'}})")
        it_db.run_command(f"CREATE (:Entity {{id: '{TRIAN}', name: 'Trian Fund Management, L.P.', type: 'company', sec_cik: '0001345471'}})")
    it_db.run_command(f"CREATE (:VotingGroup {{id: '{group}', name: '{name}', type: 'voting_group'}})")
    for party, label in ((PELTZ, "Person"), (MAY, "Person"), (TRIAN, "Entity")):
        _upsert_group_membership(party, group, label, SID, day)
    _upsert_owns_sec(owner_id=group, owned_id=WEN, source_id=SID, owner_label="VotingGroup", ownership_type="minority",
                     file_date=day, stake_percent=None, voting_shares=15000000, share_class="Common Stock",
                     filing_type="13D/A", source_url="https://www.sec.gov/Archives/edgar/data/30697/y/y-index.htm")


def _filer(cik, name, day, form="SC 13D/A"):
    return {"cik": cik, "name": name, "file_date": day, "form_type": form, "accession": f"{cik}-11-000001",
            "index_url": f"https://www.sec.gov/Archives/edgar/data/30697/{cik}/{cik}-index.htm"}


PELTZ_2011 = _filer("0000928265", "PELTZ NELSON", "2011-12-02")
STRANGER = _filer("0000000777", "Somebody Capital LLC", "2009-05-04")


def _row(name, pct, votes=None):
    return {"name": name, "names": [name], "stake_pct": pct, "share_class": None, "voting_power_pct": votes, "group": False}


TABLE = {"as_of": "2026-02-20", "rows": [_row("Nelson Peltz", 16.2), _row("Peter W. May", 16.1)]}


def _read(index, table=TABLE):
    """The filers `write_older_statements` asks EDGAR for, by CIK."""
    from app.scraper.table_pass import write_older_statements
    asked = []
    with patch("app.scraper.table_pass._statement_filers", return_value=index), \
         patch("app.scraper.sec_13dg.fetch_ownership_filings",
               side_effect=lambda *a, entries=None, **k: asked.extend(e["cik"] for e in entries) or []):
        write_older_statements(WEN, "Wendy's Co", "0000030697", FILING, table, SID)
    return asked


def _table(table=TABLE):
    """`write_table_holders`, no cover page readable and no name known to EDGAR."""
    from app.scraper import sec_lookup
    from app.scraper.table_pass import write_table_holders
    holders: dict[str, str] = {}
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        return write_table_holders(WEN, FILING, table, SID, holders=holders), holders


def test_a_partys_old_statement_is_not_fetched_beside_its_groups(it_db):
    """… nor anybody's old 13D for its cover: both rows are the group's parties', so none is open."""
    _seed(it_db)
    assert _read([PELTZ_2011, STRANGER]) == []


def test_a_party_that_filed_for_itself_after_the_group_is_read(it_db):
    _seed(it_db, day="2025-10-28")
    own = _filer("0000928265", "PELTZ NELSON", "2026-03-20", "SCHEDULE 13D/A")
    same_day = _filer("0000928264", "MAY PETER W", "2025-10-28", "SCHEDULE 13D/A")
    assert _read([own, same_day]) == ["0000928265"]


def test_the_newest_of_a_partys_groups_counts(it_db):
    _seed(it_db, day="2024-02-01", group="g-old", name="Joint filing · Trian Fund Management, L.P. and 2 affiliates")
    _seed(it_db, day="2026-10-28")
    assert _read([_filer("0000928265", "PELTZ NELSON", "2025-12-01", "SCHEDULE 13D/A")]) == []


def test_a_party_that_left_speaks_for_itself_again(it_db):
    _seed(it_db)
    it_db.run_command(f"MATCH (:Person {{id: '{PELTZ}'}})-[m:MEMBER_OF]->(:VotingGroup) SET m.until = '2026-01-15'")
    assert _read([PELTZ_2011]) == ["0000928265"]


@pytest.mark.parametrize("left, theirs", [("2026-05-01", False), ("2026-02-20", False), ("2026-02-19", True)])
def test_a_party_of_the_tables_day_is_the_groups_whenever_it_left(it_db, left, theirs):
    """Mid Penn's table of March 2026 names General American Capital, LLC, a party to the group's 13D until its
    amendment of May: written from the table, one block stood twice (findings item 383). The table is as of 2026-02-20."""
    _seed(it_db)
    it_db.run_command(f"MATCH (:Person {{id: '{PELTZ}'}})-[m:MEMBER_OF]->(:VotingGroup) SET m.until = '{left}'")
    assert _read([PELTZ_2011]) == (["0000928265"] if theirs else [])
    out, holders = _table()
    assert (out["covered"], out["written"], holders) == ((1, 1, {"Nelson Peltz": PELTZ}) if theirs else (2, 0, {}))


def test_what_a_party_filed_for_itself_after_it_left_is_read(it_db):
    # it left between the table's day of record and the day the table was filed; the group has filed again since
    _seed(it_db)
    it_db.run_command(f"MATCH (:Person {{id: '{PELTZ}'}})-[m:MEMBER_OF]->(:VotingGroup) SET m.until = '2026-03-01'")
    assert _read([_filer("0000928265", "PELTZ NELSON", "2026-03-20", "SCHEDULE 13D/A")]) == ["0000928265"]


def test_a_company_without_a_group_reads_as_before(it_db):
    _seed(it_db)
    it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) DELETE r")
    assert _read([PELTZ_2011, STRANGER]) == ["0000928265", "0000000777"]


def test_a_partys_row_is_the_groups_and_not_written_from_the_table(it_db):
    """The group's cover page cannot be read here; the graph knows its parties."""
    _seed(it_db)
    out, holders = _table()
    assert (out["covered"], out["written"], holders) == (2, 0, {})
    assert [r["n"] for r in it_db.run_command(f"MATCH (h)-[r:OWNS]->(:Entity {{id: '{WEN}'}}) RETURN h.id AS n")] == ["g"]


def test_a_partys_votes_go_to_no_namesake(it_db):
    """First Citizens: Lewis R. Holding II is party to the family's 13D, Lewis R. Holding has filed alone (in 2007
    there; here in a year that still counts, findings item 481)."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    it_db.run_command(f"MATCH (p:Person {{id: '{MAY}'}}) SET p.full_name = 'Lewis R. Holding II'")
    it_db.run_command("CREATE (:Person {id: 'sec:uncle', full_name: 'Lewis R. Holding'})")
    _upsert_owns_sec(owner_id="sec:uncle", owned_id=WEN, source_id=SID, owner_label="Person", ownership_type="minority",
                     file_date="2025-03-29", stake_percent=11.523, share_class="Class B", filing_type="13D/A",
                     source_url="https://www.sec.gov/Archives/edgar/data/30697/z/z-index.htm")
    _, holders = _table({"as_of": "2026-02-20", "rows": [_row("Lewis R. Holding II", 5.99, 3.64)]})
    assert holders == {}
    _, holders = _table({"as_of": "2026-02-20", "rows": [_row("Lewis R. Holding", 11.5, 7.0)]})
    assert holders == {"Lewis R. Holding": "sec:uncle"}
    # nor when the party has taken that name since its group filed (findings item 479)
    it_db.run_command(f"MATCH (p:Person {{id: '{MAY}'}}) SET p.former_names = ['Example Louis|2026-11-15']")
    _, holders = _table({"as_of": "2026-02-20", "rows": [_row("Lewis R. Holding II", 5.99, 3.64)]})
    assert holders == {}
