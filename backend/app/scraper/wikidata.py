"""
Wikidata scraper — company search and structured SPARQL fetch.

Data source:  https://www.wikidata.org
Manual lookup: https://www.wikidata.org/wiki/<QID>  (e.g. Q380 for Apple Inc.)

Endpoints used:
  Search:  GET https://www.wikidata.org/w/api.php
             ?action=wbsearchentities&search=<name>&language=en&type=item
  SPARQL:  GET https://query.wikidata.org/sparql?query=<SPARQL>&format=json
             Fetches basic info, subsidiaries, parent org, and CEO for a QID.

Fields returned and Owlgraph mapping:
  itemLabel        → entity.name
  itemDescription  → entity.description
  altLabel         → entity.aliases (skos:altLabel, English only)
  instance (P31)   → tells a person (Q5) from a company; never written as entity.type
  founded (P571)   → entity.founded_year
  dissolved (P576) → entity.dissolved_on (at the statement's precision; app.dissolution)
  revenue (P2139)  → entity.revenue, revenue_currency, revenue_as_of (the newest statement in force)
  employees (P1128) → entity.employees, employees_as_of (likewise)
  subsidiary (P355)→ OWNS edge (target entity)
  parent (P749)    → OWNS edge (source entity)
  ceo (P169)       → person node + HAS_ROLE edge (role="CEO")
  founder (P112)   → person node + HAS_ROLE edge (role="Founder")
  chairperson (P488)   → person node + HAS_ROLE edge (role="Chairman")
  board member (P3320) → person node + HAS_ROLE edge (role="Board Member")
  owned by (P127)  → OWNS edge (owner → this company; owner may be person or entity)

Not read: country (P17), headquarters (P159), coordinates (P625). Wikidata
writes no address and no entity type (2026-10-27) — the registers state them,
and an item often describes a group rather than the legal entity (Unilever's
Q157062 states both the United Kingdom and the Netherlands).

Rate limits:
  Wikimedia policy: no hard public limit, but requests must include a User-Agent
  and should be polite. Every call goes through `_wd_get`, which spaces calls (0.4 s)
  and, on a 429/503 rate-limit or the action API's "too busy" (HTTP 200 with an error in
  the body), waits per `Retry-After` (else exponential backoff with
  jitter) and retries — so a burst (a deep scrape, or concurrent on-demand scrapes on
  one Render egress IP) recovers instead of failing.
  Docs: https://www.wikidata.org/wiki/Wikidata:Data_access#Rate_limits

Data licence:
  CC0 1.0 Universal (public domain dedication).
  https://creativecommons.org/publicdomain/zero/1.0/

How to verify:
  1. Open https://www.wikidata.org/wiki/<QID> in a browser.
  2. Compare P31 (instance of), P355 (subsidiaries), P169 (CEO)
     with the values returned by fetch_company_data().
  3. Run the SPARQL query directly at https://query.wikidata.org/ to inspect raw rows.
"""

import hashlib
import logging
from urllib.parse import quote, unquote
import random
import re
import time
import unicodedata
import httpx
from functools import lru_cache

from app.models.relationship import RoleType
from app.scraper.pace import Pace
from app.scraper.user_agent import HEADERS
from app.searchable import fold

log = logging.getLogger(__name__)

WIKIDATA_API  = "https://www.wikidata.org/w/api.php"
SPARQL_URL    = "https://query.wikidata.org/sparql"
REQUEST_DELAY = 0.4   # polite spacing between Wikidata calls
_pace         = Pace()
_MAX_RETRIES  = 4     # retries on a transient rate-limit / gateway error or a lost request
_MAX_BACKOFF  = 30.0  # cap on the backoff wait (seconds)
# Transient statuses worth retrying: 429 rate-limit, plus 502/503/504 — query.wikidata.org
# sits behind a proxy that intermittently returns Bad Gateway / Service Unavailable /
# Gateway Timeout under load; a short backoff-and-retry clears them.
_RETRY_STATUS = frozenset({429, 502, 503, 504})
# A request lost to the network — a read timeout, a dropped or refused connection,
# a truncated answer — is as transient as a 503 and retried the same way. Until
# 2026-11-05 only a STATUS was retried: the 2026-11-04 rebuild lost four label
# searches to one 10 s read timeout each (right after a 120 s rate-limit backoff),
# and with the item gone the SEC part of every one of them resolved the name on
# its own — T. Rowe Price's landed on another legal entity (findings item 54).
_RETRY_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
# The action API says "not now" with HTTP 200 and an error in the body, which no
# status check sees (findings item 342): `cirrussearch-too-busy-error` ("Search is
# currently too busy. Please try again later."), `ratelimited`, `maxlag`,
# `readonly`. Raised at once, the first of them ended a company's Wikidata part:
# none in the rebuild of 2026-12-16, 4 on 12-20, 17 on 12-22, 32 on 12-22b, where
# four companies failed the rebuild's one retry too — each between two that
# passed, seconds apart. Any other error code is an answer and is not asked again.
_BUSY_CODES = frozenset({"cirrussearch-too-busy-error", "ratelimited", "maxlag", "readonly"})
_BUSY_WAIT = 5.0      # seconds at least before asking again — Wikimedia's own word for `maxlag`


def _retry_after(resp: httpx.Response) -> float | None:
    """Seconds to wait per the `Retry-After` response header, if present + numeric."""
    try:
        val = resp.headers.get("Retry-After")
        return float(val) if val else None
    except (AttributeError, TypeError, ValueError):
        return None


def _busy_code(url: str, resp: httpx.Response) -> str | None:
    """The action API's "not now" (`_BUSY_CODES`) in an answer of status 200, or
    None. A body that is no JSON object is the caller's to judge."""
    if url != WIKIDATA_API:
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    err = body.get("error") if isinstance(body, dict) else None
    code = err.get("code") if isinstance(err, dict) else None
    return code if isinstance(code, str) and code in _BUSY_CODES else None


def _wd_get(url: str, params: dict, timeout: int) -> httpx.Response:
    """GET a Wikidata endpoint politely (REQUEST_DELAY between calls) and resiliently.

    query.wikidata.org rate-limits per IP and answers 429 (or 503) when a burst — e.g. a
    deep scrape's many SPARQL queries, or concurrent on-demand scrapes sharing one egress
    IP — exceeds its budget, and its fronting proxy intermittently returns 502/504 under
    load. On any of these (see `_RETRY_STATUS`) we wait per the `Retry-After` header (else
    an exponential backoff with jitter, capped) and retry up to `_MAX_RETRIES`, instead of
    failing the query. A request the network lost (`_RETRY_ERRORS`) is retried the same
    way, and so is one the action API answered with "not now" in the body (`_busy_code`),
    after `_BUSY_WAIT` at least. Any other status or error raises; the final transient
    status or lost request raises if retries run out, and the last busy answer is handed
    back as it is, for `_api_json` to raise."""
    delay = REQUEST_DELAY
    for attempt in range(_MAX_RETRIES + 1):
        time.sleep(delay)
        _pace.wait(REQUEST_DELAY)
        try:
            r = httpx.get(url, params=params, headers=HEADERS, timeout=timeout)
        except _RETRY_ERRORS as exc:
            if attempt >= _MAX_RETRIES:
                raise                         # exhausted → surface the lost request
            delay = min(2.0 ** attempt, _MAX_BACKOFF) + random.uniform(0, 0.5)
            log.warning("Wikidata request lost (%s: %s); backing off %.1fs (retry %d/%d)",
                        type(exc).__name__, exc, delay, attempt + 1, _MAX_RETRIES)
            continue
        if r.status_code not in _RETRY_STATUS:
            r.raise_for_status()
            busy = _busy_code(url, r)
            if busy is None or attempt >= _MAX_RETRIES:
                return r
            delay = max(_retry_after(r) or 0, _BUSY_WAIT, 2.0 ** attempt) + random.uniform(0, 0.5)
            log.warning("Wikidata is busy (%s); backing off %.1fs (retry %d/%d)",
                        busy, delay, attempt + 1, _MAX_RETRIES)
            continue
        if attempt >= _MAX_RETRIES:
            r.raise_for_status()          # exhausted → surface the transient error
        delay = _retry_after(r) or min(2.0 ** attempt, _MAX_BACKOFF) + random.uniform(0, 0.5)
        log.warning("Wikidata transient error (HTTP %s); backing off %.1fs (retry %d/%d)",
                    r.status_code, delay, attempt + 1, _MAX_RETRIES)
    raise RuntimeError("unreachable")     # pragma: no cover


