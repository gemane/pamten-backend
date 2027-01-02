"""A company, or one of its holders, read again on demand (findings item 478),
on the edges of a real ArcadeDB. The finishing steps conclude a good deal about
a statement: its class has ended, the issuer's table no longer names the holder,
what the count is of the whole company. On a live server nobody runs them after
a visitor asks for a company, and every write put the holding back to what the
statement says by itself. Only the outside world is mocked."""
import json
from unittest.mock import patch

import httpx
import pytest

from app.claims import KIND_OWNS, claims_for
from app.config import settings
from app.db import edge_filters
from app.scraper import runner_sec, sec_client
from app.scraper.edge_schema import COMPANY_SHARE, COUNTED_IN, MERGER_ESTIMATE, PASSED_TO_ESTATE
from app.scraper.sec_shares import SharesOutstanding
from app.scraper.sec_writer import (CLASS_ENDED, HOLDER_IS_SUBSIDIARY, NOT_IN_TABLE, REPORTED_BY_CO_FILER, REPORTED_BY_PARENT,
                                    _upsert_owns_sec, ends_by_rule, settle_ends)

pytestmark = pytest.mark.integration

SID, CIK = "sec-edgar", "0000000010"
ISSUER, HOLDER, OTHER_HOLDER = f"sec:{CIK}", "sec:0000000020", "sec:0000000030"
URL = "https://www.sec.gov/Archives/edgar/data/{}/{}/x-index.htm"
#: the holding's statement, under the issuer's number and under the holder's; a later one
OURS, THEIRS = URL.format(10, "000000002025000007"), URL.format(20, "000000002025000007")
LATER = URL.format(20, "000000002026000009")
FORM25 = "https://www.sec.gov/Archives/edgar/data/10/000087666126000282/form25-index.htm"


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """The year of the tests, whenever they run."""
    monkeypatch.setattr(edge_filters, "today", lambda: "2026-12-31")
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: "2026-12-31")


@pytest.fixture
def pair(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name in ((ISSUER, "Example Issuer Inc"), (HOLDER, "Example Capital LLC"), (OTHER_HOLDER, "Sample Advisers LP")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, name_normalized: $k, type: 'company', sec_cik: $c})",
                          {"id": eid, "n": name, "k": name.lower(), "c": eid[4:]})
    return it_db


def _write(holders_side=True, owner=HOLDER, **over):
    kw = dict(owner_id=owner, owned_id=ISSUER, source_id=SID, ownership_type="minority", file_date="2025-02-10",
              event_date="2024-12-31", stake_percent=6.1, shares=6_100_000, shares_outstanding=100_000_000,
              share_class="Class A Common Stock", filing_type="13G/A", since_date="2024-02-09", since_basis="amendment",
              source_url=THEIRS if holders_side else OURS, filed_figure_only=holders_side)
    return _upsert_owns_sec(**{**kw, **over})


def _all(it_db, owner=HOLDER):
    return it_db.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $i}) RETURN r ORDER BY r.until",
                             {"o": owner, "i": ISSUER})


def _edge(it_db, owner=HOLDER) -> dict:
    [edge] = _all(it_db, owner)
    return edge


def _set(it_db, **fields):
    it_db.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $i}) SET "
                      + ", ".join(f"r.{f} = ${f}" for f in fields), {"o": HOLDER, "i": ISSUER, **fields})


def _end(it_db, why, day="2026-04-30", url=FORM25):
    _set(it_db, until=day, until_reason=why, until_source_url=url)


def _ended(edge) -> tuple:
    return tuple(edge.get(f) for f in ("until", "until_reason", "until_source_url"))


#: what a finishing step has put on the holding
MARKS = {"company_percent": 2.4, "company_shares": 254_000_000.0, "company_as_of": "2026-10-30",
         "merger_percent": 7.7, "merger_target_percent": 5.2, "merger_target_name": "Example Target Corp",
         "merger_day": "2026-05-28", "merger_source_url": FORM25, "voting_power_pct": 1.3, "count_contradicts_percent": None,
         **dict.fromkeys(COUNTED_IN), "counted_in": OTHER_HOLDER, "counted_in_read_from": "statement"}


def _changed(before: dict, after: dict) -> dict:
    """What a reading changed, but for the time of it and the folder of the link."""
    return {k: (before.get(k), after.get(k)) for k in {*before, *after}
            if before.get(k) != after.get(k) and k not in ("last_scraped_at", "source_url") and not k.startswith("@")}


# ── the holder's own scrape ──────────────────────────────────────────────────

