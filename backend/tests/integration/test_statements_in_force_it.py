"""The holders of a company without an ownership table (findings item 492; the
user, 2027-01-02), against a real ArcadeDB. The table pass read the 13D/G
statements around a table and nothing where there is none, so the page knew one
holder of such a company, the one that had been scraped for itself. Only EDGAR
is mocked: the record of the company, the index of its filers and the statements."""
import json
from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID, TODAY = "sec-edgar", "2027-01-01"
FJORD, FJORD_CIK = "sec:0000000900", "0000000900"
ALDER, BIRCH, CEDAR, DOGWOOD = "0000000101", "0000000102", "0000000103", "0000000104"
NAME = {ALDER: "Alder Example Advisors LLC", BIRCH: "Birch Example Management LLC",
        CEDAR: "Cedar Example Partners LP", DOGWOOD: "Dogwood Example Holdings Inc"}
ABROAD = ["6-K", "20-F", "6-K"]         # what a foreign company files: no proxy, no 10-K


class _Day(date):
    @classmethod
    def today(cls):
        return date.fromisoformat(TODAY)


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    """Each test on one day, by which goes what speaks for today still. By the company's own count it had 10,000 shares
    until 2025, and has 12,500 since."""
    from app.scraper import sec_13dg
    from app.scraper.sec_shares import SharesOutstanding
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: TODAY)
    monkeypatch.setattr("app.scraper.proxy_statement.date", _Day)
    monkeypatch.setattr(sec_13dg, "date", _Day)
    monkeypatch.setattr(sec_13dg, "_issuer_counts", lambda cik: lambda day: SharesOutstanding(
        12_500.0 if day >= "2026-01-01" else 10_000.0, f"{day[:4]}-01-01", {}))


@pytest.fixture
def fjord(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{FJORD}', name: 'Fjord Example Shipping Ltd', type: 'company', "
                      f"name_normalized: 'fjord example shipping', sec_cik: '{FJORD_CIK}'}})")
    for cik, name in NAME.items():
        it_db.run_command(f"CREATE (:Entity {{id: 'sec:{cik}', name: '{name}', type: 'company', sec_cik: '{cik}'}})")
    _held(DOGWOOD, "2025-01-15", 2000.0, 16.0, divided=True)
    return it_db


def _number(cik, day):
    """The accession number of the one statement a filer files in the year of ``day``."""
    return f"{cik}-{day[2:4]}-000001"


def _page(cik, day, folder=FJORD_CIK):
    number = _number(cik, day)
    return f"https://www.sec.gov/Archives/edgar/data/{int(folder)}/{number.replace('-', '')}/{number}-index.htm"