class WikidataApiError(RuntimeError):
    """The action API (`w/api.php`) answered with an error body."""


def _api_json(r: httpx.Response) -> dict:
    """The body of an action-API answer — or WikidataApiError when it is an
    error. The action API reports a failure (`ratelimited`, `maxlag`,
    `internal_api_error_*`, …) as HTTP 200 with `{"error": {"code", "info"}}`
    and no result key, so `.get("search", [])` read it as "no hits". On the
    2026-10-28 rebuild the searches for Alibaba Group, Naspers and VeriSign
    came back empty and answered normally a day later; the run log said ok and
    the scrape wrote nothing. Raised, it is the source's error: run-all logs
    the row `failed` (#475). So is an answer cut at the API's 12.5 MB, which
    says so in a warning only and leaves out the items that did not fit."""
    body = r.json()
    err = body.get("error") if isinstance(body, dict) else None
    if err:
        if not isinstance(err, dict):
            err = {"info": err}
        raise WikidataApiError(f"Wikidata API error ({err.get('code') or 'unknown'}): {err.get('info') or ''}")
    if isinstance(body, dict) and "truncated" in str((body.get("warnings") or {}).get("result") or ""):
        raise WikidataApiError("Wikidata API error (truncated): the answer was cut at the API's size limit")
    return body


def search_entity(query: str, limit: int = 5) -> list:
    """Full-text search on Wikidata. Returns list of {id, label, description}."""
    r = _wd_get(WIKIDATA_API, {
        "action":   "wbsearchentities",
        "search":   query,
        "language": "en",
        "type":     "item",
        "limit":    limit,
        "format":   "json",
    }, timeout=10)
    return _api_json(r).get("search", [])


def search_by_statement(prop: str, value: str, limit: int = 5) -> list:
    """The items that state ``value`` for ``prop`` — a hard id, not a name:
    ``haswbstatement:P5531=0000072971`` is Wells Fargo whatever EDGAR calls it
    ("Wells Fargo & Company/Mn", which no label search finds). Returns
    ``[{"id": qid}]``, the shape `pick_candidate` takes."""
    r = _wd_get(WIKIDATA_API, {
        "action":   "query",
        "list":     "search",
        "srsearch": f"haswbstatement:{prop}={value}",
        "srlimit":  limit,
        "format":   "json",
    }, timeout=10)
    return [{"id": h["title"]} for h in _api_json(r).get("query", {}).get("search", [])
            if str(h.get("title", "")).startswith("Q")]


# ── Searching inside one country ──────────────────────────────────────────────
#
# `search_entity` above asks Wikidata for the best "Alphabet" in the world, and
# gets the one in Mountain View. Filtering that answer afterwards cannot find
# Alphabet Fuhrparkmanagement, the German company of that name — it is nowhere
# near the global top few. The country has to be part of the question.
#
# `haswbstatement:P17=Q183` does that: the search index is asked only for items
# whose country IS Germany. `inlabel:` keeps the text match on labels and aliases
# rather than descriptions, which otherwise drags in every item that merely
# mentions the word.
#
# The consequence, and it is deliberate: an item with no `P17` at all cannot be
# found this way. Asked for a company in Germany, "we do not know where this is"
# is not an answer.


def _fold(name: str) -> str:
    """A name reduced to what a comparison should care about: no accents, no
    legal suffix, lower case. 'Nestlé S.A.' and 'nestle' land in the same place."""
    from app.scraper.mapper import normalize_entity_name

    stripped = unicodedata.normalize("NFKD", name or "")
    ascii_only = "".join(c for c in stripped if not unicodedata.combining(c))
    return (normalize_entity_name(ascii_only) or ascii_only.strip().lower())


@lru_cache(maxsize=512)
def country_item(iso2: str) -> str | None:
    """The Wikidata item for an ISO-2 country code, e.g. 'DE' → 'Q183'.

    Looked up through P297 (ISO 3166-1 alpha-2) rather than hardcoded, and cached
    for the life of the process: it is the same handful of countries all day, and
    the answer does not change.
    """
    code = (iso2 or "").strip().upper()
    if len(code) != 2 or not code.isalpha():
        return None
    r = _wd_get(WIKIDATA_API, {
        "action": "query", "list": "search", "srsearch": f"haswbstatement:P297={code}",
        "srnamespace": 0, "srlimit": 1, "format": "json",
    }, timeout=10)
    hits = _api_json(r).get("query", {}).get("search", [])
    return hits[0]["title"] if hits else None


def country_code(place: str, code: str) -> str:
    """The pattern that gives the ISO-2 code (P297) of a country's item, whatever
    the rank of the statement. A code stands on one item: "NL" is in force on the
    Kingdom of the Netherlands and struck out on the Netherlands, the country
    every Dutch company and town states; "DK" is struck out on the Kingdom of
    Denmark, whose citizens Carlsberg's directors are: they had no nationality
    (findings item 476). Of the six codes struck out only "CS" is not read: it
    stands on Czechoslovakia and on Serbia and Montenegro."""
    return f'{place} p:P297/ps:P297 {code} . FILTER({code} != "CS")'


def item_evidence(qid: str) -> dict:
    """What an item states that tells whose it is: its countries (P17, as
    ISO-2 codes), its securities (P946) and its English names, as ``{"countries",
    "isins", "names"}``. Never written (the top of this file says why): asked
    only where the LEI an item states may be another company's
    (`register_pointer.described_company`)."""
    stated = "wikibase:rank ?rank . FILTER(?rank != wikibase:DeprecatedRank)"
    # a branch each for label and alias: "rdfs:label|skos:altLabel" alone in a
    # branch is an error of the query service (HTTP 500)
    r = _wd_get(SPARQL_URL, {"format": "json", "query": (
        f"SELECT ?country ?isin ?name WHERE {{ "
        f"{{ wd:{qid} p:P17 ?st . ?st ps:P17 ?place ; {stated} {country_code('?place', '?country')} }} UNION "
        f"{{ wd:{qid} p:P946 ?st . ?st ps:P946 ?isin ; {stated} }} UNION "
        f"{{ wd:{qid} rdfs:label ?name . FILTER(LANG(?name) = 'en') }} UNION "
        f"{{ wd:{qid} skos:altLabel ?name . FILTER(LANG(?name) = 'en') }} }}")}, timeout=30)
    rows = (r.json().get("results") or {}).get("bindings") or []
    return {key: {value for row in rows if (value := _v(row, field))}
            for key, field in (("countries", "country"), ("isins", "isin"), ("names", "name"))}


def _names_for(qids: list[str]) -> dict[str, list[str]]:
    """Every English name an item goes by — label first, then aliases — for up to
    50 items in one call.

    Aliases matter: a search for "DTAG" reaches Deutsche Telekom through one, and
    judging that hit on its label alone would throw it away.
    """
    if not qids:
        return {}
    r = _wd_get(WIKIDATA_API, {
        "action": "wbgetentities", "ids": "|".join(qids[:50]),
        "props": "labels|aliases", "languages": "en", "format": "json",
    }, timeout=15)
    out: dict[str, list[str]] = {}
    for qid, ent in (_api_json(r).get("entities") or {}).items():
        label = ((ent.get("labels") or {}).get("en") or {}).get("value") or ""
        aliases = [a.get("value", "") for a in ((ent.get("aliases") or {}).get("en") or [])]
        out[qid] = [n for n in [label, *aliases] if n]
    return out


def rank_by_name(candidates: list[dict], query: str) -> list[dict]:
    """Order candidates by how well the NAME matches: exact, starts-with, contains,
    then the search engine's own order — shorter names first within a tier.

    The country-restricted search ranks by text relevance across the whole item,
    so "barclays" in the United Kingdom comes back with the Premier League first:
    it was the Barclays Premier League for years and the alias is still there.
    Ranking on the label puts the bank back on top. Same shape as `_rank` in
    name_search.py, for the same reason.

    Names are compared folded — accents stripped, legal suffix dropped — so
    "Nestle" matches "Nestlé" exactly instead of losing to "Nestle Nido", and
    "Alphabet" matches "Alphabet Inc." exactly instead of merely starting it.
    """
    return sorted(candidates, key=lambda item: _sort_key(item, query))


