"""A row of the issuer's own ownership table over a Schedule 13D/G that speaks for
today no more (findings item 481), against a real ArcadeDB. Exor's 26.9 % of CNH was
of 2016 and dimmed, and the 29.6 % in CNH's proxy of 2026 was not written, for a
statement of Exor's was there."""
from unittest.mock import patch

import pytest

from app.scraper import sec_lookup, sec_writer, table_pass
from app.stake_history import history_for_pair

pytestmark = pytest.mark.integration

SID = "sec-edgar"
ISSUER = "sec:0000000500"
HOLDER, FOUNDER, VEHICLE, GROUP = "sec:0000000301", "sec:0000000302", "sec:0000000303", "group-1"
TABLE = {"form": "DEF 14A", "date": "2026-04-24", "url": "https://www.sec.gov/Archives/edgar/data/500/000000050026000004/x-def14a.htm"}
TODAY = "2027-01-01"


def _url(n, day, of=500):
    return f"https://www.sec.gov/Archives/edgar/data/{of}/0000000301{day[2:4]}00000{n}/0000000301-{day[2:4]}-00000{n}-index.htm"


OLD = {"filing_type": "13D/A", "file_date": "2016-11-22", "event_date": "2016-11-18", "stake_percent": 26.9, "shares": 366_927_900,
       "shares_outstanding": 1_364_043_000, "source_url": _url(1, "2016"), "share_class": "Common Shares",
       "since_date": "2013-09-29", "since_basis": "stated"}
LAST = {"filing_type": "13G/A", "file_date": "2024-02-09", "event_date": "2023-12-31", "stake_percent": 4.9, "shares": 980_000,
        "source_url": _url(2, "2024"), "share_class": "Class A Common Stock", "final_report": "2023-12-31"}


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    """Each test on one day: what speaks for today still goes by it."""
    monkeypatch.setattr(sec_writer, "today", lambda: TODAY)


@pytest.fixture
def graph(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name, key in ((ISSUER, "Acme Corp", "acme"), (HOLDER, "Example Holdings N.V.", "example holdings"),
                           (VEHICLE, "Roe Family Company LLC", "roe family company")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, name_normalized: $k, type: 'company', sec_cik: $c})",
                          {"id": eid, "n": name, "k": key, "c": eid[4:]})
    it_db.run_command(f"CREATE (:Person {{id: '{FOUNDER}', full_name: 'Jane Roe', sec_cik: '{FOUNDER[4:]}'}})")
    return it_db


def _states(owner, statement, label="Entity", **change):
    return sec_writer._upsert_owns_sec(owner, ISSUER, SID, owner_label=label, ownership_type="minority", **{**statement, **change})


def _row(name, pct, cls=None, names=None, **kw):
    return {"name": name, "names": names or [name], "stake_pct": pct, "share_class": cls, "voting_power_pct": None, "group": False, **kw}


def _write(*rows, filing=TABLE, as_of="2026-02-20", signers=(), **kw):
    """``signers``: whom the covers of the statements in the graph name."""
    with patch.object(sec_lookup, "_browse_index", return_value=[]), \
         patch.object(table_pass, "statement_persons", return_value=list(signers)):
        return table_pass.write_table_holders(ISSUER, filing, {"as_of": as_of, "rows": list(rows)}, SID,
                                              {"filings": {"recent": {"form": ["10-K"]}}}, **kw)


def _held(it_db, owner):
    """The pair's holdings, each as (percentage, class, form, count, held since, ended, why dimmed)."""
    return [(r.get("stake_percent"), r.get("share_class"), r.get("filing_type"), r.get("shares"), str(r.get("since") or "")[:10],
             r.get("until"), r.get("stale_reason"))
            for r in it_db.run_sql("SELECT FROM OWNS WHERE @out.id = :o ORDER BY since", {"o": owner})]


def _series(owner):
    return sorted((str(r["as_of"])[:10], r["stake_percent"], r.get("share_class")) for r in history_for_pair(owner, ISSUER))


ROW = (29.6, None, "DEF 14A", None, "2013-09-29", None, None)


