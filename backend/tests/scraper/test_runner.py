"""
Tests for runner.py — the Neo4j orchestration layer.

Strategy: mock both the database (db.get_session) and the external
scraper modules (sec_edgar.scrape_company, open_corporates.scrape_company).
This lets us verify that:
  - Permission guards work correctly
  - Node/edge upserts are called with the right data
  - Deduplication logic (name_normalized + name_credibility) is applied
  - run_scrape_all composes all three scrapers correctly
"""

import pytest
from unittest.mock import call, patch, MagicMock
from contextlib import contextmanager

# Import runner at module level (env vars are set in conftest.py before collection)
from app.scraper.runner import (run_scrape, run_scrape_all, _upsert_entity, _upsert_person, _upsert_owns,
                                _upsert_succession, _scrape_node, _upsert_role, _wikidata_url)
from app.scraper.runner_oc import _opencorporates_url
from app.scraper.sources import WIKIDATA_CREDIBILITY, SEC_EDGAR_CREDIBILITY, OPENCORPORATES_CREDIBILITY
from app.scraper.graph_writer import _upsert_entity_by_name
from app.scraper.names import _merge_aliases
from app.scraper.sec_writer import _upsert_role_sec
from app.scraper.runner_oc import run_scrape_open_corporates
from app.scraper.runner_sec import run_scrape_sec_edgar
from app.config import settings
from tests.scraper import filer_records


# ── Provenance URL helpers (pure) ──────────────────────────────────────────────

# Whole scrapes run here: their helpers that query through run_sql themselves
# (claims, stake history, seat rules, freshness stamp, stored-entity lookup)
# answer from a fake instead of localhost:2480 (findings item 52).
pytestmark = pytest.mark.usefixtures("fake_arcadedb")


@pytest.fixture(autouse=True)
def _the_stated_leis_are_the_items():
    """Whether an LEI is the item's (findings item 429) is asked before the
    lookups whose answers the tests here give in their order; it has its own
    tests in test_register_pointer.py and test_wikidata_anothers_lei_it.py."""
    with patch("app.scraper.register_pointer.described_company", return_value=None):
        yield


class TestProvenanceUrlHelpers:
    def test_wikidata_url_builds_qid_page(self):
        assert _wikidata_url("Q95") == "https://www.wikidata.org/wiki/Q95"

    def test_wikidata_url_none_when_missing(self):
        assert _wikidata_url(None) is None

    def test_opencorporates_url_builds_company_page(self):
        assert _opencorporates_url("gb", "01234567") == \
            "https://opencorporates.com/companies/gb/01234567"

    def test_opencorporates_url_none_when_incomplete(self):
        assert _opencorporates_url("gb", None) is None
        assert _opencorporates_url(None, "01234567") is None


# ── DB session mock factory ────────────────────────────────────────────────────

def _bearing_the_name(*companies):
    """The companies the graph answers with for the item's label
    (`register_pointer.companies_of_label` orders them); a mocked session has none."""
    fields = ("id", "name", "other_names", "country", "hq_country", "active", "wikidata_id",
              "lei_id", "sec_cik", "companies_house_id", "register_id")
    return patch("app.scraper.register_pointer._companies", return_value=[{**dict.fromkeys(fields), **c} for c in companies])


def _make_session_mock(single_returns=None):
    """
    Returns (context_manager, session_mock) for patching db.get_session.
    single_returns: list of values returned by successive .single() calls.
    """
    session = MagicMock()
    run_mock = MagicMock()
    session.run.return_value = run_mock

    if single_returns:
        run_mock.single.side_effect = single_returns
    else:
        run_mock.single.return_value = None  # default: no existing node

    @contextmanager
    def _ctx():
        yield session

    return _ctx, session


# ── Permission guard tests ─────────────────────────────────────────────────────

class TestPermissionGuards:
    """Each entry point raises PermissionError when master or source flag is off."""

    def test_run_scrape_requires_wikidata_flag(self):
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch.object(settings, "SCRAPER_WIKIDATA_ENABLED", False):
            with pytest.raises(PermissionError, match="SCRAPER_WIKIDATA_ENABLED"):
                run_scrape("Tesla")

    def test_run_scrape_sec_edgar_requires_master_flag(self):
        with patch.object(settings, "SCRAPER_ENABLED", False):
            with pytest.raises(PermissionError, match="SCRAPER_ENABLED"):
                run_scrape_sec_edgar("Tesla")

    def test_run_scrape_sec_edgar_requires_sec_edgar_flag(self):
        with patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False), \
             patch("app.scraper.sources.get_source_enabled", return_value=True):
            with pytest.raises(PermissionError, match="SEC EDGAR"):
                run_scrape_sec_edgar("Tesla")

    def test_run_scrape_sec_edgar_writes_inside_one_statement_per_run(self):
        """The write phase runs inside app.stake_history.one_statement_per_run, so a
        holder's 13D/G figure and then their Form 4 figure count as one statement."""
        events = []

        @contextmanager
        def fake_run():
            events.append("enter")
            yield
            events.append("exit")
        data = {"name": "Tesla, Inc.", "cik": "0001318605"}
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"), \
             patch("app.stake_history.one_statement_per_run", fake_run), \
             patch("app.scraper.runner_sec._write_sec_edgar",
                   side_effect=lambda *a: (events.append("write"), {"status": "ok"})[1]) as write, \
             patch("app.scraper.graph_writer._run_scoped_autodedup",
                   return_value={"entity_deduplication": {"merged_count": 0}}) as dedup:
            res = run_scrape_sec_edgar("Tesla, Inc.")
        assert res["status"] == "ok"
        # a standalone scrape opens its own scope — and closes it with the dedup
        # (stubbed: it reads the database through run_sql, findings item 52)
        dedup.assert_called_once()
        assert "entity_deduplication" in res
        assert events == ["enter", "write", "exit"]
        write.assert_called_once_with("Tesla, Inc.", data, "US")

    def test_run_scrape_oc_requires_master_flag(self):
        with patch.object(settings, "SCRAPER_ENABLED", False):
            with pytest.raises(PermissionError, match="SCRAPER_ENABLED"):
                run_scrape_open_corporates("Tesla")

    def test_run_scrape_oc_requires_oc_flag(self):
        with patch.object(settings, "SCRAPER_OPENCORPORATES_ENABLED", False), \
             patch("app.scraper.sources.get_source_enabled", return_value=True):
            with pytest.raises(PermissionError, match="OPENCORPORATES"):
                run_scrape_open_corporates("Tesla")

    def test_run_scrape_all_requires_master_flag(self):
        with patch.object(settings, "SCRAPER_ENABLED", False):
            with pytest.raises(PermissionError, match="SCRAPER_ENABLED"):
                run_scrape_all("Tesla")


# ── run_scrape_sec_edgar ───────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _no_claim_writes(monkeypatch):
    """The writers record a claim beside every edge through `run_sql`, which
    the session mock does not cover — so this mocked suite was quietly hitting
    a real ArcadeDB with the test credentials, the brute-force-lockout path."""
    import app.db.arcadedb as arcadedb
    monkeypatch.setattr(arcadedb, "run_sql", lambda *a, **kw: [])


class TestRunScrapeSecEdgar:
    """Happy-path and edge-case tests for run_scrape_sec_edgar."""

    SEC_DATA = {
        "cik":  "0001318605",
        "name": "Tesla, Inc.",
        "ownership_filings": [
            {
                "investor_name":  "BlackRock Inc.",
                "investor_cik":   "0001364742",
                "form_type":      "SC 13G",
                "file_date":      "2024-02-05",
                "ownership_type": "passive",
                "stake_percent":  None,
            }
        ],
        "executives": [
            {"name": "Elon Musk",       "role": "CEO"},
            {"name": "Zachary Kirkhorn", "role": "CFO"},
        ],
    }

    def test_returns_ok_status(self):
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=self.SEC_DATA):
            result = run_scrape_sec_edgar("Tesla")

        assert result["status"] == "ok"
        assert result["company"] == "Tesla"
        assert result["cik"] == "0001318605"

    def test_scraped_list_includes_target_investors_executives(self):
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=self.SEC_DATA):
            result = run_scrape_sec_edgar("Tesla")

        roles = {r["role"] for r in result["scraped"]}
        assert "target"   in roles
        assert "investor" in roles
        assert "CEO"      in roles
        assert "CFO"      in roles

    def test_total_matches_scraped_length(self):
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=self.SEC_DATA):
            result = run_scrape_sec_edgar("Tesla")

        assert result["total"] == len(result["scraped"])

    def test_no_results_when_scraper_returns_none(self):
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=None):
            result = run_scrape_sec_edgar("UnknownCorp")

        assert result["status"] == "no_results"
        assert result["total"] == 0

    def test_entity_investor_classified_as_entity(self):
        """BlackRock Inc. has a legal suffix → must become an Entity, not a Person."""
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=self.SEC_DATA):
            result = run_scrape_sec_edgar("Tesla")

        investors = [r for r in result["scraped"] if r.get("role") == "investor"]
        blackrock = next(r for r in investors if "BlackRock" in r["name"])
        assert blackrock["type"] == "entity"

    def _sec(self, data, **extra):
        """Patch the SEC scrape and every network lookup around it."""
        ctx, _ = _make_session_mock()
        return [patch("app.scraper.sources.get_source_enabled", return_value=True),
                patch("app.scraper.runner.db.get_session", ctx),
                patch("app.scraper.sec_edgar.scrape_company", return_value=data),
                patch("app.scraper.sec_insiders.fetch_departures",
                      **extra.get("departures", {"return_value": []}))]

    def test_a_form_3_date_reaches_the_role_edge(self):
        data = {**self.SEC_DATA,
                "executives": [{"name": "John Ternus", "role": "CEO", "since": "2026-09-01",
                                "person_cik": "0001"}]}
        role_calls = []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.sec_writer._upsert_role_sec",
                   side_effect=lambda *a, **kw: role_calls.append((a, kw))):
            run_scrape_sec_edgar("Tesla")
        assert len(role_calls) == 1 and role_calls[0][1]["since"] == "2026-09-01"

    def test_a_title_of_two_offices_is_two_seats_of_one_person(self):
        """Each with its own start; one line in the run's list, one holding (findings item 468)."""
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "President", "since": "2020-05-04", "person_cik": "0002",
                                "also": [{"role": "CEO", "since": "2023-01-01"}, {"role": "CFO", "since": None}],
                                "source_url": "https://www.sec.gov/f4", "document_type": "4", "shares_owned": 500.0}]}
        roles, owned = [], []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.graph_writer._upsert_person_by_name", return_value="p-jane"), \
             patch("app.scraper.sec_writer.stated_by_13dg", return_value=False), \
             patch("app.scraper.sec_writer._upsert_role_sec", side_effect=lambda *a, **kw: roles.append((a, kw))), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owned.append(kw["owner_id"])):
            result = run_scrape_sec_edgar("Tesla")
        assert [(a[0], a[2], kw["since"]) for a, kw in roles] == [
            ("p-jane", "President", "2020-05-04"), ("p-jane", "CEO", "2023-01-01"), ("p-jane", "CFO", None)]
        assert {(kw["source_url"], kw["filing_type"]) for _, kw in roles} == {("https://www.sec.gov/f4", "Form 4")}
        assert owned.count("p-jane") == 1
        assert [r["role"] for r in result["scraped"] if r["name"] == "Jane Doe"] == ["President, CEO, CFO", "insider owner"]

    def test_a_former_filing_ends_every_office_it_names(self):
        """The one on the graph is closed, the other written closed, with its own start (findings item 468)."""
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "President", "former": True, "until": "2026-03-31", "person_cik": "0002",
                                "since": "2020-05-04", "also": [{"role": "CEO", "since": "2023-01-01"}]}]}
        closed, roles = [], []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.runner_sec._find_person", return_value="p-jane"), \
             patch("app.scraper.sec_writer._upsert_role_sec", side_effect=lambda *a, **kw: roles.append((a, kw))), \
             patch("app.scraper.sec_writer._close_role_sec",
                   side_effect=lambda *a, **kw: closed.append((a[2], kw["role"])) or int(kw["role"] == "President")):
            result = run_scrape_sec_edgar("Tesla")
        assert closed == [("2026-03-31", "President"), ("2026-03-31", "CEO")]
        assert [(a[2], kw["since"], kw["until"]) for a, kw in roles] == [("CEO", "2023-01-01", "2026-03-31")]
        assert [r["role"] for r in result["scraped"] if r["name"] == "Jane Doe"] == ["former President, CEO"]

    def test_a_former_filing_closes_the_seat_and_creates_nobody(self):
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "CFO", "former": True,
                                "until": "2026-03-31", "person_cik": "0002",
                                "source_url": "https://www.sec.gov/f4"}]}
        closed, minted, roles = [], [], []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.runner_sec._find_person", return_value="p-jane"), \
             patch("app.scraper.graph_writer._upsert_person_by_name",
                   side_effect=lambda name, **kw: minted.append(name) or "p-x"), \
             patch("app.scraper.sec_writer._upsert_role_sec",
                   side_effect=lambda *a, **kw: roles.append(a)), \
             patch("app.scraper.sec_writer._close_role_sec",
                   side_effect=lambda *a, **kw: closed.append((a, kw)) or 1):
            result = run_scrape_sec_edgar("Tesla")
        assert closed and closed[0][0][0] == "p-jane" and closed[0][0][2] == "2026-03-31"
        assert closed[0][1]["role"] == "CFO"
        assert "Jane Doe" not in minted and roles == [], "a departure mints no one and opens no seat"
        assert any(r["role"] == "former CFO" for r in result["scraped"])

    def test_a_former_filing_for_an_unknown_person_writes_the_closed_seat(self):
        # findings item 74 (the user's option (a), 2026-11-07): a database built
        # after the departure gets the seat the person's own filings state,
        # closed — Verra Mobility's CFO was absent from the 11-07 rebuild
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "CFO", "former": True, "person_cik": "0002",
                                "until": "2026-03-31", "since": "2019-05-01",
                                "source_url": "https://www.sec.gov/f4", "source_date": "2026-04-02"}]}
        closed, minted, roles = [], [], []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.runner_sec._find_person", return_value=None), \
             patch("app.scraper.graph_writer._upsert_person_by_name",
                   side_effect=lambda name, **kw: minted.append((name, kw.get("sec_cik"))) or "p-jane"), \
             patch("app.scraper.sec_writer._upsert_role_sec",
                   side_effect=lambda *a, **kw: roles.append((a, kw))), \
             patch("app.scraper.sec_writer._close_role_sec",
                   side_effect=lambda *a, **kw: closed.append(a) or 1):
            result = run_scrape_sec_edgar("Tesla")
        assert closed == [] and minted == [("Jane Doe", "0002")]
        (args, kw), = roles
        assert args[:3] == ("p-jane", args[1], "CFO") and kw["since"] == "2019-05-01" and kw["until"] == "2026-03-31"
        assert any(r["role"] == "former CFO" for r in result["scraped"])

    def test_a_listed_person_without_an_open_seat_gets_it_closed_too(self):
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "CFO", "former": True, "person_cik": "0002",
                                "until": "2026-03-31"}]}
        minted, roles = [], []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.runner_sec._find_person", return_value="p-jane"), \
             patch("app.scraper.graph_writer._upsert_person_by_name",
                   side_effect=lambda name, **kw: minted.append(name) or "p-x"), \
             patch("app.scraper.sec_writer._upsert_role_sec",
                   side_effect=lambda *a, **kw: roles.append((a, kw))), \
             patch("app.scraper.sec_writer._close_role_sec", return_value=0):
            run_scrape_sec_edgar("Tesla")
        assert minted == [] and roles[0][0][0] == "p-jane" and roles[0][1]["until"] == "2026-03-31"

    def test_who_ticks_the_box_is_written_as_gone_and_what_they_held_is_kept(self):
        # findings item 472: no `former` — the form is an insider's like any other,
        # with "no longer subject to Section 16" ticked and so with an end
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "Director", "former": False, "left": True, "person_cik": "0002",
                                "until": "2026-03-31", "document_type": "4", "shares_owned": 500.0}]}
        closed, roles, owned = [], [], []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.runner_sec._find_person", return_value="p-jane"), \
             patch("app.scraper.sec_writer.stated_by_13dg", return_value=False), \
             patch("app.scraper.sec_writer._upsert_role_sec", side_effect=lambda *a, **kw: roles.append((a, kw))), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owned.append(kw)), \
             patch("app.scraper.sec_writer._close_role_sec",
                   side_effect=lambda *a, **kw: closed.append((a[0], a[2], kw.get("role"), kw["filing_type"])) or 0):
            result = run_scrape_sec_edgar("Tesla")
        assert closed == [("p-jane", "2026-03-31", "Director", "Form 4"), ("p-jane", "2026-03-31", None, "Form 4")]
        assert [(a[0], kw["until"]) for a, kw in roles] == [("p-jane", "2026-03-31")]
        assert [o["shares"] for o in owned if o["owner_id"] == "p-jane"] == [500.0]
        assert [r["role"] for r in result["scraped"] if r["name"] == "Jane Doe"] == ["former Director", "insider owner"]

    def test_a_former_filing_without_a_date_writes_nothing(self):
        data = {**self.SEC_DATA,
                "executives": [{"name": "Jane Doe", "role": "CFO", "former": True, "until": None}]}
        roles = []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch("app.scraper.runner_sec._find_person", return_value=None), \
             patch("app.scraper.sec_writer._upsert_role_sec", side_effect=lambda *a, **kw: roles.append(a)):
            run_scrape_sec_edgar("Tesla")
        assert roles == []

    def test_8k_departures_are_looked_up_for_the_listed_people_and_close_their_seats(self):
        asked, closed = [], []

        def fake_departures(cik, names, **kw):
            asked.append((cik, sorted(names)))
            return [{"name": "Elon Musk", "until": "2026-09-01", "role": "CEO",
                     "source_url": "https://www.sec.gov/8k", "source_date": "2026-09-02",
                     "newer": ("https://www.sec.gov/later", "https://www.sec.gov/8k"),
                     "later": ("https://www.sec.gov/form4",), "keeps": ("Chairman",), "read_by_model": "claude-opus-5-6"}]
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=self.SEC_DATA), \
             patch("app.scraper.sec_insiders.fetch_departures", side_effect=fake_departures), \
             patch("app.scraper.graph_writer._upsert_person_by_name",
                   side_effect=lambda name, **kw: "p-" + name.split()[-1].lower()), \
             patch("app.scraper.sec_writer._upsert_role_sec", return_value=None), \
             patch("app.scraper.sec_writer._close_role_sec",
                   side_effect=lambda *a, **kw: closed.append((a, kw)) or 1):
            result = run_scrape_sec_edgar("Tesla")
        assert asked == [("0001318605", ["Elon Musk", "Zachary Kirkhorn"])], \
            "only the people we list are looked for"
        assert closed == [(("p-musk", closed[0][0][1], "2026-09-01"),
                           {"role": "CEO", "source_id": closed[0][1]["source_id"],
                            "source_url": "https://www.sec.gov/8k", "source_date": "2026-09-02",
                            # the record that stated it, and that the departure
                            # was read out of Item 5.02's sentences
                            "filing_type": "8-K", "read_from": "narrative",
                            # and by whom, where it was not our own reader
                            "read_by_model": "claude-opus-5-6",
                            # what an end they announced is not moved by
                            "newer": ("https://www.sec.gov/later", "https://www.sec.gov/8k"),
                            # a seat that cites one of these is held after it
                            "later": ("https://www.sec.gov/form4",),
                            # what the person goes on in, by the statement's own words
                            "keeps": ("Chairman",)})]
        assert any(r["role"] == "departed CEO" for r in result["scraped"])

    def test_person_investor_classified_as_person(self):
        """Elon Musk (individual) appearing in SC 13G must become a Person node."""
        data = {
            **self.SEC_DATA,
            "ownership_filings": [
                {"investor_name": "Elon Musk", "investor_cik": "0001494730",
                 "form_type": "SC 13G", "file_date": "2024-01-01",
                 "ownership_type": "passive", "stake_percent": None}
            ],
            "executives": [],
        }
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data):
            result = run_scrape_sec_edgar("Tesla")

        investors = [r for r in result["scraped"] if r.get("role") == "investor"]
        assert investors[0]["type"] == "person"


# ── run_scrape_open_corporates ─────────────────────────────────────────────────

