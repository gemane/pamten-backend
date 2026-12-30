"""
On-demand source selection is KIND-driven: `ensure_scrape` runs the enabled `instant`
sources, never `bulk` (GLEIF), skips an admin-disabled instant source, and on a `deepen`
pass runs only depth-aware sources. Registry + resolvers are faked (no DB/network).
"""
import contextlib

import pytest

import app.scraper.runner  # noqa: F401 - ensures the module is importable / built-ins register
from app.config import settings
from app.scraper import ondemand
from app.scraper.scraper_registry import ScraperSpec, register


@contextlib.contextmanager
def _fake_record_run(source, target, reason=None):
    yield {}


def _setup(monkeypatch, entity, *, enable_oc=False, resolved=None, hidden=()):
    """Fake registry + resolvers. `calls` records (name, depth, country) per source;
    `resolved` collects the country each `resolve_best_entity` was scoped to;
    `hidden` are the ids a moderator suppressed."""
    calls: list[tuple[str, int, str | None]] = []
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", False)  # _run_instant_sources now wraps dedup
    monkeypatch.setattr("app.scraper.run_log.record_run", _fake_record_run)
    monkeypatch.setattr("app.scraper.scraper_registry._registry", {})
    # The miss memory reads and writes ScrapeMiss rows. This suite is about which
    # sources run, and must not need a database to answer that; [] means "no miss
    # recorded", which is the state every test here assumes.
    monkeypatch.setattr("app.db.arcadedb.run_sql", lambda *a, **k: [])

    # Registration now demands a catalogue entry per source; the fakes reuse
    # real names where they exist and get a throwaway entry where they don't.
    from app.scraper import scraper_registry
    monkeypatch.setitem(scraper_registry.KNOWN_SOURCES, "gleif",
                        {"kind": "bulk", "label": "Gleif", "url": "https://example.test",
                         "credibility": 50, "quality": "community", "description": "test fake"})

    def mk(name, kind, depth_aware, enabled=True):
        def run(q, d, c=None):
            calls.append((name, d, c))
            return {"status": "ok", "total": 1, "entity_id": "e1"}
        register(ScraperSpec(name, run, (lambda: enabled), kind=kind, depth_aware=depth_aware))

    mk("wikidata", "instant", True)
    mk("sec_edgar", "instant", False)
    mk("open_corporates", "instant", False, enabled=enable_oc)   # admin-toggleable instant
    mk("gleif", "bulk", False)                                   # bulk — must never run

    # Resolve/profile without touching the DB.
    from app import name_search, profile

    def _resolve(q, country=None):
        if resolved is not None:
            resolved.append(country)
        return entity

    monkeypatch.setattr(name_search, "resolve_best_entity", _resolve)
    # The person branch queries through `name_search.run_sql`, a separate binding from
    # `app.db.arcadedb.run_sql` — stubbing that one does not cover this, and the
    # calls go straight to a real server. Nobody here is a person.
    monkeypatch.setattr(name_search, "resolve_best_person", lambda q: None)
    monkeypatch.setattr(profile, "of_company",
                        lambda eid: {"entity": {"id": eid, "scrape_depth": 1}})
    monkeypatch.setattr("app.suppressions.load_suppressed_nodes", lambda session: set(hidden))
    return calls


def test_absent_runs_all_enabled_instant_sources_never_bulk(monkeypatch):
    calls = _setup(monkeypatch, entity=None)   # absent
    out = ondemand.ensure_scrape("Acme", depth=1, force=False)
    assert out["scraped"] and out["reason"] == "absent"
    names = [c[0] for c in calls]
    # instant + enabled; oc off, gleif bulk; the register before the knowledge base (item 60)
    assert names == ["sec_edgar", "wikidata"]
    assert "gleif" not in names and "open_corporates" not in names
    assert out["sources_run"] == ["sec_edgar", "wikidata"]
    # depth-aware source gets the requested depth; depth-blind gets 0
    assert {c[0]: c[1] for c in calls} == {"wikidata": 1, "sec_edgar": 0}


