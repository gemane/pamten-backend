"""
Shared pytest fixtures.

Env vars are set at module level (before any app import) so that
Settings() can initialise without a real .env file.
The autouse fixture re-applies them per-test via monkeypatch so that
individual tests can safely override them.
"""

import os

# Set at module level — these run before any test-file import
_TEST_ENV = {
    "ARCADEDB_URL":                  "http://localhost:2480",
    "ARCADEDB_USERNAME":             "test",
    "ARCADEDB_PASSWORD":             "test",
    "ARCADEDB_DATABASE":             "test",
    "SCRAPER_ENABLED":               "true",
    "SCRAPER_SEC_EDGAR_ENABLED":     "true",
    "SCRAPER_OPENCORPORATES_ENABLED":"true",
    "OPENCORPORATES_API_KEY":        "",
    "SECRET_KEY":                    "test-secret-key-not-for-production-use-only-tests",
}
for k, v in _TEST_ENV.items():
    os.environ.setdefault(k, v)

# Never send real email from the test suite. Some tests exercise the register /
# reset paths without stubbing the sender, so with real SMTP creds in a local
# .env the suite would actually send verification mail to the fake test addresses
# (new@example.com, first@example.com, …) and get bounced. Force the console backend here —
# an env var beats the .env file, so this overrides any real SMTP config.
os.environ["EMAIL_BACKEND"] = "console"
os.environ["SMTP_HOST"] = ""
# Never write the source call counts from the suite (app/source_calls.py): the
# API's lifespan would start the flusher against whatever database is configured.
os.environ["SOURCE_CALLS_ENABLED"] = "false"

import pytest  # noqa: E402  (env vars above must be set before app imports)
from contextlib import contextmanager  # noqa: E402
from unittest.mock import patch  # noqa: E402

# The developer's own .env is not read, here as in CI, where there is none: with a plain copy of
# .env.example, which switches Wikidata off, 17 tests failed on a new computer (findings item 447).
# Before any other module of the app, because some read a setting when they are imported.
from app import config  # noqa: E402
config.Settings.model_config["env_file"] = None
config.settings.__init__()


def import_the_app() -> list[str]:
    """Import every module of `app` before the first test (findings item 293).

    Most modules bind what they use when they are imported (`from
    app.db.arcadedb import run_sql`). A module imported for the FIRST time
    inside a test's `patch("app.db.arcadedb.run_sql")` binds the stub, and
    keeps it when the patch ends: `maintenance` did, in the securities bridge's
    tests, and the integration tests that ran after them in one process asked
    the stub instead of the database. Which test imports a module first
    depends on the files run and their order — so none does: the app is whole
    before any patch exists."""
    import importlib
    import pkgutil

    import app
    names = [m.name for m in pkgutil.walk_packages(app.__path__, "app.")]
    for name in names:
        importlib.import_module(name)
    return names


APP_MODULES = import_the_app()


def stubs_left_in(modules) -> list[str]:
    """The module-level names of `modules` that are a mock — what a patch that
    was never undone, or a module first imported under one, leaves behind."""
    from unittest.mock import NonCallableMock
    return sorted(f"{mod.__name__}.{name}" for mod in modules
                  for name, value in list(vars(mod).items()) if isinstance(value, NonCallableMock))


@pytest.fixture(scope="session", autouse=True)
def no_stub_outlives_the_run():
    """After the last test no module of the app holds a mock (item 293)."""
    yield
    import sys
    left = stubs_left_in([m for n, m in list(sys.modules.items()) if n == "app" or n.startswith("app.")])
    assert not left, f"a test's stub is still bound in the app after the run: {left}"


@pytest.fixture(autouse=True)
def scraper_env(monkeypatch):
    """Re-apply test env vars per-test so individual tests can override them."""
    for k, v in _TEST_ENV.items():
        monkeypatch.setenv(k, v)
    # The dev box's .env configures the real object store and a local filing
    # cache; the no-network guard below covers httpx only (boto3 does not use
    # it), so both are switched off here for every test. A test that wants the
    # store patches settings itself — see tests/test_objectstore_live.py.
    from app.config import settings
    monkeypatch.setattr(settings, "OBJECT_STORE_BUCKET", "")
    monkeypatch.setattr(settings, "SEC_CACHE_DIR", "")
    monkeypatch.setattr(settings, "SEC_NAME_LIST_DIR", "")     # the developer's .env may keep a name list


