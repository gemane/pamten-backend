"""A 13D/G holding ends when the issuer's own ownership table no longer names
its holder (findings item 99), against a real ArcadeDB. Sirius XM's 2026 proxy
lists Berkshire Hathaway (37.1 %), John C. Malone and Vanguard as its 5 %
holders — not Apollo (16.16 %, 13D/A 2003) or CNA (5.6 %, 2001), whose
statements stayed live and were summed."""
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
SIRIUS = "lei:54930055RWDMVXAGZK98"
APOLLO, CNA, BRK, BUFFETT, WELL, LATE, BLKF, BLK, NICO = (
    "sec:0001068331", "sec:0000021175", "lei:5493000C01ZX7D35SD85", "sec:0000315090",
    "sec:0000902219", "sec:0000000001", "sec:0001364742", "lei:529900VBK42Y5HHRMD23", "sec:0000070866")
FILING = {"form": "DEF 14A", "date": "2026-04-10",
          "url": "https://www.sec.gov/Archives/edgar/data/908937/000110465926041777/tm261591-1_def14a.htm"}
ROWS = [{"name": "Berkshire Hathaway Inc.", "percents": [37.1]},
        {"name": "The Vanguard Group", "percents": [5.4]},
        {"name": "John C. Malone", "percents": [6.6]},
        {"name": "BlackRock, Inc.", "percents": [5.1]},
        {"name": "Gregory B. Maffei", "percents": [2.29]}]
#: what each statement's cover pages name (the filing is not read in the test)
PERSONS = {APOLLO: ["Apollo Investment Fund IV, L.P."], CNA: ["CNA Financial Corp"],
           BUFFETT: ["Warren E. Buffett", "Berkshire Hathaway Inc."], WELL: ["Wellington Management"],
           NICO: ["National Indemnity Company"]}


def _url(owner):
    return f"https://www.sec.gov/Archives/edgar/data/1/0000000000{owner[-6:]}/x-{owner[-6:]}-index.htm"


def _seed(it_db):
    it_db.run_command(f"CREATE (:Entity {{id: '{SIRIUS}', name: 'SIRIUS XM HOLDINGS INC.', type: 'company', "
                      "sec_cik: '0000908937'})")
    for eid, name in ((APOLLO, "Apollo Investment Fund Iv Lp"), (CNA, "Cna Financial Corp"),
                      (BRK, "BERKSHIRE HATHAWAY INC"), (WELL, "WELLINGTON MANAGEMENT GROUP LLP"),
                      (LATE, "Late Holder LLC"), (BLKF, "BlackRock Finance, Inc."), (BLK, "BlackRock, Inc."),
                      (NICO, "NATIONAL INDEMNITY CO")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    it_db.run_command(f"CREATE (:Person {{id: '{BUFFETT}', full_name: 'Warren Buffett'}})")
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for owner, filed, pct, form in ((APOLLO, "2003-03-12", 16.16, "13D/A"), (CNA, "2001-02-13", 5.6, "13G"),
                                    (BRK, "2025-09-30", 37.1, "13G/A"), (BUFFETT, "2025-02-14", 34.963, "13G/A"),
                                    (WELL, "2013-02-14", 2.7, "13G/A"), (LATE, "2026-03-01", 6.0, "13G"),
                                    (BLKF, "2024-01-31", 5.2, "13G/A"), (NICO, "2024-02-14", 6.0, "13G")):
        _statement(owner, filed, pct, form)
    # BlackRock Finance is BlackRock, Inc.'s subsidiary (its Exhibit 21)
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=BLK, owned_id=BLKF, source_id=SID, ownership_type="controlling",
                     file_date="2026-02-25", stake_percent=None, filing_type="EX-21",
                     filing_dates_the_stake=False, source_url="https://www.sec.gov/blk-ex21.htm")
    # National Indemnity is Berkshire's: a name with no word of its parent's
    _upsert_owns_sec(owner_id=BRK, owned_id=NICO, source_id=SID, ownership_type="controlling",
                     file_date="2026-02-25", stake_percent=None, filing_type="EX-21",
                     filing_dates_the_stake=False, source_url="https://www.sec.gov/brk-ex21.htm")


