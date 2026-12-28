# Adding a source: what to take, and what to be careful of

[`scraper-plugin-guide.md`](scraper-plugin-guide.md) is the *mechanics* — the module, the
flags, the runner, the registry. This is the part that is not mechanical: what a source
should contribute, how its records find the companies already in the graph, and the
mistakes this project has actually made.

It comes in two layers:

- **The checklist below** — about sixty rules in order of priority. Walk every box for a
  new source, and for a new reader inside an existing one. The early sections decide
  whether the later ones are worth doing.
- **The lessons** in [`lessons/`](lessons/) — every rule in full, with the case that
  taught it (the filing, the ids, the counts, the findings item). Twelve topics; read the
  ones your change touches (the table under *Which lessons to read*).

## How to use this as a build brief

This document is written to hand to an AI (or a new contributor) as the complete
specification for "add source X". The contract:

1. **Read [`scraper-plugin-guide.md`](scraper-plugin-guide.md) first** for the mechanics
   (module layout, `ScraperSpec`/`register()`, flags, the runner). This checklist is the
   judgment layer on top.
2. **Every checkbox is verifiable.** Tick nothing on faith — each has a command, a test,
   or a file to point at. The verification loop for the whole build:
   ```
   cd backend && venv/bin/python -m pytest tests -q --ignore=tests/integration
   ARCADEDB_IT_URL=http://localhost:2480 ARCADEDB_IT_USERNAME=root \
     ARCADEDB_IT_PASSWORD='...' venv/bin/python -m pytest tests/integration -q
   ```
   (`docker compose up -d --wait` starts that database, see the [README](../README.md#getting-started).)
3. **Deliverable**: one PR into `develop` (never stacked on another branch), containing the
   scraper, its tests, its docs updates, and the `KNOWN_SOURCES` entry — with the PR body
   stating test counts and which mutation checks were run. Ship it **manual-first**: a
   `manage.py` command or a registry `run`, no cron entry and no `run-all` wiring in the
   same change. Promotion to automatic comes later, deliberately, once the pipeline has
   run in anger (the 13F ingest is the precedent: shipped manual, promoted to a
   contributor-only endpoint with a freshness gate only after it proved itself).
4. **After merge, verify live**: trigger one real run against dev, check
   `GET /scraper/runs` for the outcome, and open the enriched company in the panel. A
   green suite is not the finish line; the deployed scrape writing real data is.

## Which lessons to read

| The change | Read, beside the checklist |
|---|---|
| A new source | all twelve, in the order of the checklist |
| A new reader of a document (a form, a table, an exhibit) | [Reading documents, forms and tables](lessons/documents.md), [Measuring, guards and changing existing code](lessons/measuring.md), [Dates, endings and history](lessons/time.md), and [Stakes, counts and percentages](lessons/stakes.md) when it reads numbers |
| Anything that writes or matches a name | [Names](lessons/names.md), [Identity, ids and merging](lessons/identity.md) |
| A dedup, merge or id rule | [Identity, ids and merging](lessons/identity.md), [Names](lessons/names.md), [Measuring, guards and changing existing code](lessons/measuring.md) |
| A stake, a count, a percentage, a history row | [Stakes, counts and percentages](lessons/stakes.md), [What is stored: fields, schema and provenance](lessons/storage.md) |
| A new property, node type or claim | [What is stored: fields, schema and provenance](lessons/storage.md), [Scope, licence and personal data](lessons/scope.md) |
| A new request, cache, cap or retry | [Being a good client: requests, caps, caches and failures](lessons/client.md) |
| A new pass, command, switch or finishing step | [Passes, order, switches, rollout and documentation](lessons/pipeline.md), [Dates, endings and history](lessons/time.md) |
| A fix to an existing reader or writer | [Measuring, guards and changing existing code](lessons/measuring.md), then the topic of the field it writes |
| A query | [ArcadeDB queries](lessons/arcadedb.md) |
| A public read, a deletion, a person's data | [Scope, licence and personal data](lessons/scope.md) |

## Where a new lesson goes

A fix that teaches something adds its lesson **in the same change**, written as the rule
plus the case that taught it (what happened, the ids and counts, the findings item):

- into the topic file it belongs to, under the fitting heading — one lesson, one place;
- into the checklist below **only** when it is a new general rule no line there covers.
  A new case of an existing rule goes to the lessons alone. The checklist stays short
  enough to walk; `tests/test_checklist_docs.py` holds it under 80 boxes and checks that
  every link resolves.

---

## 1. Before writing any code

Stop here if one of these fails; nothing later repairs it.

- [ ] **The data licence permits use and redistribution**, and its attribution is recorded
      in `KNOWN_SOURCES` and in the plugin guide's licence table. → [Scope, licence and personal data · Licence and purpose](lessons/scope.md#licence-and-purpose)
- [ ] **Personal data is justified before it is stored**, and every role taken from the
      source is one the purpose needs — a register's whole list is not the scope. → [Scope, licence and personal data · Personal data](lessons/scope.md#personal-data)
- [ ] **You can say what the source is authoritative for**, and its `credibility` and
      `quality` band are decided. → [Scope, licence and personal data · Licence and purpose](lessons/scope.md#licence-and-purpose)
- [ ] **Count what the source holds for the companies you have** before deciding what to
      take, and probe about ten real records across the size band before writing a parser. → [Measuring, guards and changing existing code · Before writing a parser](lessons/measuring.md#before-writing-a-parser)

## 2. Identity and duplicates

A wrong merge is much harder to undo than a missing one
(see [`deduplication.md`](deduplication.md)).

- [ ] **Identifiers first** — LEI, CIK, register number. Match on a hard identifier when the
      source has one; a hard id is one party, of one vertex type. → [Identity, ids and merging · Hard identifiers](lessons/identity.md#hard-identifiers)
- [ ] **Node ids are slug-safe** (no slashes), and a stated register is minted through
      `gleif_reference`. → [Identity, ids and merging · Hard identifiers](lessons/identity.md#hard-identifiers)
- [ ] **Registers write the node, knowledge bases enrich it**: a knowledge base writes no
      hard id, address or type, and its node never outranks the register's. Registers run
      first; a reader by id runs after the source that writes the id. → [Identity, ids and merging · Registers and knowledge bases](lessons/identity.md#registers-and-knowledge-bases)
- [ ] **Read by the id the database already holds before searching by name**; a lookup by
      name answers with the company the name names, or with nothing. → [Identity, ids and merging · Finding the node](lessons/identity.md#finding-the-node)
- [ ] **A name hit that holds another register id is unconfirmed** — ask the register
      before writing onto it. → [Identity, ids and merging · Finding the node](lessons/identity.md#finding-the-node)
- [ ] **When only a name proposes a pair, the source's own documents settle it**; a
      similarity score does not. Measure a matching rule at the size it will run at. → [Identity, ids and merging · When only a name proposes a pair](lessons/identity.md#when-only-a-name-proposes-a-pair)
- [ ] **A new register of people brings namesakes no fact can join** — say where they wait. A
      writer never finds a person by the name: it passes the company, and the one rule
      (`app/same_person.py`) decides. → [Identity, ids and merging · People](lessons/identity.md#people)
- [ ] **Use the existing writers**, run the scrape inside one `@_with_autodedup` scope,
      one edge per pair, never write past a merge, and re-key the survivor when a merge
      learns an id. → [Identity, ids and merging · Merging and writing](lessons/identity.md#merging-and-writing)
- [ ] **A thing that is not a legal person is not an Entity** — it gets its own vertex type. → [Identity, ids and merging · Merging and writing](lessons/identity.md#merging-and-writing)

## 3. Names

- [ ] **Keep the name as the source writes it**; do not re-case what is already proper, and
      replace a name by credibility, never by arrival order. → [Names · Keep the source's spelling](lessons/names.md#keep-the-sources-spelling)
- [ ] **A register's name for a person is an index entry, not the person's name** — find
      how the person is spelled in a document before rearranging the record. → [Names · Persons](lessons/names.md#persons)
- [ ] **A legal form goes only at the end of a name, and as a whole**; survey the source's
      decorations before writing the rule that strips them. → [Names · Legal forms and decorations](lessons/names.md#legal-forms-and-decorations)
- [ ] **`aliases` is a bag of other names, not the entity's own**; a former name comes with
      its date, and a name in a filing is the name its filer had then. → [Names · Aliases, former names and names in time](lessons/names.md#aliases-former-names-and-names-in-time)
- [ ] **A name match is as generous as its mistake is cheap** — per use, not per function;
      lookup tables of the world (nicknames, legal forms, countries) exist once. → [Names · Matching by name](lessons/names.md#matching-by-name)

## 4. What is stored

Map the source onto the model in [`data-model.md`](data-model.md) before writing the parser.

- [ ] **Keep values as the source gave them, at the finest grain it states**; one fact, one
      field; what no source stated is absent — never `''`, never `[]`. → [What is stored · Fields](lessons/storage.md#fields)
- [ ] **Registration and headquarters are different facts**; address parts stay separate. → [What is stored · Addresses and places](lessons/storage.md#addresses-and-places)
- [ ] **Every new property is declared** — `edge_schema.OWNS_PROPS`,
      `schema._TYPED_PROPERTIES`, the ledger — and a refused value is added to the enum,
      not worked around. → [What is stored · Schema](lessons/storage.md#schema)
- [ ] **Every fact carries its source**: `source_id`, `record_claim`, `credibility_score`
      on the edge, `filing_type`, `read_from`, a source link with its identifier; one claim
      per document family, and a pass that fills an edge fills its claim. → [What is stored · Provenance and claims](lessons/storage.md#provenance-and-claims)
- [ ] **A rule for a field holds for every writer of that field** — the bulk ones too;
      "covered by a better source" is said per field, not per row. → [What is stored · Several writers of one field](lessons/storage.md#several-writers-of-one-field)

## 5. Reading the documents

- [ ] **Ask a document what it is, and whose it is**, before guessing from its name; list
      every form that carries the fact, not the two you met first. → [Reading documents, forms and tables · Whose document, and which one](lessons/documents.md#whose-document-and-which-one)
- [ ] **Read a table by its headers, never by position, and never fill a blank**; a printed
      page is not a table, and layout is data only when it is unambiguous. → [Reading documents, forms and tables · Tables and layout](lessons/documents.md#tables-and-layout)
- [ ] **Read the real spellings of a field before writing its parser — all of them,
      counted**; a placeholder is not a value, and a document read on two paths yields the
      same fields on both. → [Reading documents, forms and tables · Fields, codes and captions](lessons/documents.md#fields-codes-and-captions)
- [ ] **One document can describe several people, and a joint statement is one statement**,
      whichever co-filer's id it is filed under. → [Reading documents, forms and tables · Statements by several parties](lessons/documents.md#statements-by-several-parties)
- [ ] **A model reads only behind a check, a minimum and a store.** → [Reading documents, forms and tables · Reading with a model](lessons/documents.md#reading-with-a-model)

## 6. Numbers

- [ ] **Know what the percentage means** — power or property, of record or beneficial,
      a look-through or a holding — before storing it as a stake. → [Stakes, counts and percentages · What a percentage means](lessons/stakes.md#what-a-percentage-means)
- [ ] **Store the count beside the percentage and say whose denominator it is**; a count is
      divided only by a count of the same security and unit. → [Stakes, counts and percentages · Counts and denominators](lessons/stakes.md#counts-and-denominators)
- [ ] **Scaled, converted and dimensional figures are read with their scale, their dated
      factor and their context.** → [Stakes, counts and percentages · Units, scaling and conversion](lessons/stakes.md#units-scaling-and-conversion)
- [ ] **A plausibility bound sits at the writer** (no stake above 100 %), and a derived
      number is stored beside the source's with its own conditions. → [Stakes, counts and percentages · Plausibility and cross-checks](lessons/stakes.md#plausibility-and-cross-checks)
- [ ] **After the first run, read what it wrote to `StakeHistory`.** → [Stakes, counts and percentages · Stake history](lessons/stakes.md#stake-history)

## 7. Dates, endings and history

- [ ] **Dates carry their real precision** and are compared at the precision both state. → [Dates, endings and history · Precision](lessons/time.md#precision)
- [ ] **An ending is a fact**: read it where the source states it; a source that never
      states one still needs one; "since the document" is not "everything it does not say". → [Dates, endings and history · Endings](lessons/time.md#endings)
- [ ] **A list is not a start date**, and a rule "as of a day" must work for today — never
      write the current year into a cut-off. → [Dates, endings and history · As of a day](lessons/time.md#as-of-a-day)
- [ ] **It works for time travel**: the graph and the panel can be shown as of any year. → [Dates, endings and history · Time travel](lessons/time.md#time-travel)

## 8. Being a good client

- [ ] **Rate limit, identify yourself, reuse one pooled client, back off on 429/5xx and on
      a stall.** → [Being a good client · Politeness](lessons/client.md#politeness)
- [ ] **Ask for what you already know by key**; a filter you send is a guess until its
      counts add up; trust measured behaviour over documented behaviour. → [Being a good client · Asking](lessons/client.md#asking)
- [ ] **Cache what is immutable, never what is live** — and a cache in front of a
      rate-limited source is not rate-limited itself. → [Being a good client · Caches](lessons/client.md#caches)
- [ ] **A cap applies to a fixed order, is bounded by time where it decides who is listed,
      and is never cut before it is filtered.** → [Being a good client · Caps and samples](lessons/client.md#caps-and-samples)
- [ ] **A failed request is not an empty answer**, "not found" is not "not asked", and one
      source failing must not sink the others. → [Being a good client · A failure is not an empty answer](lessons/client.md#a-failure-is-not-an-empty-answer)
- [ ] **Every endpoint the scraper depends on has a probe.** → [Being a good client · Watching the source](lessons/client.md#watching-the-source)

## 9. Passes, switches and rollout

- [ ] **`SCRAPER_<SOURCE>_ENABLED` defaults to `False`**; every entry point honours the
      switches and writes a run row; keys come from `settings`; `/scraper/status` reports
      the flag; a heavy scrape is an explicit, role-gated action. → [Passes, order, switches, rollout and documentation · Switches and entry points](lessons/pipeline.md#switches-and-entry-points)
- [ ] **A scraper imports nothing from the API's routers**, through another module
      neither; what both need stands in a module of its own. → [Passes, order, switches, rollout and documentation · Switches and entry points](lessons/pipeline.md#switches-and-entry-points)
- [ ] **The run is wrapped in `record_run`, re-runs are gated by the source's own clock,
      and a dry run writes nothing.** → [Passes, order, switches, rollout and documentation · Run log and freshness](lessons/pipeline.md#run-log-and-freshness)
- [ ] **A writer that reads the graph depends on the order of the scrapes**: a rule that
      reads "nothing says otherwise" must know everything was read, and a rule that closes
      what a write leaves runs after every path that writes it. → [Passes, order, switches, rollout and documentation · Order of passes](lessons/pipeline.md#order-of-passes)
- [ ] **A step after a load goes into the one list, `app/finishing.py`** — a step that
      exists only as a command is not a step; bulk imports take the import lock. → [Passes, order, switches, rollout and documentation · Finishing steps and commands](lessons/pipeline.md#finishing-steps-and-commands)
- [ ] **Re-running is safe** — same input, same graph — and nothing is written before the
      record is judged. → [Passes, order, switches, rollout and documentation · Re-runs](lessons/pipeline.md#re-runs)
- [ ] **No committed heal before production.** → [Passes, order, switches, rollout and documentation · Heals](lessons/pipeline.md#heals)

## 10. Measure before merging

- [ ] **Measure a rule across the whole sample, on filings it was not written against, and
      read every name**; look at every "nothing found", not just the failures. → [Measuring, guards and changing existing code · Measuring a rule](lessons/measuring.md#measuring-a-rule)
- [ ] **Sweep every eligible company in the dev graph before merging**, old against new. → [Measuring, guards and changing existing code · Measuring a rule](lessons/measuring.md#measuring-a-rule)
- [ ] **A replay of a fix calls the function the writer calls, from the writer's own entry
      point**; a rule written for one direction of a source applies to its sibling. → [Measuring, guards and changing existing code · Guards and replays](lessons/measuring.md#guards-and-replays)
- [ ] **After the first import — and every rebuild — run the two whole-graph checks**: no
      company over 100 %, no ownership cycle. → [Measuring, guards and changing existing code · Guards and replays](lessons/measuring.md#guards-and-replays)
- [ ] **A reader is restructured against a tape of the source's real answers, a writer
      against the database it leaves behind**; the path a better one replaces is removed
      in the same change. → [Measuring, guards and changing existing code · Changing existing code](lessons/measuring.md#changing-existing-code)

## 11. Tests

- [ ] **Unit tests mock the network with fixtures captured from real payloads**; a fixture
      passes the reader's own gates, like a real document. → [Tests · What a test must drive](lessons/tests.md#what-a-test-must-drive)
- [ ] **Anything that writes gets an integration test against a real ArcadeDB**, driving
      the write path, not just the mapper, and every consumer of a shared output. → [Tests · What a test must drive](lessons/tests.md#what-a-test-must-drive)
- [ ] **Mocked suites do not reach a database**; placeholder values use reserved domains;
      a module cache is test state. → [Tests · Fixtures and test state](lessons/tests.md#fixtures-and-test-state)
- [ ] **Mutation-check the silent failures**, and judge by pass and fail counts. → [Tests · Silent passes](lessons/tests.md#silent-passes)
- [ ] **Queries follow the ArcadeDB rules**: label on every id anchor, `IS NULL OR` beside
      a `<>`, `@out`/`@in`, paging through `iter_id_pages`, no equality on `search_text`. → [ArcadeDB queries · Queries](lessons/arcadedb.md#queries)

## 12. Public reads, deletion and documentation

- [ ] **A new public read goes through the suppression guard**, an internal property is
      made unreadable where nodes become responses, and a new row type that names a node
      by id is added to the delete's list. → [Scope, licence and personal data · Public reads and deletion](lessons/scope.md#public-reads-and-deletion)
- [ ] **The docs change in the same PR**: the `KNOWN_SOURCES` entry, `data-model.md`,
      `api-reference.md`, a deep-dive where the source needed research, `sources.md` — and
      the lesson, where the build taught one. → [Passes, order, switches, rollout and documentation · Documentation](lessons/pipeline.md#documentation)