def _sort_key(item: dict, query: str) -> tuple:
    """Best match over all names, then whether the LABEL is what matched, then the
    matched name's length, then the search engine's order.

    The label tiebreak earns its place on "Deutsche Telekom" in Germany: the
    cycling team Wikidata labels "T-Mobile" carries "Deutsche Telekom" as an alias
    — it raced under that name — so it ties the telco exactly and, being first in
    the search order, won. An item actually *called* what you typed beats one that
    merely answers to it.
    """
    tier, length = best_match(item, query)
    label_tier, _ = best_match({"names": [item.get("label") or ""]}, query)
    return (tier, label_tier, length, item.get("order", 0))


def name_tier(item: dict, query: str) -> int:
    """How well one of an item's names matches the query: 0 exact, 1 starts-with,
    2 contains, 3 not really. The best of its label and aliases."""
    return best_match(item, query)[0]


def best_match(item: dict, query: str) -> tuple[int, int]:
    """`(tier, length)` of the name that matches the query best.

    The length is of the *matching* name, not the label. Judging the match on an
    alias and then ranking on the label lets a short unrelated title win: an Azure
    cloud region labelled "westindia" carries "Microsoft Azure West India" as an
    alias, and a nine-character label beat the fifteen of "Microsoft India".
    """
    q = _fold(query)
    best = (3, 0)
    for name in item.get("names") or [item.get("label") or ""]:
        n = _fold(name)
        tier = 0 if n == q else 1 if n.startswith(q) else 2 if q in n else 3
        best = min(best, (tier, len(n)))
    return best


def search_entity_in_country(query: str, iso2: str, limit: int = 8) -> list:
    """Label search for `query`, restricted **at Wikidata** to items in `iso2`.

    Returns `[{id, label}]`, best first, or `[]` when that country has nothing by
    that name — which is a real answer, not a failure to look.
    """
    qid = country_item(iso2)
    if not qid:
        log.warning("Wikidata: no country item for %r — cannot restrict the search", iso2)
        return []
    r = _wd_get(WIKIDATA_API, {
        "action": "query", "list": "search",
        "srsearch": f'inlabel:"{query}" haswbstatement:P17={qid}',
        "srnamespace": 0, "srlimit": limit, "format": "json",
    }, timeout=15)
    ids = [h["title"] for h in _api_json(r).get("query", {}).get("search", [])]
    if not ids:
        return []
    names = _names_for(ids)
    candidates = [{"id": qid_, "names": names.get(qid_, []),
                   "label": (names.get(qid_) or [""])[0], "order": i}
                  for i, qid_ in enumerate(ids)]

    # The item has to actually be called what the user typed. Restricted to one
    # country the search reaches much deeper than a global one, so when a country
    # has no company by that name it starts offering whatever it does have:
    # "Alphabet" in France comes back with a breast-cancer trial whose acronym is
    # ALPHABET. Requiring the query to *begin* one of the item's names keeps
    # Alphabet Fuhrparkmanagement, Alphabet Brewing Company and Nestlé, and drops
    # that. Nothing left means nothing there — which is a true answer.
    named = [c for c in candidates if name_tier(c, query) <= 1]
    return rank_by_name(named, query)


#: Languages the label service may fall back through, in order of preference.
#:
#: `mul` is the one that matters and the one that is easy to miss. Wikidata added
#: it in 2024 for labels that are identical in every language — which is exactly
#: what a personal name is — so newer person items increasingly carry their label
#: ONLY in `mul` and have no `en` label at all. HashiCorp's CEO is one: labelled
#: in de and mul, not en.
#:
#: That matters because of how the label service fails. Asked for a language the
#: item does not have, it does not return nothing — it returns **the QID as the
#: label**. So `?ceoLabel` came back as the string "Q132983199" and was stored as
#: a person's name, which then also poisons search_text and name_normalized, so
#: the record cannot be found by the name it should have had.
#:
#: The rest of the chain covers registers we actually import from. It is not
#: exhaustive and cannot be — see `_label()` for the backstop.
_LABEL_LANGUAGES = "en,mul,de,fr,es,it,nl,pt,sv,da,fi,pl,[AUTO_LANGUAGE]"
_LABEL_SERVICE = (
    f'SERVICE wikibase:label {{ bd:serviceParam wikibase:language "{_LABEL_LANGUAGES}" }}')


def _newest_figure(qid: str, prop: str, figure: str) -> str:
    """SPARQL for a figure an item states once a year (its employees, its
    revenue), as at most one row: ``?{figure}``, the year it is of as
    ``?{figure}AsOf``, and ``?{figure}Currency`` for an amount of money.

    The newest statement, of several of one day the preferred one, then the
    larger. One that Wikidata has struck out is left out: Google's 187,000
    employees of 2022 are Alphabet's. So is one about a part of the company,
    as Unilever's employees in Germany. The unit is read with the amount:
    Samsung's 333,605.9 billion are won, and stood in the panel as dollars
    (findings item 477)."""
    return f"""
      {{ SELECT ?{figure} ?{figure}Currency ?{figure}AsOf WHERE {{
          wd:{qid} p:{prop} ?stated .
          ?stated wikibase:rank ?rank ; psv:{prop} ?value .
          ?value wikibase:quantityAmount ?{figure} ; wikibase:quantityUnit ?unit .
          FILTER(?rank != wikibase:DeprecatedRank && ?{figure} > 0)
          FILTER NOT EXISTS {{ ?stated pq:P518 ?part }}
          # ISO 4217 has a number for each currency beside its letters (203 for CZK)
          OPTIONAL {{ ?unit wdt:P498 ?{figure}Currency . FILTER(REGEX(?{figure}Currency, "^[A-Z]{{3}}$")) }}
          OPTIONAL {{ ?stated pq:P585 ?{figure}AsOf }}
          BIND(IF(?rank = wikibase:PreferredRank, 0, 1) AS ?order)
        }} ORDER BY DESC(?{figure}AsOf) ASC(?order) DESC(?{figure}) ASC(?{figure}Currency) LIMIT 1 }}"""


def figures_of(qid: str) -> list:
    """The figures an item states year by year, each its newest: a row for its
    employees (P1128), one for its revenue (P2139)."""
    query = f"""
    SELECT ?employees ?employeesAsOf ?revenue ?revenueCurrency ?revenueAsOf
    WHERE {{{_newest_figure(qid, "P1128", "employees")}
      UNION{_newest_figure(qid, "P2139", "revenue")}
    }}
    """
    return _wd_get(SPARQL_URL, {"query": query, "format": "json"}, timeout=30).json()["results"]["bindings"]


