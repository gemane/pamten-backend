"""
Integration-test support: run selected tests against a REAL ArcadeDB.

The rest of the suite fakes the DB at the db.get_session() seam, which is fast
but cannot catch two whole classes of bug that only surface against a real
ArcadeDB:

  1. Cypher dialect — ArcadeDB's Cypher engine rejects constructs Neo4j accepts
     (list literals, list indexing, UNWIND, COALESCE, ...).
  2. Result shape — the real _Record type has no keys(), so dict(rec) on a whole
     row raises; only reading columns via rec["x"] / rec.get("x") works.

Both shipped to production once (the /sources/entity provenance endpoint 500'd
on both) precisely because the mocked tests couldn't see them. These tests run
the real read/write Cypher end-to-end.

## How to run

Start a throwaway ArcadeDB (Docker), point the env at it, then run:

    docker run -d --rm --name arcadedb-it -p 127.0.0.1:2480:2480 \
        -e JAVA_OPTS="-Darcadedb.server.rootPassword=playwithdata" \
        arcadedata/arcadedb:latest

    export ARCADEDB_IT_URL=http://localhost:2480
    export ARCADEDB_IT_USERNAME=root
    export ARCADEDB_IT_PASSWORD=playwithdata

    pytest tests/integration -v

Without ARCADEDB_IT_URL set, every test here is SKIPPED, so the default
`pytest` run and CI stay green with no ArcadeDB required. A dedicated
ARCADEDB_IT_* env (separate from ARCADEDB_*) makes it impossible to point these
create/drop-database tests at production by accident.
"""
import os
import uuid
from contextlib import contextmanager

import httpx
import pytest

from tests.integration import query_plans as plans

#: the edge types are not part of the app's index bootstrap
_EDGE_TYPES = ("OWNS", "HAS_ROLE", "DUAL_LISTED_WITH", "SUCCEEDED_BY", "RELATED_TO", "MEMBER_OF")


def _server_command(url: str, auth: tuple[str, str], command: str) -> None:
    """Run a server-level command (create/drop database) via the ArcadeDB API."""
    resp = httpx.post(
        f"{url.rstrip('/')}/api/v1/server",
        json={"command": command},
        auth=auth,
        timeout=30.0,
    )
    if resp.status_code not in (200, 201, 204):
        raise RuntimeError(f"server command failed [{resp.status_code}]: {resp.text[:300]}")


@pytest.fixture(scope="session")
def _server() -> tuple[str, tuple[str, str]]:
    """(url, (user, password)) of the server the tests may create and drop
    databases on; skips when none is configured."""
    url = os.environ.get("ARCADEDB_IT_URL")
    if not url:
        pytest.skip("ARCADEDB_IT_URL not set — skipping real-ArcadeDB integration tests")
    pw = os.environ.get("ARCADEDB_IT_PASSWORD")
    if not pw:
        pytest.skip("ARCADEDB_IT_PASSWORD not set — skipping real-ArcadeDB integration tests")
    return url, (os.environ.get("ARCADEDB_IT_USERNAME", "root"), pw)


@contextmanager
def _database(server, name: str, patch: pytest.MonkeyPatch):
    """The app's DB layer pointed at a new database with the app's schema,
    dropped afterwards."""
    from app.config import settings
    from app.db import arcadedb
    from app.db.schema import ensure_indexes

    url, auth = server
    _server_command(url, auth, f"create database {name}")
    # arcadedb._post reads settings.ARCADEDB_URL/DATABASE per call; the pooled
    # client captures the credentials, so reset it after changing them.
    patch.setattr(settings, "ARCADEDB_URL", url)
    patch.setattr(settings, "ARCADEDB_USERNAME", auth[0])
    patch.setattr(settings, "ARCADEDB_PASSWORD", auth[1])
    patch.setattr(settings, "ARCADEDB_DATABASE", name)
    arcadedb.close_client()
    try:
        ensure_indexes()  # vertex types + id indexes (Entity, Source, Person, ...)
        for etype in _EDGE_TYPES:
            arcadedb.run_sql(f"CREATE EDGE TYPE {etype} IF NOT EXISTS")
        yield arcadedb
    finally:
        arcadedb.close_client()
        try:
            _server_command(url, auth, f"drop database {name}")
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass


@pytest.fixture(scope="session")
def query_plans(_server):
    """Which statements of the app read a whole table (query_plans.py): one
    judge, and one seeded database to ask for plans, per test worker."""
    url, auth = _server
    name = f"owlgraph_it_plans_{uuid.uuid4().hex[:8]}"
    with pytest.MonkeyPatch.context() as patch, _database(_server, name, patch) as arcadedb:
        plans.seed(arcadedb.run_sqlscript)
        patch.undo()                                   # its settings were for the seeding alone
        with httpx.Client(auth=auth, timeout=30.0) as client:
            def explain(language: str, statement: str, params: dict) -> str:
                resp = client.post(f"{url.rstrip('/')}/api/v1/command/{name}",
                                   json={"language": language, "command": f"EXPLAIN {statement}", "params": params})
                if resp.status_code != 200:
                    raise RuntimeError(f"[{resp.status_code}] {resp.text[:300]}")
                return resp.json()["explain"]
            yield plans.QueryPlans(explain)


@pytest.fixture
def it_db(_server, query_plans, monkeypatch):
    """
    Yield with the app's DB layer pointed at a fresh, isolated ArcadeDB database
    (created for this test and dropped afterwards). Skips when ARCADEDB_IT_URL is
    not configured. Fails a test whose app code sent a statement that reads a
    whole table for want of an index (query_plans.py).
    """
    # The data-mode cache (app.scraper.sources._MODE_CACHE) outlives a test
    # database: a map read from the previous test's Source nodes within its
    # 60-second TTL answered for this one, so the Wikidata person tests
    # passed or failed with the order and the clock. A fresh database starts
    # with an empty cache.
    from app import kept_answers
    from app.scraper import sources
    sources._MODE_CACHE["at"] = None
    sources._MODE_CACHE["by_source_id"] = {}
    # and no answer of another test's database is kept, however slow the machine
    monkeypatch.setattr(kept_answers, "AT_ONCE", float("inf"))
    kept_answers.forget()

    with _database(_server, f"owlgraph_it_{uuid.uuid4().hex[:8]}", monkeypatch) as arcadedb:
        monkeypatch.setattr(arcadedb, "_post_raw", query_plans.watching(arcadedb._post_raw))
        yield arcadedb
    found = query_plans.complaints()
    assert not found, "\n" + "\n\n".join(found)