class TestRunScrapeOpenCorporates:
    OC_DATA = {
        "name":              "Tesla, Inc.",
        "jurisdiction_code": "us_de",
        "company_number":    "4554982",
        "registered_address": {"street": "1 Tesla Road", "city": "Austin",
                                "country": "United States", "zip": "78725"},
        "incorporation_date": "2003-07-01",
        "company_type":       "DOMESTIC STOCK COMPANY",
        "status":             "Active",
        "officers": [
            {"name": "Elon Musk", "role": "CEO",
             "start_date": "2008-10-01", "end_date": None},
        ],
    }

    def test_returns_ok_with_location_and_person(self):
        ctx, _ = _make_session_mock()
        # `geocode_address` is stubbed because the scrape geocodes the registered
        # address it has just written: a live Nominatim request, to a rate-limited
        # public service, from a test about OpenCorporates. The geocoder has its
        # own tests.
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner_oc.geocode_address", return_value=None), \
             patch("app.scraper.open_corporates.scrape_company", return_value=self.OC_DATA):
            result = run_scrape_open_corporates("Tesla")

        assert result["status"] == "ok"
        assert result["jurisdiction_code"] == "us_de"
        types = {r["type"] for r in result["scraped"]}
        assert "location" in types
        assert "person"   in types

    def test_no_results_when_not_found(self):
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.open_corporates.scrape_company", return_value=None):
            result = run_scrape_open_corporates("NonExistentXYZ")

        assert result["status"] == "no_results"

    def test_empty_address_skips_location(self):
        data = {**self.OC_DATA, "registered_address": {}, "officers": []}
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.open_corporates.scrape_company", return_value=data):
            result = run_scrape_open_corporates("Tesla")

        types = [r["type"] for r in result["scraped"]]
        assert "location" not in types


# ── run_scrape_all ─────────────────────────────────────────────────────────────

class TestRunScrapeAll:
    """run_scrape_all composes all three scrapers and reports disabled ones."""

    def _wd_result(self):
        return {"status": "ok", "query": "Tesla", "total": 3, "scraped": []}

    def _sec_result(self):
        return {"status": "ok", "company": "Tesla", "total": 19, "scraped": []}

    def _oc_result(self):
        return {"status": "ok", "company": "Tesla", "total": 5, "scraped": []}

    def test_all_enabled_runs_all_three(self):
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.run_scrape",                 return_value=self._wd_result()), \
             patch("app.scraper.runner_sec.run_scrape_sec_edgar",       return_value=self._sec_result()), \
             patch("app.scraper.runner_oc.run_scrape_open_corporates", return_value=self._oc_result()):
            result = run_scrape_all("Tesla", depth=1)

        assert result["status"] == "ok"
        assert result["results"]["wikidata"]["status"]        == "ok"
        assert result["results"]["sec_edgar"]["status"]       == "ok"
        assert result["results"]["open_corporates"]["status"] == "ok"

    def test_disabled_source_reports_disabled(self):
        with patch("app.scraper.sources.get_source_enabled", return_value=False), \
             patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", False), \
             patch.object(settings, "SCRAPER_OPENCORPORATES_ENABLED", False), \
             patch("app.scraper.runner.run_scrape", return_value=self._wd_result()):
            result = run_scrape_all("Tesla", depth=1)

        assert result["results"]["sec_edgar"]["status"]       == "disabled"
        assert result["results"]["open_corporates"]["status"] == "disabled"

    def test_wikidata_flag_off_reports_disabled(self):
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch.object(settings, "SCRAPER_WIKIDATA_ENABLED", False), \
             patch("app.scraper.runner_sec.run_scrape_sec_edgar",       return_value=self._sec_result()), \
             patch("app.scraper.runner_oc.run_scrape_open_corporates", return_value=self._oc_result()):
            result = run_scrape_all("Tesla", depth=1)

        assert result["results"]["wikidata"]["status"] == "disabled"
        assert result["results"]["sec_edgar"]["status"] == "ok"

    def test_scraper_error_does_not_abort_others(self):
        """An exception in one scraper must not prevent the rest from running."""
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.run_scrape", side_effect=RuntimeError("wikidata down")), \
             patch("app.scraper.runner_sec.run_scrape_sec_edgar",       return_value=self._sec_result()), \
             patch("app.scraper.runner_oc.run_scrape_open_corporates", return_value=self._oc_result()):
            result = run_scrape_all("Tesla", depth=1)

        assert result["results"]["wikidata"]["status"]        == "error"
        assert result["results"]["sec_edgar"]["status"]       == "ok"
        assert result["results"]["open_corporates"]["status"] == "ok"

    def _sec_filer(self, asked=()):
        return {**self._sec_result(), "cik": "0001652044", "entity_id": "sec:0001652044", "seats_asked": list(asked)}

    def test_the_sec_seat_holders_pass_runs_once_more_for_seats_a_later_source_wrote(self):
        """findings item 67: the registers run first, so the SEC part met none of
        Wikidata's officers; their Form 4s and departures are asked at the end."""
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner_sec.seat_holders_without_holdings", return_value=frozenset({"wd:Q92764"})), \
             patch("app.scraper.runner_sec._node_id_now", side_effect=lambda eid: eid), \
             patch("app.scraper.runner.run_scrape",                 return_value=self._wd_result()), \
             patch("app.scraper.runner_sec.run_scrape_sec_edgar",       return_value=self._sec_filer()), \
             patch("app.scraper.runner_oc.run_scrape_open_corporates", return_value=self._oc_result()), \
             patch("app.scraper.runner_sec.run_sec_seat_holders", return_value={"status": "ok", "total": 1}) as rerun:
            result = run_scrape_all("Alphabet", depth=1)
        rerun.assert_called_once_with("sec:0001652044", "0001652044", "Tesla")
        assert result["results"]["sec_edgar"]["seats_rerun"] == {"status": "ok", "total": 1}
        assert result["results"]["sec_edgar"]["status"] == "ok"

    def test_seats_the_sec_run_looked_up_mean_no_second_pass(self):
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner_sec.seat_holders_without_holdings", return_value=frozenset({"wd:Q92764"})), \
             patch("app.scraper.runner_sec._node_id_now", side_effect=lambda eid: eid), \
             patch("app.scraper.runner.run_scrape",                 return_value=self._wd_result()), \
             patch("app.scraper.runner_sec.run_scrape_sec_edgar",       return_value=self._sec_filer(["wd:Q92764"])), \
             patch("app.scraper.runner_oc.run_scrape_open_corporates", return_value=self._oc_result()), \
             patch("app.scraper.runner_sec.run_sec_seat_holders") as rerun:
            result = run_scrape_all("Alphabet", depth=1)
        rerun.assert_not_called()
        assert "seats_rerun" not in result["results"]["sec_edgar"]


class TestSeatRerunTarget:
    """`seat_rerun_target`: a second seat-holders pass only for a filer the SEC
    run wrote, when the filer has seat holders without a holding the run did
    not look up (item 67)."""
    SEC = {"status": "ok", "cik": "0001652044", "entity_id": "sec:0001652044", "seats_asked": ["wd:Q1"]}

    def test_new_seats_after_a_filer_run(self):
        from app.scraper.runner_sec import seat_rerun_target
        with patch("app.scraper.runner_sec.seat_holders_without_holdings", return_value=frozenset({"wd:Q1", "wd:Q2"})), \
             patch("app.scraper.runner_sec._node_id_now", side_effect=lambda eid: eid):
            assert seat_rerun_target(self.SEC) == "sec:0001652044"
            assert seat_rerun_target({**self.SEC, "seats_asked": ["wd:Q1", "wd:Q2"]}) is None
            assert seat_rerun_target({**self.SEC, "status": "partial", "seats_asked": []}) == "sec:0001652044"

    def test_nothing_without_a_filer_a_cik_or_the_seats_asked(self):
        from app.scraper.runner_sec import seat_rerun_target
        with patch("app.scraper.runner_sec.seat_holders_without_holdings", return_value=frozenset({"wd:Q1", "wd:Q2"})) as seats:
            assert seat_rerun_target({**self.SEC, "status": "no_results"}) is None
            assert seat_rerun_target({**self.SEC, "cik": None}) is None
            assert seat_rerun_target({**self.SEC, "entity_id": None}) is None
            assert seat_rerun_target({k: v for k, v in self.SEC.items() if k != "seats_asked"}) is None   # an older shape
            assert seat_rerun_target(None) is None
            assert seat_rerun_target({"status": "disabled"}) is None
        seats.assert_not_called()

    def test_the_seats_are_read_under_the_id_the_filer_has_now(self):
        """findings item 67 b: a later source re-keyed sec:{CIK} to lei:{LEI}."""
        from app.scraper.runner_sec import seat_rerun_target
        seats = {"lei:9DJT3UXIJIZJI4WXO774": frozenset({"wd:Q1", "wd:Q109659430"})}
        with patch("app.scraper.runner_sec.seat_holders_without_holdings", side_effect=lambda eid: seats.get(eid, frozenset())), \
             patch("app.scraper.runner_sec._node_id_now", return_value="lei:9DJT3UXIJIZJI4WXO774") as now:
            assert seat_rerun_target({**self.SEC, "entity_id": "sec:0000070858"}) == "lei:9DJT3UXIJIZJI4WXO774"
        now.assert_called_once_with("sec:0000070858")


# ── Deduplication logic ────────────────────────────────────────────────────────

class TestNameCredibility:
    """
    name_credibility determines which source wins the name field.
    SEC EDGAR (98) beats OpenCorporates (85) beats Wikidata (80).
    """

    def test_credibility_constants_are_ordered(self):
        # SEC EDGAR filings are legally mandated → highest authority
        assert SEC_EDGAR_CREDIBILITY > OPENCORPORATES_CREDIBILITY > WIKIDATA_CREDIBILITY

    def test_higher_credibility_wins_name(self):
        """
        Simulates the Cypher CASE expression logic in _upsert_entity_by_name.
        Only updates the name if incoming credibility >= stored credibility.
        """
        def _winning_name(stored_name, stored_cred, incoming_name, incoming_cred):
            if stored_cred <= incoming_cred:
                return incoming_name
            return stored_name

        # Wikidata sets "Tesla" (cred 80), then SEC EDGAR sets "Tesla, Inc." (cred 98)
        assert _winning_name("Tesla", 80, "Tesla, Inc.", 98) == "Tesla, Inc."

        # Once SEC EDGAR has set the name (98), Wikidata (80) cannot overwrite it
        assert _winning_name("Tesla, Inc.", 98, "Tesla", 80) == "Tesla, Inc."

        # OpenCorporates (85) cannot overwrite SEC EDGAR (98) either
        assert _winning_name("Tesla, Inc.", 98, "TESLA INC", 85) == "Tesla, Inc."


# ── run_scrape (Wikidata) ─────────────────────────────────────────────────────

class TestRunScrapeWikidata:
    SEARCH_RESULT = [{"id": "Q380", "label": "Apple Inc.", "description": "tech co"}]
    COMPANY_DATA  = {
        "qid":         "Q380",
        "name":        "Apple Inc.",
        "description": "American technology company",
        "instances":   ["Q4830453"],
        "country":     "US",
        "founded":     1976,
        "revenue":     394328000000.0,
        "subsidiaries": [],
        "parents":     [],
        "ceos":        [],
    }

    @pytest.fixture(autouse=True)
    def _offline(self):
        """`run_scrape` asks Wikidata to classify each search hit before choosing
        one. These tests stub the search and the company data but not that, so
        every one of them was making a live API call — several seconds each, and
        eventually a CI timeout on an unrelated branch.

        Class-level rather than per-test: the dependency belongs to `run_scrape`,
        so every test here has it, and the next one added would inherit the hole."""
        with patch("app.scraper.runner.pick_candidate",
                   side_effect=lambda results, kind: results[0]["id"] if results else None), \
             patch("app.scraper.runner_sec._stored_entity", return_value=None):    # no node: the name search
            yield

    def test_the_node_held_item_is_scraped_without_a_name_search(self):
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner._stored_wikidata_item", return_value="Q744149") as by_id, \
             patch("app.scraper.runner.search_entity") as by_name, \
             patch("app.scraper.runner._scrape_node") as scrape, \
             patch("app.scraper.graph_writer._ensure_source", return_value="src-1"):
            result = run_scrape("Wells Fargo & Company/Mn", depth=1)
        by_id.assert_called_once_with("Wells Fargo & Company/Mn", None)
        by_name.assert_not_called()
        assert scrape.call_args.args[0] == "Q744149"
        assert result["wikidata_id"] == "Q744149"

    def test_an_id_lookup_wikidata_refused_fails_the_scrape_and_asks_no_name(self):
        """Findings item 302: the node holds a CIK, Wikidata is too busy to say
        which item states it — the scrape fails (and is retried), the name is
        not searched: it found another company's item for TSMC."""
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner_sec._stored_entity", return_value={"id": "lei:X", "sec_cik": "0001046179"}), \
             patch("app.scraper.runner.search_by_statement", side_effect=RuntimeError("Search is currently too busy")), \
             patch("app.scraper.runner.search_entity") as by_name, \
             patch("app.scraper.runner._item_by_plain_name") as plain, \
             patch("app.scraper.runner._scrape_node") as scrape:
            with pytest.raises(RuntimeError, match="too busy"):
                run_scrape("Taiwan Semiconductor Manufacturing Co Ltd", depth=1)
        by_name.assert_not_called()
        plain.assert_not_called()
        scrape.assert_not_called()

    def _ctx(self):
        return _make_session_mock()[0]

    def test_raises_when_scraper_disabled(self):
        with patch.object(settings, "SCRAPER_ENABLED", False):
            with pytest.raises(PermissionError, match="SCRAPER_ENABLED"):
                run_scrape("Apple")

    def test_raises_when_wikidata_source_disabled(self):
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=False):
            with pytest.raises(PermissionError, match="[Ww]ikidata"):
                run_scrape("Apple")

    def test_returns_no_results_when_search_empty(self):
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=[]):
            result = run_scrape("NoSuchCompany")
        assert result["status"] == "no_results"
        assert result["total"] == 0

    def test_returns_ok_with_scraped_entity(self):
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner.fetch_company_data", return_value=self.COMPANY_DATA), \
             patch("app.scraper.runner.db.get_session", self._ctx()):
            result = run_scrape("Apple", depth=1)
        assert result["status"] == "ok"
        assert result["wikidata_id"] == "Q380"
        assert result["total"] >= 1
        assert any(e["qid"] == "Q380" for e in result["scraped"])

    def test_depth_is_capped_at_3(self):
        scraped_calls = []
        def fake_scrape_node(qid, depth, *a, **kw):
            scraped_calls.append(depth)
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner._scrape_node", side_effect=fake_scrape_node), \
             patch("app.scraper.graph_writer._ensure_source", return_value="src-1"):
            run_scrape("Apple", depth=99)
        assert scraped_calls[0] == 3

    def test_an_identified_subsidiary_is_written_as_an_owns_edge(self):
        # It carries an LEI, so the node-hygiene rule lets it through.
        data_with_sub = {
            **self.COMPANY_DATA,
            "subsidiaries": [{"qid": "Q312", "name": "Apple Records", "instances": [],
                              "lei": "SUB0000000000000APPL"}],
        }
        owns_calls = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner.fetch_company_data", return_value=data_with_sub), \
             patch("app.scraper.runner.db.get_session", self._ctx()), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value="lei:SUB0000000000000APPL") as reg, \
             patch("app.scraper.runner._upsert_owns",
                   side_effect=lambda *a, **kw: owns_calls.append(a)):
            run_scrape("Apple", depth=1)
        assert len(owns_calls) >= 1
        # the register writes the subsidiary Wikidata points at
        assert any(c.args[:2] == (["SUB0000000000000APPL"], []) for c in reg.call_args_list)

    def test_an_unidentified_subsidiary_is_skipped_not_minted(self):
        # No LEI/CIK and no existing node (mock .single() → None): creating it
        # would mint an unidentifiable orphan — the depth-2 litter this rule
        # exists to stop.
        data_with_sub = {
            **self.COMPANY_DATA,
            "subsidiaries": [{"qid": "Q999", "name": "Some Subsidiary Ltd", "instances": []}],
        }
        owns_calls = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner.fetch_company_data", return_value=data_with_sub), \
             patch("app.scraper.runner.db.get_session", self._ctx()), \
             patch("app.scraper.runner._upsert_owns",
                   side_effect=lambda *a, **kw: owns_calls.append(a)):
            result = run_scrape("Apple", depth=1)
        assert owns_calls == []
        assert result["skipped_unidentified"] == 1

    def test_a_figure_is_handed_on_with_its_currency_and_its_year(self):
        figures = {"revenue": 3.3e14, "revenue_currency": "KRW", "revenue_as_of": 2025, "employees": 12, "employees_as_of": 2024}
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner.fetch_company_data", return_value={**self.COMPANY_DATA, **figures}), \
             patch("app.scraper.runner.db.get_session", self._ctx()), \
             patch("app.scraper.runner._upsert_entity", return_value="wd:Q380") as write:
            run_scrape("Apple", depth=1)
        assert {k: write.call_args.kwargs[k] for k in figures} == figures

    def test_ceos_are_written_as_has_role_edges(self):
        data_with_ceo = {
            **self.COMPANY_DATA,
            "ceos": [{"qid": "Q88", "label": "Tim Cook",
                      "nationality": "US", "description": "",
                      "since": "2011-08-24", "until": None}],
        }
        role_calls = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner.fetch_company_data", return_value=data_with_ceo), \
             patch("app.scraper.runner.db.get_session", self._ctx()), \
             patch("app.scraper.runner._upsert_role",
                   side_effect=lambda *a, **kw: role_calls.append(a)):
            run_scrape("Apple", depth=1)
        assert len(role_calls) >= 1

    def test_non_human_officer_is_skipped(self):
        # a company wrongly listed as a subsidiary's "founder" (is_human False)
        # must NOT be created as a Person / HAS_ROLE.
        data = {
            **self.COMPANY_DATA,
            "officers": [
                {"qid": "Q312", "label": "Apple Inc.", "role": "Founder", "is_human": False},
                {"qid": "Q19837", "label": "Steve Jobs", "role": "Founder", "is_human": True},
            ],
        }
        person_calls = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.search_entity", return_value=self.SEARCH_RESULT), \
             patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner.db.get_session", self._ctx()), \
             patch("app.scraper.runner._upsert_role", side_effect=lambda *a, **kw: None), \
             patch("app.scraper.runner._upsert_person",
                   side_effect=lambda **kw: person_calls.append(kw["full_name"]) or "pid"):
            run_scrape("Apple", depth=1)
        assert "Steve Jobs" in person_calls
        assert "Apple Inc." not in person_calls      # the company was skipped


# ── Wikidata DB helpers ───────────────────────────────────────────────────────

