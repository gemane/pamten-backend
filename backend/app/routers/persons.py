from fastapi import APIRouter, HTTPException, Depends, Query
from app.models.person import PersonCreate, PersonResponse, PersonMergeRequest, KeepSeparateRequest
from app.auth.dependencies import require_contributor
from app.database import db
from app.db.arcadedb import run_sql
from app import suppressions
from app.merged_ids import resolve_current_id
from app.person_dedup import ScanTooLarge, deduplicate_high_confidence, scan_duplicate_groups
from app.person_merge import merge_person_records
from app.roles import end_seats_at_death
from app.searchable import searchable
from datetime import datetime, timezone
from itertools import combinations
import uuid

router = APIRouter(prefix="/persons", tags=["Persons"])


@router.get("/duplicates")
def find_duplicate_persons(_: dict = Depends(require_contributor)):
    """List likely-duplicate person groups for review (does NOT merge)."""
    try:
        groups = scan_duplicate_groups()
    except ScanTooLarge as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"count": len(groups), "groups": groups}


@router.post("/deduplicate")
def deduplicate_persons(
    apply: bool = Query(True, description="Merge high-confidence groups; false = dry-run report only"),
    _: dict = Depends(require_contributor),
):
    """
    Auto-merge high-confidence duplicate persons and report what was merged plus
    the medium/low groups left for manual review. Runs after each scrape when
    SCRAPER_AUTODEDUP_ENABLED is set; also callable directly from the UI.
    """
    try:
        return deduplicate_high_confidence(apply=apply)
    except ScanTooLarge as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/keep-separate")
def keep_separate(data: KeepSeparateRequest, _: dict = Depends(require_contributor)):
    """
    Mark a group of persons as confirmed DIFFERENT people (e.g. Keith vs Rupert
    Murdoch). A NOT_DUPLICATE edge is stored between every pair so the group no
    longer surfaces in the duplicate scan. Reversible via DELETE /persons/keep-separate.
    """
    ids = sorted(set(data.ids))
    if len(ids) < 2:
        raise HTTPException(status_code=400, detail="Need at least two distinct ids")
    at = datetime.now(timezone.utc).isoformat()
    with db.get_session() as session:
        for a, b in combinations(ids, 2):
            session.run(
                "MATCH (a:Person {id:$a}), (b:Person {id:$b}) "
                "MERGE (a)-[r:NOT_DUPLICATE]->(b) SET r.at = $at",
                a=a, b=b, at=at)
    return {"message": "Marked as separate", "ids": ids}


@router.delete("/keep-separate")
def undo_keep_separate(data: KeepSeparateRequest, _: dict = Depends(require_contributor)):
    """Undo a keep-separate: the pair(s) can be suggested as duplicates again."""
    ids = sorted(set(data.ids))
    with db.get_session() as session:
        for a, b in combinations(ids, 2):
            session.run(
                "MATCH (a:Person {id:$a})-[r:NOT_DUPLICATE]-(b:Person {id:$b}) DELETE r",
                a=a, b=b)
    return {"message": "Keep-separate removed", "ids": ids}


@router.get("/kept-separate")
def list_kept_separate(_: dict = Depends(require_contributor)):
    """The pairs a human has confirmed are different people (the 'not to be merged' list)."""
    # from the marks, not from every person (findings item 413)
    pairs = [{k: r.get(k) for k in ("a_id", "a_name", "b_id", "b_name", "at")} for r in run_sql(
        "SELECT @out.id AS a_id, @out.full_name AS a_name, @in.id AS b_id, @in.full_name AS b_name, at "
        "FROM NOT_DUPLICATE WHERE @out.@type = 'Person'")]
    pairs.sort(key=lambda p: p["at"] or "", reverse=True)
    return {"count": len(pairs), "pairs": pairs}


