"""A later joint Schedule 13D/G ends what one of its parties had reported (findings
item 385), against a real ArcadeDB: the graph's side of `joint_reports`. Agios on
2026-12-30 listed Farallon Capital Partners with its report of February beside
Farallon Capital Management with that of August, which names it."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.db import edge_filters
from app.scraper import ownership_filings, sec_writer, table_pass
from app.scraper.sec_writer import REPORTED_BY_CO_FILER, close_reported_by_parent

pytestmark = pytest.mark.integration

SID = "sec-edgar"
AGIOS, PARTNERS, MANAGEMENT, SOMEBODY = "sec:0001439222", "sec:0001000001", "sec:0001000002", "sec:0001000003"
URL = "https://www.sec.gov/Archives/edgar/data/1439222/{0}/{1}-index.htm"
FEBRUARY, AUGUST = (URL.format(n.replace("-", ""), n) for n in ("0000919574-26-000101", "0000919574-26-000202"))


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(edge_filters, "today", lambda: "2026-12-31")
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: "2026-12-31")
    with patch.object(settings, "SCRAPER_ENABLED", True), patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True):
        yield


@pytest.fixture
def agios(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name in ((AGIOS, "Agios Pharmaceuticals, Inc."), (PARTNERS, "Farallon Capital Partners, L.P."),
                      (MANAGEMENT, "Farallon Capital Management LLC")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, type: 'company', sec_cik: $c})", {"id": eid, "n": name, "c": eid[4:]})
    it_db.run_command("CREATE (:Person {id: $id, full_name: 'Jane Q. Roe', sec_cik: $c})", {"id": SOMEBODY, "c": SOMEBODY[4:]})
    return it_db


def _write(owner, filed, percent, others=(), url=FEBRUARY, **over):
    sec_writer._upsert_owns_sec(**{**dict(
        owner_id=owner, owned_id=AGIOS, source_id=SID, ownership_type="minority", file_date=filed, stake_percent=percent,
        filing_type="13G/A", share_class="Common Stock", since_date=filed, since_basis="first_reported", source_url=url,
        owner_label="Person" if owner == SOMEBODY else "Entity", co_filers=[{"name": n} for n in others]), **over})


def _holders(it_db) -> dict:
    return {(r["o"], r["filed"]): (r["until"], r["why"], r["url"], r["stale"]) for r in it_db.run_command(
        "MATCH (o)-[r:OWNS]->(:Entity {id: $x}) RETURN o.id AS o, r.source_date AS filed, r.until AS until, r.until_reason AS why, "
        "r.until_source_url AS url, r.stale AS stale", {"x": AGIOS})}


def _february_and_august(**august):
    _write(PARTNERS, "2026-02-09", 8.8, ["Farallon Capital Management, L.L.C."])
    _write(MANAGEMENT, "2026-08-03", 9.9, ["Farallon Capital Partners, L.P."], url=AUGUST, **{"since_date": "2026-06-30", **august})


@pytest.mark.parametrize("scope", [{"owned_id": AGIOS}, {}])
def test_the_later_report_ends_the_older_one(agios, scope):
    _february_and_august()
    agios.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $x}) SET r.stale = true, r.stale_reason = 'not_restated', "
                      "r.stale_since = '2026-02-09'", {"o": PARTNERS, "x": AGIOS})
    assert close_reported_by_parent(**scope) == 1
    assert _holders(agios) == {(PARTNERS, "2026-02-09"): ("2026-06-30", REPORTED_BY_CO_FILER, AUGUST, False),
                               (MANAGEMENT, "2026-08-03"): (None, None, None, False)}
    assert close_reported_by_parent(**scope) == 0


def test_the_day_is_that_of_the_report_where_the_holding_is_older(agios):
    _february_and_august(since_date="2024-02-14")
    close_reported_by_parent(owned_id=AGIOS)
    assert _holders(agios)[PARTNERS, "2026-02-09"][0] == "2026-08-03"


def test_a_persons_own_report_ends_too(agios):
    _write(SOMEBODY, "2026-02-17", 7.1)
    _write(MANAGEMENT, "2026-08-14", 5.3, ["Jane Q. Roe"], url=AUGUST)
    for scope in ({}, {"owned_id": AGIOS}):
        close_reported_by_parent(**scope)
        assert _holders(agios)[SOMEBODY, "2026-02-17"][:2] == ("2026-08-14", REPORTED_BY_CO_FILER)


@pytest.mark.parametrize("form", ["13F", "Form 4"])
def test_what_another_kind_of_report_says_stays(agios, form):
    _write(PARTNERS, "2026-02-09", 8.8, filing_type=form)
    _write(MANAGEMENT, "2026-08-03", 9.9, ["Farallon Capital Partners, L.P."], url=AUGUST)
    assert close_reported_by_parent(owned_id=AGIOS) == 0
    assert _holders(agios)[PARTNERS, "2026-02-09"][0] is None


@pytest.mark.parametrize("held, stays", [
    (("2026-05-01", "not_in_issuer_table"), True), (("2026-10-01", "not_in_issuer_table"), False), (("2026-10-01", "class_ended"), False),
    (("2026-10-01", None), True), (("2026-10-01", "reported_by_parent"), True)])
def test_an_end_that_says_by_then_moves_to_the_later_report(agios, held, stays):
    """Valaris: Exor's report ended with the class on 2026-12-01, though Lingotto had reported for both since June."""
    _february_and_august()
    agios.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $x}) SET r.until = $d, r.until_reason = $why",
                      {"o": PARTNERS, "x": AGIOS, "d": held[0], "why": held[1]})
    assert close_reported_by_parent(owned_id=AGIOS) == (0 if stays else 1)
    assert _holders(agios)[PARTNERS, "2026-02-09"][:2] == (held if stays else ("2026-06-30", REPORTED_BY_CO_FILER))