def test_the_holders_own_reading_of_the_same_statement_changes_nothing(pair):
    assert _write(holders_side=False) is True                    # new
    _set(pair, **MARKS)
    before = _edge(pair)
    assert _write() is False                                     # nothing the graph did not have
    after = _edge(pair)
    assert _changed(before, after) == {}
    assert after["last_scraped_at"] > before["last_scraped_at"] and after["source_url"] == THEIRS


@pytest.mark.parametrize("why", [CLASS_ENDED, NOT_IN_TABLE, REPORTED_BY_PARENT, REPORTED_BY_CO_FILER, HOLDER_IS_SUBSIDIARY,
                                 PASSED_TO_ESTATE])
def test_nor_what_a_rule_has_ended(pair, why):
    _write(holders_side=False)
    _end(pair, why)
    before = _edge(pair)
    _write()
    assert _changed(before, _edge(pair)) == {}


def test_a_ceiling_is_still_one_when_it_is_read_again(pair):
    # "Less than 5 %": nothing was divided anew, so there is no newer figure to keep in its place
    for holders_side in (False, True, True):
        _write(holders_side, stake_percent=5.0, stake_is_upper_bound=True)
        assert (_edge(pair)["stake_percent"], _edge(pair)["stake_is_upper_bound"]) == (5.0, True)


def test_of_two_spells_a_rule_has_ended_each_keeps_its_own_statement(pair):
    """The shares of the old company ceased in 2019, those of the company of the same number in 2026."""
    _write(source_url=URL.format(20, "000000002018000001"), file_date="2018-02-10", event_date="2017-12-31",
           since_date="2018-02-10", since_basis=None, stake_percent=8.0, shares=8_000_000)
    _end(pair, CLASS_ENDED, day="2019-06-30")
    _write()
    pair.run_command("MATCH ()-[r:OWNS]->() WHERE r.until IS NULL SET r.until = '2026-04-30', r.until_reason = $why, "
                     "r.until_source_url = $url", {"why": CLASS_ENDED, "url": FORM25})
    before = _all(pair)
    assert [(e["stake_percent"], e["until"]) for e in before] == [(8.0, "2019-06-30"), (6.1, "2026-04-30")]
    _write()
    assert [_changed(was, now) for was, now in zip(before, _all(pair), strict=True)] == [{}, {}]


def test_a_newer_statement_starts_from_what_it_says(pair):
    _write(holders_side=False)
    _set(pair, **MARKS)
    assert _write(source_url=LATER, file_date="2026-02-11", stake_percent=5.4, shares=5_400_000) is True
    edge = _edge(pair)
    assert (edge["stake_percent"], edge["source_date"]) == (5.4, "2026-02-11")
    assert {f: edge.get(f) for f in (*COMPANY_SHARE, *MERGER_ESTIMATE, *COUNTED_IN)} == \
        dict.fromkeys((*COMPANY_SHARE, *MERGER_ESTIMATE, *COUNTED_IN))
    assert edge["voting_power_pct"] == 1.3                       # the issuer's table's word, which still stands


def test_the_issuers_table_still_counts_the_holder_in_another_row(pair):
    _write(holders_side=False)
    _set(pair, **{**MARKS, "counted_in_read_from": "table"})
    _write(source_url=LATER, file_date="2026-02-11", stake_percent=5.4, shares=5_400_000)
    assert _edge(pair)["counted_in"] == OTHER_HOLDER


@pytest.mark.parametrize("why, filed, open_again", [
    (CLASS_ENDED, "2026-02-11", False), (CLASS_ENDED, "2026-06-10", True),
    (HOLDER_IS_SUBSIDIARY, "2026-02-11", False), (HOLDER_IS_SUBSIDIARY, "2026-06-10", True),
    (NOT_IN_TABLE, "2026-02-11", True), (REPORTED_BY_PARENT, "2026-02-11", True), (REPORTED_BY_CO_FILER, "2026-02-11", True),
])
def test_a_newer_statement_opens_what_its_day_allows(pair, why, filed, open_again):
    _write(holders_side=False)
    _end(pair, why)
    _write(source_url=LATER, file_date=filed, event_date=None)
    edges = _all(pair)
    if open_again:
        assert _ended(edges[0] if edges[0].get("until") is None else edges[-1]) == (None, None, None)
    else:
        assert [_ended(e) for e in edges] == [("2026-04-30", why, FORM25)]
        assert edges[0]["source_date"] == filed                  # the statement is the newer one all the same


# ── the holder says itself when it left ──────────────────────────────────────

