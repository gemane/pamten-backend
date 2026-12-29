"""Which entries are one person: the scan over everybody or over the persons a
scrape just touched, the groups it finds with their reason and confidence, and
the merge of the certain ones (docs/deduplication.md).

The API's routes (`app/routers/persons.py`), the scrapers and the command line
all call these functions."""
from collections import defaultdict
from itertools import combinations

from app import person_keys, same_person
from app.database import db
from app.db.arcadedb import run_sql
from app.generations import generation_marks
from app.node_ids import is_uuid
from app.person_merge import merge_person_records
from app.person_names import (_GENERATION_WORDS, _HONORIFICS, _WORD, _birth_parts, _first_compatible,
                              _name_key, _name_keys, _name_lookup_variants, _name_months, _norm_place,
                              _surname_key, _unmarked_key, birth_clusters, births_compare, lacks_accents,
                              name_grounds)
from app.searchable import fold, write_out


#: what the duplicate check reads of a person — one list for the scan, the exact
#: lookups and the full-text one, which had a list of its own and left out the
#: match keys (findings item 355). `match_keys` has to be asked for by name: a
#: node read whole does not carry it (`database.PRIVATE_PROPERTIES`)
_PERSON_COLUMNS = ("id", "full_name", "wikidata_id", "sec_cik", "birth_date", "birth_place", "birth_country",
                   "death_date", "first_name", "last_name", "aliases", "match_keys", "name_basis")
_PERSON_RETURN = "RETURN " + ", ".join(f"p.{c} AS {c}" for c in _PERSON_COLUMNS)

#: … and what of it no response carries
_NOT_LISTED = ("match_keys", "name_basis")


def _person_row(r) -> dict:
    return {c: r.get(c) or ([] if c in ("aliases", "match_keys") else None) for c in _PERSON_COLUMNS}


def _member(m: dict, connected: int) -> dict:
    """A scanned person as a group lists it (without `_NOT_LISTED`)."""
    return {**{k: v for k, v in m.items() if k not in _NOT_LISTED}, "connected": connected}


def _stays_first(members: list[dict], connected: list[int]) -> list[int]:
    """The order a group's members stand in, as their places in the list; the
    first is the one that stays: the entry with a Wikidata item, one whose name
    no other spells with its accents (`person_names.lacks_accents`), the most
    connected, the better grounded name (`person_names.name_grounds`), the
    shorter one.

    Then the name itself and the id, which are no judgements: with two names of
    one length the order the database lists its rows in decided, and América
    Móvil's Patrick Slim Domit was "Domit Patrick Slim" after one rebuild and
    not after the next (findings item 399). The later in code-point order, as
    `person_names.name_order` has it, small letters before capitals; and a
    random id last, which the next rebuild makes anew."""
    names = [m["full_name"] or "" for m in members]

    def rank(i: int) -> tuple:
        m, name = members[i], names[i]
        return (not m["wikidata_id"], lacks_accents(name, names), -connected[i], -name_grounds(m["name_basis"]),
                len(name), [-ord(c) for c in name], is_uuid(m["id"]), m["id"])
    return sorted(range(len(members)), key=rank)


def _all_persons(session) -> list[dict]:
    return [_person_row(r) for r in session.run(f"MATCH (p:Person) {_PERSON_RETURN}")]


def _dismissed_pairs(session, scan_ids: list[str] | None) -> set:
    """Pairs a human confirmed are distinct (NOT_DUPLICATE edges). These are rare
    (only from 'keep separate'), so read from the edges themselves — a vertex-anchored
    `MATCH (a:Person)-[:NOT_DUPLICATE]->` full-scans every person (18s+ on millions)
    even when there are none — or, for a scoped scan, from the persons it looks at
    (id-indexed), and not at all where the graph has no such edge."""
    if run_sql("SELECT count(*) AS n FROM NOT_DUPLICATE")[0]["n"] == 0:
        return set()
    pairs: set = set()
    if scan_ids is None:
        for r in run_sql("SELECT @out.id AS a, @in.id AS b FROM NOT_DUPLICATE WHERE @out.@type = 'Person'"):
            pairs.add(frozenset((r.get("a"), r.get("b"))))
    else:
        for pid in dict.fromkeys(scan_ids):
            for r in session.run(
                    "MATCH (p:Person {id:$id})-[:NOT_DUPLICATE]-(o:Person) RETURN o.id AS o", id=pid):
                pairs.add(frozenset((pid, r.get("o"))))
    return pairs


