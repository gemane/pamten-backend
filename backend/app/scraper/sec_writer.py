"""
The SEC-specific write layer: 13D/G/13F/Form-4 edge upserts and the voting-group
model (a filing group as its own node, roster-matched across amendments).

Moved out of runner.py in the module split the multi-scraper refactor deferred:
runner keeps orchestration, graph_writer the shared write layer, and this module
everything whose semantics come from the SEC's forms. A caller imports a name
from here, where it is defined — runner passes none of them on.
"""
import logging
import re
import uuid
from collections.abc import Collection
from datetime import datetime, timezone
from typing import NamedTuple

from app import voting_groups
from app.roles import canonical_role, combined_start, end_seats_at_death, is_founder_role
from app.co_filers import encode as co_filers_text
from app.accession import accession_of
from app.claims import KIND_OWNS, KIND_ROLE, claims_for, close_role_claim, filing_family, record_claim
from app.database import db
from app.db.anchors import edges_sql, label_or_entity
from app.db.edge_filters import has_ended, not_ended, today
from app.searchable import searchable
from app.scraper.edge_schema import (COMPANY_SHARE, COUNTED_IN, HELD, MERGER_ESTIMATE, OTHER_CLASSES, OWN_LIST, OWNS_PROPS,
                                     PASSED_TO_ESTATE, READ_FIELD, STALE_CLEAR, STALE_CLEAR_CYPHER, STALE_CLEAR_SQL,
                                     edge_create_clause, is_table_filing, owns_props)
from app.scraper.graph_writer import _now_iso, _record_edge_parties, _same_seat, _take_over_if_more_credible
from app.scraper.group_members import _member_key, _same_member, _split_member_key
from app.scraper.joint_reports import taken_over
from app.scraper.mapper import coherent_ownership_type, normalize_cik
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE, gives_up, named_offices
from app.scraper.owns_merge import ANSWER_FIELDS, SINCE_FIELDS, combine_since, outranks
from app.share_class import _class_key, of_another_class
from app.stake_history import settle_ended, settle_pair

log = logging.getLogger(__name__)

#: A filing group is not a legal person: it holds no LEI, has no country, and
#: cannot be geocoded or deduplicated like a company. Since 2026-10-26 it is
#: its own vertex type, `VotingGroup`, so nothing that assumes an Entity is a
#: legal organisation has to filter it out (eight queries did; the rest
#: forgot). `type` on the node is the API's node kind — what the client draws
#: and labels by — and reads `voting_group` on every VotingGroup.
VOTING_GROUP_TYPE = "voting_group"


def _is_control_filing(form_type: str | None) -> bool:
    """Schedule 13D — filed with control intent — as opposed to a passive 13G.

    The distinction decides whether a set of co-filers is a governance bloc or
    an asset manager's internal plumbing. Verified on Embraer: Morgan Stanley and
    Brandes file 13G there while AB InBev's families file 13D.
    """
    return "13D" in (form_type or "").upper()

#: Two rosters are the same group when they share this much. Overlap, not
#: equality, because both extremes are wrong: keying on the filer breaks as soon
#: as a different member submits the next amendment, and keying on the exact set
#: orphans the node the moment one party joins or leaves a continuing agreement.
_GROUP_MATCH_MIN_SHARED = 2
_GROUP_MATCH_MIN_RATIO = 0.5


def _roster_overlap(a: list, b: list) -> int:
    """How many parties two rosters share."""
    unmatched = list(b)
    shared = 0
    for m in a:
        for i, other in enumerate(unmatched):
            if _same_member(m, other):
                shared += 1
                unmatched.pop(i)
                break
    return shared


def _rosters_match(a: list, b: list) -> bool:
    if not a or not b:
        return False
    shared = _roster_overlap(a, b)
    smaller = min(len(a), len(b))
    return shared >= _GROUP_MATCH_MIN_SHARED and shared / smaller >= _GROUP_MATCH_MIN_RATIO


class GroupStatement(NamedTuple):
    """One statement of a 13D filing group, by what tells which schedule it is of."""
    day: str                           # filed on
    roster: list[str]                  # its parties' keys, who files it first
    continues: Collection[str] = ()    # the filing days of the statements it says it continues
    amendment_no: int | None = None    # its number among the schedule's amendments


def are_two_schedules(one: GroupStatement, other: GroupStatement) -> bool:
    """Whether two statements are of two schedules, though half their parties are
    the same or one names the day of the other (findings item 394): neither's
    filer signs the other, and both were filed on one day, or the later one's
    number does not go on.

    A family's members each open a schedule of their own and sign with the same
    companies. At Mechel Igor V. Zyuzin's No. 54 and Ksenia I. Zyuzina's No. 26
    were filed on one day, with four companies in both, half of who signs the
    second: as one group, whichever was read last stood for the two."""
    if not (one.day and other.day) or _roster_overlap(one.roster[:1], other.roster) or _roster_overlap(other.roster[:1], one.roster):
        return False
    older, later = sorted((one, other), key=lambda s: s.day)
    return older.day == later.day or (None not in (older.amendment_no, later.amendment_no) and older.amendment_no >= later.amendment_no)


def is_continued_by(statement: GroupStatement, later: GroupStatement) -> bool:
    """Whether ``later`` is a later statement of the Schedule 13D ``statement``
    is of, where their rosters do not show it.

    A group is one Schedule 13D and its amendments, whoever files them. An
    amendment bears a number and names the statements it continues by their
    filing days (`sec_13dg_text.continued_days`). ``later`` is one when the
    two share a party and

    - it names the day ``statement`` was filed (findings item 335). Bio-Rad's
      Amendment No. 6 was Alice N. Schwartz's with her trust; she died, and
      No. 9 is Norman D. Schwartz's with the trusts he now is trustee of: one
      party shared of two, and the same block stood under two groups.
      Symbotic's No. 3 was Janet L. Cohen's, No. 4 is her co-trustee David A.
      Ladensohn's. Or
    - both go back to the same original schedule, the oldest day each names,
      and who files ``later`` is a party of ``statement`` (item 383). Mid Penn
      Bancorp's No. 5 was Susan D. Hudson's, with Philip A. Norcross and two
      companies; No. 6 is his, with two others, and names no amendment, only
      the schedule of November 2024.

    A party shared, because the days are read from prose and one of another
    kind in the passage must not join two schedules. Who files the later one,
    because two of a family may open a schedule each on one day, with a company
    in both: Ksenia I. and Kirill I. Zyuzin's at Mechel. And a number that does
    not go on is another schedule's, whatever day is named: Igor V. Zyuzin's
    No. 29 and Ksenia's No. 1 were filed on the day her No. 2 names."""
    if (later.day and statement.day > later.day) or not _roster_overlap(statement.roster, later.roster) or are_two_schedules(statement, later):
        return False
    numbered = statement.amendment_no is not None and later.amendment_no is not None
    if numbered and statement.amendment_no >= later.amendment_no:
        return False
    if statement.day and statement.day in later.continues:
        return True
    return (numbered and bool(statement.continues and later.continues)
            and min(statement.continues) == min(later.continues)
            and bool(_roster_overlap(later.roster[:1], statement.roster)))


def _group_of_roster(session, subject_id: str, roster: list, file_date: str | None = None,
                     continues: list | None = None, share_class: str | None = None,
                     amendment_no: int | None = None) -> tuple[str | None, str | None]:
    """(id, day) of the group over ``subject_id`` that ``roster`` is — the one
    sharing the most parties among those whose rosters match — and the filing
    day of the newest statement its holding carries; (None, None) for none.

    A group is told by its parties and the shares it reports on: one whose
    newest statement is about another class than ``share_class``, the title on
    the statement's cover, is not it, whoever files (findings item 358). A
    family with two classes files one Schedule 13D for each: Bio-Rad's for
    Class A by two parties, for Class B, 97.2 % of it, by the same two and two
    more. Told by the roster alone, one replaced the other.

    Nor is it a group whose roster matches and whose schedule is another
    (`are_two_schedules`). Where no roster matches, the group is found by its
    SCHEDULE (`is_continued_by`): the statement on hand is the next one of the
    statement a group's holding carries, or an older one of it."""
    best, best_shared, carried, held = None, 0, {}, {}
    # a group with an ended holding beside the open one speaks by the newer, which comes last
    for row in sorted(session.run(
            """MATCH (g:VotingGroup)-[r:OWNS]->(s:Entity {id: $sid})
               RETURN g.id AS id, g.member_keys AS roster, g.continued_days AS chain, g.amendment_no AS number,
                      r.source_date AS day, r.share_class AS held""", sid=subject_id), key=lambda r: str(r.get("day") or "")):
        gid = row["id"]
        carried[gid] = GroupStatement(str(row.get("day") or "")[:10], row["roster"] or [], row.get("chain") or [], row.get("number"))
        held[gid] = row.get("held")
    newest_first = sorted((g for g in carried if not of_another_class(share_class, held[g])),
                          key=lambda g: carried[g].day, reverse=True)
    mine = GroupStatement(str(file_date or "")[:10], roster, continues or [], amendment_no)
    for gid in newest_first:
        if _rosters_match(roster, carried[gid].roster) and not are_two_schedules(carried[gid], mine):
            shared = _roster_overlap(roster, carried[gid].roster)
            if shared > best_shared:
                best, best_shared = gid, shared
    if not best:
        best = next((g for g in newest_first if is_continued_by(carried[g], mine) or is_continued_by(mine, carried[g])), None)
    return best, (carried[best].day or None) if best else None


def newer_group_of(subject_id: str, roster: list, file_date: str | None, share_class: str | None = None,
                   continues: list | None = None, amendment_no: int | None = None) -> tuple[str, str] | None:
    """(id, day) of the roster's group when the statement it already carries is
    NEWER than a filing of ``file_date`` — which is then not the group's word:
    its roster, name and holding stay the newer statement's (findings item
    304), and the filing's parties are written as the members they were on
    its day (`_settle_group_membership`, item 339). Else None.

    A group is found by its roster, not by a filer, and one family files under
    more than one CIK. W. R. Berkley's holders: the 13D/A of 2026-07-21 is
    indexed under William R. Berkley Jr. and names "Estate of William R.
    Berkley"; the one of 2026-03-05 under William R. Berkley, who was alive.
    The table pass wrote July's (filed since the proxy) and then March's
    (filed in the year before it — every such statement since item 296, and a
    group has no CIK to be "already held" by): the same group, so March's
    roster replaced July's, the estate left, the dead man joined, and the
    holding was dated March. A filing is the group's word only while none
    newer is."""
    if not file_date:
        return None
    with db.get_session() as session:
        # … or by its schedule: the group's own statement is a later one of it (items 335, 383)
        gid, day = _group_of_roster(session, subject_id, roster, file_date, continues, share_class, amendment_no)
    return (gid, day) if gid and day and day > str(file_date)[:10] else None


def _upsert_voting_group(subject_id: str, subject_name: str, roster: list,
                         source_id: str, kind: str = voting_groups.VOTING_PACT, filer: str | None = None,
                         continues: list | None = None, share_class: str | None = None,
                         file_date: str | None = None, amendment_no: int | None = None) -> str:
    """The node standing for a 13D filing group, found by its roster — or by
    its schedule, where the lead filer and the roster changed (``continues``,
    the filing days of the statements this one says it continues, and
    ``amendment_no``, its own number: `is_continued_by`, findings items 335 and
    383) — among the groups that report on the same shares (``share_class``, the
    title on the cover, item 358).

    Deliberately not routed through `_upsert_entity_by_name`: that resolves on
    `name_normalized`, so two groups whose names normalise alike would silently
    become one. Identity here is the set of parties, matched by overlap against
    the groups already pointing at this same subject.
    """
    now = _now_iso()
    with db.get_session() as session:
        best = _group_of_roster(session, subject_id, roster, file_date, continues, share_class, amendment_no)[0]
        # the statements this one continues, by their filing days, and its
        # number: what an older statement of the schedule, read later, is
        # known by (items 335, 383)
        chain = sorted({str(d)[:10] for d in continues or []})

        # what the group is called and described as (`app.voting_groups`)
        said = voting_groups.texts(len(roster), kind, filer, subject_name)
        # Searchable by the company too — "anheuser voting" should find it, and
        # a bare "Voting group · 9 parties" in a result list says nothing about
        # whose shares are involved.
        search_text = searchable(said["name"], subject_name)

        if best:
            # Same agreement, new roster: parties join and leave, and the node
            # should follow rather than fork. The name follows the count, the
            # description the kind.
            session.run("""MATCH (g:VotingGroup {id: $id})
                           SET g.member_keys = $roster, g.name = $name,
                               g.name_normalized = $norm, g.search_text = $stext,
                               g.kind = $kind, g.description = $desc,
                               g.continued_days = $chain, g.amendment_no = $number, g.last_scraped_at = $now""",
                        id=best, roster=roster, name=said["name"], norm=said["name_normalized"],
                        stext=search_text, kind=kind, desc=said["description"], chain=chain, number=amendment_no, now=now)
            return best
        gid = str(uuid.uuid4())
        session.run(
            f"""CREATE (g:VotingGroup {{
                    id: $id, name: $name, name_normalized: $norm, search_text: $stext,
                    type: '{VOTING_GROUP_TYPE}', kind: $kind, member_keys: $roster,
                    continued_days: $chain, amendment_no: $number, source_id: $src, last_scraped_at: $now,
                    created_at: $now, description: $desc
                }})""",
            id=gid, name=said["name"], norm=said["name_normalized"], stext=search_text, kind=kind,
            roster=roster, chain=chain, number=amendment_no, src=source_id, now=now, desc=said["description"])
        return gid


#: `since_basis` of a membership (the bases of `owns_merge`, read by the same
#: as-of clause): the oldest statement of the group that was read names the
#: party — "a member since at least" — or an older one was read and does not,
#: which the product treats as the day the party joined.
MEMBER_SINCE_OLDEST_STATEMENT = "oldest_statement"
MEMBER_SINCE_JOINED = "newly_listed"


def _upsert_group_membership(member_id: str, group_id: str, member_label: str,
                             source_id: str, day: str | None = None) -> None:
    """A party belongs to a filing group: `MEMBER_OF`, its own edge type
    since 2026-10-26 (RELATED_TO {relation: 'group_member'} before, beside
    the 13F affiliates). NOT ownership — the bloc's holding is the group's.

    ``day`` is the filing day of the statement naming the party (findings item
    339): the edge keeps the oldest such day as `since` and the newest as
    `source_date`, whatever order the statements are read in. One edge per
    party and group — a party that left and came back is one membership."""
    day = str(day)[:10] if day else None
    with db.get_session() as session:
        had = session.run(
            f"""MATCH (m:{member_label} {{id: $mid}})-[r:MEMBER_OF]->(g:VotingGroup {{id: $gid}})
                RETURN r.since AS since, r.source_date AS last LIMIT 1""",
            mid=member_id, gid=group_id).single()
        since = min((d for d in ((had or {}).get("since"), day) if d), default=None)
        last = max((d for d in ((had or {}).get("last"), day) if d), default=None)
        dated = ", r.since = $since, r.source_date = $last" if day else ""
        session.run(
            f"""MATCH (m:{member_label} {{id: $mid}}), (g:VotingGroup {{id: $gid}})
                MERGE (m)-[r:MEMBER_OF]->(g)
                SET r.source_id = $src, r.last_scraped_at = $now{dated}""",
            mid=member_id, gid=group_id, src=source_id, now=_now_iso(),
            **({"since": since, "last": last} if day else {}))


