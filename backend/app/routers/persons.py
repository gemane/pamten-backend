from fastapi import APIRouter, HTTPException, Depends, Query
from app.models.person import PersonCreate, PersonResponse, PersonMergeRequest, KeepSeparateRequest
from app.generations import generation_marks, marks_conflict
from app.auth.dependencies import require_contributor
from app.database import db
from app import person_keys, suppressions
from app.db.arcadedb import run_sql
from app.merged_ids import record_merge, resolve_current_id
from app.claims import migrate_claims
from app.scraper.edge_schema import OWNS_PROPS, RELATED_TO_PROPS, ROLE_PROPS
from app.scraper.names import same_given_name
from collections import defaultdict
from datetime import datetime, timezone
from itertools import combinations
import re
import uuid

router = APIRouter(prefix="/persons", tags=["Persons"])

_HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "sir", "prof", "mx", "madam", "hon", "rev"}

def _name_key(full_name: str | None) -> tuple:
    """Order/case/honorific-insensitive token set — 'Page Lawrence' == 'Lawrence Page'.

    Middle INITIALS are dropped: "Eric E. Schmidt" is not a different person from
    "Eric Schmidt", and treating the "e" as a distinguishing token kept SEC's
    initialled filings apart from their Wikidata nodes forever. Only when at
    least two substantive tokens remain — "J. Smith" keeps its initial, because
    reducing it to ("smith",) would match every Smith in the graph.
    """
    toks = [t for t in re.findall(r"[a-z0-9]+", (full_name or "").lower()) if t not in _HONORIFICS]
    substantive = [t for t in toks if len(t) > 1]
    return tuple(sorted(substantive if len(substantive) >= 2 else toks))


def _name_lookup_variants(name: str) -> set[str]:
    """Spellings of `name` to look up by exact (indexed) match, besides itself.

    The scan matches on `_name_key`, but the scoped candidate set can only be
    fetched by exact string — so a seed could never RETRIEVE the node it would
    then have matched. SEC writes "Eric E. Schmidt" and "Page Lawrence";
    Wikidata holds "Eric Schmidt" and "Larry Page". Both differences are
    mechanical, so the variants are generated the same way rather than guessed:
    drop the initials, and swap a two-token name's order.

    Deliberately not exhaustive — no string can enumerate every spelling with a
    given key: every variant here is SHORTER than the name, so a seed written
    under the fuller spelling finds its twin and one written under the shorter
    never did. `_fulltext_name_candidates` fetches that direction. Nickname
    matches against pre-existing persons stay the full scan's job.
    """
    toks = [t for t in re.findall(r"[A-Za-z0-9.'-]+", name or "") if t.lower().strip(".") not in _HONORIFICS]
    full = [t for t in toks if len(t.strip(".")) > 1]
    out = set()
    if len(full) >= 2:
        out.add(" ".join(full))                    # "Eric E. Schmidt" → "Eric Schmidt"
        if len(full) == 2:
            out.add(f"{full[1]} {full[0]}")        # "Page Lawrence" → "Lawrence Page"
    if len(toks) == 2:
        out.add(f"{toks[1]} {toks[0]}")
    out.discard(name)
    return out


def _norm_place(place: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (place or "").lower())


def _first_token(name: str | None) -> str:
    m = re.findall(r"[a-z0-9]+", (name or "").lower())
    return m[0] if m else ""


def _surname_key(last_name: str | None, full_name: str | None) -> str:
    """Normalised surname — the final token of the parsed last_name if present,
    else the final (honorific-stripped) token of the full name.

    The FINAL token, not the whole field: `parse_full_name` splits on the first
    space, so every middle name lands in last_name — "Eric E. Schmidt" parses to
    ("Eric", "E. Schmidt") and keying on "eschmidt" put him in a different bucket
    from "Eric Schmidt", which is why the two never met. Being slightly lossy
    here (a Dutch "Van Der Berg" keys as "berg") only widens the candidate
    bucket; the pair still needs a shared company and a compatible given name,
    and only ever reaches `medium` — review, not an automatic merge.
    """
    source = last_name if (last_name and last_name.strip()) else full_name
    toks = [t for t in re.findall(r"[a-z0-9]+", (source or "").lower()) if t not in _HONORIFICS]
    return toks[-1] if toks else ""