@pytest.fixture
def bucket(monkeypatch) -> dict[str, bytes]:
    """The object store in memory, {key: what lies there}, for a test that wants one."""
    from app import objectstore
    held: dict[str, bytes] = {}
    monkeypatch.setattr(objectstore, "enabled", lambda: True)
    monkeypatch.setattr(objectstore, "get", held.get)
    monkeypatch.setattr(objectstore, "put", lambda key, data, content_type=None: held.__setitem__(key, data) or True)
    monkeypatch.setattr(objectstore, "keys", lambda prefix: [key for key in held if key.startswith(prefix)])
    return held


# ── No test reaches the internet ──────────────────────────────────────────────
#
# The same reasoning as the forced console email backend above: a test that can
# reach the outside world eventually does, and the damage is silent. Here it took
# the form of "unit" tests calling Wikidata, EDGAR and GLEIF for real — a dozen
# seconds a run, until one finally timed out in CI and failed an unrelated branch,
# which is the worst possible moment to discover it.
#
# Every host is refused except the database. Integration tests genuinely need
# ArcadeDB and reach it over HTTP, so localhost and whatever ARCADEDB_IT_URL names
# are allowed through; everything else raises with the name of the host it wanted,
# which is the one fact needed to write the missing mock.
#
# `allow_network` is the opt-out, for a test whose whole point is a real request.
# There are none today, and adding one should feel like a decision.

_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}


def _allowed(url) -> bool:
    host = getattr(url, "host", None) or ""
    if host in _ALLOWED_HOSTS:
        return True
    for var in ("ARCADEDB_IT_URL", "ARCADEDB_URL"):
        configured = os.environ.get(var) or ""
        if host and host in configured:
            return True
    return False


class NetworkAccessAttempted(RuntimeError):
    """A test tried to reach a host that is not the database."""


@pytest.fixture(autouse=True)
def legal_identity_caches():
    """The registers' answers `legal_identity` caches for a day, and the
    annual-report covers `sec_edgar` keeps per URL, must not leak from one
    test's mocks into the next."""
    from app.scraper.legal_identity import clear_caches
    from app.scraper.sec_filer import _cover_of
    clear_caches()
    _cover_of.cache_clear()
    yield
    clear_caches()
    _cover_of.cache_clear()


@pytest.fixture(autouse=True)
def source_mode_cache():
    """Every test starts with the source data-mode cache warm and empty:
    every source draws (``full``) and no writer reads the Source nodes.

    Every OWNS/SUCCEEDED_BY writer asks `sources.edge_writes_suppressed`, which
    reads the Source nodes through `db.get_session` when its 60 s cache is
    cold. In a unit test that session is the test's mock, so a cold cache
    added one `session.run` the test did not expect. Three writer tests
    counted calls and passed only when an earlier test in the same worker had
    warmed the cache less than a minute before; alone, or first, they failed
    (findings item 43). Tests of the mode itself (test_data_mode.py) reset
    the cache in their own fixture, which runs after this one."""
    import time
    from app.scraper import sources
    sources._MODE_CACHE["at"] = time.monotonic()
    sources._MODE_CACHE["by_source_id"] = {}
    yield
    sources._MODE_CACHE["at"] = None
    sources._MODE_CACHE["by_source_id"] = {}


class DatabaseAccessAttempted(RuntimeError):
    """A unit test sent a request to the database (findings item 52)."""


def _database_address(url: str | None):
    from urllib.parse import urlsplit
    parts = urlsplit(url or "")
    return (parts.hostname, parts.port) if parts.hostname else None


def _is_database(url) -> bool:
    """The settings' address counts beside the variables': `scraper_env` puts the default into
    ARCADEDB_URL for each test, and the settings keep what the shell had given them."""
    here = (getattr(url, "host", None), getattr(url, "port", None))
    return here in {_database_address(u) for u in (config.settings.ARCADEDB_URL, os.environ.get("ARCADEDB_URL"),
                                                   os.environ.get("ARCADEDB_IT_URL"))}