def test_the_answer_says_what_each_source_wrote(monkeypatch):
    # The refresh summary reports "Wikidata: 2 · SEC EDGAR: 22" from this — and
    # a source that ran and found nothing stays in the map at zero, which is an
    # answer, while a source that raised is absent, which is not.
    calls = _setup(monkeypatch, entity=None)
    from app.scraper.scraper_registry import ScraperSpec, register
    def boom(q, d, c=None):
        raise RuntimeError("source down")
    register(ScraperSpec("open_corporates", boom, (lambda: True), kind="instant", depth_aware=False))
    out = ondemand.ensure_scrape("Acme", depth=1, force=False)
    assert out["source_totals"] == {"wikidata": 1, "sec_edgar": 1}
    assert "open_corporates" not in out["source_totals"]
    assert calls  # the fakes ran


def test_enabled_open_corporates_participates(monkeypatch):
    calls = _setup(monkeypatch, entity=None, enable_oc=True)
    ondemand.ensure_scrape("Acme", depth=1, force=False)
    assert [c[0] for c in calls] == ["sec_edgar", "open_corporates", "wikidata"]   # register, aggregator, knowledge base


def test_deepen_runs_only_depth_aware_sources(monkeypatch):
    # Fresh + shallow → requesting a deeper pass is a "deepen": only Wikidata re-runs.
    entity = {"id": "e1", "on_demand_scraped": True, "scrape_depth": 1,
              "last_scraped_at": "2026-08-02T00:00:00+00:00"}
    monkeypatch.setattr(ondemand, "decide_scrape",
                        lambda *a, **k: ondemand.ScrapeDecision(True, "deepen", 2))
    calls = _setup(monkeypatch, entity=entity)
    out = ondemand.ensure_scrape("Acme", depth=2, force=False)
    assert out["reason"] == "deepen"
    assert [c[0] for c in calls] == ["wikidata"]        # sec_edgar (depth-blind) skipped
    assert calls == [("wikidata", 2, None)]


def _switch_off(*names):
    for name in names:
        def run(q, d, c=None):
            raise AssertionError("a source that is off was asked")
        register(ScraperSpec(name, run, (lambda: False), kind="instant", depth_aware=name == "wikidata"))


def _nothing_is_counted(monkeypatch):
    def used(*a, **k):
        raise AssertionError("nobody was asked: no look-up is taken, no miss remembered")
    monkeypatch.setattr(ondemand, "_turn", used)
    monkeypatch.setattr(ondemand, "_record_miss", used)


def _just_scraped(depth):
    from datetime import datetime, timezone
    return {"id": "e1", "on_demand_scraped": True, "scrape_depth": depth,
            "last_scraped_at": datetime.now(timezone.utc).isoformat()}


@pytest.mark.parametrize("depth", [1, 2])
def test_with_no_source_that_goes_deeper_a_company_is_fresh(monkeypatch, depth):
    """Wikidata switched off (findings item 455): the SEC's scrape stamps depth 0, and
    every later opening asked for a deeper pass that no source could make."""
    calls = _setup(monkeypatch, entity=_just_scraped(0))
    _switch_off("wikidata")
    _nothing_is_counted(monkeypatch)
    out = ondemand.ensure_scrape("Acme", depth=depth, force=False)
    assert (out["scraped"], out["reason"], out["sources_run"], calls) == (False, "fresh", [], [])
    assert out["profile"]["entity"]["id"] == "e1"


def test_the_deeper_pass_is_made_up_for_once_the_source_is_on_again(monkeypatch):
    calls = _setup(monkeypatch, entity=_just_scraped(0))
    out = ondemand.ensure_scrape("Acme", depth=1, force=False)
    assert (out["scraped"], out["reason"], calls) == (True, "deepen", [("wikidata", 1, None)])


@pytest.mark.parametrize("entity, force", [(None, False), ({"id": "e1", "on_demand_scraped": False}, False),
                                           ({"id": "e1", "on_demand_scraped": True}, True)])
def test_with_every_source_off_nothing_was_scraped(monkeypatch, entity, force):
    calls = _setup(monkeypatch, entity=entity)
    _switch_off("wikidata", "sec_edgar")
    _nothing_is_counted(monkeypatch)
    out = ondemand.ensure_scrape("Acme", depth=1, force=force)
    assert (out["scraped"], out["reason"], out["sources_run"], calls) == (False, "disabled", [], [])


def test_master_switch_off_serves_db_without_scraping(monkeypatch):
    calls = _setup(monkeypatch, entity=None)
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", False)
    out = ondemand.ensure_scrape("Acme", depth=1, force=False)
    assert not out["scraped"] and out["reason"] == "disabled" and calls == []


