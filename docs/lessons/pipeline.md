# Lessons: Passes, order, switches, rollout and documentation

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Switches and entry points](#switches-and-entry-points)
- [Run log and freshness](#run-log-and-freshness)
- [Order of passes](#order-of-passes)
- [Finishing steps and commands](#finishing-steps-and-commands)
- [Re-runs](#re-runs)
- [Heals](#heals)
- [Documentation](#documentation)

## Switches and entry points

- [ ] **`SCRAPER_<SOURCE>_ENABLED` defaults to `False`** in `config.py`, and the source
      appears in `KNOWN_SOURCES` with its DB toggle. Three gates: master switch, env flag,
      DB toggle.

- [ ] **A bulk source's code called from a scrape needs the gate a scrape can pass.**
      The GLEIF importers run from the CLI, which switched `SCRAPER_BODS_GLEIF_ENABLED`
      on itself, so the flag defaulted off everywhere else and nobody noticed — until
      the register lookup (an LEI Wikidata points at, BE #480) asked for it inside a
      scrape: the 2026-10-29 rebuild wrote no node from an LEI, and the unit tests had
      mocked the gate. GLEIF and Companies House now have no environment switch; the
      lookup follows the catalogue toggle. When a scrape reaches into a bulk source, test the gate
      unmocked against the default settings.

- [ ] **API keys come from `settings`**, never a literal, and `.env.example` documents
      every new variable.

- [ ] **`/scraper/status` reports the new flag**, so "is it on?" is answerable without a
      deploy.

- [ ] **Every entry point honours the switches and writes a run row.** The two proxy-statement
      endpoints called the reader and writer directly: no `SCRAPER_ENABLED` /
      `SCRAPER_SEC_EDGAR_ENABLED` check and no `ScrapeRun` row, so a failed read showed
      nowhere (findings item 42). Route an endpoint through a runner function that checks
      the flags (PermissionError → 403) and opens `record_run` with the company's `entity_id`.

- [ ] **The API imports the scrapers, never the other way round.** Eight scraper modules
      took a rule from a router, in seventeen lines, each inside a function: the company
      a name means (`resolve_best_entity`), the merge of duplicate persons, the panel's
      key of a share class. A change made for a page then changes what is written to the
      graph, and whoever edits a router does not expect it. Import Linter refuses it in
      CI since 2026-12-26 (findings item 403), detours included: with the eight left
      out, 64 of the 77 scraper modules still reached a router, through
      `app.person_evidence` or `app.same_person`. What a scraper and a page both need has a
      module of its own since then, and the route calls it: `app/person_dedup.py`,
      `app/name_search.py`, `app/profile.py`
      ([how](../development.md#which-module-may-import-which)). **A rule made for
      code that breaks it starts with a list of exceptions: take each entry out once and
      see the check fail.** The count by hand had said twelve, and one of them no scraper
      reached; the last was gone the same day (items 406, 407).

- [ ] **`register()` validates against the catalogue** — the `KNOWN_SOURCES` entry must
      exist, the kind must match, and the settings flag must be real (Pydantic rejects
      unknown fields, so a test cannot monkeypatch a flag that was never declared). Patch
      `get_source_enabled` where it is defined (`app.scraper.sources`): every caller asks it
      there. Until 2026-12-26 the runner and the registry held copies of their own, and a
      test that patched the wrong one reached the real database.

- [ ] **Decide `kind` and `depth_aware`.** `instant` = query-driven, runs on a user's
      click; `bulk` = a whole dataset on a schedule. Only `depth_aware` sources re-run on
      the depth-2 pass.

- [ ] **A heavy scrape is an explicit, role-gated action.** One 13F run is ~100 fetches
      (one per holder — the data lives filer-side); that is a contributor endpoint a
      person invokes, never a side effect of opening a panel.

- [ ] **Honour the `country` argument** — `run(query, depth, country)`. Ask the source to
      filter if its API can (Wikidata's `haswbstatement:P17`, OpenCorporates'
      `jurisdiction_code`); otherwise check the single match with
      `country_match.matches_requested` **before the first write**. A match that states no
      country is rejected when a country was asked for. See the plugin guide for why
      EDGAR's own filter is the wrong field.

## Run log and freshness

- [ ] **Instant sources stamp the target** with `set_scrape_target`, or the freshness gate
      cannot tell a scraped company from an untouched one and will re-scrape forever.
      **And ask the gate with the sources that are on.** "Not as deep as asked" was judged by
      the node's stamp alone. With Wikidata switched off, the one source that goes deeper, no
      scrape could ever raise it: every opening was answered "scraped: deepen" with no source
      run, and the page loaded itself again for nothing (findings item 455). A pass for which
      there is nobody to ask is no scrape, and the answer says so.

- [ ] **Wrap the run in `record_run`** so it appears in `GET /scraper/runs`. That log, not
      the Render logs, is how a failed scrape is noticed. It yields a **dict** — set
      `run["status"]`/`run["note"]`/`run["total"]` on it; `run.result = …` is an attribute
      on a dict and dies at runtime while every mocked test stays green.
      A dispatcher that **catches** a source's exception (run-all does, so one source
      can't sink the rest) must still say so on its row: set `status = "failed"` and
      name the source in `note`, or the run log reads `ok` over an error — Toast's SEC
      scrape failed inside run-all on 2026-10-28 and showed nowhere.

- [ ] **Gate re-runs by the source's own clock, not a TTL.** 13Fs are due 45 days after
      quarter end, so its gate is "has a new deadline passed since the last run" — it
      opens by itself the day after a deadline and never blocks a genuinely new period the
      way a fixed TTL would. Stamp the gate date **only on a completed run** (a crash must
      not count as fresh), give it a `force` escape hatch, and shrink refresh windows to
      since-last-run — the already-ingested period re-read changes nothing.

- [ ] **A run that lost part of what it asked for says so in its status, and does not
      stamp the gate that would call it fresh.** Counting the loss in a note is not
      enough: nobody reads the note of a row that says `ok`. The 13F run counted its
      failed by-CIK searches into the note, did not count the failed pages of its
      relevance sweep at all, returned `ok` and stamped `sec_13f_scraped_at` — so when
      EDGAR's index answered 500 to fifteen searches on 2026-12-22, Berkshire kept 278
      of 375 holders, the rebuild's phase said "0 failed", and outside a rebuild that
      reading would have stood until the next quarter's deadline, with every holder
      the lost searches hid dimmed as "not confirmed". The company scrape had this
      rule since item 41 (`partial`, a retry phase); the 13F run was written before it
      and never got it. A new status is added to every run of a source, not to the one
      that taught it (findings item 331). And count each kind of request the run makes: that
      fix counted the searches, while a table the network lost was still "no table", one
      holder missing under an `ok` (findings item 362). "Not there" and "not answered" must
      come back from the client as two things.

- [ ] **A dry run writes nothing — not a run-log row, not a catalogue node.** The first
      `ch-officers --dry-run` wrote a `ScrapeRun` row to the shared database through
      `record_run`, and asking whether the source is switched on (`get_source_enabled`)
      MERGEs every catalogue `Source` node. Test a dry run with every writer patched to
      fail (`side_effect=AssertionError`), the run log and the catalogue among them.

## Order of passes

- [ ] **A writer that looks its parties up in the graph depends on the order of the scrapes
      — and a guard on a populated database cannot see it.** The ownership-table writer
      finds a holder among the nodes the graph holds. Checked on dev, where every node
      existed, it wrote Security Benefit Life's 100 % of Franklin BSP Realty's Series H; in
      the rebuild the insurer's node arrived 21 minutes after Franklin BSP's scrape and the
      edge was missing (findings item 113, 2026-11-13). When a write depends on a node
      another scrape creates, give it a pass over the finished graph (here
      `close-absent-from-table`, rebuild step 7), and judge the guard against a rebuild, not
      against the database the last one left behind. While reading headers for it: the word
      after "class" is not always a class — "Class of Securities" read as "Class OF",
      "Percent of Class 1" (a footnote mark) as "Class 1".

- [ ] **A rule that reads the graph does not see the rows of its own batch — check the plan
      against itself.** The securities bridge refused an LEI whose node carried another CIK,
      but planned every node first and wrote afterwards: two filers mapping to one LEI were
      both "an LEI no node holds", both stamped, and folded into one company whose name and
      CIK depended on the order (findings item 175: Utah Medical Products became "Orion Group
      Holdings" between two rebuilds). Group the plan by the id it hands out, and ask the
      graph again at the write.

- [ ] **"No statement in the graph" is not "no statement": the graph holds what was
      scraped.** The table writer skipped a pair a 13D/G statement speaks for — looked up
      in the graph. For a company nobody scraped (a node only as some holder's 13G issuer)
      the graph has none of its statements: MiniMed's proxy named Medtronic with 89.86 %,
      Medtronic's 13G/A reporting 0 % after the split-off was on EDGAR, unread, and the
      company summed to 111 % (findings item 116, 2026-11-14). A guard that asks the graph
      whether a primary record exists must know whether that record was ever fetched for
      this subject; where it was not, ask the source — and then use what it says: of 167
      table holders that had left, 143 were The Vanguard Group, whose holdings moved to a
      subsidiary that files on its own; leaving them out without writing the statements
      filed since would have taken Vanguard off 143 companies.

- [ ] **A rule that reads "nothing says otherwise" off the graph must know that
      everything was read.** A partial scrape writes what arrived, and a later rule
      in the same scrape that takes an absence for a fact turns the network loss into
      data. The SEC scrape applies the issuer's ownership table to "the holders no
      13D/G covers" — after a scrape that lost its 13D/G owners to a read timeout,
      that was all of them: BlackRock twice on Morgan Stanley, three orphaned claims
      at SmartStop (findings item 156, rebuilds 2026-11-24 and 11-25b). A retry does
      not undo it: the second pass writes the right edges and leaves the wrong ones.
      Before writing such a rule, list the sections it depends on and skip it when
      one of them is in `failed_sections`; the retry or the whole-graph pass applies
      it then.

- [ ] **A rule that asks the graph who somebody is runs too early in the scrape that
      writes it: hand it what was read. Then scrape an empty database twice, and see that
      the second run changes nothing.** The ownership-table rule judges no director and takes
      no evidence from a table of the company's own people alone, both by the seats in the
      graph; the scrape writes the seats after the table. So Berkshire's first scrape ended
      State Street's and BlackRock's statements, the next one opened them again, and a
      company read once kept the wrong end (findings item 386).

- [ ] **A pass that selects its work by "what is still open" must run before the pass
      that closes it, and never sees what has nothing open.** The ownership-table pass read
      only companies with an open holding; the class-end pass ran first, closed Personalis's
      last holding the day its 25-NSE came, and the table pass never wrote the eight holders a
      rebuild had written the day before — they vanished instead of closing (findings item
      194). Write the order as a rule (`app/finishing.py` RULES), not as a list that happens to
      be right. And a company whose one known holder had left was never asked at all: Comcast
      showed Microsoft until 2008 and nobody since, one of 48 whose own table of that year
      names its holders (findings item 483). Select by what the pass is about, a company with a
      statement, and leave out only what it has finished.

- [ ] **A pass that starts from a document does nothing where there is no such document:
      count those, and ask what else says it.** The table pass read a company's holders around
      its ownership table, the statements filed since and the newest older ones of those it
      names. A foreign company prints no such table, and neither does a partnership or a company
      listed last spring: 195 of 1,088, and 178 of them showed one holder or nobody, as if the
      others held nothing (findings item 492). The holders' own statements are at the source
      without any table. A step that answers "nothing found" for a fifth of its work is a
      branch to write, not an empty result.

- [ ] **A rule that needs facts from two imports runs after each of them.** The GLEIF
      registration-day rule compares an edge (relationship import) with a company's
      LEI registration date (company import). The full import loads companies first,
      the test import loads a family's companies after its relationships, so a pass
      only at the end of the relationship import labelled 0 edges on the test DB.
      Run the pass at the end of both imports (it is idempotent), and test the
      rule against the order the test import actually uses.

- [ ] **A rule that closes what a write leaves runs after EVERY path that writes it —
      and a whole-graph pass of it after every pass that writes.** The parent rule
      (`close_reported_by_parent`, item 34) ran after the issuer's scrape, the filer's
      holdings and the Exhibit 21 run, but not after the table pass, which since item
      157 writes holders' statements too; and step 7 ran the rule before that pass.
      The rebuild of 2026-12-04b wrote the old BlackRock's statement (EDGAR's index
      still names it "BlackRock Inc.") beside the new parent's at 146 companies, and
      the rule, an hour earlier, had closed none (findings item 211). When a path
      starts writing a kind of edge, grep the rules that close that kind and call
      them there; when a finishing step writes, add the `RULES` pair that puts the
      closing step after it.

- [ ] **Two rules can end the same holding: the one that runs first must not win.** The
      parent rule knows the day the parent reported, the ownership table only that the
      holder was gone by then. In a rebuild Tesla's table came hours before the list that
      ties the two BlackRocks together, and the parent rule looked at open holdings only, so
      the weaker answer stayed (findings item 392). An end that says "by then" stays open to
      the rule that knows the day; one a source states does not.

- [ ] **A pass that writes what an identity step reads runs before it — split it
      when its other half needs the joined graph.** The table pass wrote 3,300
      statement holders, with their covers' CUSIPs, and closed holdings against the
      tables; it ran after the securities bridge because closing needs the joined
      nodes. So the bridge never saw those covers: a dry run on the finished graph of
      the 2026-12-16 rebuild still found 20 issuers to attach (findings item 249).
      Running the bridge twice was the patch; the order was the defect. The pass is
      two steps now — `table-statements` before the bridge, `close-absent-from-table`
      after the dedups — and the first hands the second what it learned (the table
      read, who reported no position) in an `ImportState` record, so nothing is read
      twice and the second step still works alone. When a finishing step both writes
      and judges, ask of each half which steps must see it and which it must see.

- [ ] **A reader that drops an answer it did not want must say so to the step
      after it.** The older-statements pass read a holder's newest 13D/G, found it
      reported no position, wrote nothing — and told nobody, so the table step wrote
      the holder from the proxy that quoted an older statement: The Vanguard Group at
      17 issuers after its exits of March 2026 (findings item 159). An exit is a
      result, not an empty read; hand it on, with its date — an exit of 2021 against
      a proxy of 2026 is a missed newer statement, not the holder's last word. And a
      count of "holders with a statement of their own" (item 157's 501 of 525)
      proves nothing until it says what those statements state: the rebuild found
      168 left, 145 of them with no statement on that issuer in EDGAR's index.

- [ ] **Work split over two calls must hand on what the first one learned.** The table pass reads an
      issuer's statements filed since its table, then the older ones. Within one call an exit ends
      the older statement it is about; across the two it did not, and Mithril's 5.9 % of BlackSky
      from 2023 stood as held today four months after the exit was filed (findings item 328). The
      names of who left WERE handed on, but only to the step that writes table rows. When a loop is
      cut in two, list the state it kept between rounds and pass each piece, or say why not.
- [ ] **A rebuild reads newest first; a graph that is kept up reads as things are filed. Test
      both.** The rule that finds a 13D party under another spelling among the group's members
      was written for older statements, which is all a rebuild ever meets after the first. In a
      daily run every statement is the newest one, and there the rule was not asked: the party
      became a second person and the first "left the group" (findings item 349). No rebuild
      shows such a fault. So write the same documents into an empty database once in each
      order, and compare what stands there.

## Finishing steps and commands

- [ ] **A step after a load goes into the one list, `app/finishing.py`.** What the
      finished graph needs (merge across sources, close what a dissolution ended, mark
      shortcuts, search index, geocode, the passes after a batch of scrapes) is a
      `Step` there, used by the profiles that need it: `import` (dev
      `~/scripts/steps/finish-import.sh`, production `deploy/ops.sh import`), `nightly`
      (dev `~/scripts/cron-gleif-update.sh`, production `ops.sh gleif-update`) and
      `after-scrapes` (the rebuild kit's step 7); each caller is one line,
      `manage.py finish --profile <name>`. An order that must hold goes into `RULES`
      with its reason — a profile that breaks one does not load. Until 2026-11-25
      these were five shell lists kept in step by hand, and they drifted twice:
      production's GLEIF update never re-marked shortcuts, which the dev cron always
      did (found 2026-10-27), and production's import never ran
      `close-reported-by-parent`, which the dev import did (found when the lists were
      merged). The same day showed a flag the kit had passed for weeks
      (`SCRAPER_BODS_GLEIF_ENABLED`) that no setting reads: a list in code can be
      tested against the settings and the commands, a list in a shell script cannot.
      `backend/tests/test_finishing.py` pins the three profiles in full.

- [ ] **A step that exists only as a command is not a step.** The GLEIF succession
      importer (`gleif-succession`, the "Succeeded by" panel and timeline rows) was built,
      documented and tested in 2026 — and no import chain, no rebuild and no cron ever ran
      it, so every rebuilt database held 0 of GLEIF's 53,027 succession links, and the
      panel section stayed empty for everyone (findings item 85b, 2026-11-08). It could not
      have been added to the curated chain as it was: it had no subset option, and a full
      pass would have minted ~100k bare nodes. When a reader ships, name the chain step that
      runs it in the same change (the test chain, the full chain, the rebuild kit and the
      docs must list the same steps), give it the subset option the test import needs, and
      let the rebuild's snapshot count its edge type — a zero there is the alarm.

- [ ] **A job the docs call "periodic" exists as a command and runs somewhere.**
      `deduplication.md` left the twins the scoped post-scrape dedup cannot see to "the
      periodic full scan" — whose only callers were the panel's button and federation,
      so no chain ever ran it, and the 2026-11-04 rebuild kept two pairs the scan rates
      high at once (findings item 55). When a design hands a case to a later pass, name
      the command that pass is and the chain that runs it (`manage.py dedupe-persons`,
      the rebuild's step 7), or the hand-off is a gap with a comforting name.

- [ ] **A list the subset cannot compute is shipped, with its source and date.** "The same
      registered office" is evidence that two namesakes are one person — unless the office
      is a formation agent's, and half of all UK companies sit at one. Counting companies
      per address in the graph finds those on a full import and none on dev's 281 UK
      companies, so the rule would have been safe in production and wrong in every test
      (findings item 124, step 3). The 23,847 postcodes are a data file computed from the
      full company register; the graph count stays as the net for other countries. When a
      rule needs a population statistic, ask whether the development data can supply it.

- [ ] **Bulk imports take the import lock** (`ImportState key='import-lock'`) so two
      dataset loads cannot interleave, and batch their writes — the dev database sits
      behind a 60-second proxy timeout.

## Re-runs

- [ ] **Re-running is safe.** Same input, same graph: upserts rather than inserts, no
      duplicated edges, no double-counted stakes. Check the CLOSED edges after a re-run,
      not only the active ones: a bulk `CREATE EDGE` importer recreates every ceased
      holding beside its old copy, and the post-import dedupe folded only active twins
      until 2026-10-18 (8 of 29 PSC edges on dev doubled, same appointment link and end
      date). It now groups closed edges by end date as well.

- [ ] **Read a company twice, finishing steps in between, and the second reading changes
      nothing.** A rebuild never does this: it scrapes everything and finishes once. Every
      write of a 13D/G put the holding back to what the statement says by itself, and the
      steps that conclude the rest (the class has ended, the count is 2.4 % of the whole
      company, the table gives it these votes) run after a load, not after a visitor's
      request. Twenty-four companies read again on a copy of dev differed in 301 holdings;
      Microsoft was a holder of Borland again, which ended in 2009 (findings item 478). A
      writer that sets a field to nothing asks who put it there: a conclusion stands as long
      as what it was drawn from is the same, and only who has the evidence at hand judges
      anew. Do not cure it by running the steps again: until then the page is wrong. A copy
      of the database, a second reading and a comparison record by record find all of it at
      once.

- [ ] **A re-run says what the source says NOW.** After the dedupe, read the survivors'
      `source_date`, `source_url` and stake against the new input — not just the edge
      count. The dedupe keeps the OLD edge whenever it carries something the new one
      lacks (a larger stake, GLEIF's `direct` marker), and until 2026-10-18 the fold then
      ranked the source's two statements equal and kept the incumbent's: three PSC pairs
      on dev still cited the 2016 snapshot after a 2026 re-import, and a changed stake
      would have stayed old the same way. `owns_merge.supersedes` now lets one source's
      newer statement replace its older one; the tie rule between sources is unchanged.

- [ ] **A node is written with its first line, not before.** The checks that may still drop
      the line come first, or the company stays behind with nothing to it. The ownership
      table wrote the registrant of a row and then asked whether a statement covers the row:
      21 companies on dev that nobody is tied to (findings item 369). The Wikidata pointer
      wrote EDGAR's record of a stated CIK and then saw that the number is another
      company's (SMART Technologies' item, a firm in Kingston, New York).
- [ ] **Nothing is written before the record is judged.** Country checks, name checks and
      similarity thresholds all belong *before* the first upsert, so a rejection leaves no
      half-built entity behind.

## Heals

- [ ] **No committed heal before production** (2026-10-27). Production starts from a
      fresh import with the current code, so a repair of what older code wrote is needed
      on dev only, once: a throwaway script, run on the user's word — or dev stays as it
      is (its data may be dropped). After the production start a heal ships with its
      change, runs once, and the next PR removes it. 33 one-off `manage.py` heals were
      removed on 2026-10-27.

## Documentation

- [ ] `KNOWN_SOURCES` entry: **id** (the Source node's stable id — part of the data, the same on every instance), type, label, url, description, kind, credibility, quality, region, coverage.

- [ ] **A new reader inside a source changes the source's `coverage` sentence**, what the app
      takes from it: in `KNOWN_SOURCES` and in the frontend's `coverage.what.<key>`, three
      languages. SEC EDGAR's was written with the Form D reader in September 2026; in December
      it still named no acquisition, no proxy statement and no Form 5, though all three were
      read by then (findings item 439). `test_sources_catalogue.py` takes the SEC's forms from
      the readers' lists; for another source, and for the frontend's texts, no test tells you.

- [ ] [`data-model.md`](../data-model.md) if the source adds a property or a node type.

- [ ] [`api-reference.md`](../api-reference.md) if it adds or changes an endpoint.

- [ ] A deep-dive under `docs/` if the source needed real research to understand — see
      [`sec_edgar_scraper.md`](../sec_edgar_scraper.md) for the shape.

- [ ] The source list in [`sources.md`](../sources.md) (and the README's documentation table when a topic is new), so the catalogue and the code agree.