def test_the_holders_exit_is_the_end_of_the_spell_a_rule_had_closed(pair):
    _write(holders_side=False)
    _set(pair, voting_power_pct=1.3)
    _end(pair, NOT_IN_TABLE)
    for _ in range(2):                                           # … and read a second time it is the same one
        _write(source_url=LATER, file_date="2026-05-14", event_date="2026-03-31", stake_percent=0.0, shares=0,
               until="2026-03-31")
        edge = _edge(pair)                                       # one spell, not a second one beside it
        assert _ended(edge) == ("2026-03-31", None, None)
        assert edge.get("voting_power_pct") is None              # the table stated the votes of what it held before


def _list(period="2026-09-30", shares=7_700_000):
    """The holder's quarterly list (Form 13F), as `run_sec_13f` writes its position."""
    return _upsert_owns_sec(owner_id=HOLDER, owned_id=ISSUER, source_id=SID, ownership_type="minority", file_date=period,
                            stake_percent=shares / 1e6, shares=shares, shares_outstanding=100_000_000, share_class="CL A",
                            filing_type="13F", filing_dates_the_stake=False, since_date=period, since_basis="first_reported",
                            source_url=URL.format(20, "000000002026000077"))


def _word(edge) -> tuple:
    return edge["filing_type"], edge["source_date"], edge["stake_percent"], edge["shares"], edge.get("until")


@pytest.mark.parametrize("holders_side", [True, False])
def test_a_report_of_before_the_holders_list_does_not_come_back_over_it(pair, holders_side):
    """State Street's holding of Berkshire, after a visitor had asked for the company."""
    _write(holders_side)
    _list()
    there = ("13F", "2026-09-30", 7.7, 7_700_000, None)
    assert _word(_edge(pair)) == there
    assert _write(holders_side) is False
    assert _write(holders_side, until="2025-06-30", event_date="2025-06-30", file_date="2025-08-14", stake_percent=0.0, shares=0,
                  source_url=LATER) is False                               # nor does an exit of then
    assert _write(holders_side, file_date="2026-11-14", event_date="2026-08-31", source_url=LATER) is False      # filed after the quarter
    assert _word(_edge(pair)) == there and _edge(pair)["since"] == "2024-02-09"
    assert {c["filing_type"] for c in claims_for(from_id=HOLDER, to_id=ISSUER, kind=KIND_OWNS)} == {"13G/A", "13F"}


def test_a_report_of_after_the_list_takes_the_holding_and_keeps_it(pair):
    _list()
    newer = dict(file_date="2026-12-10", event_date="2026-11-30", stake_percent=8.2, shares=8_200_000, source_url=LATER)
    _write(**newer)
    there = ("13G/A", "2026-12-10", 8.2, 8_200_000, None)
    assert _word(_edge(pair)) == there
    assert _list() is False
    assert _word(_edge(pair)) == there
    _list(period="2026-12-31", shares=7_900_000)                           # the next quarter's list is the newer word again
    assert _word(_edge(pair)) == ("13F", "2026-12-31", 7.9, 7_900_000, None)


def test_an_exit_from_before_the_spell_began_ends_no_later_one(pair):
    _write(holders_side=False)
    _end(pair, CLASS_ENDED)
    exit_2019 = dict(source_url=URL.format(20, "000000002019000003"), file_date="2019-02-14", event_date="2018-12-31",
                     stake_percent=0.0, shares=0, since_date=None, since_basis=None, filing_dates_the_stake=False, until="2018-12-31")
    _write(**exit_2019)
    assert [_ended(e) for e in _all(pair)] == [("2018-12-31", None, None), ("2026-04-30", CLASS_ENDED, FORM25)]
    # … nor one whose start nobody knows, where a later statement says it was there
    _set(pair, since=None)
    pair.run_command("MATCH ()-[r:OWNS]->() WHERE r.until = '2018-12-31' DELETE r")
    _write(**exit_2019)
    assert [e["until"] for e in _all(pair)] == ["2018-12-31", "2026-04-30"]


def test_nothing_filed_later_moves_the_day_an_estate_took_over(pair):
    _write(holders_side=False)
    _end(pair, PASSED_TO_ESTATE)
    _write(source_url=LATER, file_date="2026-05-14", stake_percent=0.0, shares=0, until="2026-05-01")
    assert _ended(_edge(pair)) == ("2026-04-30", PASSED_TO_ESTATE, FORM25)


# ── too old to speak for today, from the moment it is written ────────────────

OLD = dict(file_date="2022-02-10", event_date="2021-12-31", source_url=URL.format(20, "000000002022000001"), since_date="2020-02-10")


def _dimmed(edge) -> tuple:
    return tuple(edge.get(f) for f in ("stale", "stale_reason", "stale_since"))


@pytest.mark.parametrize("holders_side, form, reason", [
    (True, "13G/A", "not_restated"), (False, "13G/A", "not_restated"), (False, "DEF 14A", "table_outdated")])
