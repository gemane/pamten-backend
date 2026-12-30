"""
Suppression overlay — a moderator's decision that a scraped edge is wrong and
should not be shown, kept separate from the scraped data so it survives
re-scrapes (Phase-B resolution of a verification flag). Enforced at **read time**:
the read endpoints load the small suppression set and drop matching edges, so a
suppressed relationship never surfaces even if a later import recreates it.

A suppression is keyed by the edge's natural key — the same (from_id, to_id
[, role]) the flags and the importer use.
"""
from functools import cached_property

from app import co_filers, mentions, share_deals, voting_groups
from app.scraper.edge_schema import COUNTED_IN


def load_keys(session) -> set[tuple]:
    """All active suppressions as a set of (target_kind, from_id, to_id, role)
    tuples (role is '' for OWNS). The set is small — a moderator-curated list —
    so one scan per request is cheap."""
    keys: set[tuple] = set()
    for rec in session.run(
        "MATCH (s:Suppression) RETURN s.target_kind AS tk, s.from_id AS f, "
        "s.to_id AS t, s.role AS role"
    ):
        keys.add((rec.get("tk"), rec.get("f"), rec.get("t"), rec.get("role") or ""))
    return keys


def is_suppressed(keys: set[tuple], target_kind: str, from_id, to_id, role: str = "") -> bool:
    return (target_kind, from_id, to_id, role or "") in keys


def load_suppressed_nodes(session) -> set:
    """ids of nodes (Entity/Person) a moderator has suppressed. Such a node is
    hidden everywhere at read time — from search, its own profile, and as a
    related node on other profiles — without being deleted, so un-suppress
    restores it. A 13D filing group over a suppressed company is hidden with
    it: the group is the statement about that company's shares and says so."""
    ids: set = set()
    companies: set = set()
    for rec in session.run(
        "MATCH (s:Suppression) WHERE s.target_kind = 'entity' OR s.target_kind = 'person' "
        "RETURN s.node_id AS nid, s.target_kind AS tk"
    ):
        nid = rec.get("nid")
        if nid:
            ids.add(nid)
            if rec.get("tk") == "entity":
                companies.add(nid)
    return ids | voting_groups.over(companies) if companies else ids


class Guard:
    """Both suppression sets, loaded once for a request — what every public
    read asks before it shows a node or an edge (findings item 130).

    The filter used to be two loads and an `if` written out in each route that
    remembered it; the routes that did not (the plain record reads, the
    timeline, the stake series, the portrait) showed a suppressed person to
    anyone with the id. One object with two questions is harder to half-apply.

    Some texts name a record without its id — the co-filers of a statement, a
    filing group called by its filer, a quoted sentence. No question about an
    id finds them, so every reader hands its finished answer to `clean`.
    """

    def __init__(self, nodes: set, keys: set[tuple]):
        self.nodes, self.keys = nodes, keys

    @cached_property
    def names(self) -> mentions.Names:
        """What the suppressed records are called."""
        return mentions.of_nodes(self.nodes)

    @cached_property
    def _filed(self) -> set[str]:
        """The filing groups a suppressed record files for, by the roster of the
        groups it is a party of: a title may spell it as no record does."""
        return voting_groups.filed_by(self.nodes, self.names)

    def node(self, node_id) -> bool:
        """Is this the id of a suppressed person or company? (A summary's
        `counted_in` is a list of pairs, a holding's the id of a holder.)"""
        return isinstance(node_id, str) and node_id in self.nodes

    def edge(self, target_kind: str, from_id, to_id, role: str = "") -> bool:
        """Is this holding / seat hidden — itself suppressed, or either end?"""
        return (self.node(from_id) or self.node(to_id)
                or is_suppressed(self.keys, target_kind, from_id, to_id, role))

    def visible(self, rows, key="id") -> list:
        """The rows whose node is not suppressed (`key` names the id field)."""
        return [r for r in rows if not self.node(r.get(key))]

    def run(self, line: dict) -> bool:
        """Was this line of the run log about a suppressed record — by its id, or
        by the name that was looked up?"""
        return bool(self.nodes) and (self.node(line.get("entity_id")) or self.names.party(line.get("target")))

    def titled(self, group: dict) -> bool:
        """Is this filing group called by a suppressed record?"""
        filer = voting_groups.filer_of(group) if self.nodes else None
        return bool(filer) and (group.get("id") in self._filed or self.names.party(filer))

    def clean(self, answer):
        """The finished ``answer`` of a public read, changed in place: without the
        list entries about a suppressed record, and without what a text of
        another record says of one. The last step of every reader."""
        if self.nodes:
            self._clean(answer)
        return answer

    def _clean(self, part) -> None:
        if isinstance(part, list):
            part[:] = [item for item in part if not self._about(item)]
            inner = part
        elif isinstance(part, dict):
            self._leave_out(part)
            inner = part.values()
        else:
            return
        for item in inner:
            self._clean(item)

    def _about(self, item) -> bool:
        """Is this entry of a list a suppressed record, or a row about one?"""
        return isinstance(item, dict) and any(
            self.node(i) for i in (item.get("id"), item.get("from_id"), item.get("to_id"),
                                   *(x.get("id") for x in item.values() if isinstance(x, dict))))

    def _leave_out(self, rec: dict) -> None:
        """Take what names a suppressed record out of one record, one edge or one event."""
        if said := rec.get(co_filers.PROP):
            stored = isinstance(said, str)             # one text on the edge, a list once a reader opened it
            left = [r for r in (co_filers.decode(said) if stored else said) if not self.names.party(r.get("name"))]
            if left:
                rec[co_filers.PROP] = co_filers.encode(left) if stored else left
            else:
                del rec[co_filers.PROP]
        if self.titled(rec):
            rec.update({field: text for field, text in voting_groups.without_filer(rec).items() if field in rec})
            rec.pop("search_text", None)
        for field in ("sec_deals", "deals"):           # as the node keeps them, as the timeline tells them
            if rec.get(field):
                rec[field] = [d for d in rec[field] if not self._deal(d)]
        for name, url in (("merger_target_name", "merger_source_url"), ("target_name", "source_url")):
            if self.names.party(rec.get(name)):
                rec[name] = rec[url] = None
        if self.node(rec.get("counted_in")):
            for field in COUNTED_IN:
                rec.pop(field, None)
        for field in ("counted_in_quote", "counted_in_via", "description", "search_text"):
            if self.names.text(rec.get(field)):
                rec[field] = None

    def _deal(self, deal) -> bool:
        said = (share_deals.parse(deal) if isinstance(deal, str) else deal) or {}
        return self.names.party(said.get("other_name"), said.get("other_cik"))


def guard(session) -> Guard:
    return Guard(load_suppressed_nodes(session), load_keys(session))
