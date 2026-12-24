"""
Shared graph-write instrumentation for scrapers — the first slice of the scraper
write layer (Phase 1 of the multi-scraper refactor).

It holds the **touched-node collectors + the post-scrape auto-dedup framework**
every scraper reuses — a scrape entry point wrapped in `@with_autodedup` collects
the persons/entities it creates or updates and, on completion, runs the scoped
high-confidence auto-merge over just those, never a full-DB scan — and, since the
module split, the **shared write layer itself**: `_ensure_source` and the
entity/person/owns/role/succession upserts every source calls. SEC-form-specific
writers live in `sec_writer.py`; orchestration stays in `runner.py`. A caller
imports a name from the module that defines it; a test patches it there.
"""
import contextvars
import functools
from datetime import datetime, timezone

from app import former_names as former
from app.claims import KIND_OWNS, KIND_ROLE, KIND_SUCCESSION, record_claim
from app.roles import canonical_role, combined_start, end_seats_at_death, periods_overlap
from app.database import db
from app.entity_resolution import resolve_entity_id
from app.scraper.owns_merge import SINCE_FIELDS, combine_since
from app.scraper.edge_schema import OWNS_PROPS, edge_create_clause, owns_props
from app.node_ids import key_on_learning, mint_node_id
from app import addresses, same_person
from app.searchable import asked_for, searchable
from app.scraper.mapper import (NAME_FORMS, is_estate_name, is_nominee_name, name_key, normalize_cik, normalize_entity_name,
                                parse_full_name)
import logging
import re

from app.config import settings

log = logging.getLogger(__name__)


# During a scrape, collect the ids of the persons/entities it created or updated, so
# the post-scrape auto-dedup can be scoped to just them — a full-DB scan per company
# is O(all nodes) and crawls once the DB grows to millions of rows.
_touched_persons: contextvars.ContextVar = contextvars.ContextVar("touched_persons", default=None)
_touched_entities: contextvars.ContextVar = contextvars.ContextVar("touched_entities", default=None)
# The companies an edge was written onto — for the dissolution rule only, not
# the dedup: a runner that RESOLVES its company (Exhibit 21, 13F, Form D,
# acquisitions) never upserts it, so it is never in `_touched_entities`
_edge_entities: contextvars.ContextVar = contextvars.ContextVar("edge_entities", default=None)

# The TARGET entity of the scrape (the searched company), so the outermost scope can
# stamp its on-demand freshness — distinct from the touched-sets (which hold every node
# the scrape brushed). Holds {"id", "depth"} or None.
_scrape_target: contextvars.ContextVar = contextvars.ContextVar("scrape_target", default=None)
# Persons joined before the scope ended (`join_written_persons`), for its summary
_joined_early: contextvars.ContextVar = contextvars.ContextVar("joined_early", default=0)
# The sources that RAISED inside the scope and so wrote nothing — a knowledge base
# whose label search timed out, a register whose API was down. Holds a set while a
# scope is open, None outside one. Any entry makes the stamped scrape incomplete,
# whatever node ends up the target (findings item 54).
_lost_sources: contextvars.ContextVar = contextvars.ContextVar("lost_sources", default=None)


def set_scrape_target(entity_id: str, depth: int = 0) -> None:
    """Record the scrape's target entity + the depth reached, so the outermost
    `_with_autodedup` scope stamps its freshness. No-op if id is falsy. Called by the
    source runners once they've resolved/created the searched company's node. When several
    sources run in ONE scope (Wikidata + SEC under an on-demand ensure), keep the DEEPEST
    depth for the same target — so a depth-blind source (SEC → 0) can't lower Wikidata's."""
    if not entity_id:
        return
    depth = int(depth)
    cur = _scrape_target.get()
    incomplete = False
    if cur and cur.get("id") == entity_id:
        depth = max(depth, int(cur.get("depth", 0)))
        incomplete = bool(cur.get("incomplete"))
    _scrape_target.set({"id": entity_id, "depth": depth, "incomplete": incomplete})


def mark_scrape_incomplete(entity_id: str, depth: int = 0) -> None:
    """`set_scrape_target`, for a scrape that lost a section to the network.

    The stamp still lands, so the cooldown holds and a source that is down is
    not asked again on every view, but it also sets `scrape_incomplete_at`,
    and `ondemand.decide_scrape` scrapes again once the cooldown has passed
    instead of after the 30-day TTL (findings item 41). Another source in
    the same scope cannot clear it: only a complete scrape does."""
    if not entity_id:
        return
    set_scrape_target(entity_id, depth)
    _scrape_target.set({**_scrape_target.get(), "incomplete": True})


def mark_source_lost(source: str) -> None:
    """Note a source that RAISED in the active scrape scope, so the freshness
    stamp says incomplete whatever node the other sources make the target.

    The sibling of `mark_scrape_incomplete` (a section lost inside a source,
    item 41) for a whole source lost: nothing of it was written, and the
    other sources ran without what it would have written. Wikidata's label
    search for "T. Rowe Price Associates, Inc." timed out in the 2026-11-04
    rebuild; the SEC part, which reads the item's CIK pointer from the node
    Wikidata writes, resolved the name on its own to another legal entity
    (the adviser, CIK 80255, instead of the Group's 1113169), and the company
    was stamped fresh for 30 days with that entity's data (findings item 54).
    Marked incomplete, `ondemand.decide_scrape` runs every source again once
    the cooldown has passed. A source that found nothing is NOT lost:
    "no_results" is an answer. Outside a scope nothing is recorded."""
    bucket = _lost_sources.get()
    if bucket is not None and source:
        bucket.add(source)


def _stamp_scrape_freshness(target: dict) -> None:
    """Stamp on-demand freshness on the target entity: `last_scraped_at` (now),
    `on_demand_scraped=true`, and `scrape_depth` bumped to the deepest pass so far
    (max — so a shallow SEC pass never lowers a deeper Wikidata one). Best-effort."""
    from app.db.arcadedb import run_command   # local import avoids an import cycle
    now = datetime.now(timezone.utc).isoformat()
    try:
        run_command(
            "MATCH (e:Entity {id: $id}) "
            "SET e.last_scraped_at = $now, e.on_demand_scraped = true, "
            "e.scrape_depth = CASE WHEN $d > coalesce(e.scrape_depth, -1) "
            "THEN $d ELSE e.scrape_depth END, "
            # set by a scrape that lost a section, cleared by a complete one (item 41)
            "e.scrape_incomplete_at = $inc",
            {"id": target["id"], "now": now, "d": int(target.get("depth", 0)),
             "inc": now if target.get("incomplete") else None})
    except Exception as exc:  # noqa: BLE001 - never fail a scrape on the freshness stamp
        log.error("Freshness stamp failed for %s: %s", target.get("id"), exc)


def _record_touched(person_id: str) -> str:
    """Note a person id in the active scrape's touched-set (if one is active), and
    return it — so callers can `return _record_touched(pid)`."""
    bucket = _touched_persons.get()
    if bucket is not None and person_id:
        bucket.add(person_id)
    return person_id


def _record_touched_entity(entity_id: str) -> str:
    bucket = _touched_entities.get()
    if bucket is not None and entity_id:
        bucket.add(entity_id)
    return entity_id


def _record_edge_parties(*ids: str | None) -> None:
    """Note the parties of an OWNS / HAS_ROLE edge a writer is about to write in
    the active scrape's edge set (if one is active). Every edge writer calls it
    first: the scope then applies the dissolution rule to each company an edge
    landed on, found or created. Until 2026-10-29 the rule saw only the
    upserted companies, and the rebuild of 2026-10-28 left Altaba's 78
    Exhibit 21 holdings open — the runner looks its parent up, never upserts
    it. A person id is harmless: the rule reads only Entity rows."""
    bucket = _edge_entities.get()
    if bucket is not None:
        bucket.update(i for i in ids if i)


def join_written_persons() -> int:
    """The duplicate check over the persons the active scrape has written so
    far, before its last sources are through; returns how many it joined.

    Each source writes its own entry for a person, and the check joins them at
    the end of the scrape (`app.same_person`). The SEC's seat-holders pass runs
    before that end, for the officers a knowledge base added: without this,
    Elon Musk's Wikidata entry is a seat holder at Tesla nobody has asked about
    — no holding on it — and EDGAR is asked for the Form 4s it has just given
    (findings item 276). No-op outside a scrape, or with the dedup switched off."""
    bucket = _touched_persons.get()
    if not bucket or not settings.SCRAPER_AUTODEDUP_ENABLED:
        return 0
    try:
        from app.routers.persons import deduplicate_high_confidence
        done = deduplicate_high_confidence(apply=True, seed_ids=list(bucket))
    except Exception as exc:  # noqa: BLE001 - never fail a scrape on dedup; the end of it tries again
        log.error("Joining the persons written so far failed: %s", exc)
        return 0
    bucket.update(m["keep_id"] for m in done["merged"])         # the end of the scrape looks at the survivors
    _joined_early.set(_joined_early.get() + done["merged_count"])
    return done["merged_count"]


