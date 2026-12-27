"""
The source catalogue and its one node per source.

Every source this instance draws on has ONE `Source` node, keyed by a stable
id (`gleif`, `sec-edgar`, `uk-psc`, `wikidata`, `opencorporates`) — the same
id in dev, in production and across federation peers — carrying its
provenance fields (name, url, credibility, type) AND its run-time switches
(`enabled`, `data_mode`). Until 2026-10-24 those were two node types: a
`Source` with a random uuid per environment (so a claim's `source_id` meant
nothing outside the database that minted it) and a `ScraperSource` keyed by
the catalogue slug for the toggle.

The catalogue KEY (`sec_edgar`, `bods_gleif`, …) stays the toggle name in the
API and the config flags; the node's `id` is the entry's `id`.
The switches are independent of the master SCRAPER_ENABLED env flag.
"""
import logging
import re

from app.database import db
from app.config import settings

log = logging.getLogger(__name__)

# The catalogue of everything this instance can draw on. One entry per source, and
# the single definition of its metadata: the names below (`SEC_EDGAR_SOURCE_NAME` …)
# read the label/url/credibility from here rather than keeping copies, so the public
# catalogue and the provenance stamped onto scraped data can never disagree.
#
# COVERAGE — one sentence for the reader: what is taken from the source, and from which
# of its records. It changes with every new reader inside a source, here and in the
# frontend, which has it in three languages (`coverage.what.<key>`).
#
# KIND — "instant" (query-driven, per-company, run on demand by the search-triggered
# scrape) or "bulk" (whole-dataset import — GLEIF/UK PSC, never triggered by search).
#
# CREDIBILITY — 0-100, the tie-breaker when two sources claim different things about
# the same relationship (see app/claims.py). `quality` is the band it belongs to,
# which is what the UI shows: a bare "98" says nothing without "legally mandated".
#
# ⚠️ `enabled` (a per-source toggle, stored on the Source node) governs whether
# a source RUNS — it says nothing about whether its data is already in the graph. Both
# bulk sources are toggled off while their data is loaded and in active use. Do not
# present the toggle as "this source is not used".
KNOWN_SOURCES = {
    "wikidata": {
        "id": "wikidata",
        "type": "knowledge_base",
        "kind": "instant",
        "label": "Wikidata",
        "url": "https://www.wikidata.org",
        "credibility": 80,
        "quality": "community",
        "description": "Wikidata — structured corporate data via SPARQL",
        "region": "Global",
        "coverage": "Descriptions, people, logos and websites for globally notable "
                    "companies — the soft layer no register carries",
    },
    "sec_edgar": {
        "id": "sec-edgar",
        "type": "register",
        "kind": "instant",
        "label": "SEC EDGAR",
        "url": "https://www.sec.gov/edgar",
        "credibility": 98,
        "quality": "statutory",
        "description": "SEC EDGAR — legally required US filings "
                       "(holders, directors, executives and subsidiaries of listed companies)",
        "region": "US",
        "coverage": "US-listed companies: holders of 5 % and more (13D/G and proxy "
                    "statements), large investors' positions (13F), directors and "
                    "executives (proxy statements, Forms 3, 4 and 5), subsidiaries "
                    "(Exhibits 21 and 8.1) and acquisitions. Also the boards of private "
                    "companies that raise money (Form D).",
    },
    "open_corporates": {
        "id": "opencorporates",
        "type": "register",
        "kind": "instant",
        "label": "OpenCorporates",
        "url": "https://opencorporates.com",
        "credibility": 85,
        "quality": "aggregated",
        "description": "OpenCorporates — official company registers from 200+ jurisdictions",
        "region": "200+ jurisdictions",
        "coverage": "Company registrations and register numbers, looked up on demand "
                    "for jurisdictions this platform does not read directly",
    },
    "bods_gleif": {
        "id": "gleif",
        "type": "register",
        "kind": "bulk",
        "label": "GLEIF",
        "url": "https://www.gleif.org",
        "credibility": 92,
        "quality": "official",
        "description": "GLEIF – Global Legal Entity Identifier "
                       "(corporate ownership, worldwide, CC0)",
        "region": "Global",
        "coverage": "Legal entities worldwide that hold an LEI, and their accounting "
                    "consolidation relationships (who consolidates whom)",
    },
    "bods_uk_psc": {
        "id": "uk-psc",
        "type": "register",
        "kind": "bulk",
        "label": "UK PSC",
        "url": "https://www.gov.uk/government/publications/persons-with-significant-control-register",
        "credibility": 97,
        "quality": "statutory",
        "description": "UK People with Significant Control Register "
                       "(beneficial ownership, UK companies, CC0)",
        "region": "GB",
        "coverage": "Beneficial owners — the persons and companies with significant "
                    "control over UK-registered companies",
    },
    "ch_officers": {
        "id": "ch-officers",
        "type": "register",
        "kind": "bulk",          # run from the CLI over the graph, never on demand
        "label": "Companies House officers",
        "url": "https://find-and-update.company-information.service.gov.uk",
        "credibility": 97,
        "quality": "statutory",
        "description": "Companies House register of officers "
                       "(directors and LLP members of UK companies)",
        "region": "GB",
        "coverage": "Who runs a UK company — its serving directors and "
                    "LLP members, with the day each was appointed",
    },
}


