"""
Companies House PSC incremental refresh — a delta from a source that has none.

GLEIF publishes delta files; Companies House does not. It publishes one ~2.2 GB
zipped snapshot of the whole PSC register, overwritten every morning before 10:00.
So the delta is computed here: **digest today's snapshot, compare it against
yesterday's digest, apply only what moved.**

Three properties make that exact rather than a guess:

* **Ceased PSCs stay in the snapshot**, carrying `ceased_on` — 17.9% of records do.
  A PSC ending its control is an in-record change, not a record disappearing, so
  the common case needs no inference at all.
* **Every record carries `data.links.self`**, unique across the file. It identifies
  an *appointment*, which is exactly one OWNS edge — so each change maps to one
  edge operation, which is what makes the whole thing testable.
* **A snapshot is a complete state.** Diffing against a five-day-old digest yields
  the five-day delta; nothing degrades but the size of the change set. There is no
  catch-up window to fall out of, so GLEIF's `choose_catchup_interval` has no
  equivalent here and deliberately none was written.

What gets hashed, and how two digests are compared without holding either in memory:
`ch_psc_digest.py`.
"""
import logging
from datetime import date, datetime

from app.db.paging import iter_id_pages
from app.db.arcadedb import run_command, run_sql
from app.claims import KIND_OWNS
from app.scraper.bulk_import import (
    _BatchWriter, _flush_script, _loads, _now_iso, _ProgressBar,
)
from app.scraper.ch_psc_digest import (
    PROJECTION_VERSION, DiffResult, _open_snapshot, self_link_of, snapshot_date,
)
from app.scraper.companies_house_psc import psc_record, write_entity_owner
from app.scraper.owns_merge import combine_since, outranks

log = logging.getLogger(__name__)

#: Checkpoint for the last snapshot applied.
_STATE_KEY = "ch-psc-refresh"
#: Written by a full `ch-psc` import — the refresh's precondition.
_FULL_LOAD_KEY = "ch-psc-full-load"

_PROBE_CHUNK = 1000


# ── the guard ─────────────────────────────────────────────────────────────────

def churn_pct(diff: DiffResult) -> float:
    """Changes as a percentage of the previous register size."""
    base = diff.prev_records or diff.new_records
    return 0.0 if not base else diff.total / base * 100.0


#: However long the gap, never wave through a rewrite of this much of the register.
#: Scaling by the gap is right — a week's changes really are about seven days'
#: worth — but unbounded scaling disables the guard exactly when it matters, since
#: a month's gap would permit 150%. Measured against reality: 24 days of real
#: change is 1.26% (82,921 added, 114,933 changed, 319 vanished of 15.85M), so
#: ~0.05%/day. This cap is 500× that, and still catches a garbage file.
MAX_CHURN_CEILING_PCT = 25.0


def churn_allowed(diff: DiffResult, max_pct: float, days: int) -> tuple[bool, str]:
    """Whether this much movement is plausible for the gap it covers.

    A snapshot diff can rewrite the whole graph in one run if something upstream
    shifts — a schema change, a truncated file, a projection edit. The guard is
    scaled by the gap, because a week's changes really are about seven days' worth,
    but capped, because otherwise a long enough gap allows anything.
    """
    allowed = min(max_pct * max(1, days), MAX_CHURN_CEILING_PCT)
    pct = churn_pct(diff)
    if pct <= allowed:
        return True, f"{pct:.2f}% of {diff.prev_records:,} records"
    return False, (f"{pct:.2f}% of {diff.prev_records:,} records changed, over the "
                   f"{allowed:.2f}% allowed for a {days}-day gap "
                   f"({diff.added:,} added, {diff.changed:,} changed, "
                   f"{len(diff.vanished):,} vanished) — rerun with --force if this is real")


# ── the graph ─────────────────────────────────────────────────────────────────

_LEI_ID_PAGE = 20000