def _sparql(qid: str) -> list:
    """
    Run the targeted SPARQL queries for a QID and return their combined
    result rows.

    A single query joining every multi-valued property (aliases × instances ×
    subsidiaries × people × owners) is a cartesian product
    that explodes for large companies — Unilever produced a 140 MB response.
    Splitting by concern keeps each query bounded; _aggregate reads fields
    per-row, so the combined rows aggregate correctly.
    """
    # 1. Core: identity, aliases, instances, hard ids.
    core = f"""
    SELECT ?itemLabel ?itemDescription ?altLabel ?instance
           ?founded ?dissolved ?dissolvedP
           ?lei ?cik ?website ?logo ?depiction
    WHERE {{
      BIND(wd:{qid} AS ?item)
      OPTIONAL {{ ?item skos:altLabel ?altLabel . FILTER(LANG(?altLabel) = "en") }}
      OPTIONAL {{ ?item wdt:P31 ?instance }}
      # Hard external identifiers — the bridge to the register-sourced nodes.
      # A GLEIF entity and its Wikidata counterpart otherwise share nothing a
      # merge can key on: GLEIF supplies lei_id, Wikidata supplies wikidata_id,
      # and the dedup only calls a group definitive when two members carry the
      # SAME id. SEC's own LEI field is null for most operating companies
      # (Microsoft included), so Wikidata's P1278 is the bridge that exists.
      OPTIONAL {{ ?item wdt:P1278 ?lei }}
      OPTIONAL {{ ?item wdt:P5531 ?cik }}
      # P856 = official website. NOT single-valued in practice — Apple carries
      # 100+ regional storefronts at equal rank, which multiplied core rows
      # (the P1128 hazard) and made the picked URL arbitrary (apple.com/za).
      # The uncorrelated subselect returns AT MOST ONE row: preferred rank
      # first, then the shortest URL, which is the root domain in every
      # multi-storefront case seen.
      OPTIONAL {{
        {{ SELECT ?website WHERE {{
            wd:{qid} p:P856 ?wsStmt .
            ?wsStmt ps:P856 ?website ; wikibase:rank ?wsRank .
            FILTER(?wsRank != wikibase:DeprecatedRank)
            BIND(IF(?wsRank = wikibase:PreferredRank, 0, 1) AS ?wsOrd)
          }} ORDER BY ASC(?wsOrd) ASC(STRLEN(STR(?website))) LIMIT 1 }}
      }}
      # P154 = logo, P18 = image (the depiction fallback for logo-less
      # companies). CommonsMedia values are multi-valued like P856 — Tesla
      # carries four logos — so the same at-most-one-row subselect shape,
      # preferred rank first, then a stable name tiebreak.
      OPTIONAL {{
        {{ SELECT ?logo WHERE {{
            wd:{qid} p:P154 ?lgStmt .
            ?lgStmt ps:P154 ?logo ; wikibase:rank ?lgRank .
            FILTER(?lgRank != wikibase:DeprecatedRank)
            BIND(IF(?lgRank = wikibase:PreferredRank, 0, 1) AS ?lgOrd)
          }} ORDER BY ASC(?lgOrd) ASC(STR(?logo)) LIMIT 1 }}
      }}
      OPTIONAL {{
        {{ SELECT ?depiction WHERE {{
            wd:{qid} p:P18 ?dpStmt .
            ?dpStmt ps:P18 ?depiction ; wikibase:rank ?dpRank .
            FILTER(?dpRank != wikibase:DeprecatedRank)
            BIND(IF(?dpRank = wikibase:PreferredRank, 0, 1) AS ?dpOrd)
          }} ORDER BY ASC(?dpOrd) ASC(STR(?depiction)) LIMIT 1 }}
      }}
      OPTIONAL {{ ?item wdt:P571 ?founded }}
      OPTIONAL {{ ?item p:P576/psv:P576 ?dissolvedV .
                  ?dissolvedV wikibase:timeValue ?dissolved .
                  OPTIONAL {{ ?dissolvedV wikibase:timePrecision ?dissolvedP }} }}
      {_LABEL_SERVICE}
    }}
    """
    # 2. People: CEO / founder / chair / board — UNION so one person per row.
    people = f"""
    SELECT ?ceo ?ceoLabel ?ceoDescription ?ceoNationalityCode ?ceoStart ?ceoEnd ?ceoStartP ?ceoEndP
           ?founder ?founderLabel ?founderStart ?founderEnd ?founderStartP ?founderEndP
           ?chair ?chairLabel ?chairStart ?chairEnd ?chairStartP ?chairEndP
           ?board ?boardLabel ?boardStart ?boardEnd ?boardStartP ?boardEndP
    WHERE {{
      BIND(wd:{qid} AS ?item)
      {{
        ?item p:P169 ?ceoStmt . ?ceoStmt ps:P169 ?ceo .
        OPTIONAL {{ ?ceoStmt pq:P580 ?ceoStart }}
               OPTIONAL {{ ?ceoStmt pqv:P580/wikibase:timePrecision ?ceoStartP }}
        OPTIONAL {{ ?ceoStmt pq:P582 ?ceoEnd }}
               OPTIONAL {{ ?ceoStmt pqv:P582/wikibase:timePrecision ?ceoEndP }}
        OPTIONAL {{ ?ceo wdt:P27 ?ceoNationality . {country_code('?ceoNationality', '?ceoNationalityCode')} }}
        OPTIONAL {{ ?ceo schema:description ?ceoDescription . FILTER(LANG(?ceoDescription) = "en") }}
      }}
      UNION {{ ?item p:P112 ?founderStmt . ?founderStmt ps:P112 ?founder .
               OPTIONAL {{ ?founderStmt pq:P580 ?founderStart }}
               OPTIONAL {{ ?founderStmt pqv:P580/wikibase:timePrecision ?founderStartP }}
               OPTIONAL {{ ?founderStmt pq:P582 ?founderEnd }}
               OPTIONAL {{ ?founderStmt pqv:P582/wikibase:timePrecision ?founderEndP }} }}
      UNION {{ ?item p:P488 ?chairStmt . ?chairStmt ps:P488 ?chair .
               OPTIONAL {{ ?chairStmt pq:P580 ?chairStart }}
               OPTIONAL {{ ?chairStmt pqv:P580/wikibase:timePrecision ?chairStartP }}
               OPTIONAL {{ ?chairStmt pq:P582 ?chairEnd }}
               OPTIONAL {{ ?chairStmt pqv:P582/wikibase:timePrecision ?chairEndP }} }}
      UNION {{ ?item p:P3320 ?boardStmt . ?boardStmt ps:P3320 ?board .
               OPTIONAL {{ ?boardStmt pq:P580 ?boardStart }}
               OPTIONAL {{ ?boardStmt pqv:P580/wikibase:timePrecision ?boardStartP }}
               OPTIONAL {{ ?boardStmt pq:P582 ?boardEnd }}
               OPTIONAL {{ ?boardStmt pqv:P582/wikibase:timePrecision ?boardEndP }} }}
      {_LABEL_SERVICE}
    }}
    """
    # 3. Relations: subsidiaries, parent, owners, succession (replaced-by / replaces).
    relations = f"""
    SELECT ?subsidiary ?subsidiaryLabel ?subsidiaryInstance ?subsidiaryLei ?subsidiaryCik ?parent
           ?subsidiaryStart ?subsidiaryStartP ?subsidiaryEnd ?subsidiaryEndP
           ?owner ?ownerLabel ?ownerInstance ?ownerLei ?ownerCik
           ?ownerStart ?ownerStartP ?ownerEnd ?ownerEndP
           ?successor ?successorLabel ?successorDate ?successorLei ?successorCik
           ?predecessor ?predecessorLabel ?predecessorDate ?predecessorLei ?predecessorCik
    WHERE {{
      BIND(wd:{qid} AS ?item)
      # Per-related-item hard ids (P1278 LEI / P5531 CIK): the node-hygiene rule
      # skips creating a related COMPANY that carries neither and does not
      # already exist, so these are what let an identified subsidiary still flow.
      # Statements, not truthy values: their start/end qualifiers (P580/P582)
      # are what time travel needs, and an ENDED statement is history even
      # where it is not the best rank (a former owner beside a preferred
      # current one). An open, non-best one is left out, as `wdt:` did.
      OPTIONAL {{ ?item p:P355 ?subStmt . ?subStmt ps:P355 ?subsidiary .
                  FILTER NOT EXISTS {{ ?subStmt wikibase:rank wikibase:DeprecatedRank }}
                  FILTER (EXISTS {{ ?subStmt a wikibase:BestRank }} || EXISTS {{ ?subStmt pq:P582 ?subEndAny }})
                  OPTIONAL {{ ?subStmt pq:P580 ?subsidiaryStart }}
                  OPTIONAL {{ ?subStmt pqv:P580/wikibase:timePrecision ?subsidiaryStartP }}
                  OPTIONAL {{ ?subStmt pq:P582 ?subsidiaryEnd }}
                  OPTIONAL {{ ?subStmt pqv:P582/wikibase:timePrecision ?subsidiaryEndP }}
                  OPTIONAL {{ ?subsidiary wdt:P31 ?subsidiaryInstance }}
                  OPTIONAL {{ ?subsidiary wdt:P1278 ?subsidiaryLei }}
                  OPTIONAL {{ ?subsidiary wdt:P5531 ?subsidiaryCik }} }}
      OPTIONAL {{ ?item wdt:P749 ?parent }}
      OPTIONAL {{ ?item p:P127 ?ownStmt . ?ownStmt ps:P127 ?owner .
                  FILTER NOT EXISTS {{ ?ownStmt wikibase:rank wikibase:DeprecatedRank }}
                  FILTER (EXISTS {{ ?ownStmt a wikibase:BestRank }} || EXISTS {{ ?ownStmt pq:P582 ?ownEndAny }})
                  OPTIONAL {{ ?ownStmt pq:P580 ?ownerStart }}
                  OPTIONAL {{ ?ownStmt pqv:P580/wikibase:timePrecision ?ownerStartP }}
                  OPTIONAL {{ ?ownStmt pq:P582 ?ownerEnd }}
                  OPTIONAL {{ ?ownStmt pqv:P582/wikibase:timePrecision ?ownerEndP }}
                  OPTIONAL {{ ?owner wdt:P31 ?ownerInstance }}
                  OPTIONAL {{ ?owner wdt:P1278 ?ownerLei }}
                  OPTIONAL {{ ?owner wdt:P5531 ?ownerCik }} }}
      # Succession — read the full statement so the P585 point-in-time qualifier
      # (when the rename/merger took effect) can be attached to the edge.
      OPTIONAL {{ ?item p:P1366 ?succStmt . ?succStmt ps:P1366 ?successor .   # replaced by (this → successor)
                  OPTIONAL {{ ?succStmt pq:P585 ?successorDate }}
                  OPTIONAL {{ ?successor wdt:P1278 ?successorLei }}
                  OPTIONAL {{ ?successor wdt:P5531 ?successorCik }} }}
      OPTIONAL {{ ?item p:P1365 ?predStmt . ?predStmt ps:P1365 ?predecessor . # replaces (predecessor → this)
                  OPTIONAL {{ ?predStmt pq:P585 ?predecessorDate }}
                  OPTIONAL {{ ?predecessor wdt:P1278 ?predecessorLei }}
                  OPTIONAL {{ ?predecessor wdt:P5531 ?predecessorCik }} }}
      {_LABEL_SERVICE}
    }}
    """
    rows: list = []
    # core/people/relations are essential — a failure there fails the scrape.
    for query in (core, people, relations):
        r = _wd_get(SPARQL_URL, {"query": query, "format": "json"}, timeout=30)
        rows.extend(r.json()["results"]["bindings"])
    # 4. The figures have a query of their own, so that the yearly statements
    # don't multiply the core query's rows. They are supplementary: a flaky 4th
    # request must NOT abort the whole company scrape — just skip them on error.
    try:
        rows.extend(figures_of(qid))
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        log.warning("Wikidata's figures query failed for %s (skipping employees and revenue): %s", qid, exc)
    return rows