def _first_compatible(a: str | None, b: str | None) -> bool:
    """
    True if two given names plausibly denote the same person — an exact match, a
    known nickname/legal-name pair (Bob↔Robert), a prefix (Dave↔David), or a
    shared two-letter stem (Larry↔Laurence). Intentionally lenient: it only ever
    fires as a *review* suggestion alongside a shared company and surname.
    """
    a, b = _first_token(a), _first_token(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if same_given_name(a, b):                            # Bob ↔ Robert (cross-initial)
        return True
    if a.startswith(b) or b.startswith(a):               # Dave ↔ David, Ed ↔ Edward
        return True
    if len(a) >= 2 and a[:2] == b[:2]:                   # Larry ↔ Laurence, Steve ↔ Stephen
        return True
    return False


@router.get("/duplicates")
def find_duplicate_persons(_: dict = Depends(require_contributor)):
    """List likely-duplicate person groups for review (does NOT merge)."""
    try:
        groups = scan_duplicate_groups()
    except ScanTooLarge as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"count": len(groups), "groups": groups}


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


_PERSON_RETURN = (
    "RETURN p.id AS id, p.full_name AS full_name, p.wikidata_id AS wikidata_id, "
    "p.sec_cik AS sec_cik, "
    "p.birth_date AS birth_date, p.birth_place AS birth_place, p.birth_country AS birth_country, "
    "p.first_name AS first_name, p.last_name AS last_name, p.aliases AS aliases, "
    "p.match_keys AS match_keys"
)


def _person_row(r) -> dict:
    return {"id": r.get("id"), "full_name": r.get("full_name"), "wikidata_id": r.get("wikidata_id"),
            "sec_cik": r.get("sec_cik"),
            "birth_date": r.get("birth_date"), "birth_place": r.get("birth_place"),
            "birth_country": r.get("birth_country"),
            "first_name": r.get("first_name"), "last_name": r.get("last_name"),
            "aliases": r.get("aliases") or [],
            # dedupe-only (app/person_keys.py): read for the scan, never handed out
            "match_keys": r.get("match_keys") or []}


def _member(m: dict, connected: int) -> dict:
    """A scanned person as a group lists it: without the match keys, which no
    response carries."""
    return {**{k: v for k, v in m.items() if k != "match_keys"}, "connected": connected}


def _all_persons(session) -> list[dict]:
    return [_person_row(r) for r in session.run(f"MATCH (p:Person) {_PERSON_RETURN}")]


def _dismissed_pairs(session, scan_ids: list[str] | None) -> set:
    """Pairs a human confirmed are distinct (NOT_DUPLICATE edges). These are rare
    (only from 'keep separate'), so short-circuit via a SQL count over the edge type
    — a vertex-anchored `MATCH (a:Person)-[:NOT_DUPLICATE]->` full-scans every person
    (18s+ on millions) even when there are none. When some exist, resolve them
    scoped to the persons being scanned (id-indexed) rather than scanning all."""
    if run_sql("SELECT count(*) AS n FROM NOT_DUPLICATE")[0]["n"] == 0:
        return set()
    pairs: set = set()
    if scan_ids is None:
        for r in session.run(
                "MATCH (a:Person)-[:NOT_DUPLICATE]->(b:Person) RETURN a.id AS a, b.id AS b"):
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
    Uses per-value equality (index-backed) — ArcadeDB does NOT use the index for an
    `IN` over a parameter LIST, which full-scans, so on a multi-million-person DB
    that would defeat the point. (`$name IN p.aliases` is the other direction — one
    value against a stored list — and is served by the element-wise index on
    Person.aliases declared in db/schema.py.)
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
        for r in session.run(f"MATCH (p:Person) WHERE $n IN p.aliases {_PERSON_RETURN}", n=name):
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

_FULLTEXT_PERSON_SELECT = (
    "SELECT id, full_name, wikidata_id, sec_cik, birth_date, birth_place, "
    "first_name, last_name, aliases FROM Person "
    "WHERE search_text CONTAINSTEXT :q AND search_text.toLowerCase() LIKE :pat "
    f"LIMIT {_FULLTEXT_CANDIDATE_CAP}"
)