def _app_call_site() -> str:
    """The innermost app frame outside app/db — the code that has to be stubbed."""
    import traceback
    frames = [f for f in traceback.extract_stack()
              if "/app/" in f.filename and "/app/db/" not in f.filename]
    if not frames:
        return "?"
    f = frames[-1]
    return f"app/{f.filename.split('/app/', 1)[1]}:{f.lineno} {f.name}"


@pytest.fixture(autouse=True)
def issuer_reports_no_share_count(monkeypatch):
    """Reading an issuer's 13D/G statements asks EDGAR for the issuer's own
    share count as well (findings item 254) — a request none of the tests
    written before it answers. None by default, as for an issuer that reports
    no count; a test of the count sets `sec_13dg._issuer_counts` itself."""
    from app.scraper import sec_13dg
    monkeypatch.setattr(sec_13dg, "_issuer_counts", lambda cik: lambda day: None)
    # … and, where a total fell by a quarter, for the issuer's 8-Ks (findings
    # item 332): none by default; a test of the rule sets `_rights_changes`
    monkeypatch.setattr(sec_13dg, "_rights_changes", lambda cik: lambda after, until: None)


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    if "allow_network" in request.keywords:
        yield
        return
    import httpx

    real_send = httpx.Client.send
    # The database stays reachable for the integration suite only. A unit test
    # mocks `db.get_session`, but a helper that queries through `run_sql`
    # directly went out to localhost:2480 with the unit-test credentials:
    # 162 requests from 72 tests, nearly all swallowed by best-effort code, so
    # the test passed while the path it claimed to cover read nothing — and
    # with the IT container up every one was a failed login towards the
    # brute-force lockout (findings item 52). Refused here, and the test FAILS
    # at teardown, because the swallowing code would hide a mere refusal.
    unit = ("tests" + os.sep + "integration" + os.sep) not in str(request.node.path)
    allow_db = "allow_db" in request.keywords
    reached: list[str] = []

    def guarded(self, request_, *a, **kw):
        if unit and not allow_db and _is_database(request_.url):
            reached.append(f"{request_.url.path} from {_app_call_site()}")
            raise DatabaseAccessAttempted(
                f"unit test sent {request_.url.path} to the database from "
                f"{_app_call_site()} — stub it, or mark the test `@pytest.mark.allow_db`")
        if not _allowed(request_.url):
            raise NetworkAccessAttempted(
                f"test tried to reach {request_.url.host} — mock it, or mark the test "
                f"`@pytest.mark.allow_network` if the request is the point")
        return real_send(self, request_, *a, **kw)

    monkeypatch.setattr(httpx.Client, "send", guarded)
    yield
    if reached:
        pytest.fail("unit test reached the database (stub the call, findings item 52):\n  "
                    + "\n  ".join(dict.fromkeys(reached)), pytrace=False)


class FakeArcadeDB:
    """Stands in for ArcadeDB's HTTP API in a unit test: every statement sent
    through `app.db.arcadedb` (run_sql, run_query, run_command, sqlscript and
    the `db` session that wraps them) is recorded and answered with no rows,
    unless `respond` scripted an answer for a statement containing a phrase."""

    def __init__(self):
        self.statements: list[tuple[str, str, dict]] = []   # (language, statement, params)
        self._answers: list[tuple[str, list]] = []

    def respond(self, phrase: str, rows: list) -> None:
        self._answers.append((phrase, rows))

    def sent(self, phrase: str) -> list[tuple[str, str, dict]]:
        return [s for s in self.statements if phrase in s[1]]

    def post_raw(self, endpoint, statement, params, language="cypher", timeout=None):
        self.statements.append((language, statement, dict(params or {})))
        for phrase, rows in self._answers:
            if phrase in statement:
                return {"result": rows}
        return {"result": []}


@pytest.fixture
def fake_arcadedb(monkeypatch):
    """Opt-in: a unit test whose code reaches the database past the mocked
    session (helpers that call `run_sql` themselves — the claims ledger, the
    stake history, the seat rules, the run log, the scrape's freshness stamp,
    the stored-entity lookup) answers them here instead of at localhost:2480
    (findings item 52). The guard in `no_network` fails any unit test that
    still sends one."""
    from app.db import arcadedb
    fake = FakeArcadeDB()
    monkeypatch.setattr(arcadedb, "_post_raw", fake.post_raw)
    return fake