class TestUpsertEntity:
    def test_creates_new_entity_when_not_found(self):
        ctx, session = _make_session_mock()   # all lookups miss
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_entity("Acme", 2000, None, None, "Q1")
        # 3 sequential indexed resolution lookups (wikidata_id/name/name_normalized)
        # all miss, then CREATE
        assert session.run.call_count == 4

    def test_updates_existing_entity_when_found(self):
        ctx, session = _make_session_mock(single_returns=[{"id": "existing-uuid"}, {"lei_id": None, "sec_cik": None}, {"name": "Old Name", "cred": 0, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx):
            eid = _upsert_entity("Acme", 2000, None, None, "Q1")
        assert eid == "existing-uuid"
        # run called four times: MATCH, the register ids read, the winner-name read, then SET
        assert session.run.call_count == 4

    def test_returns_string_id(self):
        ctx, _ = _make_session_mock()   # all lookups miss → creates a new node
        with patch("app.scraper.runner.db.get_session", ctx):
            eid = _upsert_entity("Acme", None, None, None, "Q1")
        assert isinstance(eid, str) and len(eid) > 0

    def test_sets_search_text_on_create(self):
        # search_text (name + description + aliases) must be written so the
        # scraped entity enters the FULL_TEXT /search index.
        ctx, session = _make_session_mock()   # miss → CREATE
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_entity("Acme Corp", None, None, "A widget maker",
                           "Q1", aliases=["Acme", "ACME Inc"])
        create = session.run.call_args_list[-1]
        assert "search_text: $search_text" in create.args[0]
        assert create.kwargs["search_text"] == "Acme Corp A widget maker Acme ACME Inc"

    def test_sets_search_text_on_update(self):
        ctx, session = _make_session_mock(single_returns=[{"id": "e1"}, {"lei_id": None, "sec_cik": None}, {"name": "Old Name", "cred": 0, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_entity("Acme", None, None, None, "Q1")
        upd = session.run.call_args_list[-1]
        assert "e.search_text     = $search_text" in upd.args[0]
        assert upd.kwargs["search_text"] == "Acme Old Name"          # the name it replaces stays findable
        assert upd.kwargs["aliases"] == ["Old Name"]

    def test_a_name_that_is_not_taken_becomes_an_alias(self):
        """Wikidata's label was in the text alone, and the next writer lost it (findings item 411)."""
        held = {"name": "鸿海精密工业股份有限公司", "cred": 92, "aliases": ["Hon Hai"], "other_names": ["Hon Hai Precision"],
                "registration_number": "04541302", "description": "old words"}
        ctx, session = _make_session_mock(single_returns=[{"id": "e1"}, {"lei_id": None, "sec_cik": None}, held])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_entity("Foxconn", None, None, "a maker", "Q1", aliases=["Hon Hai", "Foxconn Group"], credibility_score=60)
        upd = session.run.call_args_list[-1].kwargs
        assert upd["aliases"] == ["Hon Hai", "Foxconn", "Foxconn Group"]
        assert upd["search_text"] == "鸿海精密工业股份有限公司 a maker Hon Hai Foxconn Foxconn Group Hon Hai Precision 04541302"
        assert upd["name_norm"] == "鸿海精密工业股份有限公司"


class TestUpsertPerson:
    def test_creates_new_person_when_not_found(self):
        ctx, session = _make_session_mock()   # all lookups miss
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person("Tim Cook", "US", "Apple CEO", "Q88")
        # the lookup by the item misses, then CREATE
        assert session.run.call_count == 2

    def test_returns_existing_id_and_backfills_without_create(self):
        ctx, session = _make_session_mock(single_returns=[{"id": "person-uuid"}])
        with patch("app.scraper.runner.db.get_session", ctx):
            pid = _upsert_person("Tim Cook", "US", "", "Q88")
        assert pid == "person-uuid"
        # MATCH + a detail backfill, but no CREATE (person already exists).
        assert session.run.call_count == 2
        backfill_cypher = session.run.call_args_list[1].args[0]
        assert "SET p.birth_date" in backfill_cypher
        assert "CREATE" not in backfill_cypher

    def test_a_namesake_is_not_taken(self):
        """findings item 276: the item and nothing else. Whoever bears the name
        already — a filer of the SEC's, a stranger of the UK register — is the
        duplicate check's to judge; Wikidata's person gets an entry."""
        ctx, session = _make_session_mock(single_returns=[None, {"id": "sec:0001295032"}])
        with patch("app.scraper.runner.db.get_session", ctx):
            pid = _upsert_person("Sergey Brin", None, None, "Q92764", aliases=["Sergey Mikhailovich Brin"])
        assert pid == "wd:Q92764"
        assert [c.args[0].split()[0] for c in session.run.call_args_list] == ["MATCH", "CREATE"]


class TestUpsertOwns:
    def test_creates_edge_when_not_exists(self):
        ctx, session = _make_session_mock(single_returns=[None])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_owns("owner-id", "owned-id", "src-1")
        assert session.run.call_count == 2

    def test_refreshes_and_backfills_when_edge_exists(self):
        ctx, session = _make_session_mock(single_returns=[{"r": {}}])   # an existing edge
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_owns("owner-id", "owned-id", "src-1",
                         source_url="https://www.wikidata.org/wiki/Q2283")
        # EXISTS check + a refresh, but no CREATE
        assert session.run.call_count == 2
        second_cypher = session.run.call_args_list[1].args[0]
        assert "SET r.last_scraped_at" in second_cypher
        assert "CREATE" not in second_cypher
        # Re-scrape backfills the specific record URL onto the existing edge
        assert "r.source_url" in second_cypher and "COALESCE" in second_cypher
        assert session.run.call_args_list[1].kwargs.get("surl") == \
            "https://www.wikidata.org/wiki/Q2283"


class TestUpsertRole:
    def test_creates_role_edge_when_not_exists(self):
        # Two statements for a role that is genuinely new: ONE fetch of the
        # pair's existing roles (matched canonically in Python — synonym and
        # adoption checks share it), then the CREATE.
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_role("p-id", "e-id", "CEO", "src-1", since="2011-08-24")
        assert session.run.call_count == 2
        assert "CREATE" in session.run.call_args_list[1].args[0]

    def test_an_undated_role_needs_no_adoption_lookup(self):
        ctx, session = _make_session_mock(single_returns=[None])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_role("p-id", "e-id", "CEO", "src-1")
        assert session.run.call_count == 2          # match, then CREATE

    def test_refreshes_and_backfills_when_same_role_and_since_exists(self):
        ctx, session = _make_session_mock()
        session.run.return_value.__iter__.return_value = iter(
            [{"role": "CEO", "since": "2011-08-24", "until": None, "cred": 80}])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_role("p-id", "e-id", "CEO", "src-1", since="2011-08-24",
                         source_url="https://www.wikidata.org/wiki/Q2283")
        # EXISTS check + a refresh, but no CREATE
        assert session.run.call_count == 2
        second_cypher = session.run.call_args_list[1].args[0]
        assert "SET r.last_scraped_at" in second_cypher
        assert "CREATE" not in second_cypher
        # Re-scrape backfills the specific record URL onto the existing edge
        assert "r.source_url" in second_cypher and "COALESCE" in second_cypher


class TestUpsertRoleSec:
    FORM4 = "https://www.sec.gov/Archives/edgar/data/789019/0001/form4.xml"

    def test_creates_role_with_form4_provenance(self):
        ctx, session = _make_session_mock(single_returns=[None])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_role_sec("p-id", "e-id", "Director", "sec-1",
                             source_url=self.FORM4, source_date="2024-02-13")
        assert session.run.call_count == 2
        create_cypher = session.run.call_args_list[1].args[0]
        create_kwargs = session.run.call_args_list[1].kwargs
        assert "CREATE" in create_cypher
        assert create_kwargs.get("surl") == self.FORM4
        assert create_kwargs.get("sdate") == "2024-02-13"

    def test_backfills_form4_provenance_when_role_exists(self):
        ctx, session = _make_session_mock()
        session.run.return_value.__iter__.return_value = iter(
            [{"role": "Director", "since": None, "until": None, "cred": 98}])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_role_sec("p-id", "e-id", "Director", "sec-1",
                             source_url=self.FORM4, source_date="2024-02-13")
        assert session.run.call_count == 2  # EXISTS check + backfill, no CREATE
        second_cypher = session.run.call_args_list[1].args[0]
        assert "SET r.last_scraped_at" in second_cypher
        assert "CREATE" not in second_cypher
        assert "r.source_url" in second_cypher and "COALESCE" in second_cypher
        assert session.run.call_args_list[1].kwargs.get("surl") == self.FORM4


# ── _upsert_person: person detail (birth/death/aliases/nationalities) ──────────

class TestUpsertPersonDetail:
    def _create_call(self, session):
        return next(c for c in session.run.call_args_list
                    if "CREATE (p:Person" in c.args[0])

    def _backfill_call(self, session):
        return next(c for c in session.run.call_args_list
                    if "SET p.birth_date" in c.args[0])

    def test_create_stores_birth_death_aliases_nationalities(self):
        ctx, session = _make_session_mock()  # no existing person
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person(
                "Elon Musk", nationality=None, description=None,
                wikidata_id="Q317521",
                birth_date="1971-06-28", death_date=None, birth_place="Pretoria",
                aliases=["Elon"], nationalities=["US", "CA"],
                image_url="https://upload.wikimedia.org/wikipedia/commons/thumb/x/xy/Elon.jpg/250px-Elon.jpg",
                wikipedia_url="https://en.wikipedia.org/wiki/Elon_Musk",
            )
        create = self._create_call(session)
        assert create.kwargs["bdate"] == "1971-06-28"
        assert create.kwargs["bplace"] == "Pretoria"
        assert create.kwargs["image"].endswith("/250px-Elon.jpg")
        assert "image_url: $image" in create.args[0]
        assert create.kwargs["wikipedia"] == "https://en.wikipedia.org/wiki/Elon_Musk"
        assert "wikipedia_url: $wikipedia" in create.args[0]
        assert create.kwargs["aliases"] == ["Elon"]
        assert create.kwargs["nats"] == ["US", "CA"]
        # one field: the scalar twin is neither written nor derived (2026-10-25)
        assert "nat" not in create.kwargs and "nationality" not in create.args[0]
        assert create.kwargs["desc"] is None          # absent, never '' (2026-10-25)

    def test_a_dissolution_date_marks_the_entity_inactive_and_closes_what_it_held(self):
        """app.dissolution: the Wikidata writer is the one that learns the day."""
        ended = []
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner.end_at_dissolution", side_effect=lambda eid, **k: ended.append(eid)):
            eid = _upsert_entity("Gone Corp", None, None, None, "Q9",
                                 source_id="wikidata", dissolved_on="2023-03-15")
        create = next(c for c in session.run.call_args_list if "CREATE (e:Entity" in c.args[0])
        assert create.kwargs["dissolved_on"] == "2023-03-15" and create.kwargs["active"] is False
        assert "dissolved_on: $dissolved_on" in create.args[0]
        assert ended == [eid]
        # the update path: fill-only on the date, inactive once stated, the rule applied
        ended.clear()
        ctx, session = _make_session_mock(single_returns=[
            {"id": "e-1"}, {"lei_id": None, "sec_cik": None}, {"name": "Gone Corp", "cred": 0, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner.end_at_dissolution", side_effect=lambda eid, **k: ended.append(eid)):
            _upsert_entity("Gone Corp", None, None, None, "Q9",
                           source_id="wikidata", dissolved_on="2023-03-15")
        update = next(c for c in session.run.call_args_list if "SET e.wikidata_id" in c.args[0])
        assert "e.dissolved_on    = COALESCE(e.dissolved_on, $dissolved_on)" in update.args[0]
        assert "e.active          = CASE WHEN $dissolved_on IS NOT NULL THEN false ELSE e.active END" in update.args[0]
        assert update.kwargs["dissolved_on"] == "2023-03-15" and ended == ["e-1"]

    def test_a_new_entity_is_keyed_by_its_hard_id(self):
        """app.node_ids (2026-10-26): `wd:Q…` for a node Wikidata creates — the
        only id it has of its own since 2026-10-29: a stated LEI is followed
        to GLEIF, which writes the `lei:` node (register_pointer), and an LEI
        no register knows keys nothing."""
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            eid = _upsert_entity("Apple Inc.", None, None, None, "Q312", source_id="wikidata")
        assert eid == "wd:Q312"
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value="lei:HWUPKR0MPOU8FGXBT394"):
            assert _upsert_entity("Apple Inc.", None, None, None, "Q312",
                                  source_id="wikidata", lei="HWUPKR0MPOU8FGXBT394") == "lei:HWUPKR0MPOU8FGXBT394"
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=None):
            assert _upsert_entity("Apple Inc.", None, None, None, "Q312",
                                  source_id="wikidata", lei="HWUPKR0MPOU8FGXBT394") == "wd:Q312"
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            pid = _upsert_person("Tim Cook", None, None, "Q265852", source_id="wikidata")
        assert pid == "wd:Q265852"

    def test_a_living_company_asserts_no_active_flag_and_runs_no_rule(self):
        """A knowledge base does not say a company is active — null means no
        register has said (schema.FLAGS keeps `active` three-valued)."""
        ended = []
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner.end_at_dissolution", side_effect=lambda eid, **k: ended.append(eid)):
            _upsert_entity("Live Corp", None, None, None, "Q8", source_id="wikidata")
        create = next(c for c in session.run.call_args_list if "CREATE (e:Entity" in c.args[0])
        assert create.kwargs["dissolved_on"] is None and create.kwargs["active"] is None
        assert ended == []

    def test_an_empty_description_is_absent_on_create_and_backfill(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person("Nobody Known", nationality=None, description="", wikidata_id="Q9")
        assert self._create_call(session).kwargs["desc"] is None
        ctx, session = _make_session_mock(single_returns=[{"id": "p-1"}])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person("Nobody Known", nationality=None, description="", wikidata_id="Q9")
        assert self._backfill_call(session).kwargs["desc"] is None

    @pytest.mark.parametrize("existing", [None, "eid-1"], ids=["create", "update"])
    def test_wikidata_writes_no_address_and_no_type(self, existing):
        """Neither path names a country, a list of countries, a headquarters
        part or a type of Wikidata's (2026-10-27); a created node is a
        "company" until a register says otherwise."""
        from app.scraper.runner import _upsert_entity
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner.resolve_entity_id", return_value=existing):
            _upsert_entity("Unilever", None, None, "", "Q157062")
        write = next(c for c in session.run.call_args_list
                     if "CREATE (e:Entity" in c.args[0] or "e.wikidata_id     = $wid" in c.args[0])
        for word in ("country", "hq_", "$type", "e.type"):
            assert word not in write.args[0], word
        assert not {k for k in write.kwargs if k in ("type", "country", "countries") or k.startswith("hq_")}
        if existing is None:
            assert "type: 'company'" in write.args[0]

    def test_a_single_nationality_folds_into_the_list(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person("Satya Nadella", nationality="US", description=None, wikidata_id="Q3",
                           nationalities=["IN"])
        create = self._create_call(session)
        assert create.kwargs["nats"] == ["IN", "US"]
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person("Jean Randle", nationality="GB", description=None, wikidata_id=None)
        assert self._create_call(session).kwargs["nats"] == ["GB"]

    def test_existing_person_backfills_detail(self):
        ctx, session = _make_session_mock(single_returns=[{"id": "p-1"}])
        with patch("app.scraper.runner.db.get_session", ctx):
            pid = _upsert_person(
                "Elon Musk", nationality=None, description=None,
                wikidata_id="Q317521",
                birth_date="1971-06-28", birth_place="Pretoria",
                aliases=["Elon"], nationalities=["US"],
                image_url="https://upload.wikimedia.org/wikipedia/commons/thumb/x/xy/Elon.jpg/250px-Elon.jpg",
                wikipedia_url="https://en.wikipedia.org/wiki/Elon_Musk",
            )
        assert pid == "p-1"
        backfill = self._backfill_call(session)
        assert backfill.kwargs["bdate"] == "1971-06-28"
        assert backfill.kwargs["bplace"] == "Pretoria"
        assert backfill.kwargs["image"].endswith("/250px-Elon.jpg")
        assert "p.image_url    = COALESCE(p.image_url, $image)" in backfill.args[0]   # blank-fill only
        assert backfill.kwargs["wikipedia"] == "https://en.wikipedia.org/wiki/Elon_Musk"
        assert "p.wikipedia_url = COALESCE(p.wikipedia_url, $wikipedia)" in backfill.args[0]
        assert backfill.kwargs["aliases"] == ["Elon"]
        assert backfill.kwargs["nats"] == ["US"]

    def test_an_unknown_nationality_is_no_list(self):
        """Absent, not `[]` (2026-10-25): a null parameter is a property Cypher
        does not write. Aliases stay a list — search and the merge read them."""
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_person("Jane Doe", nationality=None, description=None,
                           wikidata_id="Q2")
        create = self._create_call(session)
        assert create.kwargs["aliases"] == []
        assert create.kwargs["nats"] is None
        assert create.kwargs["bdate"] is None


# ── SEC insider (Form 4) holdings → OWNS edges ───────────────────────────────

def test_sec_insider_with_shares_gets_owns_edge():
    from app.scraper.runner_sec import run_scrape_sec_edgar
    data = {
        "cik": "0001364742", "name": "BlackRock",
        "ownership_filings": [],
        "executives": [
            {"name": "Larry Fink", "role": "CEO", "shares_owned": 500000, "stake_percent": 0.34,
             "source_url": "https://sec.gov/x", "source_date": "2024-01-01"},
            {"name": "No Shares Director", "role": "Director", "shares_owned": None},
        ],
    }
    owns = []
    ctx, _ = _make_session_mock()
    with patch("app.scraper.sources.get_source_enabled", return_value=True), \
         patch("app.scraper.runner.db.get_session", ctx), \
         patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
         patch("app.scraper.sec_writer.stated_by_13dg", return_value=False), \
         patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)):
        result = run_scrape_sec_edgar("BlackRock")

    fink = [c for c in owns if c.get("stake_percent") == 0.34]
    assert len(fink) == 1                                  # insider with shares → OWNS
    assert fink[0]["ownership_type"] == "minority"
    assert all(c.get("stake_percent") != 0 for c in owns)  # the no-shares director got none
    assert any(r.get("role") == "insider owner" for r in result["scraped"])


# ── Person-centric insider ownership (Option A, in the runner) ───────────────

def test_sec_person_centric_insider_owns():
    from contextlib import contextmanager
    from app.scraper.runner_sec import run_scrape_sec_edgar
    data = {"cik": "0001364742", "name": "BlackRock", "ownership_filings": [],
            "executives": [], "shares_outstanding": 100000.0}

    @contextmanager
    def fake_ctx():
        sess = MagicMock()
        # the known-people query returns a founder/CEO already in the graph
        sess.run.return_value = [{"id": "fink", "name": "Larry Fink"}]
        yield sess

    owns = []
    with patch("app.scraper.sources.get_source_enabled", return_value=True), \
         patch("app.scraper.graph_writer._ensure_source", return_value="src"), \
         patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="blk"), \
         patch("app.scraper.runner.db.get_session", fake_ctx), \
         patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0), \
         patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
         patch("app.scraper.sec_insiders.fetch_insider_holding",
               return_value={"shares_owned": 2000, "stake_percent": 2.0,
                             "source_url": "https://sec.gov/f4", "source_date": "2024-02-01"}), \
         patch("app.scraper.sec_writer.stated_by_13dg", return_value=False), \
         patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)):
        run_scrape_sec_edgar("BlackRock")

    assert len(owns) == 1
    assert owns[0]["owner_id"] == "fink" and owns[0]["stake_percent"] == 2.0


class TestPersonCentricCik:
    """The person-centric pass gives a person the CIK their own Form 4 was
    filed under, and asks by the CIK a person already holds (findings item 29:
    Denholm and Witmer lost theirs once the issuer-side window stopped
    reaching their filings)."""

    def _run(self, row, holding, held_by=None, stamped_to=None):
        from contextlib import contextmanager
        from app.scraper.runner_sec import run_scrape_sec_edgar
        data = {"cik": "0001318605", "name": "Tesla", "ownership_filings": [],
                "executives": [], "shares_outstanding": 100000.0}

        @contextmanager
        def fake_ctx():
            sess = MagicMock()
            sess.run.return_value = [row]
            yield sess

        owns, asked, stamps = [], [], []

        def fake_holding(name, cik, shares_out, person_cik=None):
            asked.append(person_cik)
            return holding

        def fake_stamp(session, pid, cik):
            stamps.append((pid, cik))
            return stamped_to or pid
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="src"), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="tsla"), \
             patch("app.scraper.runner.db.get_session", fake_ctx), \
             patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_insiders.fetch_insider_holding", side_effect=fake_holding), \
             patch("app.scraper.ownership_filings._vertex_holding_cik", return_value=held_by), \
             patch("app.scraper.graph_writer._stamp_person_cik", side_effect=fake_stamp), \
             patch("app.scraper.sec_writer.stated_by_13dg", return_value=False), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)), \
             patch("app.scraper.graph_writer.set_scrape_target"), \
             patch("app.scraper.graph_writer.settings.SCRAPER_GEOCODE_ENABLED", False):
            self.result = run_scrape_sec_edgar("Tesla")
        return owns, asked, stamps

    HOLDING = {"shares_owned": 85000, "stake_percent": None, "cik": "0001242782",
               "source_url": "https://sec.gov/f4", "source_date": "2025-05-08"}

    def test_the_result_names_the_seats_the_pass_looked_up(self):
        # `seats_asked`: what a dispatcher compares the graph's seats against before
        # asking the pass once more (findings item 67)
        self._run({"id": "wd:Q58345040", "name": "Robyn Denholm", "cik": None}, self.HOLDING)
        assert self.result["seats_asked"] == ["wd:Q58345040"]

    def test_a_person_without_a_cik_gains_the_one_found(self):
        owns, asked, stamps = self._run({"id": "wd:Q58345040", "name": "Robyn Denholm", "cik": None},
                                        self.HOLDING)
        assert asked == [None]
        assert stamps == [("wd:Q58345040", "0001242782")]
        assert [o["owner_id"] for o in owns] == ["wd:Q58345040"]

    def test_the_holding_is_written_on_the_id_the_stamp_keyed(self):
        owns, _, _ = self._run({"id": "u-1", "name": "Robyn Denholm", "cik": None},
                               self.HOLDING, stamped_to="sec:0001242782")
        assert [o["owner_id"] for o in owns] == ["sec:0001242782"]

    def test_a_cik_another_vertex_holds_is_not_stamped(self):
        owns, _, stamps = self._run({"id": "wd:Q58345040", "name": "Robyn Denholm", "cik": None},
                                    self.HOLDING, held_by="Person")
        assert stamps == [] and [o["owner_id"] for o in owns] == ["wd:Q58345040"]

    def test_a_person_with_a_cik_is_asked_by_it(self):
        _, asked, stamps = self._run({"id": "wd:Q58345040", "name": "Robyn Denholm",
                                      "cik": "0001242782"}, self.HOLDING)
        assert asked == ["0001242782"] and stamps == []


# ── Of record versus beneficial: a 13D/G statement beats the Form 4 count ────