def _statement(owner, filed, pct, form):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=SIRIUS, source_id=SID, ownership_type="minority",
                     file_date=filed, stake_percent=pct, filing_type=form,
                     since_date=filed, since_basis="first_reported", source_url=_url(owner),
                     owner_label="Person" if owner == BUFFETT else "Entity")


def _persons(url):
    return next((v for k, v in PERSONS.items() if url == _url(k)), [])


def _owners(it_db):
    return {r["a"]: r for r in it_db.run_command(
        "MATCH (a)-[r:OWNS]->(b:Entity {id: $b}) RETURN a.id AS a, r.until AS until, "
        "r.until_reason AS why, r.until_source_url AS url, r.stale AS stale", {"b": SIRIUS})}


def _close(rows=ROWS):
    from app.scraper.table_pass import close_absent_from_table
    with patch("app.scraper.table_pass.statement_persons", side_effect=_persons) as read:
        return close_absent_from_table(SIRIUS, FILING, rows), read


def test_the_holders_the_table_no_longer_names_end_on_its_date(it_db):
    _seed(it_db)
    n, read = _close()
    owners = _owners(it_db)
    assert n == 2
    for gone in (APOLLO, CNA):
        assert (owners[gone]["until"], owners[gone]["why"], owners[gone]["url"]) == \
            ("2026-04-10", "not_in_issuer_table", FILING["url"])
        assert not owners[gone]["stale"]
    assert owners[BRK]["until"] is None          # named
    assert owners[BUFFETT]["until"] is None      # his statement names Berkshire, which the table lists
    assert owners[BLKF]["until"] is None         # its parent is named (and shares its word)
    assert owners[NICO]["until"] is None         # its parent Berkshire is named
    assert owners[WELL]["until"] is None         # under 5 %: the table cannot contradict it
    assert owners[LATE]["until"] is None         # filed after the table's record date
    # a statement is read only when its holder's own names are not in the table: Apollo, CNA and
    # Buffett (the Sirius table lists Berkshire, not him — his cover page names Berkshire)
    assert sorted(c.args[0] for c in read.call_args_list) == sorted([_url(APOLLO), _url(CNA), _url(BUFFETT)])
    assert _close()[0] == 0                       # idempotent