def existing_company_ids() -> set[str]:
    """Every `gb-coh:` Entity id in the graph — the gate for `only_existing`.

    Companies, not persons: a PSC person node exists only because of a PSC edge, so
    the controlled company is the thing to ask about. Paged through the `id` index
    (`app.db.paging`) for the reason `existing_lei_ids` is: `@rid > last` paging
    scans the whole type per page.
    """
    ids: set[str] = set()
    for rows in iter_id_pages("Entity", "gb-coh:", page=_LEI_ID_PAGE, columns="id"):
        ids.update(r["id"] for r in rows)
    return ids


def _claim_props(mapped) -> dict:
    """The claim behind a PSC edge, as `claim_props` builds it."""
    from app.claims import claim_props

    return claim_props(
        kind=KIND_OWNS, from_id=mapped.owner_id, to_id=mapped.company_id,
        source_id=mapped.edge_props.get("source_id"),
        stake_percent=mapped.edge_props.get("stake_percent"),
        voting_power_pct=mapped.edge_props.get("voting_power_pct"),
        ownership_type=mapped.edge_props.get("ownership_type"),
        since=mapped.edge_props.get("since"),
        since_basis=mapped.edge_props.get("since_basis"),
        until=mapped.edge_props.get("until"),
        source_url=mapped.edge_props.get("source_url"),
        source_date=mapped.edge_props.get("source_date"),
        credibility_score=mapped.edge_props.get("credibility_score") or 97,
        filing_type=mapped.edge_props.get("filing_type"),
        read_from=mapped.edge_props.get("read_from"),
    )


def _claim_stmt(k: int, props: dict, params: dict) -> str:
    """One batched UPSERT for the claim behind a PSC edge.

    The refresh previously touched only the edge, so a claim's `last_seen_at`
    stayed frozen at bulk-import time and a NEW appointment got no claim at
    all — while `close_vanished` diligently closed claims this path had never
    created. Same batching as the edge writes, for the same 60s-proxy reason.
    """
    sets = []
    for name, value in props.items():
        pk = f"cl_{name}__{k}"
        params[pk] = value
        sets.append(f"{name} = :{pk}")
    params[f"clkey__{k}"] = props["claim_key"]
    return (f"UPDATE Claim SET {', '.join(sets)}, "
            f"first_seen_at = COALESCE(first_seen_at, :cl_last_seen_at__{k}) "
            f"UPSERT WHERE claim_key = :clkey__{k};")