# ── Scraping a person ─────────────────────────────────────────────────────────
#
# The company scrape reads a company and finds its people. This is the other
# direction: a person, and the companies they run, founded or own. Wikidata models
# it only from the company side (P169 CEO, P112 founder, P488 chairperson, P3320
# board member, P127 owner), so the query is a reverse lookup — every item that
# points at this person through one of those.

#: Marks the one link that is ownership rather than a job. The caller turns it
#: into an OWNS edge; everything else becomes HAS_ROLE.
OWNER_ROLE = "owner"

#: Wikidata property -> the role name this graph stores.
#:
#: Taken from `RoleType` rather than written out. The first version spelled one of
#: them "Board member", the company-side scrape writes "Board Member", and the two
#: strings are two different edges — which is exactly how a person ended up listed
#: twice on the same board.
PERSON_LINK_PROPS = {
    "P169": RoleType.ceo.value,
    "P112": RoleType.founder.value,
    "P488": RoleType.chairman.value,
    "P3320": RoleType.board_member.value,
    "P127": OWNER_ROLE,
}

#: Signals that an item is an actual company rather than something a person
#: merely "founded". Wikidata's founder property is used loosely: Larry Page is
#: recorded as founder of Googleplex (a building), Google Summer of Code (a
#: programme) and Google Photos (software), and Elon Musk of a school, a
#: political party, a supercomputer, his own Tesla Roadster and an aeroplane.
#: A legal form, an industry, an LEI or a stock listing is something none of
#: those has and every real company does.
COMPANY_SIGNAL_PROPS = ("P1454", "P452", "P1278", "P414")


def looks_like_a_company(instances: list[str], signal_count: int) -> bool:
    """Whether a person's link target belongs in an ownership graph.

    A recognised organisation type, or any of the company signals above. Both
    are needed: the type table is 24 QIDs and misses "limited liability company"
    (H211, LLC), while signals alone would miss a company with a sparse item.
    """
    from app.scraper.mapper import INSTANCE_TYPE_MAP

    return bool(signal_count) or any(i in INSTANCE_TYPE_MAP for i in instances)



def classify_candidates(qids: list[str]) -> dict[str, dict]:
    """For each candidate: what it is an instance of, whether it is a human, and
    how many company signals it carries — in one query.

    Needed because a name is not a kind. Searching "Steve Jobs" returns the 2015
    film first, the book second and the man third; searching "Larry Page" returns
    the man first and a British singer second. Whichever path is asking has to
    pick its own kind out of that list rather than trust the ranking.
    """
    if not qids:
        return {}
    values = " ".join(f"wd:{q}" for q in qids)
    signals = "\n".join(f"      OPTIONAL {{ ?item wdt:{p} ?sig{i} }}"
                         for i, p in enumerate(COMPANY_SIGNAL_PROPS))
    counts = " ".join(f"(COUNT(DISTINCT ?sig{i}) AS ?n{i})" for i in range(len(COMPANY_SIGNAL_PROPS)))
    query = f"""
    SELECT ?item (GROUP_CONCAT(DISTINCT ?inst; separator="|") AS ?instances) {counts} WHERE {{
      VALUES ?item {{ {values} }}
      OPTIONAL {{ ?item wdt:P31 ?i . BIND(STRAFTER(STR(?i), "entity/") AS ?inst) }}
{signals}
    }} GROUP BY ?item
    """
    r = _wd_get(SPARQL_URL, {"query": query, "format": "json"}, timeout=45)
    out: dict[str, dict] = {}
    for row in r.json()["results"]["bindings"]:
        qid = _qid(_v(row, "item"))
        instances = [i for i in (_v(row, "instances") or "").split("|") if i]
        signal_count = sum(int(_v(row, f"n{i}") or 0) for i in range(len(COMPANY_SIGNAL_PROPS)))
        out[qid] = {
            "instances": instances,
            "is_human": "Q5" in instances,
            "is_company": looks_like_a_company(instances, signal_count),
        }
    return out


def pick_candidate(results: list, kind: str) -> str | None:
    """The first search hit that is the kind being asked for.

    `kind` is "company" or "person". Returns None when none of them is — which is
    a real answer: "Steve Jobs" has no company by that name, and inventing one
    from the film is how a Danny Boyle picture ended up in an ownership graph.
    """
    qids = [r["id"] for r in results][:5]
    if not qids:
        return None
    facts = classify_candidates(qids)
    want = "is_human" if kind == "person" else "is_company"
    for qid in qids:
        if facts.get(qid, {}).get(want):
            return qid
    return None

def fetch_person_details_for(qid: str) -> dict | None:
    """Everything needed to write one person: their name and description, plus the
    dates, birthplace, nationalities and aliases `_fetch_person_details` collects.

    Returns None when the item is not a human. `is_human` is left None by the
    detail query when the item states no P31 at all, and that counts as "not
    confirmed" here — writing an unconfirmed item as a Person is how a company
    ends up in the person shape, which is the mirror of the bug this whole path
    exists to fix.
    """
    detail = dict(_fetch_person_details({qid}).get(qid) or {})
    if detail.get("is_human") is not True:
        return None

    # Ask for `mul` as well as `en`, and it is not a nicety: Wikidata added `mul`
    # in 2024 for labels identical in every language — which is exactly what a
    # personal name is — and newer or edited person items increasingly carry
    # their label ONLY there. Steve Jobs is one. Asking for English alone
    # returned nothing and made him look like not-a-person.
    langs = "en|mul|de|fr|es|it|nl|pt|sv|da|fi|pl"
    r = _wd_get(WIKIDATA_API, {
        "action": "wbgetentities", "ids": qid, "props": "labels|descriptions",
        "languages": langs, "languagefallback": 1, "format": "json",
    }, timeout=15)
    ent = (_api_json(r).get("entities") or {}).get(qid) or {}

    def _first(block: dict) -> str:
        for lang in langs.split("|"):
            value = (block or {}).get(lang, {}).get("value")
            if value:
                return value
        return ""

    detail["full_name"] = _first(ent.get("labels") or {})
    detail["description"] = _first(ent.get("descriptions") or {})
    # A missing label does not make somebody not a person. `is_human` decides
    # that; the caller has the name from the search hit and falls back to it.
    return detail