def _fulltext_name_candidates(name: str) -> list[dict]:
    """Persons whose search text carries `name`'s surname as a word and its given
    name anywhere — the fetch for spellings longer than the seed's.

    `CONTAINSTEXT` is OR-only over its tokens (reference: routers/search.py), so
    the indexed word is ONE token, the surname — the rarer word of a name — and
    the given name narrows that set with a LIKE, which composes with the index
    lookup as an AND filter. Word order does not matter: both words must be
    present, so "Murdoch Lachlan" fetches the same rows. A name with fewer than
    two substantive words is skipped — "J. Smith" would fetch every Smith, and
    the scorer's own guard keeps such a name's initial for the same reason."""
    toks = [t for t in re.findall(r"[a-z0-9]+", (name or "").lower())
            if t not in _HONORIFICS and t not in _GENERATION_WORDS]
    full = [t for t in toks if len(t) > 1]
    if len(full) < 2:
        return []
    surname, given = full[-1], full[0]
    return run_sql(_FULLTEXT_PERSON_SELECT, {"q": surname, "pat": f"%{given}%"}) or []


#: a generational mark is not a surname — "Thomas S Murphy Jr" is a Murphy,
#: "John Smith Jnr" a Smith (item 147). "Junior" / "Senior" stay out: both are
#: surnames of their own.
_GENERATION_WORDS = {"jr", "jnr", "sr", "snr", "ii", "iii", "iv"}


def _birth_parts(value: str | None) -> tuple:
    """A birth date as the parts its source states: Companies House gives a
    month (`1957-08`), Wikidata a day, or a year written `1957-00-00`."""
    parts = (value or "")[:10].split("-")
    while parts and parts[-1] in ("", "00"):
        parts.pop()
    return tuple(parts)


def births_compare(a: str | None, b: str | None) -> str | None:
    """`same`, `different`, or None when the two say too little to tell.

    Compared at the precision both state (findings item 122): the register's
    `1957-08` and Wikidata's `1957-08-11` are one birth date — read as two, they
    kept Masayoshi Son apart as "likely distinct". A year alone that agrees
    settles nothing (one name in forty shares it), so it is neither."""
    pa, pb = _birth_parts(a), _birth_parts(b)
    n = min(len(pa), len(pb))
    if not n:
        return None
    if pa[:n] != pb[:n]:
        return "different"
    return "same" if n >= 2 else None


