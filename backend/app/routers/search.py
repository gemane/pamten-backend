from typing import Annotated

import logging
import re

from fastapi import APIRouter, Query, HTTPException
from app.config import settings
from app.database import db
from app.db.arcadedb import run_sql
from app.db.anchors import label_or_entity
from app.roles import canonical_role
from app.share_class import same_security_words, without_par_value
from app.scraper.mapper import legal_form_of, normalize_entity_name, states_legal_form
from app.suppressions import load_keys, is_suppressed, load_suppressed_nodes
from app.pins import load_pins, apply_pin
from app.merged_ids import resolve_current_id
from app.searchable import asked_for, fold, write_out
from app import co_filers, former_names, industry, registered_address, stake_views

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["Search"])


def _clean(row: dict) -> dict:
    """Drop ArcadeDB's @rid/@type/@cat metadata keys from a raw SQL row."""
    from app.database import public_props
    return public_props(row)


def _same_words(a: str, b: str) -> bool:
    """Whether two normalised names are the same words in another order:
    EDGAR's surname-first "price t rowe associates" is "t rowe price
    associates". Asked of the node's OWN name only, never of an alias."""
    return bool(a and b) and sorted(a.split()) == sorted(b.split())


def _register_names(node: dict) -> list[str]:
    """The names a REGISTER gives the node besides its own: the register's
    other current names and GLEIF's trading names — the legal entity's, as
    much as `name` is. Not `aliases`: those are other sources' spellings and
    a knowledge base's (findings item 54), ranked below a name the node bears."""
    return [*(node.get("other_names") or []), *(node.get("gleif_trading_names") or [])]


def _other_spellings(node: dict) -> list[str]:
    """Every name of a node besides its own: aliases, the register's other
    current names, GLEIF's trading names and its previous legal names (which
    `_rank` places below a name in force, as `former_names.ended_keys` says)."""
    return [*(node.get("aliases") or []), *(node.get("other_names") or []),
            *(node.get("gleif_trading_names") or []),
            *former_names.names(node.get("gleif_former_names"))]


def _rank(node: dict, q: str, tokens: list[str] | None = None, idx: int = 0,
          nn: str | None = None, on: str | None = None) -> tuple:
    """
    Sort key (all ascending): (exact_norm, -name_token_matches, match_tier,
    notable, -credibility, name_len, db_index).

    The node's name is an Entity's `name` or a Person's `full_name`.

    - exact_norm: 0 when the node's OWN name — its name_normalized (also in
      another word order), one of the register's other current names
      (`other_names`, GLEIF's trading names), or a former legal name still in
      force on ``on`` (today when None) — equals the normalized query (so
      "BlackRock, Inc." leads for that query, above the many "BLACKROCK …
      FUND, INC." variants that only share common tokens); 1 when an alias
      another source gave the node equals it; 2 when only a name that had
      stopped applying by ``on`` equals it; else 3.
      Whose name it is matters: an alias is another source's spelling, and a
      knowledge base's may name a company of its own. Wikidata's one item for
      T. Rowe Price (Q3511946) carries "T. Rowe Price Associates, Inc." as an
      alias and points at the GROUP's CIK, while the adviser of that name is a
      legal entity of its own (CIK 80255, the 13G/13F filer, a Maryland
      subsidiary on the Group's Exhibit 21); with both exact the Group won on
      `notable`, and the scrape list's "T. Rowe Price Associates, Inc." was
      the Group whenever Wikidata had answered and the adviser when it had not
      (findings item 54, 2026-11-05). A node that bears the name itself is the
      company the name means — also in another word order, since EDGAR files
      "PRICE T ROWE ASSOCIATES INC /MD/" surname-first (`_same_words`); the
      alias still finds the node when no node bears the name ("Google" →
      Alphabet, "Samsung" → 삼성전자(주)).
      A name has a time span (`former_names`, the last day each was in force):
      BlackRock's pre-2024 filer, renamed "BlackRock Finance, Inc." on
      2024-09-26, keeps "BlackRock, Inc." among its aliases and carries
      Q219635, and with the two exact matches tied the item id won — the
      Exhibit 21 run for "BlackRock" read the old filer's 2024 list and never
      the new parent's (2026-10-29 rebuild). On a day before the rename the
      old filer's name is in force again and it ties again, as it should.
    - name_token_matches: how many query words appear in the NAME.
    - match_tier: 0 exact, 1 starts-with, 2 contains full query, 3 otherwise.
    - notable: 0 for a curated (wikidata_id) entity, else 1 — so within the same
      match quality the notable parent company ("Heineken Holding") floats above
      raw GLEIF registry entries ("HEINEKEN VIETNAM …"). Placed AFTER tokens+tier
      so a better name match still wins (searching "Heineken Vietnam" surfaces the
      subsidiary, not the parent).
    - name_len (tiers 0-2 only) then db_index: keep the FULL_TEXT relevance order
      for weak matches; never tiebreak weak matches on length ("BLG GROUP").

    Aliases and the register's other_names participate as names (2026-09-05):
    삼성전자(주) carries the alias "Samsung" and the register's own "SAMSUNG
    ELECTRONICS CO., LTD", and without them it lost every Latin query to
    whatever soft node had "Samsung" in its display name. The node's best
    match across name + aliases + other_names decides matches/tier/exact —
    and where match quality ties, `credibility` (statutory register beats
    community wiki) breaks it, AFTER notable so curated-vs-raw keeps its
    existing meaning.
    """
    # a Person's name is `full_name`, and it stores no normalised form: read
    # as an Entity's, a person matched no word of any query by name and was
    # ranked on aliases alone — "John Kent Walker", who has none, came 16th
    # for his own name, behind every John with an alias (findings item 230)
    shown = node.get("name") or node.get("full_name") or ""
    toks = tokens if tokens is not None else q.split()
    alias_raw = _other_spellings(node)
    names = [shown, *(a for a in alias_raw if a)]

    # Query and names in one plain spelling each time: "dopfner" and "döpfner"
    # are Döpfner by the first, "doepfner" by the second (findings item 353)
    matches, tier = 0, 3                          # 0 exact, 1 starts with, 2 contains, 3 neither
    for spell in (fold, write_out):
        want, words = spell(q), [spell(t) for t in toks]
        for n in map(spell, names):
            matches = max(matches, sum(1 for t in words if t and t in n))
            tier = min(tier, 0 if n == want else 1 if n.startswith(want) else 2 if want in n else 3)
    exact_norm = 3
    own = node.get("name_normalized") or (normalize_entity_name(shown) if nn and shown else "")
    if nn and (own == nn
               # the register's other current names are the node's own
               or any(normalize_entity_name(a) == nn for a in _register_names(node) if a)
               # the own name in another word order — EDGAR files "PRICE T ROWE
               # ASSOCIATES INC /MD/" surname-first, and "T. Rowe Price
               # Associates, Inc." is that filer, not a namesake (items 54, 59)
               or _same_words(nn, own)):
        exact_norm = 0
    elif nn and any(normalize_entity_name(a) == nn for a in alias_raw if a):
        # a former LEGAL name is the company's own on a day it was in force
        # (BlackRock's old filer on 2020-01-01), no name of its on a day it
        # had ended; any other alias is another source's spelling
        former = former_names.of_node(node)
        gone = former_names.ended_keys(former, node.get("name"), on)
        legal = {normalize_entity_name(n) for n in former_names.names(former)}
        exact_norm = 2 if nn in gone else 0 if nn in legal else 1
    notable = 0 if node.get("wikidata_id") else 1
    credibility = node.get("name_credibility") or 0
    name_len = len(shown) if tier <= 2 else 0
    return (exact_norm, -matches, tier, notable, -credibility, name_len, idx)


#: the ids a register gives a node — one of them makes it a register's node
_REGISTER_IDS = ("lei_id", "sec_cik", "companies_house_id", "register_id")


def _pointerless(node: dict) -> bool:
    """A node only a knowledge base made: a Wikidata item that names no LEI or
    CIK (item 60's open case) becomes a `wd:` node with no register id."""
    return str(node.get("id") or "").startswith("wd:") and not any(node.get(k) for k in _REGISTER_IDS)


def _base_name_key(node: dict) -> str:
    """The node's name without the legal form its register's code states
    (GLEIF's ELF abbreviations: "GRUPO BIMBO S A B DE C V" with L9JC →
    "grupobimbo"), as `sec_ex21.legal_name_key` compares names; the plain key
    when the code gives no abbreviation the name ends in."""
    from app.scraper.gleif_reference import legal_form_abbreviations
    from app.scraper.sec_ex21 import legal_name_key
    name = node.get("name") or ""
    key = legal_name_key(name)
    compact = re.sub(r"[^a-z0-9]", "", name.casefold())
    for abbr in legal_form_abbreviations(node.get("legal_form_code")):
        tail = re.sub(r"[^a-z0-9]", "", abbr.casefold())
        if tail and compact.endswith(tail) and len(compact) > len(tail):
            return compact[:-len(tail)]
    return key


def _register_before_twin(nodes: list[dict]) -> list[dict]:
    """A register's node of the same name takes a Wikidata-only node's place,
    the twin right below it
    (the user's choice, findings item 75, 2026-11-07): "Grupo Bimbo" opened
    wd:Q775031 — an item that states no LEI, so it made its own node with no
    holdings — above GLEIF's GRUPO BIMBO S A B DE C V with 45, because only
    the twin's name equalled the query once normalised. Nothing is merged or
    dropped; the order is all. The names are compared without the register's
    legal form (`_base_name_key`), not by country: Wikidata writes none."""
    out = list(nodes)
    for twin in [n for n in nodes if _pointerless(n)]:
        key = _base_name_key(twin)
        if not key:
            continue
        at = out.index(twin)
        reg = next((i for i, n in enumerate(out) if i > at and not _pointerless(n)
                    and any(n.get(k) for k in _REGISTER_IDS) and _base_name_key(n) == key), None)
        if reg is not None:
            # the register's node takes the twin's place, the twin right below
            # it — moving the twin down instead let whatever ranked between
            # them rise: GRUPO BIMBO UK LIMITED, a subsidiary (guard, 2026-11-07)
            out.insert(at, out.pop(reg))
    return out