class _PscEdgeWriter:
    """Buffers PSC edge writes and applies them without duplicating anything.

    The bulk importer's `CREATE EDGE` is not idempotent — a re-import doubles every
    edge, and the cleanup is a whole-database dedup pass. That is acceptable once,
    for a load into an empty graph; it is not acceptable nightly.

    GLEIF's per-record `_owns_edge_upsert` is the other tempting answer and is also
    wrong here: fine for its ~2k relationships a night, but PSC moves 10k–300k, and
    one-to-two round-trips each is hours behind a 60s proxy timeout.

    So: batch on the indexed `psc_self_link`. One `IN :links` probe per 1000 sorts
    the batch into updates and creates; updates go out as one script; only the rare
    creates need an edge built. Verified against a real ArcadeDB that an edge type
    is queryable and updatable by property — SQL cannot reach an edge through its
    endpoints, so without that this design would not exist.
    """

    def __init__(self, batch_size: int = _PROBE_CHUNK):
        self._batch = batch_size
        self._pending: list = []          # (mapped, owner_label)
        self.counts = {"created": 0, "updated": 0, "adopted": 0}

    def add(self, mapped) -> None:
        self._pending.append(mapped)
        if len(self._pending) >= self._batch:
            self.flush()

    def flush(self) -> None:
        if not self._pending:
            return
        links = [m.self_link for m in self._pending]
        known = {r["psc_self_link"] for r in run_sql(
            "SELECT psc_self_link FROM OWNS WHERE psc_self_link IN :links", {"links": links})}

        updates = [m for m in self._pending if m.self_link in known]
        creates = [m for m in self._pending if m.self_link not in known]
        if updates:
            self._flush_updates(updates)
        for mapped in creates:
            self._create(mapped)
        self._pending.clear()

    def _flush_updates(self, batch: list) -> None:
        stmts, params = [], {}
        claims: list[dict] = []
        now = _now_iso()
        for k, m in enumerate(batch):
            # until_reason comes with the record ("ceased" with an end, else
            # none) — a correction that reopens the edge clears it too
            props = {**m.edge_props, "last_scraped_at": now}
            # PSC states no direct/indirect marker; writing its None would wipe
            # the one GLEIF put on a pair both sources share.
            if props.get("direct_or_indirect") is None:
                props.pop("direct_or_indirect", None)
            since = props.pop("since", None)
            basis = props.pop("since_basis", None)
            sets = []
            for name, value in props.items():
                pk = f"{name}__{k}"
                params[pk] = value
                sets.append(f"{name} = :{pk}")
            # The start date is combined across sources (app.scraper.owns_merge,
            # combine_since): the EARLIEST any source gives, and on the same day
            # a stated start over a lower bound. Kept only when it was a lower
            # bound before, a stated 2012 GLEIF start on an edge PSC took over
            # was replaced by the register's 2016 — hidden for 2012–2015.
            # On the SAME day a record that states no basis does not take a
            # stored one away either: `register_first_year` is set after the
            # import, from the company's incorporation date (which the record
            # does not carry), and a restated notified_on is the same fact,
            # not evidence that the day is a real start.
            params[f"since__{k}"] = since
            params[f"basis__{k}"] = basis
            keep = (f"since IS NOT NULL AND (:since__{k} IS NULL OR since < :since__{k} "
                    f"OR (since = :since__{k} AND (since_basis IS NULL OR :basis__{k} IS NULL)))")
            sets += [f"since_basis = CASE WHEN {keep} THEN since_basis ELSE :basis__{k} END",
                     f"since_source_url = CASE WHEN {keep} THEN since_source_url ELSE null END",
                     f"since = CASE WHEN {keep} THEN since ELSE :since__{k} END"]
            params[f"link__{k}"] = m.self_link
            params[f"src__{k}"] = m.edge_props.get("source_id")
            # Written unconditionally, never COALESCEd: a snapshot record is the
            # whole current truth about that appointment, so a correction that
            # removes `ceased_on` has to reopen the edge. GLEIF coalesces because
            # its delta records are partial statements; copying that here would
            # leave a corrected PSC closed forever.
            # Only while PSC holds the edge's answer: a source that outranked it
            # and took the shared edge over (an SEC 13D stake) is not overwritten
            # back every night. PSC's claim below is written regardless.
            stmts.append(f"UPDATE OWNS SET {', '.join(sets)} WHERE psc_self_link = :link__{k} "
                         f"AND (source_id = :src__{k} OR source_id IS NULL);")
            claims.append(_claim_props(m))
            stmts.append(_claim_stmt(k, claims[-1], params))
        # A record whose stated stake band moved keeps the statement it
        # replaces (app.stake_history): read against the stored claims before
        # the UPSERTs above land, in the same script.
        from app.stake_history import create_statements, rows_for_batch
        stmts.extend(create_statements(rows_for_batch(claims), params))
        _flush_script("\n".join(stmts), params)
        self.counts["updated"] += len(batch)

    def _create(self, mapped) -> None:
        # A live edge already on this pair means the same control stated under a new
        # appointment link — adopt it rather than opening a second one beside it, or
        # a later dedup pass deletes one and the next refresh recreates it forever.
        # Only a CURRENT appointment adopts: a late-filed, already-ceased one
        # took over the live edge, closed current control with its own end, and
        # stole the live appointment's link. It keeps its own closed edge below.
        adopted = None if mapped.edge_props.get("until") else run_command(
            f"MATCH (a:{mapped.owner_label} {{id:$o}})-[r:OWNS]->(b:Entity {{id:$c}}) "
            "WHERE r.until IS NULL AND r.psc_self_link IS NOT NULL "
            "SET r.psc_self_link = $link RETURN r.psc_self_link AS l",
            {"o": mapped.owner_id, "c": mapped.company_id, "link": mapped.self_link})
        if adopted:
            self.counts["adopted"] += 1
            self._flush_updates([mapped])
            self.counts["updated"] -= 1      # counted as adopted, not as an update
            return
        # Another source already drew this pair (SEC, GLEIF): one active edge per
        # pair, so share it (app.scraper.owns_merge). PSC takes its answer over
        # when it outranks — a stated stake beats a subsidiary list that states
        # none — and otherwise records its claim and its start date only. A
        # CEASED appointment is history, not the current holding: it keeps its
        # own closed edge below.
        shared = None if mapped.edge_props.get("until") else run_command(
            f"MATCH (a:{mapped.owner_label} {{id:$o}})-[r:OWNS]->(b:Entity {{id:$c}}) "
            "WHERE r.until IS NULL RETURN r.stake_percent AS stake_percent, "
            "r.credibility_score AS credibility_score, r.since AS since, "
            "r.since_basis AS since_basis, r.since_source_url AS since_source_url LIMIT 1",
            {"o": mapped.owner_id, "c": mapped.company_id})
        if shared and outranks(mapped.edge_props, shared[0]):
            # Link and source together: the update below writes only an edge
            # whose answer PSC holds, and from here on this one's is.
            run_command(
                f"MATCH (a:{mapped.owner_label} {{id:$o}})-[r:OWNS]->(b:Entity {{id:$c}}) "
                "WHERE r.until IS NULL SET r.psc_self_link = $link, r.source_id = $src",
                {"o": mapped.owner_id, "c": mapped.company_id, "link": mapped.self_link,
                 "src": mapped.edge_props.get("source_id")})
            self.counts["adopted"] += 1
            self._flush_updates([mapped])
            self.counts["updated"] -= 1
            return
        if shared:
            claim_params: dict = {}
            _flush_script(_claim_stmt(0, _claim_props(mapped), claim_params), claim_params)
            since = combine_since(shared[0], {"since": mapped.edge_props.get("since"),
                                              "since_basis": mapped.edge_props.get("since_basis")})
            if since["since"] != shared[0].get("since"):
                run_command(
                    f"MATCH (a:{mapped.owner_label} {{id:$o}})-[r:OWNS]->(b:Entity {{id:$c}}) "
                    "WHERE r.until IS NULL SET r.since = $s, r.since_basis = $b, "
                    "r.since_source_url = $u",
                    {"o": mapped.owner_id, "c": mapped.company_id, "s": since["since"],
                     "b": since["since_basis"], "u": since["since_source_url"]})
            self.counts["claim_only"] = self.counts.get("claim_only", 0) + 1
            return
        cparams: dict = {}
        _flush_script(_claim_stmt(0, _claim_props(mapped), cparams), cparams)
        props = {**mapped.edge_props, "last_scraped_at": _now_iso()}
        sets = ", ".join(f"{k} = :{k}" for k in props)
        run_sql(
            f"CREATE EDGE OWNS FROM (SELECT FROM {mapped.owner_label} WHERE id = :__from) "
            f"TO (SELECT FROM Entity WHERE id = :__to) SET {sets}",
            {**props, "__from": mapped.owner_id, "__to": mapped.company_id})
        self.counts["created"] += 1


