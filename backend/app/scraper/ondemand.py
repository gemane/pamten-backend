"""
On-demand ("instant"-source) scraping — enrich a company from the instant sources
(Wikidata, SEC EDGAR, OpenCorporates) when a user asks for it, but only when the data is
actually missing or stale, so a normal view never triggers redundant work.

Two pieces:
  * `decide_scrape` — a PURE freshness decision (absent / never-on-demand / stale / deepen
    / force / fresh). No DB, fully unit-testable.
  * `ensure_scrape` — the orchestrator: resolve the query to a DB entity (same ranking as
    /search), decide, and if needed run the enabled **instant** sources (never bulk/GLEIF)
    when it is its `_turn`, then return the reloaded profile.
"""
import logging
import threading
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.callers import MemoryLimit
from app.config import settings
from app.scraper.graph_writer import _with_autodedup, join_written_persons, mark_source_lost
from app.scraper.mapper import normalize_entity_name

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScrapeDecision:
    should_scrape: bool
    reason: str          # forced | absent | never_on_demand | incomplete | stale | deepen | fresh | cooldown
    need_depth: int


def _parse_dt(value) -> datetime | None:
    """Parse an ISO timestamp (with a trailing Z or an offset) to an aware datetime."""
    if not value:
        return None
    try:
        s = value.replace("Z", "+00:00") if isinstance(value, str) else value
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def decide_scrape(entity: dict | None, *, requested_depth: int, force: bool,
                  now: datetime, ttl_days: int | None = None,
                  cooldown_hours: int | None = None) -> ScrapeDecision:
    """Should we scrape, and to what depth? Pure — `entity` is the resolved DB row (or
    None). Branch order: cooldown (force only) → force → absent → never-on-demand →
    incomplete → stale → deepen → fresh."""
    ttl = settings.SCRAPER_ONDEMAND_TTL_DAYS if ttl_days is None else ttl_days
    cooldown = settings.SCRAPER_ONDEMAND_COOLDOWN_HOURS if cooldown_hours is None else cooldown_hours
    depth = int(requested_depth)
    last = _parse_dt(entity.get("last_scraped_at")) if entity else None
    within_cooldown = (last is not None and cooldown > 0
                       and (now - last) < timedelta(hours=cooldown))
    if force:
        # A forced "Refresh from sources" is still gated by the cooldown: a company scraped
        # within the last `cooldown` hours is served from the DB until the window passes, so
        # users can't hammer the external sources. (Non-force deepen isn't blocked — it never
        # reaches here — so the two-phase depth-1-then-depth-2 enrichment still completes.)
        if within_cooldown:
            return ScrapeDecision(False, "cooldown", depth)
        return ScrapeDecision(True, "forced", depth)
    if entity is None:
        return ScrapeDecision(True, "absent", depth)
    if not entity.get("on_demand_scraped"):
        return ScrapeDecision(True, "never_on_demand", depth)
    # The last scrape lost a section to the network (findings item 41): again once
    # the cooldown has passed, not after the TTL. Within it, served from the DB like
    # any fresh company, so a source that is down is not asked on every view.
    if entity.get("scrape_incomplete_at") and not within_cooldown:
        return ScrapeDecision(True, "incomplete", depth)
    if last is None or (now - last) > timedelta(days=ttl):
        return ScrapeDecision(True, "stale", depth)
    if depth > int(entity.get("scrape_depth") or 0):
        return ScrapeDecision(True, "deepen", depth)
    return ScrapeDecision(False, "fresh", depth)


# ── Fruitless searches ────────────────────────────────────────────────────────
#
# The freshness gate protects the sources by looking at the *company*: when it was
# last scraped, how deep. A search that finds nothing has no company to hang that
# on, so nothing was recorded and every repeat of a hopeless query ran every
# source again. "Alphabet" in France has no answer, and asking twice in a row does
# not make one appear.
#
# So a miss is remembered too, under the same key that makes two searches the same
# search — normalised name plus country — and honoured for the same cooldown that
# caps a forced re-scrape.


def _miss_key(query: str, country: str | None) -> str:
    """What makes two searches the same search: the normalised name and the
    country. "Alphabet" in France and "Alphabet" in Germany are different
    questions and must not share an answer."""
    name = normalize_entity_name(query) or (query or "").strip().lower()
    return f"{name}|{(country or '').strip().upper()}"


def _recent_miss(key: str, now: datetime, hours: int) -> str | None:
    """When this search last came back empty, if that was recent enough to still
    count. An expired row is deleted on the way past — the cheapest prune there
    is, and it only ever touches a key someone is asking about."""
    if hours <= 0:
        return None
    from app.db.arcadedb import run_sql

    rows = run_sql("SELECT missed_at FROM ScrapeMiss WHERE key = :k", {"k": key})
    if not rows:
        return None
    at = _parse_dt(rows[0].get("missed_at"))
    if at and (now - at) < timedelta(hours=hours):
        return at.isoformat()
    run_sql("DELETE FROM ScrapeMiss WHERE key = :k", {"k": key})
    return None