@router.get("/merge-log")
def merge_log(limit: int = Query(200, ge=1, le=1000), _: dict = Depends(require_contributor)):
    """Recent person merges (the 'already merged' list), most recent first."""
    with db.get_session() as session:
        entries = [
            {"id": r.get("id"), "keep_id": r.get("keep_id"), "keep_name": r.get("keep_name"),
             "dup_name": r.get("dup_name"), "at": r.get("at"), "count": r.get("count"),
             "reason": r.get("reason"), "evidence_url": r.get("evidence_url"), "snapshot_id": r.get("snapshot_id"),
             "undone_at": r.get("undone_at")}
            for r in session.run(
                # Entity merges share this type now, so filter. A row written
                # before `kind` existed has none and is a person merge — the
                # only kind there was.
                "MATCH (ml:MergeLog) WHERE ml.kind IS NULL OR ml.kind = 'person' "
                "RETURN ml.id AS id, ml.keep_id AS keep_id, ml.keep_name AS keep_name, "
                "       ml.dup_name AS dup_name, ml.at AS at, ml.count AS count, ml.reason AS reason, "
                "       ml.evidence_url AS evidence_url, "
                "       ml.snapshot_id AS snapshot_id, ml.undone_at AS undone_at")
        ]
    entries.sort(key=lambda e: e["at"] or "", reverse=True)
    return {"count": len(entries), "entries": entries[:limit]}


@router.post("/merge-log/{snapshot_id}/undo")
def undo_merge(snapshot_id: str, _: dict = Depends(require_contributor)):
    """
    Split a merged person back into the two it was made of (findings item 123).

    `snapshot_id` is the merge-log entry's. What the merge moved or filled goes
    back; what was written to the merged person since stays with the kept one
    and is listed under `written_since`. The two are marked keep-separate, so
    the duplicate scan does not merge them again.
    """
    from app import merge_undo
    try:
        return merge_undo.split(snapshot_id)
    except ValueError as exc:
        raise HTTPException(status_code=404 if "no such" in str(exc) else 409, detail=str(exc))


@router.post("/merge")
def merge_persons(data: PersonMergeRequest, _: dict = Depends(require_contributor)):
    """
    Fold a duplicate person into the one to keep, then delete the duplicate.

    Different scrapers spell the same person differently — e.g. Wikidata's
    "Larry Page" vs SEC EDGAR's last-first "Page Lawrence" — and can't be
    auto-matched, so they land as two nodes. This re-homes the duplicate's
    relationships (OWNS / HAS_ROLE / RELATED_TO, with their properties) onto the
    kept person, backfills any blank bio fields, then DETACH DELETEs the dup.
    """
    try:
        keep_id = merge_person_records(data.keep_id, data.dup_id)
    except ValueError as exc:
        # keep==dup is a bad request; a missing node is a 404
        status = 400 if "differ" in str(exc) else 404
        raise HTTPException(status_code=status, detail=str(exc))
    # `keep_id` is where the person lives NOW — the survivor is re-keyed when
    # the merge gave it a better hard id (findings item 39); the id the caller
    # sent still resolves through the forwarding row
    return {"message": "Persons merged", "keep_id": keep_id, "removed_id": data.dup_id}


@router.post("/", response_model=PersonResponse)
def create_person(person: PersonCreate, _: dict = Depends(require_contributor)):
    person_id = str(uuid.uuid4())
    full_name = f"{person.first_name} {person.last_name}"

    query = """
        CREATE (p:Person {
            id: $id,
            first_name: $first_name,
            last_name: $last_name,
            full_name: $full_name,
            aliases: $aliases,
            nationalities: $nationalities,
            birth_date: $birth_date,
            death_date: $death_date,
            birth_place: $birth_place,
            description: $description,
            wikipedia_url: $wikipedia_url,
            search_text: $search_text,
            created_at: $created_at
        })
        RETURN p
    """

    with db.get_session() as session:
        result = session.run(query,
            id=person_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            full_name=full_name,
            search_text=searchable(full_name, *(person.aliases or [])),      # what `/search` reads
            **{**person.model_dump(), "nationalities": person.nationalities or None,
               "description": person.description or None},      # absent, never ''
        )
        record = result.single()
        if not record:
            raise HTTPException(status_code=500, detail="Failed to create person")
        return dict(record["p"])


@router.get("/")
def list_persons(skip: int = Query(0, ge=0, le=100_000), limit: int = Query(20, ge=1, le=100)):
    query = """
        MATCH (p:Person)
        RETURN p
        SKIP $skip LIMIT $limit
    """
    with db.get_session() as session:
        result = session.run(query, skip=skip, limit=limit)
        # a suppressed person is hidden in every public read (findings item 130)
        return suppressions.guard(session).visible([dict(record["p"]) for record in result])

