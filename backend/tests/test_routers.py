"""
Tests for the CRUD routers: auth enforcement on writes, pagination caps,
and basic read/write behaviour. ArcadeDB is faked; auth runs for real.
"""

from contextlib import contextmanager

import pytest
from unittest.mock import patch


def auth(make_token, role="contributor"):
    return {"Authorization": f"Bearer {make_token(role=role)}"}


# ── Write endpoints require a contributor ───────────────────────────────────────

WRITE_CASES = [
    ("post", "/v1/entities/", {"name": "Acme", "type": "company"}),
    ("post", "/v1/persons/", {"first_name": "Ada", "last_name": "Lovelace"}),
    ("post", "/v1/sources/", {"name": "SEC", "credibility_score": 90, "type": "register"}),
    ("post", "/v1/relationships/owns", {"owner_id": "a", "owned_id": "b"}),
    ("post", "/v1/relationships/dual-listed", {"entity_a_id": "a", "entity_b_id": "b"}),
]


@pytest.mark.parametrize("method,path,body", WRITE_CASES)
def test_write_requires_authentication(client, method, path, body):
    r = getattr(client, method)(path, json=body)
    assert r.status_code == 401


@pytest.mark.parametrize("method,path,body", WRITE_CASES)
def test_write_rejects_viewer_role(client, make_token, method, path, body):
    r = getattr(client, method)(path, json=body, headers=auth(make_token, "viewer"))
    assert r.status_code == 403


# ── A contributor gets past the guard (into the DB layer) ───────────────────────

def test_create_entity_succeeds_for_contributor(client, fake_db, make_token):
    fake_db.queue([{"e": {"name": "Acme", "type": "company", "verified": False}}])
    r = client.post("/v1/entities/", json={"name": "Acme", "type": "company"},
                    headers=auth(make_token, "contributor"))
    assert r.status_code == 200
    assert r.json()["name"] == "Acme"


@pytest.mark.parametrize("currency", ["usd", "$", "EURO"])
def test_a_currency_is_the_three_letters_of_iso_4217(client, make_token, currency):
    r = client.post("/v1/entities/", json={"name": "Acme", "type": "company", "revenue": 5, "revenue_currency": currency},
                    headers=auth(make_token, "contributor"))
    assert r.status_code == 422


def test_create_source_succeeds_for_admin(client, fake_db, make_token):
    fake_db.queue([{"s": {"name": "SEC", "credibility_score": 90, "type": "register"}}])
    r = client.post("/v1/sources/", json={"name": "SEC", "credibility_score": 90, "type": "register"},
                    headers=auth(make_token, "admin"))
    assert r.status_code == 200
    assert r.json()["name"] == "SEC"


# ── Read endpoints are public ───────────────────────────────────────────────────

def test_get_entity_is_public(client, fake_db):
    fake_db.queue([{"e": {"id": "e1", "name": "Acme", "type": "company", "verified": True}}])
    r = client.get("/v1/entities/e1")
    assert r.status_code == 200
    assert r.json()["name"] == "Acme"


def test_get_missing_entity_returns_404(client, fake_db):
    fake_db.queue([])  # not found
    assert client.get("/v1/entities/nope").status_code == 404


@pytest.mark.parametrize("path", ["/v1/entities/", "/v1/persons/"])
def test_nobody_lists_every_company_or_person(client, fake_db, path):
    """The search, the map and the pages ask for what they show; the whole data is the export's."""
    assert client.get(path).status_code == 404
    assert "get" not in client.get("/openapi.json").json()["paths"][path]


# ── Pagination caps ─────────────────────────────────────────────────────────────

def test_pagination_limit_ceiling_enforced(client):
    # limit above the Query(le=100) ceiling is rejected before the handler runs
    assert client.get("/v1/sources/", params={"limit": 999999999}).status_code == 422


def test_pagination_negative_skip_rejected(client):
    assert client.get("/v1/sources/", params={"skip": -5}).status_code == 422


def test_by_country_limit_ceiling_enforced(client):
    assert client.get("/v1/entities/by-country/US", params={"limit": 10_000}).status_code == 422


# ── Scraper status endpoint ────────────────────────────────────────────────────

def test_scraper_status_includes_wikidata_enabled(client):
    r = client.get("/v1/scraper/status")
    assert r.status_code == 200
    data = r.json()
    assert "wikidata_enabled" in data


# ── Generic registry-driven scraper endpoints ────────────────────────────────

def test_scraper_registry_lists_builtins(client, monkeypatch):
    # the built-ins' enabled() consults the per-source toggle (DB) — stub it here
    monkeypatch.setattr("app.scraper.sources.get_source_enabled", lambda name: True)
    r = client.get("/v1/scraper/registry")
    assert r.status_code == 200
    # registers first, aggregators next, knowledge bases last (findings item 60)
    assert [s["name"] for s in r.json()["scrapers"]] == ["sec_edgar", "open_corporates", "wikidata"]


def test_scraper_source_status_known_and_unknown(client, monkeypatch):
    monkeypatch.setattr("app.scraper.sources.get_source_enabled", lambda name: True)
    assert client.get("/v1/scraper/source/wikidata/status").status_code == 200
    assert client.get("/v1/scraper/source/nope/status").status_code == 404   # unknown → 404 before any DB check


def test_scraper_source_run_requires_auth(client):
    r = client.post("/v1/scraper/source/wikidata/run", params={"company": "Acme"})
    assert r.status_code in (401, 403)   # no token