def fetch_person_companies(qid: str, limit: int = 60) -> list[dict]:
    """The companies a person leads, founded or owns, in one query.

    Returns `[{qid, name, roles, instances, is_company}]`. Aggregated
    with GROUP_CONCAT so a company with three roles and four P31s is one row
    rather than twelve, and without `P31/P279*` subclass traversal, which is what
    makes WDQS time out (see `search_entity_in_country` for the same lesson).
    """
    values = " ".join(f'(wdt:{p} "{r}")' for p, r in PERSON_LINK_PROPS.items())
    optionals = "\n".join(
        f"  OPTIONAL {{ ?company wdt:{p} ?sig{i} }}" for i, p in enumerate(COMPANY_SIGNAL_PROPS))
    counts = " ".join(f"(COUNT(DISTINCT ?sig{i}) AS ?n{i})" for i in range(len(COMPANY_SIGNAL_PROPS)))
    query = f"""
    SELECT ?company ?companyLabel
           (GROUP_CONCAT(DISTINCT ?role; separator="|") AS ?roles)
           (GROUP_CONCAT(DISTINCT ?inst; separator="|") AS ?instances)
           {counts} WHERE {{
      VALUES (?prop ?role) {{ {values} }}
      ?company ?prop wd:{qid} .
      OPTIONAL {{ ?company wdt:P31 ?i . BIND(STRAFTER(STR(?i), "entity/") AS ?inst) }}
{optionals}
      {_LABEL_SERVICE}
    }} GROUP BY ?company ?companyLabel LIMIT {int(limit)}
    """
    r = _wd_get(SPARQL_URL, {"query": query, "format": "json"}, timeout=60)
    out = []
    for row in r.json()["results"]["bindings"]:
        target = row["company"]["value"].rsplit("/", 1)[-1]
        name = _v(row, "companyLabel")
        if not name or name == target:          # label service fell back to the QID
            continue
        instances = [i for i in (_v(row, "instances") or "").split("|") if i]
        signals = sum(int(_v(row, f"n{i}") or 0) for i in range(len(COMPANY_SIGNAL_PROPS)))
        out.append({
            "qid": target,
            "name": name,
            "roles": [r_ for r_ in (_v(row, "roles") or "").split("|") if r_],
            "instances": instances,
            "is_company": looks_like_a_company(instances, signals),
        })
    return out

def _one_birth_country(codes: str | None, place: str | None) -> str | None:
    """The birthplace's country code — only when there is exactly one, and
    only beside a place name to qualify.

    A place in a disputed or shared territory states several countries
    (Jerusalem: IL and PS); picking one would take a side, so none is said.
    A person with two birthplaces (two P19 values) whose countries differ is
    the same: unknown. No place name, nothing to qualify.
    """
    found = sorted({c.strip().upper() for c in (codes or "").split("|") if c.strip()})
    return found[0] if place and len(found) == 1 else None


def _portrait(files: str | None, names: list[str]) -> str | None:
    """Of the pictures an item states, all of one rank, the one whose file is
    named after the person, of several the first by its name: the same one
    each time. William Lever's are "William Hesketh Lever, 1st Viscount
    Leverhulme" and a page of "The mirrors of Downing street"."""
    named = set(fold(" ".join(names)).split())
    return min((f for f in (files or "").split("|") if f), default=None,
               key=lambda f: (-len(named & set(re.split(r"\W+", fold(unquote(f))))), f))


def _life_date(row: dict, key: str) -> str | None:
    """A birth or death date as precisely as Wikidata states it (`_date`): 69 of
    dev's 347 birth dates are a year alone, which Wikidata writes as its
    1 January, and stood as a birthday (findings item 372). A decade or a
    century is no date: "20th century", written 2000-01-01, made Lynn
    Elsenhans a child of the year 2000."""
    return None if int(_v(row, f"{key}P") or 11) < 9 else _date(row, key)


def _fuller_date(a: str | None, b: str | None) -> str | None:
    """Of the dates an item states for one event, all of the same rank, the one
    that says more — Neal Mohan's 1972-07-14 and not "1973" —, of two that say
    as much the later one: always the same answer, and what an age or a life's
    end can at least be held to."""
    return max(filter(None, (a, b)), key=lambda d: (-d.count("-00"), d), default=None)


def _fetch_person_details(qids: set[str]) -> dict[str, dict]:
    """
    Fetch per-person detail — date of birth (P569) / death (P570), place of birth
    (P19), nationalities (P27), aliases ("also known as"), the portrait (P18,
    as the direct Commons thumbnail `Entity.logo_url` uses, so `/media/person/…`
    resolves it the same way) and the English Wikipedia article (the sitelink —
    the panel's link, and the media endpoint's fallback for a portrait when the
    item has no P18) — for a set of Wikidata person QIDs in ONE query.

    GROUP_CONCAT collapses the multi-valued nationality/alias props into a single
    row per person, so the response can't blow up combinatorially. (Joining many
    multi-valued props for a company in a single query is exactly what exploded
    the Unilever scrape — person detail is kept split out and pre-aggregated.)

    Of several values of one rank none is picked at random, which made a person
    another one after each rebuild: every birthplace is named, as nobody can say
    which is right, and the portrait is chosen by a rule (`_portrait`).
    """
    if not qids:
        return {}
    values = " ".join(f"wd:{q}" for q in sorted(qids))
    query = f"""
    SELECT ?person ?birth ?birthP ?death ?deathP
           (GROUP_CONCAT(DISTINCT ?bpLabel; separator="|") AS ?birthPlaces)
           (GROUP_CONCAT(DISTINCT ?bpCountry; separator="|") AS ?birthCountries)
           (GROUP_CONCAT(DISTINCT STR(?img); separator="|") AS ?images)
           (SAMPLE(?article) AS ?wikipedia)          # an item has one, and one English label
           (SAMPLE(?label) AS ?name)
           (GROUP_CONCAT(DISTINCT ?natCode;  separator="|") AS ?nats)
           (GROUP_CONCAT(DISTINCT ?alias;    separator="|") AS ?aliases)
           (GROUP_CONCAT(DISTINCT ?instance; separator="|") AS ?instances)
    WHERE {{
      VALUES ?person {{ {values} }}
      # What wdt: gives — the statements of the best rank — with their precision
      OPTIONAL {{ ?person p:P569 ?birthS . ?birthS a wikibase:BestRank ; psv:P569 ?birthV .
                  ?birthV wikibase:timeValue ?birth ; wikibase:timePrecision ?birthP }}
      OPTIONAL {{ ?person p:P570 ?deathS . ?deathS a wikibase:BestRank ; psv:P570 ?deathV .
                  ?deathV wikibase:timeValue ?death ; wikibase:timePrecision ?deathP }}
      OPTIONAL {{ ?person wdt:P19 ?bp . ?bp rdfs:label ?bpLabel . FILTER(LANG(?bpLabel) = "en") }}
      # The birthplace's country (P17, best rank = today's) as its ISO code, so
      # the panel can say "Rio de Janeiro, Brazil". Not for a place that IS a
      # country (it has a P297 of its own): "Germany, Germany" says nothing.
      OPTIONAL {{ ?person wdt:P19 ?bpc . ?bpc wdt:P17 ?bpcc . {country_code('?bpcc', '?bpCountry')}
                  FILTER NOT EXISTS {{ ?bpc p:P297 ?own }} }}
      OPTIONAL {{ ?person wdt:P18 ?img }}
      OPTIONAL {{ ?article schema:about ?person ; schema:isPartOf <https://en.wikipedia.org/> }}
      OPTIONAL {{ ?person wdt:P27 ?nat . {country_code('?nat', '?natCode')} }}
      OPTIONAL {{ ?person skos:altLabel ?alias . FILTER(LANG(?alias) = "en") }}
      OPTIONAL {{ ?person rdfs:label ?label . FILTER(LANG(?label) = "en") }}
      OPTIONAL {{ ?person wdt:P31 ?instance }}
    }}
    GROUP BY ?person ?birth ?birthP ?death ?deathP
    """
    r = _wd_get(SPARQL_URL, {"query": query, "format": "json"}, timeout=30)
    details: dict[str, dict] = {}
    for row in r.json()["results"]["bindings"]:
        pqid = _qid(_v(row, "person"))
        if not pqid:
            continue
        born, died = _life_date(row, "birth"), _life_date(row, "death")
        if seen := details.get(pqid):          # a row per date, where an item states several
            seen["birth_date"] = _fuller_date(seen["birth_date"], born)
            seen["death_date"] = _fuller_date(seen["death_date"], died)
            continue
        nats      = [c for c in (_v(row, "nats")    or "").split("|") if c]
        aliases   = [a for a in (_v(row, "aliases") or "").split("|") if a]
        places    = " / ".join(sorted(p for p in (_v(row, "birthPlaces") or "").split("|") if p))
        instances = [_qid(u) for u in (_v(row, "instances") or "").split("|") if u]
        # Humans are instance-of Q5. If P31 is present but lacks Q5, it's an org
        # wrongly listed in a person slot (e.g. a company as a subsidiary's
        # "founder") — flag it so the runner won't create a Person node. Unknown
        # (no P31 returned) stays None → treated as a person.
        is_human = ("Q5" in instances) if instances else None
        details[pqid] = {
            "birth_date":    born,
            "death_date":    died,
            "birth_place":   places or None,
            "birth_country": _one_birth_country(_v(row, "birthCountries"), places),
            "image_url":     commons_thumb_url(_portrait(_v(row, "images"), [_v(row, "name") or "", *aliases])),
            "wikipedia_url": normalize_url(_v(row, "wikipedia")),
            "nationalities": nats,
            "aliases":       aliases,
            "is_human":      is_human,
        }
    return details