def _entity_candidate_rows(q_lower: str, nn: str | None, country: str | None) -> list[dict]:
    """The Entity candidate set for a query, in candidate order (exact-name, then
    notable/wikidata-tagged, then FULL_TEXT relevance) — cleaned rows, not yet ranked or
    de-duped. Shared by `search()` (its Entity portion) and `resolve_best_entity()` so the
    ranking has a single source of truth. `_rank` orders whatever this returns."""
    words = asked_for(q_lower)
    if country:
        exact_sql = ("SELECT FROM Entity WHERE name_normalized = :nn "
                     "AND country = :country LIMIT 10")
        exact_params: dict = {"nn": nn, "country": country}
        notable_sql = ("SELECT FROM Entity WHERE search_text CONTAINSTEXT :q "
                       "AND wikidata_id IS NOT NULL AND country = :country LIMIT 15")
        notable_params: dict = {"q": words, "country": country}
        entity_sql = ("SELECT FROM Entity WHERE search_text CONTAINSTEXT :q "
                      "AND country = :country LIMIT 30")
        entity_params: dict = {"q": words, "country": country}
    else:
        exact_sql = "SELECT FROM Entity WHERE name_normalized = :nn LIMIT 10"
        exact_params = {"nn": nn}
        notable_sql = ("SELECT FROM Entity WHERE search_text CONTAINSTEXT :q "
                       "AND wikidata_id IS NOT NULL LIMIT 15")
        notable_params = {"q": words}
        entity_sql = "SELECT FROM Entity WHERE search_text CONTAINSTEXT :q LIMIT 30"
        entity_params = {"q": words}

    rows: list[dict] = []
    if nn:
        rows += [_clean(r) for r in run_sql(exact_sql, exact_params)]
    rows += [_clean(r) for r in run_sql(notable_sql, notable_params)]
    rows += [_clean(r) for r in run_sql(entity_sql, entity_params)]
    # Resilience fallback: if the FULL_TEXT index yields nothing, do a bounded
    # substring scan on the name. ArcadeDB doesn't maintain FULL_TEXT indexes
    # perfectly (an interrupted bulk-load can leave the Lucene index incomplete —
    # see db/schema.py `rebuild_fulltext_indexes(hard=True)`), which silently hides
    # companies that ARE in the DB. This un-indexed scan is the slow path the
    # FULL_TEXT index normally avoids, so it only runs when nothing was found; cap
    # it with LIMIT and gate it behind SEARCH_SUBSTRING_FALLBACK for very large DBs.
    if not rows and settings.SEARCH_SUBSTRING_FALLBACK and q_lower:
        # NB: the param must not be named `like` — ArcadeDB's parser reads `:like` as the
        # LIKE keyword and rejects the statement.
        pat = f"%{q_lower}%"
        if country:
            fb_sql = ("SELECT FROM Entity WHERE name.toLowerCase() LIKE :pat "
                      "AND country = :country LIMIT 20")
            fb_params: dict = {"pat": pat, "country": country}
        else:
            fb_sql = "SELECT FROM Entity WHERE name.toLowerCase() LIKE :pat LIMIT 20"
            fb_params = {"pat": pat}
        rows += [_clean(r) for r in run_sql(fb_sql, fb_params)]
    return rows


#: the edges that make one company a group's subsidiary: GLEIF's consolidation
#: parent (RR), a filer's own list of subsidiaries (Exhibit 21 / 20-F 8.1), or
#: a stated majority — never a 13F/13G/Form 4 stake
_SUBSIDIARY_FILINGS = frozenset({"RR", "EX-21", "EX-8.1"})
_CONTROL_TYPES = frozenset({"full", "majority"})


def _owned_among(ids: list[str]) -> dict[str, set[str]]:
    """For candidate ids, which of them hold which others as a subsidiary
    (`_SUBSIDIARY_FILINGS`, `_CONTROL_TYPES`; open edges only): owned id → owner ids."""
    if len(ids) < 2:
        return {}
    owned: dict[str, set[str]] = {}
    with db.get_session() as session:
        for r in session.run(
                "MATCH (a:Entity)-[r:OWNS]->(b:Entity) WHERE a.id IN $ids AND b.id IN $ids "
                "AND r.until IS NULL RETURN a.id AS a, b.id AS b, r.source_id AS src, "
                "r.filing_type AS ft, r.ownership_type AS ot", ids=ids):
            a, b = r.get("a"), r.get("b")
            if not a or not b or a == b:
                continue
            if (r.get("src") == "gleif" or r.get("ft") in _SUBSIDIARY_FILINGS
                    or r.get("ot") in _CONTROL_TYPES):
                owned.setdefault(b, set()).add(a)
    return owned


def _owner_words(node: dict, tokens: list[str]) -> list[str]:
    """The query's words without the owner's own legal form ("Investor AB" for
    Investor Aktiebolag, whose code's abbreviation is AB): a legal form is no
    word of the name, and GLEIF's names spell it out."""
    from app.scraper.gleif_reference import legal_form_abbreviations
    forms = {re.sub(r"[^a-z0-9]", "", a.casefold()) for a in legal_form_abbreviations(node.get("legal_form_code"))}
    return [t for t in tokens if re.sub(r"[^a-z0-9]", "", fold(t)) not in forms]


def _same_base_name(a: dict, b: dict) -> bool:
    """The two names are one name but for the legal form, accents folded
    ("AMERICA MOVIL SAB DE CV/" and "América Móvil B.V.")."""
    ka = _base_name_key({**a, "name": fold(a.get("name") or "")})
    return bool(ka) and ka == _base_name_key({**b, "name": fold(b.get("name") or "")})


def _parent_before_subsidiary(nodes: list[dict], q: str, tokens: list[str], nn: str | None,
                              on: str | None = None) -> list[dict]:
    """A group that matches the query takes the place of its own subsidiary
    ranked above it, the subsidiary right below (the user's choice, findings
    item 76, 2026-11-08): "America Movil" opened América Móvil B.V. (exact once
    normalised, and it carried the item id the run-all's Wikidata part gave the
    node the resolver chose) above AMERICA MOVIL SAB DE CV, "Investor AB" a
    holding subsidiary of Investor Aktiebolag, "Gazprom" Gazprom Neft above
    PJSC Gazprom, whose names are Cyrillic but for an English one with the
    legal form in front. The name tiers cannot tell a group from its member;
    the graph can (`_owned_among`).

    Moves only an owner that is itself a credible match (`_credible_match`, on
    the query's words without its own legal form), so a shareholder never jumps
    a search; and never above a subsidiary that bears the query's name when the
    owner does not bear that same name too, legal form aside: "Heineken
    International" is Heineken International B.V., "T. Rowe Price Associates,
    Inc." the adviser (item 54), "Google" Google LLC (guard, 2026-11-08).
    Nothing is dropped, the order is all, as in `_register_before_twin`."""
    ids = list(dict.fromkeys(n.get("id") for n in nodes if n.get("id")))
    owned = _owned_among(ids)
    if not owned:
        return list(nodes)

    def exact(n: dict) -> bool:
        return _rank(n, q, tokens, 0, nn, on)[0] == 0

    out = list(nodes)
    for sub in list(nodes):
        owners = owned.get(sub.get("id"))
        if not owners:
            continue
        at = out.index(sub)
        up = next((i for i, n in enumerate(out) if i > at and n.get("id") in owners
                   and _credible_match(n, _owner_words(n, tokens), nn, q)
                   and (not exact(sub) or exact(n) or _same_base_name(n, sub))), None)
        if up is not None:
            out.insert(at, out.pop(up))
    return out


def resolve_best_entity(q: str, country: str | None = None, on: str | None = None) -> dict | None:
    """The single best-matching (non-suppressed) Entity for a query, using the same
    candidate set + `_rank` as `/search` — the shared 'which DB node does this query
    mean' resolver the on-demand scrape uses to decide freshness/target. ``on``
    (an ISO day, today when None) is the day the query's name is meant for."""
    q_lower = q.lower()
    tokens = q_lower.split()
    nn = normalize_entity_name(q)
    rows = _entity_candidate_rows(q_lower, nn, country)
    if not rows:
        return None
    with db.get_session() as session:
        hidden = load_suppressed_nodes(session)
    rows = [r for r in rows if r.get("id") not in hidden]
    if not rows:
        return None
    ranked = sorted(enumerate(rows), key=lambda ir: _rank(ir[1], q_lower, tokens, ir[0], nn, on))
    best = _parent_before_subsidiary(_register_before_twin([r for _, r in ranked]), q_lower, tokens, nn, on)[0]
    # A best guess is not an answer. The candidates come from a full-text
    # query that can match on one shared word, and the on-demand scrape acts on
    # whatever comes back: "Voting group · 8 parties" resolved to Alibaba
    # (every candidate only shared "group"), whose graph the client then drew
    # around the group (2026-10-26). Taken only when it IS the query — the
    # same normalised name, or every word of the query in one of its names.
    # The query's legal form is no word of the name when it is the node's own
    # ("Investor AB" is Investor Aktiebolag: GLEIF spells AB out; item 76).
    return best if _credible_match(best, _owner_words(best, tokens), nn, q) else None


def _credible_match(node: dict, tokens: list[str], nn: str | None, query: str | None = None) -> bool:
    """Whether a candidate is the company the query names, not a neighbour
    in the index: its normalised name (or an alias's) equals the query's, or
    every word of the query occurs in its name, an alias, a register name or
    its search text.
    Words without a letter or digit ("·", "&", "-") are not words.

    ``query`` (as typed): when it ends in a legal form (`states_legal_form`),
    it is a company's whole legal name, and a name holding a word more is another
    company. "Citadel Securities Llc" took Citadel Securities GP LLC — every
    word of the query is in it — when the LLC's own node was not there yet,
    and its scrape read the GP's CIK (findings item 104, rebuild 2026-11-10).
    Then only a name with the query's words, in any order and no other, counts
    ("PRICE T ROWE GROUP INC" is "T. Rowe Price Group, Inc."); the search text
    (a description's words) does not. A query without its form ("Berkshire",
    "Citadel Securities") still takes a longer name: it names no whole one.
    And the form is part of the name, as for an Exhibit 21 row (item 87,
    `graph_writer._form_disagrees`): with the query's own node missing,
    "Tesla, Inc." took Tesla LLC and "VIAVI SOLUTIONS INC." Viavi Solutions
    GmbH — same words, another company."""
    full_name = bool(query) and states_legal_form(query)
    if full_name and _form_disagrees(query, node):
        return False
    alias_raw = _other_spellings(node)
    if nn and (node.get("name_normalized") == nn or any(normalize_entity_name(a) == nn for a in alias_raw if a)):
        return True
    if full_name and nn:
        want = set(normalize_entity_name(fold(query)).split())
        return any(set(normalize_entity_name(fold(n)).split()) == want
                   for n in [node.get("name") or "", *alias_raw] if n)
    # accents folded on both sides: "Nestlé" is NESTLE S.A. (the name
    # normaliser keeps accents, so the key test above does not catch it)
    words = [fold(t) for t in tokens if any(ch.isalnum() for ch in t)]
    if not words:
        return False
    # the search text too: it is what the full-text index matched on (name,
    # description, aliases, registration number) — "SpaceX" lives only there
    # on Space Exploration Technologies Corp.
    names = ([fold(node.get("name") or "")] + [fold(a) for a in alias_raw if a]
             + [fold(node.get("search_text") or "")])
    return any(all(w in n for w in words) for n in names)


