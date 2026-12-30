"""Two entries of one person made one: what the entry that goes was connected to
moves to the one that stays, the old id leads to it (`app.merged_ids`), and the
picture before is kept for the undo (`app.merge_undo`).

Every merge of two persons goes through `merge_person_records`: the review
list's, the automatic one after a scrape, and the one a document proves."""
import uuid
from datetime import datetime, timezone

from app import person_keys
from app.best_name import keep_best_name
from app.claims import migrate_claims
from app.database import db
from app.db.anchors import label_or_entity
from app.db.arcadedb import run_sql
from app.merged_ids import record_merge
from app.person_names import _birth_parts, births_compare
from app.roles import end_seats_at_death
from app.scraper.edge_schema import OWNS_PROPS, RELATED_TO_PROPS, ROLE_PROPS
from app.scraper.sources import KNOWN_SOURCES
from app.searchable import searchable


def _merged_birth_country(keep: dict, dup: dict) -> str | None:
    """The kept person's birth country after a merge: it travels with the place.

    Not a field-by-field COALESCE — a kept birthplace without a country must
    not take the country of the duplicate's OTHER birthplace.
    """
    place = keep.get("birth_place") or dup.get("birth_place")
    for node in (keep, dup):
        if node.get("birth_place") == place and node.get("birth_country"):
            return node["birth_country"]
    return None


def _earliest_birth(keep_id: str, dup_id: str) -> str | None:
    """When the merged person entered the graph: the earlier `created_at` of
    the two, read through SQL (Cypher returns a datetime-looking string
    coerced — see app.created_at.earliest) and decided in Python."""
    from app.created_at import earliest
    rows = run_sql("SELECT id, created_at FROM Person WHERE id IN :ids", {"ids": [keep_id, dup_id]})
    return earliest(*(r.get("created_at") for r in rows))


