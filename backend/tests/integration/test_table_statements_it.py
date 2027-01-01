"""The table pass in two halves (findings item 249), against a real ArcadeDB.

`write_table_statements` reads and writes the 13D/G statements around every
issuer's ownership table BEFORE the identity steps — the securities bridge
links an issuer through the covers' CUSIPs they carry —, and
`close_absent_from_tables` writes the tables' own rows and closes AFTER them,
taking over what the first half read instead of reading it again. The case is
item 116's: GCI Liberty's table of 2026-03-12 lists The Vanguard Group and
BlackRock; since then The Vanguard Group's 13G/A states 0 % and Cox
Enterprises filed a 13D."""
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
GCI, ISSUER = "0002057463", "sec:0002057463"
BLK, VG, HARBOR = "lei:blk", "lei:vg", "harbor"
VANGUARD_EXIT = "0000102909-26-000394"      # The Vanguard Group, 0 % on 2026-03-26 (the real filing)
SUBS = {"cik": GCI, "filings": {"recent": {
    "form": ["SCHEDULE 13D", "SCHEDULE 13G/A", "DEF 14A", "10-K"],
    "filingDate": ["2026-08-25", "2026-03-26", "2026-03-12", "2026-02-01"],
    "accessionNumber": ["0000000042-26-000001", VANGUARD_EXIT, "0001140361-26-000001", "0002057463-26-000001"],
    "fileNumber": ["005-94001", "005-94001", "001-41999", "001-41999"],
    "primaryDocument": ["primary_doc.xml", "primary_doc.xml", "def14a.htm", "10k.htm"]}}}
COX = {"schedule": "13D", "issuer_cik": GCI, "issuer_name": "GCI Liberty Inc", "issuer_cusip": None,
       "class_title": "Common Stock", "event_date": "2026-08-20", "final_report": None, "filer_cik": "0000000042",
       "comment_text": "", "persons": [{"name": "Cox Enterprises, Inc.", "cik": "0000000042", "percent": 28.7,
                                        "aggregate": 2870.0, "sole_voting": 2870.0, "shared_voting": 0.0,
                                        "sole_dispositive": 2870.0, "shared_dispositive": 0.0, "type_code": "CO"}]}


class _Day(date):
    @classmethod
    def today(cls):
        return cls(2027, 1, 1)


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    """Each test on one day: which statements and tables speak for today still goes by it."""
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: _Day.today().isoformat())
    monkeypatch.setattr("app.scraper.proxy_statement.date", _Day)


def _row(name, pct):
    return {"name": name, "names": [name], "stake_pct": pct, "share_class": None, "voting_power_pct": None,
            "group": False}


TABLE = {"as_of": "2026-03-02", "rows": [_row("The Vanguard Group", 10.84), _row("BlackRock, Inc.", 6.9),
                                         _row("Harbor Lights Entertainment, Inc.", 100.0)]}


def _seed(it_db):
    """GCI Liberty, known only as BlackRock's 13G/A issuer: nobody scraped it."""
    from app.scraper.sec_writer import _upsert_owns_sec
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{ISSUER}', name: 'GCI Liberty Inc', type: 'company', "
                      f"name_normalized: 'gci liberty', sec_cik: '{GCI}'}})")
    for eid, name, key in ((BLK, "BlackRock, Inc.", "blackrock"), (VG, "VANGUARD GROUP INC", "vanguard group"),
                           (HARBOR, "Harbor Lights Entertainment, Inc.", "harbor lights entertainment")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', name_normalized: '{key}'}})")
    _upsert_owns_sec(BLK, ISSUER, SID, ownership_type="minority", file_date="2026-02-01", stake_percent=6.9,
                     filing_type="13G/A", source_url="https://www.sec.gov/blk-index.htm")


@contextmanager
def _edgar(index=()):
    """EDGAR as the two halves read it; yields the accessions of the statements opened."""
    from app.scraper import sec_13dg_xml, sec_client, sec_filer, sec_lookup
    fixtures = Path(__file__).parent.parent / "scraper" / "fixtures"
    exit_xml = sec_13dg_xml._parse_13dg_xml((fixtures / "13ga_vanguard_exit.xml").read_text())
    opened: list[str] = []

    def statement(cik, accession):
        opened.append(accession)
        return exit_xml if accession == VANGUARD_EXIT else COX

    with patch.object(sec_client, "_submissions", return_value=SUBS), \
         patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch.object(sec_13dg_xml, "_fetch_13dg_xml", side_effect=statement), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", return_value=index if index is None else list(index)), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=TABLE), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": r["name"], "percents": [r["stake_pct"]]} for r in TABLE["rows"]]), \
         patch("app.scraper.table_pass.statement_persons", return_value=[]):
        yield opened


