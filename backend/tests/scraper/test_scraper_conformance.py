"""
Conformance test — the minimum requirement every HTTP-API scraper must meet:
identify the application (and a contact) via a User-Agent on every request.

Wikimedia and SEC EDGAR both reject/refuse anonymous traffic (we've hit their
403), and it's the baseline courtesy for any polite scraper. This checks the
User-Agent is actually SENT on each scraper's real request path — not merely
declared as a constant — so a new scraper that forgets it fails here.

Note: BODS pulls bulk files from S3 (no identification required) and is gated /
tested separately; the sources that talk to identifying APIs are covered here.
"""
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest


# Whole scrapes run here: their helpers that query through run_sql themselves
# (claims, stake history, seat rules, freshness stamp, stored-entity lookup)
# answer from a fake instead of localhost:2480 (findings item 52).
pytestmark = pytest.mark.usefixtures("fake_arcadedb")


def _fake_response(json_val=None, text=""):
    r = MagicMock()
    r.json.return_value = {} if json_val is None else json_val
    r.text = text
    r.status_code = 200
    r.raise_for_status.return_value = None
    return r


def _ua_from_per_request_get(invoke, json_val=None) -> str:
    """User-Agent for a scraper that passes headers on each httpx.get call."""
    with patch("httpx.get", return_value=_fake_response(json_val)) as g, patch("time.sleep"):
        invoke()
    assert g.called, "expected an HTTP request"
    return ((g.call_args.kwargs.get("headers") or {}).get("User-Agent", ""))


def _call_wikidata() -> str:
    from app.scraper import wikidata
    return _ua_from_per_request_get(lambda: wikidata.search_entity("acme"), {"search": []})


def _call_sec_edgar() -> str:
    """SEC sets the User-Agent once on a pooled client, not per request.

    The requirement is unchanged — SEC rejects anonymous traffic — but the header
    is now applied at client construction (see sec_client._get_client), so capture
    it there. Reading only per-request kwargs would report no User-Agent for a
    scraper that is in fact sending one.
    """
    from app.scraper import sec_client
    captured: dict = {}

    def _fake_client(*_args, **kwargs):
        captured.update(kwargs.get("headers") or {})
        return MagicMock(get=MagicMock(return_value=_fake_response({})))

    sec_client.close_client()                       # force a fresh build under the patch
    try:
        with patch("httpx.Client", _fake_client), patch("time.sleep"):
            sec_client._get("https://data.sec.gov/x")
    finally:
        sec_client.close_client()                   # don't leak the fake into other tests
    return captured.get("User-Agent", "")


def _call_open_corporates() -> str:
    from app.scraper import open_corporates
    return _ua_from_per_request_get(lambda: open_corporates._get("/companies/search"))


# name → a callable returning the User-Agent that scraper actually sends
API_SCRAPERS = {
    "wikidata":         _call_wikidata,
    "sec_edgar":        _call_sec_edgar,
    "open_corporates":  _call_open_corporates,
}


@pytest.mark.parametrize("name", list(API_SCRAPERS))
class TestScraperSendsIdentifyingUserAgent:
    def _sent_user_agent(self, name: str) -> str:
        return API_SCRAPERS[name]()

    def test_user_agent_is_sent(self, name):
        assert self._sent_user_agent(name), f"{name}: request sent with no User-Agent header"

    def test_user_agent_identifies_the_app(self, name):
        ua = self._sent_user_agent(name)
        assert "Owlgraph" in ua, f"{name}: User-Agent must identify the app — got {ua!r}"

    def test_user_agent_includes_a_contact(self, name):
        # ToS require a reachable contact so the source can get in touch.
        ua = self._sent_user_agent(name)
        assert settings.SOURCE_CONTACT in ua and "@" in ua, \
            f"{name}: User-Agent must include the contact (SOURCE_CONTACT) — got {ua!r}"


def test_whoever_runs_the_scrapers_names_themselves():
    """The setting reaches every header. They are built at import, so a fresh interpreter is asked."""
    code = ("from app.scraper import open_corporates, sec_client, user_agent\n"
            "for m in (sec_client, open_corporates, user_agent): print(m.HEADERS['User-Agent'])")
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "SOURCE_CONTACT": "dev@example.com"},
                         cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, check=True)
    assert out.stdout.splitlines() == ["Owlgraph/1.0 dev@example.com"] * 2 + ["Owlgraph/1.0 (dev@example.com)"]


# ── Shared helpers for node/edge-writer conformance ──────────────────────────
from contextlib import contextmanager           # noqa: E402
from app.config import Settings, settings        # noqa: E402
from app.scraper import bulk_import, graph_writer, runner, runner_oc, runner_sec, sec_writer  # noqa: E402
from app.scraper.sources import KNOWN_SOURCES    # noqa: E402