def _settle_group_membership(group_id: str, day: str | None, named_ids: set[str] | None = None) -> int:
    """Date every membership of a group after a statement of ``day`` was
    written to it (findings item 339); returns the memberships it ended or
    removed.

    Until 2026-12-22 a party a newer statement no longer named lost its line,
    and an older statement read later was not written at all — so Bio-Rad's
    group, Norman D. Schwartz's since Amendment No. 9, kept no trace that
    Alice N. Schwartz led it until she died. A membership now ENDS: the group
    keeps the filing days of the statements read for it (`statement_days`),
    each edge the oldest and the newest day a statement names its party
    (`since`, `source_date`), and from those, in whatever order the statements
    come:

    - `until` is the day of the first statement after the last one naming the
      party — the statement that no longer names it; none while the newest does;
    - `since_basis` says what `since` is: the group's oldest statement read
      names the party (a lower bound — it may have been a party before), or an
      older one does not (it joined; `newly_listed`, a start for time travel).

    ``named_ids`` are the nodes the statement names when it is the group's
    newest word: a party it does not name is ended on ``day`` even where the
    days alone cannot say so — a line written before memberships were dated,
    or by another statement of the same day. An older statement (the group
    carries a newer one, `newer_group_of`) passes none: it adds members of its
    day and ends nobody the newer one names.

    A statement without a filing day dates nothing: the parties it does not
    name are removed, as before."""
    day = str(day)[:10] if day else None
    changed = 0
    with db.get_session() as session:
        rows = list(session.run(
            """MATCH (g:VotingGroup {id: $gid})<-[r:MEMBER_OF]-(m)
               RETURN m.id AS mid, labels(m)[0] AS mlabel, r.since AS since,
                      r.source_date AS last, r.until AS until""", gid=group_id))
        if not day:
            for r in rows:
                if named_ids is not None and r["mid"] not in named_ids:
                    session.run(f"""MATCH (m:{label_or_entity(r.get("mlabel"))} {{id: $mid}})
                                           -[r:MEMBER_OF]->(g:VotingGroup {{id: $gid}}) DELETE r""",
                                mid=r["mid"], gid=group_id)
                    changed += 1
            return changed
        head = session.run("MATCH (g:VotingGroup {id: $gid}) RETURN g.statement_days AS days", gid=group_id).single()
        days = sorted({str(d)[:10] for d in (head or {}).get("days") or []} | {day})
        session.run("MATCH (g:VotingGroup {id: $gid}) SET g.statement_days = $days", gid=group_id, days=days)
        for r in rows:
            last = str(r.get("last") or "")[:10]
            until = next((d for d in days if d > last), None)
            if until is None and named_ids is not None and r["mid"] not in named_ids:
                until = day
            since = r.get("since")
            basis = None if not since else (MEMBER_SINCE_OLDEST_STATEMENT if str(since)[:10] <= days[0]
                                            else MEMBER_SINCE_JOINED)
            session.run(f"""MATCH (m:{label_or_entity(r.get("mlabel"))} {{id: $mid}})
                                   -[r:MEMBER_OF]->(g:VotingGroup {{id: $gid}})
                            SET r.until = $until, r.since_basis = $basis""",
                        mid=r["mid"], gid=group_id, until=until, basis=basis)
            changed += bool(until) and not r.get("until")
    return changed


def _party_words(name: str | None) -> str:
    """A party's name as two statements of one group are compared by it: what
    `_member_key` keeps, with "&" as "and" and no "Mr."."""
    words = _split_member_key(_member_key((name or "").replace("&", " and "), None))[1]
    return re.sub(r"^(?:mr|mrs|ms|dr)\.? ", "", " ".join(words.split()))


def parties_the_group_has(group_id: str, parties: list[tuple[str, str | None]],
                          rosters: list[list[str]] | None = None) -> list[dict | None]:
    """For each (name, CIK) an older statement of a group gives, the member of
    the group it is — {id, label, cik: the number the node carries} — or None: a
    party the group has never had.

    Looked for here first, and not by the graph-wide lookup alone, because one
    party is written two ways: Lexicon's "Mr. Raymond Debbane" is Raymond
    Debbane two statements on, "Stier Jennifer" Jennifer Stier, "The Mark and
    Robyn Jones Descendants Trust 2014" the one with "&" — each would be a
    second node, and a former member that never left. SoftBank gives SB
    Northstar LP another company's CIK in one statement than in the next.

    By the name as written, then by the CIK, then by the name as `_party_words`
    reads it, a person's in any order, and last a person's with one letter
    mistyped (`_mistyped_person`): Transocean's group had lost a "FREDERICK W.
    MOHN" who is Frederik W. Mohn (findings item 366). Each fits only a member
    no other party of the statement is, and only when it fits one: "Foo Capital
    LP" beside "Foo Capital LLC" are two. What a statement of the group typed beside a member's
    number counts as well as the node's name, which can be EDGAR's: the group's
    own roster, and those of ``rosters``, its statements read so far — Redwire's
    of June 2025 calls Michael Robert Greene "Green" and gives his number, the
    one of January calls him so and gives none.

    The name goes first, for a filer slips with the number, not the name: W. R.
    Berkley's 13D/A of 2025-12-11 gives William R. Berkley's own number to "WR
    Berkley & Others LLC", and by the number the company was taken for the man
    and gave him its name. For the same reason a number never makes a person of
    what is called a company."""
    from app.scraper import sec_13dg_text
    from app.scraper.mapper import has_entity_suffix
    with db.get_session() as session:
        rows = [{k: r.get(k) for k in ("id", "label", "name", "cik", "aliases", "roster")} for r in session.run(
            """MATCH (g:VotingGroup {id: $gid})<-[:MEMBER_OF]-(m)
               RETURN m.id AS id, labels(m)[0] AS label, coalesce(m.name, m.full_name) AS name,
                      m.sec_cik AS cik, m.aliases AS aliases, g.member_keys AS roster""", gid=group_id)]
    typed: dict[str, list[str]] = {}
    for key in [k for roster in [(rows[0]["roster"] if rows else None) or [], *(rosters or [])] for k in roster]:
        cik, name = _split_member_key(key)
        typed.setdefault(cik or "", []).append(name)
    for r in rows:
        r["names"] = [n for n in [r["name"], *(r["aliases"] or []), *(typed.get(r["cik"], []) if r["cik"] else [])] if n]

    def same_words(name: str, member: dict, alike=sec_13dg_text._same_person) -> bool:
        words = sec_13dg_text._person_words(_party_words(name))
        return member["label"] == "Person" and any(
            alike(words, sec_13dg_text._person_words(_party_words(n))) for n in member["names"])
    tests = (lambda name, cik, m: name.casefold() in {n.casefold() for n in m["names"]},
             lambda name, cik, m: (bool(cik) and normalize_cik(cik) == m["cik"]
                                   and not (m["label"] == "Person" and has_entity_suffix(name))),
             lambda name, cik, m: bool(_party_words(name)) and _party_words(name) in {_party_words(n) for n in m["names"]},
             lambda name, cik, m: same_words(name, m),
             # two numbers are two people, however alike the names
             lambda name, cik, m: (not (cik and m["cik"] and normalize_cik(cik) != m["cik"])
                                   and same_words(name, m, sec_13dg_text._mistyped_person)))
    found: list[dict | None] = [None] * len(parties)
    taken: set[str] = set()
    for test in tests:
        for i, (name, cik) in enumerate(parties):
            if found[i]:
                continue
            fits = {r["id"]: r for r in rows if r["id"] not in taken and test(name or "", cik, r)}
            if len(fits) == 1:
                [member] = fits.values()
                found[i] = {"id": member["id"], "label": label_or_entity(member["label"]), "cik": member["cik"]}
                taken.add(member["id"])
    return found


def _retire_superseded_bloc_edge(filer_id: str, subject_id: str, source_id: str,
                                 filer_label: str, statement: str | None = None) -> None:
    """Delete the filer's own bloc edge, now that the group carries it.

    Only an edge with no stake: the bloc rows are exactly the ones written with
    `stake_percent` null (a group member can rarely dispose of anything alone),
    while a member that also reports a real holding of its own keeps it.

    One of the group's own ``statement`` stays too: the filer's own scrape wrote
    it (`upsert_filer_holding`), its page shows it, and the company's shows the
    group's (`ownership_summary.one_line_per_report`). BRC's says that
    769,317,631 shares of AB InBev are its own, and that it controls it
    (`stake_views.controls`): a later scrape of AB InBev took that away.
    """
    accession = accession_of(statement)
    with db.get_session() as session:
        session.run(
            f"""MATCH (a:{filer_label} {{id: $fid}})-[r:OWNS]->(b:Entity {{id: $sid}})
                WHERE r.source_id = $src AND r.stake_percent IS NULL
                  AND r.until IS NULL
                  AND (r.filing_type IS NULL OR r.filing_type STARTS WITH '13D')
                  {"AND (r.source_url IS NULL OR NOT r.source_url CONTAINS $accession)" if accession else ""}
                DELETE r""",
            fid=filer_id, sid=subject_id, src=source_id, accession=accession)


BENEFICIAL_OWNERSHIP_FORMS = ("13D", "13G")


def is_beneficial_ownership_filing(filing_type: str | None) -> bool:
    """A Schedule 13D or 13G, original or amendment, however the type is spelt
    (`13G/A`, `SC 13D`, `SCHEDULE 13G/A`): the holder's own statement of
    beneficial ownership."""
    ft = (filing_type or "").upper().replace("SCHEDULE ", "").replace("SC ", "").strip()
    return ft.startswith(BENEFICIAL_OWNERSHIP_FORMS)


def stated_by_13dg(owner_id: str, owned_id: str, source_id: str) -> bool:
    """Whether this source holds the pair as a 13D/G statement that has not
    ended — in which case a Form 4 count must not overwrite it.

    Of record versus beneficial: a Form 4 reports what is registered to the
    insider, a 13D/G what they beneficially own — voting and dispositive power,
    the number the SEC's own 5 % and 10 % lines are measured against, with the
    filer's disclaimers applied. Musk's June 2026 Form 4 leaves him 1,123 M
    Tesla shares (28.4 %); his 13G/A of the same day states 699.6 M (19.9 %),
    excluding the 423.7 M restricted shares of the 2025 CEO award that sit
    under an irrevocable proxy to Tesla's secretary until they vest in 2033.
    The Form 4 reader cannot read that footnote; the 13D/G already has. So
    where the holder has filed a 13D/G, that is the stake, and the Form 4 sets
    it only for insiders who file none. The 13D/G is the whole statement —
    count, percentage, date — because a Form 4 count beside a 13D/G percentage
    would not add up (`shares` / `shares_outstanding` ≠ `stake_percent`).
    A 13D/G that reported an exit (`until`) no longer speaks for the pair.

    The issuer's own ownership table states beneficial ownership too: a
    holding `write_table_holders` wrote from it (a table claim WITH a stake —
    the voting-power claim `proxy_write` records has none) is kept the same
    way (findings item 86).
    """
    return any(c.get("source_id") == source_id and not c.get("until")
               and (is_beneficial_ownership_filing(c.get("filing_type"))
                    or (is_table_filing(c.get("filing_type")) and c.get("stake_percent") is not None))
               for c in claims_for(from_id=owner_id, to_id=owned_id, kind=KIND_OWNS))