def test_the_later_report_counts_after_its_own_end(agios):
    _february_and_august(until="2026-11-02")
    assert close_reported_by_parent() == close_reported_by_parent(owned_id=AGIOS) + 1 == 1
    assert _holders(agios)[PARTNERS, "2026-02-09"][:2] == ("2026-06-30", REPORTED_BY_CO_FILER)


def test_a_link_to_the_parent_comes_first(agios):
    _february_and_august()
    agios.run_command("MATCH (p:Entity {id: $p}), (s:Entity {id: $s}) CREATE (p)-[:OWNS {source_id: 'gleif', ownership_type: 'controlling'}]->(s)",
                      {"p": MANAGEMENT, "s": PARTNERS})
    assert close_reported_by_parent(owned_id=AGIOS) == 1
    assert _holders(agios)[PARTNERS, "2026-02-09"][:3] == ("2026-06-30", "reported_by_parent", None)


GROUP = {"investor_name": "Farallon Capital Management LLC", "investor_cik": MANAGEMENT[4:], "is_individual": False, "form_type": "SCHEDULE 13D",
         "filing_type": "13D", "file_date": "2026-08-03", "event_date": "2026-07-28", "stake_percent": None, "bloc_percent": 9.9,
         "group_percent": 9.9, "group_shares": 5_800_000, "ownership_type": "minority", "share_class": "Common Stock", "since": "2026-07-28",
         "since_basis": "first_reported", "source_url": AUGUST, "voting_pact": False,
         "group_members": [{"name": "Farallon Capital Partners, L.P.", "cik": None, "type_code": "PN", "percent": 0.8, "aggregate": 460_000}]}