class TestForm4YieldsTo13dg:
    """At each of the three Form 4 write sites the runner asks
    sec_writer.stated_by_13dg(owner, company, source) and, when the holder has an
    active 13D/G statement, writes nothing and notes it in the run."""

    YIELDED = "insider owner (13D/G states the holding)"

    def _run(self, data, stated, **extra):
        from app.scraper.runner_sec import run_scrape_sec_edgar
        owns, asked = [], []

        def fake_stated(owner, company, source):
            asked.append(owner)
            return owner in stated
        ctx, _ = _make_session_mock()
        patches = [
            patch("app.scraper.sources.get_source_enabled", return_value=True),
            patch("app.scraper.graph_writer._ensure_source", return_value="sec"),
            patch("app.scraper.runner.db.get_session", extra.pop("ctx", ctx)),
            # the parent rule reads the db the fake answers with person rows
            patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0),
            patch("app.scraper.sec_edgar.scrape_company", return_value=data),
            patch("app.scraper.sec_writer.stated_by_13dg", side_effect=fake_stated),
            patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)),
        ] + [patch(k, **v) for k, v in extra.items()]
        for p in patches:
            p.start()
        try:
            result = run_scrape_sec_edgar("Tesla")
        finally:
            for p in patches:
                p.stop()
        return owns, asked, result

    def test_an_officer_with_a_13dg_statement_gets_no_form_4_write(self):
        data = {"cik": "0001318605", "name": "Tesla",
                "ownership_filings": [],
                "executives": [
                    {"name": "Musk Elon", "role": "CEO", "shares_owned": 1123324786,
                     "stake_percent": 28.4188, "source_url": "https://sec.gov/f4", "source_date": "2026-06-17"},
                    {"name": "Taneja Vaibhav", "role": "CFO", "shares_owned": 100000,
                     "stake_percent": 0.003, "source_url": "https://sec.gov/f4b", "source_date": "2026-06-17"},
                ]}
        with patch("app.scraper.graph_writer._upsert_person_by_name", side_effect=lambda name, **kw: name.split()[0].lower()), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="tsla"), \
             patch("app.scraper.sec_writer._upsert_role_sec"):
            owns, asked, result = self._run(data, stated={"musk"})
        assert asked == ["musk", "taneja"]
        assert [(o["owner_id"], o["stake_percent"], o["filing_type"]) for o in owns] == [("taneja", 0.003, "Form 4")]
        yielded = [r for r in result["scraped"] if r["role"] == self.YIELDED]
        assert [r["name"] for r in yielded] == ["Musk Elon"]

    def test_a_company_form_4_filer_with_a_13dg_statement_gets_no_form_4_write(self):
        data = {"cik": "0000070858", "name": "Bank of America",
                "ownership_filings": [],
                "executives": [
                    {"name": "Berkshire Hathaway Inc", "role": "Director", "shares_owned": 600000000,
                     "stake_percent": 8.1, "source_url": "https://sec.gov/f4", "source_date": "2026-06-17"},
                ]}
        with patch("app.scraper.graph_writer._upsert_entity_by_name",
                   side_effect=lambda name, **kw: "brk" if name.startswith("Berkshire") else "bac"):
            owns, asked, result = self._run(data, stated={"brk"})
        assert asked == ["brk"] and owns == []
        assert [r["name"] for r in result["scraped"] if r["role"] == self.YIELDED] == ["Berkshire Hathaway Inc"]

    def test_the_person_centric_pass_yields_too(self):
        from contextlib import contextmanager
        data = {"cik": "0001318605", "name": "Tesla", "ownership_filings": [],
                "executives": [], "shares_outstanding": 3952757946.0}

        @contextmanager
        def fake_ctx():
            sess = MagicMock()
            sess.run.return_value = [{"id": "musk", "name": "Elon Musk"}]
            yield sess
        owns, asked, result = self._run(
            data, stated={"musk"}, ctx=fake_ctx,
            **{"app.scraper.graph_writer._upsert_entity_by_name": {"return_value": "tsla"},
               "app.scraper.sec_insiders.fetch_insider_holding": {"return_value": {
                   "shares_owned": 1123324786, "stake_percent": 28.4188,
                   "source_url": "https://sec.gov/f4", "source_date": "2026-06-17"}}})
        assert asked == ["musk"] and owns == []
        assert [r["name"] for r in result["scraped"] if r["role"] == self.YIELDED] == ["Elon Musk"]

    def test_without_a_13dg_statement_the_form_4_writes_as_before(self):
        data = {"cik": "0001318605", "name": "Tesla", "ownership_filings": [],
                "executives": [{"name": "Musk Elon", "role": "CEO", "shares_owned": 1123324786,
                                "stake_percent": 28.4188, "source_url": "https://sec.gov/f4",
                                "source_date": "2026-06-17"}]}
        with patch("app.scraper.graph_writer._upsert_person_by_name", return_value="musk"), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="tsla"), \
             patch("app.scraper.sec_writer._upsert_role_sec"):
            owns, asked, result = self._run(data, stated=set())
        assert asked == ["musk"]
        assert [(o["owner_id"], o["stake_percent"], o["filing_type"]) for o in owns] == [("musk", 28.4188, "Form 4")]
        assert not [r for r in result["scraped"] if r["role"] == self.YIELDED]


# ── source_id stamping on entity nodes (provenance for the node panel) ─────────

