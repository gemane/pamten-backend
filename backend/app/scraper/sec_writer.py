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
import unicodedata
import uuid
from datetime import datetime, timezone

from app import same_person
from app.roles import canonical_role, combined_start, end_seats_at_death
from app.co_filers import encode as co_filers_text
from app.claims import KIND_OWNS, KIND_ROLE, claims_for, close_role_claim, record_claim
from app.database import db
from app.db.anchors import label_or_entity
from app.searchable import searchable
from app.scraper.edge_schema import OWNS_PROPS, PASSED_TO_ESTATE, READ_FIELD, STALE_CLEAR, STALE_CLEAR_CYPHER, STALE_CLEAR_SQL, edge_create_clause, owns_props
from app.scraper.graph_writer import _now_iso, _record_edge_parties, _relabel_if_more_credible, _same_seat
from app.scraper.mapper import coherent_ownership_type, normalize_cik, normalize_entity_name
from app.scraper.owns_merge import ANSWER_FIELDS, SINCE_FIELDS, combine_since, outranks
from app.share_class import of_another_class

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


def _member_key(name: str, cik: str | None) -> str:
    """Both identifiers for one party, encoded "cik|name".

    EDGAR gives a CIK only to members that are registrants — of AB InBev's nine
    reporting persons exactly one is — and pre-2024 filings carry names alone.
    Keeping both, and matching on either, is what lets a member that has a CIK in
    a post-2024 XML filing still match itself in an older SGML amendment.

    Encoded as a string rather than kept as a dict because the roster is stored
    on the node, and ArcadeDB rejects a property whose list contains maps
    ("InvalidPropertyType - Property values can not contain map values"). A list
    of scalars is fine — `interest_types` on PSC edges is the precedent.
    """
    from app.scraper.sec_client import _cik_int
    # Fold diacritics before normalising. EDGAR writes these names in ASCII —
    # "Eugenie Patri Sebastien S.A.", "BRC S.a R.L." — while every other source
    # accents them, and `normalize_entity_name` preserves accents, so the same
    # party would otherwise key two different ways ('brc rl' vs 'brc sà rl').
    # Folded here rather than in the shared normaliser: that one drives entity
    # dedup graph-wide and changing it is a separate decision.
    folded = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    norm = normalize_entity_name(folded) or folded.strip().lower()
    return f"{_cik_int(cik).zfill(10) if cik else ''}|{norm}"


def _split_member_key(key: str) -> tuple:
    cik, _, norm = (key or "").partition("|")
    return (cik or None), norm


def _same_member(a: str, b: str) -> bool:
    """One party seen twice. Either identifier suffices, because which one a
    filing carries depends on the era it was filed in."""
    a_cik, a_name = _split_member_key(a)
    b_cik, b_name = _split_member_key(b)
    if a_cik and b_cik:
        return a_cik == b_cik
    return bool(a_name) and a_name == b_name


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


#: what a 13D filing group is (findings item 103, the user's choice of
#: 2026-11-11): a voting pact names an agreement over the votes; every other
#: joint statement is one holder with its affiliates filing together
VOTING_PACT, JOINT_FILING = "voting_pact", "joint_filing"


def _voting_group_name(size: int, kind: str = VOTING_PACT, filer: str | None = None) -> str:
    """What a filing group is called: what it is, and how many are in it — a
    joint filing by its filer ("Joint filing · Berkshire Hathaway Inc. and 7
    affiliates")."""
    if kind == JOINT_FILING and filer:
        others = size - 1
        return f"Joint filing · {filer}" + (f" and {others} affiliate{'s' if others != 1 else ''}" if others else "")
    return f"Voting group · {size} parties" if size != 1 else "Voting group · 1 party"


def _group_of_roster(session, subject_id: str, roster: list, file_date: str | None = None,
                     continues: list | None = None, share_class: str | None = None) -> tuple[str | None, str | None]:
    """(id, day) of the group over ``subject_id`` that ``roster`` is — the one
    sharing the most parties among those whose rosters match — and the filing
    day of the newest statement its holding carries; (None, None) for none.

    A group is told by its parties and the shares it reports on: one whose
    newest statement is about another class than ``share_class``, the title on
    the statement's cover, is not it, whoever files (findings item 358). A
    family with two classes files one Schedule 13D for each: Bio-Rad's for
    Class A by two parties, for Class B, 97.2 % of it, by the same two and two
    more. Told by the roster alone, one replaced the other.

    Where no roster matches, the group is found by its SCHEDULE (findings item
    335): a group is one Schedule 13D and its amendments, whoever files them.
    Bio-Rad's Amendment No. 6 was Alice N. Schwartz's with her trust; she died,
    and Amendment No. 9 is Norman D. Schwartz's with the trusts he now is
    trustee of — one party shared of two, so no roster match, and the same
    block stood under two groups. Symbotic's Amendment No. 3 was Janet L.
    Cohen's, No. 4 is her co-trustee David A. Ladensohn's. Each amendment
    names the statements it continues by their filing days (``continues``,
    `sec_13dg_text.continued_days`), so:

    - a statement that continues the day a group's holding carries IS that
      group's next statement;
    - a statement of ``file_date`` that a group's own statement continues
      (the days kept on the node, ``continued_days``) is that group's older one.

    Either way they share a party as well: the days are read from prose, and
    a date of another kind in the passage must not join two schedules."""
    best, best_shared, days, rosters, chains, held = None, 0, {}, {}, {}, {}
    # a group with an ended holding beside the open one speaks by the newer, which comes last
    for row in sorted(session.run(
            """MATCH (g:VotingGroup)-[r:OWNS]->(s:Entity {id: $sid})
               RETURN g.id AS id, g.member_keys AS roster, g.continued_days AS chain,
                      r.source_date AS day, r.share_class AS held""", sid=subject_id), key=lambda r: str(r.get("day") or "")):
        gid = row["id"]
        days[gid], held[gid] = str(row.get("day") or "")[:10], row.get("held")
        rosters[gid], chains[gid] = row["roster"] or [], row.get("chain") or []
    newest_first = sorted((g for g in days if not of_another_class(share_class, held[g])), key=lambda g: days[g], reverse=True)
    for gid in newest_first:
        if _rosters_match(roster, rosters[gid]):
            shared = _roster_overlap(roster, rosters[gid])
            if shared > best_shared:
                best, best_shared = gid, shared
    if not best:
        mine, own_day = set(continues or []), str(file_date or "")[:10]
        for gid in newest_first:
            same_schedule = days[gid] in mine or (own_day and own_day in chains[gid])
            if same_schedule and _roster_overlap(roster, rosters[gid]):
                best = gid
                break
    return best, (days.get(best) or None) if best else None


def newer_group_of(subject_id: str, roster: list, file_date: str | None,
                   share_class: str | None = None) -> tuple[str, str] | None:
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
        # … or by its schedule: a statement the group's own names among those it continues (item 335)
        gid, day = _group_of_roster(session, subject_id, roster, file_date=file_date, share_class=share_class)
    return (gid, day) if gid and day and day > str(file_date)[:10] else None


def _upsert_voting_group(subject_id: str, subject_name: str, roster: list,
                         source_id: str, kind: str = VOTING_PACT, filer: str | None = None,
                         continues: list | None = None, share_class: str | None = None) -> str:
    """The node standing for a 13D filing group, found by its roster — or by
    its schedule, where the lead filer and the roster changed (``continues``,
    the filing days of the statements this one says it continues:
    `_group_of_roster`, findings item 335) — among the groups that report on the
    same shares (``share_class``, the title on the cover, item 358).

    Deliberately not routed through `_upsert_entity_by_name`: that resolves on
    `name_normalized`, so two groups whose names normalise alike would silently
    become one. Identity here is the set of parties, matched by overlap against
    the groups already pointing at this same subject.
    """
    now = _now_iso()
    with db.get_session() as session:
        best = _group_of_roster(session, subject_id, roster, continues=continues, share_class=share_class)[0]
        # the statements this one continues, by their filing days: what an
        # older statement of the schedule, read later, is known by (item 335)
        chain = sorted({str(d)[:10] for d in continues or []})

        # Named for what it is and how big, not for the company it holds: the
        # panel already shows whose shares these are, and "Voting group —
        # Anheuser-Busch InBev SA/NV" reads as though the group were a
        # subsidiary of it. Uniqueness is not needed — groups are found by their
        # roster (above) and excluded from name-based dedup — so the count can
        # sit in the name, where it is the most useful thing to say.
        name = _voting_group_name(len(roster), kind, filer)
        # The DISPLAY name says what the thing is and how big it is, and that is
        # all a reader wants on a row; the matching key carries the subject, so
        # two nine-party groups over different companies never share one
        # (search's exact-name path reads it). Deliberately not
        # `normalize_entity_name(name)`: display and identity answer different
        # questions here.
        norm = f"voting group {normalize_entity_name(subject_name) or subject_name.lower()}"
        # Searchable by the company too — "anheuser voting" should find it, and
        # a bare "Voting group · 9 parties" in a result list says nothing about
        # whose shares are involved.
        search_text = searchable(name, subject_name)

        if best:
            # Same agreement, new roster: parties join and leave, and the node
            # should follow rather than fork. The name follows the count.
            session.run("""MATCH (g:VotingGroup {id: $id})
                           SET g.member_keys = $roster, g.name = $name,
                               g.name_normalized = $norm, g.search_text = $stext,
                               g.kind = $kind, g.continued_days = $chain, g.last_scraped_at = $now""",
                        id=best, roster=roster, name=name, norm=norm,
                        stext=search_text, kind=kind, chain=chain, now=now)
            return best
        gid = str(uuid.uuid4())
        session.run(
            f"""CREATE (g:VotingGroup {{
                    id: $id, name: $name, name_normalized: $norm, search_text: $stext,
                    type: '{VOTING_GROUP_TYPE}', kind: $kind, member_keys: $roster,
                    continued_days: $chain, source_id: $src, last_scraped_at: $now,
                    created_at: $now, description: $desc
                }})""",
            id=gid, name=name, norm=norm, stext=search_text, kind=kind,
            roster=roster, chain=chain, src=source_id, now=now,
            desc=(f"Parties acting together under a shareholders' or voting agreement "
                  f"reported to the SEC on Schedule 13D concerning {subject_name}." if kind == VOTING_PACT else
                  f"{filer or 'A holder'} and its affiliates, reporting one holding of {subject_name} "
                  f"together on Schedule 13D — no agreement over the votes is stated."))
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
            """MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup {id: $gid})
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
            """MATCH (m)-[:MEMBER_OF]->(g:VotingGroup {id: $gid})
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
                                 filer_label: str) -> None:
    """Delete the filer's own bloc edge, now that the group carries it.

    Only an edge with no stake: the bloc rows are exactly the ones written with
    `stake_percent` null (a group member can rarely dispose of anything alone),
    while a member that also reports a real holding of its own keeps it.
    """
    with db.get_session() as session:
        session.run(
            f"""MATCH (a:{filer_label} {{id: $fid}})-[r:OWNS]->(b:Entity {{id: $sid}})
                WHERE r.source_id = $src AND r.stake_percent IS NULL
                  AND r.until IS NULL
                  AND (r.filing_type IS NULL OR r.filing_type STARTS WITH '13D')
                DELETE r""",
            fid=filer_id, sid=subject_id, src=source_id)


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


#: the filing types of a holding read from the issuer's ownership table — its
#: proxy, or a 10-K/A whose Part III stands in for it (= `proxy_statement.TABLE_FORMS`)
TABLE_FILING_TYPES = frozenset({"DEF 14A", "10-K/A"})


def is_table_filing(filing_type: str | None) -> bool:
    """A holding read from the issuer's ownership table (findings item 86)."""
    return (filing_type or "").strip().upper() in TABLE_FILING_TYPES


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
    if not existing and until is None:
        # The spell the dissolution rule closed (app.dissolution) is still
        # the one a filing from before the end describes: re-read, it is
        # updated, not drawn again beside the closed one — once per scrape,
        # as the rebuild's Altaba re-reads would have. The update states
        # the filing's open end; the scrape scope closes it again
        # (graph_writer._end_dissolved_after_scrape).
        existing = _dissolution_closed(session, owner_label, owner_id, owned_id,
                                       dated, source_id=source_id)
        if existing:
            active_only = f"AND r.until_reason = '{existing['r'].get('until_reason')}'"
    return existing, active_only


def _refresh_own_edge(session, owner_label: str, owner_id: str, owned_id: str, active_only: str,
                      held, bag: dict) -> None:
    """Write a filing onto the edge this source already drew for the pair
    (``held``, found again by ``active_only``): the values of ``bag`` — the
    full property bag `_write_owns_sec` built from its arguments — with the
    start combined with the one the edge has."""
    # The start: combined with what the edge has, earliest wins (an
    # amendment's lower bound never replaces an original's stated day).
    started = combine_since({f: held.get(f) for f in SINCE_FIELDS},
                            {"since": bag["since"], "since_basis": bag["since_basis"],
                             "since_source_url": bag["since_source_url"]})
    # Refresh last_scraped_at and backfill the specific record URL/date
    # onto edges created before provenance (COALESCE keeps existing
    # values when this scrape didn't yield a URL). The stake and its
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
            r.stale       = false, r.stale_since = null,
            r.stale_reason = null, r.stale_source_url = null,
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
            r.shares           = COALESCE($shares, r.shares),
            // derived from the count just replaced: the finishing step sets
            // it again (company_share.mark_all, findings item 176)
            r.company_percent = null, r.company_shares = null, r.company_as_of = null,
            // an estimate across a share merger stood in for this statement
            // (merger_share.mark_all, findings item 309)
            r.merger_percent = null, r.merger_target_percent = null, r.merger_target_name = null,
            r.merger_day = null, r.merger_source_url = null,
            r.shares_outstanding = COALESCE($shtotal, r.shares_outstanding),
            r.denominator_date   = $ddate,
            // what the statement filed, beside a recalculated stake: this write's, or none
            r.filed_stake_percent = $filed,
            r.event_date         = $edate,
            // the statement's other reporting persons: this write's, or none
            r.co_filers          = $cof,
            // the issued shares among the count: this statement's, or none
            r.held_shares        = $held,
            r.held_percent       = $heldp,
            r.voting_shares    = COALESCE($vshares, r.voting_shares),
            r.value_usd        = COALESCE($vusd, r.value_usd),
            r.filing_type      = COALESCE($ftype, r.filing_type),
            r.read_from        = $rfrom,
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
        oid=owner_id, nid=owned_id, sid=bag["source_id"], now=bag["last_scraped_at"],
        surl=bag["source_url"], sdate=bag["source_date"], until=bag["until"],
        stake=bag["stake_percent"], bound=bag["stake_is_upper_bound"], otype=bag["ownership_type"],
        contra=bag["count_contradicts_percent"],
        vote=bag["voting_power_pct"], bloc=bag["bloc_percent"], sclass=bag["share_class"], skind=bag["security_kind"],
        shares=bag["shares"], shtotal=bag["shares_outstanding"], vshares=bag["voting_shares"],
        ddate=bag["denominator_date"], edate=bag["event_date"], cof=bag["co_filers"],
        filed=bag["filed_stake_percent"],
        held=bag["held_shares"], heldp=bag["held_percent"],
        vusd=bag["value_usd"], ftype=bag["filing_type"], rfrom=bag["read_from"],
        doi=bag["direct_or_indirect"], sbasis=bag["structure_basis"],
        csince=started["since"], cbasis=started["since_basis"],
        csurl=started["since_source_url"],
    )