def _form_disagrees(query: str, node: dict) -> bool:
    """The query's legal form is none of the node's: every name the node
    bears or bore (its own, its aliases, the register's other ones, GLEIF's
    former legal names) ends in a form, and not one in the query's. A node
    with a name without a form, or with one of the query's form, agrees —
    Roche Holding Ltd is "Roche Holding AG" by its alias, Wellington
    Management Group LLP "Wellington Management Co Llp" by EDGAR's former name.
    Only the form is compared: the words before it may stand in another order
    ("PRICE T ROWE GROUP INC") — the word rule of `_credible_match` judges
    those. A conversion no name of the node records reads as another company:
    EDGAR's "YouTube Inc" is not "YouTube LLC" (item 87's trade-off)."""
    want = legal_form_of(query)
    names = [n for n in [node.get("name"), *_other_spellings(node)] if n]
    forms = [legal_form_of(n) for n in names]
    return bool(want) and bool(forms) and all(forms) and want not in forms


def resolve_best_person(q: str) -> dict | None:
    """The best-matching (non-suppressed) Person for a query — the person-side twin
    of `resolve_best_entity`, used by the on-demand scrape to decide whether a name
    is somebody we already know.

    No country parameter: `Person` carries a nationality, not a country of
    registration, and filtering people by the country box would answer a question
    nobody asked ("Germans called Müller") with data that means something else.
    """
    q_lower = (q or "").lower()
    tokens = q_lower.split()
    rows = [_clean(r) for r in run_sql(
        "SELECT FROM Person WHERE search_text CONTAINSTEXT :q LIMIT 15", {"q": asked_for(q_lower)})]
    if not rows:
        return None
    with db.get_session() as session:
        hidden = load_suppressed_nodes(session)
    rows = [r for r in rows if r.get("id") not in hidden]
    if not rows:
        return None
    ranked = sorted(enumerate(rows), key=lambda ir: _rank(ir[1], q_lower, tokens, ir[0], None))
    return ranked[0][1]


SEARCH_DEFAULT_LIMIT, SEARCH_MAX_LIMIT = 20, 50


@router.get("/")
def search(
    q: Annotated[str, Query(min_length=2)],
    country: Annotated[str | None, Query()] = None,
    # Annotated form, so the default is a real int rather than a Query object.
    # This function is also called directly (integration tests, and any future
    # in-process caller), where FastAPI never resolves the default — with
    # `limit: int = Query(20)` that path got a Query instance and blew up on the
    # first comparison.
    limit: Annotated[int, Query(ge=1, le=SEARCH_MAX_LIMIT,
                                description="Max results after ranking (default 20).")] = SEARCH_DEFAULT_LIMIT,
):
    """
    Full-text search for entities and persons.

    Backed by a FULL_TEXT index on `search_text` (Entity: name + description +
    aliases; Person: full_name + aliases), queried with `CONTAINSTEXT`. Matching
    is by whole word/token and position-independent — "busch" finds "Anheuser-
    Busch InBev", and an alias finds the node it was merged into — but it does
    NOT match arbitrary mid-word substrings ("ovarti" won't find "Novartis").
    Multi-word queries require ALL words (AND), so "carlsberg group" won't match
    every unrelated "* GROUP" company. Populate `search_text` with
    `manage.py backfill-search`.

    Results are ranked by match quality against the name:
    1. **Exact name match** — query equals the full name
    2. **Starts-with** — name begins with the query; shorter names rank higher within this tier
    3. **Contains** — query appears anywhere in the name

    Candidates are gathered per type and then trimmed to `limit` after ranking, so
    a smaller limit still returns the *best* matches rather than the first ones the
    database happened to emit. There is no paging beyond the limit: this is a
    type-ahead, and anything past the top results is noise.
    """
    q_lower = q.lower()
    tokens = q_lower.split()
    nn = normalize_entity_name(q)   # for the exact-name lookup + ranking

    # Index-backed full-text search via the FULL_TEXT index on `search_text`
    # (see db/schema.py). `CONTAINSTEXT` uses the index — an un-indexable
    # `toLower(name) CONTAINS` scan of every Entity took ~12s on 3M rows.
    # ArcadeDB's FULL_TEXT is OR-only over tokens (no phrase/`+` operators) but
    # returns rows already ranked by relevance; we re-rank by NAME token coverage
    # below. Entity and Person run separately — ArcadeDB UNION + LIMIT is unreliable.
    # (CONTAINSTEXT composes with an extra AND filter on ArcadeDB 26.7.2+.)
    # Entity candidates (exact-name, notable/wikidata, FULL_TEXT) come from the shared
    # helper so /search and the on-demand resolver rank the same set.
    results = [{"node": node, "score": 1.0, "type": "Entity"}
               for node in _entity_candidate_rows(q_lower, nn, country)]

    person_sql = "SELECT FROM Person WHERE search_text CONTAINSTEXT :q LIMIT 15"
    # A 13D filing group ("anheuser voting") — its own vertex type since
    # 2026-10-26, reported as an Entity result whose node `type` is
    # `voting_group`, the shape the client has always drawn it in
    group_sql = "SELECT FROM VotingGroup WHERE search_text CONTAINSTEXT :q LIMIT 10"
    if not country:
        for row in run_sql(person_sql, {"q": asked_for(q_lower)}):
            results.append({"node": _clean(row), "score": 1.0, "type": "Person"})
        for row in run_sql(group_sql, {"q": asked_for(q_lower)}):
            results.append({"node": _clean(row), "score": 1.0, "type": "Entity"})

    # Hide moderator-suppressed nodes from search.
    with db.get_session() as session:
        hidden = load_suppressed_nodes(session)

    results = [r for r in results if r["node"].get("id") not in hidden]
    # Rank: entities whose NAME contains more of the query words first (so
    # "carlsberg group" beats a bare "* GROUP"), then exact/starts-with, then the
    # DB's own relevance order (index position) — never name length, which used
    # to float short unrelated names like "BLG GROUP" to the top.
    results = [{**r, "_i": i} for i, r in enumerate(results)]
    results.sort(key=lambda r: _rank(r["node"], q_lower, tokens, r["_i"], nn))
    order = _parent_before_subsidiary(_register_before_twin([r["node"] for r in results]), q_lower, tokens, nn)
    pos = {id(n): i for i, n in enumerate(order)}
    results.sort(key=lambda r: pos[id(r["node"])])
    # De-dupe by node id (CONTAINSTEXT can return a row per index bucket), keeping
    # the highest-ranked instance, and cap at 20.
    out: list[dict] = []
    seen: set = set()
    for r in results:
        nid = r["node"].get("id")
        if nid in seen:
            continue
        seen.add(nid)
        out.append({k: v for k, v in r.items() if k != "_i"})
        if len(out) >= limit:
            break
    return out


def _succession_rows(rows: list, hidden: set) -> list[dict]:
    """Flatten collected {entity, rel} SUCCEEDED_BY maps into entity dicts with the
    succession date (`since`) attached. Drops empty rows and suppressed nodes."""
    out: list[dict] = []
    for r in rows:
        ent = r["entity"]
        if not ent:
            continue
        ent = dict(ent)
        if ent.get("id") in hidden:
            continue
        rel = dict(r["rel"]) if r["rel"] else {}
        ent["since"] = rel.get("since")
        out.append(ent)
    return out


_FREE_FLOAT_MIN = 0.5    # don't surface a residual smaller than this (rounding noise)
_OVER_100_TOL   = 0.5    # tolerance before flagging disclosed ownership > 100%


def _corroborations_for(entity_id: str) -> dict[tuple, list[str]]:
    """Which sources assert each relationship touching this entity.

    Read from `Claim`, which has recorded every source's assertion since claims
    shipped — the writers emit one per edge write — but which nothing ever read
    back. Keyed (from, to, kind), the claim's own identity minus the source, so
    the caller can look up any row it is rendering.

    One query for the whole profile rather than one per row: a profile shows up
    to ~200 relationships and this is on the panel-open path.

    Returns source NAMES, resolved here, because the id is meaningless to the
    client and the edge's own source may not be in the node's source list at all
    (an edge is attributed to whoever created it — the #261 lesson).
    """
    from app.db.arcadedb import run_sql

    rows = run_sql(
        "SELECT from_id, to_id, kind, source_id, role FROM Claim "
        "WHERE from_id = :id OR to_id = :id", {"id": entity_id})
    if not rows:
        return {}
    names = {r["id"]: r["name"] for r in run_sql("SELECT id, name FROM Source")}
    out: dict[tuple, list[str]] = {}
    for r in rows:
        name = names.get(r["source_id"])
        if not name:
            continue
        key = (r["from_id"], r["to_id"], r["kind"])
        if r["kind"] == "role":
            # Per POSITION, not per pair: SEC's "Director" and Wikidata's
            # "CEO" for the same person are different facts and must not
            # corroborate each other. Canonical, so "Board Member" and
            # "Director" are one bucket.
            key = (*key, canonical_role(r.get("role") or ""))
        bucket = out.setdefault(key, [])
        if name not in bucket:      # one source asserting twice is one source
            bucket.append(name)
    return out


def _attach_corroboration(rel: dict, claims: dict[tuple, list[str]],
                          from_id: str, to_id: str, kind: str) -> dict:
    """Stamp the asserting sources onto a relationship dict, in place.

    `corroborations` counts distinct sources; `asserted_by` names them, sorted so
    the payload is stable. Rows with no claim rows (edges older than the claims
    table) get 0 and an empty list rather than nothing — absent and unknown are
    different things, and the UI should not have to guess which it is seeing.
    """
    key = (from_id, to_id, kind)
    if kind == "role":
        key = (*key, canonical_role(rel.get("role") or ""))
    sources = sorted(claims.get(key, []))
    rel["corroborations"] = len(sources)
    rel["asserted_by"] = sources
    return rel