def birth_clusters(members: list) -> list[list]:
    """The members whose birth dates say they are one person, as lists of two or
    more. A member without a date is in none (item 122: it merged along with
    two others who shared one), and neither is a set the dates contradict
    inside — a month between two different days of it."""
    dated = [m for m in members if _birth_parts(m.get("birth_date"))]
    parent = list(range(len(dated)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i
    for i, j in combinations(range(len(dated)), 2):
        if births_compare(dated[i]["birth_date"], dated[j]["birth_date"]) == "same":
            parent[find(i)] = find(j)
    sets: dict[int, list] = defaultdict(list)
    for i, m in enumerate(dated):
        sets[find(i)].append(m)
    return [ms for ms in sets.values() if len(ms) >= 2 and not any(
        births_compare(x["birth_date"], y["birth_date"]) == "different" for x, y in combinations(ms, 2))]


def _name_months(members: list) -> int:
    """How many different birth months (year and month) the bearers of one
    name state — at least that many people carry it. The measure of how common
    a name is, taken on the graph itself (findings item 124): two different
    people of a name that spans m months share one of the register's ~605
    effective birth months with probability m(m−1)/2/605 — 0.5 % at three,
    1.7 % at five, and "David Smith" spans 331."""
    return len({parts[:2] for m in members if len(parts := _birth_parts(m.get("birth_date"))) >= 2})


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

    Confidence: high = share birth date+place OR a company on a same-name match;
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
            name_keys = {nk for name in [p["full_name"], *p["aliases"]] if (nk := _name_key(name))}
            for nk in name_keys:
                by_name[nk].append(p)
            if p["birth_date"] and p["birth_place"]:
                by_birth[(p["birth_date"], _norm_place(p["birth_place"]))].append(p)
            if (surname := _surname_key(p["last_name"], p["full_name"])):
                by_surname[surname].append(p)

        groups: list[dict] = []
        seen: set[frozenset] = set()
        _ent_cache: dict[str, set] = {}
        from app.person_evidence import SAME_GROUP, CompanySide
        side = CompanySide(session)

        if seed_ids is None:
            # A full scan asks for nearly every person's companies: read them in
            # one query. One query per person was 1,075 round trips on a graph
            # of 7,700 people — 17 of the scan's 18 seconds, and the review
            # list waited that long to open (2026-11-22).
            for row in session.run(
                    "MATCH (x:Person)-[]-(e:Entity) RETURN x.id AS pid, collect(DISTINCT e.id) AS ids"):
                _ent_cache[row.get("pid")] = set(row.get("ids") or [])
        all_loaded = seed_ids is None

        def _entities(pid: str) -> set:
            """The companies a person is tied to. A scoped scan asks for the
            few persons it touches, each once; a full scan has them all."""
            if pid not in _ent_cache:
                if all_loaded:
                    return _ent_cache.setdefault(pid, set())      # tied to no company
                rec = session.run(
                    "MATCH (x:Person {id:$id})-[]-(e:Entity) RETURN collect(DISTINCT e.id) AS ids",
                    id=pid).single()
                _ent_cache[pid] = set(rec.get("ids") or [])
            return _ent_cache[pid]

        def _emit(members: list, base_reason: str, variant: bool = False,
                  match_key: tuple | None = None, hard_id: bool = False,
                  name_months: int = 1):
            """``name_months``: how many birth months the bearers of this name
            span in the scan (`_name_months`) — what makes a shared month
            evidence for a rare name and none for a common one."""
            ids = frozenset(m["id"] for m in members)
            if len(ids) < 2 or ids in seen:
                return
            ent = [_entities(m["id"]) for m in members]
            shared_entity = any(ent[i] & ent[j] for i in range(len(ent)) for j in range(i + 1, len(ent)))
            # A name-variant guess (different given names) is only worth surfacing
            # when a shared company corroborates it — otherwise it's just two people
            # who happen to share a surname.
            if variant and not shared_entity:
                return
            seen.add(ids)

            # Conflicting SEC CIKs are DEFINITIVE: the SEC assigns one per
            # filer, so two different CIKs are two different people however
            # alike the names — the hard father/son backstop that makes the
            # formatting-variance merges below safe. (A member without a CIK
            # conflicts with nothing.)
            present_ciks = [m.get("sec_cik") for m in members if m.get("sec_cik")]
            # Two Wikidata items are two people the same way (one item per
            # human), and two different generational marks — "…, Sr." against
            # "…, Jr." across a member's name and aliases — are a father and
            # son by name alone (app.generations; Thomas Murphy, 2026-10-25).
            present_qids = [m.get("wikidata_id") for m in members if m.get("wikidata_id")]
            marks = [generation_marks(m.get("full_name"), *(m.get("aliases") or [])) for m in members]
            distinct_by = None
            if len(set(present_ciks)) >= 2:
                distinct_by = "but DIFFERENT SEC CIKs — distinct filers"
            elif len(set(present_qids)) >= 2:
                distinct_by = "but DIFFERENT Wikidata items — distinct people"
            elif any(marks_conflict(a, b) for a, b in combinations(marks, 2)):
                distinct_by = "but DIFFERENT generational marks (Sr./Jr., II/III) — distinct people"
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
                if ent[i] & ent[j]:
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

            # keep: prefer a Wikidata node, then most-connected, then shortest name
            keep_order = sorted(range(len(members)),
                                key=lambda i: (0 if members[i]["wikidata_id"] else 1,
                                               -len(ent[i]), len(members[i]["full_name"] or "")))

            # A shared hard id (SEC CIK) is definitive: it identifies one filer
            # and can never be a father/son coincidence, so it merges regardless
            # of name, company or birth.
            if hard_id:
                groups.append({
                    "confidence": "high", "likely_distinct": False,
                    "reason": ", ".join(reasons),
                    "suggested_keep_id": members[keep_order[0]]["id"],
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
                # A shared company corroborates a same-person name variant — EXCEPT
                # when two members carry the BYTE-IDENTICAL name, which is exactly
                # how a father and son look (same name, same company) and the SEC
                # gives no birth date to tell them apart. Formatting variance —
                # "Monica C. Lozano" / "Monica C Lozano", case, word order — is how
                # two SOURCES render one person and merges (user decision:
                # punctuation is formatting, not identity); the conflicting-CIK
                # blocker above stays the hard father/son backstop.
                identical = len({m["full_name"] for m in members}) < len(members)
                if identical:
                    confidence = "medium"
                    reasons.append("IDENTICAL name + company, but no birth date/CIK "
                                   "to rule out a relative")
                else:
                    confidence = "high"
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
            # waits for a human unless a birth date settles it.
            if confidence == "high" and not shared_birth and any(marks) and not all(marks):
                confidence = "medium"
                reasons.append("one name carries a Jr./Sr./III the other lacks — rule out a relative")

            # keep: prefer a Wikidata node, then the most-connected, then shortest name
            idx = sorted(range(len(members)),
                         key=lambda i: (0 if members[i]["wikidata_id"] else 1, -len(ent[i]),
                                        len(members[i]["full_name"] or "")))
            groups.append({
                "confidence": confidence,
                "likely_distinct": likely_distinct,
                "reason": ", ".join(reasons),
                "suggested_keep_id": members[idx[0]]["id"],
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
                    if _name_key(a["full_name"]) == _name_key(b["full_name"]):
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
    with db.get_session() as session:
        pairs = [
            {"a_id": r.get("a_id"), "a_name": r.get("a_name"),
             "b_id": r.get("b_id"), "b_name": r.get("b_name"), "at": r.get("at")}
            for r in session.run(
                "MATCH (a:Person)-[r:NOT_DUPLICATE]->(b:Person) "
                "RETURN a.id AS a_id, a.full_name AS a_name, "
                "       b.id AS b_id, b.full_name AS b_name, r.at AS at")
        ]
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
            pat = f"(dup:Person {{id:$dup}})-[r:{rel}]->(x)" if out else f"(x)-[r:{rel}]->(dup:Person {{id:$dup}})"
            cols = ", ".join(f"r.{p} AS {p}" for p in props)
            q = f"MATCH {pat} RETURN x.id AS target{',' if cols else ''} {cols}"
            return [{**{p: rec.get(p) for p in props}, "target": rec.get("target")}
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
                    f"MATCH (keep:Person {{id:$keep}}), (x {{id:$target}}) {pattern} "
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
                keep.nationalities = CASE WHEN size(COALESCE(keep.nationalities, [])) > 0 THEN keep.nationalities ELSE $nationalities END,
                keep.match_keys    = $match_keys,
                keep.birth_country = $birth_country,
                keep.created_at    = $created_at
        """, keep=keep,
             birth_country=_merged_birth_country(keep_node, dup_node),
             created_at=_earliest_birth(keep, dup),
             description=dup_node.get("description") or None,   # absent, never ''
             alias=alias_union,
             nationalities=dup_node.get("nationalities") or None,   # absent, never []
             # the merged person is every entry it was made of (app/person_keys.py)
             match_keys=person_keys.union(*match_keys),
             **{p: dup_node.get(p) for p in BIO_COALESCE})

        # The two dates are one birth date told at two precisions (the register's
        # month, Wikidata's day): the person keeps the fuller one, whichever
        # node carried it (findings item 122).
        kept_birth, dup_birth = keep_node.get("birth_date"), dup_node.get("birth_date")
        if (births_compare(kept_birth, dup_birth) == "same"
                and len(_birth_parts(dup_birth)) > len(_birth_parts(kept_birth))):
            session.run("MATCH (keep:Person {id:$keep}) SET keep.birth_date = $birth", keep=keep, birth=dup_birth)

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
        from app.scraper.graph_writer import register_is_the_source
        register_is_the_source(session, keep)

        from app.node_ids import key_on_learning
        survivor = key_on_learning(session, "Person", keep)
        if before_keep and before_dup:
            merge_undo.record(snapshot_id, before_keep, before_dup, survivor, reason or "manual")
        return survivor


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
            created_at: $created_at
        })
        RETURN p
    """

    with db.get_session() as session:
        result = session.run(query,
            id=person_id,
            created_at=datetime.now(timezone.utc).isoformat(),
            full_name=full_name,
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
            wikipedia_url: $wikipedia_url
        }
        RETURN p
    """
    with db.get_session() as session:
        result = session.run(query,
            id=person_id,
            full_name=full_name,
            **{**person.model_dump(), "nationalities": person.nationalities or None,
               "description": person.description or None},      # absent, never ''
        )
        record = result.single()
        if not record:
            raise HTTPException(status_code=404, detail="Person not found")
        if asked:
            merge_undo.confirm(person_id, "edit", touched)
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
