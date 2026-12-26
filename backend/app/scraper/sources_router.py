"""The API of the source catalogue (`sources.py`): the public list, and the admin's two
switches (on or off, full or claims-only) with the sweep of what a source drew.

A module of its own because the catalogue stands below every writer, and the sweep
calls the maintenance, which stands above them (findings item 409)."""
from fastapi import APIRouter, Depends, HTTPException

from app.auth.dependencies import require_admin
from app.database import db
from app.scraper import sources
from app.scraper.sources import _DATA_MODES, KNOWN_SOURCES, SOURCE_ID

router = APIRouter(prefix="/scraper/sources", tags=["Scraper"])


@router.get("")
def list_sources():
    sources._ensure_sources()
    with db.get_session() as session:
        records = session.run(
            "MATCH (s:Source) WHERE s.registry_key IS NOT NULL "
            "RETURN s.registry_key AS name, s.id AS id, s.enabled AS enabled, "
            "s.description AS description, s.kind AS kind, s.data_mode AS data_mode"
        )
        rows = []
        for r in records:
            meta = KNOWN_SOURCES.get(r["name"], {})
            rows.append({
                "name": r["name"],
                "id": r.get("id") or meta.get("id"),
                "enabled": bool(r["enabled"]),
                "description": r["description"],
                # `kind` may be null on rows created before this field existed → fall
                # back to the declared kind (or "instant" for anything unknown).
                "kind": r["kind"] or meta.get("kind", "instant"),
                # Catalogue metadata, served to everyone: this endpoint is public, and
                # where the data comes from and how far to trust it is the case for the
                # whole platform rather than something to keep behind a login.
                "label": meta.get("label", r["name"]),
                "url": meta.get("url"),
                "credibility": meta.get("credibility"),
                "quality": meta.get("quality"),
                # What the source is authoritative for, and where — catalogue-
                # served like label/url, so edits apply without touching the
                # DB node (whose description is ON CREATE only).
                "region": meta.get("region"),
                "coverage": meta.get("coverage"),
                # `full` draws edges; `claims_only` records claims and enriches
                # entities but never draws structure. Null on pre-field rows
                # reads as the source's configured default (full for all but
                # Wikidata: SCRAPER_WIKIDATA_DATA_MODE, claims_only by default).
                "data_mode": r["data_mode"] or sources.default_data_mode(r["name"]),
            })
        return rows


@router.patch("/{name}/mode")
def set_source_mode(name: str, mode: str, _: dict = Depends(require_admin)):
    """Set a source's data mode: ``full`` draws edges, ``claims_only``
    records claims and enriches entities but never draws OWNERSHIP structure
    (OWNS/SUCCEEDED_BY). People-roles (HAS_ROLE) are always drawn.

    Does NOT touch existing edges — removing what a source already drew is
    the explicitly destructive POST /{name}/sweep-edges. Reverting is
    mode=full plus a re-scrape/re-import."""
    if name not in KNOWN_SOURCES:
        raise HTTPException(status_code=404, detail=f"Unknown source: {name}")
    if mode not in _DATA_MODES:
        raise HTTPException(status_code=422,
                            detail=f"mode must be one of {_DATA_MODES}")
    sources._ensure_sources()
    with db.get_session() as session:
        rec = session.run(
            "MATCH (s:Source {id: $id}) SET s.data_mode = $mode "
            "RETURN s.data_mode AS data_mode",
            id=SOURCE_ID[name], mode=mode).single()
        if not rec:
            raise HTTPException(status_code=404, detail="Source not found")
    sources._MODE_CACHE["at"] = None   # a mode flip should not wait out the cache
    return {"name": name, "data_mode": rec["data_mode"]}


@router.post("/{name}/sweep-edges")
def sweep_source_edges(name: str, confirm: str, _: dict = Depends(require_admin)):
    """Delete every ownership-structure edge this source drew — nodes,
    claims and HAS_ROLE edges stay.

    The retro half of claims-only: flipping the mode stops new structure,
    this removes the old. Destructive, so the wipe-source retype guard,
    HTTP-shaped: ``confirm`` must equal the source name exactly."""
    if name not in KNOWN_SOURCES:
        raise HTTPException(status_code=404, detail=f"Unknown source: {name}")
    if confirm != name:
        raise HTTPException(status_code=422,
                            detail="confirm must equal the source name exactly")
    from app.scraper.maintenance import wipe_source_edges
    label = KNOWN_SOURCES[name]["label"]
    try:
        # Ownership STRUCTURE only — HAS_ROLE stays, mirroring what claims-only
        # suppresses (people are not structure; see graph_writer._upsert_role).
        result = wipe_source_edges(label, edge_types=[
            "OWNS", "SUCCEEDED_BY", "RELATED_TO", "MEMBER_OF", "DUAL_LISTED_WITH"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"name": name, "source": label, **result}


@router.patch("/{name}/toggle")
def toggle_source(name: str, _: dict = Depends(require_admin)):
    if name not in KNOWN_SOURCES:
        raise HTTPException(status_code=404, detail=f"Unknown source: {name}")
    sources._ensure_sources()
    with db.get_session() as session:
        rec = session.run(
            """
            MATCH (s:Source {id: $id})
            SET s.enabled = NOT s.enabled
            RETURN s.enabled AS enabled
            """,
            id=SOURCE_ID[name],
        ).single()
        if not rec:
            raise HTTPException(status_code=404, detail="Source not found")
        return {"name": name, "enabled": bool(rec["enabled"])}