#: Words in a class title that describe rather than identify the security.
#: "Common Stock" and "Common Stock, $0.01 par value per share" are one class;
#: "Series A Shares" and "CPOs" are two.
_CLASS_NOISE = re.compile(
    r"(,?\s*(without|with)\s+(a\s+)?(nominal|par)\s+value[^,;]*)"
    r"|(,?\s*((us)?\$|usd|eur)?\s*[\d.]+\s*(par\s+value|per\s+share)[^,;]*)"
    r"|(,?\s*par\s+value[^,;]*)",
    re.IGNORECASE,
)


def _class_key(title: str | None) -> str | None:
    """A class title reduced to its identity, or None when unstated.

    Two filings describing the same security rarely spell it identically —
    "Common Stock" against "Common Stock, par value $0.0001 per share" — so the
    descriptive tail is dropped before comparing. What survives still separates
    genuinely different instruments, which is the point: Grupo Televisa's
    "Series A Shares; Series B Shares; Dividend Preferred Shares" and
    "Certificados de Participacion Ordinarios (CPOs) and Global D Shares" are
    not the same denominator, and adding percentages of both gave the company
    115.9% of itself.
    """
    if not title or not title.strip():
        return None
    key = title.lower()
    key = re.sub(r"\([^)]*\)", " ", key)            # parenthetical glosses: ("A Shares")
    key = re.sub(r",\s*(which|each)\b.*$", "", key)  # trailing prose
    # The par value: this function's own patterns, which cut a tail up to the
    # next comma, then the 13D/G reader's for what they leave (findings item
    # 326) — "no" of "Common Stock, no par value" and "nominal value 25p per
    # share" of a British title stood as a second security of the list, at 22
    # companies on dev with one class in two sums.
    key = re.sub(r"\b(?:without|no)\s+(?:par|nominal)\s+value\b", " ", key)
    key = without_par_value(_CLASS_NOISE.sub("", key))

    def words(text):
        return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())
    # The words for the shares themselves are read as the recalculation reads
    # them (`share_class.same_security_words`): "Common Shares" and "Ordinary
    # Shares" are "Common Stock", "Class A Stock" is "Class A Common Stock".
    # Kept apart, one class's holders stood in two sums at 131 companies on
    # dev, and 44 with one class showed no total at all, as if their
    # percentages had different denominators.
    whole = same_security_words(words(key))
    if _ONE_LETTERED_CLASS.fullmatch(whole):
        return whole                                 # "Common Stock, Class B": one class, not a list of two
    # A title is often a LIST of securities, and two filers list the same ones
    # in different order with different separators. Compare the set of parts,
    # not the sentence: "Series A Shares; Series B Shares" and "Series A Shares
    # ("A Shares"), Series B Shares ("B Shares")" name one denominator.
    parts = re.split(r"[;,]|\band\b", key)
    cleaned = sorted({same_security_words(words(p)) for p in parts} - {""})
    return " | ".join(cleaned) or None


def _voting_groups_of(session, node_id: str, hidden: set, label: str, as_of: str | None = None) -> list[dict]:
    """The filing groups a node is a party to.

    Needed on every profile, not just an entity's: a bloc's members are as often
    people as companies — AB InBev's includes Lemann, Sicupira and Telles — and
    without this their pages could not show the agreement they vote in.

    `label` is the profile's own kind (Entity or Person). The anchor MUST carry
    it: unlabelled, `MATCH (m {id})` scans every vertex — >400 s on the full
    import, and every company profile answered 500 at the timeout because of
    this one query (see app/db/anchors.py).

    The memberships in force (findings item 339): a party a newer statement no
    longer names has left its group, and on ``as_of`` the groups it was a party
    to then are listed (`_active_clause`).
    """
    out = []
    for g in session.run(
            f"""MATCH (m:{label_or_entity(label)} {{id: $id}})-[r:MEMBER_OF]->(g:VotingGroup)
               WHERE {_active_clause("r", as_of)}
               RETURN g""", **_as_of_params(node_id, as_of)):
        node = dict(g["g"])
        if node.get("id") not in hidden:
            out.append({"group": node, "holds": _group_holdings(session, node["id"], hidden)})
    return out


#: What a party's line in its group says of the membership (findings item 339)
_MEMBERSHIP_FIELDS = ("since", "since_basis", "until", "source_date")


def _group_parties(session, group_id: str, hidden: set, as_of: str | None) -> tuple[list[dict], list[dict]]:
    """(members, former members) of a filing group, each `{party, kind,
    membership}` — the parties in force today or on ``as_of``
    (`_active_clause`), by name, and those whose membership had ended by then,
    the last to leave first (findings item 339). A party that joined after
    ``as_of`` is in neither: it was not yet one.

    Two reads, the first with the edges' own as-of rule: what is not in force
    and has ended by the date is former; a group has a few dozen parties."""
    def rows(where: str) -> list[dict]:
        out = []
        for m in session.run(
                f"""MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup {{id: $id}})
                    WHERE {where}
                    RETURN m, labels(m)[0] AS label, r""", **_as_of_params(group_id, as_of)):
            node, line = dict(m["m"]), dict(m["r"])
            if node.get("id") not in hidden:
                out.append({"party": node, "kind": m["label"].lower(),
                            "membership": {f: line.get(f) for f in _MEMBERSHIP_FIELDS}})
        return out

    members = rows(_active_clause("r", as_of))
    former = rows("r.until IS NOT NULL" + (" AND r.until <= $as_of" if as_of else ""))

    def name(x):
        return x["party"].get("name") or x["party"].get("full_name") or ""

    members.sort(key=name)
    former.sort(key=name)
    former.sort(key=lambda x: str(x["membership"]["until"]), reverse=True)
    return members, former


def _group_holdings(session, group_id: str, hidden: set) -> list[dict]:
    """What a filing group holds — the company its bloc controls, with the
    edge (its part of a share class, no stake) and the edge's two readings, so
    the member's page says "votes" only of votes (findings item 378). Returned
    with every group a member's profile lists, so the graph can draw the line
    from the group on to the company: Berkshire → its 13D group → DaVita read
    as a dead end until 2026-10-26, the group's edge known only to the group's
    own profile.
    Current edges only, proven shortcuts excepted, as the sections are."""
    out = []
    for rec in session.run(
            """MATCH (g:VotingGroup {id: $id})-[r:OWNS]->(t:Entity)
               WHERE r.until IS NULL AND COALESCE(r.shortcut, false) <> true
               RETURN t, r""", id=group_id):
        held = dict(rec["t"])
        if held.get("id") not in hidden:
            rel = dict(rec["r"])
            out.append({"entity": held, "relationship": stake_views.attach(rel, stake_views.is_multi_class(held, [rel]))})
    return out


#: A holding that makes its holder the company's controller (findings item 102,
#: the user's definition of 2026-11-11): a parent/subsidiary link — a subsidiary
#: list, GLEIF's relationship record, a full or majority holding — or more than
#: 50 % of the shares or of the votes. BRC holds no stated stake in AB InBev but
#: votes in a bloc of 52.3 % (`bloc_percent`): it controls AB InBev.
CONTROL_THRESHOLD = 50.0


def controls(edge: dict) -> bool:
    """Whether one OWNS edge (`source_id`, `filing_type`, `ownership_type`,
    `stake_percent`, `voting_power_pct`, `bloc_percent`) makes its holder the
    controller of the company held. The one definition `_controls_among` and
    the rebuild kit's over-100 % check read. A filing group's percentage of its
    class stands for its votes where nobody states them (findings item 378)."""
    if (edge.get("source_id") == "gleif" or edge.get("filing_type") in _SUBSIDIARY_FILINGS
            or edge.get("ownership_type") in _CONTROL_TYPES):
        return True
    votes = edge.get("voting_power_pct")
    return any(isinstance(pct, (int, float)) and pct > CONTROL_THRESHOLD
               for pct in (edge.get("stake_percent"), votes if votes is not None else edge.get("bloc_percent")))