class TestEntitySourceStamping:
    """Regression: a big owner (e.g. a government or fund) whose subsidiaries are
    excluded from its own source panel showed *no* source, because the scrapers
    never stamped Entity.source_id. These lock in that they now do."""

    def _create_call(self, session):
        return next((c for c in session.run.call_args_list
                     if "CREATE (e:Entity" in c.args[0]), None)

    def _update_calls(self, session):
        return [c for c in session.run.call_args_list
                if "COALESCE(e.source_id" in c.args[0]]

    def test_wikidata_upsert_stamps_source_id_on_create(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner.resolve_entity_id", return_value=None):
            _upsert_entity(name="Gov", founded=None, revenue=None, description=None,
                           wikidata_id="Q1", source_id="WD-SRC")
        create = self._create_call(session)
        assert create is not None
        assert "source_id: $source_id" in create.args[0]
        assert create.kwargs["source_id"] == "WD-SRC"

    def test_wikidata_upsert_only_fills_missing_source_on_update(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner.resolve_entity_id", return_value="eid-1"):
            _upsert_entity(name="Gov", founded=None, revenue=None, description=None,
                           wikidata_id="Q1", source_id="WD-SRC")
        updates = self._update_calls(session)
        assert updates and updates[0].kwargs["source_id"] == "WD-SRC"

    def test_by_name_stamps_source_id_on_create(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.graph_writer.resolve_entity_id", return_value=None):
            _upsert_entity_by_name(name="Vanguard Group Inc", cik="0000102909",
                                   source_id="SEC-SRC")
        create = self._create_call(session)
        assert create is not None
        assert "source_id: $source_id" in create.args[0]
        assert create.kwargs["source_id"] == "SEC-SRC"

    def test_by_name_fills_missing_source_on_update(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.graph_writer.resolve_entity_id", return_value="eid-2"):
            _upsert_entity_by_name(name="Vanguard Group Inc", cik="0000102909",
                                   source_id="SEC-SRC")
        updates = self._update_calls(session)
        assert updates and updates[0].kwargs["source_id"] == "SEC-SRC"


# ── Succession (SUCCEEDED_BY, from Wikidata P1366/P1365) ──────────────────────

class TestSuccession:
    def test_upsert_succession_creates_directed_edge(self):
        ctx, session = _make_session_mock()  # .single() → None: edge doesn't exist yet
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_succession("id:pred", "id:succ", "src-1", source_url="http://wd/Q1")
        create = next((c for c in session.run.call_args_list
                       if "CREATE (a)-[:SUCCEEDED_BY" in c.args[0]), None)
        assert create is not None
        assert create.kwargs["pid"] == "id:pred" and create.kwargs["sid"] == "id:succ"

    def test_upsert_succession_skips_self_loop(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_succession("id:x", "id:x", "src-1")
        session.run.assert_not_called()

    def test_scrape_node_wires_successor_and_predecessor_direction(self):
        # Twitter (Q1390577) replaced by X Corp (Q117617480), and replaces nothing;
        # X Corp replaces Twitter. Verify predecessor→successor direction both ways.
        data = {
            "qid": "Q1390577", "name": "Twitter", "description": None,
            "instances": ["Q4830453"], "country": None, "founded": None, "revenue": None,
            "successors":   [{"qid": "Q117617480", "name": "X Corp.", "date": "2023-04-00"}],
            "predecessors": [],
        }
        calls = []
        with patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner._resolve_related_company", return_value=None), \
             patch("app.scraper.runner._upsert_entity",
                   side_effect=lambda **kw: f"id:{kw['wikidata_id']}"), \
             patch("app.scraper.runner._upsert_succession",
                   side_effect=lambda p, s, *a, **k: calls.append((p, s, k.get("since")))):
            _scrape_node("Q1390577", depth=0, visited=set(), scraped=[], source_id="src-1")
        # predecessor (Twitter) → successor (X Corp.), carrying the succession date
        assert ("id:Q1390577", "id:Q117617480", "2023-04-00") in calls

    def test_scrape_node_passes_the_dissolution_date_to_the_writer(self):
        data = {
            "qid": "Q1390577", "name": "Twitter", "description": None,
            "instances": ["Q4830453"], "country": None, "founded": None, "revenue": None,
            "dissolved_on": "2023-03-15", "successors": [], "predecessors": [],
        }
        seen = {}
        with patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner._resolve_related_company", return_value=None), \
             patch("app.scraper.runner._upsert_entity",
                   side_effect=lambda **kw: seen.update(kw) or f"id:{kw['wikidata_id']}"):
            _scrape_node("Q1390577", depth=0, visited=set(), scraped=[], source_id="src-1")
        assert seen["dissolved_on"] == "2023-03-15"

    def test_scrape_node_predecessor_points_into_current_entity(self):
        data = {
            "qid": "Q117617480", "name": "X Corp.", "description": None,
            "instances": ["Q4830453"], "country": None, "founded": None, "revenue": None,
            "successors":   [],
            "predecessors": [{"qid": "Q1390577", "name": "Twitter"}],
        }
        calls = []
        with patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner._resolve_related_company", return_value=None), \
             patch("app.scraper.runner._upsert_entity",
                   side_effect=lambda **kw: f"id:{kw['wikidata_id']}"), \
             patch("app.scraper.runner._upsert_succession",
                   side_effect=lambda p, s, *a, **k: calls.append((p, s))):
            _scrape_node("Q117617480", depth=0, visited=set(), scraped=[], source_id="src-1")
        # predecessor (Twitter) → successor (X Corp., the scraped entity)
        assert ("id:Q1390577", "id:Q117617480") in calls


# ── SEC formerNames → aliases / search_text ───────────────────────────────────

class TestFormerNamesAliases:
    def test_merge_aliases_unions_dedupes_drops_current_name(self):
        assert _merge_aliases(["Old A"], ["Old B", "old a", "Meta"], "Meta") == ["Old A", "Old B"]
        assert _merge_aliases(None, None) == []
        assert _merge_aliases([" X "], [" x "]) == ["X"]     # trim + case-fold

    def test_create_sets_aliases_and_search_text(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.graph_writer.resolve_entity_id", return_value=None):
            _upsert_entity_by_name("Meta Platforms, Inc.", cik="1326801",
                                   source_id="sec", former_names=["Facebook Inc|2021-10-27"])
        create = next(c for c in session.run.call_args_list if "CREATE (e:Entity" in c.args[0])
        assert create.kwargs["aliases"] == ["Facebook Inc"]            # the plain name, for search
        assert create.kwargs["former_names"] == ["Facebook Inc|2021-10-27"]  # dated, for the timeline
        assert "Facebook Inc" in create.kwargs["search_text"]
        assert "Meta Platforms, Inc." in create.kwargs["search_text"]

    def test_existing_merges_without_duplicating(self):
        node = {"name": "Meta Platforms, Inc.", "aliases": ["Facebook Inc"], "descr": None, "other": None, "cred": 98,
                "former_names": ["Facebook Inc|"]}     # known, but undated so far
        ctx, session = _make_session_mock(single_returns=[node, node])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.graph_writer.resolve_entity_id", return_value="eid-1"):
            _upsert_entity_by_name("Meta Platforms, Inc.", cik="1326801", source_id="sec",
                                   former_names=["Facebook Inc|2021-10-27", "TheFacebook, Inc.|2005-05-05"])
        setcall = next(c for c in session.run.call_args_list if "aliases" in c.kwargs)
        assert setcall.kwargs["aliases"] == ["Facebook Inc", "TheFacebook, Inc."]  # no dup
        # the date fills in the undated entry; nothing is duplicated
        assert setcall.kwargs["former_names"] == ["Facebook Inc|2021-10-27", "TheFacebook, Inc.|2005-05-05"]

    def test_no_former_names_leaves_aliases_untouched(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.graph_writer.resolve_entity_id", return_value="eid-1"):
            _upsert_entity_by_name("Acme Corp", cik="999", source_id="sec")
        assert not any("aliases" in c.kwargs for c in session.run.call_args_list)


# ── Wikidata → GLEIF identifier bridge ────────────────────────────────────────
#
# Wikidata's P1278 carries the LEI for many large companies, which is the only
# identifier a Wikidata scrape and a GLEIF node have in common. Without it the two
# stay separate nodes — the Microsoft split, where the ownership graph sat on one
# and the executives on the other.

class TestIdentifierBridge:
    """Wikidata's LEI / CIK find a node and point at its register; they are
    never written (2026-10-29, register_pointer): BlackRock's item states the
    pre-2024 parent's ids, and the listed BlackRock carried its old CIK."""

    def test_resolves_on_the_lei_so_a_gleif_node_is_reused(self):
        # The wikidata_id lookup misses, the lei_id lookup hits the existing
        # GLEIF node — so no second copy of the company is created.
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "lei:INR2EJN1ERAN0W5ZP974"}, {"lei_id": "INR2EJN1ERAN0W5ZP974", "sec_cik": None},
            {"name": "Old Name", "cred": 0, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx):
            eid = _upsert_entity("Microsoft", 1975, None, None, "Q2283",
                                 lei="INR2EJN1ERAN0W5ZP974")
        assert eid == "lei:INR2EJN1ERAN0W5ZP974"

    def test_lei_lookup_is_attempted_when_a_lei_is_known(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=None):
            _upsert_entity("Microsoft", 1975, None, None, "Q2283",
                           lei="INR2EJN1ERAN0W5ZP974")
        assert any("lei_id" in call.args[0] for call in session.run.call_args_list), \
            "no lookup keyed on lei_id — the bridge would never find the GLEIF node"

    def test_no_extra_lookup_when_no_identifiers_are_known(self):
        # resolve_entity_id skips falsy ids, so the common case keeps its 3 lookups.
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_entity("Acme", 2000, None, None, "Q1")
        assert session.run.call_count == 4          # 3 lookups + CREATE

    def test_the_update_writes_no_identifier(self):
        ctx, session = _make_session_mock(single_returns=[
            {"id": "existing"}, {"lei_id": None, "sec_cik": None},
            {"name": "Old Name", "cred": 0, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx):
            _upsert_entity("Microsoft", 1975, None, None, "Q2283",
                           lei="INR2EJN1ERAN0W5ZP974", sec_cik="0000789019")
        update = [c for c in session.run.call_args_list if "SET e.wikidata_id" in c.args[0]]
        assert len(update) == 1
        assert "lei_id" not in update[0].args[0] and "sec_cik" not in update[0].args[0]
        assert "lei" not in update[0].kwargs and "sec_cik" not in update[0].kwargs

    def test_a_filer_found_by_its_cik_lets_gleif_decide_on_the_stated_lei(self):
        # findings item 3: Baillie Gifford's item states LEI 549300UYMK70HLNJU654,
        # its SEC node had none and the LEI was dropped
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0001088859"},
            {"lei_id": None, "sec_cik": "0001088859", "name": "BAILLIE GIFFORD & CO"},
            {"name": "BAILLIE GIFFORD & CO", "cred": 98, "aliases": None, "descr": None},
            {"lei": None, "wid": "Q1", "cik": "0001088859"}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.attach_stated_lei", return_value=None) as attach:
            eid = _upsert_entity("Baillie Gifford", None, None, None, "Q1",
                                 lei="549300UYMK70HLNJU654", sec_cik="0001088859")
        assert eid == "sec:0001088859"
        held, node_id, leis, names = attach.call_args.args
        assert node_id == "sec:0001088859" and leis == ["549300UYMK70HLNJU654"] and held["sec_cik"] == "0001088859"
        assert names == ["Baillie Gifford"]          # the item's names break a tie among several LEIs (item 61)

    def test_the_writes_follow_a_filer_the_stated_lei_re_keyed(self):
        # findings item 22: the GLEIF join renamed sec:0000070858 to lei:9DJT…,
        # and the item id and the board seats went to the old id — nowhere
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0000070858"},
            {"lei_id": None, "sec_cik": "0000070858", "name": "BANK OF AMERICA CORP /DE/"},
            {"new_id": "lei:9DJT3UXIJIZJI4WXO774"}, None,          # the forwarding row
            {"name": "BANK OF AMERICA CORP /DE/", "cred": 98, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.attach_stated_lei",
                   return_value="lei:9DJT3UXIJIZJI4WXO774"):
            eid = _upsert_entity("Bank of America", None, None, None, "Q487907",
                                 lei="9DJT3UXIJIZJI4WXO774", sec_cik="70858")
        assert eid == "lei:9DJT3UXIJIZJI4WXO774"
        update = [c for c in session.run.call_args_list if "SET e.wikidata_id" in c.args[0]]
        assert len(update) == 1 and update[0].kwargs["id"] == "lei:9DJT3UXIJIZJI4WXO774"

    def test_a_record_gleif_wrote_on_its_own_leaves_the_filer_in_place(self):
        # the registers disagree: GLEIF's node is written apart, no forwarding row
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0001088859"},
            {"lei_id": None, "sec_cik": "0001088859", "name": "BAILLIE GIFFORD & CO"},
            None,                                                   # no forwarding row
            {"name": "BAILLIE GIFFORD & CO", "cred": 98, "aliases": None, "descr": None},
            {"lei": None, "wid": "Q1", "cik": "0001088859"}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.attach_stated_lei",
                   return_value="lei:549300UYMK70HLNJU654"):
            eid = _upsert_entity("Baillie Gifford", None, None, None, "Q1",
                                 lei="549300UYMK70HLNJU654", sec_cik="0001088859")
        assert eid == "sec:0001088859"
        update = [c for c in session.run.call_args_list if "SET e.wikidata_id" in c.args[0]]
        assert update[0].kwargs["id"] == "sec:0001088859"

    def test_a_gleif_node_found_by_its_lei_lets_edgar_decide_on_the_stated_cik(self):
        # findings item 5: NV Energy's item states CIK 0000741508, its GLEIF node had none
        ctx, session = _make_session_mock(single_returns=[
            None, None, {"id": "lei:549300WSWTEW6DURBO45"},
            {"lei_id": "549300WSWTEW6DURBO45", "sec_cik": None, "name": "NV ENERGY, INC."},
            {"name": "NV ENERGY, INC.", "cred": 92, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.attach_stated_cik") as attach, \
             patch("app.scraper.register_pointer.attach_stated_lei") as lei:
            eid = _upsert_entity("NV Energy", None, None, None, "Q1961658",
                                 lei="549300WSWTEW6DURBO45", sec_cik="741508")
        assert eid == "lei:549300WSWTEW6DURBO45"
        held, node_id, ciks = attach.call_args.args
        assert node_id == "lei:549300WSWTEW6DURBO45" and ciks == ["0000741508"] and held["lei_id"]
        lei.assert_not_called()

    def test_a_node_no_register_knows_carries_no_identifier(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=None) as reg:
            eid = _upsert_entity("Microsoft", 1975, None, None, "Q2283",
                                 lei="INR2EJN1ERAN0W5ZP974", sec_cik="789019")
        reg.assert_called_once_with(["INR2EJN1ERAN0W5ZP974"], ["0000789019"], names=["Microsoft"])
        create = [c for c in session.run.call_args_list if "CREATE (e:Entity" in c.args[0]]
        assert len(create) == 1 and eid == "wd:Q2283"
        assert "lei_id" not in create[0].args[0] and "sec_cik" not in create[0].args[0]

    def test_a_node_the_register_wrote_is_enriched_not_created(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value="lei:549300LRIF3NWCU26A80"):
            eid = _upsert_entity("BlackRock Finance", None, None, None, "Q1",
                                 lei=["549300LRIF3NWCU26A80"])
        assert eid == "lei:549300LRIF3NWCU26A80"
        runs = [c.args[0] for c in session.run.call_args_list]
        assert not any("CREATE (e:Entity" in q for q in runs)
        assert any("SET e.wikidata_id" in q for q in runs)

    # findings item 50: Q1516562 (Liberty Media, LEI 549300ZKUTPIBZLWLL89, the
    # Nevada company) states no CIK; a Berkshire 13G had written the Delaware
    # filer "LIBERTY MEDIA CORPORATION" (CIK 0000869614) an hour earlier, and
    # the item took it by name
    _LM_LEI, _LM_DE = "549300ZKUTPIBZLWLL89", "sec:0000869614"

    def _liberty(self, register_answer, after_register, others=()):
        ctx, session = _make_session_mock(single_returns=[None, None, *after_register])     # QID, LEI
        with patch("app.scraper.runner.db.get_session", ctx), \
             _bearing_the_name({"id": self._LM_DE, "name": "LIBERTY MEDIA CORPORATION", "sec_cik": "0000869614"}, *others), \
             patch("app.scraper.runner.key_on_learning", side_effect=lambda s, label, i: i), \
             patch("app.scraper.register_pointer.attach_stated_lei", return_value=None), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=register_answer) as reg:
            eid = _upsert_entity("Liberty Media", None, None, None, "Q1516562", lei=[self._LM_LEI])
        return eid, session, reg

    @staticmethod
    def _stamped(session):
        return [c.kwargs["id"] for c in session.run.call_args_list if "SET e.wikidata_id" in c.args[0]]

    def test_a_name_hit_holding_another_register_id_asks_the_register_first(self):
        held = {"lei_id": self._LM_LEI, "sec_cik": None, "name": "LIBERTY MEDIA CORPORATION",
                "other_names": [], "former_names": None, "gleif_former_names": None}
        eid, session, reg = self._liberty(f"lei:{self._LM_LEI}", [
            held, {"name": "LIBERTY MEDIA CORPORATION", "cred": 92, "aliases": None, "descr": None}])
        assert eid == f"lei:{self._LM_LEI}"
        reg.assert_called_once_with([self._LM_LEI], [], candidates=[self._LM_DE], names=["Liberty Media"])
        assert self._stamped(session) == [f"lei:{self._LM_LEI}"]

    def test_the_name_hit_stands_when_no_register_knows_the_ids(self):
        held = {"lei_id": None, "sec_cik": "0000869614", "name": "LIBERTY MEDIA CORPORATION",
                "other_names": [], "former_names": None, "gleif_former_names": None}
        eid, session, reg = self._liberty(None, [
            held, {"name": "LIBERTY MEDIA CORPORATION", "cred": 98, "aliases": None, "descr": None}])
        assert eid == self._LM_DE
        reg.assert_called_once()
        assert self._stamped(session) == [self._LM_DE]

    def test_the_register_weighs_every_company_of_the_name(self):
        # findings item 430: the first the database answered with was the one
        # candidate. A mere entry of the name is none, and keeps no other from
        # being asked about; it takes the item when no register knows the ids
        others = [{"id": "lei:X", "name": "Liberty Media LLC", "lei_id": "X"},          # another legal entity
                  {"id": "sec:0000000002", "name": "Liberty Media Holdings", "sec_cik": "0000000002"},
                  {"id": "u-liberty", "name": "Liberty Media"}]
        held = {"lei_id": None, "sec_cik": None, "name": "Liberty Media", "other_names": None,
                "former_names": None, "gleif_former_names": None}
        eid, session, reg = self._liberty(None, [
            held, {"name": "Liberty Media", "cred": 50, "aliases": None, "descr": None}], others)
        reg.assert_called_once_with([self._LM_LEI], [], candidates=[self._LM_DE, "sec:0000000002"], names=["Liberty Media"])
        assert eid == "u-liberty"
        assert self._stamped(session) == ["u-liberty"]

    def test_a_name_hit_without_register_ids_is_not_asked_about(self):
        ctx, session = _make_session_mock(single_returns=[
            None, None,
            {"lei_id": None, "sec_cik": None, "name": "Liberty Media", "other_names": None,
             "former_names": None, "gleif_former_names": None},
            {"name": "Liberty Media", "cred": 50, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             _bearing_the_name({"id": "u-liberty", "name": "Liberty Media"}), \
             patch("app.scraper.runner.key_on_learning", side_effect=lambda s, label, i: i), \
             patch("app.scraper.register_pointer.write_from_pointer") as reg:
            eid = _upsert_entity("Liberty Media", None, None, None, "Q1516562", lei=[self._LM_LEI])
        assert eid == "u-liberty"
        reg.assert_not_called()

    def test_a_contradicted_node_gets_nothing_of_the_item(self):
        """The 2026-10-28 rebuild: Q219635 found the listed BlackRock by name,
        whose GLEIF LEI is not the one the item states. Found by name alone, so
        the item's ids are asked of their register first (findings item 30);
        none writes a node, and the name's node is refused."""
        held = {"lei_id": "529900VBK42Y5HHRMD23", "sec_cik": None}
        ctx, session = _make_session_mock(single_returns=[None, None, None, held])
        with patch("app.scraper.runner.db.get_session", ctx), \
             _bearing_the_name({"id": "lei:529900VBK42Y5HHRMD23", "name": "BlackRock, Inc.", **held}), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=None) as reg:
            eid = _upsert_entity("BlackRock", None, None, None, "Q219635",
                                 lei=["549300LRIF3NWCU26A80"], sec_cik=["0001364742"])
        assert eid is None
        reg.assert_called_once_with(["549300LRIF3NWCU26A80"], ["0001364742"], names=["BlackRock"])
        assert not any("SET e." in c.args[0] or "CREATE (e:Entity" in c.args[0]
                       for c in session.run.call_args_list)

    def test_a_node_the_item_names_only_by_an_ended_name_gets_nothing(self):
        """The 2026-10-29b rebuild: Q219635's CIK found the pre-2024 filer, which
        EDGAR has named "BlackRock Finance, Inc." since 2024-09-26 — the item
        id and its aliases landed there and won it every "BlackRock" lookup."""
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0001364742"},
            {"lei_id": None, "sec_cik": "0001364742", "name": "BlackRock Finance, Inc.",
             "other_names": None, "former_names": ["BlackRock Inc.|2024-09-26"]}])
        # EDGAR lists "BlackRock, Inc." under the new parent's CIK: the name moved (item 66)
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer") as reg, \
             patch("app.scraper.register_pointer._sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company", return_value={"cik": "0002012383", "name": "BlackRock, Inc."}):
            eid = _upsert_entity("BlackRock", None, None, None, "Q219635", aliases=["BlackRock, Inc.", "BLK"],
                                 lei=["549300LRIF3NWCU26A80"], sec_cik=["0001364742"])
        assert eid is None
        reg.assert_not_called()
        assert not any("SET e." in c.args[0] or "CREATE (e:Entity" in c.args[0]
                       for c in session.run.call_args_list)

    def test_an_item_naming_a_node_only_by_a_gleif_previous_name_gets_nothing(self):
        # findings item 16a: GLEIF's previous legal names are ended names too
        ctx, session = _make_session_mock(single_returns=[
            None, None,
            {"lei_id": "529900VBK42Y5HHRMD23", "sec_cik": None, "name": "BlackRock, Inc.",
             "other_names": [], "former_names": None,
             "gleif_former_names": ["BLACKROCK FUNDING, INC.|2024-09-30"]}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             _bearing_the_name({"id": "lei:529900VBK42Y5HHRMD23", "name": "BlackRock, Inc.",
                                "lei_id": "529900VBK42Y5HHRMD23"}), \
             patch("app.scraper.register_pointer.write_from_pointer"):
            eid = _upsert_entity("BlackRock Funding", None, None, None, "Q_FUNDING",
                                 lei=["529900VBK42Y5HHRMD23"])
        assert eid is None
        assert not any("SET e." in c.args[0] for c in session.run.call_args_list)

    def test_a_renamed_company_its_item_names_by_the_current_name_is_enriched(self):
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0001326801"},
            {"lei_id": None, "sec_cik": "0001326801", "name": "Meta Platforms, Inc.",
             "other_names": None, "former_names": ["Facebook Inc|2021-10-27"]},
            {"name": "Meta Platforms, Inc.", "cred": 98, "aliases": None, "descr": None},
            {"lei": None, "wid": "Q380", "cik": "0001326801"}])         # key_on_learning: sec: stays
        with patch("app.scraper.runner.db.get_session", ctx):
            eid = _upsert_entity("Meta Platforms", None, None, None, "Q380", aliases=["Facebook"],
                                 sec_cik=["0001326801"])
        assert eid == "sec:0001326801"

    def test_a_node_whose_id_is_one_of_several_stated_is_not_contradicted(self):
        # Barclays' item states two LEIs; the node holds the second
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "lei:213800LBQA1Y9L22JB70"}, {"lei_id": "213800LBQA1Y9L22JB70", "sec_cik": None},
            {"name": "Barclays PLC", "cred": 92, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.ordered_leis", side_effect=lambda leis, names=None: list(leis)):
            eid = _upsert_entity("Barclays", None, None, None, "Q245343",
                                 lei=["G5GSEF7VJP5I7OUK5573", "213800LBQA1Y9L22JB70"])
        assert eid == "lei:213800LBQA1Y9L22JB70"

    def test_a_related_company_no_register_knows_is_not_written(self):
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=None):
            assert _upsert_entity("Ghost Sub", None, None, None, "Q7", lei=["ZZZZZZZZZZZZZZZZZZZZ"],
                                  register_required=True) is None
        assert not any("CREATE (e:Entity" in c.args[0] for c in session.run.call_args_list)


class TestRelatedCompanyGate:
    def test_a_related_node_the_item_contradicts_is_skipped(self):
        from app.scraper.runner import _resolve_related_company
        ctx, _ = _make_session_mock(single_returns=[
            {"id": "lei:AAAAAAAAAAAAAAAAAAAA"}, {"lei_id": "AAAAAAAAAAAAAAAAAAAA", "sec_cik": None}])
        with patch("app.database.db.get_session", ctx):
            assert _resolve_related_company({"qid": "Q1", "name": "Sub", "leis": ["BBBBBBBBBBBBBBBBBBBB"]}) is False

    def test_a_related_node_the_item_names_only_by_an_ended_name_is_skipped(self):
        from app.scraper.runner import _resolve_related_company
        ctx, _ = _make_session_mock(single_returns=[
            None, {"id": "sec:0001364742"},
            {"lei_id": None, "sec_cik": "0001364742", "name": "BlackRock Finance, Inc.",
             "former_names": ["BlackRock Inc.|2024-09-26"]}])
        # EDGAR lists "BlackRock, Inc." under the new parent's CIK: the name moved (item 66)
        with patch("app.database.db.get_session", ctx), \
             patch("app.scraper.register_pointer._sec_enabled", return_value=True), \
             patch("app.scraper.sec_lookup.search_company", return_value={"cik": "0002012383", "name": "BlackRock, Inc."}):
            assert _resolve_related_company({"qid": "Q219635", "name": "BlackRock",
                                             "sec_ciks": ["0001364742"]}) is False

    def test_an_agreeing_node_is_used_and_an_unknown_one_goes_to_its_register(self):
        from app.scraper.runner import _resolve_related_company
        ctx, _ = _make_session_mock(single_returns=[
            {"id": "lei:AAAAAAAAAAAAAAAAAAAA"}, {"lei_id": "AAAAAAAAAAAAAAAAAAAA", "sec_cik": None, "wikidata_id": "Q1"}])
        with patch("app.database.db.get_session", ctx):
            assert _resolve_related_company({"qid": "Q1", "leis": ["AAAAAAAAAAAAAAAAAAAA"]}) == "lei:AAAAAAAAAAAAAAAAAAAA"
        ctx, _ = _make_session_mock()
        with patch("app.database.db.get_session", ctx):
            assert _resolve_related_company({"qid": "Q1", "lei": "AAAAAAAAAAAAAAAAAAAA"}) is None
            assert _resolve_related_company({"qid": "Q1"}) is False

    def test_an_existing_node_without_the_item_goes_to_the_writer(self):
        """MUFG, 2026-11-06 rebuild (findings item 66): the SEC part had written
        sec:0000067088 from a 13D/A; Morgan Stanley's item then named Q1542175
        (that CIK, LEI 353800V2V8PUY9TK3E06) as an owner, and the gate drew the
        edge to the bare filer — no item, no LEI. The writer attaches both."""
        from app.scraper.runner import _resolve_related_company
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0000067088"},
            {"lei_id": None, "sec_cik": "0000067088", "name": "Mitsubishi Ufj Financial Group, Inc.", "wikidata_id": None}])
        with patch("app.database.db.get_session", ctx):
            assert _resolve_related_company({"qid": "Q1542175", "name": "Mitsubishi UFJ Financial Group",
                                             "sec_ciks": ["0000067088"], "leis": ["353800V2V8PUY9TK3E06"]}) is None
        # the item check reads the node's item id — a query without it sees None for every node
        assert any("e.wikidata_id AS wikidata_id" in c.args[0] for c in session.run.call_args_list)
        # the same node carrying the item: the edge goes to it, nothing to attach
        ctx, _ = _make_session_mock(single_returns=[
            {"id": "sec:0000067088"},
            {"lei_id": None, "sec_cik": "0000067088", "name": "Mitsubishi Ufj Financial Group, Inc.", "wikidata_id": "Q1542175"}])
        with patch("app.database.db.get_session", ctx):
            assert _resolve_related_company({"qid": "Q1542175", "sec_ciks": ["0000067088"]}) == "sec:0000067088"


class TestARenamedRegistrantKeepsItsItem:
    """The writer and the related gate ask `register_pointer.moved_on`, not the
    bare `stale`: a rename of the same registrant keeps the item, a name that
    moved to another registrant still refuses (findings item 66)."""
    HELD = {"lei_id": None, "sec_cik": "0000038777", "name": "FRANKLIN TEMPLETON INC",
            "other_names": None, "former_names": ["FRANKLIN RESOURCES INC|2026-08-14"], "gleif_former_names": None}

    def test_the_writer_asks_whether_the_name_moved(self):
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0000038777"}, self.HELD,
            {"name": "FRANKLIN TEMPLETON INC", "cred": 98, "aliases": None, "descr": None},
            {"lei": None, "wid": "Q744683", "cik": "0000038777"}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.moved_on", return_value=None) as moved, \
             patch("app.scraper.register_pointer.attach_stated_lei", return_value=None):
            eid = _upsert_entity("Franklin Templeton Investments", None, None, None, "Q744683",
                                 aliases=["Franklin Resources"], lei="RIFQSET379FOGTEFKS80", sec_cik="0000038777")
        assert eid == "sec:0000038777"
        assert moved.call_args.args[1] == ["Franklin Templeton Investments", "Franklin Resources"]
        assert any("SET e.wikidata_id" in c.args[0] for c in session.run.call_args_list)

    def test_a_name_that_moved_still_refuses(self):
        held = {**self.HELD, "sec_cik": "0001364742", "name": "BlackRock Finance, Inc.",
                "former_names": ["BlackRock Inc.|2024-09-26"]}
        ctx, session = _make_session_mock(single_returns=[None, {"id": "sec:0001364742"}, held])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.moved_on", return_value="moved"):
            assert _upsert_entity("BlackRock", None, None, None, "Q219635", sec_cik="0001364742") is None
        assert not any("SET e.wikidata_id" in c.args[0] for c in session.run.call_args_list)

    def test_the_related_gate_asks_the_same(self):
        from app.scraper.runner import _resolve_related_company
        ctx, _ = _make_session_mock(single_returns=[None, {"id": "sec:0000038777"}, {**self.HELD, "wikidata_id": "Q744683"}])
        with patch("app.database.db.get_session", ctx), \
             patch("app.scraper.register_pointer.moved_on", return_value=None) as moved:
            assert _resolve_related_company({"qid": "Q744683", "name": "Franklin Templeton Investments",
                                             "sec_ciks": ["0000038777"]}) == "sec:0000038777"
        moved.assert_called_once()


def _id_lookups(session) -> list[tuple[str, str]]:
    """The (field, value) of every `resolve_entity_id` lookup the session ran, in order."""
    import re
    out = []
    for c in session.run.call_args_list:
        m = re.search(r"WHERE e\.(\w+) = \$v RETURN e\.id AS id LIMIT 1", c.args[0])
        if m:
            out.append((m.group(1), c.kwargs.get("v")))
    return out


class TestTheLookupAsksTheIdsAsThePointerDoes:
    """The lookup that finds an item's node asks several stated LEIs in the
    pointer's order (`ordered_leis`: the parent per GLEIF first, the item's
    names as the tie-break). Asked in Wikidata's order, Barclays' Q245343 took
    the Bank twice over, and #554's pointer order was never reached because
    the lookup found the node first (findings item 61, 2026-11-06 rebuild).
    The CIK stays ahead of the LEI: on dev, Chevron's and WesBanco's items
    state a subsidiary's LEI next to the parent's CIK (guard, item 66)."""

    _BANK, _PLC = "G5GSEF7VJP5I7OUK5573", "213800LBQA1Y9L22JB70"

    def test_the_cik_stays_ahead_of_the_lei(self):
        # Chevron's Q319642: CIK 0000093410 (Chevron Corp) + LEI VA8TZDWPEZYU430RZ444
        # (Chevron U.S.A. Inc., a subsidiary); both nodes exist — the filer's wins
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": "sec:0000093410"}, {"lei_id": None, "sec_cik": "0000093410", "name": "CHEVRON CORP"},
            {"name": "CHEVRON CORP", "cred": 98, "aliases": None, "descr": None},
            {"lei": None, "wid": "Q319642", "cik": "0000093410"}])          # the re-key check after the write
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.attach_stated_lei", return_value=None):
            eid = _upsert_entity("Chevron", None, None, None, "Q319642",
                                 lei="VA8TZDWPEZYU430RZ444", sec_cik="0000093410")
        assert eid == "sec:0000093410"
        assert _id_lookups(session) == [("wikidata_id", "Q319642"), ("sec_cik", "0000093410")]

    def test_several_stated_leis_are_looked_up_in_the_pointers_order(self):
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": f"lei:{self._PLC}"}, {"lei_id": self._PLC, "sec_cik": None, "name": "BARCLAYS PLC"},
            {"name": "BARCLAYS PLC", "cred": 92, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.register_pointer.ordered_leis", return_value=[self._PLC, self._BANK]) as order:
            eid = _upsert_entity("Barclays", None, None, None, "Q245343", aliases=["Barclays PLC", "Barclays Bank"],
                                 lei=[self._BANK, self._PLC])
        assert eid == f"lei:{self._PLC}"
        assert _id_lookups(session)[1] == ("lei_id", self._PLC), "the stated order was asked, not the pointer's"
        order.assert_called_once_with([self._BANK, self._PLC], ["Barclays", "Barclays PLC", "Barclays Bank"])

    def test_a_single_stated_lei_asks_the_pointer_nothing(self):
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": f"lei:{self._PLC}"}, {"lei_id": self._PLC, "sec_cik": None, "name": "BARCLAYS PLC"},
            {"name": "BARCLAYS PLC", "cred": 92, "aliases": None, "descr": None}])
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.legal_identity.gleif_parents") as parents:
            _upsert_entity("Barclays PLC", None, None, None, "Q245343", lei=self._PLC)
        parents.assert_not_called()

    def test_a_related_company_is_looked_up_the_same_way(self):
        from app.scraper.runner import _resolve_related_company
        ctx, session = _make_session_mock(single_returns=[
            None, {"id": f"lei:{self._PLC}"},
            {"lei_id": self._PLC, "sec_cik": None, "name": "BARCLAYS PLC", "wikidata_id": "Q245343"}])
        with patch("app.database.db.get_session", ctx), \
             patch("app.scraper.register_pointer.ordered_leis", return_value=[self._PLC, self._BANK]) as order:
            gate = _resolve_related_company({"qid": "Q245343", "name": "Barclays", "aliases": ["Barclays PLC"],
                                             "leis": [self._BANK, self._PLC]})
        assert gate == f"lei:{self._PLC}"
        assert _id_lookups(session) == [("wikidata_id", "Q245343"), ("lei_id", self._PLC)]
        order.assert_called_once_with([self._BANK, self._PLC], ["Barclays", "Barclays PLC"])


class TestSecIndustry:
    """EDGAR's SIC code becomes the SEC's statement of the filer's industry
    (app.industry), for the target, its filing investors, and the holdings
    scrape's filer and subjects — every entity upserted with a CIK."""

    def test_the_filers_sic_is_recorded_with_its_provenance(self):
        from app.scraper.ownership_filings import _record_sec_industry
        with patch("app.scraper.sec_filer.fetch_filer_sic", return_value=("3711", "Motor Vehicles & Passenger Car Bodies")), \
             patch("app.industry.record") as rec:
            _record_sec_industry("e1", "0001318605", "src")
        rec.assert_called_once()
        args, kw = rec.call_args
        assert args == ("e1", "us-sic", "3711", "Motor Vehicles & Passenger Car Bodies")
        assert kw["source_id"] == "src" and "CIK=0001318605" in kw["source_url"]
        assert len(kw["source_date"]) == 10

    def test_no_cik_or_no_code_writes_nothing(self):
        from app.scraper.ownership_filings import _record_sec_industry
        with patch("app.scraper.sec_filer.fetch_filer_sic", return_value=None) as fetch, \
             patch("app.industry.record") as rec:
            _record_sec_industry("e1", None, "src")
            fetch.assert_not_called()
            _record_sec_industry("e1", "0000000001", "src")
            fetch.assert_called_once()
        rec.assert_not_called()

    def test_the_company_scrape_records_the_target(self):
        """The write phase records the target's SIC right after upserting it."""
        from app.scraper import graph_writer, ownership_filings, runner_sec
        data = {"name": "Tesla, Inc.", "cik": "0001318605", "ownership_filings": [], "executives": []}
        recorded = []
        with patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
             patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch.object(graph_writer, "_ensure_source", return_value="src"), \
             patch.object(graph_writer, "_upsert_entity_by_name", return_value="tesla-id"), \
             patch.object(ownership_filings, "_record_sec_industry", side_effect=lambda *a: recorded.append(a)), \
             patch("app.database.db.get_session") as get_session:
            get_session.return_value.__enter__.return_value.run.return_value = []
            try:
                runner_sec._write_sec_edgar("Tesla, Inc.", data, "US")
            except Exception:  # noqa: BLE001 - later phases need more fakes; the record comes first
                pass
        assert recorded[0] == ("tesla-id", "0001318605", "src")