def close_vanished(links: list[str], until: str, chunk: int = _PROBE_CHUNK,
                   source_id: str | None = None) -> int:
    """Close edges whose snapshot record disappeared.

    Not a cessation: Companies House gives no date and states no reason, so this is
    a withdrawal or a correction. Marked as such — a ceased PSC really did hold
    control until its end date, a withdrawn one is the register saying the record
    was wrong, and an analysis that cannot tell them apart is a worse analysis.

    Dated with the **snapshot's** date rather than now(), so applying the same file
    twice, or a week late, produces the same graph.

    Nothing is deleted. The edge, the Person and the Claim all survive — deleting
    would also destroy the provenance of what the register once said.

    With ``source_id`` (PSC's), an edge whose answer another source holds stays
    open — the pair's one edge is shared, and that source still asserts it — and
    only PSC's own claim is closed, never the other source's.
    """
    closed = 0
    for i in range(0, len(links), chunk):
        batch = links[i:i + chunk]
        stmts, params = [], {}
        for k, link in enumerate(batch):
            params[f"l__{k}"] = link
            params[f"u__{k}"] = until
            params[f"n__{k}"] = _now_iso()
            own = f" AND (source_id = :s__{k} OR source_id IS NULL)" if source_id else ""
            params[f"s__{k}"] = source_id
            stmts.append(
                f"UPDATE OWNS SET until = :u__{k}, until_reason = 'withdrawn', "
                f"last_scraped_at = :n__{k} WHERE psc_self_link = :l__{k} AND until IS NULL{own};")
        _flush_script("\n".join(stmts), params)
        # The Claim carries the same assertion and would otherwise still say the
        # holding is live — a close path that only touches the edge leaves the
        # provenance contradicting the graph.
        #
        # A Claim is keyed on (kind, from, to, source), not on the appointment link,
        # so it has to be reached through the edge's endpoints rather than by the
        # link directly. Read after the edge update, which is fine: the edge is the
        # only thing that knows which nodes a link connects, and closing it does not
        # move them.
        endpoints = run_command(
            "MATCH (a)-[r:OWNS]->(b) WHERE r.psc_self_link IN $links "
            "RETURN a.id AS from_id, b.id AS to_id, r.source_id AS source_id",
            {"links": batch})
        if endpoints:
            cstmts, cparams = [], {}
            for k, e in enumerate(endpoints):
                cparams.update({f"cf__{k}": e["from_id"], f"ct__{k}": e["to_id"],
                                f"cs__{k}": source_id or e.get("source_id"), f"cu__{k}": until,
                                f"ck__{k}": KIND_OWNS})
                cstmts.append(
                    f"UPDATE Claim SET until = :cu__{k} WHERE from_id = :cf__{k} "
                    f"AND to_id = :ct__{k} AND kind = :ck__{k} AND source_id = :cs__{k};")
            _flush_script("\n".join(cstmts), cparams)
        closed += len(batch)
    return closed


