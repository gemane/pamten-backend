# Data model

Owlgraph stores an ownership graph in ArcadeDB. Nodes are vertices; ownership and roles
are edges.

Location is **not** a node. An entity carries its own HQ (`hq_address`, `hq_city`,
`hq_country`, `hq_lat`, `hq_lng`, `hq_locations[]`) and its registered address
(`address`, `reg_lat`, `reg_lng`), so the map reads one record instead of traversing.
Both are geocoded, because where a company is run and where it is registered are
different places and the map can show either.

**One registry owns the shape** (`app/addresses.py`, since 2026-10-26):

- Each kind of place — `registered`, `headquarters` — stores the same parts under its
  prefix: readable address, matching key where the kind keeps one, street, city,
  postcode, country where the kind has its own, pin and precision, and the address and its
  city in Latin letters.
- Every importer, the SEC writer, the geocoder's passes and the schema ledger read the
  field names from it (`addresses.parts`, `fields`, `read`, `fill_clause`).
- A third kind of place is one registry entry.
- Two names do not follow the prefix and are stated there: the registered office's
  `address` and `address_normalized`. The registered office has no country field because
  the entity's `country` is it.

## Contents

- [Every property is declared](#every-property-is-declared)
- [Property types](#property-types)
  - [How the bootstrap sends its DDL](#how-the-bootstrap-sends-its-ddl)
  - [A declaration with another type](#a-declaration-with-another-type)
- [Rules the database enforces](#rules-the-database-enforces)
- [Nodes](#nodes)
  - [Entity](#entity)
  - [Person](#person)
  - [VotingGroup](#votinggroup)
  - [Source](#source)
  - [Claim](#claim)
  - [Rows the scrapers keep](#rows-the-scrapers-keep)
  - [Analytics counters](#analytics-counters)
  - [Users, peers and the merge log](#users-peers-and-the-merge-log)
  - [What a delete removes](#what-a-delete-removes)
- [Relationships](#relationships)
  - [In force today](#in-force-today)
  - [OWNS](#owns)
  - [HAS_ROLE](#has_role)
  - [The other edges](#the-other-edges)
  - [Wikidata dates](#wikidata-dates)
- [Shared registered addresses — the letterbox view (derived, not stored)](#shared-registered-addresses--the-letterbox-view-derived-not-stored)
- [Claims: per-source provenance](#claims-per-source-provenance)
  - [One edge per pair, whichever sources assert it](#one-edge-per-pair-whichever-sources-assert-it)
  - [Stake history — what a source stated before](#stake-history--what-a-source-stated-before)
  - [Industry classification — what a company does, in one tree](#industry-classification--what-a-company-does-in-one-tree)
- [Source tiers, containment and staleness](#source-tiers-containment-and-staleness)
  - [The freshness gate](#the-freshness-gate)
  - [Staleness](#staleness)
  - [How surely it was read — `read_from`](#how-surely-it-was-read--read_from)
- [The OWNS property schema](#the-owns-property-schema)
- [Voting groups](#voting-groups)
  - [Identity](#identity)
- [GLEIF sourcing](#gleif-sourcing)
  - [Where GLEIF's data comes from](#where-gleifs-data-comes-from)
  - [A node that learns its hard id later](#a-node-that-learns-its-hard-id-later)
  - [How far GLEIF checked a record](#how-far-gleif-checked-a-record)
  - [Which name a company shows](#which-name-a-company-shows)
  - [How far GLEIF checked a relationship](#how-far-gleif-checked-a-relationship)
  - [Why a company reports no parent — reporting exceptions (`repex`)](#why-a-company-reports-no-parent--reporting-exceptions-repex)
  - [How countries are represented, and one grouping we deliberately do not apply](#how-countries-are-represented-and-one-grouping-we-deliberately-do-not-apply)
  - [Filling a missing country](#filling-a-missing-country)
  - [One edge per pair](#one-edge-per-pair)
- [UK PSC sourcing](#uk-psc-sourcing)
  - [Refreshing it — a delta from a source that has none](#refreshing-it--a-delta-from-a-source-that-has-none)

---

## Every property is declared

Since 2026-10-25 the schema bootstrap declares **every** property a writer sets, the
strings included (`app/db/schema.py`: `_STRING_PROPERTIES` for the plain strings, the
typed, indexed and ruled lists for the rest; `schema.all_properties()` is the union).

ArcadeDB accepts a property nobody declared — there is no strict mode — so this is not a
gate but a **ledger**:

- The catalog (`schema:types`) then *is* the model.
- `manage.py schema-audit` reads a sample of every type and names each stored property
  the ledger does not know.
- A conformance test holds the writers' own property lists (`edge_schema.OWNS_PROPS`,
  `ROLE_PROPS`, `RELATED_TO_PROPS`, `MEMBER_OF_PROPS`, the claim property bag, the
  StakeHistory and IndustryCode rows) against the ledger, so an edge or claim property
  cannot be added without declaring it.

What the audit catches:

- a typo'd writer (`countrry`);
- a field added to a writer and not to the schema;
- the null-valued leftover of a renamed field (dev carried `founded_date` keys with no
  value after the rename to `incorporated_on`).

## Property types

Every number, flag and list a writer sets is **declared** on its type
(`app/db/schema.py`, `_TYPED_PROPERTIES`, since 2026-10-24):

| Type | Properties |
|---|---|
| DOUBLE | `stake_percent`, `voting_power_pct`, `bloc_percent`, `value_usd`, `revenue`, the coordinates; `shares`, `shares_outstanding` and `voting_shares` |
| INTEGER | `founded`, `employees`, `credibility_score`, `position`, the years `employees_as_of` and `revenue_as_of` |
| BOOLEAN | `is_nominee`, `active`, `stale`, `shortcut`, `also_ultimate`, `enabled` |
| LIST | `aliases`, `other_names`, `former_names`, `gleif_former_names`, `gleif_trading_names`, `interest_types` and the other lists |
| STRING | every date (see below) |

- ArcadeDB then coerces every write (an int into `stake_percent` is stored `20.0`, a
  numeric string into `employees` is parsed) and refuses one it cannot convert.
- A declaration never touches the rows already stored: it holds for new writes, and a
  fresh import is typed throughout.

Why: schemaless, a value took whatever type the writer's JSON carried. `stake_percent`
sat as DOUBLE on 974 edges and INTEGER on 20, `shares` as DOUBLE, INTEGER and LONG side
by side.

**Share counts are DOUBLE.** A Form 4 reports fractional shares (562,701.427 sat on a
dev edge and ArcadeDB refused a LONG over it), and a double holds every whole count a
filing states exactly.

**Dates stay STRING** on purpose. The writers keep a source's precision (`2019-00-00` is
a Wikidata year, `1951-08` a UK PSC month of birth), which no DATE type holds, and ISO
strings compare correctly as strings.

### How the bootstrap sends its DDL

The bootstrap sends its DDL to the server in **scripts of 60 statements**, not one
request each.

- A fresh database takes 520 statements (2026-10-25), which is 5.5 s of HTTP round trips
  one by one and 0.4 s batched. The integration suite creates a database per test, and
  that difference was 20 minutes of CI.
- Every statement is idempotent, so a script the server refuses is re-issued statement
  by statement, and the one statement refused is still named in `init-schema`'s report.

### A declaration with another type

A declaration the server holds with **another type** than the code's is dropped and
declared again by the schema bootstrap (`init-schema`, every API start). ArcadeDB has no
`ALTER PROPERTY … TYPE`, and `DROP PROPERTY` removes only the declaration, never a
value.

The case that taught this: `shares_outstanding` and `voting_shares` were LONG for a day
(2026-10-24) before a Form 4's fractional shares made them DOUBLE. The deploy that
followed left the LONG declarations standing — the bootstrap only ever added what was
missing — so the rows rewritten as doubles were coerced back to LONG.

An *indexed* property declared with another type is only logged: redeclaring it would
mean dropping and rebuilding its index, which is a full reindex on a large database and
a decision to take by hand.

## Rules the database enforces

Beyond a type, a property can carry a rule, and since 2026-10-25 the bootstrap declares
them (`app/db/schema.py`, `constraints()`, as `ALTER PROPERTY`):

| Rule | Applies to |
|---|---|
| mandatory, not null | an `Entity`, `Person` or `Source` cannot exist without its `id`; a `Claim` not without `claim_key`, `kind`, `from_id`, `to_id` and `source_id` |
| restricted to a vocabulary | `Entity.type`, `Claim.kind`, `OWNS.ownership_type` and `read_from` (on OWNS, Claim and HAS_ROLE) |
| `^[A-Z]{2}$` | `country` and `hq_country` |
| `^[0-9]{4}(-[0-9]{2}){0,2}$` | **every date** |
| `YYYY-MM-DDTHH:MM[:SS[.ffffff]]` with an offset (`+00:00`, or `Z`) | **every timestamp** |
| between 0 and 100 | `stake_percent`, `voting_power_pct`, `bloc_percent` and the StakeHistory percentages |
| defaults to `false` | **every flag that means "not asserted"** — `OWNS.stale`, `shortcut`, `also_ultimate`, `Entity.is_nominee`, `Entity.on_demand_scraped`, `Person.on_demand_scraped` (`schema.FLAGS`) |

Notes on the rules:

- **A claim's source is mandatory** because a claim *is* what one source says.
  `record_claim` had always dropped a sourceless one, and no database held any.
- **The vocabularies** are built from the enums the code validates against
  (`EntityType`, `OwnershipType`, `READ_GRADES`), so a new value is added once.
- **Dates and timestamps: the shape, never the calendar.** A Wikidata year stays
  `2019-00-00`, a PSC birth month `1965-04`. But "4 March 2019", "03/04/2019", a
  timestamp in a date field and a naive timestamp are refused, because the readers
  compare dates as text and any other notation sorts into the wrong place (`_DATES` /
  `_TIMESTAMPS` list the fields; a new one is added there).
- **Seconds are optional in a timestamp** because ArcadeDB parses a Cypher
  `…T00:00:00Z` into a datetime and stores it back as `…T00:00Z`.
- **Why the flags default to `false`:** since ArcadeDB 26.10.1 a null compares as false
  and drops out of every filter, so each reader wrapped the flag in COALESCE. The voting
  groups, 8,177 shortcut and 8,194 ultimate flags and every person's on-demand flag were
  null on dev on 2026-10-25.
- **`Entity.active` is the one flag kept three-valued on purpose:** null means no
  register has said whether the company still exists.
- **`name` carries no rule on purpose:** a GLEIF relationship record creates a
  placeholder `lei:` node that a later import names.

How a rule behaves:

- The server refuses a write that breaks a rule with a clear message ("does not match
  the regular expression", "is greater than 100", "is mandatory"), which turns a quietly
  wrong row into a failed scrape that the run log shows.
- A rule leaves a null alone (`country` unknown is allowed; `notnull` is the one rule
  that does not).
- A default applies to new rows only.
- ArcadeDB **refuses to declare a rule while any stored row breaks it** —
  `init-schema`'s `failed` list names the rule that still waits.
- A pattern travels inside an SQL string literal, so it is written without backslashes
  (`[0-9]`, `[.]`).

## Nodes

| Label | What it is |
|---|---|
| [`Entity`](#entity) | a company, fund, government body … |
| [`Person`](#person) | a natural person |
| [`VotingGroup`](#votinggroup) | the bloc of a 13D filing |
| [`Source`](#source) | one node per source |
| [`Claim`](#claim) | what one source asserts about one relationship |
| [`ScrapeRun`, `ScrapeMiss`, `GeoCache`, `SourceCall`](#rows-the-scrapers-keep) | rows the scrapers keep |
| [`SearchDemand`, `UsageCounter`, `EndpointStat`](#analytics-counters) | analytics counters |
| [`User`, `Peer`, `MergeLog`, `MergeSnapshot`](#users-peers-and-the-merge-log) | users, peers and the merge log |

### Entity

#### Identity and type

- **`id`** — **the register's key when the writer knows one**:
  - `lei:{LEI}` from GLEIF (also when GLEIF writes a company Wikidata pointed at —
    Wikidata writes no hard id since 2026-10-29, `app.scraper.register_pointer`);
  - `gb-coh:{number}` and `chpsc:…` from Companies House;
  - `sec:{CIK}` for one SEC creates with a CIK — always the 10-digit form
    (`mapper.normalize_cik`, which every writer and lookup applies; 84 dev entities held
    a bare CIK until 2026-10-26, so the CIK lookup missed their padded twins);
  - `wd:{QID}` for a node Wikidata creates;
  - a uuid only for a name-only node, an Exhibit 21 row or a 13D party without a CIK,
    which has nothing to key on (`app.node_ids`, since 2026-10-26).

  Precedence is LEI > CIK > QID, a register's key before a knowledge base's, and a node
  that learns a better one is re-keyed whoever wrote first (since 2026-10-30; see "A
  node that learns its hard id later"). Before, every per-company scrape minted a uuid,
  which a rebuild re-minted, breaking every shared link, pin and flag that named the
  node. The lookup before a creation resolves by the hard ids, so the id never decides
  which node a writer finds.
- **`name`**, **`name_normalized`**.
- **`type`** — company/brand/holding/government/foundation/fund/nonprofit. Inferred from
  Wikidata P31 instance-of and GLEIF legal form, and `company` when neither says
  otherwise — the GLEIF bulk writer fills the field only where it is empty and defaults
  it, so no entity is typeless.
  - A 13D voting group is **not** an entity type since 2026-10-26; it is the
    `VotingGroup` vertex below.
  - **`government` covers the organs of a state**, not just its agencies — cabinet,
    executive branch, legislature, sovereign state — because P31 files a national
    cabinet under none of the agency classes and the unmatched default is `company`,
    which labelled the State Council of the PRC a company.
  - A sovereign wealth fund still classifies as `fund`: the table is ordered
    most-specific-first and `fund` is checked before `government`.
- **`source_id`** — the source that wrote the record **first**. Every writer fills it
  only where it is empty: the scrapes always did, the bulk writer and the GLEIF delta
  since 2026-11-28, before which GLEIF's import stamped itself on a company EDGAR had
  created. The Sources panel reads the node's hard ids and falls back to this stamp only
  for a node without one.
- **`source_statement_ids[]`** — BODS statement ids that declared the entity,
  accumulated for id-less parties collapsed under one name key, so per-statement
  provenance survives the collapse.
- **`created_at`** — when the node entered the graph. Stamped by every creation site
  since 2026-10-24, kept by an UPSERT, the earlier of the two kept by a merge.

#### The hard ids and what joined them

- **`wikidata_id`**, **`sec_cik`**, **`lei_id`**, **`companies_house_id`**.
- **`register_id`** — **hard identifier** `"{RA code}:{number}"`, e.g.
  `RA000585:07524813`. It joins LEI/CH/CIK/QID in every dedup and resolution path; see
  docs/deduplication.md for the placeholder-code exclusions and the GB double key.
- **`former_register_ids[]`** — register pairs the entity previously carried, recovered
  from GLEIF snapshot archives and maintained by the daily delta; they join the hard-id
  dedup, see docs/deduplication.md.
- **`registration_authority`** + **`registration_authority_code`** +
  **`registration_number`** — gleif.org's "Registered At": the register name resolved
  from the RA code via the bundled GLEIF RA list, plus the entity's id there. Also
  stored for corporate PSCs and OpenCorporates lookups.
- **`lei_source_url`** — the filer's own EDGAR filing that states the node's LEI, where
  that LEI joined the node to an EDGAR CIK it carried no other id in common with
  (`app.scraper.sec_lei`, 2026-10-27); GLEIF's LEI-ISIN mapping page when the securities
  bridge joined it (`app.scraper.gleif_isin`, 2026-11-07); absent otherwise.
- **`lei_source`** — what joined the node's LEI and CIK: "filing" for that document,
  `isin:<ISIN>@<file day>` for the securities bridge (the issuer's CUSIP mapped to the
  LEI in GLEIF's daily LEI-ISIN file), else the registers' evidence — "name+place",
  "name+country+address@2021-07-16", … (`app.scraper.legal_identity`,
  docs/deduplication.md); absent otherwise.
- **`cusip`** — the 13F info-table join key, harvested from SEC schedules. A MATCHING
  aid, not a dedup id: one company has one CUSIP per share class. The first one read
  stays unless the statements show it to be another company's
  (`ownership_filings.stated_cover_cusip`). With `cusips[]` it is also what the securities
  bridge turns into a US ISIN to look up the issuer's LEI, docs/deduplication.md.
- **`cusips[]`** — also gains a foreign issuer's ADS CUSIP from its depositary's Form
  F-6 filings, added beside the codes it holds (`app.scraper.sec_f6`, since 2026-11-07).

#### Names

- **`aliases[]`** — other names: Wikidata skos:altLabel, SEC EDGAR `formerNames`,
  Companies House previous names, and a name a source gives that is not the one shown
  (Wikidata's "Shentel" of SHENANDOAH TELECOMMUNICATIONS CO/VA/). United: a writer adds its
  names and takes none away.
- **`former_names[]`** — the renames with their dates: `"NAME|YYYY-MM-DD"`, the date
  being the last day the old name applied (Companies House's change-of-name date,
  EDGAR's `to`); `"NAME|"` when a source knows the name but not the date. It is the
  `"City|CC"` string convention of `hq_locations`, split on the LAST pipe; module
  `app.former_names`.
  The timeline's *Renamed* rows come from it (`rename_events`), without the steps from a name to
  the same name in another spelling (`same_name`: letters and digits alike): EDGAR lists the name
  in force among the former ones and every changed comma as one ("APPLE INC" until 2019, then
  "Apple Inc."; findings item 337). The entries themselves are kept as the source gave them.
  - Unioned by (name, date) on an entity merge, a date filling in an undated twin.
  - `aliases` keeps the plain names for search; this list feeds the timeline's "Renamed"
    entries — see `/relationships/history` — and gives each name its time span.
  - Lookups rank an ended name below a name in force, and the Wikidata writer refuses an
    item that names the node only by an ended one, docs/sec_edgar_scraper.md "Former
    names".
- **`other_names[]`** — the register's own other CURRENT names: GLEIF
  alternative-language legal names and transliterations — what makes 삼성전자(주)
  findable as "Samsung Electronics". GLEIF-owned and folded into `search_text`.
- **`gleif_former_names[]`** — GLEIF's previous legal names (`app.former_names` entries,
  dated where GLEIF allows, read with `former_names` through `former_names.of_node`).
- **`gleif_trading_names[]`** — GLEIF's trading names (searchable, never a legal name).
  Both since findings item 16a, kept apart from the Wikidata/SEC-owned `aliases`.
- **`search_text`** — FULL_TEXT-indexed: every name the node holds — the name, `aliases`,
  `other_names`, `gleif_trading_names` and both lists of former names without their days —
  with the description and the registration number, and behind them the plain spellings of
  every accented word ("Mathias Döpfner dopfner doepfner").
  - Made of the whole node by `searchable.of_company`, whoever writes (findings item 411).
    Until 2026-12-29 each writer joined the names it had in hand, and the last one hid the
    others': 382 of 12,195 companies were not found by a name of their own, Barclays by its
    company number, HP Inc. as "Hewlett-Packard Company". `tests/test_searchable.py` fails
    on a writer that makes the text itself and on a list of names the text leaves out; every
    rebuild counts the records that lack a word of a name (the /rebuild kit's
    `contradictions.py`).
  - The index matches whole words and keeps the accents, so until 2026-12-24 a name was not
    found by the letters of another keyboard (findings item 353). `app/searchable.py` spells
    the words of a query the same way: "Muñoz" finds the SEC's "Munoz". Two plain spellings:
    the accent dropped, and ä, ö, ü, ø, å written out.
- **`website`** — the company's official site: Wikidata P856 / SEC submissions
  `website`+`investorWebsite`, http(s)-validated, fill-if-missing across sources.
  Display-only: unindexed and never a search token.
- **`logo_url`** — direct `upload.wikimedia.org` thumbnail from Wikidata P154 logo, P18
  image as fallback. Resolved server-side because Commons' `Special:FilePath` redirect
  broke on mobile networks; fill-if-missing, display-only.

#### Country and legal form

- **`country`**.
- **`countries`** — every country the sources name, **containing `country` whenever the
  list exists**.
  - The GLEIF bulk writer sets only `country`, so 5,839 of 6,138 dev entities have no
    list at all and a reader that prefers the list falls back to the scalar.
  - 17 entities carried an empty list beside a filled `country` until the writers
    started folding it in on 2026-10-25.
  - **Absent when no country is known at all** — never `[]`, the writers since the same
    day.
- **`country_registered`** — a corporate PSC's stated country **only when it resolves to
  no ISO code** ("Not Specified/Other", an ambiguous "Korea"), kept as the filer wrote
  it. `country` stays empty rather than carrying words, since every filter and flag
  reads it as a code.
- **`jurisdiction_code`** — ISO 3166-2 legal jurisdiction where a source gives one, e.g.
  `US-DE` — see *How countries are represented* below. Sparse, ~1% of GLEIF records; a
  corporate PSC's from its stated legal authority since 2026-10-31, which the PSC↔GLEIF
  join compares.
- **`legal_form_code`** — the ISO 20275 ELF code as GLEIF states it, beside the resolved
  `legal_form` name — the names come in 171 spellings on dev.
- **`legal_form`** — ISO 20275 ELF name, e.g. "Private Limited Company", resolved from
  the LEI-CDF ELF code via the bundled GLEIF ELF list.

#### Dates, status and the end

- **`founded`** — the **year the business began**: Wikidata's inception, the earliest where
  the item states several. A register never writes it.
- **`incorporated_on`** — the **legal entity's registration date** as the register
  states it: GLEIF `EntityCreationDate`, Companies House `IncorporationDate`,
  OpenCorporates' incorporation date.
  - Only ever moved earlier, never blanked.
  - It is the Details row "Incorporated" and what time travel hides a node before.
  - It was `founded_date` until 2026-10-24, when the registers also wrote its year into
    `founded`, so Barclays PLC read 1690 and 1896 under one name.
- **`dissolved_on`** — **the day the legal entity ceased to exist**, as a source states
  it; fill-only, never blanked.
  - Wikidata P576 at the statement's precision.
  - GLEIF's record: the latest COMPLETED end event of an INACTIVE record (DISSOLUTION,
    MERGERS_AND_ACQUISITIONS, ABSORPTION, BREAKUP). `EntityExpirationDate` is never
    filled, 0 of 258,385 ended records on 2026-11-08. The exception is a node that is an
    EDGAR filer's too while the filer files on after the record's last update
    (`gleif_lei_cdf.hold_end_of_live_filer`, findings items 84/85a).
  - Companies House `DissolutionDate` (empty in the live-companies snapshot).
  - It is the Details row "Dissolved", the "† YEAR" mark after the name, the timeline's
    last entry, and what time travel hides a node after.
- **`end_kind`** — how it ended when the source says: GLEIF's end event type, `merged`,
  `split`, `dissolved` (item 85c). It is the word `app.dissolution` and the timeline use
  for what ended with it.
- **`gleif_events`** — GLEIF's liquidation / bankruptcy / insolvency / arrangement
  events as `"TYPE|STATUS|effective|recorded"` entries (`app.legal_events`, item 85d):
  the dated states of a company that exists — timeline rows and the panel's Status.
- **`sec_deals`** — the deals the company reported as completed between its holders'
  statements and a share total a tenth or more above them, as
  `"day|kind|other CIK|other name|8-K index URL"` entries (`app.share_deals`, findings
  items 257 and 309): `share_merger` where a Form 425 names the other company and the
  8-K Item 2.01 names it too, else `completion`. Written — and overwritten or cleared —
  by the finishing step `mark-share-deals` alone; the timeline tells them beside the
  new share total.
- **`company_status`** — Companies House's `CompanyStatus` as the register words it:
  "Active", "Liquidation", "Active - Proposal to Strike off", "In Administration", ….
  The panel's Status row; the other registers state only `active`.
- **`active`** — three-valued on purpose; never deleted.
  - false once a register says the entity ceased: GLEIF `EntityStatus` INACTIVE (254,659
    of 3.45M records on 2026-10-06), a Companies House status "Dissolved", a stated
    `dissolved_on`;
  - true when a register lists it as live (GLEIF ACTIVE, the Companies House snapshot of
    live companies);
  - **null when no register has said**: a knowledge base asserts neither.

**Nothing of a dissolved company stays open.** `app.dissolution` closes its holdings,
the holdings in it and its seats on that day with `until_reason = dissolution`, founders
and edges dated after it excepted.

- The Wikidata writer applies it when the date arrives.
- Every scrape scope applies it to the companies it touched or wrote an edge onto (an
  edge written onto a company already known dissolved, 2026-10-28; a company the runner
  only resolved, like an Exhibit 21 parent, since 2026-10-29).
- `manage.py heal-ends-at-dissolution` applies it for a database written before or
  loaded in bulk.
- Until 2026-10-25 nothing read an end: a dissolved company read as live.

#### Size, shares and classes

- **`revenue`** (Wikidata P2139) in **`revenue_currency`** (ISO 4217), of the year
  **`revenue_as_of`**; **`employees`** (P1128) of the year **`employees_as_of`**. Each is the
  item's newest statement that is in force and about the whole company.
  - The fields of one figure are written, merged and shown together, or none of them. The page
    leaves out an amount without a currency.
  - Until 2026-12-30 the currency was not read, and the page put a dollar sign before Samsung's
    won and Sony's yen: at 25 of dev's 69 companies with a revenue (findings item 477).
- **`share_classes`** — how many classes of ordinary shares the issuer's cover states,
  when more than one. Written by the finishing step `mark-company-shares` for every
  issuer it asks, unset otherwise. With one class a holder's share of the company is its
  share of the vote, with several it is not: what `app/stake_views.py` reads for the
  Ownership / Voting power switch; since 2026-12-03. A 20-F filer's classes are counted
  as well since 2026-12-30 (Baidu: 2), those without a letter since 2026-12-31 (Viking's
  special shares, Televisa's four series; findings item 330).
- **`votes_by_class`** — true where the issuer's own ownership table says that a
  percentage of a class is no share of the votes: it names holders of two classes, or
  states votes that are other numbers. Mobileye's cover counts the Class A alone, its
  table has Intel's Class B. Written by the table pass with every table it reads, unset by
  the next one that says otherwise, or when there is none any more. The same switch reads
  it (`sec-edgar/13dg.md`, *When a percentage is no share of the votes*); since 2026-12-30.
- **`ads_ratio`** — how many shares one of a foreign issuer's depositary shares
  represents, as it states it now on its 20-F cover or in a newer F-6
  (`app.scraper.sec_ads`). A Form 4 holding in depositary shares is measured through the
  ratio of its own day, and its `shares_outstanding` is then a count of depositary
  shares. Stored, not served; since 2026-11-30.
- **`is_nominee`** — name-detected nominee/custodian: holder of record, not a beneficial
  owner; `manage.py flag-nominees` backfills existing.

#### Addresses and places

- **`address`** — human-readable legal address for display: GLEIF's `LegalAddress`, the
  Companies House registered office. The panel's "Registered address" row and the
  registered pin's fallback when the parts are missing.
- **`address_normalized`** — its matching key: lowercased, punctuation stripped
  (`mapper.normalize_address`), written by every importer from its readable address and
  indexed as the same-name dedup's corroborator. Until 2026-10-25 the field was
  `registered_address`, which GLEIF filled with this key and the Companies House
  importers with the readable address, so a UK company never corroborated its GLEIF
  twin.
- **`address_latin`/`reg_city_latin`, `hq_address_latin`/`hq_city_latin`** — the same
  address and its city in Latin letters, where the register's own is in another script and it
  states both (findings item 494, 2027-01-02): Baidu's headquarters are
  "北京市海淀区上地十街10号百度大厦A座" and "Baidu Campus, No. 10, Shangdi 10th Street".
  - GLEIF's alternative-language address, else its transliterated one
    (`gleif_lei_cdf._in_latin`); nothing is transcribed here. Of 81 companies on dev with such
    a head office 70 have one. In the register's whole file about half do, and a company in
    China often has none.
  - For reading only. The pin, the matching key and every comparison of two companies use the
    register's own address, and the page shows a reader of that script the original first.
- **`hq_lat`/`hq_lng`/`hq_city`/`hq_country`/`hq_street`/`hq_postcode`** — where it is
  **run**.
- **`reg_lat`/`reg_lng`/`reg_geo_precision`/`reg_street`/`reg_city`/`reg_postcode`** —
  where it is **registered**, geocoded from `address`. The two differ exactly where it
  matters, e.g. an agent's office on Grand Cayman versus a London headquarters, and the
  map's Registered/Headquarters switch draws one or the other.
- The `_street`/`_city`/`_postcode` parts are kept **as the source gave them** so
  geocoding is a structured query rather than an attempt to re-parse an assembled string
  — every country writes an address differently, and picking the city out of a
  comma-separated line is guesswork.

#### What GLEIF says about its own record

- **`validation_sources`** — GLEIF's own statement of how far it checked the record:
  `FULLY_CORROBORATED` / `PARTIALLY_CORROBORATED` / `ENTITY_SUPPLIED_ONLY` / `PENDING`.
  It scales `name_credibility`, see *How far GLEIF checked a record* below.
- **`gleif_registration_status`** — the LEI's own registration status as stated: ISSUED,
  LAPSED — 1.2M, a third — RETIRED, …. Stamped, like `active`, by the full load and the
  delta.
- **`gleif_last_update`** — the day GLEIF last updated the record, `LastUpdateDate`; for
  a LAPSED record the day its data was last true.
- **`lei_registration_date`** — the day the LEI was first issued, GLEIF
  `InitialRegistrationDate`. Kept because relationship records reuse it as the
  relationship start, see `since_basis = gleif_registration_day`.
- **`no_direct_parent_reason`** / **`no_ultimate_parent_reason`** (+ `_reference`) — why
  the company reports no parent, from GLEIF's reporting-exceptions file — see *Why a
  company reports no parent* below.

#### Scrape bookkeeping

- **`sec_no_filer_record_at`** — the day (ISO date) EDGAR had no filing list for the
  node's `sec_cik`: the submissions document answered 404, a co-reporting vehicle of a
  joint 13D/G that never filed itself (findings item 210, Alibaba ZT Investment
  Limited). `industry_fill.backfill` skips the node for `NO_FILER_RECORD_RECHECK_DAYS` (90),
  then asks again; cleared (null) once the CIK has a filing list. Only the industry fill
  sets and reads it.
- **`scrape_incomplete_at`** — set by the freshness stamp of an on-demand scrape that
  came back `partial` (`graph_writer.mark_scrape_incomplete`) or in which a source
  raised and so wrote nothing (`graph_writer.mark_source_lost`), the same instant as
  `last_scraped_at`; cleared (null) by the next complete scrape.
  - `ondemand.decide_scrape` scrapes such a company again once
    `SCRAPER_ONDEMAND_COOLDOWN_HOURS` has passed (`reason: "incomplete"`), not after the
    TTL. Within the cooldown it is served from the DB, so a source that is down is not
    asked on every view.
  - Another source in the same scope cannot clear it (findings item 41).
  - Why `mark_source_lost` (findings item 54): Wikidata's label search timed out, the
    SEC part resolved the name on its own to another legal entity, and the company was
    fresh for 30 days.

### Person

- **`id`** — `wd:{QID}` from Wikidata, `sec:{CIK}` from an SEC filing with a CIK,
  `chpsc:…` from Companies House's PSC register, `choff:{officer id}` from its register
  of officers, a uuid for a name-only person — `app.node_ids`, as for an Entity. An
  officer id is the number of an entry, and one person can have several: like a uuid it
  gives way to `sec:` or `wd:` once the person has a CIK or an item, and the old id
  forwards (findings item 446).
- **`full_name`**, **`first_name`**, **`last_name`**.
- **`name_basis`** — how an SEC person's name was got: `document` (a filing of their own
  spells it), `order` (a filing gives the order of the record's words), `typed` (a Schedule
  13D/G they file or are a party of types it as it is spoken), `record` (EDGAR's
  surname-first record, turned on a guess); absent where nothing says how. The best-grounded
  name of all the filings read stands and the other is an alias, whichever was written first
  and whichever of two entries a merge keeps (`app/best_name.py`, findings items 238 and
  399) — never for a person with a `wikidata_id` or one another register wrote. The writer's
  bookkeeping: it travels with the node like `source_id`, and no client shows it.
- **`aliases[]`** — `alias` until 2026-10-25: one name for the one list on both node
  types. Every other name a source gives, united: a second reading of a Wikidata item adds
  its names and takes none away.
- **`search_text`** — the name, the aliases and their plain spellings, whichever writer or
  merge touched the person last (findings item 428).
- **`nationalities[]`** — **ISO-3166-1 alpha-2** codes, e.g. `GB`. Companies House
  records a demonym like "British", normalised on import; a value that cannot be
  recognised is kept verbatim rather than blanked.
  - `countries.nationalities` reads the register's field for both imports, the persons with
    significant control and the officers. It knows the words of the register's own list
    ("Hong Konger" → `HK`) and takes apart what stands in one text ("British,Irish" → `GB`,
    `IE`). Of 14 million in the snapshot of 2026-10-16 about 3,200 stay words: slips of the
    pen, "Stateless", and "Congolese" alone, which is either of two countries.
  - The one field: a scalar `nationality` sat beside it until 2026-10-25. The PSC writer
    filled only the scalar, the SEC writer wrote an empty string into it, the Wikidata
    path filled the list and copied its first entry — so 204 of 371 dev persons had an
    empty list beside the scalar and every reader needed a fallback.
  - **Absent when no source stated one** — never `[]`, as a scalar is never `''`; 196
    dev persons carried an empty list until 2026-10-25.
  - Wikidata's code of a country is read whatever the rank of its statement
    (`wikidata.country_code`): `DK` is struck out on the Kingdom of Denmark, whose citizens
    seven of dev's Danes are, and they had no nationality (findings item 476). A state of the
    past has its own code where it had one (`SU`), and none otherwise.
- **`birth_date`** — **month and year only** where the source publishes no more, which
  is the case for UK PSC and the Companies House officers.
- **`birth_place`** — Wikidata's P19. Where an item states two of one rank, both are named
  (`Hendon / London`): nobody can say which is right, and one picked at random was another one
  after each rebuild.
- **`birth_country`** — the birthplace's country as an **ISO-3166-1 alpha-2** code, e.g.
  `BR` beside "Rio de Janeiro". It is Wikidata's P17 of the P19 place, so **today's**
  country: Gandhi's Porbandar reads `IN`, not British India. Added 2026-11-10. For a town in
  the Netherlands only since 2026-12-30: `NL` is struck out on that item too.
  - Written only beside the place it qualifies and from the same read: a place another
    source wrote first takes no country it was not stated with, and a merge keeps the
    country with its place.
  - Absent for a place that is itself a country, and for a disputed place stating
    several (Jerusalem: `IL` and `PS`) — picking one would take a side.
  - The panel shows "place, country" in the reader's language.
- **`description`** — what a knowledge base says the person is. **Absent when no source
  described them, never `''`**: the SEC and PSC person writers and the Wikidata path
  wrote an empty string until 2026-10-25, 1,378 dev persons.
- **`wikidata_id`**, **`sec_cik`**.
- **`source_id`** — the source that wrote the person first, filled only where it is empty —
  with one exception (findings item 279): a person Wikidata wrote first is the SEC's
  once an SEC CIK is on the node (`sources.register_is_the_source`, at the stamp of
  a CIK and at a merge). A CIK is only ever written from a filing, and "who came first"
  was the order of the scrapes: Elon Musk read `sec-edgar` in one rebuild and `wikidata`
  in the next, and of dev's 152 `sec:` persons with a Wikidata item 51 read one way and
  101 the other. The **name** is not touched: a person with a Wikidata item shows the
  item's label ("Tim Cook"; EDGAR's "Timothy D. Cook" is an alias) — the person dedup
  keeps the Wikidata node on purpose. Another register's person keeps its source.
- **`created_at`** — as on `Entity`.
- **`last_scraped_at`** — when a source last wrote the person. Every person writer
  stamps it since 2026-10-25; until then only the person scrape did, so no
  company-scraped person had one.
- **`wikipedia_url`** — the English Wikipedia article: Wikidata's sitelink, written by
  the person scrape; the panel's link and the portrait fallback when the item has no
  P18.
- **`image_url`** — the portrait, Wikidata P18 as a direct Commons thumbnail like
  `Entity.logo_url`; the pointer `GET /media/person/{id}` resolves and licence-checks.
- **`match_keys`** (LIST, since 2026-11-21) — dedupe-only tokens `<kind>:<value>`
  (`app/person_keys.py`):
  - `v:<YYYY-MM-DD>` is the day Companies House verified the person's identity, read
    from a PSC record.
  - `p:<16 hex>` is a keyed hash (HMAC-SHA-256 under `PERSON_POSTCODE_HASH_KEY`) of the
    PSC record's correspondence postcode. The postcode itself is not stored; none is
    made without the key setting or for one of the 574 agents' postcodes.
  - They are what two entries of one common name and birth month are recognised as one
    person by; a merged person carries the keys of every entry it was made of.
  - **Never served**: a node read whole does not carry it
    (`database.PRIVATE_PROPERTIES`), and
    `tests/integration/test_private_properties_it.py` walks every public GET route for
    it.

### VotingGroup

**Its own vertex type since 2026-10-26.** Until then a group was an Entity of type
`voting_group`, which every query that assumes an entity is a legal person had to fence
off — eight did (`anchors.not_a_voting_group`, now gone), the rest forgot: the 38 groups
on dev were the only entities without a nominee flag, were counted in the entity totals
and offered to every pass that walks the entities.

The group opens through the entity routes (`/search/entity/{id}/full-profile`,
`/relationships/history`, the tree) by two indexed point reads, never an unlabelled
scan.

- **`id`**.
- **`name`** — "Voting group · N parties" (what it is and how big; the panel says whose
  shares) or "Joint filing · {filer} and N affiliates"; "Joint filing · N parties" where the
  filer was deleted, or is suppressed. The texts are written in one place
  (`app/voting_groups.py`).
- **`kind`** — `voting_pact`: the 13D names an agreement over the votes; `joint_filing`:
  one holder with its affiliates filing together (findings item 103,
  `sec_13dg_text._is_voting_pact`). Absent on a node written before 2026-11-11.
- **`name_normalized`** — the matching key carries the issuer, `voting group <issuer>`,
  so two blocs of one size never share it.
- **`search_text`** — name + the issuer's name: "anheuser voting" finds it.
- **`description`**.
- **`type`** — always `voting_group`: the API's node kind, which the client draws and
  labels by; the vertex type says the same thing to the database.
- **`member_keys[]`** — the roster, `cik\|name` per party. It names parties without a
  record of their own, so no answer carries it (`database.PRIVATE_PROPERTIES`); whoever
  counts with it asks for it by name (`voting_groups.rosters`). It is the group's identity: a
  filing with ≥ 2 shared members and ≥ 50 % of the smaller roster is the same group, see
  *Voting groups* below.
- **`continued_days[]`** — the filing days of the statements the group's own statement
  says it continues (the original schedule and its earlier amendments, as the amendment's
  note lists them). How an older statement of the same schedule, filed by another lead,
  is known as this group's (findings item 335); empty for an original schedule and on a
  node written before 2026-12-22.
- **`amendment_no`** — that statement's number among the amendments of its schedule; none on
  an original schedule and where a typed cover states none. The other half of telling which
  schedule a statement is of (findings item 383).
- **`statement_days[]`** — the filing days of the statements read for the group, the
  newest and every older one met. What a membership's `until` and `since_basis` are worked
  out from (findings item 339, *Voting groups → Membership over time*).
- **`source_id`**, **`created_at`**, **`last_scraped_at`**.

### Source

One node per source — the `ScraperSource` toggle node it used to sit beside is folded
in.

- **`id`** — **stable**, the same on every instance: `gleif`, `sec-edgar`, `uk-psc`,
  `wikidata`, `opencorporates`; `peer:<slug>` for a federation peer; the slug of the
  name for a manual one. It was a random uuid per database until 2026-10-24, which made
  a claim's `source_id` meaningless outside the database that minted it.
- **`name`**, **`url`**, **`type`** (register / knowledge_base / peer / …),
  **`credibility_score`**.
- For a catalogue source its switches: **`registry_key`** (the catalogue key,
  `sec_edgar`, `bods_gleif`, … — the toggle name in the API), **`enabled`**,
  **`data_mode`** (`full` / `claims_only`), **`kind`**, **`description`**.
- For peers also **`verified`**, **`key_id`**.

### Claim

**What one source asserts about one relationship**; see *Claims: per-source provenance*
below.

- **`claim_key`** (UNIQUE), **`kind`** (owns/role/succession), **`from_id`**,
  **`to_id`**, **`source_id`**.
- **`stake_percent`**, **`voting_power_pct`**, **`ownership_type`**, **`role`**,
  **`since`**, **`until`**.
- **`source_url`**, **`source_date`**, **`credibility_score`**, **`first_seen_at`**,
  **`last_seen_at`**.
- **`filing_type`** — which KIND of record asserted it: "13F", "13G/A", "RR", "PSC",
  "10-Q XBRL", "DEF 14A", "DEFC14A", and on a seat claim "Form 4", "Form 3", "Form D" or, for a
  departure, "8-K". The Sources panel shows it beside the source name. The SEC seat
  claims carried none until 2026-10-25 — 208 on dev; the next scrape of a company
  rewrites its claims with the form.
- **`until_source_url`** + **`until_read_from`** — a seat claim's departure, when
  another record than the appointment stated it. **`until_read_by_model`** names the
  language model whose reading of that record counts, where it is not our own.
  - A close **updates** the source's own claim for the position: it keeps the
    appointment's `source_url`, `read_from` and `filing_type` and gains the departure's
    citation and grade.
  - A source that never asserted the seat gets a claim stating only the end.
  - A re-read that brings no end and the same start — a Form 4 after an 8-K — keeps the
    end; a different start is a new spell and replaces it (`claims._END_KEPT`).

One claim per (kind, pair, source), with two exceptions keyed apart:

- a role claim carries its canonical role;
- an owns claim read from an acquirer's XBRL business-combination facts (`filing_type`
  "10-K XBRL" / "10-Q XBRL") sits beside the same source's Exhibit 21 claim for the pair
  — the list says "held at year-end", the deal says "bought on this day for this much".

### Rows the scrapers keep

#### `ScrapeRun`

The scrape run log (capped).

- **`id`**, **`source`**, **`target`**, **`started_at`**, **`finished_at`** (once
  finished), **`total`**.
- **`status`** — running/ok/failed/skipped/partial. `partial`: written, but a section
  was lost to the network, named in `error` (findings item 41).
- **`error`** — only on a failure; on a `run-all` row, the sources that errored. An `ok`
  or `partial` SEC row also notes `N request(s) lost to the network` here when single
  requests were lost (findings item 45).
- **`reason`** — why an on-demand run happened: absent, incomplete, stale, forced….
- **`entity_id`** — the company the run resolved; every per-company runner sets it, a
  bulk run has none.

What is not known is absent, never `''`: the row was created with empty strings in
`finished_at`, `error` and `entity_id` until 2026-10-25.

#### `ScrapeMiss`

An on-demand search that found nothing.

- **`key`** — normalised company name + `|` + ISO-2 country, or an empty country for an
  unrestricted search; UNIQUE.
- **`missed_at`**.

Why: the freshness gate protects the sources by looking at the *company*
(`last_scraped_at`, `scrape_depth`), and a search that found nothing has no company to
hang that on, so every repeat used to ask every source the same hopeless question again.

- Honoured for `SCRAPER_ONDEMAND_COOLDOWN_HOURS`, cleared by a later successful scrape
  of the same name+country; expired rows are deleted when next looked up.
- The country is part of the key because France having no "Alphabet" says nothing about
  Germany.

#### `GeoCache`

An address→coordinate cache, so a shared registered-agent building is geocoded once
rather than once per company registered there (24 dev companies share one Wilmington
address).

- **`query`** (the cleaned address, UNIQUE), **`lat`**, **`lng`**, **`precision`**,
  **`checked_at`**.
- Misses are cached too, with the date, and retried after 30 days: re-asking Nominatim
  about an address OpenStreetMap does not have is the most wasteful thing the geocoder
  can do, and a permanent "no" would be a lie.
- Mirrored to the shared object store (`geocode/<sha256 of the address>`, one JSON
  object each) so the answers — misses included — survive a database rebuild and are
  shared by every environment; a table miss reads through to the bucket and refills the
  table.
- Both lookup paths use it: free-text addresses keyed by the cleaned string,
  **structured** ones (street / city / postcode / country in parts, the preferred path)
  keyed `structured:<part>=<value>|…` in a fixed order.
- Why the structured key: until 2026-10-05 the structured path had only an in-process
  dict, so every rebuild re-asked Nominatim for each distinct address at one a second
  (2,740 lookups, 36 minutes on the test import).

#### `SourceCall`

How often the backend asked each outside source and how often the shared bucket answered
instead (since 2026-11-07, `app/source_calls.py`).

- **`key`** — `day|source|kind`, with `|what` appended for a typed request; UNIQUE.
- **`day`** — UTC, `YYYY-MM-DD`, indexed.
- **`source`** — `sec-edgar`, `gleif`, `wikidata`, `wikimedia`, `nominatim`,
  `companies-house`, `opencorporates`, or `bucket:<prefix>` — `bucket:edgar`,
  `bucket:geocode`, `bucket:images`.
- **`kind`** — a network call's answer or a bucket operation:

  | `kind` | Meaning |
  |---|---|
  | `ok` | < 400 |
  | `4xx` | not there (404, 410) |
  | `refused` | any other 4xx but 429 — the request itself is not accepted (since 2026-11-21; before, part of `4xx`) |
  | `429`, `5xx` | as the status says |
  | `error` | no response |
  | `hit`, `miss`, `put`, `delete`, `list`, `error` | a bucket operation |

- **`what`** — the request type, since 2026-11-23. For `sec-edgar` one of `filer-record`
  (the submissions document), `filer-record-page`, `filing-document`, `filing-folder`,
  `filing-feed` (one filer's filings by its CIK), `company-search`, `person-search`,
  `full-text`, `xbrl`, `insider-page`, `tickers`, `name-list`, `other`
  (`source_calls.request_type`, read from the URL). Empty for every other source and the
  bucket, and on rows written before.
- **`count`**, **`last_seen`**.

How it is counted:

- Network calls are counted in the httpx transport, so every call site is covered, each
  retry included. The source is the host (`SOURCE_HOSTS`, a closed map — the database,
  the mail provider and federation peers are not counted).
- Counted in memory and flushed each minute and at process exit by the API and every
  `manage.py` command (`SOURCE_CALLS_ENABLED`, on by default). No user in it.
- One row per (day, source, kind, request type): a reader that wants a source's calls
  sums over the rows (`GROUP BY source, kind`), as all of them do.
- Read by `manage.py source-calls`, the weekly digest and the rebuild kit; pruned after
  365 idle days with the analytics counters.

### Analytics counters

| Label | Key properties | Notes |
|---|---|---|
| `SearchDemand` | `key` (normalised query + `\|` + ISO-2 country, UNIQUE), `query`, `country`, `searches`, `zero_results`, `selected`, `first_seen`, `last_seen` | one row per question asked, never per person asking. `zero_results` is the useful one: demand the graph could not answer, in demand order. Pruned after 365 idle days |
| `UsageCounter` | `key` (an allow-listed event name, UNIQUE), `count`, `first_seen`, `last_seen` | feature usage and clicked result positions (`result.rank.3`). The key space is closed because a public endpoint feeds it |
| `EndpointStat` | `key` (`METHOD route-template status-class latency-band`, UNIQUE), `count`, `last_seen` | request health. Keyed on the route **template**, never the path, so no record id is ever a key |

### Users, peers and the merge log

| Label | Key properties |
|---|---|
| `User` | `id`, `email`, `password_hash`, `role` (admin/contributor/viewer), `language` (UI language at registration — emails to this person are written in it) |
| `Peer` | `id`, `name`, `base_url`, `credibility_score`, `auth_token`, `public_key`, `enabled` — a trusted federation peer |
| `MergeLog` | `id`, `kind` (`person`/`entity`), `keep_id`, `keep_name`, `dup_id`, `dup_name`, `at`, `count`, `reason` (person merges: why — the scan's line or `manual`), `evidence_url` (the filing that shows the two to be one, where one does), `snapshot_id` + `undone_at` (person merges: the undo's picture, and when it was used) — merge history, deduped by (keep, dup_name) so a re-scraped duplicate bumps `count` rather than adding a row. `kind` keeps the two logs apart |
| `MergeSnapshot` | `id`, `kind` (`person`), `keep_id`, `dup_id`, `survivor_id` (the kept person's id after the merge), `keep_name`, `dup_name`, `at`, `reason`, `payload` (JSON: both persons before and the survivor after — node, edges, claims, stake rows, references, forwarded ids), `undone_at` — what `merge_undo.split` reads to undo a person merge; one row per merge, kept while the merge stands (an undo removes `payload` and keeps the row); `confirmations` (JSON list: when, `edit`/`suppress`, field names) records every removal on the merged person that went ahead with "the merge is right" |

### What a delete removes

`DELETE /persons/{id}` and `DELETE /entities/{id}` delete the node with its edges, and
then every row that names the node **by id** — rows no edge holds, which a
`DETACH DELETE` alone leaves behind (`app/node_forget.py`, findings item 129):

| Row | Named by | Why it goes |
|---|---|---|
| `Claim` | `from_id`, `to_id` | what each source said about it: role, stake, source link |
| `StakeHistory` | `from_id`, `to_id` | earlier stated stakes |
| `IndustryCode` | `entity_id` | a company's codes |
| `Flag`, `Pin` | `node_id`, `from_id`, `to_id` | a flag's note is free text about the node |
| `MergeLog` | `keep_id`, `dup_id` | holds both names in plain text |
| `MergeSnapshot` | `keep_id`, `dup_id`, `survivor_id` | the undo's stored copies |
| `MergedId` | `new_id`, `old_id` | the ids it had before would forward to nothing |
| stored image | `media/<kind>/<id>.*` in the object store | portrait or logo with its credit |

- The ids the node had before (the losers of merges it survived, the id it carried
  before it learned a register's) are cleaned with it: the merge log names a merge by
  them.
- A `ScrapeRun` line stays as the record of what was scraped and loses its
  `entity_id`, and a person's name (below).
- `GeoCache` is keyed by address text, not by node, and is not touched.
- The route answers with `removed`: the count per type. Every column read is indexed, so
  the cleanup is a handful of lookups at any size.

**A person's name** also stands in texts of other records, without the id. Those are read
before the node goes, so that a delete which broke off can be repeated:

| Where | What happens |
|---|---|
| `co_filers` of an SEC claim and of its holding | the entry goes, the other co-filers stay |
| `VotingGroup.member_keys`, `name`, `description`, `search_text` | the party goes from the roster; a group called after the person becomes "Joint filing · N parties"; a group with no other party is deleted |
| `counted_in…` of a holding beside the person's | the mark goes; of a mark about another holder only a quote that names the person |
| `ScrapeRun.target` | "(deleted)" |
| `SearchDemand`, `SearchWeek`, `ScrapeMiss` | a row for the name is deleted |

- Whose name it is, is the rule of the suppression guard (`app/mentions.py`): the SEC number
  where there is one, else the name. A name that is word for word another record's at the
  same company or in the same group (a namesake, a family trust) stays with that record,
  unless the deleted person was tied to the place under that very name too.
- **What stays**: a company's name where another record's filing states it; a record of its
  own that is only called after the person; a flag's note about another record, which
  moderators read.
- Deleting a company deletes the 13D filing groups that report a holding of it: they say
  nothing else.

**A `Suppression` is kept.** A delete does not last: the next import writes a record
with a register id again, and the suppression is what keeps it from showing. Deleting it
with the node would un-hide the record on its return. To make a record stay away,
suppress it; the delete only removes what is stored now.

## Relationships

| Pattern | What it is |
|---|---|
| [`(Entity\|Person)-[:OWNS]->(Entity)`](#owns) | a holding |
| [`(Person)-[:HAS_ROLE]->(Entity)`](#has_role) | a seat |
| [`(Entity\|Person)-[:MEMBER_OF]->(VotingGroup)`](#the-other-edges) | a party of a 13D filing group |
| [`(Entity)-[:RELATED_TO]->(Entity)`](#the-other-edges) | two managers on one 13F cover |
| [`NOT_DUPLICATE`](#the-other-edges) | two nodes confirmed to be different |
| [`(Entity)-[:DUAL_LISTED_WITH]->(Entity)`](#the-other-edges) | share classes of a dual-listed company |
| [`(Entity)-[:SUCCEEDED_BY]->(Entity)`](#the-other-edges) | corporate succession or rename |

Vertex/edge types and lookup indexes are created idempotently on startup and via
`python manage.py init-schema` (see *Schema & indexes* in
[`operations.md`](operations.md#schema--indexes)).

### In force today

A relationship holds today while it has no `until`, or one that **lies ahead**: a company
reports in December that its CFO leaves on 11 February. The seat carries the day at once,
and stays among the company's current people until then. On the day itself it is over.

- **One rule**, `app/db/edge_filters.py`: `not_ended()` as a condition in Cypher and in SQL,
  `has_ended()` for a value that was read. `until IS NULL` alone means only that no end is
  known. `tests/test_announced_end.py` fails when a module outside the scrapers answers
  "what holds today" with it.
- The day is the UTC day, and the present equals `as_of` = today.
- **An announced end is not the last word.** A newer filing of the company moves it to an
  earlier or a later day. The person's own "Former …" Form 4, a death, the end of the
  company and a contributor's correction replace it by theirs. An older filing does not,
  nor the same one read again. A Wikidata item moves the end it stated itself, never another
  source's.
- **The writers of holdings still look for an edge without an end** when they ask which edge
  a pair has (`graph_writer._upsert_owns`, `sec_writer._upsert_owns_sec`, the PSC register's,
  the 13D/G passes). Only GLEIF states a holding's end ahead, once in its whole file of
  2026-12-26 (until 2065). A second source naming that pair would draw a second edge.

Why (findings item 415): an announced end used to count as an end. HubSpot's page left its
CFO out two months before the day of leaving, while a journey to the same date still showed
the seat as held.

### OWNS

`(Entity|Person)-[:OWNS]->(Entity)`.

#### The stake and its counts

- **`stake_percent`** — the economic holding; for SEC 13D/G re-divided by the issuer's
  newest stated total of the same class, see `denominator_date`.
- **`shares`** / **`shares_outstanding`** — the counts behind it. For a 13D filing group `shares`
  is how many its parties own, `voting_shares` how many they vote (findings item 394).
- **`denominator_date`** — the filing date `shares_outstanding` comes from when it is
  newer than the holder's own filing; unset otherwise. For a Form 4 holding, the date of
  the issuer's cover whose per-class count the stake is of.
- **`filed_stake_percent`** — what a 13D/G statement filed, set only beside a recalculated
  `stake_percent` or, for a filing group, `bloc_percent` (`denominator_date` set): the
  holder's own percent, of the class as it was then. What the holder reported and the
  issuer knew — the rule that reads the issuer's table judges a holder by it (findings
  item 250). The page shows it as *As filed*.
- **`share_class`** — the security the count is of. A Form 4 stake is a percent of that
  class's own count, never of another class's.
- **`company_percent`** / **`company_shares`** / **`company_as_of`** / **`company_partial`** — for an issuer
  with several classes of ordinary shares, a foreign one too: `shares` as a percentage of
  ALL of them, the denominator (with the shares this holder counts and nobody has issued
  yet) and the day the issuer counted it. Derived by the finishing step
  `mark-company-shares` and at the end of a scrape, beside the filed `stake_percent`
  which stays a percentage of one class; cleared by the SEC writer with another
  statement. Unset for a one-class issuer, a holding without a count, a stale one, a
  count older than a split, classes of unequal weight — see `sec-edgar/13dg.md`, *The
  share of the whole company*. What the holder has of the issuer's other classes is in it
  (`other_classes`); `company_partial` is true where nobody says how much of another class
  that is traded the holder has, so the share is an "at least".
- **`other_classes`** — what the holder has of the issuer's OTHER classes of shares, beside the
  one its 13D/G or its row in the ownership table is about, by its own quarterly list or by a second
  13D/G: one JSON text, read and written by `app/other_classes.py`. A row for each other class that is traded:
  `class` (its title on the issuer's cover), `shares` (0 where the list names none),
  `percent` of the class, `day` and `url` of the list, `partial` where the list is known to
  carry only a part. `{"class", "own": true}` names the class the statement is about, where it
  took the number of its security to tell. A row with a `form`
  ("13D/A") is from another statement of the holder's, `day` and `url` are that one's, and it
  counts where the list says nothing of the class; `counted` where the holding's own count
  has these shares too. Unset where nobody could be asked. Set by the finishing steps
  `mark-own-lists` and, the rows with a `form`, `mark-company-shares`; kept by the SEC writer while the
  holder's statement is about the same class. See
  [13f.md](sec-edgar/13f.md#what-a-holders-own-list-adds-to-a-statement-in-force) and
  [13dg.md](sec-edgar/13dg.md#the-second-schedule-of-a-holder).
- **`own_list_day`**, **`own_list_url`**, **`own_list_shares`**, **`own_list_percent`**,
  **`own_list_class`**, **`own_list_partial`**, **`own_list_why`** — what the holder's own
  quarterly list (its Form 13F) says of a holding whose 13D/G, or whose row in an ownership
  table, speaks for today no more, and of one whose 13D/G is in force and from before the list
  (findings item 493). They stand beside the statement, which keeps every field it
  had; a holding that has them is not dimmed, and the page shows their figure first. One unit,
  written and taken off together by the finishing step `mark-own-lists`
  (`app/scraper/own_lists.py`), kept by the SEC writer with the same statement only. The line of
  a joint filing has what its filer's has, where the two are from one filing and count as many shares:
  - `own_list_day`, `own_list_url`: the last day of the list's quarter, and the list;
  - `own_list_shares`, `own_list_percent`, `own_list_class`: the company's shares on it, of all
    classes together, over all the company's shares; the titles the list gives them. No
    percentage where it rounds to 0.0. No count either where the statement is as new as the list:
    then its own figure stands, and the list says only that the shares are still there. Whoever
    reads the block asks whether `own_list_shares` is set;
  - `own_list_partial`: true where the list is known to leave out a part of what the holder
    reports, so the figure is an "at least";
  - `own_list_why`: the `stale_reason` the holding would have without the list, and gets back
    when a later list takes its word back. Unset where the statement is in force.

  See [13f.md](sec-edgar/13f.md#what-a-holders-own-list-says-of-its-old-reports) and, for the
  statements in force, [what it says beside these](sec-edgar/13f.md#what-a-holders-own-list-says-beside-a-report-in-force).
- **`merger_percent`** / **`merger_target_percent`** / **`merger_target_name`** /
  **`merger_day`** / **`merger_source_url`** — an ESTIMATE of what a holder of both
  companies of a share merger holds of the merged one, where its 13D/G statement is from
  before the closing: the recalculated `stake_percent` plus its part of the shares the
  acquirer issued — the percentage its last statement about the target gave
  (`merger_target_percent`, with that statement's link), across the merger of
  `merger_day`. Derived by the finishing step `mark-merger-estimates` and at the end of
  the issuer's scrape from its `sec_deals`, beside `stake_percent`, which stays the recalculated number; cleared by
  the SEC writer with the holder's next statement. The ownership reading shows and adds
  it, marked `basis: "merger"` — see `sec-edgar/13dg.md`, *The estimate across a share
  merger* (findings item 309).
- **`held_shares`** / **`held_percent`** — of a Schedule 13D/G's count, the shares the
  holder holds (issued shares, without the warrants, options and notes its beneficial
  ownership counts as well), and them over the class's total. From a checked reading of
  the statement's explanation (`statement_explanations`), or by the holder's own quarterly
  list, never estimated; unset where nobody knows. A filing group's are of the parties' own
  count (`shares`). The ownership reading adds a company's
  holders up with these ([13dg.md](sec-edgar/13dg.md#the-shares-that-are-held)).
- **`held_day`** / **`held_url`** — set where the two above are those of the holder's newest
  quarterly list (its Form 13F): the last day of its quarter, and the list.
  **`filed_held_shares`** is then the statement's own count, where it states one and the list is
  the later word. Written and taken
  off with them by the finishing step `mark-own-lists`, kept by the SEC writer with the same
  statement only ([13f.md](sec-edgar/13f.md#how-many-of-the-shares-a-statement-counts-are-issued)).
- **`counts_unissued`** — true where the words of a Schedule 13D/G say that its count may hold
  shares still to be issued, from warrants, options or notes, a filing group's as well. True or
  unset; written by the SEC writer with the statement, and gone with the next one. Whether any
  are in it, and how many, say `held_shares`.
- **`security_kind`** — what the percentage is a percentage OF, where it is not the
  company's own shares: `fund_series` (one fund of an umbrella trust), `preferred`,
  `debt`. Read off `share_class` (on a typed cover the name on the issuer's line, where the
  title does not say it) — and the issuer's name, for a fund — by the SEC writer
  with every write (`app/scraper/security_kind.py`); unset for ordinary shares and for a
  title that does not say. A vocabulary the database enforces. Such a holder is listed
  with its label and is in no figure of the ownership summary, which counts them in
  `other_security_owners`
  ([13dg.md](sec-edgar/13dg.md#a-percentage-of-another-security)).
- **`stake_is_upper_bound`** — the statement gives its percentage as a CEILING: "Less
  than 5%" on a closing 13G/A. `stake_percent` keeps the number the filing wrote; this
  says the holding is under it. True or unset; set by the SEC writer with every write of
  the holding (a later statement with a figure, a Form 4 or the issuer's table clears it),
  never beside a recalculated stake. On the claim and on the `StakeHistory` row too. Such
  a holder is shown "< 5 %", is under the 5 % line for every rule that asks, and is in no
  figure of the ownership summary, which counts them in `upper_bound_owners`
  ([13dg.md](sec-edgar/13dg.md#a-percentage-stated-as-a-ceiling)).
- **`count_contradicts_percent`** — the statement's share count and its percentage cannot
  both be true: together they give the class a hundred times the shares its issuer counted
  at the time, or a hundredth, and another holder's numbers bear the issuer's count out. A
  slip of the filer's, and the filing does not say in which of the two numbers, so both
  stay as filed. True or unset; a verdict on one statement and its count — every later SEC
  write of the same two keeps it, the next statement gets its own. On the holding only.
  Such a holder is shown dimmed with the word "numbers disagree", gets no share of the
  whole company and no merger estimate, and is in no figure of the ownership summary,
  which counts them in `contradicted_owners`
  ([13dg.md](sec-edgar/13dg.md#a-count-its-own-percent-contradicts)).
- **`event_date`** — the day a 13D/G cover states its numbers as of: the *date of
  event*, not the filing date `source_date`.
- **`cover_cusip`** — the issuer's CUSIP as THIS 13D/G statement's cover states it: the
  holder's typing, kept as evidence for the issuer node's `cusip` and for the securities
  bridge when two registrants claim one security (findings item 178).
- **`co_filers`** — the other reporting persons of a joint 13G, on the one holding the
  graph draws from the filer of record: a JSON text, `[{"name", "type", "shares",
  "percent"}]` in the filing's order — `type` the cover's type code(s), `shares` and
  `percent` the co-filer's own figures only where its count is not the holding's. The
  statement's words, not nodes; set or cleared with every SEC write of the edge, also on
  the source's claim. The profile endpoints serve it decoded, as a list (findings item
  241; `sec-edgar/13dg.md`, *The co-filers of a joint 13G*). Where the holding states more
  than the filer's own line the list opens with that line, without a name: `{"own": true,
  "shares", "percent"}`, served as `own_line` (item 385; *Whose figure a joint 13G's holding
  states*).
- **`voting_power_pct`** — voting rights, kept separate from the stake; from BODS
  `votingRights` interests and DEF 14A proxies.
  - For a 13D/G holder: the figure the issuer's ownership table states, kept by the
    table pass beside the statement's stake.
  - For a 13D filing group: what that table states for the party that speaks for it
    (`sec-edgar/13dg.md`, *What a group votes*).
- **`bloc_percent`** — what the parties of a 13D filing group hold together by their
  statement (`sec_13d_group`), or what one party to a voting agreement reports of the
  bloc: a percentage of ONE share class, with its count in `voting_shares`. No share of the
  votes: TPG's founders report 54 % of the Class A stock and cast 93.7 % of the votes. With
  one class of shares the two are the same number, which the voting reading says
  (`stake_views`, basis `bloc`). It stood in `voting_power_pct` until findings item 378.
  - On the group's own holding it is also what the group owns, less the shares of others the
    parties only vote (`stake_figures.owned_together`): AB InBev's nine vote 52.3 % and own
    39.0. `stake_percent` stays empty there (`sec-edgar/13dg.md`, *A group's line on the page*).
  - On a party's holding it says nothing of what the party owns.
- **`interest_types[]`** — BODS interest kinds behind the edge:
  shareholding/votingRights/appointmentOfBoard/….
- **`ownership_type`** — see *The `ownership_type` vocabulary* below.

#### Structure

- **`direct_or_indirect`** — from GLEIF RR-CDF: `direct` = directly-consolidated parent,
  `indirect` = ultimate parent. Also `direct` from an SEC Exhibit 21 that draws its
  tree, then with **`structure_basis`** = `ex21_indent` / `ex21_heading` / `ex21_column`
  / `ex21_stated` saying how the place was read. A stated GLEIF marker has none and is
  never overwritten by an inferred one.
- **`also_ultimate`** / **`ultimate_since`** / **`ultimate_until`** — see *One edge per
  pair* below.
- **`shortcut`** — set by `manage.py mark-shortcuts`: this indirect edge duplicates a
  path of **current** direct edges (an ended chain proves nothing). Edges marked `true`
  are excluded from the full-profile owners/subsidiaries lists **and their counts**, so
  the panel and the graph agree; `false` means unproven and it is kept.

#### Dates and the end

- **`since`**, **`until`** — an end may [lie ahead](#in-force-today).
- **`until_reason`** — how the source says it ended:

  | Value | When |
  |---|---|
  | `gleif_inactive`, `gleif_dropped`, `ceased`, `withdrawn` | the source's own end |
  | `reported_by_parent` | the filer's parent reports the same company in a newer 13D/G of its own — or the issuer's ownership table names the parent by the name the filer gave up to it (`sec_writer.close_reported_by_parent`, findings items 34 and 469 — docs/sec_edgar_scraper.md) |
  | `reported_by_co_filer` | a later joint 13D/G speaks for the filer, or for the party whose line its report stated — then with `until_source_url` citing that report (`joint_reports.taken_over`, `sec_writer.close_reported_by_parent`, findings item 385) |
  | `class_ended` | the shares a 13D/G statement, a row of the issuer's ownership table or an insider's Form 4 is about ceased to exist — a merger's Form 25-NSE under Rule 12d2-2(a), a takeover's Form 15 with at most two holders of record — then with `until_source_url` citing that form (`sec_writer.close_at_class_end`, findings item 99). Where the issuer is held on through its other classes, the holdings that name the ended one (findings item 351) |
  | `not_in_issuer_table` | the issuer's newest proxy table (DEF 14A / DEFC14A / 10-K/A) no longer names the holder among its 5 % holders — the date is the table's filing, an upper bound. Never somebody in office at the issuer, nor a person where neither the table's rows nor their own filings say who the issuer's people are (`table_pass.close_absent_from_table`, findings items 99 and 386) |
  | `not_in_own_list` | the holder's own quarterly list (Form 13F), which had named the shares, does no longer — the date is the last day of the first quarter without them, an upper bound, with `until_source_url` citing that list. It does not say how the shares left: sold, given to clients, or moved to another manager (`app/scraper/own_lists.py`) |
  | `holder_is_subsidiary` | the holder has become the issuer's own subsidiary, by its Exhibit 21 or GLEIF's record — the relation's stated start, else the list's day, an upper bound, with `until_source_url` citing the list (`sec_writer.close_held_by_subsidiary`, findings item 99) |
  | `passed_to_estate` | the holder died and their estate, filing under the number that was theirs, reports the shares since — the date is the one its first statement gives, then with `until_source_url` citing it (`sec_writer.close_passed_to_estate`, findings item 341) |
  | `dissolution` / `merged` / `split` | no source said so and either company's `dissolved_on` ended it (`app.dissolution`; the company's `end_kind` picks the word), then with `until_source_url` citing the record that stated the dissolution when the rule knows it |

- **`until_source_url`** — the record a rule took the end from, where it has one: the
  Form 25, the table, the estate's statement. It goes with the end, in a merge of two
  entries too, and both go when a newer reading opens the holding again or ends it on
  another day (findings item 386).
- **`source_id`**, **`source_url`**, **`source_date`**.

#### Counted in another holder's row

**`counted_in`** (+ `counted_in_extent` `full` / `same_block`, `counted_in_basis`
`stated` / `inferred`, `counted_in_quote`, `counted_in_via`, `counted_in_model`,
`counted_in_source_url`, `counted_in_read_from` `table` / `statement`).

The issuer's own ownership table — or, for `statement`, another holder's own Schedule
13D/G or Form 3/4/5 (`app/scraper/statement_overlaps.py`) — says this holder's shares
are counted in another holder's row. The properties hold that owner's id, how
completely, whether a footnote says it outright, the footnote's words, the table rows in
between, the language model that read it and the filing.

Set and cleared as a unit by the table pass from answers checked against the filing,
`table_pass.mark_counted_in`. The stake stays as filed and the total leaves it out —
docs/sec_edgar_scraper.md, *The table's footnotes*.

#### What is derived, not stored

Free float / >100% conflicts aren't stored: the full-profile endpoint derives them from
the disclosed stakes on read (`ownership` summary). Not added to the total:

- **An `indirect` stake beside a direct owner's stated stake** — it is held through
  somebody else's shares. Heineken N.V.'s ultimate-parent 100 % beside the direct
  parent's 100 % made 200 % (findings item 101).
- **A holder marked `counted_in` another listed holder's row** — Warner Music's Class B,
  99.8 % + 99.3 % + 33.3 %.
- **A `stale` holding** — its last stated percent is of a day long past and no source
  confirms it: Dick's Sporting Goods read 114.4 % with eight of them, 89.4 % without
  (findings item 171). `stale_owners` / `stale_pct` say how many and how much.

The free float is still what is left after every holder known, stale ones included.

#### The `ownership_type` vocabulary

`ownership_type` is a closed vocabulary, defined once as `OwnershipType` in
[`app/models/relationship.py`](../backend/app/models/relationship.py) and derived by
`derive_ownership_type` in [`app/scraper/mapper.py`](../backend/app/scraper/mapper.py):

| Value | Meaning |
|---|---|
| `full` | >= 99% — essentially wholly owned |
| `majority` | > 50% — outright control |
| `controlling` | >= 20% — significant blocking minority |
| `minority` | > 0% — passive stake |
| `unknown` | owner known, stake undisclosed — the most common case, and deliberately not guessed |

- The stored type is the SOURCE's reading. The API also serves, per holding, the type
  each of the two readings makes (`relationship.views.ownership.type`, `.voting.type` —
  `app/stake_views.py`): the edge's own where the reading's percentage is the filed one,
  the thresholds above where it is the share of the whole company or the voting power.
- A value arriving from outside (the manual create endpoint, a moderator pin) is
  validated against this set at the API boundary.
- `free_float` is **not** a stored value: the widely-held remainder is derived on read
  as `free_float_pct`, because nobody holds the free float.

### HAS_ROLE

`(Person)-[:HAS_ROLE]->(Entity)`.

- **`role`**, **`since`**, **`until`**, **`source_id`**, **`source_url`** — an end may
  [lie ahead](#in-force-today).
- **`source_date`** — the start when stated; an **undated** seat is dated by the scrape
  day — the source lists it as current then — so time travel shows it from that day
  rather than dimmed in every year.
- **`until_source_url`** — cites the record that stated the end when it is not the one
  that drew the seat (an 8-K Item 5.02 after a Form 4). The seat keeps its own
  `source_url` and `source_date`; until 2026-10-25 the closing filing's replaced them.
- **`until_reason`** — why a seat ended when **no source said so**: `death`, or
  `dissolution` / `merged` / `split` (see below).
- **`form4_asked_at`** (since 2026-11-24) — when EDGAR was last asked for the holder's
  own Form 4s at the company. Bookkeeping of the seat-holder pass, which asks fifteen
  per run in turn (`runner_sec._seats_to_ask`, findings item 154); set on every open
  seat of the person there, carried by a merge, absent until the first ask.

#### One position, one seat at a time

- An assertion is about the seat whose period it touches — the same canonical role, open
  or a closed spell it falls into (`app.roles.periods_overlap`).
- The seat keeps the earlier of the two starts (`combined_start`; the finer of one date
  at two precisions).
- A second spell needs the first one ended.
- An end a source states later (a Wikidata end time, an OpenCorporates resignation)
  closes the open seat, but never one that began after it — the same guard as SEC
  departures. A seat whose end was only announced counts as the one held: a later Form 4
  refreshes it and leaves the day.

Why: two different days used to be two seats, so a Form 3 filed days after Wikidata's
appointment day drew a second "Director" row (fixed 2026-10-25; the merges fold seats
the same way).

#### A seat ends no later than its holder's death

A person's death date (Wikidata P570) closes every open seat on that day, one whose end was
announced for later among them (`until_reason = death`), except:

- a founder's (a founder is not a seat that ends);
- a seat the source dates after the death (its error, left open and reported).

The person writer applies it when a death date arrives, the seat writers when they open
a seat for someone already dead, and a merge of two entries when one brought the date and the
other the seat (findings item 449; an undo opens the seat again, with the person it belongs to).
An end the rule gave rests on that date: corrected or cleared on the edit form, the seats follow it.
The source's claim is left as stated: it named no end, and the claim is what the source said.

Why: two dev directors sat on open boards years after their deaths before the rule
(2026-10-25).

#### Nothing of a dissolved company stays open

`app.dissolution`, the same rule from the company's side: its seats end on
`dissolved_on` with `until_reason` `dissolution` / `merged` / `split`, founders
excepted; the company's `end_kind` picks the word.

### The other edges

| Pattern | Properties |
|---|---|
| `(Entity\|Person)-[:MEMBER_OF]->(VotingGroup)` | `since`, `since_basis`, `until`, `source_id`, `source_date`, `last_scraped_at` — a party of a 13D filing group pointing at the group that holds the bloc (`sec_writer._upsert_group_membership`). Dated since findings item 339: `since` and `source_date` are the filing days of the oldest and the newest statement read that names the party, `until` the day of the first statement after that one — the one that no longer names it; null while the group's newest statement does. `since_basis` is `oldest_statement` (a lower bound: the oldest statement read for the group names the party) or `newly_listed` (an older one was read and does not — the party joined). See *Voting groups → Membership over time*. Its own edge type since 2026-10-26 (RELATED_TO {relation: group_member} before); a merge carries it (`maintenance._migrate_membership`), one edge per group, the two lines of one party folded into one membership. The older statements come from the scrapes and from `write-group-history`, which reads every Schedule 13D since December 2024 on a company with a group (option B1, docs/sec-edgar/13dg.md) |
| `(Entity)-[:RELATED_TO]->(Entity)` | `relation` (the one value left is `affiliate`: two managers named on one 13F cover page, `runner_sec_filings._upsert_affiliate` — "reports 13F holdings alongside", never ownership), `source_id`, `source_url`, `source_date`, `last_scraped_at`. No person-to-person relation is drawn by anything |
| `(Person)-[:NOT_DUPLICATE]->(Person)`<br>`(Entity)-[:NOT_DUPLICATE]->(Entity)` | `at` — marks two nodes confirmed to be *different* (keep-separate). The entity dedup checks these **per pair**, not per group: a third same-named company must not drag a node someone explicitly separated into a destructive auto-merge |
| `(Entity)-[:DUAL_LISTED_WITH]->(Entity)` | links share classes of a dual-listed company |
| `(Entity)-[:SUCCEEDED_BY]->(Entity)` | corporate succession/rename, directed predecessor → successor (e.g. Twitter → X Corp.); from Wikidata P1366/P1365 (with `since` from the P585 qualifier) and from GLEIF LEI-CDF (MERGED/DUPLICATE → `SuccessorLEI`, keyed `lei:{LEI}`). `since`, `source_id`, `source_url`, `source_date` |

### Wikidata dates

Owners (P127) and subsidiaries (P355) are read as **statements** with their start/end
qualifiers (P580/P582):

- a current one is best rank;
- an ended one is kept as history even when it is not (a former owner beside a preferred
  current one);
- an open non-best one is left out as `wdt:` did.

Several statements fold to the earliest start, ended only when every one has.

- Dates keep their precision (`wikibase:timePrecision`): a year is `YYYY-00-00`, a month
  `YYYY-MM-00` — Wikidata's own January 1st is not the source's day. A person's birth and
  death too since findings item 372: 69 of dev's 347 birth dates are a year alone and stood
  as 1 January. A decade or a century ("20th century", written 2000-01-01) is no date, and of
  several statements of the best rank the fullest counts, of two equally full the later.
- The generic writer writes an ended statement as its own closed edge and combines the
  start of a current one; an undated assertion is dated by the scrape day.
- Ownership is claims-only on this deployment, so the claims carry these dates; the
  edges do whenever the source draws.
- Founding dates from scrapes (Wikidata `founded`, OpenCorporates' incorporation date)
  only move **earlier**, like the bulk importers'.

## Shared registered addresses — the letterbox view (derived, not stored)

A registered office is often an agent's door rather than where a company is run. On dev,
99 companies give "c/o Corporation Service Company, 251 Little Falls Drive, Wilmington",
79 "c/o The Corporation Trust Company, 1209 Orange St", 52 "1 Churchill Place, London".
Who else is registered behind the same door is the network a letterbox company sits in.

It is **read, not stored** (`app/registered_address.py`, 2026-11-10):

- The companies sharing an `address_normalized` — the matching key every importer
  already writes and the schema indexes — are the group.
- The profile's `registered_address` section lists the others at a company's door with
  their true count.
- `GET /search/address` lists everyone at one address, paged (docs/api-reference.md);
  the client draws the address as a node joining them.

Why no `Address` vertex: it would be a copy of that key needing a sync pass after every
import, delta and merge, and a company that moved its registered office would sit at the
old door until the pass ran.

Limits, stated rather than guessed away:

- **The key is exact.** `normalize_address` only lowercases and strips punctuation, so
  one building under two spellings is two groups — "1209 Orange St" and "1209 Orange
  Street"; "c/o Walkers Corporate Limited, 190 Elgin Avenue" and "190 Elgin Avenue".
  Joining them needs an address parser; libpostal was rejected for its memory and a
  hand-written normalisation pass declined (2026-09-17).
- **Only the sources that write the key** — GLEIF, the Companies House importers and the
  bulk import. A company known only from SEC, Wikidata or an Exhibit 21 row has no
  registered-office key and joins no group.
- **Present-day only.** An address carries no dates, so time travel does not apply to
  it.
- **No judgement.** A shared address is a fact the companies state; whether a company is
  a letterbox is not derived or shown (a marker, and the officers behind the doors from
  the national registers, wait until after the production start).

## Claims: per-source provenance

An `OWNS` edge holds **one** answer — the value traversals read. Several sources
routinely assert the same relationship with different numbers (GLEIF and Companies House
will disagree about a stake, and both are right about their own register). Those used to
be lost: the second writer overwrote the first, and the Sources panel reconstructed
attribution by guessing from which identifier fields happened to be populated.

A `Claim` records what **one source** said. The edge is unchanged — still the single,
fast, current-best answer — and the claims sit beside it as the evidence:

```
(:Entity)-[:OWNS {stake_percent: 60}]->(:Entity)      <- traversals read this
(:Claim {kind:'owns', from_id, to_id, stake_percent: 60, source_id:'gleif'})
(:Claim {kind:'owns', from_id, to_id, stake_percent: 75, source_id:'ch-psc'})
```

An entity's own record provenance is a different question, answered from its hard
identifiers (`_entity_own_source_rows`) — claims describe relationships, not nodes.

#### The key

`claim_key` = digest of (kind, from_id, to_id, source_id — and, for a role, the
canonical role; for an ownership claim, the **SEC filing family**), UNIQUE.

- A source re-asserting the same relationship updates its own row, so re-imports are
  idempotent here even though the edges still need a dedup pass.
- The parts are length-prefixed before hashing, so an id containing the separator cannot
  make two different claims collide.

**The SEC filing families.** SEC EDGAR speaks about one pair through several filing
families, each its own statement (`claims.filing_family`, read off the filing type's
text, so no other source's key changed):

| Family | The filings |
|---|---|
| `insider` | Form 3/4/5, the holding of record |
| `13dg` | Schedule 13D/G, the beneficial stake the edge rule prefers |
| `13f` | 13F |
| `ex21`, `ex81` | EX-21, EX-8.1 |
| `acquisition` | the acquirer's XBRL acquisition facts |
| the ownership table | DEF 14A, a contested election's DEFC14A, or the 10-K/A that stands in for it: the proxy's voting power (findings item 46) and its 5 % holders (item 86) |

- Since 2026-10-26 (the acquisition since 2026-10-12). Before, one claim per (pair,
  source) held whichever filing was read last, and the Sources panel showed one "SEC
  EDGAR" line where the register had made two or three statements.
- An amendment of the same family still updates its own claim.
- The stake history (`app.stake_history`) is kept per claim, so each family is its own
  series and a Form 4 number no longer "replaces" a 13G one.

#### Who writes a claim

The edge writers themselves — `_BatchWriter.owns/role/succeeded_by` for bulk imports and
`record_claim` in the incremental scrapers — so an importer cannot record an edge and
forget the evidence.

This now includes **every** OWNS writer:

- the GLEIF delta;
- both PSC refresh paths (batched, same statement shape as their edge writes);
- federation imports (credibility = the peer's configured trust);
- the manual API (skipped when the request names no `source_id` — a claim is one
  source's statement, and unsourced claims would all share a key).

#### Which claim wins

`best_claim` in [`app/claims.py`](../backend/app/claims.py), in this order:

1. the official tier (credibility ≥ 90);
2. a stated stake;
3. `credibility_score`;
4. ties broken by the most recent `source_date`.

A register's "owns, amount undisclosed" deliberately beats a community source's number.
Among registers a stated stake beats a list that states none (the UK PSC's 75% over
SEC's Exhibit 21).

#### Who reads the claims

The Sources panel reads them via `to_id` — everything asserted *about* an entity. Claims
about the subsidiaries it owns carry `from_id` = that entity and are never selected, so
the panel cannot flood with one row per subsidiary.

### One edge per pair, whichever sources assert it

The pair's single active edge carries **every** source's contribution; the incremental
writers share it rather than drawing one each
([`app/scraper/owns_merge.py`](../backend/app/scraper/owns_merge.py)).

Why: until 2026-09 each writer found only the edge it had drawn itself — SEC by
`source_id`, GLEIF by its marker, UK PSC by its appointment link — so a second source
drew a second edge. That was 129 pairs on the dev DB (128 GLEIF + SEC Exhibit 21), News
Corp's timeline listing Dow Jones twice, and the dedup after every GLEIF import deleting
the SEC edge (its "listed since 2013" with it) for the next SEC scrape to redraw.

#### The answer — one source's, moved as a unit

The answer is the stake, voting, type, share counts, `until`, source, link, date,
credibility, filing type, `read_from`, `read_by_model`, and `validation_sources` / `validation_documents`
(how far the register checked the record behind it — see *How far GLEIF checked a
relationship*).

- It is one source's, moved as a unit — never one source's link with another's number.
- A source takes it over only when it **outranks** the holder. The order is the same as
  `best_claim`, but a tie keeps the incumbent, so two sources cannot flip the edge
  nightly.
- Within **one** source the newer statement replaces the older (`supersedes`: same
  source, equal rank, later `source_date`, then `last_scraped_at`) — a register re-read
  says what the register says now. Before 2026-10-18 a bulk re-import's twin lost to the
  old edge the dedup kept for its marker, and three PSC edges on dev still cited the
  2016 snapshot.

#### The start — combined, with its basis

`since` / `since_basis` / `since_source_url` are combined: the earliest date any source
gives. A start that is not stated keeps its label:

| `since_basis` | What the date is |
|---|---|
| `first_listed` | "since 2013 or earlier": the oldest Exhibit 21 naming it |
| `amendment` | a 13D/G amendment's date — held by then, the start not seen |
| `register_start` | UK PSC notified on 2016-04-06, the register's first day |
| `register_first_year` | UK PSC notified inside the register's first year by a company incorporated before it — declared on its first confirmation statement, held by then; set after `ch-company-data` brings the incorporation date, see *UK PSC sourcing* |
| `first_reported` | the earliest 13F quarter a manager reported the holding in |
| `gleif_registration_day` | a GLEIF start that is just the child's LEI registration day and not its founding day — GLEIF records reuse that date: 27,874 of 260,250 on 2026-10-06, Barclays Bank PLC "since 2012-06-06", owned since 1985; set by the RR import, the daily delta and `gleif-rr-history`, the claim keeps the date as stated |
| `gleif_first_seen` | the oldest archived GLEIF golden copy listing the relationship — the archive begins 2018-02-09, so that date says only "at least since February 2018"; `gleif-rr-history` |
| `newly_listed` | "first listed 2025": the list for the year before does not name it, nor any older one |

- A stated start on or before it replaces it.
- **For time travel every basis is a lower bound except `newly_listed`**
  (`owns_merge.STATED_BASES`, `started_by_clause`): before its date the edge is shown
  dimmed, not hidden.
- The source's **claim** carries the same listing date and keeps it when the list is
  re-read (a re-scrape rewrites the claim and states no start; it used to wipe the
  date).

#### The structure — stays on the edge

`direct_or_indirect` (+ `structure_basis`), `also_ultimate`, `ultimate_*`,
`interest_types`, `psc_self_link`, `counted_in*` stay on the edge whoever holds the
answer. An inferred marker travels with its basis; a stated one never gains one.

#### A source that does not outrank the holder

It still records its claim, and does not close or reopen the edge:

- GLEIF retiring a relationship SEC still lists, or a PSC record vanishing from an edge
  an SEC 13D took over, closes only that source's claim.
- A **ceased** PSC appointment keeps its own closed edge — history, not the current
  holding.
- The generic writer (Wikidata, OpenCorporates) always shared the pair's edge and never
  takes the answer over; those sources sit below the official tier anyway.
- Bulk imports still `CREATE` blindly, and the post-import dedup now **folds** a
  cross-source pair into its survivor before deleting the rest.

### Stake history — what a source stated before

A claim holds ONE stake, the latest its source stated, and so does the edge. Until
2026-10 every 13F quarter, 13D/G amendment and register re-read overwrote the number
before it, a past year showed today's stake, and nothing could say when a holder became
material.

`StakeHistory` rows keep what was overwritten
([`app/stake_history.py`](../backend/app/stake_history.py)):

```
(:StakeHistory {from_id, to_id, source_id, stake_percent: 6.1, previous_percent: 4.8,
                as_of: '2025-06-30', filing_type: '13F', source_url, recorded_at,
                restated: false, shares_outstanding: null, share_class: 'COM'})
```

Rows carry the pair's ids and the source, not the claim key: a merge re-points them with
the claims (`migrate_claims` → `stake_history.migrate`).

`share_class` is the class the percentage is of, in the statement's words. The rows of one
holder can be of several: Todd McKinnon's 4.7 % of Okta is one of Class A, the 84.7 % after it
one of Class B (findings item 481). The endpoint then names each in short (`of_class`).

#### Written on a material change only

- Every claim write — `record_claim`, the bulk importer's batched UPSERT, the PSC
  refresh's — reads the stored claim first and writes a row when the new stake differs
  from the old AND one side is at or above **5 %** (the SEC 13D/G line: the holders who
  must disclose).
- Sub-5 % 13F drift never reaches the table; a crossing of 5 % always does.
- A claim of the issuer's ownership table that states the votes alone, beside a 13D/G that
  stands, says nothing of a stake: it is no step, neither to it nor from it.
- The pre-read is one indexed query per batch; a re-import that restates everything
  writes nothing.

#### The first change also records the statement it replaces

- A claim's first statement writes nothing — the claim holds it and most never change.
- When one does, the old stake with its own date goes in beside the new, so the series
  starts where the claim stood. It is dated by the source's LAST statement of that
  number: the claim's date moved with each restatement; before it, time travel falls
  back to the earliest row anyway.
- One row per change after that.

#### One statement per run

A scrape that writes the same claim twice in one run states its LAST value, compared
with the claim stored before the run.

- A runner wraps its write phase in `one_statement_per_run()`; `record_claim` defers
  inside it, the stored claim is read once at a key's first write, the rows are written
  when the run ends.
- The bulk importers batch anyway and state each claim once.

Why: the SEC company scrape used to put a holder's 13D/G figure and then their Form 4
figure into the one claim (Musk → Tesla: 19.9 % beneficially owned, then 28.4 % of
record), and every run recorded a flap. The Form 4 now yields to the 13D/G statement
(sec_edgar_scraper, *Of record versus beneficial*) and this rule stays as the safety
net.

#### A statement dated before the one it replaces

Such a statement (that 13G/A of 16 June taking over from a Form 4 count restated against
an October total) writes no replaced-statement row: the series must not carry a
later-dated number the claim no longer states. Its `previous_percent` still says what
the claim held.

For the same reason a recalculation goes when the holder's next 13D/G is of an earlier
day than its total (`_make_room`, findings item 480): a report on 30 September, filed in
November, follows a total of 30 October that the last report had been divided by, and time
travel showed that number for every day since. So it does when an older total is the one that
counts again. A row of the same day and number is not written twice: a statement stands as it
was filed again, or an amendment corrects something else.

#### `as_of` is when the source stated it

- `as_of` is the filing's date of event, else its filing date; a 13D/G stake re-divided
  by a newer total of the class (`denominator_date` after the statement) is as of that
  total.
- `recorded_at` is when we saw it.
- `previous_percent` null marks the first kept statement.

#### A recalculation is a row of its own, marked `restated`

Findings item 213.

A 13D/G stake is the holder's count over the class's total, and the issuer side
re-divides the count by the newest total (sec_edgar_scraper, *The filer side keeps a
restatement*). That is two dated numbers of one statement:

- the filed percent on the statement's day;
- the recalculated one on the day of the total, with `restated: true` and the total and
  class it was divided by.

Both are written **whichever side wrote first**:

- A recalculated write tells `record_claim` what the statement filed
  (`filed_stake_percent`, not stored on the claim), so a claim whose first statement
  arrives recalculated still starts its series at the filed figure.
- A stored claim of the same statement (its accession) is the one step from what it
  holds.

Why: until 2026-12 the pair existed only when the filer's side had written before the
issuer's. JPMorgan → HubSpot had 7.3 → 7.447 in one rebuild and nothing in the next, by
the order two scrapes happened to run in; 93 of 95 series on dev were such pairs, of 973
recalculated holdings at 5 % or more. For the rest time travel showed the recalculated
figure on days before that total existed.

**A recalculated row is no statement by the holder.** It is not a crossing of 5 %, and
the next statement's crossing is measured from the last one filed. State Street "dropped
below 5 %" of United States Antimony on the day of a share issue, having filed nothing —
9 of the 10 crossings on dev.

**No recalculated row is dated after the holding's end** (findings item 480). Which
holdings are over is found out after the statements were divided by the newest total, so
whatever ends one takes such rows out again (`stake_history.settle_ended`) and puts the
edge and the claim back to the figure of the last day
([13D/G notes](sec-edgar/13dg.md#the-figure-of-a-holding-that-has-ended)). Nor does one stand
behind a holder's last report or a statement older than its form's window: those state what
they filed ([why](sec-edgar/13dg.md#the-figure-of-a-statement-that-speaks-for-today-no-more)).

#### A step from a statement to the company's table

Findings item 481. Where a company's ownership table says more of today than the holder's old
13D/G, its row stands on the holding ([when](sec-edgar/proxy.md#over-a-statement-that-speaks-for-today-no-more)).
The two are different claims, and a claim's own change writes the history, so
`stake_history.takes_over` writes this step: the statement's percentage on its day, the row's on
the table's. The row has no `previous_percent` where the two are of different classes. On a day
between them the profile shows the statement with its class, and no total of after the table's
day that the statement had been divided by ([as above](#a-statement-dated-before-the-one-it-replaces)).
It is no crossing of 5 % on the timeline: what the two say is not measured in one way.

**The company's timeline tells the new total once** (`share_total`:
`stake_history.share_totals`, one entry per day and class, however many holders it
moved). The class is as the recalculation compares it (`share_class._class_key`), so
"Common Stock" and "COMMON STOCK, par value $0.001 per share" are one entry, shown in
the wording most holders use (findings item 216).

**A total a quarter or more above the statements says so, and what was completed in
between** (findings item 257). Each holder's filed and recalculated percent are one
count over two totals, so their ratio is how far the total moved; the entry carries the
largest among its holders as `rise_percent` when that is 10 % or more
(`share_deals.NOTABLE_RISE_PCT`) even at the low end of the filed percent's rounding
("0.1 %" may have been 0.05 — findings item 317), and `statements_from`, the earliest statement day of
the holders it moved that far. The largest, not the median: the holders' statements are
of different days and the one from before the jump is the one that matters — of
MasterBrand's seven recalculated holders two had filed before its merger and five
after it, and a median said nothing had happened at 50 of 61 issuers. On dev 115 issuers stand there, 61 of them a quarter or more above:
Skyworks' count went from 150,472,782 to 234,854,620 when it merged with Qorvo,
MasterBrand's from 127,984,590 to 203,490,490 with American Woodmark.

Recalculating across such a jump is still the better estimate — of 48 holders whose
next statement gave the answer, 38 were nearer the recalculated number than the filed
one (median error 0.92 against 2.10 points) — but it is an estimate with a known hole:
a holder of BOTH companies received shares in the merger, and dividing its old count
by the new total reads too low (BlackRock in MasterBrand: 9.5 % recalculated, about
15 % in fact). The timeline cannot say what a holder owns now; it can say that the
total rose by about 56 % and that the company reported a merger with Qorvo, Inc. as
completed on 5 October, each with its filing. So the entry also lists the `deals`
reported after `statements_from` and on or before the total's day — from the node's
`sec_deals` ([the reported deals](sec-edgar/13dg.md#the-deals-beside-a-risen-share-total)).
Two dated facts side by side: nothing says one caused the other, because nothing we
read says so. What a holder of both companies holds now is estimated on its HOLDING, not
on the timeline ([the estimate across a share merger](sec-edgar/13dg.md#the-estimate-across-a-share-merger)).

#### Who reads the rows

- **Time travel** — `full-profile?as_of=` shows the stake the source stated on that day:
  the latest row on or before it, else the earliest, which is what the edge showed
  before the table existed; `stake_as_of` says which. Where the holding's own statement is
  the newer one of that day, the holding stands: the first statement of another kind has no
  row, as State Street's list of September 2026 with 5.5 % of Berkshire after its 13G/A of
  January with 4.99.
- **The timeline** — **only the two crossings**, `stake_reached` and `stake_dropped`,
  never the drift between, so a company with six quarterly filers does not drown its
  real transitions; and a company's new share total, `share_total`, with the size of
  a large rise and the deals completed before it.
- **`/relationships/stake-history`** — the whole series behind a holding's row.
- **The spreadsheet export** — its own sheet.
- Not read by the subsidiary tree: its edges show the current stake at any date.

### Industry classification — what a company does, in one tree

Every company's sector is shown in **NACE Rev. 2** — Eurostat's statistical
classification of economic activities, four levels: section > division > group > class
(C > 23 > 23.3 > 23.32 *Manufacture of bricks, tiles and construction products, in baked
clay*) — and beside it what each source actually said, in the source's own scheme
([`app/industry.py`](../backend/app/industry.py)):

```
(:IndustryCode {key, entity_id, scheme: 'uk-sic', code: '23320', label, position: 1,
                nace_code: '23.32', source_id, source_url, source_date,
                first_seen_at, last_seen_at})
Entity.nace_code    the node the panel draws the tree from
Entity.uk_sic_codes the register's SIC cells as written (BasicCompanyData), the
                    statements' raw material
```

#### One statement per (entity, scheme, position)

Keyed by their hash and UPSERTed: the source's code and title as it gave them, the NACE
node it maps to, and where and when it was said. A re-read restates; nothing is
appended.

#### The schemes

| Scheme | What it is | Written by |
|---|---|---|
| `us-sic` | the SIC code EDGAR assigns every filer (`sic`/`sicDescription` in the submissions document) | whenever the SEC scrape upserts an entity with a CIK: the target, its 13D/G investors, a holdings scrape's filer and subjects |
| `uk-sic` | Companies House's UK SIC 2007 codes, up to four per company with the first the principal activity, from the BasicCompanyData snapshot | `ch-company-data` stores the cells on the entity and ends by turning them into statements dated by the snapshot (`industry_fill.sync_uk_sic`) |

`manage.py backfill-industry` (and `POST /scraper/backfill-industry`, which the scrape
scripts call after their passes) fills both for companies the sources already know.

It is needed after every scrape run, not only once: a CIK that reaches a node any other
way than the SEC scrape resolving that company by name (a Wikidata identifier, as on
SpaceX and Nestlé; a holder in another company's filing) gets no code until it runs. The
dev rebuild of 2026-10-26 left 173 such filers.

#### The mapping

The mapping lives in a bundle (`app/scraper/data/industry_nace.json`, regenerated by
`scripts/build_industry_bundle.py`): the NACE tree with EN and DE labels (Eurostat's
codelist, CC BY 4.0), the SEC's SIC list (public domain) and Companies House's SIC list
(OGL).

**UK.** A UK subclass IS a NACE class plus a fifth digit (23320 → 23.32). Three UK-only
codes — 74990 non-trading, 98000 residents' management, 99999 dormant — map to nothing
and show only the register's wording.

**US.** A US SIC code reaches NACE through the US Census crosswalks (SIC → NAICS 2002 →
2007 → 2012 → 2017 → ISIC Rev. 4) and the UN's ISIC → NACE table.

- Each step is one-to-many, so the code lands at the **deepest node holding a majority
  of its paths**: a class for a tight industry (3711 motor vehicles → 29.10), a division
  or section for a catch-all (7370 computer programming, data processing → J).
- EDGAR's rounded group codes (3250) stand for every 1987 industry under their prefix.
- 414 of the SEC's 444 codes reach a node; the rest (blank checks, ADRs, foreign
  governments, "services NEC") show the SEC's title alone.
- Two ties are decided by hand in the builder, with their reasons.

**The next revision.** NACE Rev. 2.1 replaces Rev. 2 from 2025 and the registers migrate
over the following years; the bundle records its codelist version, and a Rev. 2.1 bundle
is a regeneration plus a mapping of the codes that moved.

#### `nace_code` on the entity

It is the principal statement of the most exact scheme: a register's native code
(`uk-sic`, position 1) before a crosswalked one (`us-sic`); a statement that maps to
nothing yields to one that does. Indexed, so "every company in 23.32" is a lookup.

#### Who reads it

The full profile (`industry`: `nace_code`, the `tree` from the section down with both
labels, the `statements` with their source names).

- The panel merges every statement's branch into one tree (a shared ancestor drawn once,
  the principal first), hangs the source's own title under a branch where it says more
  than the NACE row, and lists each source's codes under the tree with a link to the
  register page.
- Rows carry the entity id, not a claim key; a merge re-keys them with the claims
  (`migrate_claims` → `industry.migrate`), the survivor's own statement for the same
  slot winning.

## Source tiers, containment and staleness

Sources sit in tiers, encoded by their credibility scores rather than by name so a new
source lands in the right tier by scoring itself honestly:

| tier | sources | authoritative for |
|---|---|---|
| statutory (≥97) | SEC EDGAR 98, UK PSC 97 | ownership **and** stakes |
| official (≥90) | GLEIF 92 (validation-scaled) | existence, structure, consolidation |
| community (<90) | Wikidata 80, OpenCorporates 85 | discovery and enrichment |

Two rules keep the tiers meaning something on OWNS edges: the freshness gate and
staleness.

### The freshness gate

A source may refresh `last_scraped_at` on an edge at or below its own credibility, and
no higher. A Wikidata visit re-confirming an SEC edge records a claim (corroboration)
but does not launder the register fact's freshness. `last_scraped_at` on a register edge
therefore means *the register confirmed it*.

### Staleness

`manage.py mark-stale`, default 180 days.

- `stale` is always `true` or `false` on an OWNS edge — never unset: since ArcadeDB
  26.10.1 a `<>` on a null is false, so an unset flag drops out of every filter
  silently. The GLEIF and PSC writers stamp `false` since 2026-10-25 (1,274 dev edges
  had none).
- Wikidata has no retirement signal — a deleted statement just stops being seen — so a
  community-tier edge nothing has confirmed in six months is marked `stale=true`: dimmed
  in the UI, never deleted, never closed, because an unconfirmed community edge is weak
  evidence of removal and nobody stated an end date.
- Exempt: register edges (they retire facts properly via deltas, snapshot diffs and 0%
  amendments), pairs any register claim vouches for, and closed edges. And of the SEC's own
  reasons below, a holding whose holder names the shares on its newest quarterly list
  (`own_list_*`).
- The pass clears as well as sets, and the quality report counts stale edges per source.
- The same mark is set by the writers themselves where a register says a record is no
  longer maintained: a GLEIF relationship record whose registration has **LAPSED** (see
  *The record's own registration status* under GLEIF below), and a 13F holding or
  Exhibit 21 row a newer filing no longer confirms.

#### Why, and since when

Since 2026-10-14 every stale mark carries its evidence: `stale_reason`, and
`stale_since`, the day that evidence is dated.

| `stale_reason` | The evidence | `stale_since` |
|---|---|---|
| `13f_not_confirmed` | the holder's 13F for the quarter no longer lists the position | the quarter's end |
| `ex21_not_listed` | the newer Exhibit 21 / 8.1, linked in `stale_source_url`, no longer names the subsidiary | that exhibit's date |
| `unconfirmed` | no source has confirmed the community-tier edge since | its last confirmation |
| `lei_lapsed` | the GLEIF record lapsed | its last update |
| `not_restated` | the holder's last Schedule 13D/G is older than the form's restatement window | the day it was filed |
| `table_outdated` | the last ownership table of the company that names the holder is older than 18 months | the day it was filed |
| `final_report` | the holder's last Schedule 13D/G ticks Item 5 — 5 % or less; the filing is in `stale_source_url` | the day it is as of |

**`not_restated`: the windows.** A 13G filed before 2024 was restated every February
while it lasted, so 15 months. A 13D is restated only on a material change, so five
years, and since the 2024 rules a 13G filed from 2024-01-01 likewise
(`MATERIAL_CHANGE_13G_SINCE`, findings item 33). The windows are
`maintenance.RESTATEMENT_WINDOW_DAYS`. The SEC writer dims a statement that is past its
window when it writes it (`maintenance.outlived`); the second pass of `mark-stale` is for
those that have grown old since, and gives them back the percentage their holder reported.

**`table_outdated`** (findings item 444) is the same for a holding read from the company's
own ownership table. A proxy comes every year, so once the table is too old to be read
(`proxy_statement.TABLE_MAX_AGE_DAYS`) the company has stopped filing them, and its last
one says nothing about today. Its rows stood as holdings of today for good before.

Why: register-tier holdings were exempt from every stale pass, so a 13G/A from 2014
stood at full strength beside this year's and VeriSign's holders summed to 106 %, Sirius
XM's to 202 %, on dev 2026-10-25.

**`final_report`.** The holder reports no more and states no sale, so the holding stays
open, dimmed; the restatement pass leaves it to its reason (findings item 35,
docs/sec_edgar_scraper.md *A last report is not an exit either*).

These three are then held against the holder's own quarterly lists, by the finishing step
`mark-own-lists`: a list that names the shares lifts the mark, one that names them no longer
ends the holding, and where there is none it stays dimmed
([13f.md](sec-edgar/13f.md#what-a-holders-own-list-says-of-its-old-reports)).

How the fields are kept:

- The history endpoint hands them to the panel's timeline, which shows a dated "no
  longer confirmed" entry under that year with the reason, so a reader can see why a
  holding went grey.
- Every writer that clears the mark clears the three fields with it
  (`edge_schema.STALE_CLEAR`), so a healed edge carries no old reason.
- Edges marked before the fields existed keep a bare `stale = true` until the next pass
  or refresh re-marks them.
- Every writer that sets the mark sets the reason and the date with it, and the quality
  report's `stale_without_reason` gauge counts the edges that do not (no known reason,
  or no `stale_since`) — a regression alarm, kept at zero.

The case that set the last rule: until 2026-11-01 the GLEIF import's folded edge (one
parent stated as both the direct and the ultimate consolidator, both records LAPSED)
carried the bare mark — 81 dev edges, among them Microsoft → Activision Blizzard
International B.V. (findings item 32). Its `stale_since` is the later of the two
records' last updates, its `source_date`.

### How surely it was read — `read_from`

Credibility says **who speaks**; `read_from` says **how much of the value is ours**. The
two are different questions, and conflating them would break the tiers: an Exhibit 21
written as sentences is still a statutory filing, only one we may have misread, and
Wikidata's clean JSON is still a community source.

Every claim and every OWNS / HAS_ROLE edge carries one of six grades
(`edge_schema.READ_GRADES`, best first):

| grade | the value came from | examples |
|---|---|---|
| `field` | a named field of a structured record (XML, JSON, NDJSON, XBRL) | GLEIF, UK PSC, Wikidata, OpenCorporates, 13F, Form 3/4, Form D, a 13D/G filed as XML (since 2024-12-18), an acquirer's XBRL business-combination facts (`sec-acquisitions`: the closing date and price of a deal, read from the 10-K / 10-Q instance) |
| `table` | a cell under a header the filer wrote for that table | most Exhibit 21 rows, a "Direct controlling entity" column |
| `form` | a numbered item of a regulator's form, found in its text rendering — the label is the regulator's, only the figure is read | a pre-2024 13D/G cover page (row 11's share count, row 13's percent, the power rows) |
| `layout` | the page's layout: an indented or heading-named parent, a header carried onto the next page, a headerless table, a list grouped under country headings | the Exhibit 21 tree, Western Union's second page |
| `prose` | items written as text lines — a list in sentence form, each line shaped like an entry | an Exhibit 21 / 8.1 written as "Name (Jurisdiction)" paragraphs (Alibaba) |
| `narrative` | a fact picked out of running text: a name, a verb, a date in a sentence | an 8-K Item 5.02 departure; a news-like source, should one ever be admitted |

The three text grades differ in how much of the text the pattern has to understand: a
form's row carries a fixed label and one figure; a list line has a shape; a sentence has
only its words.

`form` sits above `layout` because a layout reading recovers a *relationship* the filer
expressed through spacing alone, while a form reading recovers a figure the regulator
told the filer where to write.

Rules:

- **An edge is as surely read as its least sure part** (`weakest_reading`): an Exhibit
  21 row from a table whose place in the tree came from indentation is a `layout` edge.
- **Below credibility, above the date** in `answer_rank` / `best_claim`: the grade
  orders what *equally credible* sources say — a 13G read from its XML over one read off
  a text cover page — and never lifts a source over a more credible one. A register's
  field is not more true than a filing's sentence, only more surely ours.
- **Unset** means nobody read anything: a manual entry, a federated edge whose peer
  published none, or an edge from before the grade.
- **It is about our reading, not the source's worth.** A low grade is a parser worth
  improving (`manage.py quality-report` counts edges per source and grade), never a
  reason to admit a weaker source.

**`read_by_model`** stands beside the grade where a language model found the value: the
model's name, on the claim and the OWNS edge. That is the second reader of an issuer's
ownership table
([proxy.md](sec-edgar/proxy.md#the-table-read-a-second-time-by-a-model-second_readerpy)).
**`until_read_by_model`** says the same of a seat's end, on the seat's claim: an 8-K's
announcement who leaves
([insiders.md](sec-edgar/insiders.md#item-502-read-a-second-time-by-a-model-departure_readerpy)).
There the grade stays `narrative`, and the profile puts the name beside the seat's `until`.

- The grade stays `table`. The model points at cells of the filing and code takes the figures
  out of them, so the value is as surely the filing's; only who found it is another.
- It is set only where the model's reading differed from our own reader's, or ours had no such
  row. A row both read alike carries no mark.
- It goes and comes with the answer, as `read_from` does. Where only the votes came out of the
  table and the holding out of the holder's own 13D/G, it stands on the table's claim alone.
- It is no part of `answer_rank`: a value is not less sure for it.
- The Sources panel and the export's Sources and Claims sheets show it, and a peer gets it with
  the holding.

## The OWNS property schema

`app/scraper/edge_schema.py` is the one place that knows what sits on an edge:
`OWNS_PROPS`, `ROLE_PROPS`, `RELATED_TO_PROPS`.

- The merge paths generate their Cypher from it.
- The two runner writers build their CREATEs from `owns_props(**kw)`, which rejects any
  keyword the schema lacks.
- `tests/scraper/test_writer_parity.py` parses every other writer's source and fails
  when one invents or drops a property.

**Adding a property to an OWNS edge** is therefore:

1. add it to `OWNS_PROPS`;
2. pass it where a writer learns it;
3. update that writer's expected subset in the parity test — which fails with a readable
   diff until you do.

The merges, the schema-parameterised merge tests, and `owns_props` all pick it up with
no further edits. The claim should usually learn it too (`claim_props`); the parity
test's claim check says which fields count as factual.

## Voting groups

A Schedule 13D filed by several parties acting together is one **`VotingGroup`** vertex,
not a bloc percentage hung on whoever submitted the form. AB InBev's 52.3% sat on BRC
S.à r.l. for exactly that reason, when nine parties vote it and BRC merely filed.

```
(Stichting)─┐
(BRC)───────┤ MEMBER_OF
(EPS)───────┼─▶ (VotingGroup · 5 parties)──OWNS──▶ (AB InBev)
(Lemann)────┘        type: voting_group        stake_percent: null
                                               bloc_percent: 52.3
```

- **Only Schedule 13D.** A 13G reporting "shared voting power" is an asset manager
  aggregating across its own subsidiaries — State Street, Morgan Stanley — which is not
  a governance bloc. Modelling those would be misleading; on the dev graph it would have
  created 17 group nodes instead of ~4.
- **Membership is `MEMBER_OF`**, its own edge type since 2026-10-26. It was
  `RELATED_TO {relation:'group_member'}` beside the 13F affiliates, which kept a `relation` filter
  in every membership read. Membership is not ownership.
- **The group's OWNS edge carries a null stake**, for a stake is one holder's. Its percentage
  is the bloc's, and the page's sums count its members' own holdings in it: added to theirs it
  put companies over 100% of themselves (`sec-edgar/13dg.md`, *A group's line on the page*).
  The edge is written with `owner_label="VotingGroup"`.
- **A newer filing's roster replaces the old one.** The name follows the count, and a
  party it no longer names has left: its membership line is ENDED on the filing's day
  (`_settle_group_membership`, findings item 339 — until 2026-12-22 the line was removed;
  before 2026-10-26 it stayed open, and Symbotic's group was named for 8 and listed 12).
- **An OLDER filing never does** (`sec_writer.newer_group_of`, findings item 304).
  A group is found by its roster, and one family files under more than one CIK: W. R.
  Berkley's 13D/A of 2026-07-21 is indexed under the son and names the father's estate,
  the one of 2026-03-05 under the father. The table pass read July's (filed since the
  proxy) and then March's (filed in the year before it): the same group, so March's roster
  replaced July's — the estate left, the dead man joined, the holding was dated March. A
  13D whose group already carries a statement filed later changes neither the roster, the
  name nor the holding; its parties are written as the members they were on its day
  (*Membership over time* below). A statement of the same day is the group's word.
- **The filer's own bloc edge is retired** when the group is written: it is what an earlier
  statement left, from before the group. Only a stakeless one, so a member that also reports a
  real holding keeps it, and not the one the filer's own scrape has read off this very
  statement (findings item 394).

### Identity

Groups are matched by **roster overlap**, never by name or by filer.

**A member key holds both a CIK and a diacritic-folded normalised name**, and two
entries match when **either** does.

- EDGAR gives a CIK only to registrants — one of AB InBev's nine — and pre-2024 filings
  carry names alone, so a single-identifier key would fail to match a member against
  itself across the December-2024 XML boundary.
- Folding matters too: EDGAR writes ASCII ("Eugenie Patri Sebastien"), everyone else
  accents it.

**Two rosters are the same group when they share ≥2 members and ≥50% of the smaller
roster.**

- Keying on the filer breaks when another member files the next amendment.
- Keying on the exact set orphans the node when one party joins or leaves.
- Overlap survives both, while keeping AB InBev's two overlapping agreements — they
  share only the Stichting — as separate groups.
- **And they report on the same shares** (findings item 358). Where both covers name a
  class by its letter and none in common, it is the family's other schedule, a group of its
  own: Bio-Rad's for Class A and the one for Class B.
- **And they are not two schedules of one family** (`sec_writer.are_two_schedules`, findings
  item 394). Its members may each file one and sign with the same companies: at Mechel Igor V.
  Zyuzin's No. 54 and Ksenia I. Zyuzina's No. 26 were filed on one day, with four companies in
  both, half of who signs the second. As one group, the one read last stood for the two. They are two where
  neither's filer signs the other, and both were filed on one day or the later one's number
  does not go on. Of 7,758 pairs of stored Schedule 13Ds that match by their parties this
  parts 267, all of them at Mechel, and no other.

**Where no roster matches, a group is found by its schedule** (`sec_writer.is_continued_by`,
findings items 335 and 383). A group is one Schedule 13D and its amendments, whoever files
them, and an amendment names the statements it continues by their filing days ("This Amendment
No. 9 … Amendment No. 6 … filed … on July 18, 2025" — `sec_13dg_text.continued_days`, the
filing's `continues`) and bears a number (`amendment_no`).

- A statement that names the day the group's holding carries is the group's next
  statement: same node, the roster and the lead replaced as above, the change of the
  stake in its history. Bio-Rad's Amendment No. 6 was Alice N. Schwartz's with her trust;
  she died, and No. 9 is Norman D. Schwartz's — one party shared of two. Symbotic's No. 3
  was Janet L. Cohen's, No. 4 is her co-trustee David A. Ladensohn's — one shared of three.
- The other way round — the older statement read after the newer — the group's
  `continued_days` name it: it is that group's older statement (item 304's rule), and
  gives the group the members it had then. Not when the two covers name different classes
  (findings item 357).
- **They must share a party as well.** The days are read from prose, and holders of one
  company file on the same days: Richard B. Cohen's amendment lists the days of Janet L.
  Cohen's, the investors of an IPO all file on its day (Sionna, Life Time). Read over dev's
  287 group holdings, the days alone would have joined 13 pairs; days and a shared party
  join exactly the two above.
- A shared party alone joins nothing either (the rule the user's option A would have
  been): MetHol reports in Irina Zyuzina's 13D of 2014 and in Ksenia Zyuzina's amendment
  of another schedule on Mechel.
- **Or both go back to the same original schedule, and a party of the older one files the
  newer** (item 383). Many notes name no amendment, only the schedule they amend: Mid Penn
  Bancorp's No. 5 was Susan D. Hudson's with Philip A. Norcross, No. 6 is his with two others,
  both of the schedule of 2024-11-08, and one block stood under two groups. The same original
  is the same oldest day named. That who files is a party of the older one keeps apart two of
  a family who opened a schedule each on one day, with a company in both (Ksenia I. and
  Kirill I. Zyuzin at Mechel).
- **A number that does not go on is another schedule's**, whatever days are named: at Mechel
  Igor V. Zyuzin's No. 29 was filed on the day that Ksenia's No. 2 names as her No. 1's. Read
  over the 4,527 Schedule 13Ds stored, the second proof joins statements at six issuers and the
  number keeps them apart at one, all rightly.
- An amendment whose note names no days (3 of dev's 248) is found by its roster only.

### Membership over time

A group keeps the parties it had (findings item 339, the user's option A of 2026-12-22).
Until then a party a newer statement dropped lost its line and an older statement was not
written at all, so Bio-Rad's group — Norman D. Schwartz's since Amendment No. 9 — kept no
trace that Alice N. Schwartz led it until she died.

- The group keeps the filing days of the statements read for it (`statement_days`), each
  line the oldest and the newest day a statement names its party (`since`,
  `source_date`). From those, in whatever order the statements are read
  (`_settle_group_membership`):
  - `until` is the day of the first statement after the last one naming the party;
  - `since_basis` says what `since` is — `oldest_statement`, a lower bound, where the
    oldest statement read names the party; `newly_listed` where an older one does not.
- **The group's newest statement ends whom it does not name on its own day** even where
  the days cannot say so: a line written before memberships were dated, or by another
  statement of the same day.
- **An older statement adds members and ends nobody the newer one names.** It writes the
  nodes of its parties and their lines — no holding, no roster, no name.
- **One line per party and group.** A party that left and is named again is a member
  again from its first day: the gap is not kept.
- **A statement without a filing day dates nothing**; the lines it does not name are
  removed, as before.
- **As deep as December 2024.** Every Schedule 13D since EDGAR has them as fields is read
  for its parties (`group_history`, the user's option B1 of 2026-12-23;
  [13dg.md](sec-edgar/13dg.md), *Group membership without prose*). `oldest_statement` on a
  line from then means "at least since". The text statements before are not read (option
  B2: about 3,400 on dev).
- **Reads**: the profile of a group gives `group_members` (in force today, or on `as_of`
  by the edges' own rule, `_active_clause`) and `former_members` (ended by then, the last
  to leave first), each with its `membership` — `since`, `since_basis`, `until`,
  `source_date`. A member's own profile lists the groups it is a party to on that date, so
  a former member's page no longer draws the group. A joined party (`newly_listed`) is
  hidden before its day; a lower bound never hides.
- **Personal data**: the parties are often people, and a former member stays in the graph
  with the day the public filing stopped naming it. Erasure and suppression work on the
  node as for any person (`hidden`).

**A voting group is not a legal entity:** it holds no LEI and has no country.

- It used to be an Entity of type `voting_group` that the quality report's identity
  ratio, the country backfill, the name-based dedup, the federation export and
  `/entities/without-country` each had to fence off — and everything that forgot the
  fence treated it as a company (the flag defaults, the entity totals, the passes that
  walk the entities).
- Since 2026-10-26 it is its own vertex type and nothing that walks the entities meets
  one.
- A group is never merged (its identity is its roster), and its claims and stake history
  are keyed by its id as before.
- The client is unchanged: the group opens through the entity routes and reads
  `type = voting_group` off every node it draws.

## GLEIF sourcing

GLEIF data comes from the **GLEIF golden copy** (current, daily), keyed `lei:{LEI}`:

| Command | Imports | From |
|---|---|---|
| `manage.py gleif-lei-cdf` | the **entities** (name, country, legal address, legal-form type) | LEI-CDF |
| `gleif-rr` | the **relationships** (direct/ultimate parents) | RR-CDF |
| `gleif-succession` | mergers | LEI-CDF |
| `gleif-repex` | the **reasons a company gives for reporting no parent** | the reporting-exceptions file |

This replaces the OpenOwnership GLEIF BODS export (`bods-gleif`), which was frozen at
2025‑03.

**`gleif-succession`:**

- In the curated import it reads only the mergers touching its companies
  (`--only-file`).
- A record whose registration is DUPLICATE or ANNULLED names its own live record, not a
  successor, and is skipped — 6,518 + 93 of the 35,346 successor records on 2026-11-08
  (findings item 88).
- A merge that makes a claim's two ends one drops it.

**A DUPLICATE or ANNULLED registration is no entity's record either** (findings item 91,
2026-11-11).

- The entity import, the daily delta and the register pointer skip it and count it
  (`not_an_entity`), and a pointer at one follows its SuccessorLEI to the live record,
  once.
- Why: read as entities they had become "active" nodes beside the live one — 9 on dev
  (News Corporation, BARCLAYCARD UK, the INDITEX and Domino's duplicates …).
- A node an earlier read made of one stays until the next rebuild.

### Where GLEIF's data comes from

Worth knowing about the provenance, because it shapes how much weight the data carries:
**GLEIF collects almost none of it itself.**

- An entity applies for an LEI to an accredited LOU (~40 of them — LSEG, Bloomberg, GS1,
  WM Datenservice …) and supplies its own reference data.
- The LOU validates it against the national business register where one exists, and the
  record names that register in `RegistrationAuthority`.
- So the real upstream source is ~200 national registers, and GLEIF is the normalising
  layer over them.

| Level | What it says | How far to trust it |
|---|---|---|
| Level 1 (who is who) | the entity's reference data | registry-corroborated and reliable |
| Level 2 (who owns whom) | **accounting consolidation, not shareholding** — no percentages | can be declined, which is what the reporting exceptions record |

### A node that learns its hard id later

A node created by name (an Exhibit 21 row or a 13D party without a CIK, a founder name)
carries a uuid.

What the code does:

- When a writer later stamps a hard id onto it (the SEC upsert meets its CIK, the person
  writer matches it by name with a CIK, Wikidata identifies it), the writer renames it
  to the keyed id at once (`node_ids.key_on_learning`, via
  `merged_ids.rename_node_id`).
- The rename moves the node, re-hashes its claims under the new endpoint, re-points the
  stored references and leaves a MergedId forwarding row, so old links keep opening.
- A keyed id already taken is a twin for the dedup and is never forced.

Why: until 2026-10-28 a one-off heal did this after the fact; the 2026-10-27 rebuild,
run without it, left WARBURG PINCUS LLC and Steven Sarracino under uuids.

**A merge is one more way of learning.** The survivor of a person merge takes the twin's
CIK and is re-keyed the same way (2026-11-04, findings item 39). The entity merge did
this since 2026-10-30, the person merge did not, and 90 Wikidata persons kept `wd:` with
a CIK on them while 36 met under EDGAR's spelling became `sec:`.

#### A keyed node that learns a better id is re-keyed too

2026-10-30, findings item 20.

The ranking is `lei:` > `sec:` > `wd:` > uuid, the user's call: a register's id before a
knowledge base's.

What the code does:

- The GLEIF join (`register_pointer._join_filer`), the SEC and Wikidata writers and
  every entity merge (`maintenance._apply_entity_merge`: the survivor may carry the
  loser's better id) re-key; the merge command reports the new id.
- An id that had been forwarded away and comes back (a `lei:` node folded into its
  filer, which now takes the LEI's id) loses its old forwarding row, so nothing forwards
  to itself.
- A UK company's `gb-coh:` key and a PSC person's `chpsc:` id are never replaced.
- A corporate PSC's `chpsc:` id keys an appointment, not the company, and since
  2026-11-01 it ranks with a uuid: when the PSC/GLEIF join gives it the LEI, it becomes
  `lei:` (findings item 26).
- Stored nodes change as writers touch them, and all of them on the next rebuild.

Why: before, only a uuid was re-keyed, so the id depended on which source wrote first.

- Viavi was `wd:` in one rebuild and `sec:` in the next (Wikidata's search was too busy
  once).
- Since #490 a GLEIF record joined to an EDGAR filer left the LEI under the filer's
  `sec:` id — 22 such nodes on dev, among them JPMorgan, Morgan Stanley, State Street
  and eBay.
- The GLEIF delta updates `lei:` ids only (`gleif_incremental.existing_lei_ids`), so it
  never refreshed them or their relationships, and a full GLEIF import would have minted
  `lei:` twins.

#### A caller keeps writing to the node under its new id

The Wikidata writer follows the forwarding row (`merged_ids.resolve_current_id`) when
the call landed elsewhere than the node it had. A GLEIF record written on its own leaves
no forwarding row, and the writer stays put.

Why (findings item 22): a re-key inside a call the writer only asked for help (the GLEIF
join behind `register_pointer.attach_stated_lei`) leaves the writer holding the old id,
which names nothing any more. The 2026-10-31 rebuild left 17 companies whose Wikidata
item stated their LEI (Bank of America, Morgan Stanley, NYT, State Street, eBay, …)
without their item id, and their Wikidata board members without the seat that joins them
to the Form 4 person — 18 people stood twice.

### How far GLEIF checked a record

Every LEI record carries `ValidationSources`, GLEIF's own statement of whether an LOU
corroborated it against the register or simply took the entity's word for it. It is the
only per-record quality signal in the file, and it scales the credibility we stamp on
the entity rather than every GLEIF record scoring the source's flat 92:

| `ValidationSources` | `name_credibility` | meaning |
|---|---|---|
| `FULLY_CORROBORATED` | 92 | an LOU checked it against the business register |
| `PARTIALLY_CORROBORATED` | 88 | some of it, or against a source short of the register |
| `ENTITY_SUPPLIED_ONLY` | 82 | nobody checked; the entity said so |
| `PENDING` | 82 | validation unfinished — the same evidential state |
| absent / unrecognised | 92 | no penalty for a field we could not read |

- That score decides which source's name survives a conflict and which claim wins in
  [`claims.py`](../backend/app/claims.py). Without it a self-declared name outranked a
  registry-checked one from elsewhere on the strength of its source alone.
- The deductions are deliberately small: a company's own statement of its own legal name
  is still better evidence than a Wikidata label (usually the common name rather than
  the registered one). So an uncorroborated GLEIF record stays above the community
  sources at 80 while losing to a corroborated one.
- On a day's delta of 18,166 records: 98.7% fully corroborated, 0.8% entity-supplied,
  0.4% partial.

### Which name a company shows

`Entity.name` is **the most credible source's name, whichever source created the node**,
with `name_credibility` beside it: SEC 98, Companies House 97, GLEIF 92 (less a penalty
for a record GLEIF did not check, see *How far GLEIF checked a record*), Wikidata 80.

- The Wikidata writer replaces a name only of lower or equal credibility. Whichever of the
  two does not stand joins `aliases` (findings item 411).
- The SEC scrape gives the filer EDGAR's own name for its CIK on the same rule and keeps
  the replaced name in `aliases`, so search still finds it.
- A name another filing spells (a 13D party, an Exhibit 21 row) never renames a node.

**Every bulk writer follows the rule too** since 2026-11-28
(`bulk_import.keep_better_names`, findings item 165).

- The shared batch writer — GLEIF's full import and nightly delta, its succession pass,
  the UK PSC and BODS imports — and the Companies House company data's own writer read,
  per batch, which of their rows carry a more credible name. That name stays; the
  incoming one joins `aliases` and the search text.
- A row that states no credibility (the succession pass) never replaces a name that has
  one.
- Why: before, they wrote what they read, and a filer's name went back to GLEIF's with
  the next delta that touched its record ("Sony Group Corp" → "ソニーグループ株式会社")
  until the next scrape changed it again.

Why the SEC writer renames: until 2026-10-28 it never did, so 23 filers showed the
Wikidata label of whichever source ran first. Molson Coors showed its pre-2020 "Molson
Coors Brewing Company".

### How far GLEIF checked a relationship

A relationship record carries the same statement about itself — `ValidationSources` (the
level) and `ValidationDocuments` (what the LOU checked it against: `ACCOUNTS_FILING`,
`REGULATORY_FILING`, `SUPPORTING_DOCUMENTS`, `CONTRACTS`, `OTHER_OFFICIAL_DOCUMENTS`) —
and the picture is nothing like the entities':

| `ValidationSources` on ACTIVE consolidation records, 2026-10-06 | records |
|---|---|
| `FULLY_CORROBORATED` | 135,169 |
| `ENTITY_SUPPLIED_ONLY` | 109,060 — 42 % |
| `PARTIALLY_CORROBORATED` | 16,108 |

Both are kept **as provenance** and **never folded into the credibility score**:

- on the edge (`validation_sources` / `validation_documents`, part of *the answer*, so
  they move with the source that holds it);
- on the claim;
- in the Sources panel's rows.

Why not in the score: the entity's `name_credibility` penalty (−10 for entity-supplied)
would put 109k relationship edges below the official-tier line (90) and hand them to the
community-tier rules — six-month staleness, a Wikidata statement outranking them. That
is not what "the entity said so, and the LOU published it" means. A reader sees the
level beside the link instead, and `answer_rank` may weigh it later, within the tier.

- On a pair stated both ways the direct record's checking is the edge's, the ultimate's
  fills a gap; the delta restates it with the record.
- `ValidationReference` (the evidence document's URL, which the API shows for
  Metaswitch) is on no record of the golden copy, so it is not read.

### Why a company reports no parent — reporting exceptions (`repex`)

**`repex` is GLEIF's own abbreviation for *reporting exceptions*** — it is the name of
the golden copy's third file, and it is worth spelling out, because the concept behind
it is not obvious from the word.

**The obligation is what makes this data exist.** Every LEI holder is *required* to
report its parent company, and if it will not or cannot, it must file a **reason why
not**. Silence is not an allowed answer. So GLEIF's Level 2 has three states, not two:

| the record says | what we hold |
|---|---|
| a parent, named | an `OWNS` edge |
| **a reason, no parent** | `no_direct_parent_reason` / `no_ultimate_parent_reason` |
| nothing at all | nothing — genuinely unlooked-at |

We used to collapse the last two into "no parent known", which is the thing this
importer fixes.

A worked example from the dev graph: **GITHUB INDIA PRIVATE LIMITED** has no `OWNS` edge
and obviously has a parent. What GLEIF holds is GitHub India's own declaration that *a
parent exists and its accounts are not published, so it is not naming it*
(`NON_PUBLIC`). That is a different fact from "nobody has looked", and the graph can now
tell them apart.

#### The importer

`manage.py gleif-repex` imports the file.

- The direct and ultimate parents are separate questions with separate answers — a
  company can decline them for different reasons, and most filers answer both.
- The importer **never creates a node**: writes are `UPDATE … WHERE id` with no
  `UPSERT`. The file describes 6.3 million companies, and a statement about one this
  database does not carry must land nowhere rather than mint a node whose only content
  is "has no parent, because".
- Reasons are stored as GLEIF's own enum values; turning them into prose is the UI's
  job.
- An unrecognised reason is stored as it stands rather than dropped: the list has
  changed before, in both directions.

**Not yet displayed.** The properties reach the API, but no panel says "no parent
reported — the parent's accounts are not public" yet. Until it does, a user still cannot
tell the second state from the third.

#### The reasons

**Take the definitions from GLEIF, not from the code names.** They are published only as
`xs:documentation` annotations inside the [Reporting Exceptions 2.1
XSD](https://www.gleif.org/lei-data/access-and-use-lei-data/level-2-data-reporting-exceptions-2-1-format/2021-07-20_reporting-exceptions-format-v2-1.xsd)
— there is no downloadable code list as there is for ELF and RA, and the API returns the
bare enum.

`NO_LEI` is the trap, and this document got it wrong until 2026-08-19: it does **not**
mean the parent has no LEI, it means the parent *refuses* to have one.

| reason | GLEIF's definition, condensed | in the dev graph |
|---|---|---|
| `NO_LEI` | *"The parent does not consent to have an LEI."* A refusal, not an absence. Sometimes the filer points at the parent anyway in `ExceptionReference`, kept as `…_reference` | 23 |
| `NON_PUBLIC` | the relationship must not be disclosed publicly (GitHub India, Nestlé Malaysia). Since v2.1 this is the umbrella for the five deprecated reasons below | 23 |
| `NON_CONSOLIDATING` | controlled by legal entities not subject to preparing consolidated financial statements — so GLEIF's accounting-based Level 2 would never carry the parent however hard we looked | 9 |
| `NO_KNOWN_PERSON` | no known person controls it, e.g. diversified shareholding (Rolls-Royce Holdings, Etsy) | 3 |
| `NATURAL_PERSONS` | controlled by natural persons with no intermediate legal entity meeting the definition of a consolidating parent (Apple, Barclays). **The most useful of them**: it marks exactly where GLEIF stops and the beneficial-ownership registers (UK PSC, SEC) have to take over | 2 |
| `CONSENT_NOT_OBTAINED`, `LEGAL_OBSTACLES`, `BINDING_LEGAL_COMMITMENTS`, `DISCLOSURE_DETRIMENTAL`, `DETRIMENT_NOT_EXCLUDED` | **Deprecated in v2.1 (1 March 2022)** and folded into `NON_PUBLIC`. Still arriving on records filed before then and not since refreshed — 17 of 2,986 on a day's delta — so they are still read and still displayed | — |

### How countries are represented, and one grouping we deliberately do not apply

Countries are ISO 3166-1 alpha-2. Where a source records a sub-national legal
jurisdiction, GLEIF gives it as ISO 3166-2 (`US-DE`). ISO's distinction happens to be
exactly the one that matters here:

| | code | why |
|---|---|---|
| Delaware | `US-DE` | a **subdivision** — Delaware genuinely is part of the US |
| Cayman Islands | `KY` | its **own country** — a British Overseas Territory, *not* part of the UK |

#### Do not fold the territories into `GB`

Cayman, and likewise Jersey `JE`, Guernsey `GG`, Isle of Man `IM`, BVI `VG`, Bermuda
`BM` and Gibraltar `GI`, are under UK sovereignty but are separate jurisdictions with
their own legislatures, company law and tax regimes. **Do not fold them into `GB`.**

- It is legally wrong.
- It would erase the very fact that makes them worth showing: a company registers in the
  Caymans precisely *because* it is not the UK.
- Barclays Capital (Cayman) is `KY` by jurisdiction and `GB` by headquarters, and
  collapsing the two would turn an offshore structure into "a British company".

**A future lens, not a data change.** "The UK and its dependencies" is a genuinely
useful analytical grouping — the UK has repeatedly been pressed to make its Overseas
Territories adopt public beneficial-ownership registers, so *how much of this structure
sits in the British orbit* is a real question. If that is ever offered, it must be a
**curated list layered over the ISO codes** and labelled as such, never a remapping of
the underlying data. ISO will not supply it, because legally it is not true.

#### Which countries carry subdivisions

Narrow, and measured rather than assumed — from 250,000 LEI records:

| Country | Records with a subdivision |
|---|---|
| **US** | 90% (Delaware dominant) |
| **CA** | 74% |
| **KN** | 40% (Nevis) |
| **AE** | 27% (Dubai, Abu Dhabi) |
| **MY** | 19% (Labuan) |
| **GB** | 0.3% |

China, India, Switzerland, Germany and Australia record none: their registers are
regionally administered, but the region is not a choice of legal domicile, so there is
nothing analogous to Delaware to capture.

### Filling a missing country

The SEC scrape fills `country` where it is blank, from EDGAR (the filer's state or
country of incorporation). It only ever fills a blank — an existing country is never
overwritten.

Why: subsidiaries and owners are written as *stubs* when some other company is scraped,
with no country of their own, so a company that only ever appeared as an owner had none
at all. BlackRock and The Vanguard Group were both missing from the map for that reason.

#### Wikidata is never asked for a country

2026-10-27.

- Wikidata writes no address of any kind — no `country`, `countries`, `hq_*` or
  `hq_locations` — and no `type`, on create or on update. The registers state them, and
  a Wikidata item often describes a group rather than the legal entity.
- A stub Wikidata creates carries an LEI or a CIK, so its register fills the country.
- A search target only Wikidata knows stays without one, and has the default type
  `company`.
- Values Wikidata wrote before that date are still on the nodes.

Why: Unilever's Q157062 states both the United Kingdom and the Netherlands in arbitrary
order, and the Wikidata update put NL over the GB that GLEIF and Companies House state
for UNILEVER PLC.

#### SEC filers: state of incorporation first, business address only as a fallback

EDGAR's business address is where the *filing* comes from — DEUTSCHE BANK
AKTIENGESELLSCHAFT lists New York — so trusting it would move German banks to the United
States. A filer with only a US address and no stated incorporation is left blank,
because a wrong country is worse than none.

#### The filer's own cover before the company record

2026-10-30.

What the code does:

- Both the incorporation and the headquarters come first from the filer's newest tagged
  cover — 10-K/20-F/40-F, and since 2026-10-31 also 10-Q and 8-K, the first of the
  newest three that states its incorporation (`sec_filer.report_cover`:
  `dei:EntityIncorporationStateCountryCode` and `dei:EntityAddress…`).
- The cover is read in the registrant's own context — the one tagging its CIK as
  `dei:EntityCentralIndexKey`, which a joint filing needs: Eversource's 10-Qs gave CL&P,
  NSTAR Electric and PSNH Eversource's Massachusetts cover.
- From EDGAR's company record (`stateOfIncorporation`, `addresses.business`) only when
  the report states none — older filers before inline XBRL, deregistered ones, filers
  without annual reports.
- A P.O. box on the cover is no headquarters (Inter & Co tags its Cayman registered
  agent's "PO Box 309, Ugland House"); the record's office stays.
- A headquarters only ever fills a blank, so stored nodes change on the next rebuild.

Why the 10-Q and 8-K too (findings item 23): Liberty Media converted from Delaware to
Nevada on 2026-05-12. Its February 10-K still said Delaware and refused its GLEIF record
(Nevada), while its 10-Q and 8-Ks since say Nevada.

Why the cover before the record: the record is the filer's own entry in EDGAR's
database, checked against nothing — Hong Kong for Alibaba (20-F: Cayman Islands), New
York for HubSpot (10-K: Delaware), empty for MercadoLibre, Embraer and Televisa.

Measured over the 59 dev filers with an Exhibit 21, the report:

- changes the country of one (Alibaba HK → KY) and fills four;
- changes three headquarters' city (Televisa "Colonia Santa Fe" for "MEXICO, D.F.",
  PayPay "Tokyo", Cogent "Washington, D.C"; Inter & Co's P.O. box is refused).

Embraer's 20-F names its São Paulo office, the record São José dos Campos.

#### Jurisdiction and headquarters are kept in separate fields throughout

Coalescing them is tempting when one is missing, and it is what the
Registered/Headquarters switch on the map exists to avoid. An early country backfill did
coalesce, and wrote Morgan, Grenfell & Co.'s London headquarters (from Wikidata) into
its jurisdiction field, which the source never claimed.

### One edge per pair

Whenever a company's direct parent is also the top of its tree, GLEIF states the pair
**twice** — once `IS_DIRECTLY_CONSOLIDATED_BY` and once `IS_ULTIMATELY_CONSOLIDATED_BY`.
On the full golden copy that is **88,839 of 257,651** consolidation relationships (35%).

Those are two statements about one holding, so `gleif-rr` folds them into a single OWNS
edge rather than writing one each.

Why: two parallel edges between the same nodes used to mean the graph drew one and hid
the other, the profile listed the owner twice, and `mark-shortcuts` had to *prove* the
second redundant before anything could filter it.

Nothing is discarded:

| Property | Meaning |
|---|---|
| `direct_or_indirect` | `direct` when GLEIF stated the direct relationship — the more specific claim wins |
| `since` / `until` | the **earlier** start of the two (the parent has held the child since then, indirectly first perhaps — time travel reads `since`, never `ultimate_since`), and an end only when **both** relationships have ended |
| `also_ultimate` | `true` when the ultimate relationship was stated for the same pair, i.e. this direct parent is also the top of the tree |
| `ultimate_since` / `ultimate_until` | the ultimate relationship's period, kept only when it **differs** from the edge's (6.9% of folded pairs — a parent can become the direct consolidator years before an intermediate holding dissolves and makes it the ultimate one) |

- An ultimate record whose pair has no direct record keeps
  `direct_or_indirect = indirect` and is *not* rewritten as direct: GLEIF never stated a direct holding there,
  and that edge is often the only route to the company.
- `mark-shortcuts` still runs, but only the genuinely multi-hop shortcuts are left for
  it to prove.

#### The daily delta keeps the fold

The daily `gleif-update` delta maintains the same invariant: it looks its edges up by
**pair**, not by marker, so an ultimate-parent record for a folded pair updates that
edge instead of creating a parallel one.

Retiring one of a folded edge's two relationships does not end the holding — the other
still stands:

- The ultimate link ended: the edge drops `also_ultimate`.
- The direct holding ended: the direct period is **closed as it stood** and the ultimate
  relationship continues as its **own indirect edge** from its own start. (Relabelling
  the edge "indirect since 2018" erased the direct years from every past year.)

With no RR edge for the pair the delta **adopts** another source's active edge (counted
`adopted`) — see *One edge per pair, whichever sources assert it* above.

#### Ended relationships in the full copy

`gleif-rr` writes an INACTIVE relationship as its **own closed edge** (counted `ended`),
with the end date as above. It used to drop them, so a holding sold in 2020 never
existed in 2015.

- With several relationship periods, the open one (else the latest-ended) describes the
  record, not the first in the file.
- The full import is for a fresh database: it CREATEs every edge, and on a populated
  graph its closed edges would sit beside the existing ones.
- Founding dates written in bulk (`founded`, `incorporated_on`) only ever move
  **earlier** and are never blanked — a re-registration's creation date must not hide a
  company in the years it existed.

#### The daily delta — `gleif-update`

Once the full copy is loaded, `manage.py gleif-update` applies GLEIF's published **delta
files** for all three sections — entities, relationships and reporting exceptions (only
records changed since the last publish) — as a fast daily refresh; see
[`app/scraper/gleif_incremental.py`](../backend/app/scraper/gleif_incremental.py).

**It is retirement-aware.** A relationship whose `RelationshipStatus` becomes non-ACTIVE
has its open `OWNS` edge *closed*:

- `until` = the relationship period's `EndDate`;
- GLEIF states none → the record's `LastUpdateDate`, the day it had ended **by**, with
  `until_reason = gleif_inactive` — never the run's own date, which made it look current
  until today;
- an already-closed edge is never re-stamped.

**A relationship that begins again after it ended is a new period**, a new edge beside
the old one. Reopening the old edge merged 2010–2019 and 2024– into one; only a record
restating the same period reopens it.

**What every record carries.** An ACTIVE record's own end date is kept, and every RR
edge carries the record's `LastUpdateDate` as `source_date`, its evidence date. An
entity whose `EntityStatus` is `INACTIVE` is flagged `active=false` with its
`gleif_registration_status` recorded — by the full load and the delta alike. Neither is
ever deleted (GLEIF never deletes; merges keep flowing through `SUCCEEDED_BY`).

**Writes are idempotent.** Nodes UPSERT by id (batched) and edges are matched by
endpoints+marker before create, so re-applying a delta can't duplicate — hence no
`--bulk-load` and no whole-DB dedup.

**The default `--interval auto` is gap-aware.** It checkpoints the last publish it
applied (an `ImportState` node) and picks the smallest delta window
(`LastDay`/`LastWeek`/`LastMonth`) that covers the gap since then, so a few missed daily
runs self-heal on the next one. A gap past ~30 days can't be covered by a delta and
fails loudly (→ full reload).

UK PSC has no equivalent clean delta feed (Companies House republishes a daily *full*
snapshot), so its incremental refresh is deferred to a separate design — see *Refreshing
it* under UK PSC sourcing.

#### History before the import — `gleif-rr-history`

`manage.py gleif-rr-history`, once after the first full import
([`gleif_rr_history.py`](../backend/app/scraper/gleif_rr_history.py)).

Why: the golden copy only shows today. An ended relationship is gone from it, not marked
(60 INACTIVE of 489,953 on 2026-10-05), and deltas exist for the last day/week/month
only.

What the code does:

- GLEIF's archive keeps every golden copy since 2018-02-09. The command reads the
  relationship file of the first publish of each month plus the latest (~105 files, 5 MB
  in 2018 to 34 MB now).
- A pair present in one and gone from the next gets its own closed edge: `until` = the
  first snapshot without it, `until_reason = gleif_dropped` ("ended by then" — up to a
  month late, never early), `source_date` = the last snapshot listing it.
- A pair with no stated start gets `since` = the first snapshot listing it,
  `since_basis = gleif_first_seen` — on current edges only where `since` is empty.
- It never creates a current edge or a company (a period whose companies are not in the
  graph is counted, not written).
- The intervals file it builds is kept on the box, so a second run (after a restore)
  downloads nothing and writes nothing twice.

**A dip is not believed.** A snapshot over 5 % smaller than the last believed one is
held back a month and skipped only if the next one recovers (2023-08-01: 281,309 records
between 398,842 and ~400k). A real clean-up stays down and is believed (the file shrank
in 26 of 105 months, 2019-09 by 10.3 %).

#### A stated start GLEIF's own archive refutes

Such a start is not believed.

A company that is the top of a tree has no parent. So a start stated before the last
snapshot in which the child was still someone's ultimate parent — and before the
relationship itself appeared — is contradicted. 695 of 367,701 stated starts on
2026-10-06.

The case: Activision Blizzard registered Microsoft as its ultimate parent "since
2001-07-03" in July 2026, while King.com named Activision its own ultimate parent until
2026-07 (the acquisition closed 2023-10-13).

What the code does:

- The edge gets the first snapshot listing it as a lower bound (`gleif_first_seen`) and
  `since_not_before` = the last snapshot the child was top.
- GLEIF's date stays in its **claim**, and no merge (`combine_since`,
  `owns_merge.fold`) or daily delta brings it back onto the edge.

The limit: the archive only proves that one side of the contradiction is wrong, not
which. Barclays Bank PLC's subsidiaries named it their ultimate parent until 2021
although Barclays PLC has owned it since 1985, so its stated 2012 is weakened too. That
failure mode is a dimmed edge ("not documented" before the date), never a hidden one;
the other is a false owner since 2001.

#### The day a company ended — `dissolved_on`

Findings item 85a, 2026-11-09.

GLEIF never fills `EntityExpirationDate` (0 of the 258,385 INACTIVE records of the
2026-11-08 golden copy). It dates the end in the record's `LegalEntityEvents`, a
COMPLETED event with its `LegalEntityEventEffectiveDate`:

| Event | Records |
|---|---|
| `DISSOLUTION` | 195,031 |
| `MERGERS_AND_ACQUISITIONS` | 38,591 |
| `ABSORPTION` | 6,593 |
| `BREAKUP` | 139 |

That is 241,040 ended records, 93 %.

What the code does:

- The importer, the daily delta and the register pointer (one reader, `_end_of`)
  write the latest such day as `dissolved_on`, and ONLY for an INACTIVE record.
- The chain's `heal-ends-at-dissolution` then closes what the company still held
  (`app.dissolution`).

Why only INACTIVE: the surviving party of a merger carries the same COMPLETED event
(Penguin Random House LLC holds the 2014-10-12 event that ended Random House LLC — 3,922
ACTIVE records do), and 953 ACTIVE records carry a completed DISSOLUTION their status
contradicts.

Why the latest: an entity can be acquired and live on until a later merger ends it
(Robert Bosch Finance Nederland B.V.: 2016, then 2025).

What stays undated: the 17,297 INACTIVE records with only LIQUIDATION / BANKRUPTCY /
INSOLVENCY events — those are states of a company that exists (item 85d).

**On a node that is an EDGAR filer's too, the end waits for EDGAR** (items 84/85a).

- When the filer filed after the record's last update it is not the entity of that
  record (ONEOK's successor issuer under the legacy LEI on a long-lived database), so
  `dissolved_on` is not written and `active` stays true.
- When EDGAR cannot be asked, neither is written (`hold_end_of_live_filer`, counted as
  `ends_held`, logged by node).

#### A stated end stands

Findings item 90, 2026-11-11.

GLEIF's ACTIVE does not undo a `dissolved_on` another source stated.

- The GLEIF-side batch writer (`bulk_import._BatchWriter`) writes `active = true` only
  where the node carries no `dissolved_on`, and a record that states its own end is
  never written active.
- GLEIF's INACTIVE is written as stated.
- The Companies House snapshot keeps its own writer: it is the register of record for
  its companies, and a restored UK company is live again.

Why: Altaba's record says ACTIVE on a registration LAPSED since 2023-08-04, while SEC
and Wikidata ended the company on 2019-10-04. Any GLEIF re-read (the delta, the pointer,
a reload) wrote `active = true` over it — a node both dissolved and active.

#### How it ended — `end_kind`

Findings item 85c, 2026-11-09.

The end event's type: `merged` (MERGERS_AND_ACQUISITIONS, ABSORPTION), `split` (BREAKUP)
or `dissolved` (DISSOLUTION).

- When a record carries a merger and the dissolution that followed it (619 do), the day
  is the latest event and the kind is the merger — the strike-off of the absorbed shell
  is not the story, the successor GLEIF links (`SUCCEEDED_BY`) is.
- Only GLEIF states a kind today (Wikidata's P576 and Companies House say only that the
  company ended): a node with a date and no kind was dissolved.

What reads it:

- `app.dissolution` ends the company's holdings and seats with `until_reason` `merged` /
  `split` instead of `dissolution`.
- The timeline's end event is `kind: "merged"` / `"split"` with `successors` (the
  SUCCEEDED_BY targets, by name) — "Merged into X" — and `"dissolved"` otherwise.
- The panel's Details row and the † mark stay.

#### Its proceedings — `gleif_events`

Findings item 85d, 2026-11-09.

The events that are states of a company that exists:

| Event | COMPLETED | IN_PROGRESS |
|---|---|---|
| LIQUIDATION | 15,998 | 13,215 |
| BANKRUPTCY | 1,103 | 1,296 |
| INSOLVENCY | 177 | 288 |
| VOLUNTARY_ARRANGEMENT | 115 | 93 |

- Each is kept as one entry, `"TYPE|STATUS|effective|recorded"` (`app.legal_events`).
  The register's recorded day stands beside the event's own because 2,761 liquidations
  and 169 bankruptcies in progress carry no effective day.
- A WITHDRAWN_CANCELLED proceeding is kept (a liquidation called off is a fact); an end
  event never lands here (it is `dissolved_on`).
- Written on every GLEIF read, so the list is what the register states today.

What reads it:

- The timeline tells each as a `legal_event` row ("Liquidation — in progress since
  2025-04-28"; `dated_by` says whether the day is the event's or the register's).
- The panel derives the current state from the list (a type whose latest entry is
  IN_PROGRESS: "In liquidation since …") where Companies House's `company_status` has
  not already said it.

#### The record's own registration status

A relationship record carries two statuses: `RelationshipStatus` says whether the
relationship holds, and the record's `Registration.RegistrationStatus` says whether
anyone still maintains the record.

GLEIF defines **LAPSED** as "not renewed by its NextRenewalDate" — the LOU stopped
checking it — so an ACTIVE relationship on a lapsed record is the last word, not a
current one. Metaswitch Networks Ltd still reads "consolidated by Microsoft" on a record
last updated 2023-06-02, while Companies House records its sale to Alianza in 2025-03.

On the 2026-10-06 golden copy 102,262 of 490,169 relationship records are LAPSED, and
62,934 of the ~260k ACTIVE consolidation records stand on a lapsed child — a quarter of
GLEIF's ownership.

What the code does:

- Such an edge is drawn **`stale = true`** (the mark the staleness pass uses: dimmed in
  the panel, "not documented" after its `source_date` in time travel), never closed —
  nobody stated an end.
- A folded pair is stale only when *every* record it stands on has lapsed; a maintained
  ultimate record still confirms the pair.
- **ANNULLED** ("erroneous or invalid after it was issued") and **DUPLICATE** records
  are not statements and draw nothing.
- The delta keeps the mark current: the record that lapses or is renewed is in that
  day's delta, and a maintained record clears the mark (an edge another source holds
  keeps that source's mark).

#### The share the record states

A relationship record may carry `RelationshipQuantifiers`: a `QuantifierAmount` measured
by `ACCOUNTING_CONSOLIDATION` in `PERCENTAGE` (or with no units — 16,785 of them state
none; every amount in the file is under that one method).

On 2026-10-06 49,527 of the ~260k consolidation records carried one:

| The amount | Records | What happens |
|---|---|---|
| 100 | 40,025 | stored |
| between 50 and 99.99 | 8,765 | stored |
| below 50 | 453 | control without a majority — stored as stated |
| at or below 0 | 269 | an entry error — refused |
| above 100 | 15 | an entry error — refused |

- It is written as **`stake_percent`** (the claim carries it too, `read_from = field`),
  the same figure every other register's stated share is.
- The last two bands are entry errors, not facts: **refused at the reader** — the edge
  is drawn without a stake, the record is logged and counted (`implausible`) — the
  checklist's plausibility bound.
- On a pair stated both ways the direct record's figure is the holding; the ultimate
  record's figure (the consolidated interest from the top) fills in only where the
  direct one states none.
- The delta restates the figure on GLEIF's own edge as the newer statement — a record
  stating none clears it, as its claim does — and takes the answer with it where
  `answer_rank` says so. Within the official tier a stated stake outranks none, so
  GLEIF's 100 % takes the answer from an Exhibit 21 row without a stake, while an SEC
  row with one keeps it.
- The import writes the figure onto the edge **and the pair's GLEIF claim** from one
  property bag.
- How far the LOU checked each record rides along as provenance — see *How far GLEIF
  checked a relationship*.

## UK PSC sourcing

UK beneficial ownership comes from the **Companies House PSC snapshot** (current,
published daily), imported by `manage.py ch-psc`. This replaces the OpenOwnership UK PSC
BODS export (`bods-uk-psc`), which was frozen at 2025‑03.

- Each line is one PSC controlling a company identified only by its **company number**,
  so the controlled company is a node keyed `gb-coh:{number}` — this import ensures it
  exists but leaves it un-named.
- Individuals become `Person` nodes; corporate/legal PSCs become `Entity` nodes (keyed
  on their own UK company number where present).

#### The companion importer — `ch-company-data`

Company **names, addresses, incorporation dates and former names** are filled in by the
companion `manage.py ch-company-data` importer from the Companies House
**BasicCompanyData** product (the full UK register, monthly).

- It is a pure *enrichment* pass: it only `UPDATE`s companies already in the graph, so
  the 5.6M-row register never creates isolated company nodes.
- It matches on `gb-coh:{number}`, and since 2026-10-24 also on the `companies_house_id`
  a node under another id carries. Why: GLEIF keys a UK company `lei:…` with its number
  as a property, and the external-id dedup merges a later `gb-coh:` twin into that node
  or never sees one, a listed company having no PSC — 207 of dev's 238 UK companies,
  Barclays and Rolls-Royce among them, had been reached by no register row.
- Former names land in `aliases` + `search_text`, and with their change-of-name dates
  (`PreviousName_n.CONDATE`) in `former_names`. Companies House is the register of
  record for its own companies, so its dated list replaces what stood there (a bulk
  `UPDATE` cannot union; the entity merge unions a SEC twin's list in).

#### A person's name

An individual's name is built from `name_elements` (forename, middle name, surname). The
record's `name` is a display string with the honorific in front ("Mr Michael Charles
Saunders", 90 % of individuals), which until 2026-10-18 made `first_name = "Mr"`. A
record without elements has the title stripped.

#### What `natures_of_control` map to

| Property | From |
|---|---|
| `stake_percent` | the floor of the ownership-of-shares band, or of an LLP member's right-to-share-surplus-assets band — the LLP's shares; the overseas-entity register's open `more-than-25-percent` band floors at 25 |
| `voting_power_pct` | the voting-rights band floor |
| `ownership_type` | `controlling` when they carry voting / appointment / significant-influence rights |

#### Which `kind`s are imported

Six of the eight the snapshot contains: the four person-with-significant-control kinds,
plus the two Register of Overseas Entities *beneficial owner* kinds and their corporate
twins.

- Only the two **super-secure** kinds are skipped — Companies House withholds those
  details for personal safety and the record carries no name to write.
- The corporate beneficial-owner kinds (`corporate-entity-beneficial-owner`, ~13k
  register-wide, and `legal-person-beneficial-owner`, ~540) were **dropped until
  2026-08-19** while their individual twin was imported; a load from before then is
  missing them.

#### A PSC OWNS edge carries `psc_self_link`

The Companies House appointment link, one per snapshot record. It is the key an
incremental refresh matches an edge on, so anything that recreates an OWNS edge (notably
the entity-merge migration) must carry it across or the edge is orphaned from its
record.

### Refreshing it — a delta from a source that has none

Companies House publishes **no delta files**: one full snapshot, overwritten every
morning, and nothing else. So `manage.py ch-psc-update` computes the delta locally —
digest today's snapshot, compare against the digest of the last one applied
(`app/scraper/ch_psc_digest.py`), and write only what moved
(`app/scraper/ch_psc_incremental.py`).

#### What the diff does to the graph

| the record | the graph |
|---|---|
| new | nodes upserted, edge created |
| changed | re-mapped and rewritten; `until` written **unconditionally**, so a correction that removes `ceased_on` reopens the edge; the start is **combined** (the earliest any source gives, a stated one over a lower bound on the same day — an earlier GLEIF start on an edge PSC took over survives) |
| vanished | closed with `until` = the **snapshot's** date and `until_reason = withdrawn` — never deleted, and the `Claim` is closed with it |

`until_reason` distinguishes the two ways a holding ends: a *ceased* PSC really did
control the company until that date; a *withdrawn* one is the register saying the record
was wrong.

#### Three facts that make the diff exact

- **Ceased PSCs stay in the snapshot**, carrying `ceased_on` — 17.9% of records — and
  become closed edges with `until_reason = ceased` (a vanished record is `withdrawn`). A
  PSC's control ending is an in-record change, not a record disappearing.
- **`data.links.self`** identifies an *appointment* and is unique across the file, so
  each changed record maps to exactly one OWNS edge (via `psc_self_link`).
- **A snapshot is a complete state.** Diffing against a week-old digest yields a week's
  changes; there is no catch-up window to fall out of, so nothing here corresponds to
  GLEIF's `choose_catchup_interval`.

#### `notified_on` of 2016-04-06 is a lower bound

It is not a start: the register began that day and control that already existed was
notified on it (`since_basis = register_start`, on the edge and its claim). As a stated
start it hid a parent holding its subsidiary since 1990 before 2016.

**So is any `notified_on` in the register's first year** (to 2017-04-20) **on a company
incorporated before the register.**

- An existing company declared its PSCs on its first confirmation statement, due on the
  anniversary of its last annual return plus 14 days, and the snapshot dates the control
  by that filing. 54,815 records say 2016-07-01 and 28,737 say 2016-06-30 in the first
  3M of the 2026-10-16 snapshot — the confirmation statement replaced the annual return
  on 30 June 2016.
- A company incorporated after the register began named its PSCs at incorporation, so
  for it the day is a real start.
- The PSC import cannot tell the two apart — the incorporation date comes from
  `ch-company-data` — so that import marks them at its end
  (`since_basis = register_first_year`, edge and claim; scoped to the companies an `--only` run
  touched), and the refresh keeps the mark when a touched record restates the same day.
- Where the control really did begin in that year the mark is still true, only weaker:
  time travel dims the edge before the day instead of hiding it.

#### `source_date` is the snapshot's date

The snapshot's date is stamped in the entry name. It is not `notified_on`: the start of
the control is `since`; when the register last *said* it is the day it published the
file.

- The bulk load and the refresh both date by the file they read, so a touched edge
  carries the snapshot that last confirmed it (a hand-made file without a date falls
  back to `notified_on`).
- Why: with `notified_on` there, a 2016 appointment the 2026-10-16 snapshot still listed
  read as ten-year-old evidence and lost every freshness tie.

#### Country and addresses

- **A corporate PSC's `country` is a code or nothing**: the filer's words go through the
  spelling table and the register fields, and what still resolves to nothing stays as
  written in `country_registered`.
- **Addresses are kept in parts** (since 2026-10-18). A corporate PSC's own address and
  the controlled company's registered office from BasicCompanyData give `reg_street`
  (premises + address lines, in the register's order), `reg_city` and `reg_postcode`,
  beside the string in `address` (the panel's "Registered address" row) and its key
  `address_normalized`.
  - Only the parts a record has are written, so a re-import never blanks what GLEIF
    supplied on a merged node.
  - Why: until then both importers wrote only the assembled string, so the geocoder had
    to re-parse what the register had handed over separately (203k of 219k corporate
    PSCs carry a street or postcode; the PostCode column is on every register row).
- **The registered office is not a headquarters** (decided 2026-10-18, finding #7 of the
  checklist walk): neither importer writes anything under `hq_*`.
  - A UK company now appears under the map's Registered pin; its Headquarters pin comes
    only from a source that states one — GLEIF's `HeadquartersAddress`, EDGAR's business
    address.
  - Why: until then both copied the registered office there so the Headquarters pin had
    something to draw for a UK company. That labelled an accountant's, agent's or law
    firm's door "Headquarters" (Bedford Row chambers, `C/O` addresses) and, because the
    company-data UPDATE sets unconditionally, replaced the real headquarters GLEIF or
    Wikidata had put on a merged node.

#### The digest covers a projection

The digest covers the fields the mapping reads — not the raw line and not Companies
House's `etag`. Both of those are cheaper and both would report millions of records as
changed while `identity_verification_details` rolls out across the register, for a field
the graph never stores.

#### Writes are batched on the indexed `psc_self_link`

One `IN :links` probe per 1000 sorts a batch into updates and creates.

- The bulk importer's `CREATE EDGE` duplicates on re-run and is cleaned up by a
  whole-database dedup pass — fine once, for a load into an empty graph, and
  unacceptable for a refresh.
- Re-running against an unchanged snapshot is not merely idempotent, it is a **no-op**:
  the diff is empty, so nothing is attempted.

#### A churn guard refuses before writing

It refuses if more than `--max-churn-pct` (5% by default, scaled by the gap in days) of
records moved, if the snapshot is not newer than the last applied, or if the projection
version changed.

A snapshot diff can rewrite the whole graph in one run if something upstream shifts, and
the diff is computed in full before any write precisely so that refusal is possible.

#### Run by hand

There is deliberately no cron: a new pipeline over 15.6M records should be driven
manually until it has proved itself over several real snapshots.

```
bash ~/scripts/steps/refresh-psc-snapshot.sh   # fetch + verify (2.2 GB)
python3 manage.py ch-psc-update --dry-run      # read the churn first
python3 manage.py ch-psc-update
```

The baseline digest is written by the full import (`ch-psc --digest-out`), from the same
pass over the same bytes, so baseline and digest cannot describe different files.
`--rebuild-digest` re-establishes one, forfeiting a day's changes.

#### ⚠️ `--only` used to lose data

The subset import stopped reading once every requested company had been seen once, on
the assumption that a snapshot groups a company's records together. It does not —
measured on the real file, **16.9% of companies reappear** after another has intervened
— so about one company in six lost its later PSCs, silently.

Fixed 2026-08-19 by reading the whole file; **any curated database built before that is
incomplete** and wants reloading.