def test_a_holder_with_a_name_of_common_words_is_found_in_the_table(it_db):
    """Findings item 467: Compass Minerals' proxy lists M Partners Fund LP with
    5.47 %, and the table pass ended its holding on that proxy's day. "Fund" and
    "partners" say nothing about who holds, a single letter neither, and nothing
    was left to compare."""
    _seed(it_db)
    listed, gone = "sec:0000000467", "sec:0000000468"
    for eid, name in ((listed, "M Partners Fund LP"), (gone, "Fund 1 Investments, LLC")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
        _statement(eid, "2025-11-18", 5.49, "13G")
        PERSONS[eid] = [name]
    try:
        _close(ROWS + [{"name": "M Partners Fund LP", "percents": [5.47]}])
        owners = _owners(it_db)
    finally:
        for eid in (listed, gone):
            PERSONS.pop(eid)
    assert owners[listed]["until"] is None
    assert (owners[gone]["until"], owners[gone]["why"]) == ("2026-04-10", "not_in_issuer_table")


def test_a_holder_is_closed_only_when_over_5_percent_by_both_figures(it_db):
    """Findings item 250: Morgan Stanley filed 4.9 % of Teleflex in February; a
    buyback later makes the same shares 5.45 %, and the table of April — right
    to leave out a holder under 5 % — closed the holding. Item 265, the other
    way round: Dimensional filed 5.1 % of CNB Financial and holds 3.63 % of the
    shares there are now — the table need not name it either."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    under, shrunk, over = "sec:0000000777", "sec:0000000778", "sec:0000000779"
    cases = ((under, "Morgan Stanley", 4.9, 5.4522), (shrunk, "Dimensional Fund Advisors", 5.1, 3.6258),
             (over, "Par Investment Partners", 6.2, 5.9))
    for eid, name, filed, now in cases:
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
        _upsert_owns_sec(owner_id=eid, owned_id=SIRIUS, source_id=SID, ownership_type="minority",
                         file_date="2025-11-14", stake_percent=now, filed_stake_percent=filed, shares=1_000_000,
                         shares_outstanding=20_000_000, denominator_date="2026-11-03", filing_type="13G/A",
                         since_date="2025-11-14", since_basis="first_reported", source_url=_url(eid))
        PERSONS[eid] = [name]
    try:
        _close()
        owners = _owners(it_db)
    finally:
        for eid, *_ in cases:
            PERSONS.pop(eid)
    assert owners[under]["until"] is None                               # it reported 4.9 %: no table lists that
    assert owners[shrunk]["until"] is None                              # 3.63 % of today's shares: nor that
    assert (owners[over]["until"], owners[over]["why"]) == ("2026-04-10", "not_in_issuer_table")   # 6.2 % filed, 5.9 % now


def test_less_than_5_percent_is_under_5_percent_as_filed(it_db):
    """Findings item 291: Columbia Wanger's closing 13G/A on Pool says "Less
    than 5%". Stored as 5.0 it was a 5 % holder the table of 2026 contradicted;
    it is under 5 %, which no table lists."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _seed(it_db)
    bound, figure = "sec:0000000881", "sec:0000000882"
    for eid, name, is_bound in ((bound, "Columbia Wanger Asset Management", True), (figure, "Exactly Five Partners", False)):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
        _upsert_owns_sec(owner_id=eid, owned_id=SIRIUS, source_id=SID, ownership_type="minority",
                         file_date="2015-02-10", stake_percent=5.0, stake_is_upper_bound=is_bound, filing_type="13G/A",
                         since_date="2014-12-31", since_basis="first_reported", source_url=_url(eid))
        PERSONS[eid] = [name]
    try:
        _close()
        owners = _owners(it_db)
    finally:
        PERSONS.pop(bound), PERSONS.pop(figure)
    assert owners[bound]["until"] is None
    assert (owners[figure]["until"], owners[figure]["why"]) == ("2026-04-10", "not_in_issuer_table")


def test_a_filing_group_under_5_percent_is_not_ended_by_the_table(it_db):
    """Findings item 397: a 13D group states no stake of its own, only the
    percentage of its bloc. JAB's last report on Keurig Dr Pepper says 4.4 %:
    the table, which lists who holds more than 5 %, need not name it — and
    ended it all the same, with 37 groups more on dev."""
    from app.scraper.sec_writer import _upsert_owns_sec, _upsert_voting_group
    _seed(it_db)
    groups = {}
    for name, bloc, last in (("Four Example Partners", 4.4, "2025-11-14"), ("Six Example Partners", 6.2, None)):
        gid = groups[name] = _upsert_voting_group(subject_id=SIRIUS, subject_name="SIRIUS XM HOLDINGS INC.",
                                                  roster=[name, f"{name} GP"], source_id=SID, filer=name)
        _upsert_owns_sec(owner_id=gid, owned_id=SIRIUS, source_id=SID, owner_label="VotingGroup",
                         ownership_type="minority", file_date="2025-11-14", stake_percent=None, bloc_percent=bloc,
                         voting_shares=1_000_000, filing_type="13D/A", since_date="2025-11-14",
                         since_basis="first_reported", source_url=_url(gid), final_report=last)
        PERSONS[gid] = [name]
    try:
        _close()
        owners = _owners(it_db)
    finally:
        for gid in groups.values():
            PERSONS.pop(gid)
    four, six = (owners[groups[n]] for n in groups)
    assert four["until"] is None and four["stale"]              # open, and dimmed as its last report
    assert (six["until"], six["why"]) == ("2026-04-10", "not_in_issuer_table")


def test_a_table_without_a_5_percent_holder_is_no_evidence(it_db):
    _seed(it_db)
    n, read = _close([{"name": "Gregory B. Maffei", "percents": [2.29]}])
    assert n == 0 and read.call_count == 0
    assert all(o["until"] is None for o in _owners(it_db).values())


def test_a_statement_that_cannot_be_read_is_kept(it_db):
    _seed(it_db)
    from app.scraper.table_pass import close_absent_from_table
    with patch("app.scraper.table_pass.statement_persons", return_value=[]):
        assert close_absent_from_table(SIRIUS, FILING, ROWS) == 0


def test_the_groups_reporting_person_keeps_the_holding(it_db):
    # a holder listed only by the group's controlling person: Berkshire's
    # statement names Warren E. Buffett, and Occidental's table lists him alone
    _seed(it_db)
    rows = [{"name": "Warren E. Buffett", "percents": [32.43]}]
    PERSONS[BRK] = ["Berkshire Hathaway Inc.", "Warren E. Buffett"]
    try:
        _close(rows)
    finally:
        PERSONS.pop(BRK)
    owners = _owners(it_db)
    assert owners[BRK]["until"] is None and owners[BUFFETT]["until"] is None
    assert owners[APOLLO]["until"] == "2026-04-10"


def test_re_reading_the_filing_updates_the_closed_spell(it_db):
    _seed(it_db)
    _close()
    _statement(APOLLO, "2003-03-12", 16.16, "13D/A")
    _close()
    spells = [(r["until"], r["why"]) for r in it_db.run_command(
        "MATCH (a:Entity {id: $o})-[r:OWNS]->(b:Entity {id: $s}) RETURN r.until AS until, r.until_reason AS why",
        {"o": APOLLO, "s": SIRIUS})]
    assert spells == [("2026-04-10", "not_in_issuer_table")]


def test_the_whole_graph_pass(it_db):
    _seed(it_db)
    from app.scraper.table_pass import close_absent_from_tables
    subs = {"cik": "908937", "filings": {"recent": {"form": ["DEF 14A"], "filingDate": ["2026-04-10"],
            "accessionNumber": ["0001104659-26-041777"], "primaryDocument": ["tm261591-1_def14a.htm"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=FILING), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch("app.scraper.proxy_statement.read_holder_rows", return_value=ROWS), \
         patch("app.scraper.table_pass.statement_persons", side_effect=_persons), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]) as index:
        res = close_absent_from_tables()
    index.assert_called_once()        # asked for every table since item 296, covered rows or not
    assert (res["companies"], res["tables"], res["read"], res["failed"], res["closed"]) == (1, 1, 1, 0, 2)
    # … and the pass runs the parent rule (findings item 211): National Indemnity's
    # 13G of 2024 is replaced by its parent Berkshire's 13G/A of 2025-09-30
    assert res["by_parent"] == 1
    owners = _owners(it_db)
    assert owners[NICO]["why"] == "reported_by_parent" and owners[BRK]["until"] is None
    assert res["lines"] == ["SIRIUS XM HOLDINGS INC.: 1 closed — reported by the holder's parent in a newer 13D/G",
                            "SIRIUS XM HOLDINGS INC.: 2 closed — not in its DEF 14A of 2026-04-10 (5 holders listed)"]


def test_an_amended_annual_report_without_a_table_does_not_replace_the_proxy(it_db):
    """Findings item 298: LENSAR's 10-K/A of 2026-12-18 corrects an audit report
    and carries no table. Taken as the newest table it left nothing to compare;
    the pass reads the proxy before it, as if the amendment were not there."""
    _seed(it_db)
    from app.scraper.table_pass import close_absent_from_tables
    amendment = {"form": "10-K/A", "date": "2026-12-18",
                 "url": "https://www.sec.gov/Archives/edgar/data/908937/000119312526503186/amendment2.htm"}
    pages = {amendment["url"]: "<html><p>EXPLANATORY NOTE</p></html>", FILING["url"]: "<html><p>proxy</p></html>"}
    with patch("app.scraper.sec_client._submissions", return_value={"cik": "908937"}), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=amendment), \
         patch("app.scraper.proxy_statement.table_filings", return_value=[amendment, FILING]), \
         patch("app.scraper.sec_client._get_text", side_effect=lambda url, *a, **k: pages.get(url, "<html></html>")) as read, \
         patch("app.scraper.proxy_statement.read_holder_rows",
               side_effect=lambda html: ROWS if "proxy" in html else []), \
         patch("app.scraper.table_pass.statement_persons", side_effect=_persons), \
         patch("app.scraper.table_pass._statement_filers", return_value=[]):
        res = close_absent_from_tables()
    assert [c.args[0] for c in read.call_args_list][:2] == [amendment["url"], FILING["url"]]
    assert (res["tables"], res["failed"], res["closed"]) == (1, 0, 2)
    assert res["lines"][-1] == "SIRIUS XM HOLDINGS INC.: 2 closed — not in its DEF 14A of 2026-04-10 (5 holders listed)"
    owners = _owners(it_db)
    assert (owners[APOLLO]["until"], owners[APOLLO]["why"]) == ("2026-04-10", "not_in_issuer_table")
    assert owners[BRK]["until"] is None


def test_a_table_of_the_companys_own_directors_is_no_evidence(it_db):
    # Berkshire's 2026 proxy lists Buffett (38.4 %) and its board — not the funds
    # that hold its Class B stock — so BlackRock's 13G/A is not contradicted
    _seed(it_db)
    it_db.run_command(f"MATCH (p:Person {{id: '{BUFFETT}'}}), (e:Entity {{id: '{SIRIUS}'}}) "
                      "CREATE (p)-[:HAS_ROLE {role: 'Chairman', source_id: 'sec-edgar'}]->(e)")
    n, read = _close([{"name": "Warren E. Buffett", "percents": [38.4]},
                      {"name": "Susan A. Buffett", "percents": [0.2]}])
    assert n == 0 and read.call_count == 0
    assert all(o["until"] is None for o in _owners(it_db).values())


def test_an_insiders_statement_is_never_judged(it_db):
    # Dick's 2026 proxy read as its four funds; Edward W. Stack (chairman,
    # 19.69 %) sits in the officers' table the reader missed
    _seed(it_db)
    it_db.run_command("CREATE (:Person {id: 'p-stack', full_name: 'Edward W. Stack'})")
    it_db.run_command(f"MATCH (p:Person {{id: 'p-stack'}}), (e:Entity {{id: '{SIRIUS}'}}) "
                      "CREATE (p)-[:HAS_ROLE {role: 'Chairman', source_id: 'sec-edgar'}]->(e)")
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id="p-stack", owned_id=SIRIUS, source_id=SID, ownership_type="minority",
                     file_date="2025-02-17", stake_percent=19.69, filing_type="13G/A", owner_label="Person",
                     since_date="2025-02-17", since_basis="first_reported", source_url=_url("p-stack"))
    PERSONS["p-stack"] = ["Edward W. Stack"]
    try:
        _close()
    finally:
        PERSONS.pop("p-stack")
    assert _owners(it_db)["p-stack"]["until"] is None
    assert _owners(it_db)[APOLLO]["until"] == "2026-04-10"