def _held(cik, day, shares, percent, divided, folder=FJORD_CIK):
    """A statement the graph has, ``divided`` by the company's count or as filed; ``folder``: the filer's number where
    its own scrape read it."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(f"sec:{cik}", FJORD, SID, ownership_type="minority", file_date=day, event_date=day, shares=shares,
                     stake_percent=percent, filing_type="13G/A", share_class="Ordinary Shares", source_url=_page(cik, day, folder),
                     **({"denominator_date": "2026-01-01", "shares_outstanding": 12500} if divided else {}))


#: {accession: what the statement says}, as `_fetch_13dg_xml` reads it
_STATED: dict[str, dict] = {}


def _filed(cik, day, shares, percent, before=(), form="SCHEDULE 13G/A", beside=None):
    """A filer's newest statement as the index has it; ``before``: its older ones, ``beside``: who reports the same
    shares on it."""
    _STATED[_number(cik, day)] = {
        "schedule": "13D" if "13D" in form else "13G", "issuer_cik": FJORD_CIK, "issuer_name": "Fjord Example Shipping Ltd",
        "issuer_cusip": None, "class_title": "Ordinary Shares", "event_date": day, "final_report": None, "filer_cik": cik,
        "comment_text": "", "raw_text": "", "signatures": [],
        "persons": [{"name": NAME[who], "cik": who, "percent": percent, "aggregate": shares, "sole_voting": shares,
                     "shared_voting": 0.0, "sole_dispositive": shares, "shared_dispositive": 0.0, "type_code": "IA"}
                    for who in (cik, beside) if who]}
    return {"cik": cik, "name": NAME[cik], "file_date": day, "form_type": form, "accession": _number(cik, day),
            "index_url": _page(cik, day), "before": [{k: v for k, v in b.items() if k != "before"} for b in before]}


def _record(forms=ABROAD, days=("2026-11-20", "2026-04-28", "2026-03-02")):
    return {"cik": FJORD_CIK, "name": "Fjord Example Shipping Ltd", "filings": {"recent": {
        "form": list(forms), "filingDate": list(days)[:len(forms)],
        "accessionNumber": [f"{FJORD_CIK}-26-00000{i}" for i in range(len(forms))],
        "fileNumber": ["001-40000"] * len(forms), "primaryDocument": [f"d{i}.htm" for i in range(len(forms))]}}}


@contextmanager
def _edgar(index, record=None):
    """EDGAR as the two halves of the table pass read it. Yields what they ask of it, in its order: "index" for
    the filers of the company, and the accession of each statement that is opened."""
    from app.scraper import sec_13dg_xml, sec_client, sec_filer, sec_lookup
    asked: list[str] = []

    def filers(cik):
        asked.append("index")
        return index

    def statement(cik, accession):
        asked.append(accession)
        return _STATED[accession]

    with patch.object(sec_client, "_submissions", return_value=_record() if record is None else record), \
         patch.object(sec_client, "_get_text", return_value="<html></html>"), \
         patch.object(sec_13dg_xml, "_fetch_13dg_xml", side_effect=statement), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch("app.scraper.table_pass._statement_filers", side_effect=filers):
        yield asked


def _first():
    from app.scraper.table_pass import write_table_statements
    return write_table_statements()


def _second():
    from app.scraper.table_pass import close_absent_from_tables
    return close_absent_from_tables()


def _holders(it_db):
    """{holder's CIK: (its percentage, its statement's day, until)}"""
    return {r["cik"]: (r["pct"], str(r["day"])[:10], r["until"]) for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{FJORD}'}}) RETURN a.sec_cik AS cik, r.stake_percent AS pct, "
        "r.source_date AS day, r.until AS until")}


def _kept(it_db):
    rows = it_db.run_command("MATCH (s:ImportState {key: 'table-statements'}) RETURN s.payload AS p")
    return json.loads(rows[0]["p"]) if rows else None


def test_the_holders_whose_statement_speaks_for_today_are_written(fjord):
    index = [_filed(ALDER, "2026-02-10", 1000.0, 8.0,                               # within five years
                    before=[_filed(ALDER, "2025-02-10", 600.0, 6.0)]),              # … and its one before is none of today
             _filed(DOGWOOD, "2025-01-15", 2000.0, 20.0),
             _filed(BIRCH, "2022-06-30", 900.0, 9.0, form="SCHEDULE 13D"),          # so is a 13D of 2022
             _filed(CEDAR, "2022-02-10", 800.0, 8.0)]                               # a 13G of then: fifteen months
    with _edgar(index) as asked:
        first = _first()
        assert asked == ["index", _number(ALDER, "2026"), _number(DOGWOOD, "2025"), _number(BIRCH, "2022")]
        second = _second()
        assert len(asked) == 4                                                      # nothing a second time
    assert (first["companies"], first["tables"], first["no_table"], first["in_force"], first["failed"]) == (1, 0, 1, 2, 0)
    assert first["lines"] == ["Fjord Example Shipping Ltd: 2 statement holders written — it has no ownership table, and "
                              "their 13D/G speak for today"]
    assert _kept(fjord) == {FJORD_CIK: {"table": None, "exited": [], "ended": []}}
    assert (second["in_force"], second["unasked"], second["failed"], second["lines"]) == (0, 0, 0, [])
    # all of one total, the company's 12,500 shares of today: the two older ones stated 20 and 9
    assert _holders(fjord) == {ALDER: (8.0, "2026-02-10", None), DOGWOOD: (16.0, "2025-01-15", None),
                               BIRCH: (7.2, "2022-06-30", None)}


def test_a_statement_read_by_its_holders_own_scrape_gets_the_total_of_the_others(fjord):
    """That scrape leaves the percentage as filed (findings item 480), also where nobody has filed anything new."""
    fjord.run_command("MATCH ()-[r:OWNS]->() DELETE r")
    _held(DOGWOOD, "2025-01-15", 2000.0, 20.0, divided=False, folder=DOGWOOD)
    _held(ALDER, "2026-02-10", 1000.0, 8.0, divided=True)
    index = [_filed(ALDER, "2026-02-10", 1000.0, 8.0), _filed(DOGWOOD, "2025-01-15", 2000.0, 20.0)]
    with _edgar(index) as asked:
        assert _first()["in_force"] == 0                                            # the graph had both
        assert _holders(fjord) == {ALDER: (8.0, "2026-02-10", None), DOGWOOD: (16.0, "2025-01-15", None)}
        _first()                                                                    # the next load
    assert asked == ["index", _number(ALDER, "2026"), _number(DOGWOOD, "2025"), "index"]


def test_a_joint_13d_read_by_its_filers_own_scrape_stays_its_filers(fjord):
    """That scrape writes the filer's line alone; the company's side makes a group of its parties."""
    _held(BIRCH, "2026-03-20", 900.0, 7.0, divided=False, folder=BIRCH)
    fjord.run_command(f"MATCH (:Entity {{id: 'sec:{BIRCH}'}})-[r:OWNS]->() SET r.filing_type = '13D'")
    with _edgar([_filed(ALDER, "2026-02-10", 1000.0, 8.0),
                 _filed(BIRCH, "2026-03-20", 900.0, 7.2, form="SCHEDULE 13D", beside=CEDAR)]):
        assert _first()["in_force"] == 1
    assert _holders(fjord) == {ALDER: (8.0, "2026-02-10", None), BIRCH: (7.2, "2026-03-20", None),
                               DOGWOOD: (16.0, "2025-01-15", None)}


def test_nothing_is_opened_where_the_graph_has_what_they_filed(fjord):
    """Nor a joint report it has, which the index names under the number of each who filed it."""
    joint = _filed(DOGWOOD, "2025-01-15", 2000.0, 20.0)
    with _edgar([joint, {**joint, "cik": CEDAR, "name": NAME[CEDAR]}]) as asked:
        first = _first()
    assert asked == ["index"] and (first["no_table"], first["in_force"], first["lines"]) == (1, 0, [])
    assert _holders(fjord) == {DOGWOOD: (16.0, "2025-01-15", None)}


def test_a_statement_older_than_the_one_the_graph_has_is_not_opened(fjord):
    """The index lags behind what the holder's own scrape has read."""
    with _edgar([_filed(DOGWOOD, "2024-11-04", 1500.0, 15.0)]) as asked:
        assert _first()["in_force"] == 0
    assert asked == ["index"] and _holders(fjord) == {DOGWOOD: (16.0, "2025-01-15", None)}