def test_the_companys_table_has_the_newer_word(graph):
    _states(HOLDER, OLD)
    assert _held(graph, HOLDER) == [(26.9, "Common Shares", "13D/A", 366_927_900, "2013-09-29", None, "not_restated")]
    holders = {}
    out = _write(_row("Example Holdings N.V.", 29.6), holders=holders)
    assert (out["written"], out["overtaken"], out["covered"]) == (1, 1, 0) and holders == {"Example Holdings N.V.": HOLDER}
    # held since the day the statement gave, and without the count of ten years ago
    assert _held(graph, HOLDER) == [ROW]
    edge = graph.run_sql("SELECT FROM OWNS")[0]
    assert edge.get("shares_outstanding") is None and edge["source_url"] == TABLE["url"]
    # on a day between the two it stands at what was reported
    assert _series(HOLDER) == [("2016-11-18", 26.9, "Common Shares"), ("2026-02-20", 29.6, None)]
    assert {c["filing_type"] for c in graph.run_sql("SELECT filing_type FROM Claim")} == {"13D/A", "DEF 14A"}


def test_once(graph):
    """The same table read again, and the next year's, find the holder where the row stands."""
    graph.run_command(f"MATCH (e:Entity {{id: '{HOLDER}'}}) SET e.name = 'Newly Named N.V.', e.name_normalized = 'newly named', "
                      "e.former_names = ['Example Holdings N.V.|2020-05-01']")
    _states(HOLDER, OLD)
    _write(_row("Example Holdings N.V.", 29.6))
    out = _write(_row("Example Holdings N.V.", 29.6))
    assert (out["written"], out["overtaken"], out["unresolved"]) == (1, 0, 0) and _held(graph, HOLDER) == [ROW]
    later = {"form": "DEF 14A", "date": "2026-12-20", "url": TABLE["url"].replace("26000004", "26000099")}
    assert _write(_row("Example Holdings N.V.", 31.0), filing=later, as_of="2026-12-01")["overtaken"] == 0
    assert [h[0] for h in _held(graph, HOLDER)] == [31.0]
    assert [s[:2] for s in _series(HOLDER)] == [("2016-11-18", 26.9), ("2026-02-20", 29.6), ("2026-12-01", 31.0)]