def _controls_among(ids: list[str]) -> dict[str, set[str]]:
    """Among the given owners of one company: controlled id → the ids of those
    that control it (`controls`, open edges only)."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if len(ids) < 2:
        return {}
    out: dict[str, set[str]] = {}
    with db.get_session() as session:
        for r in session.run(
                "MATCH (a)-[r:OWNS]->(b:Entity) WHERE a.id IN $ids AND b.id IN $ids AND r.until IS NULL "
                "AND COALESCE(r.shortcut, false) <> true "
                "RETURN a.id AS a, b.id AS b, r.source_id AS source_id, r.filing_type AS filing_type, "
                "r.ownership_type AS ownership_type, r.stake_percent AS stake_percent, "
                "r.voting_power_pct AS voting_power_pct, r.bloc_percent AS bloc_percent", ids=ids):
            rec = {k: r.get(k) for k in ("a", "b", "source_id", "filing_type", "ownership_type",
                                         "stake_percent", "voting_power_pct", "bloc_percent")}
            if rec["a"] and rec["b"] and rec["a"] != rec["b"] and controls(rec):
                out.setdefault(rec["b"], set()).add(rec["a"])
    return out


#: Statements of BENEFICIAL ownership: a 13D or 13G counts the shares of every
#: company the filer controls (Rule 13d-3), so beside the controlled company's
#: own stake it counts those shares again. A subsidiary list or GLEIF's record
#: states a direct holding: Chubb INA International Holdings' 99.998 % of Chubb
#: Insurance Hong Kong and its own subsidiary's 0.002 % are two parts of 100 %.
_BENEFICIAL_FILINGS = frozenset({"13D", "13D/A", "13G", "13G/A"})


def _looked_through(owners: list[dict], controlled: dict[str, set[str]] | None = None) -> set[int]:
    """Which owners hold the company THROUGH another of its owners, so their
    stated percentage is not added (positions in ``owners``):

    - an `indirect` holding beside an owner of the company's own shares with
      a stated stake (findings item 101: Heineken's 100 % of Distribuidora La
      Florida beside 3-101-949828 S.A.'s direct 100 %);
    - an owner whose stake is a statement of beneficial ownership (a 13D or
      13G, `_BENEFICIAL_FILINGS`) and that CONTROLS another owner with a
      stated stake (``controlled``, `_controls_among`; findings item 102):
      BRC's 13D/A on AmBev, 71.9 %, counts the shares AB InBev holds
      (61.73 %), and BRC controls AB InBev by its bloc — 133.6 % summed.
      Two owners controlling each other look through neither.
    - an owner whose shares the issuer's own ownership table counts in
      ANOTHER owner's row (`counted_in`, wholly — `COUNTED_WHOLLY`; the
      table's footnotes as a language model read them, checked against the
      filing: `proxy_footnotes`), beside that owner with a stated stake of the
      same security that is not smaller: Warner Music's Class B read
      99.8 % (Len Blavatnik) + 99.3 % + 33.3 % (two companies he controls).
      A stake larger than the one it is said to be part of contradicts the
      mark and is added. Of owners counted in each other in a ring, the
      largest stays."""
    def stated(o):
        return isinstance(o["relationship"].get("stake_percent"), (int, float))

    def oid(o):
        return (o.get("owner") or {}).get("id")
    direct = any(stated(o) and o["relationship"].get("direct_or_indirect") != "indirect" for o in owners)
    held = {oid(o) for o in owners if stated(o) and oid(o)}
    out: set[int] = set()
    for i, o in enumerate(owners):
        if not stated(o):
            continue
        if direct and o["relationship"].get("direct_or_indirect") == "indirect":
            out.add(i)
            continue
        mine = oid(o)
        if o["relationship"].get("filing_type") not in _BENEFICIAL_FILINGS:
            continue
        if mine and controlled and any(mine in controlled.get(x, ()) and x not in controlled.get(mine, ())
                                       for x in held if x != mine):
            out.add(i)
    return out | _counted_in_another(owners)


#: The extents of a `counted_in` mark a sum may act on (proxy_footnotes.WHOLLY).
COUNTED_WHOLLY = ("full", "same_block")
#: How far a stake may exceed the one it is counted in and still be part of it:
#: the two rows can come from statements of different days.
_COUNTED_IN_TOL = 1.0


def _counted_in_another(owners: list[dict]) -> set[int]:
    """The positions of the owners whose stake is counted in another listed
    owner's (`_looked_through`, third rule)."""
    return set(_counted_inside(owners))

#: A whole title that names one lettered class and nothing else.
_ONE_LETTERED_CLASS = re.compile(r"class ([a-z]|\d+) stock")


def _counted_inside(owners: list[dict]) -> dict[int, int]:
    """position → the position of the owner whose stake counts it, for the
    owners a sum leaves out on a `counted_in` mark. The summary names them
    (`counted_in`), so a reader sees WHICH holder is not added and in whose
    stake it is — the list shows every holder with its own percent, and a
    total lower than their sum explained nothing."""
    def pct(i):
        return owners[i]["relationship"].get("stake_percent")
    at = {(o.get("owner") or {}).get("id"): i for i, o in enumerate(owners)
          if isinstance(o["relationship"].get("stake_percent"), (int, float)) and (o.get("owner") or {}).get("id")}
    inside: dict[int, int] = {}
    for i in at.values():
        rel = owners[i]["relationship"]
        j = at.get(rel.get("counted_in"))
        if (j is None or rel.get("counted_in_extent") not in COUNTED_WHOLLY
                or _class_key(rel.get("share_class")) != _class_key(owners[j]["relationship"].get("share_class"))
                or pct(i) > pct(j) + _COUNTED_IN_TOL):
            continue
        inside[i] = j
    out: dict[int, int] = {}
    for i in inside:
        ring, j = [i], inside[i]
        while j in inside and j not in ring:
            ring.append(j)
            j = inside[j]
        if j == i and i == max(ring, key=lambda k: (pct(k), -k)):
            continue                      # a ring (or a mark on itself): its largest member stays
        out[i] = inside[i]
    return out


def _stale_stake(owner: dict) -> bool:
    """A stated stake no source confirms any more (`stale`, edge_schema.STALE_REASONS)."""
    rel = owner["relationship"]
    return bool(rel.get("stale")) and isinstance(rel.get("stake_percent"), (int, float))


def _ownership_summary(owners: list[dict], controlled: dict[str, set[str]] | None = None) -> dict:
    """Derive a free-float / data-quality summary from an entity's owners.

    `free_float_pct` = 100 − Σ(disclosed stakes), i.e. the widely-held remainder
    (Streubesitz) — but only when EVERY owner has a known stake (an owner with an
    unknown % means we can't tell what's left) and the disclosed total is under
    100%. `exceeds_100` flags aggregation conflicts (overlapping sources/dates)
    rather than silently capping — the company's total, or, when it has several
    securities and so no total, any one security's (`exceeds_pct`,
    `exceeds_class`; findings item 110). Percentages, not sourced — computed on read.

    An `indirect` holding (GLEIF's "ultimate parent", an exhibit's "indirectly
    owned") is held THROUGH somebody else's shares. Beside an owner of the
    company's own shares with a stated stake it is those shares again, so its
    percentage is not added: Heineken N.V.'s 100 % of Distribuidora La Florida
    beside 3-101-949828 S.A.'s direct 100 % made 200 % (findings item 101).
    The owner is still listed, and the remainder is then nobody's to call free
    float — the group may hold it through another company. Where no direct
    owner states a stake, the indirect one is the best figure there is and
    counts (Occidental Chemical: OxyChem's parent unstated, Occidental 100 %).
    An owner that controls another stated owner is looked through the same
    way (``controlled``, findings item 102, `_looked_through`).
    Edges proven redundant (`shortcut`) never reach this list.

    A STALE holding with a stated stake is not added either (findings item
    171; the user, 2026-11-29): `stale` says no source confirms it any more —
    a last 13D/G older than the form's restatement window, a 13F that no
    longer lists the position, a final report at 5 % or less — not that it
    was sold, and not that it still stands. Its percent is the last one
    stated, of a day long past: Dick's Sporting Goods added Wells Fargo's
    4.87 % of 2013 and seven more to 89.4 % of current statements and read
    114.4 %; Wolfspeed 98.0 % read 106.5 %. The owner stays listed, dimmed
    (`stale_owners` counts them, `stale_pct` is what they last stated). The
    FREE FLOAT is the other way round — what is left after every holder we
    know of, confirmed or not: the stale ones may still be there, so it is
    computed over all of them, as before (a lapsed LEI record's 95.7 %
    parent does not turn into 100 % free float). A stale owner looks nobody
    through and is not what another is counted in: the rules above run over
    the holdings that stand.
    """
    # A percentage of another security — one fund of an umbrella trust, a
    # preferred issue, a note series (`security_kind`, findings item 239) — is
    # no share of the company: such a holder is listed with what it holds and
    # is in no figure here, the free float included. Wells Fargo's 76.84 % of
    # Nuveen Municipal High Income's preferred shares says nothing about who
    # owns the fund.
    other = sum(1 for o in owners if o["relationship"].get("security_kind"))
    owners = [o for o in owners if not o["relationship"].get("security_kind")]
    # A statement whose count and percent cannot both be true
    # (`count_contradicts_percent`, findings item 289) states no figure to
    # build on: 'Link Co' filed 1 share of Kraft Heinz as 10 %. The holder is
    # listed with what it filed and a hint, and is in no figure here either —
    # not in the free float, which a slip of the pen does not shrink.
    contradicted = sum(1 for o in owners if o["relationship"].get("count_contradicts_percent"))
    owners = [o for o in owners if not o["relationship"].get("count_contradicts_percent")]
    stale = [o["relationship"]["stake_percent"] for o in owners if _stale_stake(o)]
    # A stake stated as a ceiling — "Less than 5 %" (`stake_is_upper_bound`,
    # findings item 291) — is no figure to add: the holder is listed with its
    # "< 5 %" and is in no sum. Like a stale holder it may still be there, so
    # the free float is computed over it too, at its ceiling.
    bound = [o for o in owners if _upper_bound_stake(o) and not _stale_stake(o)]
    if not stale and not bound:
        return {**_sum_owners(owners, controlled), "stale_owners": 0, "stale_pct": 0.0,
                "other_security_owners": other, "upper_bound_owners": 0,
                "contradicted_owners": contradicted}
    standing = _sum_owners([o for o in owners if not _stale_stake(o) and not _upper_bound_stake(o)], controlled)
    return {**standing, "free_float_pct": _sum_owners(owners, controlled)["free_float_pct"],
            "stale_owners": len(stale), "stale_pct": round(sum(stale), 4),
            "other_security_owners": other, "upper_bound_owners": len(bound),
            "contradicted_owners": contradicted}


def _upper_bound_stake(owner: dict) -> bool:
    """A holding whose percent the statement gives as a ceiling (item 291)."""
    rel = owner["relationship"]
    return bool(rel.get("stake_is_upper_bound")) and isinstance(rel.get("stake_percent"), (int, float))


def _summary_with_views(owners: list[dict], controlled: dict[str, set[str]] | None, multi_class: bool) -> dict:
    """The filed summary, and under `views` the same summary of each reading
    the switch offers — ownership and voting power (`app.stake_views`). The
    top level stays what the filings add up to: every client before the
    switch reads it, and the readings say where they differ."""
    return {**_ownership_summary(owners, controlled),
            "views": stake_views.summaries(owners, controlled, multi_class, _ownership_summary)}