def _own_edge(session, owner_label: str, owner_id: str, owned_id: str, source_id: str,
              until: str | None, dated: str | None):
    """This source's edge of the pair that a filing speaks about: (the row, the
    condition that finds that edge again) — or (None, "") when the source has
    drawn none the filing could mean. ``until``: the end the filing states;
    ``dated``: the day it describes, for a spell a rule closed."""
    # Closing an edge has to match one that is ALREADY closed too, or re-reading
    # the same filings creates a second historical edge every run — the active-only
    # match never finds the one written last time.
    #
    # But closing must find THE period it closes, not every period of the pair:
    # matching all of them moved an old spell's end to a new exit (present in
    # the gap between), and an old exit re-read closed a newer open spell with
    # an end before its start. So: the closed edge already carrying this end
    # (a re-read), else the open one — and never one that starts after it.
    if until is None:
        candidates = ["r.until IS NULL"]
    else:
        candidates = ["r.until = $until AND (r.since IS NULL OR r.since <= $until)",
                      "r.until IS NULL AND (r.since IS NULL OR r.since <= $until)"]
    existing, active_only = None, ""
    for cond in candidates:
        existing = session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
            WHERE r.source_id = $sid AND {cond}
            RETURN r LIMIT 1
            """,
            oid=owner_id, nid=owned_id, sid=source_id, until=until,
        ).single()
        if existing:
            active_only = f"AND {cond}"
            break
    if not existing:
        # The spell the dissolution rule closed (app.dissolution) is still
        # the one a filing from before the end describes: re-read, it is
        # updated, not drawn again beside the closed one — once per scrape,
        # as the rebuild's Altaba re-reads would have. The update states
        # the filing's open end; the scrape scope closes it again
        # (graph_writer._end_dissolved_after_scrape), or it stays closed
        # (`_stays_ended`). The holder's own exit, read after a rule had closed
        # the spell, is the end of that spell too: it was drawn as a second
        # one beside it (findings item 478).
        existing = _dissolution_closed(session, owner_label, owner_id, owned_id,
                                       dated, source_id=source_id, until=until)
        if existing:
            active_only = f"AND r.until_reason = '{existing['r'].get('until_reason')}' AND r.until = $was"
    return existing, active_only


def _refresh_own_edge(session, owner_label: str, owner_id: str, owned_id: str, active_only: str,
                      held, bag: dict) -> None:
    """Write a filing onto the edge this source already drew for the pair
    (``held``, found again by ``active_only``): the values of ``bag`` — the
    full property bag `_upsert_owns_sec` built from its arguments — with the
    start combined with the one the edge has."""
    # The start: combined with what the edge has, earliest wins (an
    # amendment's lower bound never replaces an original's stated day).
    started = combine_since({f: held.get(f) for f in SINCE_FIELDS},
                            {"since": bag["since"], "since_basis": bag["since_basis"],
                             "since_source_url": bag["since_source_url"]})
    # Why a spell ended, and the record that says so, belong to that end: a
    # write that opens the spell again, or ends it on another day, takes them
    # off (findings item 386). State Street's holding of Berkshire stood open
    # with "no longer in the issuer's table" behind it. The rule that had closed
    # it sets them again where it still applies.
    ended = held if bag["until"] and str(held.get("until") or "")[:10] == str(bag["until"])[:10] else {}
    # Refresh last_scraped_at and backfill the specific record URL/date
    # onto edges created before provenance (COALESCE keeps existing
    # values when this scrape didn't yield a URL). What stays of the edge as
    # it was is in the bag already (`_kept_marks`). The stake and its
    # type move together: a re-read that corrects one corrects both
    # (a 0.0000003% co-holder written as "controlling" stayed so
    # through every re-read while this only reset the stake).
    #
    # ArcadeDB applies SET assignments in order, each seeing the
    # previous ones: the basis must be written BEFORE the marker, or
    # its condition sees the marker just set and leaves the basis
    # empty — an inferred marker that then reads as a stated one. When `until` is given
    # the same statement closes the edge, so a holding that has since
    # been exited stops showing as current.
    session.run(
        f"""
        MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
        WHERE r.source_id = $sid {active_only}
        SET r.last_scraped_at = $now,
            r.until       = $until,
            r.until_reason = $uwhy, r.until_source_url = $usaid,
            // too old to speak for today, by its form's window — or not
            r.stale       = $stale, r.stale_since = $ssince,
            r.stale_reason = $swhy, r.stale_source_url = $ssaid,
            r.stake_percent    = $stake,
            // "Less than 5 %": this statement's word about its number, or none
            r.stake_is_upper_bound = $bound,
            // the count against the percent, by the issuer's count: this write's verdict, or none
            r.count_contradicts_percent = $contra,
            r.ownership_type   = $otype,
            r.voting_power_pct = $vote,
            // the bloc's part of its class, as this statement reports it
            r.bloc_percent     = $bloc,
            r.share_class      = $sclass,
            // what the percentage is of: this statement's class, or the company's shares
            r.security_kind    = $skind,
            // the count, its total, the votes and the value: this statement's (`_kept_marks`)
            r.shares           = $shares,
            // the marks other passes put there, as far as they hold for this write (`_kept_marks`)
            {", ".join(f"r.{f} = ${f}" for f in _MARKS)},
            r.shares_outstanding = $shtotal,
            r.denominator_date   = $ddate,
            // what the statement filed, beside a recalculated stake: this write's, or none
            r.filed_stake_percent = $filed,
            r.event_date         = $edate,
            // the statement's other reporting persons: this write's, or none
            r.co_filers          = $cof,
            // may the count hold shares still to be issued? this statement's word, or none
            r.counts_unissued    = $unissued,
            r.voting_shares    = $vshares,
            r.value_usd        = $vusd,
            r.filing_type      = COALESCE($ftype, r.filing_type),
            r.read_from        = $rfrom,
            r.read_by_model    = $rmodel,
            r.source_url  = COALESCE($surl,  r.source_url),
            r.source_date = COALESCE($sdate, r.source_date),
            r.since            = $csince,
            r.since_basis      = $cbasis,
            r.since_source_url = $csurl,
            r.structure_basis    = CASE WHEN $doi IS NOT NULL AND
                                             (r.direct_or_indirect IS NULL OR r.structure_basis IS NOT NULL)
                                        THEN $sbasis ELSE r.structure_basis END,
            r.direct_or_indirect = CASE WHEN $doi IS NOT NULL AND
                                             (r.direct_or_indirect IS NULL OR r.structure_basis IS NOT NULL)
                                        THEN $doi ELSE r.direct_or_indirect END
        """,
        oid=owner_id, nid=owned_id, sid=bag["source_id"], now=bag["last_scraped_at"], was=held.get("until"),
        surl=bag["source_url"], sdate=bag["source_date"], until=bag["until"],
        uwhy=ended.get("until_reason"), usaid=ended.get("until_source_url"),
        stake=bag["stake_percent"], bound=bag["stake_is_upper_bound"], otype=bag["ownership_type"],
        contra=bag["count_contradicts_percent"],
        vote=bag["voting_power_pct"], bloc=bag["bloc_percent"], sclass=bag["share_class"], skind=bag["security_kind"],
        shares=bag["shares"], shtotal=bag["shares_outstanding"], vshares=bag["voting_shares"],
        ddate=bag["denominator_date"], edate=bag["event_date"], cof=bag["co_filers"],
        filed=bag["filed_stake_percent"],
        unissued=bag["counts_unissued"],
        vusd=bag["value_usd"], ftype=bag["filing_type"], rfrom=bag["read_from"], rmodel=bag["read_by_model"],
        doi=bag["direct_or_indirect"], sbasis=bag["structure_basis"],
        csince=started["since"], cbasis=started["since_basis"],
        csurl=started["since_source_url"],
        stale=bag["stale"], ssince=bag["stale_since"], swhy=bag["stale_reason"], ssaid=bag["stale_source_url"],
        **{f: bag[f] for f in _MARKS},
    )


def statement_accession(url: str | None) -> str | None:
    """The accession number in a filing's URL — the statement itself, whoever's
    folder the URL goes through (the issuer side reads Berkshire's 13G/A on
    Lennar under Lennar's CIK, the filer side under Berkshire's)."""
    return accession_of(url)


# ── What stays on an edge when a statement is written onto it again ───────────
#
# A holding is written many times: by the issuer's own scrape, by its holder's,
# by the table pass. What each of them knows differs, and what is concluded
# about a statement is often concluded by one of them alone, or by a finishing
# step that looks at the whole graph. Until findings item 478 every write put
# the edge back to what the statement says by itself, and the finishing step
# had to conclude the rest again, which on a company read on demand nobody did:
# 24 companies read a second time on 2026-12-31 opened 73 holdings a rule had
# ended (Microsoft's of Borland and Ticketmaster) and took the share of the
# whole company off 69.
#
# One rule for all of it: a conclusion stands as long as everything it was
# drawn from is the same (`_same_statement`). Who has the evidence at hand
# judges anew, and that is the issuer's own scrape; the holder's, which reads
# one statement, leaves what is there.

#: what a statement counts, and one reading of it may miss
_COUNTS = ("shares", "shares_outstanding", "voting_shares", "value_usd")

#: … and the marks this is about: put on the edge by a pass of their own, and the
#: issued shares among the count, where a pass has found them
_MARKS = (*HELD, *COUNTED_IN, *COMPANY_SHARE, *OTHER_CLASSES, *MERGER_ESTIMATE, *OWN_LIST)


def _same_statement(held: dict, source_url: str | None, shares) -> bool:
    """Whether the pair's edge (``held``) carries this very statement and count.
    A write without a count of its own has none to compare, nor has an edge:
    a filing group's had none until findings item 394."""
    acc = statement_accession(source_url)
    return (acc is not None and statement_accession(held.get("source_url")) == acc
            and (shares is None or held.get("shares") is None or _same_count(held.get("shares"), shares)))


def _kept_restatement(held: dict) -> dict | None:
    """The restated stake to keep when a write states the SAME statement the
    pair's edge already carries re-divided by a newer total (findings item 208).

    Only the issuer side sees every statement about a company and so the
    newest total of the class (`sec_13dg._restate_against_newest_denominator`);
    the filer side reads one statement and writes its filed percent. The two
    took turns on one claim — Berkshire's 13G/A on Lennar read 12.5 % from
    Berkshire's scrape and 12.3709 % from Lennar's — and every turn was a
    stake change in the history: 12.5 → 12.3709 → 12.5 → 12.3709 in one
    rebuild, two rows identical. The restatement is the later knowledge about
    the same count: a write of that count from that statement keeps it. A
    different statement, or another count, is a new figure and is written."""
    kept = {f: held.get(f) for f in ("stake_percent", "shares_outstanding", "denominator_date")}
    return kept if all(kept.values()) else None


def _kept_held(held: dict, held_shares: int, own: float | None) -> float | None:
    """The `held_percent` the pair's edge carries for this statement and these
    held shares — the issuer side's, against the class's newest total; the
    filer side reads one statement and knows only its ``own``
    (`_kept_restatement` is the same for the stake)."""
    was = held.get("held_percent") if _same_count(held.get("held_shares"), held_shares) else None
    return own if was is None else was


def _kept_contradiction(held: dict) -> bool:
    """Whether the pair's edge carries `count_contradicts_percent` for this
    statement and count. The verdict needs the issuer's own share counts and
    a second holder of the class (`sec_13dg._count_contradicts_percent`): the
    issuer's full scrape has both, the holder's own scrape reads one
    statement and the table pass the few filed since the table
    (`_kept_restatement` is the same for the stake). Without it the mark went
    with whichever wrote last (findings item 289; item 322 was the same
    statement stored two ways by two readings)."""
    return bool(held.get("count_contradicts_percent"))


def _kept_marks(held: dict, bag: dict, same: bool) -> dict:
    """What other passes put on the pair's edge and this write (``bag``, as it
    is about to be written) leaves there:

    - who else counts these shares (COUNTED_IN). The issuer's table says it of
      the holder, whatever that one files; what a model read in holders' own
      statements it read in this one (`statement_overlaps`) and goes with it;
    - for the same statement and count, the holding as a share of the whole
      company (`company_share`) and the estimate across a share merger
      (`merger_share`), which stands on the percentage too. Neither for a
      holding that has ended, is dimmed or has a count nobody believes: those
      get none. The issuer's scrape works both out again when it is through;
    - what the holder's own quarterly list says beside this very statement
      (`own_lists`). Another one has to be held against the lists first, and so
      has this one when it has run out since;
    - what that list names of the issuer's other classes (`app.other_classes`),
      from one statement in force to the next on the same class: it speaks of
      those alone;
    - the issued shares among the count of this very statement, where the list has
      said how many they are (HELD). The statement's own reading comes before a
      list of its day; a later one leaves it beside (`filed_held_shares`);
    - a count of the same statement that this reading of it has missed. Beside
      another one it is a former day's: the company's table gives Exor 29.6 % of
      CNH in 2026, and no count; that of Exor's report of 2016 is none of it."""
    kept: dict = {f: held.get(f) for f in _COUNTS if same and bag.get(f) is None}
    if same or held.get("counted_in_read_from") != "statement":
        kept.update({f: held.get(f) for f in COUNTED_IN})
    if same and not bag["stale"]:
        kept.update({f: held.get(f) for f in OWN_LIST})
    if not (held.get("until") or bag["until"] or bag["stale"]) and _class_key(held.get("share_class")) == _class_key(bag["share_class"]):
        kept.update({f: held.get(f) for f in OTHER_CLASSES})
    own = bag.get("held_shares")
    if same and held.get("held_day") and not (bag["until"] or bag["stale"]) and (own is None or held["held_day"] > _day_spoken_of(bag)):
        kept.update({f: held.get(f) for f in HELD})
        if own is not None:
            kept["filed_held_shares"] = own
    if not same or bag["until"] or bag["stale"] or bag["count_contradicts_percent"]:
        return kept
    if held.get("share_class") == bag["share_class"]:
        kept.update({f: held.get(f) for f in COMPANY_SHARE})
    if all(held.get(f) == bag[f] for f in ("stake_percent", "denominator_date")):
        kept.update({f: held.get(f) for f in MERGER_ESTIMATE})
    return kept


def _behind_the_table(held: dict, statement: dict, before: dict | None) -> bool:
    """Whether the issuer's own ownership table, whose row the pair's holding
    (``held``) is, has the newer word than the 13D/G about to be written
    (``statement``), which is then kept as a claim alone (findings item 481).

    The table pass writes a row over a statement that speaks for today no more
    (`table_pass._overtaken`). Who reads that statement again, the issuer's scrape
    or its holder's, would put it back: Exor's 26.9 % of CNH, of 2016, over the
    29.6 % in CNH's table of 2026. A last report is the last word on its class, and
    the table pass alone can hold it against the whole table. So it is written,
    unless it names another class, or is the one that stood there until now
    (``before``, the pair's newest 13D/G so far) and was judged then. A row that
    has ended since stays as it ended."""
    from app.scraper.maintenance import outlived
    if (not is_table_filing(held.get("filing_type")) or statement.get("until")
            or not is_beneficial_ownership_filing(statement.get("filing_type"))
            or (_day_filed(statement) or "") >= min(_day_filed(held) or "", _day_spoken_of(held) or "")):
        return False
    if statement["final"]:
        return (of_another_class(held.get("share_class"), statement.get("share_class"))
                or statement_accession(statement.get("source_url")) == statement_accession((before or {}).get("source_url")))
    return bool(outlived(statement.get("filing_type"), statement.get("source_date"), today()))


def _of_an_earlier_day(held: dict, statement: dict) -> bool:
    """Whether the pair's open holding (``held``) and the filing about to be
    written (``statement``) are the holder's 13D/G and its quarterly list (Form
    13F), in either order, and the one that is there speaks of the later day. The
    other is then kept as a claim alone.

    Who reads a company again reads its holders' statements, not their lists, and
    State Street's 13G/A about 31 December 2023 came back over its list of 30
    September 2026: 69,350,944 shares of Berkshire for 77,279,827. Nor does an
    exit of before the list's day end what the list still names. Of one day the
    statement stands, which says what its percentage is of."""
    there, new = held.get("filing_type"), statement.get("filing_type")
    if held.get("until") or not (there == "13F" and is_beneficial_ownership_filing(new)
                                 or new == "13F" and is_beneficial_ownership_filing(there)):
        return False
    was, now = _day_spoken_of(held), _day_spoken_of(statement)
    return now < was or (now == was and new == "13F")


def _stays_ended(held: dict, statement: dict, same: bool, holders_side: bool) -> bool:
    """Whether the end a rule set on the pair's spell (``held``) stands when
    ``statement`` is written onto it.

    The issuer's side opens the spell and judges it anew: its scrape reads what
    the rules go by and applies them when the statements are written, then puts
    back what it could not judge (`settle_ends`). The holder's side does
    neither. The very statement a rule has ended stays ended, and so does
    another one from before the day on which the shares themselves ceased or
    the holder became the issuer's subsidiary: that day is true whatever was
    filed before it. What the issuer's table, the holder's parent or a joint
    report said of one statement says nothing about another. A statement that names the day
    the holding ended is the holder's own word and stands, on either side.

    An end the holder's own quarterly lists showed is no scrape's to judge, on
    either side: none of them reads the lists. It stands for every statement
    about a day up to it; a later one begins another spell.

    The remaining rules (`_RULE_CLOSED`) hang on the company, not on a
    statement: it has an end of its own, and every scrape that touches it
    applies that again (`graph_writer._end_dissolved_after_scrape`)."""
    why, end = held.get("until_reason"), str(held.get("until") or "")[:10]
    if why == PASSED_TO_ESTATE:
        return True                  # the one rule nothing filed later can undo, also in a run that lost the estate's
    if statement.get("until"):
        return False
    if why == NOT_IN_OWN_LIST:
        return _day_spoken_of(statement) <= end
    if not holders_side or not end or why not in _OF_A_STATEMENT:
        return False
    if same:
        return True
    if why == CLASS_ENDED:
        return (_day_spoken_of(statement) or end) < end and not _of_the_whole_class(statement) \
            and not of_another_class(held.get("share_class"), statement.get("share_class"))
    return why == HOLDER_IS_SUBSIDIARY and (_day_filed(statement) or end) < end