def _record_miss(key: str, now: datetime) -> None:
    from app.db.arcadedb import run_sql

    run_sql("UPDATE ScrapeMiss SET key = :k, missed_at = :now UPSERT WHERE key = :k",
            {"k": key, "now": now.isoformat()})


def _clear_miss(key: str) -> None:
    """A search that found something cancels the memory of one that didn't."""
    from app.db.arcadedb import run_sql

    run_sql("DELETE FROM ScrapeMiss WHERE key = :k", {"k": key})


# A look-up asks the sources for up to a minute, and holds one of the forty threads that
# answer everybody. So a few run at once and the rest are served from the DB. More would not
# be quicker: the SEC answers ten requests a second, which three or four look-ups use up.
AT_ONCE = 4
AT_ONCE_PER_ACCOUNT = 2
PER_ACCOUNT_AN_HOUR = 120         # the page asks twice for a company: at depth 1, then 2
_look_ups = MemoryLimit(window=60 * 60)

# What is asked right now, by `_miss_key`, and which account asked. Also keeps a double-click
# from asking for the same company twice at once.
_inflight_lock = threading.Lock()
_inflight: dict[str, str | None] = {}


@contextmanager
def _turn(key: str, account: str | None):
    """The turn of one look-up, for as long as the block runs. Yields None, or why it is not
    its turn: `in_progress` (this search is being asked already) or `busy`."""
    with _inflight_lock:
        why_not = _why_not(key, account)
        if not why_not:
            _inflight[key] = account
    try:
        yield why_not
    finally:
        if not why_not:
            with _inflight_lock:
                del _inflight[key]


def _why_not(key: str, account: str | None) -> str | None:
    if key in _inflight:
        return "in_progress"
    if account is None:                   # a command of ours, which asks one after the other
        return None
    if (len(_inflight) >= AT_ONCE or list(_inflight.values()).count(account) >= AT_ONCE_PER_ACCOUNT
            or not _look_ups.allows(account, PER_ACCOUNT_AN_HOUR)):
        return "busy"
    return None


def _sources_for(decision: ScrapeDecision) -> list:
    """The enabled **instant** sources the decision is for. On a pure `deepen` pass
    only the depth-aware ones: the others give the same answer at any depth."""
    from app.scraper.scraper_registry import registered
    return [spec for spec in registered()
            if spec.kind == "instant" and spec.enabled()
            and not (decision.reason == "deepen" and not spec.depth_aware)]


@_with_autodedup
def _run_instant_sources(query: str, decision: ScrapeDecision, country: str | None = None) -> dict:
    """Run the enabled **instant** sources for `query`; returns
    {status, names_run, target_id}. Kind-driven: iterate the registry, keep only
    `kind=="instant" and enabled()` — this structurally excludes bulk sources (GLEIF) and
    any admin-disabled instant source, and auto-includes future instant sources
    (`_sources_for`). One source failing never sinks the others.

    **Wrapped in `@_with_autodedup` so all sources share ONE dedup scope.** The person
    auto-merge only groups duplicates that were touched *together* in one scope (candidate
    expansion is exact-name only — person_dedup.py `_candidate_persons`), so running Wikidata +
    SEC under a single scope is what merges cross-source pairs like Wikidata "Larry Page"
    ↔ SEC "Page Lawrence". Separate per-source scopes miss them. Mirrors `run_scrape_all`.
    The nested runners (each `@_with_autodedup`) become no-ops for dedup/freshness and feed
    the shared collector; the combined merge + the single freshness stamp run here."""
    from app.scraper.run_log import mark_partial, record_run

    from app.scraper.runner_sec import (rerun_for_new_ids, run_sec_seat_holders, seat_rerun_target,
                                        stored_hard_ids)

    names_run: list[str] = []
    # What each source wrote, by name — the number the refresh summary reports.
    # Zero is kept: "Wikidata ran and found nothing" is an answer too.
    source_totals: dict[str, int] = {}
    target_id: str | None = None
    specs = _sources_for(decision)
    ids_before = stored_hard_ids(query, country) if any(s.reads_stored_ids for s in specs) else None

    def run_one(spec, reason: str):
        nonlocal target_id
        run_depth = decision.need_depth if spec.depth_aware else 0
        try:
            with record_run(spec.name, query, reason=reason) as run:
                res = spec.run(query, run_depth, country)
                if isinstance(res, dict):
                    run["total"] = res.get("total", 0) or 0
                    mark_partial(run, res)
                    if res.get("entity_id"):
                        target_id = res["entity_id"]
                        run["entity_id"] = target_id
            if spec.name not in names_run:
                names_run.append(spec.name)
            source_totals[spec.name] = int(run.get("total") or 0)
            return res
        except Exception as exc:  # noqa: BLE001 - one source failing mustn't sink the rest
            log.error("on-demand %s scrape failed for %r: %s", spec.name, query, exc)
            # the company is stamped incomplete and every source runs again after
            # the cooldown, not after the TTL (findings item 54)
            mark_source_lost(spec.name)
            return None

    results = {spec.name: run_one(spec, decision.reason) for spec in specs}
    # once more, by the id a later source wrote (findings item 27)
    for spec in specs:
        if rerun_for_new_ids(spec, results[spec.name], ids_before, query, country):
            run_one(spec, "new_ids")
    # and the SEC's seat-holders pass once more, for the officers a later source
    # wrote (findings item 67) — a run-log row of its own, reason `new_seats`
    sec = results.get("sec_edgar")
    if seat_rerun_target(sec):
        join_written_persons()             # an officer both sources wrote has been asked, as one of the two
    filer_id = seat_rerun_target(sec)      # the id the filer has NOW (item 67 b)
    if filer_id:
        try:
            with record_run("sec_edgar", query, reason="new_seats") as run:
                res = run_sec_seat_holders(filer_id, sec["cik"], sec.get("company") or query)
                run["total"] = res.get("total", 0) or 0
                run["entity_id"] = filer_id
            source_totals["sec_edgar"] = source_totals.get("sec_edgar", 0) + int(res.get("total") or 0)
        except Exception as exc:  # noqa: BLE001 - an extra pass; its loss is logged, not fatal
            log.error("on-demand sec_edgar seat-holders rerun failed for %r: %s", query, exc)
    return {"status": "ok", "names_run": names_run, "target_id": target_id,
            "source_totals": source_totals}