def _run_scoped_autodedup(touched_persons: list, touched_entities: list, joined_early: int = 0) -> dict:
    """Scoped, high-confidence auto-merge over the ids a scrape touched — persons
    (SEC 'Page Lawrence' ↔ Wikidata 'Larry Page') and entities (the same company
    under different ids/sources, e.g. two GLEIF LEIs at one registered address).
    Only high-confidence merges apply; the rest stay for review. Best-effort — a
    dedup failure never fails the scrape. Gated by SCRAPER_AUTODEDUP_ENABLED."""
    out: dict = {}
    if not settings.SCRAPER_AUTODEDUP_ENABLED:
        return out
    try:
        from app.routers.persons import deduplicate_high_confidence
        dd = deduplicate_high_confidence(apply=True, seed_ids=touched_persons)
        out["deduplication"] = {"merged_count": dd["merged_count"] + joined_early, "review_count": dd["review_count"]}
    except Exception as exc:  # noqa: BLE001 - never fail a scrape on dedup
        log.error("Auto-dedup (persons) after scrape failed: %s", exc)
        out["deduplication"] = {"status": "error", "detail": str(exc)}
    try:
        from app.scraper.maintenance import deduplicate_entities_for
        ed = deduplicate_entities_for(touched_entities, apply=True)
        out["entity_deduplication"] = {"merged_count": ed["entities_merged"], "review_count": ed["needs_review"],
                                       "lei_bridged": len(ed.get("lei_bridged") or [])}
    except Exception as exc:  # noqa: BLE001 - never fail a scrape on dedup
        log.error("Auto-dedup (entities) after scrape failed: %s", exc)
        out["entity_deduplication"] = {"status": "error", "detail": str(exc)}
    return out


def _end_dissolved_after_scrape(touched_entities: list) -> dict:
    """Nothing of a dissolved company stays open — after the scrape, too.

    `end_at_dissolution` runs where a writer STORES `dissolved_on` (the Wikidata
    entity writer) and the bulk chains run the heal; but an edge written later
    onto a company already known to be dissolved stayed open. The rebuild of
    2026-10-27 replayed the SEC scrapes after the chain's dissolution step and
    left Altaba (dissolved 2019-10-04) with 105 open holdings and seats: its
    Exhibit 21, the 13D/G and Form 4 filings about it, its officers. So the
    outermost scope applies the rule to every touched company that has an end
    — upserted, or a party of an edge the scrape wrote (`_record_edge_parties`).
    After the dedup, which can fold a dissolution date onto a survivor.
    Best-effort, like the dedup beside it."""
    ids = [i for i in dict.fromkeys(touched_entities or []) if i]
    if not ids:
        return {}
    closed = 0
    try:
        from app.db.arcadedb import run_sql
        from app.dissolution import end_at_dissolution
        for i in range(0, len(ids), 500):
            for row in run_sql("SELECT id FROM Entity WHERE id IN :ids AND dissolved_on IS NOT NULL",
                               {"ids": ids[i:i + 500]}) or []:
                closed += end_at_dissolution(row["id"])["closed"]
    except Exception as exc:  # noqa: BLE001 - never fail a scrape on the dissolution rule
        log.error("Dissolution rule after scrape failed: %s", exc)
        return {"dissolution": {"status": "error", "detail": str(exc)}}
    return {"dissolution": {"closed": closed}} if closed else {}


def _scrape_target_after(target: dict | None) -> dict | None:
    """The target's id after the scoped dedup, which may have merged it away.

    MergedId keeps a forwarding address for exactly this; following it means the
    coordinates land on the surviving company rather than on a node the graph no
    longer serves.
    """
    if not target or not target.get("id"):
        return target
    try:
        from app.database import db
        from app.merged_ids import resolve_current_id
        with db.get_session() as session:
            survivor = resolve_current_id(session, target["id"])
        return {**target, "id": survivor} if survivor else target
    except Exception:  # noqa: BLE001 - a lookup failure just means "unchanged"
        return target


def _geocode_after_scrape(target: dict | None) -> dict:
    """Place the company the user just scraped, so its pin exists when they look.

    **The target only, not everything the scrape touched.** A depth-2 scrape can
    touch hundreds of entities, and Nominatim allows one request a second — the
    user would be waiting minutes. The target costs at most two requests (its
    headquarters and its registered office), usually fewer once the shared
    address cache has seen the address before.

    Everything else is left to the batch pass, which is not on a user's clock.

    Best-effort, like the dedup beside it: a company without a pin is a smaller
    problem than a scrape that failed.
    """
    if not (settings.SCRAPER_GEOCODE_ENABLED and settings.GEOCODING_ENABLED):
        return {}
    if not target or not target.get("id"):
        return {}
    try:
        from app.scraper.geocode_backfill import geocode_entities
        res = geocode_entities([target["id"]])
        return {"geocoding": {"geocoded": res["geocoded"]}}
    except Exception as exc:  # noqa: BLE001 - never fail a scrape on geocoding
        log.error("Geocoding after scrape failed for %s: %s", target.get("id"), exc)
        return {"geocoding": {"status": "error", "detail": str(exc)}}