def _open(it_db):
    return {r["n"]: (r["pct"], r["ft"]) for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{ISSUER}'}}) WHERE r.until IS NULL "
        "RETURN a.name AS n, r.stake_percent AS pct, r.filing_type AS ft")}


def _kept(it_db):
    rows = it_db.run_command("MATCH (s:ImportState {key: 'table-statements'}) RETURN s.payload AS p")
    return json.loads(rows[0]["p"]) if rows else None


def test_the_statement_half_writes_the_statements_and_nothing_of_the_table(it_db):
    from app.scraper.table_pass import write_table_statements
    _seed(it_db)
    with _edgar() as opened:
        res = write_table_statements()
    # Cox's 13D is in the graph for the bridge and the dedups to see; no table
    # row is written, nobody is closed
    assert _open(it_db) == {"Cox Enterprises, Inc.": (28.7, "13D"), "BlackRock, Inc.": (6.9, "13G/A")}
    assert sorted(opened) == sorted(["0000000042-26-000001", VANGUARD_EXIT])
    assert (res["companies"], res["tables"], res["statements"], res["older"], res["failed"]) == (1, 1, 1, 0, 0)
    assert res["lines"] == ["GCI Liberty Inc: 1 statement holders written — 13D/G filed since its DEF 14A of 2026-03-12"]
    assert res["nobody"] == []
    kept = _kept(it_db)
    assert list(kept) == [GCI] and kept[GCI]["table"].endswith("def14a.htm")
    assert "The Vanguard Group" in kept[GCI]["exited"]


@pytest.mark.parametrize("rows, silent", [
    ([], True), ([_row("Jane Director", 1.2)], True),                                       # nobody, or the officers alone
    ([{**_row("Entities affiliated with Citigroup Inc.", None), "voting_power_pct": 8.2}], False),   # SmartRent: votes only
])
def test_a_table_that_names_no_large_holder_is_said_by_the_companys_name(it_db, rows, silent):
    """Findings item 384: seventy tables of a layout the reader did not know gave no row, and nothing said so."""
    from app.scraper.table_pass import write_table_statements
    _seed(it_db)
    with _edgar(), patch("app.scraper.proxy_statement.read_holder_table", return_value={"as_of": None, "rows": rows}):
        res = write_table_statements()
    assert res["nobody"] == (["GCI Liberty Inc"] if silent else []) and res["tables"] == 1


def test_a_registered_funds_table_is_not_read(it_db):
    """Its proxy lists the holders of a series, not of a company."""
    from app.scraper import sec_client
    from app.scraper.table_pass import write_table_statements
    _seed(it_db)
    recent = SUBS["filings"]["recent"]
    subs = {"cik": GCI, "filings": {"recent": {
        "form": ["N-CSR", *recent["form"]], "filingDate": ["2026-12-04", *recent["filingDate"]],
        "accessionNumber": ["0002057463-26-000011", *recent["accessionNumber"]], "fileNumber": ["811-00001", *recent["fileNumber"]],
        "primaryDocument": ["ncsr.htm", *recent["primaryDocument"]]}}}
    with _edgar() as opened, patch.object(sec_client, "_submissions", return_value=subs):
        res = write_table_statements()
    assert (res["companies"], res["tables"], res["statements"], opened) == (1, 0, 0, [])
    assert set(_open(it_db)) == {"BlackRock, Inc."}


