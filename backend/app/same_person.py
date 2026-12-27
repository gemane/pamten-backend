"""Whether two entries are one person — one rule for everything that joins people
(findings item 276; the user, 2026-12-23: "I expect the use of the same helper
for all person merges").

The rule is old: a name alone proves nothing, something besides it must agree.
But it was asked in one place, the duplicate check, and the writers run before
that. Each of them took any person of exactly the same name, whatever the
company: the SEC's writer (only another CIK stopped it), Wikidata's (nothing
did), the ownership tables'. What they had joined was one entry by the time the
check looked, with no line in the merge log and no way back. Whether Nelson
Peltz of Trian's group at Wendy's and Nelson Peltz on Unilever's board were one
or two depended on which of them was written first. 11 % of the SEC's persons on
dev have a namesake of exactly their name in the full UK register.

So there are two doors now, and both are here:

- **A writer** knows a person by a number a register gave them (the SEC's CIK,
  Wikidata's item), or meets the entry its OWN source has already written under
  this name at this company (`own_entry`) — the same statement read again,
  another form of the same filer. Anybody else gets an entry of their own.
- **The duplicate check** (`person_dedup.scan_duplicate_groups`, after every
  scrape) joins two entries, with a line in the merge log and an undo. What it
  asks about the two is here: the companies and fellow parties they have in
  common (`Ties`), what says they are two people (`contradiction`,
  `Ties.named_together`), what leaves them to a human (`doubt`).

A new source needs neither a lookup by name nor a rule of its own: it passes the
company to its person writer (`tests/test_same_person.py` fails on a writer that
looks a Person up by name).
"""
from __future__ import annotations

from datetime import date, timedelta
from itertools import combinations

from app.db.edge_filters import not_ended
from app.generations import generation_marks, marks_conflict
from app.roles import canonical_role

DIFFERENT_CIK = "but DIFFERENT SEC CIKs — distinct filers"
DIFFERENT_ITEM = "but DIFFERENT Wikidata items — distinct people"
DIFFERENT_MARK = "but DIFFERENT generational marks (Sr./Jr., II/III) — distinct people"
NAMED_TOGETHER = "but ONE statement names them both as its parties — distinct people"

DIED_BEFORE = "one died before a filing of the other — rule out a relative"
LISTED_TWICE = "one register lists them both there under two numbers — rule out a relative"

#: the ids of the UK's registers of people: a number per entry, not per person
#: (one director holds several officer ids), so two of them prove neither
_REGISTERS_OF_PEOPLE = ("choff:", "chpsc:")
#: how long after a death the dead person's own filings may still arrive — an
#: executor's last Form 4, the year-end 13G, a register that has not been told
_LATE_FILINGS = timedelta(days=365)
_KNOWLEDGE_BASE = "wikidata"
_SEC = "sec-edgar"
#: how far apart two sources date the start of one seat: the day of the election
#: against the Form 3, due ten days later. Of the 51 open seats the SEC and
#: Wikidata both date on dev, 49 agree within it and 2 are years apart (a company
#: went public long after the seat began)
_ONE_START = timedelta(days=31)


# ── What says "two people" ───────────────────────────────────────────────────

def contradiction(people: list[dict]) -> str | None:
    """Why these are certainly not one person, or None: two SEC numbers (one
    per filer), two Wikidata items (one per human), or two different
    generational marks across a name and its aliases ("…, Sr." against "…,
    Jr.", `app.generations`; Thomas Murphy, 2026-10-25). Whoever has no number
    or no mark contradicts nothing."""
    if len({p["sec_cik"] for p in people if p.get("sec_cik")}) >= 2:
        return DIFFERENT_CIK
    if len({p["wikidata_id"] for p in people if p.get("wikidata_id")}) >= 2:
        return DIFFERENT_ITEM
    marks = [generation_marks(p.get("full_name"), *(p.get("aliases") or [])) for p in people]
    if any(marks_conflict(a, b) for a, b in combinations(marks, 2)):
        return DIFFERENT_MARK
    return None


def _latest_day(value: str | None) -> date | None:
    """The last day a date of any precision can mean: "2018" → 2018-12-31,
    "2018-10-00" → 2018-10-31."""
    parts = [int(p) if p.isdigit() else 0 for p in str(value or "")[:10].split("-")] + [0, 0]
    year, month, day = parts[:3]
    if not year:
        return None
    try:
        if month and day:
            return date(year, month, day)
        following = date(year + 1, 1, 1) if month in (0, 12) else date(year, month + 1, 1)
        return following - timedelta(days=1)
    except ValueError:
        return None