def _sum_owners(owners: list[dict], controlled: dict[str, set[str]] | None = None) -> dict:
    """`_ownership_summary` over the owners given, whatever their `stale` mark."""
    through = _looked_through(owners, controlled)
    looked_through = len(through)

    def oid(i):
        return (owners[i].get("owner") or {}).get("id")
    counted_in = sorted(({"owner": oid(i), "in": oid(j)} for i, j in _counted_inside(owners).items()),
                        key=lambda c: (c["in"], c["owner"]))
    owners = [o for i, o in enumerate(owners) if i not in through]
    known = [o["relationship"].get("stake_percent") for o in owners
             if isinstance(o["relationship"].get("stake_percent"), (int, float))]
    unknown_owners = sum(
        1 for o in owners
        if not isinstance(o["relationship"].get("stake_percent"), (int, float))
    )

    # Group the stakes by the security they are percentages OF. A percentage is
    # only addable to another when both share a denominator, and a company with
    # several share classes has several denominators.
    by_class: dict = {}
    for o in owners:
        rel = o["relationship"]
        pct = rel.get("stake_percent")
        if not isinstance(pct, (int, float)):
            continue
        key = _class_key(rel.get("share_class"))
        bucket = by_class.setdefault(key, {"title": rel.get("share_class"),
                                           "disclosed_pct": 0.0, "owners": 0})
        bucket["disclosed_pct"] += pct
        bucket["owners"] += 1
    for b in by_class.values():
        b["disclosed_pct"] = round(b["disclosed_pct"], 4)

    # Filings that name their class and disagree about it. Unnamed ones (every
    # pre-2024 filing) can't contradict anybody, so they don't trigger this.
    named = {k for k in by_class if k is not None}
    multi_class = len(named) > 1

    disclosed = round(sum(known), 4) if known else None
    if multi_class:
        # No single number is true here: the parts are measured against
        # different wholes. Saying nothing beats saying 115.9%.
        disclosed = None
    exceeds = disclosed is not None and disclosed > 100.0 + _OVER_100_TOL
    exceeds_pct, exceeds_class = (disclosed, None) if exceeds else (None, None)
    if not exceeds:
        # One security's stakes over 100 % are a conflict whether or not the
        # company has other securities: with several, there is no total, and
        # the check never looked at the parts — Symbotic's Class A summed
        # 133 % over 14 owners on dev and was not flagged (findings item 110).
        over = max((b for b in by_class.values() if b["disclosed_pct"] > 100.0 + _OVER_100_TOL),
                   key=lambda b: b["disclosed_pct"], default=None)
        if over is not None:
            exceeds, exceeds_pct, exceeds_class = True, over["disclosed_pct"], over["title"]
    free_float = None
    if disclosed is not None and unknown_owners == 0 and not looked_through and not exceeds:
        residual = round(100.0 - disclosed, 4)
        if residual >= _FREE_FLOAT_MIN:
            free_float = residual
    return {
        "disclosed_pct": disclosed,
        "free_float_pct": free_float,
        "unknown_owners": unknown_owners,
        "exceeds_100": exceeds,
        # the sum that passed 100 %, and the security it is of (None for the
        # company's total) — the warning's figure when there is no total
        "exceeds_pct": exceeds_pct,
        "exceeds_class": exceeds_class,
        "multi_class": multi_class,
        # The owners left out of the sums on a `counted_in` mark, each with the
        # owner whose stake counts its shares — so the panel can say it on
        # the row. Ids, not positions: the list is cut and sorted on the way.
        "counted_in": counted_in,
        # Per-security totals, largest first; the unnamed bucket last.
        "by_class": sorted(
            ({"share_class": b["title"], **{k: v for k, v in b.items() if k != "title"}}
             for b in by_class.values()),
            key=lambda b: (b["share_class"] is None, -b["disclosed_pct"]),
        ),
    }


# Per-section caps for the profile. Each section is its own query, so these bound
# the payload additively; before the split one entity's page could inline every
# subsidiary it had (236 of them, ~197 KB, measured on the dev database).
#
# TEMPORARY (2026-09-27): 900, up from 200, while the cut-off is being looked at.
# With no stated stakes the cap drops rows in storage order, so News Corp's panel
# and graph showed 200 of 300 subsidiaries and none of its 33 Dow Jones companies
# — with no sign anything was missing. The proper answer (a visible cut, a
# "show all", or paging) is still open; Tenet (1,160) exceeds even this.
PROFILE_SECTION_LIMIT = 900
PROFILE_SECTION_MAX = 1_000

# One query per section, each anchored on the indexed Entity id.
#
# This replaced a single MATCH with seven OPTIONAL MATCHes. That form is a
# cartesian product: the engine materialises owners x subsidiaries x executives x
# … rows and collect(DISTINCT) then discards all but one. Measured on the dev
# database, Microsoft (24 x 15 x 33) produced 11,880 intermediate rows for a
# single page view. It is multiplicative, so it degrades non-linearly as scraper
# coverage fills more than one dimension on the same company — 100 owners x 236
# subsidiaries x 50 executives would be 1.18M rows. Separate queries make the
# cost additive instead, and give each section its own LIMIT.
# Every section anchors on the indexed Entity id and follows the edge outward or
# inward. Writing an inbound section the natural-reading way — (owner)-[:OWNS]->(e
# {id}) — makes ArcadeDB scan instead of using the index: measured standalone on
# the dev database, that form took 589 ms against 15 ms for the anchored one. It
# was harmless inside the old OPTIONAL MATCH chain because `e` was already bound;
# as separate queries it is not. Same trap documented in routers/relationships.py.
#
# `WITH <node>, collect(<edge>)` groups first, so LIMIT counts DISTINCT nodes
# rather than raw edges. That distinction is not cosmetic: a re-imported dump
# leaves duplicate OWNS edges (Johnson & Johnson has 236 edges to 160 distinct
# subsidiaries on the dev database), and limiting the edges let duplicates eat the
# budget — LIMIT 200 returned just 124 of the 160 companies. Grouping first makes
# the cap mean what a caller assumes it means.
# Redundant ultimate-parent edges are excluded from BOTH the lists and the counts,
# so the panel and the graph describe the same company the same way. Two views
# disagreeing about who owns what is worse than either answer alone.
#
# GLEIF often states a pair twice — "X is the direct parent of Y" AND "X is the
# ultimate parent of Y" — which showed the same owner twice in the owners list and
# repeated a company at every level of a group's tree. `shortcut` is set by
# maintenance.mark_ownership_shortcuts on edges proven to duplicate a path of
# direct edges; NULL means unproven and is always kept.
_NOT_A_SHORTCUT = "({rel}.shortcut IS NULL OR {rel}.shortcut <> true)"


def _active_clause(rel: str, as_of: str | None) -> str:
    """Which edges count as "in force": open-ended ones in the present; as of a
    date, the ones started by it and not ended by it.

    A stated start (`since` with no `since_basis`) after the date excludes the
    edge. A `first_listed` `since` is a LOWER bound — the oldest subsidiary list
    naming the company, which may well have held it earlier — so it never
    excludes; the client shows such an edge dimmed before that date rather than
    hiding what may have existed. A `newly_listed` one excludes like a stated
    start: the list for the year before was read and does not name the company,
    nor any older one ("first listed 2025") — not proof of a start, but the
    filings' own answer, and the product decision is to hide it before then. `until <= as_of` means ended by the date
    (`until_reason` 'withdrawn' always comes with an `until`). ISO strings
    compare as dates; a partial "2023-04-00" sorts where April 2023 belongs."""
    if as_of is None:
        return f"{rel}.until IS NULL"
    from app.scraper.owns_merge import started_by_clause
    return (f"{started_by_clause(rel + '.')} "
            f"AND ({rel}.until IS NULL OR {rel}.until > $as_of)")


#: the edge alias each dated section uses in `_NODE_EDGE_SECTIONS`
_SECTION_REL = {"owners": "owns_r", "subsidiaries": "sub_r", "executives": "role_r"}

_NODE_EDGE_SECTIONS = {
    # Ordered by stake BEFORE the cap: SpaceX has 240+ owner edges against a
    # 200-row section limit, and an unordered LIMIT sliced by storage order —
    # which dropped the biggest holders while keeping the tail. Null stakes
    # (13D/G blocs, below-floor 13F rows) rank after any stated stake; the
    # client still re-sorts for display, the ORDER here only decides WHO
    # survives the cap.
    "owners": (
        "MATCH (e:{label} {{id: $id}})<-[owns_r:OWNS]-(owner) WHERE {active} "
        "AND " + _NOT_A_SHORTCUT.format(rel="owns_r") + " "
        "WITH owner, owns_r ORDER BY coalesce(owns_r.stake_percent, -1) DESC LIMIT {limit} "
        "RETURN owner AS node, collect(owns_r) AS rels"),
    "subsidiaries": (
        "MATCH (e:{label} {{id: $id}})-[sub_r:OWNS]->(subsidiary) WHERE {active} "
        "AND " + _NOT_A_SHORTCUT.format(rel="sub_r") + " "
        "WITH subsidiary, sub_r ORDER BY coalesce(sub_r.stake_percent, -1) DESC LIMIT {limit} "
        "RETURN subsidiary AS node, collect(sub_r) AS rels"),
    "executives": (
        "MATCH (e:{label} {{id: $id}})<-[role_r:HAS_ROLE]-(p:Person) WHERE {active} "
        "WITH p, collect(role_r) AS rels RETURN p AS node, rels LIMIT {limit}"),
    "succeeded_by": (
        "MATCH (e:{label} {{id: $id}})-[succ_r:SUCCEEDED_BY]->(succ:Entity) "
        "WITH succ, collect(succ_r) AS rels RETURN succ AS node, rels LIMIT {limit}"),
    "replaces": (
        "MATCH (e:{label} {{id: $id}})<-[pred_r:SUCCEEDED_BY]-(pred:Entity) "
        "WITH pred, collect(pred_r) AS rels RETURN pred AS node, rels LIMIT {limit}"),
}

# Real totals per section, independent of the row limit.
#
# The client cannot derive these: each section is capped at PROFILE_SECTION_LIMIT,
# so the length of a returned array is a lower bound, not a count. Barclays has 118
# subsidiaries and Unilever 112 in the *test subset* alone; a full import is larger
# still, and "Subsidiaries" with no number next to a truncated list tells the reader
# nothing.
#
# count(DISTINCT node), never count(edge): the section queries group with
# `WITH <node>, collect(<edge>)` precisely because duplicate edges exist — Johnson &
# Johnson has 236 edges to 160 distinct subsidiaries — so counting edges would print
# a number that disagrees with the list it labels.
#
# Same anchoring discipline as the sections: start from the indexed Entity id and
# follow the edge outward or inward. The unanchored inbound form measured 589 ms
# against 15 ms.
_SECTION_COUNTS = {
    "owners": ("MATCH (e:{label} {{id: $id}})<-[r:OWNS]-(owner) WHERE {active} "
               "AND " + _NOT_A_SHORTCUT.format(rel="r") + " "
               "RETURN count(DISTINCT owner) AS n"),
    "subsidiaries": ("MATCH (e:{label} {{id: $id}})-[r:OWNS]->(sub) WHERE {active} "
                     "AND " + _NOT_A_SHORTCUT.format(rel="r") + " "
                     "RETURN count(DISTINCT sub) AS n"),
    "executives": ("MATCH (e:{label} {{id: $id}})<-[r:HAS_ROLE]-(p:Person) WHERE {active} "
                   "RETURN count(DISTINCT p) AS n"),
    "dual_listed": ("MATCH (e:{label} {{id: $id}})-[:DUAL_LISTED_WITH]->(d:Entity) "
                    "RETURN count(DISTINCT d) AS n"),
    "succeeded_by": ("MATCH (e:{label} {{id: $id}})-[:SUCCEEDED_BY]->(s:Entity) "
                     "RETURN count(DISTINCT s) AS n"),
    "replaces": ("MATCH (e:{label} {{id: $id}})<-[:SUCCEEDED_BY]-(pr:Entity) "
                 "RETURN count(DISTINCT pr) AS n"),
}