def test_an_old_statement_is_dimmed_when_it_is_written(pair, holders_side, form, reason):
    from app.scraper.maintenance import mark_not_restated
    for _ in range(2):
        _write(holders_side, **OLD, filing_type=form)
        assert _dimmed(_edge(pair)) == (True, reason, "2022-02-10")
        # … so the finishing step finds nothing to do
        assert (mark_not_restated("2026-12-31")["marked"], mark_not_restated("2026-12-31")["cleared"]) == (0, 0)
    _write(holders_side)
    assert _dimmed(_edge(pair)) == (False, None, None)           # a newer one speaks for itself


def test_an_old_statement_that_ended_is_ended_not_dimmed(pair):
    _write(**OLD, until="2022-06-30")
    assert _dimmed(_edge(pair)) == (False, None, None)


@pytest.mark.parametrize("theirs, over", [({"credibility_score": 60}, True), ({"credibility_score": 98, "stake_percent": 7.0}, False)])
def test_onto_another_sources_holding_an_old_statement_brings_its_age(pair, theirs, over):
    pair.run_command("MATCH (a:Entity {id: $o}), (b:Entity {id: $i}) CREATE (a)-[r:OWNS {source_id: 'wikidata', stale: true, "
                     "stale_reason: 'unconfirmed', stale_since: '2026-01-01', ownership_type: 'minority'}]->(b)",
                     {"o": HOLDER, "i": ISSUER})
    _set(pair, **theirs)
    _write(**OLD)
    edge = _edge(pair)
    assert edge["source_id"] == (SID if over else "wikidata")
    assert _dimmed(edge) == ((True, "not_restated", "2022-02-10") if over else (True, "unconfirmed", "2026-01-01"))
    _write()                                                     # a current one confirms the pair, whoever drew it
    assert _dimmed(_edge(pair)) == (False, None, None)


# ── the issuer's side: opened, judged, and what nobody judged put back ───────

def _again(it_db, judged=(), table=None, **over) -> int:
    """The issuer's statements written once more, and the ends settled."""
    before = ends_by_rule(ISSUER)
    _write(holders_side=False, **over)
    return settle_ends(ISSUER, before, judged, table)


@pytest.mark.parametrize("why", [CLASS_ENDED, NOT_IN_TABLE, REPORTED_BY_PARENT, REPORTED_BY_CO_FILER, HOLDER_IS_SUBSIDIARY])
def test_an_end_nobody_judged_is_put_back(pair, why):
    _write(holders_side=False)
    _end(pair, why)
    before = _edge(pair)
    assert _again(pair) == 1
    assert _changed(before, _edge(pair)) == {}
    assert _again(pair, judged={why}) == 0                       # looked at, and not ended any more
    assert _ended(_edge(pair)) == (None, None, None)


def test_an_end_that_is_put_back_takes_the_age_mark_off(pair):
    _write(holders_side=False, **OLD)
    _end(pair, CLASS_ENDED)
    _set(pair, stale=False, stale_reason=None, stale_since=None)
    assert _again(pair, **OLD) == 1
    assert _dimmed(_edge(pair)) == (False, None, None)


def test_only_the_statement_that_had_ended(pair):
    _write(holders_side=False)
    _end(pair, NOT_IN_TABLE)
    assert _again(pair, source_url=LATER, file_date="2026-05-14") == 0       # another one: a holder of today
    assert [e.get("until") for e in _all(pair)].count(None) == 1


def test_an_exit_read_meanwhile_stands(pair):
    _write(holders_side=False)
    _end(pair, NOT_IN_TABLE)
    before = ends_by_rule(ISSUER)
    _write(holders_side=False, until="2026-06-30")
    assert settle_ends(ISSUER, before, ()) == 0
    assert _ended(_edge(pair)) == ("2026-06-30", None, None)


@pytest.mark.parametrize("why, by, judged, day", [
    (NOT_IN_TABLE, NOT_IN_TABLE, {NOT_IN_TABLE}, "2026-04-30"),              # next year's table leaves the holder out too
    (REPORTED_BY_PARENT, REPORTED_BY_PARENT, {REPORTED_BY_PARENT}, "2026-04-30"),
    (REPORTED_BY_CO_FILER, REPORTED_BY_CO_FILER, {REPORTED_BY_CO_FILER}, "2026-04-30"),                # … and the family's next report
    (NOT_IN_TABLE, CLASS_ENDED, {CLASS_ENDED, NOT_IN_TABLE}, "2026-04-30"),
    (CLASS_ENDED, NOT_IN_TABLE, {NOT_IN_TABLE}, "2026-04-30"),               # the Form 25 was lost, the table was read
    (CLASS_ENDED, NOT_IN_TABLE, {CLASS_ENDED, NOT_IN_TABLE}, "2027-04-28"),  # it was read, and is not this holding's end
])
def test_a_holding_does_not_last_longer_with_every_paper_that_leaves_it_out(pair, why, by, judged, day):
    _write(holders_side=False)
    _end(pair, why)
    before = ends_by_rule(ISSUER)
    _write(holders_side=False)
    _end(pair, by, day="2027-04-28", url="https://www.sec.gov/next")
    settle_ends(ISSUER, before, judged)
    assert _ended(_edge(pair)) == ((day, why, FORM25) if day == "2026-04-30" else (day, by, "https://www.sec.gov/next"))