def _first_day(value: str | None) -> date | None:
    """The first day a date of any precision can mean: "2018" → 2018-01-01."""
    last = _latest_day(value)
    parts = [p for p in str(value or "")[:10].split("-") if p.isdigit() and int(p)]
    return last and (last if len(parts) >= 3 else last.replace(day=1) if len(parts) == 2
                     else last.replace(month=1, day=1))


def _filed_after(session, person_id: str, death: date) -> bool:
    """Whether a register's statement about ``person_id`` is one no one who
    died on ``death`` can have caused: a seat taken after it, or any statement
    more than a year later. Wikidata's own lines are left out — it dates an
    undated seat by the day it was read, and every founder dead since 1887 has
    one "stated" yesterday."""
    rows = list(session.run(
        "MATCH (x:Person {id: $id})-[r:OWNS|HAS_ROLE]->(e:Entity) "
        "RETURN type(r) AS kind, r.source_id AS source, r.since AS since, r.source_date AS stated", id=person_id))
    rows += list(session.run(
        "MATCH (x:Person {id: $id})-[r:MEMBER_OF]->(g:VotingGroup) "
        "RETURN 'MEMBER_OF' AS kind, r.source_id AS source, r.since AS since, r.source_date AS stated", id=person_id))
    for r in rows:
        if r.get("source") == _KNOWLEDGE_BASE:
            continue
        taken = _latest_day(r.get("since")) if r.get("kind") == "HAS_ROLE" else None
        stated = _latest_day(r.get("stated"))
        if (taken and taken > death) or (stated and stated > death + _LATE_FILINGS):
            return True
    return False


def doubt(session, members: list[dict]) -> str | None:
    """What leaves entries of one name at one company to a human although
    nothing proves them two, or None. A father and a son look like this: the
    same name, the same company, no birth date (the user, 2026-09-10). Until
    2026-12-23 every pair with letter for letter the same name waited; the
    writers had meanwhile joined 31 of dev's by that name, Elon Musk and Sergey
    Brin among them. Now the pair is joined unless it shows one of these signs:

    - one of them died before a filing of the other (`_filed_after`): Berkshire's
      Thomas Murphy, dead since 2022, and the son who took a seat there;
    - one register of people lists both at the company under two numbers. It
      does that to one person too, so it is a doubt and no proof; where it
      states both birth months, those decide before this is asked."""
    ids = [str(m.get("id") or "") for m in members]
    if any(sum(i.startswith(prefix) for i in ids) > 1 for prefix in _REGISTERS_OF_PEOPLE):
        return LISTED_TWICE
    for dead in members:
        death = _latest_day(dead.get("death_date"))
        if death and any(_filed_after(session, m["id"], death) for m in members
                         if m is not dead and not m.get("death_date")):
            return DIED_BEFORE
    return None


# ── What settles a mark only one of two names carries ────────────────────────

def _open_seats(session, person_id: str) -> list[dict]:
    return [{k: r.get(k) for k in ("company", "name", "role", "source", "since")} for r in session.run(
        f"MATCH (x:Person {{id: $id}})-[r:HAS_ROLE]->(e:Entity) WHERE {not_ended('r')} RETURN e.id AS company, "
        "e.name AS name, r.role AS role, r.source_id AS source, r.since AS since", id=person_id)]


def _start_agrees(sec: dict, wiki: dict, sec_marked: bool) -> bool:
    """Whether the two seats began at one time. Wikidata's has to be dated: it
    keeps many a seat open whose holder has left, and an undated one can be the
    father's. Where the SEC dates its own too, the two agree within
    `_ONE_START` at the precision each states. Where it does not — a Form 4
    ticks "director" and gives no day — the mark has to be Wikidata's: a
    record the SEC keeps as "…, Jr." says there is another of the name."""
    known, stated = _first_day(wiki["since"]), _first_day(sec["since"])
    if not known:
        return False
    if not stated:
        return not sec_marked
    return stated <= _latest_day(wiki["since"]) + _ONE_START and known <= _latest_day(sec["since"]) + _ONE_START