def _hidden(node_id: str | None) -> bool:
    """Did a moderator suppress this record? No look-up in the graph finds it,
    but a source still writes it, and the scrape hands its id back."""
    from app import suppressions
    from app.database import db
    if not node_id:
        return False
    with db.get_session() as session:
        return node_id in suppressions.load_suppressed_nodes(session)


def _person_result(person_id: str | None, reason: str, scraped: bool,
                   sources_run: list | None = None) -> dict:
    """An ensure result describing a PERSON rather than a company.

    Same envelope as the company one — a caller that only understands companies
    sees `entity_id: None` and a profile it can ignore — plus `kind` and
    `person_id`, so a caller that does understand people can render them.
    """
    from app.profile import of_person

    profile = None
    if person_id:
        try:
            profile = of_person(person_id)
        except Exception:  # noqa: BLE001 - 404 / suppressed → no profile
            profile = None
    return {"scraped": scraped, "reason": reason, "kind": "person",
            "entity_id": None, "person_id": person_id,
            "depth_reached": 1, "sources_run": sources_run or [], "profile": profile}


def _scrape_person(query: str, country: str | None, person: dict | None,
                   decision: "ScrapeDecision") -> dict | None:
    """Run the person scrape, or serve the person from the DB when they are fresh.

    Returns None when nothing person-shaped came of it, so the caller can fall
    back to reporting a company miss.
    """
    from app.name_search import resolve_best_person
    from app.scraper.runner import run_scrape_person

    if not decision.should_scrape:
        return _person_result(person.get("id") if person else None, decision.reason, False)
    try:
        out = run_scrape_person(query, country)
    except PermissionError as exc:
        log.info("person scrape unavailable: %s", exc)
        return None
    except Exception:  # noqa: BLE001 - one source failing mustn't sink the request
        log.exception("person scrape failed for %r", query)
        return None

    if out.get("status") != "ok":
        return None
    person_id = out.get("person_id") or ((resolve_best_person(query) or {}).get("id"))
    if _hidden(person_id):
        return None
    return _person_result(person_id, decision.reason, True, ["wikidata"])