def fetch_company_data(qid: str) -> dict | None:
    """
    Fetch a company's data from Wikidata: identity, hard ids, subsidiaries,
    parent, owners, and key people. Returns a structured
    dict or None if no results.
    """
    data = _aggregate(qid, _sparql(qid))
    if not data:
        return None

    # Enrich the people (CEOs, founders/chair/board, person-owners) with birth /
    # death date, nationalities and aliases in one further bounded query.
    person_qids = {p["qid"] for p in data["ceos"]     if p.get("qid")}
    person_qids |= {p["qid"] for p in data["officers"] if p.get("qid")}
    person_qids |= {o["qid"] for o in data["owners"]
                    if o.get("qid") and "Q5" in o.get("instances", [])}
    details = _fetch_person_details(person_qids)
    if details:
        for group in (data["ceos"], data["officers"], data["owners"]):
            for person in group:
                if extra := details.get(person.get("qid")):
                    person.update(extra)
    return data


def _v(row: dict, key: str) -> str | None:
    return row.get(key, {}).get("value")


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _date(row: dict, key: str) -> str | None:
    """A time qualifier as YYYY-MM-DD, or None when it is not one.

    Wikidata's "unknown value" is a blank node, which SPARQL returns as
    `http://www.wikidata.org/.well-known/genid/…` — cut to ten characters that
    became the start date "http://www" on Jeff Weiner's LinkedIn seat.

    Precision kept: Wikidata stores a year-only date as January 1st, and that
    day is not the source's. With the companion ``{key}P`` precision
    (``wikibase:timePrecision``: 9 year, 10 month, 11 day) a year is written
    ``YYYY-00-00`` and a month ``YYYY-MM-00`` — the partial form PSC dates
    already use, which sorts where it belongs. No precision given: as before.
    """
    raw = (_v(row, key) or "")[:10]
    if not _ISO_DAY.fullmatch(raw):
        return None
    precision = _v(row, f"{key}P")
    if precision == "9":
        return raw[:4] + "-00-00"
    if precision == "10":
        return raw[:7] + "-00"
    return raw


def _add_period(rel: dict, since: str | None, until: str | None) -> None:
    """Fold one statement's period into a related company's: the EARLIEST
    start any statement gives, and ended only when every statement has (one
    open statement keeps the relationship current). Rows repeat a statement
    once per instance/label combination, which changes nothing here."""
    if since and (rel.get("since") is None or since < rel["since"]):
        rel["since"] = since
    if "_open" not in rel:
        rel["_open"], rel["until"] = False, None
    if until is None:
        rel["_open"], rel["until"] = True, None
    elif not rel["_open"] and (rel["until"] is None or until > rel["until"]):
        rel["until"] = until


#: A bare Q-number, which is what the label service returns when it has no label
#: in any requested language.
_BARE_QID = re.compile(r"^Q\d+$")


def _label(row: dict, key: str) -> str | None:
    """A label from a SPARQL row, or None if Wikidata had none to give.

    The backstop behind `_LABEL_LANGUAGES`. No fallback chain can be complete —
    LINKEDIN FRANCE SAS is labelled only in French, and something will always be
    labelled only in Czech — so rather than widening the list forever, refuse the
    QID itself as a name.

    Callers already skip records with no label, which is the right outcome: an
    officer we cannot name is better left out than recorded as "Q132983199". A
    fake name is worse than a gap, because it looks like data.
    """
    value = _v(row, key)
    return None if value and _BARE_QID.match(value) else value


def _qid(uri: str | None) -> str | None:
    """Extract Q-id from a Wikidata entity URI."""
    if not uri:
        return None
    return uri.rstrip("/").split("/")[-1]


def normalize_lei(raw: str | None) -> str | None:
    """An ISO 17442 LEI (20 alphanumerics, upper case), or None if it isn't one.

    Wikidata is crowd-edited, so P1278 occasionally holds a truncated code or a
    stray note. A malformed value is worse than no value here: `lei_id` is a
    merge key, and a wrong one would fold two unrelated companies together.
    """
    if not raw:
        return None
    lei = raw.strip().upper()
    return lei if len(lei) == 20 and lei.isalnum() else None


def commons_thumb_url(value: str | None, width: int = 250) -> str | None:
    """A Commons media value → a DIRECT upload.wikimedia.org thumbnail URL.

    Special:FilePath now redirects to thumb.wikimedia.org with tracking
    parameters, and that hop is blocked or broken on some networks (every
    company logo rendered as a broken image on mobile, 2026-09-02, while
    person photos — direct upload URLs from the Wikipedia REST API — loaded
    fine). The direct URL needs no redirect: the shard is the first two hex
    digits of the MD5 of the underscored filename, and SVGs get a rendered
    .png suffix. Width must be one of Wikimedia's thumbnail buckets — 250 is
    the smallest, anything off-bucket is a 400 since 2026.

    Accepts either a bare filename ("Tesla Motors.svg") or the FilePath IRI
    SPARQL returns for CommonsMedia values.
    """
    if not value:
        return None
    name = value.rsplit("/", 1)[-1] if "//" in value else value
    name = unquote(name).strip().replace(" ", "_")
    if not name:
        return None
    shard = hashlib.md5(name.encode()).hexdigest()  # noqa: S324 - Commons' own path scheme, not security
    quoted = quote(name)
    suffix = ".png" if name.lower().endswith((".svg", ".tif", ".tiff")) else ""
    return (f"https://upload.wikimedia.org/wikipedia/commons/thumb/"
            f"{shard[0]}/{shard[:2]}/{quoted}/{width}px-{quoted}{suffix}")


def normalize_url(raw: str | None) -> str | None:
    """A displayable http(s) URL, or None — crowd-edited values get no trust.

    Same reasoning as the id normalisers above: a wrong value is worse than
    none. Here the failure mode is sharper still — this string becomes an <a
    href> in the panel, so anything that is not plainly http/https (a
    javascript: URI, a bare host, stray markup) is rejected rather than
    repaired. Guessing a scheme would assert something the source did not say.
    """
    if not raw:
        return None
    url = raw.strip()
    if url.lower().startswith(("http://", "https://")) and " " not in url:
        return url
    return None


from app.scraper.mapper import normalize_cik  # noqa: E402,F401 — moved to the mapper (2026-10-26); kept for callers


def _add_ids(entry: dict, lei_raw: str | None, cik_raw: str | None) -> None:
    """Collect every LEI and CIK an item states, not just the first. An item
    is an organisation and can state several legal entities' ids — Google two
    CIKs, Barclays and Unilever two LEIs — and the writer tests a node's own id
    against all of them (`register_pointer.contradiction`); `lei` / `sec_cik`
    keep the first, the pointer the runner follows."""
    for key, single, value in (("leis", "lei", normalize_lei(lei_raw)),
                               ("sec_ciks", "sec_cik", normalize_cik(cik_raw))):
        if value and value not in entry.setdefault(key, []):
            entry[key].append(value)
            if entry.get(single) is None:
                entry[single] = value


def _add_figure(result: dict, row: dict, figure: str, number: type) -> bool:
    """The figure a row of `_newest_figure` states, and the year it is of.
    Whether the row gave it: its currency is then the figure's too."""
    if result[figure] is not None or not (raw := _v(row, figure)):
        return False
    try:
        result[figure] = number(float(raw))
    except (ValueError, TypeError):
        return False
    year = (_v(row, f"{figure}AsOf") or "")[:4]
    result[f"{figure}_as_of"] = int(year) if year.isdigit() else None
    return True