_ACCESSION = re.compile(r"(\d{10}-\d{2}-\d{6})")


def statement_accession(url: str | None) -> str | None:
    """The accession number in a filing's URL — the statement itself, whoever's
    folder the URL goes through (the issuer side reads Berkshire's 13G/A on
    Lennar under Lennar's CIK, the filer side under Berkshire's)."""
    m = _ACCESSION.search(url or "")
    return m.group(1) if m else None


def _kept_restatement(owner_label: str, owner_id: str, owned_id: str, source_id: str,
                      source_url: str | None, shares) -> dict | None:
    """The restated stake to keep when a write states the SAME statement the
    open edge already carries re-divided by a newer total (findings item 208).

    Only the issuer side sees every statement about a company and so the
    newest total of the class (`sec_13dg._restate_against_newest_denominator`);
    the filer side reads one statement and writes its filed percent. The two
    took turns on one claim — Berkshire's 13G/A on Lennar read 12.5 % from
    Berkshire's scrape and 12.3709 % from Lennar's — and every turn was a
    stake change in the history: 12.5 → 12.3709 → 12.5 → 12.3709 in one
    rebuild, two rows identical. The restatement is the later knowledge about
    the same count: a write of that count from that statement keeps it. A
    different statement, or another count, is a new figure and is written."""
    acc = statement_accession(source_url)
    if not acc:
        return None
    fields = ("stake_percent", "shares", "shares_outstanding", "denominator_date", "source_url")
    try:
        with db.get_session() as session:
            rec = session.run(
                f"""MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                    WHERE r.source_id = $sid AND r.until IS NULL AND r.denominator_date IS NOT NULL
                    RETURN r.stake_percent AS stake_percent, r.shares AS shares,
                           r.shares_outstanding AS shares_outstanding,
                           r.denominator_date AS denominator_date, r.source_url AS source_url
                    LIMIT 1""", oid=owner_id, nid=owned_id, sid=source_id).single()
        row = {f: rec.get(f) for f in fields} if rec else None
        if (not row or not isinstance(row["stake_percent"], (int, float)) or not row["shares_outstanding"]
                or not isinstance(row["source_url"], str) or statement_accession(row["source_url"]) != acc
                or not isinstance(row["shares"], (int, float)) or abs(row["shares"] - float(shares)) > 0.5):
            return None
    except Exception as exc:  # noqa: BLE001 - the write goes on with what it read
        log.warning("SEC: the restated stake of %s -> %s was not read: %s", owner_id, owned_id, exc)
        return None
    log.info("SEC: %s -> %s keeps its restated %s %% (against the %s total) over the filed figure",
             owner_id, owned_id, row["stake_percent"], row["denominator_date"])
    return row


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


def _write_owns_sec(owner_id: str, owned_id: str, source_id: str,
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
                     since_source_url: str | None = None,
                     filed_figure_only: bool = False,
                     filed_stake_percent: float | None = None,
                     co_filers: list | None = None,
                     held_shares: int | None = None,
                     held_percent: float | None = None,
                     stake_is_upper_bound: bool = False,
                     count_contradicts_percent: bool = False):
    """Create or update an OWNS edge with SEC EDGAR attribution.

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
    grade is the edge's).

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
    if filed_figure_only and denominator_date is None and stake_percent is not None and shares:
        kept = _kept_restatement(label_or_entity(owner_label), owner_id, owned_id, source_id,
                                 source_url, shares)
        if kept:
            from app.scraper.mapper import derive_ownership_type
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
            # knowledge too (HELD below), kept for the same statement and count
            was = _kept_held(label_or_entity(owner_label), owner_id, owned_id, source_id, source_url, shares, held_shares)
            held_percent = was if was is not None else held_percent
    if not count_contradicts_percent and shares and stake_percent is not None and until is None:
        # a verdict on THIS statement and count stays with them, whoever writes them again
        count_contradicts_percent = _kept_contradiction(
            label_or_entity(owner_label), owner_id, owned_id, source_id, source_url, shares)
    ownership_type = coherent_ownership_type(stake_percent, ownership_type)
    # true or absent, as the other marks of a holding are (never false)
    upper_bound = True if stake_is_upper_bound and stake_percent and not denominator_date else None
    contradicts = True if count_contradicts_percent and until is None else None
    if since_date:
        since, basis = since_date, since_basis
    else:
        since, basis = (file_date if filing_dates_the_stake else None), None
    record_claim(kind=KIND_OWNS, from_id=owner_id, to_id=owned_id, source_id=source_id,
                 stake_percent=stake_percent, ownership_type=ownership_type,
                 voting_power_pct=voting_power_pct, bloc_percent=bloc_percent,
                 share_class=share_class, shares=shares,
                 shares_outstanding=shares_outstanding, voting_shares=voting_shares,
                 denominator_date=denominator_date, event_date=event_date,
                 since=since, since_basis=basis, until=until, source_url=source_url,
                 source_date=file_date, credibility_score=credibility_score,
                 filing_type=filing_type, structure_basis=structure_basis,
                 read_from=read_from, since_source_url=since_source_url,
                 co_filers=co_filers_text(co_filers),
                 stake_is_upper_bound=upper_bound,
                 filed_stake_percent=filed_stake_percent if denominator_date else None)
    # Claims-only sources assert but do not draw (see sources.edge_writes_suppressed).
    from app.scraper.sources import edge_writes_suppressed
    if edge_writes_suppressed(source_id):
        return None
    owner_label = label_or_entity(owner_label)        # Entity, Person or VotingGroup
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
        read_from=read_from, stale=False,
        co_filers=co_filers_text(co_filers),
        stake_is_upper_bound=upper_bound,
        count_contradicts_percent=contradicts,
        held_shares=held_shares, held_percent=held_percent if held_shares is not None else None,
        security_kind=_security_kind(share_class, owned_id),
    )
    create_clause = edge_create_clause(OWNS_PROPS)
    with db.get_session() as session:
        existing, active_only = _own_edge(session, owner_label, owner_id, owned_id, source_id,
                                          until, since or file_date)
        if existing:
            if existing["r"].get("until_reason") == PASSED_TO_ESTATE:
                # the one rule nothing filed later can undo: the statement is
                # updated and stays ended, also in a run that lost the estate's
                bag["until"] = existing["r"].get("until")
            _refresh_own_edge(session, owner_label, owner_id, owned_id, active_only, existing["r"], bag)
            return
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
            return
        session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}}), (b:Entity {{id: $nid}})
            CREATE (a)-[:OWNS {{{create_clause}}}]->(b)
            """,
            oid=owner_id, nid=owned_id, **bag,
        )


def _dissolution_closed(session, owner_label: str, owner_id: str, owned_id: str,
                        dated: str | None, source_id: str | None = None):
    """The pair's edge a rule closed (`_RULE_CLOSED`: the dissolution rule,
    or the parent's statement taking over — findings item 34), when a filing
    dated `dated` falls inside it (no date: it does) — or None. The dates are
    compared in Python: Cypher coerces ISO strings."""
    by_source = "AND r.source_id = $sid" if source_id else ""
    for row in session.run(
            f"""
            MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
            WHERE r.until_reason IN $reasons {by_source} RETURN r
            """,
            oid=owner_id, nid=owned_id, sid=source_id, reasons=list(_RULE_CLOSED)):
        end = row["r"].get("until")
        # … and whatever is filed late about a dead person's holding is of the
        # time before their estate took it over
        if not dated or not end or str(dated)[:10] <= str(end)[:10] \
                or row["r"].get("until_reason") == PASSED_TO_ESTATE:
            return row
    return None


FINAL_REPORT = "final_report"