def _security_kind(share_class: str | None, owned_id: str) -> str | None:
    """What the statement's percentage is of, where not the company's own
    shares (`security_kind.kind`, findings item 239). A title that names a
    fund is read beside the issuer's name — one lookup, for those titles only."""
    from app.scraper import security_kind
    said = security_kind.kind(share_class)                 # preferred, debt: the title alone says it
    if said or security_kind.kind(share_class, "?") is None:   # … or it names no fund at all
        return said
    from app.db.arcadedb import run_sql
    rows = run_sql("SELECT name FROM Entity WHERE id = :id LIMIT 1", {"id": owned_id})
    return security_kind.kind(share_class, rows[0].get("name") if rows else None)


def _upsert_owns_sec(owner_id: str, owned_id: str, source_id: str,
                     ownership_type: str, file_date: str | None,
                     stake_percent: float | None, source_url: str | None = None,
                     owner_label: str = "Entity", credibility_score: int = 98,
                     until: str | None = None, voting_power_pct: float | None = None,
                     bloc_percent: float | None = None,
                     share_class: str | None = None,
                     shares: int | None = None,
                     shares_outstanding: int | None = None,
                     denominator_date: str | None = None,
                     event_date: str | None = None,
                     voting_shares: int | None = None,
                     value_usd: float | None = None,
                     filing_type: str | None = None,
                     filing_dates_the_stake: bool = True,
                     direct_or_indirect: str | None = None,
                     structure_basis: str | None = None,
                     since_date: str | None = None,
                     since_basis: str | None = None,
                     read_from: str | None = None,
                     read_by_model: str | None = None,
                     since_source_url: str | None = None,
                     filed_figure_only: bool = False,
                     filed_stake_percent: float | None = None,
                     co_filers: list | None = None,
                     held_shares: int | None = None,
                     held_percent: float | None = None,
                     counts_unissued: bool = False,
                     stake_is_upper_bound: bool = False,
                     count_contradicts_percent: bool = False,
                     final_report: str | None = None):
    """Create or update an OWNS edge with SEC EDGAR attribution.

    ``final_report``: the day a 13D/G that is the filer's LAST report speaks
    for (Item 5 ticked, "5 percent or less" — findings item 35). The holding
    stays open with its stake, as the filing states it, but is dimmed from that
    day with `stale_reason = final_report`: the filer reports no more, and
    nothing says it sold. BlackRock, Inc.'s 13G/A on Tesla of 2026-10-27 (4.96 %,
    as of 2026-09-30) stood as a current holding. A later report that is not
    final clears the mark with the rest of the stale fields.

    ``count_contradicts_percent``: the statement's count and its percent
    cannot both be true, by the issuer's own count of the class
    (`sec_13dg._count_contradicts_percent`, findings item 289). The
    statement stays as filed and the holding carries the mark. A verdict on
    one statement's two numbers, reached by a reading that had the issuer's
    count and a second holder at hand: a later write of the same statement
    and count keeps it (`_kept_contradiction`) — the holder's own scrape,
    which reads one statement, and the table pass, which reads a handful —
    and another statement or another count gets its own.

    ``stake_is_upper_bound``: the statement gives the percent as a ceiling,
    "Less than 5%" (findings item 291). The statement's own word about its
    number, so it is written with it and goes with it: every write sets it,
    and one that has none (a later statement with a figure, a Form 4, the
    issuer's table) clears it. Never beside a recalculated stake — a count
    divided by a total is a figure.

    ``counts_unissued``: the statement's count may hold shares still to be issued
    (`edge_schema`, findings item 252). Its word about its count, so it is written
    with it and goes with it; ``held_shares`` says how many of them are issued,
    where the statement does.

    ``co_filers``: the other reporting persons of a joint 13G
    (`app.co_filers`, findings item 241) — the statement's own words about
    this holding, so they are written with it and go with it: every write of
    the edge sets them, and a write that has none (a later statement filed
    alone, a Form 4, the issuer's table) clears what a predecessor left.

    ``filed_stake_percent``: the percent the statement filed, when
    ``stake_percent`` is its count re-divided by a newer total
    (``denominator_date``) — passed to the claim for the stake history, which
    keeps the filed number on the statement's day and the recalculated one on
    the total's, whichever side of the statement wrote first (findings item
    213).

    ``filed_figure_only``: the caller read ONE statement on the filer's side
    and so knows only its filed percent, not the newest total of the class —
    a restatement the issuer side made of the same statement and count is
    kept (`_kept_restatement`, findings item 208). The issuer side never sets
    it: its verdict to restate or not is the one that knows every total.

    ``read_from``: how reliably this filing's values were read
    (`edge_schema.READ_GRADES`) — a 13F's XML field, an Exhibit 21 table cell,
    a parent inferred from indentation, a percentage found in a cover page's
    text. Written on the claim and, when SEC holds the answer, on the edge; a
    re-read of the same filing by the same source replaces it (the new read's
    grade is the edge's). ``read_by_model``: the language model that pointed at
    the cells, where a second reader did (`second_reader`); written and replaced
    with the grade.

    ``since_date`` / ``since_basis``: the start the caller worked out from the
    filing (`sec_13dg_text._stake_start`: an original 13D/G states it, an
    amendment only bounds it — basis ``amendment``). It wins over the
    ``filing_dates_the_stake`` default and is COMBINED with the start an edge
    already has — the earliest wins — so a re-read never moves it later.

    ``filing_dates_the_stake``: whether ``file_date`` says when the holding
    BEGAN. True for 13D/13G, which are due within days of crossing 5%. False
    for the list-style filings — an Exhibit 21/8.1 subsidiary list and a 13F
    quarterly holdings report state what is held AS OF a date, not since when:
    News Corp's FY2026 Exhibit 21 made all 200 of its subsidiaries look
    "acquired in 2026". Then the date is kept as the source/as-of date only
    and ``since`` stays empty (the timeline shows the holding as undated)
    until a real start date is known.

    Provenance stamped per-entry: source_url = the specific SEC filing document,
    source_date = the filing date, last_scraped_at = now. On a re-scrape of an
    existing edge we refresh last_scraped_at so the UI can show when we last
    confirmed the fact against the source.

    Endpoints are labelled (owner is Entity or Person, owned always Entity) so
    the id lookups use the index — a label-less two-node match full-scans every
    node (~14s on 3M) per edge.

    One active edge per pair: when another source already drew this pair, SEC
    takes over that edge (``_share_owns_edge``, rules in
    ``app.scraper.owns_merge``) instead of drawing its own beside it.

    ``direct_or_indirect`` / ``structure_basis``: where the filer SHOWED the
    subsidiary's place in the group (an Exhibit 21 indentation tree or a
    "Subsidiaries of X" heading — `sec_ex21.parse_exhibit`), the marker is
    written with its basis. A marker GLEIF stated (no basis) is never
    overwritten by one inferred from layout.

    ``until`` records a holding that has already ended — a 13D/13G filer that
    later amended to 0% has dropped below the 5% threshold, so the stake is
    history rather than a current position. An active edge for the same pair is
    closed rather than duplicated; with no active edge the closed one is written
    directly, so re-reading old filings still builds the timeline.
    """
    _record_edge_parties(owner_id, owned_id)
    if owner_id == owned_id:
        # A company cannot own itself, and the graph had nine that did — Apple,
        # Microsoft and Alphabet all "holding" 7.48% of themselves, which is
        # Vanguard's stake in each. So a filer's holding was being attributed to
        # the issuer, i.e. two different companies resolved to one node. Refused
        # loudly rather than dropped: the write is the symptom, the resolution is
        # the disease, and a silent skip would hide it again.
        log.warning("SEC: refusing a self-owning edge on %s (stake %s) — the filer "
                    "and the issuer resolved to the same node", owner_id, stake_percent)
        return
    from app.scraper.maintenance import last_report, outlived
    from app.scraper.mapper import derive_ownership_type
    from app.scraper.sources import edge_writes_suppressed
    owner_label = label_or_entity(owner_label)        # Entity, Person or VotingGroup
    # a holder's last report, and one too old to speak for today, is written dimmed, and as it was filed
    past = last_report(final_report, source_url) if final_report else outlived(filing_type, file_date, today())
    if since_date:
        since, basis = since_date, since_basis
    else:
        since, basis = (file_date if filing_dates_the_stake else None), None
    # Claims-only sources assert but do not draw (see sources.edge_writes_suppressed).
    draws = not edge_writes_suppressed(source_id)
    existing, active_only = None, ""
    if draws:
        with db.get_session() as session:
            existing, active_only = _own_edge(session, owner_label, owner_id, owned_id, source_id,
                                              until, since or file_date)
    held = existing["r"] if existing else {}
    filing = {"filing_type": filing_type, "source_date": file_date, "event_date": event_date, "source_url": source_url,
              "share_class": share_class, "until": until, "final": final_report}
    behind = _of_an_earlier_day(held, filing)
    if is_table_filing(held.get("filing_type")) and is_beneficial_ownership_filing(filing_type):
        before = next((c for c in claims_for(from_id=owner_id, to_id=owned_id, kind=KIND_OWNS)
                       if c.get("source_id") == source_id and is_beneficial_ownership_filing(c.get("filing_type"))), None)
        behind = _behind_the_table(held, filing, before)
    same = _same_statement(held, source_url, shares)
    if same and shares and stake_percent is not None:
        if filed_figure_only and denominator_date is None:
            kept = None if past and not held.get("until") else _kept_restatement(held)
            if kept:
                if ownership_type == derive_ownership_type(stake_percent):
                    ownership_type = derive_ownership_type(kept["stake_percent"])
                # the figure this side read IS what the statement filed
                filed_stake_percent = stake_percent
                stake_percent = kept["stake_percent"]
                stake_is_upper_bound = False
                shares_outstanding = kept["shares_outstanding"]
                denominator_date = kept["denominator_date"]
            if held_shares is not None:
                # the held shares against the newest total are the issuer side's
                # knowledge too (HELD below)
                held_percent = _kept_held(held, held_shares, held_percent)
        # a verdict on THIS statement and count stays with them, whoever writes them again
        count_contradicts_percent = count_contradicts_percent or _kept_contradiction(held)
    ownership_type = coherent_ownership_type(stake_percent, ownership_type)
    # true or absent, as the other marks of a holding are (never false)
    upper_bound = True if stake_is_upper_bound and stake_percent and not denominator_date else None
    contradicts = True if count_contradicts_percent and until is None else None
    record_claim(kind=KIND_OWNS, from_id=owner_id, to_id=owned_id, source_id=source_id,
                 stake_percent=stake_percent, ownership_type=ownership_type,
                 voting_power_pct=voting_power_pct, bloc_percent=bloc_percent,
                 share_class=share_class, shares=shares,
                 shares_outstanding=shares_outstanding, voting_shares=voting_shares,
                 denominator_date=denominator_date, event_date=event_date,
                 since=since, since_basis=basis, until=until, source_url=source_url,
                 source_date=file_date, credibility_score=credibility_score,
                 filing_type=filing_type, structure_basis=structure_basis,
                 read_from=read_from, read_by_model=read_by_model, since_source_url=since_source_url,
                 co_filers=co_filers_text(co_filers),
                 stake_is_upper_bound=upper_bound,
                 filed_stake_percent=filed_stake_percent if denominator_date else None)
    if not draws or behind:
        return False
    now = datetime.now(timezone.utc).isoformat()
    # The full schema bag: every OWNS property, None where this filing did not
    # say. The CREATE clause is generated from the same schema, so the write
    # can never carry a property the merges do not know, and vice versa.
    bag = owns_props(
        stake_percent=stake_percent, voting_power_pct=voting_power_pct, bloc_percent=bloc_percent,
        ownership_type=ownership_type, since=since, since_basis=basis, until=until,
        since_source_url=since_source_url if since else None,
        source_id=source_id, credibility_score=credibility_score,
        source_url=source_url, source_date=file_date, last_scraped_at=now,
        share_class=share_class, shares=shares,
        shares_outstanding=shares_outstanding, voting_shares=voting_shares,
        denominator_date=denominator_date, event_date=event_date,
        # beside a recalculated stake only: elsewhere the stake is the filed figure
        filed_stake_percent=filed_stake_percent if denominator_date else None,
        value_usd=value_usd, filing_type=filing_type,
        direct_or_indirect=direct_or_indirect, structure_basis=structure_basis,
        read_from=read_from, read_by_model=read_by_model, stale=False,
        co_filers=co_filers_text(co_filers),
        stake_is_upper_bound=upper_bound,
        count_contradicts_percent=contradicts,
        held_shares=held_shares, held_percent=held_percent if held_shares is not None else None,
        counts_unissued=True if counts_unissued else None,
        security_kind=_security_kind(share_class, owned_id),
    )
    if voting_power_pct is None and until is None and not is_table_filing(filing_type):
        # the votes are the issuer's table's word, put here and taken off by its
        # own step (`table_pass.write_table_voting_power`): a statement that says
        # nothing of them takes nothing away. A group's kind follows its votes
        # (findings item 378)
        bag["voting_power_pct"] = held.get("voting_power_pct")
        if owner_label == "VotingGroup" and bag["voting_power_pct"] is not None:
            bag["ownership_type"] = derive_ownership_type(bag["voting_power_pct"])
    if _stays_ended(held, bag, same, filed_figure_only):
        bag["until"] = held.get("until")
    if not bag["until"] and not (same and held.get("own_list_why")):
        bag.update(past)             # … unless the holder's own list says since that it has the shares still
    create_clause = edge_create_clause(OWNS_PROPS)
    with db.get_session() as session:
        if existing:
            bag.update(_kept_marks(held, bag, same))
            _refresh_own_edge(session, owner_label, owner_id, owned_id, active_only, held, bag)
            if bag["until"]:
                # the holder's exit is read on its own side, onto the edge the issuer's
                # scrape had divided by a total of after it (findings item 480)
                settle_pair(owner_id, owned_id, bag["until"])
            return not same
        # Another source already holds this pair: take over ITS edge rather than
        # drawing a second one beside it (see app.scraper.owns_merge).
        # An exit only ever ends a period that had begun by then — the pair's
        # open edge from 2020 is not what a 2015 exit closes; that one is
        # written as its own, ended period below.
        began = "" if until is None else "AND (r.since IS NULL OR r.since <= $until)"
        shared = session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
            WHERE r.until IS NULL {began} RETURN r LIMIT 1
            """,
            oid=owner_id, nid=owned_id, until=until,
        ).single()
        if not shared and until is None:
            # another source's spell the dissolution rule closed — see above
            shared = _dissolution_closed(session, owner_label, owner_id, owned_id, since or file_date)
        if shared:
            _share_owns_edge(session, owner_label, owner_id, owned_id, shared["r"], bag, now)
            return True
        session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}}), (b:Entity {{id: $nid}})
            CREATE (a)-[:OWNS {{{create_clause}}}]->(b)
            """,
            oid=owner_id, nid=owned_id, **bag,
        )
        return True