def _create_query(module_name: str, invoke) -> str:
    """Run a node/edge upsert with the DB mocked (new-node path), and return the
    CREATE Cypher it issued — so we can assert what fields it stamps."""
    session = MagicMock()
    run_mock = MagicMock()
    run_mock.single.return_value = None          # nothing exists yet → CREATE path
    session.run.return_value = run_mock

    @contextmanager
    def _ctx():
        yield session

    with patch(f"app.scraper.{module_name}.db.get_session", _ctx):
        invoke()

    creates = [c.args[0] for c in session.run.call_args_list if c.args and "CREATE " in c.args[0]]
    return creates[0] if creates else ""


def _bods_script(invoke) -> str:
    """Run a BODS writer against a real _BatchWriter with run_sqlscript captured,
    and return the SQL it would send. BODS doesn't write via db.get_session —
    it enqueues onto a _BatchWriter that flushes batched `sqlscript` requests."""
    scripts: list[str] = []
    with patch("app.scraper.bulk_import.run_sqlscript",
               side_effect=lambda script, params=None: scripts.append(script)):
        batch = bulk_import._BatchWriter(batch_size=1000)
        invoke(batch)
        batch.flush()
    return "\n".join(scripts)


# ── 1. Gating: nothing runs unless explicitly enabled ────────────────────────

class TestScraperGating:
    def test_master_flag_defaults_off(self):
        # The kill-switch must be opt-in — off unless deliberately enabled.
        assert Settings.model_fields["SCRAPER_ENABLED"].default is False

    SOURCE_FLAGS = {
        "wikidata":        "SCRAPER_WIKIDATA_ENABLED",
        "sec_edgar":       "SCRAPER_SEC_EDGAR_ENABLED",
        "open_corporates": "SCRAPER_OPENCORPORATES_ENABLED",
    }

    @pytest.mark.parametrize("source,flag", list(SOURCE_FLAGS.items()))
    def test_every_source_has_an_enable_flag(self, source, flag):
        assert source in KNOWN_SOURCES, f"{source} missing from KNOWN_SOURCES"
        assert flag in Settings.model_fields, f"missing config flag {flag} for {source}"

    def test_the_bulk_sources_have_no_environment_switch(self):
        # GLEIF's and Companies House's imports run from the CLI, which
        # switched any such flag on itself; the one caller left (GLEIF's
        # register lookup) follows the catalogue switch. A flag that defaults
        # off silently kept that lookup from ever running (rebuild of 2026-10-29).
        assert {"bods_gleif", "bods_uk_psc"} <= set(KNOWN_SOURCES)
        assert not any("GLEIF" in name or "UK_PSC" in name for name in Settings.model_fields)

    ENTRY_POINTS = [
        ("run_scrape",                 lambda: runner.run_scrape("Acme")),
        ("run_scrape_sec_edgar",       lambda: runner_sec.run_scrape_sec_edgar("Acme")),
        ("run_scrape_open_corporates", lambda: runner_oc.run_scrape_open_corporates("Acme")),
        ("run_scrape_all",             lambda: runner.run_scrape_all("Acme")),
    ]

    @pytest.mark.parametrize("name,call", ENTRY_POINTS)
    def test_entry_point_refuses_when_master_disabled(self, name, call):
        with patch.object(settings, "SCRAPER_ENABLED", False):
            with pytest.raises(PermissionError):
                call()


# ── 2. Provenance: every edge a scraper writes is attributable ───────────────

# (label, module, invoke) — one per OWNS/HAS_ROLE writer across all scrapers.
EDGE_WRITERS = [
    ("wikidata OWNS",        "runner", lambda: runner._upsert_owns("o", "n", "s", source_url="u", source_date="d")),
    ("wikidata HAS_ROLE",    "runner", lambda: runner._upsert_role("p", "e", "CEO", "s", source_url="u")),
    ("sec_edgar HAS_ROLE",   "runner", lambda: sec_writer._upsert_role_sec("p", "e", "CEO", "s", source_url="u", source_date="d")),
    ("sec_edgar OWNS",       "runner", lambda: sec_writer._upsert_owns_sec("o", "n", "s", "minority", "2024-01-01", 5.0, source_url="u")),
    ("open_corp HAS_ROLE",   "runner", lambda: runner_oc._upsert_role_oc("p", "e", "Director", None, None, "s", source_url="u")),
]


@pytest.mark.parametrize("label,module,invoke", EDGE_WRITERS)
class TestEdgeProvenance:
    def test_edge_stamps_full_provenance(self, label, module, invoke):
        q = _create_query(module, invoke)
        assert q, f"{label}: no CREATE issued"
        for field in ("source_url", "source_date", "last_scraped_at"):
            assert field in q, f"{label}: CREATE must stamp {field} — got:\n{q}"


