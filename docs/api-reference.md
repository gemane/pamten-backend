# API reference

Full REST surface. Auth is JWT bearer (see [`authentication.md`](authentication.md));
`contributor` = admin or contributor role. An interactive version is served at
`/docs` (Swagger) and `/redoc` on a running instance.

> **Base path: `/v1`.** Paths below are written without the prefix for brevity — the real URL for `/auth/login` is `/v1/auth/login`. A path without the prefix answers `404`. `/`, `/health` and `/app-version` are unversioned by design. `/health` probes the database (one bounded query) and answers `200 {status: ok, version, database: ok}` or `503 {status: degraded, database: unreachable}` — it is the URL for load balancers, the compose healthcheck and outside uptime checks.
>
> **How much a request may carry.** A body has at most 256 KB (`413` beyond), a text that is searched for 500 characters, an id in a report 200 (`422`).
>
> **Large answers take turns.** A company's page (`/search/entity/{id}/full-profile`), the tree below it (`/relationships/subsidiary-tree/{id}`) and its spreadsheet (`/export/entity/{id}`) are put together four at a time, two of them for one address. A further one waits up to 20 seconds; who is not served by then, or finds the line full, gets a `503` with a `Retry-After`. The numbers stand in `app/turns.py`.
>
> **Merged ids keep working.** When a duplicate is merged away its id is not dropped: a by-id read that misses falls back to a `MergedId` forwarding row and returns the surviving node, whose own `id` is the canonical one. Applies to `/entities/{id}`, `/persons/{id}` and both `full-profile` endpoints. A live id is never redirected, and an id that was never merged still 404s.

## Contents

