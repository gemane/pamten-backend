# Deduplication — design notes

How Owlgraph finds and resolves duplicates. Three kinds, each with its own signals:

- **Persons** — same person named differently across sources (`app/person_dedup.py`). Covered below.
- **Entities** — the same company as multiple nodes (`app/scraper/maintenance.py`). See [Entity deduplication](#entity-deduplication).
- **OWNS edges** — the same ownership fact recorded twice. See [OWNS edge deduplication](#owns-edge-deduplication).

## Contents

- [Person deduplication](#person-deduplication)
  - [Why duplicates happen](#why-duplicates-happen)
  - [One rule, two doors](#one-rule-two-doors)
  - [The scan — `GET /persons/duplicates`](#the-scan--get-personsduplicates)
    - [Signal 1 — name/alias token set (primary)](#signal-1--namealias-token-set-primary)
    - [Signal 2 — birth date + place](#signal-2--birth-date--place)
    - [Signal 3 — surname + shared company + compatible given name](#signal-3--surname--shared-company--compatible-given-name)
    - [Confidence](#confidence)
  - [Auto-merge — `POST /persons/deduplicate` (+ during scraping)](#auto-merge--post-personsdeduplicate--during-scraping)
    - [When it runs](#when-it-runs)
    - [Scoped after scraping](#scoped-after-scraping)
  - [Merging — `POST /persons/merge`](#merging--post-personsmerge)
    - [ArcadeDB gotcha (important)](#arcadedb-gotcha-important)
  - [Keep-separate — confirmed-different people](#keep-separate--confirmed-different-people)
  - [Merge log — "already merged"](#merge-log--already-merged)
  - [A filing that names the person with both companies](#a-filing-that-names-the-person-with-both-companies)
    - [The survivor is re-keyed when the merge gave it a better hard id](#the-survivor-is-re-keyed-when-the-merge-gave-it-a-better-hard-id)
  - [Undoing a merge — `POST /persons/merge-log/{snapshot_id}/undo`](#undoing-a-merge--post-personsmerge-logsnapshot_idundo)
    - [The three pictures](#the-three-pictures)
    - [The split](#the-split)
    - [Limits](#limits)
    - [Kept while the merge stands](#kept-while-the-merge-stands)
    - [A removal asks about the merge first](#a-removal-asks-about-the-merge-first)
    - [What an undo does with a removal made since](#what-an-undo-does-with-a-removal-made-since)
    - [The command and the guards](#the-command-and-the-guards)
  - [Endpoint summary](#endpoint-summary)
- [Entity deduplication](#entity-deduplication)
  - [One seat, two vocabularies — role synonyms](#one-seat-two-vocabularies--role-synonyms)
    - [One position, one seat at a time](#one-position-one-seat-at-a-time)
    - [The merges carry seats by the same rule](#the-merges-carry-seats-by-the-same-rule)
  - [Same identifier, two nodes — `deduplicate_entities`](#same-identifier-two-nodes--deduplicate_entities)
    - [No importer does this merge itself](#no-importer-does-this-merge-itself)
    - [GLEIF↔SEC](#gleifsec)
    - [The fifth hard id — `register_id`](#the-fifth-hard-id--register_id)
    - [Duplicate OWNS edges](#duplicate-owns-edges)
  - [Id-less parties — collapsed by name at import](#id-less-parties--collapsed-by-name-at-import)
  - [What a merge carries](#what-a-merge-carries)
    - [SUCCEEDED_BY and DUAL_LISTED_WITH](#succeeded_by-and-dual_listed_with)
    - [An edge between the two nodes is dropped, never carried](#an-edge-between-the-two-nodes-is-dropped-never-carried)
    - [An OWNS edge is recreated, not moved](#an-owns-edge-is-recreated-not-moved)
    - [One path merges persons](#one-path-merges-persons)
    - [A merge keeps history](#a-merge-keeps-history)
    - [Claims follow the survivor too](#claims-follow-the-survivor-too)
  - [Apostrophes are dropped](#apostrophes-are-dropped)
  - [Accents and dashes are folded](#accents-and-dashes-are-folded)
  - [A leading "The" is dropped](#a-leading-the-is-dropped)
  - [EDGAR's tag is dropped — one rule for every key](#edgars-tag-is-dropped--one-rule-for-every-key)
  - [Dotted abbreviations and the German partnership forms](#dotted-abbreviations-and-the-german-partnership-forms)
  - [A legal form goes only at the end of a name](#a-legal-form-goes-only-at-the-end-of-a-name)
    - [A leading form stays, in every country](#a-leading-form-stays-in-every-country)
  - [Spaced abbreviations are abbreviations](#spaced-abbreviations-are-abbreviations)
    - [A changed rule can make two entities share a key for the first time](#a-changed-rule-can-make-two-entities-share-a-key-for-the-first-time)
  - [Design note: country-aware legal-form stripping (not built)](#design-note-country-aware-legal-form-stripping-not-built)
  - [Same company, different identifiers — detection only](#same-company-different-identifiers--detection-only)
    - [The confidence of a same-name group](#the-confidence-of-a-same-name-group)
    - [The full-DB scan detects, it does not auto-merge](#the-full-db-scan-detects-it-does-not-auto-merge)
    - [Scoped after scraping — `deduplicate_entities_for`](#scoped-after-scraping--deduplicate_entities_for)
  - [An LEI the filer's own filings confirm — `_bridge_sec_lei`](#an-lei-the-filers-own-filings-confirm--_bridge_sec_lei)
  - [When no filing states the LEI — the registers decide (`legal_identity`)](#when-no-filing-states-the-lei--the-registers-decide-legal_identity)
    - [Step 1 — the same legal name, legal form kept](#step-1--the-same-legal-name-legal-form-kept)
    - [Step 2 — the same place of registration](#step-2--the-same-place-of-registration)
    - [Step 3 — a weak record needs one more match, at its own date](#step-3--a-weak-record-needs-one-more-match-at-its-own-date)
    - [Step 4 — veto: a child of the matching record](#step-4--veto-a-child-of-the-matching-record)
    - [Step 5 — veto: a dead entity files nothing](#step-5--veto-a-dead-entity-files-nothing)
    - [Where it runs](#where-it-runs)
    - [What a JOIN leaves behind](#what-a-join-leaves-behind)
    - [The eight pairs of the 2026-10-30 rebuild](#the-eight-pairs-of-the-2026-10-30-rebuild)
    - [The securities bridge — CUSIP → ISIN → LEI](#the-securities-bridge--cusip--isin--lei)
- [OWNS edge deduplication](#owns-edge-deduplication)
  - [A foreign owner Companies House records — `_bridge_psc_gleif`](#a-foreign-owner-companies-house-records--_bridge_psc_gleif)
    - [The test — all three must agree, and the date](#the-test--all-three-must-agree-and-the-date)
    - [GLEIF's own parent link stands in for the building](#gleifs-own-parent-link-stands-in-for-the-building)
    - [Several same-name GLEIF records that agree](#several-same-name-gleif-records-that-agree)
    - [What a JOIN does](#what-a-join-does)
    - [Measured](#measured)
  - [Claims-only sources](#claims-only-sources)
    - [The seed — `SCRAPER_WIKIDATA_DATA_MODE`](#the-seed--scraper_wikidata_data_mode)
  - [Wikidata node hygiene](#wikidata-node-hygiene)
  - [Importers follow the merge forwarding](#importers-follow-the-merge-forwarding)
  - [Merging entities](#merging-entities)
  - [Merged ids](#merged-ids)
  - [Duplicate persons](#duplicate-persons)

# Person deduplication

The scan and the merge of the certain groups are `app/person_dedup.py`, what makes two names or
two birth dates one is `app/person_names.py`, and every merge goes through `app/person_merge.py`.
`app/routers/persons.py` holds the routes; the UI is the Scraper tab's **Review duplicate
persons** modal.

## Why duplicates happen

Different sources name the same person differently, and none of them agree:

| Source | "Larry Page" appears as | "Bill Gates" appears as |
|---|---|---|
| Wikidata | `Larry Page` (+ aliases) | `Bill Gates` (+ aliases) |
| SEC EDGAR (Form 3/4) | `Page Lawrence` (last-first) | `Gates William H Iii` |
| BODS / manual | `Lawrence Page` | `William H. Gates III` |

- Each source writes an entry of its own and knows a person by a number only
  ([below](#one-rule-two-doors)), so these land as separate nodes.
- External-id reconciliation (the trick that works for *entities* via LEI/CIK/QID)
  doesn't save us here: most SEC-only filers have no shared identifier.
- So person identity has to be resolved on the **names themselves** — and **every scrape
  recreates the duplicates**, which is why auto-merge runs as part of scraping (below).

## One rule, two doors

`app/same_person.py`, findings item 276: something besides the name must agree before two
entries are one person. The user, 2026-12-23: "I expect the use of the same helper for all
person merges."

**A writer** finds a person

1. by the number a register gave them — the SEC's CIK, Wikidata's item; else
2. as the entry **its own source** has already written under this name (or alias) **at this
   company** (`own_entry`): the same statement read again, another form of the same filer. A
   line of that source to the company counts, a place in a filing group that holds it, and
   the source's claim where a merge left the line to the other source.

Anybody else of the name is left alone, and the writer makes a new entry. Every person
writer is told the company (`company_id`); without one it finds nobody by the name.

| Place | What it may take |
|---|---|
| The SEC's writers (`_upsert_person_by_name`: 13D/G filers and group members, seats, Form D), OpenCorporates | 1, then 2 |
| A former seat to close (`runner_sec._find_person`) | 1, then 2 |
| Wikidata (`runner._upsert_person`) | the item, nothing else |
| A row of an ownership table (`_table_holder_node`) | the one person of the name whom any source ties to the issuer, else who files beside the issuer in a 13D group on another company (`named_beside`, findings item 367); it creates nobody |
| Another server's snapshot (`federation`, switched off) | a number, else what the same server brought before |

Where father and son both fit a statement without a number, the entry without a number is
taken, and made when there is none: it stays that one on the next run.

**The duplicate check** joins two entries. It runs after every scrape (and between the
sources of a run-all, before EDGAR is asked about the officers a later source wrote), writes
a line in the merge log and can be undone. Everything below describes it.

Why: until 2026-12-23 each writer took any person of exactly the name, whatever the company.
Only another CIK stopped the SEC's writer, and nothing stopped Wikidata's.

- The check never saw what they had joined: one entry, no line in the log, no undo. On dev 33
  persons with SEC and Wikidata lines had been joined so, 31 of them with a company in common.
- Who was one and who was two depended on the order of writing. Nelson Peltz of Trian's group
  at Wendy's and Nelson Peltz on Unilever's board were one entry until a rebuild wrote the
  filing groups before the UK's officers.
- 214 of dev's 1,947 SEC persons (11 %) have a namesake of exactly their name among the
  13,975,329 individuals of the full UK register. Of 28 Wikidata persons with a birth month
  and a namesake there, 21 have none born in that month: the namesake is somebody else.

`tests/test_same_person.py` fails on a query that finds a Person by the name anywhere else.

## The scan — `GET /persons/duplicates`

`scan_duplicate_groups()` loads every person once, then buckets them by three
independent signals. A bucket with ≥2 people becomes a candidate group.

### Signal 1 — name/alias token set (primary)

`_name_key(name)` reduces a name to an **order/case/honorific-insensitive token tuple**:
lowercase, fold the accents, split on non-alphanumerics, drop honorifics (mr/dr/…), sort.
So `Page Lawrence` and `Lawrence Page` both key to `(lawrence, page)`.

- **Middle initials are dropped too** — `Eric E. Schmidt` keys to `(eric, schmidt)`, the
  same as `Eric Schmidt`; an initial is an abbreviation, not a different name. Only
  while at least two substantive tokens remain: `J. Smith` keeps its initial, because
  `(smith,)` would match every Smith in the graph.
- **Accents are folded** (`app.searchable.fold`, findings item 352): `George Muñoz` keys to
  `(george, munoz)`, as the SEC's `George Munoz` does. The words were cut out of the name as
  written with `[a-z0-9]+` before, which made `(george, mu, oz)` of him.
  - A name with ä, ö, ü, ø or å has a second key, written out (`_name_keys`): `Döpfner`
    meets both `Dopfner` and `Doepfner`.
  - Words of any script count. A name in Cyrillic or Chinese had no key at all, so two
    entries of it met only through a shared id or a birth date with its place.
  - The surname, the given name and the birth place of the other two signals are folded the
    same way, and so is the name the full-text fetch asks for.
- **Each person is indexed under the key of their `full_name` and every Wikidata
  alias.** That's what links a node stored under a legal name to a common-name node:

  ```
  "Gates William H Iii"  → key (gates, h, iii, william)
  "Bill Gates"           → keys (bill, gates)  AND  (gates, h, iii, william)   ← alias "William H. Gates III"
                                                └── shared bucket → matched
  ```

- **Distinctiveness is judged on the token set that *actually matched*** (a hit on the
  4-token alias is "distinctive" even though "Bill Gates" is only two tokens).

### Signal 2 — birth date + place

Same `(birth_date, normalized birth_place)` → same person across unrelated name
spellings (e.g. "Larry Page" / "Lawrence Page" if both carry a birth date). Birth place
may be missing (BODS gives date only); a shared date alone still counts. The date is a full
one: a year and a place, `1950-00-00` in New York City, say nothing (findings item 372).

### Signal 3 — surname + shared company + compatible given name

Catches nickname/legal-name variants that share **no** token set or birth date —
`Larry`/`Laurence` Fink, `Rob`/`Robert` Kapito. Two people qualify when they:

1. share a surname (`_surname_key` — parsed `last_name`, else the final name token),
   **and**
2. have **compatible given names** (`_first_compatible`), **and**
3. share a connected company (checked in `_emit`).

`_first_compatible(a, b)` is deliberately lenient:

- exact match;
- the shared nickname table (`app/scraper/names.py`, `same_given_name`: Bob↔Robert,
  Larry↔Lawrence, Steve↔Stephen or Steven — the one table the scrapers' seat and
  table-row matcher uses too; findings item 224);
- a prefix (Dave↔David);
- a shared two-letter stem (Larry↔Laurence).

The **shared-company requirement is the gate**: without it, everyone named "Smith" would
match. With it, siblings like **Elon/Kimbal Musk** are *not* flagged (different given
names, incompatible), while variants of one person are.

### What two entries have in common

A shared company is a holding, a seat, or — from a 13D filing group the person is a party of
(`same_person.Ties`) — the company the group holds, and the group's other parties:

- Paul S. Levy of JLL's group and Paul S. Levy on the board of the same Builders FirstSource;
- James Healy on Vera Therapeutics and on Jade Biosciences, each time beside the same
  Sofinnova funds.

313 of dev's 332 group members have no other line, so the check took them for people without
any company (findings item 276). Signal 3 leaves the groups out: a family's 13D is full of one
surname at one company.

### Confidence

`_emit` ranks each group:

| Confidence | When |
|---|---|
| `high` | name/alias-token match **and** (a shared company, see *What two entries have in common*, **or** a shared birth date, see *The birth date* below) — two entries with letter for letter the same name included, since 2026-12-23 |
| `medium` | distinctive (3+ token) name match, **or** a surname+company variant, **or** namesakes whose companies belong to one group (below) |
| `low` | common 2-token name match, no corroboration |
| + `likely_distinct` | conflicting birth dates on an otherwise-matching group ⇒ probably different people (Keith vs Rupert Murdoch) — never auto-merged; the members inside it whose dates agree are still judged as a group of their own |
| + `likely_distinct`, definitive | two different **SEC CIKs**, two different **Wikidata items**, or two different **generational marks** ("…, Sr." against "…, Jr.", II against III; "Junior" / "Senior" and the UK register's "Jnr" / "Snr" count as Jr. / Sr., findings item 147 — read across a member's name *and* aliases, `app.generations`) ⇒ two people however alike the names — never auto-merged. So are two parties **one statement** of a filing group names (`Ties.named_together`): a family's 13D lists father and son; one party spelt otherwise in a later statement was last named before the new spelling appeared. The marks rule came from Berkshire's 2022 director "Thomas S. Murphy, Jr.", folded into his father (dead since 2022) when the son's "Thomas Murphy" alias matched and the shared company corroborated it (2026-10-25) |
| capped at `medium` | a mark on one name and none on the other ("Thomas S Murphy Jr" / "Thomas Murphy"): a doubt, not a verdict — a father is rarely written "Sr." — so it waits for a human unless a birth date settles it, or *one seat* (below). The same mark on both sides (SEC's "Gates William H Iii" / the alias "William H. Gates III") merges as before |
| capped at `medium` (`same_person.doubt`) | one name at one company, no birth date, and a sign of father and son: **one died before a filing of the other** — a seat taken after the death, or any register's statement more than a year later (Wikidata dates an undated seat by the day it was read, so its lines do not count) — or **one register of people lists both** there under two numbers (Companies House gives one director several, so it proves neither) |

Letter for letter the same name used to wait for a human too, on the user's word of
2026-09-11: father and son look like that. Two sources' entries of one person look like that
far more often — Elon Musk, Sergey Brin and 29 more on dev, whom the writers had joined by
the name alone. The user chose to join them (2026-12-23) and to keep the signs above.

#### A mark on one name, and one seat

`same_person.same_seat`, findings item 365; the user, 2026-12-24. Wikidata lists every name a
person was ever given, the SEC the one they file under. So one person can carry a "Jr." on one
side alone: Reed Hastings (alias "Wilmot Reed Hastings, Jr.") stood twice on Anthropic's board,
Joe Gebbia on Tesla's, Charles Moorman ("IV") on Chevron's.

Such a pair is joined when the SEC and Wikidata both name them in the same open seat of one
company, and all of this holds:

- It is one position (`canonical_role`: a "Director" is a "Board Member"; a chairman is no chief
  executive — State Street's Ronald O'Hanley waits for a human).
- Nobody else of the name holds the seat. A father and a son on one board are two insiders, and
  the SEC names both.
- Wikidata dates its seat. It keeps many a seat open whose holder has left, and an undated one
  can be the father's.
- The SEC's start, where it states one, lies within a month of it, at the precision each gives.
  Of the 51 open seats both date on dev, 49 do; the other two are years apart, because the
  company was listed long after the seat began.
- Where the SEC states no start, the mark is Wikidata's: a record the SEC keeps as "…, Jr."
  says there is another of the name.

The merge log names the seat. Every other such pair waits as before.

#### Namesakes at two companies of one group

`person_evidence.SAME_GROUP`, findings item 231. A hint for the reviewer and nothing
more.

What the code does:

- Where every two members have a company each of which one controls the other, or which
  one company controls, the group is `medium` with the reason "their companies belong to
  one group — rule out a relative".
- The test is `CompanySide.one_group`, one step up; control as
  `stake_views.controls` defines it — GLEIF's parent, a subsidiary list, a majority;
  never an investor's 13G stake; open edges only.
- It is **never merged on it**, and it has no grade in `merge_quality` for that reason.

Why a hint: EDGAR gives an insider no birth date and Companies House gives an officer no
SEC number, so the director of a listed company and the director of the group's UK
subsidiary share only their name. Yoshimitsu Goto at PayPay Corp (SEC) and at SB Global
Advisers Limited (Companies House, born 1963-02), both SoftBank's.

Why never a merge: a father and a son sit on two boards of a family group as easily, and
name + group is weaker than name + company: the two are not even at one company together.

- On dev four of the twelve bare-namesake pairs were such (SoftBank, BlackRock twice,
  Sony).
- What merges them is a second fact about the person: a filing that gives them a post at
  both companies ([below](#a-filing-that-names-the-person-with-both-companies)).

#### The birth date

Sources state a birth date at different precisions: Companies House (officers and PSC) a
month, `1957-08`; Wikidata a day, or a year written `1957-00-00`. `births_compare` reads
two dates at the precision both state (findings item 122, 2026-11-16):

| The two dates | Verdict |
|---|---|
| `1957-08` and `1957-08-11` | **the same** — compared as strings they were "different birth dates", which kept Wikidata's Masayoshi Son, Simon Keswick and C. S. Venkatakrishnan beside their register twins as "likely distinct" |
| `1967-06-01` and `1967-05` | **different** (the sources disagree: review) |
| a year alone that agrees | **neither** — one namesake in forty shares it |

**Only the members who state a date are held together by it** (`birth_clusters`).

- The members whose dates agree are emitted as their own group, and the whole group is
  then judged without the birth signal.
- A month that lies between two different days of it holds nobody together.
- Why: a same-name group used to merge whole as soon as two of its members shared a
  date, so a third without any date merged on its name alone (10 officer ids among the
  6,102 people in the register history of dev's 281 UK companies, 7 of them at another
  company).

A full birth date still stands alone. The merge log's reason says "same birth month" or
"same birth date", so the month merges can be listed.

#### How strong a month is

Measured on that register history: 244 pairs of two officer ids with the same name and a
month each — 231 the same month, 13 another (6 of those one man with a typo).

- Two different people share a month about once in 240, so ~0.05 of the 231 are expected
  to be wrong.
- A rule asking for a shared company as well would have sent 84 of the 231 to review,
  all plainly one person at sister companies.
- **This held at dev's size only**: the number of namesake pairs grows with the square
  of the persons.

#### The month at register scale

Findings item 124, measured 2026-11-21 on the full UK PSC snapshot of 2026-10-16:
14,010,118 people, 7,239,834 names by `_name_key`, every one with a birth month.

- 2,405,972 name-and-month groups hold 53 % of the entries — mostly one person at
  several companies, the merge that is wanted.
- But the register's birth months amount to about 605 equally likely ones, so two
  different people of a name that spans *m* months share one with probability
  m(m−1)/2/605.
- At least 25,256 groups hold two different people, three quarters of them under the
  9,891 names with twenty months or more ("Ali Muhammad" 341, "David Smith" 331).
- For the names of dev's scraped persons — what a scoped scan starts from — about one
  group in six.

So a shared month merges only:

- under a **rare name**: its bearers in the scan span at most `PERSON_RARE_NAME_MONTHS`
  (3) birth months (`_name_months`). 7,090,650 of the 7.24 million names are rare by
  that measure and hold 2,037,128 of the groups; 1,184 of those are expected to be two
  people (0.058 %). The reason says "a rare name";
- or beside **a second fact about the same two people** — today a shared company. The
  149,184 other names wait for one ("a birth month alone does not tell namesakes apart —
  the name spans N birth months").

The register's own check: where two entries of a group carry an identity-verification
day, the days differ

| Months the name spans | Groups whose days differ |
|---|---|
| ONE birth month — one person verified twice, the floor of this measure | 4.0 % |
| two or three | 3.7 % |
| five or more | 7.1 % |

#### What the two companies say

`app/person_evidence.py`, step 3 of item 124.

Under a common name two entries of one birth month are also linked when their two
different companies:

- **share an owner or officer** — the same node, or two entries of one name and birth
  month (the co-owner's own duplicates) — who is tied to at most 50 companies (a fund
  manager at both is no sign of one person);
- **own one another**;
- **share a registered office** (`address_normalized`) that is no agent's: not at one of
  the 23,847 UK postcodes with more than 20 live companies
  (`app/scraper/data/uk_mass_office_postcodes.txt`, from the Basic Company Data of
  2026-07-01 — 48 % of all UK companies sit at one), and not an address the graph itself
  holds more than 20 entities at.

When it is asked:

- Only for a pair whose birth dates agree, and only where it decides (not under a rare
  name).
- A company with more than 200 ties and a person tied to more than 50 companies are not
  read.
- The merge log's reason names the evidence ("their companies share an owner or
  officer").

Measured on the full register for the 368,860 groups of a name with more than three
birth months: this evidence joins 72,587 groups completely (20 %) and makes 246,566
merges.

Against the identity-verification day, the pairs it links differ in 0.93 %:

| Evidence | Pairs whose days differ |
|---|---|
| a shared owner | 0.55 % |
| an ownership | 0.74 % |
| an office | 1.64 % |
| the floor: pairs of a name with ONE birth month | 1.80 % |

That is under the floor, i.e. no measurable error.

#### What the register itself says: match keys

`app/person_keys.py`, step 5 of item 124.

**The identity-verification day.** A PSC record may state the day Companies House
verified the person's identity (1,140,028 of the 14 million entries in October 2026; it
is becoming mandatory).

- The import keeps the day — and nothing else of the verification details — as
  `Person.match_keys` token `v:<day>`.
- Two entries of one common name and birth month that share it are linked ("the same
  identity-verification day").
- The 1.1 million verifications fall on about 307 equally likely days, so of the
  common-name pairs it links about 0.002 % are expected to be two people.
- **A different day is no evidence and no veto**: one person is verified again when an
  agent files for them — the days differ in 4.0 % of the groups of a name only one
  person bears.
- A merged person carries the keys of both entries, and a split gives each its own back.
- The keys are private to the dedupe (see `docs/data-model.md`).

**The correspondence postcode, as a keyed hash** (step 6; decided by the user on
2026-11-21, the lawyer's view still to be asked): `p:<16 hex>`, HMAC-SHA-256 of the
postcode under `PERSON_POSTCODE_HASH_KEY`.

- The readable postcode is not stored — the graph holds no address of a person.
- Two entries of one common name and birth month at one postcode are linked ("the same
  correspondence postcode").
- Measured on the full register: name, birth month and postcode make 1.6 million merges
  with at least 175 expected wrong. Of the 316,956 groups of a name with five or more
  birth months the postcode joins 90,868 completely, and with the company-side evidence
  121,238 (38 %).
- Against the verification day the pairs it links differ in 0.9 % (floor 1.8 %).
- **No key for an agent's postcode**: the 574 postcodes more than 1,000 people give
  (`app/scraper/data/uk_mass_person_postcodes.txt`) hold 2.0 of the 13.9 million entries
  with a postcode, and two namesakes can share a formation agent.
- **No hash without the key setting.** The hash is made at import, so a graph loaded
  before the key was set gets its postcode keys at the next full PSC import. Changing
  the key makes old and new hashes strangers to each other (re-import, do not rotate
  casually).

#### The officer id as a bridge

Step 4, no code of its own.

The register writes a person of significant control once per company statement, but
links an OFFICER across companies by its own id (`choff:{id}`). Most owners are also
directors of their company: each owner entry shares that company with the officer of the
same name and birth month, and the chain of two shared companies makes the two entries
and the officer one person. It works wherever `ch-officers` has read the companies.

#### What the person's page says

`app/person_identity.py`, `app/merge_quality.py`; step 7 of item 124 and the user's "how
sure" step.

The person profile carries an `identity` block.

**`merged`** — the records folded into this person, found under every id the person has
had (a merge logs the keeper's id of the day), without the undone ones. Each says how
sure it was, read off the merge log's reason; the person's own tier is the weakest of
them.

| Tier | The merge's reason |
|---|---|
| **proof** | one SEC filer number |
| **confirmed** | a person asked for it |
| **strong** | a birth date to the day, or a birth month beside a second fact, or a filing of one company that gives the person a post at the other — the entry carries its `evidence_url` |
| **likely** | a birth month under a rare name, or one company without a birth date |

**`namesakes`** — the other persons of the same name and birth month the dedupe left
apart: two people, or one person nothing links.

- Up to ten, with the count and up to three companies each.
- A suppressed one is not listed, and a person without a birth month has no list.
- Under a common name this is what the page shows instead of a guess.

#### Evidence links two people, not a group

The members are joined pair by pair (`_components`):

- those a shared company links are emitted as a group of their own;
- a chain of links (A with B at one company, B with C at another) is one person;
- the rest stay for review ("only some of them share a company").

Why: one company shared by two of ten namesakes used to make the whole group "high".

#### A full scan has a size limit

It loads every person; above `PERSON_FULL_SCAN_MAX` (200,000) persons it is refused —
`GET /persons/duplicates` and `POST /persons/deduplicate` answer 409,
`manage.py dedupe-persons` exits 1 — and the scoped scan (`--scraped-only`) is the way.

- A scoped scan counts a name's months among the persons it fetches for it (the same
  full name or alias), so a name written in another word order can look rarer than it
  is.
- Merging at import, over the whole register file, is planned with the production
  server.
- A full scan reads every person's companies in **one query** (a scoped scan asks per
  person, for the few it touches). Asked per person, the scan of 7,700 people made 1,075
  round trips and the review list took 17 seconds to open; it takes under a second now
  (2026-11-22).

#### The run repeats its scan while a pass merges anything

Findings item 145, at most `DEDUP_MAX_PASSES` = 5.

- The next pass sees the survivor of a merge with both seats and judges the pair again
  on what the records hold now.
- The forward of a vanished record is deliberately not followed: that would merge on
  evidence collected for another record and skip the checks (two Wikidata items, a Jr.
  on one side).
- A scoped run goes on from its seeds plus the survivors.
- A dry run is one pass.
- The review list a run returns is the last scan's, so it shows what is left after the
  merges.

Why: a merge changes what the scan saw. On dev two officer records of "Robert
Christopher Massey" merged on their rare name, and the one merged away was the one that
shared a company with "Robert Massey" — that pair, rated high in the same scan, could no
longer be merged from it and stayed on the review list.

#### Groups already confirmed distinct

Groups already confirmed distinct via keep-separate (below) are dropped from the scan
(`_all_pairs_dismissed`).

## Auto-merge — `POST /persons/deduplicate` (+ during scraping)

`deduplicate_high_confidence(apply=True)` runs the scan and merges **only
`high`-confidence, non-`likely_distinct`** groups; everything else is returned under
`needs_review`.

### When it runs

**On demand** via `POST /persons/deduplicate` (`apply=false` = dry run) and
`manage.py dedupe-persons` (`--dry-run`) — a **full** scan of every person, refused above
`PERSON_FULL_SCAN_MAX` persons.

- `--scraped-only` seeds the scoped scan from the persons with a SEC CIK or Wikidata
  item instead, bounded on a graph with millions of register persons: 188 s for 1,480
  seeds on dev against 1 s for the full scan of 1,509, the same groups.
- The rebuild runs it in step 7, after the replay. Until 2026-11-05 nothing ran a full
  scan, and the twins the scoped dedup cannot see (a spelling written in an earlier
  scope — findings item 55) stayed for good.

**Automatically after every scrape** — `run-all` *and* the single-source runs
(`/scraper/run`, `/scraper/sec-edgar/run`, `/scraper/open-corporates/run`, the SEC
enrichments: EX-21 and its history, acquisitions, Form D, 13F, a filer's holdings).

- Gated by `SCRAPER_AUTODEDUP_ENABLED` (default on).
- Best-effort, so a dedup failure never fails the scrape.
- Wired via a re-entrant `_with_autodedup` decorator on the scrape entry points: a
  scrape nested inside another (run-all calls the single-source runners) shares the
  outer touched-set and skips its own dedup, so the merge runs exactly once, at the
  outermost scrape.
- `tests/scraper/test_scrape_scope.py` checks that every `run_*` entry point carries the
  decorator and no helper does (it had drifted onto two helpers, #210 and #349, leaving
  the standalone SEC scrape and EX-21 run unscoped until 2026-10-28).

- A run-all joins once before that, when a source after the SEC's wrote officers without a
  holding (`graph_writer.join_written_persons`): the SEC's seat-holders pass would ask EDGAR
  for the Form 4s of a person whose other entry has just been written from them.

### Scoped after scraping

The full person scan is O(all persons) — fine at a few thousand, but it crawls once the
graph holds millions (e.g. after a UK PSC import).

- So the post-scrape auto-dedup passes `seed_ids` — the persons that *this* scrape
  created/updated (tracked via a context-local collector in the scraper).
- The scan is then restricted to those seeds plus existing persons sharing an exact
  full-name / alias / `wikidata_id`.
- Each is one lookup per value, from an index. The aliases are a stored list, and "who
  bears this name among them" is answered by an index over the list's elements, which only
  SQL's `aliases CONTAINS :name` uses. Until 2026-12-27 the index was one over the whole
  list and the question was asked in Cypher (`$name IN p.aliases`): both read every
  person, about 74 times per company scraped (findings item 413).
- The dismissed-pairs (`NOT_DUPLICATE`) lookup is short-circuited by a SQL count so it
  never full-scans persons when there are none.

#### What makes the candidate set reach its targets

The first two were fixed 2026-08-28 after "Eric Schmidt / Eric E. Schmidt" and "Larry
Page / Page Lawrence" survived every scrape while the *full* scan found them instantly.

- **The alias side is queried**, not just other nodes' `full_name`. SEC writes "Page
  Lawrence"; the Wikidata node carries that only as an alias, so the full-name probe
  matched nothing and the pair was never even compared.
- **Name variants of each seed are probed as well** (`_name_lookup_variants`): the
  initials-stripped spelling and, for a two-token name, the reversed order. Groups are
  matched on `_name_key`, but candidates can only be *fetched* by exact string — so
  without this a seed could never retrieve the node it would then have matched.
- **The longer spelling is fetched through the full-text index**
  (`_fulltext_name_candidates`, 2026-11-05, findings item 55).
  - The fetch asks `search_text CONTAINSTEXT <surname>` (the index is OR-only over
    tokens, so one word, the rarer) narrowed by `LIKE '%<given name>%'`, capped at 50
    namesakes.
  - A name with fewer than two substantive words sends no query ("J. Smith" would fetch
    every Smith).
  - It only puts the pair in front of the scorer, whose CIK, item, generation-mark and
    birth guards are unchanged. It reads the same columns as every other fetch
    (`_PERSON_COLUMNS`): with a list of its own it had left out the match keys, and the
    check after a scrape did not see that two entries of the register were verified on one
    day (findings item 355).
  - Why: every variant above *shortens* a name, so a seed written under the fuller
    spelling found its twin and a seed written under the shorter one never did. The
    2026-11-04 rebuild wrote News Corp's insiders from EDGAR first and the Wikidata part
    two hours later in its own scope, and "Lachlan Murdoch" stayed beside "Lachlan K.
    Murdoch", "Robert James Thomson" (alias "Robert Thomson") beside "Robert J Thomson"
    — pairs the full scan rated high at once.

#### What is left to the full scan and to a human

- Cross-spelling matches beyond those mechanical families (nicknames, unrelated
  spellings) against *pre-existing* persons are still left to the full scan (
  `POST /persons/deduplicate`).
- Medium/low and father/son cases are left for a human, deliberately.
- `manage.py list-mixed-generations` names every node whose own aliases carry two
  different marks — a relative folded in by a merge made before the rule — to split by
  hand (recreate the relative, move their seats and claims, keep-separate).

## Merging — `POST /persons/merge`

`merge_person_records(keep, dup)` folds `dup` into `keep`:

1. **Re-home edges.**
   - `OWNS` folds onto the kept person's edge to the same target with `COALESCE` (blanks
     backfilled, existing values kept).
   - `HAS_ROLE` is created (distinct tenures dedupe on display).
   - `RELATED_TO` folds in both directions and `MEMBER_OF` is carried one edge per
     group, which is how a merged person keeps their voting-group membership
     (2026-10-26).
   - The property lists come from `scraper/edge_schema.py` — this is the **fifth**
     edge-recreate block, and until 2026-08-28 it was the one the edge-schema audit
     missed: it carried a hand-written 11 of the 25 OWNS properties, silently dropping
     the share counts, the PSC interest fields, `stale`, `shortcut` and the
     ultimate-parent dates from every person merge.
2. **Backfill bio.** `BIO_COALESCE` fields (`wikidata_id`, `sec_cik`, birth/death,
   `wikipedia_url`) fill only where the kept person is blank. One exception: a birth
   date the duplicate states more fully (a day against the kept month) replaces the kept
   one — it is the same date.
3. **Alias.** The dup's `full_name` and aliases become aliases of the kept person, so it
   stays findable (and feeds Signal 1 on the next scan). `search_text`, which is what the
   search reads, is made anew from the name and the united aliases: until 2026-12-29 it was
   left as it was, and "Noriega" found nobody (findings item 428).
4. **Name.** The kept person's own. Of two entries the SEC's filings wrote, merged without
   anybody's choice (the automatic merge, `prove-persons`), the better grounded name stands,
   whichever entry is kept (`app/best_name.py`, findings item 399): "Patrick Slim Domit", as
   the family's Schedule 13D types it, not "Domit Patrick Slim", EDGAR's record turned on a
   guess. Merged by hand, the name is that of the entry somebody chose; a Wikidata item's
   label and another register's name stay as they are.
5. **Migrate claims.** `claim_key` hashes (kind|from|to|source, and for a role the
   canonical role), so claims do **not** follow the edges by themselves;
   `migrate_claims` re-keys them onto the survivor. Left out, they point at a deleted
   node and the survivor's Sources panel loses that evidence (six were stranded the
   first time the fixed auto-dedup ran on dev).
6. **Log + delete.** Write a `MergeLog` row and a `MergedId` forwarding row, re-point
   every stored reference to the dup's id (flags, suppressions, pins, scrape runs —
   `merged_ids.REFERENCE_COLUMNS`, done by the forwarding-row write so no merge path can
   skip it), then `DETACH DELETE` the dup.

**Which node is kept** (`suggested_keep_id`, the first of the group's list;
`person_dedup._stays_first`):

1. a Wikidata node;
2. a name no other member spells with its accents (`person_names.lacks_accents`: "Soren
   Example" and "Soeren Example" stand behind "Søren Example", however many companies they have);
3. the most connected;
4. the better grounded name (`name_basis`), then the shortest;
5. the name's letters and the id, which are no judgements: without them two entries alike in
   everything else were told apart by the order the database lists its rows in (findings item
   399). The later in code-point order comes first, small letters before capitals as in
   `person_names.name_order`, and a random id last.

Rule 2 and the direction in 5 are findings item 446: the alphabet has 'o' before 'ø', so of five
entries of one person, one of them typed without the ø, that one stayed and gave the name.

### ArcadeDB gotcha (important)

The production ArcadeDB **silently no-ops** Cypher that reads a *second* edge's or
node's properties in the same statement — `properties(r)`, `COALESCE(a.x, b.x)` across
nodes.

- So the merge **reads the dup's edges into Python first**, then writes them onto the
  kept person with bound `$params` (`SET nr.x = COALESCE(nr.x, $x)`).
- Only proven patterns are used: `CREATE`/`MERGE` with params and single-node
  `COALESCE(existing, $param)`.

## Keep-separate — confirmed-different people

`POST /persons/keep-separate {ids}` writes a `NOT_DUPLICATE` edge between every pair in
the group; the scan then drops any group whose pairs are all marked
(`_all_pairs_dismissed`).

- Reversible via `DELETE /persons/keep-separate`; listed via
  `GET /persons/kept-separate`.
- This is how Keith Murdoch stays distinct from his son Rupert without being
  re-suggested on every scrape.

## Merge log — "already merged"

Every merge upserts a `MergeLog` vertex keyed on `(keep_id, dup_name)`, so repeated
auto-merges of a re-scraped node bump `count`/`at` instead of piling up rows.

- `GET /persons/merge-log` returns them newest-first.
- Each row carries the `reason`: the scan's own line for an automatic merge ("same
  name/alias (order/spelling/title), same birth month"), `manual` for one asked for
  through `POST /persons/merge` (since findings item 122; older rows have none).
- `evidence_url` is the document that shows the two to be one, where one does (below).

## A filing that names the person with both companies

`app/scraper/person_proof.py`, `manage.py prove-persons`; findings item 276, option B, the
user's choice of 2026-12-23.

No register has a number for a person that another one knows: EDGAR gives an insider no birth
date, Companies House an officer no SEC number, Wikidata neither. So one name at two companies
stays two entries and waits for a human. But companies say in their own filings what else
their directors do:

> Unilever PLC (the "Company") announces that Judith McKenna, non-executive director of the
> Company, has been appointed as a director of Delta Air Lines, Inc. (6-K, 2025-01-16)

The step runs after the person dedup and takes the pairs from its review list:

1. **Which pairs.** One name, no company in common, and no certainty that they are two — two
   SEC numbers, two Wikidata items, Jr. against Sr. stay two whatever a filing says. Birth
   dates that differ within one year are asked about (Vishal Sikka, 1967-05 at Companies House
   and 1967-06-01 at Wikidata); a year or more apart they are not.
2. **Which filings.** EDGAR's full-text index is asked for the person's surname and the other
   company's name in the filings by or about each side's companies: the seats first, then the
   holdings, then the company a 13D group holds and the group's other parties. The short
   documents are opened first (8-K and 6-K, then 13D, proxies, annual reports), the newest
   first, at most ten searches and sixteen documents a pair.
3. **Which passage** (`proof_in`). One paragraph or table row that names the person, then a
   post tied to the other company, with nobody else in between: "Chairman of The Wendy's
   Company", "a member of the Boards of Terminal Investment Limited and OpenAI", "Delta Air
   Lines, Inc. (NED)". "He" counts where the last one named is the person; "Mr. Gould" where
   the document names one Gould. A post that is another company's does not: "Chairman of
   Alpha, announced the merger with Beta".

The two are merged with the reason "same name, and a filing names the person with both
companies", the merge log keeps the link (`evidence_url`), and the person dedup looks at the
joined ones once more. It can be undone like any merge.

Measured (2026-12-23):

- On dev's review list it proves five pairs: Nelson Peltz (Wendy's / Unilever), Judith McKenna
  (Delta / Unilever), Amin Nasser (BlackRock / Saudi Aramco), Vishal Sikka (GSK / Infosys) and
  Lynn Elsenhans (TSMC / Saudi Aramco). It is silent for Robert F. and Robert J. Smith, two
  people, and for five pairs of one group's companies (Rachel Lord, Yoshimitsu Goto …), which
  keep waiting for a human. About 80 requests.
- Asked about every director of six proxies and annual reports against every company their
  biographies name (73 people, 103 companies): 39 posts found, each the right person's.

### The survivor is re-keyed when the merge gave it a better hard id

2026-11-04, findings item 39.

A merge is a way of learning an id: the Wikidata person takes the SEC twin's CIK.

What the code does:

- `merge_person_records` ends with `node_ids.key_on_learning`, as the entity merge has
  since 2026-10-30 — `wd:Q912811` that absorbs `sec:0001195071` becomes
  `sec:0001195071`.
- It returns the id the person lives under. The auto-dedup merges a group's next twin
  into that id and reports it, and `POST /persons/merge` answers with it (`keep_id` may
  differ from the one sent; the sent id still resolves).
- The rename deletes the twin's forwarding row — its id is the survivor's now, live
  again — and writes `wd:…→sec:…`, so every old link resolves in one hop.

Why: before, the survivor kept `wd:` while the same person met under EDGAR's own
spelling (`_upsert_person_by_name` stamps the CIK and re-keys) became `sec:`. After the
2026-11-03 rebuild 90 persons with a QID and a CIK were `wd:` and 36 `sec:`, by spelling
alone.

An officer's entry of Companies House (`choff:…`) that takes a CIK or an item is called by it
too, since 2026-12-29 (findings item 446): its number was taken for the key of a person, but one
person has several. A person of the PSC register keeps `chpsc:…`: its importer would write the
old id again.

## Undoing a merge — `POST /persons/merge-log/{snapshot_id}/undo`

A merge is lossy: seats are folded, blank fields filled, claims re-keyed, the duplicate
deleted. A wrong one — two namesakes born in the same month, noticed years later,
perhaps by the person — could only be repaired by hand.

### The three pictures

Since findings item 123 every person merge stores three pictures in a `MergeSnapshot`
row (`app/merge_undo.py`):

- the kept person **before**;
- the duplicate **before**;
- the survivor right **after** (after its re-keying, if it learned a hard id).

A picture is the node, its edges with the node at the other end, its claims and stake
rows, the stored references to it and the ids forwarded to it. The merge log's entry
carries the `snapshot_id`.

### The split

`merge_undo.split` puts the two back with a three-way rule, so that nothing written
since the merge is thrown away:

| On the survivor now | What the split does |
|---|---|
| an edge or claim the merge **created** (in *after*, not in *before*) | goes back to the duplicate, **in the state it has now** — a seat the register has ended since returns with its end |
| a field, seat or claim the merge **changed** (filled, folded an earlier start into) | gets its *before* value — only where it still reads as the merge left it |
| the duplicate's edge or claim that was **folded** into the survivor's | drawn again on the duplicate from its picture |
| anything **written since** (not in *after*) | stays with the kept person and is listed under `written_since`: nothing says whose it is |

Then:

- the duplicate's node is back under its own id;
- an id the merge gave the survivor (`wd:Q…` → `sec:…`) goes back with the hard id it
  came from;
- flags, pins, suppressions, run-log rows and stake rows that named the duplicate name
  it again;
- ids that forwarded to the duplicate do so again;
- the forwarding row is deleted, so the next register run writes to the duplicate;
- the two are marked keep-separate, so the scan does not merge them again;
- the snapshot and the log entry get `undone_at`, and the snapshot's pictures are
  emptied: the row stays as the log line (ids, names, when, why).

How things are followed:

- Edges by their record id (`@rid`), which a rename and a property update leave alone.
- Claims by what they assert (kind, direction, other end, source, role or filing
  family), because their key hashes the ids.

### Limits

- Only merges made since this shipped have a picture; older ones do not.
- A merge is undone in reverse order: while the survivor is merged into a third person,
  the split refuses and names that merge. After that undo the survivor is a new record
  (new record ids), and its edges are matched by content.
- The split is not one transaction (neither is the merge). It validates first; a failure
  half-way leaves the snapshot open and says where.
- Person merges only. Entity merges have no undo.

### Kept while the merge stands

User, 2026-11-16.

The pictures have no time limit, because a wrong merge must stay repairable whenever it
is found — the purpose lasts as long as the merged person does. Two things end it:

- an undo empties the pictures;
- deleting a person (`DELETE /persons/{id}`) deletes every picture that shows it
  (`merge_undo.forget`) together with the log rows of its merges and everything else
  that names it (`app.node_forget`, see docs/data-model.md "What a delete removes"), so
  an erasure reaches this store too.

A single value removed from the merged person stays in the stored picture — it is what
tells whose value it was — and is handled by the two rules below.

### A removal asks about the merge first

Findings item 126; user, 2026-11-18.

A value somebody reports as wrong on a merged person may simply be the other person's:
then the fix is the undo, and removing the value would take it from the person it is
right for. So the two paths that remove something from a person stop when the person was
made by a merge that still stands:

| Path | Asks when | Answer |
|---|---|---|
| `PUT /persons/{id}` | the edit removes or changes a value the person has (adding one asks nothing) | 409, `detail.code = "merged_person"`, `detail.fields` (the values touched) and `detail.merges`: each standing merge with both names, when, why, and per field whose value it was — `kept`, `duplicate`, `both`, or null for one written since |
| `POST /flags/{id}/suppress` | the flag is on such a person, or on a seat or holding of theirs | the same, with `link`: who brought that seat or holding into the merge |

The caller then either:

- undoes the merge (`POST /persons/merge-log/{id}/undo`), or
- repeats the request with `?merge_confirmed=true`: the merge is right, the removal goes
  ahead, and the answer is recorded on the snapshot (`confirmations`: when, `edit` or
  `suppress`, the field names — no values, nobody's name).

Whose value it was is read from the pictures (`merge_undo.question`).

### What an undo does with a removal made since

Such a removal, after the question, was made on purpose.

- **A value the duplicate brought and the merged person no longer shows is not written
  again** on the duplicate.
  - Removed: always (that also covers a script run on the database).
  - Changed: only when a confirmed edit names the field — a scraper overwriting a field
    says nothing about the duplicate's value.
  - A list loses only the entries that were removed.
  - Name and id are always written.
  - A value the merged person never showed (the kept person's own won) is not a
    removal's business and comes back.
- **A seat or holding both had** — folded into one by the merge — and deleted from the
  merged person since is not drawn again on the duplicate.
- **A suppression written since the merge** names the merged person, and nothing says
  which of the two it was meant for: the undo copies it to the duplicate, so it covers
  both (a person-hide always; a link's only where the duplicate had such a link). One
  older than the merge is the kept person's own and stays theirs.

The report lists all of it under `held_back` (field names and links, no values) and
`suppressions_copied`. A register that still publishes a held-back value writes it again
on its next run (the writers fill an empty field); what it no longer publishes stays
gone.

### The command and the guards

`manage.py undo-person-merge` lists the merges that can be undone;
`manage.py undo-person-merge <snapshot_id>` splits one and prints the report.

Guards at the build:

- 52 real same-name pairs of dev's review list (15 re-keyed by the merge) loaded into a
  test database, merged and split — both persons of every pair identical to before.
- For the removal rules: the 52 real pairs of item 123 split back identical, nothing
  held back.

## Endpoint summary

| Endpoint | Purpose |
|---|---|
| `GET /persons/duplicates` | Scan; returns groups with confidence + suggested keep |
| `POST /persons/deduplicate` | Auto-merge high-confidence (`apply=false` = dry run) |
| `POST /persons/merge` | Merge one pair (`keep_id`, `dup_id`) |
| `POST` / `DELETE /persons/keep-separate` | Mark / unmark a group as distinct |
| `GET /persons/kept-separate` | The "not to be merged" list |
| `GET /persons/merge-log` | The "already merged" history |
| `POST /persons/merge-log/{snapshot_id}/undo` | Split a merged person back into two |

# Entity deduplication

Two ways the same company becomes multiple `Entity` nodes, with different fixes.

## One seat, two vocabularies — role synonyms

Sources name the same position in their own dialect: Form D says "Director", Wikidata's
P3320 gives "Board Member", proxy statements write "Member of the Board of Directors".
Before role writers matched canonically, each spelling drew its own HAS_ROLE edge — one
seat, two rows, and the position could never corroborate itself across sources. Until
2026-12-30 only the link moved where both sources said "CEO": eBay's chief executive stood
as Wikidata's, with a Form 4 behind the link.

What the code does:

- All three role writers (`_upsert_role`, `_upsert_role_sec`, `_upsert_role_oc`) match
  existing edges through `app.roles.canonical_role`, a deliberately conservative synonym
  map (Director ≡ Board Member; CEO ≡ Chief Executive Officer; Chairman ≡ Chairperson —
  but "Executive Officer" is broader than CEO and stays distinct).
- When a more credible source re-asserts a held position, it **takes the single edge
  over** (`graph_writer._take_over_if_more_credible`): the better word (Wikidata's "Board
  Member" becomes SEC's "Director"), the source's name, its document and date, and its
  credibility move together, also where both use one word. A community re-assertion never
  downgrades a statutory seat, and an earlier term of the person's stays with the source
  that stated it.
- Every asserter still shows in the claims table. Role claims are keyed per canonical
  position, so the sources panel counts "SEC EDGAR + Wikidata" as corroboration of the
  one seat, while a "CEO" claim never corroborates a "Director" row.

### One position, one seat at a time

Nobody holds one post at one company twice at once, so an assertion of a position is
about the seat whose period it touches (`app.roles.periods_overlap`,
`graph_writer._same_seat`): an open seat, or the closed spell it falls into.

- The seat keeps the earlier start (`app.roles.combined_start`; one date at two
  precisions keeps the finer — Wikidata holds Ryan Roslansky's LinkedIn CEO statement as
  `2020-06-01` and "June 2020").
- An end stated for a touching period ends it.
- An assertion without a start says nothing about the period: it attaches to the seat
  held, and its end applies only to a seat that began by then.
- Two spells that do not touch stay two seats: Larry Page, CEO of Google 1998–2001 and
  again from 2011 — a second spell needs the first one ended.

Why: the sources rarely agree on the day — Wikidata gives the appointment, the SEC the
Form 3 filed days later, or only the year — and until 2026-10-25 two different days were
two seats, so a Form 3 three days after Wikidata's day opened a second "Director" row
(Chávez at Alphabet; Sugar and Lozano at Apple a day apart).

### The merges carry seats by the same rule

`maintenance._carry_seat`: a seat of the removed node folds into the survivor's seat for
the same position over a touching period, keeps the earlier start, takes an end the
carried spell states, and the more credible asserter's label and citation — the citation
also where both use the same word. Until 2026-12-23 a seat of the kept Wikidata entry went on
citing Wikidata with the SEC's Form 4 folded into it (findings item 276).

Why: matched by label, the post-scrape auto-dedup's person merge put "Board Member"
beside "Director" on every board it merged (12 pairs on dev, 2026-10-25).

## Same identifier, two nodes — `deduplicate_entities`

When the same company arrives from two sources it becomes two nodes that **share a hard
external id** — an **LEI, Companies House number, SEC CIK, Wikidata id or
`register_id`** — so `deduplicate_entities` merges them by that id (sharded by id prefix
to stay under ArcadeDB's query-heap cap).

- This is the **cross-source merge and needs no name match or Wikidata hub**. A UK
  company imported from both GLEIF (`lei:…`) and PSC (`gb-coh:…`) shares
  `companies_house_id` — GLEIF stamps it from the registration number when the registrar
  is Companies House (RA000585), the same value PSC keys on — so the two collapse to one
  node carrying the LEI, the name, and the ownership edges.
- Exposed at `POST /scraper/deduplicate-entities` (background job; `strategy=bulk`
  deletes losers, `strategy=merge` migrates edges first) and
  `python manage.py dedupe-entities`.

### No importer does this merge itself

So it is the first finishing step of every import chain
(`~/scripts/steps/finish-import.sh`, `deploy/ops.sh import`), before the closing of what
ended with a dissolved company (`heal-ends-at-dissolution`), the search index, geocoding
and `mark-shortcuts`.

Why: until 2026-10-05 neither chain ran it, and the test import left 13 doubled
companies:

- 8 GLEIF companies next to their Companies House record (Unilever PLC, Google UK);
- 5 GLEIF companies next to themselves as a PSC foreign owner (Alphabet, Tesla, Nestlé
  S.A.), which broke the chain at the border.

### GLEIF↔SEC

They don't share the obvious key (GLEIF carries no CIK), but SEC does the work for us.

- EDGAR's submissions JSON has an `lei` field, so the SEC scraper stamps `lei_id` on the
  entity (`fetch_company_lei`) — a SEC filer that reported its LEI then merges with its
  GLEIF node by `lei_id`.
- Coverage is partial: regulated/financial filers report their LEI, many operating
  companies don't (e.g. Microsoft's is null).
- For the rest, the only LEI↔CIK path is GLEIF's OpenCorporates id → the OpenCorporates
  record's SEC CIK, which needs a **paid OpenCorporates API token** (the API returns 401
  anonymously; the CIK is only free on their website).

### The fifth hard id — `register_id`

The national business register is the one identifier virtually every real company has.
So GLEIF's `RegistrationAuthority` pair (unambiguous RA *code* + the entity's number
there) is derived into a single scalar `register_id = "{RA code}:{number}"`, e.g.
`RA000585:07524813`. It joins every dedup path and `resolve_entity_id`.

- **Three GLEIF placeholder codes never qualify** — `RA777777` (public legal documents),
  `RA888888` (temporary), `RA999999` (no registration authority / self-registered) —
  because their "numbers" share no namespace: two unrelated self-registered companies
  both numbered "123" would merge.
- **UK companies get `register_id` and `companies_house_id`.** The keys agree on every
  merge, and `register_id` also covers the Scottish/Northern-Irish registers
  RA000587/RA000586 that the `companies_house_id` special case never did.
- **Sources that state only a country** (PSC's `country_registered`, an OpenCorporates
  jurisdiction) contribute a `register_id` only when that country has exactly **one**
  register in GLEIF's RA list (25 countries) — unambiguous by construction. Germany's
  177 per-court registers sharing HRB numbering are exactly why a bare country+number
  key is unsafe.

Further rules reach the rest. `resolve_register_code` runs them in order — named, sole,
place, format, general — and says which fired:

| Order | Rule | Function |
|---|---|---|
| 1 | the register the filer named | `register_for_name` |
| 2 | the country's sole register | the exactly-one rule above |
| 3 | the curated place map | `register_for_place` |
| 4 | number-format rules | `register_for_number_format` |
| 5 | the general-register map | `general_register_for_country` |

#### The register the filer named

`register_for_name`, 2026-09-21 — tried **first**.

A PSC record's `place_registered` / `legal_authority` is free text, but it usually is
the register's name in the filer's language: "Kamer van Koophandel", "Firmenbuch",
"Registre de Commerce et des Sociétés", "CSSF", "Amtsgericht Frankfurt am Main".

What the code does:

- GLEIF's list (re-bundled by `scripts/build_gleif_ra_bundle.py`, now with every
  register's international *and* local names, its organisation's names and its site)
  gives the vocabulary.
- The words are matched accent- and case-folded, plurals folded, connectives dropped —
  the whole name, the name inside the filer's words, or the filer's words inside the
  name (an abbreviation).
- Generic words alone ("Commercial Register" — 176 German courts) never match.
- Two registers fitting equally well means no answer unless one of them is the country's
  audited general register (Ireland's CRO runs the companies register *and* the
  friendly-societies one).
- A small curated alias table (`_REGISTER_ALIASES`) carries what filers write that the
  list does not — "JFSC", "ASIC", "RCS", "Guernsey Registry" — each line citing the
  survey count that justified it.

Why it comes first: this is the one rule that needs no guessing, the one that keys a
**fund** (a filer naming the CSSF gets the CSSF register) and the one that keys a
**German** company (the court names exactly one register, where the country never
could).

#### The curated place map

`register_for_place`, 2026-09-03. It extends the sole-register rule one level down:
"USA" names 64 registers, but a stated *state* names exactly one.

- A US corporate PSC (`place_registered: "Delaware"`, or a `country_registered` that
  names the state — filers do that) and an OpenCorporates `us_de` jurisdiction
  contribute `register_id = RA000602:{number}` and can hard-merge with their GLEIF twin.
- Two safety layers:
  - only **audited countries** participate (US only so far — Bavaria's sole listed
    register is a Foundations Directory, so the raw exactly-one rule would stamp HRB
    numbers onto a registry that never issued them);
  - four states with sector registries beside the corporate register (IL, NY, TX, WA)
    use hand-picked overrides.
- FR → Sirene remains future work with the Sirene import.
- Existing rows cannot be backfilled (only the ambiguous authority *name* was stored
  historically); a re-import populates them.

#### Number-format rules

`register_for_number_format`, 2026-09-20. Where the country names several registers but
the *number's format* names one.

Japan lists four, yet a dashed `0104-01-056795` is the Legal Affairs Bureau company
registration number and nothing else (the 13-digit corporate number is a different
register). SoftBank Group's PSC record carried that number and stayed a name-only twin
of its LEI node until this rule.

#### A tax number is no register's

2026-10-31, findings item 25.

Whatever register a US filer names, a number shaped `NN-NNNNNNN` is its Employer
Identification Number, which no register issues.

- Such a number keys nothing (`_US_EIN`); it stays in `registration_number` as filed.
- A plain nine digits may be a state's own file number and is left to the rules above.

Why: 933 active US corporate PSCs give one — Berkshire Hathaway `47-0813844` beside "US
Securities And Exchange Commission Register" (→ EDGAR, whose id is the CIK), Coca-Cola
`58-0628465` beside "Delaware" (→ a Delaware file number it is not). Keyed, ~900 became
a `register_id` that matched nothing, and each such parent stayed beside its GLEIF node.

#### The general-register map

`general_register_for_country`, 2026-09-20. It is the PSC importer's last resort after
the sole-register rule, the place map and the format rules.

Why: the exactly-one rule reaches 25 of 229 countries, because GLEIF's RA table lists
sector registries — funds, supervisors, pension bodies — beside the corporate register.
The Netherlands has four entries, and 100% of Dutch GENERAL entities sit on the KVK.

What the code does:

- `manage.py audit-registers` measures this on the full LEI-CDF golden copy (3.4M
  records, GENERAL entities only, funds excluded) and writes
  `app/scraper/data/general_registers.json`.
- A country is mapped only where one register holds ≥ 90% of at least 200 entities — 67
  countries.
- The file carries the audit (share, count, number shapes, runner-up) so every entry can
  be re-checked.
- Genuinely split countries fail the test and stay out: Germany (176 per-court
  registers, 8.6% on the largest), the US (per state — the place map's job), Canada,
  Spain, India, Hong Kong, Australia.

#### Measured on the real snapshot

`manage.py audit-psc-registers`: of the 84,045 foreign corporate controllers with a
number in the 2026-09 PSC file, **78.1%** now get a key — up from a handful under the
country-only rule.

| Rule | Controllers keyed |
|---|---|
| named | 27,198 |
| general | 22,539 |
| place | 11,133 |
| format | 2,464 |
| sole | 2,336 |

- What stays unkeyed is what should: a bare "Germany" with an HRB number, "Switzerland"
  with a non-UID number, "Hong Kong" alone.
- The command lists each country's unkeyed phrasings, which is where the next aliases
  come from.
- The country spellings filers use ("Delaware" as the country — 3,000 of them —, "Bvi",
  "Gbr", "Gb-Eng", "U.K.", "United Kingdon") resolve too.
- A "Not Specified/Other" country falls back to the register fields, so "Companies
  House" there means GB and the UK key scheme.

#### One key per national number

The audit also showed GLEIF keying one number under two codes and two spellings:

| Number | The two keys |
|---|---|
| the Swiss UID | under the UID register (55%) *and* the Commercial Register (45%), as `CHE105909036` and `CHE-105.909.036` |
| the French SIREN | under Sirene (95%) and the RCS (5%) |
| the Belgian KBO number | dotted and undotted |

Two keys for one number merge nothing, so `make_register_id` folds the codes (UID
register → Commercial Register, RCS → Sirene) and fixes one spelling per register. Every
producer (GLEIF importer, PSC mapper, OpenCorporates lookups) passes through it, so the
keys agree wherever they are minted.

Hong Kong's CR and Business Registration numbers share a shape but are *different*
numbers and are deliberately not folded.

#### The PSC filer's spelling

2026-10-31, findings item 25.

Companies House PSC filers write a foreign owner's number their own way, and the
snapshot title-cases it: `Hrb726800` for GLEIF's `HRB 726800`, `Fr572076396` and
`RcsParis380129866` for a SIREN, `He109917` for Cyprus's Greek `ΗΕ109917`, `Fn50935F`
for the Firmenbuch's `50935f`, `CvrNo.61056416`, `No931693670mva`, `Gbje109180`. Of the
same-name PSC × GLEIF pairs on one register, 4,190 shared a key and about 2,800 did not.

What the code does:

- `_NUMBER_STYLES` gives one spelling to 19 registers plus the 176 German local courts
  (`_german_court`: section and number, a town in front dropped, upper case).
- Each style rewrites only the shape it recognises (a SIRET gives its first nine digits,
  the SIREN; an ABN its last nine, the ACN; an unknown shape stays as written).
- Gibraltar is left out: zero-insensitive, it would merge two live companies (`00012`,
  `012`).
- Where GLEIF itself writes two spellings, the majority wins: Sweden `556556-2799`
  (97,819 records against 13,606 undashed).

Measured on the full snapshot and golden copy: **673 more pairs share a key** (4,862),
and the 75 keys two LEIs newly share all fold GLEIF's own
DUPLICATE/RETIRED/ANNULLED/MERGED registrations into a live one.

The rest of the gap is a different number, not a spelling: Italian REA against the
fiscal code, Spanish NIF, the Japanese corporate number, US EINs, "N/A".

#### Former register identities

`former_register_ids`, 2026-09-03.

A register pair is a hard id — and it can *move*: Tesla re-registered from Delaware to
Texas in 2024, so the current golden copy no longer carries the pair a PSC filer still
states. GLEIF's archive publishes complete snapshots back to 2018-02-09, so the history
is recoverable.

- `manage.py backfill-former-registers <snapshot.csv.zip>` streams any historical golden
  copy and keeps every pair that differs from today's on the entity's
  `former_register_ids` list.
- The daily delta preserves the outgoing pair whenever it applies a registration move.
- The list joins the hard-id dedup: a pair one node *held* and another node *holds* is
  the same register statement made at two times, and `deduplicate_entities` merges on it
  like any other shared identifier.

### Duplicate OWNS edges

`deduplicate_owns_edges`.

`CREATE EDGE` is not idempotent, so a re-import doubles edges. Every BODS/register
import ends with a best-effort pass that keeps one edge per (owner, target) pair — the
largest stake, then the `direct_or_indirect`-flagged one.

**Closed edges are grouped by end date** (since 2026-10-18).

- Two edges that ended on the same day are one fact, while a holding that ended twice on
  different days is history and stays two edges.
- Why: a bulk re-import recreates every ceased appointment beside its old copy too (8 of
  29 PSC edges on dev after one re-run).

**What the pair's edges said is folded into the survivor first** (`owns_merge.fold`: the
higher-ranked source's answer, the earliest start date, the other's marker or PSC link).

- Why: before 2026-09 the delete was the loss, taking SEC's "listed since" date with it
  after every GLEIF import.
- Edges of **one** source fold too: the re-import's copy is that source's **newer
  statement** (its snapshot date, its link, perhaps a changed stake), and when the old
  edge survives for its `direct_or_indirect` marker the fold moves the new answer onto
  it (`owns_merge.supersedes`, since 2026-10-18: three PSC pairs on dev still cited the
  2016 snapshot after the re-import).
- The result counts these as `survivors_folded`.

**The collector walks the owners, not the edges** (since 2026-09-21).

- It walks the **owners** by their `id` index (an index range read per page of 5,000
  vertices) and expands each page's outgoing OWNS edges as adjacency. A duplicate is by
  definition two edges from the same owner, so page-by-page grouping loses nothing.
- Why: it used to page the *edges* by `@rid`, which has no index behind its ORDER BY.
  Every page was a full scan of the OWNS type, and on the 8 GB sizing box (7.5 GB of
  OWNS, ~15M edges) each page took 4–13 minutes — days for one pass, blocking the finish
  step.
- A server-side GROUP BY is no alternative: it blew the query heap at 700k edges.

## Id-less parties — collapsed by name at import

Not every BODS entity has an identifier. UK PSC files interested parties as free text
with an **empty `identifiers` array** (no LEI, no company number), and re-declares each
controlling party *once per controlled company* — each filing carrying its own
`recordId`. Keying those on the recordId spawned one node per subsidiary (e.g. ~21
separate "Government Of The Emirate Of Abu Dhabi" nodes).

What the code does:

- `bods._entity_node_id` falls back to a **name key** `name:{normalized}` for id-less
  entities (after LEI, after Companies House id), collapsing them into a single node at
  import.
- Meaningful variants stay separate because they normalize differently — "Government Of
  Abu Dhabi (Through Mubadala)" is its own node.
- Takes effect on the next import (existing nodes need a re-import).

Why the name: there is no secondary signal to lean on. The jurisdiction is too coarse (a
whole country) and the per-filing *service* address varies between statements, so name
is the reliable key.

Trade-off: two genuinely-distinct id-less parties sharing a normalized name would merge
— rare, and confined to parties with no registration number.

**Provenance survives the collapse.**

- Each `OWNS` edge keeps its own `source_url`/`source_date`, so every controlled-company
  → party link still cites its filing.
- The merged node accumulates every declaring statement id in
  `Entity.source_statement_ids[]` (capped at 1000 — beyond that the edges still carry
  per-relationship provenance).

## What a merge carries

`_migrate_entity_edges` moves **OWNS**, **HAS_ROLE**, **RELATED_TO** (both directions)
and **MEMBER_OF** from the losing node onto the survivor.

- RELATED_TO was added late: it carried filing-group membership and 13F fund
  affiliation, and until then a merge destroyed it without trace — a party merged into
  another node simply vanished from the group it belongs to.
- Membership is `MEMBER_OF` since 2026-10-26 (`_migrate_membership`, shared with the
  person merge).
- An incoming OWNS from a `VotingGroup` — the bloc over a merged company — follows the
  survivor like any owner's, its label read off the edge.

### SUCCEEDED_BY and DUAL_LISTED_WITH

Both directions, since 2026-11-11 (findings item 92).

- Their property lists are `edge_schema.SUCCEEDED_BY_PROPS` / `DUAL_LISTED_PROPS`, as
  for the other kinds.
- A link the survivor already has to the same company is not doubled; one between the
  two is dropped like any other.

Why: the merge's `DETACH DELETE` took them with the losing node, so a `lei:` predecessor
folded into a `sec:` filer lost its link to the successor — and its claim was re-pointed
at an edge that no longer existed.

### An edge between the two nodes is dropped, never carried

OWNS and RELATED_TO, both directions; each drop is logged.

Why: recreated on the survivor it would read keep → keep, a company owning itself.
Sirius XM's filer owned GLEIF's SIRIUS XM INC. (its Exhibit 21), the securities bridge
joined the two, and the merge drew the only self-loop on dev (findings item 94; the
bridge no longer joins such a pair, see "The securities bridge").

### An OWNS edge is recreated, not moved

So its property list decides what survives.

- The lists live in one place, `app/scraper/edge_schema.py` (`OWNS_PROPS`, `ROLE_PROPS`,
  `RELATED_TO_PROPS`), and the merge Cypher is **generated** from them — a property
  added to the schema is carried through every merge with no edit here.
- Generated with bound `$params`, never `properties(r)`, which prod ArcadeDB silently
  no-ops.
- `tests/integration/test_edge_schema_it.py` is parameterised **over the schema**: every
  property is asserted to survive both merge paths, so a future field is covered the day
  it is added.

Why: hand-written lists here fell behind **four separate times**, the worst block naming
6 of 25 properties while running on every auto-dedup.

### One path merges persons

`merge_person_records` is the only code that folds one person into another.

Why: the first person dedup — `POST /scraper/deduplicate-persons`, a reversed two-word
name and nothing else — was still reachable until findings item 125 removed it.

- It wrote no merge log, no forwarding row and no undo picture.
- On dev it would have merged the register's "Kun-Hee Lee" (1943-01) into Wikidata's
  "Lee Kun-hee" (1942-01-09), a pair the scan holds back for its differing birth dates.
- Its edge helper went with it; the tests that pinned seat folding, property carry-over
  and claim re-keying through it now run against `merge_person_records`.

### A merge keeps history

`maintenance._carry_edge`, used by both merge paths and the manual person merge.

- An **ended** edge is carried over as its own period, unless the survivor already holds
  the very same period.
- An **open** one meets the survivor's open edge and is folded into it —
  `owns_merge.fold` for OWNS, the earliest start for a role — never dropped.
- The OWNS edge dedup folds one source's duplicates too (a re-import beside the old
  edge), and the SEC bloc-retire step deletes only the open 13D bloc row it replaces.
- Time travel shows only what the graph still holds; what earlier merges deleted comes
  back with the rebuild.

Why:

- Before, the dead node's edge was skipped whenever the survivor had a current edge to
  the same target, and the DETACH DELETE then removed it: a 2005–2012 holding vanished
  from every past year, and a stated 2005 start beside a 2020 one was lost.
- The manual merge was worse — its `MERGE … SET COALESCE` folded an ended holding *into*
  the current one and closed it.

### Claims follow the survivor too

A claim's key hashes its endpoints, so `migrate_claims` re-keys each one
(`claims.rekey_claim`):

- moved in place with everything it had, or
- when the survivor already holds a claim for the same assertion, folded into it (the
  one seen last is kept, with the earlier `first_seen_at`).

Why: without it every merge orphaned the dead node's claims and the merged company
showed as uncorroborated.

**One key rule, one place** (`claims.key_for`): a role claim's key includes its
canonical role. The merge once re-keyed without it — a person's roles at a company
collapsed into one claim and the next scrape doubled them (dev: 343 stale keys of 8,678
claims, 119 assertions stored twice).

## Apostrophes are dropped

Every company-name key drops straight, curly and modifier-letter apostrophes first
(`mapper.fold_apostrophes`, called by `normalize_entity_name`, `graph_writer._name_key`,
`sec_lookup._ticker_normalize` and `sec_13dg_text._significant_tokens`).

- Why: EDGAR writes `DOMINOS PIZZA INC`, GLEIF `Domino's Pizza, Inc.`, others
  `Domino’s`. Until 2026-10-30 these were three keys — `_name_key` even split the
  straight apostrophe into a stray `s` word — and EDGAR's Domino's never met GLEIF's, so
  the Exhibit 21 run lost its 19 subsidiaries.
- Known gap: EDGAR's `O REILLY AUTOMOTIVE INC` keeps a space where the apostrophe was
  and still keys apart from `O'Reilly`.
- Stored `name_normalized` values change on the next rebuild.

## Accents and dashes are folded

`normalize_entity_name` folds Latin accents and makes every dash plain
(`mapper.fold_marks`: NFKD, the combining diacritical marks dropped, NFC back).

- `MercadoPago Perú S.R.L.` and GLEIF's `MERCADOPAGO PERU S.R.L.` key alike,
  `Embraer Aviation International – EAI` and `… - EAI` too.
- **Every script keeps its letters:**
  - a fullwidth Latin letter widens to the plain one (`ｅＦｒｏｎｔ株式会社` →
    `efront株式会社`);
  - a voiced kana and a Hangul syllable are split by NFKD and put back by NFC
    (`ソフトバンクグループ` unchanged — a kana's voicing mark is not an accent);
  - `ø`, `ß` and `æ` stay as they are.
- Stored `name_normalized` values change on the next rebuild.

Why (findings item 65): until 2026-11-06 the stored key kept them while `name_key` and
`legal_name_key` folded them — the sibling gap — so an accented Exhibit 21 row minted a
twin of the GLEIF node whose record spells the name plain. 7 pairs on dev: Corporación
Novavisión, Televisión Internacional, Yaborã Indústria Aeronáutica, Derematecom de
México, MercadoPago Perú, BlackRock México Infraestructura I–III, Embraer Aviation
International – EAI.

## A leading "The" is dropped

`normalize_entity_name` drops a leading `the` last, unless nothing else is left (
`The Limited` keys as `the`).

- Why: NYT's own "The New York Times Company" keyed `the new york times` and EDGAR's
  `NEW YORK TIMES CO` `new york times` (findings item 18, 2026-10-30);
  `graph_writer._name_key` already dropped it.
- A namesake abroad of a filer whose node has no country can now share its key; the
  writers match it in its own country (`_resolve_by_name`), which SEC nodes carry.
- Stored `name_normalized` values change on the next rebuild.

## EDGAR's tag is dropped — one rule for every key

EDGAR adds a tag to a conformed name, and writes it every way:

| Shape | Example |
|---|---|
| spaced, both slashes | `OCCIDENTAL PETROLEUM CORP /DE/` |
| glued | `WELLS FARGO & CO/MN`, `IDS FINANCIAL CORP/MN/` |
| without the closing slash | `ALLEN HOLDING INC /NY`, `Baupost Group Llc/Ma` |
| a country code | `/E9/` |
| a city | `Amvescap Plc/London/` |
| a place written out | `CHURCHILL CAPITAL CORP X/CAYMAN`, `Alight, Inc. / Delaware` |
| a space after the slash | `… LTD/ CAN` |
| a number | `Corp/132-129/` |
| the article moved to the end | `Macerich Co/The` |
| a backslash | `Deutsche Bank Ag\` |

What the code does:

- `mapper.strip_edgar_tag` is the one rule, applied by `normalize_entity_name`,
  `_name_key` and the Exhibit 21 keys (`_compact`, `_form_key`, `_is_filer`).
- A tag is a state code, NEW/OLD/ADR/CAN/FA/THE, a place (`_EDGAR_TAG_WORDS`), a letter and
  a digit, a number, or one word between two slashes.
- A slash that is part of the name stays: a legal form (`SA/NV`, `A/S`, `I/S`, `K/S`,
  `P/S`, `S/A`), `d/b/a`, one in the middle (`RiverNorth/DoubleLine …`), or a last word
  that is no tag (`Fund I/II`).
- `normalize_entity_name` also drops the slash a legal form leaves when both halves are
  stripped: `Anheuser-Busch InBev SA/NV` keyed `anheuser-busch inbev /`.
- Stored `name_normalized` values change on the next rebuild.

Why: until 2026-10-30 three keys had three rules, each missing shapes the others caught
— `normalize_entity_name` none at all, `graph_writer._name_key` most but it split
`SA/NV` into letters, `sec_ex21`'s only `/XX/` with a closing slash.

Guard: of the 52 slashed names on dev's 1,145 filer nodes, every tag now goes and every
name slash stays (`tests/scraper/test_mapper.py::TestEdgarTag`).

## Dotted abbreviations and the German partnership forms

Why (findings items 12 and 13, 2026-10-30): `graph_writer._name_key` split "Blackstone
L.P." into `(blackstone, l, p)`, which met neither EDGAR's `BLACKSTONE LP` nor anything
else, and no key knew GmbH, KG or KGaA: "Henkel AG & Co. KGaA" keyed `henkel & kgaa`.

What the code does:

- **A run of dotted single letters is one word** before a key splits on punctuation
  (`mapper.join_dotted_letters`, in `_name_key` and
  `sec_13dg_text._significant_tokens`): "l.p." and "l.p" become `lp`, a legal form, so
  it goes. `normalize_entity_name` and `_ticker_normalize` already dropped the dots. A
  lone letter stays (`Toys R Us`). Known gap: `J.P. Morgan` keys `(jp, morgan)`, EDGAR's
  `JPMORGAN` one word.
- **GmbH is a legal form** in every list (`mapper.LEGAL_FORM_WORDS`,
  `graph_writer._NAME_FORMS`; `sec_lookup._LEGAL_FORM_WORDS` had it).
- **KG and KGaA only as the last word** (`mapper.strip_partnership_form`, and
  `_name_key`'s trailing pop): "KG Mobility Corp" keeps its KG. Stripped first, so the
  "GmbH & Co." before them goes as a legal form too, and the dangling "&" with it:
  "Siemens Beteiligungen GmbH & Co. KG" keys `siemens beteiligungen`, "Henkel AG & Co.
  KGaA" `henkel`.
- `mapper._form_key` keeps legal forms on purpose (the filer test, #489) and is
  unchanged.

What follows from it:

- As for every legal form, two companies that differ only in it now share a key ("Merck
  KGaA" and "Merck & Co." are `merck`); the country guard and, for a GLEIF record and an
  EDGAR filer, `legal_identity` (which keeps the form) keep them apart.
- Known gap: "Novo Nordisk A/S" keeps its slash (`novo nordisk a/s`, #491), so it does
  not meet a plain "AS".
- Stored `name_normalized` values change on the next rebuild.

## A legal form goes only at the end of a name

What the code does: `normalize_entity_name`, `sec_lookup._ticker_normalize` and
`graph_writer._name_key` drop forms **only at the end**, as many as there are
(`mapper.strip_trailing_forms`: "Co., Ltd.", "SA/NV", "GmbH & Co. KG"), a leading "the"
only at the start, and never strip a name down to nothing ("Company", "The Limited").

- A comma parts words ("Co.,Llc" is `co llc`, not `collc`).
- The tickers key drops EDGAR's tag first ("LENNAR CORP /NEW/").

Why: until 2026-10-30 the three name keys dropped a legal-form word wherever it stood.

| Name | Keyed |
|---|---|
| "NV ENERGY, INC." (NV is Nevada) | `energy` |
| "Innovex Co-Invest Fund" | `innovex -invest fund` |
| "Bimbo SA de CV" | `bimbo de cv` |
| "News Corp UK & Ireland" | `news uk & ireland` |

EDGAR's tickers file then gave "NV Energy" the prefix match ENERGY FUELS INC at
similarity 0.67, and Energy Fuels' filings were scraped for it (findings item 5).

Measured on dev before the change:

- 305 of 7,145 keys change.
- Three groups of namesakes split (the Chubb trio, and Chubb's Russian "LLC Chubb
  Insurance Company" from the English "Chubb Insurance Company Limited" — distinct legal
  entities each).
- One pair joins (Frontier Capital Management "Co Llc" / "Co.,Llc", one firm).
- Over the 161 scrape targets the tickers lookup changes for NV Energy only (no match
  instead of Energy Fuels; ADR listings are skipped, see `sec_edgar_scraper.md`).

### A leading form stays, in every country

Decision 2026-10-30.

- 25 dev names start with a form word and none is Swedish: Indonesia's `PT` (12, every
  source writes it in front), "AB InBev" (Anheuser-Busch, not *aktiebolag*), NV Energy,
  and two Russian `LLC`s.
- Moving a leading form to the end found partners only for those two LLCs, and wrongly.
- A key that depended on the country would differ between a node that knows its country
  and one that does not (1,104 dev entities have none; EDGAR, Exhibit 21 rows and
  Wikidata often state none).
- "AB Volvo" keeps its `ab`, as it always did; should a source bring "AB Volvo" beside
  "Volvo AB", a match-time alternative key gated by both sides being Swedish belongs
  with that source.
- Stored `name_normalized` values change on the next rebuild.

## Spaced abbreviations are abbreviations

`normalize_entity_name` joins a run of two or more spaced single letters before it
strips legal forms.

- Why: GLEIF writes `GRUPO TELEVISA S A B` where EDGAR writes `Grupo Televisa, S.A.B.`,
  and until 2026-10-25 those keyed as `grupo televisa s a b` and `grupo televisa sab` —
  two companies, whose Form 4 officers landed on one and whose LEI sat on the other.
- Joined first, `CERVECERIA CHILE S A` also loses its `sa` exactly as
  `Cerveceria Chile S.A.` does, and `J P Morgan` keys like `J.P. Morgan`.
- A lone letter (`Toys R Us`) is not an abbreviation and stays.

### A changed rule can make two entities share a key for the first time

Dev, 2026-10-25: 31 keys changed, one new pair, Televisa.

- Such a pair is merged by hand —
  `manage.py merge-entities --keep ID --dead ID --apply`, since the app has no entity-merge button.
- A same-name pair is a candidate, never an automatic merge (see the father/son and
  Domino's notes).
- Keep the node that holds more (the SEC Televisa with its CIK and 21 seats; the GLEIF
  Cervecería with its LEI): the survivor's values win and its gaps fill from the loser,
  so the LEI or CIK the loser carried arrives either way.

## Design note: country-aware legal-form stripping (not built)

`normalize_entity_name` (mapper) strips legal-form words from names with one global
list.

**The failure shape.** Legal forms are jurisdictional — ISO 20275, the GLEIF **ELF code
list**, is exactly that catalogue — and a global list has a known failure shape: a word
that is a legal form *somewhere* can be identity *elsewhere*. Stripping `SA` from a US
company called "SA Recycling" (initials, not société anonyme) erases identity rather
than noise, and a collision with a genuinely different "Recycling …" company becomes a
dedup candidate it should never be.

Since 2026-10-30 a form goes only at the end of a name, which settles the leading cases
("SA Recycling", "NV Energy") without a country; see "A legal form goes only at the end
of a name".

**The right build, when it is worth it.** The data to do better is already imported:
entities carry `country`, and register-backed entities store `legal_form` from the GLEIF
LEI-CDF.

- A small **ELF-code → noise-words mapping per jurisdiction** (derived from the GLEIF
  ELF list, not hand-curated), so `sa` is noise for FR/BE/CH/LU entities, `ab` for SE,
  `as` for NO/DK, and none of them for US.
- Fall back to the global list when the entity has no country — never *more* aggressive
  than today, only more careful where we know better.

**Why it is recorded rather than built** (decision 2026-08-26):

- entity dedup keys primarily on hard ids (LEI / Companies House / CIK / QID / register
  id) with names as a secondary signal;
- no false merge of this shape has surfaced;
- the SEC-side name comparisons (ticker matching, 13D issuer verification) cannot use it
  at all — they compare raw filing strings with no country attached at comparison time,
  and are built to fail safe in the direction over-stripping pushes.

## Same company, different identifiers — detection only

The current importer keys each entity on its LEI/CH id (`bods._entity_node_id`), so the
same company recorded under **two different LEIs** becomes two nodes the id-based dedup
can't see. Example: BlackRock, Inc. as `549300…` (US) and `529900…` (German).

An LEI's first four chars are the **issuing LOU, not the country**, so different
prefixes don't imply different companies — but two *distinct* LEIs do mean GLEIF treats
them as distinct legal entities, so `name_normalized` alone can't decide.

### The confidence of a same-name group

`maintenance.find_duplicate_entity_names` groups entities by `name_normalized` (sharded
server-side by name prefix — a global `GROUP BY` over millions of names OOMs the heap)
and tags each group with a **confidence** it's the same company:

| Confidence | Signal |
|---|---|
| `definitive` | members share a `wikidata_id` / `sec_cik` / `companies_house_id` / `lei_id` / `register_id` |
| `high` | same `address_normalized` (the registered office's matching key) |
| `medium` | same `country` **and** `founded` year |
| `low` | name only — differing address/country ⇒ probably *different* firms |

**The discriminator is `address_normalized`**, the matching key of the readable
`address` (`mapper.normalize_address`: lowercased, punctuation stripped), written by
every importer — GLEIF, Companies House PSC and company data — and indexed.

- Same name **+ same registered address** ⇒ merge; same name **+ different address** ⇒
  leave alone.
- Until 2026-10-25 the field was `registered_address`, which GLEIF filled with the key
  and the Companies House importers with the readable string, so a UK company never
  corroborated its GLEIF twin.

### The full-DB scan detects, it does not auto-merge

A name clash isn't a duplicate.

- Surfaced in the BODS import result as `duplicate_names`, via
  `GET /scraper/duplicate-entities/{name-count,name-candidates}` (`?min_confidence=`), and
  `manage.py duplicate-names`.
- Merging a confirmed group is manual — reuse the labelled, fast
  `maintenance._migrate_entity_edges` (copy identity fields, drop self-loops, then
  `deduplicate_owns_edges`).

### Scoped after scraping — `deduplicate_entities_for`

After each `run-all`, the same confidence model *is* applied automatically, but **only
to the entities that scrape touched** (collected via a context-local set in the scraper)
and **only for `definitive` + `high`** groups — the safe tiers (shared hard id, or same
registered address, e.g. one company under two GLEIF LEIs).

- `medium`/`low` are still left for human review.
- It's the entity twin of the person auto-dedup: gated by `SCRAPER_AUTODEDUP_ENABLED`,
  best-effort (never fails a scrape), and scoped via indexed `id`/`name_normalized`
  lookups so it never runs the full same-name aggregation (sub-second even on a
  multi-million-entity DB).
- Fuzzy name near-misses (`Alphabet` vs `Google`) are deliberately **not** auto-merged —
  nothing can safely merge those, so they stay for review.

## An LEI the filer's own filings confirm — `_bridge_sec_lei`

One shape of same-name group is settled by a document instead of a person. It is an
**LEI-only node** (GLEIF, Companies House) beside a **CIK-only EDGAR filer**, under one
`name_normalized`.

Example: Unilever's `gb-coh:00041424` (LEI 549300MKFYEKVRWML317, country NL) and EDGAR's
`sec:0000217410` (UNILEVER PLC, GB), the one split the 2026-10-26 rebuild left.

Why no hard id joins such a pair: EDGAR's submissions document states an LEI for few
operating companies, and Wikidata writes no hard id at all (2026-10-29), so its tier was
`low`. Its own filings settle it: the filer states its LEI wherever a European or
bond-market rule asks for one.

What the code does:

- For each such pair `sec_lei.confirm_filer_lei` runs the full-text search for the LEI
  under the CIK and reads at most two hit documents.
- The rules are in docs/sec-edgar/cik.md, "Step 0b": checksum-valid LEIs only; a lone
  LEI only in a document the filer filed alone; otherwise the filer's name must label
  the code.
- On a confirmation **the CIK node takes the LEI** (and `lei_source_url`, the filing),
  so the group shares a hard id, turns `definitive` and merges as usual: the higher
  `name_credibility` survives, and a forwarding row and a merge-log row are written.
- The SEC scrape asks the same question before it writes, so a fresh database never
  mints the twin (`runner_sec._confirm_stored_lei`).

| | |
|---|---|
| **Where it runs** | in the scoped post-scrape dedup (`deduplicate_entities_for`) for a group that is not already `definitive`/`high`, and as the first step of the full `deduplicate_entities` (`bridge_sec_lei_pairs`). The full step walks every filer with a CIK and no LEI against the LEI-only nodes of its name. These are indexed lookups, and EDGAR is asked only where such a pair exists |
| **Limits** | at most four pairs per group (`_SEC_LEI_PAIRS_PER_GROUP`). The bridge runs only where SEC scraping may (`SCRAPER_ENABLED` and `SCRAPER_SEC_EDGAR_ENABLED`), so a `dedupe-entities` with scraping off skips it. A keep-separate pair is never asked. `deduplicate_entities_bulk` does not bridge |
| **Results** | `lei_bridged` lists each join, with the filing, and `manage.py dedupe-entities` prints it |
| **Unknown, not different** | a pair the filings do not confirm stays in review. Apple states its LEI in no filing |

## When no filing states the LEI — the registers decide (`legal_identity`)

Many filers state their LEI nowhere: NYT, Tencent and Domino's Pizza, Inc. were two
nodes each after the 2026-10-29b rebuild (findings item 4). Which pair stayed split
depended on the write order: the SEC writer found a GLEIF node by name, but the GLEIF
pointer writer minted its node without looking.

A name alone cannot join such a pair — Domino's Pizza, Inc. and its subsidiary Domino's
Pizza LLC share the key `dominos pizza` and one street — so
`legal_identity.same_legal_entity(gleif_node, filer)` answers JOIN or REFUSE, with the
evidence or the reason.

| Step | The test |
|---|---|
| 1 | the same legal name, legal form kept |
| 2 | the same place of registration |
| 3 | a weak record needs one more match, at its own date |
| 4 | veto: never a child of a record that passes 1 and 2 |
| 5 | veto: a dead entity files nothing |

### Step 1 — the same legal name, legal form kept

`mapper.legal_name_key`, #489's key: any of GLEIF's names (legal, other,
transliterated — Tencent's legal name is Chinese) against EDGAR's current name or the
former name in force on the reference day `D`.

- **A GLEIF name that gives no form takes it from the record's legal-form code.** GLEIF
  writes "ANHEUSER-BUSCH INBEV" with ELF code R85P, whose abbreviations are NV, SA and
  AG, so EDGAR's "Anheuser-Busch InBev SA/NV" is that name — "… Inc." would not be.
  (`legal_identity._same_name_by_form_code`,
  `gleif_reference.legal_form_abbreviations`, the bundle `gleif_elf_abbr.json` built by
  `scripts/build_gleif_elf_abbr_bundle.py` from GLEIF's CC0 ELF list; evidence
  "name(form R85P)+place".)
- **A GLEIF name that writes the form out is read the same way.** GLEIF's "Investor
  Aktiebolag" carries code XJHM, which GLEIF's list names "Aktiebolag" and abbreviates
  AB: with the code's own name cut from its end, the record is EDGAR's "INVESTOR AB"
  (`_without_form_name`; findings item 267). The form still comes from the code — under
  Finland's DKUW ("Osakeyhtiö", AB too) "Aktiebolag" stays a word of the name.
- **GLEIF's current names only.** Its previous legal names live in `gleif_former_names`
  since findings item 16a (docs/sec-edgar/cik.md, "Former names").

### Step 2 — the same place of registration

GLEIF's jurisdiction against where the filer is incorporated
(`sec_filer.incorporation_place`).

- The filer's newest tagged cover first — 10-K, 20-F, 40-F, 10-Q or 8-K, so a change of
  state after the annual report counts (Liberty Media, Delaware → Nevada on 2026-05-12,
  findings item 23) (`dei:EntityIncorporationStateCountryCode`, `stated_incorporation`).
- EDGAR's header field `stateOfIncorporation` only when that report states none. The
  header field is the filer's own entry in EDGAR's company database, checked against
  nothing: New York for HubSpot (10-K cover: Delaware), Hong Kong for Alibaba (20-F
  cover: Cayman Islands), empty for MercadoLibre, Embraer and Televisa.
- Step 3's "today's address" is the report's office too (`sec_headquarters`), the
  record's business address only without one.
- Another place refuses.
- GLEIF's bare `US` against EDGAR's New York contradicts nothing but confirms nothing
  either.

Measured over the 59 dev filers with an Exhibit 21: the report's place equals the
header's for 50, fills an empty header for 5, corrects it for 1 (Alibaba), and 3 older
filers carry no tag and keep the header's.

### Step 3 — a weak record needs one more match, at its own date

Weak means a country where EDGAR names a state, a LAPSED or RETIRED registration, or
ENTITY_SUPPLIED_ONLY data. `D` is the record's `gleif_last_update` when GLEIF no longer
maintains it, today otherwise.

Then either:

- **An address.** One of GLEIF's addresses — the headquarters or the registered address
  — is the building of the business address in the header of the filer's filing closest
  to `D` (today's address, said in the evidence, when no filing lies within a year).
  NYT's lapsed record (last updated 2021-07-16) says 620 Eighth Avenue; so does NYT's
  July 2021 Form 4 header.
- **A subsidiary.** A GLEIF child in force on `D` is a company the filer held then (an
  OWNS edge open on `D`, or that fiscal year's Exhibit 21 — else the newest filed by
  `D`), by the same name key in a compatible place. Until 2026-10-30 only the fiscal
  year containing `D` counted; a maintained record's `D` is today, which no report
  covers yet, so no list was ever read for one.

**The building is compared as the PSC rule compares it** (`_same_premises`): house
number and street word, the suite and floor dropped, compass and street words spelled
one way (Northwest = NW, Avenue = Ave), a Japanese block number such as 1-7-1 read
whole, and the same city.

Why: until 2026-11-01 only the headquarters counted (the registered address only when
GLEIF gave no headquarters) and the whole street line had to be equal — no pair whose
address differed by a suite, a building name or a script could join (findings item 31).

### Step 4 — veto: a child of the matching record

Never a record GLEIF lists as a direct or ultimate child of a record that passes 1 and 2
against the filer, while that link is in force on `D` or today — Domino's Pizza LLC,
consolidated by the Inc. since 1999-10-27.

### Step 5 — veto: a dead entity files nothing

Findings item 84, 2026-11-08.

A registration GLEIF RETIRED or MERGED says the entity ceased, by `D` at the latest. A
filer whose newest filing (`Filer.last_filed`, from EDGAR's submissions) is dated after
`D` was alive after it, so it is not that entity — whatever the names and the building
say.

- The record is then written on its own (inactive, the predecessor) and the filer keeps
  its `sec:` node.
- The veto needs the record's last update: without one `D` is today and nothing is after
  it.
- A LAPSED record is unmaintained, not ceased — NYT's joins as before.
- Viacom Inc.'s retired record (last update 2023-08-04) still joins CIK 0001339947,
  whose last filing is the Form 15 of 2019-12-16: that filer ended with the entity.

The case — ONEOK:

- ONEOK, Inc. (Oklahoma, 1997) merged into a subsidiary in a holding-company
  reorganisation on 2026-09-10. A new Oklahoma corporation was renamed ONEOK, Inc. and
  became the **successor issuer** under Rule 12g-3(a), keeping CIK 0001039684 (8-K12B of
  2026-09-10).
- GLEIF retired the old LEI `2T3D6M0JSY48PSZI1Q41` (event DISSOLUTION 2026-08-13, last
  update 2026-09-29) and issued `2549009766CUB8C5QG76` on 2026-10-05 with no successor
  link; Wikidata's item still states the old one.
- The pointer joined the successor's CIK to the dead record on
  "name+place+address@2026-09-29", and the live company read as inactive with 205 open
  edges that the dissolution rule would close once a date arrived.

**The same rule guards the other path** (`legal_identity.filed_after`, item 85a). A
record joined while it lived sits on the filer's node. When GLEIF later retires it — a
delta, a re-read by the pointer, a full reload — the end it now dates (`dissolved_on`,
`active=false`) is held back from a filer that filed after the record's last update
(`gleif_lei_cdf.hold_end_of_live_filer`), so the dissolution rule never closes the edges
of a company that files on.

The gap that stays: nothing yet finds the successor's new LEI — it arrives when a filing
or the item states it.

### Where it runs

It runs wherever such a pair meets, so the order no longer decides.

#### The GLEIF pointer writer

`register_pointer.write_from_gleif` weighs the CIK-only nodes of the record's names in
its country before it mints `lei:X`. On JOIN the filer node takes the LEI and GLEIF's
facts, filling gaps only (the filer's name and provenance stay; other names are united),
and no second node exists.

#### The SEC writer's name match

`graph_writer._not_this_filer` asks it for a candidate that carries an LEI and no CIK.

- **The filer's own filings are asked first** for the record's LEI
  (`sec_lei.confirm_filer_lei`, as this bridge and `attach_stated_cik` ask them): a
  filing that states the LEI joins at once, with the filing as `lei_source_url` and
  `lei_source` `filing`; only without one do the registers compare.
  - Why (findings item 64): until 2026-11-06 only the registers were asked here. Capital
    Ventures International's 13G write met its GLEIF node by name, was refused as a weak
    record (a P.O. box the filer's address omits), minted a `sec:` twin, and the bridge
    merged the pair by the filer's N-PX twelve seconds later — a merge and a re-key per
    such pair in every rebuild.
- **Every node of the name is weighed** (`_candidates_by_name`), not the first, so the
  LLC is refused and the Inc. taken. A node without an LEI keeps the `_name_key` test.
- **They are weighed in one order** (`_nearness`, findings item 410): the exact name before the name key, the
  country a row states before an unknown one, and among several nodes of one key the one with the row's
  legal form, then one a register knows, then by name, country and id. Until then the database's own order
  decided: "Infy Consulting Company Ltd" was INFY CONSULTING COMPANY LIMITED after one rebuild and Infy
  Consulting B.V. after another.
- **The candidates include, through the full-text index**, the nodes whose register
  other name is the written name with its legal form kept and the nodes whose own name
  is it in another word order (`_namesakes_by_other_name`, findings item 62). So the SEC
  writer meets GLEIF's 騰訊控股有限公司 under "Tencent Holdings Ltd" as this bridge
  does, before a twin exists.
- **A node's `aliases` are never a candidate's door**: a knowledge base's labels and
  other filers' spellings name brands and relatives.

#### The SEC↔LEI bridge

The bridge of the section above, when no filing confirms the LEI. Its candidates include
LEI-only nodes one of whose other names keys as the filer's (`_partners_by_other_name`,
through the full-text index).

They also include the LEI-only nodes whose legal name writes out the form the filer's
abbreviates (`_partners_by_form_name`, findings items 267 and 292):

- The name key treats forms unevenly: it keeps a Swedish "ab" (`investor ab`) and drops
  "gmbh", "ag", "sa" and "nv" (`robert bosch`), while a form written out stays in the key
  either way (`investor aktiebolag`, `robert bosch gesellschaft mit beschrankter haftung`).
  So EDGAR's "INVESTOR AB" never met GLEIF's "Investor Aktiebolag", nor "Robert Bosch GmbH"
  its "Robert Bosch Gesellschaft mit beschränkter Haftung": two nodes each.
- The form is read off the filer's name **as written** — its last word, after a space,
  a comma or a slash — and GLEIF's list says which legal forms that word abbreviates
  (`gleif_reference.legal_forms_abbreviated`: "AB" is Sweden's Aktiebolag, Finland's
  Osakeyhtiö, Lithuania's Akcinės bendrovės; "Inc" stands for 124 forms).
- One range lookup per filer on the name key's index: the nodes whose key begins with the
  name before its form. A node is a candidate when its own legal-form code is one the
  abbreviation stands for **and** the filer's name with that code's form written out keys
  exactly as the node does. (The first version, item 267, read the form off the key — so
  it saw only the forms the key keeps — and a lookup per form would have been 66,000
  lookups on dev's 1,905 filers.)
- Whether the pair is one legal entity is still step 1–5's to say; the evidence reads
  "name(form XJHM)+place".
- Guard on dev (the whole bridge dry, old code against new): Investor AB with item 267,
  Robert Bosch GmbH with item 292; no other verdict changes.
- Not covered: a form in front of the name ("AB Volvo"), a form written otherwise than
  GLEIF's list names it ("Aktiebolaget"), and a code the list gives no abbreviation.
- What it does not join: Mitsubishi Corp and GLEIF's "三菱商事株式会社" are paired already
  (the other name "MITSUBISHI CORPORATION") and refused — EDGAR states no place of
  incorporation and another building, so nothing confirms the weak record. The two nodes
  are accepted (the user, 2026-12-17): Wikidata's item is no bridge.

#### The Wikidata writer, the searched company

The item found for the company a query names, stating no register id and finding no node
of its own names, enriches the node the query resolved to (`run_scrape` →
`_upsert_entity(…, anchor=)`, `_anchored`) when it bears one of that node's names — its
name or a register's other name, legal form kept — and the node carries no item yet.

- Shentel's Q23073960 is labelled "Shentel" and lists the legal name "Shenandoah
  Telecommunications Company" among its aliases; the filer node SHENANDOAH
  TELECOMMUNICATIONS CO/VA/ now takes the item instead of a `wd:` twin (findings item
  60).
- The registers run before the knowledge bases for the same reason
  (`scraper_registry.registered`).

#### The Wikidata writer, a stated LEI or CIK

**An item found by its CIK that states an LEI the graph lacks** asks GLEIF, with that
node as the only candidate (`register_pointer.attach_stated_lei`; findings item 3,
Baillie Gifford's 549300UYMK70HLNJU654).

- On JOIN the filer is re-keyed `lei:` and the writer carries on under that id (findings
  item 22).
- On REFUSE GLEIF's node is written on its own.

**The mirror: an item found by its LEI that states a CIK the GLEIF node lacks** asks the
filer's own filings for the LEI first (`sec_lei.confirm_filer_lei`, as the bridge above
does), then EDGAR's facts against the record (`register_pointer.attach_stated_cik`).

- On a filing or a JOIN `write_from_edgar` writes the filer onto that node (it is
  weighed before the name's candidates) and the filing, when there is one, is kept as
  `lei_source_url` with `lei_source` `filing`.
- On REFUSE nothing is written.

The cases:

- NV Energy's Q1961658 states CIK 0000741508, a filer EDGAR has not listed since 2014,
  so no name search finds it (findings item 5, 2026-10-30).
- Capital Ventures International's Q104626435 states both ids; GLEIF's record names a
  P.O. box the filer's address omits, so the registers called it weak and refused, while
  the filer's N-PX states the LEI — until 2026-11-06 the CIK stayed off the node until
  the dedup bridge joined the pair hours later (findings item 63).

#### The Wikidata writer, several stated LEIs

An item describes an organisation, and one that states several LEIs usually describes a
group, whose node is its top legal entity.

The register is asked in this order (`register_pointer.ordered_leis`, used by
`write_from_pointer` and `attach_stated_lei`):

1. the LEI GLEIF names as the parent of another stated one;
2. the one whose record bears the item's label or an alias with the legal form kept;
3. the stated order.

Why (findings item 61, 2026-11-06): Barclays' Q245343 states the Bank's and the PLC's
LEI at equal rank; the Bank, listed first, took the item and its aliases while BARCLAYS
PLC — the parent, the filer with CIK 0000312069 — got nothing.

**The lookup that FINDS the item's node** (`_upsert_entity`,
`_resolve_related_company`) asks several LEIs in the same order. It used to ask them as
Wikidata lists them: Barclays' item landed on the Bank in the next rebuild although the
pointer had learnt the order, because both LEI nodes existed and the lookup found the
Bank before any pointer ran (2026-11-06).

**The CIK stays ahead of the LEI in that lookup.** Of the four items on dev whose stated
LEI and CIK name two different nodes:

- two state a subsidiary's LEI beside the parent's CIK (Chevron's Q319642 → Chevron
  U.S.A. Inc.; WesBanco's Q7983629 → WesBanco Bank, Inc.), and the filer the CIK names
  is the organisation the item describes;
- the other two (Nestlé, Sirius XM) are one legal entity under two nodes the registers
  cannot join by their rules — the twin is theirs to settle (findings items 66 and 68),
  not the lookup's.

#### The Wikidata writer, another company's LEI

An item can state the LEI of a company that only shares its name (findings item 429). Vale's
Q583268 describes the Brazilian miner and states the LEI of VALE in Stains, France: GLEIF
wrote the French company for it, with the miner's logo, website and founding year, and Vale
S.A. had no item.

`register_pointer.described_company` sets such an LEI aside and names the company the item is
about. `_upsert_entity` and `_resolve_related_company` ask it before their lookup. All of this
has to hold:

| What | Asked of | Why |
|---|---|---|
| a company bears one of the item's names with its legal form, holds another LEI, still exists, and is no other filer than the item states | the graph | "Vale" is the French company's name too, "Vale S.A." is not |
| it is in a country the item states (P17), the stated LEI's company in none | Wikidata, the graph or GLEIF | not enough alone: 13 of dev's 244 items state another country than their company's, 12 of them rightly, with a holding in the Cayman Islands or the Netherlands |
| no second company fits | the graph | then nothing tells which |
| the stated LEI is not its parent's, and no security the item states (P946) is the stated LEI's | GLEIF | a group's item may state the LEI of its head abroad (Mercado Libre's, iQIYI's) and bear the name of a subsidiary at home; no such item is known |

- The graph is asked first. Only a namesake in another country than the stated LEI's company
  leads to a question outside: at 8 of dev's 200 items that state an LEI.
- The country and the securities are evidence and are not stored: Wikidata writes no address.
- An item that already sits on the stated LEI's company stays there until the next rebuild.

#### The Wikidata writer, a renamed registrant

An item that names its node only by an ended name is refused only when a register says
the item has moved on — EDGAR lists another registrant under that name
(`register_pointer.moved_on`, over `stale`'s name check; the related-company gate and
the suggestions report judge alike). A stated CIK whose company the graph does not hold yet
is judged by EDGAR's record of it, before anything is written (`write_from_edgar`, with the
item's `names`): a company written first and refused then had nothing to it.

| Item | What the registers say | Outcome |
|---|---|---|
| BlackRock's Q219635 | states the pre-2024 parent's CIK and LEI and is labelled "BlackRock", which EDGAR lists as CIK 0002012383, the new parent | refused (findings item 22) |
| SMART Technologies' Q2466838 | states CIK 0001172228, a company in Kingston, New York, that was SMART TECHNOLOGIES INC until 2002; EDGAR lists SMART Technologies Inc. as CIK 0001489147 | refused, and that company is not written |
| Franklin's Q744683 | states CIK 0000038777 and LEI RIFQSET379FOGTEFKS80, both renamed FRANKLIN TEMPLETON INC in 2026 with "Franklin Resources" as the previous name, and the alias "Franklin Resources" finds the same CIK on EDGAR | a rename of the same registrant, the item stays |
| Wellington | nobody bears "Wellington Management Company" | stays |
| Mesa Air Group | CIK 0000810332, now REPUBLIC AIRWAYS HOLDINGS INC. | stays |
| Grupo Televisa | S A → S.A.B. | stays |

- The last four were all refused in the 2026-11-06 rebuild once the registers ran first
  and the filer node existed when the item arrived (findings item 66).
- The registrant EDGAR finds counts only under the exact name (`mapper.name_key`; the
  similarity pass hands "Franklin Resources" a Canadian subsidiary).
- A node without a CIK, or with EDGAR off, keeps `stale`'s refusal — no register can say
  the name stayed.

#### The Wikidata writer, a related company the registers wrote first

A subsidiary, owner, successor or predecessor whose stated CIK or LEI finds a node
WITHOUT an item goes through the writer like a searched company
(`_resolve_related_company` returns None, then `_upsert_entity` with
`register_required`): the item lands on that node and its other stated id goes to its
register (`attach_stated_lei` / `attach_stated_cik`).

- A node that carries the item already still takes just the edge.
- A node the item's ids contradict or whose ended name moved to another registrant is
  still skipped.

Why (findings item 66): until 2026-11-06 the gate returned any existing node as it stood
and only the edge was drawn — harmless while Wikidata ran first and the node was its
own. But with the registers first (item 60) MUFG's filer sec:0000067088, written from a
13D/A minutes earlier, took Morgan Stanley's owner edge and kept neither Q1542175 nor
the LEI the item states; Sprint's and Alcon's filers likewise, and their GLEIF nodes of
earlier rebuilds were gone.

#### The Wikidata writer, which company a label means

When an item's QID, CIK and LEI find no node, its label is all there is. A label seldom
states a legal form, and the name key has dropped it, so several companies can bear it.
`register_pointer.companies_of_label` reads all of them (the exact name and the name key,
not the item's aliases) and puts the nearest first:

1. one that bears a name of the item in full, the label or an alias, legal form kept;
2. one in a country the item states, registered or with its head office there;
3. one a register knows, before a mere name.

- A company that shares the stem alone and is in another country than the item's is left
  out: it is not the item's company. One that bears the item's name with its legal form stays,
  wherever it is, and so does one whose country nobody knows.
- A company that carries another item is left out as well.
- `nearest` takes the first. Of several that are alike it takes the one the query named
  (the scrape's own company), else none, and the item gets a node of its own.
- Wikidata is asked for the item's countries only where they decide.

Why (findings items 430 and 475, rebuild 2026-12-29): the first node the database answered
with was taken. América Móvil's Q482267 states neither an LEI nor a CIK. "america movil" is
the name key of América Móvil B.V., a Dutch subsidiary, and not that of AMERICA MOVIL SAB DE
CV/, whose form the key does not know; so the Mexican group's logo, website, revenue, founder
and chief executive stood on the subsidiary. VIAVI Solutions is the key of an Inc., an LLC and
a GmbH, and the item was on the right one by luck. Asked by the name alone, dev's 244 items
now find the wrong company 6 times where it was 12; with the ids they state, only América
Móvil's moved. Its own node is not joined to the listed company: a name and a country are no
proof (findings item 75).

A peer's company without an id we know is found the way a register's is
(`graph_writer._resolve_by_name`); `resolve_entity_id` no longer looks a name up.

#### The Wikidata writer, a node found by name

When the companies of the label hold register ids, none of them the item's, the item's ids
are asked of their register FIRST, with these nodes as the candidates
(`register_pointer.unconfirmed`, `write_from_pointer(..., candidates=[…])`).

- GLEIF's join or EDGAR's filer match takes the node when the registers agree, else the
  register writes its own node, which takes the item.
- Only when no register knows the ids does the name's node stand.
- When none of them holds a register id, the nearest is still enriched as before: no register
  can join it.

Why (findings item 50, rebuild 2026-11-03): before, the name decided and
`attach_stated_lei` asked GLEIF afterwards; a REFUSE then left the item on the namesake.
Liberty Media's Q1516562 (LEI 549300ZKUTPIBZLWLL89, the Nevada company, no CIK on the
item) took the Delaware filer "LIBERTY MEDIA CORPORATION" (CIK 0000869614) that a
Berkshire SC 13G/A had written an hour earlier, and the GLEIF node was written without
it — the outcome depended on which node was written first.

### What a JOIN leaves behind

- Every JOIN leaves its evidence on the node as `lei_source` ("name+place",
  "name+country+address@2021-07-16", "name+country+subsidiary@…", or "filing" for the
  bridge's document route), and is logged.
- A keep-separate mark is respected as always.
- Asking EDGAR is scraping, so the GLEIF writer and the bridge decide only where SEC
  scraping may.
- The answers of EDGAR and GLEIF are cached for a day (`legal_identity.CACHE_SECONDS`).

### The eight pairs of the 2026-10-30 rebuild

Findings item 19: eight pairs that had joined by name before #490 were refused.

- **Six join since**: AB InBev by the form code; HubSpot and Alibaba by the report's
  place; MercadoLibre, Embraer and Televisa by the report's place, and their newest
  lists would confirm them too (10 of 12, 3 of 4 and 5 of 6 GLEIF children).
- **SoftBank Group and National Indemnity stayed two nodes each** by a decision of
  2026-10-30 not to loosen the address match; neither files a 10-K or 20-F, EDGAR states
  no incorporation for them, so only an address can confirm them.
- **That decision was reversed on 2026-11-01** (findings item 31), when rebuild 10-31b
  showed the same two and Lennar (GLEIF's lapsed "700 Northwest 107th Avenue", EDGAR's
  "700 NW 107TH AVENUE SUITE 400") as the only LEI-only/CIK-only same-name pairs left,
  all three for this reason. The building comparison of step 3 joins all three —
  SoftBank by its Latin registered address "Tokyo Portcity Takeshiba, 1-7-1 Kaigan" (its
  headquarters is in Japanese script), National Indemnity by 1314 Douglas Street without
  the suite.
- A building alone still proves nothing: Domino's Pizza LLC sits in the Inc.'s building
  and is refused on its legal form at step 1.

### The securities bridge — CUSIP → ISIN → LEI

When neither register names the other's id and the names or addresses disagree on the
reference day, a security can still settle the pair (`app.scraper.gleif_isin`,
`manage.py gleif-isin-bridge`; findings item 71, 2026-11-07).

The chain:

- EDGAR states CUSIPs (the 13F runner keeps an issuer's on its node as `cusips`).
- A US ISIN is "US" + the CUSIP + a check digit (computed, never looked up — an invalid
  CUSIP gives none).
- The issuer's national numbering agency reports each ISIN's issuer LEI to ANNA, and
  GLEIF certifies and publishes the pairs daily as the LEI-ISIN file (CC0, ~9.4 M rows,
  two columns, no dates — a snapshot of current pairs; the bridge asks the current
  issuer of a security).

#### What it does per node with CUSIPs and no LEI

| The CUSIPs say | What happens |
|---|---|
| every mapped CUSIP names **one** LEI and a node holds it | the node takes the LEI with `lei_source` `isin:<ISIN>@<file day>` and `lei_source_url` the GLEIF mapping page, and the two fold as any shared-LEI pair does (`maintenance._apply_entity_merge`: the most credible name survives, the survivor is re-keyed `lei:`, a `MergedId` row forwards the old id) |
| one LEI no node holds | GLEIF writes its record first (`register_pointer.write_from_gleif`, no name join — the ISIN decides), then the same fold |
| **several LEIs → an umbrella** | never written: a fund family's CUSIPs map to each fund's own LEI (iShares, Inc. on dev), so the node is none of them |
| the LEI's node carries another CIK, or two nodes hold the LEI | reported, not written |
| **two filers with different CIKs map to the same LEI in one run** | both reported, neither written, and the CIK of the LEI's holder is asked again at each write — see below |
| **the LEI's node and the filer own one another** | a parent and its subsidiary: reported, never joined, and asked again at the write — see below |
| a keep-separate mark | never joined; the marks are read again at the write, and the fold itself skips a marked pair |

A node that already holds an LEI is checked only: the same LEI is confirmed, another one
reported.

**Two filers, one LEI** (findings item 175, 2026-11-30).

- Why: the "another CIK" rule reads the graph, which holds no such LEI yet when two
  filers are planned together. Both took it, folded into one node, and the surviving CIK
  and name changed between rebuilds — Orion Group Holdings carrying Utah Medical
  Products' CUSIP, SLM Corp and Navient Holdings, the old and the new Biglari Holdings;
  6 of dev's 556 rows.
- The security says one of the pair is the LEI's company, not which — unless the 13D/G
  covers do: the registrant for whom more holders' statements name that security
  (`cover_cusip` on the OWNS edges, `_holders_stating`) keeps the claim, and only the
  other is reported (findings item 178: a company whose one statement carries another
  company's CUSIP).

**The two own one another** — an OWNS edge, live or ended, either way
(`maintenance.one_owns_the_other`).

- A predecessor's retired security names the predecessor: Sirius XM's CUSIP 829933100
  maps to GLEIF's SIRIUS XM INC. (the old Sirius, previously "Sirius XM Holdings Inc.",
  registration lapsed), which the filer's own 2026 Exhibit 21 lists as its subsidiary;
  joined, the merge turned that edge into a self-loop (findings item 94).
- The SEC↔LEI and PSC↔GLEIF bridges ask the same before they compare a pair.

**A security the node does not carry itself** (findings item 228, 2026-12-11).

- The node keeps the first CUSIP a 13D/G cover stated. A company that changed its
  security — a reverse split, a new domicile, a new name — is then asked about one
  GLEIF's file no longer maps: Booking Holdings (on dev still "PRICELINE COM INC"),
  Mondelez (Kraft Foods), Atlassian, Lam Research, Lamar.
- For a registrant **without an LEI whose own CUSIP maps to nothing**, the bridge asks
  about the other securities its holders' covers state (`cover_cusip` on the OWNS
  edges, `_other_covers`). On dev that is 19 more links; in 18 the security that maps
  is the newest one stated.
- Never for a node whose own CUSIP maps: given every cover, Barclays PLC and Core
  Scientific would each name two LEIs — one cover states a subsidiary's security — and
  lose the link they have.
- Two kinds of cover are left out: one another registrant's statements state more often
  (a typo, item 178), and one no statement still open states (Core Scientific's
  pre-bankruptcy share, on a closed 13D/A alone).
- **Several LEIs, one of them the registrant's** (`_the_registrants_own`, findings item
  299, 2026-12-19). One holder's typo names a second LEI: Armistice Capital's 13G/A about
  Kartoon Studios (once Genius Brands) states Rekor Systems' CUSIP, three other holders the
  company's own. Rekor is not on the graph, so the "stated more often elsewhere" rule
  cannot see the typo, and two LEIs read as an umbrella — the company lost the link it had
  the day an older statement was written (item 296). The name check settles it: when ONE
  record alone bears a name the registrant has or had, its securities are taken and the
  rest dropped. None, or two, stay an umbrella with every LEI named. Only for the
  securities holders state — a node's own CUSIPs naming several LEIs are a fund family.
- **The name must agree** (`_names_the_registrant`): GLEIF's record has to carry, as its
  current legal name, a name the registrant has or had on EDGAR. GLEIF's file maps a
  security to the record that once was the listed company and has since been renamed
  to its subsidiary:

  | Registrant | Security | GLEIF's record | previously |
  |---|---|---|---|
  | Sirius XM Holdings Inc. | 829933100, its newest | SIRIUS XM INC. | Sirius XM Holdings Inc. |
  | Core Scientific, Inc. | 21873J108, an old one | CORE SCIENTIFIC OPERATING COMPANY | Core Scientific, Inc. |

  Neither the age of the security nor the record's status tells them apart (six of the
  19 good links are lapsed records). The names are compared whole — EDGAR's tag, case,
  accents, punctuation, the order of the words and the spelling of a legal form aside
  (`_registered_key`: EDGAR writes "PRICE T ROWE GROUP INC", "DOMINOS PIZZA INC",
  "ONEOK Partners LP"), "Holdings" kept: it is what tells the parent from the subsidiary.
- The check errs towards refusing: a refused good link costs the link, never a wrong one.

**The node's own security is no proof either** (findings item 240, 2026-12-17).

- Until then the name check was asked only for a security the node does not carry
  itself. Replayed over the links dev's nodes hold by their OWN CUSIP, it found GLEIF's
  file mapping a listed parent's share to its operating subsidiary:

  | Registrant | GLEIF's record for its share |
  |---|---|
  | Wendy's Co | WENDY'S INTERNATIONAL, LLC (whose GLEIF parent is THE WENDY'S COMPANY) |
  | Mid Penn Bancorp, Inc. | Mid Penn Bank |
  | ServisFirst Bancshares | ServisFirst Bank |
  | City National Corp | City National Bank |
  | Otter Tail Corp | Otter Tail Power Company |
  | MDU Resources Group | MONTANA-DAKOTA UTILITIES CO. |
  | Cogent Communications Holdings | COGENT COMMUNICATIONS GROUP, LLC |

  The parent's node carried its subsidiary's LEI and name. For five of them GLEIF holds
  no record of the parent at all.
- The check is now asked for **every link the bridge would write** (`plan`: a node with
  a CIK that does not hold the LEI yet); a refusal is a contradiction, reported.
- **A date tells a renamed company from a renamed record.** A record that bears the
  registrant's name only as a PREVIOUS one is either the company itself, renamed after
  it left EDGAR, or the old company turned subsidiary when a new parent took its name:

  | Registrant | its own last filing | GLEIF's record renamed | |
  |---|---|---|---|
  | SPLUNK INC | 15-12G, 2024-03-28 | SPLUNK LLC, 2024-09-23 | the same company: linked |
  | Just Eat Takeaway.com N.V. | 2023-06-12 | … B.V., 2025-11-28 | linked |
  | Sirius XM Holdings Inc. | files on | SIRIUS XM INC. | another entity: refused |

  The rename is GLEIF's dated CHANGE_LEGAL_NAME event (`gleif_lei_cdf._name_change_day`);
  the link is taken when the registrant's own last filing is not after it.
  - The registrant's **own** filings (`_own_last_filed`): EDGAR lists under a company
    what others file about it too. Splunk's newest row is a holder's SC 13G/A of
    2024-11-12, seven weeks after the rename. Statements of holders, insiders' forms,
    Form 144 and a bidder's offer are left out.
  - A rename GLEIF does not date proves nothing — its last update moves with every
    renewal — and is refused (GW Pharmaceuticals plc → LIMITED, Shaw Group → CB&I Group).
- Two of EDGAR's own additions to a name are set aside (`_registered_key`): the state
  behind the form ("RENT A CENTER INC DE", read only behind a form) and the "ET AL" of a
  filer that files for a group ("GAMCO INVESTORS, INC. ET AL").
- The record the check read is the one an attach writes from (`_RECORDS`,
  `write_from_gleif(record=)`): GLEIF is asked once per link, as before. EDGAR is asked
  for one filer record per link more — about 550 in a rebuild.
- Guard on dev (556 links by a security, develop's check against this one): **21 would
  not be written in a rebuild.**
  - 12 wrong ones: the seven above, SLM Corp → NAVIENT CORPORATION, Chord Energy (once
    Oasis) → WHITING PETROLEUM, Office Properties Income Trust → Select Income REIT, USA
    Rare Earth → TEXAS MINERAL RESOURCES, Cover-All Technologies → MAJESCO.
  - 9 that are right or cannot be told: GW Pharmaceuticals and Shaw Group (undated
    renames), Texas Pacific Land Corp (the Trust it succeeded), Corebridge ("Mountain
    Holding, Inc."), Infinity Natural Resources ("INR NewCo, Inc."), Angel Oak (GLEIF's
    older name), Nanobiotix (GLEIF gives no form and its code no abbreviation), and two
    EDGAR translated: Fomento Económico Mexicano as "MEXICAN ECONOMIC DEVELOPMENT INC",
    Telefonaktiebolaget LM Ericsson as "ERICSSON LM TELEPHONE CO".
  - 8 the plain name check refused and this one links: Splunk, Just Eat Takeaway,
    CommerceHub (→ Rithum), Chaparral Energy (→ Canvas), AveXis, Nuveen Quality Municipal
    Income Fund by the date; Upbound and GAMCO by the spelling. None newly refused.
- A refusal is reported as a contradiction, never written. A register that cannot be
  asked proves nothing: reported, asked again at the next run.
- It needs EDGAR (the registrant's names): the rebuild's finishing step runs the bridge
  with the scraper flags; where they are off, the bridge links by the node's own CUSIP
  alone.

#### Measured on dev

2026-11-07, 75 nodes with a CUSIP:

| Outcome | Nodes |
|---|---|
| confirmed | 35 |
| a join (Sirius XM HOLDINGS ↔ GLEIF's SIRIUS XM INC. — undone by item 94: two entities, see above) | 1 |
| attaches (Franklin Templeton, Shentel, Valvoline, Trade Desk, T. Rowe Price Group, …) | 18 |
| an umbrella-like contradiction (iShares) | 1 |
| CUSIPs GLEIF does not map | 20 |

#### How and where it runs

- A dry run by default; `--apply` takes the import lock.
- The GLEIF source (its catalogue switch, no environment flag) must be on.
- A file older than three days is refused.
- Each run keeps only the newest file (~33 MB) and removes GLEIF's older ones.

Where (since 2026-11-07, a manual command for its first day):

- after every daily GLEIF delta — `ops.sh gleif-update` (the file in `/data/gleif-isin`,
  the container's home is gone with the container) and dev's
  `~/scripts/cron-gleif-update.sh`;
- in the rebuild kit's step 7 after the entity dedup;
- never fatal there (a GLEIF hiccup must not fail the delta), and before the dissolution
  pass and `mark-shortcuts` (an attach writes GLEIF's record, a join merges two nodes);
- not in `finish-import.sh` or `ops.sh import`: a bulk import stores no CUSIP, so the
  bridge would download the file to find nothing.

#### Its reach — the nodes with a CUSIP

- Every 13D/G cover read keeps the subject's since 2026-11-07
  (docs/sec_edgar_scraper.md; before, 75 of dev's 1,117 13D/G subjects had one).
- A foreign issuer files no 13D/G about itself, so its node got no CUSIP that way —
  NESTLE SA stayed beside GLEIF's Nestle S.A. although GLEIF maps Nestlé's ADS ISIN to
  that LEI.
- Since findings item 72 (2026-11-07) the issuer's own SEC scrape reads the ADS CUSIP
  its depositary states in the Form F-6 filings (`app.scraper.sec_f6`,
  docs/sec_edgar_scraper.md): on dev's 142 scraped filers with a CIK, three state one —
  Nestlé (641069406 → a join), Alibaba (confirms its LEI), Unilever (GLEIF does not map
  that ADS).
- What it still cannot reach: a filer whose node carries no CUSIP — an unsponsored
  programme whose F-6 leaves it blank (Wesfarmers), a company with no ADR at all
  (Bertelsmann).

# OWNS edge deduplication

A single BODS relationship statement can list several `interests` for the same
owner→owned pair (e.g. voting rights + board appointment, both → "controlling"; or GLEIF
direct + ultimate consolidation). The importer used to emit one OWNS edge per interest,
so **one import** created duplicate edges (fixed at the source — it now collapses
interests to one edge per `ownership_type`, keeping the largest stake).

To clean existing duplicates, `maintenance.deduplicate_owns_edges`:

- pages OWNS edges by owner (see above);
- groups by (`@out`, `@in`, `until`) **in Python** (a global `GROUP BY` OOMs);
- keeps the largest-stake edge per pair (folding a cross-source pair into it);
- deletes the rest by `DELETE FROM <rid>` (direct record access — `WHERE @rid = …` scans
  the whole edge type).

Read-only count at `GET /scraper/duplicate-edges/count`; collapse at
`POST /scraper/deduplicate-edges`.

The entity profile also dedupes owners/subsidiaries by node id at read time, so the UI
never shows a node twice even before the DB is cleaned.

## A foreign owner Companies House records — `_bridge_psc_gleif`

A corporate PSC (`chpsc:` — a foreign company as the owner of a UK one) and the GLEIF
record of the same company share a hard id only when the filer states the register
number GLEIF holds (Alibaba: the Cayman 90722).

Why a bridge: Berkshire Hathaway's PSC record, as owner of Berkshire Hathaway
International Insurance, gives its EIN instead, which keys nothing (`_US_EIN`), so the
two stayed apart — joined on 2026-10-30 only because the SEC scrape's name lookup
happened to land on the PSC node (findings item 25).

### The test — all three must agree, and the date

`legal_identity.psc_same_legal_entity(gleif_node, psc)` asks more than the EDGAR rule,
because a PSC record is the filer's own unverified words — all three must agree:

1. **the legal name, form kept** — the PSC's name against GLEIF's names, or the form
   from GLEIF's legal-form code ("Anheuser-Busch InBev SA/NV" against R85P);
2. **the place** — no contradiction between GLEIF's jurisdiction and the one the PSC
   states: since 2026-10-31 the importer keeps it as `jurisdiction_code` from the
   record's legal authority or register ("State Of Delaware" → US-DE,
   `_psc_jurisdiction`); a country alone does not contradict a state;
3. **the building** — the PSC's address against GLEIF's legal *or* headquarters address:
   the house number and street word, in either order ("3555 Farnam Street, Suite 1440"
   is "3555 Farnam Street"; "Brouwerijplein 1"), and the city or the postcode.

**And GLEIF's entity must exist by the day the PSC was notified** (the earliest `since`
of the node's `uk-psc` holdings). When a new holding company takes the old name — Apollo
(2022), KKR (2021), Welltower, Crane, Tata Motors — a PSC notified before names the old
company, and GLEIF's record of that name is the new one (`incorporated_on` later).

"Berkshire Hathaway LLC", another state or another building is refused, and a pair a
person kept apart is never asked.

### GLEIF's own parent link stands in for the building

When GLEIF names the record as a parent (direct or ultimate, an `OWNS` edge of source
`gleif`) of a UK company the PSC owns — the two registers' edges meet on the one UK node
— the join's evidence is "name+place+subsidiary".

- Why: a filer writes Hitachi's Tokyo address in English and GLEIF in Japanese;
  Citigroup's PSC gives New York, GLEIF its Delaware agent.
- It never replaces the name, the place or the date.
- It also decides between records: the one GLEIF names wins over a same-name branch (BNP
  Paribas, ICBC's head office), and when GLEIF names a same-name record that does not
  agree, none joins — the one that agreed is a twin or a branch, not the owner.
- A parent of another name (an intermediate holding) vetoes nothing.

Measured on the full PSC snapshot, GLEIF golden copy and RR file: 488 more joins, 3
redirected to the record GLEIF names, 10 refused (BNP Paribas, Société Générale, RCI
Banque against their branches).

### Several same-name GLEIF records that agree

- A `DUPLICATE`, `ANNULLED`, `RETIRED` or `MERGED` registration gives way to the others
  (`GLEIF_NOT_THE_ENTITY`; alone it still joins).
- Two or more left is no join: a bank and its branch registered under one name at one
  building (Deutsche Bank and its Paris LEI, Société Générale, Intesa, Santander) — the
  importer keeps no `EntityCategory` to tell them apart.

### What a JOIN does

- It stamps the LEI on the PSC node with the evidence as `lei_source` ("name+place+hq",
  "name+country+address"); the hard-id merge then folds the pair into one node, its
  holdings with it.
- The PSC node usually survives, because its name credibility (97) beats GLEIF's (92),
  so the survivor keeps the PSC's name.
- It then takes the `lei:` id (`node_ids._rank` ranks a corporate PSC's `chpsc:` id with
  a uuid), and the old `chpsc:` id forwards to it.
- It runs in the full dedup (`bridge_psc_gleif_pairs`, after the SEC bridge) and in the
  scoped one after a scrape.

Why the `lei:` id (findings item 26): until 2026-11-01 the merged node stayed under the
`chpsc:` id — Berkshire, Alphabet and SoftBank in rebuild 10-31b. The GLEIF delta
updates `lei:` ids only, so it never refreshed them, and a full import twins them.

### Measured

Dev: 4 corporate PSC nodes without an LEI, Berkshire the one joined.

Against the full PSC snapshot and GLEIF golden copy (2026-10-31): of 96,206 distinct
foreign corporate owner records, 21,966 have a same-name GLEIF record and 5,599 join.

| The joins | Records |
|---|---|
| already share a register id | 1,844 |
| the filer typed GLEIF's number differently or wrongly ("Hrb176787", "N/A", an old number) | 696 |
| no shared id | 3,059 |

21 refused for several candidates.

## Claims-only sources

A source's `data_mode` (`PATCH /scraper/sources/{name}/mode`) decides whether it may
*draw ownership structure*:

| Mode | What the source writes |
|---|---|
| `full` | edges as always |
| `claims_only` | the claim (provenance kept, corroboration badges still count it) and entity enrichment, but never OWNS / SUCCEEDED_BY structure |

- **HAS_ROLE is deliberately exempt** — the mode distrusts a source's ownership claims,
  not its people, and suppressing roles orphaned every Wikidata person (absent from
  company panels) while starving the person dedup of its shared-company corroboration.
- **Independent of the mode, Wikidata never writes an address or an entity type**
  (country, `countries`, `hq_*`, `hq_locations`, `type` — 2026-10-27): the enrichment is
  the description, founding year, employees, revenue, website and logo, which no
  register states.
- **The mode change affects new writes only** — `POST …/sweep-edges` removes the
  structure the source already drew (nodes, claims and HAS_ROLE edges stay).
- Reverting is mode back to `full` plus a re-scrape / re-import.
- Built for the Wikidata quality decision, generic on purpose: any source can be demoted
  the day its quality disappoints.

### The seed — `SCRAPER_WIKIDATA_DATA_MODE`

The toggle lives on the source's catalogue row in the database, so it survives restarts
but not a drop-and-rebuild — a rebuilt dev database once came back with Wikidata in
`full` and drew 41 edges before anyone noticed (2026-10-06).

- `SCRAPER_WIKIDATA_DATA_MODE` (`claims_only` by default, `full` on request; env) is the
  seed: a fresh database creates Wikidata's row in that mode, and the writers obey it
  from the first write, before any request has seeded the rows at all (a rebuild's
  scrape chain runs that early).
- A row that carries a mode wins over the setting — the Scraper-tab toggle stays the
  live control; the env var is what it falls back to.
- An unknown value reads as `claims_only` with a warning: a typo must not widen what
  Wikidata may draw.
- Only Wikidata has such a setting; every other source seeds as `full`.

## Wikidata node hygiene

Wikidata's related-company lists (subsidiaries P355, owners P127, successors P1366,
predecessors P1365) create a node per entry. A row with no LEI/CIK and no existing match
would mint an unidentifiable orphan — the depth-2 litter that gave Samsung a
constellation of id-less soft nodes.

The rule (`runner._resolve_related_company`):

1. resolve first; write the edge to an existing node;
2. else create only if the row carries a hard id (now fetched per-item in the relations
   SPARQL);
3. else **skip** and count it (`skipped_unidentified` in the scrape result).

People (CEOs, officers, human owners) are never gated — Wikidata's coverage of people is
a strength and person dedup handles them.

## Importers follow the merge forwarding

A merge leaves a `MergedId` row (old id → survivor). But the bulk importers address
entities by a derived id (`lei:{LEI}`), and re-importing one that had been merged away
recreated it — two "Alphabet Inc." reappeared after a GLEIF re-import, because the merge
had kept the higher-credibility UK-PSC node and the import resurrected the folded-away
`lei:` one.

`merged_ids.canonical_id` (a cached, chain-collapsing forwarding map) guards the write
paths:

- the bulk entity flush **skips** a merged-away id (never clobbering the survivor's own
  name/credibility with the re-import's);
- the RR path **redirects** its node-ensure and edge endpoints to the survivor.

Works for any number of ids merged into one survivor and for chains.

## Merging entities

Duplicate companies are folded together by `deduplicate_entities` (shared LEI /
Companies House id / CIK / Wikidata id) and, after every scrape,
`deduplicate_entities_for` on just the entities that scrape touched — high-confidence
groups only, the rest left for review.

The survivor is the highest-`name_credibility` node (then the lexically smallest id), so
a register-sourced node with its stable `lei:` id normally wins over a scraped UUID. A
merge carries four things across before deleting the loser:

- **its edges** — owners, subsidiaries and roles, skipping any the survivor already has;
- **its data** — identifiers (`wikidata_id`, `sec_cik`, …) and descriptive fields,
  filling gaps only; the survivor's own values always win, its name never changes, and
  the loser's name is added as an alias so the company stays findable under it;
- **a forwarding address** for its id (see below) — and with it every stored reference
  to that id: a moderator's flags, pins and suppressions and the scrape-run log move to
  the survivor (`merged_ids.REFERENCE_COLUMNS`).

Carrying the data across is not cosmetic. Edges alone would drop the loser's
`wikidata_id` — which is what marks a company "notable" in search ranking and the key a
later Wikidata scrape resolves on — along with its description, revenue and headcount.

## Merged ids

A merge deletes one of the two nodes, but its id is **not** discarded: it lives on in
shared links, client caches and — the case that actually bites — **federation peers'
copies of our data**, where a peer that pulled the losing id and pulls again would find
nothing and recreate the duplicate we just merged.

- Every merge therefore writes a `MergedId` forwarding row (`old_id` → `new_id`).
- A by-id read that misses falls back to it and returns the survivor, whose own `id` is
  the canonical one, so a caller can see it and update what it stored.
- A **live** id is never redirected, and an id that was never merged still 404s.
- Chains are collapsed when written — merging A→B and later B→C rewrites A→C — so
  resolution is one hop and can never land on a node that was itself merged away.

Why a separate indexed vertex rather than an `also_known_ids` list on the survivor: the
lookup has to be an indexed equality. `CONTAINS` over a list can't use an index and
would scan the whole `Entity` type (millions of rows) on every miss.

## Duplicate persons

Different sources spell the same person differently (SEC's "Page Lawrence" vs Wikidata's
"Larry Page", nicknames, aliases), so scraping creates duplicate `Person` nodes.

- `GET /persons/duplicates` scans for them (name/alias tokens, birth date+place,
  surname+company).
- High-confidence groups are auto-merged after each `run-all` scrape
  (`SCRAPER_AUTODEDUP_ENABLED`) — never two SEC CIKs, two Wikidata items or a "Sr."
  against a "Jr.", which are two people.
- The rest are resolved from the web app's **Scraper tab → Review duplicate persons**
  panel (merge, keep separate, or view the merge log).

Entities and ownership edges dedupe too:

- The same company under two GLEIF LEIs is detected by name with a confidence tier
  (registered address / shared hard id).
- An LEI-only node and a CIK-only EDGAR filer of one name merge when the filer's own
  filings state that LEI (Unilever, 2026-10-27; see docs/deduplication.md).
- Duplicate `OWNS` edges from multi-interest ownership records are collapsed — both via
  `/scraper/duplicate-*` endpoints.

**Scraping a person.** The company scrape reads a company and finds its people; the
person scrape goes the other way — the companies someone runs, founded or owns.

- Wikidata records those links only from the company side (P169 CEO, P112 founder, P488
  chairperson, P3320 board member, P127 owner), so it is a reverse lookup, and the
  results need filtering: "founded by" also covers buildings, software, schools, a
  political party, and in Elon Musk's case a car and an aeroplane.
- A target counts as a company when its type is a recognised organisation **or** it
  carries a company signal — a legal form, an industry, an LEI or a stock listing.
  Nothing without one of those is written.

📄 **Deep dive:** [`docs/deduplication.md`](deduplication.md) — person scan signals +
confidence model + param-mediated merge, entity same-company detection with confidence
tiers, and OWNS edge dedup.
