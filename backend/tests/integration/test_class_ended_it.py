"""A 13D/G holding ends when the shares it is about ceased to exist (findings
item 99), against a real ArcadeDB. Sprint: SoftBank's 13D/A of 2020-02-21
(83.8 %) stayed live after the NYSE removed Sprint's common stock on
2020-04-01 (25-NSE, Rule 12d2-2(a)(3)) in the merger into T-Mobile."""
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration

SID = "sec-edgar"
SPRINT, SOFTBANK, ROCHE, VANGUARD, TMUS = (
    "lei:549300ZTTY7CXOLJ6539", "lei:SOFTBANK", "lei:ROCHE", "sec:0000102909", "lei:TMUS")
END = {"date": "2020-04-01", "form": "25-NSE", "class": "Common Stock",
       "url": "https://www.sec.gov/Archives/edgar/data/101830/000087666120000282/0000876661-20-000282-index.htm"}


def _companies(it_db):
    for eid, name in ((SPRINT, "SPRINT Corp"), (SOFTBANK, "SoftBank Group Corp"), (ROCHE, "Roche Holding Ltd"),
                      (VANGUARD, "VANGUARD GROUP INC"), (TMUS, "T-Mobile US, Inc.")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    it_db.run_command(f"MATCH (e:Entity {{id: '{SPRINT}'}}) SET e.sec_cik = '0000101830'")
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")


def _statement(owner, filed, pct, form="13D/A", owned=SPRINT, event=None):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=owned, source_id=SID, ownership_type="minority",
                     file_date=filed, stake_percent=pct, filing_type=form, event_date=event,
                     since_date=filed, since_basis="first_reported",
                     source_url=f"https://www.sec.gov/{owner}/{filed}")


def _sprint(it_db):
    _companies(it_db)
    _statement(SOFTBANK, "2020-02-21", 83.8)
    it_db.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $s}) SET r.stale = true, "
                      "r.stale_reason = 'not_restated', r.stale_since = '2025-02-21'", {"o": SOFTBANK, "s": SPRINT})
    _statement(ROCHE, "2019-06-01", 100.0)                    # a whole-class holder: the acquirer's word
    _statement(VANGUARD, "2020-05-10", 0.0, form="13G/A")     # filed after the end: not this rule's
    _statement(TMUS, "2019-01-01", 4.0, form="13F")           # another rulebook


def _owners(it_db):
    return {r["a"]: r for r in it_db.run_command(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity {id: $b}) RETURN a.id AS a, r.until AS until, "
        "r.until_reason AS why, r.until_source_url AS url, r.stale AS stale, r.stale_reason AS sreason",
        {"b": SPRINT})}