def upsert_filer_holding(owner_id: str, owned_id: str, source_id: str, holding: dict):
    """Write one holding read on the FILER's side (`sec_holdings.fetch_filer_holdings`).

    The one place those rows are written from. Two runners wrote them, each with
    its own list of arguments, and a field the reader gained reached one or
    neither: the bloc's voting power, the filing type, the share class and the
    counts each went missing from one of them (findings items 98, 157, 176,
    191), and the held shares from both — `r.held_shares` is this statement's
    or none, so a holder scraped after its issuer took them off the edge again
    (findings item 261)."""
    return _upsert_owns_sec(
        owner_id=owner_id, owned_id=owned_id, source_id=source_id,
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


def _kept_held(owner_label: str, owner_id: str, owned_id: str, source_id: str,
               source_url: str | None, shares, held_shares) -> float | None:
    """The `held_percent` the open edge carries for THIS statement, count and
    held shares — the issuer side's, against the class's newest total; the
    filer side reads one statement and knows only its own (`_kept_restatement`
    is the same for the stake). None: nothing to keep."""
    acc = statement_accession(source_url)
    if not acc:
        return None
    try:
        with db.get_session() as session:
            rec = session.run(
                f"""MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                    WHERE r.source_id = $sid AND r.until IS NULL AND r.held_percent IS NOT NULL
                    RETURN r.held_percent AS held_percent, r.held_shares AS held_shares,
                           r.shares AS shares, r.source_url AS source_url LIMIT 1""",
                oid=owner_id, nid=owned_id, sid=source_id).single()
    except Exception as exc:
        log.debug("SEC: the held shares of %s → %s could not be read: %s", owner_id, owned_id, exc)
        return None
    if not rec or statement_accession(rec.get("source_url")) != acc:
        return None
    if _same_count(rec.get("shares"), shares) and _same_count(rec.get("held_shares"), held_shares):
        return rec.get("held_percent")
    return None


def _kept_contradiction(owner_label: str, owner_id: str, owned_id: str, source_id: str,
                        source_url: str | None, shares) -> bool:
    """Whether the open edge carries `count_contradicts_percent` for THIS
    statement and count. The verdict needs the issuer's own share counts and
    a second holder of the class (`sec_13dg._count_contradicts_percent`): the
    issuer's full scrape has both, the holder's own scrape reads one
    statement and the table pass the few filed since the table
    (`_kept_restatement` is the same for the stake). Without it the mark went
    with whichever wrote last (findings item 289; item 322 was the same
    statement stored two ways by two readings)."""
    acc = statement_accession(source_url)
    if not acc:
        return False
    try:
        with db.get_session() as session:
            rec = session.run(
                f"""MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                    WHERE r.source_id = $sid AND r.count_contradicts_percent = true
                    RETURN r.shares AS shares, r.source_url AS source_url LIMIT 1""",
                oid=owner_id, nid=owned_id, sid=source_id).single()
    except Exception as exc:
        log.debug("SEC: the mark on %s → %s could not be read: %s", owner_id, owned_id, exc)
        return False
    return bool(rec and statement_accession(rec.get("source_url")) == acc
                and _same_count(rec.get("shares"), shares))


def _same_count(a, b) -> bool:
    try:
        return a is not None and b is not None and int(a) == int(b)
    except (TypeError, ValueError):
        return False


def _upsert_owns_sec(*args, final_report: str | None = None, **kwargs):
    """Create or update an OWNS edge with SEC EDGAR attribution — see
    `_write_owns_sec`, which takes the same arguments.

    ``final_report``: the day a 13D/G that is the filer's LAST report speaks
    for (Item 5 ticked, "5 percent or less" — findings item 35). The holding
    stays open with its stake, as the filing states it, but is dimmed from that
    day with `stale_reason = final_report`: the filer reports no more, and
    nothing says it sold. BlackRock, Inc.'s 13G/A on Tesla of 2026-10-27 (4.96 %,
    as of 2026-09-30) stood as a current holding. A later report that is not
    final clears the mark with the rest of the stale fields."""
    result = _write_owns_sec(*args, **kwargs)
    if final_report:
        import inspect
        bound = inspect.signature(_write_owns_sec).bind(*args, **kwargs)
        bound.apply_defaults()
        a = bound.arguments
        _mark_final_report(a["owner_id"], a["owned_id"], a["source_id"],
                           label_or_entity(a["owner_label"]), final_report,
                           a["file_date"], a["source_url"])
    return result


def _mark_final_report(owner_id: str, owned_id: str, source_id: str, owner_label: str,
                       day: str, file_date: str | None, source_url: str | None) -> None:
    """Dim the pair's open SEC edge as the filer's final report — only when
    the edge carries THIS filing (its `source_date`); a newer statement already
    on it is the current word. Dates are compared in Python."""
    with db.get_session() as session:
        for row in session.run(
                f"""MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                    WHERE r.source_id = $sid AND r.until IS NULL RETURN r.source_date AS sd""",
                oid=owner_id, nid=owned_id, sid=source_id):
            if file_date and str(row.get("sd") or "")[:10] != str(file_date)[:10]:
                return
        session.run(
            f"""MATCH (a:{owner_label} {{id: $oid}})-[r:OWNS]->(b:Entity {{id: $nid}})
                WHERE r.source_id = $sid AND r.until IS NULL
                SET r.stale = true, r.stale_reason = $why, r.stale_since = $day,
                    r.stale_source_url = $url""",
            oid=owner_id, nid=owned_id, sid=source_id, why=FINAL_REPORT,
            day=str(day)[:10], url=source_url)


#: why a holding's spell ended because its parent's statement took over
#: (`close_reported_by_parent`)
REPORTED_BY_PARENT = "reported_by_parent"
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
#: rule closes it again after the scrape (app.dissolution, the parent rule,
#: the class end, the issuer's table)
#: why a holding's spell ended because the issuer's own ownership table no
#: longer names the holder (`close_absent_from_table`, findings item 99)
NOT_IN_TABLE = "not_in_issuer_table"
_RULE_CLOSED = ("dissolution", "merged", "split", REPORTED_BY_PARENT, CLASS_ENDED, NOT_IN_TABLE, PASSED_TO_ESTATE)


def _statement_day(edge: dict) -> str:
    """The day a 13D/G statement was made: its filing date."""
    return str(edge.get("source_date") or "")[:10]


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

    Scope: the owners of ``owned_id``, the companies ``parent_id``'s
    subsidiaries report, or the whole graph (neither). Returns how many
    holdings it closed. Dates are compared in Python (Cypher coerces ISO
    strings)."""
    from app.scraper.maintenance import restatement_family
    sid = "sec-edgar"
    with db.get_session() as session:
        if owned_id:
            targets = [owned_id]
        elif parent_id:
            targets = sorted({r["x"] for r in session.run(
                """MATCH (p:Entity {id: $p})-[c:OWNS]->(s:Entity)-[b:OWNS]->(x:Entity)
                   WHERE c.until IS NULL AND c.ownership_type = 'controlling'
                     AND b.until IS NULL AND b.source_id = $sid
                   RETURN DISTINCT x.id AS x""", p=parent_id, sid=sid)})
        else:
            targets = sorted({r["x"] for r in session.run(
                """MATCH (s:Entity)-[b:OWNS]->(x:Entity)
                   WHERE b.until IS NULL AND b.source_id = $sid AND b.filing_type IS NOT NULL
                   RETURN x.id AS x, count(b) AS n""", sid=sid) if r["n"] > 1})
        closed = 0
        for x in targets:
            held = {r["s"]: dict(r["r"]) for r in session.run(
                """MATCH (s:Entity)-[r:OWNS]->(x:Entity {id: $x})
                   WHERE r.until IS NULL AND r.source_id = $sid AND r.filing_type IS NOT NULL
                   RETURN s.id AS s, r""", x=x, sid=sid)
                if restatement_family(r["r"].get("filing_type"))}
            if len(held) < 2:
                continue
            for s_id, mine in held.items():
                parents = [r["p"] for r in session.run(
                    """MATCH (p:Entity)-[c:OWNS]->(s:Entity {id: $s})
                       WHERE c.until IS NULL AND c.ownership_type = 'controlling'
                       RETURN DISTINCT p.id AS p""", s=s_id)]
                newer = [held[p] for p in parents
                         if p in held and p != s_id and _statement_day(held[p]) > _statement_day(mine)]
                if not newer:
                    continue
                theirs = min(newer, key=_statement_day)
                start = str(theirs.get("since") or "")[:10]
                end = start if start and start > _statement_day(mine) else _statement_day(theirs)
                session.run(
                    """MATCH (s:Entity {id: $s})-[r:OWNS]->(x:Entity {id: $x})
                       WHERE r.until IS NULL AND r.source_id = $sid
                       SET r.until = $end, r.until_reason = $why, """ + STALE_CLEAR_CYPHER,
                    s=s_id, x=x, sid=sid, end=end, why=REPORTED_BY_PARENT)
                log.info("SEC: %s's 13D/G holding of %s ends %s — reported by its parent since",
                         s_id, x, end)
                closed += 1
            # a spell this rule closed that a re-read reopened, and that no
            # parent statement replaces any longer, carries no stale reason
            session.run(
                """MATCH (s:Entity)-[r:OWNS]->(x:Entity {id: $x})
                   WHERE r.until IS NULL AND r.until_reason = $why
                   SET r.until_reason = null""", x=x, why=REPORTED_BY_PARENT)
    return closed


def _ends_with_its_class(filing_type: str | None) -> bool:
    """A holding a class end closes: a 13D/G statement's, or one read from the
    issuer's ownership table (findings item 194). Not a 13F's."""
    from app.scraper.maintenance import restatement_family
    return restatement_family(filing_type) or is_table_filing(filing_type)


def close_at_class_end(owned_id: str, ends: list[dict], refused: list[dict] | None = None) -> int:
    """End the 13D/G holdings of `owned_id` whose shares ceased to exist
    (findings item 99): every open SEC statement filed before a class end of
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

    A holding read from the issuer's own ownership table ends the same way
    (findings item 194): the table pass runs first since then and writes the
    holders of a company whose class has just ended, and the shares the table
    counted ceased with the class as the 13D/G's did.

    ``refused``: the ends of a class whose issuer is held on (`class_ends`).
    One of them ends the holdings that name that very class, no other
    (`its_class_ended`, findings item 351)."""
    from app.db.arcadedb import run_sql
    from app.scraper.sec_class_end import its_class_ended
    if not ends and not refused:
        return 0
    # (the end, whether it ends one class alone), oldest first
    every = sorted([(x, False) for x in ends] + [(x, True) for x in refused or []], key=lambda c: c[0]["date"])
    closed = 0
    for e in run_sql("SELECT @rid AS rid, filing_type, source_date, event_date, since, stake_percent, share_class FROM OWNS "
                     "WHERE until IS NULL AND source_id = 'sec-edgar' AND @in.id = :id",
                     {"id": owned_id}) or []:
        if not _ends_with_its_class(e.get("filing_type")):
            continue
        if isinstance(e.get("stake_percent"), (int, float)) and e["stake_percent"] >= WHOLE_CLASS_PCT:
            continue
        # the day the statement speaks of, where it states one: a 13G filed after
        # the end about a day before it is a statement from before the end
        # (Weiss on Semler Scientific, filed 2026-02-11 about 2025-12-31 — item 244)
        day = str(e.get("event_date") or "")[:10] or _statement_day(e) or str(e.get("since") or "")[:10]
        end = next((x for x, one_class in every if day and x["date"] > day
                    and (not one_class or its_class_ended(e.get("share_class"), x))), None)
        if end is None:
            continue
        run_sql(f"UPDATE {e['rid']} SET until = :d, until_reason = :why, until_source_url = :u, "
                + STALE_CLEAR_SQL,
                {"d": end["date"], "why": CLASS_ENDED, "u": end["url"]})
        log.info("SEC: a %s holding of %s ends %s — its class ended (%s)", e.get("filing_type"), owned_id,
                 end["date"], end["form"])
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
    rows = run_sql("SELECT @rid AS rid, filing_type FROM OWNS WHERE until IS NULL AND source_id = 'sec-edgar' "
                   "AND @in.id = :id AND @out.@type = 'Person' AND @out.sec_cik = :cik",
                   {"id": owned_id, "cik": cik}) or []
    for e in rows:
        run_sql(f"UPDATE {e['rid']} SET until = :d, until_reason = :why, until_source_url = :u, "
                + STALE_CLEAR_SQL, {"d": day, "why": PASSED_TO_ESTATE, "u": took_over.get("url")})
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
    from app.db.arcadedb import run_command, run_query
    from app.scraper.maintenance import restatement_family
    rows = run_query(
        "MATCH (h:Entity)-[r:OWNS]->(c:Entity)-[s:OWNS]->(h) "
        "WHERE r.until IS NULL AND r.source_id = 'sec-edgar' AND s.until IS NULL "
        "AND (s.filing_type IN $subs OR s.source_id = 'gleif') "
        + ("AND c.id = $cid " if issuer_id else "")
        + "RETURN h.id AS h, c.id AS c, h.name AS hn, c.name AS cn, r.filing_type AS ft, "
          "r.source_date AS source_date, r.since AS since, s.source_date AS list_day, s.since AS sub_since, "
          "s.source_url AS list_url, s.filing_type AS list_ft",
        {"subs": list(_SUBSIDIARY_STATEMENTS), "cid": issuer_id}) or []
    lines: list[str] = []
    for e in rows:
        if not restatement_family(e.get("ft")):
            continue
        day = _statement_day(e) or str(e.get("since") or "")[:10]
        # a stated start of the subsidiary relation is the better date
        end = str(e.get("sub_since") or e.get("list_day") or "")[:10]
        if not day or not end or day >= end:
            continue
        run_command(
            "MATCH (h:Entity {id: $h})-[r:OWNS]->(c:Entity {id: $c}) "
            "WHERE r.until IS NULL AND r.source_id = 'sec-edgar' AND r.filing_type = $ft "
            "SET r.until = $end, r.until_reason = $why, r.until_source_url = $url, " + STALE_CLEAR_CYPHER,
            {"h": e["h"], "c": e["c"], "ft": e["ft"], "end": end, "why": HOLDER_IS_SUBSIDIARY,
             "url": e.get("list_url")})
        lines.append(f"{e.get('hn')} → {e.get('cn')} ({e['ft']} {day}) ends {end}: "
                     f"{e.get('cn')}'s {e.get('list_ft')} names it a subsidiary")
        log.info("SEC: %s", lines[-1])
    return lines


def close_absent_from_tables(limit: int | None = None) -> dict:
    """`read_table_and_close` for every company with an SEC CIK that open
    13D/G or table holdings point at — the whole graph (see
    `close_ended_classes` for why) — writing each table's holders as well as
    closing those it no longer names (findings item 113): a table's holder is
    found among the nodes the graph holds, so the issuer's own scrape misses
    one whose node a later scrape writes (Security Benefit Life, 100 % of
    Franklin BSP's Series H, written 21 minutes after Franklin BSP), and a
    company known only as some holder's 13D/G issuer never had its table
    written at all (user, 2026-11-13: every company with a table).
    For each, the 13D/G statements filed since its table are read and
    written first, and a holder that reported no position since is not written
    from the table (findings item 116, `write_statements_since`).
    A table with a holder whose name search was lost to the network is read
    once more when the pass is through (findings item 155): minutes later, when
    a stall of EDGAR's is usually over. What is still lost then is counted
    (`lost`) and said in a line — a holder nobody looked up is not a holder
    EDGAR does not know.
    So is the newest statement, filed BEFORE the table, of each holder it
    names (findings item 157, `write_older_statements`): counted `older`.
    The holders a table's footnotes count in another holder's row are marked
    on the way (`mark_counted_in`; counted `counted_in`) — from the answers a
    model gave earlier (`manage.py proxy-footnotes`); nobody is asked here.
    A subsidiary's statement its parent's newer one replaces is closed on the
    way (`close_reported_by_parent`, findings item 211): counted `by_parent`.
    Where `write_table_statements` read an issuer's statements earlier in the
    same finishing run — before the securities bridge, which links through
    their covers (findings item 249) — they are not read again
    (`kept_table_statements`); run on its own, the pass reads them itself.
    Returns {companies, tables, read, failed, closed, written, statements, older, by_parent, exited, lost,
    counted_in, voting, lines}."""
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.runner import SEC_EDGAR_CREDIBILITY, SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL
    source_id = _ensure_source(SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL, SEC_EDGAR_CREDIBILITY)
    issuers = _table_issuers(limit)
    # what the statement pass read before the identity steps (item 249)
    kept = kept_table_statements()
    out: dict = {"companies": len(issuers), "tables": 0, "read": 0, "failed": 0, "closed": 0, "written": 0,
                 "statements": 0, "older": 0, "by_parent": 0, "exited": 0, "lost": 0, "counted_in": 0, "voting": 0,
                 "lines": []}
    again: list[tuple] = []          # (issuer, its first result): a holder's name search was lost
    # the same holders stand at company after company: their records stay at
    # hand for the run (`filer_records_for_a_pass`, findings item 135)
    from app.scraper.sec_client import filer_records_for_a_pass
    with filer_records_for_a_pass():
        for eid, cik, name in issuers:
            try:
                res = read_table_and_close(eid, cik, write=True, source_id=source_id, statements_for=name,
                                           read=kept.get(str(cik)))
            except Exception as exc:  # noqa: BLE001 — one company's filing lost is not the run's
                out["failed"] += 1
                log.warning("SEC: ownership table of %s (CIK %s) not read: %s", name, cik, exc)
                continue
            out["read"] += 1
            if res["filing"]:
                out["tables"] += 1
            since = res.get("statements") or {}
            if since.get("written"):
                out["statements"] += since["written"]
                out["lines"].append(f"{name}: {since['written']} statement holders written — 13D/G filed since its "
                                    f"{res['filing']['form']} of {res['filing']['date']}")
            before = (res.get("older") or {}).get("written") or 0
            if before:
                out["older"] += before
                out["lines"].append(f"{name}: {before} statement holders written — their newest 13D/G, filed before "
                                    f"its {res['filing']['form']} of {res['filing']['date']}")
            replaced = res.get("by_parent") or 0
            if replaced:
                out["by_parent"] += replaced
                out["lines"].append(f"{name}: {replaced} closed — reported by the holder's parent in a newer 13D/G")
            left = (res.get("written") or {}).get("exited") or 0
            if left:
                out["exited"] += left
                out["lines"].append(f"{name}: {left} not written — in its {res['filing']['form']} of "
                                    f"{res['filing']['date']}, no position reported since")
            inside = (res.get("written") or {}).get("counted_in") or 0
            if inside:
                out["counted_in"] += inside
                out["lines"].append(f"{name}: {inside} holder(s) counted in another's row — the footnotes of its "
                                    f"{res['filing']['form']} of {res['filing']['date']}, as a model read them")
            voting = (res.get("written") or {}).get("voting") or 0
            if voting:
                out["voting"] += voting
                out["lines"].append(f"{name}: {voting} holder(s) of a 13D/G carry the voting power its "
                                    f"{res['filing']['form']} of {res['filing']['date']} states")
            written = (res.get("written") or {}).get("written") or 0
            if written:
                out["written"] += written
                out["lines"].append(f"{name}: {written} written — named in its {res['filing']['form']} "
                                    f"of {res['filing']['date']}, in no 13D/G")
            if res["closed"]:
                out["closed"] += res["closed"]
                out["lines"].append(f"{name}: {res['closed']} closed — not in its {res['filing']['form']} "
                                    f"of {res['filing']['date']} ({res['rows']} holders listed)")
            if (res.get("written") or {}).get("lost"):
                again.append(((eid, cik, name), res))
        for (eid, cik, name), first in again:
            lost = first["written"]["lost"]
            try:
                res = read_table_and_close(eid, cik, write=True, source_id=source_id, statements_for=name,
                                           read=kept.get(str(cik)))
            except Exception as exc:  # noqa: BLE001 — still not readable: the loss stands and is said
                log.warning("SEC: ownership table of %s (CIK %s) not read again: %s", name, cik, exc)
                res = first
            still = (res.get("written") or {}).get("lost") or 0
            # the holders the first reading wrote are written again by the second (one edge,
            # re-read): only what it adds is new
            added = max(0, ((res.get("written") or {}).get("written") or 0) - (first["written"].get("written") or 0))
            out["written"] += added
            out["counted_in"] += max(0, ((res.get("written") or {}).get("counted_in") or 0)
                                     - (first["written"].get("counted_in") or 0))
            out["voting"] += max(0, ((res.get("written") or {}).get("voting") or 0)
                                 - (first["written"].get("voting") or 0))
            out["lost"] += still
            # … and the statements it could read now that the index answered (item 157)
            before = (res.get("older") or {}).get("written") or 0
            out["older"] += before
            form, day = first["filing"]["form"], first["filing"]["date"]
            out["lines"].append(
                f"{name}: {lost} holder(s) of its {form} of {day} not looked up — the name search was lost to "
                f"the network; read again: {added} written, " + (f"{still} STILL NOT LOOKED UP" if still else "none lost")
                + (f"; {before} statement holders written" if before else ""))
    return out


def close_ended_classes(limit: int | None = None) -> dict:
    """`close_at_class_end` for every company with an SEC CIK that open
    13D/G holdings point at — the whole graph, for a rebuild or a server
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


#: words that say nothing about WHICH holder a name is
_NAME_STOP = frozenset({"the", "and", "of", "inc", "llc", "lp", "llp", "ltd", "plc", "corp", "co", "company",
                        "corporation", "group", "holdings", "holding", "trust", "fund", "funds", "capital",
                        "management", "investors", "investment", "investments", "partners", "advisors",
                        "advisers", "associates", "global", "international", "sa", "nv", "ag", "se",
                        "na", "us", "usa", "ii", "iii", "iv", "jr", "sr", "entities", "affiliated"})
#: how long before the table's filing a statement must have been filed to be
#: judged by it — the table speaks as of its record date, weeks earlier
TABLE_LEAD_DAYS = 60


def _name_tokens(name: str | None) -> frozenset:
    """A name's distinctive words."""
    from app.scraper.mapper import normalize_entity_name
    return frozenset(t for t in normalize_entity_name(name or "").split()
                     if len(t) > 1 and t not in _NAME_STOP)


def named_in_table(aliases: list[str], table_names: list[str]) -> bool:
    """True when any of a holder's names shares a distinctive word with a name
    the issuer's table lists ("Warren E. Buffett" ~ "BUFFETT WARREN E"; "The
    Vanguard Group" ~ "VANGUARD GROUP INC"; Lennar's Miller family group —
    MP Alpha, the Miller Charitable Fund — ~ "Stuart Miller"). Generous on
    purpose: a wrong match only keeps a statement open, a missed one would end
    a true holding."""
    held = frozenset().union(*map(_name_tokens, table_names)) if table_names else frozenset()
    return any(_name_tokens(alias) & held for alias in aliases)


def _name_words(name: str | None) -> list[str]:
    """A name's distinctive words, in the order written."""
    from app.scraper.mapper import normalize_entity_name
    return [t for t in normalize_entity_name(name or "").split() if len(t) > 1 and t not in _NAME_STOP]


def _same_lead(a: str, b: str) -> bool:
    """True when two names agree in the word that says who the holder is: a
    company's leading word, a person's surname (the last word; EDGAR writes it
    first — "BUFFETT WARREN E" — so either name's may sit anywhere in the
    other). A person and a company meet in the surname or the leading word:
    "Stuart Miller" ~ "THE MILLER CHARITABLE FUND"."""
    from app.scraper.mapper import is_person_name
    wa, wb = _name_words(a), _name_words(b)
    if not wa or not wb:
        return False
    pa, pb = is_person_name(a), is_person_name(b)
    if pa and pb:
        return wa[-1] in wb or wb[-1] in wa
    if pa:
        return wa[-1] in wb or wb[0] in wa
    if pb:
        return wb[-1] in wa or wa[0] in wb
    return wa[0] in wb or wb[0] in wa


def covers_row(aliases: list[str], table_names: list[str]) -> bool:
    """True when a statement's holder — one of its names or reporting persons —
    is the holder a table row names, for the WRITING side (findings item 214):
    a row a statement covers is not written from the table.

    Narrower than `named_in_table`, which keeps a statement open on any shared
    word and is generous on purpose. Here the generous match loses a holder: 26
    rows on dev were "covered" by a word that says nothing about who holds —
    "ML Acquisition Company, LLC" (82.6 % of Camping World's Class B) by
    Crestview's reporting person "CVRV Acquisition LLC", River Road Asset
    Management (5.6 % of Embecta) by another "Asset" manager, Migdal Insurance
    (5.3 % of Teva) by "insurance". The word that names the holder decides
    (`_same_lead`): "Vanguard Group" stays covered by "Vanguard Capital
    Management", which a whole-name match would have written a second time at
    180 companies. A row left uncovered is written only when a node or an EDGAR
    registrant bears exactly its name (`_table_holder_node`), so a wrong
    spelling ends unresolved, not as a new holder."""
    return any(_same_lead(a, n) for a in aliases for n in table_names)


def _role_holders(owned_id: str) -> list[str]:
    """The names of the people holding a role at the issuer."""
    from app.db.arcadedb import run_query
    return [r["n"] for r in run_query("MATCH (p:Person)-[:HAS_ROLE]->(e:Entity {id: $id}) RETURN DISTINCT p.full_name AS n",
                                      {"id": owned_id}) or [] if r.get("n")]


def _holder_aliases(owner_id: str, owner_label: str | None = "Entity") -> list[str]:
    """A holder's own names — name, aliases, former names — and those of its
    controlling parents (BlackRock, Inc. for BlackRock Finance)."""
    from app.db.arcadedb import run_query
    names: list[str] = []
    for r in run_query(
            f"""MATCH (o:{label_or_entity(owner_label)} {{id: $id}})
               OPTIONAL MATCH (g)-[k:OWNS]->(o) WHERE k.until IS NULL AND k.ownership_type = 'controlling'
               RETURN coalesce(o.name, o.full_name) AS n, o.aliases AS al, o.former_names AS fn,
                      collect(DISTINCT coalesce(g.name, g.full_name)) AS parents""", {"id": owner_id}) or []:
        names.append(r.get("n"))
        for extra in (r.get("al"), r.get("fn"), r.get("parents")):
            for x in extra or []:
                names.append(x.get("name") if isinstance(x, dict) else x)
    return [n for n in dict.fromkeys(names) if n]


def statement_persons(source_url: str | None) -> list[str]:
    """The reporting persons a 13D/G statement names on its cover pages — the
    group a proxy table lists by its controlling person (Berkshire's 13G/A on
    Occidental names Warren E. Buffett; the table lists "Warren E. Buffett and
    affiliated entities"). From the filing's `primary_doc.xml` (since December
    2024), else its full text (`sec_13dg_text._cover_page_names`, findings item 93).
    [] when the filing cannot be read — the caller keeps the holding then."""
    from app.scraper import sec_13dg_text, sec_13dg_xml, sec_client
    if not source_url or not source_url.endswith("-index.htm"):
        return []
    folder, index = source_url.rsplit("/", 1)
    try:
        xml = sec_13dg_xml._parse_13dg_xml(sec_client._get_text(f"{folder}/primary_doc.xml"))
    except Exception:  # noqa: BLE001 — no XML before December 2024
        xml = None
    if xml:
        return [p["name"] for p in xml.get("persons") or [] if p.get("name")]
    try:
        return sec_13dg_text._cover_page_names(sec_client._get_text(f"{folder}/{index.replace('-index.htm', '.txt')}"))
    except Exception as exc:  # noqa: BLE001
        log.warning("SEC: reporting persons of %s not read: %s", source_url, exc)
        return []


def close_absent_from_table(owned_id: str, filing: dict, rows: list[dict]) -> int:
    """End the 13D/G holdings of `owned_id` its own ownership table no longer
    names (findings item 99): every open SEC statement that FILED 5 % or more (or no
    percent) and was filed at least TABLE_LEAD_DAYS before the table's filing,
    whose holder the table lists under none of its names (`_holder_aliases`),
    closes on the filing's date — `until_reason` NOT_IN_TABLE, `until_source_url`
    the filing, no stale mark. The table lists every holder of more than 5 %:
    one it leaves out is no longer one — Sirius XM's 2026 proxy names Berkshire
    (37.1 %), John C. Malone and Vanguard, not Apollo (16.2 %, 2003), Loral or
    the 2009/2012 Liberty statements. The end is an upper bound: the holder
    may have dropped below 5 % long before.

    Only when the table lists a 5 % holder who holds no role at the issuer:
    a filing whose 5 % section the reader did not find, or a table of the
    company's own directors and officers only (Berkshire's), is no evidence. A holder is looked for under its own names, its controlling
    parents' and — read only for a holding about to close — every reporting
    person its statement names; a statement that cannot be read is kept, and
    so is an insider's (a holder named like a person with a role at the
    issuer: the officers' rows can sit in a table the reader missed).
    Kept too: a statement filed later, one under 5 % as filed or as its
    count stands against the newest share total (the table cannot
    contradict it), a 13F, and a holding of a class the table's heading calls
    non-voting — or of one its statement does not name, where the table has
    such a class (findings item 384): the rule that asks for the table
    (Regulation S-K, Item 403) asks for the holders of the VOTING classes.
    News Corp's and Fox's tables list who holds the Class B stock; Vanguard's
    8.35 and 7.19 % and Dodge & Cox's 5.4 % are of the non-voting Class A, and
    their absence says nothing. The claim stays. Returns how many closed."""
    from datetime import date as _date, timedelta
    from app.db.arcadedb import run_sql
    from app.scraper.maintenance import restatement_family
    from app.scraper.proxy_statement import _share_class
    big = [r["name"] for r in rows if any(p >= 5 for p in r.get("percents") or [])]
    insiders = _role_holders(owned_id)
    if not big or all(named_in_table([n], insiders) for n in big):
        # no 5 % holder, or only the issuer's own directors and officers —
        # Berkshire's proxy lists Buffett and its board, not the funds that
        # hold its Class B stock: no list of 5 % holders, no evidence
        return 0
    table_day = str(filing["date"])[:10]
    cutoff = (_date.fromisoformat(table_day) - timedelta(days=TABLE_LEAD_DAYS)).isoformat()
    names = [r["name"] for r in rows]
    # the classes this table owes no list of holders for, and the holding whose
    # class nobody named among them
    unlisted = {c for r in rows for c in r.get("no_vote") or []}
    unlisted |= {None} if unlisted else set()
    closed = 0
    for e in run_sql("SELECT @rid AS rid, @out.id AS owner, @out.@type AS olabel, filing_type, source_date, "
                     "since, stake_percent, filed_stake_percent, stake_is_upper_bound, share_class, source_url FROM OWNS "
                     "WHERE until IS NULL AND source_id = 'sec-edgar' AND @in.id = :id",
                     {"id": owned_id}) or []:
        if _share_class(e.get("share_class")) in unlisted:
            continue
        if is_table_filing(e.get("filing_type")):
            # a holding an earlier table stated (findings item 86): a newer
            # table that no longer names it ends it — no statement to read
            if (str(e.get("source_date") or "")[:10] < table_day
                    and not named_in_table(_holder_aliases(e["owner"], e.get("olabel")), names)
                    and not named_in_table(_holder_aliases(e["owner"], e.get("olabel")), insiders)):
                run_sql(f"UPDATE {e['rid']} SET until = :d, until_reason = :why, until_source_url = :u, "
                        + STALE_CLEAR_SQL, {"d": table_day, "why": NOT_IN_TABLE, "u": filing["url"]})
                log.info("SEC: %s's table holding of %s ends %s — not in the newer table", e["owner"], owned_id, table_day)
                closed += 1
            continue
        if not restatement_family(e.get("filing_type")):
            continue
        # The table lists who holds more than 5 %, as the issuer knew it
        # then; a holding is contradicted by it only when it is over 5 % by
        # BOTH figures we have. What the statement FILED: a count re-divided
        # by a total of months later says nothing about what was reported —
        # Morgan Stanley's 4.9 % of Teleflex reads 5.45 % against November's
        # total, and the table of April was closing it (findings item 250).
        # And the count against the newer total: Dimensional filed 5.1 % of
        # CNB Financial and holds 3.63 % of the shares there are now — a
        # table need not name it, and judging the filed figure alone closed
        # it (findings item 265).
        if any(isinstance(p, (int, float)) and p < 5
               for p in (e.get("filed_stake_percent"), e.get("stake_percent"))):
            continue
        if e.get("stake_is_upper_bound") and (e.get("stake_percent") or 0) <= 5:
            # "Less than 5 %" is under 5 % as filed (findings item 291)
            continue
        day = _statement_day(e) or str(e.get("since") or "")[:10]
        if not day or day >= cutoff:
            continue
        aliases = _holder_aliases(e["owner"], e.get("olabel"))
        # an insider is never judged: the directors' and officers' rows sit in
        # a table of their own that the reader can miss — Dick's 2026 proxy
        # read as its four funds, and Edward W. Stack (chairman, 19.69 %)
        # would have closed
        if named_in_table(aliases, names) or named_in_table(aliases, insiders):
            continue
        # the group the statement reports — read only for a holding that
        # would close, one request each
        persons = statement_persons(e.get("source_url"))
        if not persons or named_in_table(persons, names) or named_in_table(persons, insiders):
            continue
        run_sql(f"UPDATE {e['rid']} SET until = :d, until_reason = :why, until_source_url = :u, "
                + STALE_CLEAR_SQL, {"d": table_day, "why": NOT_IN_TABLE, "u": filing["url"]})
        log.info("SEC: %s's 13D/G holding of %s ends %s — not in the issuer's table", e["owner"], owned_id, table_day)
        closed += 1
    return closed


#: `ImportState` key under which `write_table_statements` leaves what
#: `close_absent_from_tables` needs of its reading (findings item 249)
TABLE_STATEMENTS_KEY = "table-statements"
#: … and for how long it stands: the two are steps of one finishing run, an
#: identity round apart. A table pass run by hand days later reads the
#: statements itself — some were filed since
TABLE_STATEMENTS_HOURS = 12


def _write_statements_around(owned_id: str, name: str, cik: str, filing: dict, table: dict,
                             source_id: str, submissions: dict | None) -> tuple[dict, dict]:
    """The 13D/G statements filed since the issuer's table read and written
    (`write_statements_since`, findings item 116), then the newest statement,
    filed before it, of each holder it names (`write_older_statements`, item
    157) — restated beside the newer ones, not among themselves (item 248).
    (since, older), as the two return them."""
    day = str(filing["date"])[:10]
    newer: list[dict] = []
    left: list = []
    since = write_statements_since(owned_id, name, cik, min(day, table.get("as_of") or day),
                                   source_id, submissions, as_filed=newer, left=left)
    older = write_older_statements(owned_id, name, cik, filing, table, source_id, beside=newer, left_before=left)
    return since, older


def _table_issuers(limit: int | None = None) -> list[tuple]:
    """(id, CIK, name) of every company with an SEC CIK that open 13D/G or
    table holdings point at — whose ownership table the whole-graph passes
    read."""
    from app.db.arcadedb import run_sql
    from app.scraper.maintenance import restatement_family
    rows = run_sql("SELECT @in.id AS id, @in.sec_cik AS cik, @in.name AS name, filing_type FROM OWNS "
                   "WHERE until IS NULL AND source_id = 'sec-edgar' AND @in.sec_cik IS NOT NULL") or []
    issuers = sorted({(r["id"], r["cik"], r.get("name")) for r in rows
                      if restatement_family(r.get("filing_type")) or is_table_filing(r.get("filing_type"))})
    return issuers[:limit] if limit else issuers


def keep_table_statements(by_cik: dict[str, dict]) -> None:
    """Leave what the statement pass read, per issuer CIK, for the table pass
    that follows it: {"table": the table filing's URL, "exited": the reporting
    persons of the statements that report no position}."""
    import json
    from datetime import datetime, timezone
    from app.db.arcadedb import run_sql
    run_sql("UPDATE ImportState SET key = :k, payload = :p, last_run_at = :now UPSERT WHERE key = :k",
            {"k": TABLE_STATEMENTS_KEY, "p": json.dumps(by_cik), "now": datetime.now(timezone.utc).isoformat()})


def kept_table_statements() -> dict[str, dict]:
    """What `keep_table_statements` left, when it is at most
    `TABLE_STATEMENTS_HOURS` old; else nothing — and the table pass reads the
    statements itself, as it does where the statement pass never ran."""
    import json
    from datetime import datetime, timedelta, timezone
    from app.db.arcadedb import run_sql
    rows = run_sql("SELECT payload, last_run_at FROM ImportState WHERE key = :k", {"k": TABLE_STATEMENTS_KEY}) or []
    if not rows or not rows[0].get("payload"):
        return {}
    try:
        at = datetime.fromisoformat(str(rows[0].get("last_run_at")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - at > timedelta(hours=TABLE_STATEMENTS_HOURS):
            return {}
        kept = json.loads(rows[0]["payload"])
    except (TypeError, ValueError):
        return {}
    return kept if isinstance(kept, dict) else {}


def write_table_statements(limit: int | None = None) -> dict:
    """The statements half of the table pass, for the whole graph: for every
    company `close_absent_from_tables` reads, its table's filing, the 13D/G
    statements filed since it and the newest older one of each holder it
    names — read and written, nothing closed, no table row written.

    It runs BEFORE the identity steps (findings item 249). The statements
    carry their covers' CUSIPs, and the securities bridge links an issuer to
    its LEI through them (item 228): as one pass after the bridge, the table
    pass wrote 3,300 statement holders the bridge never saw, and 20 issuers
    the rebuild of 2026-12-16 could have joined stayed without their LEI
    (Lam Research, Annaly, Lamar, Chesapeake, Priceline …). The entity dedup,
    the person dedup and the geocoder then see the filers it writes, too.

    What the table pass needs of this reading is kept for it
    (`keep_table_statements`): the table it was read against and who reported
    no position. An issuer whose index of filers did not answer is left out —
    the table pass asks again, minutes later (item 155).

    ``nobody``: the companies whose table names no holder of
    TABLE_HOLDER_MIN_PCT or more, by name (findings item 384). Few have none
    (Digital Ally: "5% or Greater Stockholders: None"); the others' table has a
    layout the reader does not know. Seventy such tables were silent for
    months: a table read as holding nobody looks like one that does.
    Returns {companies, tables, read, failed, statements, older, nobody, lines}."""
    from app.scraper import sec_client
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.proxy_statement import latest_table, read_holder_table
    from app.scraper.runner import SEC_EDGAR_CREDIBILITY, SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL
    from app.scraper.sec_client import filer_records_for_a_pass
    source_id = _ensure_source(SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL, SEC_EDGAR_CREDIBILITY)
    issuers = _table_issuers(limit)
    out: dict = {"companies": len(issuers), "tables": 0, "read": 0, "failed": 0, "statements": 0, "older": 0,
                 "nobody": [], "lines": []}
    kept: dict[str, dict] = {}
    with filer_records_for_a_pass():
        for eid, cik, name in issuers:
            try:
                subs = sec_client._submissions(cik)
                found = None if is_registered_fund(subs) else latest_table(subs)
                if not found:
                    out["read"] += 1
                    continue
                filing, html = found
                _keep_footnotes(filing, html)
                table = read_holder_table(html)
                if not any(max(r.get("stake_pct") or 0, r.get("voting_power_pct") or 0) >= TABLE_HOLDER_MIN_PCT
                           for r in table["rows"]):
                    out["nobody"].append(name)
                since, older = _write_statements_around(eid, name, cik, filing, table, source_id, subs)
            except Exception as exc:  # noqa: BLE001 — one company's filing lost is not the run's
                out["failed"] += 1
                log.warning("SEC: statements around the ownership table of %s (CIK %s) not read: %s", name, cik, exc)
                continue
            out["read"] += 1
            out["tables"] += 1
            if since.get("written"):
                out["statements"] += since["written"]
                out["lines"].append(f"{name}: {since['written']} statement holders written — 13D/G filed since its "
                                    f"{filing['form']} of {filing['date']}")
            if older.get("written"):
                out["older"] += older["written"]
                out["lines"].append(f"{name}: {older['written']} statement holders written — their newest 13D/G, "
                                    f"filed before its {filing['form']} of {filing['date']}")
            if not older.get("lost"):
                kept[str(cik)] = {"table": filing["url"],
                                  "exited": list(dict.fromkeys([*(since.get("exited") or []),
                                                                *(older.get("exited") or [])]))}
    if not limit:                    # a trial run of some companies leaves the whole pass's record alone
        keep_table_statements(kept)
    return out


def read_table_and_close(owned_id: str, cik: str, submissions: dict | None = None,
                         write: bool = False, source_id: str | None = None,
                         statements_for: str | None = None, exited: list[str] | None = None,
                         read: dict | None = None) -> dict:
    """The issuer's newest ownership table (DEF 14A / 10-K/A within
    `proxy_statement.TABLE_MAX_AGE_DAYS`) read and applied: {"filing", "rows",
    "closed", "written", "statements"}; no table filing → {"filing": None,
    "closed": 0}. Two requests (the submissions, unless given, and the filing).

    ``write``: also write the 5 % holders no statement covers
    (`write_table_holders`, findings item 86) — the issuer's own scrape does,
    and the whole-graph pass (`close_absent_from_tables`, item 113).

    ``statements_for``: the issuer's name — first read and write the 13D/G
    statements filed since the table (`write_statements_since`, findings item
    116), and keep a holder that reported no position since out of the
    table's rows; then the newest statement, filed before the table, of each
    holder it names (`write_older_statements`, findings item 157); then the
    parent rule for the issuer (`close_reported_by_parent`, counted
    ``by_parent``, findings item 211). The whole-graph pass asks for it: it reads the tables of
    companies nobody scraped, whose statements the graph does not hold. The
    issuer's own scrape has just read them all. Not for a registered fund,
    whose table is not written either.

    ``exited``: the statements the caller read that report no position, as
    (reporting person, filing date) — the issuer's own scrape, findings item
    159; those of the year before the table (`recent_exits`) are not written
    from it, as those of the statements read here are not.

    ``read``: what `write_table_statements` kept about this issuer when it
    read and wrote those statements before the identity steps (findings item
    249) — {"table", "exited"}. Where it is of this very table the statements
    are not read a second time; the parent rule and everything after it run
    as they did."""
    from app.scraper import sec_client
    from app.scraper.proxy_statement import latest_table, read_holder_rows, read_holder_table
    subs = submissions if submissions is not None else sec_client._submissions(cik)
    found = latest_table(subs)
    if not found:
        return {"filing": None, "rows": 0, "closed": 0, "written": None, "statements": None, "older": None,
                "by_parent": 0}
    filing, html = found
    rows = read_holder_rows(html)
    written = since = older = None
    by_parent = 0
    _keep_footnotes(filing, html)
    if write and source_id:
        table = read_holder_table(html)
        day = str(filing["date"])[:10]
        if statements_for and not is_registered_fund(subs):
            if read and read.get("table") == filing["url"]:
                # read and written before the securities bridge (item 249)
                since = {"written": 0, "exited": list(read.get("exited") or [])}
                older = {"written": 0, "asked": False, "lost": False, "exited": []}
            else:
                since, older = _write_statements_around(owned_id, statements_for, cik, filing, table, source_id, subs)
            # … and a subsidiary's statement its parent's newer one replaces
            # ends, as after the issuer's own scrape (findings item 211): the
            # index names the old BlackRock (CIK 1364742, "BlackRock Inc." in
            # it, since renamed BlackRock Finance) beside the new parent, so
            # both statements were written here — after the finishing step of
            # the parent rule had run — and BlackRock counted twice at 146
            # companies. Before the table's rows are pinned to their holders.
            by_parent = close_reported_by_parent(owned_id=owned_id)
        left = [*recent_exits(exited, day), *((since or {}).get("exited") or []), *((older or {}).get("exited") or [])]
        holders: dict[str, str] = {}
        written = write_table_holders(owned_id, filing, table, source_id, subs,
                                      exited=list(dict.fromkeys(left)),
                                      unasked=bool((older or {}).get("lost")), holders=holders)
        if not written["fund"]:
            # … and what the table's footnotes say about its rows, where a model was asked
            written["counted_in"] = mark_counted_in(owned_id, filing, holders)
            # … and the voting power it states for the holders a statement of
            # their own covers (findings item 176)
            written["voting"] = write_table_voting_power(owned_id, filing, table, holders, source_id)
    return {"filing": filing, "rows": len(rows), "written": written, "statements": since, "older": older,
            "by_parent": by_parent, "closed": close_absent_from_table(owned_id, filing, rows)}


def _keep_footnotes(filing: dict, html: str) -> None:
    """Every table read leaves its text and footnotes in the bucket
    (`proxy_footnotes.keep`) — never at the cost of the pass that read it."""
    try:
        from app.scraper import proxy_footnotes
        proxy_footnotes.keep(filing, html)
    except Exception as exc:  # noqa: BLE001 - keeping a copy must not fail a scrape
        log.warning("SEC: the footnotes of %s were not kept: %s", filing.get("url"), exc)


def write_table_voting_power(owned_id: str, filing: dict, table: dict, holders: dict[str, str],
                             source_id: str) -> int:
    """The voting power the issuer's table states for a holder whose holding a
    statement of the holder's own covers (findings item 176): a table claim of
    the voting power alone, and the figure on the open holding. Returns the
    holdings that carry it now.

    Until then such a row was counted `covered` and thrown away whole — right
    for the stake, which the holder's own 13D/G states with its count and
    date, and a loss for the one number only the issuer states. A founder's
    13G gives a percentage of one class and no voting power at all: Thomas
    Bradbury's says 81.2 % of Smith Douglas Homes' Class A, the proxy's
    "Combined Voting Power" column 88 %. On dev 9 of the 380 large holders of
    the 95 companies with several share classes had a voting power; the tables
    state one for about 115.

    Only a row the pass could pin to ONE owner (``holders``, as
    `mark_counted_in` uses it), and only its open SEC holding with a figure of
    its own — a stake, or a bloc's percentage of its class. A holding written
    FROM the table has the column already (`write_table_holders`).

    A 13D filing group has no row; its votes are those the table states on the
    row of the party that speaks for it (`_group_votes`, findings item 378).
    What its own statement reports is a percentage of one class: the holding
    said "votes 54 %" of TPG for 54 % of the Class A stock, and the table
    states 93.7 % of the votes. The kind of holding follows the votes.

    Where the table calls every other class non-voting (`voting_class`), a
    holder's or a group's own percentage of the class that is left is its share
    of the votes, with or without a row: Fox's table names LGC Holdco, LLC, the
    13D of the same 38.7 % of Class B is Cruden 2, LLC's.

    The claim is `proxy_write`'s (item 46): the table's form as its filing
    type, so it shares no key with the pair's 13D/G claim, and no stake, so no
    reader takes it for a table holding (`stated_by_13dg`). The SEC writer
    resets the figure with the statement's own on every rewrite; this pass
    runs after the scrapes and puts it back.

    Never at the cost of the pass: a failure is logged and nothing is set."""
    from app.db.arcadedb import run_sql
    from app.scraper.edge_schema import READ_TABLE
    from app.scraper.maintenance import restatement_family
    from app.scraper.mapper import derive_ownership_type
    from app.scraper.proxy_statement import _share_class
    from app.scraper.runner import SEC_EDGAR_CREDIBILITY
    try:
        stated = {holders[r["name"]]: r["voting_power_pct"] for r in table.get("rows") or []
                  if r.get("voting_power_pct") is not None and holders.get(r.get("name"))}
        groups = _group_votes(owned_id, table, source_id)
        votes_alone = table.get("voting_class")
        if not stated and not groups and not votes_alone:
            return 0
        carry = 0
        day = str(filing["date"])[:10]
        for e in run_sql("SELECT @rid AS rid, @out.id AS owner, @out.@type AS olabel, stake_percent, bloc_percent, "
                         "voting_power_pct, share_class, filing_type "
                         "FROM OWNS WHERE @in.id = :id AND until IS NULL AND source_id = :sid",
                         {"id": owned_id, "sid": source_id}) or []:
            group = e.get("olabel") == "VotingGroup"
            of_class = e["bloc_percent"] if e.get("bloc_percent") is not None else e.get("stake_percent")
            pct = (groups if group else stated).get(e.get("owner"))
            if (pct is None and votes_alone and restatement_family(e.get("filing_type"))
                    and _share_class(e.get("share_class")) == votes_alone):
                pct = of_class
            if pct is None or of_class is None or is_table_filing(e.get("filing_type")):
                continue
            record_claim(kind=KIND_OWNS, from_id=e["owner"], to_id=owned_id, source_id=source_id,
                         voting_power_pct=pct, source_url=filing["url"], source_date=day,
                         filing_type=filing["form"], read_from=READ_TABLE,
                         credibility_score=SEC_EDGAR_CREDIBILITY)
            carry += 1
            if e.get("voting_power_pct") != pct:
                # a group's holding states no stake: the votes say what kind it is (item 204)
                kind = ", ownership_type = :kind" if group else ""
                run_sql(f"UPDATE {e['rid']} SET voting_power_pct = :pct{kind}",
                        {"pct": pct, **({"kind": derive_ownership_type(pct)} if group else {})})
                log.info("SEC: %s votes %s %% of %s (its %s of %s; the stake stays the holder's own statement's)",
                         e["owner"], pct, owned_id, filing["form"], filing["date"])
        return carry
    except Exception as exc:  # noqa: BLE001 — the voting figure must not fail the table pass
        log.warning("SEC: the voting power in %s's table was not written: %s", owned_id, exc)
        return 0


#: how much of a class a party's row must state, against what the group's own
#: statement reports of its class, to speak for the group and not for itself
SPEAKS_FOR_THE_GROUP = 0.9


def _group_votes(owned_id: str, table: dict, source_id: str) -> dict[str, float]:
    """What the issuer's own table says of the votes of each 13D filing group
    over it: group id → the largest voting power on the row of one of its
    parties (findings item 378).

    The table names persons and companies, not groups. The party that controls
    the group's shares has them all on its row: TPG GP A, LLC 93.7 %, Dagmar
    Dolby 83.4 %, Norman Schwartz 72.3 % (for both statements of the Bio-Rad
    family). A party with a part of its own says nothing of the others, so a row
    speaks for the group only when it states about as much of a class as the
    group's statement does (`SPEAKS_FOR_THE_GROUP`): Olivia Holding's 17.8 % of
    First Citizens' Class B, and with it her 14.04 % of the votes, are not the
    family's 66.87 %. No row that does: the group's votes are not stated.

    A row is pinned to a party as one is to a statement's holder
    (`_pin_to_statement`): the same name, or a person's under another spelling."""
    from app.db.arcadedb import run_query
    rows = [r for r in table.get("rows") or [] if r.get("voting_power_pct") is not None]
    if not rows:
        return {}
    bloc: dict[str, float] = {}
    parties: dict[str, set[str]] = {}
    label: dict[str, str] = {}
    for p in run_query("MATCH (e:Entity {id: $id})<-[o:OWNS]-(g:VotingGroup)<-[m:MEMBER_OF]-(x) "
                       "WHERE o.until IS NULL AND o.source_id = $sid AND m.until IS NULL "
                       "RETURN g.id AS g, o.bloc_percent AS bloc, x.id AS party, labels(x)[0] AS label",
                       {"id": owned_id, "sid": source_id}) or []:
        bloc[p["g"]] = p.get("bloc") or 0
        parties.setdefault(p["g"], set()).add(p["party"])
        label[p["party"]] = p["label"]
    names_of = {i: _holder_aliases(i, kind) for i, kind in label.items()}
    pinned: dict[str, str] = {}
    for r in rows:
        _pin_to_statement(r, names_of, pinned, {i for i, kind in label.items() if kind == "Person"})
    out: dict[str, float] = {}
    for g, members in parties.items():
        votes = [r["voting_power_pct"] for r in rows if pinned.get(r["name"]) in members
                 and max(r.get("percents") or [r.get("stake_pct") or 0]) >= SPEAKS_FOR_THE_GROUP * bloc[g]]
        if votes:
            out[g] = max(votes)
    return out


def mark_counted_in(owned_id: str, filing: dict, holders: dict[str, str]) -> int:
    """Put what the table's footnotes say on the holders' edges: an open OWNS
    edge of a holder whose shares the table counts in another holder's row
    gets the `counted_in` mark (`edge_schema.COUNTED_IN`,
    `proxy_footnotes.counted_in`), and a mark no longer true is taken off —
    one from an older table always; one from this table only when its record
    was read (a bucket that did not answer says nothing). No model is asked
    here: the answers are in the bucket (`manage.py proxy-footnotes`), and a
    table nobody asked about marks nothing. Returns the edges marked now.

    Never at the cost of the pass: a failure is logged and the marks stay."""
    from app.db.arcadedb import run_sql
    from app.scraper import proxy_footnotes, statement_overlaps
    from app.scraper.edge_schema import COUNTED_IN
    try:
        record = proxy_footnotes.load(filing["url"]) if proxy_footnotes.objectstore.enabled() else None
        want = proxy_footnotes.counted_in(record, holders) if record else {}
        marked = 0
        for e in run_sql(f"SELECT @rid AS rid, @out.id AS owner, {', '.join(COUNTED_IN)} FROM OWNS "
                         "WHERE @in.id = :id AND until IS NULL", {"id": owned_id}) or []:
            new = want.get(e.get("owner")) or dict.fromkeys(COUNTED_IN)
            if record is None and e.get("counted_in_source_url") == filing["url"]:
                continue                  # this table's mark, and nobody could read its record
            if not new["counted_in"] and e.get("counted_in_read_from") == statement_overlaps.READ_FROM:
                continue                  # another holder's statement says it, not a table: not this pass's to clear
            if new["counted_in"]:
                marked += 1
            if all(e.get(k) == new[k] for k in COUNTED_IN):
                continue
            run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{k} = :{k}" for k in COUNTED_IN), new)
            if new["counted_in"]:
                log.info("SEC: %s's holding of %s is counted in %s's (%s, %s — its %s of %s)", e["owner"], owned_id,
                         new["counted_in"], new["counted_in_extent"], new["counted_in_basis"], filing["form"], filing["date"])
        return marked
    except Exception as exc:  # noqa: BLE001 - a mark must not fail the table pass
        log.warning("SEC: the footnote relations of %s were not applied: %s", filing.get("url"), exc)
        return 0


# ── The holders the issuer's table adds (findings item 86) ──────────────────
#
# A controlling holder that files no Schedule 13D/G appears in the issuer's own
# ownership table only: Harbor Lights Entertainment's 100 % of Skydance's Class
# A stock (10-K/A, 2026-04-24). The table's 5 % holders are written where no
# statement speaks for the pair — a holder linked to a node the graph already
# has, or to an EDGAR registrant of exactly that name; a person is never minted
# from a proxy's spelling (user, 2026-11-10).

#: a table row below this states no 5 % holding: the directors' "*" rows
TABLE_HOLDER_MIN_PCT = 5.0
#: forms only a registered fund files — its proxy lists who holds each share
#: class of record (IRAs, pension plans, "Individual Investor"), not owners
#: (Europacific Growth Fund, 2025)
FUND_FORMS = frozenset({"N-CSR", "N-CSRS", "485BPOS", "485APOS", "NPORT-P"})


def is_registered_fund(submissions: dict | None) -> bool:
    """Whether the filer is a registered investment company (it files fund
    reports or prospectus updates)."""
    forms = ((submissions or {}).get("filings") or {}).get("recent", {}).get("form") or []
    return any(f in FUND_FORMS for f in forms)


def _table_holder_node(name: str, source_id: str, entity_only: bool, owned_id: str) -> tuple[str, str] | None:
    """The node a table's holder name stands for — strictly, since a proxy
    names holders loosely ("MUFG" is not "Morgan Stanley MUFG Securities Co.,
    Ltd.", which a fuzzy resolver picked): one Entity of exactly that name or
    name key, else (a name with no legal form) one Person of exactly that
    name whom the graph ties to the issuer ``owned_id`` — a seat, a holding, a
    filing group's member (`same_person.named_at`; until 2026-12-23 the only
    bearer of the name anywhere, findings item 276: in the UK register that is
    a stranger), or who files beside the issuer on another company
    (`same_person.named_beside`, item 367) — else an EDGAR registrant of
    exactly that name, written by its CIK. None when none, or more than one, is
    found.

    The one Entity found may be a node somebody wrote by its name alone — a
    13D group's member whose cover gives no CIK, an Exhibit 21 row. It is then
    asked at EDGAR under its own name like a holder the graph does not know,
    and takes the CIK of the registrant of exactly that name (findings item
    275): which node a row lands on must not depend on what was written
    before the table was read. Leonard Green & Partners, L.P. on Clarivate
    stood on sec:0001175523 while Clarivate's table was read before Life
    Time's 13D, whose group names it, and on a nameless-id node once every
    statement was written first (rebuild 2026-12-16b).

    A founder bears the company's name: "Ralph Lauren" has the name key of
    RALPH LAUREN CORP, and the row of the man who holds 85.5 % of its votes was
    taken for the company's own and passed over (findings item 384). A name
    with no legal form is never the issuer's."""
    from app.db.arcadedb import run_query
    from app.node_ids import is_uuid
    from app.scraper import sec_lookup
    from app.scraper.graph_writer import _upsert_entity_by_name
    from app.scraper.mapper import has_entity_suffix
    found = run_query("MATCH (e:Entity) WHERE e.name = $n OR e.name_normalized = $k "
                      "RETURN DISTINCT e.id AS id, e.name AS name, e.sec_cik AS cik, e.lei_id AS lei LIMIT 3",
                      {"n": name, "k": normalize_entity_name(name)}) or []
    if not has_entity_suffix(name):
        found = [f for f in found if f["id"] != owned_id]
    if len(found) == 1:
        node = found[0]
        if is_uuid(node["id"]) and not node.get("cik") and not node.get("lei") \
                and has_entity_suffix(node.get("name") or ""):
            # by the node's own name, not the row's: "Entities affiliated with
            # KKR" finds KKR & Co. Inc. by its name key, and "KKR" is no name
            # a registrant is told by
            known = sec_lookup._exact_name_registrant(node["name"])
            if known:
                return _upsert_entity_by_name(node["name"], cik=known["cik"], source_id=source_id), "Entity"
        return node["id"], "Entity"
    if found:
        return None
    if not has_entity_suffix(name):
        if entity_only:
            return None
        with db.get_session() as session:
            people = (same_person.named_at(session, name, owned_id)
                      or same_person.named_beside(session, name, owned_id))
        return (people[0]["id"], "Person") if len(people) == 1 else None
    # the bulk name list when there is one, else the live index (item 135)
    match = sec_lookup._exact_name_registrant(name)
    if not match:
        return None
    return _upsert_entity_by_name(name, cik=match["cik"], source_id=source_id), "Entity"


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


def _shared_blocks(rows: list[dict]) -> set[str]:
    """The rows that report one block between them: the same percent of the
    same class on several rows adding up to more than 100 % — Skydance's
    Harbor Lights (holder) and David Ellison (deemed, as its controller) both
    at 100 % of Class A; Molson Coors' Coors and Pentland sides of the voting
    trust, four rows at 96.2 %. The block is written once, on the one company
    among them (Harbor Lights); with several companies (Molson's) on none — the
    table does not say which holds it. Returns the names NOT to write."""
    from app.scraper.mapper import has_entity_suffix
    groups: dict = {}
    for r in rows:
        if r.get("stake_pct"):
            groups.setdefault((r["stake_pct"], r.get("share_class")), []).append(r)
    skip: set[str] = set()
    for (pct, _), group in groups.items():
        if len(group) < 2 or pct * len(group) <= 100:
            continue
        companies = [r for r in group if any(has_entity_suffix(n) for n in r["names"])]
        keep = companies[0]["name"] if len(companies) == 1 else None
        skip.update(r["name"] for r in group if r["name"] != keep)
    return skip


def _same_holder(a: str | None, b: str | None) -> bool:
    """Two spellings of one holder's name — strictly: the same name key, in
    any word order ("Medtronic plc" ~ "MEDTRONIC PLC"; "Warren E. Buffett" ~
    "BUFFETT WARREN E"; "The Vanguard Group" ~ "VANGUARD GROUP INC"). Not one
    shared word, as `named_in_table`: "Vanguard Capital Management" is another
    filer than The Vanguard Group, whose exit it follows."""
    ka = sorted(w for w in normalize_entity_name(_without_affiliates(a)).split() if w != "the")
    kb = sorted(w for w in normalize_entity_name(_without_affiliates(b)).split() if w != "the")
    return bool(ka) and ka == kb


#: The tail a proxy table puts after a holder that reports with its group:
#: "BlackRock, Inc. and affiliates", "The Vanguard Group, Inc. and its
#: affiliates", "FMR LLC together with its subsidiaries" (findings item 203).
_AFFILIATES_TAIL = re.compile(
    r"[,;]?\s*\(?\s*(?:and|&|together\s+with|with)\s+(?:its|their|certain\s+of\s+its|certain)?\s*"
    r"(?:affiliates|affiliated\s+(?:entities|funds|companies|persons)|subsidiaries|related\s+(?:entities|parties))"
    r"\s*\)?\s*$", re.IGNORECASE)


def _without_affiliates(name: str | None) -> str:
    """A holder's name without the "and affiliates" tail a proxy table adds:
    the holding a 13D/G reports is the filer's with its subsidiaries already,
    so "BlackRock, Inc. and affiliates" is BlackRock, Inc.'s row — Workday's
    2026 proxy (9 % of Class A, 3 % of the votes) beside BlackRock's 13G/A."""
    return _AFFILIATES_TAIL.sub("", name or "").strip()


def _statements_since(cik: str, day: str, submissions: dict | None) -> list[dict]:
    """The Schedule 13D/G filings about the issuer filed after `day`, newest
    first, as the 13D/G feed lists them ({index_url, form_type, file_date,
    accession}). From the submissions document the caller already holds — it
    lists the filings a company is the subject of beside its own — when its
    recent list reaches back to `day`; else from the feed (a bank's thousand
    newest filings span a few days). The issuer's own filings about others
    (its CIK opens the accession) are left out, the statements about it that
    its own filer account submitted are not (`sec_13dg._own_account_statements`)."""
    from app.scraper import sec_13dg, sec_client, sec_holdings
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    dates = [str(d)[:10] for d in recent.get("filingDate") or []]
    if dates and min(dates) <= day:
        own = sec_client._cik10(cik)
        rows = [{"index_url": sec_client._filing_index_url(cik, a), "form_type": form, "file_date": d, "accession": a}
                for form, d, a in zip(recent.get("form") or [], dates, recent.get("accessionNumber") or [])
                if d > day and any(form.startswith(p) for p in sec_holdings._HOLDING_FORMS)]
        # … except a statement about the issuer that went in through its own
        # filer account, which the index tells apart — asked only when the
        # list has such a filing (findings item 327, as the feed does)
        if any(r["accession"].replace("-", "")[:10] == own for r in rows):
            about = sec_13dg._own_account_statements(own)
            rows = [r for r in rows if r["accession"].replace("-", "")[:10] != own or r["accession"] in about]
        return sorted(rows, key=lambda r: r["file_date"], reverse=True)
    out = []
    for entry in sec_13dg._ownership_feed_entries(cik):
        if str(entry.get("file_date") or "")[:10] <= day:
            break
        out.append(entry)
    return out


def write_statements_since(owned_id: str, name: str, cik: str, day: str, source_id: str,
                           submissions: dict | None = None, as_filed: list | None = None,
                           left: list | None = None) -> dict:
    """Read and write the Schedule 13D/G statements filed on the issuer after
    `day`, as its own scrape would (`sec_13dg.fetch_ownership_filings`,
    `runner_sec._write_ownership_filings`) — for a company nobody scraped, whose
    statements the graph does not hold (findings item 116, the user's choice of
    2026-11-14: who left since the table is not written from it, and who
    reported since is). Charter's proxy of 2026-03-12 lists Liberty Broadband
    (29.07 %) and The Vanguard Group (7.26 %); since then Liberty Broadband's
    13D/A states 0 %, The Vanguard Group's 13G/A states 0 %, Vanguard Capital
    Management reports 7.31 % and Cox Enterprises 28.7 %. One request per
    statement filed since. Returns {"written", "exited"} — the holders
    written, and the reporting persons of the statements that report no
    position. ``as_filed`` receives the holders as read, for
    `write_older_statements` to restate its own beside (findings item 248),
    ``left`` the exits, for it to end what they end (item 328)."""
    from app.scraper import sec_13dg
    from app.scraper.runner_sec import _write_ownership_filings
    exits: list[str] = []
    filings = sec_13dg.fetch_ownership_filings(name, cik, entries=_statements_since(cik, day, submissions),
                                                exits=exits, as_filed=as_filed, left=left)
    _write_ownership_filings(owned_id, name, filings, source_id, [])
    return {"written": len(filings), "exited": list(dict.fromkeys(exits))}


def _statements_held(owned_id: str, day: str) -> list[dict]:
    """The Schedule 13D/G statements the graph holds about the issuer that
    speak for a holder as of `day`: the open ones, and those that ended on or
    after it — Berkshire's 13G/A on Pool closed 2026-03-31, after the table's
    2026-03-26 filing. One that ended before says nothing about the table's
    holders. [{owner, olabel, ocik, filing_type, source_url, source_date, until}]."""
    from app.db.arcadedb import run_sql
    return [e for e in run_sql(
        "SELECT @out.id AS owner, @out.@type AS olabel, @out.sec_cik AS ocik, filing_type, source_url, source_date, until "
        "FROM OWNS WHERE source_id = 'sec-edgar' AND @in.id = :id", {"id": owned_id}) or []
        if is_beneficial_ownership_filing(e.get("filing_type"))
        and (not e.get("until") or str(e["until"])[:10] >= day)]


def _parties_held(statements: list[dict]) -> list[dict]:
    """The parties in force of the 13D filing groups among ``statements``
    (`_statements_held`): [{names, cik, day}], "day" the group's statement's
    (findings item 395).

    A joint schedule is each party's own word, and the graph holds it on a node
    of the group's: "Voting group · 12 parties" bears nobody's name and no CIK.
    Asked by those two alone, the table pass took Nelson Peltz's row in Wendy's
    table for uncovered and fetched the 13D/A he had filed in 2011: 26.02 %
    beside the group's of 2026, which names him."""
    from app.db.arcadedb import run_query
    days: dict[str, str] = {}
    for e in statements:
        if e.get("olabel") == "VotingGroup":
            days[e["owner"]] = max(days.get(e["owner"], ""), str(e.get("source_date") or "")[:10])
    if not days:
        return []
    return [{"names": [n for n in dict.fromkeys([r.get("n"), *(r.get("al") or [])]) if n],
             "cik": r.get("cik"), "day": days[r["g"]]}
            for r in run_query("MATCH (x)-[m:MEMBER_OF]->(g:VotingGroup) WHERE g.id IN $ids AND m.until IS NULL "
                               "RETURN g.id AS g, x.sec_cik AS cik, coalesce(x.name, x.full_name) AS n, "
                               "x.aliases AS al", {"ids": sorted(days)}) or []]


#: Schedule 13D/G under both of its names (the December-2024 rename), as
#: EDGAR's full-text index filters by form — the BASE forms only: the index
#: answers a form with its amendments ("SCHEDULE 13G" lists the 13G/As too),
#: and a list that names the amendment beside its form gets the amendments
#: ALONE. With all eight names the index returned no original statement:
#: Wolfspeed's 155 hits against 206, Slate Path Capital's 13G of 2026-05-15
#: (11.7 %) not among them, and 105 of the 154 holders the 2026-11-27 rebuild
#: wrote from a proxy table had an original 13G/13D there (findings item 164)
_STATEMENT_FORMS = "SC 13D,SC 13G,SCHEDULE 13D,SCHEDULE 13G"
#: statements ABOUT one issuer the index is read for, at most (100 hits a page)
STATEMENT_INDEX_MAX = 300
#: hits looked through for them, at most: an issuer that files statements
#: itself (a bank, an asset manager) has them listed between the statements
#: about it — 30 requests at the most, and a warning when that was not enough
STATEMENT_INDEX_SCAN = 3000


def _hits_about(hits: list[dict], own: str) -> list[dict]:
    """The hits that are statements ABOUT the issuer, of all the index returned
    for its CIK. `ciks=<issuer>` matches the issuer as subject AND as filer: an
    issuer that files statements itself gets its own statements about other
    companies back too — State Street 5,091 hits, nearly all its portfolio,
    which read as its "filers" and used up the cap (findings item 166).

    The hit says who is who only by order — the subject first — and that order
    is wrong in a few of a hundred hits, either way (Verisign's index lists
    Macquarie Bank before it on two 13G/As about Verisign). What holds is the
    SEC file number, one per hit and the SUBJECT's: every statement about
    Verisign carries 005-54923 since 2003. So the issuer's numbers are those it
    opens at least as many hits of as it does not, and a hit is about the
    issuer when it carries one of them."""
    from app.scraper import sec_client
    opened: dict[str, int] = {}
    other: dict[str, int] = {}
    for hit in hits:
        src = hit.get("_source") or {}
        number = "/".join(src.get("file_num") or [])
        parties = src.get("ciks") or []
        first = sec_client._cik10(parties[0]) if parties else None
        tally = opened if first == own else other
        tally[number] = tally.get(number, 0) + 1
    mine = {n for n, count in opened.items() if count >= other.get(n, 0)}
    return [h for h in hits if "/".join((h.get("_source") or {}).get("file_num") or []) in mine]


def _statement_filers(cik: str) -> list[dict] | None:
    """Who filed a Schedule 13D/G about the issuer, each with its newest one:
    [{cik, name, file_date, form_type, accession, index_url}], newest first —
    from EDGAR's full-text index, which lists a filing with every party's CIK
    and name: one request for an issuer's whole list (a page per 100 filings),
    where the 13D/G feed names no filer and each filing would have to be
    opened. Only the statements about the issuer count (`_hits_about`), up to
    `STATEMENT_INDEX_MAX` of them among `STATEMENT_INDEX_SCAN` hits. None when
    the index did not answer — not "nobody filed"."""
    import httpx
    from app.scraper import sec_client
    own = sec_client._cik10(cik)
    hits: list[dict] = []
    about: list[dict] = []
    total = 0
    try:
        while len(about) < STATEMENT_INDEX_MAX and len(hits) < STATEMENT_INDEX_SCAN:
            res = sec_client.search({"ciks": own, "forms": _STATEMENT_FORMS, "from": len(hits)})
            page = (res.get("hits") or {}).get("hits") or []
            hits += page
            about = _hits_about(hits, own)
            total = ((res.get("hits") or {}).get("total") or {}).get("value") or 0
            if not page or len(hits) >= total:
                break
        else:
            if len(about) < STATEMENT_INDEX_MAX:
                log.warning("SEC: the index of 13D/G filers of CIK %s was read for %d of its %d filings — "
                            "%d are about the issuer, older ones were not reached", cik, len(hits), total, len(about))
    except httpx.HTTPError as exc:
        log.warning("SEC: the index of 13D/G filers of CIK %s did not answer: %s", cik, exc)
        return None
    newest: dict[str, dict] = {}
    for hit in about[:STATEMENT_INDEX_MAX]:
        src = hit.get("_source") or {}
        accession, day = src.get("adsh"), str(src.get("file_date") or "")[:10]
        if not accession or not day:
            continue
        for party, shown in zip(src.get("ciks") or [], src.get("display_names") or []):
            party = sec_client._cik10(party)
            if party == own or (party in newest and newest[party]["file_date"] >= day):
                continue
            newest[party] = {"cik": party, "name": str(shown).split("  (")[0].strip(), "file_date": day,
                             "form_type": src.get("form") or src.get("file_type") or "",
                             "accession": accession,
                             "index_url": sec_client._filing_index_url(cik, accession)}
    return sorted(newest.values(), key=lambda f: f["file_date"], reverse=True)


#: how long before a table an exit is still its holder's last word: a holder
#: of 5 % amends its statement within 45 days after each calendar year's end
#: (Rule 13d-2(b)), so a holder a table rightly names has a statement of the
#: last year and some weeks
EXIT_WEIGHT_DAYS = 410


def recent_exits(exits, table_day: str) -> list[str]:
    """The reporting persons of the statements reporting no position, as
    (name, filing date), filed in the `EXIT_WEIGHT_DAYS` before the table's
    `table_day` — or after it (findings item 159). The Vanguard Group's exits
    of 2026-03-26 stand against tables of April; Anson Funds' exit of
    2021-02-10 on Genius Brands does not against its proxy of 2026, which
    quotes Anson's 13G of 2026-02-17 that EDGAR's index of the issuer's filers
    does not list."""
    from datetime import date, timedelta
    try:
        since = (date.fromisoformat(table_day) - timedelta(days=EXIT_WEIGHT_DAYS)).isoformat()
    except ValueError:
        return []
    return list(dict.fromkeys(n for n, day in exits or [] if n and str(day)[:10] >= since))


def _older_entries(filers: list[dict], known: set, open_names: list[str], table_day: str) -> tuple[list[dict], set]:
    """Which of an issuer's 13D/G filers (`_statement_filers`) the pass reads
    the newest statement of, filed up to the table's day and not held (``known``,
    the filers' CIKs): (entries, by_cover).

    - One of the `EXIT_WEIGHT_DAYS` before the table — every one, whatever the
      table calls its holder, as one filed since the table is read.
    - An older one whose filer EDGAR's index names as an uncovered row of the
      table does (``open_names``, `_same_holder`).
    - An older Schedule 13D while a row is uncovered, `OLDER_13D_MAX` at the
      most: a 13D is amended on a material change, not every year, and the
      index names ONE of its reporting persons. ``by_cover`` holds their
      CIKs — what they report is written only when the cover names the row's
      holder (`_older_statements_to_write`)."""
    from datetime import date, timedelta
    try:
        recent_from = (date.fromisoformat(table_day) - timedelta(days=EXIT_WEIGHT_DAYS)).isoformat()
    except ValueError:
        recent_from = table_day
    entries: list[dict] = []
    by_cover: set = set()
    for f in filers:
        if f["file_date"] > table_day or f["cik"] in known:
            continue
        if f["file_date"] >= recent_from or any(_same_holder(f["name"], n) for n in open_names):
            entries.append(f)
        elif open_names and "13D" in str(f.get("form_type") or "") and len(by_cover) < OLDER_13D_MAX:
            by_cover.add(f["cik"])
            entries.append(f)
    return entries, by_cover


def write_older_statements(owned_id: str, name: str, cik: str, filing: dict, table: dict,
                           source_id: str, beside: list | None = None, left_before: list | None = None) -> dict:
    """Read and write the newest Schedule 13D/G, filed before the issuer's
    table, of the holders the graph holds no statement of (findings item 157)
    — for a company nobody scraped. `write_statements_since` reads what was filed
    AFTER the table; but a holder's yearly 13G/A is due in February and the
    proxy follows in March or April, so its newest statement is as a rule a
    few weeks OLDER than the table: of 521 holdings the pass had written from
    tables on dev (2026-11-26), 372 were of a holder with a statement of its
    own on that issuer. They were written "named in its DEF 14A, in no 13D/G"
    — the weaker reading, without the statement's date, class and co-filers:
    Newmark's table rows for Cantor Fitzgerald, L.P. (99.1 % of Class B) and CF
    Group Management (100 %) stood side by side, 199 % of the class, where
    Cantor's 13D/A names CF Group Management as its co-filer.

    One request to the index of the issuer's 13D/G filers (`_statement_filers`),
    then one or two per statement read. Which filers' newest statement is read
    is `_older_entries`' to say, what of it is written
    `_older_statements_to_write`'s (findings item 296): the index names ONE
    party of a joint filing and a table names whom it likes, so a match of the
    two names alone dropped the Dolby family's 13D/A — indexed under "Dolby
    Dagmar", her row 1.2 %, the block on her trust's row — the day Dolby's next
    proxy made it the older document. A statement filed after the table is
    `write_statements_since`'s, and one the graph holds (by the filer's CIK)
    is not read again — nor one of a party to a filing group the graph holds,
    unless it is newer than the group's (`_parties_held`, findings item 395).

    An exit among them is the holder's last word, though filed before the
    table (findings item 159): a proxy's 5 % row quotes the holder's own
    statement, so a table that names a holder whose newest statement reports
    no position quotes an older one. The Vanguard Group's 13G/As of 2026-03-26
    and -27 report 0 % (its holdings went to Vanguard Capital Management and
    Vanguard Portfolio Management); Lexeo's proxy of 2026-04-15 still lists it
    at 5 % "based on … a Schedule 13G filed … on January 30, 2026", Dave's
    from one of July 2025, QuantumScape's from one of February 2024 — 24
    tables in the rebuild of 2026-11-26. Their reporting persons are returned
    (``exited``) and not written from the table — an exit of the year before
    the table only (`recent_exits`): an older one is not the holder's last
    word, the index missed a newer statement.

    ``beside``: the statements filed since the table, as read
    (`write_statements_since`'s ``as_filed``) — the class's newest total is
    as a rule among them, and the older counts are divided by it as the
    issuer's own scrape would (findings item 248).

    ``left_before``: the exits filed since the table, as read
    (`write_statements_since`'s ``left``). They end an older statement of a
    filer they name, under whatever number either was filed (item 328).

    Returns {"written", "asked", "lost", "exited"} — the holders written,
    whether the index was asked, whether it did not answer, and the reporting
    persons of the statements read that report no position."""
    from app.scraper import sec_13dg, sec_client
    from app.scraper.runner_sec import _write_ownership_filings
    out = {"written": 0, "asked": False, "lost": False, "exited": []}
    rows = [r for r in table.get("rows") or [] if (r.get("stake_pct") or 0) >= TABLE_HOLDER_MIN_PCT]
    table_day = str(filing["date"])[:10]
    day = min(table_day, table.get("as_of") or table_day)
    held = _statements_held(owned_id, day)
    aliases = [a for e in {e["owner"]: e for e in held}.values() for a in _holder_aliases(e["owner"], e.get("olabel"))]
    parties = _parties_held(held)
    aliases += [n for p in parties for n in p["names"]]
    # the rows the table writer will find uncovered (`covers_row`, item 214) —
    # the same rule, or a row it writes "in no 13D/G" was never looked up here
    open_rows = [r for r in rows if not covers_row(aliases, r["names"])]
    out["asked"] = True
    filers = _statement_filers(cik)
    if filers is None:
        out["lost"] = True
        return out
    known = {sec_client._cik10(e["ocik"]) for e in held if e.get("ocik")}
    spoken_for: dict[str, str] = {}
    for p in parties:
        if p["cik"]:
            cik10 = sec_client._cik10(p["cik"])
            spoken_for[cik10] = max(spoken_for.get(cik10, ""), p["day"])
    filers = [f for f in filers if f["file_date"] > spoken_for.get(f["cik"], "")]
    entries, by_cover = _older_entries(filers, known, [n for r in open_rows for n in r["names"]], table_day)
    if not entries:
        return out
    exits: list[tuple[str, str]] = []
    filings = sec_13dg.fetch_ownership_filings(name, cik, limit=max(20, len(entries)), entries=entries,
                                                exit_days=exits, beside=beside, left_before=left_before)
    filings = _older_statements_to_write(filings, by_cover, [r["names"] for r in open_rows])
    _write_ownership_filings(owned_id, name, filings, source_id, [])
    out["written"] = len(filings)
    out["exited"] = recent_exits(exits, table_day)
    for f in filings:
        log.info("SEC: %r's %s of %s on %s written — filed before its %s of %s",
                 f.get("investor_name"), f.get("filing_type"), f.get("file_date"), owned_id,
                 filing["form"], filing["date"])
    return out


#: older Schedule 13Ds of one issuer read for their covers, at most: the index
#: lists every filer the issuer ever had, and a cover is one or two requests
OLDER_13D_MAX = 10


def _statement_names(f: dict) -> list[str]:
    """Every reporting person of a statement as read: the filer, the members
    of its group, the co-filers of a joint 13G."""
    names = [f.get("investor_name")]
    for key in ("group_members", "co_filers"):
        names += [m.get("name") if isinstance(m, dict) else m for m in f.get(key) or []]
    return [n for n in dict.fromkeys(names) if n]


def _names_the_holder(cover: list[str], row: list[str]) -> bool:
    """Whether a statement's cover names the holder of a table row — closer
    than `covers_row`, for a statement that is WRITTEN because it does
    (findings item 395): a person's row by the person's own name, never by a
    surname alone. "Kevin T. Keane 2016 GRAT", a trust of ten years ago,
    answered Robert S. Keane's row at Astronics and stood there as a holder of
    16 % of the Class B stock.

    More than the surname in common ("William H. Miller III Living Trust", "P.
    Austin Singleton" ~ "Philip Austin Singleton, Jr"), or the same person by a
    nickname ("Jeff T. Green" ~ "Jeffrey T. Green"). A company's row as
    `covers_row` has it — and one that only looks like a person's name, "KKR
    Stockholder", meets its holder in its first word."""
    from app.scraper.mapper import is_person_name
    from app.scraper.sec_roster import match_owner
    for name in row:
        if not is_person_name(name):
            if covers_row(cover, [name]):
                return True
            continue
        surname = _name_words(name)[-1:]
        for a in cover:
            if _same_lead(a, name) and (set(_name_words(name)) & set(_name_words(a)) - set(surname)
                                        or match_owner(name, [{"name": a}])):
                return True
    return False


def _older_statements_to_write(filings: list[dict], by_cover: set, open_rows: list[list[str]]) -> list[dict]:
    """Of the statements `write_older_statements` read, those to write. One
    read for its cover (``by_cover``, the filers' CIKs — an older Schedule
    13D EDGAR's index lists under a name the table does not bear) is written
    only when one of its reporting persons is the holder of a row no statement
    covers (``open_rows``, each row's names; `_names_the_holder`) — and no newer
    statement of the call covers that row already: Ray Dolby's 13D/A of 2013
    answers Dolby's family rows too, which Dagmar Dolby's of 2026 speaks for
    now (findings item 296)."""
    left = list(open_rows)
    kept: list[dict] = []
    for f in sorted(filings, key=lambda f: str(f.get("file_date") or ""), reverse=True):
        names = _statement_names(f)
        mine = [r for r in left if _names_the_holder(names, r)]
        if f.get("investor_cik") in by_cover and not mine:
            log.info("SEC: %r's %s of %s names no holder of a table row still uncovered — not written",
                     f.get("investor_name"), f.get("filing_type"), f.get("file_date"))
            continue
        left = [r for r in left if not any(r is m for m in mine)]
        kept.append(f)
    return [f for f in filings if any(f is k for k in kept)]


def write_table_holders(owned_id: str, filing: dict, table: dict, source_id: str,
                        submissions: dict | None = None, exited: list[str] | None = None,
                        unasked: bool = False, holders: dict[str, str] | None = None) -> dict:
    """Write the issuer's 5 % holders its own ownership table states and no
    Schedule 13D/G covers (findings item 86): an SEC OWNS edge per holder —
    `filing_type` the table's form (DEF 14A / 10-K/A), `read_from` table, the
    largest stated class percent as the stake with its class, a voting-power
    column as the voting power, the table's record date as "held since at
    least" (`since_basis` first_reported) and as the event date.

    Not written: a registered fund's table (`is_registered_fund`); a row under
    TABLE_HOLDER_MIN_PCT; a block several rows share (`_shared_blocks`); a
    holder no strict lookup finds (`_table_holder_node`) — a group row ("Entities
    affiliated with X") only as the company X, never as the person; a pair a
    13D/G statement holds, open OR closed (Berkshire's 13G/A on Pool closed
    2026-03-31; the table, as of an earlier record date, would reopen it); a
    holder whose name, or its statement's reporting persons, the issuer's
    13D/G holders bear ("Warren E. Buffett" is Berkshire's). Over a Form 4
    count the table wins — beneficial, not of record (user, 2026-11-10); the
    Form 4 reader then yields to it (`stated_by_13dg`).

    A holder that left is not written either (``exited``, findings items 116
    and 159): the reporting persons of the statements that report no position
    — filed since the table, as the whole-graph pass reads them for a company
    nobody scraped (`write_statements_since`), or the holder's newest one
    filed before it (`write_older_statements`; the issuer's own scrape gives
    those it read): the table then quotes an older statement. MiniMed's proxy of 2026-08-21
    names Medtronic with 89.86 %; the split-off closed on 2026-10-15 and
    Medtronic's 13G/A of 2026-10-16 states 0 % — a statement no scrape had
    read, so the table's row was written beside FMR's 13.5 % and Capital
    Ventures' 7.8 %, 111 % together. Matched by the whole name
    (`_same_holder`).

    ``unasked``: the index of the issuer's 13D/G filers did not answer
    (`write_older_statements`), so a holder no statement in the graph covers
    may still have one — counted ``lost`` and not written.

    A holder whose name search EDGAR did not answer is counted apart
    (``lost``, findings item 155): "no registrant of that name" is an answer,
    a read timeout is not, and the caller reads the table again.

    ``holders``: filled with table row → the owner it is in the graph (written
    here, or the holder of the statement that covers it, by its node or its
    whole name — `_same_holder`, not the generous `named_in_table`: this map
    decides whose stake a sum leaves out, `mark_counted_in`).

    Returns {"written", "covered", "unresolved", "lost", "shared", "exited", "fund"}."""
    from app.scraper import sec_client
    from app.scraper.edge_schema import READ_TABLE
    from app.scraper.mapper import derive_ownership_type
    out = {"written": 0, "covered": 0, "unresolved": 0, "lost": 0, "shared": 0, "exited": 0, "fund": False}
    holders = {} if holders is None else holders
    if is_registered_fund(submissions):
        out["fund"] = True
        return out
    rows = [r for r in table.get("rows") or [] if (r.get("stake_pct") or 0) >= TABLE_HOLDER_MIN_PCT]
    if not rows:
        return out
    shared = _shared_blocks(rows)
    as_of = table.get("as_of")
    # The statements that speak for a holder as of the table: the open ones,
    # and those that ended on or after its date — Berkshire's 13G/A on Pool
    # closed 2026-03-31, after the table's 2026-03-26 filing. One that ended
    # before it says nothing about the table's holders.
    table_day = str(filing["date"])[:10]
    statements = _statements_held(owned_id, min(table_day, as_of or table_day))
    stated_owners = {e["owner"] for e in statements}
    names_of = {e["owner"]: _holder_aliases(e["owner"], e.get("olabel"))
                for e in {e["owner"]: e for e in statements}.values()}
    party_names = [n for p in _parties_held(statements) for n in p["names"]]
    aliases = [a for names in names_of.values() for a in names] + party_names
    people = {e["owner"] for e in statements if e.get("olabel") == "Person"}
    persons: list[str] | None = None              # read once, only when needed
    for r in rows:
        if r["name"] in shared:
            out["shared"] += 1
            # not written — but a row whose holder has a statement of its own is
            # still that holder's row, so the voting power the table states for
            # it reaches the holding (findings item 199: Thomas Bradbury's 88 %
            # of Smith Douglas Homes beside Founder Fund's row, David Duffield's
            # 69 % of Workday beside Aneel Bhusri's)
            _pin_to_statement(r, names_of, holders, people, party_names)
            continue
        if covers_row(aliases, r["names"]):
            out["covered"] += 1
            _pin_to_statement(r, names_of, holders, people, party_names)
            continue
        with sec_client.collect_lost_requests() as lost:
            node = next((n for n in (_table_holder_node(x, source_id, r.get("group"), owned_id)
                                     for x in r["names"]) if n), None)
        if node is None and lost:
            # Wu-Wallace Family Trust on Figma, SailingStone on Compass Minerals
            # (rebuild 2026-11-24): the name search timed out, the holder was
            # counted "unresolved" like a name EDGAR does not know, and nothing
            # said that one of the table's holders had not been looked up
            out["lost"] += 1
            log.warning("SEC: %r (%s %% of %s) in %s's table — not looked up, the name search was lost to the "
                        "network; not written", r["name"], r["stake_pct"], owned_id, filing["form"])
            continue
        if node is None:
            out["unresolved"] += 1
            log.info("SEC: %r (%s %% of %s) in %s's table — no node of exactly that name, not written",
                     r["name"], r["stake_pct"], owned_id, filing["form"])
            continue
        owner_id, owner_label = node
        if owner_id == owned_id:
            continue
        if owner_id in stated_owners:
            out["covered"] += 1
            holders[r["name"]] = owner_id
            continue
        if persons is None:
            # the open statements' cover pages only: one request each, and a
            # closed statement's holder is matched by its node and names above
            persons = [p for e in statements if not e.get("until") for p in statement_persons(e.get("source_url"))]
        if covers_row(persons, r["names"]):
            out["covered"] += 1
            continue
        if any(_same_holder(x, n) for x in exited or [] for n in r["names"]):
            out["exited"] += 1
            log.info("SEC: %r (%s %% of %s in its %s of %s) reported no position since — not written",
                     r["name"], r["stake_pct"], owned_id, filing["form"], filing["date"])
            continue
        if unasked:
            # nobody could say whether this holder has a statement of its own
            # (the index of the issuer's 13D/G filers did not answer): not
            # "in no 13D/G" — the caller reads the table again (items 155, 157)
            out["lost"] += 1
            log.warning("SEC: %r (%s %% of %s) in %s's table — not written, the index of the issuer's "
                        "13D/G filers was lost to the network", r["name"], r["stake_pct"], owned_id, filing["form"])
            continue
        _upsert_owns_sec(
            owner_id, owned_id, source_id, owner_label=owner_label,
            ownership_type=derive_ownership_type(r["stake_pct"]),
            file_date=str(filing["date"])[:10], stake_percent=r["stake_pct"],
            voting_power_pct=r.get("voting_power_pct"), share_class=r.get("share_class"),
            source_url=filing["url"], filing_type=filing["form"], read_from=READ_TABLE,
            filing_dates_the_stake=False, event_date=as_of,
            since_date=as_of, since_basis="first_reported" if as_of else None)
        out["written"] += 1
        holders[r["name"]] = owner_id
        log.info("SEC: %r holds %s %% of %s (%s, its %s of %s)", r["name"], r["stake_pct"], owned_id,
                 r.get("share_class") or "the class", filing["form"], filing["date"])
    return out


def _pin_to_statement(row: dict, names_of: dict[str, list[str]], holders: dict[str, str],
                      people: set[str] | frozenset = frozenset(), parties: list[str] | tuple = ()) -> None:
    """Put a table row on the ONE statement holder whose name it is
    (`_same_holder`, strictly) into ``holders`` — the map the voting power
    (`write_table_voting_power`) and the footnote marks (`mark_counted_in`)
    read. Two holders of that name, or none: the row stays unpinned.

    Where the strict match finds nobody, a person's row goes to the one holder
    it stands for under another spelling (findings item 215): a proxy table
    writes "Jeff T. Green", "Chris Comparato", "Dr. Timothy Crain"; their
    statements "Jeffrey T. Green", "Christopher P. Comparato", "Timothy Price
    Crain, II" — Jeff T. Green's 50.2 % of The Trade Desk's votes never reached
    the holding. By the matcher the proxy's seats already use
    (`sec_roster.match_owner`: the surname and the first name or its nickname,
    degrees and a title tail left out, father and son told apart where both
    are there) — not a second one (findings item 220). Among ``people`` only,
    the holders that are persons: Berkshire Hathaway bears the alias "Warren
    Buffett", and "Warren E. Buffett"'s row is not the company's.

    ``parties``: the names of the parties to the filing groups held
    (`_parties_held`). A row that bears exactly one of them is that party's:
    Lewis R. Holding II is party to his family's 13D on First Citizens, and
    his 3.64 % of the votes went to Lewis R. Holding, who last filed in 2007
    (findings item 395)."""
    same = [o for o, names in names_of.items() if any(_same_holder(a, n) for a in names for n in row["names"])]
    if not same and any(_same_holder(a, n) for a in parties for n in row["names"]):
        return
    if not same and people:
        from app.scraper.sec_roster import match_owner
        # a holder under any of its names — each asked on its own, or two
        # spellings of one holder would read as two owners
        same = [o for o, names in names_of.items() if o in people
                and any(match_owner(n, [{"name": a.split("|")[0]}]) for a in names for n in row["names"])]
        if len(same) > 1:
            # several people answer (a father and his son, two of one first
            # name): the matcher's own tie-breaks, over their names side by side
            owners = [{"name": names_of[o][0].split("|")[0], "id": o} for o in same if names_of[o]]
            picked = {m["id"] for n in row["names"] for m in [match_owner(n, owners)] if m}
            same = list(picked) if len(picked) == 1 else same
    if len(same) == 1:
        holders[row["name"]] = same[0]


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
        sets.update(last_scraped_at=now, **STALE_CLEAR)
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
                     since: str | None = None, until: str | None = None,
                     read_from: str | None = None, filing_type: str | None = None):
    """Create a HAS_ROLE edge attributed to SEC EDGAR if not already present.

    ``read_from``: how the seat was read (`edge_schema.READ_GRADES`) — a Form
    3/4 or Form D field. On the claim, a created seat, a relabelled one.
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
    """
    _record_edge_parties(entity_id)
    record_claim(kind=KIND_ROLE, from_id=person_id, to_id=entity_id, source_id=source_id,
                 role=role, source_url=source_url, source_date=source_date,
                 since=since, until=until, credibility_score=credibility_score,
                 read_from=read_from, filing_type=filing_type)
    # HAS_ROLE is not gated by claims-only — the mode suppresses ownership
    # structure, not people (see graph_writer._upsert_role).
    now = datetime.now(timezone.utc).isoformat()
    with db.get_session() as session:
        # The seat this filing is about: the same position over a touching
        # period (graph_writer._same_seat). A filing dated after a CLOSED
        # spell is a return, not that spell: Tim Cook's older Form 4 says CEO;
        # re-asserted after the 8-K closed the seat on 2026-09-01, it opened a
        # second CEO spell that the next 8-K read closed again, once per
        # scrape. An undated filing is dated by its filing date for this.
        existing = _same_seat(session, person_id, entity_id, role,
                              since or source_date, until)
        if existing and existing.get("until"):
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
            # appointment day used to open a second "Director" seat.
            session.run(
                """
                MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                WHERE r.role = $role AND r.until IS NULL
                SET r.last_scraped_at = $now,
                    r.source_url  = COALESCE($surl,  r.source_url),
                    r.source_date = COALESCE($sdate, r.source_date),
                    r.since       = $start
                """,
                pid=person_id, eid=entity_id, role=existing["role"], now=now,
                surl=source_url, sdate=source_date,
                start=combined_start(existing.get("since"), since),
            )
            _relabel_if_more_credible(session, person_id, entity_id,
                                      existing["role"], role, existing["cred"],
                                      credibility_score, source_id, read_from)
            return
        session.run(
            """
            MATCH (p:Person {id: $pid}), (e:Entity {id: $eid})
            CREATE (p)-[:HAS_ROLE {
                role: $role, since: $since, until: $until,
                source_id: $sid, credibility_score: $score,
                source_url: $surl, source_date: $sdate, last_scraped_at: $now,
                read_from: $rfrom
            }]->(e)
            """,
            pid=person_id, eid=entity_id, role=role, since=since, until=until,
            sid=source_id, score=credibility_score, rfrom=read_from,
            surl=source_url, sdate=source_date, now=now,
        )
    if until is None:
        end_seats_at_death(person_id)      # an old Form 4 of someone since dead opens no seat


def _close_role_sec(person_id: str, entity_id: str, until: str, role: str | None = None,
                    source_id: str | None = None, source_url: str | None = None,
                    source_date: str | None = None, credibility_score: int = 98,
                    read_from: str | None = None, filing_type: str | None = None) -> int:
    """End the person's open seat(s) at the company on `until`.

    ``read_from``: how the departure was read — a "Former …" Form 4 is a
    field, an 8-K Item 5.02 is narrative (a name, a verb and a date out of
    an announcement's sentence). Recorded on the closing claim only; the seat
    keeps the grade of whoever drew it. ``filing_type``: the record that
    stated the departure ("Form 4", "8-K"), on that claim likewise.

    The one statutory statement of a departure: a "Former …" Form 4 or an 8-K
    Item 5.02 naming the person. With `role`, only that seat is closed (Tim
    Cook leaves the CEO seat and keeps the board one); without it, every open
    seat. Never creates a person or a seat — a departure we cannot attach to
    a listed person is not written. Returns the number of seats closed.
    """
    now = datetime.now(timezone.utc).isoformat()
    want = canonical_role(role) if role else None
    with db.get_session() as session:
        # Only a seat that began on or before the departure: a 2022 8-K about
        # someone who returned in 2024 closed the new seat with an end before
        # its start — absent in every year — and the next scrape reopened it.
        rows = session.run(
            """
            MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
            WHERE r.until IS NULL AND (r.since IS NULL OR r.since <= $until)
            RETURN r.role AS role
            """,
            pid=person_id, eid=entity_id, until=until)
        seats = [r["role"] for r in rows
                 if want is None or canonical_role(r["role"] or "") == want]
        for seat in seats:
            # The seat keeps the citation of whoever drew it; the departure
            # is cited beside it (`until_source_url`). Until 2026-10-25 the
            # closing filing's URL and date replaced the seat's own.
            session.run(
                """
                MATCH (p:Person {id: $pid})-[r:HAS_ROLE]->(e:Entity {id: $eid})
                WHERE r.role = $role AND r.until IS NULL
                  AND (r.since IS NULL OR r.since <= $until)
                SET r.until = $until, r.last_scraped_at = $now,
                    r.until_source_url = COALESCE($surl, r.until_source_url)
                """,
                pid=person_id, eid=entity_id, role=seat, until=until, now=now,
                surl=source_url)
    if seats and source_id:
        close_role_claim(from_id=person_id, to_id=entity_id, source_id=source_id, role=seats[0],
                         until=until, until_source_url=source_url, until_read_from=read_from,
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
            """MATCH (a)-[r:OWNS]->(b:Entity {id: $id})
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