def _dissolution_closed(session, owner_label: str, owner_id: str, owned_id: str,
                        dated: str | None, source_id: str | None = None, until: str | None = None):
    """The pair's edge a rule closed (`_RULE_CLOSED`: the dissolution rule,
    or the parent's statement taking over — findings item 34), when a filing
    dated `dated` falls inside it (no date: it does) — or None. ``until``: the
    day the filing says the holding ended; it ends no spell that began later,
    or that a later statement states. The dates are compared in Python: Cypher
    coerces ISO strings."""
    by_source = "AND r.source_id = $sid" if source_id else ""
    for row in session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
            WHERE r.until_reason IN $reasons {by_source} RETURN r
            """,
            oid=owner_id, nid=owned_id, sid=source_id, reasons=list(_RULE_CLOSED)):
        end = row["r"].get("until")
        there = row["r"].get("since") or row["r"].get("source_date")
        if until and there and str(there)[:10] > str(until)[:10]:
            continue
        # … and whatever is filed late about a dead person's holding is of the
        # time before their estate took it over
        if not dated or not end or str(dated)[:10] <= str(end)[:10] \
                or row["r"].get("until_reason") == PASSED_TO_ESTATE:
            return row
    return None


def upsert_filer_holding(owner_id: str, owned_id: str, source_id: str, holding: dict, owner_label: str = "Entity"):
    """Write one holding read on the FILER's side (`sec_holdings.fetch_filer_holdings`).

    The one place those rows are written from. Two runners wrote them, each with
    its own list of arguments, and a field the reader gained reached one or
    neither: the bloc's voting power, the filing type, the share class and the
    counts each went missing from one of them (findings items 98, 157, 176,
    191), and the held shares from both — `r.held_shares` is this statement's
    or none, so a holder scraped after its issuer took them off the edge again
    (findings item 261)."""
    return _upsert_owns_sec(
        owner_id=owner_id, owned_id=owned_id, source_id=source_id, owner_label=owner_label,
        read_from=holding.get("read_from"),  # XML `field` or old cover `form` (item 44)
        ownership_type=holding.get("ownership_type", "unknown"),   # the row's own (item 191)
        file_date=holding.get("file_date"),
        stake_percent=holding.get("stake_percent"), source_url=holding.get("source_url"),
        # the bloc a group member votes within (item 98): its part of the class (item 378)
        bloc_percent=holding.get("bloc_percent"),
        # Set when a later amendment reported 0 %: history, not a live position
        until=holding.get("until"),
        share_class=holding.get("share_class"),     # the class the percentage is of (item 157)
        # the count behind the percentage and its total (item 176)
        shares=holding.get("shares"), shares_outstanding=holding.get("shares_outstanding"),
        # the issued shares among the count, where the statement says (items 253, 261)
        held_shares=holding.get("held_shares"), held_percent=holding.get("held_percent"),
        counts_unissued=bool(holding.get("counts_unissued")),     # … or may hold others (item 252)
        # one statement read on the filer side: an issuer-side restatement of
        # the same count stays (findings item 208)
        filed_figure_only=True,
        filing_type=holding.get("filing_type"), event_date=holding.get("event_date"),
        since_date=holding.get("since"), since_basis=holding.get("since_basis"),
        final_report=holding.get("final_report"),     # the filer's last report (item 35)
        co_filers=holding.get("co_filers"),           # a joint 13G's other reporting persons (item 241)
        stake_is_upper_bound=bool(holding.get("stake_is_upper_bound")),   # "Less than 5%" (item 291)
        # the issuer side's verdict where the holding comes from its reading (item 289)
        count_contradicts_percent=bool(holding.get("count_contradicts_percent")),
    )


def _same_count(a, b) -> bool:
    try:
        return a is not None and b is not None and int(a) == int(b)
    except (TypeError, ValueError):
        return False


#: why a holding's spell ended because its parent's statement took over
#: (`close_reported_by_parent`)
REPORTED_BY_PARENT = "reported_by_parent"
#: … because a later joint report speaks for its filer, or for the party whose
#: line it stated (`joint_reports`, findings item 385)
REPORTED_BY_CO_FILER = "reported_by_co_filer"
#: … because another holder's later statement took over, by either rule: the
#: graph is their evidence (`close_reported_by_parent`, `settle_ends`)
REPORTED_ELSEWHERE = (REPORTED_BY_PARENT, REPORTED_BY_CO_FILER)
#: why a holding's spell ended because the shares it is about ceased to exist
#: (`close_at_class_end`, findings item 99)
CLASS_ENDED = "class_ended"
#: why a holding's spell ended because the holder is the issuer's own
#: subsidiary (`close_held_by_subsidiary`, findings item 99 part 3)
HOLDER_IS_SUBSIDIARY = "holder_is_subsidiary"
#: the statements that say a company is another's subsidiary
_SUBSIDIARY_STATEMENTS = ("EX-21", "EX-8.1", "RR")
#: a statement of at least this much is the acquirer's own: one holder of the
#: whole class is what a takeover leaves, and its holding goes on
WHOLE_CLASS_PCT = 99.5
#: spells closed by a rule rather than by a filing: a re-read of a filing from
#: inside one updates it instead of drawing a new open edge beside it, and the
#: rule closes it again after the scrape (app.dissolution, the parent rule and
#: that of the joint reports, the class end, the holder that became a
#: subsidiary, the issuer's table, the holder's own list)
#: why a holding's spell ended because the issuer's own ownership table no
#: longer names the holder (`close_absent_from_table`, findings item 99)
NOT_IN_TABLE = "not_in_issuer_table"
#: why a holding's spell ended because the holder's own quarterly list, which
#: had named the shares, does no longer (`own_lists`; the user, 2026-12-31)
NOT_IN_OWN_LIST = "not_in_own_list"
_RULE_CLOSED = ("dissolution", "merged", "split", *REPORTED_ELSEWHERE, CLASS_ENDED, HOLDER_IS_SUBSIDIARY, NOT_IN_TABLE,
                NOT_IN_OWN_LIST, PASSED_TO_ESTATE)
#: … and those whose day says no more than "by then": the holding may have
#: ended before, and does where the holder's parent, or a later joint report,
#: had reported by that day (`close_reported_by_parent`, findings item 392)
_BY_THEN = (CLASS_ENDED, NOT_IN_TABLE, NOT_IN_OWN_LIST)
#: the rules that end one holder's statement and that a scrape judges anew; the
#: others hang on the company, or on the holder's own lists (`_stays_ended`,
#: `settle_ends`)
_OF_A_STATEMENT = (*REPORTED_ELSEWHERE, CLASS_ENDED, HOLDER_IS_SUBSIDIARY, NOT_IN_TABLE)
#: … whose day is that of the paper that showed it, and the next paper shows it
#: too: next year's table does not name the holder either
_SHOWN_AGAIN = (*REPORTED_ELSEWHERE, HOLDER_IS_SUBSIDIARY, NOT_IN_TABLE)


def end_holding(rid: str, day: str, why: str, url: str | None = None) -> None:
    """End the SEC holding ``rid`` on ``day`` for one of the reasons above;
    ``url`` is the record that says so. What has ended is not dimmed as well,
    and it states the figure of its last day (`stake_history.settle_ended`)."""
    from app.db.arcadedb import run_sql
    run_sql(f"UPDATE {rid} SET until = :d, until_reason = :why, until_source_url = :u, " + STALE_CLEAR_SQL,
            {"d": day, "why": why, "u": url})
    settle_ended(rid, day)


def _statement_day(edge: dict) -> str:
    """The day a 13D/G statement was made: its filing date."""
    return str(edge.get("source_date") or "")[:10]


def _day_filed(edge: dict) -> str:
    """The day a holding's statement was filed or, where it names none, the day
    the holding began."""
    return _statement_day(edge) or str(edge.get("since") or "")[:10]


def _day_spoken_of(edge: dict) -> str:
    """The day a statement speaks of, where it states one: a 13G filed after the
    end of its class about a day before it is a statement from before the end
    (Weiss on Semler Scientific, filed 2026-02-11 about 2025-12-31, findings
    item 244)."""
    return str(edge.get("event_date") or "")[:10] or _day_filed(edge)


def _of_the_whole_class(edge: dict) -> bool:
    """The acquirer's own statement (`WHOLE_CLASS_PCT`)."""
    return isinstance(edge.get("stake_percent"), (int, float)) and edge["stake_percent"] >= WHOLE_CLASS_PCT


def ends_by_rule(owned_id: str) -> list[dict]:
    """The SEC holdings of ``owned_id`` that a rule has ended, one row each, read
    before its statements are written again: that opens them (`_stays_ended`).
    For `settle_ends`, when the run is through."""
    from app.db.arcadedb import run_sql
    return run_sql("SELECT @out.id AS owner, source_url, shares, until, until_reason, until_source_url "
                   f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = 'sec-edgar' AND until_reason IN :why",
                   {"id": owned_id, "why": list(_OF_A_STATEMENT)}) or []