def test_a_statement_filed_before_the_class_ended_closes_on_that_day(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _sprint(it_db)
    assert close_at_class_end(SPRINT, [END]) == 1
    owners = _owners(it_db)
    sb = owners[SOFTBANK]
    assert (sb["until"], sb["why"], sb["url"]) == ("2020-04-01", "class_ended", END["url"])
    assert not sb["stale"] and sb["sreason"] is None
    assert owners[ROCHE]["until"] is None                     # ≥ 99.5 %: the acquirer's
    assert owners[VANGUARD]["until"] is None                  # filed after the end
    assert owners[TMUS]["until"] is None                      # a 13F is not a 13D/G
    assert close_at_class_end(SPRINT, [END]) == 0             # idempotent
    assert close_at_class_end(SPRINT, []) == 0


def test_a_statement_filed_after_the_end_about_a_day_before_it_closes_too(it_db):
    # findings item 244 — Weiss's first 13G on Semler Scientific was filed after the merger
    # about the year's end before it; the day it speaks of decides, not the day it was filed
    from app.scraper.sec_writer import close_at_class_end
    _companies(it_db)
    _statement(VANGUARD, "2020-05-10", 6.1, form="13G", event="2019-12-31")
    _statement(SOFTBANK, "2020-05-10", 7.0, form="13G", event="2020-04-30")    # about a day after the end
    _statement(TMUS, "2020-03-20", 5.5, form="13G", event="2020-04-01")        # as of the day of the end
    assert close_at_class_end(SPRINT, [END]) == 1
    o = _owners(it_db)
    assert (o[VANGUARD]["until"], o[VANGUARD]["why"]) == ("2020-04-01", "class_ended")
    assert o[SOFTBANK]["until"] is None and o[TMUS]["until"] is None


def test_a_statement_of_habit_about_a_later_day_ends_where_the_registration_went_too(it_db):
    # findings item 444: Janus Henderson's yearly 13G/A of 2026-02-17 counts 4.1 % of Akero on 2025-12-31;
    # its shares were paid out on 2025-12-09 and its registration given up on 12-19
    from app.scraper.sec_writer import close_at_class_end
    _companies(it_db)
    _statement(VANGUARD, "2020-05-10", 4.1, form="13G/A", event="2020-04-30")
    _statement(SOFTBANK, "2020-05-10", 3.0, form="Form 4", event="2020-04-30")       # no yearly habit
    _statement(ROCHE, "2020-05-10", 100.0, form="13D/A", event="2020-04-30")         # the acquirer
    earlier = {**END, "date": "2013-07-10", "url": "https://www.sec.gov/old", "given_up": True}
    assert close_at_class_end(SPRINT, [earlier, END]) == 0                           # the newest end decides
    assert close_at_class_end(SPRINT, [END, {**END, "date": "2020-04-13", "url": "https://www.sec.gov/15", "given_up": True}]) == 1
    o = _owners(it_db)
    assert (o[VANGUARD]["until"], o[VANGUARD]["why"], o[VANGUARD]["url"]) == ("2020-04-30", "class_ended", "https://www.sec.gov/15")
    assert o[SOFTBANK]["until"] is None and o[ROCHE]["until"] is None


def test_a_statement_that_names_no_day_is_left_alone(it_db):
    # nobody can say on which side of the end it lies
    from app.scraper.sec_writer import close_at_class_end
    _companies(it_db)
    _statement(VANGUARD, "2020-02-12", 5.1, form="13G/A")
    it_db.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $s}) SET r.source_date = null, r.event_date = null, "
                      "r.since = null", {"o": VANGUARD, "s": SPRINT})
    assert close_at_class_end(SPRINT, [{**END, "given_up": True}]) == 0
    assert _owners(it_db)[VANGUARD]["until"] is None