class TestClassEndInTheScrape:
    """Findings item 99: the company scrape ends the 13D/G holdings in the
    target whose shares ceased, and those its own ownership table no longer
    names — from the target's own EDGAR list."""

    def _scrape(self, data, refused=None, lost=None):
        from app.scraper import graph_writer, ownership_filings, runner_sec
        ends = [{"date": "2020-04-01", "form": "25-NSE", "class": "Common Stock", "url": "u"}]

        def class_ends(cik, subs, of_class):
            of_class.extend([refused] if refused else [])
            if lost:
                raise lost
            return ends
        with patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
             patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
             patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
             patch.object(graph_writer, "_ensure_source", return_value="src"), \
             patch.object(graph_writer, "_upsert_entity_by_name", return_value="sprint-id"), \
             patch.object(ownership_filings, "_record_sec_industry"), \
             patch("app.scraper.sec_writer.close_reported_by_parent"), \
             patch("app.scraper.sec_client._submissions", return_value={"subs": 1}) as subs, \
             patch("app.scraper.sec_class_end.class_ends", side_effect=class_ends) as read, \
             patch("app.scraper.sec_writer.close_at_class_end", return_value=1) as close, \
             patch("app.scraper.table_pass.read_table_and_close", return_value={}) as table, \
             patch("app.database.db.get_session") as get_session:
            get_session.return_value.__enter__.return_value.run.return_value = []
            try:
                runner_sec._write_sec_edgar("Sprint", data, "US")
            except Exception:  # noqa: BLE001 - later phases need more fakes; the rule runs before them
                pass
        self.subs, self.table = subs, table
        return read, close, ends

    def test_the_targets_class_ends_are_read_and_applied(self):
        read, close, ends = self._scrape({"name": "SPRINT Corp", "cik": "0000101830",
                                          "ownership_filings": [], "executives": []})
        # one submissions read serves both rules
        self.subs.assert_called_once_with("0000101830")
        read.assert_called_once_with("0000101830", {"subs": 1}, [])
        # before the table is read, and once more behind the insiders' holdings
        assert close.call_args_list == [call("sprint-id", ends, [])] * 2
        # the issuer's own scrape also writes its table's holders (findings item 86)
        self.table.assert_called_once_with("sprint-id", "0000101830", {"subs": 1}, write=True, source_id="src",
                                                  exited=None, insiders=[])

    def test_the_ends_of_one_class_reach_the_closer_apart(self):
        # findings item 351: the issuer is held on, one of its classes is not
        live = {"date": "2025-12-15", "class": "Series C Liberty Live Common Stock"}
        _, close, ends = self._scrape({"name": "SPRINT Corp", "cik": "0000101830",
                                       "ownership_filings": [], "executives": []}, refused=live)
        assert close.call_args_list == [call("sprint-id", ends, [live])] * 2

    def test_a_list_read_halfway_ends_nothing(self):
        live = {"date": "2025-12-15", "class": "Series C Liberty Live Common Stock"}
        _, close, _ = self._scrape({"name": "SPRINT Corp", "cik": "0000101830", "ownership_filings": [],
                                    "executives": []}, refused=live, lost=RuntimeError("timeout"))
        close.assert_called_once_with("sprint-id", [], [])

    def test_the_seat_holders_asked_once_more_get_both_kinds_of_end(self):
        from app.scraper import runner_sec
        end, live = {"date": "2020-04-01"}, {"date": "2025-12-15", "class": "Series C Liberty Live Common Stock"}

        def class_ends(cik, subs, of_class):
            assert (cik, subs) == ("0000101830", {"subs": 1})
            of_class.append(live)
            return [end]
        with patch("app.scraper.sec_client._submissions", return_value={"subs": 1}), \
             patch("app.scraper.sec_class_end.class_ends", side_effect=class_ends), \
             patch("app.scraper.sec_writer.close_at_class_end") as close:
            runner_sec._end_with_their_class("sprint-id", "0000101830", "SPRINT Corp")
        close.assert_called_once_with("sprint-id", [end], [live])

    def test_no_cik_no_read(self):
        read, close, _ = self._scrape({"name": "SPRINT Corp", "cik": None,
                                       "ownership_filings": [], "executives": []})
        read.assert_not_called()
        close.assert_called_once_with("sprint-id", [], [])      # nothing to apply
        self.table.assert_not_called()

    def test_a_scrape_that_lost_its_owners_leaves_the_table_alone(self):
        """Findings item 156: the table step reads "no statement covers this
        holder" off what the scrape just wrote. Morgan Stanley's owners were
        lost to a read timeout (rebuild 2026-11-24) and the proxy's "BlackRock,
        Inc." was written beside the 13G/A the retry then read."""
        read, close, ends = self._scrape({"name": "SPRINT Corp", "cik": "0000101830", "ownership_filings": [],
                                          "executives": [], "failed_sections": ["13D/G owners"]})
        self.table.assert_not_called()
        close.assert_called_with("sprint-id", ends, [])         # the class ends do not depend on the owners

    @pytest.mark.parametrize("lost", [["insiders"], ["holdings", "F-6 ADS CUSIP"], []])
    def test_another_lost_section_does_not_hold_the_table_back(self, lost):
        self._scrape({"name": "SPRINT Corp", "cik": "0000101830", "ownership_filings": [],
                      "executives": [], "failed_sections": lost})
        self.table.assert_called_once()

    def test_the_section_is_named_as_the_client_names_it(self):
        from app.scraper import runner_sec, sec_client
        assert runner_sec._owners_were_lost({"failed_sections": [sec_client.SECTION_OWNERS]})
        assert not runner_sec._owners_were_lost({}) and not runner_sec._owners_were_lost({"failed_sections": None})


# ── One CIK, one vertex type (findings item 21) ──────────────────────────────

class TestOneCikOneVertexType:
    """A CIK is one filer, a human being or a company: Embraer became a Person
    through its Form 4, Dondero an Entity through an HC code."""

    def test_a_stated_code_decides_and_a_suffix_vetoes_a_person(self):
        from app.scraper.ownership_filings import _is_individual
        with patch("app.scraper.ownership_filings._vertex_holding_cik", return_value="Person") as held, \
             patch("app.scraper.sec_filer.is_a_human_being", return_value=False), \
             patch("app.scraper.ownership_filings._person_by_record", return_value=False):
            assert _is_individual("Jane Doe", False, "1") is False
            assert _is_individual("Jane Doe", True, "1") is True
            assert _is_individual("Berkshire Hathaway Inc", True, "1") is False
        held.assert_not_called()                           # a stated code needs no lookup

    def test_the_record_lifts_the_veto_for_somebody_called_trust(self):
        # findings item 381
        from app.scraper.ownership_filings import _is_individual
        with patch("app.scraper.sec_filer.is_a_human_being", side_effect=lambda cik, name: name == "Jane Trust") as asked:
            assert _is_individual("Jane Trust", True, "0009990001") is True
            assert _is_individual("Example Family Trust", True, "0009990001") is False
            assert asked.call_args_list[0].args == ("0009990001", "Jane Trust")

    @pytest.mark.parametrize("rec, held, company", [
        ({"name": "Jane M Bank", "is_company": False}, None, False),          # the reader asked EDGAR's record
        ({"name": "Jane M Bank", "is_company": False}, "Entity", True),       # one vertex per number, whatever it is
        ({"name": "Eversource Energy", "is_company": True}, None, True),
        ({"name": "Jane M Bank"}, None, True), ({"name": "Jane Doe"}, None, False)])     # nobody told: the name
    def test_whether_a_form_4_filer_is_a_company(self, rec, held, company):
        from app.scraper.runner_sec import _is_company
        with patch("app.scraper.ownership_filings._vertex_holding_cik", return_value=held):
            assert _is_company({**rec, "person_cik": "0009990001"}) is company

    def test_without_a_code_the_vertex_holding_the_cik_decides(self):
        from app.scraper.ownership_filings import _is_individual
        with patch("app.scraper.ownership_filings._vertex_holding_cik", return_value="Person"):
            assert _is_individual("Dondero James D", None, "0001228922") is True
        with patch("app.scraper.ownership_filings._vertex_holding_cik", return_value="Entity"):
            assert _is_individual("Dondero James D", None, "0001228922") is False
        with patch("app.scraper.ownership_filings._vertex_holding_cik", return_value=None):
            assert _is_individual("Dondero James D", None, "0001228922") is True     # the name
            assert _is_individual("NexPoint Advisors, L.P.", None, None) is False

    def _told(self, name, record, holder=None, stated=False, cik="1522587", human=False):
        """`_is_individual` for a statement with an entity's code, EDGAR's
        record of the filer and the person holding the CIK given. ``human``:
        the record gives nothing a company's would."""
        from app.scraper.ownership_filings import _is_individual
        ctx, session = _make_session_mock()
        session.run.return_value = [{"n": holder}] if holder else []
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_filer.is_a_human_being", return_value=human), \
             patch("app.scraper.sec_filer.fetch_filer_name", return_value=record) as fetched:
            got = _is_individual(name, stated, cik)
        self.asked = [c.args for c in fetched.call_args_list]
        return got

    @pytest.mark.parametrize("name, record", [
        ("Bruce Schanzer", "Schanzer Bruce J"), ("JOHN FICHTHORN", "FICHTHORN JOHN"), ("Kenneth M Reed", "Reed Kenneth M")])
    def test_an_entity_code_does_not_beat_the_filers_record(self, name, record):
        # findings item 341: the three persons that stood as companies on dev
        assert self._told(name, record) is True
        assert self.asked == [("0001522587",)]

    @pytest.mark.parametrize("name, record", [
        ("Morgan Stanley", "MORGAN STANLEY"), ("Link Co", "Link Co"), ("Kenneth M Reed", None), ("Morgan S Stanley", "MORGAN STANLEY"),
        ("Bruce Schanzer", "Schanzer Robert J"), ("Chitrakar Paras", "Chitrakar Paras")])
    def test_a_name_as_the_record_has_it_leaves_the_code_its_word(self, name, record):
        assert self._told(name, record) is False

    def test_the_rest_of_the_record_tells_a_name_in_its_own_order(self):
        # findings item 381: "OO" on the one Schedule 13D about Dave Inc.; the record gives a mailing address alone
        assert self._told("Chitrakar Paras", "Chitrakar Paras", human=True) is True and self.asked == []

    def test_the_person_holding_the_cik_under_these_words_stays_one(self):
        assert self._told("Dondero James D", "DONDERO JAMES D", holder="James D. Dondero") is True
        # an estate files under the number of the one who died: another name
        assert self._told("Estate Warren Buffett", "Estate of Warren E. Buffett, Deceased", holder="Warren Buffett") is False

    def test_nothing_is_asked_where_the_name_or_the_code_decides(self):
        assert self._told("Berkshire Hathaway Inc", "Schanzer Bruce J") is False and self.asked == []
        assert self._told("Bruce Schanzer", "Schanzer Bruce J", stated=True) is True and self.asked == []
        assert self._told("Bruce Schanzer", "Schanzer Bruce J", cik=None) is False and self.asked == []

    @pytest.mark.parametrize("name, signed, record, shown", [
        # findings item 368: a trustee who files a Form 13F in their own name
        ("DOE JANE M", "Jane M. Doe", filer_records.person("DOE JANE M"), ("Jane M. Doe", "document")),
        ("DOE JANE M", "Richard Roe", filer_records.person("DOE JANE M"), ("Jane M Doe", "record")),           # an employee signs
        ("DOE JANE M", None, filer_records.person("DOE JANE M"), ("Jane M Doe", "record")),
        ("DOE JANE M TRUSTEE", None, filer_records.person("DOE JANE M TRUSTEE"), ("Jane M Doe", "record")),
        ("Jane M. Doe", "Richard Roe", filer_records.person("DOE JANE M"), ("Jane M. Doe", "document")),       # the cover spells it
        ("BANK JANE M", None, filer_records.person("BANK JANE M"), ("Jane M Bank", "record")),
    ])
    def test_a_manager_who_is_a_person_is_written_as_one(self, name, signed, record, shown):
        from app.scraper.ownership_filings import write_manager
        with patch("app.scraper.sec_client._submissions", return_value=record), \
             patch("app.scraper.graph_writer._upsert_entity_by_name") as entity, \
             patch("app.scraper.graph_writer._upsert_person_by_name", return_value="p") as human:
            assert write_manager(name, "9990001", "sec", signed=signed, company_id="brk", country="US") == ("p", "Person")
        entity.assert_not_called()
        human.assert_called_once_with(shown[0], source_id="sec", sec_cik="9990001", name_basis=shown[1], company_id="brk")

    @pytest.mark.parametrize("name, record, asked", [
        ("Eversource Energy", filer_records.company("EVERSOURCE ENERGY"), True), ("BANK OF EXAMPLE", filer_records.company("BANK OF EXAMPLE"), True),
        ("Example Family Trust", filer_records.person("DOE JANE M"), False), ("Gigafund Management Company, LLC", None, False)])
    def test_any_other_manager_is_a_company(self, name, record, asked):
        from app.scraper.ownership_filings import write_manager
        with patch("app.scraper.sec_client._submissions", return_value=record) as fetched, \
             patch("app.scraper.graph_writer._upsert_entity_by_name", return_value="e") as entity, \
             patch("app.scraper.graph_writer._upsert_person_by_name") as human:
            assert write_manager(name, "9990001", "sec", signed="Jane Doe", company_id="brk", country="US") == ("e", "Entity")
        human.assert_not_called()
        entity.assert_called_once_with(name=name, entity_type="company", cik="9990001", source_id="sec", country="US")
        assert fetched.called is asked

    def test_the_vertex_lookup(self):
        from app.scraper.ownership_filings import _vertex_holding_cik
        ctx, session = _make_session_mock()
        session.run.return_value = [{"id": "sec:0001228922"}]
        with patch("app.scraper.runner.db.get_session", ctx):
            assert _vertex_holding_cik("1228922") == "Person"
        assert session.run.call_args.kwargs["cik"] == "0001228922"
        session.run.return_value = []
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.entity_resolution.resolve_entity_id", return_value="lei:X") as resolve:
            assert _vertex_holding_cik("0001355444") == "Entity"
        assert resolve.call_args.kwargs == {"sec_cik": "0001355444"}
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.entity_resolution.resolve_entity_id", return_value=None):
            assert _vertex_holding_cik("0001355444") is None
        assert _vertex_holding_cik(None) is None

    def _run(self, data, held):
        from app.scraper.runner_sec import run_scrape_sec_edgar
        people, entities, roles = [], [], []
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec"), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.sec_writer.stated_by_13dg", return_value=False), \
             patch("app.scraper.ownership_filings._vertex_holding_cik", side_effect=lambda cik: held.get(cik)), \
             patch("app.scraper.sec_writer._upsert_owns_sec"), \
             patch("app.scraper.sec_writer._upsert_role_sec", side_effect=lambda *a, **kw: roles.append(a)), \
             patch("app.scraper.graph_writer._upsert_person_by_name",
                   side_effect=lambda name, **kw: people.append((name, kw.get("sec_cik"))) or "p"), \
             patch("app.scraper.graph_writer._upsert_entity_by_name",
                   side_effect=lambda **kw: entities.append((kw["name"], kw.get("cik"))) or "e"):
            run_scrape_sec_edgar(data["name"])
        return people, entities, roles

    def test_an_hc_filer_already_a_person_stays_one(self):
        # NexPoint's 13D/A: DONDERO JAMES D, type HC — the code decides nothing
        data = {"cik": "0001620393", "name": "NexPoint", "executives": [],
                "ownership_filings": [{"investor_name": "Dondero James D", "investor_cik": "0001228922",
                                       "is_individual": None, "form_type": "SCHEDULE 13D/A",
                                       "stake_percent": 20.0}]}
        people, entities, _ = self._run(data, held={"0001228922": "Person"})
        assert people == [("Dondero James D", "0001228922")]
        assert ("Dondero James D", "0001228922") not in entities

    def test_a_form_4_cik_an_entity_holds_mints_no_person(self):
        data = {"cik": "0001823652", "name": "Eve Holding", "ownership_filings": [],
                "executives": [{"name": "S.a Embraer", "role": "Director", "person_cik": "0001355444",
                                "shares_owned": 220000000, "stake_percent": 70.0,
                                "source_url": "https://sec.gov/f4", "source_date": "2026-06-17"}]}
        people, entities, roles = self._run(data, held={"0001355444": "Entity"})
        assert people == [] and roles == []
        assert entities[-1] == ("S.a Embraer", "0001355444")   # the company, found by its CIK

    def test_a_company_director_seat_writes_nothing(self):
        # as Form 4 now names it: as filed, its legal form intact
        data = {"cik": "0001823652", "name": "Eve Holding", "ownership_filings": [],
                "executives": [{"name": "EMBRAER S.A.", "role": "Director", "person_cik": "0001355444",
                                "shares_owned": None}]}
        people, entities, roles = self._run(data, held={})
        assert people == [] and roles == []
        assert ("EMBRAER S.A.", "0001355444") not in entities


# ── The Wikidata item by the id the node holds (findings item 7) ─────────────

class TestStoredWikidataItem:
    """Read by the id the database already holds before searching by name: the
    node's QID, else the item stating its CIK (P5531), else its LEI (P1278)."""

    def _run(self, stored, statements=None, company=lambda hits, kind: hits[0]["id"]):
        from app.scraper.runner import _stored_wikidata_item
        asked = []

        def fake_statement(prop, value):
            asked.append((prop, value))
            return (statements or {}).get((prop, value), [])
        with patch("app.scraper.runner_sec._stored_entity", return_value=stored), \
             patch("app.scraper.runner.search_by_statement", side_effect=fake_statement), \
             patch("app.scraper.runner.pick_candidate", side_effect=company):
            return _stored_wikidata_item("Wells Fargo & Company/Mn"), asked

    def test_no_node_means_the_name_search(self):
        assert self._run(None) == (None, [])

    def test_the_nodes_own_qid_comes_first(self):
        qid, asked = self._run({"id": "lei:X", "wikidata_id": "Q47099", "sec_cik": "0000912892"})
        assert qid == "Q47099" and asked == []

    def test_the_cik_finds_the_item(self):
        qid, asked = self._run({"id": "sec:0000072971", "sec_cik": "0000072971"},
                               {("P5531", "0000072971"): [{"id": "Q744149"}]})
        assert qid == "Q744149" and asked == [("P5531", "0000072971")]

    def test_an_unpadded_cik_is_tried_too(self):
        qid, asked = self._run({"id": "sec:0000072971", "sec_cik": "0000072971"},
                               {("P5531", "72971"): [{"id": "Q744149"}]})
        assert qid == "Q744149" and asked == [("P5531", "0000072971"), ("P5531", "72971")]

    def test_the_lei_when_the_cik_names_nothing(self):
        qid, asked = self._run({"id": "lei:L", "sec_cik": "0000000001", "lei_id": "529900VBK42Y5HHRMD23"},
                               {("P1278", "529900VBK42Y5HHRMD23"): [{"id": "Q219635"}]})
        assert qid == "Q219635" and asked[-1] == ("P1278", "529900VBK42Y5HHRMD23")

    def test_two_items_on_one_id_are_left_to_the_name(self):
        qid, _ = self._run({"id": "sec:1", "sec_cik": "0000000001"},
                           {("P5531", "0000000001"): [{"id": "Q1"}, {"id": "Q2"}]})
        assert qid is None

    def test_an_id_found_item_must_still_be_a_company(self):
        # GitLab's CIK sits on the software item
        qid, _ = self._run({"id": "sec:0001653482", "sec_cik": "0001653482"},
                           {("P5531", "0001653482"): [{"id": "Q16639197"}]},
                           company=lambda hits, kind: None)
        assert qid is None

    def test_a_lookup_that_could_not_be_asked_is_not_left_to_the_name(self):
        # findings item 302: "too busy" on TSMC's CIK, and the name found another item
        from app.scraper.runner import _stored_wikidata_item
        with patch("app.scraper.runner_sec._stored_entity", return_value={"id": "sec:1", "sec_cik": "0000000001"}), \
             patch("app.scraper.runner.search_by_statement", side_effect=RuntimeError("too busy")), \
             pytest.raises(RuntimeError, match="too busy"):
            _stored_wikidata_item("X")

    def test_nor_when_the_cik_named_nothing_and_the_lei_could_not_be_asked(self):
        from app.scraper.runner import _stored_wikidata_item

        def statement(prop, value):
            if prop == "P1278":
                raise RuntimeError("too busy")
            return []
        with patch("app.scraper.runner_sec._stored_entity",
                   return_value={"id": "lei:L", "sec_cik": "0000000001", "lei_id": "529900VBK42Y5HHRMD23"}), \
             patch("app.scraper.runner.search_by_statement", side_effect=statement), \
             pytest.raises(RuntimeError):
            _stored_wikidata_item("X")


