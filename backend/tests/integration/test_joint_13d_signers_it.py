"""A joint Schedule 13D that says more than its filer's line, written to a real
ArcadeDB with all its parties by whoever's scrape meets it first (findings item
394): Cascade Investment's 13D/A on Deere, 6.5 % its own and 7.8 % with the
trust that William H. Gates III controls beside it. The statement is real, its
covers trimmed; only EDGAR is mocked."""
from unittest.mock import patch

import httpx
import pytest

from app.routers.search import get_full_profile, get_person_profile
from app.scraper import ownership_filings, runner, runner_sec, runner_sec_filings, sec_13dg, sec_client, sec_writer
from tests.scraper.test_joint_13d_signers import ACCESSION, CASCADE, DEERE, HEADER, INDEX, _Day

pytestmark = pytest.mark.integration

SID, SUBJECT, GATES = "sec-edgar", "0000315189", "0000902012"
TRUST = "Bill & Melinda Gates Foundation Trust"
FILED = {"form": ["SC 13D/A"], "filingDate": ["2022-07-22"], "accessionNumber": [ACCESSION], "primaryDocument": ["tm2221643d1_sc13da.htm"]}
RECORDS = {CASCADE: {"cik": CASCADE, "name": "CASCADE INVESTMENT, L.L.C.", "formerNames": [], "filings": {"recent": FILED, "files": []}},
           SUBJECT: {"cik": SUBJECT, "name": "DEERE & CO", "formerNames": []}}
THEIRS = f"https://www.sec.gov/Archives/edgar/data/1052192/000110465922082021/{ACCESSION}-index.htm"
OURS = THEIRS.replace("1052192", "315189")


def _text(url, *a, **k):
    for ending, page in (("-index-headers.htm", HEADER), (f"{ACCESSION}-index.htm", INDEX), ("sc13da.htm", DEERE)):
        if url.endswith(ending):
            return page
    raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url), response=httpx.Response(404))


@pytest.fixture
def edgar(it_db, monkeypatch):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    monkeypatch.setattr(sec_13dg, "date", _Day)
    monkeypatch.setattr("app.db.edge_filters.today", lambda: "2026-12-30")
    monkeypatch.setattr(sec_writer, "today", lambda: "2026-12-30")
    with patch.object(runner.settings, "SCRAPER_ENABLED", True), patch.object(runner.settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch.object(sec_client, "_get_text", side_effect=_text), \
         patch.object(sec_client, "_submissions", side_effect=lambda cik: RECORDS[str(cik).zfill(10)]), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), patch.object(sec_13dg, "_rights_changes", return_value=None), \
         patch.object(sec_writer, "_group_member_cik", side_effect={TRUST: "0001166559"}.get), \
         patch("app.scraper.sec_names.lists_exactly", return_value=None), \
         patch("app.scraper.sec_13f.fetch_affiliated_managers", return_value=[]):
        yield it_db


def _filers_list(**_):
    """The filer's holdings read on their own."""
    assert runner_sec_filings.run_sec_holdings(CASCADE)["total"] == 1


def _filers_scrape(**more):
    """The filer's own scrape, as the page asks for it."""
    from app.scraper.sec_holdings import fetch_filer_holdings
    joint: list = []
    holdings = fetch_filer_holdings(CASCADE, joint=joint)
    runner_sec._write_sec_edgar("Cascade", {"cik": CASCADE, "name": "CASCADE INVESTMENT, L.L.C.", "holdings": holdings,
                                            "joint_statements": joint, **more}, "US")


def _companys_scrape():
    """Deere's statements, as its own scrape reads them."""
    node = runner_sec.graph_writer._upsert_entity_by_name(name="DEERE & CO", entity_type="company", cik=SUBJECT, source_id=SID)
    entry = {"form_type": "SC 13D/A", "file_date": "2022-07-22", "accession": ACCESSION, "index_url": OURS}
    ownership_filings._write_ownership_filings(node, "DEERE & CO", sec_13dg.fetch_ownership_filings("DEERE & CO", SUBJECT, entries=[entry]), SID, [])


def _holders(it_db) -> list[tuple]:
    rows = it_db.run_command("MATCH (h)-[r:OWNS]->(e:Entity {sec_cik: $c}) RETURN labels(h)[0] AS l, h.sec_cik AS cik, r.stake_percent AS p, "
                             "r.bloc_percent AS b, r.shares AS n, r.source_url AS u", {"c": SUBJECT})
    return sorted((r["l"], r["cik"], r["p"], r["b"], r["n"], r["u"]) for r in rows)


def _parties(it_db) -> list[tuple]:
    rows = it_db.run_command("MATCH (m)-[r:MEMBER_OF]->(:VotingGroup) RETURN labels(m)[0] AS l, coalesce(m.full_name, m.name) AS n, r.until AS u")
    return sorted((r["l"], r["n"].casefold(), r["u"]) for r in rows)


OWN = ("Entity", CASCADE, 6.5, None, 19_771_964.0, THEIRS)
GROUP = ("VotingGroup", None, None, 7.8, 23_689_657.0, OURS)
PARTIES = [("Entity", TRUST.casefold(), None), ("Entity", "cascade investment, l.l.c.", None), ("Person", "william h. gates iii", None)]