def settle_ends(owned_id: str, before: list[dict], judged: Collection[str], table: dict | None = None) -> int:
    """Put back what a run has undone without knowing better: the ends that
    stood on the holdings of ``owned_id`` (``before``, `ends_by_rule`) when its
    statements were written again. Returns how many it put back.

    A holding still carrying the statement of then is ended again

    - where it is open and what had ended it was not looked at. ``judged``
      names the rules whose evidence the run has read; ``table`` is the issuer's
      ownership table (`table_pass.read_table_and_close`), which judges what it
      had ended itself, and of what an older one had ended only the holders it
      names. EDGAR did not answer for the Form 25, no table is young enough any
      more, the new one lists the board alone: none is a reason to show a holder
      of 2016 as one of today. Looked at and left open, it stays open;
    - where a rule ended it on a later day than before. The day of four of the
      rules is that of the paper that showed it (`_SHOWN_AGAIN`), and the holder
      left out of the table of 2026 is left out of the one of 2027 as well: the
      holding would last a year longer with every proxy (findings item 478)."""
    from app.db.arcadedb import run_sql
    if not before:
        return 0
    now: dict[str, list[dict]] = {}
    for e in run_sql("SELECT @rid AS rid, @out.id AS owner, source_url, shares, until, until_reason "
                     f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = 'sec-edgar'", {"id": owned_id}) or []:
        now.setdefault(e["owner"], []).append(e)
    back = 0
    for was in before:
        looked_at = was["until_reason"] in judged or _judged_by_table(was, table)
        for e in now.get(was["owner"], []):
            if not _same_statement(was, e.get("source_url"), e.get("shares")):
                continue
            undone = not e.get("until") and not looked_at
            later = (e.get("until_reason") in _OF_A_STATEMENT and str(e["until"])[:10] > str(was["until"])[:10]
                     and (was["until_reason"] in _SHOWN_AGAIN or not looked_at))
            if undone or later:
                end_holding(e["rid"], was["until"], was["until_reason"], was.get("until_source_url"))
                back += 1
    if back:
        log.info("SEC: %d holding(s) of %s end as they did before this run", back, owned_id)
    return back


def _judged_by_table(was: dict, table: dict | None) -> bool:
    """Whether the ownership table just read says something about a holding one
    had ended (``was``): the same table by what it does now, another only by
    naming the holder. A holder whose statement could not be read was not asked
    about (`table_pass.close_absent_from_table`, ``heard``)."""
    if was["until_reason"] != NOT_IN_TABLE or not table or not table.get("filing"):
        return False
    named = table["heard"].get(was["owner"])
    return named is True or named is None and was.get("until_source_url") == table["filing"]["url"]


def names_passed_on(filed: dict[str, str], by: str) -> dict[str, dict]:
    """The holders that filed under a name which is their parent's by the day
    ``by``: {holder: {"id", "name", "cik"} of that parent}. ``filed``: each
    holder's id with the day of its statement.

    A group that sets a new company above itself hands its name up: the old
    BlackRock (CIK 0001364742) filed as "BlackRock Inc." until 2024-09-26 and is
    BlackRock Finance, Inc. since, a subsidiary of the new BlackRock, Inc. (CIK
    0002012383). A later paper that names "BlackRock, Inc." means the new one,
    though the old one's statement bears the name on its cover (findings item
    469). Only where the graph holds the open controlling edge between the two,
    and only while the holder has not filed under its new name: then it speaks
    for itself."""
    from app.db.arcadedb import run_sql
    from app.former_names import NODE_PROPERTIES, gave_up
    out: dict[str, dict] = {}
    if not filed:
        return out
    for r in sorted(run_sql(
            "SELECT @in.id AS holder, @in.name AS name, @in.former_names AS former_names, "
            "@in.gleif_former_names AS gleif_former_names, @out.id AS parent, @out.name AS heir, @out.sec_cik AS cik "
            f"FROM {edges_sql('OWNS', 'in', where='id IN :ids')} WHERE until IS NULL AND ownership_type = 'controlling'",
            {"ids": sorted(filed)}) or [], key=lambda r: str(r.get("parent"))):
        node = {k: r.get(k) for k in ("name", *NODE_PROPERTIES)}
        if gave_up(node, r.get("heir"), after=filed[r["holder"]], by=by):
            out.setdefault(r["holder"], {"id": r["parent"], "name": r["heir"], "cik": r.get("cik")})
    return out


def close_reported_by_parent(owned_id: str | None = None, parent_id: str | None = None) -> int:
    """Close a subsidiary's 13D/G holding once its parent reports the same
    company in a newer 13D/G of its own (findings item 34).

    A parent holding company files for its subsidiaries' shares (Item 7 / type
    HC): BlackRock, Inc. (CIK 0002012383, the parent since the 2024 holding
    reorganisation) reported DaVita on 2025-04-25; the old parent, CIK
    0001364742 — renamed BlackRock Finance, Inc. and listed in the new parent's
    Exhibit 21 — had reported it on 2024-01-31. A newer statement replaces only
    the same filer's older one, so DaVita listed both (5.2 % + 5.58 %), and 32
    companies on dev did.

    The subsidiary is S when the parent P holds an open CONTROLLING edge to it
    (Exhibit 21, 8.1, GLEIF) — a minority stake in S is no group. S's edge to X
    ends when P's 13D/G statement on X is filed after S's: on P's `since` when
    that falls after S's statement (P's first report), else on P's statement
    day; `until_reason` REPORTED_BY_PARENT, no stale mark. Untouched: a
    statement S filed after P's (Vanguard Capital Management, 2026-04, after
    the Vanguard Group's 0 % of 2026-03 — the disaggregated filer is the
    current word) and one of the same day (a joint filing naming both,
    Berkshire and National Indemnity). A 13F is another rulebook and is not
    compared. S's claim stays: S did say it.

    … or once a later joint report speaks for it (`joint_reports`, findings item
    385): a family of filers signs its reports under several names, one of them
    files, and next time another may. Agios's older holding of Farallon Capital
    Partners ends where Farallon Capital Management's, which names it, begins.
    Persons are holders there too. Days and corrections as for a parent's;
    `until_reason` REPORTED_BY_CO_FILER, `until_source_url` the later report.

    The issuer's own ownership table is P's word in one case: when the name it
    lists P by is the one S filed under (`names_passed_on`, findings item 469).
    BlackRock, Inc. has filed nothing about 91 companies on dev, whose tables
    list it with 5 % and more; the statement of January 2024 that stood there
    is the same group's older word. A table that names a parent by its own old
    name says nothing about what its subsidiary filed (T. Rowe Price).

    An end that says only "by then" (`_BY_THEN`) is corrected where the parent
    had reported before it (findings item 392). Which company controls which
    comes from the parent's own subsidiary list, and that may be read last:
    Tesla's scrape knew of no link between the two BlackRocks, so its proxy of
    2026-10-19 ended the old one's statement, "no longer in the table", though
    the new one had reported as of 2026-09-30. The table's address goes with
    its day. Whether the parent's own statement has ended since makes no
    difference: it did report.

    Scope: the owners of ``owned_id``, the companies ``parent_id``'s
    subsidiaries report, or the whole graph (neither). Returns how many
    holdings it closed. Dates are compared in Python (Cypher coerces ISO
    strings)."""
    from app.db.arcadedb import run_sql
    sid, by_then = "sec-edgar", list(_BY_THEN)
    with db.get_session() as session:
        if owned_id:
            targets = [owned_id]
        elif parent_id:
            targets = sorted({r["x"] for r in session.run(
                """MATCH (p:Entity {id: $p})-[c:OWNS]->(s:Entity)-[b:OWNS]->(x:Entity)
                   WHERE c.until IS NULL AND c.ownership_type = 'controlling'
                     AND (b.until IS NULL OR b.until_reason IN $by_then) AND b.source_id = $sid
                   RETURN DISTINCT x.id AS x""", p=parent_id, sid=sid, by_then=by_then)})
        else:
            targets = sorted(r["x"] for r in run_sql(
                "SELECT @in.id AS x, count(*) AS n FROM OWNS WHERE source_id = :sid AND filing_type IS NOT NULL "
                "GROUP BY @in.id", {"sid": sid}) or [] if r["n"] > 1)
        closed = 0
        for x in targets:
            stated = run_sql(
                "SELECT @rid AS rid, @out.id AS s, @out.@type AS holder, coalesce(@out.name, @out.full_name) AS name, "
                "@out.aliases AS aliases, @out.former_names AS former_names, @out.sec_cik AS cik, @out.kind AS kind, "
                "@out.member_keys AS member_keys, filing_type, source_date, since, until, until_reason, share_class, "
                "security_kind, co_filers, stake_percent, filed_stake_percent, source_url "
                f"FROM {edges_sql('OWNS', 'in')} WHERE source_id = :sid AND filing_type IS NOT NULL",
                {"id": x, "sid": sid}) or []
            closed += _end_what_a_parent_reports(session, x, [e for e in stated if e["holder"] == "Entity"])
            closed += _end_what_a_joint_report_took_over(x, stated)
    return closed


def _may_end(edge: dict) -> bool:
    """A holding a later statement of somebody else ends: an open one, and one
    whose end says only "by then" (`_BY_THEN`)."""
    return not edge.get("until") or edge.get("until_reason") in _BY_THEN


def _end_taken_over(mine: dict, theirs: dict, why: str, url: str | None = None) -> str | None:
    """End the holding ``mine`` where the later statement ``theirs`` took its
    place — on the day that one's holding began, if after the older statement,
    else on the day it was filed. Returns the day, or None where it had ended
    by then."""
    start = str(theirs.get("since") or "")[:10]
    end = start if start and start > _statement_day(mine) else _statement_day(theirs)
    if mine.get("until") and str(mine["until"])[:10] <= end:
        return None
    end_holding(mine["rid"], end, why, url)
    mine["until"], mine["until_reason"] = end, why
    return end


def _end_what_a_parent_reports(session, x: str, stated: list[dict]) -> int:
    """The parent's half of `close_reported_by_parent` for the company ``x``."""
    from app.scraper.maintenance import restatement_family
    reports = [e for e in stated if restatement_family(e.get("filing_type"))]
    listed = [e for e in stated if is_table_filing(e.get("filing_type")) and _may_end(e)]
    if len(reports) + len(listed) < 2 or not any(map(_may_end, reports)):
        return 0
    closed = 0
    filed: dict[str, str] = {}
    for e in reports:
        filed[e["s"]] = max(filed.get(e["s"], ""), _statement_day(e))
    heirs = names_passed_on(filed, max(map(_statement_day, listed))) if listed else {}
    for s_id in dict.fromkeys(e["s"] for e in reports if _may_end(e)):
        parents = {r["p"] for r in session.run(
            """MATCH (p:Entity)-[c:OWNS]->(s:Entity {id: $s})
               WHERE c.until IS NULL AND c.ownership_type = 'controlling'
               RETURN DISTINCT p.id AS p""", s=s_id)} - {s_id}
        heir = heirs[s_id]["id"] if s_id in heirs else None
        said = [e for e in reports if e["s"] in parents] + [e for e in listed if e["s"] == heir]
        for mine in (e for e in reports if e["s"] == s_id and _may_end(e)):
            newer = [e for e in said if _statement_day(e) > _statement_day(mine)]
            end = _end_taken_over(mine, min(newer, key=_statement_day), REPORTED_BY_PARENT) if newer else None
            if end:
                log.info("SEC: %s's 13D/G holding of %s ends %s — reported by its parent since", s_id, x, end)
                closed += 1
    return closed


def _end_what_a_joint_report_took_over(x: str, stated: list[dict]) -> int:
    """The joint reports' half of it (`joint_reports.taken_over`)."""
    from app.scraper.maintenance import restatement_family
    closed = 0
    for mine, theirs in taken_over([e for e in stated if restatement_family(e.get("filing_type"))]):
        end = _end_taken_over(mine, theirs, REPORTED_BY_CO_FILER, theirs.get("source_url")) if _may_end(mine) else None
        if end:
            log.info("SEC: %s's 13D/G holding of %s ends %s — the joint report of %s speaks for it since",
                     mine["name"], x, end, theirs["name"])
            closed += 1
    return closed


#: the statements a holder's shares of one class are read from, by
#: `claims.filing_family`: a 13D/G, the issuer's ownership table (findings item
#: 194), an insider's Form 3, 4 or 5. Not a 13F, which is another rulebook's
_OF_A_CLASS = frozenset({"13dg", "def14a", "insider"})


def _ends_with_its_class(filing_type: str | None) -> bool:
    """A holding a class end closes (`close_at_class_end`)."""
    return filing_family(filing_type) in _OF_A_CLASS


def close_at_class_end(owned_id: str, ends: list[dict], refused: list[dict] | None = None) -> int:
    """End the holdings of `owned_id` whose shares ceased to exist (findings
    item 99): every open 13D/G statement filed before a class end of
    `sec_class_end.class_ends` closes on that day, `until_reason` CLASS_ENDED,
    `until_source_url` the Form 25 / 15, no stale mark — SoftBank's 83.8 % of
    Sprint on 2020-04-01, LinkedIn's holders on 2016-12-08.

    Kept: a statement about a day after the end — its date of event, else its
    filing date (a holding of the successor class,
    or a later class of the same issuer), and one stating at least
    WHOLE_CLASS_PCT — the acquirer's (Roche's 100 % of Foundation Medicine).
    An acquirer's EARLIER, partial statement does end (eBay's 28.1 % of
    PayPal, 2002): the figure it stated ended with the class, and the whole
    holding is the acquirer's Exhibit 21's or GLEIF's to state. A 13F is
    another rulebook and is not touched. The claim stays: the filer did say
    it. Returns how many holdings it closed. Dates compared in Python.

    A 13D/G about a day AFTER the last end is a slip where the company gave its
    registration up with the class (``given_up``): Janus Henderson's yearly
    amendment of 2026-02-17 still counts 4.1 % of Akero on 2025-12-31, three
    weeks after the last share was paid out. Nothing is left that it could be
    about — a new holder's statement, or an amendment filed later than such
    habits explain, refuses the end itself (`class_ends`) — so it ends on the
    day it speaks of (findings item 444).

    A holding read from the issuer's own ownership table ends the same way
    (findings item 194): the table pass runs first since then and writes the
    holders of a company whose class has just ended, and the shares the table
    counted ceased with the class as the 13D/G's did. So does what an insider's
    Form 4 states: three of them stood as holders of LinkedIn, NV Energy and
    AuthenTec years after the takeover.

    ``refused``: the ends of a class whose issuer is held on (`class_ends`).
    One of them ends the holdings that name that very class, no other
    (`its_class_ended`, findings item 351)."""
    from app.db.arcadedb import run_sql
    from app.scraper.maintenance import restatement_family
    from app.scraper.sec_class_end import its_class_ended
    if not ends and not refused:
        return 0
    # (the end, whether it ends one class alone), oldest first
    every = sorted([(x, False) for x in ends] + [(x, True) for x in refused or []], key=lambda c: c[0]["date"])
    closed = 0
    for e in run_sql("SELECT @rid AS rid, filing_type, source_date, event_date, since, stake_percent, share_class "
                     f"FROM {edges_sql('OWNS', 'in')} WHERE until IS NULL AND source_id = 'sec-edgar'",
                     {"id": owned_id}) or []:
        if not _ends_with_its_class(e.get("filing_type")):
            continue
        if _of_the_whole_class(e):
            continue
        day = _day_spoken_of(e)
        end = next((x for x, one_class in every if day and x["date"] > day
                    and (not one_class or its_class_ended(e.get("share_class"), x))), None)
        if end is None and day and ends and ends[-1].get("given_up") and restatement_family(e.get("filing_type")):
            end = ends[-1]
        if end is None:
            continue
        last = max(day, end["date"])
        end_holding(e["rid"], last, CLASS_ENDED, end["url"])
        log.info("SEC: a %s holding of %s ends %s — its class ended (%s)", e.get("filing_type"), owned_id, last, end["form"])
        closed += 1
    return closed


def close_passed_to_estate(owned_id: str, person_cik: str, took_over: dict) -> int:
    """End what a dead person holds in ``owned_id`` on the day their estate took
    it over (findings item 341, the user's choice of 2026-12-23): every open SEC
    holding of the person of ``person_cik`` — a 13D/G, a Form 4, a row of the
    issuer's table — `until_reason` PASSED_TO_ESTATE, `until_source_url` the
    estate's first statement. ``took_over``: {"day", "url"}, as
    `sec_13dg.fetch_ownership_filings` gives them.

    Buffett's estate reported his 182,140 Class A shares of Berkshire on
    2026-12-21 (38.4 %), as of the 14th, when its representatives were
    appointed; his own Form 4 of 2026-11-17 on the same shares (37.9 %) stood
    beside it as a holding of today, 76 % together. Nothing else ends it: he
    files no exit, and a Form 4 has none. The claims stay — he did say it — so
    his 13D/G goes on outranking his Form 4 (`stated_by_13dg`). Returns how
    many holdings it closed."""
    from app.db.arcadedb import run_sql
    day, cik = str(took_over.get("day") or "")[:10], normalize_cik(person_cik)
    if not day or not cik:
        return 0
    rows = run_sql(f"SELECT @rid AS rid, filing_type FROM {edges_sql('OWNS', 'in')} WHERE until IS NULL "
                   "AND source_id = 'sec-edgar' AND @out.@type = 'Person' AND @out.sec_cik = :cik",
                   {"id": owned_id, "cik": cik}) or []
    for e in rows:
        end_holding(e["rid"], day, PASSED_TO_ESTATE, took_over.get("url"))
        log.info("SEC: the %s holding of %s by the person of CIK %s ends %s — their estate reports it since",
                 e.get("filing_type"), owned_id, cik, day)
    return len(rows)


def close_held_by_subsidiary(issuer_id: str | None = None) -> list[str]:
    """End a 13D/G holding whose holder is now the issuer's own subsidiary
    (findings item 99 part 3, the user's word of 2026-11-11): Texaco's 13D of
    2000-10-15 on Chevron, 16.5 % — filed with the merger agreement, Texaco a
    Chevron subsidiary since 2001 — stayed open and drew a two-company cycle.
    The evidence is the issuer's own subsidiary statement about the holder (its
    Exhibit 21 / 8.1, GLEIF's relationship record), live; a statement filed
    BEFORE it ends on that statement's date, `until_reason`
    HOLDER_IS_SUBSIDIARY, `until_source_url` the list — an upper bound: the
    holding as an outside shareholder ended by then. A statement filed after the
    list (a subsidiary that holds its parent's shares now) is kept, so is a 13F
    (another rulebook). ``issuer_id`` scopes the pass to one company; without it
    the whole graph. Returns a line per closed holding. Dates compared in Python."""
    from app.db.arcadedb import run_query, run_sql
    from app.scraper.maintenance import restatement_family
    rows = run_query(
        ("MATCH (c:Entity {id: $cid})<-[r:OWNS]-(h:Entity)<-[s:OWNS]-(c) " if issuer_id
         else "MATCH (h:Entity)-[r:OWNS]->(c:Entity)-[s:OWNS]->(h) ")
        + "WHERE r.until IS NULL AND r.source_id = 'sec-edgar' AND s.until IS NULL "
          "AND (s.filing_type IN $subs OR s.source_id = 'gleif') "
          "RETURN h.id AS h, c.id AS c, h.name AS hn, c.name AS cn, r.filing_type AS ft, "
          "r.source_date AS source_date, r.since AS since, s.source_date AS list_day, s.since AS sub_since, "
          "s.source_url AS list_url, s.filing_type AS list_ft",
        {"subs": list(_SUBSIDIARY_STATEMENTS), "cid": issuer_id}) or []
    lines: list[str] = []
    for e in rows:
        if not restatement_family(e.get("ft")):
            continue
        day = _day_filed(e)
        # a stated start of the subsidiary relation is the better date
        end = str(e.get("sub_since") or e.get("list_day") or "")[:10]
        if not day or not end or day >= end:
            continue
        for held in run_sql(f"SELECT @rid AS rid FROM {edges_sql('OWNS', 'in')} WHERE @out.id = :h AND until IS NULL "
                            "AND source_id = 'sec-edgar' AND filing_type = :ft", {"id": e["c"], "h": e["h"], "ft": e["ft"]}) or []:
            end_holding(held["rid"], end, HOLDER_IS_SUBSIDIARY, e.get("list_url"))
        lines.append(f"{e.get('hn')} → {e.get('cn')} ({e['ft']} {day}) ends {end}: "
                     f"{e.get('cn')}'s {e.get('list_ft')} names it a subsidiary")
        log.info("SEC: %s", lines[-1])
    return lines


def close_ended_classes(limit: int | None = None) -> dict:
    """`close_at_class_end` for every company with an SEC CIK that an open
    holding of a class points at — the whole graph, for a rebuild or a server
    where holder-side scrapes (BlackRock's, SoftBank's own filings) wrote into
    companies nobody scrapes. One submissions request per company plus one per
    Form 15 / 25 it lists. Returns {companies, read, failed, closed, lines}."""
    from app.db.arcadedb import run_sql
    from app.scraper.sec_class_end import class_ends
    rows = run_sql("SELECT @in.id AS id, @in.sec_cik AS cik, @in.name AS name, filing_type FROM OWNS "
                   "WHERE until IS NULL AND source_id = 'sec-edgar' AND @in.sec_cik IS NOT NULL") or []
    issuers = sorted({(r["id"], r["cik"], r.get("name")) for r in rows if _ends_with_its_class(r.get("filing_type"))})
    if limit:
        issuers = issuers[:limit]
    out: dict = {"companies": len(issuers), "read": 0, "failed": 0, "closed": 0, "lines": []}
    for eid, cik, name in issuers:
        refused: list[dict] = []
        try:
            ends = class_ends(cik, refused=refused)
        except Exception as exc:  # noqa: BLE001 — one company's list lost is not the run's
            out["failed"] += 1
            log.warning("SEC: class ends of %s (CIK %s) not read: %s", name, cik, exc)
            continue
        out["read"] += 1
        n = close_at_class_end(eid, ends, refused)
        if n:
            out["closed"] += n
            all_ends = [*ends, *refused]
            out["lines"].append(f"{name}: {n} closed on {all_ends[0]['date']} ({all_ends[0]['form']}, {all_ends[0]['class']})"
                                if len(all_ends) == 1 else f"{name}: {n} closed ({len(all_ends)} class ends)")
    return out


def _group_member_cik(name: str) -> str | None:
    """The CIK of the EDGAR registrant of exactly this name, for a company a
    13D group names without one — `_table_holder_node`'s strict rule (item 275).

    A statement filed before 2024 names its group members in the SGML header's
    GROUP MEMBERS lines, by name alone, and a member written so was a node with
    no hard id although EDGAR knows the company under exactly that legal name:
    313 such members on dev 2026-12-18, 169 of them registrants — Icahn
    Partners LP, the Sands family vehicles, Artal International S.C.A. (findings
    item 280). Such a node had no former names and no industry, and became a
    twin the day a statement or a scrape wrote the company by its CIK, as
    Leonard Green & Partners did on Clarivate (item 275).

    No legal-form gate, unlike a table row: a cover names the member by its
    full legal name, and the caller asks only for a member it took for no
    individual. None when EDGAR knows no registrant of exactly the name, or when
    the search was lost to the network (said in the log: the member is then
    written by its name, as before)."""
    from app.scraper import sec_client, sec_lookup
    with sec_client.collect_lost_requests() as lost:
        match = sec_lookup._exact_name_registrant(name)
    if match:
        return match["cik"]
    if lost:
        log.warning("SEC: group member %r not looked up — the name search was lost to the network; "
                    "written by its name", name)
    return None


def _share_owns_edge(session, owner_label: str, owner_id: str, owned_id: str,
                     current, bag: dict, now: str) -> None:
    """Apply an SEC assertion to the pair's active edge that another source drew.

    The answer (stake, source, link, end date…) is taken over only when SEC
    outranks the source holding it — a stated stake first, then credibility —
    and then as a unit; the start date is combined (earliest wins, a lower bound
    keeps its label); freshness moves when SEC is at least as credible, the same
    rule as the generic writer. The claim was recorded before this is reached,
    so SEC's own answer is never lost when the edge keeps another's.
    """
    held = {f: current.get(f) for f in (*ANSWER_FIELDS, *SINCE_FIELDS)}
    sets: dict = {}
    takeover = outranks(bag, held)
    if takeover:
        sets.update({f: bag.get(f) for f in ANSWER_FIELDS})
    since = combine_since(held, bag)
    sets.update({f: v for f, v in since.items() if v != held.get(f)})
    if bag.get("direct_or_indirect") and (
            current.get("direct_or_indirect") is None or current.get("structure_basis")):
        sets.update(direct_or_indirect=bag["direct_or_indirect"],
                    structure_basis=bag.get("structure_basis"))
    if takeover or int(bag.get("credibility_score") or 0) >= int(held.get("credibility_score") or 0):
        # the answer comes with its own word on whether it still speaks for today
        # (`maintenance.outlived`); a statement too old for that confirms no other's
        sets.update(last_scraped_at=now, **({f: bag[f] for f in STALE_CLEAR} if takeover
                                            else {} if bag["stale"] else STALE_CLEAR))
    if not sets:
        return
    assignments = ", ".join(f"r.{f} = $v_{f}" for f in sets)
    session.run(
        f"""
        MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
        WHERE r.until IS NULL SET {assignments}
        """,
        oid=owner_id, nid=owned_id, **{f"v_{f}": v for f, v in sets.items()},
    )


def detach_owns_sec(owner_id: str, owned_id: str, source_id: str,
                    filing_type: str = "EX-21", owner_label: str = "Entity") -> str:
    """Withdraw SEC's assertion that ``owner`` holds ``owned`` directly — an
    Exhibit 21 re-read that now places the subsidiary under an intermediate
    parent, where an earlier flat read had hung it off the filer.

    SEC's claim of that filing family for the pair goes (the list's; a 13G or
    Form 4 about the same pair is another statement and stays). The edge goes only if it is SEC's alone;
    an edge another source also claims (GLEIF's ultimate-parent link, say)
    stays and is re-answered from that source's claim, so it never keeps
    citing SEC for a fact SEC withdrew. Returns "deleted", "reassigned" or
    "none" (nothing SEC's to withdraw). ``owner_label``: "Person" for an
    insider whose Form 4 holding is a shared vehicle's (findings item 111).
    """
    from app.claims import KIND_OWNS, claims_for, edge_values_from, owns_claim_key
    from app.db.arcadedb import run_sql
    from app.scraper.owns_merge import ANSWER_FIELDS
    withdrawn = owns_claim_key(owner_id, owned_id, source_id, filing_type)
    run_sql("DELETE FROM Claim WHERE claim_key = :k", {"k": withdrawn})
    with db.get_session() as session:
        edge = session.run(
            f"""MATCH (a:{owner_label} {{id: $o}})-[r:OWNS]->(b:Entity {{id: $n}})
               WHERE r.until IS NULL AND r.source_id = $sid RETURN r LIMIT 1""",
            o=owner_id, n=owned_id, sid=source_id).single()
        if not edge:
            return "none"
        # By key, not by source: SEC can hold another claim for the pair (an
        # acquisition read from the filer's XBRL, a 13G — keyed by filing
        # family), and that one still supports the edge when the list's claim
        # is withdrawn.
        others = [c for c in claims_for(owner_id, owned_id, KIND_OWNS) if c.get("claim_key") != withdrawn]
        if not others:
            session.run(
                f"""MATCH (a:{owner_label} {{id: $o}})-[r:OWNS]->(b:Entity {{id: $n}})
                   WHERE r.until IS NULL AND r.source_id = $sid DELETE r""",
                o=owner_id, n=owned_id, sid=source_id)
            return "deleted"
        values = {f: v for f, v in edge_values_from(others).items() if f in ANSWER_FIELDS}
        # The start from the claims that remain — clearing only the basis
        # kept SEC's withdrawn `since` and turned a "first listed 2013" lower
        # bound into a stated start, hiding the edge before 2013.
        values.update(combine_since(*others))
        if edge["r"].get("structure_basis"):
            values.update(direct_or_indirect=None, structure_basis=None)
        assignments = ", ".join(f"r.{f} = $v_{f}" for f in values)
        session.run(
            f"""MATCH (a:{owner_label} {{id: $o}})-[r:OWNS]->(b:Entity {{id: $n}})
                WHERE r.until IS NULL AND r.source_id = $sid SET {assignments}""",
            o=owner_id, n=owned_id, sid=source_id, **{f"v_{f}": v for f, v in values.items()})
        return "reassigned"


def write_acquisition_sec(owner_id: str, owned_id: str, source_id: str, *,
                          closing: str | None, value_usd: float | None,
                          file_date: str | None, source_url: str,
                          filing_type: str) -> str:
    """Record that ``owner`` bought ``owned``, from the acquirer's own XBRL
    business-combination facts (`sec_acquisitions`): a STATED start (the
    closing date), the consideration paid, read from fields.

    Two SEC families can speak about one pair. The Exhibit 21 list says what
    is held at year-end; this says when it was bought and for how much. They
    do not contradict each other, so neither overrules the other:

    * the pair's active SEC edge carries another filing type (EX-21 / EX-8.1 /
      a 13D…): the list keeps the edge's ANSWER — type, stake, grade, link —
      and gains what only the deal states: the closing date (combined with
      the start it has, earliest wins, a stated day beating a bound on the
      same day), the price and the event date. The acquisition is recorded
      as its own claim (keyed apart, `claims.ACQUISITION_FILING_TYPES`), so
      the Sources panel shows both filings. Returns "enriched". Routing this
      case through `_upsert_owns_sec` would null the list's stake and replace
      its grade and link — the list's answer, wiped by an event that agrees
      with it.
    * otherwise — no edge, our own earlier read, or a pair another source
      drew — the ordinary SEC write: `_upsert_owns_sec` creates the edge, or
      takes over the other source's (`_share_owns_edge`). Returns "written".

    A later Exhibit 21 read of the same pair leaves the closing date in place
    (`combine_since` keeps the earliest start, and the list brings none) and
    the price (COALESCE); the edge's type and grade become the list's again.
    Same end state whichever order the two run in.
    """
    _record_edge_parties(owner_id, owned_id)
    from app.claims import ACQUISITION_FILING_TYPES
    with db.get_session() as session:
        held = session.run(
            """MATCH (a:Entity {id: $o})-[r:OWNS]->(b:Entity {id: $n})
               WHERE r.source_id = $sid AND r.until IS NULL RETURN r LIMIT 1""",
            o=owner_id, n=owned_id, sid=source_id).single()
    if held and held["r"].get("filing_type") not in ACQUISITION_FILING_TYPES:
        current = held["r"]
        record_claim(kind=KIND_OWNS, from_id=owner_id, to_id=owned_id, source_id=source_id,
                     ownership_type="controlling", since=closing, since_basis=None,
                     since_source_url=source_url if closing else None,
                     event_date=closing, source_url=source_url, source_date=file_date,
                     credibility_score=98, filing_type=filing_type, read_from=READ_FIELD)
        started = combine_since({f: current.get(f) for f in SINCE_FIELDS},
                                {"since": closing, "since_basis": None,
                                 "since_source_url": source_url if closing else None})
        with db.get_session() as session:
            session.run(
                """MATCH (a:Entity {id: $o})-[r:OWNS]->(b:Entity {id: $n})
                   WHERE r.source_id = $sid AND r.until IS NULL
                   SET r.since = $since, r.since_basis = $basis, r.since_source_url = $surl,
                       r.value_usd = COALESCE($vusd, r.value_usd),
                       r.event_date = COALESCE(r.event_date, $edate),
                       r.last_scraped_at = $now, """ + STALE_CLEAR_CYPHER,
                o=owner_id, n=owned_id, sid=source_id,
                since=started["since"], basis=started["since_basis"],
                surl=started["since_source_url"], vusd=value_usd, edate=closing,
                now=datetime.now(timezone.utc).isoformat())
        return "enriched"
    _upsert_owns_sec(owner_id=owner_id, owned_id=owned_id, source_id=source_id,
                     ownership_type="controlling", file_date=file_date, stake_percent=None,
                     source_url=source_url, filing_type=filing_type,
                     filing_dates_the_stake=False, since_date=closing, since_basis=None,
                     since_source_url=source_url, event_date=closing, value_usd=value_usd,
                     read_from=READ_FIELD)
    return "written"


def set_since_lower_bound(owner_id: str, owned_id: str, since: str, source_url: str | None,
                          basis: str = "first_listed") -> bool:
    """Date a subsidiary-list edge by its oldest listing: "owned since at least".

    On the pair's ACTIVE edge, whichever source holds its answer — one edge per
    pair, and the start date is combined across sources (``owns_merge``) — and
    only ever EARLIER: a `since` that is already earlier (a stated start, or an
    older listing found before) is kept, and a stated start on the same day
    beats the bound. Sets ``since_basis`` so a reader can tell a date read off
    the lists from a stated start — ``"first_listed"`` ("since 2013 or
    earlier") or ``"newly_listed"`` ("first listed 2025": the list before does
    not name it, see ``sec_ex21.earliest_listing``) — and ``since_source_url``
    to the filing that proves it. The same date with the OTHER listing basis
    is rewritten too (a re-read that now knows more); a stated start never is.
    The claim for the same pair and filing type is dated by the same rule, on
    its own — also when the edge is already right. Returns whether the edge
    changed.

    Only for a pair an annual list actually names — an Exhibit 21/8.1 CLAIM, not
    the edge's own filing type, since the shared edge may carry another source's
    answer (a PSC stake outranks a list that states none).
    """
    from app.db.arcadedb import run_sql
    listed = run_sql(
        "SELECT count(*) AS n FROM Claim WHERE from_id = :o AND to_id = :n AND kind = 'owns' "
        "AND (filing_type = 'EX-21' OR filing_type = 'EX-8.1')", {"o": owner_id, "n": owned_id})
    if not (listed and listed[0].get("n")):
        return False
    with db.get_session() as session:
        rec = session.run(
            """MATCH (a:Entity {id: $o})-[r:OWNS]->(b:Entity {id: $n})
               WHERE r.until IS NULL AND (r.since IS NULL OR r.since > $since
                  OR (r.since = $since AND r.since_basis IS NOT NULL AND r.since_basis <> $basis))
               SET r.since = $since, r.since_basis = $basis, r.since_source_url = $url
               RETURN count(r) AS n""",
            o=owner_id, n=owned_id, since=since, url=source_url, basis=basis).single()
    changed = bool(rec and rec.get("n"))
    # The claim by its own guard, whether or not the edge moved: a claim that
    # lost its date while the edge kept it (see `claims._LISTING_DATE_KEPT`) is
    # repaired by the next run instead of staying undated for good.
    run_sql("UPDATE Claim SET since = :since, since_basis = :basis, "
            "since_source_url = :url WHERE kind = 'owns' AND from_id = :o AND to_id = :n "
            "AND (filing_type = 'EX-21' OR filing_type = 'EX-8.1') "
            "AND (since IS NULL OR since > :since "
            "OR (since = :since AND since_basis IS NOT NULL AND since_basis <> :basis))",
            {"since": since, "url": source_url, "o": owner_id, "n": owned_id, "basis": basis})
    return changed


def form_label(document_type: str | None) -> str:
    """The `filing_type` of a seat read from an insider filing: "Form 3" for
    an initial statement (`3`, `3/A`), "Form 4" otherwise — the label the
    ownership claims of the same scan carry, so the Sources panel reads
    "SEC EDGAR · Form 4" beside a seat as beside a holding."""
    return "Form 3" if str(document_type or "").strip().upper().startswith("3") else "Form 4"


def _upsert_role_sec(person_id: str, entity_id: str, role: str,
                     source_id: str, source_url: str | None = None,
                     source_date: str | None = None, credibility_score: int = 98,
                     since: str | None = None, until: str | None = None, held_on: str | None = None,
                     read_from: str | None = None, filing_type: str | None = None):
    """Create a HAS_ROLE edge attributed to SEC EDGAR if not already present.

    ``read_from``: how the seat was read (`edge_schema.READ_GRADES`) — a Form
    3/4 or Form D field. On the claim, a created seat, one it takes over.
    ``filing_type``: which KIND of record stated the seat ("Form 4", "Form 3",
    "Form D") — on the claim, where the Sources panel shows it beside the
    source; the ownership claims carried it from the start, the seat claims
    did not until 2026-10-25 (208 dev claims without it).

    Provenance: source_url = the specific Form 3/4 filing document,
    source_date = its filing date. On a re-scrape of an existing edge we refresh
    last_scraped_at and backfill the URL/date (COALESCE keeps existing values
    when this scrape didn't yield them). `since` is the person's Form 3 date —
    the day they became an insider in this seat — and backfills an undated
    edge the same way; it never overwrites a date another source stated.
    ``until`` is an end the filing itself states, and so its own document.
    ``held_on``: the day the filing is about, where that is not the day it was
    filed.
    """
    _record_edge_parties(entity_id)
    end_url, end_read_from = (source_url, read_from) if until else (None, None)
    record_claim(kind=KIND_ROLE, from_id=person_id, to_id=entity_id, source_id=source_id,
                 role=role, source_url=source_url, source_date=source_date,
                 since=since, until=until, until_source_url=end_url, until_read_from=end_read_from,
                 credibility_score=credibility_score, read_from=read_from, filing_type=filing_type)
    # HAS_ROLE is not gated by claims-only — the mode suppresses ownership
    # structure, not people (see graph_writer._upsert_role).
    now = datetime.now(timezone.utc).isoformat()
    with db.get_session() as session:
        # The seat this filing is about: the same position over a touching
        # period (graph_writer._same_seat). A filing dated after a CLOSED
        # spell is a return, not that spell: Tim Cook's older Form 4 says CEO;
        # re-asserted after the 8-K closed the seat on 2026-09-01, it opened a
        # second CEO spell that the next 8-K read closed again, once per
        # scrape. An undated filing is dated by the day it is about, else its
        # filing date: a director's last Form 4 is about the day they left and
        # filed days later. Not one that states the seat's end: it is filed
        # after that end. Both wrote the ended seat once more at every scrape
        # (findings item 472).
        existing = _same_seat(session, person_id, entity_id, role,
                              since or (None if until else held_on or source_date), until)
        if existing and has_ended(existing.get("until")):
            session.run(
                """
                MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                WHERE r.role = $role AND r.until = $until
                SET r.last_scraped_at = $now, r.since = COALESCE(r.since, $since)
                """,
                pid=person_id, eid=entity_id, role=existing["role"], until=existing["until"],
                now=now, since=since)
            return
        if existing:
            # One seat; the earlier of the two starts (the finer of one date at
            # two precisions) — a Form 3 three days after Wikidata's
            # appointment day used to open a second "Director" seat. An end
            # that was announced for a day ahead stays on it.
            label = _take_over_if_more_credible(session, person_id, entity_id, existing, role, credibility_score,
                                                source_id, source_url, source_date, read_from)
            session.run(
                f"""
                MATCH (p:Person {{id: $pid}})-[r:HAS_ROLE]->(e:Entity {{id: $eid}})
                WHERE r.role = $role AND {not_ended("r")}
                SET r.last_scraped_at = $now,
                    r.source_url  = COALESCE($surl,  r.source_url),
                    r.source_date = COALESCE($sdate, r.source_date),
                    r.since       = $start
                """,
                pid=person_id, eid=entity_id, role=label, now=now,
                surl=source_url, sdate=source_date,
                start=combined_start(existing.get("since"), since),
            )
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
            pid=person_id, eid=entity_id, role=role, since=since, until=until, until_surl=end_url,
            sid=source_id, score=credibility_score, rfrom=read_from,
            surl=source_url, sdate=source_date, now=now,
        )
    if until is None:
        end_seats_at_death(person_id)      # an old Form 4 of someone since dead opens no seat