# ── A name without its legal form, held to a name's standard (item 7) ────────

class TestItemByPlainName:
    def _run(self, query, hits, companies=None, country=None):
        from app.scraper.runner import _item_by_plain_name
        asked = []

        def fake_search(q, limit=5):
            asked.append(q)
            return hits
        facts = {h["id"]: {"is_company": h["id"] in (companies if companies is not None
                                                      else [x["id"] for x in hits])} for h in hits}
        with patch("app.scraper.runner.search_entity", side_effect=fake_search), \
             patch("app.scraper.runner.search_entity_in_country",
                   side_effect=lambda q, c: asked.append((q, c)) or hits), \
             patch("app.scraper.runner.classify_candidates", side_effect=lambda qids: facts):
            return _item_by_plain_name(query, country), asked

    def test_the_label_without_the_legal_form_is_taken(self):
        qid, asked = self._run("Lone Pine Capital Llc", [{"id": "Q22023125", "label": "Lone Pine Capital"}])
        assert qid == "Q22023125" and asked == ["lone pine capital"]

    def test_the_country_stays_part_of_the_question(self):
        _, asked = self._run("Lone Pine Capital Llc", [], country="US")
        assert asked == [("lone pine capital", "US")]

    def test_an_alias_or_a_longer_label_is_not_the_name(self):
        assert self._run("SmartStop Self Storage REIT, Inc.",
                         [{"id": "Q108738738", "label": "SmartStop Self Storage"}])[0] is None
        # the hit matched by an alias: the label is another name
        assert self._run("Delek US Holdings Inc", [{"id": "Q104664954", "label": "Delek US"}])[0] is None

    def test_one_word_is_not_enough(self):
        # "Inter & Co, Inc." → "inter", which Inter Milan answers
        qid, asked = self._run("Inter & Co, Inc.", [{"id": "Q631", "label": "Inter"}])
        assert qid is None and asked == []

    def test_a_name_with_nothing_to_drop_is_not_asked_again(self):
        assert self._run("lone pine capital", [{"id": "Q1", "label": "Lone Pine Capital"}]) == (None, [])

    def test_it_must_be_a_company_and_the_only_one(self):
        hit = [{"id": "Q1", "label": "Harris Associates"}]
        assert self._run("Harris Associates L P", hit, companies=[])[0] is None
        two = hit + [{"id": "Q2", "label": "Harris Associates"}]
        assert self._run("Harris Associates L P", two)[0] is None
        # a non-company namesake beside the one company does not block it
        assert self._run("Harris Associates L P", two, companies=["Q2"])[0] == "Q2"


class TestRunScrapeNameFallback:
    def _run(self, raw_hits, plain):
        from app.scraper.runner import run_scrape
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner._stored_wikidata_item", return_value=None), \
             patch("app.scraper.runner_sec._stored_entity", return_value=None), \
             patch("app.scraper.runner.search_entity", return_value=raw_hits), \
             patch("app.scraper.runner.pick_candidate", return_value=None), \
             patch("app.scraper.runner._item_by_plain_name", return_value=plain) as fallback, \
             patch("app.scraper.runner._scrape_node") as node, \
             patch("app.scraper.graph_writer._ensure_source", return_value="src"):
            return run_scrape("Lone Pine Capital Llc", depth=0), fallback, node

    def test_the_fallback_runs_when_the_name_finds_nothing(self):
        out, fallback, node = self._run([], "Q22023125")
        assert out["wikidata_id"] == "Q22023125" and node.call_args.args[0] == "Q22023125"

    def test_the_statuses_stay_what_they_were(self):
        assert self._run([], None)[0]["status"] == "no_results"
        assert self._run([{"id": "Q1"}], None)[0]["status"] == "not_a_company"


class TestStoredPersonItem:
    def _run(self, query, rows, human=True):
        from app.scraper.runner import _stored_person_item
        with patch("app.db.arcadedb.run_sql", return_value=rows), \
             patch("app.scraper.runner.pick_candidate",
                   side_effect=lambda hits, kind: hits[0]["id"] if human else None):
            return _stored_person_item(query)

    def test_the_one_person_of_that_name_gives_their_qid(self):
        assert self._run("Musk Elon", [{"id": "wd:Q317521", "full_name": "Elon Musk",
                                        "wikidata_id": "Q317521"}]) == "Q317521"

    def test_a_namesake_makes_it_the_name_search(self):
        rows = [{"id": "a", "full_name": "John Smith", "wikidata_id": "Q1"},
                {"id": "b", "full_name": "John Smith", "wikidata_id": None}]
        assert self._run("John Smith", rows) is None

    def test_another_name_or_no_qid_gives_nothing(self):
        assert self._run("Elon Musk", [{"id": "a", "full_name": "Elon R Musk", "wikidata_id": "Q3"}]) is None
        assert self._run("Elon Musk", [{"id": "a", "full_name": "Elon Musk", "wikidata_id": None}]) is None

    def test_the_item_must_still_be_human(self):
        assert self._run("Elon Musk", [{"id": "a", "full_name": "Elon Musk", "wikidata_id": "Q3"}],
                         human=False) is None

    def test_a_failed_lookup_is_the_name_search(self):
        from app.scraper.runner import _stored_person_item
        with patch("app.db.arcadedb.run_sql", side_effect=RuntimeError("down")):
            assert _stored_person_item("Elon Musk") is None


# ── Every subsidiary, in a fixed order (findings item 24) ────────────────────

class TestSubsidiaryOrder:
    """SPARQL returns an item's subsidiaries in no fixed order, and the first
    15 were all that was read: Alcon, Nestlé's 20th of 23, fell inside on one
    run and outside on the next. All are read now; only the recursion is
    capped, after a fixed order."""

    PARENT = {"qid": "Q160746", "name": "Nestlé", "description": "", "instances": ["Q4830453"],
              "country": "CH", "founded": None, "revenue": None, "parents": [], "ceos": [],
              "owners": [], "officers": [], "successors": [], "predecessors": []}

    def _subs(self, n_unidentified=20, n_identified=3):
        subs = [{"qid": f"Q{1000 + i}", "name": f"Unknown {i}", "instances": []} for i in range(n_unidentified)]
        subs += [{"qid": f"Q{500 + i}", "name": f"Known {i}", "instances": [], "lei": f"LEI{i:017d}"}
                 for i in range(n_identified)]
        subs.append({"qid": "Q684825", "name": "Alcon", "instances": [], "lei": "549300LDT5AP8S0NBM78",
                     "since": "1977-00-00", "until": "2010-00-00"})
        return subs

    def _scrape(self, subs, depth):
        from app.scraper.runner import _scrape_node
        owns, fetched = [], []

        def company(qid):
            fetched.append(qid)
            return {**self.PARENT, "qid": qid, "name": qid, "subsidiaries": subs if qid == "Q160746" else []}
        ctx, _ = _make_session_mock()
        with patch("app.scraper.runner.fetch_company_data", side_effect=company), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner._resolve_related_company",
                   side_effect=lambda rel: None if rel.get("lei") else False), \
             patch("app.scraper.runner._upsert_entity", side_effect=lambda **kw: "id-" + kw["wikidata_id"]), \
             patch("app.scraper.runner._upsert_owns", side_effect=lambda a, b, *x, **kw: owns.append(b)):
            counts = {}
            _scrape_node("Q160746", depth, set(), [], "src", counts=counts)
        return owns, fetched[1:], counts

    def test_every_identified_subsidiary_is_written_however_many_precede_it(self):
        owns, _, counts = self._scrape(self._subs(), depth=1)
        assert owns == ["id-Q500", "id-Q501", "id-Q502", "id-Q684825"]   # current first, Alcon (ended) last
        assert counts["skipped_unidentified"] == 20

    def test_the_order_does_not_depend_on_the_rows(self):
        subs = self._subs()
        assert self._scrape(subs, 1)[0] == self._scrape(list(reversed(subs)), 1)[0]

    def test_only_the_recursion_is_capped(self):
        from unittest.mock import patch as p
        from app.scraper import runner
        subs = self._subs(n_unidentified=0, n_identified=5)
        with p.object(runner, "MAX_SUBSIDIARIES_FOLLOWED", 2):
            owns, followed, _ = self._scrape(subs, depth=2)
        assert len(set(owns) - {"id-Q160746"}) == 6                   # all six written (a followed one twice: its parent wires up again)
        assert followed == ["Q500", "Q501"]                            # two followed down, the first two

    def test_the_order_key(self):
        from app.scraper.runner import _subsidiary_order
        rows = [{"qid": "Q99"}, {"qid": "Q10", "until": "2010-00-00", "lei": "X"},
                {"qid": "Q9", "sec_cik": "0000000001"}, {"qid": "Q100", "lei": "Y"},
                {"qid": "Q50", "lei": "Z", "until": "2999-06-30"}]          # until a day ahead: still held (item 415)
        assert [r["qid"] for r in sorted(rows, key=_subsidiary_order)] == ["Q9", "Q50", "Q100", "Q10", "Q99"]


class TestTheParentRuleRunsAfterACompanyScrape:
    """Findings item 34: a scrape writes the company's owners and the companies
    it reports; a subsidiary's 13D/G its parent's newer one replaces ends on
    either side, and a list of this company's subsidiaries may already stand."""

    def test_the_owners_the_holdings_and_the_subsidiaries_are_settled(self):
        from app.scraper.runner_sec import run_scrape_sec_edgar
        data = {"cik": "0002012383", "name": "BlackRock, Inc.", "ownership_filings": [], "executives": [],
                "holdings": [{"subject_name": "DAVITA INC.", "subject_cik": "0000927066",
                              "stake_percent": 5.58, "file_date": "2025-04-25", "filing_type": "13G/A"}]}
        ids = {"BlackRock, Inc.": "blk", "DAVITA INC.": "dva"}
        ctx, _ = _make_session_mock()
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec"), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", side_effect=lambda **kw: ids[kw["name"]]), \
             patch("app.scraper.sec_writer._upsert_owns_sec"), \
             patch("app.scraper.graph_writer.set_scrape_target"), \
             patch("app.scraper.graph_writer.settings.SCRAPER_GEOCODE_ENABLED", False), \
             patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0) as rule:
            # no database: the freshness stamp and the geocoder are stubbed
            run_scrape_sec_edgar("BlackRock")
        calls = [c.kwargs for c in rule.call_args_list]
        assert {"owned_id": "blk"} in calls and {"owned_id": "dva"} in calls
        assert {"parent_id": "blk"} in calls


class TestTheFinalReportReachesTheWriter:
    """Findings item 35: every 13D/G write of a company scrape passes the
    filer's last-report day on — the owner, the voting group and the company's
    own holdings (run_sec_holdings is covered by its integration test)."""

    def _run(self, data):
        from app.scraper.runner_sec import run_scrape_sec_edgar
        ids = {"Tesla": "tsla", "Tesla, Inc.": "tsla", "Blackrock, Inc.": "blk", "Nvidia Corp": "nvda",
               "Member Fund": "mem"}
        ctx, _ = _make_session_mock()
        owns: list[dict] = []
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec"), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", side_effect=lambda **kw: ids.get(kw["name"], "x")), \
             patch("app.scraper.sec_writer._upsert_voting_group", return_value="grp"), \
             patch("app.scraper.sec_writer._group_member_cik", return_value=None), \
             patch("app.scraper.sec_writer._upsert_group_membership"), \
             patch("app.scraper.sec_writer._settle_group_membership"), \
             patch("app.scraper.sec_writer._retire_superseded_bloc_edge"), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)), \
             patch("app.scraper.graph_writer.set_scrape_target"), \
             patch("app.scraper.graph_writer.settings.SCRAPER_GEOCODE_ENABLED", False), \
             patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0):
            run_scrape_sec_edgar("Tesla")
        return {kw["owner_id"]: kw.get("final_report") for kw in owns}

    def test_the_owner_the_group_and_the_holdings(self):
        data = {"cik": "0001318605", "name": "Tesla, Inc.", "executives": [],
                "ownership_filings": [
                    {"investor_name": "Blackrock, Inc.", "investor_cik": "0002012383", "form_type": "SCHEDULE 13G/A",
                     "filing_type": "13G/A", "stake_percent": 4.96, "file_date": "2026-10-27",
                     "is_individual": False, "final_report": "2026-09-30"},
                    {"investor_name": "Member Fund", "investor_cik": "0000000001", "form_type": "SCHEDULE 13D/A",
                     "filing_type": "13D/A", "stake_percent": None, "bloc_percent": 4.0,
                     "file_date": "2026-05-01", "is_individual": False, "final_report": "2026-04-30",
                     "group_members": [{"name": "Other Fund", "cik": None, "type_code": "PN"}],
                     "voting_pact": True}],
                "holdings": [{"subject_name": "Nvidia Corp", "subject_cik": None, "stake_percent": 4.1,
                              "file_date": "2026-08-01", "filing_type": "13G/A", "final_report": "2026-06-30"}]}
        got = self._run(data)
        assert got["blk"] == "2026-09-30"
        assert got["grp"] == "2026-04-30"
        assert got["tsla"] == "2026-06-30"


class TestTheGroupsEdgeIsTypedByItsBloc:
    """Findings item 204 (option A, 2026-12-04): a voting group's or joint
    filing's edge is typed by the bloc's voting power, not by the filer's own
    percentage — the Schwartz family's 97.2 % of Bio-Rad read 'minority'."""

    @pytest.mark.parametrize("bloc, filed, want", [
        (97.2, "minority", "majority"),        # Bio-Rad: the filer's own row said minority
        (50.9, "minority", "majority"),        # EchoStar
        (26.7, "minority", "controlling"),     # America Movil
        (81.9, "controlling", "majority"),     # Eve: a 13D's form fallback
        (19.99, "controlling", "minority"),    # Jade: under 20 % is minority, 13D or not
        (100.0, "majority", "full"),
        (None, "controlling", "controlling"),  # no bloc figure: the filing's type stays
        (None, None, "unknown"),
    ])
    def test_the_rule(self, bloc, filed, want):
        from app.scraper.ownership_filings import group_ownership_type
        assert group_ownership_type(bloc, filed) == want

    def _group_edge(self, filing):
        from app.scraper.runner_sec import run_scrape_sec_edgar
        ids = {"Bio-Rad Laboratories Inc": "bio", "Norman D. Schwartz": "nds"}
        ctx, _ = _make_session_mock()
        owns: list[dict] = []
        data = {"cik": "0000012208", "name": "Bio-Rad Laboratories Inc", "executives": [],
                "ownership_filings": [filing], "holdings": []}
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec"), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", side_effect=lambda **kw: ids.get(kw["name"], "x")), \
             patch("app.scraper.graph_writer._upsert_person_by_name", return_value="nds"), \
             patch("app.scraper.sec_writer._upsert_voting_group", return_value="grp"), \
             patch("app.scraper.sec_writer._group_member_cik", return_value=None), \
             patch("app.scraper.sec_writer._upsert_group_membership"), \
             patch("app.scraper.sec_writer._settle_group_membership"), \
             patch("app.scraper.sec_writer._retire_superseded_bloc_edge"), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)), \
             patch("app.scraper.graph_writer.set_scrape_target"), \
             patch("app.scraper.graph_writer.settings.SCRAPER_GEOCODE_ENABLED", False), \
             patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0):
            run_scrape_sec_edgar("Bio-Rad")
        return next(kw for kw in owns if kw["owner_id"] == "grp")

    FILING = {"investor_name": "Norman D. Schwartz", "investor_cik": "0001234567", "form_type": "SCHEDULE 13D/A",
              "filing_type": "13D/A", "stake_percent": 5.0, "bloc_percent": 97.2, "ownership_type": "minority",
              "file_date": "2026-02-10", "is_individual": True,
              "group_members": [{"name": "Schwartz Family Trust", "cik": None, "type_code": "OO"}]}

    def test_the_bloc_types_the_group_edge(self):
        edge = self._group_edge(dict(self.FILING))
        assert edge["bloc_percent"] == 97.2
        assert edge["ownership_type"] == "majority"
        assert edge["stake_percent"] is None

    def test_what_the_parties_hold_together_stands_before_the_filers_row(self):
        """First Citizens: 66.87 % of Class B in all, 16.08 % on the row of who files (findings item 376)."""
        edge = self._group_edge(dict(self.FILING, bloc_percent=None, stake_percent=16.08, voting_shares=161651,
                                     group_percent=66.87, group_shares=672184))
        assert (edge["bloc_percent"], edge["voting_shares"], edge["stake_percent"]) == (66.87, 672184, None)
        assert edge["ownership_type"] == "majority"

    def test_how_many_of_the_shares_are_the_parties_own(self):
        """AB InBev: its nine vote 1,031,561,286 and can sell 769,576,631 (findings item 394)."""
        edge = self._group_edge(dict(self.FILING, group_percent=52.3, group_shares=1031561286, group_owned=769576631))
        assert (edge["voting_shares"], edge["shares"]) == (1031561286, 769576631)
        # the two counts go together: one left out would leave the last statement's beside this one's
        edge = self._group_edge(dict(self.FILING, voting_shares=4929036))
        assert edge["voting_shares"] == edge["shares"] == 4929036

    def test_whether_its_count_may_hold_shares_still_to_be_issued(self):
        """What the group's statement says of its count is on the group's line, where the count is (findings item 252):
        of the parties' count, which may hold such shares where the filer's has none, and how many are issued (item 491)."""
        of_all = dict(self.FILING, counts_unissued=False, held_shares=7, group_counts_unissued=True, group_held_shares=5914720, group_held_percent=5.76)
        edge = self._group_edge(of_all)
        assert [edge[k] for k in ("counts_unissued", "held_shares", "held_percent")] == [True, 5914720, 5.76]
        edge = self._group_edge(dict(self.FILING, counts_unissued=True, held_shares=7, held_percent=1.0))
        assert [edge[k] for k in ("counts_unissued", "held_shares", "held_percent")] == [False, None, None]

    def test_the_filers_stake_stands_in_for_a_missing_voting_power(self):
        edge = self._group_edge(dict(self.FILING, bloc_percent=None, stake_percent=26.7))
        assert edge["bloc_percent"] == 26.7
        assert edge["ownership_type"] == "controlling"