def test_a_holder_named_behind_entities_affiliated_with_stays_open(it_db):
    """Findings item 347: Mereo BioPharma's proxy names "Entities affiliated with
    683 Capital Management LLC" with 8.2 %. The "683" was cut as a street's, the
    row named nobody, and the 13G's 8.18 % ended on the proxy's day."""
    from app.scraper.proxy_statement import read_holder_rows
    _seed(it_db)
    capital, rtw = "sec:0001426754", "sec:0001493215"
    for eid, name, pct in ((capital, "683 Capital Management, LLC", 8.18), (rtw, "RTW Investments, LP", 9.9)):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
        _statement(eid, "2026-01-06", pct, "13G")
    row = "<tr><td>{}</td><td>{}</td><td>{}</td></tr>"
    html = "<table>" + "".join(row.format(*r) for r in (
        ("Name and Address of Beneficial Owner", "Number of Ordinary Shares Beneficially Owned", "Percentage of Ordinary Shares Beneficially Owned"),
        ("Berkshire Hathaway Inc.", "108,486,735", "13.6%"),
        ("Entities affiliated with 683 Capital Management LLC (4)", "65,083,815", "8.2%"),
        ("Entities associated with RTW Investments, LP (1) 40 10th Avenue, Floor 7", "8,879,740", "9.99%"))) + "</table>"
    with patch.dict(PERSONS, {capital: ["683 Capital Management, LLC", "Ari Zweiman"], rtw: ["RTW Investments, LP"]}):
        _close(read_holder_rows(html))
    owners = _owners(it_db)
    assert owners[capital]["until"] is None and owners[rtw]["until"] is None
    assert owners[CNA]["why"] == "not_in_issuer_table"         # … and whom the table does not name still ends