#: catalogue key → the Source node's stable id, and back
SOURCE_ID: dict[str, str] = {key: meta["id"] for key, meta in KNOWN_SOURCES.items()}
_KEY_BY_ID: dict[str, str] = {meta["id"]: key for key, meta in KNOWN_SOURCES.items()}
_KEY_BY_LABEL: dict[str, str] = {meta["label"]: key for key, meta in KNOWN_SOURCES.items()}

# What a pipeline stamps onto the data it writes, from the one definition above, so
# the provenance and the public source list cannot drift apart.
_WD, _SEC = KNOWN_SOURCES["wikidata"], KNOWN_SOURCES["sec_edgar"]
_OC, _GLEIF, _PSC = (KNOWN_SOURCES["open_corporates"], KNOWN_SOURCES["bods_gleif"],
                     KNOWN_SOURCES["bods_uk_psc"])

WIKIDATA_SOURCE_NAME  = _WD["label"]
WIKIDATA_SOURCE_URL   = _WD["url"]
WIKIDATA_CREDIBILITY  = _WD["credibility"]

SEC_EDGAR_SOURCE_NAME = _SEC["label"]
SEC_EDGAR_SOURCE_URL  = _SEC["url"]
SEC_EDGAR_CREDIBILITY = _SEC["credibility"]        # legally mandated filings

OPENCORPORATES_SOURCE_NAME = _OC["label"]
OPENCORPORATES_SOURCE_URL  = _OC["url"]
OPENCORPORATES_CREDIBILITY = _OC["credibility"]

GLEIF_SOURCE_NAME        = _GLEIF["label"]
GLEIF_SOURCE_URL         = _GLEIF["url"]
BODS_GLEIF_CREDIBILITY   = _GLEIF["credibility"]   # authoritative LEI data, CC0

UK_PSC_SOURCE_NAME       = _PSC["label"]
UK_PSC_SOURCE_URL        = _PSC["url"]
BODS_UK_PSC_CREDIBILITY  = _PSC["credibility"]     # statutory UK legal register, CC0

# Companies House BasicCompanyData (the UK company register) — names/addresses for
# the number-keyed companies the PSC import creates. Enrichment only, no edges, and
# no toggle of its own, so it is not in the catalogue.
CH_REGISTER_CREDIBILITY  = 97   # statutory UK register, authoritative for the name


def source_key_for(label_or_id: str | None) -> str | None:
    """The catalogue key behind a Source node's label ("GLEIF") or id ("gleif");
    None for a source outside the catalogue (a peer, a manual one)."""
    if not label_or_id:
        return None
    return _KEY_BY_ID.get(label_or_id) or _KEY_BY_LABEL.get(label_or_id)


def slug_id(name: str) -> str:
    """A stable id for a source outside the catalogue, from its name:
    lower-case, runs of anything but letters and digits become one hyphen
    ("Peer: Signed" → "peer-signed"). The same name gives the same id on
    every instance, which is the point."""
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-") or "source"


def source_id_for(name: str, type_: str | None = None) -> str:
    """The id a Source node named `name` gets: the catalogue's for a catalogue
    label, `peer:<slug>` for a federation peer, else the slug of the name."""
    key = source_key_for(name)
    if key:
        return SOURCE_ID[key]
    if type_ == "peer":
        return "peer:" + slug_id(re.sub(r"^peer:\s*", "", name, flags=re.I))
    return slug_id(name)


_DATA_MODES = ("full", "claims_only")


def default_data_mode(name: str) -> str:
    """The mode a source runs in before its catalogue row says otherwise.

    Wikidata's comes from ``SCRAPER_WIKIDATA_DATA_MODE`` and is ``claims_only``
    unless that says ``full``; every other source is ``full``. This is what a
    fresh database seeds the row with AND what the writers obey while no row
    exists yet (a rebuild's scrape chain runs before anything has called
    `_ensure_sources`). An empty or unknown value reads as ``claims_only`` with
    a warning on the unknown one — a typo must not widen what a source may
    draw, and ``claims_only`` is the documented default."""
    if name != "wikidata":
        return "full"
    mode = (settings.SCRAPER_WIKIDATA_DATA_MODE or "claims_only").strip().lower()
    if mode not in _DATA_MODES:
        log.warning("SCRAPER_WIKIDATA_DATA_MODE=%r is not one of %s — reading it as 'claims_only'",
                    settings.SCRAPER_WIKIDATA_DATA_MODE, _DATA_MODES)
        return "claims_only"
    return mode


#: The MERGE every catalogue entry's node goes through: the switches filled
#: only where empty (an admin's later flip in the UI survives restarts, and a
#: node the WRITER created first — stamping provenance before anything listed
#: the catalogue — gets its defaults on the first listing), the catalogue
#: fields refreshed every time.
_ENSURE_SOURCE = """
    MERGE (s:Source {id: $id})
    SET s.enabled = COALESCE(s.enabled, true), s.data_mode = COALESCE(s.data_mode, $mode),
        s.registry_key = $key, s.name = $label, s.url = $url,
        s.credibility_score = $cred, s.type = $type, s.kind = $kind,
        s.description = $desc
"""