def ensure_scrape(query: str, depth: int = 1, force: bool = False,
                  country: str | None = None, account: str | None = None) -> dict:
    """Ensure `query`'s company is present + fresh, scraping the instant sources only when
    the freshness rule says so. Returns {scraped, reason, entity_id, depth_reached,
    sources_run, profile}. Idempotent and safe to call twice (phase-1 depth 1, then
    phase-2 depth 2 → `deepen` runs only depth-aware sources; a third call → `fresh`).

    A search that finds nothing is remembered for the same cooldown, keyed by name
    and country, and repeating it returns `reason: "recently_missed"` without
    touching a source. Otherwise nothing records the attempt — there is no company
    to stamp — and every repeat of a hopeless query runs every source again.

    `country` is the ISO-2 chosen in the search box, and narrows the whole operation:
    the DB lookup that decides freshness resolves within that country, the sources are
    told to reject a match found elsewhere, and the re-resolve afterwards is scoped the
    same way. Without it the German query "Alphabet" would be answered — from the DB or
    from Wikidata — with the company in Mountain View.

    `account` is the id of the user who asks. Each has a share of the look-ups that run at
    once and in an hour (`_turn`); beyond it the answer comes from the DB, with the reason
    `busy`."""
    from app.name_search import resolve_best_entity
    from app.profile import of_company

    depth = max(0, min(int(depth), 3))
    country = (country or "").strip().upper() or None
    entity = resolve_best_entity(query, country)

    # A name the graph already knows as a person is a person question, and asking
    # the company sources about it produces either nothing or something wrong —
    # the top Wikidata hit for "Larry Page" is the man.
    if entity is None:
        from app.name_search import resolve_best_person

        person = resolve_best_person(query)
        if person:
            person_decision = decide_scrape(person, requested_depth=1, force=force,
                                            now=datetime.now(timezone.utc))
            if not settings.SCRAPER_ENABLED and person_decision.should_scrape:
                return _person_result(person.get("id"), "disabled", False)
            asks = person_decision.should_scrape
            with _turn(_miss_key(query, country), account) if asks else nullcontext() as why_not:
                if why_not:
                    return _person_result(person.get("id"), why_not, False)
                result = _scrape_person(query, country, person, person_decision)
            if result:
                return result
    decision = decide_scrape(entity, requested_depth=depth, force=force,
                             now=datetime.now(timezone.utc))

    def _profile(eid: str | None) -> dict | None:
        if not eid:
            return None
        try:
            return of_company(eid)
        except Exception:  # noqa: BLE001 - 404 / suppressed → no profile
            return None

    def _served_from_db(reason: str) -> dict:
        eid = entity.get("id") if entity else None
        return {"scraped": False, "reason": reason, "kind": "entity", "entity_id": eid,
                "person_id": None,
                "depth_reached": int((entity or {}).get("scrape_depth") or 0),
                "sources_run": [], "profile": _profile(eid)}

    if not decision.should_scrape:
        return _served_from_db(decision.reason)      # fresh — serve from DB
    if not settings.SCRAPER_ENABLED:
        return _served_from_db("disabled")           # master switch off — graceful
    if not _sources_for(decision):
        # Nobody to ask is no scrape. With Wikidata off, the one source that goes deeper,
        # every opening was answered "scraped: deepen" with no source run, took one of the
        # visitor's look-ups and loaded the panel twice (findings item 455).
        return _served_from_db("fresh" if decision.reason == "deepen" else "disabled")

    now = datetime.now(timezone.utc)
    miss_key = _miss_key(query, country)
    missed_at = _recent_miss(miss_key, now, settings.SCRAPER_ONDEMAND_COOLDOWN_HOURS)
    if missed_at:
        # Asked and answered. Running every source again for a query that just came
        # back empty is exactly the hammering the cooldown exists to prevent — and
        # it is the same answer.
        out = _served_from_db("recently_missed")
        out["missed_at"] = missed_at
        return out

    # Same key as the miss memory: two searches are the same search when the name
    # and the country match. Two countries are two scrapes and must not block
    # each other.
    with _turn(miss_key, account) as why_not:
        if why_not:
            return _served_from_db(why_not)
        ran = _run_instant_sources(query, decision, country)
        names_run, target_id = ran["names_run"], ran["target_id"]
        source_totals = ran.get("source_totals", {})
        if _hidden(target_id):                       # shown to nobody: answered, and remembered, as a miss
            target_id, source_totals = None, {}

        if not target_id:                            # re-resolve (node may be new/merged)
            again = resolve_best_entity(query, country)
            target_id = again.get("id") if again else None

        if not target_id:
            # No company by that name anywhere. Before recording a miss, ask whether
            # the name is a person: `_scrape_node` refuses humans, so a search for
            # somebody's name reaches here having written nothing.
            person_result = _scrape_person(query, country, None, decision)
            if person_result:
                _clear_miss(miss_key)
                return person_result
    if target_id:
        _clear_miss(miss_key)
    else:
        _record_miss(miss_key, now)

    profile = _profile(target_id)
    depth_reached = decision.need_depth
    if profile and profile.get("entity"):
        depth_reached = int(profile["entity"].get("scrape_depth") or decision.need_depth)
    return {"scraped": True, "reason": decision.reason, "kind": "entity",
            "entity_id": target_id, "person_id": None,
            "depth_reached": depth_reached, "sources_run": names_run,
            "source_totals": source_totals, "profile": profile}