def _pass(table, browse):
    """The whole-graph pass over the one issuer there is. ``browse``: what EDGAR's index of names answers."""
    subs = {"cik": "500", "filings": {"recent": {"form": ["10-K"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table_filing", return_value=TABLE), \
         patch("app.scraper.sec_client._get_text", return_value="<html></html>"), \
         patch.object(sec_lookup, "_browse_index", side_effect=browse), \
         patch.object(table_pass, "_statement_filers", return_value=[]), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value=table), \
         patch.object(table_pass, "statement_persons", return_value=[]):
        return table_pass.close_absent_from_tables()


@pytest.mark.parametrize("readable", [True, False])
def test_the_pass_says_how_many(graph, readable):
    """… and a table read twice, because EDGAR's index of names did not answer, counts them once, the
    second time ``readable`` or not."""
    import httpx

    from app.scraper import sec_client
    _states(HOLDER, OLD)
    table = {"as_of": "2026-02-20", "rows": [_row("Example Holdings N.V.", 29.6), _row("Nobody Knows LLC", 8.0)]}
    asked = []

    def browse(name, form_type):
        asked.append(name)
        if len(asked) == 1:
            sec_client._request_lost("https://www.sec.gov/cgi-bin/browse-edgar", {"company": name}, httpx.ReadTimeout("stalled"), True)
            return None
        if len(asked) == 3 and not readable:         # each reading asks for a name twice, as it is and without its "LLC"
            raise ValueError("no answer either")
        return []
    res = _pass(table, browse)
    assert len(asked) > 1 and (res["written"], res["overtaken"], res["lost"], res["failed"]) == (1, 1, int(not readable), 0)
    assert "Acme Corp: 1 of them stood by a 13D/G that speaks for today no more, or is on another class" in res["lines"]
    again = _pass(table, browse)
    assert (again["written"], again["overtaken"]) == (1, 0) and not any("speaks for today" in line for line in again["lines"])


def test_a_row_the_second_reading_alone_can_write_is_counted(graph):
    """EDGAR's index knows the holder by the name in the table, the graph by another, and the index was lost the first time."""
    import httpx

    from app.scraper import sec_client
    _states(HOLDER, OLD)
    asked = []

    def browse(name, form_type):
        asked.append(name)
        if len(asked) <= 2:                          # … as it is, and without its "LLC"
            sec_client._request_lost("https://www.sec.gov/cgi-bin/browse-edgar", {"company": name}, httpx.ReadTimeout("stalled"), True)
            return None
        return [(HOLDER[4:], "NEWLY NAMED LLC")]
    res = _pass({"as_of": "2026-02-20", "rows": [_row("Newly Named LLC", 29.6)]}, browse)
    assert (res["written"], res["overtaken"], res["lost"]) == (1, 1, 0) and _held(graph, HOLDER) == [ROW]


@pytest.mark.parametrize("change", [
    {"file_date": "2026-01-20", "event_date": "2025-12-31"},                       # it speaks for today still
    {**LAST, "share_class": "Common Shares"},                                      # the last word on these shares, however old
    {"until": "2026-06-30"},                                                       # it ended after the table
])
def test_who_answers_for_the_row(graph, change):
    _states(HOLDER, OLD, **change)
    before = _held(graph, HOLDER)
    out = _write(_row("Example Holdings N.V.", 29.6), filing={**TABLE, "date": "2025-07-20"}, as_of="2025-07-01")
    assert (out["written"], out["overtaken"], out["covered"]) == (0, 0, 1) and _held(graph, HOLDER) == before and not _series(HOLDER)


@pytest.mark.parametrize("filed, written", [(OLD["file_date"], 1), ("2025-12-01", 0)])
def test_who_signed_a_report_with_its_filer(graph, filed, written):
    """Its cover names them both, and so it answers for both while it speaks for today."""
    _states(HOLDER, OLD, file_date=filed)
    out = _write(_row("Roe Family Company LLC", 12.5), signers=["Example Holdings N.V.", "Roe Family Company LLC"])
    assert (out["written"], out["covered"]) == (written, 1 - written) and len(_held(graph, VEHICLE)) == written


def test_a_table_too_old_for_today_has_no_newer_word(graph):
    _states(HOLDER, OLD)
    out = _write(_row("Example Holdings N.V.", 29.6), filing={**TABLE, "date": "2025-06-01"}, as_of="2025-05-01")
    assert (out["written"], out["covered"]) == (0, 1)


def test_what_the_holders_own_list_has_ended_stays_ended(graph):
    _states(HOLDER, OLD)
    sec_writer.end_holding(graph.run_sql("SELECT @rid AS rid FROM OWNS")[0]["rid"], "2024-06-30", sec_writer.NOT_IN_OWN_LIST, "https://x.test/list")
    assert _write(_row("Example Holdings N.V.", 29.6))["covered"] == 1
    assert [(h[0], str(h[5])[:10]) for h in _held(graph, HOLDER)] == [(26.9, "2024-06-30")]


@pytest.mark.parametrize("reported, rows, written", [
    # the last report is on Class A, the table gives them Class B
    ("Class A Common Stock", [("Jane Roe", 84.7, "Class B")], True),
    ("Class A Common Stock", [("Jane Roe", 11.3, "Class A")], False),
    # "Common Stock" is the class without a letter where the table has one …
    ("Common Stock", [("Jane Roe", 100.0, "Class B"), ("Doe Partners LP", 6.0, "Common Stock")], True),
    # … and Class A where it has none
    ("Common Stock", [("Jane Roe", 11.3, "Class A"), ("Doe Partners LP", 6.0, "Class B")], False),
    # a row that names no class proves no other one
    ("Common Stock", [("Jane Roe", 11.3, None), ("Doe Partners LP", 6.0, "Common Stock")], False),
])
def test_a_last_report_is_no_word_on_another_class(graph, reported, rows, written):
    _states(FOUNDER, LAST, label="Person", share_class=reported)
    out = _write(*(_row(*r) for r in rows))
    assert out["overtaken"] == written
    [(pct, title, form, count, *_, why)] = _held(graph, FOUNDER)
    if written:
        assert (pct, title, form, count, why) == (rows[0][1], "Class B", "DEF 14A", None, None)
        assert _series(FOUNDER) == [("2023-12-31", 4.9, reported), ("2026-02-20", rows[0][1], "Class B")]
    else:
        assert (pct, form, why) == (4.9, "13G/A", "final_report") and not _series(FOUNDER)


def test_one_filed_since_the_day_the_table_speaks_of_is_the_newer_word(graph):
    """It may count the Class C as the Class A they turn into, and nothing of after it says the founder has them still."""
    _states(FOUNDER, LAST, label="Person", file_date="2026-03-10", event_date="2026-02-28", final_report="2026-02-28")
    out = _write(_row("Jane Roe", 15.9, "Class C"))
    assert (out["written"], out["overtaken"], out["covered"]) == (0, 0, 1)


def test_nor_is_one_the_holders_own_list_bears_out(graph):
    """A last report that is dimmed no more, for the founder's list still names the Class A (`own_lists`)."""
    _states(FOUNDER, LAST, label="Person")
    graph.run_command("MATCH ()-[r:OWNS]->() SET r.stale = false, r.stale_reason = null, r.own_list_day = '2026-09-30', "
                      "r.own_list_shares = 950000, r.own_list_why = 'final_report'")
    assert _write(_row("Jane Roe", 84.7, "Class B"))["overtaken"] == 1
    [edge] = graph.run_sql("SELECT FROM OWNS")
    assert (edge["stake_percent"], edge["share_class"], edge.get("own_list_day")) == (84.7, "Class B", None)


def test_a_row_that_has_ended_holds_nothing(graph):
    """Its holder's newest statement is looked for again when a later table names them."""
    _states(HOLDER, OLD)
    _write(_row("Example Holdings N.V.", 29.6))
    assert [(e["owner"], str(e["source_date"])[:10]) for e in table_pass._rows_held(ISSUER)] == [(HOLDER, "2016-11-22")]
    sec_writer.end_holding(graph.run_sql("SELECT @rid AS r FROM OWNS")[0]["r"], "2026-10-01", sec_writer.NOT_IN_TABLE)
    assert table_pass._rows_held(ISSUER) == []


def _figures(day=None):
    from app.routers.search import get_full_profile
    rel = get_full_profile(ISSUER, as_of=day)["owners"][0]["relationship"]
    return rel["stake_percent"], rel["share_class"]


@pytest.mark.parametrize("in_one_run", [False, True])
def test_a_table_that_had_given_the_votes_alone(graph, in_one_run):
    """Beside a report that stands the table's claim has the holder's voting power
    alone. What is written when the report does no more is no change of that claim:
    the step is written once, by who takes the row, in a company's scrape too."""
    from contextlib import nullcontext

    from app.stake_history import one_statement_per_run
    _states(FOUNDER, {**LAST, "event_date": "2022-12-31", "file_date": "2023-02-10", "source_url": _url(1, "2023"),
                      "stake_percent": 6.1, "final_report": None}, label="Person")
    _states(FOUNDER, LAST, label="Person")
    row = _row("Jane Roe", 84.7, "Class B", voting_power_pct=41.2)
    assert table_pass.write_table_voting_power(ISSUER, TABLE, {"rows": [row]}, {"Jane Roe": FOUNDER}, SID) == 1
    with one_statement_per_run() if in_one_run else nullcontext():
        assert _write(row)["overtaken"] == 1
    a, b = "Class A Common Stock", "Class B"
    assert _series(FOUNDER) == [("2022-12-31", 6.1, a), ("2023-12-31", 4.9, a), ("2026-02-20", 84.7, b)]
    assert [(r["previous_percent"], r["of_class"]) for r in history_for_pair(FOUNDER, ISSUER)] == [
        (None, "Class B"), (6.1, "Class A"), (None, "Class A")]
    assert [_figures(d) for d in ("2023-06-30", "2025-06-30", "2026-06-30", None)] == [(6.1, a), (4.9, a), (84.7, b), (84.7, b)]


def test_the_holder_reports_again(graph):
    """A new 13G on the Class B answers for the row, and the table's claim has the votes
    alone once more: that takes no stake from anybody."""
    _states(FOUNDER, LAST, label="Person")
    row = _row("Jane Roe", 84.7, "Class B", voting_power_pct=41.2)
    _write(row)
    _states(FOUNDER, {**LAST, "filing_type": "13G", "file_date": "2026-11-10", "event_date": "2026-09-30", "stake_percent": 80.1,
                      "share_class": "Class B", "source_url": _url(7, "2026"), "final_report": None}, label="Person")
    assert table_pass.write_table_voting_power(ISSUER, TABLE, {"rows": [row]}, {"Jane Roe": FOUNDER}, SID) == 1
    assert [s[:2] for s in _series(FOUNDER)] == [("2023-12-31", 4.9), ("2026-02-20", 84.7), ("2026-09-30", 80.1)]
    assert [_figures(d)[0] for d in ("2025-06-30", "2026-06-30", "2026-12-01", None)] == [4.9, 84.7, 80.1, 80.1]


# ── a joint report the table has overtaken ───────────────────────────────────

def _joint(graph, kind="joint_filing"):
    graph.run_command("CREATE (:VotingGroup {id: $g, name: 'Joint filing', kind: $k})", {"g": GROUP, "k": kind})
    for who, label in ((FOUNDER, "Person"), (VEHICLE, "Entity")):
        sec_writer._upsert_group_membership(who, GROUP, label, SID, "2016-11-22")
    _states(GROUP, OLD, label="VotingGroup", stake_percent=None, bloc_percent=39.9, filing_type="13D/A")


@pytest.mark.parametrize("rows, holds", [
    ([("Roe Family Company LLC", 37.1), ("Jane Roe", 39.4)], {FOUNDER: 39.4}),                          # the larger has the other's
    ([("Roe Family Company LLC", 39.4), ("Jane Roe", 37.1)], {VEHICLE: 39.4}),
    ([("Roe Family Company LLC", 37.1, "Class B"), ("Jane Roe", 39.4, "Class A")], {FOUNDER: 39.4, VEHICLE: 37.1}),
])
def test_of_those_who_signed_together_the_largest_is_written(graph, rows, holds):
    _joint(graph)
    out = _write(*(_row(*r) for r in rows))
    assert (out["written"], out["overtaken"], out["shared"]) == (len(holds), len(holds), 2 - len(holds))
    assert {o: _held(graph, o)[0][0] for o in (FOUNDER, VEHICLE) if _held(graph, o)} == holds
    assert _held(graph, GROUP)[0][-1] == "not_restated"                 # the joint report stays the earlier one it is
    assert _write(*(_row(*r) for r in rows))["overtaken"] == 0


def test_an_agreement_between_shareholders_is_no_one_block(graph):
    _joint(graph, kind="voting_pact")
    assert _write(_row("Roe Family Company LLC", 7.1), _row("Jane Roe", 9.4))["written"] == 2


def test_a_joint_report_in_force_answers_for_all_who_signed(graph):
    _joint(graph)
    graph.run_command(f"MATCH (:VotingGroup {{id: '{GROUP}'}})-[r:OWNS]->() SET r.source_date = '2025-12-01', r.stale = false")
    assert _write(_row("Roe Family Company LLC", 37.1), _row("Jane Roe", 39.4))["covered"] == 2


# ── who reads the old statement again ────────────────────────────────────────

def _again(owner, statement, holders_side, label="Entity"):
    """The issuer's scrape or the holder's own writes a statement it has read."""
    return _states(owner, statement, label=label, filed_figure_only=holders_side)


@pytest.mark.parametrize("holders_side", [False, True])
def test_the_old_statement_read_again_does_not_come_back(graph, holders_side):
    _states(HOLDER, OLD)
    _write(_row("Example Holdings N.V.", 29.6))
    assert not _again(HOLDER, OLD, holders_side)
    assert _held(graph, HOLDER) == [ROW] and len(_series(HOLDER)) == 2


@pytest.mark.parametrize("holders_side", [False, True])
def test_nor_does_the_last_report_on_the_other_class(graph, holders_side):
    _states(FOUNDER, LAST, label="Person", share_class="Common Stock")
    _write(_row("Jane Roe", 100.0, "Class B"), _row("Doe Partners LP", 6.0, "Common Stock"))
    assert not _again(FOUNDER, {**LAST, "share_class": "Common Stock"}, holders_side, "Person")
    assert [h[:3] for h in _held(graph, FOUNDER)] == [(100.0, "Class B", "DEF 14A")]


@pytest.mark.parametrize("holders_side", [False, True])
@pytest.mark.parametrize("why", [sec_writer.NOT_IN_TABLE, sec_writer.CLASS_ENDED, sec_writer.NOT_IN_OWN_LIST, sec_writer.REPORTED_BY_PARENT])
def test_nor_onto_a_row_that_has_ended(graph, why, holders_side):
    """It had put the 26.9 % of 2016 on a holding that ended at 29.6, and opened it."""
    _states(HOLDER, OLD)
    _write(_row("Example Holdings N.V.", 29.6))
    sec_writer.end_holding(graph.run_sql("SELECT @rid AS r FROM OWNS")[0]["r"], "2026-10-01", why, TABLE["url"])
    assert not _again(HOLDER, OLD, holders_side)
    assert _held(graph, HOLDER) == [(*ROW[:5], "2026-10-01", None)]


def test_the_holders_exit_ends_the_row(graph):
    """Its 0 % is written as the last report that stated shares, with the day it had none."""
    _states(HOLDER, OLD)
    _write(_row("Example Holdings N.V.", 29.6))
    _again(HOLDER, {**OLD, "until": "2026-11-05"}, True)
    assert [(h[2], h[5]) for h in _held(graph, HOLDER)] == [("13D/A", "2026-11-05")]


@pytest.mark.parametrize("newer, pct", [
    ({"file_date": "2026-11-10", "event_date": "2026-11-05", "stake_percent": 30.2, "source_url": _url(5, "2026")}, 30.2),      # filed since
    # a last report nobody had read: the table pass holds it against the table
    ({**LAST, "share_class": "Common Shares", "source_url": _url(6, "2024")}, 4.9),
])
def test_a_statement_with_something_to_say_replaces_the_row(graph, newer, pct):
    _states(HOLDER, OLD)
    _write(_row("Example Holdings N.V.", 29.6))
    _again(HOLDER, {**OLD, **newer}, True)
    assert _held(graph, HOLDER)[0][0] == pct


@pytest.mark.parametrize("statement, number, row", [
    (OLD, HOLDER[4:], _row("Example Holdings N.V.", 29.6)),
    (OLD, "0000000999", _row("Example Holdings N.V.", 29.6)),              # … under the number of another who signed it
    # one of the year before the table is read whomever the table names
    ({**LAST, "file_date": "2026-02-10", "event_date": "2025-12-31", "final_report": "2025-12-31"}, HOLDER[4:],
     _row("Example Holdings N.V.", 84.7, "Class B")),
])
def test_the_statement_behind_a_row_is_not_looked_for_again(graph, statement, number, row):
    """The index names it at every pass: it is in the graph, behind the row."""
    _states(HOLDER, statement)
    assert _write(row)["overtaken"] == 1
    entry = {"cik": number, "name": "Example Holdings N.V.", "file_date": statement["file_date"], "form_type": "SC " + statement["filing_type"],
             "accession": "0000000301-16-000001", "index_url": statement["source_url"]}
    with patch.object(table_pass, "_statement_filers", return_value=[entry]), \
            patch("app.scraper.sec_13dg.fetch_ownership_filings", return_value=[]) as read:
        out = table_pass.write_older_statements(ISSUER, "Acme Corp", "0000000500", TABLE, {"as_of": "2026-02-20", "rows": [row]}, SID)
    read.assert_not_called()
    assert out["written"] == 0 and not out["lost"]


def test_the_profile_of_a_day_between_the_two(graph):
    from app.routers.search import get_full_profile
    _states(FOUNDER, LAST, label="Person")
    _write(_row("Jane Roe", 84.7, "Class B"))

    def line(as_of):
        rel = get_full_profile(ISSUER, as_of=as_of)["owners"][0]["relationship"]
        return rel["stake_percent"], rel["share_class"]
    assert line("2025-06-30") == (4.9, "Class A Common Stock") and line("2026-06-30") == (84.7, "Class B") == line(None)