@pytest.mark.parametrize("scrape", [_filers_list, _filers_scrape])
def test_the_filers_scrape_writes_who_signed_with_it(edgar, scrape):
    for _ in range(2):                                                          # and a second one finds all of it there
        scrape()
        assert _holders(edgar) == [OWN, GROUP]
        assert _parties(edgar) == PARTIES
    assert len(edgar.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")) == 1
    assert len(edgar.run_command("MATCH (p:Person) RETURN p.id AS id")) == 1


def test_the_company_shows_one_line_and_the_person_what_they_signed_for(edgar):
    _filers_list()
    [deere] = edgar.run_command("MATCH (e:Entity {sec_cik: $c}) RETURN e.id AS id", {"c": SUBJECT})
    [line] = get_full_profile(deere["id"])["owners"]
    assert (line["owner"]["type"], line["relationship"]["views"]["ownership"]["pct"]) == ("voting_group", 7.8)
    [gates] = edgar.run_command("MATCH (p:Person) RETURN p.id AS id")
    [group] = get_person_profile(gates["id"])["voting_groups"]
    assert [(h["entity"]["id"], h["relationship"]["views"]["ownership"]["pct"]) for h in group["holds"]] == [(deere["id"], 7.8)]


@pytest.mark.parametrize("first, then", [(_filers_list, _companys_scrape), (_companys_scrape, _filers_list)])
def test_whoever_is_read_first(edgar, first, then):
    first()
    then()
    assert _holders(edgar) == [OWN, GROUP] and _parties(edgar) == PARTIES


def test_a_statement_the_companys_side_has_written_is_not_read_again(edgar):
    """It was read there beside the other holders' statements, whose totals its count is judged by."""
    _companys_scrape()
    edgar.run_command("MATCH (:VotingGroup)-[r:OWNS]->(:Entity) SET r.bloc_percent = 8.7, r.filed_stake_percent = 7.8")
    with patch.object(sec_13dg, "fetch_ownership_filings") as read:
        _filers_list()
    assert not read.called
    assert [(h[0], h[2], h[3]) for h in _holders(edgar)] == [("Entity", 6.5, None), ("VotingGroup", None, 8.7)]


def test_the_share_of_the_whole_company_is_worked_out_for_the_group_too(edgar):
    """Both runners tell which companies another statement was written about (`company_share.mark_restated`)."""
    def told(scrape) -> list:
        with patch("app.scraper.company_share.mark_restated") as asked, \
             patch("app.scraper.runner_sec._work_out_shares", side_effect=lambda target, restated: asked(restated)):
            scrape()
        return asked.call_args.args[0]

    _filers_list()                             # its own line is there, and only the group's is new
    for scrape in (_filers_list, _filers_scrape):
        edgar.run_command("MATCH (g:VotingGroup) DETACH DELETE g")
        first = told(scrape)
        [deere] = edgar.run_command("MATCH (e:Entity {sec_cik: $c}) RETURN e.id AS id", {"c": SUBJECT})
        assert deere["id"] in first
        assert told(scrape) == []              # read once more: nothing new was written


def test_the_person_is_the_one_who_signed_elsewhere_by_number(edgar):
    """A typed cover gives no number. William H. Gates III has one in the structured statement on FEMSA, signed with
    Cascade as well: one name and a fellow party in common (`app.same_person`)."""
    from app.person_dedup import deduplicate_high_confidence
    _filers_list()
    edgar.run_command("CREATE (:Person {id: 'sec:0000902012', full_name: 'William H. Gates III', sec_cik: '0000902012'})")
    edgar.run_command("CREATE (:VotingGroup {id: 'femsa', name: 'Joint filing', type: 'voting_group', kind: 'joint_filing'})")
    edgar.run_command("MATCH (p:Person {id: 'sec:0000902012'}), (g:VotingGroup {id: 'femsa'}) CREATE (p)-[:MEMBER_OF {source_id: 'sec-edgar'}]->(g)")
    edgar.run_command("MATCH (e:Entity {sec_cik: $c}), (g:VotingGroup {id: 'femsa'}) CREATE (e)-[:MEMBER_OF {source_id: 'sec-edgar'}]->(g)", {"c": CASCADE})
    assert deduplicate_high_confidence(apply=True)["merged_count"] == 1
    assert [r["id"] for r in edgar.run_command("MATCH (p:Person) RETURN p.id AS id")] == ["sec:0000902012"]
    assert len(edgar.run_command("MATCH (:Person)-[:MEMBER_OF]->(g:VotingGroup) RETURN g.id AS id")) == 2


# ── the line of a filer that votes with others ──────────────────────────────

@pytest.mark.parametrize("statement, left", [(THEIRS, 1), (THEIRS.replace("22-082021", "20-000001").replace("22082021", "20000001"), 0), (None, 0)],
                         ids=["the same statement's", "an older one's", "nobody knows which"])
def test_the_filers_own_line_outlives_its_groups_only_of_one_statement(edgar, statement, left):
    """BRC's line says how many shares of AB InBev are its own; a scrape of AB InBev after BRC's took it away. As
    Cascade's would be, if its own percentage were not known."""
    _filers_list()
    edgar.run_command("MATCH (g:VotingGroup) DETACH DELETE g")
    edgar.run_command("MATCH (:Entity {sec_cik: $c})-[r:OWNS]->(:Entity) SET r.stake_percent = null, r.bloc_percent = 7.8, r.source_url = $u",
                      {"c": CASCADE, "u": statement})
    _companys_scrape()
    assert len(edgar.run_command("MATCH (:Entity {sec_cik: $c})-[r:OWNS]->(:Entity) RETURN r.shares AS n", {"c": CASCADE})) == left
    assert [h[0] for h in _holders(edgar)] == ["Entity"] * left + ["VotingGroup"]
