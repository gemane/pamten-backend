"""When one Schedule 13D/G takes another's place because a family of filers
signs its reports under several names (findings item 385).

A joint report speaks for every party it names, and the graph keeps one holding
for it: that of whoever files (`app.co_filers`), or a group's for a joint 13D.
Next time another of the parties may file, and a statement replaces only the
same filer's older one: Agios listed Farallon Capital Partners with 0.7 % of
February beside Farallon Capital Management with the family's 9.9 % of August,
NovaGold Exor's 6.0 % of 2024 beside the 7.12 % its own manager Lingotto has
reported for both since. `taken_over` says which report ends which; the writer
ends the holding (`sec_writer.close_reported_by_parent`).

A later report speaks for an older one where

- it names the older one's filer among its parties, or
- it names the party whose line the older one's holding states, or is filed by
  that party: two companies called Seven Fleet report CytomX one after the
  other, each for the same person, and neither names the other;
- the older one's holding states a total of them all, nobody's line, and another
  who signed it files the next, again with one of them: the Gund family's 5.7 %
  of Align was reported by the father until 2024 and by a son since.

Not the two filers' names: the old BlackRock and the new one are two registrants
of one name, and a parent's report ends its subsidiary's by the link between them.
A party with a line of its own beside the report's is no reason either: it may
have left the family and report alone.

Two reports of one day, or one report under two filers, each of whom EDGAR
lists it for: the one that names the other's filer stands, and where both do,
the one filed by the party whose line it states.
"""
from typing import NamedTuple

from app import co_filers, former_names
from app.scraper.group_members import _member_key, _split_member_key
from app.scraper.mapper import normalize_entity_name
from app.scraper.statement_overlaps import accession_of
from app.share_class import of_another_class
from app.voting_groups import JOINT_FILING


class _Party(NamedTuple):
    cik: str | None
    name: tuple[str, ...]


def _words(key: str) -> tuple[str, ...]:
    """A party's name as `group_members` keys it, its words in any order: EDGAR
    writes a person "DOE JANE", the cover "Jane Doe"."""
    return tuple(sorted(key.split()))


def _name(name: str) -> tuple[str, ...]:
    return _words(_split_member_key(_member_key(name, None))[1])


class _Report:
    """One 13D/G holding of the company as the graph keeps it (``edge``): who
    filed it, whom it names, and whose line the holding states."""

    def __init__(self, edge: dict):
        rows = [r for r in co_filers.decode(edge.get("co_filers")) if r.get("name")]
        self.edge = edge
        self.day = str(edge.get("source_date") or "")[:10]
        self.group = edge.get("holder") == "VotingGroup"
        self.cik = edge.get("cik")
        self.own_line = any(r.get("own") for r in co_filers.decode(edge.get("co_filers")))
        # the parties of a voting pact have each a holding of their own beside it (AB InBev)
        self.others = ([_Party(cik, _words(name)) for cik, name in map(_split_member_key, edge.get("member_keys") or [])]
                       if self.group and edge.get("kind") == JOINT_FILING else [_Party(None, _name(r["name"])) for r in rows])
        #: whose line the holding states, beside the filer: a co-filer's own figures are kept where they differ
        self.speakers = {_name(r["name"]) for r in rows if "shares" not in r}
        self.total = self.own_line and not self.speakers

    def filer(self, day: str) -> set[tuple[str, ...]]:
        """The names who files had on ``day``: neither one given up before nor
        one taken after it. (A group's is no party's: "Joint filing · …".)"""
        name, entries = self.edge.get("name"), self.edge.get("former_names")
        other = former_names.ended_keys(entries, name, day) | former_names.taken_after(entries, name, day)
        return {_name(n) for n in (name, *(self.edge.get("aliases") or []), *former_names.names(entries))
                if n and normalize_entity_name(n) not in other}

    def speaks_for(self, older: "_Report") -> bool:
        filer = older.filer(self.day) if self.others else set()
        if any(p.cik == older.cik if p.cik and older.cik else p.name in filer for p in self.others):
            return True
        named, filer = {p.name for p in self.others}, self.filer(older.day)
        if older.total:
            signed = {p.name for p in older.others}
            return bool(signed & filer and signed & named)
        return bool(older.speakers & (named | filer))

    def stands_beside(self, older: "_Report") -> bool:
        """Of two reports of one day that speak for each other: whether this one does."""
        def order(r: _Report) -> tuple:
            return (not r.own_line, len(r.others), r.edge.get("filed_stake_percent") or r.edge.get("stake_percent") or 0,
                    str(r.edge.get("s")))
        return order(self) > order(older)


def _of_other_shares(a: dict, b: dict) -> bool:
    """Whether two holdings are of different shares: of two lettered classes, or
    one of them of a fund's, preferred or debt (`security_kind`) and not both of the same."""
    if a.get("security_kind") or b.get("security_kind"):
        return (a.get("security_kind"), (a.get("share_class") or "").lower()) != (b.get("security_kind"), (b.get("share_class") or "").lower())
    return of_another_class(a.get("share_class"), b.get("share_class"))


def _of_one_statement(a: dict, b: dict) -> bool:
    accession = accession_of(a.get("source_url"))
    return accession is not None and accession == accession_of(b.get("source_url"))


def _takes_the_place(new: _Report, old: _Report) -> bool:
    if new.edge["s"] == old.edge["s"] or new.day < old.day or _of_other_shares(new.edge, old.edge):
        return False
    if new.group and _of_one_statement(new.edge, old.edge):
        return False                 # the filer's own holding beside its group's
    if not new.speaks_for(old):
        return False
    return new.day > old.day or not old.speaks_for(new) or new.stands_beside(old)


def taken_over(edges: list[dict]) -> list[tuple[dict, dict]]:
    """Of the 13D/G holdings of one company (``edges``: open and ended ones, a
    row each with the holder's names), every company's or person's whose report
    a later one speaks for, with the first that does. A later report counts
    also where its own holding has ended since: it did report."""
    reports = [_Report(e) for e in edges]
    out = []
    for old in reports:
        newer = [new for new in reports if _takes_the_place(new, old)]
        if newer:
            out.append((old.edge, min(newer, key=lambda r: (r.day, str(r.edge["s"]))).edge))
    return out