def same_seat(session, members: list[dict], key) -> str | None:
    """What settles a "Jr." only one of two entries carries, as the merge log
    says it, or None: the SEC and Wikidata both name them in the same open
    seat of one company, from one time on, and neither knows a second bearer
    of the name in it (the user, 2026-12-24; findings item 365).

    A mark on one side alone leaves a pair to a human, for a father is rarely
    written "Sr.". But Wikidata lists every name a person was ever given, the
    SEC the one they file under: Reed Hastings stood twice on Anthropic's board
    for the alias "Wilmot Reed Hastings, Jr.", Joe Gebbia on Tesla's and Charles
    Moorman, "IV", on Chevron's. A father and a son on one board are two
    insiders and file apart, so the SEC names both.

    ``key``: a name as the scan compares it, without the mark."""
    if len(members) != 2:
        return None
    names = {k for m in members for n in [m.get("full_name"), *(m.get("aliases") or [])] if len(k := key(n)) >= 2}
    seats = [_open_seats(session, m["id"]) for m in members]
    for i, j in ((0, 1), (1, 0)):
        marked = bool(generation_marks(members[i].get("full_name"), *(members[i].get("aliases") or [])))
        for sec in seats[i]:
            for wiki in seats[j]:
                role = canonical_role(sec["role"])
                if (sec["source"], wiki["source"]) != (_SEC, _KNOWLEDGE_BASE) or sec["company"] != wiki["company"] \
                        or role != canonical_role(wiki["role"]) or not _start_agrees(sec, wiki, marked):
                    continue
                bearers = {r.get("id") for r in session.run(
                    f"MATCH (e:Entity {{id: $eid}})<-[r:HAS_ROLE]-(p:Person) WHERE {not_ended('r')} RETURN p.id AS id, "
                    "p.full_name AS full_name, p.aliases AS aliases, r.role AS role", eid=sec["company"])
                    if canonical_role(r.get("role")) == role
                    and any(key(n) in names for n in [r.get("full_name"), *(r.get("aliases") or [])])}
                if bearers == {m["id"] for m in members}:
                    return f"the SEC and Wikidata both name the same seat: {sec['role']} of {sec['name']}"
    return None


# ── What two entries have in common ──────────────────────────────────────────

