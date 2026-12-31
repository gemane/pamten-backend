"""
What a deleted node leaves behind, removed with it (findings item 129).

`DETACH DELETE` takes a node and its edges. Everything else that names the node
does so by its **id**, in a row no edge holds — the claims the sources made
about it, its stake history, its industry codes, the forwarding addresses of
the ids it had before, the merge log (which keeps both names in plain text),
the flags raised on it with their free-text notes, the pins — and, outside the
database, its portrait or logo in the object store. Until this module the two
delete routes left all of it: a deleted person was still described, row by
row, in a database that no longer showed them.

A **person's name** stands in a few more places without the id: among the
co-filers of a statement, in the title and the roster of a 13D filing group, in
a sentence quoted under another holding, in the run log, and in what was typed
into the search. `delete_node` takes it out of them while the node can still
say what the person is called. A mention that is word for word the name of
another record tied to the same company or group (a namesake, a trust with a
node of its own) is that record's and stays. So does a company's name where
another record's filing states it; the filing groups that report a holding of
a deleted company go with it.

**Suppressions are kept, on purpose.** A delete does not last — the next import
writes a record with a register id again — and the suppression is the only
thing that keeps it from showing. Deleting it with the node would un-hide the
record on its return.

Every id looked up here is indexed (`app.db.schema`), so each of those
statements is a lookup, not a scan, at the size of a full import too. The rows
that hold a name in a text are read through once: the SEC's statements with
co-filers, the filing groups, the run log and the searches, none of which grows
with an import.
"""
import logging

from app import co_filers, mentions, voting_groups
from app.db.anchors import edges_sql
from app.scraper.edge_schema import COUNTED_IN
from app.scraper.group_members import _split_member_key
from app.searchable import searchable

log = logging.getLogger(__name__)

#: rows that name a node by id and go with it: (type, the columns that hold the id)
ROWS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Claim",        ("from_id", "to_id")),
    ("StakeHistory", ("from_id", "to_id")),
    ("IndustryCode", ("entity_id",)),
    ("Flag",         ("node_id", "from_id", "to_id")),
    ("Pin",          ("from_id", "to_id")),
    ("MergeLog",     ("keep_id", "dup_id")),
)

#: what the media store calls the two kinds
_MEDIA_KIND = {"Entity": "entity", "Person": "person"}

#: what the run log says instead of a deleted person's name
DELETED = "(deleted)"
#: rows that are what somebody typed or looked up, and go with the name: (type, the column that holds it)
TYPED: tuple[tuple[str, str], ...] = (("SearchDemand", "query"), ("SearchWeek", "query"), ("ScrapeMiss", "key"))


def _sql(command: str, params: dict | None = None) -> list[dict]:
    from app.db.arcadedb import run_sql
    return run_sql(command, params or {}) or []


def _count(rows) -> int:
    """The row count an ArcadeDB DELETE / UPDATE reports (`[{"count": n}]`)."""
    return sum(int(r.get("count") or 0) for r in rows or [] if isinstance(r, dict))


def earlier_ids(node_id: str) -> list[str]:
    """The ids that forward to this node: the losers of the merges it survived
    and the id it had before it learned a register's. The merge log still
    names a merge by them (it is written before a later re-keying)."""
    return sorted({r["old_id"] for r in _sql("SELECT old_id FROM MergedId WHERE new_id = :id", {"id": node_id})
                   if r.get("old_id")})


