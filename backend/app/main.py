import asyncio
import logging
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from app import analytics, source_calls
from app.body_limit import BodyLimit
from app.version import APP_VERSION
from app.config import settings
from app.db.arcadedb import close_client
from app.db.schema import ensure_indexes
from app.scraper.geocode import close_client as close_geocode_client
from app.scraper.sec_client import close_client as close_sec_client
from app.routers import (entities, persons, relationships, search, sources, federation,
                         flags, stats, app_version, export, media,
                         analytics as analytics_router)
from app.scraper import router as scraper_router
from app.scraper import sources_router
from app.auth import rate_limit, router as auth_router

# Emit app INFO logs (scrape/import progress) — without this the root logger
# stays at WARNING and those lines are lost. No-op if handlers already exist.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# ...but don't let httpx log every ArcadeDB request (a bulk import makes thousands).
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
# ...and not uvicorn's line for each request: it holds the caller's address and the
# whole URL, so who looked at which person. `_measure_request` writes the app's own,
# without either. Uvicorn sets its loggers up before it imports the app, so this stays.
logging.getLogger("uvicorn.access").disabled = True
_request_log = logging.getLogger("app.requests")


# ── Request counters ──────────────────────────────────────────────────────────
#
# How often each route is called, how often it fails, and how slow it is. Kept in
# memory and flushed on a timer: a database write per request would cost more than
# the requests being measured, and losing the last minute of counters on a restart
# costs nothing worth having.
#
# The key is the route TEMPLATE — `GET /entities/{id} 2xx <100ms`, never the path.
# A key per company id would be unbounded, and it would be a record of which
# companies were looked at, which is exactly what this design refuses to keep.
_ENDPOINT_FLUSH_SECONDS = 60
_endpoint_counts: dict[str, int] = defaultdict(int)
_endpoint_lock = Lock()
#: the method is the caller's own word, like the path: any other one is counted as `OTHER`
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def _count_request(method: str, route: str, status: int, ms: float) -> None:
    key = f"{method} {route} {status // 100}xx {analytics.latency_bucket(ms)}"
    with _endpoint_lock:
        _endpoint_counts[key] += 1


def _drain_endpoint_counts() -> dict[str, int]:
    with _endpoint_lock:
        counts = dict(_endpoint_counts)
        _endpoint_counts.clear()
    return counts


async def _flush_endpoint_counts_forever() -> None:
    while True:
        await asyncio.sleep(_ENDPOINT_FLUSH_SECONDS)
        counts = _drain_endpoint_counts()
        if counts:
            # Off the event loop: it is a handful of small writes, but they are
            # blocking ones and this runs beside live requests.
            await asyncio.to_thread(analytics.flush_endpoint_stats, counts)


async def _forget_old_attempts_forever() -> None:
    """Every hour, and at each start: what was counted of a sign-in is not kept (rate_limit.py)."""
    while True:
        await asyncio.to_thread(rate_limit.forget_old)
        await asyncio.sleep(60 * 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Best-effort schema/index bootstrap (idempotent, never fatal).
    ensure_indexes()
    # Provision the env-configured admin (after the schema exists), so a fresh DB
    # has an admin without the first-registrant-becomes-admin race.
    auth_router.bootstrap_admin()
    # count the calls to each outside source and the bucket (app/source_calls.py)
    source_calls.start()
    forgetter = asyncio.create_task(_forget_old_attempts_forever())
    flusher = (asyncio.create_task(_flush_endpoint_counts_forever())
               if settings.ANALYTICS_ENABLED else None)
    yield
    forgetter.cancel()
    if flusher:
        flusher.cancel()
        # One last flush, so a graceful shutdown does not throw the window away.
        counts = _drain_endpoint_counts()
        if counts:
            analytics.flush_endpoint_stats(counts)
    if settings.SOURCE_CALLS_ENABLED:
        source_calls.flush()
    # Close pooled HTTP clients on shutdown.
    close_client()
    close_geocode_client()
    close_sec_client()


app = FastAPI(
    title=settings.APP_NAME,
    description="A platform for mapping corporate ownership hierarchies worldwide.",
    version=APP_VERSION,
    debug=settings.DEBUG,
    lifespan=lifespan,
)

# first: the middleware added last is the outermost, and this one must be the innermost
app.add_middleware(BodyLimit)

# CORS – explicit allow-list via CORS_ORIGINS env var (comma-separated).
# allow_origins=["*"] with allow_credentials=True is rejected by browsers anyway,
# so an explicit list is required for authenticated cross-origin requests to work.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Response headers are invisible to browser JS unless named here. The graph
    # endpoints report truncation this way (see routers/relationships.py) rather
    # than in the body, which would break already-released clients.
    # …and the export names its file in Content-Disposition.
    expose_headers=["X-Result-Truncated", "X-Total-Count", "Content-Disposition"],
)


