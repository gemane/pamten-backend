# Lessons: Measuring, guards and changing existing code

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Before writing a parser](#before-writing-a-parser) — 6
- [Measuring a rule](#measuring-a-rule) — 9
- [Guards and replays](#guards-and-replays) — 3
- [Changing existing code](#changing-existing-code) — 11

## Before writing a parser

- [ ] **Probe ~10 real filers before writing a parser, and span the size band** — mega-caps
      publish the cleanest documents, so a parser probed only on them is probed on the
      easy third. The small/mid-cap Exhibit 21 probes are what surfaced a zero-width-space
      filler column (truthy! read as the jurisdiction of all 62 rows), jurisdictions fused
      with legal forms ("Kentucky limited liability company"), ALL-CAPS section-header rows,
      and long-form country names ("The People's Republic of China", curly apostrophe
      included). Capture the cleanest AND the most hostile payload as unit fixtures.
      **A cell's paragraphs are not one string**: join `<p>`/`<br>` with a space, never
      nothing, and check whether paired cells list several records by position
      (HubSpot: ten companies in one row; 14 of 15 lost, names glued). Before changing a
      reader, diff its output over every cached payload, and read what changed. (And
      check helper table shapes before using them: `_US_STATES` maps code→name; the name
      lookup is `_US_STATE_NAMES`.)

- [ ] **Measure the whole population, not the companies you happen to have.** One
      example (AB InBev) produced a rule that worked for 2 of 1,012 20-F filers; the
      measurement over all of them found the real levers (19 % incorporated by
      reference to an earlier filing) and the junk the rules let in (a date column
      read as places, a note's city column). The bulk indexes (EDGAR's quarterly
      `form.idx`) make the whole population a short download; measure through the
      real code path, and count quality (unmapped values) along with coverage.

- [ ] **Count what a register holds for the companies you have before deciding what to
      take — most of it may be history.** The Companies House register of officers lists
      every appointment a company ever had: 9,111 at dev's 280 UK companies, 7,871 of them
      ended (Barclays Investment Solutions: 301 listed, 6 serving), and 462 held by
      companies, not people (2026-11-13). The first plan spoke of "the officers" and of 36
      companies (the curated test list — 249 more UK companies had come in through GLEIF).
      Probe the real records for every company the run will touch, then decide in the
      open: current or history, people or companies too, which personal fields. Here:
      serving people only; a resigned record is read to END a seat an earlier run wrote,
      nothing else.

- [ ] **Look at every "nothing found" result, not just the failures.** A status that
      means "the source has nothing" hides parser misses: Exhibit 21 said
      `no_exhibit` for 11 of the 135 SEC filers in the dev graph (filename patterns,
      a list without a table, a list inside the 20-F's notes) and none of them was
      an error. Open each empty result once and check the source really is empty;
      give a different reason its own status (`no_annual_filing`).

- [ ] **Group the unread results by layout before writing a rule — and write
      none for a layout one to five filers use.** The 61 real subsidiary lists that
      read nothing fell into a handful of layouts; a rule per layout read 51 of
      them, measured on the very filings the rules were written against. On filers
      they had never seen (2025 20-Fs, random 10-Ks) the general rules held (722 of
      739 entries right), while the few-filer readers (names without a place, a
      table without a place column, a scanned page's text layer) got 13 % of 926
      entries fully right and mostly hid a gap in the main reader — removed.

- [ ] **Measure on filings the rules were not written against, and read every
      name.** A count that went up says nothing about precision: check each entry
      of each gained or changed list against the document. Comparing versions on
      the same HTTP responses (a disk cache) keeps the runs honest and cheap.

## Measuring a rule

- [ ] **Count what a structural rule does across the whole sample, not on the
      filer that prompted it.** "A heading names the parent" was right for the
      filers it was written for; across 1,889 filers 1,166 of 1,196 heading
      parents were the filer under another name, and a later rule (an unknown
      parent drops the stake) turned them into 190 lost stakes. Tally every
      value the rule produces against an independent check (here: is the named
      company in the list?) before building on it.

- [ ] **Before fixing a "regression", check its premise across the whole sample.**
      One Lavoro row read as "a second company of the same name was lost"; across
      1,062 filings the same pattern was as often one company with a branch abroad,
      and the fix writes branches as companies. Look at every instance the fix
      would touch, not the one that prompted it — then decide knowingly (the user
      chose the split: what the filer listed, one node per country).

- [ ] **A rule keyed on another rule's output inherits its errors — and a
      measured loss stays out of the shared database.** "An unresolved parent
      drops the stake" was right on its own; fed the heading rule's 1,166 false
      parents it became 190 lost stakes. Before keying a rule on a value another
      reader produced, tally that value's error rate; and when the measurement of a
      merged change shows it losing data, hold the write (the Exhibit 21 rescrape
      waited for three fix PRs) instead of letting the fix race the damage.

- [ ] **A reader that picks names out of single lines sees no context — check what
      the context does to its output.** The one-per-line Exhibit 21 reader ("X
      Limited, a Hong Kong company") was right line by line, yet a combined 10-K's
      lines are the parent group's list (Duke Energy Ohio's exhibit names its own
      parent and siblings) and "(a subsidiary of Idaho Power Company)" was dropped,
      so the rows came out flat under the filer. Read whole documents of the
      layout, not lines, before keeping such a reader; this one was removed although
      it read 7 % of the lists of a random 10-K sample.

- [ ] **Then sweep EVERY eligible company in the dev graph before merging** — the 59-filer
      Ex-21 sweep found what ten hand-picked probes still missed: tables whose second
      column is a *location* ("Charlotte, NC" — not a jurisdiction; Bank of America has
      both columns and only a header row tells them apart), an *ownership percentage*
      column (a real stake, worth capturing), spacer-column layouts, and an exhibit
      NUMBERING trap (AB InBev's `dex215.htm` is exhibit 2.15, not 21.5 — filename alone
      cannot decide; try candidates until one parses, and gate headerless tables on
      "most jurisdictions actually map" so a securities listing can't masquerade as a
      subsidiary list). Read tables header-aware — column meaning comes from what the
      filer CALLS it, not from position. And when a bad early run wrote junk, clean it
      up in the same session (delete edges, then degree-0 unidentified nodes — via SQL:
      ArcadeDB Cypher silently ignores `size((b)--())` predicates).

- [ ] **A wider lookup is run against the old one on every name it will meet, and a
      rule that reads safer is checked for what it drops.** The bulk name list finds a
      company the live index misses over a dot ("Amgen Inc."), and reaches EDGAR's dormant
      duplicates too — so a list hit had to "file what the scraper reads". On 752 real
      holder names that rule lost 12 the live index had found: funds that file Form D
      alone, brokers filing 13F notices — holders a proxy names all the same. They are
      now left to the live index, asked as before; the guard then showed none lost, 156
      gained, 4 moved to the record that files the holder's statements (findings item
      135, 2026-11-24). A list of names also holds FORMER names: confirm a hit against
      the record's current name.

- [ ] **A local copy that replaces a live lookup is measured against it on the same
      questions.** EDGAR's bulk name list answers a person's name search without a request;
      the first version matched whole words, which read stricter and better — and lost 9 of
      300 people, because the live search is a prefix search and Wikidata names people by
      short forms ("Tim Cook" is COOK TIMOTHY D). The list also holds every filer of a
      name, not only the Form 4 filers the search returned, so the same cut of five
      candidates found fewer; ten finds more than the search did (findings item 135,
      2026-11-22). Save the live answers once and replay every variant against them.

- [ ] **A capped sample churns at its boundary — record what selected an edge, so a diff can
      tell drift from loss.** The 13F run reads every graph-known filer and each search's 100 best-ranked
      others; the hundredth changes as filings arrive, and a rebuild diff that sees only an
      edge gone with its node reads it as a loss. Dixon Financial sat at rank 100 of 100 and
      came and went across three rebuilds (findings item 51, 2026-11-04). The snapshot now
      carries each edge's `filing_type`, and the diff lists a 13F edge that came or went with
      its filer node apart, as expected churn — while a 13F edge lost by a filer the graph
      keeps stays a finding (item 40). And the figures a run reports describe the whole run:
      the 13F ingest searches twice when it learns a CUSIP, and reported the first search's
      filing total (8,283 for Berkshire on a fresh database) while the second had 8,459 — a
      verify compared the wrong number for a day (findings item 57, 2026-11-06).

- [ ] **A check needs yesterday's list, not yesterday's count — and a rebuild deletes the
      database it was in.** The rewrite of how persons are joined (findings item 276) was to
      be proved by who is joined, who no longer is and why. All of that stood in the merge
      log, the log goes with the database, and the snapshot had only counted its rows: 121
      persons, without a name. It was the fourth time a verify had a number and needed the
      rows (edges, successions, stake history before it). When a change is planned, ask what
      its check will compare, and save that list before the next rebuild. By the names: ids
      are minted anew, and 89 of the 121 lines name an id its person has since left behind
      (findings item 359, 2026-12-24).

## Guards and replays

- [ ] **A replay of a fix calls the function the writer calls, from the writer's own
      entry point.** Item 188's guard cased group members by calling the casing helper on
      the raw block and reported ten names left surname first; the reader turns the order
      in a step before it (`_member_name`), and seven of the ten were right all along
      (findings item 226: three, the blocks without a CIK). And where a rule lacks its
      usual evidence, test the substitute on the cases that HAVE the evidence first: the
      name-list rule for blocks without a CIK was run on the 151 blocks whose record is
      known before it was trusted on the 58 without.

- [ ] **After the first import, run the two whole-graph checks — and after every rebuild.**
      (1) *No company's disclosed stakes add up over 100 %* (as the panel sums them:
      live, drawn edges, one row per owner, the app's `_ownership_summary`); (2) *no
      ownership cycle* (a self-loop, or companies that own each other round a ring). A
      new source's reader writes stakes that look right one by one and are wrong
      together. Both checks were missing until 2026-11-10; their first run found 6
      companies over 100 % and 3 cycles, nearly each a different reader's defect:
      one 13G joint statement read once per co-filer (Sirius XM 213 %, items 93/99), a
      13D filer's own bloc written as a stake in itself (AB InBev 110 %, item 98), an
      Exhibit 21 row's percent read as every parent's (Chubb Seguros Chile 199 %, item
      100), an indirect GLEIF relationship added beside the direct one (item 101), an
      Exhibit 21 that names the filer under itself (self-loop, item 94), and a 13D of
      a holder that became the issuer's subsidiary (Texaco ↔ Chevron). Not every hit
      is a defect — banks hold each other's shares through 13F and 13G (Berkshire ↔
      BofA ↔ Wells Fargo …), a real cycle — but every one is looked at and named.
      How: the rebuild kit's `snapshot.py <out.json>` (read-only) prints both lists
      and keeps them in the snapshot; `diff_snapshots.py` shows them gone, new and
      changed against the previous rebuild (findings item 97).

- [ ] **A rule written for one direction of a source applies to its sibling.** The
      13D/G issuer side split a group member's row 13 into its own stake and the
      bloc's voting power in 2026-10; the filer side, which reads the same filings
      from the other end, kept the first reporting person's row 13 as the filer's
      stake — and BRC's and Altria's blocs summed AB InBev to 110 % (findings
      item 98). Copying the rule as-is would have been wrong the other way: on
      the filer side 77 of 83 multi-person 13Ds were parents filing with their
      own subsidiaries, whose row 13 IS their stake. Apply the rule, then replay
      it on everything the sibling reads and look at what changes.

## Changing existing code

- [ ] **A reader is restructured against a tape of the source's real answers.** Moving
      code between files can be proved by comparing syntax trees; breaking a long
      function into smaller ones cannot — the statements change. `fetch_ownership_filings`
      (334 lines, the 13D/G reader every misread came through) was restructured on
      2026-11-26 with a record-and-replay guard: the old code read 150 real issuers
      while every EDGAR answer — text, status, timeout — was kept by URL in the order
      asked; the new code then ran from that tape with the network closed. Equal
      results are half the proof; the other half is that it asked for the same
      documents in the same order and left no recorded answer unused, so a branch that
      stopped fetching something shows even when the result happens to agree. Record
      below the cache and the retry (at `sec_client._response`), take issuers from every
      size, and check first that the old code replayed against its own tape is
      identical — a reader that depends on the clock or on call order across issuers
      would fail that, and the guard would prove nothing. (It did fail at first, for
      24 of 150 issuers: the count of requests lost to the network is kept inside the
      layer the tape replaces. What is counted below the tape is not compared.) And a
      change planted on purpose must fail the replay before its silence counts.

- [ ] **A writer is restructured against the database it leaves behind.** The edge
      writer `_write_owns_sec` (three outcomes: refresh this source's edge, take over
      another source's, create) was split on 2026-11-26. Its guard wrote real 13D/G
      statements — as the reader returned them for 150 issuers — twice into a fresh
      ArcadeDB, with the old code and with the new, and compared every OWNS edge,
      claim, voting group and membership. Twice, because the second pass is the
      re-read, where most of a writer's rules are (close the right spell, keep the
      earliest start, do not draw a second edge). Ids minted per run (a voting group's
      uuid) are replaced by names and keys hashed from them left out, or two identical
      runs differ; and a change planted on purpose must make the comparison fail
      before its silence means anything.

- [ ] **Before a module is split, count what its tests replace on it.** `runner.py`
      (4,000 lines, split 2026-11-25) was referenced 685 times from other files, and
      430 of those were not its functions but names it merely imports: `runner.db`
      (104), `runner.get_source_enabled` (74), `runner.settings` (47), the write
      layer. Code moved to a new module with imports of its own would have kept
      passing its tests' *assertions* while running against whatever database the
      environment names. So the moved pipelines reached those names through the runner
      (`runner.db`): one patch still covered them all, and the test edits were
      limited to the functions that moved. `sec_edgar.py`, split the same day, had
      no such names — there a caller reaches a function through its home module.

- [ ] **A count says what a test replaces, not what its code meets: measure that.** The
      detour through the runner made its parts import the module that imports them, and
      with the SEC writer fourteen modules hung in one circle. Taking it apart (findings
      item 408, 2026-12-26) had to move the replacements with the names, and a
      replacement in the wrong place is silent: the test stays green and tests
      something else. So a small pytest plugin noted, for every name a test replaces,
      which functions called or read the replacement, before the change and after it. Of
      the replacements on the runner 237, in 193 tests, were met by one of its parts;
      each went to the module that defines the name, and the two runs were compared until
      they agreed. The first comparison found eight tests the suite had passed: they
      replaced the object `runner.db`, which the parts no longer read, and got as far as
      the guard against real connections. `db` and `settings` are shared objects:
      replace their attributes (`app.database.db.get_session`), never the object in one
      module.

- [ ] **A source that outgrows one file is split by what each part reads, and the
      move is proved to be only a move.** `sec_edgar.py` reached 5,100 lines and was
      split into eleven modules (2026-11-25, see
      [`sec_edgar_scraper.md`](../sec_edgar_scraper.md), *Where the code lives*). Three
      things kept it safe: a script moved the code and rewrote every reference, so no
      line was retyped; a syntax-tree comparison showed all 280 top-level items
      unchanged apart from the module prefix; and a caller reaches another module's
      function through the module (`sec_client._get(...)`), because a test patches a
      function where it lives — an imported copy (`from sec_client import _get`)
      would keep calling the real one and the test would reach the network.

- [ ] **A helper several modules need stands below all of them.** `mapper.py`, which 44
      modules import, took one function from `sec_ex21.py` — inside a function, so
      nothing complained. That line closed a circle: `mapper` reached 103 of 164
      modules, and 67 imported each other, the readers, the writers and the API's
      routers among them. Fifteen small functions stood where they were first needed (a
      CUSIP's check digit in the securities bridge, the countries in the bulk importer,
      a group's member keys in the writer). Moved to modules that import none of their
      callers, they left circles of 24 and 14, and the seven readers that had to import
      the writer, the securities bridge, the maintenance or the bulk importer for a
      helper no longer do (findings item 402, 2026-12-26). The rest went the same day
      (items 406–409): the 24 were 19 once the routers had given up the search, the
      profile and the rules about persons; the 14 were the runner and the parts split off
      it, which still took their constants from it; and what held the 19 together was
      small again: a request header, the byte scan of one file, two helpers of the writer,
      the catalogue's routes beside its table, a bulk pass that asks EDGAR for the codes
      the module beside it only stores. An import inside a function hides a circle, it
      does not break one, so the check that keeps them out counts it
      (`tests/test_import_rule.py`, [how](../development.md#which-module-may-import-which)).
      And look for the name in its new home first: `mapper`
      had a `_LEADING_THE` of its own, for finished keys in lower case, where
      `sec_ex21`'s took a name as typed — the later of two definitions wins, without a
      word.

- [ ] **The path a better one replaces is removed in the same change.** The first person
      dedup stayed reachable as an admin route for five months after the scan replaced it,
      marked "legacy" in the docs: no log, no forwarding row, no guard, and after item 123
      no undo picture — one call would have made a merge the rules refuse (findings item
      125). Its tests pinned real rules through the old helper; port them to the path that
      stays, do not delete them with it.

- [ ] **A retry repairs what was lost, not what depended on it.** The replay visits its
      companies in a list, and a later one can be findable only through what an earlier
      one writes: "Brc S.A R.L." is no name EDGAR's search knows — the SEC part finds
      it as the node Anheuser-Busch InBev's 13D group wrote. On 2026-12-14 that one
      section was lost to the network at company 1; the retry read it two hours later
      and reported ok, and company 181 had long been "not found" — five holdings and
      three companies fewer than the day before, with every phase green (findings item
      263). When a retry had anything to do, visit again what was not found before it
      (the replay's A4); and when a verify shows something gone next to a `partial`,
      look past the company that was retried.

- [ ] **Time every command of a step that runs twenty — the calls are not the minutes.**
      When the table pass was split in two, the rebuild's step 7 grew from 97.7 to 115.2
      minutes. The calls by step showed 1,075 more EDGAR requests — two minutes' worth —
      and the step had one row in `timings.tsv`, so nobody could say whether the rest
      went to the geocoder, the dedup or the pass itself (findings item 278). The kit
      now writes a row per command (`7.<label>`). Measure where the time goes before
      saving requests: a fix aimed by the wrong number saves the wrong thing.

- [ ] **A witness that cannot disagree is no witness.**
      A worked-back share total counted as the class's once a second holder's numbers
      "agreed" — any holder whose range of possible totals overlapped. A percentage
      filed as "4.0" leaves half a point either way: 16.7 to 21.5 M shares, which
      overlaps everything. At RH it bore out a founder's total with his options in it
      (20.6 M against the company's 18.9 M) while three exact holders said otherwise and
      were not asked, because one agreement was enough (findings item 282). Before an
      agreement counts, ask whether a disagreement was possible: bound the width of what
      each side allows by the difference the check is meant to detect.
      And carry the rule to every place that asks the same question: the issuer's count
      was borne out by "a holder's total agrees" in a second loop, written a week before
      the rule and never given it — a "0.3 %" holder made Amplitude's two classes
      together the total of its Class A, and a 6.0 % holder 4.90 % (findings item 318).
      Grep for the comparison, not for the function the rule was added to.
      **And size the bound by the question asked, not by the first one it answered.**
      "Which total is this?" needs a holder whose numbers pin one down to a tenth. "Which
      of the issuer's three counts is this?" needs less: one count in reach and the
      others a measure away. Vanguard's "6.0 %" of Amplitude allows 96 M to 114 M — no
      total, but only Class A's 104.1 M of the counts 104.1, 23.4 and 127.5 M. Held to
      the stricter bound, the count was taken only where an exact holder happened to be
      read alongside: the issuer's whole feed had one, the table pass's six statements
      had none, and one statement was stored at 6.004 % by the one reading and at 6.0 %
      by the other (findings item 322). A rule whose answer depends on what else was
      read in the same call gives two answers for one document; replay it on the
      smallest set a caller reads, not only on the whole.

- [ ] **A check that fires only on an impossible result misses every wrong result that is
      possible.**
      The footnote reader was asked only about ownership tables adding up past 100 %:
      the total could not be right, so somebody had to look. A table at 60 % with one
      10 % block listed on two rows is just as wrong and nobody looked (findings item
      174). When the trigger is "the sum cannot be", ask what the same defect looks like
      where the sum can be, and find a sign of the defect itself — here the same share
      count on two rows, or one footnote naming both. Measure the signs on the stored
      records before choosing them: the same percent looked like a sign and was
      coincidence.