def _as_of_params(entity_id: str, as_of: str | None) -> dict:
    """`$as_of` is bound only when a date was asked for — the present-day
    queries do not mention it, and an unused bound parameter is not something
    to hand ArcadeDB on every profile read."""
    return {"id": entity_id, **({"as_of": as_of} if as_of else {})}


def _section_counts(session, entity_id: str, as_of: str | None = None, label: str = "Entity") -> dict:
    """True size of each section, whatever the row limit returned — as of the
    same date as the sections, so "shown N of M" compares like with like."""
    out = {}
    for name, cypher in _SECTION_COUNTS.items():
        try:
            rec = session.run(cypher.format(active=_active_clause("r", as_of), label=label),
                              **_as_of_params(entity_id, as_of if name in _SECTION_REL else None)).single()
            out[name] = int(rec["n"]) if rec and rec["n"] is not None else 0
        except Exception:  # noqa: BLE001 — a missing count must not lose the profile
            out[name] = None
    return out


# Sections that are bare nodes with no edge properties to carry.
_NODE_ONLY_SECTIONS = {
    "dual_listed": (
        "MATCH (e:{label} {{id: $id}})-[:DUAL_LISTED_WITH]->(dlc:Entity) "
        "WITH DISTINCT dlc RETURN dlc AS node LIMIT {limit}"),
}


def _pairs(rows, node_key: str, rel_key: str) -> list[dict]:
    """Expand grouped (node, [edges]) rows back into one dict per edge.

    The post-processing downstream already collapses duplicates — picking the
    largest stake, the most recent tenure — so it is handed the same shape it
    always got, and that logic stays untouched by the split.
    """
    out = []
    for row in rows:
        node = row["node"]
        for rel in (row["rels"] or []):
            out.append({node_key: node, rel_key: rel})
    return out


@router.get("/entity/{entity_id:path}/full-profile")
def get_full_profile(
    entity_id: str,
    limit: Annotated[int, Query(ge=1, le=PROFILE_SECTION_MAX,
                                description="Max rows per section (owners, subsidiaries, …).")] = PROFILE_SECTION_LIMIT,
    as_of: Annotated[str | None, Query(
        pattern=r"^\d{4}-\d{2}-\d{2}$", max_length=10,
        description="Show owners, subsidiaries and executives as they stood on this date "
                    "(ISO, inclusive) — the time-travel view. Omitted: the present.")] = None,
):
    # HQ lives on the Entity itself (hq_locations / hq_city / hq_country /
    # hq_lat / hq_lng). The Location vertex it used to be read from was a
    # parallel representation of the same fact, and the client never used it.
    # The id names an Entity — or a 13D filing group, its own vertex type
    # since 2026-10-26, which the client opens through this same route: the
    # payload shape is one, the node's `type` says which it is. Two indexed
    # point reads, never an unlabelled scan (app/db/anchors.py).
    head_query = "MATCH (e:{label} {{id: $id}}) RETURN e LIMIT 1"
    label = "Entity"
    with db.get_session() as session:
        head = session.run(head_query.format(label=label), id=entity_id).single()
        if not head:
            label = "VotingGroup"
            head = session.run(head_query.format(label=label), id=entity_id).single()
        if not head:
            label = "Entity"
            # A merge may have folded this id away — follow the forwarding
            # address so a shared link to the old node still opens the company.
            # Only on a miss; the section queries below then use the survivor's id.
            merged_into = resolve_current_id(session, entity_id)
            if merged_into:
                head = session.run(head_query.format(label=label), id=merged_into).single()
                if head:
                    entity_id = merged_into
        if not head:
            raise HTTPException(status_code=404, detail="Entity not found")

        grouped = {
            name: list(session.run(
                sql.format(limit=limit, active=_active_clause(_SECTION_REL.get(name, "r"), as_of), label=label),
                **_as_of_params(entity_id, as_of if name in _SECTION_REL else None)))
            for name, sql in _NODE_EDGE_SECTIONS.items()
        }
        plain = {
            name: [r["node"] for r in session.run(sql.format(limit=limit, label=label), id=entity_id)]
            for name, sql in _NODE_ONLY_SECTIONS.items()
        }

        counts = _section_counts(session, entity_id, as_of, label)

        # Same keys the single-query version produced, so the post-processing
        # below is unchanged.
        record = {
            "e": head["e"],
            "dual_listed": plain["dual_listed"],
            "owners": _pairs(grouped["owners"], "owner", "rel"),
            "subsidiaries": _pairs(grouped["subsidiaries"], "entity", "rel"),
            "executives": _pairs(grouped["executives"], "person", "role"),
            "succeeded_by": _pairs(grouped["succeeded_by"], "entity", "rel"),
            "replaces": _pairs(grouped["replaces"], "entity", "rel"),
        }

        # Read-time overlays: suppressed edges/nodes dropped, pinned values applied.
        sup = load_keys(session)
        hidden = load_suppressed_nodes(session)
        pins = load_pins(session)

        # A suppressed entity is hidden entirely.
        if entity_id in hidden:
            raise HTTPException(status_code=404, detail="Entity not found")

        # Collapse duplicate OWNS/HAS_ROLE edges (a re-imported BODS dump can
        # create a second identical edge to the same node — CREATE EDGE isn't
        # idempotent), keeping the largest stake so the row isn't shown twice.
        owners_by: dict[str, dict] = {}
        for o in record["owners"]:
            if not o["owner"]:
                continue
            owner = dict(o["owner"])
            oid = owner.get("id")
            # Drop a self-loop (A owns A — treasury shares or a data error): it's
            # not a real owner and would inflate the disclosed % / free-float.
            if oid == entity_id or oid in hidden or is_suppressed(sup, "owns", oid, entity_id):
                continue
            rel = apply_pin(pins, oid, entity_id, dict(o["rel"]))
            cur = owners_by.get(oid)
            if cur is None or (rel.get("stake_percent") or -1) > (cur["relationship"].get("stake_percent") or -1):
                owners_by[oid] = {"owner": owner, "relationship": rel}
        owners = list(owners_by.values())
        claims = _corroborations_for(entity_id)
        for o in owners:
            _attach_corroboration(o["relationship"], claims,
                                  o["owner"].get("id"), entity_id, "owns")

        subs_by: dict[str, dict] = {}
        for s in record["subsidiaries"]:
            if not s["entity"]:
                continue
            sub = dict(s["entity"])
            sid = sub.get("id")
            if sid == entity_id or sid in hidden or is_suppressed(sup, "owns", entity_id, sid):
                continue
            rel = apply_pin(pins, entity_id, sid, dict(s["rel"]))
            cur = subs_by.get(sid)
            if cur is None or (rel.get("stake_percent") or -1) > (cur["relationship"].get("stake_percent") or -1):
                subs_by[sid] = {"entity": sub, "relationship": rel}
        subsidiaries = list(subs_by.values())
        for sub in subsidiaries:
            _attach_corroboration(sub["relationship"], claims,
                                  entity_id, sub["entity"].get("id"), "owns")
        # Which holdings have stake history (the row offers it), and — on a
        # date — the stake the source stated that day (app.stake_history).
        # Before the summary below, which must add up the numbers the rows show.
        _attach_stake_history(entity_id, owners, subsidiaries, as_of)
        # … and the two readings of every holding — what it owns of the
        # company, what it controls of the vote (app.stake_views, item 176).
        # After the history: on a past date the filed number is that day's.
        multi_class = stake_views.is_multi_class(dict(record["e"]), [o["relationship"] for o in owners])
        for o in owners:
            stake_views.attach(o["relationship"], multi_class)
            # a joint 13G's other reporting persons, as a list (findings item 241)
            co_filers.attach(o["relationship"])
        for sub in subsidiaries:
            stake_views.attach(sub["relationship"],
                               stake_views.is_multi_class(sub["entity"], [sub["relationship"]]))
            co_filers.attach(sub["relationship"])
        descendants_truncated = _attach_descendants(entity_id, subsidiaries, as_of)

        execs_by: dict[tuple, dict] = {}
        for ex in record["executives"]:
            if not ex["person"]:
                continue
            person, role = dict(ex["person"]), dict(ex["role"])
            if person.get("id") in hidden or is_suppressed(sup, "role", person.get("id"), entity_id, role.get("role")):
                continue
            execs_by.setdefault((person.get("id"), role.get("role")), {"person": person, "role": role})
        executives = list(execs_by.values())
        for ex in executives:
            _attach_corroboration(ex["role"], claims,
                                  ex["person"].get("id"), entity_id, "role")

        # Circular ownership: an entity that is BOTH an owner and a subsidiary of
        # this one (A↔B reciprocal holding). Surface it as a data-quality signal.
        sub_ids = {s["entity"]["id"] for s in subsidiaries}
        cross_holdings = [o["owner"] for o in owners if o["owner"].get("id") in sub_ids]

        # The parties to a filing group. They join by MEMBER_OF, not OWNS —
        # membership is not ownership — so nothing in the owners query above can
        # see them, and the group's panel would otherwise list nobody.
        group_members, former_members = [], []
        if label == "VotingGroup":
            group_members, former_members = _group_parties(session, entity_id, hidden, as_of)

        # …and the groups this entity is a party TO. The mirror of the above:
        # without it a member's profile has no idea it belongs to a bloc, so
        # centring Altria could never draw the agreement it votes in — the
        # payload simply lacked the fact.
        voting_groups = _voting_groups_of(session, entity_id, hidden, label, as_of)

        return {
            "entity": dict(record["e"]),
            # The sector tree and the statements behind it (app.industry)
            "industry": industry.profile_for(entity_id, dict(record["e"]).get("nace_code"),
                                             _source_names()),
            "group_members": group_members,
            "former_members": former_members,
            "voting_groups": voting_groups,
            # True totals, independent of the per-section row limit above.
            "counts": counts,
            "owners": owners,
            "ownership": _summary_with_views(
                owners, _controls_among([(o.get("owner") or {}).get("id") for o in owners]), multi_class),
            "cross_holdings": cross_holdings,
            "subsidiaries": subsidiaries,
            # True when the walk behind each subsidiary's `descendants` hit its
            # cap, so every such figure is a lower bound.
            "descendants_truncated": descendants_truncated,
            "executives": executives,
            "dual_listed": [dict(d) for d in record["dual_listed"] if d],
            "succeeded_by": _succession_rows(record["succeeded_by"], hidden),
            "replaces": _succession_rows(record["replaces"], hidden),
            # The others registered at its registered office — the letterbox
            # network (app.registered_address); None without an address.
            # Present-day only: an address carries no dates to travel by.
            "registered_address": (registered_address.co_registered(
                session, dict(record["e"]), hidden, limit) if label == "Entity" else None),
        }