def test_an_exit_ends_the_statement_the_graph_has(fjord):
    """An exit ends what is read in the same call, and here no table asks who is left."""
    was = _filed(DOGWOOD, "2025-01-15", 2000.0, 20.0)
    with _edgar([_filed(DOGWOOD, "2026-05-11", 0.0, 0.0, before=[was])]) as asked:
        assert _first()["in_force"] == 0
    assert asked == ["index", _number(DOGWOOD, "2026"), _number(DOGWOOD, "2025")]
    assert _holders(fjord) == {DOGWOOD: (20.0, "2025-01-15", "2026-05-11")}         # as filed, for it ended by its own word


def test_what_a_rule_has_ended_stays_ended_when_it_is_read_beside_the_others(fjord):
    _held(CEDAR, "2025-02-10", 800.0, 6.4, divided=True)
    fjord.run_command(f"MATCH (:Entity {{id: 'sec:{CEDAR}'}})-[r:OWNS]->() SET r.until = '2026-03-31', "
                      "r.until_reason = 'reported_by_parent'")
    with _edgar([_filed(ALDER, "2026-02-10", 1000.0, 8.0), _filed(CEDAR, "2025-02-10", 800.0, 8.0)]) as asked:
        assert _first()["in_force"] == 1
    assert _number(CEDAR, "2025") in asked
    assert _holders(fjord) == {ALDER: (8.0, "2026-02-10", None), CEDAR: (6.4, "2025-02-10", "2026-03-31"),
                               DOGWOOD: (16.0, "2025-01-15", None)}


def test_an_exit_after_the_end_moves_no_end(fjord):
    """The holding it was about ended by a rule, on an earlier day: that statement is not opened once more."""
    fjord.run_command("MATCH ()-[r:OWNS]->() SET r.until = '2026-03-31', r.until_reason = 'reported_by_parent'")
    with _edgar([_filed(DOGWOOD, "2026-05-11", 0.0, 0.0, before=[_filed(DOGWOOD, "2025-01-15", 2000.0, 20.0)])]) as asked:
        _first()
    assert asked == ["index", _number(DOGWOOD, "2026")]
    assert _holders(fjord) == {DOGWOOD: (16.0, "2025-01-15", "2026-03-31")}