class TestOnlyTheFilerSideDefersToARestatement:
    """Findings item 208: the company scrape's own holdings (filer side) pass
    `filed_figure_only`; its 13D/G holders (issuer side, which restates) do not."""

    def test_the_flag_per_side(self):
        from app.scraper.runner_sec import run_scrape_sec_edgar
        ids = {"Berkshire Hathaway Inc": "brk", "Lennar Corp": "len", "Some Fund": "fund"}
        ctx, _ = _make_session_mock()
        owns: list[dict] = []
        data = {"cik": "0001067983", "name": "Berkshire Hathaway Inc", "executives": [],
                "ownership_filings": [
                    {"investor_name": "Some Fund", "investor_cik": "0000000009", "form_type": "SCHEDULE 13G",
                     "filing_type": "13G", "stake_percent": 6.0, "file_date": "2026-02-01",
                     "denominator_date": "2026-11-16", "filed_stake_percent": 6.2, "is_individual": False}],
                "holdings": [{"subject_name": "Lennar Corp", "subject_cik": "0000920760", "stake_percent": 12.5,
                              "shares": 26034436, "file_date": "2026-11-14", "filing_type": "13G/A",
                              "held_shares": 20_000_000, "held_percent": 9.6}]}
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec"), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", side_effect=lambda **kw: ids.get(kw["name"], "x")), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)), \
             patch("app.scraper.graph_writer.set_scrape_target"), \
             patch("app.scraper.graph_writer.settings.SCRAPER_GEOCODE_ENABLED", False), \
             patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0):
            run_scrape_sec_edgar("Berkshire")
        flag = {(kw["owner_id"], kw["owned_id"]): kw.get("filed_figure_only", False) for kw in owns}
        assert flag[("brk", "len")] is True
        assert flag[("fund", "brk")] is False
        # … and the issuer side says what the statement it recalculated had filed (item 213)
        said = {(kw["owner_id"], kw["owned_id"]): kw.get("filed_stake_percent") for kw in owns}
        assert said[("fund", "brk")] == 6.2 and said[("brk", "len")] is None
        # … and the filer side hands on the shares its statement says are held (item 261)
        held = {(kw["owner_id"], kw["owned_id"]): (kw.get("held_shares"), kw.get("held_percent")) for kw in owns}
        assert held[("brk", "len")] == (20_000_000, 9.6)

    def test_the_issuer_side_hands_on_a_percent_stated_as_a_ceiling(self):
        """Findings item 291: "Less than 5%" reaches the writer with its word."""
        from app.scraper.runner_sec import run_scrape_sec_edgar
        ctx, _ = _make_session_mock()
        owns: list[dict] = []
        row = {"investor_cik": "0000000009", "form_type": "SC 13G/A", "filing_type": "13G/A", "stake_percent": 5.0,
               "file_date": "2009-02-13", "is_individual": False}
        data = {"cik": "0001329099", "name": "Baidu, Inc.", "executives": [], "holdings": [],
                "ownership_filings": [{**row, "investor_name": "UBS AG", "stake_is_upper_bound": True, "counts_unissued": True},
                                      {**row, "investor_name": "Some Fund", "investor_cik": "0000000010",
                                       "count_contradicts_percent": True}]}
        with patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.graph_writer._ensure_source", return_value="sec"), \
             patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
             patch("app.scraper.graph_writer._upsert_entity_by_name", side_effect=lambda **kw: kw["name"]), \
             patch("app.scraper.sec_writer._upsert_owns_sec", side_effect=lambda **kw: owns.append(kw)), \
             patch("app.scraper.graph_writer.set_scrape_target"), \
             patch("app.scraper.graph_writer.settings.SCRAPER_GEOCODE_ENABLED", False), \
             patch("app.scraper.sec_writer.close_reported_by_parent", return_value=0):
            run_scrape_sec_edgar("Baidu")
        assert {kw["owner_id"]: kw["stake_is_upper_bound"] for kw in owns} == {"UBS AG": True, "Some Fund": False}
        # … and the reader's verdict on a count its percent contradicts (item 289)
        assert {kw["owner_id"]: kw["count_contradicts_percent"] for kw in owns} == {"UBS AG": False, "Some Fund": True}
        # … and that a count may hold shares still to be issued (item 252)
        assert {kw["owner_id"]: kw["counts_unissued"] for kw in owns} == {"UBS AG": True, "Some Fund": False}

    def test_one_write_for_both_filer_side_runners(self):
        """Every field a filer-side holding carries reaches the writer (item 261:
        two runners each listed the arguments, and each missed some)."""
        from app.scraper import sec_writer
        holding = {"read_from": "field", "ownership_type": "minority", "file_date": "2026-05-11", "stake_percent": 39.9,
                   "source_url": "https://www.sec.gov/x", "bloc_percent": 52.3, "until": "2026-09-30",
                   "share_class": "Common Stock", "shares": 18_745_855, "shares_outstanding": 46_982_093,
                   "held_shares": 16_852_372, "held_percent": 37.3761, "filing_type": "13G/A",
                   "event_date": "2026-05-01", "since": "2026-05-01", "since_basis": "amendment",
                   "final_report": "2026-05-01", "co_filers": [{"name": "Renesas Electronics Corporation"}],
                   "stake_is_upper_bound": True, "count_contradicts_percent": True, "counts_unissued": True}
        with patch("app.scraper.sec_writer._upsert_owns_sec") as write:
            sec_writer.upsert_filer_holding("rea", "wolf", "sec", holding)
        kw = write.call_args.kwargs
        renamed = {"since": "since_date"}
        assert {renamed.get(k, k): v for k, v in holding.items()}.items() <= kw.items()
        assert (kw["owner_id"], kw["owned_id"], kw["source_id"], kw["filed_figure_only"]) == ("rea", "wolf", "sec", True)

    @pytest.mark.parametrize("url, want", [
        ("https://www.sec.gov/Archives/edgar/data/920760/000119312526417254/0001193125-26-417254-index.htm",
         "0001193125-26-417254"),
        ("https://www.sec.gov/Archives/edgar/data/1067983/000119312526417254/0001193125-26-417254.txt",
         "0001193125-26-417254"),
        ("https://example.com/no-accession", None),
        (None, None),
    ])
    def test_the_statement_behind_a_url(self, url, want):
        from app.scraper.sec_writer import statement_accession
        assert statement_accession(url) == want


class TestTheQuerysNodeAnchorsTheItem:
    """findings item 60: the item found for the company a query names enriches
    that company's node when it states no register id and bears one of the
    node's names — instead of a `wd:` twin named by its label (Shentel)."""
    FILER = "sec:0000354963"
    NAMES = ["Shentel", "Shenandoah Telecommunications Company", "nTelos"]

    def _anchored(self, node, names=NAMES):
        from app.scraper.runner import _anchored
        ctx, _ = _make_session_mock(single_returns=[node])
        with patch("app.scraper.runner.db.get_session", ctx):
            return _anchored(self.FILER, "Q23073960", names)

    def test_the_item_bears_the_nodes_name_form_kept(self):
        node = {"qid": None, "name": "SHENANDOAH TELECOMMUNICATIONS CO/VA/", "other": None}
        assert self._anchored(node) == self.FILER
        assert self._anchored(node, ["Shentel", "nTelos"]) is None            # a brand, an acquired company
        assert self._anchored(node, ["Shenandoah Telecommunications Limited"]) is None   # another form

    def test_a_registers_other_name_counts_a_held_item_refuses(self):
        node = {"qid": None, "name": "騰訊控股有限公司", "other": ["Tencent Holdings Limited"]}
        assert self._anchored(node, ["Tencent", "Tencent Holdings Ltd"]) == self.FILER
        assert self._anchored({"qid": "Q1", "name": "SHENANDOAH TELECOMMUNICATIONS CO/VA/", "other": None}) is None
        assert self._anchored(None) is None

    def test_the_writer_asks_the_anchor_only_for_an_id_less_item_found_nowhere(self):
        from app.scraper.runner import _upsert_entity
        ctx, _ = _make_session_mock()                                          # every lookup misses
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner._anchored", return_value=None) as anchored:
            _upsert_entity("Shentel", None, None, None, "Q23073960", aliases=self.NAMES[1:], anchor=self.FILER)
        anchored.assert_called_once_with(self.FILER, "Q23073960", self.NAMES)
        # an item that states a register id goes to the register, not the anchor —
        # also when no register knows the id (a wd: node then, never the anchor)
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner._anchored") as anchored, \
             patch("app.scraper.register_pointer.write_from_pointer", return_value=None):
            assert _upsert_entity("Shentel", None, None, None, "Q23073960", lei="A" * 20, anchor=self.FILER) \
                == "wd:Q23073960"
        anchored.assert_not_called()
        # a node found by the item's own name stands
        ctx, _ = _make_session_mock(single_returns=[{"id": "wd:Q23073960"}, {"lei_id": None, "sec_cik": None},
                                                    {"name": "Shentel", "cred": 0, "aliases": None, "descr": None},
                                                    None])                      # key_on_learning: no better id
        with patch("app.scraper.runner.db.get_session", ctx), \
             patch("app.scraper.runner._anchored") as anchored:
            assert _upsert_entity("Shentel", None, None, None, "Q23073960", anchor=self.FILER) == "wd:Q23073960"
        anchored.assert_not_called()

    def test_run_scrape_hands_the_querys_node_to_the_searched_item(self):
        from app.scraper.runner import run_scrape
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner._stored_wikidata_item", return_value=None), \
             patch("app.scraper.runner_sec._stored_entity", return_value={"id": self.FILER, "wikidata_id": None}), \
             patch("app.scraper.runner.search_entity", return_value=[{"id": "Q23073960"}]), \
             patch("app.scraper.runner.pick_candidate", return_value="Q23073960"), \
             patch("app.scraper.runner._scrape_node") as node, \
             patch("app.scraper.graph_writer._ensure_source", return_value="src"):
            run_scrape("SHENANDOAH TELECOMMUNICATIONS CO", depth=0)
        assert node.call_args.kwargs["anchor"] == self.FILER
        # a node that already carries an item is no anchor; no node, none either
        for stored in ({"id": self.FILER, "wikidata_id": "Q1"}, None):
            with patch.object(settings, "SCRAPER_ENABLED", True), \
                 patch("app.scraper.sources.get_source_enabled", return_value=True), \
                 patch("app.scraper.runner._stored_wikidata_item", return_value=None), \
                 patch("app.scraper.runner_sec._stored_entity", return_value=stored), \
                 patch("app.scraper.runner.search_entity", return_value=[{"id": "Q23073960"}]), \
                 patch("app.scraper.runner.pick_candidate", return_value="Q23073960"), \
                 patch("app.scraper.runner._scrape_node") as node, \
                 patch("app.scraper.graph_writer._ensure_source", return_value="src"):
                run_scrape("SHENANDOAH TELECOMMUNICATIONS CO", depth=0)
            assert node.call_args.kwargs["anchor"] is None


class TestSeatsToAsk:
    """findings item 154: who the seat-holder pass asks, and in which order."""

    @staticmethod
    def _seats(rows):
        from app.scraper import runner_sec
        ctx, session = _make_session_mock()
        session.run.return_value = rows
        with patch("app.scraper.runner.db.get_session", ctx):
            return runner_sec._seats_to_ask("lei:X")

    def test_never_asked_first_then_longest_ago_then_by_id(self):
        rows = [{"id": "sec:3", "name": "C", "cik": "3", "asked": "2026-11-24T08:00:00.000001+00:00"},
                {"id": "wd:Q9", "name": "Z", "cik": None, "asked": None},
                {"id": "sec:1", "name": "A", "cik": "1", "asked": "2026-11-20T08:00:00.000001+00:00"},
                {"id": "sec:2", "name": "B", "cik": "2", "asked": None},
                {"id": "sec:4", "name": "D", "cik": "4", "asked": "2026-11-20T08:00:00.000001+00:00"}]
        assert [s["id"] for s in self._seats(rows)] == ["sec:2", "wd:Q9", "sec:1", "sec:4", "sec:3"]
        assert self._seats(rows)[0] == {"id": "sec:2", "name": "B", "cik": "2"}

    def test_a_person_with_two_seats_is_one_and_asked_on_either_is_asked(self):
        rows = [{"id": "p1", "name": "A", "cik": None, "asked": None},
                {"id": "p1", "name": "A", "cik": None, "asked": "2026-11-24T08:00:00+00:00"},
                {"id": "p2", "name": "B", "cik": None, "asked": "2026-11-01T08:00:00+00:00"},
                {"id": None, "name": "nobody", "cik": None, "asked": None}]
        assert [s["id"] for s in self._seats(rows)] == ["p2", "p1"]

    def test_the_cap_cuts_after_the_order(self):
        from app.scraper import runner_sec
        rows = [{"id": f"p{i:02d}", "name": str(i), "cik": None, "asked": "2026-11-24T08:00:00+00:00"} for i in range(1, 20)]
        rows.append({"id": "wd:Q1", "name": "late", "cik": None, "asked": None})
        got = [s["id"] for s in self._seats(rows)]
        assert len(got) == runner_sec.MAX_INSIDER_LOOKUPS == 15
        assert got[0] == "wd:Q1" and got[1:] == [f"p{i:02d}" for i in range(1, 15)]

    def test_the_ask_is_marked_on_the_open_seats(self):
        from app.scraper import runner_sec
        ctx, session = _make_session_mock()
        with patch("app.scraper.runner.db.get_session", ctx):
            runner_sec._mark_seat_asked("wd:Q9", "lei:X")
        (query,), params = session.run.call_args
        assert "r.until IS NULL" in query and "SET r.form4_asked_at = $now" in query
        assert params["p"] == "wd:Q9" and params["e"] == "lei:X"
        from app.db.schema import _TIMESTAMP_PATTERN
        import re
        assert re.match(_TIMESTAMP_PATTERN, params["now"])


class TestWikidataSeatsAreCutServingFirst:
    """Findings item 269. OpenAI's Wikidata item states four CEO tenures and 32
    founder / chair / board seats; the scraper keeps 3 and 30. The board was
    cut in the query's row order — Robin Vince (on the board since July 2026)
    and Fidji Simo were written on 2026-12-15 and gone on 2026-12-16 — and the
    CEOs, whose cut was meant to keep "current first", kept the three ENDED
    tenures and left out Sam Altman's present one."""
    CEOS = [
        {"qid": "Q5373565", "label": "Emmett Shear", "since": "2023-11-19", "until": "2023-11-21"},
        {"qid": "Q7407093", "label": "Sam Altman", "since": "2019-03-00", "until": "2023-11-17"},
        {"qid": "Q116706551", "label": "Mira Murati", "since": "2023-11-17", "until": "2023-11-19"},
        {"qid": "Q7407093", "label": "Sam Altman", "since": "2023-11-22", "until": None},
    ]

    @staticmethod
    def _board():
        founders = [{"qid": f"QF{i}", "label": f"Founder {i}", "role": "Founder", "since": None, "until": None}
                    for i in range(11)]
        ended = [{"qid": f"QE{i}", "label": f"Left {i}", "role": "Board Member", "since": None,
                  "until": "2023-11-22"} for i in range(7)]
        serving = [{"qid": f"QS{i}", "label": f"Serving {i}", "role": "Board Member", "since": f"202{i % 5}-03-00",
                    "until": None} for i in range(12)]
        late = [{"qid": "Q115736014", "label": "Robin Vince", "role": "Board Member", "since": "2026-07-00",
                 "until": None},
                {"qid": "Q64853019", "label": "Fidji Simo", "role": "Board Member", "since": None, "until": None}]
        return founders + ended + serving + late          # 32 rows, the two newest last — as Wikidata answered

    def test_the_seats_held_now_come_before_those_that_ended(self):
        from app.scraper.runner import MAX_OFFICERS, _serving_first
        kept = _serving_first(self._board())[:MAX_OFFICERS]
        names = [s["label"] for s in kept]
        assert "Robin Vince" in names and "Fidji Simo" in names
        assert sum(1 for s in kept if s["until"]) == 5            # two ended seats make room, not two serving ones
        assert names[0] == "Robin Vince"                          # the newest start first

    def test_a_seat_that_ends_on_a_day_ahead_is_held_now(self):
        from app.scraper.runner import _serving_first
        seats = [{"label": "Gone", "since": "2025-01-01", "until": "2026-01-01"},
                 {"label": "Leaves", "since": "2018-06-18", "until": "2999-02-11"},     # findings item 415
                 {"label": "Stays", "since": "2020-01-01", "until": None}]
        assert [s["label"] for s in _serving_first(seats)] == ["Stays", "Leaves", "Gone"]

    def test_seats_alike_keep_the_items_order(self):
        from app.scraper.runner import _serving_first
        founders = [s for s in _serving_first(self._board()) if s["role"] == "Founder"]
        assert [s["label"] for s in founders] == [f"Founder {i}" for i in range(11)]

    def test_the_serving_ceo_is_among_the_three_kept(self):
        from app.scraper.runner import MAX_CEOS, _serving_first
        kept = _serving_first(self.CEOS)[:MAX_CEOS]
        assert (kept[0]["label"], kept[0]["until"]) == ("Sam Altman", None)
        assert [c["label"] for c in kept[1:]] == ["Emmett Shear", "Mira Murati"]   # then the most recent

    def test_a_scrape_writes_the_serving_seats(self):
        data = {"qid": "Q21708200", "name": "OpenAI", "description": "AI research organization",
                "instances": ["Q4830453"], "country": "US", "founded": 2015, "revenue": None,
                "subsidiaries": [], "parents": [], "ceos": self.CEOS, "officers": self._board()}
        roles = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.pick_candidate", side_effect=lambda results, kind: results[0]["id"]), \
             patch("app.scraper.runner_sec._stored_entity", return_value=None), \
             patch("app.scraper.runner.search_entity", return_value=[{"id": "Q21708200", "label": "OpenAI"}]), \
             patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner._upsert_person", side_effect=lambda **kw: kw["full_name"]), \
             patch("app.scraper.runner._upsert_role",
                   side_effect=lambda person, entity, role, source, **kw: roles.append((person, role, kw.get("until")))), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]):
            run_scrape("OpenAI", depth=1)
        ceos = [(p, until) for p, role, until in roles if role == "CEO"]
        board = [p for p, role, _ in roles if role != "CEO"]
        assert ("Sam Altman", None) in ceos and len(ceos) == 3
        assert len(board) == 30 and {"Robin Vince", "Fidji Simo"} <= set(board)


class TestASeatNobodyIsWrittenForTakesNoPlace:
    """Findings item 274. Unilever's Wikidata item (Q157062) states five CEO
    tenures; the serving one points at Q204277, an item that is no human
    being. It was skipped after the cut of three, so the graph held two CEOs
    and lost Paul Polman."""
    UNILEVER = [
        {"qid": "Q204277", "label": "Fernando Fernández", "since": "2025-03-00", "until": None, "is_human": False},
        {"qid": "Q116501956", "label": "Hein Schumacher", "since": "2023-07-00", "until": "2025-03-00", "is_human": True},
        {"qid": "Q59306324", "label": "Alan Jope", "since": "2019-01-00", "until": "2023-06-00", "is_human": True},
        {"qid": "Q2061703", "label": "Paul Polman", "since": "2009-01-00", "until": "2019-01-00", "is_human": True},
        {"qid": "Q3369320", "label": "Patrick Cescau", "since": "2005-04-00", "until": "2009-12-00", "is_human": True},
    ]

    def test_an_item_that_is_no_person_does_not_count_against_the_cap(self):
        from app.scraper.runner import MAX_CEOS, _seats_to_write
        assert [s["label"] for s in _seats_to_write(self.UNILEVER, MAX_CEOS)] == [
            "Hein Schumacher", "Alan Jope", "Paul Polman"]

    def test_nor_does_a_seat_without_a_label(self):
        from app.scraper.runner import _seats_to_write
        seats = [{"qid": "Q1", "label": None, "since": "2026-01-00", "until": None},
                 {"qid": "Q2", "label": "", "since": "2025-01-00", "until": None},
                 {"qid": "Q3", "label": "A", "since": "2020-01-00", "until": None},
                 {"qid": "Q4", "label": "B", "since": "2010-01-00", "until": "2020-01-00"}]
        assert [s["label"] for s in _seats_to_write(seats, 2)] == ["A", "B"]

    def test_a_seat_whose_kind_wikidata_does_not_state_is_written(self):
        from app.scraper.runner import _seats_to_write
        seats = [{"qid": "Q1", "label": "A", "since": None, "until": None},                       # no is_human at all
                 {"qid": "Q2", "label": "B", "since": None, "until": None, "is_human": None}]
        assert len(_seats_to_write(seats, 5)) == 2

    def test_the_cap_and_the_order_are_those_of_the_serving_first_cut(self):
        from app.scraper.runner import _seats_to_write, _serving_first
        board = TestWikidataSeatsAreCutServingFirst._board()
        assert _seats_to_write(board, 30) == _serving_first(board)[:30]

    def test_a_scrape_writes_three_ceos_and_as_many_officers_as_the_cap(self):
        officers = ([{"qid": "Q312", "label": "Apple Inc.", "role": "Founder", "is_human": False}]
                    + [{"qid": f"QB{i}", "label": f"Member {i}", "role": "Board Member", "since": None, "until": None}
                       for i in range(30)])
        data = {"qid": "Q157062", "name": "Unilever", "description": None, "instances": ["Q4830453"],
                "country": "GB", "founded": 1929, "revenue": None, "subsidiaries": [], "parents": [],
                "ceos": self.UNILEVER, "officers": officers}
        roles = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.pick_candidate", side_effect=lambda results, kind: results[0]["id"]), \
             patch("app.scraper.runner_sec._stored_entity", return_value=None), \
             patch("app.scraper.runner.search_entity", return_value=[{"id": "Q157062", "label": "Unilever"}]), \
             patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner._upsert_person", side_effect=lambda **kw: kw["full_name"]), \
             patch("app.scraper.runner._upsert_role",
                   side_effect=lambda person, entity, role, source, **kw: roles.append((person, role))), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]):
            run_scrape("Unilever", depth=1)
        assert [p for p, role in roles if role == "CEO"] == ["Hein Schumacher", "Alan Jope", "Paul Polman"]
        board = [p for p, role in roles if role != "CEO"]
        assert len(board) == 30 and "Apple Inc." not in board

    def test_an_owner_without_a_label_takes_no_place_either(self):
        from app.scraper.runner import MAX_OWNERS
        owners = ([{"qid": "Q0", "label": None, "instances": ["Q5"]}]
                  + [{"qid": f"QO{i}", "label": f"Owner {i}", "instances": ["Q5"]} for i in range(MAX_OWNERS)])
        data = {"qid": "Q157062", "name": "Unilever", "description": None, "instances": ["Q4830453"],
                "country": "GB", "founded": 1929, "revenue": None, "subsidiaries": [], "parents": [],
                "ceos": [], "officers": [], "owners": owners}
        people = []
        with patch.object(settings, "SCRAPER_ENABLED", True), \
             patch("app.scraper.sources.get_source_enabled", return_value=True), \
             patch("app.scraper.runner.pick_candidate", side_effect=lambda results, kind: results[0]["id"]), \
             patch("app.scraper.runner_sec._stored_entity", return_value=None), \
             patch("app.scraper.runner.search_entity", return_value=[{"id": "Q157062", "label": "Unilever"}]), \
             patch("app.scraper.runner.fetch_company_data", return_value=data), \
             patch("app.scraper.runner._upsert_person",
                   side_effect=lambda **kw: people.append(kw["full_name"]) or kw["full_name"]), \
             patch("app.scraper.runner._upsert_role"), \
             patch("app.scraper.runner.db.get_session", _make_session_mock()[0]):
            run_scrape("Unilever", depth=1)
        assert people == [f"Owner {i}" for i in range(MAX_OWNERS)]