# ── state ─────────────────────────────────────────────────────────────────────

def mark_psc_load_done(scope: str = "full") -> None:
    """Record that a full `ch-psc` import has established a baseline.

    `scope` is "full" for a complete snapshot pass and "subset" for anything
    narrowed by --limit or --only. Only a full load justifies refreshing the whole
    register; a subset refreshes in only-existing mode, and the refusal can say why
    rather than claim PSC was never loaded.
    """
    run_sql("UPDATE ImportState SET key = :k, last_run_at = :now, scope = :scope, "
            "edge_key_version = :v UPSERT WHERE key = :k",
            {"k": _FULL_LOAD_KEY, "now": _now_iso(), "scope": scope, "v": PROJECTION_VERSION})


def psc_load_scope() -> str | None:
    rows = run_sql("SELECT scope FROM ImportState WHERE key = :k", {"k": _FULL_LOAD_KEY})
    return (rows[0].get("scope") or "full") if rows else None


def read_last_snapshot() -> dict | None:
    rows = run_sql("SELECT FROM ImportState WHERE key = :k", {"k": _STATE_KEY})
    return {k: v for k, v in rows[0].items() if not k.startswith("@")} if rows else None


def write_last_snapshot(snapshot_date_: str, records: int) -> None:
    run_sql("UPDATE ImportState SET key = :k, last_run_at = :now, snapshot_date = :d, "
            "record_count = :n, projection_version = :v UPSERT WHERE key = :k",
            {"k": _STATE_KEY, "now": _now_iso(), "d": snapshot_date_, "n": records,
             "v": PROJECTION_VERSION})