def test_a_registration_given_up_moves_no_earlier_end(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _companies(it_db)
    _statement(SOFTBANK, "2020-02-21", 83.8)
    assert close_at_class_end(SPRINT, [{**END, "given_up": True}, {**END, "date": "2020-04-13", "given_up": True}]) == 1
    assert _owners(it_db)[SOFTBANK]["until"] == "2020-04-01"


def test_the_first_end_after_the_statement_is_the_one(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _sprint(it_db)
    older = {**END, "date": "2013-07-10", "url": "https://www.sec.gov/old"}
    later = {**END, "date": "2020-04-13", "form": "15-12B", "url": "https://www.sec.gov/later"}
    assert close_at_class_end(SPRINT, [later, END, older]) == 1
    assert _owners(it_db)[SOFTBANK]["until"] == "2020-04-01"


def test_re_reading_the_filing_updates_the_closed_spell(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _sprint(it_db)
    close_at_class_end(SPRINT, [END])
    _statement(SOFTBANK, "2020-02-21", 83.8)                  # the next scrape reads it again
    close_at_class_end(SPRINT, [END])
    spells = [(r["until"], r["why"]) for r in it_db.run_command(
        "MATCH (a:Entity {id: $o})-[r:OWNS]->(b:Entity {id: $s}) RETURN r.until AS until, r.until_reason AS why",
        {"o": SOFTBANK, "s": SPRINT})]
    assert spells == [("2020-04-01", "class_ended")]          # the one spell, no twin drawn beside it


def test_the_claim_is_not_touched(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _sprint(it_db)
    close_at_class_end(SPRINT, [END])
    claims = it_db.run_command("MATCH (c:Claim) WHERE c.kind = 'owns' AND c.from_id = $o AND c.to_id = $s "
                               "RETURN c.until AS until", {"o": SOFTBANK, "s": SPRINT})
    assert claims and all(c.get("until") is None for c in claims)


def test_the_whole_graph_pass_reads_each_issuer_once(it_db):
    from app.scraper.sec_writer import close_ended_classes
    _sprint(it_db)
    with patch("app.scraper.sec_class_end.class_ends", return_value=[END]) as read:
        res = close_ended_classes()
    read.assert_called_once_with("0000101830", refused=[])    # issuers with a CIK and an open 13D/G
    assert (res["companies"], res["read"], res["failed"], res["closed"]) == (1, 1, 0, 1)
    assert res["lines"] == ["SPRINT Corp: 1 closed on 2020-04-01 (25-NSE, Common Stock)"]


def test_a_failed_read_is_counted_and_closes_nothing(it_db):
    from app.scraper.sec_writer import close_ended_classes
    _sprint(it_db)
    with patch("app.scraper.sec_class_end.class_ends", side_effect=RuntimeError("timeout")):
        res = close_ended_classes()
    assert (res["read"], res["failed"], res["closed"]) == (0, 1, 0)
    assert _owners(it_db)[SOFTBANK]["until"] is None



def test_a_holding_from_the_issuers_own_table_ends_with_its_class(it_db):
    # the table pass runs first since findings item 194 and writes the table's
    # holders of a company whose class has just ended: they end with it
    from app.scraper.sec_writer import close_at_class_end
    _companies(it_db)
    _statement(ROCHE, "2019-06-01", 100.0)
    _statement(VANGUARD, "2019-04-01", 8.2, form="DEF 14A")
    assert close_at_class_end(SPRINT, [END]) == 1
    o = _owners(it_db)
    assert (o[VANGUARD]["until"], o[VANGUARD]["why"]) == ("2020-04-01", "class_ended")
    assert o[ROCHE]["until"] is None


def test_the_whole_graph_pass_reads_a_company_held_only_through_its_table(it_db):
    from app.scraper.sec_writer import close_ended_classes
    _companies(it_db)
    _statement(VANGUARD, "2019-04-01", 8.2, form="DEF 14A")
    with patch("app.scraper.sec_class_end.class_ends", return_value=[END]):
        res = close_ended_classes()
    assert (res["companies"], res["closed"]) == (1, 1)


# ── an insider's holding: three stood open on dev years after the takeover ──

INSIDER = "sec:0001999999"


def _form4(it_db, filed, person=INSIDER, form="Form 4", **more):
    from app.scraper.sec_writer import _upsert_owns_sec
    it_db.run_command(f"CREATE (:Person {{id: '{person}', full_name: 'Jordan Example', sec_cik: '{person[4:]}'}})")
    _upsert_owns_sec(owner_id=person, owned_id=SPRINT, source_id=SID, ownership_type="minority", file_date=filed,
                     stake_percent=None, shares=63234.0, share_class="Common Stock", filing_type=form, filing_dates_the_stake=False,
                     source_url=f"https://www.sec.gov/{person}/{filed}", owner_label="Person", **more)


def _insiders(it_db):
    return sorted((r["who"], r["until"], r["why"], r["url"]) for r in it_db.run_command(
        "MATCH (p:Person)-[r:OWNS]->(b:Entity {id: $b}) RETURN p.id AS who, r.until AS until, r.until_reason AS why, "
        "r.until_source_url AS url", {"b": SPRINT}))


def test_what_an_insider_held_ends_with_its_class(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _companies(it_db)
    _form4(it_db, "2018-11-18")
    _form4(it_db, "2020-04-03", person="sec:0002999999")       # about a day after the end: not of the ended class
    assert close_at_class_end(SPRINT, [END]) == 1
    assert _insiders(it_db) == [(INSIDER, "2020-04-01", "class_ended", END["url"]), ("sec:0002999999", None, None, None)]


def test_the_whole_graph_pass_reads_a_company_an_insider_alone_holds(it_db):
    from app.scraper.sec_writer import close_ended_classes
    _companies(it_db)
    _form4(it_db, "2018-11-18")
    with patch("app.scraper.sec_class_end.class_ends", return_value=[END]):
        res = close_ended_classes()
    assert (res["companies"], res["closed"]) == (1, 1)


def test_the_whole_graph_pass_does_not_ask_for_a_company_a_13f_alone_names(it_db):
    from app.scraper.sec_writer import close_ended_classes
    _companies(it_db)
    _statement(TMUS, "2019-01-01", 4.0, form="13F")
    with patch("app.scraper.sec_class_end.class_ends", return_value=[END]) as read:
        assert close_ended_classes()["companies"] == 0
    read.assert_not_called()


# ── a class of its own ends while the issuer is held on (findings item 351) ──

LMC, LINONIA, CORVEX, JANUS, MALONE = "sec:0001560385", "sec:LINONIA", "sec:CORVEX", "sec:JANUS", "sec:MALONE"
LIVE = ("Liberty Media Corporation Series A Liberty Live Common Stock & \tLiberty Media Corporation Series C Liberty Live "
        "Common Stock")
SIRIUS = "Series A Liberty SiriusXM Common Stock (LSXMA), and Series C Liberty SiriusXM Common Stock (LSXMK)"


def _notice(day, cls, struck, *since):
    """A notice `class_ends` refused; `since`: (accession, what the 13D/G filed after it says), newest first."""
    return {"date": day, "form": "25-NSE", "class": cls, "url": f"https://www.sec.gov/25nse/{day}", "cik": "0001560385",
            "name": "Liberty Media Corp", "since": [("SCHEDULE 13G", "2026-05-12", a) for a, _ in since],
            "read": dict(since), "struck": struck}


def _liberty(it_db):
    from app.scraper.sec_writer import _upsert_owns_sec
    for eid, name in ((LMC, "Liberty Media Corp"), (LINONIA, "The Linonia Partnership LP"), (CORVEX, "Corvex Management LP"),
                      (JANUS, "Janus Henderson Group PLC"), (MALONE, "Malone Family Trust"), (VANGUARD, "VANGUARD GROUP INC")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company'}})")
    it_db.run_command(f"MATCH (e:Entity {{id: '{LMC}'}}) SET e.sec_cik = '0001560385'")
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")

    def holds(owner, filed, event, pct, cls, form="13G/A", **kw):
        _upsert_owns_sec(owner_id=owner, owned_id=LMC, source_id=SID, ownership_type="minority", file_date=filed, stake_percent=pct,
                         filing_type=form, event_date=event, since_date=filed, since_basis="first_reported", share_class=cls,
                         source_url=f"https://www.sec.gov/{owner}/{filed}", **kw)
    holds(LINONIA, "2025-10-20", "2024-09-30", 11.5085, "Series C Liberty Live Common Stock, par value $0.01")
    holds(CORVEX, "2025-05-15", "2025-03-31", 4.0, "Series A Liberty Live Common Stock, par value $0.01 per share", final_report="2025-03-31")
    holds(JANUS, "2025-11-14", "2025-09-30", 4.8, "Series C Liberty Formula One Common Stock")
    holds(MALONE, "2025-11-05", "2025-11-04", 3.5, "Series A common stock, par value $0.01 per share", form="13D/A")
    holds(VANGUARD, "2023-02-09", "2022-12-30", 5.1, "Series C Liberty SiriusXM Common Stock")
    return holds


def _holders(it_db):
    return {r["a"]: (r["until"], r["why"], r["url"], bool(r["stale"])) for r in it_db.run_command(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity {id: $b}) RETURN a.id AS a, r.until AS until, r.until_reason AS why, "
        "r.until_source_url AS url, r.stale AS stale", {"b": LMC})}


F1_SINCE = ("x-1", ("2026-03-31", True, "Series C Liberty Formula One Common Stock"))
STRUCK = [("2025-12-15", LIVE), ("2024-09-09", SIRIUS), ("2023-08-03", SIRIUS)]


def test_a_class_ends_alone_where_the_issuer_is_held_on(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _liberty(it_db)
    before = _holders(it_db)
    assert before[CORVEX][3] is True and all(h[0] is None for h in before.values())
    assert close_at_class_end(LMC, [], [_notice("2025-12-15", LIVE, STRUCK, F1_SINCE)]) == 2
    after, ended = _holders(it_db), ("2025-12-15", "class_ended", "https://www.sec.gov/25nse/2025-12-15", False)
    assert after[LINONIA] == after[CORVEX] == ended                       # and the mark of a final report goes
    assert {k: v for k, v in after.items() if k not in (LINONIA, CORVEX)} == {
        k: v for k, v in before.items() if k not in (LINONIA, CORVEX)}, "Formula One, the bare Series A and SiriusXM stay"
    assert close_at_class_end(LMC, [], [_notice("2025-12-15", LIVE, STRUCK, F1_SINCE)]) == 0
    assert close_at_class_end(LMC, [], []) == 0


def test_the_last_notice_that_names_the_class_dates_its_end(it_db):
    """Liberty SiriusXM's shares were exchanged for new ones on 2023-08-03; they ended on 2024-09-09."""
    from app.scraper.sec_writer import close_at_class_end
    _liberty(it_db)
    assert close_at_class_end(LMC, [], [_notice("2024-09-09", SIRIUS, STRUCK, F1_SINCE), _notice("2023-08-03", SIRIUS, STRUCK, F1_SINCE)]) == 1
    assert _holders(it_db)[VANGUARD][:2] == ("2024-09-09", "class_ended")


def test_a_statement_about_a_day_after_the_end_stays_whatever_it_names(it_db):
    from app.scraper.sec_writer import close_at_class_end
    holds = _liberty(it_db)
    holds(JANUS, "2026-02-12", "2025-12-31", 5.0, "Series C Liberty Live Common Stock")
    assert close_at_class_end(LMC, [], [_notice("2025-12-15", LIVE, STRUCK, F1_SINCE)]) == 2
    assert _holders(it_db)[JANUS][0] is None


def test_an_end_of_the_issuers_shares_still_ends_them_all(it_db):
    from app.scraper.sec_writer import close_at_class_end
    _liberty(it_db)
    whole = {"date": "2026-06-30", "form": "25-NSE", "class": "Common Stock", "url": "https://www.sec.gov/whole"}
    assert close_at_class_end(LMC, [whole], [_notice("2025-12-15", LIVE, STRUCK, F1_SINCE)]) == 5
    days = {k: v[0] for k, v in _holders(it_db).items()}
    assert days == {LINONIA: "2025-12-15", CORVEX: "2025-12-15", JANUS: "2026-06-30", MALONE: "2026-06-30", VANGUARD: "2026-06-30"}


def test_the_whole_graph_pass_ends_the_class_too(it_db):
    from app.scraper.sec_writer import close_ended_classes
    _liberty(it_db)

    def class_ends(cik, refused):
        refused.append(_notice("2025-12-15", LIVE, STRUCK, F1_SINCE))
        return []
    with patch("app.scraper.sec_class_end.class_ends", side_effect=class_ends):
        res = close_ended_classes()
    assert (res["companies"], res["read"], res["failed"], res["closed"]) == (1, 1, 0, 2)
    assert res["lines"] == [f"Liberty Media Corp: 2 closed on 2025-12-15 (25-NSE, {LIVE})"]