def _candidate_persons(session, seed_ids: list[str]) -> list[dict]:
    """The scan set for a *scoped* dedup: the seed persons a scrape just touched,
    plus existing persons sharing an exact full_name/alias or wikidata_id with a seed.
    One read per value, each from an index: the full names' and the Wikidata
    ids', and for the aliases the one over the list's elements, which only SQL's
    `aliases CONTAINS :n` takes (`ALIAS_PERSON_SELECT`; Cypher's `$n IN p.aliases`
    read every person, 74 times per company scraped — findings item 413).
    A spelling LONGER than a seed's — EDGAR's initialled name against Wikidata's
    label — is fetched through the full-text index on `search_text`
    (`_fulltext_name_candidates`). Nickname matches against *pre-existing* persons
    are left to the full scan (`POST /persons/deduplicate`); the common
    within-scrape cross-source duplicates are all in the seed set and grouped here."""
    rows: dict[str, dict] = {}
    for pid in dict.fromkeys(seed_ids):                       # de-dup, keep order
        r = session.run(f"MATCH (p:Person {{id:$id}}) {_PERSON_RETURN}", id=pid).single()
        if r:
            rows[pid] = _person_row(r)
    # Expand from the SEEDS only (one hop) — exact full_name/alias and wikidata_id.
    seed_names = {n for p in rows.values() for n in [p["full_name"], *p["aliases"]] if n}
    names = set(seed_names)
    names |= {v for n in list(names) for v in _name_lookup_variants(n)}
    wids  = {p["wikidata_id"] for p in rows.values() if p["wikidata_id"]}
    for name in names:
        for r in session.run(f"MATCH (p:Person) WHERE p.full_name = $n {_PERSON_RETURN}", n=name):
            rows.setdefault(r.get("id"), _person_row(r))
        # …and against other nodes' ALIASES, which this function has claimed to
        # do since it was written but never did. Without it the scoped scan
        # cannot see the very case the auto-dedup exists for: SEC files
        # "Page Lawrence", Wikidata's "Larry Page" carries it only as an alias,
        # the full_name lookup matches nothing, and the pair survives every
        # scrape until somebody runs the periodic full scan by hand.
        for r in run_sql(ALIAS_PERSON_SELECT, {"n": name}) or []:
            rows.setdefault(r.get("id"), _person_row(r))
    for wid in wids:
        for r in session.run(f"MATCH (p:Person) WHERE p.wikidata_id = $w {_PERSON_RETURN}", w=wid):
            rows.setdefault(r.get("id"), _person_row(r))
    # …and the spellings no exact string can enumerate: the ones LONGER than the
    # seed's. The variants above only shorten a name, so a seed written under
    # the fuller spelling ("Lachlan K. Murdoch") retrieved its twin and a seed
    # written under the shorter one never could. The 2026-11-04 rebuild wrote
    # News Corp's insiders from EDGAR first and the Wikidata part two hours
    # later, in its own scope: "Lachlan Murdoch" and "Robert James Thomson"
    # (alias "Robert Thomson") stayed beside "Lachlan K. Murdoch" and "Robert J
    # Thomson", pairs the scorer rates high as soon as it sees them (findings
    # item 55). The scorer still decides — its CIK, item, generation-mark and
    # birth guards are untouched; this only puts the pair in front of it.
    for name in seed_names:
        for r in _fulltext_name_candidates(name):
            rows.setdefault(r.get("id"), _person_row(r))
    return list(rows.values())


#: namesakes fetched per seed name — the scorer needs a shared company or birth
#: date anyway, and a twin hidden behind more namesakes than this waits for the
#: full scan rather than costing every scrape a long read
_FULLTEXT_CANDIDATE_CAP = 50

#: the persons who bear a name among their aliases, from the index over the
#: list's elements (`db.schema._BY_ITEM`)
ALIAS_PERSON_SELECT = f"SELECT {', '.join(_PERSON_COLUMNS)} FROM Person WHERE aliases CONTAINS :n"