def days_since(iso_date: str | None) -> int:
    """Whole days between a stored snapshot date and today. 1 when unknown, so the
    churn guard neither widens nor divides by nothing."""
    if not iso_date:
        return 1
    try:
        then = datetime.strptime(iso_date[:10], "%Y-%m-%d").date()
    except ValueError:
        return 1
    return max(1, (date.today() - then).days)


# ── apply ─────────────────────────────────────────────────────────────────────

def apply_diff(filepath: str, diff: DiffResult, source_id: str, credibility_score: int,
               until_date: str, only_existing: bool = False,
               batch_size: int = _PROBE_CHUNK) -> dict:
    """Write the diff to the graph: touched records re-mapped, vanished ones closed."""
    counts = {"touched": 0, "not_here": 0, "skipped": 0, "errors": 0,
              "created": 0, "updated": 0, "adopted": 0, "closed": 0}
    known = existing_company_ids() if only_existing else None
    if known is not None:
        log.info("CH PSC refresh: only-existing over %s companies", f"{len(known):,}")

    nodes = _BatchWriter(batch_size=batch_size)
    edges = _PscEdgeWriter(batch_size=batch_size)
    raw, entry, _ = _open_snapshot(filepath)
    snap_date = snapshot_date(entry)      # the edges' source_date: when the register said it
    bar = _ProgressBar("PSC refresh")
    seen = 0
    try:
        for line in raw:
            seen += 1
            if seen % 500000 == 0:
                bar.render(seen, 0)
            link = self_link_of(line)
            if link is None or link not in diff.touched:
                continue
            try:
                mapped = psc_record(_loads(line), source_id, credibility_score, snap_date)
                if mapped is None:
                    counts["skipped"] += 1
                    continue
                if known is not None and mapped.company_id not in known:
                    counts["not_here"] += 1
                    continue
                nodes.entity(mapped.company_id, mapped.company_props)
                if mapped.kind_cat == "person":
                    nodes.person(mapped.owner_id, mapped.owner_props)
                else:
                    _write_entity_owner(nodes, mapped, source_id, credibility_score)
                counts["touched"] += 1
                # Nodes before edges: an edge create resolves its endpoints by id.
                nodes.flush()
                edges.add(mapped)
            except Exception as exc:  # noqa: BLE001 - one bad line mustn't abort
                counts["errors"] += 1
                if counts["errors"] <= 5:
                    log.warning("CH PSC refresh record error: %s", exc)
    finally:
        raw.close()
    nodes.flush()
    edges.flush()
    counts.update(edges.counts)

    if diff.vanished:
        counts["closed"] = close_vanished(diff.vanished, until_date, chunk=batch_size,
                                          source_id=source_id)
    bar.finish(f"{counts['touched']:,} applied, {counts['created']:,} created, "
               f"{counts['updated']:,} updated, {counts['closed']:,} closed"
               + (f", {counts['not_here']:,} not in this database" if known is not None else ""))
    log.info("CH PSC refresh done: %s", counts)
    return counts


def _write_entity_owner(batch: _BatchWriter, mapped, source_id: str, credibility_score: int) -> None:
    # One writer with the bulk load (its `extra` carries the register fields);
    # this used to be a copy without them, and a refresh stripped a corporate
    # PSC of its registration number and register_id.
    write_entity_owner(batch, mapped, source_id, credibility_score)