class Ties:
    """The companies people are tied to, for one scan: each person read once,
    or everybody in a few queries (``everybody``, the full scan: one query per
    person was 1,075 round trips on a graph of 7,700 people, 2026-11-22).

    Two kinds count besides a holding and a seat, both from a 13D filing group
    the person is a party of (`MEMBER_OF`): the company the group holds, and
    the group's other parties. 313 of dev's 332 group members have no other
    tie, so the check took them for people without any company: Paul S. Levy
    of JLL's group and Paul S. Levy on the board of the same Builders
    FirstSource stood twice."""

    def __init__(self, session, everybody: bool = False):
        self._session = session
        self._everybody = everybody
        self._direct: dict[str, set] = {}
        self._memberships: dict[str, dict] = {}        # person → {group: (first day, last day) named}
        self._groups: dict[str, tuple[set, set]] = {}  # group → (the companies it holds, its parties)
        if everybody:
            self._read_everybody()

    def _read_everybody(self) -> None:
        for r in self._session.run(
                "MATCH (x:Person)-[]-(e:Entity) RETURN x.id AS pid, collect(DISTINCT e.id) AS ids"):
            self._direct[r.get("pid")] = set(r.get("ids") or [])
        for r in self._session.run(
                "MATCH (x:Person)-[m:MEMBER_OF]->(g:VotingGroup) "
                "RETURN x.id AS pid, g.id AS gid, m.since AS first, m.source_date AS last"):
            self._memberships.setdefault(r.get("pid"), {})[r.get("gid")] = (r.get("first"), r.get("last"))
        held = {r.get("gid"): set(r.get("ids") or []) for r in self._session.run(
            "MATCH (g:VotingGroup)-[:OWNS]->(e:Entity) RETURN g.id AS gid, collect(DISTINCT e.id) AS ids")}
        parties = {r.get("gid"): set(r.get("ids") or []) for r in self._session.run(
            "MATCH (g:VotingGroup)<-[:MEMBER_OF]-(x) RETURN g.id AS gid, collect(DISTINCT x.id) AS ids")}
        self._groups = {g: (held.get(g, set()), parties.get(g, set())) for g in {*held, *parties}}

    def direct(self, person: dict) -> set:
        """The companies the person holds, runs or sits on the board of."""
        pid = person["id"]
        if pid not in self._direct:
            if self._everybody:
                return self._direct.setdefault(pid, set())      # tied to no company
            rec = self._session.run(
                "MATCH (x:Person {id:$id})-[]-(e:Entity) RETURN collect(DISTINCT e.id) AS ids", id=pid).single()
            self._direct[pid] = set((rec or {}).get("ids") or [])
        return self._direct[pid]

    def _member_of(self, person: dict) -> dict:
        pid = person["id"]
        if pid not in self._memberships:
            rows = []
            # a UK register's person no SEC statement was joined to is in no filing
            # group, and a common name brings hundreds of them into a scoped scan
            if not self._everybody and (person.get("sec_cik") or not pid.startswith(_REGISTERS_OF_PEOPLE)):
                rows = self._session.run(
                    "MATCH (x:Person {id:$id})-[m:MEMBER_OF]->(g:VotingGroup) "
                    "RETURN g.id AS gid, m.since AS first, m.source_date AS last", id=pid)
            self._memberships[pid] = {r.get("gid"): (r.get("first"), r.get("last")) for r in rows}
        return self._memberships[pid]

    def _group(self, group_id: str) -> tuple[set, set]:
        if group_id not in self._groups:
            def ids(query: str) -> set:
                rec = self._session.run(query, gid=group_id).single()
                return set((rec or {}).get("ids") or [])
            self._groups[group_id] = (
                ids("MATCH (g:VotingGroup {id: $gid})-[:OWNS]->(e:Entity) RETURN collect(DISTINCT e.id) AS ids"),
                ids("MATCH (g:VotingGroup {id: $gid})<-[:MEMBER_OF]-(x) RETURN collect(DISTINCT x.id) AS ids"))
        return self._groups[group_id]

    def companies(self, person: dict) -> set:
        """`direct`, and the companies the person's filing groups hold."""
        return self.direct(person).union(*(self._group(g)[0] for g in self._member_of(person)))

    def all(self, person: dict) -> set:
        """`companies`, and the other parties of those groups: James Healy is
        named on Vera Therapeutics and on Jade Biosciences, each time beside the
        same Sofinnova funds."""
        parties = set().union(*(self._group(g)[1] for g in self._member_of(person)))
        return self.companies(person) | (parties - {person["id"]})

    def named_together(self, people: list[dict]) -> bool:
        """Whether one statement of a filing group names two of these as its
        parties, which makes them two people: a family's 13D lists father and
        son. One party spelt otherwise in a later statement is not that — the
        first spelling was last named before the second one appeared."""
        for a, b in combinations(people, 2):
            mine, theirs = self._member_of(a), self._member_of(b)
            for group in set(mine) & set(theirs):
                first = [str(d) for d in (mine[group][0], theirs[group][0]) if d]
                last = [str(d) for d in (mine[group][1], theirs[group][1]) if d]
                if len(first) < 2 or len(last) < 2 or max(first) <= min(last):
                    return True
        return False


# ── What a writer may take for the person it is writing ──────────────────────

def _people(session, company_id: str, *patterns: str) -> list[dict]:
    """The persons ``p`` of the patterns, each once, with the ``sources`` of the
    lines ``r`` that tie them there."""
    found: dict[str, dict] = {}
    for pattern in patterns:
        for r in session.run(
                f"MATCH (e:Entity {{id: $eid}}){pattern} RETURN p.id AS id, p.full_name AS full_name, "
                "p.aliases AS aliases, p.sec_cik AS sec_cik, p.wikidata_id AS wikidata_id, r.source_id AS source",
                eid=company_id):
            person = found.setdefault(r.get("id"), {
                "id": r.get("id"), "full_name": r.get("full_name"), "aliases": list(r.get("aliases") or []),
                "sec_cik": r.get("sec_cik"), "wikidata_id": r.get("wikidata_id"), "sources": set()})
            person["sources"].add(r.get("source"))
    return list(found.values())


def at_company(session, company_id: str) -> list[dict]:
    """Everybody the graph ties to the company — a holding, a seat, a place in
    a filing group that holds it — each with the ``sources`` of those lines.
    Asked from the company's side, so a name a thousand people bear costs no
    more than a rare one."""
    return _people(session, company_id, "<-[r:OWNS|HAS_ROLE]-(p:Person)",
                   "<-[:OWNS]-(g:VotingGroup)<-[r:MEMBER_OF]-(p:Person)")