def merge_person_records(keep: str, dup: str, reason: str | None = None, evidence_url: str | None = None) -> str:
    """
    Fold person `dup` into person `keep` (see merge_persons). Raises ValueError if
    the ids are equal or either node is missing — callers map that to HTTP status.

    Returns the id the kept person lives under afterwards. A merge is a way of
    learning a hard id — the Wikidata person takes the SEC twin's CIK — and
    the survivor is re-keyed like any node that learns one
    (`node_ids.key_on_learning`, as the entity merge has done since
    2026-10-30): `wd:Q912811` that absorbs `sec:0001195071` becomes
    `sec:0001195071`. Until 2026-11-04 the survivor kept its `wd:` id, while the
    same person met under the same spelling (`_upsert_person_by_name`, which
    stamps the CIK and re-keys) became `sec:` — 90 `wd:` and 36 `sec:` persons
    with both ids on dev, by spelling alone (findings item 39). The twin's
    forwarding row `sec:…→wd:…` is deleted by the rename (its old id is live
    again) and `wd:…→sec:…` written, so every old link resolves in one hop.

    `reason` is why: the scan's own line for an automatic merge ("same
    name/alias …, same birth month"), "manual" for one a person asked for. The
    log kept none until findings item 122, so the merges that rest on a birth
    month alone could not be listed afterwards. `evidence_url` is the document
    that shows the two to be one, where one does (`scraper.person_proof`).

    The name is `keep`'s — but of two entries the SEC's filings wrote, merged
    without anybody's choice (a `reason`), the better grounded name stands
    whichever entry is kept, by the rule the filings' writer has for two names
    of one person (`app.best_name`, findings item 399): EDGAR's record turned
    on a guess, "Domit Patrick Slim", against the "Patrick Slim Domit" the
    family's Schedule 13D types.
    """
    if keep == dup:
        raise ValueError("keep_id and dup_id must differ")

    # The FIFTH edge-recreate block. The audit behind the edge-schema work found
    # four (all in maintenance.py) and missed this one, so it kept its own list
    # of 11 of the 25 OWNS properties — silently dropping the share counts, the
    # PSC interest fields, `stale`, `shortcut` and the ultimate-parent dates from
    # every person merge. Now that the post-scrape auto-dedup actually reaches
    # its duplicates, this path runs often. It reads the schema, like the others.
    BIO_COALESCE = ["wikidata_id", "sec_cik", "birth_date", "death_date", "birth_place", "wikipedia_url",
                    "image_url"]

    with db.get_session() as session:
        keep_rec = session.run("MATCH (p:Person {id:$id}) RETURN p", id=keep).single()
        if not keep_rec:
            raise ValueError("Person to keep not found")
        keep_node = dict(keep_rec["p"])
        dup_rec = session.run("MATCH (p:Person {id:$id}) RETURN p", id=dup).single()
        if not dup_rec:
            raise ValueError("Duplicate person not found")
        dup_node = dict(dup_rec["p"])

        # The undo's pictures (findings item 123): both persons as they are
        # BEFORE anything is written; the survivor is added at the end.
        from app import merge_undo
        snapshot_id = str(uuid.uuid4())
        before_keep, before_dup = merge_undo.picture(keep), merge_undo.picture(dup)

        # The duplicate's name is an alias of the kept person (e.g. SEC's
        # "Page Lawrence" becomes an alias of "Larry Page"), so it's still
        # findable. Union: kept aliases + dup's full_name + dup's aliases,
        # dropping the kept person's own name and case-insensitive dupes.
        keep_full = (keep_node.get("full_name") or "").strip()
        alias_union: list[str] = []
        seen_alias = {keep_full.lower()}
        for a in (keep_node.get("aliases") or []) + [dup_node.get("full_name")] + (dup_node.get("aliases") or []):
            a = (a or "").strip()
            if a and a.lower() not in seen_alias:
                seen_alias.add(a.lower())
                alias_union.append(a)

        # Read the duplicate's edges into Python, then write them onto the kept
        # person with bound $params. We deliberately avoid Cypher that reads a
        # second edge/node's properties (properties(r), COALESCE(a.x, b.x)) — that
        # silently misbehaves on the production ArcadeDB version. Only proven
        # patterns are used: plain CREATE/MERGE with $params, SET x=$param, and
        # COALESCE(existing, $param).
        def _edges(rel: str, props: list[str], out: bool) -> list[dict]:
            # the duplicate stands first: a pattern starts at the node written first (app.db.anchors)
            pat = f"(dup:Person {{id:$dup}}){'-' if out else '<-'}[r:{rel}]{'->' if out else '-'}(x)"
            cols = ", ".join(f"r.{p} AS {p}" for p in props)
            q = f"MATCH {pat} RETURN x.id AS target, labels(x)[0] AS label{',' if cols else ''} {cols}"
            return [{**{p: rec.get(p) for p in props}, "target": rec.get("target"), "label": label_or_entity(rec.get("label"))}
                    for rec in session.run(q, dup=dup)]

        # OWNS and HAS_ROLE → the merges' shared rule (maintenance._carry_edge):
        # an ended period is carried as its own edge, an open one folded into
        # the kept person's open edge with the earliest start. The MERGE …
        # SET COALESCE this replaces matched ANY edge of the pair — a dup's
        # ended holding folded into keep's current one and closed it.
        from app.scraper.maintenance import _carry_edge
        for e in _edges("OWNS", OWNS_PROPS, out=True):
            _carry_edge("OWNS", OWNS_PROPS, "(a:Person {id: $k})", "(t:Entity {id: $tid})",
                        {"k": keep, "tid": e["target"]}, e)
        for e in _edges("HAS_ROLE", ROLE_PROPS, out=True):
            _carry_edge("HAS_ROLE", ROLE_PROPS, "(a:Person {id: $k})", "(t:Entity {id: $tid})",
                        {"k": keep, "tid": e["target"]}, e)

        # RELATED_TO (both directions) → fold onto keep's edge. This is how a
        # merged person keeps their voting-group membership.
        rel_set = ", ".join(f"nr.{p} = COALESCE(nr.{p}, ${p})" for p in RELATED_TO_PROPS)
        for out in (True, False):
            pattern = ("MERGE (keep)-[nr:RELATED_TO]->(x)" if out
                       else "MERGE (x)-[nr:RELATED_TO]->(keep)")
            for e in _edges("RELATED_TO", list(RELATED_TO_PROPS), out=out):
                session.run(
                    f"MATCH (keep:Person {{id:$keep}}), (x:{e['label']} {{id:$target}}) {pattern} "
                    f"SET {rel_set}",
                    keep=keep, target=e["target"],
                    **{p: e[p] for p in RELATED_TO_PROPS})

        # Membership of a 13D filing group (MEMBER_OF, 2026-10-26) — the
        # merges' shared helper, one edge per group.
        from app.scraper.maintenance import _migrate_membership
        _migrate_membership(dup, keep, "Person")

        # asked for by name: a node read whole does not carry them (database.PRIVATE_PROPERTIES)
        match_keys = [r.get("keys") for r in session.run(
            "MATCH (p:Person) WHERE p.id = $keep OR p.id = $dup RETURN p.match_keys AS keys", keep=keep, dup=dup)]
        # Backfill blank bio fields on the kept person from the duplicate's values.
        bio_set = ", ".join(f"keep.{p} = COALESCE(keep.{p}, ${p})" for p in BIO_COALESCE)
        session.run(f"""
            MATCH (keep:Person {{id:$keep}})
            SET {bio_set},
                keep.description   = CASE WHEN COALESCE(keep.description, '') = '' THEN $description ELSE keep.description END,
                keep.aliases       = $alias,
                keep.search_text   = $search_text,
                keep.nationalities = CASE WHEN size(COALESCE(keep.nationalities, [])) > 0 THEN keep.nationalities ELSE $nationalities END,
                keep.match_keys    = $match_keys,
                keep.birth_country = $birth_country,
                keep.created_at    = $created_at
        """, keep=keep,
             birth_country=_merged_birth_country(keep_node, dup_node),
             created_at=_earliest_birth(keep, dup),
             description=dup_node.get("description") or None,   # absent, never ''
             alias=alias_union,
             # the search reads this field, not the list: 'Noriega' found nobody
             # while an alias held it (findings item 428)
             search_text=searchable(keep_full, *alias_union),
             nationalities=dup_node.get("nationalities") or None,   # absent, never []
             # the merged person is every entry it was made of (app/person_keys.py)
             match_keys=person_keys.union(*match_keys),
             **{p: dup_node.get(p) for p in BIO_COALESCE})

        # The two dates are one birth date told at two precisions (the register's
        # month, Wikidata's day or year): the person keeps the fuller one,
        # whichever node carried it (findings items 122 and 372).
        kept_birth, dup_birth = keep_node.get("birth_date"), dup_node.get("birth_date")
        if (births_compare(kept_birth, dup_birth) != "different"
                and len(_birth_parts(dup_birth)) > len(_birth_parts(kept_birth))):
            session.run("MATCH (keep:Person {id:$keep}) SET keep.birth_date = $birth", keep=keep, birth=dup_birth)

        # after the bio fields: a person who has a Wikidata item by now shows its label
        if reason and dup_node.get("source_id") == KNOWN_SOURCES["sec_edgar"]["id"]:
            keep_best_name(session, keep, dup_node.get("full_name"), dup_node.get("name_basis"))

        # Record the merge (deduped on keep + merged-name; repeated auto-merges of
        # a re-scraped node bump `count`/`at` instead of piling up rows).
        dup_full = (dup_node.get("full_name") or "").strip()
        session.run(
            "MERGE (ml:MergeLog {keep_id:$keep, dup_name:$dup_name}) "
            "SET ml.id = COALESCE(ml.id, $id), ml.kind = 'person', "
            "    ml.keep_name = $keep_name, ml.dup_id = $dup_id, ml.reason = $reason, ml.evidence_url = $evidence_url, "
            "    ml.snapshot_id = $snapshot_id, ml.undone_at = null, "
            "    ml.at = $at, ml.count = COALESCE(ml.count, 0) + 1",
            keep=keep, dup_name=dup_full, keep_name=keep_full, dup_id=dup, reason=reason or "manual",
            evidence_url=evidence_url,
            snapshot_id=snapshot_id,
            id=str(uuid.uuid4()), at=datetime.now(timezone.utc).isoformat())

        # Forwarding address BEFORE the delete: the dup's id may be in a shared
        # link, a client cache, or a federation peer's copy of our data.
        record_merge(session, old_id=dup, new_id=keep, kind="Person")

        # Re-key the duplicate's claims onto the survivor. claim_key hashes
        # (kind|from|to|source), so the rows do not follow the edges by
        # themselves: left alone they point at a deleted node and the
        # survivor's Sources panel loses that evidence. The entity merge paths
        # have done this since the claims work; this one was missed, and six
        # claims were stranded the first time the fixed auto-dedup ran.
        migrate_claims(dup, keep)

        session.run("MATCH (dup:Person {id:$dup}) DETACH DELETE dup", dup=dup)

        # … and a Wikidata-written survivor that took its twin's CIK is the
        # register's now (findings item 279): the name stays the item's label
        from app.scraper.sources import register_is_the_source
        register_is_the_source(session, keep)

        from app.node_ids import key_on_learning
        survivor = key_on_learning(session, "Person", keep)
        if before_keep and before_dup:
            merge_undo.record(snapshot_id, before_keep, before_dup, survivor, reason or "manual")
        # one entry may have brought the date of death and the other an open seat
        # (findings item 449). After the picture: this end is worked out, not merged
        end_seats_at_death(survivor)
        return survivor