@pytest.mark.parametrize("pact", [False, True])
def test_a_joint_13d_ends_what_a_party_had_reported_and_a_voting_pact_does_not(agios, pact):
    _write(PARTNERS, "2026-02-09", 8.8)
    with patch("app.scraper.sec_client._submissions", return_value={}), \
         patch("app.scraper.sec_writer._group_member_cik", return_value=PARTNERS[4:]):
        ownership_filings._write_ownership_filings(AGIOS, "Agios Pharmaceuticals, Inc.", [{**GROUP, "voting_pact": pact}], SID, [])
    close_reported_by_parent(owned_id=AGIOS)
    held = _holders(agios)
    assert held[PARTNERS, "2026-02-09"][:2] == ((None, None) if pact else ("2026-07-28", REPORTED_BY_CO_FILER))
    assert [k for k, v in held.items() if v[0] is None and k[0] not in (PARTNERS,)]          # and the group's stands


def test_a_table_pass_judges_it_and_keeps_the_earlier_day(agios):
    """The family's next report, of November, ends February's no later than August's did."""
    _february_and_august()
    close_reported_by_parent(owned_id=AGIOS)
    before = sec_writer.ends_by_rule(AGIOS)
    _write(PARTNERS, "2026-02-09", 8.8, ["Farallon Capital Management, L.L.C."])                # read again, open
    _write(MANAGEMENT, "2026-11-12", 9.4, ["Farallon Capital Partners, L.P."], url=AUGUST.replace("000202", "000303"))
    agios.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->(:Entity {id: $x}) SET r.since = '2024-02-14'", {"o": MANAGEMENT, "x": AGIOS})
    close_reported_by_parent(owned_id=AGIOS)
    assert _holders(agios)[PARTNERS, "2026-02-09"][0] == "2026-11-12"
    sec_writer.settle_ends(AGIOS, before, sec_writer.REPORTED_ELSEWHERE)
    assert _holders(agios)[PARTNERS, "2026-02-09"] == ("2026-06-30", REPORTED_BY_CO_FILER, AUGUST, False)


def test_a_table_pass_looks_at_it_anew(agios):
    """The report that had ended it, read again, names it no longer: neither half of the pass puts the end back."""
    _february_and_august()
    close_reported_by_parent(owned_id=AGIOS)
    assert _holders(agios)[PARTNERS, "2026-02-09"][1] == REPORTED_BY_CO_FILER

    def read_again(*_, **__):
        _write(PARTNERS, "2026-02-09", 8.8)
        _write(MANAGEMENT, "2026-08-03", 9.9, ["Example Advisors, L.P."], url=AUGUST)
        return {"written": 2, "exited": []}
    with patch("app.scraper.table_pass.write_statements_since", side_effect=read_again), \
         patch("app.scraper.table_pass.write_older_statements", return_value={"written": 0, "asked": True, "lost": False, "exited": []}), \
         patch("app.scraper.table_pass._last_table", return_value=({"form": "DEF 14A", "date": "2026-04-20", "url": URL.format(1, "1")}, "<html/>")):
        table_pass.read_table_and_close(AGIOS, AGIOS[4:], {}, write=True, source_id=SID, statements_for="Agios Pharmaceuticals, Inc.")
    assert _holders(agios)[PARTNERS, "2026-02-09"][:2] == (None, None)


def test_the_whole_table_pass_says_it(agios, caplog):
    """`read_table_and_close` counts it with the parents'; the finishing step prints both in one line."""
    _february_and_august()
    with patch("app.scraper.table_pass._write_statements_around", return_value=({"written": 0, "exited": []}, {"written": 0, "exited": []}, [])), \
         patch("app.scraper.table_pass._last_table", return_value=({"form": "DEF 14A", "date": "2026-04-20", "url": URL.format(1, "1")}, "<html/>")), \
         patch("app.scraper.sec_client._submissions", return_value={}), \
         patch("app.scraper.table_pass._table_issuers", return_value=[(AGIOS, AGIOS[4:], "Agios")]):
        out = table_pass.close_absent_from_tables()
    assert out["by_parent"] == 1 and any("or in a joint report" in line for line in out["lines"])