def _aggregate(qid: str, rows: list) -> dict | None:
    if not rows:
        return None

    result = {
        "qid":         qid,
        "name":        None,
        "description": None,
        "aliases":     set(),
        "instances":   set(),
        "founded":     None,
        "dissolved_on": None,  # P576 — the day the entity ceased, at the statement's precision
        "lei":         None,   # P1278 — a pointer to the GLEIF record (register_pointer)
        "sec_cik":     None,   # P5531 — a pointer to the EDGAR filer
        "leis":        [],     # every P1278 the item states
        "sec_ciks":    [],     # every P5531
        "website":     None,   # P856 — the company's official site
        "logo_url":    None,   # P154 (P18 fallback) → direct upload.wikimedia.org thumb
        "_depiction":  None,   # P18, promoted only when no P154 exists
        "employees":   None,   # the newest P1128 value
        "employees_as_of": None,  # year of that value (P585 qualifier)
        "revenue":     None,   # the newest P2139 value …
        "revenue_currency": None,  # … in this currency (ISO 4217) …
        "revenue_as_of": None,     # … of this year
        "subsidiaries": {},
        "parents":     set(),
        "successors":   {},  # replaced by (P1366): this entity → successor (SUCCEEDED_BY)
        "predecessors": {},  # replaces (P1365): predecessor → this entity (SUCCEEDED_BY)
        "ceos":        {},
        "officers":    {},   # founder / chairperson / board member → HAS_ROLE
        "owners":      {},   # owned by (P127) → OWNS edge (owner → company)
    }

    for row in rows:
        # Basic fields (set once)
        if result["name"] is None:
            result["name"]        = _label(row, "itemLabel")
            result["description"] = _v(row, "itemDescription")

            if result["dissolved_on"] is None:
                result["dissolved_on"] = _date(row, "dissolved")

        # Of several founding years of one rank the earliest, whichever row comes
        # first: Morgan Stanley's item states 1924, 1931, 1935 and 2008, and
        # `founded` only ever moves back (`runner._upsert_entity`).
        if (year := (_v(row, "founded") or "")[:4]).isdigit():
            result["founded"] = min(result["founded"] or 9999, int(year))

        # Identifiers can arrive on any row (they are OPTIONAL joins in the core
        # query, so an early row may have them null while a later one carries the
        # value) — read them outside the set-once block above, first non-null wins.
        _add_ids(result, _v(row, "lei"), _v(row, "cik"))
        # Shortest valid URL wins, not first-seen: the subselect in the core
        # query already returns one row, but rows from a cache or an older
        # query shape may still carry the full storefront list — and among
        # https://apple.com/ and 100 regional variants, the root domain is
        # always the shortest.
        if candidate := normalize_url(_v(row, "website")):
            if result["website"] is None or len(candidate) < len(result["website"]):
                result["website"] = candidate
        if result["logo_url"] is None:
            result["logo_url"] = commons_thumb_url(_v(row, "logo"))
        if result["_depiction"] is None:
            result["_depiction"] = commons_thumb_url(_v(row, "depiction"))

        # The figures stated year by year — from their own query (its own rows,
        # so read independently of the name block above).
        _add_figure(result, row, "employees", int)
        if _add_figure(result, row, "revenue", float):
            result["revenue_currency"] = _v(row, "revenueCurrency")

        # Aliases (skos:altLabel, English)
        if alias := _v(row, "altLabel"):
            result["aliases"].add(alias)

        # Instance (entity type)
        if inst_uri := _v(row, "instance"):
            result["instances"].add(_qid(inst_uri))

        # Subsidiaries
        if sub_uri := _v(row, "subsidiary"):
            sub_qid = _qid(sub_uri)
            if sub_qid and sub_qid not in result["subsidiaries"]:
                result["subsidiaries"][sub_qid] = {
                    "qid":       sub_qid,
                    "name":      _label(row, "subsidiaryLabel"),
                    "instances": set(),
                    "lei":       None,
                    "sec_cik":   None,
                }
            if sub_qid:
                _add_ids(result["subsidiaries"][sub_qid], _v(row, "subsidiaryLei"), _v(row, "subsidiaryCik"))
            if sub_inst := _v(row, "subsidiaryInstance"):
                result["subsidiaries"][sub_qid]["instances"].add(_qid(sub_inst))
            if sub_qid:
                _add_period(result["subsidiaries"][sub_qid], _date(row, "subsidiaryStart"),
                            _date(row, "subsidiaryEnd"))

        # Parent org
        if parent_uri := _v(row, "parent"):
            result["parents"].add(_qid(parent_uri))

        # Succession (P1366 replaced-by / P1365 replaces) → SUCCEEDED_BY edges.
        # Directed predecessor → successor; store just qid + name (like an owner).
        if succ_uri := _v(row, "successor"):
            succ_qid = _qid(succ_uri)
            if succ_qid and succ_qid not in result["successors"]:
                result["successors"][succ_qid] = {
                    "qid": succ_qid, "name": _label(row, "successorLabel"),
                    "date": _date(row, "successorDate"), "lei": None, "sec_cik": None}
            if succ_qid:
                _add_ids(result["successors"][succ_qid], _v(row, "successorLei"), _v(row, "successorCik"))
        if pred_uri := _v(row, "predecessor"):
            pred_qid = _qid(pred_uri)
            if pred_qid and pred_qid not in result["predecessors"]:
                result["predecessors"][pred_qid] = {
                    "qid": pred_qid, "name": _label(row, "predecessorLabel"),
                    "date": _date(row, "predecessorDate"), "lei": None, "sec_cik": None}
            if pred_qid:
                _add_ids(result["predecessors"][pred_qid], _v(row, "predecessorLei"), _v(row, "predecessorCik"))

        # CEO (keyed by qid+since to capture multiple tenures)
        if ceo_uri := _v(row, "ceo"):
            ceo_qid = _qid(ceo_uri)
            since   = _date(row, "ceoStart")
            until   = _date(row, "ceoEnd")
            key     = f"{ceo_qid}|{since}"
            if ceo_qid and key not in result["ceos"]:
                result["ceos"][key] = {
                    "qid":         ceo_qid,
                    "label":       _label(row, "ceoLabel"),
                    "description": _v(row, "ceoDescription"),
                    "nationality": _v(row, "ceoNationalityCode"),
                    "since":       since,
                    "until":       until,
                }

        # Founder / chairperson / board member → HAS_ROLE (person + role).
        # Keyed by qid+role+since (like CEO) to capture separate tenures and carry the
        # position's start/end dates (P580/P582) so they show on the timeline.
        for var, role in (("founder", "Founder"), ("chair", "Chairman"),
                          ("board", "Board Member")):
            if uri := _v(row, var):
                pqid = _qid(uri)
                since = _date(row, f"{var}Start")
                until = _date(row, f"{var}End")
                okey = f"{pqid}|{role}|{since}"
                if pqid and okey not in result["officers"]:
                    result["officers"][okey] = {
                        "qid":   pqid,
                        "label": _label(row, f"{var}Label"),
                        "role":  role,
                        "since": since,
                        "until": until,
                    }

        # Owned by (P127) → OWNS edge. Owner may be a person or an entity;
        # keep its P31 instances so the runner can tell which.
        if owner_uri := _v(row, "owner"):
            owner_qid = _qid(owner_uri)
            if owner_qid and owner_qid not in result["owners"]:
                result["owners"][owner_qid] = {
                    "qid":       owner_qid,
                    "label":     _label(row, "ownerLabel"),
                    "instances": set(),
                    "lei":       None,
                    "sec_cik":   None,
                }
            if owner_qid:
                _add_ids(result["owners"][owner_qid], _v(row, "ownerLei"), _v(row, "ownerCik"))
            if owner_inst := _v(row, "ownerInstance"):
                result["owners"][owner_qid]["instances"].add(_qid(owner_inst))
            if owner_qid:
                _add_period(result["owners"][owner_qid], _date(row, "ownerStart"),
                            _date(row, "ownerEnd"))

    # Convert sets/dicts to lists
    result["aliases"]      = sorted(result["aliases"])
    result["instances"]    = list(result["instances"])
    result["subsidiaries"] = list(result["subsidiaries"].values())
    result["parents"]      = list(result["parents"])
    result["successors"]   = list(result["successors"].values())
    result["predecessors"] = list(result["predecessors"].values())
    result["ceos"]         = list(result["ceos"].values())
    result["officers"]     = list(result["officers"].values())
    for o in result["owners"].values():
        o["instances"] = list(o["instances"])
    for rel in (*result["owners"].values(), *result["subsidiaries"]):   # subsidiaries: a list by now
        rel.pop("_open", None)
        rel.setdefault("since", None)
        rel.setdefault("until", None)
    result["owners"]       = list(result["owners"].values())
    result.pop("headquarters", None)

    # A real logo always beats a depiction; the P18 photo steps in only for
    # companies that never registered a P154.
    if result["logo_url"] is None:
        result["logo_url"] = result["_depiction"]
    result.pop("_depiction", None)

    return result