# ── a table that lists the holders of the voting class alone (findings item 384) ──

NEWS = "sec:0001564708"
DODGE, VCM, CLASS_B = "sec:0000200217", "sec:0002100119", "sec:0000000384"


def _news_corp(it_db, rows=None):
    """News Corp's 2026 table: who holds more than 5 % of the voting Class B, a column for the
    non-voting Class A beside it. Three statements whose holders it does not name."""
    from pathlib import Path
    from app.scraper.proxy_statement import read_holder_rows
    from app.scraper.sec_writer import _upsert_owns_sec
    from app.scraper.table_pass import close_absent_from_table
    it_db.run_command(f"CREATE (:Entity {{id: '{NEWS}', name: 'NEWS CORP', type: 'company', sec_cik: '0001564708'}})")
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name, cls, pct in ((DODGE, "DODGE & COX", "Class A Common Stock", 5.4),
                                (VCM, "VANGUARD CAPITAL MANAGEMENT LLC", "Common Stock", 8.35),        # its statement names no class
                                (CLASS_B, "Perpetua Partners LLC", "Class B Common Stock, par value $0.01 per share", 6.1)):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
        _upsert_owns_sec(owner_id=eid, owned_id=NEWS, source_id=SID, ownership_type="minority", file_date="2026-04-30",
                         stake_percent=pct, share_class=cls, filing_type="13G", since_date="2026-04-30",
                         since_basis="first_reported", source_url=_url(eid))
    html = (Path(__file__).parents[1] / "scraper" / "fixtures" / "proxy_table" / "news_corp_def14a_2026.html").read_text()
    filing = {"form": "DEF 14A", "date": "2026-09-23", "url": "https://www.sec.gov/Archives/edgar/data/1564708/x/news.htm"}
    rows = rows(read_holder_rows(html)) if rows else read_holder_rows(html)
    with patch("app.scraper.table_pass.statement_persons", side_effect=lambda url: ["somebody else"]):
        n = close_absent_from_table(NEWS, filing, rows)
    return n, {r["a"]: r["until"] for r in it_db.run_command(
        "MATCH (a)-[r:OWNS]->(b:Entity {id: $b}) RETURN a.id AS a, r.until AS until", {"b": NEWS})}


def test_a_holder_of_the_non_voting_class_is_not_ended_by_the_table(it_db):
    n, until = _news_corp(it_db)
    assert until == {DODGE: None, VCM: None, CLASS_B: "2026-09-23"} and n == 1


def test_a_table_that_calls_no_class_non_voting_ends_them_all(it_db):
    n, until = _news_corp(it_db, rows=lambda rows: [{k: v for k, v in r.items() if k != "no_vote"} for r in rows])
    assert set(until.values()) == {"2026-09-23"} and n == 3