def test_an_earlier_day_is_a_better_one(pair):
    _write(holders_side=False)
    _end(pair, NOT_IN_TABLE)
    before = ends_by_rule(ISSUER)
    _end(pair, REPORTED_BY_PARENT, day="2025-07-01", url=None)
    assert settle_ends(ISSUER, before, ()) == 0
    assert _ended(_edge(pair)) == ("2025-07-01", REPORTED_BY_PARENT, None)


# ── the company's own scrape, once and again ─────────────────────────────────

END = {"date": "2026-04-30", "form": "25-NSE", "class": "Class A Common Stock", "url": FORM25}
STATEMENT = {"investor_name": "Example Capital LLC", "investor_cik": HOLDER[4:], "is_individual": False,
             "form_type": "SC 13G/A", "filing_type": "13G/A", "file_date": "2025-02-10", "event_date": "2024-12-31",
             "stake_percent": 6.1, "shares": 6_100_000, "shares_outstanding": 100_000_000, "ownership_type": "minority",
             "share_class": "Class A Common Stock", "since": "2024-02-09", "since_basis": "amendment", "source_url": OURS}


def _lost():
    """One request lost inside the call, which itself gives an answer."""
    sec_client._lost_requests.get().append("https://data.sec.gov/lost")
    return []


def _scrape(class_ends=(), table=None, name="Example Issuer Inc", cik=CIK, holdings=(), filings=(STATEMENT,)):
    """`run_scrape_sec_edgar`; ``class_ends``: the ends EDGAR gives, or what happens instead; ``table``: likewise."""
    def ends(*a, **k):
        return class_ends() if callable(class_ends) else list(class_ends)

    def read(*a, **k):
        return table(*a, **k) if callable(table) else table or {"filing": None, "rows": 0, "heard": {}}
    data = {"cik": cik, "name": name, "lei": None, "former_names": [], "ownership_filings": [dict(f) for f in filings],
            "holdings": [dict(h) for h in holdings], "executives": [], "shares_outstanding": None,
            "shares_outstanding_detail": None, "failed_sections": []}
    with patch.object(settings, "SCRAPER_ENABLED", True), patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.sources.get_source_enabled", return_value=True), \
         patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"), \
         patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_sic", return_value=None), \
         patch("app.scraper.sec_client._submissions", return_value={"cik": cik, "name": name}), \
         patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
         patch("app.scraper.sec_class_end.class_ends", side_effect=ends), \
         patch("app.scraper.table_pass.read_table_and_close", side_effect=read), \
         patch("app.scraper.graph_writer._geocode_after_scrape", return_value={}), \
         patch("app.scraper.sec_edgar.scrape_company", return_value=data):
        return runner_sec.run_scrape_sec_edgar(name)


def _raise(exc):
    raise exc


@pytest.mark.parametrize("no_answer", [_lost, lambda: _raise(httpx.ReadTimeout("EDGAR did not answer"))])
def test_a_class_end_edgar_did_not_give_again_still_stands(pair, no_answer):
    assert _scrape([END])["status"] == "ok"
    assert _ended(_edge(pair)) == ("2026-04-30", CLASS_ENDED, FORM25)
    before = _edge(pair)
    res = _scrape(no_answer)
    # Example Capital was shown as a holder of today; and the run says that it is not complete
    assert _changed(before, _edge(pair)) == {}
    assert (res["status"], res["failed_sections"]) == ("partial", ["class ends"])
    assert _scrape([END])["status"] == "ok" and _changed(before, _edge(pair)) == {}
    _scrape([])                                                  # read, and no class of the company has ended
    assert _ended(_edge(pair)) == (None, None, None)