@pytest.mark.parametrize("left, read", [(None, False), ("2026-06-30", False), ("2025-03-03", False), ("2024-01-02", True)])
def test_a_partys_statement_from_before_its_groups_is_not_opened(fjord, left, read):
    """A joint 13D is the word of each of its parties. Who had left before filing alone has the later word."""
    from app.scraper.sec_writer import _upsert_group_membership, _upsert_owns_sec
    fjord.run_command("CREATE (:VotingGroup {id: 'g', name: 'Joint filing · 2 parties', type: 'voting_group'})")
    _upsert_group_membership(f"sec:{CEDAR}", "g", "Entity", SID, "2023-01-02")
    if left:
        fjord.run_command(f"MATCH (:Entity {{id: 'sec:{CEDAR}'}})-[m:MEMBER_OF]->() SET m.until = '{left}'")
    day = left or "2026-08-03"
    _upsert_owns_sec(owner_id="g", owned_id=FJORD, source_id=SID, owner_label="VotingGroup", ownership_type="minority",
                     file_date=day, stake_percent=None, voting_shares=3000, share_class="Ordinary Shares",
                     filing_type="13D/A", source_url=_page(BIRCH, day))
    with _edgar([_filed(CEDAR, "2025-03-03", 800.0, 8.0, form="SCHEDULE 13D")]) as asked:
        _first()
    assert asked == ["index", _number(CEDAR, "2025")][:1 + read]


def test_all_of_them_are_read_however_many_they_are(fjord, monkeypatch):
    """A scrape stops at twenty holders; on Amber International 28 had filed what the graph did not have."""
    words = "Ash Beech Box Cherry Elder Elm Fir Hazel Holly Ivy Juniper Larch Lime Maple Oak Pear Pine Plum Poplar Rowan Spruce Willow".split()
    for n, word in enumerate(words, 1):
        monkeypatch.setitem(NAME, f"00000002{n:02}", f"{word} Example Capital LLC")
        fjord.run_command(f"CREATE (:Entity {{id: 'sec:00000002{n:02}', name: '{word} Example Capital LLC', type: 'company', "
                          f"sec_cik: '00000002{n:02}'}})")
    with _edgar([_filed(f"00000002{n:02}", "2026-02-10", 700.0, 5.6) for n in range(1, 23)]):
        assert _first()["in_force"] == 22
    assert len(_holders(fjord)) == 23


def test_an_index_that_did_not_answer_is_asked_again_by_the_second_half(fjord):
    with _edgar(None) as asked:
        first = _first()
        assert (first["no_table"], first["in_force"], _kept(fjord)) == (1, 0, {})
        again = _second()
    assert (again["in_force"], again["unasked"], asked) == (0, 1, ["index", "index"])
    with _edgar([_filed(ALDER, "2026-02-10", 1000.0, 8.0)]) as asked:
        second = _second()
    assert asked == ["index", _number(ALDER, "2026")] and (second["in_force"], second["unasked"]) == (1, 0)
    assert second["lines"] == ["Fjord Example Shipping Ltd: 1 statement holders written — it has no ownership table, and "
                               "their 13D/G speak for today"]
    assert set(_holders(fjord)) == {ALDER, DOGWOOD}


@pytest.mark.parametrize("record", [
    _record(["6-K", "N-CSR", "6-K"]),                                                         # a registered fund
    _record(["15-12B", "25-NSE", "6-K"], ["2022-11-07", "2022-10-28", "2022-04-28"]),         # its shares are gone
    _record(["SCHEDULE 13G", "REGDEX", "D/A"]),                                               # a number it does not report under
    {},                                                                                       # its record was lost
])
def test_who_is_not_asked_for(fjord, record):
    gone = [{"date": "2022-10-28"}] if "25-NSE" in str(record) else []
    with _edgar([_filed(ALDER, "2026-02-10", 1000.0, 8.0)], record) as asked, \
         patch("app.scraper.sec_class_end.class_ends", return_value=gone):
        first, second = _first(), _second()
    assert asked == [] and (first["no_table"], first["in_force"], second["in_force"], second["unasked"]) == (0, 0, 0, 0)
    assert (_kept(fjord) == {}) is (not record)                                     # a lost record is read again
    assert set(_holders(fjord)) == {DOGWOOD}


@pytest.mark.parametrize("form", ["8-A12B", "10-12G", "20FR12B", "8-K12B"])
def test_a_company_in_its_first_weeks_is_asked_for(fjord, form):
    """A Schedule 13D is due five days after the listing, the first report weeks later."""
    with _edgar([_filed(ALDER, "2026-02-10", 1000.0, 8.0)], _record(["8-K", form, "S-1/A"])):
        assert _first()["in_force"] == 1


def test_the_companys_own_scrape_does_not_ask_here(fjord):
    """It has read its statements itself, a moment before."""
    from app.scraper.table_pass import read_table_and_close
    with _edgar([_filed(ALDER, "2026-02-10", 1000.0, 8.0)]) as asked:
        assert read_table_and_close(FJORD, FJORD_CIK, _record(), write=True, source_id=SID)["in_force"] is None
    assert asked == []