def test_an_amended_annual_report_without_a_table_is_not_the_table(it_db):
    """Findings item 298: a 10-K/A filed after the proxy for something else
    (LENSAR's corrected audit report) carries no table. The statements are read
    around the proxy, as before the amendment was filed — Cox's 13D of August
    is one filed SINCE the table, not one older than a table of December."""
    from app.scraper import sec_client
    from app.scraper.table_pass import write_table_statements
    _seed(it_db)
    recent = SUBS["filings"]["recent"]
    subs = {"cik": GCI, "filings": {"recent": {
        "form": ["10-K/A", *recent["form"]], "filingDate": ["2026-12-18", *recent["filingDate"]],
        "accessionNumber": ["0002057463-26-000009", *recent["accessionNumber"]], "fileNumber": ["001-41999", *recent["fileNumber"]],
        "primaryDocument": ["amendment2.htm", *recent["primaryDocument"]]}}}
    rows = [{"name": r["name"], "percents": [r["stake_pct"]]} for r in TABLE["rows"]]
    with _edgar(), \
         patch.object(sec_client, "_submissions", return_value=subs), \
         patch.object(sec_client, "_get_text",
                      side_effect=lambda url, *a, **k: "amendment" if url.endswith("amendment2.htm") else "proxy"), \
         patch("app.scraper.proxy_statement.read_holder_table",
               side_effect=lambda html, filed=None: TABLE if html == "proxy" else {"rows": []}), \
         patch("app.scraper.proxy_statement.read_holder_rows", side_effect=lambda html: rows if html == "proxy" else []):
        res = write_table_statements()
    assert res["lines"] == ["GCI Liberty Inc: 1 statement holders written — 13D/G filed since its DEF 14A of 2026-03-12"]
    assert _open(it_db) == {"Cox Enterprises, Inc.": (28.7, "13D"), "BlackRock, Inc.": (6.9, "13G/A")}
    assert _kept(it_db)[GCI]["table"].endswith("def14a.htm")


def test_the_table_half_takes_over_what_the_statement_half_read(it_db):
    from app.scraper.table_pass import close_absent_from_tables, write_table_statements
    _seed(it_db)
    with _edgar() as opened:
        write_table_statements()
        first = len(opened)
        res = close_absent_from_tables()
        assert len(opened) == first                     # no statement is opened a second time
    # The Vanguard Group left since the table and is not written from it; the
    # holder no statement covers is
    assert _open(it_db) == {"Cox Enterprises, Inc.": (28.7, "13D"), "BlackRock, Inc.": (6.9, "13G/A"),
                            "Harbor Lights Entertainment, Inc.": (100.0, "DEF 14A")}
    assert (res["statements"], res["older"], res["written"], res["exited"], res["closed"]) == (0, 0, 1, 1, 0)


def test_run_alone_the_table_half_reads_the_statements_itself(it_db):
    from app.scraper.table_pass import close_absent_from_tables
    _seed(it_db)
    with _edgar() as opened:
        res = close_absent_from_tables()
    assert sorted(opened) == sorted(["0000000042-26-000001", VANGUARD_EXIT])
    assert _open(it_db) == {"Cox Enterprises, Inc.": (28.7, "13D"), "BlackRock, Inc.": (6.9, "13G/A"),
                            "Harbor Lights Entertainment, Inc.": (100.0, "DEF 14A")}
    assert (res["statements"], res["written"], res["exited"]) == (1, 1, 1)


@pytest.mark.parametrize("change", ["old", "another table"])
def test_a_reading_that_is_old_or_of_another_table_is_not_taken_over(it_db, change):
    """A table pass run by hand days later, or after the issuer filed a new
    proxy: statements were filed since, and it reads them itself."""
    from app.scraper.table_pass import close_absent_from_tables, write_table_statements
    _seed(it_db)
    with _edgar() as opened:
        write_table_statements()
        if change == "old":
            then = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
            it_db.run_sql("UPDATE ImportState SET last_run_at = :t WHERE key = 'table-statements'", {"t": then})
        else:
            kept = _kept(it_db)
            kept[GCI]["table"] = "https://www.sec.gov/last-years-def14a.htm"
            it_db.run_sql("UPDATE ImportState SET payload = :p WHERE key = 'table-statements'", {"p": json.dumps(kept)})
        first = len(opened)
        res = close_absent_from_tables()
        assert len(opened) == first + 2
    assert res["statements"] == 1 and res["exited"] == 1


def test_an_issuer_whose_index_did_not_answer_is_read_again_by_the_table_half(it_db):
    """The index of the issuer's filers lost to the network (item 155): what
    the statement half read is not the whole of it, so nothing is kept and the
    table half asks again, minutes later."""
    from app.scraper.table_pass import close_absent_from_tables, write_table_statements
    _seed(it_db)
    with _edgar(index=None) as opened:
        write_table_statements()
        assert _kept(it_db) == {}
    with _edgar() as opened:
        close_absent_from_tables()
        assert sorted(opened) == sorted(["0000000042-26-000001", VANGUARD_EXIT])
    assert "Harbor Lights Entertainment, Inc." in _open(it_db)


def test_a_trial_run_leaves_no_record(it_db):
    from app.scraper.table_pass import write_table_statements
    _seed(it_db)
    with _edgar():
        assert write_table_statements(limit=1)["statements"] == 1
    assert _kept(it_db) is None
