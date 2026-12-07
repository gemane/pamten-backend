"""
Tests for the /v1 API prefix.

Every router is served under /v1 and nowhere else. Until 2026-12 the same routes
also answered at their original unversioned paths, for clients that might have
pinned one; no such client existed, so the second mount was removed. These tests
are what should fail if a route starts answering at a bare path again — or if
the one deliberate exception, /app-version, stops doing so.

The examples are auth-gated routers that are always mounted: they answer 401
without touching the database, and a missing route answers 404 before any
dependency runs.
"""
from app.main import API_V1_PREFIX


def test_prefix_is_v1():
    assert API_V1_PREFIX == "/v1"


def _documented_paths(client) -> dict:
    return client.get("/openapi.json").json()["paths"]


def test_every_documented_api_path_is_versioned(client):
    paths = _documented_paths(client)
    unversioned = [p for p in paths if not p.startswith("/v1/")]
    # Health endpoints stay unversioned on purpose — uptime monitoring and
    # Render's health check point at a URL that must never move.
    assert sorted(unversioned) == ["/", "/health"]


def test_the_schema_documents_the_real_api(client):
    paths = _documented_paths(client)
    for expected in ("/v1/search/", "/v1/auth/login", "/v1/entities/", "/v1/flags"):
        assert expected in paths, f"{expected} missing from the OpenAPI schema"


def test_the_api_answers_under_v1(client):
    # 401 (not 404) proves the route exists and the auth dependency ran.
    for path in ("/v1/auth/users", "/v1/flags/"):
        assert client.get(path).status_code == 401, f"{path} is not served"


def test_no_api_route_answers_at_an_unversioned_path(client):
    for bare in ("/auth/users", "/flags/", "/search/?q=x", "/entities/", "/scraper/registry",
                 "/stats/", "/sources/", "/analytics/weekly", "/media", "/export"):
        assert client.get(bare).status_code == 404, f"{bare} is served without /v1"
    assert client.post("/auth/login", json={"email": "a@example.com", "password": "x"}).status_code == 404


def test_no_documented_route_answers_without_the_prefix(client):
    """Every documented /v1 route, asked for at its bare path with its own
    method, is not there — read from the schema, so a router mounted twice
    again fails here whatever its paths are. The version check is the one
    route with a bare path of its own."""
    import re
    served = []
    for path, methods in _documented_paths(client).items():
        if not path.startswith("/v1/") or path.startswith("/v1/app-version"):
            continue
        bare = re.sub(r"\{[^}]+\}", "x", path[len("/v1"):])
        for method in methods:
            if client.request(method.upper(), bare).status_code != 404:
                served.append(f"{method.upper()} {bare}")
    assert served == []


def test_health_is_not_served_under_v1(client):
    from unittest.mock import patch
    with patch("app.db.arcadedb.run_sql", return_value=[{"n": 1}]):
        assert client.get("/health").status_code == 200
    assert client.get("/v1/health").status_code == 404


def test_unknown_paths_still_404_under_the_prefix(client):
    assert client.get("/v1/definitely-not-a-route").status_code == 404