def forget_node(label: str, node_id: str) -> dict:
    """Remove every stored row that names ``node_id`` — call it after the node
    itself is deleted. Returns what went, by type. Safe to repeat: a second
    call finds nothing."""
    from app import media, merge_undo
    from app.merged_ids import invalidate_forwarding_cache

    if not node_id:
        return {}
    ids = [node_id, *earlier_ids(node_id)]
    removed: dict[str, int] = {}
    for table, cols in ROWS:
        n = 0
        for col in cols:
            for i in ids:
                n += _count(_sql(f"DELETE FROM {table} WHERE {col} = :id", {"id": i}))
        removed[table] = n
    # the undo's stored copies of a merge this node was part of
    removed["MergeSnapshot"] = sum(merge_undo.forget(i) for i in ids)
    # the run log keeps its line (what was scraped, when), not the link to a node that is gone
    removed["ScrapeRun"] = _count(_sql("UPDATE ScrapeRun REMOVE entity_id WHERE entity_id = :id", {"id": node_id}))
    # last: the forwarding addresses, which the lines above read
    removed["MergedId"] = (_count(_sql("DELETE FROM MergedId WHERE new_id = :id", {"id": node_id}))
                           + _count(_sql("DELETE FROM MergedId WHERE old_id = :id", {"id": node_id})))
    invalidate_forwarding_cache()
    kind = _MEDIA_KIND.get(label)
    if kind:
        for i in ids:
            try:
                media.forget(kind, i)
            except Exception as exc:  # noqa: BLE001 - the rows are gone; a store outage must not undo that
                log.warning("stored image of %s %s not removed: %s", kind, i, exc)
    return removed


def delete_node(label: str, node_id: str) -> dict:
    """Delete a person or a company: the node with its edges, every row that
    names it by id (`forget_node`), and a person's name wherever another record
    states it. Returns what went, by type. The name goes first, so that a delete
    which broke off can be repeated: the node still says what to look for."""
    names = mentions.of_nodes([node_id]) if label == "Person" else mentions.Names()
    removed = {"counted_in": _forget_marks(label, node_id, names)}
    if label == "Person":
        tied = {row["id"] for row in _sql("SELECT id FROM (SELECT expand(out('OWNS', 'HAS_ROLE', 'MEMBER_OF')) "
                                          "FROM Person WHERE id = :id)", {"id": node_id})}
        removed |= {"co_filers": _forget_co_filer(node_id, names, tied), "VotingGroup": _forget_party(node_id, names, tied),
                    **_forget_typed(node_id, names)}
    else:
        over = voting_groups.over([node_id])
        for group in over:
            _delete("VotingGroup", group)
        removed["VotingGroup"] = len(over)
    return removed | _delete(label, node_id)


def _delete(label: str, node_id: str) -> dict:
    from app.db.arcadedb import run_command
    run_command(f"MATCH (n:{label} {{id: $id}}) DETACH DELETE n", {"id": node_id})
    return forget_node(label, node_id)


def _means(names: mentions.Names, others: mentions.Names, name: str | None, cik=None, tied: bool = False) -> bool:
    """Is a mention the deleted person (``names``) rather than one of the
    ``others`` beside it? A number says whose it is. A name that is word for
    word another record's is that one's, unless it is the person's own just as
    well and they are ``tied`` to the place too: then nobody can tell, and it goes."""
    if names.number(cik) or others.number(cik):
        return names.number(cik)
    return names.party(name) and (not others.called(name) or tied and names.called(name))


def _beside(node_id: str, tie: str, label: str, of: str) -> mentions.Names:
    """What the other records tied to a company or a group are called."""
    columns = ", ".join(dict.fromkeys(mentions.PERSON_COLUMNS + mentions.COMPANY_COLUMNS))
    return mentions.of_rows(_sql(f"SELECT {columns} FROM (SELECT expand(in({tie})) FROM {label} WHERE id = :of) "
                                 "WHERE id <> :id", {"of": of, "id": node_id}))


def _forget_marks(label: str, node_id: str, names: mentions.Names) -> int:
    """The holdings beside this one that a filing counts in it: the mark names
    the holder by id and quotes the filing (`edge_schema.COUNTED_IN`). Of a mark
    about somebody else only a quote that names the person goes."""
    tied = f"SELECT expand(out('OWNS', 'HAS_ROLE')) FROM {label} WHERE id = :id"
    marked = {edge["rid"]: edge for edge in _sql(
        "SELECT @rid AS rid, counted_in, counted_in_quote, counted_in_via "
        f"FROM (SELECT expand(inE('OWNS')) FROM ({tied})) WHERE counted_in IS NOT NULL", {"id": node_id})}
    changed = 0
    for rid, edge in marked.items():
        gone = COUNTED_IN if edge["counted_in"] == node_id else [
            k for k in ("counted_in_quote", "counted_in_via") if names.text(edge.get(k))]
        if gone:
            _sql(f"UPDATE {rid} SET " + ", ".join(f"{k} = :{k}" for k in gone), dict.fromkeys(gone))
            changed += 1
    return changed


