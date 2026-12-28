"""
ArcadeDB HTTP client.

A single httpx.Client is shared across all queries so TCP (and TLS)
connections are pooled and kept alive. Previously every query opened and
closed its own connection, which was very costly inside the bulk-import
loops that issue thousands of queries. httpx.Client is safe for concurrent
use across threads, which is how FastAPI runs sync endpoints.

Environment variables
---------------------
ARCADEDB_URL       – base URL of the ArcadeDB server  (e.g. http://localhost:2480)
ARCADEDB_USERNAME  – database user
ARCADEDB_PASSWORD  – database password
ARCADEDB_DATABASE  – database name
"""
import threading
import time
import httpx
from app.config import settings

_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=60.0, pool=10.0)

_client: httpx.Client | None = None
_client_lock = threading.Lock()


class NoDatabase(RuntimeError):
    """The server answers, but the app has no database on it: it holds none of the
    configured name, or refuses the user. The message says what to do."""


def _get_client() -> httpx.Client:
    """Lazily build the shared, pooled client (double-checked locking)."""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = httpx.Client(
                    auth=(settings.ARCADEDB_USERNAME, settings.ARCADEDB_PASSWORD),
                    timeout=_TIMEOUT,
                    limits=httpx.Limits(
                        max_keepalive_connections=5,
                        max_connections=10,
                        keepalive_expiry=30.0,
                    ),
                )
    return _client


def close_client() -> None:
    """Close the pooled client (call on application shutdown)."""
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None


_MAX_RETRIES = 4


def _post(endpoint: str, statement: str, params: dict, language: str = "cypher",
          timeout: float | None = None) -> list[dict]:
    return _post_raw(endpoint, statement, params, language, timeout).get("result", [])


def _post_raw(endpoint: str, statement: str, params: dict, language: str = "cypher",
              timeout: float | None = None) -> dict:
    """The whole response body — `result` plus, for EXPLAIN, the plan text."""
    url  = f"{settings.ARCADEDB_URL}/api/v1/{endpoint}/{settings.ARCADEDB_DATABASE}"
    body = {"language": language, "command": statement, "params": params}
    # A per-request read/write timeout override (default = the client's 60s). Long
    # maintenance ops (REBUILD INDEX *) need this — and a direct connection, since
    # nginx in front of the dev DB caps requests at ~600s.
    kwargs = {}
    if timeout is not None:
        kwargs["timeout"] = httpx.Timeout(connect=10.0, read=timeout, write=timeout, pool=10.0)
    for attempt in range(_MAX_RETRIES + 1):
        try:
            resp = _get_client().post(url, json=body, **kwargs)
        except httpx.RequestError as exc:
            raise ConnectionError(f"ArcadeDB unreachable: {exc}") from exc

        if resp.status_code in (200, 201):
            return resp.json()
        _refuse_without_database(resp)

        # ArcadeDB MVCC conflict: retry with exponential backoff (0.1 → 0.8 s)
        if resp.status_code == 503 and "ConcurrentModificationException" in resp.text and attempt < _MAX_RETRIES:
            time.sleep(0.1 * (2 ** attempt))
            continue

        raise RuntimeError(
            f"ArcadeDB {endpoint} failed [{resp.status_code}]: {resp.text[:400]}"
        )
    # unreachable but makes type checkers happy
    raise RuntimeError(f"ArcadeDB {endpoint} failed after {_MAX_RETRIES} retries")


def _refuse_without_database(resp: httpx.Response) -> None:
    """Raise `NoDatabase` when the answer says that no statement can succeed here, whatever it
    asks: the database was never created, or the server does not let the user in."""
    url = settings.ARCADEDB_URL
    if resp.status_code == 404 and "DatabaseNotAvailableException" in resp.text:
        raise NoDatabase(f"ArcadeDB at {url} has no database '{settings.ARCADEDB_DATABASE}'. "
                         "Create it with: python manage.py init-schema --create-database")
    if resp.status_code == 403 and "ServerSecurityException" in resp.text:
        # the server's own word: a wrong password, or, after five of them, a locked account
        raise NoDatabase(f"ArcadeDB at {url} refuses the user '{settings.ARCADEDB_USERNAME}' "
                         f"(ARCADEDB_USERNAME, ARCADEDB_PASSWORD): {resp.json().get('detail')}")


def create_database() -> bool:
    """Create the configured database on the server, empty and without a schema. False when
    the server has it already."""
    server, name = f"{settings.ARCADEDB_URL}/api/v1", settings.ARCADEDB_DATABASE
    try:
        resp = _get_client().get(f"{server}/exists/{name}")
        if resp.status_code == 200:
            if resp.json().get("result"):
                return False
            resp = _get_client().post(f"{server}/server", json={"command": f"create database {name}"})
    except httpx.RequestError as exc:
        raise ConnectionError(f"ArcadeDB unreachable: {exc}") from exc
    if resp.status_code != 200:
        _refuse_without_database(resp)
        raise RuntimeError(f"ArcadeDB did not create the database '{name}' [{resp.status_code}]: {resp.text[:400]}")
    return True


def run_query(cypher: str, params: dict | None = None) -> list[dict]:
    """Execute a read-only Cypher query against /api/v1/query/{db}."""
    return _post("query", cypher, params or {})


def run_command(cypher: str, params: dict | None = None) -> list[dict]:
    """Execute a write Cypher command against /api/v1/command/{db}."""
    return _post("command", cypher, params or {})


def run_sql(command: str, params: dict | None = None, timeout: float | None = None) -> list[dict]:
    """Execute an ArcadeDB SQL command — used for schema DDL (Cypher can't).
    `timeout` (seconds) overrides the client's default read/write timeout for slow
    maintenance commands such as `REBUILD INDEX *`."""
    return _post("command", command, params or {}, language="sql", timeout=timeout)


def explain_sql(command: str, params: dict | None = None) -> str:
    """The query plan ArcadeDB would use for an SQL statement, as its pretty
    text (`FETCH FROM INDEX …` / `FETCH FROM TYPE …`). For tests that pin a
    query to the index it must use — the planner, not the author, decides."""
    body = _post_raw("command", f"EXPLAIN {command}", params or {}, language="sql")
    return body.get("explain") or ""


def run_sqlscript(script: str, params: dict | None = None) -> list[dict]:
    """Execute a multi-statement ArcadeDB SQL script in one request — used to
    batch bulk writes (Cypher can't; ArcadeDB rejects UNWIND)."""
    return _post("command", script, params or {}, language="sqlscript")