def _ensure_sources():
    """One Source node per catalogue entry, keyed by its stable id."""
    with db.get_session() as session:
        for key, meta in KNOWN_SOURCES.items():
            session.run(_ENSURE_SOURCE, id=meta["id"], key=key, label=meta["label"],
                        url=meta["url"], cred=meta["credibility"], type=meta["type"],
                        kind=meta["kind"], desc=meta["description"],
                        mode=default_data_mode(key))


def get_source_enabled(name: str) -> bool:
    _ensure_sources()
    with db.get_session() as session:
        rec = session.run(
            "MATCH (s:Source {id: $id}) RETURN s.enabled AS enabled",
            id=SOURCE_ID.get(name, name),
        ).single()
        return bool(rec["enabled"]) if rec else False


# data_mode per Source-NODE id, cached briefly: the bulk importers consult
# this once per edge, and a 60-second lag on an admin mode flip is invisible
# while a per-edge point read at GLEIF scale is not. Same pattern as the
# stats cache.
# "at" is None when the cache is empty/invalidated — NOT 0.0: time.monotonic()
# counts from boot, so on a fresh container (CI, a new Render instance) it is
# small and `now - 0.0 < TTL` reads an empty cache as fresh. That served a
# stale empty map and made invalidation a no-op for the first minute of
# process life.
_MODE_CACHE: dict = {"at": None, "by_source_id": {}}
_MODE_CACHE_TTL = 60.0


def _mode_by_source_id() -> dict:
    """Source-node id → data_mode, for every catalogue source.

    One read of the Source nodes: a row's own mode when it has one, else the
    source's configured default (`default_data_mode`) — so a rebuilt database
    obeys SCRAPER_WIKIDATA_DATA_MODE from its first write, when the writer
    has created the node but nothing has listed or toggled it yet. A node
    outside the catalogue (a peer's) reads as full — restriction is opt-in.
    The catalogue key is read from the node (`registry_key`) and, on a node
    the writer created before that field existed, from its label."""
    import time
    now = time.monotonic()
    if _MODE_CACHE["at"] is not None and now - _MODE_CACHE["at"] < _MODE_CACHE_TTL:
        return _MODE_CACHE["by_source_id"]
    by_id: dict = {}
    try:
        with db.get_session() as session:
            for r in session.run("MATCH (s:Source) RETURN s.id AS id, s.name AS name, "
                                 "s.registry_key AS key, s.data_mode AS data_mode"):
                key = r.get("key") or source_key_for(r.get("name"))
                if not key:
                    continue
                by_id[r["id"]] = r.get("data_mode") or default_data_mode(key)
    except Exception:  # noqa: BLE001 - fail open, and CACHE the failure:
        # a mocked suite (or a flaky DB) must produce one failed read per TTL,
        # not one per edge — repeated failed reads are how the ArcadeDB
        # brute-force lockout gets triggered from tests.
        by_id = {}
    _MODE_CACHE["at"] = now
    _MODE_CACHE["by_source_id"] = by_id
    return by_id


def edge_writes_suppressed(source_id: str | None) -> bool:
    """True when the source that owns ``source_id`` is in claims-only mode.

    Consulted by every edge writer AFTER the claim is recorded: a claims-only
    source may assert (provenance kept, corroboration visible) but not draw
    structure. Fail-open on any error — a mode lookup must never break a
    scrape."""
    if not source_id:
        return False
    try:
        return _mode_by_source_id().get(source_id) == "claims_only"
    except Exception:  # noqa: BLE001 - never break a write over a mode read
        return False


def register_is_the_source(session, person_id: str) -> None:
    """A person a knowledge base wrote first is the register's once the
    register's id is on them: `source_id` goes from Wikidata's to the SEC's
    where the person carries an SEC CIK (findings item 279).

    The field said who wrote FIRST, and that is the order of the scrapes: Elon
    Musk was `sec-edgar` in one rebuild and `wikidata` in the next with no
    line of his code paths changed, and of dev's 152 `sec:` persons with a
    Wikidata item 51 read one way and 101 the other. A CIK is only ever
    written from an SEC filing, so with one on the node the register has
    written it, whoever came first — as an entity's register writes and
    Wikidata points.

    The NAME stays: a person with a Wikidata item shows the item's label on
    every path ("Tim Cook", EDGAR's "Timothy D. Cook" an alias) — the person
    dedup keeps the Wikidata node on purpose. Called where a person can gain
    a CIK: the stamp of a name match or a seat holder's own Form 4, and the
    merge of two records (`person_merge.merge_person_records`). Another
    register's person (Companies House) keeps its source."""
    session.run("MATCH (p:Person {id: $id}) WHERE p.sec_cik IS NOT NULL AND p.source_id = $kb "
                "SET p.source_id = $register",
                id=person_id, kb=KNOWN_SOURCES["wikidata"]["id"], register=KNOWN_SOURCES["sec_edgar"]["id"])