def _table(day, heard=None, closes=False):
    """The issuer's ownership table of ``day``, as `read_table_and_close` reads it."""
    filing = {"form": "DEF 14A", "date": day, "url": f"https://www.sec.gov/proxy-{day}"}

    def read(*a, **k):
        from app.scraper.table_pass import close_absent_from_table
        out = {"filing": filing, "rows": 1, "heard": dict(heard or {})}
        if closes:
            with patch("app.scraper.table_pass.statement_persons", return_value=["Example Capital LLC"]):
                out["closed"] = close_absent_from_table(ISSUER, filing, [{"name": "Sample Advisers LP", "percents": [9.0]},
                                                                         {"name": "A. Director", "percents": [0.4]}], None, out["heard"])
        return out
    return read


def test_next_years_proxy_does_not_move_the_day_a_holder_had_left_by(pair):
    _scrape(table=_table("2026-04-30", closes=True))
    first = ("2026-04-30", NOT_IN_TABLE, "https://www.sec.gov/proxy-2026-04-30")
    assert _ended(_edge(pair)) == first
    _scrape(table=_table("2027-04-28", closes=True))
    assert _ended(_edge(pair)) == first
    _scrape(table=_table("2028-04-26"))                          # one that lists nobody we could go by
    assert _ended(_edge(pair)) == first
    _scrape()                                                    # none young enough
    assert _ended(_edge(pair)) == first
    _scrape(table=lambda *a, **k: _raise(httpx.ReadTimeout("EDGAR did not answer")))
    assert _ended(_edge(pair)) == first
    _scrape(table=_table("2028-04-26", heard={HOLDER: True}))    # it names the holder: here again
    assert _ended(_edge(pair)) == (None, None, None)


def test_a_table_half_read_judges_nobody(pair):
    _scrape(table=_table("2026-04-30", closes=True))
    read = _table("2026-04-30", heard={HOLDER: True})
    res = _scrape(table=lambda *a, **k: _lost() or read())
    assert _ended(_edge(pair))[1] == NOT_IN_TABLE
    assert res["status"] == "ok"                                 # one request of it: noted on the run (`lost_requests`)
    res = _scrape(table=lambda *a, **k: _raise(httpx.ReadTimeout("EDGAR did not answer")))
    assert (res["status"], res["failed_sections"]) == ("partial", ["ownership table"])


def test_a_holder_the_issuers_own_list_names_ends_with_the_scrape(pair):
    pair.run_command("MATCH (a:Entity {id: $i}), (b:Entity {id: $h}) CREATE (a)-[:OWNS {source_id: 'sec-edgar', filing_type: 'EX-21', "
                     "source_date: '2026-02-20', source_url: 'https://www.sec.gov/ex21', ownership_type: 'controlling'}]->(b)",
                     {"i": ISSUER, "h": HOLDER})
    for _ in range(2):
        _scrape()
        assert _ended(_edge(pair)) == ("2026-02-20", HOLDER_IS_SUBSIDIARY, "https://www.sec.gov/ex21")


@pytest.mark.parametrize("why", [REPORTED_BY_PARENT, REPORTED_BY_CO_FILER, HOLDER_IS_SUBSIDIARY])
def test_an_end_whose_reason_the_graph_no_longer_holds_is_taken_back(pair, why):
    # nobody has listed the holder as a subsidiary for years: the rule was asked, and does not end it
    _write(holders_side=False)
    _end(pair, why)
    _scrape()
    assert _ended(_edge(pair)) == (None, None, None)


# ── what is worked out from the counts ───────────────────────────────────────

TWO = {"A": 100_000_000.0, "B": 154_000_000.0}
CLASSES = (TWO, 2, SharesOutstanding(254_000_000.0, "2026-10-30", TWO))


def _share(it_db) -> tuple:
    edge = _edge(it_db)
    return edge.get("company_percent"), edge.get("company_as_of")


@pytest.fixture
def classes():
    asked: list[str] = []

    def of(cik, *a, **k):
        asked.append(cik)
        return CLASSES
    with patch("app.scraper.company_share._classes_of", side_effect=of), \
         patch("app.scraper.sec_client.statements_by_filer", return_value={}):      # nobody has a second schedule
        yield asked


def test_a_companys_own_scrape_works_out_the_shares_of_the_whole(pair, classes):
    _scrape()
    assert _share(pair) == (pytest.approx(2.4016, abs=0.001), "2026-10-30")
    assert classes == [CIK]                                      # its own, nobody else's


