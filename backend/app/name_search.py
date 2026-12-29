"""The company or person a name means: which nodes are candidates, how they are
ranked, and the best one.

The search box (`app/routers/search.py`), a scrape on demand
(`app/scraper/ondemand.py`) and every SEC run that starts from a name ask here,
so one name leads all of them to the same node."""
import re

from app import former_names
from app.config import settings
from app.database import db
from app.db.arcadedb import run_sql
from app.db.edge_filters import not_ended
from app.scraper.mapper import legal_form_of, legal_name_key, normalize_entity_name, states_legal_form
from app.searchable import asked_for, fold, write_out
from app.stake_views import _CONTROL_TYPES, _SUBSIDIARY_FILINGS
from app.suppressions import load_suppressed_nodes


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
    bears_it, notable, -credibility, name_len, db_index).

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
    - bears_it: 0 when the exact match is the node's own name or the register's
      other one, 1 when it is an alias. "The Bank of New York Mellon" is the bank
      of that name, not its parent, whose Wikidata label it is: the two tie on
      all before, and the parent's register would decide (findings item 411).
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
    bears_it = 0 if any(spell(n) == spell(q) for spell in (fold, write_out)
                        for n in (shown, *_register_names(node)) if n) else 1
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
    return (exact_norm, -matches, tier, bears_it, notable, -credibility, name_len, idx)


#: the ids a register gives a node — one of them makes it a register's node
_REGISTER_IDS = ("lei_id", "sec_cik", "companies_house_id", "register_id")


def _pointerless(node: dict) -> bool:
    """A node only a knowledge base made: a Wikidata item that names no LEI or
    CIK (item 60's open case) becomes a `wd:` node with no register id."""
    return str(node.get("id") or "").startswith("wd:") and not any(node.get(k) for k in _REGISTER_IDS)


def _base_name_key(node: dict) -> str:
    """The node's name without the legal form its register's code states
    (GLEIF's ELF abbreviations: "GRUPO BIMBO S A B DE C V" with L9JC →
    "grupobimbo"), as `mapper.legal_name_key` compares names; the plain key
    when the code gives no abbreviation the name ends in."""
    from app.scraper.gleif_reference import legal_form_abbreviations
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


#: The fallback that looks for a part of a name reads every company: 0.5 s on a
#: graph of 262,000 of them, half a minute on the full registers' 14 million —
#: for anybody who mistypes a name. Beyond this many it is left out, whatever
#: SEARCH_SUBSTRING_FALLBACK says (findings item 413).
_SCAN_MAX_COMPANIES = 250_000


def _small_enough_to_scan() -> bool:
    """The number of companies comes from the type's own count, no row is read."""
    return run_sql("SELECT count(*) AS n FROM Entity")[0]["n"] <= _SCAN_MAX_COMPANIES


def _entity_candidate_rows(q_lower: str, nn: str | None, country: str | None) -> list[dict]:
    """The Entity candidate set for a query, in candidate order (exact-name, then
    notable/wikidata-tagged, then FULL_TEXT relevance) — cleaned rows, not yet ranked or
    de-duped. Shared by `search()` (its Entity portion) and `resolve_best_entity()` so the
    ranking has a single source of truth. `_rank` orders whatever this returns."""
    words = asked_for(q_lower)
    if country:
        # the name first and the country of what it finds: with both in one WHERE
        # the planner may take the country's index (findings item 413)
        exact_sql = "SELECT FROM (SELECT FROM Entity WHERE name_normalized = :nn) WHERE country = :country LIMIT 10"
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
    # FULL_TEXT index normally avoids, so it only runs when nothing was found, and
    # only on a graph small enough to read (`_SCAN_MAX_COMPANIES`).
    if not rows and settings.SEARCH_SUBSTRING_FALLBACK and q_lower and _small_enough_to_scan():
        # NB: the param must not be named `like` — ArcadeDB's parser reads `:like` as the
        # LIKE keyword and rejects the statement. A "%" of the query's own would stand for any
        # text, and each more takes the comparison longer: "?" is any one character.
        pat = "%" + q_lower.replace("%", "?") + "%"
        if country:
            fb_sql = ("SELECT FROM Entity WHERE name.toLowerCase() LIKE :pat "
                      "AND country = :country LIMIT 20")
            fb_params: dict = {"pat": pat, "country": country}
        else:
            fb_sql = "SELECT FROM Entity WHERE name.toLowerCase() LIKE :pat LIMIT 20"
            fb_params = {"pat": pat}
        rows += [_clean(r) for r in run_sql(fb_sql, fb_params)]
    return rows


def _owned_among(ids: list[str]) -> dict[str, set[str]]:
    """For candidate ids, which of them hold which others as a subsidiary
    (`_SUBSIDIARY_FILINGS`, `_CONTROL_TYPES`; open edges only): owned id → owner ids."""
    if len(ids) < 2:
        return {}
    owned: dict[str, set[str]] = {}
    with db.get_session() as session:
        for r in session.run(
                "MATCH (a:Entity)-[r:OWNS]->(b:Entity) WHERE a.id IN $ids AND b.id IN $ids "
                f"AND {not_ended('r')} RETURN a.id AS a, b.id AS b, r.source_id AS src, "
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
    """The legal form the query states is none of the node's: its own name ends in a
    form, and neither that one nor any other name it bears or bore (its
    aliases, the register's other ones, GLEIF's former legal names) ends in
    the query's. A node whose own name has no form, or with a name of the
    query's form, agrees — Roche Holding Ltd is "Roche Holding AG" by its
    alias, Wellington Management Group LLP "Wellington Management Co Llp" by
    EDGAR's former name. A brand or a knowledge base's label states no form,
    and that says nothing: with "Domino's Pizza" among its aliases DOMINOS
    PIZZA INC took "Domino's Pizza LLC" from the LLC (findings item 411).
    Only the form is compared: the words before it may stand in another order
    ("PRICE T ROWE GROUP INC") — the word rule of `_credible_match` judges
    those. A conversion no name of the node records reads as another company:
    EDGAR's "YouTube Inc" is not "YouTube LLC" (item 87's trade-off)."""
    own = legal_form_of(node.get("name") or "")
    return bool(own) and legal_form_of(query) not in {own, *(legal_form_of(n) for n in _other_spellings(node) if n)}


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
