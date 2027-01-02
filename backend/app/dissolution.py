"""An entity has an end — `Entity.dissolved_on`, and what ends with it.

The day a legal entity ceased to exist, as a source states it: Wikidata's
P576 (dissolved, abolished or demolished — at the precision the statement
carries, `YYYY-00-00` for a year), GLEIF's `EntityExpirationDate` (rarely
filled; INACTIVE alone sets `active = false` without a date), Companies
House's `DissolutionDate` (the snapshot lists live companies only, so the
column is empty there — the status beside it, `company_status`, says
"Liquidation" or "Active - Proposal to Strike off" while the company lives).
Until 2026-10-25 nothing read any of them: a dissolved company read as live,
kept its open holdings and seats, and time travel hid it before its
incorporation but never after its end.

**Nothing of a dissolved company stays open** — the mirror of "a seat ends
no later than its holder's death" (app.roles): on the dissolution date its
open holdings (what it owns), the holdings in it (its shares cease to exist)
and its seats, one whose end was only announced among them
(`edge_filters.not_ended`), close with `until_reason = dissolution` — `merged` or `split`
when the source said how it ended (`Entity.end_kind`, GLEIF's end event type,
findings item 85c: a company merged into its successor is told apart from one
wound up) —, except a founder's
seat (a founder is not a seat that ends) and except an edge the source dates
after the dissolution (its error, left open and reported). The source's
claim is NOT touched — it stated no end, and the claim is what the source
said. Who applies it: the Wikidata writer when the date arrives, every
scrape scope to the companies it touched (`graph_writer`, for an edge
written onto a company already known dissolved), the heal for the bulk
chains. `until_source_url` cites the record that stated the dissolution when
the caller knows it (the Wikidata item, the register page); the heal, which
cannot know which source did, cites none.
"""
import logging

from app.db.anchors import edges_sql
from app.db.edge_filters import not_ended
from app.roles import WIKIDATA_ITEM, is_founder_role
from app.stake_history import settle_ended

log = logging.getLogger(__name__)

DISSOLUTION = "dissolution"     # OWNS / HAS_ROLE until_reason: the company ceased to exist
MERGED = "merged"               # … because it merged into another (its successor, SUCCEEDED_BY)
SPLIT = "split"                 # … because it was broken up into others
#: `Entity.end_kind` (how the source says the company ended — GLEIF's end
#: event type, findings item 85c) → the reason its edges end with. A company
#: whose end has no stated kind (Wikidata's P576, Companies House) was dissolved.
END_REASON = {"merged": MERGED, "split": SPLIT}

#: (edge type, the side the dissolved company is on): its holdings, the
#: holdings in it, its seats — everything open that it is a party to
_OPEN_EDGES = (("OWNS", "out"), ("OWNS", "in"), ("HAS_ROLE", "in"))


def _what_ends(entity_id: str, day: str):
    """The company's edges still in force, each with what the rule does to it:
    "closed", or left as "founders_kept" / "after_dissolution". An end that was
    announced for a day before the company's own stays (findings item 415)."""
    from app.db.arcadedb import run_sql
    for edge, side in _OPEN_EDGES:
        for e in run_sql(f"SELECT @rid AS rid, role, since, until, denominator_date, held_shares FROM {edges_sql(edge, side)} "
                         f"WHERE {not_ended()}", {"id": entity_id}) or []:
            if edge == "HAS_ROLE" and is_founder_role(e.get("role")):
                yield e, "founders_kept"
            elif e.get("since") and str(e["since"]) > day:
                yield e, "after_dissolution"
            elif not e.get("until") or str(e["until"]) > day:
                yield e, "closed"


def end_at_dissolution(entity_id: str, source_url: str | None = None) -> dict:
    """Close every open edge of a dissolved company on its `dissolved_on`
    (see the module docstring) — with `until_reason` `merged` / `split` when
    the company's `end_kind` says so, `dissolution` otherwise. Nothing to do
    for a company without an end. Best-effort, as the death rule is: a scrape
    that succeeded must not be reported as failed because this rule could not
    be applied; the heal catches up."""
    from app.db.arcadedb import run_sql
    out = {"closed": 0, "founders_kept": 0, "after_dissolution": 0}
    try:
        rows = run_sql("SELECT dissolved_on, end_kind, wikidata_id FROM Entity WHERE id = :id", {"id": entity_id})
        day = (rows or [{}])[0].get("dissolved_on") if rows else None
        if not day:
            return out
        why = END_REASON.get(rows[0].get("end_kind") or "", DISSOLUTION)
        cite = source_url or (WIKIDATA_ITEM.format(qid=rows[0]["wikidata_id"]) if rows[0].get("wikidata_id") else None)
        sets, params = "until = :d, until_reason = :why", {"d": day, "why": why}
        if cite:
            sets, params = sets + ", until_source_url = :u", {**params, "u": cite}
        for e, what in _what_ends(entity_id, str(day)):
            if what == "closed":
                run_sql(f"UPDATE {e['rid']} SET {sets}", params)
                if e.get("denominator_date") or e.get("held_shares") is not None:
                    settle_ended(e["rid"], str(day))         # a 13D/G's figure is that of its last day (item 480)
            out[what] += 1
    except Exception as exc:  # noqa: BLE001
        log.warning("could not apply the dissolution rule to %s: %s", entity_id, exc)
    return out


def heal_ends_at_dissolution(apply: bool = False) -> dict:
    """Every open edge of a dissolved company, closed on the dissolution date
    by `end_at_dissolution` — the rule, applied to a database written before
    it, or loaded in bulk (the bulk importers set `dissolved_on` without
    closing anything). Dry run unless `apply`: counts what would close,
    names the companies."""
    from app.db.arcadedb import run_sql
    companies = run_sql("SELECT id, name, dissolved_on FROM Entity WHERE dissolved_on IS NOT NULL")
    out: dict = {"applied": bool(apply), "companies": 0, "closed": 0, "founders_kept": 0,
                 "after_dissolution": 0, "lines": []}
    for c in companies or []:
        cid, day = c["id"], str(c.get("dissolved_on") or "")
        if apply:
            res = end_at_dissolution(cid)
        else:
            res = {"closed": 0, "founders_kept": 0, "after_dissolution": 0}
            for _edge, what in _what_ends(cid, day):
                res[what] += 1
        if res["closed"] or res["after_dissolution"] or res["founders_kept"]:
            out["companies"] += 1
            out["lines"].append(f"{c.get('name')} († {day}): {res['closed']} closed, "
                                f"{res['founders_kept']} founders kept, "
                                f"{res['after_dissolution']} dated after the dissolution")
        for k in ("closed", "founders_kept", "after_dissolution"):
            out[k] += res[k]
    return out