- [Auth](#auth)
- [Entities](#entities)
- [Persons](#persons)
- [Search](#search)
- [Export](#export)
- [Stats](#stats)
- [Sources (provenance)](#sources-provenance)
- [Usage measurement](#usage-measurement)
- [Verification flags](#verification-flags)
- [Relationships](#relationships)
- [Scraper](#scraper)
- [Media (images with their credit)](#media-images-with-their-credit)
- [App](#app)
- [Federation](#federation)
- [Maintenance / advanced](#maintenance--advanced)
- [Versioning — `/v1`](#versioning--v1)
- [Images and their credit](#images-and-their-credit)

---

## Auth
Where a password, a code or a mail is asked for, too many tries are answered with `429` ([the limits](authentication.md#how-often-one-may-try)).

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/register` | — | Create account (first → admin, rest → viewer). Non-admins are created unverified and emailed a link; response has `verification_required:true` and **no token** |
| POST | `/auth/login` | — | Returns a short-lived JWT access token (`{access_token, expires_in, …}`) and sets the httpOnly refresh cookie. `403 {code:"email_not_verified"}` when the email isn't verified yet |
| POST | `/auth/refresh` | cookie | Trade the refresh cookie for a new access token, rotating the cookie. `401` (and the cookie is cleared) if it is missing, expired, revoked, or replayed |
| POST | `/auth/logout` | cookie | Revoke this session and clear the cookie. Idempotent — `200` even with no session |
| POST | `/auth/verify-email` | — | Confirm an email with the emailed token and the password of the account `{token, password}`. `400` for a link that is invalid or has expired, `401` for a wrong password |
| POST | `/auth/resend-verification` | — | Re-send the verification link `{email}` (`200` whether or not there is such an account) |
| POST | `/auth/forgot-password` | — | Email a password-reset link `{email}` (`200` whether or not there is such an account) |
| POST | `/auth/reset-password` | — | Set a new password from the emailed token `{token, new_password}` (link is single-use) |
| POST | `/auth/change-password` | bearer | Change your own password `{current_password, new_password}` — the self-service route that needs no email. Revokes other sessions and re-issues the caller's. `400` on a wrong current password, a policy violation, or reusing the current password |
| DELETE | `/auth/me` | bearer | **Permanently delete your own account** `{password}`. Re-authenticates with the password. Removes the User node (password hash, TOTP secret, recovery codes) and the account's rate-limit counters; flags the user filed are anonymised, not deleted. `400` for a wrong password, for the `ADMIN_EMAIL` bootstrap account, or when you are the last admin |
| GET | `/auth/me` | bearer | Current user info |
| GET | `/auth/mfa/status` | bearer | Whether TOTP two-factor is enabled |
| POST | `/auth/mfa/setup` | bearer | Begin TOTP enrolment `{password}` → `{secret, otpauth_uri}` for a QR. `400` on a wrong password |
| POST | `/auth/mfa/enable` | bearer | Confirm enrolment `{code}` → `{enabled, recovery_codes[]}` (shown once) |
| POST | `/auth/mfa/disable` | bearer | Turn MFA off `{code}` (TOTP or recovery code required) |
| POST | `/auth/mfa/verify` | — | Exchange the login `mfa_token` + `{code}` (TOTP or recovery) for an access token |

## Entities
| Method | Path | Description |
|---|---|---|
| GET | `/entities/by-country` | Entities grouped by ISO country code |
| GET | `/entities/{id}` | Single entity |
| POST | `/entities/` | Create entity |
| PUT | `/entities/{id}` | Update entity |
| DELETE | `/entities/{id}` | Delete the entity, every row that names it by id and the 13D filing groups over it; returns `removed` (counts per type). Suppressions are kept — see docs/data-model.md "What a delete removes" |
| POST | `/entities/keep-separate` | **contributor** — mark entities as confirmed DIFFERENT companies `{ids}`; excluded from auto-merge, checked per pair |
| DELETE | `/entities/keep-separate` | **contributor** — undo a keep-separate `{ids}` |
| GET | `/entities/kept-separate` | **contributor** — pairs confirmed to be different companies |
| GET | `/entities/merge-log` | **contributor** — recent entity merges, most recent first |

## Persons
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/persons/{id}` | — | Single person |
| PUT | `/persons/{id}` | contributor | Replace a person's editable fields. On a person a merge made, an edit that removes or changes a value answers 409 `merged_person` (the standing merges, and whose value each field was) until `?merge_confirmed=true` — see [deduplication](deduplication.md#undoing-a-merge--post-personsmerge-logsnapshot_idundo) |
| POST | `/persons/` | contributor | Create person |
| GET | `/persons/duplicates` | contributor | Suggest likely-duplicate people (see [Duplicate persons](deduplication.md#duplicate-persons)); 409 above `PERSON_FULL_SCAN_MAX` persons |
| POST | `/persons/deduplicate` | contributor | Auto-merge high-confidence duplicates (`apply=false` = dry run); 409 above `PERSON_FULL_SCAN_MAX` persons |
| POST | `/persons/merge` | contributor | Fold a duplicate person into the one to keep |
| POST | `/persons/keep-separate` | contributor | Mark a group as confirmed-different (stops being suggested) |
| DELETE | `/persons/keep-separate` | contributor | Undo a keep-separate |
| DELETE | `/persons/{id}` | contributor | Delete the person, every row that names them by id, and their name in the texts of other records; returns `removed` (counts per type). Suppressions are kept — see docs/data-model.md "What a delete removes" |
| GET | `/persons/kept-separate` | contributor | List confirmed-distinct pairs |
| GET | `/persons/merge-log` | contributor | History of merges (the "already merged" list); each entry with `reason`, `evidence_url` (the filing that proves it, where one does), `snapshot_id` and `undone_at` |
| POST | `/persons/merge-log/{snapshot_id}/undo` | contributor | Split a merged person back into the two it was made of; answers with what went back, what was `written_since`, and what was `held_back` because it was removed from the merged person since (plus `suppressions_copied`). 404 unknown, 409 already undone or not possible as things stand |

## Search
| Method | Path | Description |
|---|---|---|
| GET | `/search/?q=` (2-500 characters; `limit` 1-50, default 20) | Full-text search across entities and persons (FULL_TEXT `search_text` index, whole-word `CONTAINSTEXT`), with or without accents: "dopfner", "doepfner" and "Döpfner" are one query (`app/searchable.py`). Ranking (`name_search._rank`): a node whose OWN name — or one of its register's other current names — equals the normalised query comes first, then a node that carries the query as an alias another source gave it, then one that bore the name but no longer does; within each, more query words in the name, a closer match, the node whose own name is the query letter for letter before one it is an alias of ("The Bank of New York Mellon" is the bank, not its parent; findings item 411), a Wikidata-curated node, a more credible name. Whose name it is matters: Wikidata's one item for T. Rowe Price has the adviser's name as an alias and points at the Group, while the adviser is a filer of its own (findings item 54). A node only Wikidata made — an item that names no LEI or CIK, a `wd:` id with no register id — yields its place to a register's node of the same name without that register's legal form (GLEIF's ELF abbreviation: "GRUPO BIMBO S A B DE C V" = "Grupo Bimbo"), the twin right below it; the resolver the on-demand scrape uses does the same (`_register_before_twin`, findings item 75). A group that matches the query takes the place of its own subsidiary ranked above it — an open GLEIF RR, Exhibit 21 / 20-F 8.1 or majority edge between two candidates, never a 13F/13G stake — unless the subsidiary bears the query's name and the group does not bear that same name too, legal form aside ("America Movil" → the S.A.B., not its B.V.; "Heineken International" stays the B.V.; `_parent_before_subsidiary`, findings item 76). The query's legal form is no word of the name when it is the node's own ("Investor AB" → Investor Aktiebolag). If the index returns nothing, the query is looked for as a part of a name, so a degraded/incomplete FULL_TEXT index can't hide companies that are in the DB (`SEARCH_SUBSTRING_FALLBACK`, default on); that reads every company, so a graph of more than 250,000 goes without (findings item 413). A person is ranked by `full_name` exactly as an entity by `name` (findings item 230): until 2026-12-06 the ranking read `name` alone, so a person matched by aliases only — of 398 people on dev searched by their own name 124 came first and 93 were not among the 20 results; 397 come first now. A person whose name IS the query leads a company that merely starts with it ("Axel Springer" the founder, then Axel Springer SE). |
| GET | `/search/entity/{id}/full-profile` | Entity with owners (self-loops excluded, a joint 13D once: its group's line stands for the one its filer has from the same statement, findings item 394), subsidiaries, executives, HQ, dual-listed pairs, succession (`succeeded_by` / `replaces`), `cross_holdings` (reciprocal/circular owners), and an `ownership` summary (its top level adds the filed percentages; `ownership.views.ownership` and `ownership.views.voting` are the same summary of the two readings — the share of the whole company, the voting power — and each owner's, subsidiary's and tree edge's `relationship.views` gives that holding's `{pct, basis, type}` per reading (`basis: "listed"` where the `pct` is the holder's own quarterly list's, a later word than its statement, which may have run out or be in force: `own_list_*`, findings items 283 and 493), the ownership reading with `held: {pct, shares}` where a 13D/G's count is known to hold shares still to be issued (with `day` and `url` where the holder's own quarterly list says how many it holds; `unissued_owners` counts the holders of whom nobody knows it, findings item 252) — the row shows the filed `pct`, `ownership.views.ownership` adds the held shares and counts those holders in `held_owners` (the voting reading likewise where its `basis` is `ownership`, findings item 398); with `of_class: {name}` where the filed `pct` is of one of the issuer's share classes and its part of the company is not known — `name` "Class B", "Series A", or null for "one of them" (findings item 330); with `classes: [{name, pct, shares}, …]` where the holder has shares of another class too, by its own quarterly list or a second 13D/G: the filed statement's class first, each other one with the `day` and `url` of that list or statement, the statement's with its `form`, and `counted: true` where the first count has those shares too (findings items 474 and 375); with `partial: true` where the `pct` is an "at least", for nobody says how much of another class the holder has or its list is known to leave shares out (`partial_owners` in the summary counts them); and with `basis: "merger"` and `merger: {recalculated, target_pct, target_name, day, source_url}` where the `pct` is an ESTIMATE across a share merger for a holder of both companies — the recalculated percentage plus its part of the shares issued for the target; the sum adds it and counts those holders in `merger_owners`, `relationship.stake_percent` stays the recalculated number (findings item 309; a voting reading of `basis` `ownership` carries `merger` too): `app/stake_views.py`); each subsidiary's `relationship` carries `descendants`, the companies below it at any level (the same walk as `/relationships/subsidiary-tree`, each company counted once, the root never), with `descendants_truncated` true when that walk hit its cap and the figures are lower bounds — `free_float_pct` (computed residual = 100 − disclosed, when every owner's stake is known) + `exceeds_100` flag — set when the total passes 100 %, or, for a company with several securities and so no total (`multi_class`; under `views` as the company itself counts its classes, findings item 489), when one security's stakes do, with the figure in `exceeds_pct` and the security in `exceeds_class` (null for the total; findings item 110: Symbotic's Class A summed 133 % unflagged); where a holder's percentage is of one class and its part of the company is not known (`of_class`), `one_class` is true and there is neither a total nor a free float (findings item 330); an `indirect` owner's stake beside a direct owner's stated one is listed but not added, and the remainder is then no free float (findings item 101); so is a 13D/13G holder's that controls another owner with a stated stake — control: a subsidiary list, GLEIF's record, a full or majority holding, or more than 50 % of the shares or votes (`search.controls`; BRC's 71.9 % of AmBev counts AB InBev's 61.73 %, findings item 102) (`limit` per section, default 900, max 1000). `as_of=YYYY-MM-DD` (optional, the time-travel view) shows owners, subsidiaries and executives — and their counts — as they stood on that date, inclusive: an edge is in force when its `since` — stated (`since_basis` null) or a first listing (`newly_listed`) — is `<= as_of` and its `until` is null or `> as_of` (without `as_of`: later than today; an end that lies ahead is an announcement, see [In force today](data-model.md#in-force-today)); a `first_listed` `since` is a lower bound and never excludes (the client dims such an edge before that date); edges with no dates are never excluded; succession and dual-listed are undated. A holding with stake history carries `stake_history: true` (the series is `/relationships/stake-history`). A holding from a joint 13G carries `co_filers`, the statement's other reporting persons as a list of `{name, type?, shares?, percent?}` (absent when filed alone; the same on a person's holdings and on the subsidiary tree's edges — `app/co_filers.py`), and `own_line`, `{shares?, percent?}`, where the holding states more than the filer reports for itself: then the figure is the whole report's (findings item 385). `industry` is the company's sector or null: `nace_code`, the NACE Rev. 2 `tree` from the section down (`level`, `code`, `label: {en, de}`) and the `statements` behind it (`scheme`, `scheme_name`, `code`, `label`, `position`, `nace_code`, its own `tree` — the panel draws every statement's branch, shared ancestors once — `source_id`, `source_name`, `source_url`, `source_date`) — see data-model, *Industry classification*. With a date, a holding whose source changed its number since carries the stake the source stated on that day (`stake_as_of` = that statement's date) from the stake history — see data-model, *Stake history*; a holding never changed keeps the edge's number. Omitted = the present, open edges only. `registered_address` is the letterbox view, `{key, address, count, entities}`: the company's registered office and the OTHER companies registered at it, by name (`count` is their true number, `entities` the first `limit`, at most 50 — the rest from `/search/address`); null when the company states no registered office; present-day only, `as_of` does not apply — see data-model, *Shared registered addresses*. For a 13D filing group: `group_members`, the parties in force today or on `as_of`, and `former_members`, those whose membership had ended by then (the last to leave first) — each `{party, kind, membership: {since, since_basis, until, source_date}}`; `voting_groups` on a member's profile lists the groups it is a party to on that date (findings item 339; data-model, *Voting groups → Membership over time*). |
| GET | `/search/address?key=` (`limit` 1-1000, default 900; `offset`) | Every company registered at one address, by name, paged: `{key, address, address_latin, count, offset, entities}`. `address_latin` is the address in Latin letters where it is in another script and the register states both, else null. `key` is the profile's `registered_address.key` or a readable address (normalised the same way). Suppressed companies are left out. 404 when no company is registered there |
| GET | `/scraper/ownership-quality` | admin | Data-quality report: `self_loops` count (A owns A) + `cross_holdings` pairs (A↔B) |
| GET | `/scraper/quality` | admin | The quality report `manage.py quality-report` prints, as JSON: per source the OWNS edges, stakes, closures, staleness, freshness windows and `read` (edges per `read_from` grade: `field` / `table` / `form` / `layout` / `prose` / `narrative` / `unset`); corroboration, identity and contradiction gauges (`stake_with_unknown_type`, `self_owning_edges`, `provenance_mismatches`, `stale_without_reason` — each a regression alarm, kept at zero) |
| GET | `/search/person/{id}/full-profile` | Person with positions, holdings, place of birth. A position's `role` carries `until_read_by_model`, the model's name, where a language model read its end off an 8-K ([insiders.md](sec-edgar/insiders.md#item-502-read-a-second-time-by-a-model-departure_readerpy)); so does an executive's in the company's profile. Since 2026-11-21 with `identity`: `merged` — `{count, tier, entries: [{name, at, basis, tier, evidence_url}]}`, the records folded into this person and how sure each merge was (`tier`: `proof`, `confirmed`, `strong`, `likely`; the person's own is the weakest) — and `namesakes` — `{count, entries: [{id, full_name, birth_date, companies}]}`, the other persons of the same name and birth month that were NOT merged with it (`null` for a person without a birth month). See [Duplicate persons](deduplication.md#duplicate-persons) |

## Export
| Method | Path | Description |
|---|---|---|
| GET | `/export/entity/{id}` | **A company as an OpenDocument spreadsheet** (`.ods`, `Content-Disposition: attachment`), one sheet per chapter: **Overview** (the company's facts, the true section counts, the export date, the filters in force, the live graph's link), **Owners**, **Subsidiaries**, **Roles**, **Timeline** (the history endpoint's events), **Sources** (the provenance endpoint's rows), **Claims** (every recorded assertion about the company and its holdings — which source said what, when, in `Read from` how surely it was read, `read_from`, and in `Read by the model` which language model found it, where one did, `read_by_model`; `End read by the model` says the same of a seat's end, `until_read_by_model`) and **Stake history** (every kept stake statement about its holders and holdings, oldest first — the full series the Timeline shows only the 5 % crossings of; a 13D/G stake recalculated against a newer share total says so in `Basis`, with the total; `Share class` is what the percentage is of). Built from the same readers as the profile, the tree and the history, so the sheets say what the panel says — but **every row**, not the profile's per-page cap. Typed cells **with display formats**: stakes are percentages (`7.30 %`), dates are dates (`2024-02-13` — typed alone, Excel's importer showed the serial number), numbers numbers, URLs links; columns sized to their content, a shaded bold header row, frozen, with filter buttons (LibreOffice honours the last two; Excel's importer ignores settings). `as_of=YYYY-MM-DD` as on the profile; `all_levels=true` lists the whole tree below the company (`/subsidiary-tree`'s cap, flagged in the Overview when hit) with **Level** and **Parent** columns instead of the direct list; both forms of the sheet have a **Companies below** column (the profile's `descendants`); `min_stake=N` (+ `min_stake_exclusive=true` for strictly above) leaves out holdings whose *stated* stake is below N % — an unstated stake always stays, the graph's own rule; the stake of a 13D filing group is what its parties own together, beside `Group's share of the class`, what they vote; at a company with several classes `Share of the whole company`, `Other classes of shares` (what the holder's own list names beside the class of its statement) and `At least` say what the panel's ownership reading does; `link=https://…` is written into the Overview. 404 for an unknown company; merged ids are followed. Written with the standard library (odfpy is dual-licensed Apache/GPL — usable under Apache, but the licence guard cannot tell an OR from an AND in classifiers). |

## Stats
| Method | Path | Description |
|---|---|---|
| GET | `/stats` | **Public.** Data-scale counts for the landing page: `{companies, people, relationships, sources}`. Read from ArcadeDB `schema:types` metadata (O(1), no scan), cached ~60s, best-effort (returns zeros rather than erroring) |

## Sources (provenance)
| Method | Path | Description |
|---|---|---|
| GET | `/sources/entity/{id}` | Sources behind an entity's facts (from its claims + node). Each row: `id`, `name`, `type`, `credibility_score`, `url`, `source_date`, `last_scraped_at`, `filing_type` ("13G/A", "13F", "RR", "PSC", "EX-21"), `read_from` (how surely the record was read: `field` / `table` / `form` / `layout` / `prose` / `narrative`, null for the node's own provenance and facts from before the grade — see data-model.md), `read_by_model` (the language model that found some of the record's values, null where none did) |
| GET | `/sources/person/{id}` | Sources behind a person's roles/ownership, same shape (from the edges) |

## Usage measurement

Aggregate counters — what people search for, what they fail to find, which features get used.
No user id, session, IP or per-event timestamp is stored, so no row can be attributed to a
person; see `app/analytics.py` for the design and `pamten-legal` Activity 3 for the record.
Off unless `ANALYTICS_ENABLED` is set.

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/analytics/event` | public (rate-limited) | Record one **settled** search (`{kind:"search", query, country?, outcome:"selected"\|"zero"\|"abandoned", rank?}`) or one allow-listed interaction (`{kind:"usage", event}`). Never a keystroke: the search box queries every 300 ms while typing, and counting requests would record prefixes. Always `204` — measurement may not break, slow or reveal anything about what it measures. Unknown event names are dropped silently; 240 events/hour per IP fingerprint (hashed in memory, never stored) |
| GET | `/analytics/status` | — | Whether measurement is on. Exists because `/analytics/event` answers `204` whether it recorded anything or not, which makes "switched off" and "broken" indistinguishable from outside |
| GET | `/analytics/searches` | admin | What was searched for, most-searched first, with `zero_results` — a ranked list of demand the graph cannot answer. Paged (`skip`, `X-Total-Count`) |
| GET | `/analytics/usage` | admin | Feature counters and clicked result positions |
| GET | `/analytics/endpoints` | admin | Request counts per route template, status class and latency band |
| GET | `/analytics/weekly?week=` | admin | The weekly activity digest — the last completed ISO week unless `week` (`2026-W38`) names one: searches (per-week counters), scrapes (first vs refreshed by the run's `reason`, records, failures, SEC enrichments), imports, graph totals with the change since the stored previous digest, `source_calls` (`sources`: per outside source `total` and the count per answer kind; `bucket`: per prefix hit/miss/put/delete/list/error — `SourceCall`, see data-model), and `graph.large_groups` — owners with more than `large_group_threshold` (500) direct subsidiaries, largest first (the groups the profile's section cap cuts; counted as the profile counts, shortcuts excluded). Same numbers as the Monday email (`manage.py weekly-report --email`). |

## Verification flags
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/flags` | public (rate-limited) | Report a node/edge as wrong. Anonymous **or** logged-in; anon capped at 2/hour per IP fingerprint, users higher. Repeat of the same target+category is collapsed |
| GET | `/flags` | moderator | Moderation queue, newest first; filter `?status=`, `?target_kind=`, `?category=`, `?related_to=` (one node **and** every relationship at either end of it). `?group=true` collapses to one row per target+category (`count` + `flag_ids`); grouping is not paged. Ungrouped: `?skip=`/`?limit=` page it and the total for the same filters comes back in the `X-Total-Count` header |
| GET | `/flags/summary` | public | Open-flag count for one target (`?node_id=` or `?from_id=&to_id=[&role=]`), or for a node and everything reported about it (`?related_to=`) — powers the "disputed" badge |
| PATCH | `/flags/{id}` | moderator | Triage status: `open` ⇄ `reviewing`, `→ rejected`. Closing a report, here or by suppressing or pinning, deletes the hash of its sender's address |
| DELETE | `/flags/{id}` | moderator | Remove a flag entirely (spam/test/duplicate); any Suppression/Pin it made is left untouched |
| POST | `/flags/{id}/suppress` | moderator | Resolve a flag by **suppressing** its target — an *edge* flag deletes the edge + records a `Suppression`; a *node* flag (entity/person) is a pure read-time hide (search, own profile, related-node lists). Survives re-scrapes; flag → `resolved` On a person a merge made (the person, or a seat or holding of theirs) it answers 409 `merged_person` with the standing merges until `?merge_confirmed=true` — see [deduplication](deduplication.md#undoing-a-merge--post-personsmerge-logsnapshot_idundo) |
| GET | `/flags/suppressions` | moderator | Active suppression overrides |
| DELETE | `/flags/suppressions/{id}` | moderator | Un-suppress (edge reappears if a re-scrape recreates it) |
| POST | `/flags/{id}/pin` | moderator | Resolve an OWNS flag by **pinning** a corrected `stake_percent`/`ownership_type` — a read-time override that survives re-scrapes (edge not mutated); flag → `resolved` |
| GET | `/flags/pins` | moderator | Active pin overrides |
| DELETE | `/flags/pins/{id}` | moderator | Un-pin (reads fall back to the scraped value) |

## Relationships
| Method | Path | Description |
|---|---|---|
| POST | `/relationships/owns` | Create OWNS edge; when `source_id` is set, also records the matching `Claim` |
| POST | `/relationships/owns/close` | Set `until` date (end ownership); an end that was only announced, for a day ahead, is replaced |
| POST | `/relationships/roles` | Create HAS_ROLE edge |
| POST | `/relationships/roles/close` | End a role, one with an announced end too |
| POST | `/relationships/related-to` | Create RELATED_TO edge between persons |
| GET | `/relationships/subsidiary-tree/{id}` | Every company below this one, all levels, as distinct nodes rather than paths: `{root_id, nodes: [{entity, parent_id, depth}], edges: [{from_id, to_id, depth, relationship}], truncated}`. `nodes` names one parent per company — its **largest** holder, and between holders of equal stake (a filer's flat subsidiary list also names its sub-groups' companies, and neither states a percentage) the **deepest** one in the tree — so a list can indent it and a graph can place it; `edges` carries every holding, co-holders included, each `relationship` stamped with `descendants` — the companies below the company it reaches, at any level, counted once however many holders reach them, the root never (a cross-holding back up the tree is not a subsidiary). Current edges only, proven shortcuts excluded, suppression and pins applied — the profile's rules. One adjacency expansion per level, never a path query. `max_nodes` (default 2000, max 5000); `X-Result-Truncated` says whether more exist, and `total` is the whole tree's size anyway — the same walk run on past the cap for rids only (null if even that walk, capped at 50,000, could not finish), so a heading can say "the first 2,000 of 4,423". `as_of=YYYY-MM-DD` walks the tree as it stood on that day, by the full profile's rule |
| GET | `/relationships/owners/{id}` | Current active owners of an entity, proven shortcuts left out (`POST /scraper/mark-shortcuts`) and a joint 13D once, as on the profile (`limit`, default 200, max 1000) |
| GET | `/relationships/history/{id}` | Full history: ownership in/out + executive roles (`limit` **per category**, default 500, max 2000). A joint 13D on the company comes once, as on the profile, and `stake_percent` of a filing group's holding is what its parties hold together. `active` is false once a holding or seat is over; with an `until` that lies ahead it is still true. A dimmed holding carries `stale: true` with `stale_reason`, `stale_since` and `stale_source_url` (see data-model, *Why, and since when*), which the timeline turns into a dated "no longer confirmed" entry. A holding the SEC acquisition reader dated (a business combination's closing, `filing_type` `10-K XBRL` / `10-Q XBRL`, or a subsidiary-list edge it enriched) carries `start_kind: "acquired"` with `value_usd` (the price paid) and `since_source_url` (the XBRL instance) — the one kind of start the timeline words as "Acquired"; every other start is a date the holding existed by. An ended holding carries `until_reason` (`gleif_inactive` / `gleif_dropped` / `ceased` / `withdrawn`, or the rule's `dissolution` / `merged` / `split` when the company itself ended — `app.dissolution`), `filing_type` and `source_url`, from which the timeline's end entry says how the source states the end — never "sold", which no source states. The company's own beginning comes as `kind: "founded"` (`since` = the year the business began, four digits and never a made-up day — `Entity.founded`, Wikidata's) and `kind: "incorporated"` (`since` = the day the register entered the legal entity, `Entity.incorporated_on`); both are told when both are recorded, also in one year (Apple: 1976 and 1977-01-03; Alphabet: 2015 and 2015-07-23), neither has a party, and a year sorts as the oldest entry of its year. The company's own end comes as `kind: "dissolved"`, or `"merged"` / `"split"` with `successors` (`id`, `name`, `type` of the companies GLEIF links as its successors) when the source said how it ended (`end_kind`); `since` is the day it ceased. The company's proceedings come as `kind: "legal_event"` rows (`event` liquidation / bankruptcy / insolvency / voluntary_arrangement, `status` in_progress / completed / withdrawn_cancelled, `since` = the event's effective day or, when the register states none, its recorded day — `dated_by` says which; `active` while in progress), read off the entity's `gleif_events`. The company's own renames come as `kind: "renamed"` events (`party` null, `former_name`, `new_name` — the name that followed, the current one after the last — and `since` = the last day the old name applied), read off the entity's `former_names` (Companies House change-of-name dates, EDGAR `formerNames[].to`); an undated former name yields no event. A holding crossing the 5 % line comes as `kind: "stake_reached"` / `"stake_dropped"` (`direction` in/out, `party`, `since` = the statement's date, `stake_percent`, `previous_percent`, `source_id`, `filing_type`, `source_url`) — the only stake movement the timeline tells, and only between the holder's own statements; the full series is `/relationships/stake-history`. A new total of the company's shares that its holders' 13D/G stakes were recalculated against comes once, as `kind: "share_total"` (no `party`; `since` = the day of the total, `shares_outstanding`, `share_class`, `holders` = how many holdings were recalculated, `source_id`; where the total stands 10 % or more above what those holders' statements divided by, beyond what the rounding of a filed percent explains: `rise_percent`, `statements_from` = the earliest of those statements' days, and `deals` = what the company reported as completed in between, each `{day, kind: "share_merger" \| "completion", other_cik, other_name, source_url}` — the 8-K Item 2.01, with the other company where a Form 425 names it; else `rise_percent: null`, `deals: []`) — the recalculated percentages themselves are no events |
| GET | `/relationships/stake-history?from_id=&to_id=` | Every kept stake statement for one holding, every source, newest first: `as_of` (when the source stated it — the date of event, else the filing date; a re-divided 13D/G stake carries the date of the newer total), `stake_percent`, `previous_percent` (what the same source stated before; null for the first kept statement, and where that was a percentage of another class), `source_id` + `source_name`, `filing_type`, `source_url`, `recorded_at`, `share_class` (what the percentage is of, as the statement names it) with `of_class` ("Class B") where the rows are of several classes, and `restated` — true for a 13D/G stake recalculated against a newer total of the class, a number the holder did not file, with that total (`shares_outstanding`); the same statement's filed percent is the row before it. Empty when no source ever changed its number for the pair — the edge holds the one statement. Only holdings at or above 5 % are kept; merged ids are followed |

> These three walk the graph and are bounded so a hub node can't return tens of thousands of rows. When a cap is hit the response carries **`X-Result-Truncated: true`** — the array length alone can't tell you, since suppressed rows are filtered out after the limit is applied. The header is in the CORS `expose_headers` list, so browser clients can read it.

## Scraper
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/scraper/status` | — | Master + per-source flag states (incl. `autodedup_enabled`) |
| GET | `/scraper/runs` | — | Recent scrape run log — source, target, timings, counts, status, `reason` and the resolved `entity_id` (null when a run has none; see [Scrape run log](operations.md#scrape-run-log)). Public, but the `error` field is **omitted** unless the caller is a contributor or admin, since exception text can carry internal URLs or credentials. A run about a suppressed record is left out |
| PATCH | `/scraper/sources/{name}/mode` | admin | Set a source's data mode: `full` draws edges, `claims_only` records claims and enriches entities but never draws structure. Does not touch existing edges |
| POST | `/scraper/sources/{name}/sweep-edges` | admin | Delete every edge a source drew (nodes and claims stay) — the retro half of claims-only. Destructive: `?confirm=` must equal the source name |
| GET | `/scraper/health` | public | Per-source health: last run/success, failure streaks, runs in 24h, bulk-dataset freshness (GLEIF publish date, PSC snapshot age) and the import lock. `last_error` and the lock `holder` are stripped outside contributor/admin — key absent, not null, same as `/scraper/runs` |
| GET | `/scraper/sources` | — | The public source catalogue: every source the platform draws on, with `label`, `url`, `description`, `coverage` (one sentence: what is taken from it), `region`, `kind` (instant/bulk), `credibility` (0-100) and `quality` band. `enabled` is the run toggle — it does **not** mean the source's data is absent |
| POST | `/scraper/ensure` | **verified** | On-demand enrichment for any authenticated + email-verified user. Body `{query, depth=1, force=false, country=null}`. Ensures a company is present + fresh, scraping the enabled **instant** sources (Wikidata, SEC EDGAR, OpenCorporates — never bulk/GLEIF) only when it's absent, never on-demand-scraped, incomplete (its last scrape came back `partial` or lost a whole source to an error, so it is retried once the cooldown has passed; `reason: "incomplete"`), stale (> `SCRAPER_ONDEMAND_TTL_DAYS`, default 30), forced, or a deeper pass is asked for. A **cooldown** (`SCRAPER_ONDEMAND_COOLDOWN_HOURS`, default 24) caps even `force`: a company scraped within the last N hours can't be re-scraped again (`reason: "cooldown"`, served from the DB), so the sources aren't hammered — a deeper pass is still allowed. A search that finds **nothing** is remembered for the same window, keyed by normalised name + country, and repeating it returns `reason: "recently_missed"` with `missed_at` and no source calls: "Alphabet" in France has no answer, and asking twice does not produce one. A later successful scrape of the same name+country clears it. **At most four look-ups run at once**, two of them for one account, and an account gets 120 an hour (`ondemand._turn`): one too many is answered from the DB with `reason: "busy"`, a search that somebody is asking the sources for already with `reason: "in_progress"`. `country` (ISO-2, from the search box) narrows the whole operation: the DB lookup that decides freshness resolves within that country, and the sources search **inside** it where their APIs allow (Wikidata `haswbstatement:P17`, OpenCorporates `jurisdiction_code`) or have their single match checked where they don't (SEC EDGAR, whose search-side filter matches the filing address rather than the incorporation). So "Alphabet" with Germany selected finds Alphabet Fuhrparkmanagement, not Alphabet Inc. A match that states no country is rejected — asked for Germany, "unknown" is not an answer. Returns `{scraped, reason, kind, entity_id, person_id, depth_reached, sources_run, source_totals, profile}` — `source_totals` maps each instant source that ran to the number of records it wrote (zero kept: "ran and found nothing" is an answer), so a refresh can report "Wikidata: 2 · SEC EDGAR: 22" rather than guessing. **`kind`** is `entity` or `person`: a name can be either, and searching a person's name used to write them into the graph as a company. When the graph has no company by that name, the person path runs — Wikidata's reverse links (P169 CEO, P112 founder, P488 chairperson, P3320 board member, P127 owner) become `HAS_ROLE` and `OWNS` edges, and `profile` is the person profile. Link targets are filtered: "founded by" also covers buildings, software, schools and, for Elon Musk, a car and an aeroplane. Degrades to a DB-only response when `SCRAPER_ENABLED` is off, or every instant source is (`reason: "disabled"`); with Wikidata off, the one source that goes deeper, no deeper pass is made (`fresh`) |
| POST | `/scraper/run` | admin | Run a Wikidata scrape by company name. `?depth=` (0–3, default 2) = how many levels **down the subsidiary tree** to recursively expand — every subsidiary is written, and each level follows up to 15 of them per node (identified first, a fixed order), so it grows ~exponentially (depth 3 ≈ up to 15³ followed nodes and thousands of Wikidata calls). Owners/executives are recorded but not recursed |
| POST | `/scraper/sec-edgar/run` | admin | Run an SEC EDGAR scrape by company name |
| POST | `/scraper/sec-13f/run` | contributor | Institutional holders of one issuer from Form 13F (~100 EDGAR fetches for each of its CUSIPs and its name — filed by the holders, read one filing per manager — plus every graph-known filer found by CIK, findings items 40 and 356; the result carries `priority_known`, `priority_found`, `priority_failed`, and the run-log note says what was selected). A run that lost a search of EDGAR's full-text index, or a filing it had found, returns `status: partial` with `searches_failed` and `tables_failed`: what it read is written, but it is not marked as read for the quarter and dims nothing, so the next call reads again (findings items 331 and 362). Quarterly by deadline: a re-run before the next 13F due date (quarter end + 45 days) returns `status: fresh` and fetches nothing; `?force=true` overrides. 409 until the SEC EDGAR scrape has stamped the entity's CIK. A refresh reads only filings newer than the last completed run (plus a week for stragglers), and holders the new quarter did not confirm are flagged `stale` (dimmed in the panel, never closed — a 13F seller files no exit, and fabricating an `until` would assert a date nobody stated) |
| POST | `/scraper/sec-ex21/run` | contributor | Statutory subsidiary list of one issuer from its latest 10-K Exhibit 21 (20-F Exhibit 8.1): name + jurisdiction per subsidiary, `controlling` edges with no invented stake, the filer's tree where the exhibit shows one. One annual filing = one ingest (`status: fresh` until a newer filing appears; `?force=true` re-reads). 409 until the SEC EDGAR scrape has stamped the CIK |
| POST | `/scraper/sec-acquisitions/run` | contributor | Acquisitions one filer's own 10-K / 10-Q XBRL facts state (`BusinessAcquisitionAxis` members with a consideration-transferred fact): acquirer → acquired company with the **closing date as a stated start**, the price paid (`value_usd`), `read_from: field`; announced-only deals are counted (`pending_only`), never written. `?max_filings=` (1–25, default 8, newest first), `?force=true` re-reads. A pair the Exhibit 21 already draws keeps the list's answer and gains the date and price (`enriched`); a pair a register draws through a chain is flagged `shortcut`. 409 until the SEC EDGAR scrape has stamped the CIK |
| POST | `/scraper/open-corporates/run` | admin | Run an OpenCorporates scrape by company name |
| POST | `/scraper/run-all` | admin | Run all enabled scrapers for a company (then auto-dedup). Each source's result carries `seconds`, how long it took (a re-run by a new id and the SEC seat-holders pass included; the rebuild's timings, 2026-11-11). `?depth=` passes through to the Wikidata scrape (see `/scraper/run`). Answers 200 with every source's result even when one errored; its run-log row is then `failed`, naming the source |
| POST | `/scraper/geocode` | contributor | Backfill HQ coordinates via Nominatim (needs `GEOCODING_ENABLED`) |
| POST | `/scraper/backfill-industry` | contributor | Fill-only industry codes: EDGAR's SIC for SEC filers without one, stored UK SIC codes into statements (`?limit=` caps the EDGAR lookups; needs `SCRAPER_ENABLED` + `SCRAPER_SEC_EDGAR_ENABLED`). Returns counts and a 20-company sample; the scrape scripts call it after their passes |
| GET | `/scraper/bods/status` | — | Enabled state of the bulk GLEIF / UK datasets (imported from the CLI, not HTTP) |
| GET | `/scraper/sources` | — | Per-source toggle states + `kind` (`instant` = query-driven, on-demand; `bulk` = scheduled dataset import). On-demand `/scraper/ensure` runs only enabled `instant` sources |
| PATCH | `/scraper/sources/{name}/toggle` | admin | Flip a source on/off |

## Media (images with their credit)
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/media/{kind}/{id}` | — | The credit for a node's image (`kind` = `entity` for the logo, `person` for the portrait): `author`, `license`, `license_url`, `file_page` (the Commons file, the attribution target), `attribution_required`, `source`, `url` — the path of the bytes below, with the bytes' fingerprint as `?v=` so a changed image is a new URL — and `large_url`, the same for the enlarged image (`?size=large`). 404 when the node has no servable image, 503 (with `Retry-After`) when Wikimedia could not be asked. A failure is never remembered as an answer, but the first one starts a two-minute backoff during which nothing uncached is asked for — one wait, not one per panel — and an answer past its TTL is served as it stands until Wikimedia is back |
| GET | `/media/{kind}/{id}/file` | — | The thumbnail bytes (256 px wide), or with `size=large` the enlarged image a click on the panel's image opens (960 px, or the file's own width if smaller). The large file is fetched from Commons only when first asked for, under the thumbnail's credit and licence check, and cached in the bucket under the thumbnail's fingerprint; a Wikimedia failure answers 503 rather than the small file. Both carry an `ETag` (304 on a matching `If-None-Match`). The URL the credit hands out carries `?v=<fingerprint>` and is cacheable for a year (`public, max-age=31536000, immutable`); the plain URL, or one with a fingerprint that no longer matches, for a day (`max-age=86400`); the large URL is pinned by the thumbnail's fingerprint, one version for both sizes |

The browser never talks to Wikimedia: the server resolves the Commons file behind the node (the company's stored logo URL and the person's stored portrait URL, both written by the Wikidata scraper from P154/P18; a person without one falls back to their Wikipedia page's image — never a guess by name), reads its licence metadata once, and keeps bytes and credit in the shared bucket under `images/` and in memory (a month; "no image" a week). Only public-domain and CC0 / CC BY / CC BY-SA files are served; NC, ND, GFDL-only and project-hosted fair-use images are refused and the node has no image. Merged ids are followed like on the node routes.

## App

### `GET /app-version`

Whether a released client may keep running. **Unauthenticated** — a client too old
to authenticate still has to learn it must upgrade — and safe to call on every app
start.

```
GET /app-version?platform=ios&version=1.2.3
```

```json
{
  "platform": "ios",
  "min_supported": "1.2.0",
  "latest": "1.4.0",
  "update_required": false,
  "update_available": true,
  "store_url": "https://apps.apple.com/...",
  "message": null
}
```

The **server** compares the versions, not the client: the clients that most need
correcting are the ones running whatever comparison bug shipped with them, and
`"1.10.0"` sorts before `"1.9.0"` as a string.

It **fails open**. No policy, an unknown platform, an unparseable version or a
database error all answer `update_required: false`. A bug that locked every user
out would arrive on devices that cannot be reached.

Clients should call the **unversioned** `/app-version`. It is served under `/v1`
too, but a version check that a version bump can move is not a check.

### `PUT /app-version` — admin

Replaces the policy for all platforms at once. A full replace rather than a merge,
so a partial update cannot raise the iOS minimum while leaving Android pointing at
last year's store URL. Stored in the database, so locking out a broken client does
not need a deploy.

```json
{ "ios": { "min_supported": "1.2.0", "latest": "1.4.0", "store_url": "https://..." } }
```

## Federation
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/federation/status` | contributor | Whether federation is on, plus this instance's publish counts |
| GET | `/federation/export` | contributor | This instance's ownership snapshot (signed if a key is set) |
| GET | `/federation/public-key` | contributor | This instance's signing public key + `key_id` |
| GET | `/federation/peers` | contributor | List trusted peers (tokens/keys never returned) |
| POST | `/federation/peers` | admin | Register a trusted peer |
| DELETE | `/federation/peers/{id}` | admin | Remove a trusted peer |
| POST | `/federation/peers/{id}/pull` | admin | Pull a peer's snapshot, verify, import, reconcile |

## Maintenance / advanced
One-off migrations and lower-level tools, mostly for operators. Persons are merged
only through the endpoints under [Persons](#persons); the older
`/scraper/deduplicate-persons` was removed (findings item 125).

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/scraper/proxy-statement/run` | contributor | Read a company's latest DEF 14A ownership table and return each owner's voting power (read-only): `{cik, filing_date, filing_url, share_class_structure, basis, owners: [{name, voting_power_pct, below_one_percent}], note?}` — a multi-class filing without a voting-power column returns no owners; writes a `sec-proxy` run row; 403 when `SCRAPER_ENABLED` or `SCRAPER_SEC_EDGAR_ENABLED` is off |
| POST | `/scraper/proxy-statement/write` | contributor | Read the latest DEF 14A and record each owner's voting power: an SEC EDGAR claim (`filing_type` "DEF 14A", `read_from` "table") and `voting_power_pct` on the pair's active OWNS edge — existing edges only, never a rename (`entity_id` overrides the name lookup; writes a `sec-proxy-write` run row; 403 when the scraper switches are off) |
| GET | `/scraper/duplicate-edges/count` | admin | Count duplicate OWNS edges — active twins, or edges closed on the same day (read-only): `{active_edges, distinct_pairs, duplicate_pairs, redundant_edges, closed_duplicate_pairs}` |
| POST | `/scraper/deduplicate-edges` | admin | Collapse duplicate OWNS edges — active twins and edges closed on the same day — keeping the largest stake (by @rid, provenance-preserving); what the others said is first folded into the survivor. Returns `{duplicates_removed, pairs_cleaned, closed_pairs_cleaned, survivors_folded}` |
| POST | `/scraper/mark-shortcuts` | admin | Flag GLEIF ultimate-parent OWNS edges that duplicate a path already in the graph, so the renderer can omit them without losing companies whose only link is a shortcut. `limit` bounds parents processed. **Re-run after every import** |
| GET | `/scraper/duplicate-entities/name-count` | admin | Count same-name entity duplicate groups — the same company under different identifiers (e.g. two GLEIF LEIs) the id-based dedup can't see. Also reported in the BODS import result as `duplicate_names` |
| GET | `/scraper/duplicate-entities/name-candidates` | admin | The biggest same-name duplicate groups, each tagged with a `confidence` they're the same company — **definitive** (shared wikidata_id/sec_cik/companies_house_id), **high** (same registered address), **medium** (same country+founded), **low** (name only) — with members (id/country/lei/address) for review. `?limit=`, `?min_confidence=` |
| POST | `/scraper/deduplicate-entities` | admin | Collapse Entity duplicates sharing an LEI / Companies House number (heals the recordId-keyed BODS doubling). Background by default (returns `started`; poll `GET /scraper/runs`). `strategy=bulk` (default) keeps one node per id and deletes the rest (fast; drops losers' edges); `strategy=merge` migrates edges first (only finishes on small data). `background=false` runs the sync bounded-batch merge (`?limit=`, returns `remaining`). `strategy=merge` and `background=false` first join an LEI-only node to a CIK-only filer of its name when the filer's own filings state the LEI, or else when GLEIF and EDGAR agree it is one legal entity (`legal_identity`; `lei_bridged` in the result, with `evidence` for the latter; skipped when SEC scraping is off); `bulk` does not |
| POST | `/relationships/dual-listed` | contributor | Link two share classes of a dual-listed company (`DUAL_LISTED_WITH`) |

### Counting companies by country

`GET /entities/by-country?basis=jurisdiction|hq|subdivision` returns `[{country, count}]`.

**`basis`** chooses what "country" means, and it changes the answer where it matters —
BARCLAYS CAPITAL (CAYMAN) LIMITED is `KY` by jurisdiction and `GB` by headquarters:

| basis | property | means |
|---|---|---|
| `jurisdiction` (default) | `country` | where the company is registered |
| `hq` | `hq_country` | where it is actually run |
| `subdivision` | `jurisdiction_code` | registered, one level finer: `US-DE` |

There is **no fallback between them.** A company with no recorded headquarters is not shown
under its registration country in `hq` mode — that would present a guess as a fact and erase the
distinction the parameter exists to draw.

`subdivision` keys the groups by ISO 3166-2 (`US-DE`, `CA-ON`), never by country, so a caller
narrows to one country by prefix rather than mapping the world by it: only ~1% of records state a
subdivision and only six countries use them at all, which makes the null group most of the graph.
"United States, no subdivision stated" is the country total minus its `US-` rows — absent means
*not stated*, never *none*.

Instead, companies with no country for the chosen basis come back as a single group with
**`country: null`**, so the counts still add up to the whole graph. A tenth of it has no country
at all. `GET /entities/without-country?basis=…` lists them.

The counts, and the list of those without a country, read every company. On a small graph
each request does so anew. Where it takes longer than 50 ms the answer is kept for a hundred
times as long as it took (`app/kept_answers.py`), and an aged one is served while the next is
worked out: on the full registers' 14 million companies the map's numbers can be some
five minutes old, and nobody waits for them (findings item 413).

`GET /entities/by-country/{country}?basis=…` takes the same parameter. An unrecognised `basis`
is a **422**, not a silent fallback: a typo should not render the wrong map with nothing to say
so.

## Versioning — `/v1`

**Everything is served under `/v1`, and only there** — `/v1/search/?q=…`, `/v1/auth/login`, and so on. `/search/?q=…` answers `404`.

Until December 2026 the same routes also answered at their unversioned paths, for clients that might have pinned one. There were none: no app had shipped, federation is on hold, and the frontend and the ops scripts call `/v1`. A script or bookmark that still uses a bare path gets `404` and needs the prefix.

A new endpoint goes into its router as usual and is served under `/v1`. A future `/v2` is a second prefix, not a return of the bare paths.

Three paths have no prefix on purpose:

- `/app-version` — the version check; see [above](#get-app-version) for why it must not move.
- `/` and `/health` — uptime monitoring and Render's health check need a URL that never moves.

## Images and their credit

A company's logo and a person's portrait come from Wikimedia Commons, but through this API (`GET /media/{kind}/{id}` for the credit, `…/file?v=<fingerprint>` for the bytes — a new URL whenever the image changes, so a browser may cache it for a year; `…&size=large` for the enlarged view a click on the image opens, fetched only then), not from the reader's browser: Wikimedia sees the server, never the reader's address or what they looked at. The server reads each file's licence from Commons once and serves only public-domain and CC0 / CC BY / CC BY-SA files — a visible credit is all those ask for, and the panel shows it under the image. Bytes and credit are cached in the shared bucket (`images/`) for a month, a "no image" for a week. When Wikimedia is down, the first failure starts a two-minute backoff (nothing uncached is asked for, 503 with `Retry-After`), and an answer past its TTL is served as it stands until the source is back. See [docs/api-reference.md](api-reference.md#media-images-with-their-credit).