#: a seat on the board, as `roles.canonical_role` has it
_ON_THE_BOARD = {"director", "chairman", "vice chairman"}


def _ends_with(role: str | None, seat: str | None, keeps: Collection[str] = ()) -> bool:
    """Whether who leaves ``role`` leaves this seat (`_close_role_sec`). "SVP, GC
    and Secretary" is the general counsel's; who is "Chair and CEO" may stay the
    chair. A role in its own words is compared job by job (`officer_title.gives_up`)."""
    kind, offices = canonical_role(seat), [canonical_role(office) for office in named_offices(seat or "")]
    if role in (None, "", EVERY_OFFICE, OTHER_OFFICE) and is_founder_role(seat):
        return False
    if role == EVERY_OFFICE:
        return kind not in _ON_THE_BOARD and not (offices and _ON_THE_BOARD.issuperset(offices))
    if role == OTHER_OFFICE:
        return not offices and kind != "director"
    return not role or canonical_role(role) == kind or offices == [canonical_role(role)] or gives_up(role, seat or "", keeps)


def _close_role_sec(person_id: str, entity_id: str, until: str, role: str | None = None,
                    source_id: str | None = None, source_url: str | None = None,
                    source_date: str | None = None, credibility_score: int = 98,
                    read_from: str | None = None, read_by_model: str | None = None, filing_type: str | None = None,
                    newer: Collection[str] = (), later: Collection[str] = (), keeps: Collection[str] = ()) -> int:
    """End the person's open seat(s) at the company on `until`.

    ``read_from``: how the departure was read — a "Former …" Form 4 is a
    field, an 8-K Item 5.02 is narrative (a name, a verb and a date out of
    an announcement's sentence). Recorded on the closing claim only; the seat
    keeps the grade of whoever drew it. ``filing_type``: the record that
    stated the departure ("Form 4", "8-K"), on that claim likewise, as
    ``read_by_model``, the language model whose reading of it counts
    (`departure_reader`).

    The one statutory statement of a departure: a "Former …" Form 4 or an 8-K
    Item 5.02 naming the person. With `role`, only that seat is closed (Tim
    Cook leaves the CEO seat and keeps the board one); without it, every open
    seat but a founder's (`roles.is_founder_role`: nobody leaves having founded
    the company). Two roles are kinds of seats: `officer_title.OTHER_OFFICE` is what
    the graph has no name for (Mark Nelson is no longer Chevron's "Executive Vice
    President, Oil, Products & Gas" and stays its Vice Chairman), `EVERY_OFFICE`
    everything but the board (Vicki Hollub retired and is still a director of
    Occidental). ``keeps``: the posts the statement says the person goes on in, as
    it words them. Never creates a person or a seat — a departure we cannot attach to
    a listed person is not written. Returns the number of seats closed.

    A seat that cites a filing in ``later`` stays open: the person reported
    about a day after the departure, and the seat is what the report says they
    are (`sec_insiders.fetch_departures`). 33 of the 58 seats an 8-K had ended
    on dev were still held (findings item 471).

    A seat whose end was only announced (`edge_filters.not_ended`: December's
    8-K says February) takes the day this statement gives: the company moved
    it, or the person left sooner. Not when a filing in ``newer`` announced
    that end — the links of the filings that came after this statement's, and
    its own (`sec_insiders.fetch_departures`): the newest word stands, in an
    update as in a rebuild (findings item 415).
    """
    now = datetime.now(timezone.utc).isoformat()
    with db.get_session() as session:
        # Only a seat that began before the departure: a 2022 8-K about
        # someone who returned in 2024 closed the new seat with an end before
        # its start — absent in every year — and the next scrape reopened it.
        # One that begins on the day is the one the person changed to.
        rows = session.run(
            f"""
            MATCH (p:Person {{id: $pid}})-[r:HAS_ROLE]->(e:Entity {{id: $eid}})
            WHERE {not_ended("r")} AND (r.since IS NULL OR r.since < $until)
            RETURN r.role AS role, r.until AS until, r.until_source_url AS said_by, r.source_url AS cites
            """,
            pid=person_id, eid=entity_id, until=until)
        seats = [(r["role"], r.get("until")) for r in rows
                 if _ends_with(role, r["role"], keeps) and r.get("cites") not in later
                 and not (r.get("until") and (r["until"] == until or r["said_by"] in newer))]
        for seat, announced in seats:
            # The seat keeps the citation of whoever drew it; the departure
            # is cited beside it (`until_source_url`). Until 2026-10-25 the
            # closing filing's URL and date replaced the seat's own.
            session.run(
                """
                MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                WHERE r.role = $role AND ((r.until IS NULL AND $announced IS NULL) OR r.until = $announced)
                  AND (r.since IS NULL OR r.since < $until)
                SET r.until = $until, r.last_scraped_at = $now,
                    r.until_source_url = COALESCE($surl, r.until_source_url)
                """,
                pid=person_id, eid=entity_id, role=seat, until=until, now=now,
                surl=source_url, announced=announced)
    if source_id:
        # each seat has a claim of its own: a departure without a role ended both of a chief
        # executive on the board, and one claim said so (findings item 423)
        for seat, _ in seats:
            close_role_claim(from_id=person_id, to_id=entity_id, source_id=source_id, role=seat,
                             until=until, until_source_url=source_url, until_read_from=read_from,
                             until_read_by_model=read_by_model,
                             source_date=source_date, filing_type=filing_type,
                             credibility_score=credibility_score)
    return len(seats)