_FULLTEXT_PERSON_SELECT = (
    f"SELECT {', '.join(_PERSON_COLUMNS)} FROM Person "
    "WHERE search_text CONTAINSTEXT :q AND search_text.toLowerCase() LIKE :pat "
    f"LIMIT {_FULLTEXT_CANDIDATE_CAP}"
)


def _fulltext_name_candidates(name: str) -> list[dict]:
    """Persons whose search text carries `name`'s surname as a word and its given
    name anywhere — the fetch for spellings longer than the seed's.

    `CONTAINSTEXT` is OR-only over its tokens (reference: `search` in routers/search.py), so
    the indexed word is ONE token, the surname — the rarer word of a name — and
    the given name narrows that set with a LIKE, which composes with the index
    lookup as an AND filter. Word order does not matter: both words must be
    present, so "Murdoch Lachlan" fetches the same rows. A name with fewer than
    two substantive words is skipped — "J. Smith" would fetch every Smith, and
    the scorer's own guard keeps such a name's initial for the same reason.

    Asked in plain letters, which every search text holds beside its own
    (`app.searchable`), and once more for a name with a written-out form:
    "Søren Brinck" fetches both "Soren Brinck" and "Soeren Brinck"."""
    found: list[dict] = []
    for plain in dict.fromkeys((fold(name), write_out(name))):
        toks = [t for t in _WORD.findall(plain) if t not in _HONORIFICS and t not in _GENERATION_WORDS]
        full = [t for t in toks if len(t) > 1]
        if len(full) >= 2:
            found += run_sql(_FULLTEXT_PERSON_SELECT, {"q": full[-1], "pat": f"%{full[0]}%"}) or []
    return found


class ScanTooLarge(RuntimeError):
    """A full scan was asked for on a graph too large to load every person."""


def _components(n: int, linked) -> list[list[int]]:
    """The indexes 0…n-1 as sets connected by ``linked(i, j)``, largest first.
    Evidence between two people is evidence about those two: a group is one
    person only as far as its members are linked, pair by pair (findings item
    124)."""
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in combinations(range(n), 2):
        if find(i) != find(j) and linked(i, j):
            parent[find(i)] = find(j)
    sets: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        sets[find(i)].append(i)
    return sorted(sets.values(), key=len, reverse=True)