@app.middleware("http")
async def _measure_request(request: Request, call_next):
    """Write the request's line in the log and count it, once it is known which
    ROUTE served it.

    The route template is only in the scope after the app has routed, which is
    why this reads it afterwards rather than parsing the path itself. Anything
    unrouted (a 404, a probe) is counted as `unrouted` — one key, not one per
    URL somebody tried. The line says the same: which route, how it went and how
    long it took — not who asked, and not for whom or what.
    """
    started = time.perf_counter()
    status = 500                              # what a request is answered with when the app raises
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        try:
            _note_request(request, status, (time.perf_counter() - started) * 1000)
        except Exception:  # noqa: BLE001 - measuring must never affect the response
            logging.getLogger(__name__).debug("request measurement failed", exc_info=True)


def _note_request(request: Request, status: int, ms: float) -> None:
    method = request.method if request.method in _METHODS else "OTHER"
    template = getattr(request.scope.get("route"), "path", None) or "unrouted"
    _request_log.info("%s %s %d %.0f ms", method, template, status, ms)
    if settings.ANALYTICS_ENABLED:
        _count_request(method, template, status, ms)

# ── API versioning ────────────────────────────────────────────────────────────
#
# Every router is mounted under /v1, and only there. Until 2026-12 each was also
# served at its original unversioned path, for clients that might have pinned
# one; there were none — no app had shipped, federation is on hold and the
# frontend and the ops scripts call /v1 — so the second mount only doubled the
# surface. A future /v2 is a second prefix here, not a return of the bare paths.
#
# One route keeps a bare path on purpose: /app-version (see below), because the
# apps that most need telling to upgrade are the ones built for a retired prefix.
#
# Health endpoints are deliberately NOT versioned — uptime monitoring and
# Render's health check target a stable URL that must never move.
API_V1_PREFIX = "/v1"

_ROUTERS = [
    entities.router,
    persons.router,
    relationships.router,
    search.router,
    stats.router,
    sources.router,
    federation.router,
    flags.router,
    analytics_router.router,
    scraper_router.router,
    sources_router.router,
    auth_router.router,
    app_version.router,
    media.router,
    export.router,
]

# Federation is on hold (see routers/federation.py). Leaving it unmounted rather
# than merely disabled means the routes 404 and never appear in the OpenAPI
# schema, so nothing advertises a capability that is switched off — and no
# environment variable can bring it back on its own.
if federation.FEDERATION_ON_HOLD:
    _ROUTERS = [r for r in _ROUTERS if r is not federation.router]

for _router in _ROUTERS:
    app.include_router(_router, prefix=API_V1_PREFIX)

# The version check answers on a path no version bump can move.
app.include_router(app_version.router, include_in_schema=False)


@app.get("/", tags=["Health"])
def root():
    return {
        "message": "Owlgraph Ownership Platform API",
        "status": "running",
        "version": APP_VERSION,
        "docs": "/docs",
        "licence": {
            "code": "MIT",
            "data": "ODbL v1.0",
            "data_url": "https://opendatacommons.org/licenses/odbl/1-0/",
            "attribution": "Data from Owlgraph, available under ODbL"
        }
    }


#: seconds the health probe waits for the database — an uptime checker
#: times out at ~10 s, and a hung database must read as down, not as slow
HEALTH_DB_TIMEOUT = 4.0


@app.get("/health", tags=["Health"])
def health_check(response: Response):
    """Can the API serve? One cheap query against the database decides.

    A process that is up but cannot reach ArcadeDB used to answer 200 here,
    so Render's check, the compose healthcheck and an outside uptime check all
    said "fine" while every real request failed. Now: 200 with the version
    when the database answers, 503 with `database: unreachable` when it does
    not — and the probe is bounded, so a hung database makes this slow-then-
    503, never a hang. Unversioned on purpose (see `/app-version`): the URL a
    load balancer or uptime check points at must never move.
    """
    from app.db.arcadedb import run_sql
    try:
        run_sql("SELECT count(*) AS n FROM schema:types", timeout=HEALTH_DB_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - any failure is the answer, not an error
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "degraded", "version": APP_VERSION,
                "database": "unreachable", "detail": type(exc).__name__}
    return {"status": "ok", "version": APP_VERSION, "database": "ok"}