def test_fresh_entity_is_served_from_db(monkeypatch):
    from datetime import datetime, timezone
    entity = {"id": "e1", "on_demand_scraped": True, "scrape_depth": 2,
              "last_scraped_at": datetime.now(timezone.utc).isoformat()}
    calls = _setup(monkeypatch, entity=entity)
    out = ondemand.ensure_scrape("Acme", depth=1, force=False)
    assert not out["scraped"] and out["reason"] == "fresh" and calls == []
    assert out["entity_id"] == "e1" and out["profile"]["entity"]["id"] == "e1"


# ── The country from the search box ───────────────────────────────────────────
#
# A source left to itself answers "Alphabet" with the Mountain View company
# whatever country the user picked, so the country has to reach it. Dropping it
# anywhere along the way looks like nothing at all from the outside: the scrape
# succeeds, and imports the wrong company.

def test_the_chosen_country_reaches_every_source(monkeypatch):
    calls = _setup(monkeypatch, entity=None)
    ondemand.ensure_scrape("Alphabet", depth=1, force=False, country="DE")
    assert [c[2] for c in calls] == ["DE", "DE"]


def test_no_country_chosen_leaves_the_sources_unrestricted(monkeypatch):
    calls = _setup(monkeypatch, entity=None)
    ondemand.ensure_scrape("Alphabet", depth=1, force=False)
    assert [c[2] for c in calls] == [None, None]


def test_the_country_is_normalised_before_it_travels(monkeypatch):
    # It arrives from a URL or a JSON body; ISO-2 comparisons downstream are
    # upper-case, and a lower-case "de" would match nothing at all.
    calls = _setup(monkeypatch, entity=None)
    ondemand.ensure_scrape("Alphabet", depth=1, force=False, country=" de ")
    assert [c[2] for c in calls] == ["DE", "DE"]


def test_the_db_lookup_is_scoped_to_the_country_too(monkeypatch):
    # Both resolves: the one that decides freshness, and the re-resolve that
    # finds the node afterwards. An unscoped first resolve would find the US
    # company, call it fresh, and serve it as the answer to a German query.
    resolved: list = []
    _setup(monkeypatch, entity=None, resolved=resolved)
    ondemand.ensure_scrape("Alphabet", depth=1, force=False, country="DE")
    assert resolved and set(resolved) == {"DE"}


# ── a record a moderator suppressed ──────────────────────────────────────────

def _misses(monkeypatch) -> list[str]:
    kept: list[str] = []
    monkeypatch.setattr(ondemand, "_record_miss", lambda key, now: kept.append(key))
    return kept


def test_a_suppressed_company_a_source_finds_again_is_a_miss(monkeypatch):
    """No look-up in the graph finds it, so the sources are asked; what they wrote is hidden as before.
    The answer says no more than for a name nobody knows, and the next search is not asked again."""
    calls, kept = _setup(monkeypatch, entity=None, hidden={"e1"}), _misses(monkeypatch)
    monkeypatch.setattr("app.scraper.runner.run_scrape_person", lambda q, c: {"status": "not_found"})
    out = ondemand.ensure_scrape("Acme")
    assert calls and out["scraped"]
    assert (out["entity_id"], out["person_id"], out["profile"], out["source_totals"]) == (None, None, None, {})
    assert kept == ["acme|"]


@pytest.mark.parametrize("hidden", [(), ("p1",)])
def test_a_suppressed_person_a_source_finds_again_is_a_miss(monkeypatch, hidden):
    _setup(monkeypatch, entity=None, hidden=hidden)
    kept = _misses(monkeypatch)
    for name in ("wikidata", "sec_edgar"):
        register(ScraperSpec(name, lambda q, d, c=None: {"status": "not_found"}, (lambda: True), kind="instant",
                             depth_aware=name == "wikidata"))
    monkeypatch.setattr("app.scraper.runner.run_scrape_person", lambda q, c: {"status": "ok", "person_id": "p1"})
    monkeypatch.setattr("app.profile.of_person", lambda pid: {"person": {"id": pid}})
    out = ondemand.ensure_scrape("Jane Example")
    if hidden:
        assert (out["kind"], out["entity_id"], out["person_id"], out["profile"]) == ("entity", None, None, None)
        assert kept == ["jane example|"]
    else:
        assert (out["kind"], out["person_id"], out["profile"]) == ("person", "p1", {"person": {"id": "p1"}})
        assert kept == []