def scan_duplicate_groups(seed_ids: list[str] | None = None) -> list[dict]:
    """
    Suggest likely-duplicate person nodes for review (does NOT merge).

    `seed_ids=None` scans every person (the full, periodic dedup). Passing a list
    scopes the scan to just those persons + their exact-name/wikidata match
    candidates — the post-scrape auto-dedup uses this so it stays fast on a large DB
    (an empty list means "nothing was touched" → no groups). Signals:
      - same name token set, across a person's full name AND every Wikidata
        alias (catches SEC "Last First" order + honorific/spelling, e.g. SEC's
        "Gates William H Iii" vs the "Bill Gates" node's "William H. Gates III"
        alias)
      - same birth date + place (links the same person across different name
        spellings, e.g. "Larry Page" / "Lawrence Page")
      - same surname + a shared company + a compatible given name — catches
        nickname/legal-name variants a static map can't, e.g. SEC's "Laurence
        Fink" vs Wikidata's "Larry Fink", both tied to BlackRock
      - sharing a connected company (corroboration for common names)

    Confidence: high = share birth date+place OR a company on a same-name match
    (or a fellow party of their 13D filing groups, `same_person.Ties`) that no
    sign of two people speaks against (`same_person.contradiction`, `.doubt`);
    medium = distinctive name match (3+ tokens) OR a surname+company name variant
    OR namesakes whose companies belong to one group (`person_evidence.SAME_GROUP`,
    findings item 231 — a reviewer's hint, never a merge);
    low = common 2-token name match with no corroboration.
    Feed a group's members into POST /persons/merge to resolve it.

    Two rules since findings item 124 (measured on the full UK register: 14
    million people of significant control, 2.4 million name-and-month groups):

    - **A birth month alone is evidence only for a rare name.** The register
      states month and year, never a day, and a common name has a namesake in
      the same month as a matter of course ("David Smith": 331 birth months
      among its bearers) — at least 25,000 such groups register-wide, up to
      7 % of the groups of a common name. A name whose bearers span at most
      `settings.PERSON_RARE_NAME_MONTHS` birth months (`_name_months`) merges
      on the month; any other needs a second fact about the same two people.
      A full date still stands alone.
    - **Evidence links two people, not a group.** One company shared by two of
      ten namesakes says nothing about the other eight. A group is "high" only
      where every member is linked to the others, pair by pair
      (`_components`); the linked members of a larger group are emitted as a
      group of their own.

    A full scan (`seed_ids=None`) loads every person and is refused on a graph
    of more than `settings.PERSON_FULL_SCAN_MAX` persons (`ScanTooLarge`): the
    register-sized graph is scanned scoped, from the persons a scrape wrote.
    """
    if seed_ids is not None and not seed_ids:
        return []                                            # scrape touched no persons
    from app.config import settings
    if seed_ids is None:
        total = int((run_sql("SELECT count(*) AS n FROM Person") or [{}])[0].get("n") or 0)
        if total > settings.PERSON_FULL_SCAN_MAX:
            raise ScanTooLarge(
                f"{total:,} persons: a full scan loads every one of them (limit "
                f"{settings.PERSON_FULL_SCAN_MAX:,}, PERSON_FULL_SCAN_MAX). Scan from the persons a "
                "scrape wrote instead: manage.py dedupe-persons --scraped-only")

    with db.get_session() as session:
        persons = _all_persons(session) if seed_ids is None else _candidate_persons(session, seed_ids)

        by_name: dict[tuple, list] = defaultdict(list)
        by_birth: dict[tuple, list] = defaultdict(list)
        by_surname: dict[str, list] = defaultdict(list)
        by_cik: dict[str, list] = defaultdict(list)
        for p in persons:
            if p["sec_cik"]:
                by_cik[p["sec_cik"]].append(p)
            # Index under the full name AND every alias, so a node whose full
            # name is one variant links to one recorded only as another person's
            # alias (SEC "Gates William H Iii" ↔ "Bill Gates" / "William H. Gates III").
            name_keys = {nk for name in [p["full_name"], *p["aliases"]] for nk in _name_keys(name) if nk}
            for nk in name_keys:
                by_name[nk].append(p)
            # a day, not a year alone: many were born in New York City in 1950 (item 372)
            if p["birth_place"] and len(_birth_parts(p["birth_date"])) == 3:
                by_birth[(p["birth_date"], _norm_place(p["birth_place"]))].append(p)
            if (surname := _surname_key(p["last_name"], p["full_name"])):
                by_surname[surname].append(p)

        groups: list[dict] = []
        seen: set[frozenset] = set()
        from app.person_evidence import SAME_GROUP, CompanySide
        side = CompanySide(session)
        ties = same_person.Ties(session, everybody=seed_ids is None)

        def _emit(members: list, base_reason: str, variant: bool = False,
                  match_key: tuple | None = None, hard_id: bool = False,
                  name_months: int = 1):
            """``name_months``: how many birth months the bearers of this name
            span in the scan (`_name_months`) — what makes a shared month
            evidence for a rare name and none for a common one."""
            ids = frozenset(m["id"] for m in members)
            if len(ids) < 2 or ids in seen:
                return
            ent = [ties.companies(m) for m in members]
            # What the members have in common: under one name, the parties of
            # their filing groups count beside the companies (`same_person.Ties`).
            # For two names of one surname only what each of them holds or runs
            # does: a family's 13D is full of one surname at one company.
            common = [ties.direct(m) if variant else ties.all(m) for m in members]
            shared_entity = any(a & b for a, b in combinations(common, 2))
            # A name-variant guess (different given names) is only worth surfacing
            # when a shared company corroborates it — otherwise it's just two people
            # who happen to share a surname.
            if variant and not shared_entity:
                return
            seen.add(ids)

            # the one that stays is the first of them from here on (`_stays_first`)
            order = _stays_first(members, [len(e) for e in ent])
            members, ent, common = ([x[i] for i in order] for x in (members, ent, common))

            # Two numbers of one register, two marks (Sr./Jr.), or one statement
            # naming both are DEFINITIVE, however alike the names — the hard
            # father/son backstop that makes the merges below safe. One rule with
            # the writers' (`app.same_person`, findings item 276).
            distinct_by = same_person.contradiction(members)
            if not distinct_by and not hard_id and ties.named_together(members):
                distinct_by = same_person.NAMED_TOGETHER
            marks = [generation_marks(m.get("full_name"), *(m.get("aliases") or [])) for m in members]
            if distinct_by:
                groups.append({
                    "confidence": "low", "likely_distinct": True,
                    "reason": ", ".join([base_reason, distinct_by]),
                    "suggested_keep_id": members[0]["id"],
                    "members": [_member(m, len(ent[i]))
                                for i, m in enumerate(members)],
                })
                return

            # Birth-date signal (place may be missing — BODS/PSC give date only).
            # Read at the precision both members state, and only for the members
            # who state one (findings item 122): those whose dates agree are
            # judged as a group of their own first, so a member without a date —
            # or with another one — does not merge along with them.
            clusters = birth_clusters(members)
            shared_birth = len(clusters) == 1 and len(clusters[0]) == len(members)
            conflict_birth = any(births_compare(a["birth_date"], b["birth_date"]) == "different"
                                 for a, b in combinations(members, 2))
            if not shared_birth and not hard_id:
                for cluster in clusters:
                    _emit(cluster, base_reason, variant=variant, match_key=match_key, name_months=name_months)
            # a month is thirty times weaker than a day — and no evidence at
            # all for a common name (findings item 124)
            month_only = shared_birth and any(len(_birth_parts(m["birth_date"])) < 3 for m in members)
            # Who is linked to whom by a fact about the two of them. Where that
            # does not join the whole group, the joined members are a group of
            # their own — unless a full birth date already makes the group one.
            # A shared company links any two; what the two COMPANIES say
            # (`person_evidence`: a shared owner, an ownership, one registered
            # office) links two whose birth dates agree — beside the month,
            # never in its place.
            side_evidence: set = set()

            def _linked(i: int, j: int) -> bool:
                if common[i] & common[j]:
                    return True
                # only where it decides: under a rare name the month does already
                if name_months <= settings.PERSON_RARE_NAME_MONTHS \
                        or births_compare(members[i]["birth_date"], members[j]["birth_date"]) != "same":
                    return False
                # a key the register gave both entries (the same identity-
                # verification day), else what their two companies say
                why = person_keys.shared_evidence(members[i]["match_keys"], members[j]["match_keys"]) \
                    or side.link(members[i]["id"], members[j]["id"])
                if why:
                    side_evidence.add(why)
                return bool(why)
            linked_sets = _components(len(members), _linked)
            linked = len(linked_sets) == 1
            if not linked and not hard_id and not variant and (month_only or not shared_birth):
                for idx in linked_sets:
                    if len(idx) >= 2:
                        _emit([members[i] for i in idx], base_reason, match_key=match_key,
                              name_months=name_months)
            # judge distinctiveness on the token set that actually matched (an alias
            # like "William H. Gates III" is distinctive even if a full name is not)
            distinctive = len(match_key if match_key is not None else _name_key(members[0]["full_name"])) >= 3

            reasons = [base_reason]
            if shared_entity and "company" not in base_reason:
                reasons.append("share a company")
            if shared_birth and "birth" not in base_reason:
                # the merge log keeps this line: a month is thirty times weaker
                # than a day, and says so
                reasons.append("same birth month" if month_only else "same birth date")
            if linked:
                reasons.extend(sorted(side_evidence))

            # A shared hard id (SEC CIK) is definitive: it identifies one filer
            # and can never be a father/son coincidence, so it merges regardless
            # of name, company or birth.
            if hard_id:
                groups.append({
                    "confidence": "high", "likely_distinct": False,
                    "reason": ", ".join(reasons),
                    "suggested_keep_id": members[0]["id"],
                    "members": [_member(m, len(ent[i])) for i, m in enumerate(members)],
                })
                return

            # Conflicting birth dates on a same-name group ⇒ almost certainly two
            # different people — flag as likely-distinct, don't suggest a merge.
            likely_distinct = conflict_birth and not shared_birth
            if variant:
                # different given names ⇒ needs review even with the shared company,
                # unless a matching birth date settles it
                confidence = "high" if shared_birth else "medium"
            elif shared_birth and (linked or not month_only):
                confidence = "high"
            elif shared_birth and name_months <= settings.PERSON_RARE_NAME_MONTHS:
                # a rare name: its bearers span so few birth months that two
                # different people in the same one are under 1 % likely
                confidence = "high"
                reasons.append("a rare name")
            elif shared_birth:
                # the same name and the same birth month, and nothing else that
                # is about these two: for a common name a namesake is to be
                # expected. Waits for a second fact (or a human).
                confidence = "medium" if distinctive else "low"
                reasons.append(f"a birth month alone does not tell namesakes apart — the name spans "
                               f"{name_months} birth months")
            elif likely_distinct:
                confidence = "low"
                reasons.append("but DIFFERENT birth dates — likely distinct people")
            elif shared_entity and not linked:
                # some of them share a company; those were emitted as a group
                # of their own above — the rest are namesakes until shown otherwise
                confidence = "medium" if distinctive else "low"
                reasons.append("only some of them share a company")
            elif shared_entity:
                # One name at one company: one person, unless something says a
                # father and his son (`same_person.doubt`). Until 2026-12-23 two
                # entries with letter for letter the same name waited here for a
                # human, on the user's word of 2026-09-11 — while the writers
                # joined just such pairs by the name alone, 31 of them on dev,
                # with no line in the merge log. The writers leave them to this
                # line now, and the user chose to join them (findings item 276).
                why_not = same_person.doubt(session, members)
                confidence = "medium" if why_not else "high"
                if why_not:
                    reasons.append(why_not)
            else:
                confidence = "medium" if distinctive else "low"
                # Nothing is about these two but the name — unless their
                # companies are one group's: worth a reviewer's look before the
                # bare namesakes, and never a merge (findings item 231; of dev's
                # 12 such pairs four were an SEC insider and a Companies House
                # officer of one group — SoftBank, BlackRock twice, Sony).
                if all(side.one_group(ent[i], ent[j]) for i, j in combinations(range(len(members)), 2)):
                    confidence = "medium"
                    reasons.append(SAME_GROUP + " — rule out a relative")
            # A mark on one name and none on the other is a doubt, not a
            # verdict — the father is rarely written "Sr." — so the group
            # waits for a human unless a birth date settles it, or the one
            # seat both sources name (findings item 365).
            if confidence == "high" and not shared_birth and any(marks) and not all(marks):
                seat = same_person.same_seat(session, members, _unmarked_key)
                confidence = "high" if seat else "medium"
                reasons.append("one name carries a Jr./Sr./III the other lacks"
                               + (f", but {seat}" if seat else " — rule out a relative"))

            groups.append({
                "confidence": confidence,
                "likely_distinct": likely_distinct,
                "reason": ", ".join(reasons),
                "suggested_keep_id": members[0]["id"],
                "members": [_member(m, len(ent[i])) for i, m in enumerate(members)],
            })

        # A shared SEC CIK is a hard identifier — the SEC assigns one per filer,
        # so it is the same person across every spelling and can never conflate a
        # father and son (who get distinct CIKs). Emitted first, as definitive.
        for members in by_cik.values():
            _emit(members, "same SEC CIK", hard_id=True)
        for members in by_birth.values():
            _emit(members, "same birth date + place")
        for nk, members in by_name.items():
            _emit(members, "same name/alias (order/spelling/title)", match_key=nk,
                  name_months=_name_months(members))
        # Surname + shared company + compatible given name — catches nickname and
        # legal-name variants (Larry/Laurence Fink) that no name-token or birth
        # signal links. Only pairs with differing given names reach here; identical
        # names are already handled by the name-token pass above.
        for members in by_surname.values():
            if len(members) < 2:
                continue
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    a, b = members[i], members[j]
                    if _name_keys(a["full_name"]) & _name_keys(b["full_name"]):
                        continue
                    if _first_compatible(a["first_name"] or a["full_name"],
                                         b["first_name"] or b["full_name"]):
                        _emit([a, b], "same surname + shared company (name variant)", variant=True)

        # Drop groups a human has confirmed are different people (NOT_DUPLICATE).
        scan_ids = None if seed_ids is None else [p["id"] for p in persons]
        dismissed = _dismissed_pairs(session, scan_ids)

    groups = [g for g in groups if not _all_pairs_dismissed(g["members"], dismissed)]
    rank = {"high": 0, "medium": 1, "low": 2}
    groups.sort(key=lambda g: (rank[g["confidence"]], g["reason"]))
    return groups