def test_a_holders_new_statement_gets_its_share_where_the_issuer_has_classes(pair, classes):
    held = {"subject_name": "Example Issuer Inc", "subject_cik": CIK, "ownership_type": "minority", "file_date": "2025-02-10",
            "stake_percent": 6.1, "shares": 6_100_000, "share_class": "Class A Common Stock", "filing_type": "13G/A",
            "source_url": THEIRS}

    def scrape(**over):
        classes.clear()
        _scrape(name="Example Capital LLC", cik=HOLDER[4:], filings=(), holdings=[{**held, **over}])
        return list(classes)
    assert scrape() == [] and _share(pair) == (None, None)       # nobody knows of classes: the finishing step asks
    pair.run_command("MATCH (e:Entity {id: $i}) SET e.share_classes = 2", {"i": ISSUER})
    assert scrape() == []                                        # the statement of before: nothing new to work out
    newer = dict(source_url=LATER, file_date="2026-02-11", stake_percent=5.4, shares=5_400_000)
    assert scrape(**newer) == [CIK]
    assert _share(pair) == (pytest.approx(2.126, abs=0.001), "2026-10-30")
    assert scrape(**newer) == [] and _share(pair)[0] == pytest.approx(2.126, abs=0.001)


def test_a_holders_list_read_on_its_own_does_the_same(pair, classes):
    from app.scraper.runner_sec_filings import run_sec_holdings
    pair.run_command("MATCH (e:Entity {id: $i}) SET e.share_classes = 2", {"i": ISSUER})
    held = {"subject_name": "Example Issuer Inc", "subject_cik": CIK, "ownership_type": "minority", "file_date": "2025-02-10",
            "stake_percent": 6.1, "shares": 6_100_000, "share_class": "Class A Common Stock", "filing_type": "13G/A",
            "source_url": THEIRS}
    for asked in ([CIK], []):
        classes.clear()
        with patch.object(settings, "SCRAPER_ENABLED", True), patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.sec_holdings.fetch_filer_holdings", return_value=[dict(held)]), \
             patch("app.scraper.runner_sec_filings.fetch_filer_holdings", return_value=[dict(held)], create=True), \
             patch("app.scraper.sec_client._submissions", return_value={"cik": HOLDER[4:], "name": "Example Capital LLC"}), \
             patch("app.scraper.graph_writer._geocode_after_scrape", return_value={}):
            run_sec_holdings(HOLDER[4:])
        assert classes == asked
        assert _share(pair)[0] == pytest.approx(2.4016, abs=0.001)


def test_a_companys_own_scrape_estimates_across_a_share_merger(pair, monkeypatch):
    """What `mark-merger-estimates` had put on a holder of both companies went with the next reading of the
    company; and a holder whose statement is read for the first time gets its own at once."""
    from app.db.arcadedb import run_sql
    from app.scraper.sec_shares import SharesOutstanding

    class Counts:
        def __init__(self, cik):
            assert cik == CIK                                    # nobody else's deals are looked at

        def at(self, day):
            return SharesOutstanding(100_000_000.0, "2025-01-31", {})

        def first_from(self, day):
            return SharesOutstanding(160_000_000.0, "2026-08-03", {})
    monkeypatch.setattr("app.scraper.sec_shares.SharesOverTime", Counts)
    monkeypatch.setattr("app.scraper.sec_client.statements_by_filer", lambda cik: {HOLDER[4:]: [{"file_date": "2025-02-10"}]})
    monkeypatch.setattr("app.scraper.merger_share._target_statement",
                        lambda *a: {"percent": 15.0, "day": "2024-12-31", "url": "https://www.sec.gov/target-index.htm"})
    deal = f"2026-05-28|share_merger|{OTHER_HOLDER[4:]}|Example Target Corp|https://www.sec.gov/8k-index.htm"
    for eid in (ISSUER, HOLDER):
        run_sql("UPDATE Entity SET sec_deals = :v WHERE id = :id", {"v": [deal], "id": eid})
    # an estimate at another company, which its own scrape or the finishing step looks after
    pair.run_command("MATCH (a:Entity {id: $h}) CREATE (a)-[:OWNS {source_id: 'sec-edgar', merger_percent: 9.5}]->"
                     "(:Entity {id: 'sec:0000000098', name: 'Elsewhere Corp', type: 'company', sec_cik: '0000000098'})", {"h": HOLDER})
    divided = {**STATEMENT, "stake_percent": 3.8125, "filed_stake_percent": 6.1, "shares_outstanding": 160_000_000,
               "denominator_date": "2026-08-03"}
    for _ in range(2):
        _scrape(filings=[divided])
        edge = _edge(pair)
        assert (edge["stake_percent"], edge["merger_target_percent"], edge["merger_day"]) == (3.8125, 15.0, "2026-05-28")
        assert edge["merger_percent"] == pytest.approx(3.8125 + 15.0 * 60 / 160, abs=0.01)
    assert pair.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'sec:0000000098'}) RETURN r.merger_percent AS p")[0]["p"] == 9.5


# ── the finishing steps, a year later ────────────────────────────────────────