def _with_autodedup(fn):
    """Wrap a scrape entry point so it collects the persons/entities it touches and,
    when it finishes, runs the scoped auto-dedup and stitches the summary into the
    returned dict. Re-entrant: a scrape nested inside another (run_scrape_all calls
    the single-source runners) shares the outer collector and skips its own dedup,
    so the merge runs exactly once — at the outermost scrape."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if _touched_persons.get() is not None:      # nested — outer scope owns dedup
            return fn(*args, **kwargs)
        ptoken = _touched_persons.set(set())
        etoken = _touched_entities.set(set())
        edtoken = _edge_entities.set(set())
        ttoken = _scrape_target.set(None)
        ltoken = _lost_sources.set(set())
        jtoken = _joined_early.set(0)
        target = None
        try:
            result = fn(*args, **kwargs)
            touched_p = list(_touched_persons.get() or [])
            touched_e = list(_touched_entities.get() or [])
            edge_e = list(_edge_entities.get() or [])
            target = _scrape_target.get()
            lost = sorted(_lost_sources.get() or ())
            joined = _joined_early.get()
        finally:
            _touched_persons.reset(ptoken)
            _touched_entities.reset(etoken)
            _edge_entities.reset(edtoken)
            _scrape_target.reset(ttoken)
            _lost_sources.reset(ltoken)
            _joined_early.reset(jtoken)
        if target:
            # a source that raised wrote nothing: the scrape is incomplete however
            # complete the others were (findings item 54, `mark_source_lost`)
            if lost:
                target = {**target, "incomplete": True}
            _stamp_scrape_freshness(target)
        if isinstance(result, dict):
            if lost:
                result["lost_sources"] = lost
            result.update(_run_scoped_autodedup(touched_p, touched_e, joined))
            result.update(_end_dissolved_after_scrape(touched_e + edge_e))
            # After the dedup, not before: a merge can fold the target into a
            # survivor, and geocoding the id that no longer exists would write
            # coordinates nobody reads.
            result.update(_geocode_after_scrape(_scrape_target_after(target)))
        return result
    return wrapper


# ── The shared write layer ────────────────────────────────────────────────────
# Moved here from runner.py as this module's own docstring promised since
# Phase 1: the entity/person/owns/role upserts every scraper shares. A caller
# reaches them as `graph_writer.<name>`, and a test patches them here.

def _now_iso() -> str:
    """UTC timestamp for last_scraped_at provenance."""
    return datetime.now(timezone.utc).isoformat()


# ── Database helpers ──────────────────────────────────────────────────────────

def _ensure_source(name: str, url: str, credibility: int, type_: str = "register") -> str:
    """The id of the Source node for `name`, creating the node when it is new.

    One helper for every source (Wikidata / SEC / OpenCorporates / GLEIF /
    UK PSC) — pass its constants. The id is STABLE (`sources.source_id_for`:
    the catalogue's id for a catalogue label, a slug of the name otherwise),
    the same on every instance; a node keyed the old way — a random uuid,
    before 2026-10-24 — is found by its name and keeps its id, so nothing is
    ever created twice."""
    from app.scraper.sources import KNOWN_SOURCES, source_id_for, source_key_for
    key = source_key_for(name)
    meta = KNOWN_SOURCES.get(key) if key else None
    source_id = source_id_for(name, type_)
    with db.get_session() as session:
        rec = session.run("MATCH (s:Source {id: $id}) RETURN s.id AS id", id=source_id).single()
        if rec:
            return rec["id"]
        rec = session.run("MATCH (s:Source {name: $name}) RETURN s.id AS id", name=name).single()
        if rec:
            return rec["id"]
        session.run(
            """
            CREATE (s:Source {
                id: $id, name: $name, url: $url,
                credibility_score: $score, type: $type, registry_key: $key
            })
            """,
            id=source_id, name=name, url=url, score=credibility,
            type=(meta or {}).get("type", type_), key=key,
        )
        return source_id


def _person_search_text(full_name: str, aliases: list[str] | None) -> str:
    """What `/search` matches a person on.

    Persons are found through a FULL_TEXT index on `search_text`, exactly as
    entities are — and unlike entities, nothing was writing it. Every person a
    scraper created was therefore invisible to search: 174 of 177 on the dev
    graph, including Larry Page, who is in the graph as Google's founder and
    could not be found by name.

    Same recipe as `manage.py backfill-search` uses, so a fresh write and a
    backfilled row are identical.
    """
    return searchable(full_name, *(aliases or []))


def _upsert_owns(owner_id: str, owned_id: str, source_id: str,
                 source_url: str | None = None, source_date: str | None = None,
                 owner_label: str = "Entity", credibility_score: int = 80,
                 since: str | None = None, until: str | None = None,
                 read_from: str | None = None):
    """Create an active OWNS edge if one doesn't already exist, and record this
    source's claim behind it.

    ``read_from``: how reliably the source's values were read
    (`edge_schema.READ_GRADES`) — "field" for the JSON this writer's callers
    bring (Wikidata's SPARQL rows). Stamped on the claim and on an edge this
    write creates; an existing edge keeps its own holder's grade.

    Stamps per-entry provenance (source_url/source_date/last_scraped_at). On a
    re-scrape of an existing edge, refresh last_scraped_at so the UI shows when
    the fact was last confirmed against the source.

    The edge holds one answer; the claim holds *this* source's answer. That
    matters on the existing-edge path below, which is reached whenever a second
    source confirms a relationship a first source already recorded.

    That path leaves source_id alone — the edge stays attributed to whoever
    created it — and therefore must leave source_url alone too. It used to
    overwrite the URL while keeping the id, so the edge cited one source with
    another's link: Sergey Brin's holding in Alphabet was attributed to SEC EDGAR
    and linked to wikidata.org. Invisible until the row menu started naming the
    source above the link, and then obvious.

    So the URL and date are **backfilled, never replaced** — `COALESCE(existing,
    new)`, the convention `_upsert_entity` states — and the id, url and date on an
    edge always describe one source. The second source's assertion is not lost:
    it is recorded as its own claim, which is what claims are for.
    `last_scraped_at` still moves, because "confirmed again just now" is true
    whoever confirmed it.

    Both endpoints are labelled (owner is Entity or Person, owned is always
    Entity) so the id lookups use the per-type index — a label-less
    `MATCH (a {id}), (b {id})` full-scans every node (~14s on 3M) per edge.
    """
    _record_edge_parties(owner_id, owned_id)
    if owner_id == owned_id:
        log.warning("refusing a self-owning edge on %s", owner_id)
        return
    owner_label = owner_label if owner_label in ("Entity", "Person") else "Entity"
    now = _now_iso()
    # The statement's own period (Wikidata P580/P582), and the day the source
    # says so — its evidence date when it gives no start.
    source_date = source_date or now[:10]
    create_clause = edge_create_clause(OWNS_PROPS)
    record_claim(
        kind=KIND_OWNS, from_id=owner_id, to_id=owned_id, source_id=source_id,
        since=since, until=until, source_url=source_url, source_date=source_date,
        credibility_score=credibility_score, read_from=read_from,
    )
    # A claims-only source may assert (the claim above) but not draw —
    # see sources.edge_writes_suppressed. RELATED_TO/DUAL_LISTED writers are
    # deliberately ungated: SEC-only paths, gated when a need appears.
    from app.scraper.sources import edge_writes_suppressed
    if edge_writes_suppressed(source_id):
        return None
    with db.get_session() as session:
        if until:
            # An ENDED holding is history: its own closed edge (once), never a
            # change to the pair's current one.
            same = session.run(
                f"""
                MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                WHERE r.until = $until AND ((r.since IS NULL AND $since IS NULL) OR r.since = $since)
                RETURN r LIMIT 1
                """, oid=owner_id, nid=owned_id, until=until, since=since).single()
            if not same:
                session.run(
                    f"""
                    MATCH (a:{owner_label} {{id: $oid}}), (b:Entity {{id: $nid}})
                    CREATE (a)-[:OWNS {{{create_clause}}}]->(b)
                    """,
                    oid=owner_id, nid=owned_id,
                    **owns_props(ownership_type="unknown", source_id=source_id,
                                 credibility_score=credibility_score, since=since, until=until,
                                 source_url=source_url, source_date=source_date,
                                 last_scraped_at=now, stale=False, read_from=read_from))
            return
        exists = session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
            WHERE r.until IS NULL RETURN r LIMIT 1
            """,
            oid=owner_id,
            nid=owned_id,
        ).single()
        if exists:
            # A source may refresh the freshness of an edge at or below its own
            # credibility, and no higher. `last_scraped_at` is what the UI shows
            # as "last confirmed against the source", and what the staleness pass
            # reads — a Wikidata visit re-confirming an SEC edge would otherwise
            # launder a register fact's freshness through a community source. The
            # claim above is recorded either way: corroboration is exactly what a
            # lower-tier source confirming a register edge is worth.
            #
            # The refresh also clears `stale` — the mark the maintenance pass puts
            # on community edges nothing has confirmed for months — because a
            # legitimate re-confirmation is precisely what staleness is not.
            session.run(
                f"""
                MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                WHERE r.until IS NULL
                SET r.last_scraped_at = CASE WHEN COALESCE(r.credibility_score, 0) <= $cred
                                             THEN $now ELSE r.last_scraped_at END,
                    r.stale           = CASE WHEN COALESCE(r.credibility_score, 0) <= $cred
                                             THEN false ELSE r.stale END,
                    r.source_url  = COALESCE(r.source_url,  $surl),
                    r.source_date = COALESCE(r.source_date, $sdate)
                """,
                oid=owner_id, nid=owned_id, now=now, cred=credibility_score,
                surl=source_url, sdate=source_date,
            )
            # The start, combined like every writer's: the earliest wins, a
            # stated one over a lower bound on the same day.
            held = exists["r"]
            started = combine_since({f: held.get(f) for f in SINCE_FIELDS}, {"since": since})
            if started["since"] != held.get("since") or started["since_basis"] != held.get("since_basis"):
                session.run(
                    f"""
                    MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                    WHERE r.until IS NULL
                    SET r.since = $s, r.since_basis = $b, r.since_source_url = $u
                    """, oid=owner_id, nid=owned_id, s=started["since"],
                    b=started["since_basis"], u=started["since_source_url"])
            return
        session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}}), (b:Entity {{id: $nid}})
            CREATE (a)-[:OWNS {{{create_clause}}}]->(b)
            """,
            oid=owner_id, nid=owned_id,
            # The full schema bag — Wikidata states no stake, so almost all of
            # it is null, but the key set matches every other writer's, which
            # is the point: the same schema, however sparse the source.
            **owns_props(ownership_type="unknown", source_id=source_id,
                         credibility_score=credibility_score, since=since,
                         source_url=source_url, source_date=source_date,
                         last_scraped_at=now, stale=False, read_from=read_from),
        )


def _upsert_succession(predecessor_id: str, successor_id: str, source_id: str,
                       since: str | None = None,
                       source_url: str | None = None, source_date: str | None = None,
                       credibility_score: int = 80):
    """Create a SUCCEEDED_BY edge (predecessor → successor) if none exists.

    Models corporate succession/rename (e.g. Twitter → X Corp., from Wikidata
    P1366 'replaced by' / P1365 'replaces'). `since` is when the succession took
    effect (Wikidata P585 qualifier). Directed predecessor → successor; a
    re-scrape refreshes provenance instead of duplicating the edge. Both
    endpoints are Entity, labelled so the id lookups use the per-type index.
    """
    record_claim(kind=KIND_SUCCESSION, from_id=predecessor_id, to_id=successor_id,
                 source_id=source_id, since=since, source_url=source_url,
                 source_date=source_date, credibility_score=credibility_score)
    # A claims-only source may assert (the claim above) but not draw —
    # see sources.edge_writes_suppressed. RELATED_TO/DUAL_LISTED writers are
    # deliberately ungated: SEC-only paths, gated when a need appears.
    from app.scraper.sources import edge_writes_suppressed
    if edge_writes_suppressed(source_id):
        return None
    if predecessor_id == successor_id:
        return  # guard against a self-loop from bad data
    now = _now_iso()
    with db.get_session() as session:
        exists = session.run(
            """
            MATCH (a:Entity {id: $pid})-[r:SUCCEEDED_BY]->(b:Entity {id: $sid})
            RETURN r LIMIT 1
            """,
            pid=predecessor_id, sid=successor_id,
        ).single()
        if exists:
            session.run(
                """
                MATCH (a:Entity {id: $pid})-[r:SUCCEEDED_BY]->(b:Entity {id: $sid})
                SET r.last_scraped_at = $now,
                    r.since       = COALESCE($since, r.since),
                    r.source_url  = COALESCE($surl,  r.source_url),
                    r.source_date = COALESCE($sdate, r.source_date)
                """,
                pid=predecessor_id, sid=successor_id, now=now,
                since=since, surl=source_url, sdate=source_date,
            )
            return
        session.run(
            """
            MATCH (a:Entity {id: $pid}), (b:Entity {id: $sid})
            CREATE (a)-[:SUCCEEDED_BY {
                since: $since, source_id: $srcid, credibility_score: $score,
                source_url: $surl, source_date: $sdate, last_scraped_at: $now
            }]->(b)
            """,
            pid=predecessor_id, sid=successor_id, srcid=source_id, since=since,
            score=credibility_score, surl=source_url, sdate=source_date, now=now,
        )


def _matching_role(session, person_id: str, entity_id: str, role: str,
                   open_only: bool = True) -> list[dict]:
    """Existing HAS_ROLE edges asserting the SAME position as `role`.

    Matched on `canonical_role`, so "Director" (Form D) and "Board Member"
    (Wikidata) are one seat, not two rows. Returns the stored edges' props —
    the caller updates by the stored label, and may relabel it when the
    incoming assertion is more credible (the panel shows the best word for
    the position, and every asserter still shows via the claims table)."""
    want = canonical_role(role)
    rows = session.run(
        """
        MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
        RETURN r.role AS role, r.since AS since, r.until AS until,
               r.credibility_score AS cred
        """,
        pid=person_id, eid=entity_id)
    out = []
    for r in rows:
        if canonical_role(r.get("role") or "") != want:
            continue
        if open_only and r.get("until"):
            continue
        out.append({"role": r.get("role"), "since": r.get("since"),
                    "until": r.get("until"), "cred": r.get("cred") or 0})
    return out


def _relabel_if_more_credible(session, person_id: str, entity_id: str,
                              stored_label: str, new_label: str,
                              stored_cred: int, new_cred: int,
                              source_id: str, read_from: str | None = None) -> None:
    """A more credible source naming the same position takes over the label.

    The edge stays ONE edge; only its display word, source and credibility
    upgrade (Wikidata's "Board Member" becomes SEC's "Director"). Never
    downgrades — a later community re-assertion leaves a statutory label
    alone."""
    if new_cred <= stored_cred or new_label == stored_label:
        return
    session.run(
        """
        MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
        WHERE r.role = $old
        SET r.role = $new, r.source_id = $sid, r.credibility_score = $cred,
            r.read_from = $rfrom
        """,
        pid=person_id, eid=entity_id, old=stored_label, new=new_label,
        sid=source_id, cred=new_cred, rfrom=read_from)


def _same_seat(session, person_id: str, entity_id: str, role: str,
               since: str | None, until: str | None) -> dict | None:
    """The stored seat an assertion of `role` for `since`–`until` is about:
    the same position (`canonical_role`) over a touching period
    (`roles.periods_overlap`) — an open seat first, then the spell it
    touches. None when the assertion is a new spell (or the first). An
    assertion without a start cannot found a spell: it is about the seat
    held, and its end (if any) is the caller's to apply only to a seat that
    began by then."""
    matches = _matching_role(session, person_id, entity_id, role, open_only=False)
    matches.sort(key=lambda m: (m["until"] is not None, m["since"] or ""))
    return next((m for m in matches
                 if since is None or periods_overlap(m["since"], m["until"], since, until)), None)


def _upsert_role(person_id: str, entity_id: str, role: str, source_id: str,
                 since: str | None = None, until: str | None = None,
                 source_url: str | None = None, credibility_score: int = 80,
                 read_from: str | None = None):
    """Create a HAS_ROLE edge if one doesn't already exist.

    ``read_from``: how reliably the seat was read (`edge_schema.READ_GRADES`);
    on the claim, on a seat this write creates, and on a relabelled one.

    Matched on the position (`canonical_role`) over a touching period
    (`roles.periods_overlap`, `_same_seat`): nobody holds one post at one
    company twice at once, so an assertion dated 2022-07-14 is the seat held
    open since 2022-07-11 — Wikidata's appointment day beside the SEC's Form 3
    date used to be two "Director" rows — and the seat keeps the earlier day
    (`roles.combined_start`; one date at two precisions keeps the finer:
    Ryan Roslansky's LinkedIn CEO statement as 2020-06-01 and "June 2020").
    An undated assertion of a held role says nothing new, and a dated one
    teaches an undated seat its date. Two spells that do not touch stay two
    seats: Larry Page, CEO of Google 1998–2001 and again from 2011.
    """
    _record_edge_parties(entity_id)
    now = _now_iso()
    # The claim is dated by the day the source said it — the scrape day for
    # a knowledge base, as the owns claims are (the 290 Wikidata role claims
    # on dev had no date at all until 2026-10-25).
    record_claim(kind=KIND_ROLE, from_id=person_id, to_id=entity_id, source_id=source_id,
                 role=role, since=since, until=until, source_url=source_url,
                 source_date=now[:10],
                 credibility_score=credibility_score, read_from=read_from)
    # HAS_ROLE is deliberately NOT gated by claims-only: the mode distrusts a
    # source's OWNERSHIP structure, and people are exactly what the Wikidata
    # verdict wanted kept. Suppressing roles orphaned every Wikidata person
    # (absent from panels) and starved the person dedup of its shared-company
    # corroboration — Bill Gates and "Gates William H Iii" could never merge.
    with db.get_session() as session:
        exists = _same_seat(session, person_id, entity_id, role, since, until)
        if exists:
            # The seat this assertion is about, matched by ITS stored dates;
            # the start becomes the finer of one date at two precisions, else
            # the earliest — "June 2020" learning its day takes the day, an
            # undated seat learns its date, and the Form 3 three days after
            # Wikidata's appointment day leaves the earlier day in place.
            start = combined_start(exists["since"], since)
            session.run(
                """
                MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                WHERE r.role = $role
                  AND (($stored IS NULL AND r.since IS NULL) OR r.since = $stored)
                  AND (($stored_until IS NULL AND r.until IS NULL) OR r.until = $stored_until)
                SET r.last_scraped_at = $now,
                    r.since = $start,
                    r.source_date = CASE WHEN $stored IS NULL AND $start IS NOT NULL
                                         THEN $start ELSE r.source_date END,
                    r.source_url = COALESCE(r.source_url, $surl)
                """,
                pid=person_id, eid=entity_id, role=exists["role"],
                stored=exists["since"], stored_until=exists["until"],
                start=start, now=now, surl=source_url,
            )
            if until and not exists["until"]:
                # The source now states the END of a seat we hold open — a
                # Wikidata end time added later. It used to be dropped here, so
                # a CEO who left in 2015 was still CEO in 2020 and today. Only a
                # seat that began by then (an old end must not close a new one).
                session.run(
                    """
                    MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                    WHERE r.role = $role AND r.until IS NULL
                      AND (($since IS NULL AND r.since IS NULL) OR r.since = $since)
                      AND (r.since IS NULL OR r.since <= $until)
                    SET r.until = $until, r.until_source_url = $surl
                    """,
                    pid=person_id, eid=entity_id, role=exists["role"], since=start,
                    until=until, surl=source_url)
            _relabel_if_more_credible(session, person_id, entity_id,
                                      exists["role"], role, exists["cred"],
                                      credibility_score, source_id, read_from)
            return

        session.run(
            """
            MATCH (p:Person {id: $pid}), (e:Entity {id: $eid})
            CREATE (p)-[:HAS_ROLE {
                role: $role, since: $since, until: $until, until_source_url: $until_surl,
                source_id: $sid, credibility_score: $score,
                source_url: $surl, source_date: $sdate, last_scraped_at: $now,
                read_from: $rfrom
            }]->(e)
            """,
            pid=person_id,
            eid=entity_id,
            role=role,
            since=since,
            until=until,
            until_surl=source_url if until else None,
            sid=source_id,
            score=credibility_score,
            rfrom=read_from,
            # An undated seat is still dated by its evidence: the source lists
            # it TODAY. Without it the seat was dimmed in every year, the
            # present included.
            sdate=since or now[:10],
            surl=source_url, now=now,
        )
    if until is None:
        end_seats_at_death(person_id)      # a seat opened for someone since dead ends at the death


def _search_text(name: str, description: str | None, aliases: list[str] | None) -> str:
    """FULL_TEXT search field: name + description + aliases (same recipe as the
    Wikidata scraper and manage.py backfill-search)."""
    return searchable(name, description, *(aliases or []))


def _merge_aliases(existing: list[str] | None, new: list[str] | None,
                   current_name: str | None = None) -> list[str]:
    """Union of `existing` + `new` aliases, order-preserving, deduped
    case-insensitively, excluding the entity's current legal name."""
    out: list[str] = []
    seen: set[str] = set()
    skip = (current_name or "").strip().lower()
    for a in list(existing or []) + list(new or []):
        a = (a or "").strip()
        k = a.lower()
        if a and k != skip and k not in seen:
            seen.add(k)
            out.append(a)
    return out


#: what EDGAR states of a filer's business address (app.addresses)
_SEC_HQ = ("full", "city", "country", "street", "postcode")
_SEC_HQ_FILL = addresses.fill_clause("e", addresses.HEADQUARTERS, _SEC_HQ)
_SEC_HQ_CREATE = addresses.create_map(addresses.HEADQUARTERS, _SEC_HQ)


def _hq_params(headquarters: dict | None) -> dict:
    """Query parameters for a headquarters, every one present (None when not
    stated). Every write is a COALESCE, so a missing address leaves whatever
    is already there; the parts, so the geocoder never has to re-parse the
    string."""
    hq = headquarters or {}
    return addresses.parts(addresses.HEADQUARTERS, street=hq.get("street"), city=hq.get("city"),
                           postcode=hq.get("postcode"), country=hq.get("country"),
                           full=hq.get("address"), empty=_SEC_HQ)


def _resolve_by_name(session, name: str, name_norm: str, country: str | None) -> str | None:
    """The node a name alone can stand for. With a ``country``: the node of
    that name (exact, then by name key) registered THERE, else one of that
    name whose country is unknown; a namesake registered elsewhere is a
    company of its own, so None rather than it. Without a country: any node
    of that name, as `resolve_entity_id` finds it."""
    found = _candidates_by_name(session, name, name_norm, country)
    return found[0] if found else None


#: how many nodes of one name the writer weighs — Domino's Pizza, Inc. and its
#: subsidiary Domino's Pizza LLC share the key "dominos pizza" since #488
_NAME_CANDIDATES = 10


def _candidates_by_name(session, name: str, name_norm: str, country: str | None,
                        subdivision: str | None = None) -> list[str]:
    """Every node a name alone can stand for, in `_resolve_by_name`'s order
    (exact name before name key; with a ``country``, registered there before
    not known), then the nodes that bear the name otherwise (`_namesakes_by_other_name`:
    a register's other name, the own name in another word order). A write that
    carries a CIK takes the first its register does not contradict
    (`_not_this_filer`), not merely the first."""
    out: list[str] = []
    wheres = (" AND e.country = $country", " AND e.country IS NULL") if country else ("",)
    for field, value in (("name", name), ("name_normalized", name_norm)):
        if not value:
            continue
        for where in wheres:
            for rec in session.run(
                    f"MATCH (e:Entity) WHERE e.{field} = $v{where} "
                    "RETURN e.id AS id, e.name AS name, e.other_names AS other_names, e.former_names AS former_names, "
                    "e.gleif_former_names AS gleif_former_names, e.sec_cik AS sec_cik, e.lei_id AS lei_id, "
                    f"e.register_id AS register_id, e.companies_house_id AS companies_house_id LIMIT {_NAME_CANDIDATES}",
                    v=value, country=country):
                if rec["id"] in out:
                    continue
                node = {k: rec.get(k) for k in ("id", "name", "other_names", "former_names", "gleif_former_names",
                                                "sec_cik", "lei_id", "register_id", "companies_house_id")}
                if _form_disagrees(name, node):
                    log.info("%r matched %s (%r) by its stem, but states another legal form — not that node (item 87)",
                             name, rec["id"], rec.get("name"))
                    continue
                out.append(rec["id"])
    for entity_id in _namesakes_by_other_name(name, name_norm, country):
        if entity_id not in out:
            out.append(entity_id)
    return _by_subdivision(out, subdivision) if subdivision and out else out


def _by_subdivision(ids: list[str], subdivision: str) -> list[str]:
    """``ids`` with the state a row names weighed as its country is (findings
    item 112): a node registered in that state first, then one whose state is
    not known, and never one registered in another state of that country — a
    company of its own. Quaker Houghton (Pennsylvania) lists "Quaker Chemical
    Corporation" in Delaware: the name key met the filer itself first, and the
    row was dropped as the filer's own, while GLEIF's node of that name is
    registered in Delaware (US-DE). A node's code without a state ("KY", or
    another country's) says nothing about the state."""
    from app.db.arcadedb import run_sql
    codes = {r["id"]: r.get("jurisdiction_code") for r in
             run_sql("SELECT id, jurisdiction_code FROM Entity WHERE id IN :ids", {"ids": ids})}
    country = subdivision.split("-")[0]

    def state(entity_id: str) -> str | None:
        code = codes.get(entity_id) or ""
        return code if "-" in code and code.split("-")[0] == country else None
    same = [i for i in ids if state(i) == subdivision]
    unknown = [i for i in ids if state(i) is None]
    return same + unknown


def _has_legal_form(name: str) -> bool:
    """Whether a name states a legal form: its form-keeping key differs from
    its form-stripped one ("Flex Co., Ltd." does, "Apple Operations Europe"
    does not)."""
    from app.scraper.sec_ex21 import legal_name_key
    stripped = re.sub(r"[^a-z0-9]", "", normalize_entity_name(name) or "")
    return bool(name) and legal_name_key(name) != stripped


def _form_disagrees(row_name: str, node: dict) -> bool:
    """A register-identified company is not a name-only row that states
    another legal form (findings item 87). The name key the by-name match
    uses drops the legal form, so VIAVI's subsidiary "Flex Co., Ltd." (China)
    met FLEX LTD. — the Singapore electronics group, an EDGAR filer, whose
    node had no country yet and learned "China" from the row. A register id
    is the company, a name is not; and the form is part of the legal name
    (`sec_ex21.legal_name_key`, the rule of items 58 and 62): when the row
    states a form and every name the node bears states one, and none agrees,
    the row is another company — a node of its own, as a namesake registered
    abroad gets one. Rows without a form ("Apple Operations Europe") keep
    finding "APPLE OPERATIONS EUROPE LIMITED"; a node that carries no hard id
    is matched as before (two filers' spellings of one subsidiary must still
    meet on its stem). A name the node BORE counts too: Berkshire's list
    names "Nederlandse Reassurantie Groep N.V.", GLEIF's record became
    "… B.V." on 2025-12-29 — a legal-form change of one entity, kept in the
    node's former names."""
    from app.scraper.sec_ex21 import legal_name_key
    if not any(node.get(k) for k in ("sec_cik", "lei_id", "register_id", "companies_house_id")):
        return False
    if not _has_legal_form(row_name):
        return False
    names = [n for n in [node.get("name"), *(node.get("other_names") or [])] if n]
    names += [n for n, _until in map(former.parse, former.of_node(node)) if n]
    # Only the names the row's stem matched: a former name that is another
    # name altogether says nothing about this one's form. Symbotic Inc. was
    # the SPAC "SVF Investment Corp. 3", a name ending in no form, and that
    # alone kept its list's "Symbotic LLC" on the filer (findings item 83).
    stem = normalize_entity_name(row_name)
    names = [n for n in names if normalize_entity_name(n) == stem]
    if not names or not all(_has_legal_form(n) for n in names):
        return False
    key = legal_name_key(row_name)
    return all(legal_name_key(n) != key for n in names)


#: how many full-text hits `_namesakes_by_other_name` reads: the index ranks a
#: node holding every word first, and a common word ("holdings") fills the tail
_OTHER_NAME_CANDIDATES = 30
#: words of a name, its legal form aside, before it may match in another order:
#: "Research Capital" is not "Capital Research" on two words
_UNORDERED_MIN_WORDS = 3


def _namesakes_by_other_name(name: str, name_norm: str, country: str | None) -> list[str]:
    """The nodes that bear ``name`` otherwise than as their `name` (findings
    item 62): a register's other current name, legal form kept — GLEIF's
    transliteration "Tencent Holdings Limited" of 騰訊控股有限公司, "APPLE KOREA
    LIMITED" of 애플코리아 유한회사 (`sec_ex21.legal_name_key`) — and the node's
    own name with its words in another order, three or more words besides the
    legal form — EDGAR's "PRICE T ROWE ASSOCIATES INC" for "T. Rowe Price
    Associates, Inc." (`sec_ex21._unordered_key`, the rule of findings item
    58). Found through the full-text index (whole words, any order), then
    held to the key, under the country tiers of `_candidates_by_name`.

    Not a node's aliases: a knowledge base's labels and other filers'
    spellings name brands and relatives — "MESA AIRLINES INC" sits on
    Republic Airways Holdings' node and "T. Rowe Price Associates, Inc." on
    the Group's as on the adviser's. Until 2026-11-06 only `name` and
    `name_normalized` were read, and an Exhibit 21 row of a company GLEIF
    names in another script, or EDGAR surname first, minted a uuid twin
    beside the register's node (7 + 1 on dev); the GLEIF→filer direction
    (`register_pointer._join_filer`) read the other names all along."""
    from app.db.arcadedb import run_sql
    from app.scraper.sec_ex21 import _unordered_key, legal_name_key
    if not name_norm:
        return []
    key = legal_name_key(name)
    words = _unordered_key(name)
    unordered = words if len([w for w in words if w not in NAME_FORMS]) >= _UNORDERED_MIN_WORDS else None
    if not key and not unordered:
        return []
    same, unknown = [], []
    for r in run_sql("SELECT id, name, other_names, country FROM Entity WHERE search_text CONTAINSTEXT :q "
                     f"LIMIT {_OTHER_NAME_CANDIDATES}", {"q": asked_for(name_norm)}):
        bears = (key and any(legal_name_key(o) == key for o in (r.get("other_names") or []))) \
            or (unordered and r.get("name") and _unordered_key(r["name"]) == unordered)
        if not bears:
            continue
        if country and r.get("country") and r["country"] != country:
            continue                                  # a namesake registered elsewhere
        (same if country and r.get("country") == country else unknown).append(r["id"])
    return same + unknown


#: two spellings of one name agree on this key (`mapper.name_key`; it lived
#: here until the EDGAR name search needed it too, findings item 63)
_name_key = name_key


def _not_this_filer(session, entity_id: str, cik: str | None, lei: str | None,
                    edgar_name: str | None) -> str | None:
    """Why the node a NAME found is not the company the write's CIK or LEI
    belongs to, or None. Two reasons:

    - it carries another CIK or LEI — a register id is the company, a name is
      not, and the SET below would have overwritten it;
    - EDGAR's current name for the CIK is not one of the node's names. A
      filing spells the name its filer had THEN: BlackRock's pre-2024 13G
      filings say "BlackRock Inc." under CIK 0001364742, the old parent EDGAR
      now names "BlackRock Finance, Inc.", and that spelling found the GLEIF
      node of the 2024 parent "BlackRock, Inc." — the node took the old CIK and
      then EDGAR's name for it, and the new parent's own filings drew a second
      node (2026-10-29 rebuild). The prefix match below fails the same way:
      "Tencent Music Entertainment Group" starts with the word "Tencent", and
      Wikidata's node "Tencent" took Tencent Music's CIK.

    ``edgar_name`` is EDGAR's name when the caller holds it (``register_name``);
    otherwise it is fetched — once per CIK, since the next write finds the node
    by the CIK. When EDGAR cannot say, the name match stands."""
    rec = session.run("MATCH (e:Entity {id: $id}) RETURN e.name AS name, e.other_names AS other, "
                      "e.sec_cik AS cik, e.lei_id AS lei", id=entity_id).single()
    if not rec:
        return None
    if cik and rec.get("cik") and normalize_cik(rec["cik"]) != cik:
        return f"it carries CIK {rec['cik']}"
    if lei and rec.get("lei") and rec["lei"].strip().upper() != lei.strip().upper():
        return f"it carries LEI {rec['lei']}"
    if not cik:
        return None
    if rec.get("lei") and not rec.get("cik") and not lei:
        # A GLEIF record met by an EDGAR filer's name: one legal entity when
        # the filer's own filings state the record's LEI (`sec_lei`), else
        # when the registers agree (`legal_identity`) — the name key drops
        # "Inc." and "LLC", and Domino's Pizza LLC took the Inc.'s CIK. The
        # filing is asked first, as the dedup bridge and the pointer ask it
        # (`maintenance._bridge_sec_lei`, `register_pointer.attach_stated_cik`):
        # until 2026-11-06 only the registers were asked here, and Capital
        # Ventures International's 13G write met its GLEIF node by name, was
        # refused as a weak record, minted a sec: twin, and the bridge merged
        # the pair by the filer's N-PX twelve seconds later (findings item 64).
        from app.scraper.sec_lei import confirm_filer_lei
        names = [n for n in [rec.get("name"), *(rec.get("other") or [])] if n]
        if hit := confirm_filer_lei(cik, rec["lei"], names):
            _JOINED[(entity_id, cik)] = ("filing", hit.get("source_url"))
            return None
        from app.scraper.legal_identity import REFUSE, filer_facts, same_legal_entity
        facts = filer_facts(cik)
        if facts:
            from app.scraper.legal_identity import IDENTITY_FIELDS
            node = session.run(f"MATCH (e:Entity {{id: $id}}) RETURN {_identity_fields()}", id=entity_id).single()
            verdict, why = same_legal_entity({k: node.get(k) for k in IDENTITY_FIELDS}, facts)
            if verdict == REFUSE:
                return f"its GLEIF record is not filer {cik}: {why}"
            _JOINED[(entity_id, cik)] = (why, None)
            return None
    if not edgar_name:
        from app.scraper.sec_filer import fetch_filer_name
        edgar_name = fetch_filer_name(cik)
    if not edgar_name:
        return None
    names = {_name_key(n) for n in [rec.get("name"), *(rec.get("other") or [])] if n}
    if _name_key(edgar_name) in names:
        return None
    return f"EDGAR names CIK {cik} {edgar_name!r}"


#: what `legal_identity.same_legal_entity` reads of a GLEIF node
def _identity_fields() -> str:
    from app.scraper.legal_identity import IDENTITY_FIELDS
    return ", ".join(f"e.{f} AS {f}" for f in IDENTITY_FIELDS)
#: (node id, CIK) → (the evidence a GLEIF node was joined to a filer on, the
#: filing that states the LEI or None); stamped as ``lei_source`` and
#: ``lei_source_url`` when the write takes the node
_JOINED: dict[tuple[str, str], tuple[str, str | None]] = {}


def _first_filer_match(session, candidates: list[str], name: str, cik: str | None, lei: str | None,
                       edgar_name: str | None) -> tuple[str | None, bool]:
    """(the first candidate the write's CIK or LEI does not contradict, whether
    any was refused)."""
    refused = False
    for entity_id in candidates:
        why = _not_this_filer(session, entity_id, cik, lei, edgar_name) if (cik or lei) else None
        if not why:
            return entity_id, refused
        log.info("%r (CIK %s, LEI %s) matched %s by name only, and %s — not that node",
                 name, cik, lei, entity_id, why)
        refused = True
    return None, refused


def _filer_as_registered(cik: str, filed_name: str) -> tuple[str, list[str]] | None:
    """EDGAR's current name for a CIK and its former names (``app.former_names``
    entries, the day each ended) — when the current name is not the one a
    filing spelled; None when it is, or when EDGAR cannot say.

    BlackRock's pre-2024 13G filings say "BlackRock Inc." under CIK
    0001364742, which EDGAR has named "BlackRock Finance, Inc." since
    2024-09-26. Written under the filing's spelling, the old filer became a
    second "BlackRock" of higher credibility than the GLEIF node of the
    company that bears the name now, and won the lookups for it; written
    under EDGAR's name with the dated former names, the old spelling is a
    name that ended (`app.former_names.ended_keys`)."""
    from app.scraper.sec_client import _submissions
    from app.scraper.sec_filer import former_name_entries
    try:
        sub = _submissions(cik)
    except Exception as exc:  # noqa: BLE001 — EDGAR unreachable: the filing's name stands
        log.warning("EDGAR submissions for CIK %s unavailable: %s", cik, exc)
        return None
    current = ((sub or {}).get("name") or "").strip()
    if not current or _name_key(current) == _name_key(filed_name):
        return None
    return current, former_name_entries(sub)


def _own_number(session, name: str, cik: str) -> bool:
    """Whether the CIK a filing gives for an estate is the estate's — not that
    of the person who died, under which some go on filing
    (`sec_filer.person_before_estate`, findings item 341). A CIK keys one node:
    with his, the estate stood under Warren Buffett's own id, `sec:0000315090`,
    a company and a person that claims and by-id reads could not tell apart.
    EDGAR not answering counts as "not its own": an estate without its number
    learns it on the next scrape, two parties under one id stay so."""
    from app.scraper.sec_filer import person_before_estate
    if session.run("MATCH (p:Person {sec_cik: $cik}) RETURN p.id AS id LIMIT 1", cik=cik).single():
        return False
    try:
        return person_before_estate(cik, name) is None
    except Exception as exc:  # noqa: BLE001 — written by its name, without the number
        log.warning("EDGAR's record of CIK %s, which %r files under, unavailable: %s", cik, name, exc)
        return False


def _upsert_entity_by_name(name: str, entity_type: str = "company",
                            cik: str | None = None,
                            source_id: str | None = None,
                            former_names: list[str] | None = None,
                            lei: str | None = None,
                            country: str | None = None,
                            jurisdiction_code: str | None = None,
                            headquarters: dict | None = None,
                            website: str | None = None,
                            credibility_score: int = 98,
                            register_name: bool = False,
                            candidates: list[str] | None = None,
                            aliases: list[str] | None = None,
                            by_name: bool = True) -> str:
    """Find or create an Entity node matched by CIK, LEI, exact name, or normalized name.

    ``aliases``: other names the company goes by, as the source states them
    (an Exhibit 21 row's "d/b/a", findings item 80) — merged into the node's
    aliases and search text like the former names, never replacing its name.

    ``candidates`` are node ids weighed before the name's, on the same terms
    (`_not_this_filer`): the GLEIF node a Wikidata item resolved to by its LEI
    when the item states the CIK too (`register_pointer.attach_stated_cik`).
    ``by_name=False`` weighs only them: a name that is no legal name — an
    insider's "By GFI" (findings item 111) — must not land on a namesake.

    A name says which company only together with where it is registered
    (`_resolve_by_name`): a row that states a ``country`` takes the node of
    that name there, else one of that name without a country (which learns
    it), else a new node — never the namesake abroad. Lavoro's "Agrointegral
    Andina S.A.S." in Colombia and in Ecuador; and, since 2026-10-25 for
    every dated row, Chubb's "Chubb Company Services Limited" (England),
    "Chubb Services Limited" (Cayman) and "Chubb Services Corporation"
    (Illinois), one name key while "Company" inside a name was dropped too
    (until 2026-10-30), which had become one node with three parents at 100 %.

    ``source_id`` (the calling scraper's Source node — SEC EDGAR or
    OpenCorporates) is stamped so the entity's own provenance shows in the node
    panel. On an existing node it only fills a missing value, so a register or
    Wikidata source already recorded isn't overwritten.

    ``former_names`` (SEC EDGAR ``formerNames`` — prior names of the *same* CIK,
    as ``app.former_names`` entries ``"NAME|YYYY-MM-DD"``; bare names are taken
    too) are folded into the entity's ``aliases`` + ``search_text`` so the old
    name is searchable (e.g. "Facebook" → Meta Platforms), and kept with their
    dates in ``former_names`` for the timeline's "Renamed from". Merged, never
    clobbered.

    ``headquarters`` (``{address, city, country}``) is where the company is
    **run** — EDGAR's business address. Kept strictly apart from ``country``,
    which is where it is *registered*: a foreign filer's EDGAR address is often
    its US filing office, so the two answer different questions and the map draws
    one or the other. Only ever fills a blank.

    ``register_name``: ``name`` is the register's own name for this id —
    EDGAR's name for the CIK (the scraped filer, `fetch_filer_name`), not a
    name another filing spells (a 13D party, an Exhibit 21 row). It then
    replaces the node's name when ``credibility_score`` is at least the
    name's credibility, the rule the Wikidata writer already applies, so the
    name no longer depends on which source created the node: 23 SEC filers
    showed the Wikidata label after the 2026-10-27 rebuild — Molson Coors
    its pre-2020 name — and 1,043 EDGAR's. The name it replaces stays an
    alias, so search still finds it."""
    name_norm = normalize_entity_name(name)
    cik = normalize_cik(cik)                   # the 10-digit form, as every CIK is stored and looked up
    with db.get_session() as session:
        if cik and is_estate_name(name) and not _own_number(session, name, cik):
            cik = former_names = None              # both are the dead person's
        # the hard ids first, then the name: an LEI the filer states (or its
        # filings confirm, `sec_lei`) finds the GLEIF node whatever its name
        # or country says — without it the write minted a twin of that node
        entity_id = (resolve_entity_id(session, sec_cik=cik) if cik else None) \
            or (resolve_entity_id(session, lei_id=lei) if lei else None)
        edgar_name = name if register_name else None
        if not entity_id:
            entity_id, refused = _first_filer_match(
                session, list(dict.fromkeys([*(candidates or []),
                                             *(_candidates_by_name(session, name, name_norm, country,
                                                                   jurisdiction_code) if by_name else [])])),
                name, cik, lei, edgar_name)
            # The filing spelled a name EDGAR no longer gives the CIK: the
            # filer is written under the name in force, its former names
            # dated, not under the old spelling.
            if refused and not entity_id and cik and not register_name and by_name \
                    and (now := _filer_as_registered(cik, name)):
                name, former_names, register_name = now[0], former.merge(former_names, now[1]), True
                name_norm, edgar_name = normalize_entity_name(name), name
                entity_id, _ = _first_filer_match(
                    session, _candidates_by_name(session, name, name_norm, country, jurisdiction_code),
                    name, cik, lei, edgar_name)
        if not entity_id and cik and by_name:
            # The prefix must end on a WORD boundary, and the candidate must not
            # already belong to a different filer.
            #
            # Without the boundary this matched any company whose name merely
            # starts with the same letters: scraping "Alphabet" resolved onto a
            # French company called "ALPHA" ("alphabet" STARTS WITH "alpha") and
            # stamped Alphabet Inc's CIK and its 13G holders — BlackRock, Vanguard,
            # Fidelity — onto it. The CIK guard is the second line of defence: a
            # node that already carries another filer's CIK is definitively not
            # this filer.
            rec = session.run(
                """
                MATCH (e:Entity)
                WHERE e.name_normalized IS NOT NULL
                  AND size(e.name_normalized) >= 4
                  AND $name_norm STARTS WITH (e.name_normalized + ' ')
                  AND (e.sec_cik IS NULL OR e.sec_cik = $cik)
                RETURN e.id AS id LIMIT 1
                """,
                name_norm=name_norm, cik=cik,
            ).single()
            entity_id = rec["id"] if rec else None
            if entity_id and (why := _not_this_filer(session, entity_id, cik, lei, edgar_name)):
                log.info("%r (CIK %s) matched %s by a name prefix, and %s — not that node",
                         name, cik, entity_id, why)
                entity_id = None

        if entity_id:
            # Stamp the ids onto the existing entity. Its name changes only for
            # the register's own name of at least its credibility (see
            # `register_name`); any other spelling leaves it as it is.
            if register_name and name:
                _take_register_name(session, entity_id, name, credibility_score)
            if former_names or aliases:
                # Fold former names into aliases + search_text, and their dated
                # entries into former_names (unions, no clobber).
                rec = session.run(
                    "MATCH (e:Entity {id: $id}) RETURN e.name AS name, "
                    "e.aliases AS aliases, e.description AS descr, "
                    "e.former_names AS former_names",
                    id=entity_id,
                ).single()
                cur_name = (rec["name"] if rec else None) or name
                merged   = _merge_aliases(rec["aliases"] if rec else None,
                                          [*former.names(former_names), *(aliases or [])], cur_name)
                dated    = former.merge(rec["former_names"] if rec else None, former_names)
                session.run(
                    f"""
                    MATCH (e:Entity {{id: $id}})
                    SET e.sec_cik     = COALESCE($cik, e.sec_cik),
                        e.lei_id      = COALESCE($lei, e.lei_id),
                        e.source_id   = COALESCE(e.source_id, $source_id),
                        e.country     = COALESCE(e.country, $country),
                        e.jurisdiction_code = COALESCE(e.jurisdiction_code, $jurisdiction_code),
                        {_SEC_HQ_FILL},
                        e.website     = COALESCE(e.website, $website),
                        e.aliases     = $aliases,
                        e.former_names = $former_names,
                        e.search_text = $search_text
                    """,
                    id=entity_id, cik=cik, lei=lei, source_id=source_id, country=country,
                    jurisdiction_code=jurisdiction_code, website=website,
                    **_hq_params(headquarters),
                    aliases=merged, former_names=dated,
                    search_text=_search_text(cur_name, rec["descr"] if rec else None, merged),
                )
            else:
                session.run(
                    f"""
                    MATCH (e:Entity {{id: $id}})
                    SET e.sec_cik   = COALESCE($cik, e.sec_cik),
                        e.lei_id    = COALESCE($lei, e.lei_id),
                        e.source_id = COALESCE(e.source_id, $source_id),
                        e.country   = COALESCE(e.country, $country),
                        e.jurisdiction_code = COALESCE(e.jurisdiction_code, $jurisdiction_code),
                        {_SEC_HQ_FILL},
                        e.website     = COALESCE(e.website, $website)
                    """,
                    id=entity_id, cik=cik, lei=lei, source_id=source_id, country=country,
                    jurisdiction_code=jurisdiction_code, website=website,
                    **_hq_params(headquarters),
                )
            if cik and (joined := _JOINED.pop((entity_id, cik), None)):
                why, url = joined
                session.run("MATCH (e:Entity {id: $id}) SET e.lei_source = COALESCE(e.lei_source, $why), "
                            "e.lei_source_url = COALESCE(e.lei_source_url, $url)",
                            id=entity_id, why=why, url=url)
            if cik or lei:
                # an Exhibit 21 row or a 13D party created by name, now met with its CIK
                entity_id = key_on_learning(session, "Entity", entity_id)
            return _record_touched_entity(entity_id)

        # keyed by the LEI or the CIK it arrives with (app.node_ids); a
        # name-only row (an Exhibit 21 subsidiary) gets a uuid
        entity_id = mint_node_id(lei=lei, sec_cik=cik)
        aliases = _merge_aliases([], [*former.names(former_names), *(aliases or [])], name)
        session.run(
            f"""
            CREATE (e:Entity {{
                id: $id, name: $name, name_normalized: $name_norm,
                name_credibility: $cred, search_text: $search_text, aliases: $aliases,
                former_names: $former_names,
                type: $type, sec_cik: $cik, lei_id: $lei, source_id: $source_id,
                is_nominee: $is_nominee,
                country: $country, jurisdiction_code: $jurisdiction_code,
                founded: null, revenue: null,
                description: null, wikidata_id: null,
                {_SEC_HQ_CREATE},
                website: $website, created_at: $created_at
            }})
            """,
            id=entity_id, name=name, name_norm=name_norm, website=website,
            created_at=_now_iso(),
            cred=credibility_score, type=entity_type, cik=cik, lei=lei, source_id=source_id,
            country=country, jurisdiction_code=jurisdiction_code,
            **_hq_params(headquarters),
            search_text=_search_text(name, None, aliases), aliases=aliases,
            former_names=former.merge([], former_names),
            is_nominee=is_nominee_name(name),
        )
        return _record_touched_entity(entity_id)


def _take_register_name(session, entity_id: str, name: str, credibility: int) -> None:
    """Give the node the register's name when it is at least as credible as
    the name it has; the replaced name stays an alias."""
    rec = session.run("MATCH (e:Entity {id: $id}) RETURN e.name AS name, e.name_credibility AS cred, "
                      "e.aliases AS aliases, e.description AS descr", id=entity_id).single()
    if not rec or rec["name"] == name or (rec["cred"] or 0) > credibility:
        return
    aliases = _merge_aliases(rec["aliases"], [rec["name"]] if rec["name"] else [], name)
    session.run("MATCH (e:Entity {id: $id}) SET e.name = $name, e.name_normalized = $norm, "
                "e.name_credibility = $cred, e.aliases = $aliases, e.search_text = $st",
                id=entity_id, name=name, norm=normalize_entity_name(name), cred=credibility,
                aliases=aliases, st=_search_text(name, rec["descr"], aliases))


def _upsert_person_by_name(full_name: str, source_id: str | None = None,
                           sec_cik: str | None = None, name_basis: str | None = None,
                           company_id: str | None = None, party_id: str | None = None) -> str:
    """
    The Person a source names at ``company_id``: found by the SEC CIK, else the
    entry this source has already written there, else a new one.

    ``sec_cik`` is the SEC-assigned Central Index Key of a filer — one per
    person, stable across every Form 3/4/13D/G they file however their name is
    spelled. It is matched FIRST because it is a hard identifier: it collapses
    "Timothy D Cook" and "Cook Timothy D" to one node, and it is person-unique,
    so it never conflates a father and son who share a name and a company (which
    name matching alone would). Stored fill-if-missing on whichever node wins,
    so a node met again without one gains the CIK for next time.

    ``company_id`` is the company the statement is about. A name finds a person
    only there, and only this source's own entry (`same_person.own_entry`, which
    also tries EDGAR's LAST FIRST order): a namesake anywhere else in the graph
    may be anybody, and whether he is this person is the duplicate check's to
    say, after the scrape and with a line in the merge log. Until 2026-12-23
    any person of exactly the name was taken, whatever the company (findings
    item 276). Without a company nobody is found by the name.

    ``name_basis`` says how the caller got the name (`sec_13dg_text.NAME_*`);
    a person found by their CIK keeps the best-grounded name of all the
    filings read, whichever came first (`_keep_best_name`, findings item 238).

    ``party_id``: the member of a 13D group this is, whichever way an earlier
    statement spelt the name (`runner_sec._parties_the_group_knows`, findings
    item 349). Taken where neither the number nor the name finds anybody, never
    against another number; and the name this statement gives is the newest.
    """
    sec_cik = normalize_cik(sec_cik)           # the 10-digit form, as every CIK is stored and looked up
    first_name, last_name = parse_full_name(full_name)
    with db.get_session() as session:
        # 0. Hard id: the SEC CIK. A filer is the same person across every
        #    spelling, and never confusable with a same-named relative.
        if sec_cik:
            rec = session.run(
                "MATCH (p:Person {sec_cik: $cik}) RETURN p.id AS id LIMIT 1",
                cik=sec_cik).single()
            if rec:
                _keep_best_name(session, rec["id"], full_name, name_basis, newest=rec["id"] == party_id)
                return _record_touched(rec["id"])

        # 1. What this source has already written under the name at this company.
        #    Stamp the CIK when that entry had none.
        own = same_person.own_entry(session, full_name, source_id=source_id, company_id=company_id,
                                    sec_cik=sec_cik)
        if own:
            if own["id"] == party_id or (own["full_name"] or "").casefold() == full_name.strip().casefold():
                # the same name: its basis only
                _keep_best_name(session, own["id"], full_name, name_basis, newest=own["id"] == party_id)
            return _record_touched(_stamp_person_cik(session, own["id"], sec_cik))
        if party_id:
            member = session.run("MATCH (p:Person {id: $id}) RETURN p.sec_cik AS cik", id=party_id).single()
            if member and not (sec_cik and member["cik"] and member["cik"] != sec_cik):
                _keep_best_name(session, party_id, full_name, name_basis, newest=True)
                return _record_touched(_stamp_person_cik(session, party_id, sec_cik))

        person_id = mint_node_id(sec_cik=sec_cik)                # `sec:{cik}`, a uuid without one
        session.run(
            """
            CREATE (p:Person {
                id: $id, first_name: $first, last_name: $last,
                full_name: $full, description: null,
                wikidata_id: null, sec_cik: $cik, source_id: $source_id,
                aliases: [], search_text: $search_text, name_basis: $name_basis,
                created_at: $created_at, last_scraped_at: $created_at
            })
            """,
            id=person_id, first=first_name, last=last_name, full=full_name,
            cik=sec_cik, created_at=_now_iso(), name_basis=name_basis,
            search_text=_person_search_text(full_name, None),
            source_id=source_id,
        )
        return _record_touched(person_id)


#: A name's grounds, weakest first: nobody's document (EDGAR's record turned
#: on a guess, or a name no reader graded), a document's order of the
#: record's words, the person's own document. `sec_13dg_text.NAME_*`.
_NAME_RANK = {"order": 1, "document": 2}


def _name_order(name: str, basis: str | None) -> tuple:
    """The fixed order two names of one person are compared by: the better
    grounded; of two equally grounded the longer ("Neil D. Hunt" before
    "Neil D Hunt"), then the later in code-point order ("dos Anjos" before
    "Dos Anjos"). The last two are not judgements — they are there so that the
    result is the same whichever filing is read first."""
    return (_NAME_RANK.get(basis or "", 0), len(name), name)


def _keep_best_name(session, person_id: str, name: str, basis: str | None, newest: bool = False) -> None:
    """A person met again under another name keeps the better-grounded of the
    two (findings item 238); the other becomes an alias.

    The name was the first filing's, for good: Rachel de Oliveira Maia signs
    her own Form 3 at Petrobras and an attorney signs the one at Vale, Vale is
    scraped first, and she stood as "Maia Rachel de Oliveira" — EDGAR's record
    turned on the guess that a surname is one word — with the form she spelt
    her name on read a minute later and ignored. Of 167 persons with several
    forms 9 got two names from them.

    Only the SEC's own persons: one with a Wikidata item shows the item's
    label (item 279), another register's person the register's name. Only
    where the caller holds the person by a hard id or by this very name — a
    two-word name met in the other order is left as it is.

    ``newest``: this name is a 13D group's newest word for its party, and of two
    equally grounded the newest stands — as it does when the group's statements
    are read newest first, in a rebuild (item 349). Not over the same letters:
    "JOHN FICHTHORN" and "Peter A Feld" are no news of anybody's name."""
    from app.scraper.sources import KNOWN_SOURCES
    name = (name or "").strip()
    rec = session.run("MATCH (p:Person {id: $id}) RETURN p.full_name AS name, p.name_basis AS basis, "
                      "p.aliases AS aliases, p.wikidata_id AS qid, p.source_id AS source",
                      id=person_id).single()
    if not rec or not name or rec.get("qid") or rec.get("source") != KNOWN_SOURCES["sec_edgar"]["id"]:
        return
    stored, stored_basis = rec.get("name") or "", rec.get("basis")
    best, best_basis = max((stored, stored_basis), (name, basis), key=lambda nb: _name_order(*nb))
    if newest and _NAME_RANK.get(basis or "") == _NAME_RANK.get(stored_basis or "") and not former.same_name(name, stored):
        best, best_basis = name, basis
    if (best, best_basis) == (stored, stored_basis) and name == stored:
        return
    # the other spelling stays findable, whichever of the two it is
    aliases = list(rec.get("aliases") or [])
    for other in (stored, name):
        if other and other != best and other not in aliases:
            aliases.append(other)
    aliases = [a for a in aliases if a != best]
    first_name, last_name = parse_full_name(best)
    session.run("MATCH (p:Person {id: $id}) SET p.full_name = $full, p.first_name = $first, p.last_name = $last, "
                "p.name_basis = $basis, p.aliases = $aliases, p.search_text = $search_text",
                id=person_id, full=best, first=first_name, last=last_name, basis=best_basis,
                aliases=aliases, search_text=_person_search_text(best, aliases))
    if best != stored:
        log.info("Person %s: %r is now %r (%s; findings item 238)", person_id, stored, best, best_basis)


def _stamp_person_cik(session, person_id: str, sec_cik: str | None) -> str:
    """A person met again without their number: stamp when they were last written
    from a source, and fill their SEC CIK when they had none yet — COALESCE, so a
    CIK already recorded is never overwritten. Returns the person's id, the
    keyed one when a uuid-keyed person just learned their CIK."""
    session.run("MATCH (p:Person {id: $id}) SET p.sec_cik = COALESCE(p.sec_cik, $cik), "
                "p.last_scraped_at = $now",
                id=person_id, cik=normalize_cik(sec_cik), now=_now_iso())
    register_is_the_source(session, person_id)
    return key_on_learning(session, "Person", person_id) if sec_cik else person_id


def register_is_the_source(session, person_id: str) -> None:
    """A person a knowledge base wrote first is the register's once the
    register's id is on them: `source_id` goes from Wikidata's to the SEC's
    where the person carries an SEC CIK (findings item 279).

    The field said who wrote FIRST, and that is the order of the scrapes: Elon
    Musk was `sec-edgar` in one rebuild and `wikidata` in the next with no
    line of his code paths changed, and of dev's 152 `sec:` persons with a
    Wikidata item 51 read one way and 101 the other. A CIK is only ever
    written from an SEC filing, so with one on the node the register has
    written it, whoever came first — as an entity's register writes and
    Wikidata points.

    The NAME stays: a person with a Wikidata item shows the item's label on
    every path ("Tim Cook", EDGAR's "Timothy D. Cook" an alias) — the person
    dedup keeps the Wikidata node on purpose. Called where a person can gain
    a CIK: the stamp of a name match or a seat holder's own Form 4, and the
    merge of two records (`routers.persons.merge_person_records`). Another
    register's person (Companies House) keeps its source."""
    from app.scraper.sources import KNOWN_SOURCES
    session.run("MATCH (p:Person {id: $id}) WHERE p.sec_cik IS NOT NULL AND p.source_id = $kb "
                "SET p.source_id = $register",
                id=person_id, kb=KNOWN_SOURCES["wikidata"]["id"], register=KNOWN_SOURCES["sec_edgar"]["id"])