def test_scraper_source_run_master_off_and_unknown(client, make_token, monkeypatch):
    from app.config import settings
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    # master switch off → 403 even for a real scraper
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", False)
    assert client.post("/v1/scraper/source/wikidata/run", params={"company": "Acme"}, headers=tok).status_code == 403
    # master on, but no such scraper → 404
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    assert client.post("/v1/scraper/source/nope/run", params={"company": "Acme"}, headers=tok).status_code == 404


@pytest.mark.usefixtures("fake_arcadedb")   # its helpers query past the mock (item 52)
def test_scraper_source_run_dispatches_to_registered(client, make_token, monkeypatch):
    from app.config import settings
    import app.scraper.scraper_registry as reg
    from app.scraper.scraper_registry import ScraperSpec
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    fake = ScraperSpec("faketest",
                       lambda q, d, c=None: {"status": "ok", "total": 7, "echo": q, "depth": d, "country": c},
                       lambda: True)
    monkeypatch.setattr(reg, "_registry", {**reg._registry, "faketest": fake})

    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    r = client.post("/v1/scraper/source/faketest/run", params={"company": "Acme", "depth": 1}, headers=tok)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "total": 7, "echo": "Acme", "depth": 1, "country": None}

    # The same endpoint can restrict a source to one country, upper-cased on the way in
    # so the ISO-2 comparisons downstream match.
    r = client.post("/v1/scraper/source/faketest/run",
                    params={"company": "Acme", "depth": 1, "country": "de"}, headers=tok)
    assert r.json()["country"] == "DE"

    r = client.post("/v1/scraper/source/faketest/run",
                    params={"company": "Acme", "country": "Germany"}, headers=tok)
    assert r.status_code == 422        # ISO-2 or nothing


def test_sec_ex21_run_requires_contributor(client, make_token):
    # anonymous / viewer are refused before any work
    assert client.post("/v1/scraper/sec-ex21/run", params={"company": "Apple"}).status_code in (401, 403)
    tok = {"Authorization": f"Bearer {make_token(role='viewer')}"}
    assert client.post("/v1/scraper/sec-ex21/run", params={"company": "Apple"}, headers=tok).status_code == 403


def test_sec_ex21_run_delegates_and_maps_needs_scrape_to_409(client, make_token, monkeypatch):
    from app.config import settings
    import app.scraper.runner_sec_filings as runner_sec_filings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", True)
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}

    monkeypatch.setattr(runner_sec_filings, "run_sec_ex21",
                        lambda company, force=False: {"status": "ok", "total": 12, "company": company})
    r = client.post("/v1/scraper/sec-ex21/run", params={"company": "Apple"}, headers=tok)
    assert r.status_code == 200 and r.json()["total"] == 12

    # a company without a CIK yet → 409, the same contract 13F uses
    monkeypatch.setattr(runner_sec_filings, "run_sec_ex21",
                        lambda company, force=False: {"status": "needs_sec_scrape",
                                                      "detail": "run the SEC EDGAR scrape first"})
    r = client.post("/v1/scraper/sec-ex21/run", params={"company": "Apple"}, headers=tok)
    assert r.status_code == 409