# ── Router / auth test support ─────────────────────────────────────────────────
#
# These fixtures let the API be tested end-to-end (real auth, real security,
# real request validation) while the ArcadeDB layer is faked at the
# db.get_session() seam.
#
# Queued rows are wrapped in the SAME _Record type the real ArcadeDB layer
# returns, so mocked tests exercise the production record interface — e.g.
# dict(rec) on a whole row raises here just like it does against ArcadeDB
# (_Record has no keys()). Routers must use rec["x"] / rec.get("x").

class _FakeResult:
    def __init__(self, rows):
        # Import lazily: env vars are set at the top of this module before any
        # app import, so importing app.database here is safe.
        from app.database import _Record
        self._rows = [_Record(r) if isinstance(r, dict) else r for r in rows]

    def single(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _FakeSession:
    """Returns queued results from successive .run() calls, in order."""

    def __init__(self):
        self._queue = []
        self.calls = []  # list of (cypher, params) for assertions

    def queue(self, *results):
        for r in results:
            self._queue.append(r if isinstance(r, _FakeResult) else _FakeResult(r))
        return self

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        return self._queue.pop(0) if self._queue else _FakeResult([])


@pytest.fixture
def fake_db():
    """Patch db.get_session to yield a controllable fake session."""
    from app.database import db

    session = _FakeSession()

    @contextmanager
    def _get_session():
        yield session

    with patch.object(db, "get_session", _get_session):
        yield session


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture
def make_token():
    """Factory: make_token(role='admin', sub='u1', email='a@example.com') -> JWT string."""
    from app.auth.security import create_access_token

    def _make(role="viewer", sub="user-1", email="user@example.com"):
        return create_access_token({"sub": sub, "email": email, "role": role})

    return _make


@pytest.fixture(autouse=True)
def refresh_rows(request, monkeypatch):
    """Back the refresh-token store with an in-memory table instead of ArcadeDB.

    Patches ``run_sql`` rather than the store's functions, so the real
    ``app/auth/refresh.py`` logic — rotation, replay detection, revocation —
    runs in every test that logs in. Yields the row dict (token_hash → row) for
    assertions.

    Autouse because ``/auth/login`` now issues a refresh token: without this,
    every login test would attempt a real HTTP call to a database that isn't
    there. That call is caught and logged (issuing is best-effort), so the tests
    would still pass — while silently never setting a cookie. The fixture is
    what keeps that failure visible.

    The fake dispatches on which parameters a statement carries rather than
    parsing SQL, so it cannot catch a genuine SQL error. That is
    ``tests/integration/test_refresh_tokens_it.py``'s job, against a real
    ArcadeDB — which is why this fixture stands down for integration tests
    rather than quietly substituting itself for the thing they exist to check.
    """
    store: dict[str, dict] = {}
    if request.node.get_closest_marker("integration"):
        return store

    def fake_run_sql(sql: str, params: dict | None = None, **_kw):
        params = params or {}
        verb = sql.strip().split()[0].upper()

        if verb == "INSERT":
            store[params["h"]] = {
                "id": params["id"], "token_hash": params["h"],
                "user_id": params["u"], "family_id": params["f"],
                "issued_at": params["now"], "expires_at": params["exp"],
                "revoked_at": 0.0, "replaced_by": "",
            }
            return []

        if verb == "SELECT":
            row = store.get(params.get("h", ""))
            return [dict(row)] if row else []

        if "h" in params:
            rows = [r for r in store.values() if r["token_hash"] == params["h"]]
        elif "f" in params:
            rows = [r for r in store.values() if r["family_id"] == params["f"]]
        elif "u" in params:
            rows = [r for r in store.values() if r["user_id"] == params["u"]]
        else:
            rows = []

        if "revoked_at = 0.0" in sql:            # only-if-active guard
            rows = [r for r in rows if not r["revoked_at"]]
        if "expires_at <= :now" in sql:          # purge predicate
            rows = [r for r in rows if r["expires_at"] <= params["now"]]

        if verb == "DELETE":
            for r in rows:
                store.pop(r["token_hash"], None)
            return []

        for r in rows:                            # UPDATE
            r["revoked_at"] = params["now"]
            if "new" in params:
                r["replaced_by"] = params["new"]
        return [{"count": len(rows)}]

    import app.auth.refresh as _refresh
    monkeypatch.setattr(_refresh, "run_sql", fake_run_sql)
    return store


@pytest.fixture(autouse=True)
def rate_limit_rows(request, monkeypatch):
    """Back the counter of sign-ins, codes and mails with an in-memory table instead of
    ArcadeDB, and start every test with nothing counted.

    Like ``refresh_rows``: the statements are answered here, so the real
    ``app/auth/rate_limit.py`` counts in every test that signs in, and an integration test
    counts in its own database. Yields the rows by their key.
    """
    from app.auth import rate_limit, router as auth_router
    from app.routers import analytics, flags
    from app.scraper import ondemand
    for limit in (auth_router._sign_ins, auth_router._mails, flags._reports, analytics._events,
                  ondemand._look_ups):
        limit._calls.clear()

    rows: dict[str, dict] = {}
    if request.node.get_closest_marker("integration"):
        return rows

    def fake_run_sql(sql: str, params: dict, **_kw):
        verb = sql.split()[0]
        if verb == "SELECT":
            row = rows.get(params["k"])
            return [dict(row)] if row else []
        if verb == "UPDATE":
            rows[params["k"]] = {"timestamps": list(params["ts"]), "lockout_until": params["lu"],
                                 "lockout_count": params["lc"], "expires_at": params["exp"]}
            return []
        below = params.get("below", "").rstrip("%")
        for k in list(rows):
            if (k == params.get("k") or (below and k.startswith(below))
                    or rows[k]["expires_at"] < params.get("now", 0)):
                del rows[k]
        return []

    monkeypatch.setattr(rate_limit, "run_sql", fake_run_sql)
    return rows


_source_time = [0.0]


@pytest.fixture(autouse=True)
def source_pauses(monkeypatch):
    """The pauses between two requests to a source (`app/scraper/pace.py`) go by a clock of
    their own, which moves when one of them sleeps: the real rule runs in every test and none
    waits. Returns what was slept."""
    from app.scraper import pace
    slept: list[float] = []
    _source_time[0] += 1_000_000            # long after the last request of the test before

    def sleep(seconds: float) -> None:
        slept.append(round(seconds, 6))
        _source_time[0] += seconds

    monkeypatch.setattr(pace, "monotonic", lambda: _source_time[0])
    monkeypatch.setattr(pace, "sleep", sleep)
    return slept


# Registration now demands a KNOWN_SOURCES catalogue entry (the drift-killer:
# a source without one has no label/credibility for the writers to stamp).
# Fake specs in tests get throwaway entries via this helper.


@pytest.fixture
def fake_sources(monkeypatch):
    from app.scraper import scraper_registry

    def add(*names, kind="instant"):
        for n in names:
            monkeypatch.setitem(
                scraper_registry.KNOWN_SOURCES, n,
                {"kind": kind, "label": n.title(), "url": "https://example.test",
                 "credibility": 50, "quality": "community",
                 "description": "test fake"})
    return add



@pytest.fixture(autouse=True)
def _nothing_suppressed(request, monkeypatch):
    """Unit tests feed the database's answers from a queue, in the order a
    route asks. The suppression guard every public read loads (findings item
    130) would take two of those answers from each route, so here it is empty.
    What the guard really does to each route is
    `tests/integration/test_suppression_reads_it.py`'s job, against a real
    ArcadeDB — this fixture stands down there."""
    if request.node.get_closest_marker("integration"):
        return
    from app import suppressions
    monkeypatch.setattr(suppressions, "guard", lambda session: suppressions.Guard(set(), set()))


@pytest.fixture(autouse=True)
def _no_source_probes(monkeypatch):
    """`manage.py alerts` asks every outside source one question
    (`app/source_contracts.py`, findings item 137). No test may do that: a plain
    `alerts.collect()` in the integration suite sent twelve real requests from
    CI the first time it ran, and failed on their answers. A test of the probes
    switches them on and stubs `source_contracts.run`."""
    from app.config import settings
    monkeypatch.setattr(settings, "ALERT_SOURCE_PROBES", False)