def _forget_co_filer(node_id: str, names: mentions.Names, tied: set[str]) -> int:
    """The statements a person is a co-filer of: without them, the claim and the
    holding that shows it."""
    changed = 0
    for claim in _sql("SELECT @rid AS rid, from_id, to_id, co_filers FROM Claim "
                      "WHERE source_id = 'sec-edgar' AND co_filers IS NOT NULL"):
        said = co_filers.decode(claim["co_filers"])
        if not any(names.party(who.get("name")) for who in said):
            continue
        others = _beside(node_id, "'OWNS', 'HAS_ROLE'", "Entity", claim["to_id"])
        left = [who for who in said if not _means(names, others, who.get("name"), tied=claim["to_id"] in tied)]
        if len(left) == len(said):
            continue
        changed += 1
        for row in (claim, *_sql(f"SELECT @rid AS rid FROM {edges_sql('OWNS', 'in')} "
                                 "WHERE @out.id = :holder AND co_filers IS NOT NULL",
                                 {"id": claim["to_id"], "holder": claim["from_id"]})):
            if left:
                _sql(f"UPDATE {row['rid']} SET co_filers = :left", {"left": co_filers.encode(left)})
            else:
                _sql(f"UPDATE {row['rid']} REMOVE co_filers")
    return changed


def _forget_party(node_id: str, names: mentions.Names, tied: set[str]) -> int:
    """The filing groups a person is a party of: out of the roster, and out of
    the title where they file for it. A group with no other party goes."""
    changed = 0
    for group in _sql("SELECT @rid AS rid, id, name, description, member_keys FROM VotingGroup"):
        roster = [(key, *_split_member_key(key)) for key in group.get("member_keys") or []]
        filer = voting_groups.filer_of(group)
        if not names.party(filer) and not any(names.party(name, cik) for _, cik, name in roster):
            continue
        others, party = _beside(node_id, "'MEMBER_OF'", "VotingGroup", group["id"]), group["id"] in tied
        theirs = [key for key, cik, name in roster if _means(names, others, name, cik, party)]
        titled = bool(filer) and (_means(names, others, filer, tied=party) or bool(theirs) and theirs[0] == roster[0][0])
        if not theirs and not titled:
            continue
        changed += 1
        if len(theirs) == len(roster) > 0:
            _delete("VotingGroup", group["id"])
            continue
        now: dict = {"member_keys": [key for key, *_ in roster if key not in theirs]}
        if titled:
            now |= voting_groups.without_filer(group)
            held = _sql(f"SELECT @in.name AS name FROM {edges_sql('OWNS', 'out', 'VotingGroup')}", {"id": group["id"]})
            now["search_text"] = searchable(now["name"], *(row["name"] for row in held))
        _sql(f"UPDATE {group['rid']} SET " + ", ".join(f"{k} = :{k}" for k in now), now)
    return changed


def _forget_typed(node_id: str, names: mentions.Names) -> dict:
    """What was looked up under a person's name. The run log keeps its line
    without it, a count of searches for the name goes."""
    runs = 0
    for run in _sql("SELECT @rid AS rid, target, entity_id FROM ScrapeRun"):
        about = run.get("entity_id")                   # a line about somebody called the same keeps the name
        if about == node_id or names.party(run.get("target")) and _means(
                names, mentions.of_nodes([about] if about else []), run["target"]):
            _sql(f"UPDATE {run['rid']} SET target = :gone", {"gone": DELETED})
            runs += 1
    changed = {"ScrapeRun.target": runs}
    for table, column in TYPED:
        found = [row["rid"] for row in _sql(f"SELECT @rid AS rid, {column} AS text FROM {table}")
                 if names.party((row.get("text") or "").partition("|")[0])]      # a key is "name|country"
        for rid in found:
            _sql(f"DELETE FROM {rid}")
        changed[table] = len(found)
    return changed