# ── Catch-all by-id routes, LAST on purpose ──────────────────────────────────
# The {id:path} converter is greedy — it exists because PSC-derived ids carry
# slashes (chpsc:/company/…), which a plain {id} segment can never match (the
# ASGI server decodes %2F before routing). Greedy also means any static route
# registered after these would be shadowed: /kept-separate would parse as an
# person id. Registration order is the guard, so these stay at the bottom of
# the file. The parity test lives in tests/integration/test_slash_ids_it.py.
@router.get("/{person_id:path}", response_model=PersonResponse)
def get_person(person_id: str):
    query = """
        MATCH (p:Person {id: $id})
        RETURN p
    """
    with db.get_session() as session:
        record = session.run(query, id=person_id).single()
        if not record:
            # Follow a merge forwarding address rather than 404 a link that
            # used to work. Only on a miss — a live id is never redirected.
            merged_into = resolve_current_id(session, person_id)
            if merged_into:
                record = session.run(query, id=merged_into).single()
        # a suppressed person answers as one who is not there — the same 404 the
        # profile gives (findings item 130: this route showed the whole record)
        if not record or suppressions.guard(session).node(dict(record["p"]).get("id")):
            raise HTTPException(status_code=404, detail="Person not found")
        return dict(record["p"])
@router.put("/{person_id:path}", response_model=PersonResponse)
def update_person(person_id: str, person: PersonCreate, merge_confirmed: bool = False,
                  _: dict = Depends(require_contributor)):
    """
    Replace a person's editable fields.

    On a person a merge made, an edit that removes or changes a value asks about
    the merge first (findings item 126): it answers 409 with the standing merges
    and whose value each field was — the value may be the other person's, and
    then the fix is the undo (`POST /persons/merge-log/{id}/undo`), not the
    edit. `?merge_confirmed=true` says the merge is right; the edit goes ahead
    and the answer is recorded on the merge.
    """
    from app import merge_undo
    full_name = f"{person.first_name} {person.last_name}"
    values = {**person.model_dump(), "full_name": full_name, "nationalities": person.nationalities or None,
              "description": person.description or None}
    now = merge_undo._sql("SELECT FROM Person WHERE id = :id", {"id": person_id})
    touched = sorted(name for name, value in values.items()
                     if now and not merge_undo._blank(now[0].get(name)) and now[0].get(name) != value
                     and not (merge_undo._blank(value) and merge_undo._blank(now[0].get(name))))
    asked = merge_undo.question(person_id, touched) if touched else []
    if asked and not merge_confirmed:
        raise HTTPException(status_code=409, detail={
            "code": "merged_person",
            "message": "This person was made by a merge. If the value is wrong because the merge is wrong, "
                       "undo the merge instead; otherwise confirm that the merge is right.",
            "fields": touched, "merges": asked})
    query = """
        MATCH (p:Person {id: $id})
        SET p += {
            first_name: $first_name,
            last_name: $last_name,
            full_name: $full_name,
            aliases: $aliases,
            nationalities: $nationalities,
            birth_date: $birth_date,
            death_date: $death_date,
            birth_place: $birth_place,
            description: $description,
            wikipedia_url: $wikipedia_url,
            search_text: $search_text
        }
        RETURN p
    """
    with db.get_session() as session:
        result = session.run(query,
            id=person_id,
            full_name=full_name,
            search_text=searchable(full_name, *(person.aliases or [])),
            **{**person.model_dump(), "nationalities": person.nationalities or None,
               "description": person.description or None},      # absent, never ''
        )
        record = result.single()
        if not record:
            raise HTTPException(status_code=404, detail="Person not found")
        if asked:
            merge_undo.confirm(person_id, "edit", touched)
        if person.death_date or "death_date" in touched:
            end_seats_at_death(person_id)
        return dict(record["p"])
@router.delete("/{person_id:path}")
def delete_person(person_id: str, _: dict = Depends(require_contributor)):
    query = """
        MATCH (p:Person {id: $id})
        DETACH DELETE p
    """
    with db.get_session() as session:
        session.run(query, id=person_id)
    # every row that names this person goes with them — claims, stake history,
    # the merge log's names, flags, the forwarding rows, the portrait, the
    # undo's stored copies (findings items 123 and 129). A suppression stays:
    # it is what keeps the record hidden when the next import writes it again
    from app import node_forget
    return {"message": "Person deleted", "removed": node_forget.forget_node("Person", person_id)}