def test_sec_ex21_run_master_off_is_403(client, make_token, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", False)
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    assert client.post("/v1/scraper/sec-ex21/run", params={"company": "Apple"}, headers=tok).status_code == 403


def test_backfill_industry_requires_contributor(client, make_token):
    assert client.post("/v1/scraper/backfill-industry").status_code in (401, 403)
    tok = {"Authorization": f"Bearer {make_token(role='viewer')}"}
    assert client.post("/v1/scraper/backfill-industry", headers=tok).status_code == 403


def test_backfill_industry_delegates_and_returns_counts(client, make_token, monkeypatch):
    from app.config import settings
    from app.scraper import industry_fill
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", True)
    seen = {}

    def fake(limit=None, fetch=None):
        seen["limit"] = limit
        return {"sec_candidates": 30, "sec_filled": 25,
                "sec_changes": [{"id": f"e{i}", "name": f"Co {i}", "code": "2834", "nace": "21"} for i in range(25)],
                "uk_companies": 2, "uk_statements": 3}
    monkeypatch.setattr(industry_fill, "backfill", fake)
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    r = client.post("/v1/scraper/backfill-industry", params={"limit": 40}, headers=tok)
    assert r.status_code == 200
    body = r.json()
    assert seen["limit"] == 40
    assert (body["status"], body["sec_filled"], body["uk_statements"]) == ("ok", 25, 3)
    assert "sec_changes" not in body and len(body["sec_sample"]) == 20   # counts for the script, a sample for a human


def test_backfill_industry_is_gated_like_the_sec_scrape(client, make_token, monkeypatch):
    from app.config import settings
    from app.scraper import industry_fill
    monkeypatch.setattr(industry_fill, "backfill", lambda **k: pytest.fail("reached EDGAR while disabled"))
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", False)
    assert client.post("/v1/scraper/backfill-industry", headers=tok).status_code == 403
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", False)
    assert client.post("/v1/scraper/backfill-industry", headers=tok).status_code == 403


# ── Stats endpoint ──────────────────────────────────────────────────────────────

def test_stats_is_public_and_maps_types(client, monkeypatch):
    import app.routers.stats as stats
    monkeypatch.setattr(stats, "_cache", None)  # bypass any cached value
    monkeypatch.setattr(stats, "run_sql", lambda *a, **k: [
        {"name": "Entity", "records": 14156151},
        {"name": "Person", "records": 10712221},
        {"name": "OWNS", "records": 1122319},
        {"name": "Source", "records": 4},
        {"name": "ScrapeRun", "records": 45},   # ignored (not in the map)
    ])
    r = client.get("/v1/stats")   # no auth token — public
    assert r.status_code == 200
    assert r.json() == {"companies": 14156151, "people": 10712221,
                        "relationships": 1122319, "sources": 4}


def test_stats_defaults_missing_types_to_zero(client, monkeypatch):
    import app.routers.stats as stats
    monkeypatch.setattr(stats, "_cache", None)
    monkeypatch.setattr(stats, "run_sql", lambda *a, **k: [{"name": "Entity", "records": 5}])
    body = client.get("/v1/stats").json()
    assert body == {"companies": 5, "people": 0, "relationships": 0, "sources": 0}


def test_stats_never_500s_on_db_error(client, monkeypatch):
    import app.routers.stats as stats
    monkeypatch.setattr(stats, "_cache", None)
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(stats, "run_sql", boom)
    r = client.get("/v1/stats")
    assert r.status_code == 200
    assert r.json() == {"companies": 0, "people": 0, "relationships": 0, "sources": 0}


# ── Search endpoint ────────────────────────────────────────────────────────────

@contextmanager
def _patch_search(entities, persons=(), exact=(), notable=(), fallback=(), companies=12_000):
    """Patch the search's SQL layer, dispatching by query shape (not call
    order, since the substring fallback only fires when the entity FULL_TEXT query
    is empty): the exact name_normalized lookup, the notable (wikidata) lookup, the
    entity CONTAINSTEXT query, the person CONTAINSTEXT query, and the LIKE fallback.
    The companies are read in `app.name_search`, the persons in the route. fake_db
    still backs the suppressed-node lookup after. `companies` is how many the graph has."""
    def _dispatch(sql, params=None):
        if "CONTAINSTEXT" in sql and "Person" in sql:
            return list(persons)
        if "LIKE" in sql:
            return list(fallback)
        if "wikidata_id IS NOT NULL" in sql:
            return list(notable)
        if "name_normalized = :nn" in sql:
            return list(exact)
        if "CONTAINSTEXT" in sql:
            return list(entities)
        if "count(*)" in sql:
            return [{"n": companies}]
        return []

    with patch("app.name_search.run_sql", side_effect=_dispatch), \
         patch("app.routers.search.run_sql", side_effect=_dispatch):
        yield


def test_search_returns_entity_results(client, fake_db):
    entity = {"id": "e1", "name": "AB InBev", "type": "company"}
    with _patch_search([entity]):
        r = client.get("/v1/search/", params={"q": "inbev"})
    assert r.status_code == 200
    results = r.json()
    assert len(results) == 1
    assert results[0]["node"]["name"] == "AB InBev"


def test_search_returns_person_results(client, fake_db):
    person = {"id": "p1", "full_name": "Tim Cook", "type": "person"}
    with _patch_search([], [person]):
        r = client.get("/v1/search/", params={"q": "tim cook"})
    assert r.status_code == 200
    results = r.json()
    assert len(results) == 1
    assert results[0]["type"] == "Person"


def test_search_combines_entity_and_person(client, fake_db):
    entity = {"id": "e1", "name": "Apple", "type": "company"}
    person = {"id": "p1", "full_name": "Apple Smith", "type": "person"}
    with _patch_search([entity], [person]):
        r = client.get("/v1/search/", params={"q": "apple"})
    assert r.status_code == 200
    assert len(r.json()) == 2


def test_search_with_country_filter(client, fake_db):
    entity = {"id": "e1", "name": "Heineken", "type": "company", "country": "NL"}
    with _patch_search([entity]):
        r = client.get("/v1/search/", params={"q": "heineken", "country": "NL"})
    assert r.status_code == 200
    assert len(r.json()) == 1


def test_search_strips_arcadedb_metadata_from_results(client, fake_db):
    entity = {"@rid": "#1:0", "@type": "Entity", "@cat": "v",
              "id": "e1", "name": "Acme", "type": "company"}
    with _patch_search([entity]):
        r = client.get("/v1/search/", params={"q": "acme"})
    node = r.json()[0]["node"]
    assert not any(k.startswith("@") for k in node)
    assert node["name"] == "Acme"


def test_search_rejects_short_query(client):
    assert client.get("/v1/search/", params={"q": "a"}).status_code == 422


def test_search_rejects_a_text_longer_than_any_name(client, fake_db):
    with _patch_search([]):
        assert client.get("/v1/search/", params={"q": "a" * 500}).status_code == 200
        assert client.get("/v1/search/", params={"q": "a" * 501}).status_code == 422


def test_search_takes_a_country_code_or_none(client, fake_db):
    with _patch_search([]):
        assert client.get("/v1/search/", params={"q": "acme", "country": ""}).status_code == 200
        assert client.get("/v1/search/", params={"q": "acme", "country": "DEU"}).status_code == 422


def test_a_percent_sign_in_the_query_is_one_character_of_it(client, fake_db):
    """In LIKE it stands for any text: the fallback may not take it for that."""
    asked = []
    with _patch_search([]), patch("app.name_search.run_sql",
                                  side_effect=lambda sql, params=None: asked.append(params) or [{"n": 1}]
                                  if "count(*)" in sql else asked.append(params) or []):
        client.get("/v1/search/", params={"q": "100% Example"})
    assert [p["pat"] for p in asked if p and "pat" in p] == ["%100? example%"]


def test_search_falls_back_to_substring_when_fulltext_empty(client, fake_db):
    # FULL_TEXT (CONTAINSTEXT) returns nothing — a degraded index — but the company
    # is in the DB and the LIKE fallback finds it.
    hit = {"id": "e9", "name": "SoftBank Group", "type": "company"}
    with _patch_search(entities=[], persons=[], fallback=[hit]):
        r = client.get("/v1/search/", params={"q": "softbank"})
    assert r.status_code == 200
    results = r.json()
    assert len(results) == 1 and results[0]["node"]["name"] == "SoftBank Group"


def test_search_no_fallback_when_fulltext_has_results(client, fake_db):
    # When the FULL_TEXT query already matches, the fallback must NOT run (its rows
    # would be ignored anyway) — the FULL_TEXT hit stands alone.
    ft = {"id": "e1", "name": "Apple Inc.", "type": "company"}
    never = {"id": "x", "name": "should-not-appear", "type": "company"}
    with _patch_search(entities=[ft], fallback=[never]):
        r = client.get("/v1/search/", params={"q": "apple"})
    assert r.status_code == 200
    ids = [x["node"]["id"] for x in r.json()]
    assert ids == ["e1"]


def test_search_fallback_disabled_by_setting(client, fake_db):
    from app.config import settings
    hit = {"id": "e9", "name": "SoftBank Group", "type": "company"}
    with patch.object(settings, "SEARCH_SUBSTRING_FALLBACK", False):
        with _patch_search(entities=[], fallback=[hit]):
            r = client.get("/v1/search/", params={"q": "softbank"})
    assert r.status_code == 200 and r.json() == []


@pytest.mark.parametrize("companies, found", [(250_000, ["e9"]), (250_001, [])])
def test_search_does_not_read_every_company_of_a_large_graph(client, fake_db, companies, found):
    # the fallback is a scan: half a minute on the full registers' 14 million
    # companies, for anybody who mistypes a name (findings item 413)
    hit = {"id": "e9", "name": "SoftBank Group", "type": "company"}
    with _patch_search(entities=[], fallback=[hit], companies=companies):
        r = client.get("/v1/search/", params={"q": "softbank"})
    assert r.status_code == 200 and [x["node"]["id"] for x in r.json()] == found


def test_every_name_a_route_looks_for_has_a_longest_length():
    """What is done to a name takes longer than the name grows. A new route that
    looks for one without `LONGEST_QUERY` is found here."""
    from app.main import app
    from app.searchable import LONGEST_QUERY
    spec = app.openapi()
    fields = [(path, p["name"], p["schema"]) for path, ops in spec["paths"].items() for op in ops.values()
              for p in op.get("parameters", []) if p["in"] == "query"]
    fields += [(model, name, schema) for model, body in spec["components"]["schemas"].items()
               for name, schema in body.get("properties", {}).items() if model.endswith(("Request", "Create"))]
    names = {(where, name): schema.get("maxLength") for where, name, schema in fields
             if name in ("q", "query", "company") or (where, name) == ("EntityCreate", "name")}
    assert len(names) == 13 and set(names.values()) == {LONGEST_QUERY}, names


def test_search_ranks_notable_wikidata_entity_first(client, fake_db):
    # Same match quality (both contain "heineken", tier 2): the curated Wikidata
    # company should float above raw GLEIF registry entries.
    gleif = {"id": "g1", "name": "HEINEKEN VIETNAM BEER", "type": "company"}
    notable = {"id": "w1", "name": "Heineken Holding", "type": "company", "wikidata_id": "Q1"}
    # DB returns the GLEIF one first; ranking should surface the notable one.
    with _patch_search([gleif, notable]):
        r = client.get("/v1/search/", params={"q": "heineken"})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "w1"


def test_search_notable_lookup_guarantees_parent_in_results(client, fake_db):
    # The curated parent is crowded OUT of the main CONTAINSTEXT results (only
    # GLEIF subsidiaries there) but the dedicated notable lookup still fetches it,
    # so it appears and ranks first.
    subs = [{"id": f"g{i}", "name": f"HEINEKEN SUB {i}", "type": "company"} for i in range(5)]
    notable = {"id": "w1", "name": "Heineken Holding", "type": "company", "wikidata_id": "Q1"}
    with _patch_search(subs, notable=[notable]):
        r = client.get("/v1/search/", params={"q": "heineken"})
    assert r.status_code == 200
    ids = [x["node"]["id"] for x in r.json()]
    assert ids[0] == "w1" and "w1" in ids


def test_search_notable_does_not_beat_a_better_name_match(client, fake_db):
    # A GLEIF subsidiary that matches BOTH query words must still beat a notable
    # entity that matches only one — notable is a tiebreaker, not an override.
    notable = {"id": "w1", "name": "Heineken Holding", "type": "company", "wikidata_id": "Q1"}
    subsidiary = {"id": "g1", "name": "Heineken Vietnam Brewery", "type": "company"}
    with _patch_search([notable, subsidiary]):
        r = client.get("/v1/search/", params={"q": "heineken vietnam"})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "g1"


def test_search_ranks_exact_match_first(client, fake_db):
    austria = {"id": "e2", "name": "Apple Sales International Austria GmbH", "type": "company"}
    main    = {"id": "e1", "name": "Apple Inc.", "type": "company"}
    # DB returns Austria first (worse match), but ranking should put Apple Inc. first
    with _patch_search([austria, main]):
        r = client.get("/v1/search/", params={"q": "apple inc."})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "e1"


def test_search_ranks_starts_with_before_contains(client, fake_db):
    division = {"id": "e2", "name": "Greater Apple Valley Holdings", "type": "company"}
    main     = {"id": "e1", "name": "Apple Inc.", "type": "company"}
    with _patch_search([division, main]):
        r = client.get("/v1/search/", params={"q": "apple"})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "e1"


def test_search_ranks_shorter_starts_with_name_first(client, fake_db):
    long_name  = {"id": "e2", "name": "Apple Sales International Austria GmbH", "type": "company"}
    short_name = {"id": "e1", "name": "Apple Inc.", "type": "company"}
    with _patch_search([long_name, short_name]):
        r = client.get("/v1/search/", params={"q": "apple"})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "e1"


def test_search_ranks_more_query_words_in_name_first(client, fake_db):
    # "dangote group" → the name matching BOTH words beats a bare "* Group" that
    # only matched the common word. DB returns the common-word hit first.
    group_noise = {"id": "e2", "name": "BLG Group", "type": "company"}
    both        = {"id": "e1", "name": "Carlsberg Group", "type": "company"}
    with _patch_search([group_noise, both]):
        r = client.get("/v1/search/", params={"q": "carlsberg group"})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "e1"   # matched 2 words, not just "group"


def test_search_exact_name_ranks_first(client, fake_db):
    # "BlackRock, Inc." — CONTAINSTEXT floods with fund variants that share the
    # common token "inc"; the exact company (fetched by the name_normalized
    # lookup) must still lead.
    exact = {"id": "br", "name": "BlackRock, Inc.", "name_normalized": "blackrock", "type": "company"}
    fund1 = {"id": "f1", "name": "BLACKROCK MUNIYIELD FUND, INC.", "name_normalized": "blackrock muniyield fund", "type": "company"}
    fund2 = {"id": "f2", "name": "BLACKROCK CAPITAL HOLDINGS, INC.", "name_normalized": "blackrock capital holdings", "type": "company"}
    # DB returns only the funds from CONTAINSTEXT; the exact node comes from the
    # name_normalized lookup.
    with _patch_search([fund1, fund2], exact=[exact]):
        r = client.get("/v1/search/", params={"q": "BlackRock, Inc."})
    assert r.status_code == 200
    assert r.json()[0]["node"]["id"] == "br"


def test_search_dedupes_repeated_node_id(client, fake_db):
    # ArcadeDB's FULL_TEXT can return a row per index bucket — same node twice.
    dup = {"id": "e1", "name": "Axel Springer SE", "type": "company"}
    with _patch_search([dup, dup]):
        r = client.get("/v1/search/", params={"q": "axel springer"})
    assert r.status_code == 200
    assert [x["node"]["id"] for x in r.json()] == ["e1"]


# ── Provenance: per-entry source + dates + verifiable link ──────────────────────

def test_sources_for_entity_returns_provenance(client, fake_db):
    # The endpoint runs several simple per-source queries and merges in Python.
    # Rows come back with the RETURN columns (source_url + source_home_url); the
    # router computes `url` (specific record wins over the source home page).
    fake_db.queue([
        {
            "id": "s1", "name": "SEC EDGAR", "type": "register",
            "credibility_score": 95,
            "source_home_url": "https://www.sec.gov",
            "source_url": "https://www.sec.gov/Archives/edgar/data/320193/000.../primary.htm",
            "source_date": "2025-02-14",
            "last_scraped_at": "2026-07-12T09:00:00+00:00",
        },
    ])
    r = client.get("/v1/sources/entity/e1")
    assert r.status_code == 200
    row = r.json()[0]
    assert row["url"].endswith("primary.htm")          # specific record, verifiable
    assert row["source_date"] == "2025-02-14"          # date recorded in the source
    assert row["last_scraped_at"].startswith("2026-07-12")  # when we last checked it


def test_sources_for_entity_carries_how_far_the_register_checked_the_record(client, fake_db):
    # A GLEIF relationship claim says how far the LOU checked it; the row
    # passes it through (42 % of GLEIF's ownership is entity-supplied only).
    fake_db.queue([
        {
            "id": "s3", "name": "GLEIF", "type": "register", "credibility_score": 92,
            "source_home_url": "https://www.gleif.org",
            "source_url": "https://search.gleif.org/#/record/X", "source_date": "2023-06-02",
            "last_scraped_at": "2026-10-13T00:00:00+00:00", "filing_type": "RR",
            "read_from": "field", "validation_sources": "ENTITY_SUPPLIED_ONLY",
            "validation_documents": "OTHER_OFFICIAL_DOCUMENTS",
        },
    ])
    r = client.get("/v1/sources/entity/e1")
    assert r.status_code == 200
    row = r.json()[0]
    assert row["validation_sources"] == "ENTITY_SUPPLIED_ONLY"
    assert row["validation_documents"] == "OTHER_OFFICIAL_DOCUMENTS"
    assert row["credibility_score"] == 92


def test_sources_for_entity_falls_back_to_home_url(client, fake_db):
    # Older/manual data has no per-edge source_url → fall back to the source home.
    fake_db.queue([
        {
            "id": "s2", "name": "Wikidata", "type": "knowledge_base",
            "credibility_score": 70,
            "source_home_url": "https://www.wikidata.org",
            "source_url": None, "source_date": None, "last_scraped_at": None,
        },
    ])
    r = client.get("/v1/sources/entity/e1")
    assert r.status_code == 200
    assert r.json()[0]["url"] == "https://www.wikidata.org"


def test_sources_for_entity_excludes_subsidiaries(client, fake_db):
    # An entity's Sources panel must not list a row per subsidiary — that
    # flooded the panel, and a subsidiary's own source shows when you select it.
    #
    # This used to depend on deliberately *not* writing an outbound-ownership
    # query. Relationship provenance now comes from Claim rows selected on
    # `to_id`, so only things asserted *about* this entity match: a claim about
    # a subsidiary carries from_id = this entity and is never selected. The
    # exclusion is structural rather than an omission someone could undo.
    r = client.get("/v1/sources/entity/e1")
    assert r.status_code == 200
    cyphers = [c for c, _ in fake_db.calls]
    # relationship claims + entity-self (+ the VotingGroup read the fake's empty
    # entity answer triggers, 2026-10-26); never a walk over OWNS
    assert len(cyphers) == 3 and not any("OWNS" in c for c in cyphers)
    assert any("MATCH (c:Claim {to_id: $entity_id})" in c for c in cyphers)
    assert not any("from_id: $entity_id" in c for c in cyphers)


def test_sources_for_entity_reads_relationship_provenance_from_claims(client, fake_db):
    # The edges carry one source_id each, so reading provenance from them
    # reported a single source per relationship — when a second source confirmed
    # an ownership it overwrote the first's link and the earlier source vanished.
    r = client.get("/v1/sources/entity/e1")
    assert r.status_code == 200
    cyphers = [c for c, _ in fake_db.calls]
    assert not any("[r:OWNS]" in c or "[r:HAS_ROLE]" in c for c in cyphers)


def test_create_dual_listed_links_two_entities(client, fake_db, make_token):
    fake_db.queue([{"r": {"source_id": "s1"}}])  # MERGE ... RETURN r
    r = client.post(
        "/v1/relationships/dual-listed",
        json={"entity_a_id": "unilever-plc", "entity_b_id": "unilever-nv",
              "source_id": "s1", "source_url": "https://www.wikidata.org/wiki/Q157062"},
        headers=auth(make_token, "contributor"),
    )
    assert r.status_code == 200
    cypher, params = fake_db.calls[-1]
    assert "DUAL_LISTED_WITH" in cypher
    assert params["entity_a_id"] == "unilever-plc"
    assert params["entity_b_id"] == "unilever-nv"
    assert params["last_scraped_at"]  # server-stamped


def test_create_dual_listed_404_when_entity_missing(client, fake_db, make_token):
    fake_db.queue([])  # MERGE matched nothing
    r = client.post(
        "/v1/relationships/dual-listed",
        json={"entity_a_id": "a", "entity_b_id": "missing"},
        headers=auth(make_token, "contributor"),
    )
    assert r.status_code == 404


@pytest.mark.usefixtures("fake_arcadedb")   # its helpers query past the mock (item 52)
def test_create_owns_persists_provenance(client, fake_db, make_token):
    fake_db.queue([{"id": "a"}],                  # owner label lookup: Entity hit
                  [{"r": {"source_id": "s1"}}])   # CREATE ... RETURN r
    r = client.post(
        "/v1/relationships/owns",
        json={
            "owner_id": "a", "owned_id": "b", "ownership_type": "majority",
            "source_id": "s1",
            "source_url": "https://www.sec.gov/Archives/edgar/data/1/x.htm",
            "source_date": "2025-02-14",
        },
        headers=auth(make_token, "contributor"),
    )
    assert r.status_code == 200
    # The write must carry provenance into the DB layer, including a
    # server-stamped last_scraped_at.
    cypher, params = fake_db.calls[-1]
    assert params["source_url"] == "https://www.sec.gov/Archives/edgar/data/1/x.htm"
    assert params["source_date"] == "2025-02-14"
    assert params["last_scraped_at"]  # non-empty ISO timestamp
    # The owner anchor carries the label the lookup found — unlabelled it
    # scans every vertex type (app/db/anchors.py).
    assert "MATCH (owner:Entity {id: $owner_id})" in cypher
    assert "MATCH (owned:Entity {id: $owned_id})" in cypher


def test_create_owns_by_a_person_anchors_on_person(client, fake_db, make_token):
    fake_db.queue([],                             # not an Entity
                  [{"id": "a"}],                  # a Person
                  [{"r": {"source_id": "s1"}}])
    r = client.post(
        "/v1/relationships/owns",
        json={"owner_id": "a", "owned_id": "b", "ownership_type": "majority"},
        headers=auth(make_token, "contributor"),
    )
    assert r.status_code == 200
    assert "MATCH (owner:Person {id: $owner_id})" in fake_db.calls[-1][0]


def test_close_owns_anchors_on_the_owners_label(client, fake_db, make_token):
    fake_db.queue([], [{"id": "a"}], [{"r": {}}])
    with patch("app.routers.relationships.settle_pair") as settled:
        r = client.post(
            "/v1/relationships/owns/close",
            params={"owner_id": "a", "owned_id": "b", "until": "2026-01-01"},
            headers=auth(make_token, "contributor"),
        )
    assert r.status_code == 200
    assert "MATCH (owner:Person {id: $owner_id})-[r:OWNS]->(owned:Entity {id: $owned_id})" \
        in fake_db.calls[-1][0]
    settled.assert_called_once_with("a", "b", "2026-01-01")


def test_close_owns_unknown_owner_is_404_without_a_scan(client, fake_db, make_token):
    fake_db.queue([], [])
    r = client.post(
        "/v1/relationships/owns/close",
        params={"owner_id": "ghost", "owned_id": "b", "until": "2026-01-01"},
        headers=auth(make_token, "contributor"),
    )
    assert r.status_code == 404
    assert len(fake_db.calls) == 3      # three indexed lookups (Entity, Person, VotingGroup), no unlabelled MATCH


def test_create_owns_records_the_claim(client, fake_db, make_token):
    """The manual API asserts like any scraper: edge + claim, or the entry
    could never corroborate (or be contradicted by) a scraped one."""
    fake_db.queue([{"id": "a"}], [{"r": {"source_id": "s1"}}])
    with patch("app.routers.relationships.record_claim") as rc:
        r = client.post(
            "/v1/relationships/owns",
            json={"owner_id": "a", "owned_id": "b", "ownership_type": "majority",
                  "stake_percent": 61.0, "source_id": "s1",
                  "source_url": "https://example.com/x", "source_date": "2025-02-14"},
            headers=auth(make_token, "contributor"),
        )
    assert r.status_code == 200
    kw = rc.call_args.kwargs
    assert (kw["from_id"], kw["to_id"], kw["source_id"]) == ("a", "b", "s1")
    assert kw["stake_percent"] == 61.0
    assert kw["ownership_type"] == "majority"     # the enum's value, not its repr
    assert kw["credibility_score"] == 80          # unstated → claim default, not None


def test_create_owns_without_a_source_records_no_claim(client, fake_db, make_token):
    """A claim is one source's statement; keyed on (kind|from|to|source), an
    unsourced one would collide with every other unsourced claim on the pair."""
    fake_db.queue([{"id": "a"}], [{"r": {}}])
    with patch("app.routers.relationships.record_claim") as rc:
        r = client.post(
            "/v1/relationships/owns",
            json={"owner_id": "a", "owned_id": "b", "ownership_type": "majority"},
            headers=auth(make_token, "contributor"),
        )
    assert r.status_code == 200
    rc.assert_not_called()


def test_create_owns_failure_records_no_claim(client, fake_db, make_token):
    """No edge, no claim — a 404 must not leave evidence for a fact that was
    never written."""
    fake_db.queue([])  # CREATE matched nothing
    with patch("app.routers.relationships.record_claim") as rc:
        r = client.post(
            "/v1/relationships/owns",
            json={"owner_id": "a", "owned_id": "missing",
                  "ownership_type": "majority", "source_id": "s1"},
            headers=auth(make_token, "contributor"),
        )
    assert r.status_code == 404
    rc.assert_not_called()


def test_owners_query_drops_proven_shortcuts(fake_db):
    """search.py's node sections already exclude shortcut-stamped edges; the
    owners list must apply the same rule or the two views disagree about who
    owns the company (the exact drift class this refactor exists to end)."""
    from app.routers.relationships import owners_of
    owners_of("e1")
    cypher, _ = fake_db.calls[0]
    assert "r.shortcut IS NULL OR r.shortcut <> true" in cypher


# ── SEC acquisitions (XBRL business combinations) ──────────────────────────────

def test_sec_acquisitions_run_requires_contributor(client, make_token):
    assert client.post("/v1/scraper/sec-acquisitions/run", params={"company": "Alphabet"}).status_code in (401, 403)
    tok = {"Authorization": f"Bearer {make_token(role='viewer')}"}
    assert client.post("/v1/scraper/sec-acquisitions/run", params={"company": "Alphabet"},
                       headers=tok).status_code == 403


def test_sec_acquisitions_run_delegates_and_maps_needs_scrape_to_409(client, make_token, monkeypatch):
    from app.config import settings
    import app.scraper.runner_sec_filings as runner_sec_filings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", True)
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    seen = {}

    def fake(company, force=False, max_filings=None):
        seen.update(company=company, force=force, max_filings=max_filings)
        return {"status": "ok", "total": 2, "company": company}
    monkeypatch.setattr(runner_sec_filings, "run_sec_acquisitions", fake)
    r = client.post("/v1/scraper/sec-acquisitions/run",
                    params={"company": "Alphabet", "force": "true", "max_filings": 3}, headers=tok)
    assert r.status_code == 200 and r.json()["total"] == 2
    assert seen == {"company": "Alphabet", "force": True, "max_filings": 3}
    # the filing window is bounded
    assert client.post("/v1/scraper/sec-acquisitions/run", params={"company": "Alphabet", "max_filings": 0},
                       headers=tok).status_code == 422

    monkeypatch.setattr(runner_sec_filings, "run_sec_acquisitions",
                        lambda company, force=False, max_filings=None: {
                            "status": "needs_sec_scrape", "detail": "run the SEC EDGAR scrape first"})
    r = client.post("/v1/scraper/sec-acquisitions/run", params={"company": "Alphabet"}, headers=tok)
    assert r.status_code == 409


def test_sec_acquisitions_run_master_off_is_403(client, make_token, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", False)
    tok = {"Authorization": f"Bearer {make_token(role='contributor')}"}
    assert client.post("/v1/scraper/sec-acquisitions/run", params={"company": "Alphabet"},
                       headers=tok).status_code == 403


# ── Run-all: an errored source fails the run row ────────────────────────────────

def _run_all_with(monkeypatch, results):
    """POST /scraper/run-all with run_scrape_all faked; returns (response, run row)."""
    from contextlib import contextmanager
    from app.config import settings
    import app.scraper.router as router
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(router, "run_scrape_all",
                        lambda company, depth: {"status": "ok", "query": company,
                                                "results": results})
    rows: list[dict] = []

    @contextmanager
    def fake_record_run(source, target, reason=None):
        out = {"total": 0, "source": source}
        yield out
        rows.append(out)

    monkeypatch.setattr(router, "record_run", fake_record_run)
    return rows


def test_run_all_with_an_errored_source_logs_failed_and_names_it(client, make_token, monkeypatch):
    rows = _run_all_with(monkeypatch, {
        "wikidata": {"status": "ok", "total": 7, "entity_id": "lei:X"},
        "sec_edgar": {"status": "error", "detail": "unsupported operand type"},
        "open_corporates": {"status": "disabled"},
    })
    r = client.post("/v1/scraper/run-all", params={"company": "Toast"}, headers=auth(make_token))
    assert r.status_code == 200               # the caller still gets every source's result
    (row,) = rows
    assert row["status"] == "failed"
    assert row["note"] == "sec_edgar: unsupported operand type"
    assert row["total"] == 7                  # what the other sources wrote is kept
    assert row["entity_id"] == "lei:X"


def test_run_all_names_every_errored_source(client, make_token, monkeypatch):
    rows = _run_all_with(monkeypatch, {
        "wikidata": {"status": "error", "detail": "timeout"},
        "sec_edgar": {"status": "error"},
    })
    client.post("/v1/scraper/run-all", params={"company": "Toast"}, headers=auth(make_token))
    assert rows[0]["status"] == "failed"
    assert rows[0]["note"] == "wikidata: timeout; sec_edgar: error"


def test_run_all_without_errors_stays_ok(client, make_token, monkeypatch):
    rows = _run_all_with(monkeypatch, {
        "wikidata": {"status": "ok", "total": 3},
        "sec_edgar": {"status": "no_results"},
        "open_corporates": {"status": "disabled"},
    })
    client.post("/v1/scraper/run-all", params={"company": "Toast"}, headers=auth(make_token))
    assert "status" not in rows[0] and "note" not in rows[0]
    assert rows[0]["total"] == 3


def test_persons_are_merged_through_one_path_only(client, make_token):
    """Findings item 125: the first person dedup (`POST /scraper/deduplicate-persons`)
    merged on a reversed name alone and left no log, no forwarding row and no
    undo picture. It is gone; `merge_person_records` is the one path."""
    from app.scraper import maintenance
    r = client.post("/v1/scraper/deduplicate-persons",
                    headers={"Authorization": f"Bearer {make_token(role='admin')}"})
    assert r.status_code in (404, 405)
    assert not hasattr(maintenance, "deduplicate_person_nodes")
    assert not hasattr(maintenance, "_migrate_person_edges")


def test_no_route_deletes_a_company_by_name_with_every_unconnected_node(client, make_token):
    """Findings item 127: `DELETE /scraper/company?name=` deleted every company of
    that name and then every person and company in the graph without an edge —
    on dev 75 records nobody asked about, the Wikidata claims-only endpoints
    among them, and with a full GLEIF import most of the graph. It is gone; one
    record is deleted by id (`DELETE /entities/{id}`)."""
    from app.scraper import maintenance
    r = client.delete("/v1/scraper/company", params={"name": "Acme Holdings"},
                      headers={"Authorization": f"Bearer {make_token(role='admin')}"})
    assert r.status_code in (404, 405)
    assert not hasattr(maintenance, "purge_company")
    assert not hasattr(maintenance, "CompanyNotFound")


# ── /search/address: the companies at one registered office ────────────────────

def test_address_requires_a_key(client, fake_db):
    assert client.get("/v1/search/address").status_code == 422


def test_address_caps_the_page(client, fake_db):
    r = client.get("/v1/search/address", params={"key": "1209 orange st", "limit": 1001})
    assert r.status_code == 422


def test_address_404_when_nobody_is_registered_there(client, fake_db):
    fake_db.queue([{"n": 0}])  # the count
    r = client.get("/v1/search/address", params={"key": "1209 orange st"})
    assert r.status_code == 404


def test_address_lists_the_companies(client, fake_db):
    fake_db.queue([{"n": 2}],
                  [{"e": {"id": "a", "name": "Alpha", "address": "1209 Orange St"}},
                   {"e": {"id": "b", "name": "Beta", "address": "1209 Orange St"}}])
    r = client.get("/v1/search/address", params={"key": "1209 Orange St."})
    assert r.status_code == 200
    body = r.json()
    assert body["key"] == "1209 orange st" and body["count"] == 2
    assert [e["id"] for e in body["entities"]] == ["a", "b"]
    assert body["address"] == "1209 Orange St"