def mark_ex21_stale(holder_ids, current_url: str, as_of: str) -> int:
    """Dim the subsidiary edges the newest Exhibit 21/8.1 no longer lists.

    The 13F rule for the annual lists: a subsidiary missing from the newer
    list was perhaps sold, perhaps only too small to list (an exhibit need not
    name insignificant ones) — silence is not an end date, so it is flagged
    ``stale``, never closed. Before, it stayed current in every later year.

    ``holder_ids``: the filer and the intermediate parents this list placed
    subsidiaries under — the edges an exhibit of this filer drew hang off
    them. An edge counts when one of this filer's exhibits drew it (its
    ``source_url`` is under the filer's EDGAR folder), not the one just read,
    and it is as of an earlier year. A re-listed subsidiary heals itself: the
    upsert sets ``stale = false``.
    """
    import re as _re
    m = _re.match(r"(https?://www\.sec\.gov/Archives/edgar/data/\d+/)", current_url or "")
    if not m or not as_of:
        return 0
    marked = 0
    with db.get_session() as session:
        for hid in sorted(set(holder_ids)):
            rows = session.run(
                """MATCH (a:Entity {id: $h})-[r:OWNS]->(b:Entity)
                   WHERE (r.filing_type = 'EX-21' OR r.filing_type = 'EX-8.1')
                     AND r.until IS NULL AND COALESCE(r.stale, false) = false
                     AND r.source_url STARTS WITH $prefix AND r.source_url <> $url
                     AND r.source_date < $as_of
                   SET r.stale = true, r.stale_reason = 'ex21_not_listed',
                       r.stale_since = $as_of, r.stale_source_url = $url
                   RETURN count(r) AS n""",
                h=hid, prefix=m.group(1), url=current_url, as_of=as_of)
            marked += sum(int(r.get("n") or 0) for r in rows)
    return marked


def mark_13f_stale(company_id: str, period: str) -> int:
    """Dim the 13F holder edges the quarter just ingested did not confirm.

    A 13F seller never states an exit — the position simply vanishes from the
    manager's next filing, and silence is not a statement. So an edge whose
    ``source_date`` (the latest filing period — ``since`` keeps the first-seen
    quarter as a lower bound, ``since_basis = first_reported``; only
    source_date moves on refresh) predates the period just read is flagged
    ``stale`` (dimmed in the panel, and in time travel after that date),
    never closed: writing ``until`` would assert an end date
    nobody filed. One direction only — the upsert already sets
    ``stale = false`` on every edge the new quarter touched, so a filer that
    reappears heals itself.
    """
    with db.get_session() as session:
        rows = list(session.run(
            """MATCH (b:Entity {id: $id})<-[r:OWNS]-(a)
               WHERE r.filing_type = '13F' AND r.until IS NULL
                 AND r.source_date < $period
                 AND COALESCE(r.stale, false) = false
               RETURN a.id AS aid, labels(a)[0] AS alabel""",
            id=company_id, period=period))
        for r in rows:
            # Labelled anchor — a filer may be a fund (Entity) or a person, and
            # the label came back with the row; unlabelled it scans every vertex.
            session.run(
                f"""MATCH (a:{label_or_entity(r.get("alabel"))} {{id: $a}})-[r:OWNS]->(b:Entity {{id: $b}})
                   WHERE r.filing_type = '13F' AND r.until IS NULL
                     AND r.source_date < $period
                   SET r.stale = true, r.stale_reason = '13f_not_confirmed',
                       r.stale_since = $period, r.stale_source_url = null""",
                a=r["aid"], b=company_id, period=period)
    return len(rows)