def _all_pairs_dismissed(members: list, dismissed: set) -> bool:
    """True if every pair in the group is marked NOT_DUPLICATE (confirmed distinct)."""
    ids = [m["id"] for m in members]
    return all(frozenset((a, b)) in dismissed for a, b in combinations(ids, 2))


#: scan-and-merge passes of one auto-dedup run. A pass after the first only
#: follows merges of the pass before, so the count is the longest chain of
#: records that reach each other through a merge: two on dev (item 145). The
#: cap is a guard against a scan that keeps finding the pair it just merged.
DEDUP_MAX_PASSES = 5


def deduplicate_high_confidence(apply: bool = True, seed_ids: list[str] | None = None) -> dict:
    """
    Scan for duplicate persons and auto-merge only HIGH-confidence, non-distinct
    groups — a matching name/alias token set backed by a shared company or birth
    date. Medium/low groups (surname/company name variants, conflicting-birth
    pairs) are returned untouched under `needs_review` for a human to resolve via
    POST /persons/merge. Pass apply=False for a dry run (report only).

    `seed_ids` scopes the scan to just the persons a scrape touched (+ their exact
    match candidates) so the post-scrape auto-dedup stays fast on a large DB; None
    scans everything (the manual/periodic full dedup).

    Scan and merge are repeated until a pass merges nothing (at most
    `DEDUP_MAX_PASSES`); `needs_review` is the last scan's, `passes` how many ran,
    `merging_passes` how many of them merged something.
    """
    merged: list[dict] = []
    needs_review: list[dict] = []
    seeds = seed_ids
    passes = merging = 0
    # A merge changes what the scan saw: the group that named the record just
    # merged away cannot be merged from that scan (findings item 145). Two
    # records of "Robert Christopher Massey" merged on their rare name, and the
    # one merged away was the one that shared a company with "Robert Massey" —
    # that pair, rated high, stayed on the review list. So the scan is repeated
    # while a pass merges anything, and every pair is judged again on what the
    # records hold NOW; a vanished record's forward is not followed, which
    # would merge on evidence collected for another record.
    while passes < DEDUP_MAX_PASSES:
        passes += 1
        needs_review = []
        survivors: list[str] = []
        for g in scan_duplicate_groups(seed_ids=seeds):
            if g["confidence"] != "high" or g.get("likely_distinct"):
                needs_review.append(g)
                continue
            keep = g["suggested_keep_id"]
            keep_name = next((m["full_name"] for m in g["members"] if m["id"] == keep), keep)
            done: list[str] = []
            for m in g["members"]:
                if m["id"] == keep:
                    continue
                if apply:
                    try:
                        # the survivor may come back under a better id (a `wd:`
                        # person that took the twin's CIK is `sec:` now): the
                        # group's next merge and the report use that id
                        keep = merge_person_records(keep, m["id"], reason=g["reason"])
                    except ValueError:
                        continue  # node vanished (merged in a prior group): the next pass sees the survivor
                done.append(m["full_name"])
            if done:
                merged.append({"keep_id": keep, "keep_name": keep_name, "merged": done})
                survivors.append(keep)
        merging += bool(survivors)
        if not apply or not survivors:
            break                     # a dry run cannot see past its first pass; nothing merged = stable
        if seed_ids is not None:
            # a scoped scan goes on from what it started with and what it made:
            # an id merged away fetches nothing, its survivor fetches the rest
            seeds = list(dict.fromkeys([*seed_ids, *survivors, *(seeds or [])]))
    return {
        "applied": apply,
        "merged": merged,
        "merged_count": sum(len(x["merged"]) for x in merged),
        "needs_review": needs_review,
        "review_count": len(needs_review),
        "passes": passes,                 # scans run, the last one finding nothing to merge
        "merging_passes": merging,        # … and those that merged something
    }