def _acquisition():
    from app.scraper import sec_writer
    sec_writer.write_acquisition_sec("o", "n", "s", closing="2026-03-11", value_usd=1.0,
                                     file_date="2026-04-24", source_url="u", filing_type="10-Q XBRL")


@pytest.mark.parametrize("label,module,invoke",
                         EDGE_WRITERS + [("sec_edgar OWNS acquisition", "sec_writer", _acquisition)])
def test_every_edge_writer_names_its_companies_to_the_dissolution_rule(label, module, invoke):
    """The scope closes what is open on a dissolved company the scrape wrote an
    edge onto (graph_writer._record_edge_parties). A writer that forgets to say
    so leaves its edges open: the Exhibit 21 runner resolves its parent without
    upserting it, and Altaba kept 78 open holdings after the 2026-10-28 rebuild."""
    from app.scraper import graph_writer
    token = graph_writer._edge_entities.set(set())
    try:
        _create_query(module, invoke)
        parties = graph_writer._edge_entities.get()
    finally:
        graph_writer._edge_entities.reset(token)
    assert parties >= ({"o", "n"} if "OWNS" in label else {"e"}), (label, parties)


# ── 3. Minimum fields captured from the source ───────────────────────────────

class TestNoDeadFlag:
    """`verified` was stamped false by every node writer and never set true by
    anything (removed 2026-10-24). A writer that brings it back would make the
    heal that dropped it a lie."""

    def test_no_node_writer_stamps_verified(self):
        import pathlib
        app = pathlib.Path(__file__).resolve().parents[2] / "app"
        offenders = []
        import re
        # a literal true/false written into a node: the peer Source's
        # `verified:$v` (a real, parameterised flag) is not that
        dead = re.compile(r"""verified\s*:\s*(false|true)\b|["']verified["']\s*:\s*(False|True)\b""")
        for path in app.rglob("*.py"):
            if "auth" in path.parts:
                continue                      # user accounts have their own `verified`
            if dead.search(path.read_text()):
                offenders.append(str(path.relative_to(app)))
        # federation.py was excluded by name until 2026-10-25 and kept two
        # `verified:false` writes (an Entity and a Person CREATE) for a day
        assert offenders == []


# Persons from a source that carries a date of birth must persist it.
PERSON_WRITERS_WITH_DOB = [
    ("wikidata person", "runner", lambda: runner._upsert_person("Elon Musk", None, None, "Q1", birth_date="1971-06-28")),
]


class TestMinimumFields:
    def test_the_knowledge_base_captures_a_name_and_no_address(self):
        # A register's writer captures a country (the BODS test below); the
        # Wikidata writer the opposite: a knowledge base writes no address and
        # no type (2026-10-27).
        q = _create_query("runner", lambda: runner._upsert_entity("Acme", 2000, None, None, "Q1"))
        assert "name:" in q
        assert "country" not in q and "hq_" not in q
        assert "type: 'company'" in q, "a node must still have a type: the default, not Wikidata's"

    @pytest.mark.parametrize("label,module,invoke", PERSON_WRITERS_WITH_DOB)
    def test_person_captures_name_and_birth_date(self, label, module, invoke):
        q = _create_query(module, invoke)
        assert "full_name:" in q, f"{label}: person must capture a full name"
        assert "birth_date:" in q, f"{label}: person from a DOB source must persist birth_date"

    def test_bare_person_captures_at_least_a_name(self):
        # SEC/OC officers arrive as a name only — the floor is still a full_name.
        q = _create_query("runner", lambda: graph_writer._upsert_person_by_name("Jane Doe"))
        assert "full_name:" in q


# ── 4. BODS writer conformance (batched sqlscript, not db.get_session) ────────

class TestBodsWriterConformance:
    def test_owns_stamps_full_provenance(self):
        q = _bods_script(lambda b: bulk_import._owns(
            b, owner_id="o", owned_id="n", stake_percent=50.0, ownership_type="majority",
            since=None, until=None, source_id="s", credibility_score=90,
            source_url="u", source_date="d",
        ))
        assert "CREATE EDGE OWNS" in q
        for field in ("source_url", "source_date", "last_scraped_at"):
            assert field in q, f"bulk_import OWNS must stamp {field} — got:\n{q}"

    def test_entity_captures_name_and_country(self):
        q = _bods_script(lambda b: bulk_import._entity(
            b, "e1", name="Acme", entity_type="company", country="US",
            founded=None, lei_id="LEI1", companies_house_id=None,
            source_id="s", credibility_score=90,
        ))
        assert "UPDATE Entity" in q
        assert "name" in q, "bulk_import entity must capture a name"
        assert "country" in q, "bulk_import entity must capture a country"