def _source_names() -> dict[str, str]:
    """Source id → name, for the industry statements (relationships' helper;
    imported late because that router imports this one)."""
    from app.routers.relationships import _source_names as names
    return names()


def _attach_stake_history(entity_id: str, owners: list[dict], subsidiaries: list[dict],
                          as_of: str | None) -> None:
    """Mark each holding that has stake history (`stake_history: true` — the
    client offers the series behind the row) and, on a date, replace its stake
    with the one its source stated on `as_of` (`stake_as_of` = that statement's
    date). A holding without rows keeps the edge's number: its source never
    changed it. Best-effort — the profile stands without its garnish."""
    from app.stake_history import history_for_entity, stakes_as_of
    try:
        rows = history_for_entity(entity_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("stake history unreadable for %s: %s", entity_id, exc)
        return
    if not rows:
        return
    pairs = {(r.get("from_id"), r.get("to_id")) for r in rows}
    in_force = stakes_as_of(rows, as_of) if as_of else {}
    for party_key, items, pair_of in (("owner", owners, lambda i: (i["owner"].get("id"), entity_id)),
                                      ("entity", subsidiaries, lambda i: (entity_id, i["entity"].get("id")))):
        for item in items:
            rel, pair = item["relationship"], pair_of(item)
            if pair in pairs:
                rel["stake_history"] = True
            hit = in_force.get((*pair, rel.get("source_id")))
            if hit:
                rel["stake_percent"], rel["stake_as_of"] = hit["stake_percent"], hit["as_of"]


def _attach_descendants(entity_id: str, subsidiaries: list[dict], as_of: str | None) -> bool:
    """Stamp `descendants` — the companies below it, at any level — on each
    subsidiary's relationship. Returns whether the figures are lower bounds.

    The same walk the tree view makes (`relationships.subsidiary_tree_of`, as
    of the same day), so the flat list and the tree never disagree about a
    company's size; measured 0.1–0.7 s on dev's largest groups (DaVita's 735
    direct, Berkshire's capped 2,000) and skipped when there is nothing below.
    A failed walk loses the figures, not the profile.
    """
    if not subsidiaries:
        return False
    from app.routers import relationships  # lazy: that module imports from this one
    try:
        tree = relationships.subsidiary_tree_of(entity_id, as_of=as_of)
    except Exception:  # noqa: BLE001 — a missing count must not lose the profile
        logger.warning("descendant walk failed for %s", entity_id, exc_info=True)
        return False
    if not tree:
        return False
    below = {e["to_id"]: e["relationship"].get("descendants")
             for e in tree["edges"] if e["from_id"] == entity_id}
    for sub in subsidiaries:
        sub["relationship"]["descendants"] = below.get(sub["entity"].get("id"), 0)
    return bool(tree["truncated"])


def _dedupe_positions(rows: list) -> list:
    """
    Collapse to one entry per (entity, role, since) — one *spell*, not one job.

    Two sources describing the same appointment must not become two rows; two
    genuine spells of the same appointment must not become one. Where the same
    spell arrives twice, keep the entry with the later end date, since the one
    that knows the tenure ended later is the better-informed of the two. Sorted
    for a stable display order.
    """
    best: dict[tuple, dict] = {}
    for x in rows:
        if not x["entity"]:
            continue
        entity, role = dict(x["entity"]), dict(x["rel"])
        # Keyed on the start date as well as the company and the role, because
        # holding the same post twice is a real thing and the second spell is
        # often the interesting one: Steve Jobs sat on Apple's board from 1977,
        # left in 1985 and returned in 1997. Collapsing on (company, role) threw
        # one of those away — and with it the fact the timeline exists to show.
        key = (entity["id"], role.get("role"), role.get("since"))
        cur = best.get(key)
        if cur is None or (role.get("until") or "") > (cur["role"].get("until") or ""):
            best[key] = {"entity": entity, "role": role}
    return sorted(best.values(),
                  key=lambda e: ((e["entity"].get("name") or "").lower(),
                                 e["role"].get("role") or "",
                                 e["role"].get("since") or ""))


def _dedupe_holdings(rows: list) -> list:
    """One entry per owned entity — keep the largest stake if it appears twice."""
    best: dict[str, dict] = {}
    for x in rows:
        if not x["entity"]:
            continue
        entity, rel = dict(x["entity"]), dict(x["rel"])
        key = entity["id"]
        cur = best.get(key)
        if cur is None or (rel.get("stake_percent") or -1) > (cur["relationship"].get("stake_percent") or -1):
            best[key] = {"entity": entity, "relationship": rel}
    return sorted(best.values(), key=lambda e: (e["entity"].get("name") or "").lower())


@router.get("/address")
def companies_at_address(
    key: Annotated[str, Query(min_length=1, max_length=500,
                              description="The registered office: its matching key as the profile's "
                                          "`registered_address.key` gives it, or the readable address.")],
    limit: Annotated[int, Query(ge=1, le=registered_address.PAGE_MAX)] = PROFILE_SECTION_LIMIT,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    """Every company registered at one address, by name, paged — the
    address node of the letterbox view. 404 when none is registered there."""
    with db.get_session() as session:
        found = registered_address.companies_at(session, key, load_suppressed_nodes(session),
                                                limit, offset)
    if not found:
        raise HTTPException(status_code=404, detail="No company is registered at this address")
    return found


@router.get("/person/{person_id:path}/full-profile")
def get_person_profile(person_id: str):
    """
    Everything about a person in one call: the positions they have held (HAS_ROLE
    → entity) and the entities they own (OWNS → entity). Both already in the graph
    from scraping — the entity full-profile surfaces them from the company side;
    this surfaces them from the person side.

    **Ended roles are included.** They were filtered out here, which made the
    payload answer "what does this person do now" and nothing else: Steve Jobs
    came back with three positions out of six, missing both of his spells on
    Apple's board and his run as its CEO. A caller that wants only current
    positions has `until` to filter on; a caller that wants a career — the
    timeline — cannot invent what was never sent.
    """
    query = """
        MATCH (p:Person {id: $id})
        OPTIONAL MATCH (p)-[role_r:HAS_ROLE]->(org:Entity)
        OPTIONAL MATCH (p)-[owns_r:OWNS]->(owned:Entity)
        RETURN p,
               collect(DISTINCT {entity: org,   rel: role_r}) as positions,
               collect(DISTINCT {entity: owned, rel: owns_r}) as holdings
    """

    with db.get_session() as session:
        record = session.run(query, id=person_id).single()
        if not record:
            # Person dedup merges aggressively (auto-merge on scrape), so a
            # person id folded away is the common case, not a rare one.
            merged_into = resolve_current_id(session, person_id)
            if merged_into:
                record = session.run(query, id=merged_into).single()
                if record:
                    person_id = merged_into
        if not record:
            raise HTTPException(status_code=404, detail="Person not found")

        sup = load_keys(session)
        hidden = load_suppressed_nodes(session)
        if person_id in hidden:
            raise HTTPException(status_code=404, detail="Person not found")

        # Drop suppressed edges and edges to suppressed entities before collapsing.
        positions = [x for x in record["positions"] if x["entity"]
                     and dict(x["entity"]).get("id") not in hidden
                     and not is_suppressed(sup, "role", person_id, dict(x["entity"]).get("id"), dict(x["rel"]).get("role"))]
        holdings = [x for x in record["holdings"] if x["entity"]
                    and dict(x["entity"]).get("id") not in hidden
                    and not is_suppressed(sup, "owns", person_id, dict(x["entity"]).get("id"))]

        # Apply pinned OWNS corrections to the collapsed holdings.
        pins = load_pins(session)
        holdings_out = _dedupe_holdings(holdings)
        for h in holdings_out:
            h["relationship"] = apply_pin(pins, person_id, h["entity"].get("id"), h["relationship"])

        claims = _corroborations_for(person_id)
        positions_out = _dedupe_positions(positions)
        for pos in positions_out:
            _attach_corroboration(pos["role"], claims,
                                  person_id, pos["entity"].get("id"), "role")
        for h in holdings_out:
            _attach_corroboration(h["relationship"], claims,
                                  person_id, h["entity"].get("id"), "owns")
            # the two readings of the holding (app.stake_views, item 176)
            stake_views.attach(h["relationship"], stake_views.is_multi_class(h["entity"], [h["relationship"]]))
            co_filers.attach(h["relationship"])     # a joint 13G's other reporting persons (item 241)

        from app import person_identity, suppressions
        return {
            "person": dict(record["p"]),
            "positions": positions_out,
            "holdings": holdings_out,
            "voting_groups": _voting_groups_of(session, person_id, hidden, "Person"),
            # which entries this person was made of and how sure each merge is,
            # and who else carries the name and birth month (findings item 124)
            "identity": person_identity.identity(session, dict(record["p"]), suppressions.Guard(hidden, sup)),
        }


@router.get("/geographic")
def search_by_country(country: str, region: str = None):
    # Find all entities in a country or region
    query = """
        MATCH (e:Entity)
        WHERE e.country = $country
        RETURN e
        ORDER BY e.name
    """

    with db.get_session() as session:
        hidden = load_suppressed_nodes(session)
        result = [r for r in session.run(query, country=country)
                  if dict(r["e"]).get("id") not in hidden]
        return [
            {
                "entity": dict(record["e"]),
                "location": dict(record["l"])
            }
            for record in result
        ]