def _finishing(it_db, day, names, persons=("Example Capital LLC",)):
    """`write_table_statements`, then `close_absent_from_tables`, over the table of ``day`` naming ``names``;
    ``persons``: whom the holder's statement names, nobody where it cannot be read."""
    from app.scraper.table_pass import close_absent_from_tables, write_table_statements
    filing = {"form": "DEF 14A", "date": day, "url": f"https://www.sec.gov/proxy-{day}"}
    rows = [{"name": n, "names": [n], "stake_pct": p, "share_class": None, "voting_power_pct": None, "group": False}
            for n, p in names.items()]

    def older(owned_id, *a, **k):
        _write(holders_side=False)                               # the newest statement filed before the table
        return {"written": 1, "asked": True, "lost": False, "exited": []}
    with patch("app.scraper.sec_client._submissions", return_value={"cik": CIK, "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}), \
         patch("app.scraper.proxy_statement.latest_table", return_value=(filing, "<html></html>")), \
         patch("app.scraper.proxy_statement.read_holder_table", return_value={"as_of": None, "rows": rows}), \
         patch("app.scraper.proxy_statement.read_holder_rows",
               return_value=[{"name": n, "percents": [p]} for n, p in names.items()]), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass.write_statements_since", return_value={"written": 0, "exited": []}), \
         patch("app.scraper.table_pass.write_older_statements", side_effect=older), \
         patch("app.scraper.table_pass.statement_persons", return_value=list(persons)):
        write_table_statements()
        kept = json.loads(it_db.run_command("MATCH (s:ImportState {key: 'table-statements'}) RETURN s.payload AS p")[0]["p"])
        res = close_absent_from_tables()
    return kept[CIK], res


OTHERS = {"Sample Advisers LP": 9.0, "A. Director": 0.4}


def test_the_table_pass_a_year_later_keeps_the_day_and_opens_whom_it_names(pair):
    _write(holders_side=False)
    _write(holders_side=False, owner=OTHER_HOLDER, source_url=URL.format(10, "000000003025000002"), stake_percent=9.0, shares=9_000_000)
    first = ("2026-04-30", NOT_IN_TABLE, "https://www.sec.gov/proxy-2026-04-30")
    for day in ("2026-04-30", "2026-04-30", "2027-04-28"):
        kept, _ = _finishing(pair, day, OTHERS)
        assert _ended(_edge(pair)) == first
        assert _edge(pair, OTHER_HOLDER).get("until") is None
    # the first half had opened it; what it knew of the end went on to the second
    assert [(e["owner"], e["until"]) for e in kept["ended"]] == [(HOLDER, "2026-04-30")]
    _finishing(pair, "2028-04-26", {**OTHERS, "Example Capital LLC": 6.1})
    assert _ended(_edge(pair)) == (None, None, None)


@pytest.mark.parametrize("next_table", ["2026-04-30", "2027-04-28"])
def test_the_table_pass_judges_no_statement_it_could_not_read(pair, next_table):
    """Whom the table does not name by the holder's own names, it may name by one of the persons on the cover."""
    _write(holders_side=False)
    _finishing(pair, "2026-04-30", OTHERS)
    first = _ended(_edge(pair))
    assert first == ("2026-04-30", NOT_IN_TABLE, "https://www.sec.gov/proxy-2026-04-30")
    _, res = _finishing(pair, next_table, OTHERS, persons=())
    assert (_ended(_edge(pair)), res["closed"]) == (first, 0)


def test_the_table_pass_takes_back_a_parents_end_that_nothing_bears_out(pair):
    _write(holders_side=False)
    _write(holders_side=False, owner=OTHER_HOLDER, source_url=URL.format(10, "000000003025000002"), stake_percent=9.0, shares=9_000_000)
    _end(pair, REPORTED_BY_PARENT, day="2026-09-15")
    _finishing(pair, "2026-04-30", {**OTHERS, "Example Capital LLC": 6.1})
    assert _ended(_edge(pair)) == (None, None, None)


@pytest.mark.parametrize("why", [CLASS_ENDED, HOLDER_IS_SUBSIDIARY])
def test_the_table_pass_leaves_the_ends_other_steps_have_set(pair, why):
    _write(holders_side=False)
    _write(holders_side=False, owner=OTHER_HOLDER, source_url=URL.format(10, "000000003025000002"), stake_percent=9.0, shares=9_000_000)
    _end(pair, why, day="2026-09-15")                            # after the table's day: the table would end it sooner
    _, res = _finishing(pair, "2026-04-30", OTHERS)
    assert _ended(_edge(pair)) == ("2026-09-15", why, FORM25)
    assert res["closed"] == 0