def _spellings(name: str) -> set[str]:
    """The name, and one of two words in the other order: EDGAR writes "Brin
    Sergey" on one form and "Sergey Brin" on the next."""
    words = (name or "").split()
    return {" ".join(words).casefold()} | ({f"{words[1]} {words[0]}".casefold()} if len(words) == 2 else set())


def _bears(person: dict, name: str) -> bool:
    names = {" ".join(n.split()).casefold() for n in [person.get("full_name"), *(person.get("aliases") or [])] if n}
    return bool(names & _spellings(name))


def named_at(session, name: str, company_id: str) -> list[dict]:
    """The people of exactly this name (or alias) whom the graph ties to the
    company, whichever source said so."""
    return [p for p in at_company(session, company_id) if _bears(p, name)]


def named_beside(session, name: str, company_id: str) -> list[dict]:
    """The people of exactly this name (or alias) who are parties of a filing
    group the company itself is a party of: Tempus AI and Eric Lefkofsky report
    their shares of Personalis together (findings item 367).

    The duplicate check counts such a tie (`Ties.all`). A writer does not: what
    it takes by a name is joined without a line in the log. A row of the
    company's own ownership table may (`table_pass._table_holder_node`) — it
    writes nobody it does not find, so the row of the holder of all of Tempus
    AI's Class B shares was lost."""
    beside = _people(session, company_id, "-[:MEMBER_OF]->(g:VotingGroup)<-[r:MEMBER_OF]-(p:Person)")
    return [p for p in beside if _bears(p, name)]


def own_entry(session, name: str, *, source_id: str | None, company_id: str | None,
              sec_cik: str | None = None, wikidata_id: str | None = None) -> dict | None:
    """The entry ``source_id`` itself has already written for ``name`` at
    ``company_id``, or None — all a writer may find by a name (the module's
    docstring). The number the statement gives, when it gives one, has been
    looked up before; here it only rules out an entry with another one.

    A line of the source counts, and so does its claim: once the check has
    joined the SEC's Tim Cook with Wikidata's, the seat they shared can carry
    the other source's name, and the next scrape must not write a second entry.

    Where several fit — father and son, each with his CIK, and a statement that
    names one of them without a number — the entry without a number is the one
    the source wrote for exactly such a statement; with none yet, and more than
    one person it could be, it is nobody's."""
    if not (name and source_id and company_id):
        return None
    stated = {"full_name": name, "sec_cik": sec_cik, "wikidata_id": wikidata_id}
    fits = [p for p in named_at(session, name, company_id)
            if not contradiction([p, stated]) and (source_id in p["sources"]
                                                   or _claimed(p["id"], company_id, source_id))]
    return _the_one(fits, lambda p: not p["sec_cik"] and not p["wikidata_id"])


def _the_one(fits: list[dict], unnumbered) -> dict | None:
    """Of the entries a statement without a number could mean, the one made for
    such a statement — so reading it again ends there, however many bear the
    name — else the only one; None when it could be any of several."""
    plain = sorted((p for p in fits if unnumbered(p)), key=lambda p: p["id"])
    if plain:
        return plain[0]
    return fits[0] if len(fits) == 1 else None


def peer_entry(session, ref: dict, source_id: str) -> dict | None:
    """The entry a peer's snapshot (`routers.federation`) has already brought
    for the person ``ref`` states without a number this graph knows, or None.
    A snapshot is one list of people, each with the companies apart, so the
    name is looked for among this peer's own entries and nowhere else; two
    birth dates that differ are two people."""
    from app.person_names import births_compare
    name = (ref.get("full_name") or ref.get("name") or "").strip()
    columns = ("id", "full_name", "sec_cik", "wikidata_id", "birth_date")
    brought = [{c: r.get(c) for c in columns} for r in session.run(
        "MATCH (p:Person {full_name: $name}) WHERE p.source_id = $sid RETURN "
        + ", ".join(f"p.{c} AS {c}" for c in columns), name=name, sid=source_id)]
    fits = [p for p in brought if not contradiction([p, {**ref, "full_name": name}])
            and births_compare(p["birth_date"], ref.get("birth_date")) != "different"]
    return _the_one(fits, lambda p: not (p["sec_cik"] or p["wikidata_id"] or p["birth_date"]))


def _claimed(person_id: str, company_id: str, source_id: str) -> bool:
    from app.claims import claims_for
    return any(c.get("source_id") == source_id for c in claims_for(from_id=person_id, to_id=company_id))
