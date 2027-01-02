# Lessons: What is stored: fields, schema and provenance

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

Map the source onto the model in [`data-model.md`](../data-model.md) before writing the
parser. Anything that does not map is either a new property (document it) or noise.

- [Fields](#fields)
- [Addresses and places](#addresses-and-places)
- [Schema](#schema)
- [Provenance and claims](#provenance-and-claims)
- [Several writers of one field](#several-writers-of-one-field)
- [Corrections](#corrections)

## Fields

- [ ] **One fact, one field — never a scalar beside its list.** `nationality` sat beside
      `nationalities` and `country` beside `countries`; three writers filled three
      different halves (the scalar, an empty string in the scalar, the list) and every
      reader needed a fallback (2026-10-25; `founded` / `founded_date` was the same disease
      the day before).
      Write the list (`app.field_twins.merge_*` folds a single value in); where a scalar
      must stay as a filter key (`country`), the list always contains it.

- [ ] **What no source stated is absent — never `''`, never `[]`; a flag that means "not
      asserted" is `false` by declaration.** The SEC and PSC person writers wrote
      `description: ''` for 1,378 people and nobody noticed for a year, because a reader
      with `or ""` hides it; 196 empty `nationalities` lists hid the same way. Leave the
      key out (the writers since 2026-10-25). A flag is the one shape that
      must NOT be absent: since ArcadeDB 26.10.1 a `<>` on a null is false and an unset
      `stale` dropped 1,274 edges out of every filter — so every flag meaning "not
      asserted" is listed in `schema.FLAGS` and declared `DEFAULT false`. The exception is deliberate and
      documented: `Entity.active` stays three-valued, because null means no register has
      said whether the company exists, which is a different fact from "not ceased".

- [ ] **A code field never carries words.** `country` (and every other ISO-coded
      field) holds the code or nothing; a filer's text that resolves to no code is kept
      as written in a field of its own (`country_registered` for PSCs). "Not
      Specified/Other" sat in `country` on 271 of 3M PSC records, where a country filter
      found nothing and a flag drew nonsense.

- [ ] **The industry code, if the source assigns one** — EDGAR's SIC, a register's
      NACE/SIC/NAF — as the source writes it, into an `IndustryCode` statement
      (`app.industry.record`; a bulk importer stores the cells and syncs after the
      flush, like `ch-company-data`). A new scheme is a bundle entry (its code list
      and its NACE mapping, `scripts/build_industry_bundle.py`) before any writer.
      The tree the reader sees is NACE Rev. 2 only; the source's code stays beside it.
      Lessons from the first two schemes (BE #416, 2026-10-24):
      - **Serve every statement with its own derived path**, not the principal's alone.
        The reader wanted every branch (Wienerberger's bricks AND its wholesale code) the
        same day; `profile_for` gives each statement a `tree`.
      - **Keep the source's own title beside the derived node.** A crosswalk often stops
        high — EDGAR's 7370 reaches section J only — and the SEC's "Services-Computer
        Programming, Data Processing, Etc." is what the reader hangs under it.
      - **A catch-all maps to nothing by design** (7389 "services NEC", 0000) and many
        filers carry no code at all (13D/G investors, trusts: 82 of 189 CIKs on dev). A
        backfill reports *candidates*, *stated* and *placed* as three numbers; "107 of
        189" is not a bug.

- [ ] **Display-only extras follow the established conventions.** A website goes through
      `normalize_url` (http(s) only, reject rather than repair — the value becomes an
      `<a href>`); an image becomes a direct `upload.wikimedia.org` thumb via
      `commons_thumb_url` (never `Special:FilePath` — its redirect broke every logo on
      mobile); both are fill-if-missing across sources and never search tokens. And check
      multi-valuedness before assuming: "the official website" was 100+ regional
      storefronts on Wikidata, and "the logo" was four.

- [ ] **A constant handed to a writer is a value the writer keeps.** The holder side's
      two writers passed `ownership_type="minority"` as a placeholder, but the edge
      writer overrides only `unknown`, so every rewrite from the holder's side turned
      the issuer side's 'majority' or 'full' back into 'minority' — 71 holdings of
      20 % or more, Nestlé's 100 % of Dreyer's among them (findings item 191). Pass
      `unknown`, or what the row itself says; never a guess that looks like a fact.

- [ ] **One document, one reading; one kind of row, one write.** The issuer's scrape
      and the holder's own read the same 13D/G, each with its own code, and two runners
      wrote the holder's rows, each with its own list of arguments. Every field added on
      one side went missing on another: the bloc's voting power, the share class, the
      counts, the kind of holding (findings items 98, 157, 176, 191) — and the shares a
      holder holds, which the issuer side read from the checked explanation and the
      holder side did not: General Atlantic's holding of Korsana had none, and because
      the edge takes "this statement's, or none", any holder scraped after its issuer
      would have taken them off again (item 261). Not fixed by adding the field a sixth
      time: what a statement says is read by one function both sides call
      (`sec_13dg.read_count_makeup`), and the holder's rows go through one writer
      (`sec_writer.upsert_filer_holding`). When a second path reads or writes the same
      thing, share the code before the next field, not after.

## Addresses and places

- [ ] **Registration and headquarters are different facts.** `country`/`address` is where
      a company is registered, `hq_*` where it is run. Never coalesce them — the map's
      Registered/Headquarters switch exists precisely because they differ. And never
      COPY one into the other to give a pin something to draw: both Companies House
      importers wrote the registered office under `hq_*` until 2026-10-18 (there was no
      registered pin yet), which captioned an accountant's or agent's door "Headquarters"
      and overwrote the headquarters GLEIF had put on a merged node. A source that states
      only one of the two places leaves the other empty; "we do not know" is a fact too.

- [ ] **Keep the finest grain the source states — do not collapse it to the country.**
      Exhibit 21 states "Florida, USA"; storing only `country: US` threw Florida away, and
      a subsidiary's panel showed "United States" with no real location (the reported bug).
      Map to BOTH `country` and `jurisdiction_code` (ISO 3166-2, e.g. `US-FL`) so the panel
      can show "Registered in: Florida". The UI only names some families (US/CA/GB/AE/KN),
      so emit codes for those; elsewhere a region is administrative, not a domicile choice.

- [ ] **What a record states in two scripts is read in both, and stored beside each other.**
      Baidu's headquarters stood on the page as "北京市海淀区上地十街10号百度大厦A座", which
      most of its readers cannot read, and GLEIF's record had "Baidu Campus, No. 10, Shangdi
      10th Street" two containers further on. The names had been read from there for months
      (삼성전자(주) is found as "Samsung Electronics"), the addresses never (findings item 494,
      2027-01-02). The one in Latin letters gets fields of its own: the register's stays what
      the pin, the matching key and every comparison use. Where the record has one form only,
      there is one; nothing is transcribed.

- [ ] **Address parts stay separate** (`*_street`, `*_city`, `*_postcode`, `*_country`).
      Geocoding is a structured query; re-parsing an assembled string is guesswork, and
      every country writes an address differently. Check it on a source that hands the
      parts over: both Companies House importers joined premises, lines and postcode into
      one display string and wrote the city alone until 2026-10-18 — 203k of 219k
      corporate PSCs and every register row carried a postcode the graph never stored.
      Write only the parts the record has (a bulk SET of null blanks what another source
      put on a merged node). Build them with `app.addresses.parts(kind, street=…, city=…,
      postcode=…, country=…, full=…)` and never spell a field: the registry knows the
      names, derives the matching key, drops what a kind does not store, and writes a
      part as None only where you name it in `empty`. A test counts the spellings per
      file (`tests/test_addresses.py`), so a new one fails.

## Schema

- [ ] **A new edge property goes into `edge_schema.OWNS_PROPS` first.** `owns_props()`
      raises on unknown keywords by design, and the merge paths derive their recreate
      lists from the schema — a property added to a writer but not the schema is silently
      stripped by the next merge. Check the sources endpoint's `_COLS` too: it is a
      sibling of the same vocabulary.

- [ ] **A new number, flag or list is declared in `schema._TYPED_PROPERTIES`** (DOUBLE /
      INTEGER / BOOLEAN / LIST — dates stay STRING, they keep a source's precision).
      Undeclared, a value is stored in whatever type the writer's JSON carried, and
      `stake_percent` sat as DOUBLE on 974 edges and INTEGER on 20 until 2026-10-24.
      Declared, the server coerces every write and REFUSES one it cannot convert, so
      send a convertible value or none. Choose the type for what a source may *state*,
      not what it usually states: share counts are DOUBLE because a Form 4 reports
      562,701.427 shares and a LONG declaration is refused over it. Changing a type
      later is not a one-line edit: the bootstrap drops and redeclares an unindexed
      property whose server type differs (ArcadeDB has no `ALTER PROPERTY … TYPE`),
      but the stored rows keep their old type, and a converted row is coerced straight
      back while a stale declaration stands (47 rows on dev looped that way for a day).

- [ ] **Every property the writer sets is in the schema's ledger.** ArcadeDB accepts an
      undeclared property, so nothing stops a typo — the ledger does (`app/db/schema.py`:
      a string into `_STRING_PROPERTIES`, a number, flag or list into `_TYPED_PROPERTIES`
      with its type; the conformance test in `tests/test_schema.py` holds every edge and
      claim property against it). After the first import, `manage.py schema-audit` names
      what the data carries that the ledger does not (2026-10-25). **A bare `UPDATE … SET`
      outside the writers counts too**: the dissolution rule set `OWNS.until_source_url`
      for three days before the 2026-10-28 rebuild's audit named it, because no writer's
      property list carried it — the test now runs the end rules and checks what they set.
      **Declared is not carried**: for two months more the property stood in the ledger and
      not in `OWNS_PROPS`, the list a merge recreates an edge from, and each merge of two
      entries kept the end and lost its source. The test holds the two against each other in
      both directions since 2026-12-30.
      **And the test must write the property with a value**: Cypher drops a key whose value
      is null, so the audit test's person, written without a `name_basis`, stayed clean while
      1,412 rebuilt persons carried the undeclared property (findings item 284). A new
      optional property goes into the audit test's write with a value, in the same change.

- [ ] **The database refuses what breaks a rule — add the value to the enum, not a
      workaround.** `Entity.type`, `OWNS.ownership_type`, `read_from` and a claim's `kind`
      are restricted at the server to the vocabularies built from `EntityType`,
      `OwnershipType`, `READ_GRADES` and `KIND_*`; `country` must be ISO-2; a percentage
      0–100; every date `YYYY-MM-DD` (or the year / year-month a source states — the
      shape, not the calendar) and every timestamp ISO with an offset; a claim must
      name its source (`schema.constraints()`, 2026-10-25). A writer that sends anything
      else fails the scrape with "does not match the regular expression" — which is the
      point. A new category goes into the enum (one place; the rule follows), a non-ISO
      country into `country_registered`, never into `country`; a new date field goes
      into `schema._DATES` (or `_TIMESTAMPS`) so it carries the rule too.

- [ ] **When a vocabulary shrinks, the old rows block the rule.** ArcadeDB refuses to
      declare a REGEXP while a stored row breaks it, and the bootstrap declares rules at
      every start: when `voting_group` left `Entity.type`, the rule sat in `init-schema`'s
      `failed` list until the 38 rows moved. Name the blocked rule in the PR body, since
      the merge deploys itself.

- [ ] **A function shared by two node types reads each type's own property.** `/search`'s
      ranking read `name` and `name_normalized`; a Person has `full_name` and no normalised
      form, so every person scored zero on the name and was ordered by aliases — "John Kent
      Walker" came 16th for his own name (findings item 230). One caller had wrapped the node
      (`{**row, "name": full_name}`) and the other had not: the wrapper hid the defect where
      it was tested. Put the type's difference inside the shared function, and test a new
      node type through every caller — searched by its own name, it must come first.

## Provenance and claims

- [ ] **Every fact carries its source.** `source_id` on nodes and edges, and
      `record_claim` for the per-source assertion — that is what makes a conflict
      inspectable later instead of a mystery.

- [ ] **`credibility_score` is written on the edge**, not assumed from the source name.

- [ ] **A register's own "how far we checked this" is provenance, not credibility.**
      GLEIF states a corroboration level per record (`ValidationSources`); on entities
      98.7 % are fully corroborated and a small `name_credibility` penalty is fair, but
      on relationships 42 % (109,060 of 260,337 active consolidation records) are
      ENTITY_SUPPLIED_ONLY, and the same penalty would push them below the official
      tier into the community rules (six-month staleness, outranked by Wikidata).
      Measure the distribution before scaling anything; keep the level on the edge,
      the claim and the Sources row (`validation_sources` / `validation_documents`) and
      let a reader — or `answer_rank`, within the tier — weigh it.

- [ ] **If the source's records are filings, stamp `filing_type`** ("13G/A", "13F", "RR",
      "PSC") — the source names the register, this names the *rulebook* the fact lives
      under, which is what a reader needs to judge it.

- [ ] **Stamp `read_from` on every value the writer records** — how surely it
      was read, not how good the source is: `field` (a named field of XML/JSON),
      `table` (a cell under a header the filer wrote), `form` (a numbered item of a
      regulator's form found in its text), `layout` (inferred from the page:
      indentation, a heading, a carried header), `prose` (items written as text
      lines), `narrative` (a fact picked out of a sentence — the grade for any
      news-like text, should one ever be admitted). Grade per VALUE and inside one document where the readers differ (a
      13D/G is XML since 2024-12-18 and a text cover page before — route by the
      form name the index already gives, never by asking for a file the older
      format cannot have: the filer-side holdings asked every old filing for its
      `primary_doc.xml`, a certain uncached 404 each, 6,085 of them across 92
      replay targets (findings item 44); an Exhibit 21 row
      is a table cell, its parent an indentation), and give an edge the weakest of
      its parts (`edge_schema.weakest_reading`). The grade orders equally credible
      claims and never lifts a source over a more credible one — and it is never an
      argument for admitting a weaker source: a low grade names the parser to
      improve next (`manage.py quality-report` counts edges per source and grade).
      **The reader's row carries the grade, not the writer's call.** A writer that
      passes `row.get("read_from")` writes null when one reader forgets it: the
      filer-side 13D/G rows (`fetch_filer_holdings`) had none, so the company
      scrape wrote 681 ungraded edges while `run_sec_holdings` hard-coded `field`
      for the same rows. A test per reader asserts the key on its rows.

- [ ] **A source link needs its identifier.** A URL template filled with an empty
      number is a page that does not exist (`…/company/`), and it looks like a bug in
      the panel, not in the data. Build the link only when the number is known, fall
      back to the number inside the node id (`gb-coh:05299520`), and otherwise store
      no URL at all (`industry_fill.ch_company_url`). Test the empty case.

- [ ] **A source that speaks in several document families about one pair gets one claim
      per family.** A claim is keyed on (kind, pair, source) — and, for an ownership
      claim, the SEC filing family (`claims.filing_family`: insider, 13dg, 13f, ex21,
      ex81, acquisition). Before 2026-10-26 a Form 4, a 13G and a 13F about one pair
      shared one claim, which held whichever was read last, so the Sources panel showed
      one line where the register had made three statements. A new family is one
      pattern in `_SEC_FAMILIES`; a re-read of a family updates its own claim, so
      amendments never pile up. A source with one document kind needs nothing — the family is read off
      the filing type's text, and anything that is not an SEC form has none.

- [ ] **A pass that fills an edge fills its claim.** A GLEIF stake heal (2026-10) put the record's
      share on 154 edges and left their claims saying "none", so the panel showed GLEIF
      contradicting the edge it supported. A fresh write builds edge and claim from one
      property bag (`_BatchWriter._claim` reads the merged bag — pin that with a test);
      a pass after the import has no bag and must write both, and its integration test
      asserts both.

- [ ] **Every figure a writer puts on an edge has a claim, and no writer renames a node.**
      The proxy writer SET `voting_power_pct` with no claim behind it, so nothing said
      where the figure came from and a rebuild lost it, and it renamed people to the
      proxy's spelling (findings item 46). Record the claim (source, filing type, reading
      grade, URL, date) with a key of its own, and leave a node's name to its source.

- [ ] **Share the pair's edge; never look up only your own.** Find the pair's active
      OWNS edge whoever drew it, and apply `app/scraper/owns_merge.py`: take the answer
      over only when you `outrank` its holder, combine `since`, keep the other source's
      structure, and never close or reopen an edge another source holds. Matching
      "my own edge" (by `source_id`, a marker, a record link) drew a second edge
      beside every pair another source had — 129 on dev, each deleted by the next
      dedup and redrawn by the next scrape.

## Several writers of one field

- [ ] **A field many writers fill needs one function that makes it — and a test that reads the
      source for another.** Twelve places joined a node's names into `search_text`, each on its
      own line. When the search had to find "Döpfner" under "dopfner" (findings item 353), each
      had to change, and one left out would have been a company nobody finds, with no error
      anywhere. They call `app.searchable` now, and `tests/test_searchable.py` walks the syntax
      trees of the app for a value of that field made any other way. And ask both sides: the
      query needs the same treatment as the text, or the SEC's "Munoz" stays hidden from who
      types the name rightly.
- [ ] **A field derived from others is made of what the record holds, never of what the
      writer has in hand.** All writers called `app.searchable` and each still gave it only
      the names it knew: GLEIF's nightly update its own, the scrapes the aliases without the
      register's trading names, a merge of two people none at all. The last one hid the
      others' names, so nobody found HP Inc. as "Hewlett-Packard Company", Barclays by its
      company number, or Alfonso de Angoitia by "Noriega": 382 companies and 18 people on
      2026-12-28 (findings items 411 and 428), and no error, because the field was full. Read
      the record, lay the change over it, make the field of the result
      (`searchable.of_company(node, **changes)`); a bulk writer reads the stored rows of its
      batch for it. Then check the records themselves for it after a load: the field must hold
      every word of what it is made of (`contradictions.py` of the /rebuild kit).
- [ ] **A rule for a field holds for every writer of that field — the bulk ones too.**
      The credibility rule for names lived in the scrape's writer; GLEIF's bulk import and
      nightly delta set `name` with everything else they read, so a filer EDGAR had named
      (98) took GLEIF's legal name (92) back the night its record changed, and the SEC
      name again at its next scrape — 46 names in one night on dev (findings item 165).
      The first fix sat in GLEIF's importer and left three siblings writing names the old
      way (its succession pass, the Companies House company data, the BODS import), so the
      rule moved into the writers: one read by id per batch of the rows that bring a name
      (`bulk_import.keep_better_names`). Put a field's rule where the field is written,
      not in the importer that was caught; when you add a rule to one writer, grep for
      every other `SET` of that property.
      The record's own `source_id` was the same case: the scrapes fill it only where it is
      empty, the bulk writer overwrote it, so GLEIF's import stamped itself on every company
      EDGAR had created. The bulk writer now applies the rule to the field itself
      (`_BatchWriter._flush_nodes`), which covers every importer that uses it.

- [ ] **Two writers of one claim must agree on what they know, or the one that knows
      less must defer.** The issuer side restates a 13D/G against the class's newest
      total; the filer side reads the same statement alone and wrote its filed
      percent back. Each turn was a StakeHistory row — Berkshire → Lennar 12.5 →
      12.3709 → 12.5 → 12.3709 in one rebuild (findings item 208). A writer with less
      context keeps what the better-informed one wrote about the same statement.

- [ ] **"Covered by a better source" is said per FIELD, not per row.** The ownership table's row
      of a holder with a 13D/G of its own was dropped whole: the statement is the better
      source for the stake. It is no source at all for the voting power, which only the
      issuer states — and the row took it along (findings item 176: 9 of 380 large holders
      of multi-class companies had a voting power, the tables state one for about 115).
      When a row loses to another source, list what the other source does not say.
      And check every early `continue` before the step that keeps it: a row of a block
      shared with another row was skipped before it was pinned to its holder, so the
      voting power of exactly the founders the change was for (Bradbury 88 %, Duffield
      69 %) never arrived (findings item 199). Test a change with the real table of its
      headline case, not a hand-made map of rows to holders.

- [ ] **When a source gives several rows for what the graph keeps as ONE edge, decide what the
      edge says of them; a loop that writes each row decides by the order of the rows.** A 13F
      filer reports a position per share class, the runner wrote each to the one holding, and
      the last stood: 152 of Berkshire's 358 filers were short by a class, Morgan Stanley by
      $13.7 bn. Nothing failed — every row was "written", the run counted 514 edges where 361
      existed — and only the flaps in the stake history showed it (findings item 340). Compare
      the writes a run counts with the edges it leaves. Before adding rows up, ask what divides
      them: preferred stock and warrants carry the issuer's name too.

## Corrections

- [ ] **A correction asks where the wrong value came from before it removes it.** On a record
      made by joining two, "this is wrong" has two causes: the value, or the join. Removing
      the value when the join was wrong takes it from the record it is right for — and an
      undo later cannot tell a deliberate removal from a mistaken one. So the removal paths
      (the person edit, the suppress action) stop on a merged person, show the merge and
      whose value it was, and go on only with "the merge is right", recorded; the undo then
      holds back what was removed since (findings item 126). Ask at the moment the answer is
      known — the operator has the complaint in front of them — not when the data is read.

- [ ] **When the importer starts keeping a field, the change detector must start seeing it.**
      The PSC refresh compares a digest of "everything the graph stores" per record, a
      hand-written list of fields — and its tests said, rightly at the time, that the
      identity-verification details must NOT move it. Step 5 of item 124 began storing the
      verification day; the digest still ignored it, so a record that gained a day would
      never have reached the refresh (found in step 6). Grep the new field's source key in
      every reader of the same record — the mapper, the digest, the dry-run counters — and
      add it so that records WITHOUT the field keep the digest they had (here: appended only
      when present), or the whole register looks changed.
